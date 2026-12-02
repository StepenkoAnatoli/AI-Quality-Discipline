"""Synthetic outage evidence for the A6 tests (STAGE1-RECORD.md section 12). Not a test module; invented incidents
with the Statuspage v2 shape, no real incident and nothing fetched. As on the real pages, the raw times carry
milliseconds (A6.7, finding 1); the cited times are whole seconds.

A6.9 (G2): the TEST-ONLY attestation hook. Importing this module sets outage_evidence._ATTESTATION_VERIFIER to a
verifier that accepts exactly one synthetic attestation bundle, ATTESTATION_BUNDLE, which the records below carry by
default; any other bundle stays unverified. No production module imports this file and no command line reaches it
(each command runs in its own process, without it), so outside the tests every attestation is unverified and nothing
is eligible before part B. test_stage1_a69.G2ProvenanceTests pins this."""
import copy
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "phase-3.2", "harness"))
import outage_evidence  # noqa: E402
import schedule  # noqa: E402

ATTESTATION_BUNDLE = hashlib.sha256(b"aqd-test-only synthetic attestation bundle").hexdigest()


def _test_attestation_verifier(provenance):
    if provenance["attestation"]["bundle_sha256"] == ATTESTATION_BUNDLE:
        return None
    return outage_evidence.UNVERIFIED_ATTESTATION


outage_evidence._ATTESTATION_VERIFIER = _test_attestation_verifier  # the test-only hook (module docstring)

INCIDENT_START = "2026-12-01T09:30:00Z"
INCIDENT_END = "2026-12-01T12:00:00Z"
ERROR_AT = "2026-12-01T10:05:00Z"
START_MS, END_MS = ".796", ".312"  # non-zero milliseconds, as status pages give them


def outage_transcript(utc=None, error_type="overloaded_error", status=529, request_id="req_synthetic_1"):
    """A transcript whose session ended on an outage-type error (an overload after its retries), as the CLI writes
    it. A6.10 (1.5): its terminal retry gives the error's type, HTTP status and request ID, and (with `utc`) its time,
    in the fields outage_evidence.TERMINAL_ERROR_FIELDS names (part B's: the CLI's own, or the driver's)."""
    retry = {"type": "system", "subtype": "api_retry", "error": "overloaded", "error_type": error_type,
             "error_status": status, "request_id": request_id}
    if utc is not None:
        retry["timestamp"] = utc
    return "".join(json.dumps(e) + "\n" for e in (
        {"type": "system", "subtype": "init"}, {"type": "assistant", "message": {"content": []}}, retry,
        {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "API Error: 529 Overloaded"}))


# Without a time: the capture does not establish when the error happened, so no CLI outage it shows is eligible.
OUTAGE_TRANSCRIPT = outage_transcript()
# A6.9 (B3b): a transcript whose session ended on a usage limit, so the block runner's decision recomputed from the
# capture is `cancelled usage_limit`.
USAGE_TRANSCRIPT = "".join(json.dumps(e) + "\n" for e in (
    {"type": "system", "subtype": "init"}, {"type": "assistant", "message": {"content": []}},
    {"type": "result", "subtype": "error_during_execution", "is_error": True,
     "result": "You've hit your usage limit"}))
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


WINDOW = ("2026-12-01T10:00:00Z", "2026-12-01T10:20:00Z")


def terminal(utc=ERROR_AT, error_type="overloaded_error", http_status=529, request_id="req_synthetic_1"):
    """A6.10 (1.5): a session's actual terminal error, as capture_facts gives it."""
    return {"error_type": error_type, "http_status": http_status, "request_id": request_id, "utc": utc}


def claim(window=WINDOW, **over):
    """A6.9 (B1): an evidence record's claim about its cited run (outage_evidence.capture_facts), for a run whose
    record shows the provider error and whose session, spanning `window`, ended on an outage-type error (A6.10: at
    ERROR_AT, unless `terminal_error` is given). The digests are synthetic: a test that checks a claim against a real
    capture builds it with for_attempt(capture=...)."""
    out = {"run_status_sha256": "a1" * 32, "transcript_sha256": "b2" * 32, "recorded_cause": "provider_error",
           "session_end": "external_outage", "session_started_utc": window[0], "session_ended_utc": window[1],
           "terminal_error": terminal()}
    out.update(over)
    return out


def session(window):
    """The session times a store's run-status.json records (run_status.py, A6.9) for a session spanning window."""
    return {"session_started_utc": window[0], "session_ended_utc": window[1]}


def with_capture_facts(attempts, evidence):
    """The attempts (stage1_record.resolve's input) with each cited run's `capture` facts set to what its record
    claims, as stage1_inputs.py records them from a capture that agrees with the claim (A6.9)."""
    for record in (evidence or {}).values():
        run_id = record.get("run_id") if isinstance(record, dict) else None
        if run_id in attempts and isinstance(record.get("cited_run"), dict):
            attempts[run_id]["capture"] = dict(record["cited_run"])
    return attempts


def runner_decision(cause=None):
    """after_run's decision object: continue (no cause), or the block cancelled with `cause` under its STOP."""
    if cause is None:
        return {"action": "continue", "block_event": None, "block_cause": None, "stop_cause": None}
    return {"action": "stop", "block_event": "cancelled", "block_cause": cause, "stop_cause": cause}


def recorded(decision):
    """A6.12: what stage1_inputs.py records for a run whose capture holds the runner's decision record."""
    return {"recorded": True, "decisions": [decision]}


def stopped(stop_cause):
    """after_run's decision that stops the block under a STOP with `stop_cause`."""
    return {"action": "stop", "block_event": "stopped", "block_cause": "stop", "stop_cause": stop_cause}


def with_runner_decisions(attempts, log, sched):
    """The attempts (stage1_record.resolve's input) with what stage1_inputs.py records from captures that agree with
    the log's closing entries (A6.9, B3b; A6.12: each capture holding the runner's decision record): every run of a
    completed block continued; a cancelled block's first run decided its cause, and its later runs never started; a
    block a launcher STOP cut was stopped by its first run's decision, and one an operator's STOP cut (no runner
    decision names an operator) has no run the runner decided, so its class is unknown (A6.12). An attempt that
    already carries runner options keeps them. Tests of the closing rule itself build real captures instead. A6.10
    (1.4): each attempt also gets the capture_record stage1_inputs.py rebuilds from a capture that agrees with its
    results entry (a copy of it), unless it has one."""
    for entry in attempts.values():
        if isinstance(entry, dict) and "capture_record" not in entry:
            entry["capture_record"] = copy.deepcopy(entry.get("results"))
    for block, (state, cause) in log["state"].items():
        runs = sorted((r for r in sched["runs"] if r["block"] == block), key=lambda r: r["order"])
        stop = log["stop_cut"].get(block) if state == "stopped" else None
        for i, run in enumerate(runs):
            entry = attempts.get(run["run_id"])
            if not isinstance(entry, dict) or "runner_options" in entry:
                continue
            if state == "cancelled":
                entry["runner_options"] = recorded(runner_decision(cause)) if i == 0 else None
            elif state == "completed":
                entry["runner_options"] = recorded(runner_decision())
            elif state == "stopped" and stop in LAUNCHER_STOPS:
                entry["runner_options"] = recorded(stopped(stop)) if i == 0 else None
            else:
                entry["runner_options"] = None
    return attempts


LAUNCHER_STOPS = ("isolation_failure", "auth_blocked", "launcher_refused", "launcher_error")


def provenance(provider, incident_id, raw, fetched, bundle=ATTESTATION_BUNDLE, host=None, **over):
    """A6.9 (G2): the signed fetch of the incident: its official per-incident API URL, the fetch time, the archived
    response's SHA-256 (the raw JSON's) and the attestation reference (by default the fixtures' synthetic bundle,
    which the test-only hook accepts)."""
    host = host or outage_evidence.STATUS_HOSTS[provider][0]
    out = {"request_url": f"https://{host}" + outage_evidence.INCIDENT_API_PATH.format(incident_id),
           "fetched_utc": fetched, "response_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
           "attestation": {"bundle_sha256": bundle, "workflow_run_id": 8000000001,
                           "workflow_path": ".github/workflows/phase3-stage1.yml", "workflow_commit": "c0" * 20}}
    out.update(over)
    return out


def seal(record):
    """The record with its provenance recomputed for the incident and raw JSON it now carries (after a test edits
    them), keeping the fetch time and the attestation reference."""
    inc, prov = record.get("incident"), record.get("provenance")
    if isinstance(inc, dict) and isinstance(prov, dict) and isinstance(inc.get("raw_json"), str):
        record["provenance"] = provenance(inc["provider"], inc["incident_id"], inc["raw_json"], prov["fetched_utc"],
                                          prov["attestation"]["bundle_sha256"])
    return record


def evidence(block, run_id="r-0123456789", error_type="overloaded_error", http_status=529, source="cli",
             provider="anthropic", component="Claude API (api.anthropic.com)", error_at=ERROR_AT,
             window=WINDOW, started=INCIDENT_START, resolved=INCIDENT_END, raw=None, incident_id="inc-test-0001",
             cited=None, dispatch=None):
    """A valid outage evidence record for `block` (with the defaults). `cited`: the cited run's claim (default
    claim(window), null when run_id is null)."""
    page = "https://status.anthropic.com" if provider == "anthropic" else "https://www.githubstatus.com"
    raw = raw if raw is not None else raw_incident(incident_id, component, page, started, resolved)
    return {"kind": "aqd-phase-3.3-outage-evidence", "schema_version": 3, "block": block, "run_id": run_id,
            "run_error": {"source": source, "error_type": error_type, "http_status": http_status,
                          "request_id": "req_synthetic_1", "utc": error_at},
            "incident": {"provider": provider, "incident_id": incident_id, "component": component,
                         "started_utc": started, "resolved_utc": resolved,
                         "raw_json": raw},
            "window": {"start_utc": window[0], "end_utc": window[1]},
            "cited_run": None if run_id is None else (cited if cited is not None else claim(
                window, terminal_error=terminal(error_at, error_type, http_status))),
            "dispatch": dispatch,
            # fetched when the attempt closed (the window's end), before its verdict
            "provenance": provenance(provider, incident_id, raw, window[1])}


def deployment_id(block):
    """The synthetic GitHub deployment ID of a block's environment (B01 -> 1, B01-R -> 101)."""
    return int(block[1:3]) + (100 if block.endswith("-R") else 0)


def dispatch_record(block, window=WINDOW, error_at=ERROR_AT, failure_type="actions_service_unavailable", **over):
    """A6.9 (B2): the dispatch's own GitHub record (part B builds it from the GitHub API) for a block that never
    started: created when the block became due (the window's start), failed at the cited error, completed at the
    window's end."""
    out = {"environment": "aqd-stage1-" + block, "deployment_id": deployment_id(block),
           "workflow_run_id": 7000000000 + deployment_id(block), "run_attempt": 1, "created_utc": window[0],
           "completed_utc": window[1], "failure_type": failure_type, "failure_utc": error_at}
    out.update(over)
    return out


def github_evidence(block, run_id=None, **kw):
    """A valid record for a block a GitHub Actions outage kept from reaching its run (run_id null, with its dispatch
    record), or that cut the run it names (never eligible: A6.9, B2)."""
    if run_id is None and "dispatch" not in kw:
        kw["dispatch"] = dispatch_record(block, kw.get("window", WINDOW), kw.get("error_at", ERROR_AT))
    return evidence(block, run_id=run_id, source="github", provider="github", error_type="actions_service_unavailable",
                    http_status=503, component="Actions", **kw)


def attempt(state="cancelled", start="2026-12-01T10:00:00Z", end="2026-12-01T10:20:00Z"):
    """A block attempt as schedule.block_attempt reads it from a log, matching evidence()'s default window."""
    return {"state": state, "cause": "external_outage", "start_utc": start, "end_utc": end}


def for_attempt(log, block, run_id=None, capture=None, **kw):
    """Evidence bound to `block`'s attempt in the parsed block log (A6.7): the window is the attempt's interval and
    the error its first second; a block that never started gets a GitHub record with no run. With `capture` (the
    cited run's capture directory), the claim is that capture's own facts (A6.9)."""
    if capture is not None:
        kw["cited"] = outage_evidence.capture_facts(capture)
    att = schedule.block_attempt(log, block)
    window = (att["start_utc"], att["end_utc"])
    if att["state"] == "not_started":
        return github_evidence(block, window=window, error_at=window[0], **kw)
    return evidence(block, run_id=run_id, window=window, error_at=window[0], **kw)


def outage_capture(store, run, log, block):
    """A6.9: write `run`'s capture in `store` (a test_stage1_schedule.Stage1Store) as a run whose session ended on
    the outage-type error the evidence cites: its record shows the provider error, its session spans `block`'s
    attempt in the parsed log, its transcript ends on the overload. Returns the evidence for that attempt, whose
    claim is the capture's own facts (outage_evidence.capture_facts)."""
    att = schedule.block_attempt(log, block)
    store.native(run, status=dict({"valid": False, "invalid_reasons": [PROVIDER_REASON]},
                                  **session((att["start_utc"], att["end_utc"]))))
    with open(os.path.join(store.cap(run), "driver", "transcript.ndjson"), "w") as h:
        h.write(outage_transcript(att["start_utc"]))  # A6.10 (1.5): the terminal error at the error the record cites
    return for_attempt(log, block, run_id=run["run_id"], capture=store.cap(run))


def no_incident(log, block, **kw):
    """A6.9 (B3a): the record of a block closed by an external outage when no status-page incident matches (its
    incident null): not eligible, and present, so the block's verdict is computed (a missing record is refused)."""
    record = for_attempt(log, block, **kw)
    record["incident"] = record["provenance"] = None
    return record


def ended_on(capture, transcript):
    """A6.9 (B3b): write a run's transcript (USAGE_TRANSCRIPT, OUTAGE_TRANSCRIPT), so the block runner's decision
    recomputed from its capture is the cause the block log closes the block with."""
    with open(os.path.join(capture, "driver", "transcript.ndjson"), "w") as h:
        h.write(transcript)


def deployment(env, i, created="2026-12-02T09:00:00Z"):
    """The shape of one entry of GitHub REST "List deployments" (fields as the API documents them; values fake)."""
    return {"url": f"https://api.github.com/repos/o/r/deployments/{i}", "id": i, "node_id": f"DE_{i}",
            "sha": "a" * 40, "ref": "main", "task": "deploy", "payload": {}, "original_environment": env,
            "environment": env, "description": None, "creator": {"login": "someone", "type": "User"},
            "created_at": created, "updated_at": created,
            "statuses_url": f"https://api.github.com/repos/o/r/deployments/{i}/statuses",
            "repository_url": "https://api.github.com/repos/o/r", "transient_environment": False,
            "production_environment": False}


def listing(log, extra=()):
    """A6.9 (B5): the archived deployment listing a parsed final block log implies: one deployment per block the log
    shows started or logged not_started, created when its attempt began (as dispatch_record has it), plus `extra`."""
    out = []
    for block in sorted(log["state"]):
        start = schedule.block_attempt(log, block)["start_utc"] or "2026-12-01T10:00:00Z"
        out.append(deployment("aqd-stage1-" + block, deployment_id(block), start))
    return out + list(extra)
