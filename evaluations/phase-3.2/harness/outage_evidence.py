#!/usr/bin/env python3
"""Outage evidence for a Stage 1 block replacement (STAGE1-RECORD.md section 12, amendment A6). Offline, stdlib only.

Owner decision 2026-12-01 ("Adopt consensus"): a block is replaced only after a provider or GitHub outage verified by
TWO sources, the run's own error and a matching official status-page incident. Eligibility is computed here, from a
record kept with the dispatch evidence; it is never supplied by the operator, and clearing a STOP never grants it.

    outage_evidence.py verify --evidence FILE --block-log LOG --block B   (exit 0 eligible, 1 not, 2 unreadable)

The block log (schedule.parse_block_log) gives the block attempt the evidence must be bound to (schedule.block_attempt):
how the block closed, its cause, and its interval. A6.7 (the independent review of 977bf6e, finding 2).

The record (kind "aqd-phase-3.3-outage-evidence", schema_version 1), every key required, nothing else:
    block       the original block attempt (B01..B16)
    run_id      the run whose error is cited (r-<10 hex>); null only for a block that never started (a GitHub outage
                kept its dispatch from reaching a run)
    run_error   {source: "cli" | "github", error_type, http_status (int or null), request_id (string or null),
                 utc: "YYYY-MM-DDTHH:MM:SSZ"}: the run's own error, as its capture recorded it
    incident    {provider: "anthropic" | "github", incident_id, component, started_utc, resolved_utc (or null),
                 raw_json}: an official status-page incident, raw_json being the incident JSON exactly as fetched;
                started_utc and resolved_utc are the raw times at whole-second precision (floored: a status page
                gives milliseconds)
    window      {start_utc, end_utc}: the block attempt's own interval, exactly as its block log records it

Eligible only if ALL hold (deterministic; the same record always gives the same answer):
    * the block attempt (from the block log) closed with "external_outage" (never a usage or rate limit, an
      interruption, a sandbox failure or a STOP), as `cancelled` (it started) or `not_started`;
    * a started block's evidence names one of its runs (the caller checks the run is the block's, and, where the
      run's record exists, that it was not a clean or valid run); a block that never started has run_id null and a
      GitHub source: the CLI never ran;
    * the error is an outage-type error of its source: an API error or overload (HTTP 500, 502, 503, 504, 529) from
      the CLI, or an Actions service failure from GitHub; never a rate limit (429), never a generic or unknown error;
    * the provider matches the source (cli -> anthropic, github -> github), the raw JSON is from that provider's
      official status page, and its incident has the cited ID, the cited component (one relevant to the run: the
      Claude API or Claude Code; GitHub Actions), and the cited start and end;
    * the window is exactly the block attempt's interval in the block log: from its `started` entry (for a block that
      never started, from the entry before its `not_started` one) to its closing entry;
    * the error lies inside the window, and inside the incident's interval (an unresolved incident is open-ended),
      at whole-second precision;
    * every field has its type (a boolean, a float or a list is never an integer or a string), and the raw JSON has
      no duplicate key. A6.9 (B6): one reader, loads(), reads every evidence file and every raw incident JSON; it
      refuses a repeated key, an integer of more than MAX_INT_DIGITS digits, NaN or Infinity, and nesting too deep,
      as EvidenceUnreadable (the command's exit 2), never as a parser error or a traceback.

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


class EvidenceUnreadable(EvidenceError):
    """The evidence (or its raw incident JSON) cannot be read one way only: not JSON, a repeated key, an integer
    longer than MAX_INT_DIGITS digits, a non-finite number, or nesting deeper than the parser allows (A6.9, B6)."""


MAX_INT_DIGITS = 32  # far beyond any ID, status or count the record holds; a longer one is never read


def _utc(value, what):
    if not isinstance(value, str) or not _UTC.fullmatch(value):
        raise EvidenceError(f"{what} is not YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        raise EvidenceError(f"{what} is not a real instant") from None


def _status_time(value, what):
    """A status-page timestamp (ISO 8601 with an offset or Z), as a UTC instant floored to the whole second: the
    pages give milliseconds (e.g. 2026-11-27T10:34:01.796Z), the evidence and the block log whole seconds."""
    if not isinstance(value, str):
        raise EvidenceError(f"the status page's {what} is missing")
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise EvidenceError(f"the status page's {what} is not an ISO 8601 time") from None
    if parsed.tzinfo is None:
        raise EvidenceError(f"the status page's {what} has no time zone")
    return parsed.astimezone(datetime.timezone.utc).replace(microsecond=0)


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise EvidenceUnreadable("a key is repeated (it could be read two ways)")
    return dict(pairs)


def _parse_int(text):
    if len(text.lstrip("-")) > MAX_INT_DIGITS:
        raise EvidenceUnreadable(f"an integer has more than {MAX_INT_DIGITS} digits")
    return int(text)


def _parse_float(text):
    value = float(text)
    if value != value or value in (float("inf"), float("-inf")):
        raise EvidenceUnreadable("a number is not finite")
    return value


def _no_constant(name):
    raise EvidenceUnreadable(f"{name} is not JSON")


def loads(data, what="the outage evidence"):
    """The one reader of outage evidence, used wherever it is read (A6.9, B6): the evidence file of
    `outage_evidence.py verify` and `schedule.py replace-block`, the {block: record} file of the gate, `block-events`,
    `merge`, the resolver and analyze.py, and each record's raw incident JSON. Raises EvidenceUnreadable for text
    that is not JSON, a repeated key (never read the last-wins way), an over-long integer, NaN or Infinity, or nesting
    the parser cannot follow; never a ValueError or RecursionError of the parser's own."""
    if isinstance(data, (bytes, bytearray)):
        try:
            data = bytes(data).decode("utf-8")
        except UnicodeDecodeError:
            raise EvidenceUnreadable(f"{what} is not UTF-8") from None
    if not isinstance(data, str):
        raise EvidenceUnreadable(f"{what} is not text")
    try:
        return json.loads(data, object_pairs_hook=_no_duplicates, parse_int=_parse_int, parse_float=_parse_float,
                          parse_constant=_no_constant)
    except EvidenceUnreadable as exc:
        raise EvidenceUnreadable(f"{what}: {exc}") from None
    except (ValueError, RecursionError):
        raise EvidenceUnreadable(f"{what} is not JSON (or nests too deeply to read)") from None


def load(path, what="the outage evidence"):
    """loads() of a file's bytes. OSError (no such file) propagates."""
    with open(path, "rb") as handle:
        return loads(handle.read(), what)


def _int(value):
    return type(value) is int  # never a boolean (True == 1) or a float (529.0 == 529)


def _text(value):
    return isinstance(value, str) and value.strip() != ""


def verify(record, block, attempt):
    """None when `record` makes `block`, whose attempt the block log shows as `attempt` (schedule.block_attempt:
    {"state", "cause", "start_utc", "end_utc"}), replacement-eligible; raises EvidenceError otherwise."""
    # The cause decides: in a block log only a `cancelled` or `not_started` entry takes external_outage.
    if not isinstance(attempt, dict) or attempt.get("cause") != ELIGIBLE_CAUSE:
        cause = attempt.get("cause") if isinstance(attempt, dict) else None
        raise EvidenceError(f"block {block} closed with {cause!r}: only a block cancelled or kept from starting by a "
                            "verified external_outage is replaceable")
    if not isinstance(record, dict) or sorted(record) != sorted(KEYS):
        raise EvidenceError(f"the evidence keys are not {list(KEYS)}")
    if record["kind"] != KIND or not _int(record["schema_version"]) or record["schema_version"] != SCHEMA_VERSION:
        raise EvidenceError("the evidence is not an outage evidence record of schema 1")
    if record["block"] != block or block.endswith("-R"):  # callers name the block, a string
        raise EvidenceError(f"the evidence is not for block {block} (only an original block is replaced)")
    err, inc, win = record["run_error"], record["incident"], record["window"]
    for value, keys, what in ((err, ERROR_KEYS, "run_error"), (inc, INCIDENT_KEYS, "incident"),
                              (win, WINDOW_KEYS, "window")):
        if not isinstance(value, dict) or sorted(value) != sorted(keys):
            raise EvidenceError(f"the evidence's {what} keys are not {list(keys)}")
    source = err["source"]
    if not isinstance(source, str) or source not in PROVIDER_FOR_SOURCE:
        raise EvidenceError("the run's error has an unknown source")
    run_id = record["run_id"]
    if attempt["state"] == "not_started":
        # A block that never started has no run, and the CLI never ran: only a GitHub outage can be its cause.
        if run_id is not None or source != "github":
            raise EvidenceError(f"block {block} never started: its evidence has run_id null and a GitHub source")
    elif not (isinstance(run_id, str) and _RUN_ID.fullmatch(run_id)):
        raise EvidenceError(f"block {block} started: its evidence names the run whose error it cites")
    status = err["http_status"]
    if err["error_type"] not in OUTAGE_ERROR_TYPES[source] \
            or (status is not None and not (_int(status) and status in OUTAGE_HTTP_STATUS)):
        raise EvidenceError("the run's error is not an outage-type error (a rate or usage limit, a timeout, a generic "
                            "or an unknown error is never an outage)")
    if err["request_id"] is not None and not _text(err["request_id"]):
        raise EvidenceError("the run's request ID is not null or a non-blank string")
    error_at = _utc(err["utc"], "the run's error time")
    provider = inc["provider"]
    if provider != PROVIDER_FOR_SOURCE[source]:
        raise EvidenceError("the incident's provider does not match the run's error source")
    if inc["component"] not in RELEVANT_COMPONENTS[provider]:
        raise EvidenceError("the incident's component is not one the run depends on")
    if not isinstance(inc["raw_json"], str):
        raise EvidenceError("the incident's raw JSON is not the fetched text")
    raw = loads(inc["raw_json"], "the incident's raw JSON")
    page = raw.get("page") if isinstance(raw, dict) else None
    incident = raw.get("incident") if isinstance(raw, dict) else None
    if not isinstance(page, dict) or not isinstance(page.get("url"), str) \
            or page["url"].rstrip("/") not in STATUS_PAGES[provider]:
        raise EvidenceError("the raw JSON is not from the provider's official status page")
    if not isinstance(incident, dict) or not _text(inc["incident_id"]) or incident.get("id") != inc["incident_id"]:
        raise EvidenceError("the raw JSON is not the cited incident")
    components = incident.get("components")
    if not isinstance(components, list) or inc["component"] not in [c.get("name") for c in components
                                                                    if isinstance(c, dict)]:
        raise EvidenceError("the raw incident does not list the cited component")
    started = _status_time(incident.get("started_at"), "started_at")
    if _utc(inc["started_utc"], "the incident's start") != started:
        raise EvidenceError("the cited start is not the raw incident's started_at (to the second)")
    resolved = incident.get("resolved_at")
    resolved = None if resolved is None else _status_time(resolved, "resolved_at")
    cited_end = None if inc["resolved_utc"] is None else _utc(inc["resolved_utc"], "the incident's end")
    if cited_end != resolved:
        raise EvidenceError("the cited end is not the raw incident's resolved_at (to the second)")
    # A6.7 (finding 2a): the window is the block attempt the block log records, not one the evidence chooses.
    if (win["start_utc"], win["end_utc"]) != (attempt.get("start_utc"), attempt.get("end_utc")):
        raise EvidenceError(f"the window is not block {block}'s attempt in the block log "
                            f"({attempt.get('start_utc')} to {attempt.get('end_utc')})")
    begin, end = _utc(win["start_utc"], "the window's start"), _utc(win["end_utc"], "the window's end")
    if not begin <= error_at <= end:
        raise EvidenceError("the run's error is not inside the block attempt")
    # A6.7 (finding 2b): the error itself falls inside the incident (which then overlaps the attempt).
    if error_at < started or (resolved is not None and error_at > resolved):
        raise EvidenceError("the run's error is not inside the incident")


def eligible(record, block, attempt):
    try:
        verify(record, block, attempt)
    except EvidenceError:
        return False
    return True


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("verify")
    s.add_argument("--evidence", required=True)
    s.add_argument("--block-log", required=True)
    s.add_argument("--block", required=True)
    args = p.parse_args(argv)
    import schedule  # here, not at the top: schedule.py imports this module
    try:
        record = load(args.evidence)
        log = schedule.load_block_log(args.block_log)
        if log is None:
            raise OSError("no block log")
    except (OSError, ValueError):  # EvidenceError and schedule.BlockLogError are ValueErrors
        print("outage evidence: unreadable (the evidence or the block log)")
        return 2
    try:
        verify(record, args.block, schedule.block_attempt(log, args.block))
    except EvidenceUnreadable as exc:  # the raw incident JSON (B6): unreadable, exit 2, never a traceback
        print(f"outage evidence: unreadable: {exc}")
        return 2
    except EvidenceError as exc:
        print(f"outage evidence: NOT ELIGIBLE: {exc}")
        return 1
    print(f"outage evidence: block {args.block} is replacement-eligible")
    return 0


if __name__ == "__main__":
    sys.exit(main())
