#!/usr/bin/env python3
"""Outage evidence for a Stage 1 block replacement (STAGE1-RECORD.md section 12, amendment A6). Offline, stdlib only.

Owner decision 2026-12-01 ("Adopt consensus"): a block is replaced only after a provider or GitHub outage verified by
TWO sources, the run's own error and a matching official status-page incident. Eligibility is computed here, from a
record kept with the dispatch evidence; it is never supplied by the operator, and clearing a STOP never grants it.

    outage_evidence.py verify --evidence FILE --block-log LOG --block B   (exit 0 eligible, 1 not, 2 unreadable)

The block log (schedule.parse_block_log) gives the block attempt the evidence must be bound to (schedule.block_attempt):
how the block closed, its cause, and its interval. A6.7 (the independent review of 977bf6e, finding 2).

The record (kind "aqd-phase-3.3-outage-evidence", schema_version 3 since A6.10; 2 in A6.9), every key required, nothing else:
    block       the original block attempt (B01..B16)
    run_id      the run whose error is cited (r-<10 hex>); null only for a block that never started (a GitHub outage
                kept its dispatch from reaching a run)
    dispatch    (schema 2, A6.9, B2) null for a block that started; for a block that never started, the dispatch's own
                GitHub record: {environment (aqd-stage1-<block>), deployment_id, workflow_run_id, run_attempt (1),
                created_utc (the deployment's created_at), completed_utc (the workflow run's completion),
                failure_type, failure_utc (GitHub's failure annotation)}; part B produces it from the GitHub API
    run_error   {source: "cli" | "github", error_type, http_status (int or null), request_id (string or null),
                 utc: "YYYY-MM-DDTHH:MM:SSZ"}: the run's own error, as its capture recorded it
    incident    null when no status-page incident matches (A6.9: the block is then not eligible; a block closed by an
                external outage always has its record, B3a), or {provider: "anthropic" | "github", incident_id,
                component, started_utc, resolved_utc (or null), raw_json}: an official status-page incident,
                raw_json being the incident JSON exactly as fetched (its provenance: below); started_utc and
                resolved_utc are the raw times at whole-second precision (floored: a status page gives milliseconds)
    window      {start_utc, end_utc}: the block attempt's own interval, exactly as its block log records it
    provenance  (schema 2, A6.9, G2) null with a null incident (A6.11: a cited incident with no signed fetch is
                refused, as a fetch of no incident is) or {request_url, fetched_utc,
                response_sha256 (of the exact archived response bytes, the raw JSON), attestation {bundle_sha256,
                workflow_run_id, workflow_path, workflow_commit}}: part B's gated job fetches the incident, archives
                the response, and GitHub signs an artifact attestation tying the file to that job run
    cited_run   (schema 2, A6.9, B1) null when run_id is null; otherwise the claim about the cited run, exactly what
                capture_facts gives for its capture: {run_status_sha256, transcript_sha256 (the SHA-256 of its
                run-status.json and driver/transcript.ndjson, or null), recorded_cause, session_end,
                session_started_utc, session_ended_utc, and (schema 3, A6.10) terminal_error: the session's actual
                terminal error, terminal_error()}. The gate cannot see the capture, so it decides from the
                claim; merge, analyze.py and the resolver (through stage1_inputs.py) compare the claim with the
                capture and refuse the stage on any difference (claim_problem)

Eligible only if ALL hold (deterministic; the same record always gives the same answer):
    * the block attempt (from the block log) closed with "external_outage" (never a usage or rate limit, an
      interruption, a sandbox failure or a STOP), as `cancelled` (it started) or `not_started`;
    * a started block's evidence names one of its runs (the caller checks the run is the block's); a block that
      never started has run_id null and a GitHub source: the CLI never ran; A6.9 (B2): and its dispatch's own GitHub
      record, whose failure is the cited error, inside the dispatch's own interval (GitHub's times), created after
      the block became due; the deployment it names is compared with the archived listing at analysis;
    * A6.9 (B1, B2): the cited run's claim shows the error: a record of its own (no record is a runner loss, never
      replaced); a GitHub source only for a block that never started (no recorded field shows a GitHub-caused
      failure of a run yet: GITHUB_RUN_FAILURE_FIELD, part B); for a CLI source, the provider error in its record
      (recorded_cause provider_error), a transcript that ended on an outage-type error (session_end
      external_outage), both files' digests, and the error inside the run's own session times (written on the
      runner, never the log's); this is exactly when the block runner
      cancels with external_outage (stage1_dispatch.after_run); A6.10 (GPT round 4, 1.5): and the run's error is
      the session's actual terminal error (its type, HTTP status, request ID and time), which the capture must
      establish (type, status and time), never only a time inside the session;
    * the error is an outage-type error of its source: an API error or overload (HTTP 500, 502, 503, 504, 529) from
      the CLI, or an Actions service failure from GitHub; never a rate limit (429), never a generic or unknown error;
    * the provider matches the source (cli -> anthropic, github -> github), and the raw JSON's incident has the
      cited ID, the cited component (one relevant to the run: the Claude API or Claude Code; GitHub Actions), and
      the cited start and end;
    * A6.9 (G2, owner decision "Signed fetch + public re-check (Recommended)"): the raw JSON came from a signed fetch
      (provenance): the request is the official per-incident API URL (INCIDENT_API_PATH) on an allowed status host
      of the provider (STATUS_HOSTS, an explicit allow-list), naming the cited incident; the archived response's
      SHA-256 is the raw JSON's; it was fetched after the block attempt closed and no later than its verdict entry;
      the attestation reference names a bundle digest, a positive workflow run ID, a workflow path and a 40-hex
      commit; and the attestation verifies (attestation_problem). page.url inside the JSON is no evidence of where
      it came from. Part A cannot verify an attestation offline, so in part A no record is eligible;
    * the window is exactly the block attempt's interval in the block log: from its `started` entry (for a block that
      never started, from the entry before its `not_started` one) to its closing entry;
    * the error lies inside the window, and inside the incident's interval (an unresolved incident is open-ended),
      at whole-second precision;
    * every field has its type (a boolean, a float or a list is never an integer or a string), and the raw JSON has
      no duplicate key. A6.9 (B6): one reader, loads(), reads every evidence file and every raw incident JSON; it
      refuses a repeated key, an integer of more than MAX_INT_DIGITS digits, NaN or Infinity, and nesting too deep,
      as EvidenceUnreadable (the command's exit 2), never as a parser error or a traceback. A6.10 (GPT round 4,
      1.1): verify reads the raw incident first (check_readable), and every reader refuses an unreadable one: it is
      never a reason a block is not eligible, so corrupting the evidence never makes a verdict not_eligible.
      A6.11 (breaker 5, F4): neither does a record that is malformed, or contradicts itself or a source it is bound
      to (EvidenceRefused): every consistency check runs before any reason a record is not eligible, and only a
      consistent record whose facts do not qualify is not eligible.

NOT VERIFIED against the live status pages: the component names, the status hosts, the per-incident API path and
the incident JSON shape (Atlassian Statuspage v2: {"incident": {"id", "started_at", "resolved_at", "components":
[{"name"}]}}) are pinned below from public knowledge; part B checks them against archived JSON before Stage 1.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cc_adapter  # noqa: E402  (the transcript reader the harness shares)

KIND = "aqd-phase-3.3-outage-evidence"
SCHEMA_VERSION = 3  # A6.9: the cited run's claim (cited_run); A6.10: the claim's terminal_error (1.5)
KEYS = ("kind", "schema_version", "block", "run_id", "run_error", "incident", "window", "cited_run", "dispatch",
        "provenance")
# A6.9 (G2, owner decision of 2026-12-01, "Signed fetch + public re-check (Recommended)"): how the incident JSON was
# fetched. The signed copy decides; page.url inside the JSON is no evidence of where it came from.
PROVENANCE_KEYS = ("request_url", "fetched_utc", "response_sha256", "attestation")
ATTESTATION_KEYS = ("bundle_sha256", "workflow_run_id", "workflow_path", "workflow_commit")
# A6.9 (B2): the dispatch's own GitHub record, for a block that never started (part B produces it from the GitHub API:
# the workflow run, its deployment and its failure annotation; NOT VERIFIED against the API here). Its times are
# GitHub's, never the operator's: the deployment's created_at (compared with the archived deployment listing at
# analysis: schedule.check_deployments) and the workflow run's completion.
DISPATCH_KEYS = ("environment", "deployment_id", "workflow_run_id", "run_attempt", "created_utc", "completed_utc",
                 "failure_type", "failure_utc")
STAGE1_ENV_PREFIX = "aqd-stage1-"  # check_single_use.STAGE1_PREFIX, task_pack.ENV_PREFIX (a test pins the equality)
# A6.9 (B1): what the evidence claims about its cited run, exactly as capture_facts computes it from the run's capture.
CITED_RUN_KEYS = ("run_status_sha256", "transcript_sha256", "recorded_cause", "session_end", "session_started_utc",
                  "session_ended_utc", "terminal_error")
# A6.10 (GPT round 4, 1.5): the session's actual terminal error, as its transcript gives it (terminal_error): the keys,
# and the field of the terminal error event each is read from. NOT VERIFIED against the pinned CLI, whose api_retry
# and result events, as the harness knows them, carry none of these: part B checks these names against the CLI, or
# has the driver record them (above all the time each event arrived: TERMINAL_ERROR_FIELDS["utc"]). Until the capture
# establishes the type, the HTTP status and the time, no CLI-sourced outage is eligible.
TERMINAL_ERROR_KEYS = ("error_type", "http_status", "request_id", "utc")
TERMINAL_ERROR_FIELDS = {"error_type": "error_type", "http_status": "error_status", "request_id": "request_id",
                         "utc": "timestamp"}
RECORDED_CAUSES = ("no_record", "malformed", "provider_error", "launcher_stopped", "run_invalid",
                   "not_infrastructure")
SESSION_ENDS = (None, "usage_limit", "rate_limit", "external_outage", "timeout", "unknown_error")
# run_status.py's reasons (stage1_record.PROVIDER_MARK, LAUNCHER_MARK, SCOPE_REASON; a test pins the equality).
PROVIDER_MARK = "provider/API error"
LAUNCHER_MARK = "launcher stopped at step"
SCOPE_REASON = "immutable files changed or missing"
# A6.9 (B2), a part-B requirement: the run-status.json field that will show a GitHub-caused failure of a run that
# started ({"step", "error_type", "utc"}, written by the job when a GitHub Actions service call fails during the run),
# with the dispatch's own GitHub record showing the same failure. Until it exists, a GitHub-sourced outage of a block
# that started is never eligible.
GITHUB_RUN_FAILURE_FIELD = "github_failure"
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
# A6.9 (G2): the explicit allow-list of official status hosts per provider. A change of host (status.anthropic.com
# becoming status.claude.com) is an edit here, never inferred. The per-incident API path is INCIDENT_API_PATH with the
# cited incident ID. NOT VERIFIED against the live pages (Atlassian Statuspage v2); part B checks it.
STATUS_HOSTS = {"anthropic": ("status.anthropic.com", "status.claude.com"), "github": ("www.githubstatus.com",)}
INCIDENT_API_PATH = "/api/v2/incidents/{}.json"
_INCIDENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_HEX40 = re.compile(r"[0-9a-f]{40}")
_WORKFLOW_PATH = re.compile(r"\.github/workflows/[A-Za-z0-9._-]+\.ya?ml")
RELEVANT_COMPONENTS = {"anthropic": ("Claude API (api.anthropic.com)", "Claude Code"),
                       "github": ("Actions",)}
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_RUN_ID = re.compile(r"r-[0-9a-f]{10}")
_SHA256 = re.compile(r"[0-9a-f]{64}")

# ------------------------------------------------------------------ how a session ended (the block runner's view)
#
# NOT VERIFIED against the real CLI: these are the shapes the mock emits and the error names test_cc_adapter.py uses
# for api_retry events; part B checks them against the pinned CLI. Only CLI-authored signals count: a result event
# with is_error true, and api_retry events. A successful result is never a limit, whatever its text says: that text
# is the agent's own, and the agent (or the task) must not choose which blocks count (the review of 835fc62, 2).
# Moved here from stage1_dispatch.py in A6.9 so that analyze.py (which may not import the Phase 3.3 tools) computes
# the same classification of a cited run's transcript as the block runner and merge (B1, G4).
USAGE_PATTERNS = (re.compile(r"usage limit", re.I), re.compile(r"hit your (?:usage )?limit", re.I),
                  re.compile(r"out of (?:extra )?usage", re.I))
RATE_ERRORS = ("rate_limit", "rate_limit_error", "too_many_requests")
OUTAGE_ERRORS = ("overloaded", "overloaded_error", "server_error", "api_error", "service_unavailable",
                 "internal_server_error")
# A6.7 (the independent review of 977bf6e, finding 6): a timeout is no evidence of an outage; a session that ended on
# one is an interruption (unknown_error), never replaceable.
UNKNOWN_ERRORS = ("timeout",)


def _retry_cause(error):
    error = str(error).lower()
    if error in RATE_ERRORS:
        return "rate_limit"
    if error in OUTAGE_ERRORS:
        return "external_outage"
    if error in UNKNOWN_ERRORS:
        return "unknown_error"
    return None


def classify_session(transcript):
    """usage_limit, rate_limit or external_outage (an outage-type error; whether it is a VERIFIED outage is
    verify's question, A6) when the transcript shows the session ENDED on one, unknown_error when it ended on a
    timeout or the transcript has a malformed line (A6.7: never read as clean or as an outage); otherwise None (a
    clean end, a recovered retry, or an error this does not recognise).

    A6.9 (B1, the independent review of 6932857):
      * a session with NO result event was killed (the launcher's 2700 s timeout) and never ended by itself: with
        trailing retries it is `timeout`, an interruption the owner's policy never replaces, whatever the retries
        were (cc_adapter records the run invalid, "timed out while retrying provider errors", which
        stage1_record.run_cause classes run_invalid); without them it is a valid timeout outcome (None);
      * a resource constraint decides over an outage: any usage-limit or rate-limit retry, or such a result text,
        makes the session a resource constraint, never an external_outage, whatever came last.
    A6.10 (the owner's decision of 2026-12-02, "Any limit in the session (Recommended)"): such a retry ANYWHERE in a
    session that ended on an error decides, not only after its last turn: a limit the session recovered from,
    followed later by a provider outage, makes it a resource constraint, never replaced. A session that ended cleanly
    stays clean (None): a recovered limit never closes a block whose session finished.
    A6.11 (the owner's decision of 2026-12-02, "No, timeouts stay scored (Recommended)"): a session the timeout
    killed (no result event) keeps A6.9's rules: still retrying at the kill, it is an interruption (`timeout`), or a
    resource constraint if those trailing retries are limits; otherwise a scored timeout (None), even after an earlier
    recovered limit."""
    if not os.path.isfile(transcript):
        return None
    events, bad = cc_adapter.read_events(transcript, allow_truncated_tail=True)
    if bad:
        return "unknown_error"
    result = next((e for e in reversed(events) if e.get("type") == "result"), None)
    last_turn = max((i for i, e in enumerate(events) if e.get("type") == "assistant"), default=-1)
    retries = [(i, str(e.get("error"))) for i, e in enumerate(events)
               if e.get("type") == "system" and e.get("subtype") == "api_retry"]
    trailing = [err for i, err in retries if i > last_turn]
    # A6.10: the whole session of one that ended on an error; A6.11: only the trailing retries of a killed one (the
    # owner's decisions of 2026-12-02).
    anywhere = [err for _, err in retries] if result is not None else trailing
    text = result.get("result") if isinstance(result, dict) and isinstance(result.get("result"), str) else ""
    if result is not None and (result.get("is_error") is not True or cc_adapter.result_outcome(result) is not None):
        return None  # a clean end, a turn limit, or a result the CLI did not mark as an error
    if any(p.search(t) for p in USAGE_PATTERNS for t in [text] + anywhere):
        return "usage_limit"
    if re.search(r"rate.?limit", text, re.I) or any(_retry_cause(t) == "rate_limit" for t in anywhere):
        return "rate_limit"
    if result is None:
        return "timeout" if trailing else None
    if re.search(r"overloaded|service unavailable|internal server error", text, re.I):
        return "external_outage"
    return _retry_cause(trailing[-1]) if trailing else None


# ------------------------------------------------------------------ the cited run's own record (A6.9, B1)

def recorded_cause(status):
    """What a run's own record (run-status.json, parsed; None when there is none) shows, as stage1_record.run_cause
    and analyze.stage1_infrastructure_cause class it: no_record (a runner loss or an interruption before the record),
    malformed, provider_error (the session ended on a provider error: run_status.py's mark), launcher_stopped,
    run_invalid, or not_infrastructure (a valid run, or an invalid one whose only infrastructure-free reason is the
    scope violation, alone or with others). A provider error or launcher stop beside the scope reason is still
    infrastructure (A6.9)."""
    if status is None:
        return "no_record"
    if not isinstance(status, dict) or not isinstance(status.get("valid"), bool):
        return "malformed"
    if status["valid"]:
        return "not_infrastructure"
    reasons = status.get("invalid_reasons")
    if not isinstance(reasons, list) or not all(isinstance(x, str) for x in reasons):
        return "malformed"
    if any(PROVIDER_MARK in x for x in reasons):
        return "provider_error"
    if any(LAUNCHER_MARK in x for x in reasons):
        return "launcher_stopped"
    if SCOPE_REASON in reasons:
        return "not_infrastructure"
    return "run_invalid"


def _regular_bytes(path):
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    with open(path, "rb") as handle:
        return handle.read()


def terminal_error(transcript):
    """A6.10 (GPT round 4, 1.5): the actual terminal error of a session, from its transcript, or None when it did not
    end on an error (or the transcript is missing or malformed): the last api_retry after the last turn (the error the
    CLI gave up on), else a result the CLI marked as an error. Its type, HTTP status, request ID and time, each read
    from the event's own field (TERMINAL_ERROR_FIELDS) and None when the event does not give it in the expected form."""
    if not os.path.isfile(transcript):
        return None
    events, bad = cc_adapter.read_events(transcript, allow_truncated_tail=True)
    if bad:
        return None
    last_turn = max((i for i, e in enumerate(events) if e.get("type") == "assistant"), default=-1)
    retries = [e for i, e in enumerate(events)
               if i > last_turn and e.get("type") == "system" and e.get("subtype") == "api_retry"]
    result = next((e for e in reversed(events) if e.get("type") == "result"), None)
    event = retries[-1] if retries else (result if isinstance(result, dict) and result.get("is_error") is True
                                         else None)
    if not isinstance(event, dict):
        return None
    value = {key: event.get(field) for key, field in TERMINAL_ERROR_FIELDS.items()}
    return {"error_type": value["error_type"] if _text(value["error_type"]) else None,
            "http_status": value["http_status"] if _int(value["http_status"]) else None,
            "request_id": value["request_id"] if _text(value["request_id"]) else None,
            "utc": value["utc"] if isinstance(value["utc"], str) and _UTC.fullmatch(value["utc"]) else None}


def capture_facts(capture):
    """The cited-run facts of one run's capture directory (CAPTURE = STORE/captures/<run_id>): the SHA-256 of its
    run-status.json and of driver/transcript.ndjson (null when absent), what its record shows (recorded_cause), how
    its session ended (classify_session) and the session's own start and end (run-status.json, written on the runner:
    session_started_utc and session_ended_utc; null when absent or malformed). An outage evidence record carries
    exactly these as its cited_run claim; wherever the capture can be read (merge, analyze.py, and the resolver
    through stage1_inputs.py), the claim must equal them, or the stage is refused."""
    status_raw = _regular_bytes(os.path.join(capture, "run-status.json"))
    transcript = os.path.join(capture, "driver", "transcript.ndjson")
    transcript_raw = _regular_bytes(transcript)
    status = None
    if status_raw is not None:
        try:
            status = json.loads(status_raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            status = "malformed"

    def when(key):
        value = status.get(key) if isinstance(status, dict) else None
        return value if isinstance(value, str) and _UTC.fullmatch(value) else None
    return {"run_status_sha256": hashlib.sha256(status_raw).hexdigest() if status_raw is not None else None,
            "transcript_sha256": hashlib.sha256(transcript_raw).hexdigest() if transcript_raw is not None else None,
            "recorded_cause": recorded_cause(status),
            "session_end": classify_session(transcript) if transcript_raw is not None else None,
            "session_started_utc": when("session_started_utc"), "session_ended_utc": when("session_ended_utc"),
            # A6.10 (1.5): the session's actual terminal error, which the run's error must be.
            "terminal_error": terminal_error(transcript) if transcript_raw is not None else None}


def claim_problem(record, facts):
    """Where the cited run's capture is available (facts: capture_facts of it), why the record's cited_run claim
    differs from it, or None. A record that makes no claim (not an object, or cited_run not an object) claims nothing
    here; the verifier refuses it (A6.11) when it names a run."""
    claim = record.get("cited_run") if isinstance(record, dict) else None
    if not isinstance(claim, dict):
        return None
    differ = [k for k in CITED_RUN_KEYS if not same(claim.get(k, "?"), facts.get(k))] \
        + sorted(set(claim) - set(CITED_RUN_KEYS))
    if differ:
        return (f"the outage evidence's claim about its cited run {record.get('run_id')} does not match the run's "
                f"capture ({', '.join(differ)} differ)")
    return None


class EvidenceError(ValueError):
    """The evidence does not make the block replacement-eligible."""


class EvidenceRefused(EvidenceError):
    """A6.11 (breaker 5, F4; GPT round 4 on design choice 9): a record that is malformed, or contradicts itself or a
    source it is bound to (the block log, its cited run's claim, its own raw incident, its dispatch's GitHub record,
    the listing, its signed fetch), or whose attestation a verifier rejects. Never a verdict: every reader refuses it,
    so editing evidence can never make a block `not_replaced not_eligible`. A plain EvidenceError stays the reason an
    internally consistent record is not eligible (its facts do not qualify, or, in part A, no verifier exists)."""


class EvidenceUnreadable(EvidenceRefused):
    """The evidence (or its raw incident JSON) cannot be read one way only: not JSON, a repeated key, an integer
    longer than MAX_INT_DIGITS digits, a non-finite number, or nesting deeper than the parser allows (A6.9, B6)."""


MAX_INT_DIGITS = 32  # far beyond any ID, status or count the record holds; a longer one is never read


def _utc(value, what):
    if not isinstance(value, str) or not _UTC.fullmatch(value):
        raise EvidenceRefused(f"{what} is not YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        raise EvidenceRefused(f"{what} is not a real instant") from None


def _status_time(value, what):
    """A status-page timestamp (ISO 8601 with an offset or Z), as a UTC instant floored to the whole second: the
    pages give milliseconds (e.g. 2026-11-27T10:34:01.796Z), the evidence and the block log whole seconds."""
    if not isinstance(value, str):
        raise EvidenceRefused(f"the status page's {what} is missing")
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise EvidenceRefused(f"the status page's {what} is not an ISO 8601 time") from None
    if parsed.tzinfo is None:
        raise EvidenceRefused(f"the status page's {what} has no time zone")
    try:
        return parsed.astimezone(datetime.timezone.utc).replace(microsecond=0)
    except (OverflowError, ValueError):
        # A6.11 (breaker 5, F6): a time with no UTC instant (9999-12-31T23:59:59-01:00) cannot be read one way, and
        # never escapes as an OverflowError: every reader refuses it (a deployment's created_at too).
        raise EvidenceUnreadable(f"the status page's {what} is unreadable: out of range") from None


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
            raise EvidenceUnreadable(f"{what} is unreadable: not UTF-8") from None
    if not isinstance(data, str):
        raise EvidenceUnreadable(f"{what} is unreadable: not text")
    try:
        value = json.loads(data, object_pairs_hook=_no_duplicates, parse_int=_parse_int, parse_float=_parse_float,
                           parse_constant=_no_constant)
    except EvidenceUnreadable as exc:
        raise EvidenceUnreadable(f"{what} is unreadable: {exc}") from None
    except (ValueError, RecursionError):
        raise EvidenceUnreadable(f"{what} is unreadable: not JSON (or nested too deeply to read)") from None
    try:
        # A6.11 (breaker 5, F6): text that is not encodable as UTF-8 (a lone surrogate, raw or as a \ud800 escape)
        # never reaches a reader, where hashing or printing it would raise UnicodeEncodeError.
        data.encode("utf-8")
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (UnicodeEncodeError, RecursionError):
        raise EvidenceUnreadable(f"{what} is unreadable: not encodable as UTF-8 (a lone surrogate)") from None
    return value


def load_by_block(path):
    """A6.11 (breaker 5, note b): the {block: record} outage evidence file of the gate, block-events, merge, the
    resolver and analyze.py, read by the one reader (load); a file that is not a JSON object is unreadable, refused by
    every one of them alike (never read as no evidence)."""
    data = load(path)
    if not isinstance(data, dict):
        raise EvidenceUnreadable("the outage evidence is unreadable: not a JSON object {block: record}")
    return data


def load(path, what="the outage evidence"):
    """loads() of a file's bytes. OSError (no such file) propagates."""
    with open(path, "rb") as handle:
        return loads(handle.read(), what)


def same(a, b):
    """A6.11 (breaker 5, F1): type-strict equality, for every value rebuilt from a source or recorded that is compared
    with one supplied: the canonical JSON of both (sorted keys), so 1 is never True, 0 never False and 529.0 never
    529, as Python's == would have them (a results entry `"recorded": 1` read as recorded by ==, and as not recorded
    by the resolver's `is True`). Values that are not JSON are never the same."""
    try:
        return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    except (TypeError, ValueError):
        return False


def _int(value):
    return type(value) is int  # never a boolean (True == 1) or a float (529.0 == 529)


def _text(value):
    return isinstance(value, str) and value.strip() != ""


def check_readable(record):
    """A6.10 (GPT round 4, 1.1): raise EvidenceUnreadable when the record's raw incident JSON cannot be read one way
    only (loads: a repeated key, malformed JSON, an integer of more than MAX_INT_DIGITS digits, NaN or Infinity,
    nesting too deep). verify runs it before any other check, so an unreadable incident is never one more reason a
    block is not eligible: every reader refuses it (schedule.eligibility_problem lets it through as a refusal)."""
    inc = record.get("incident") if isinstance(record, dict) else None
    raw = inc.get("raw_json") if isinstance(inc, dict) else None
    if isinstance(raw, str):
        loads(raw, "the incident's raw JSON")


def verify(record, block, attempt):
    """None when `record` makes `block`, whose attempt the block log shows as `attempt` (schedule.block_attempt:
    {"state", "cause", "start_utc", "end_utc"}), replacement-eligible; raises EvidenceError otherwise, and
    EvidenceUnreadable (a refusal, never a verdict) for a record whose raw incident JSON is unreadable (A6.10).
    A6.11 (breaker 5, F4): a record that is malformed, or contradicts itself or a source it is bound to, raises
    EvidenceRefused, whatever else is true of it. Only a record with no contradiction is found not eligible: every
    consistency check runs before the first reason it is not eligible is raised (`ineligible`)."""
    check_readable(record)  # A6.10 (1.1): first, whatever else is wrong with the record
    # The cause decides: in a block log only a `cancelled` or `not_started` entry takes external_outage. (The log
    # decides here, before the record is read: the record cannot choose it.)
    if not isinstance(attempt, dict) or attempt.get("cause") != ELIGIBLE_CAUSE:
        cause = attempt.get("cause") if isinstance(attempt, dict) else None
        raise EvidenceError(f"block {block} closed with {cause!r}: only a block cancelled or kept from starting by a "
                            "verified external_outage is replaceable")
    if not isinstance(record, dict) or sorted(record) != sorted(KEYS):
        raise EvidenceRefused(f"the evidence keys are not {list(KEYS)}")
    if record["kind"] != KIND or not _int(record["schema_version"]) or record["schema_version"] != SCHEMA_VERSION:
        raise EvidenceRefused(f"the evidence is not an outage evidence record of schema {SCHEMA_VERSION}")
    if record["block"] != block:  # callers name the block, a string
        raise EvidenceRefused(f"the evidence is not for block {block}")
    if block.endswith("-R"):  # the schedule's fact, not the record's: a replacement block is never itself replaced
        raise EvidenceError(f"block {block} is a replacement: only an original block is replaced")
    ineligible = []  # A6.11 (F4): why a consistent record is not eligible, raised once no contradiction is found
    err, inc, win = record["run_error"], record["incident"], record["window"]
    for value, keys, what in ((err, ERROR_KEYS, "run_error"), (inc, INCIDENT_KEYS, "incident"),
                              (win, WINDOW_KEYS, "window")):
        if value is None and what == "incident":
            continue
        if not isinstance(value, dict) or sorted(value) != sorted(keys):
            raise EvidenceRefused(f"the evidence's {what} keys are not {list(keys)}")
    if inc is None:
        # A6.9 (B3a): "no matching incident" is a record whose incident is null: not eligible. (A missing record is no
        # verdict at all: schedule.check_replacement_verdicts refuses it.) It cites no fetch either.
        ineligible.append("the evidence names no matching status-page incident")
        if record["provenance"] is not None:
            raise EvidenceRefused("the evidence names no incident, so it has no fetch of one (its provenance is not "
                                  "null)")
    source = err["source"]
    if not isinstance(source, str) or source not in PROVIDER_FOR_SOURCE:
        raise EvidenceRefused("the run's error has an unknown source")
    run_id = record["run_id"]
    if attempt["state"] == "not_started":
        # A block that never started has no run, and the CLI never ran: only a GitHub outage can be its cause.
        if run_id is not None or source != "github":
            raise EvidenceRefused(f"block {block} never started: its evidence has run_id null and a GitHub source")
    elif not (isinstance(run_id, str) and _RUN_ID.fullmatch(run_id)):
        raise EvidenceRefused(f"block {block} started: its evidence names the run whose error it cites")
    cited = record["cited_run"]
    if run_id is None:
        if cited is not None:
            raise EvidenceRefused(f"block {block}'s evidence names no run, so it claims nothing about one")
    else:
        _claim_shape(cited)
    if attempt["state"] != "not_started" and record["dispatch"] is not None:
        raise EvidenceRefused(f"block {block} started: the dispatch record belongs to a block that never started")
    status = err["http_status"]
    if not _text(err["error_type"]) or not (status is None or _int(status)):
        # A6.11 (F4): a field of the wrong type is a malformed record, refused; a well-formed error that is not an
        # outage is a fact, not eligible.
        raise EvidenceRefused("the run's error type is not a string, or its HTTP status not null or an integer")
    if err["error_type"] not in OUTAGE_ERROR_TYPES[source] or (status is not None and status not in OUTAGE_HTTP_STATUS):
        ineligible.append("the run's error is not an outage-type error (a rate or usage limit, a timeout, a generic "
                          "or an unknown error is never an outage)")
    if err["request_id"] is not None and not _text(err["request_id"]):
        raise EvidenceRefused("the run's request ID is not null or a non-blank string")
    error_at = _utc(err["utc"], "the run's error time")
    # A6.7 (finding 2a): the window is the block attempt the block log records, not one the evidence chooses.
    if not (same(win["start_utc"], attempt.get("start_utc")) and same(win["end_utc"], attempt.get("end_utc"))):
        raise EvidenceRefused(f"the window is not block {block}'s attempt in the block log "
                              f"({attempt.get('start_utc')} to {attempt.get('end_utc')})")
    begin, end = _utc(win["start_utc"], "the window's start"), _utc(win["end_utc"], "the window's end")
    if not begin <= error_at <= end:
        raise EvidenceRefused("the run's error is not inside the block attempt")
    if run_id is not None:
        _cited_run_shows_the_error(cited, source, error_at, err, ineligible)
    if attempt["state"] == "not_started":
        _dispatch_shows_the_error(record["dispatch"], block, err, error_at, attempt)
    if inc is not None:
        _incident_shows_the_error(record, inc, source, error_at, attempt, ineligible)
    if ineligible:
        raise EvidenceError(ineligible[0])


def _incident_shows_the_error(record, inc, source, error_at, attempt, ineligible):
    """The cited incident: its fields are its own raw JSON's (refused otherwise), fetched as its provenance shows and
    attested (G2); its provider, component and interval decide whether it is the run's outage (not eligible
    otherwise)."""
    provider = inc["provider"]
    if not isinstance(provider, str) or provider not in STATUS_HOSTS:
        raise EvidenceRefused("the incident's provider is not one the record knows")
    if provider != PROVIDER_FOR_SOURCE[source]:
        ineligible.append("the incident's provider does not match the run's error source")
    if not _text(inc["component"]):
        raise EvidenceRefused("the incident's component is not a non-blank string")
    if inc["component"] not in RELEVANT_COMPONENTS[provider]:
        ineligible.append("the incident's component is not one the run depends on")
    if not isinstance(inc["raw_json"], str):
        raise EvidenceRefused("the incident's raw JSON is not the fetched text")
    raw = loads(inc["raw_json"], "the incident's raw JSON")
    incident = raw.get("incident") if isinstance(raw, dict) else None
    if not isinstance(incident, dict) or not _text(inc["incident_id"]) or incident.get("id") != inc["incident_id"]:
        raise EvidenceRefused("the raw JSON is not the cited incident")
    components = incident.get("components")
    if not isinstance(components, list) or inc["component"] not in [c.get("name") for c in components
                                                                    if isinstance(c, dict)]:
        raise EvidenceRefused("the raw incident does not list the cited component")
    started = _status_time(incident.get("started_at"), "started_at")
    if _utc(inc["started_utc"], "the incident's start") != started:
        raise EvidenceRefused("the cited start is not the raw incident's started_at (to the second)")
    resolved = incident.get("resolved_at")
    resolved = None if resolved is None else _status_time(resolved, "resolved_at")
    cited_end = None if inc["resolved_utc"] is None else _utc(inc["resolved_utc"], "the incident's end")
    if cited_end != resolved:
        raise EvidenceRefused("the cited end is not the raw incident's resolved_at (to the second)")
    # A6.7 (finding 2b): the error itself falls inside the incident (which then overlaps the attempt).
    if error_at < started or (resolved is not None and error_at > resolved):
        ineligible.append("the run's error is not inside the incident")
    # A6.9 (G2): where the incident JSON came from, as a signed fetch shows it; then its attestation. A6.11 (F4): in
    # part A no verifier exists, so the record is not eligible (UNVERIFIED_ATTESTATION); a verification that ran and
    # failed refuses it (part B).
    _provenance_shows_the_fetch(record["provenance"], inc, provider, attempt)
    problem = attestation_problem(record["provenance"])
    if problem == UNVERIFIED_ATTESTATION:
        ineligible.append(problem)
    elif problem:
        raise EvidenceRefused(f"the attestation failed verification: {problem}")


def _claim_shape(cited):
    if not isinstance(cited, dict) or sorted(cited) != sorted(CITED_RUN_KEYS):
        raise EvidenceRefused(f"the evidence's cited_run claim keys are not {list(CITED_RUN_KEYS)}")
    for key in ("run_status_sha256", "transcript_sha256"):
        if cited[key] is not None and not (isinstance(cited[key], str) and _SHA256.fullmatch(cited[key])):
            raise EvidenceRefused(f"the cited run's {key} is not null or a SHA-256")
    if cited["recorded_cause"] not in RECORDED_CAUSES or cited["session_end"] not in SESSION_ENDS:
        raise EvidenceRefused("the cited run's recorded cause or session end is not one capture_facts gives")
    for key in ("session_started_utc", "session_ended_utc"):
        if cited[key] is not None:
            _utc(cited[key], f"the cited run's {key}")
    te = cited["terminal_error"]
    if te is not None and (not isinstance(te, dict) or sorted(te) != sorted(TERMINAL_ERROR_KEYS)
                           or not (te["error_type"] is None or _text(te["error_type"]))
                           or not (te["http_status"] is None or _int(te["http_status"]))
                           or not (te["request_id"] is None or _text(te["request_id"]))
                           or not (te["utc"] is None or (isinstance(te["utc"], str) and _UTC.fullmatch(te["utc"])))):
        raise EvidenceRefused(f"the cited run's terminal_error is not null or an object of {list(TERMINAL_ERROR_KEYS)}")


def _cited_run_shows_the_error(cited, source, error_at, err, ineligible):
    """A6.9 (B1, G4, B2): the cited run's own record and transcript show the error the evidence cites, by the claim
    the record carries (checked against the capture wherever it can be read: claim_problem). A run with no record is
    a runner loss, and a GitHub source for a run that started cannot be shown yet: neither is eligible. A6.11 (F4): a
    claim that contradicts the run's error (outside its session, or not its terminal error) is refused; the reasons
    a consistent claim is not eligible go to `ineligible`."""
    if cited["recorded_cause"] == "no_record":
        ineligible.append("its cited run has no record of its own (a runner loss): never replaced")
    elif source == "github":
        # A6.9 (B2): no field the harness records today shows a GitHub-caused failure of a run: run-status.json,
        # export-checks.json, driver-result.json and the transcript describe the session and the launcher, and a run
        # GitHub cut leaves no record at all (a runner loss). Not eligible until part B adds such a field
        # (GITHUB_RUN_FAILURE_FIELD) and its check here.
        ineligible.append("a GitHub-sourced outage of a block that started is not eligible: no field the harness "
                          f"records shows a GitHub-caused failure of its run (part B: {GITHUB_RUN_FAILURE_FIELD})")
    elif cited["recorded_cause"] != "provider_error":
        # The provider error run_status.py records when a session ends on one, and a transcript that ended on an
        # outage-type error: exactly when the block runner cancels with external_outage (stage1_dispatch.after_run).
        ineligible.append(f"its cited run's own record shows {cited['recorded_cause']}, not the provider error a "
                          "session that ended on an outage records")
    elif cited["session_end"] != "external_outage":
        ineligible.append(f"its cited run's transcript shows {cited['session_end'] or 'no session-ending error'}, "
                          "not a session that ended on an outage-type error")
    elif cited["run_status_sha256"] is None or cited["transcript_sha256"] is None:
        ineligible.append("its cited run's claim names no run status or no transcript")
    if source != "cli":
        return
    # The run's own session times, written on the runner (never the block log's, which the operator writes).
    if cited["session_started_utc"] is None or cited["session_ended_utc"] is None:
        ineligible.append("its cited run's own record gives no session start and end to bind the error to")
    elif not _utc(cited["session_started_utc"], "session start") <= error_at <= \
            _utc(cited["session_ended_utc"], "session end"):
        raise EvidenceRefused("the run's error is not inside its cited run's own session (the run's recorded times)")
    # A6.10 (GPT round 4, 1.5): the run's error is the session's actual terminal error, as its capture shows it
    # (the claim, checked against the capture wherever it can be read), never only a time inside the session.
    te = cited["terminal_error"]
    if te is None or te["error_type"] is None or te["http_status"] is None or te["utc"] is None:
        ineligible.append("its cited run's capture does not establish the actual terminal error (its type, HTTP "
                          "status and time), so the run's error cannot be bound to it (part B: the transcript's "
                          f"terminal error event carries {sorted(TERMINAL_ERROR_FIELDS.values())})")
    elif not same([err["error_type"], err["http_status"], err["request_id"], err["utc"]],
                  [te["error_type"], te["http_status"], te["request_id"], te["utc"]]):
        raise EvidenceRefused("the run's error is not its cited run's actual terminal error (its type, HTTP status, "
                              "request ID and time, as the capture shows them)")


def _provenance_shows_the_fetch(provenance, inc, provider, attempt):
    """A6.9 (G2): everything about the signed fetch that can be checked offline. The request is the official
    per-incident API URL on an allowed status host of the provider, naming the cited incident; the archived response
    is the raw JSON the record carries (its SHA-256); it was fetched after the block attempt closed and no later than
    the block's verdict entry (when the log has one); and the attestation reference names a bundle, the workflow run
    that produced it, and that workflow's path and commit."""
    if provenance is None:
        raise EvidenceRefused("the evidence has no provenance: the incident JSON must come from a signed fetch by part "
                            "B's gated job (A6.9, G2); page.url inside the JSON proves nothing")
    if not isinstance(provenance, dict) or sorted(provenance) != sorted(PROVENANCE_KEYS):
        raise EvidenceRefused(f"the evidence's provenance keys are not {list(PROVENANCE_KEYS)}")
    url = provenance["request_url"]
    try:
        parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
        port = parts.port if parts else None
    except ValueError:
        parts = port = None
    incident_id = inc["incident_id"]
    if parts is None or parts.scheme != "https" or port is not None or parts.username or parts.password \
            or parts.query or parts.fragment or parts.hostname not in STATUS_HOSTS[provider] \
            or parts.netloc != parts.hostname:
        raise EvidenceRefused("the fetch's request URL is not on an allowed official status host of the provider")
    if not _INCIDENT_ID.fullmatch(incident_id) or parts.path != INCIDENT_API_PATH.format(incident_id):
        raise EvidenceRefused("the fetch's request URL is not the official per-incident API URL of the cited incident")
    fetched = _utc(provenance["fetched_utc"], "the fetch time")
    if attempt.get("end_utc") is None or fetched < _utc(attempt["end_utc"], "the attempt's end"):
        raise EvidenceRefused("the incident was fetched before the block attempt closed")
    if attempt.get("verdict_utc") is not None and fetched > _utc(attempt["verdict_utc"], "the verdict's time"):
        raise EvidenceRefused("the incident was fetched after the block's replacement verdict was logged")
    digest = provenance["response_sha256"]
    if not (isinstance(digest, str) and _SHA256.fullmatch(digest)) \
            or hashlib.sha256(inc["raw_json"].encode("utf-8")).hexdigest() != digest:
        raise EvidenceRefused("the archived response's SHA-256 is not the SHA-256 of the raw JSON the record carries")
    att = provenance["attestation"]
    if not isinstance(att, dict) or sorted(att) != sorted(ATTESTATION_KEYS):
        raise EvidenceRefused(f"the attestation reference keys are not {list(ATTESTATION_KEYS)}")
    if not (isinstance(att["bundle_sha256"], str) and _SHA256.fullmatch(att["bundle_sha256"])):
        raise EvidenceRefused("the attestation bundle's digest is not a SHA-256")
    if not (_int(att["workflow_run_id"]) and att["workflow_run_id"] > 0):
        raise EvidenceRefused("the attestation's workflow run ID is not a positive integer")
    if not (isinstance(att["workflow_path"], str) and _WORKFLOW_PATH.fullmatch(att["workflow_path"])) \
            or not (isinstance(att["workflow_commit"], str) and _HEX40.fullmatch(att["workflow_commit"])):
        raise EvidenceRefused("the attestation does not name a workflow path and a 40-hex commit")


# ------------------------------------------------------------------ where part B's attestation check plugs in
#
# A6.9 (G2): part A cannot verify a GitHub artifact attestation (a Sigstore bundle) offline without the bundle and
# its trust root. Part B plugs its verification in here: attestation_problem must verify the bundle whose digest the
# provenance names against the archived response (response_sha256) and the FROZEN workflow path and commit, and
# return None only then. Until it does, every attestation is unverified, so every evidence record is not eligible:
# a block closed by an external outage still gets its computed verdict, and that verdict is not_eligible.
#
# _ATTESTATION_VERIFIER is a test-only hook. No production module and no command-line path sets it: nothing in the
# harness or the Phase 3.3 tools assigns it, no flag or environment variable reaches it, and only the test fixtures
# (live/a6_fixtures.py, which no production module imports) set it, to accept their own synthetic bundle only. A test
# pins all three (test_stage1_a69.G2ProvenanceTests).
_ATTESTATION_VERIFIER = None
UNVERIFIED_ATTESTATION = ("the incident's attestation is unverified: part B verifies it against the frozen workflow "
                          "path and commit (A6.9, G2), so no outage evidence is eligible before part B")


def attestation_problem(provenance):
    """Why the attestation of a fetch (a provenance section that passed _provenance_shows_the_fetch) does not make
    the archived incident JSON the official one, or None when it does. A6.11 (breaker 5, F4): UNVERIFIED_ATTESTATION
    when no verifier exists (part A: the record is not eligible); any other reason is a verification that ran and
    failed (part B: the record is refused, never a verdict). Part A: always UNVERIFIED_ATTESTATION. Part B's
    attestation covers the whole evidence record, not only the raw incident JSON."""
    verifier = _ATTESTATION_VERIFIER
    if verifier is None:
        return UNVERIFIED_ATTESTATION
    return verifier(provenance)


def _dispatch_shows_the_error(dispatch, block, err, error_at, attempt):
    """A6.9 (B2): a block that never started is bound to its dispatch's own GitHub record: the workflow run and its
    deployment in the block's environment, run attempt 1, and GitHub's failure, which is the error the evidence cites,
    at a time inside the dispatch's own interval (GitHub's times, never the block log's, which the operator writes),
    after the block became due."""
    if not isinstance(dispatch, dict) or sorted(dispatch) != sorted(DISPATCH_KEYS):
        raise EvidenceRefused(f"block {block} never started: its evidence needs the dispatch's own GitHub record "
                            f"({list(DISPATCH_KEYS)})")
    if dispatch["environment"] != STAGE1_ENV_PREFIX + block:
        raise EvidenceRefused(f"the dispatch record is not block {block}'s environment")
    for key in ("deployment_id", "workflow_run_id"):
        if not (_int(dispatch[key]) and dispatch[key] > 0):
            raise EvidenceRefused(f"the dispatch record's {key} is not a positive integer")
    if not (_int(dispatch["run_attempt"]) and dispatch["run_attempt"] == 1):
        raise EvidenceRefused("the dispatch record is not the workflow run's first attempt (run_attempt 1)")
    if dispatch["failure_type"] != err["error_type"] or dispatch["failure_utc"] != err["utc"]:
        raise EvidenceRefused("the cited error is not the dispatch record's own failure (its type and time)")
    created = _utc(dispatch["created_utc"], "the dispatch's creation")
    completed = _utc(dispatch["completed_utc"], "the dispatch's completion")
    if not created <= error_at <= completed:
        raise EvidenceRefused("the error is not inside the dispatch's own interval (GitHub's times)")
    if created < _utc(attempt.get("start_utc"), "the attempt's start"):
        raise EvidenceRefused("the dispatch was created before its block became due in the block log")


def eligible(record, block, attempt):
    """True when verify accepts the record, False when it finds it not eligible. A6.10 (GPT round 4, 1.1, the audit):
    an unreadable record raises EvidenceUnreadable, as it does from verify; it is never just False."""
    try:
        verify(record, block, attempt)
    except EvidenceRefused:  # A6.11: unreadable, malformed or contradicting: refused, never just False
        raise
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
    except EvidenceRefused as exc:
        # The raw incident JSON unreadable (B6), or, A6.11 (F4), a record malformed or contradicting itself or a source
        # it is bound to: exit 2, never NOT ELIGIBLE and never a traceback.
        print(f"outage evidence: {'unreadable' if isinstance(exc, EvidenceUnreadable) else 'refused'}: {exc}")
        return 2
    except EvidenceError as exc:
        print(f"outage evidence: NOT ELIGIBLE: {exc}")
        return 1
    print(f"outage evidence: block {args.block} is replacement-eligible")
    return 0


if __name__ == "__main__":
    sys.exit(main())
