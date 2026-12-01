"""Synthetic outage evidence for the A6 tests (STAGE1-RECORD.md section 12). Not a test module; invented incidents
with the Statuspage v2 shape, no real incident and nothing fetched. As on the real pages, the raw times carry
milliseconds (A6.7, finding 1); the cited times are whole seconds."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "phase-3.2", "harness"))
import schedule  # noqa: E402

INCIDENT_START = "2026-12-01T09:30:00Z"
INCIDENT_END = "2026-12-01T12:00:00Z"
ERROR_AT = "2026-12-01T10:05:00Z"
START_MS, END_MS = ".796", ".312"  # non-zero milliseconds, as status pages give them
# A transcript whose session ended on an outage-type error (an overload after its retries), as the CLI writes it.
OUTAGE_TRANSCRIPT = "".join(json.dumps(e) + "\n" for e in (
    {"type": "system", "subtype": "init"}, {"type": "assistant", "message": {"content": []}},
    {"type": "system", "subtype": "api_retry", "error": "overloaded"},
    {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "API Error: 529 Overloaded"}))
# What run_status.py records when a session ends on a provider error: the cited run's own record (A6.7, finding 2c).
PROVIDER_REASON = "session ended with a provider/API error (infrastructure failure; see export-checks.json errors)"


def raw_incident(incident_id="inc-test-0001", component="Claude API (api.anthropic.com)",
                 page="https://status.anthropic.com", started=INCIDENT_START, resolved=INCIDENT_END,
                 start_ms=START_MS, end_ms=END_MS, **over):
    incident = {"id": incident_id, "name": "Elevated errors (synthetic)", "status": "resolved",
                "started_at": started.replace("Z", start_ms + "Z"),
                "resolved_at": None if resolved is None else resolved.replace("Z", end_ms + "Z"),
                "components": [{"id": "c1", "name": component, "status": "operational"}]}
    incident.update(over)
    return json.dumps({"page": {"id": "p1", "name": "Status", "url": page}, "incident": incident})


def evidence(block, run_id="r-0123456789", error_type="overloaded_error", http_status=529, source="cli",
             provider="anthropic", component="Claude API (api.anthropic.com)", error_at=ERROR_AT,
             window=("2026-12-01T10:00:00Z", "2026-12-01T10:20:00Z"), started=INCIDENT_START,
             resolved=INCIDENT_END, raw=None, incident_id="inc-test-0001"):
    """A valid outage evidence record for `block` (with the defaults)."""
    page = "https://status.anthropic.com" if provider == "anthropic" else "https://www.githubstatus.com"
    return {"kind": "aqd-phase-3.3-outage-evidence", "schema_version": 1, "block": block, "run_id": run_id,
            "run_error": {"source": source, "error_type": error_type, "http_status": http_status,
                          "request_id": "req_synthetic_1", "utc": error_at},
            "incident": {"provider": provider, "incident_id": incident_id, "component": component,
                         "started_utc": started, "resolved_utc": resolved,
                         "raw_json": raw if raw is not None else raw_incident(incident_id, component, page, started,
                                                                              resolved)},
            "window": {"start_utc": window[0], "end_utc": window[1]}}


def github_evidence(block, run_id=None, **kw):
    """A valid record for a block a GitHub Actions outage kept from reaching its run (run_id null), or that cut the
    run it names."""
    return evidence(block, run_id=run_id, source="github", provider="github", error_type="actions_service_unavailable",
                    http_status=503, component="Actions", **kw)


def attempt(state="cancelled", start="2026-12-01T10:00:00Z", end="2026-12-01T10:20:00Z"):
    """A block attempt as schedule.block_attempt reads it from a log, matching evidence()'s default window."""
    return {"state": state, "cause": "external_outage", "start_utc": start, "end_utc": end}


def for_attempt(log, block, run_id=None, **kw):
    """Evidence bound to `block`'s attempt in the parsed block log (A6.7): the window is the attempt's interval and
    the error its first second; a block that never started gets a GitHub record with no run."""
    att = schedule.block_attempt(log, block)
    window = (att["start_utc"], att["end_utc"])
    if att["state"] == "not_started":
        return github_evidence(block, window=window, error_at=window[0], **kw)
    return evidence(block, run_id=run_id, window=window, error_at=window[0], **kw)
