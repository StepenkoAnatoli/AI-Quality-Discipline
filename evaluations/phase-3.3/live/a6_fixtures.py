"""Synthetic outage evidence for the A6 tests (STAGE1-RECORD.md section 12). Not a test module; invented incidents
with the Statuspage v2 shape, no real incident and nothing fetched."""
import json

INCIDENT_START = "2026-12-01T09:30:00Z"
INCIDENT_END = "2026-12-01T12:00:00Z"
ERROR_AT = "2026-12-01T10:05:00Z"


def raw_incident(incident_id="inc-test-0001", component="Claude API (api.anthropic.com)",
                 page="https://status.anthropic.com", started=INCIDENT_START, resolved=INCIDENT_END, **over):
    incident = {"id": incident_id, "name": "Elevated errors (synthetic)", "status": "resolved",
                "started_at": started.replace("Z", ".000Z"),
                "resolved_at": None if resolved is None else resolved.replace("Z", ".000Z"),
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


def github_evidence(block):
    """A valid record for a block a GitHub Actions outage kept from reaching its run (run_id null)."""
    return evidence(block, run_id=None, source="github", provider="github", error_type="actions_service_unavailable",
                    http_status=503, component="Actions")
