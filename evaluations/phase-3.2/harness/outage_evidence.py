#!/usr/bin/env python3
"""Outage evidence for a Stage 1 block replacement (STAGE1-RECORD.md section 12, amendment A6). Offline, stdlib only.

Owner decision 2026-12-01 ("Adopt consensus"): a block is replaced only after a provider or GitHub outage verified by
TWO sources, the run's own error and a matching official status-page incident. Eligibility is computed here, from a
record kept with the dispatch evidence; it is never supplied by the operator, and clearing a STOP never grants it.

    outage_evidence.py verify --evidence FILE --block B --cause CAUSE   (exit 0 eligible, 1 not, 2 unreadable)

The record (kind "aqd-phase-3.3-outage-evidence", schema_version 1), every key required, nothing else:
    block       the original block attempt (B01..B16)
    run_id      the run whose error is cited (r-<10 hex>), or null when the dispatch never reached a run (GitHub)
    run_error   {source: "cli" | "github", error_type, http_status (int or null), request_id (string or null),
                 utc: "YYYY-MM-DDTHH:MM:SSZ"}: the run's own error, as its capture recorded it
    incident    {provider: "anthropic" | "github", incident_id, component, started_utc, resolved_utc (or null),
                 raw_json}: an official status-page incident, raw_json being the incident JSON exactly as fetched
    window      {start_utc, end_utc}: the attempt's own interval, which must contain the run's error

Eligible only if ALL hold (deterministic; the same record always gives the same answer):
    * the block's closing cause is "external_outage" (never a usage or rate limit, an interruption, a sandbox
      failure or a STOP);
    * the error is an outage-type error of its source: an API error or overload (HTTP 500, 502, 503, 504, 529) from
      the CLI, or an Actions service failure from GitHub; never a rate limit (429), never a generic or unknown error;
    * the provider matches the source (cli -> anthropic, github -> github), the raw JSON is from that provider's
      official status page, and its incident has the cited ID, the cited component (one relevant to the run: the
      Claude API or Claude Code; GitHub Actions), and the cited start and end;
    * the window contains the error, and overlaps the incident's interval (an unresolved incident is open-ended).

NOT VERIFIED against the live status pages: the component names, the page URLs and the incident JSON shape
(Atlassian Statuspage v2: {"page": {"url"}, "incident": {"id", "started_at", "resolved_at", "components": [{"name"}]}})
are pinned below from public knowledge; part B checks them against archived JSON before Stage 1.
"""
import argparse
import datetime
import json
import re
import sys

KIND = "aqd-phase-3.3-outage-evidence"
SCHEMA_VERSION = 1
KEYS = ("kind", "schema_version", "block", "run_id", "run_error", "incident", "window")
ERROR_KEYS = ("source", "error_type", "http_status", "request_id", "utc")
INCIDENT_KEYS = ("provider", "incident_id", "component", "started_utc", "resolved_utc", "raw_json")
WINDOW_KEYS = ("start_utc", "end_utc")
ELIGIBLE_CAUSE = "external_outage"
PROVIDER_FOR_SOURCE = {"cli": "anthropic", "github": "github"}
# Outage-type errors by source. A rate limit (429, rate_limit_error) or a usage limit is a resource constraint, never
# an outage; anything not listed (a generic or unknown error) is not evidence of an outage.
OUTAGE_ERROR_TYPES = {"cli": ("api_error", "overloaded_error"),
                      "github": ("actions_service_unavailable", "runner_service_outage")}
OUTAGE_HTTP_STATUS = (500, 502, 503, 504, 529)
STATUS_PAGES = {"anthropic": ("https://status.anthropic.com", "https://status.claude.com"),
                "github": ("https://www.githubstatus.com",)}
RELEVANT_COMPONENTS = {"anthropic": ("Claude API (api.anthropic.com)", "Claude Code"),
                       "github": ("Actions",)}
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_RUN_ID = re.compile(r"r-[0-9a-f]{10}")


class EvidenceError(ValueError):
    """The evidence does not make the block replacement-eligible."""


def _utc(value, what):
    if not isinstance(value, str) or not _UTC.fullmatch(value):
        raise EvidenceError(f"{what} is not YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        raise EvidenceError(f"{what} is not a real instant") from None


def _status_time(value, what):
    """A status-page timestamp (ISO 8601 with an offset or Z), as a UTC instant."""
    if not isinstance(value, str):
        raise EvidenceError(f"the status page's {what} is missing")
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise EvidenceError(f"the status page's {what} is not an ISO 8601 time") from None
    if parsed.tzinfo is None:
        raise EvidenceError(f"the status page's {what} has no time zone")
    return parsed.astimezone(datetime.timezone.utc)


def verify(record, block, cause):
    """None when `record` makes `block`, closed with `cause`, replacement-eligible; raises EvidenceError otherwise."""
    if cause != ELIGIBLE_CAUSE:
        raise EvidenceError(f"block {block} closed with {cause!r}: only a verified external_outage is replaceable")
    if not isinstance(record, dict) or sorted(record) != sorted(KEYS):
        raise EvidenceError(f"the evidence keys are not {list(KEYS)}")
    if record["kind"] != KIND or record["schema_version"] != SCHEMA_VERSION \
            or isinstance(record["schema_version"], bool):
        raise EvidenceError("the evidence is not an outage evidence record of schema 1")
    if record["block"] != block or not isinstance(block, str) or block.endswith("-R"):
        raise EvidenceError(f"the evidence is not for block {block} (only an original block is replaced)")
    err, inc, win = record["run_error"], record["incident"], record["window"]
    for value, keys, what in ((err, ERROR_KEYS, "run_error"), (inc, INCIDENT_KEYS, "incident"),
                              (win, WINDOW_KEYS, "window")):
        if not isinstance(value, dict) or sorted(value) != sorted(keys):
            raise EvidenceError(f"the evidence's {what} keys are not {list(keys)}")
    source = err["source"]
    if source not in PROVIDER_FOR_SOURCE:
        raise EvidenceError("the run's error has an unknown source")
    run_id = record["run_id"]
    if not (run_id is None and source == "github") and not (isinstance(run_id, str) and _RUN_ID.fullmatch(run_id)):
        raise EvidenceError("the evidence names no run (only a GitHub outage can stop a dispatch before its run)")
    status = err["http_status"]
    if status is not None and (not isinstance(status, int) or isinstance(status, bool)):
        raise EvidenceError("the run's HTTP status is not an integer")
    if err["error_type"] not in OUTAGE_ERROR_TYPES[source] or (status is not None and status not in
                                                               OUTAGE_HTTP_STATUS):
        raise EvidenceError("the run's error is not an outage-type error (a rate or usage limit, a generic or an "
                            "unknown error is never an outage)")
    if err["request_id"] is not None and (not isinstance(err["request_id"], str) or not err["request_id"].strip()):
        raise EvidenceError("the run's request ID is not null or a non-blank string")
    error_at = _utc(err["utc"], "the run's error time")
    provider = inc["provider"]
    if provider != PROVIDER_FOR_SOURCE[source]:
        raise EvidenceError("the incident's provider does not match the run's error source")
    if inc["component"] not in RELEVANT_COMPONENTS[provider]:
        raise EvidenceError("the incident's component is not one the run depends on")
    if not isinstance(inc["raw_json"], str):
        raise EvidenceError("the incident's raw JSON is not the fetched text")
    try:
        raw = json.loads(inc["raw_json"])
    except ValueError:
        raise EvidenceError("the incident's raw JSON is not JSON") from None
    page = raw.get("page") if isinstance(raw, dict) else None
    incident = raw.get("incident") if isinstance(raw, dict) else None
    if not isinstance(page, dict) or str(page.get("url", "")).rstrip("/") not in STATUS_PAGES[provider]:
        raise EvidenceError("the raw JSON is not from the provider's official status page")
    if not isinstance(incident, dict) or incident.get("id") != inc["incident_id"] \
            or not isinstance(inc["incident_id"], str) or not inc["incident_id"]:
        raise EvidenceError("the raw JSON is not the cited incident")
    components = incident.get("components")
    if not isinstance(components, list) or inc["component"] not in [c.get("name") for c in components
                                                                    if isinstance(c, dict)]:
        raise EvidenceError("the raw incident does not list the cited component")
    started = _status_time(incident.get("started_at"), "started_at")
    if _utc(inc["started_utc"], "the incident's start") != started:
        raise EvidenceError("the cited start is not the raw incident's started_at")
    resolved = incident.get("resolved_at")
    resolved = None if resolved is None else _status_time(resolved, "resolved_at")
    cited_end = None if inc["resolved_utc"] is None else _utc(inc["resolved_utc"], "the incident's end")
    if cited_end != resolved:
        raise EvidenceError("the cited end is not the raw incident's resolved_at")
    begin, end = _utc(win["start_utc"], "the window's start"), _utc(win["end_utc"], "the window's end")
    if not begin <= error_at <= end:
        raise EvidenceError("the run's error is not inside the attempt's window")
    if end < started or (resolved is not None and begin > resolved):
        raise EvidenceError("the attempt's window does not overlap the incident")


def eligible(record, block, cause):
    try:
        verify(record, block, cause)
    except EvidenceError:
        return False
    return True


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("verify")
    s.add_argument("--evidence", required=True)
    s.add_argument("--block", required=True)
    s.add_argument("--cause", required=True)
    args = p.parse_args(argv)
    try:
        with open(args.evidence, encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError):
        print("outage evidence: unreadable")
        return 2
    try:
        verify(record, args.block, args.cause)
    except EvidenceError as exc:
        print(f"outage evidence: NOT ELIGIBLE: {exc}")
        return 1
    print(f"outage evidence: block {args.block} is replacement-eligible")
    return 0


if __name__ == "__main__":
    sys.exit(main())
