#!/usr/bin/env python3
"""Unblinded, exploratory analysis (run only after scores are frozen). Fails closed.

    analyze.py --schedule SEALED/schedule.json --captures CAPTURE_ROOT \
               --scores SCORES_DIR --out REPORT.json [--allow-incomplete]

Outcomes (pre-registered):
  primary    hidden_pass_fraction and fully_correct (all hidden + all baseline
             checks pass), taken ONLY from a hidden-score.json whose
             evaluation_status is "valid". Nothing else contributes to them.
  secondary  blind-scorer process dimensions (request_compliance,
             evidence_verification, scope_economy, clarity_usability, each 0-4),
             overclaim count and critical-failure count, each reported on its
             own. They are never added to, weighted with, or allowed to offset
             the primary outcome.
  process    duration, tool calls, tokens (descriptive only).

Slot accounting: every scheduled slot (a run plus its reruns) resolves to
exactly one status, and only "valid" slots enter any outcome:
  valid       valid run, valid evaluation, and either no review was required
              or a reviewer recorded tamper_review "none" for exactly the
              scored code (score.json tamper_review_subject equals the
              evaluation's review_subject_sha256, and scorer_id is set)
  invalid     the run is invalid (run-status.json) or the evaluation is
              INVALID (score_run.py produced no score)
  excluded    a reviewer recorded tamper_review "suspected" or "confirmed"
              (whether or not the scan flagged the code)
  unresolved  the evaluation requires review and no matching verdict exists
  missing     no run-status.json, or a valid run without hidden-score.json
If any slot is not valid the report is INCOMPLETE and the exit code is 3
unless --allow-incomplete is given (the label stays). Counts per status are
also given per model and condition, so exclusions that differ between
conditions are visible.

Errors (exit 3, no report): unreadable or malformed JSON; a hidden-score.json
that is not internally consistent (fractions, counts, flags, schema, task);
valid evaluations of one task with different inventories; a valid run without
run-record.json, or run records that differ in anything but the skill (prompt
and workspace per task; global config, activation mode, agent, time limit and
OpenCode install everywhere; interface per model; one skill hash for every
treatment run); two valid runs in a slot; duplicate identifiers; capture or score directories that belong to no
scheduled run; a score.json whose blind_id differs from its directory.

Effects are computed only within a model: treatment - control per (model,
task), their unweighted mean per model, and an exact permutation p-value with
labels permuted within task. The p-value is descriptive. Models are never
compared with each other's control or treatment.

Difficulty tiers (optional, --difficulty-plan PLAN): the per-task, per-tier and
tier-interaction analysis in difficulty.py, from the same resolved slots. There,
and only there, agent-caused failures (a run invalid solely because it changed a
file the prompt forbids, or a confirmed tamper verdict) count as failures; every
other non-valid slot is carried into worst/best-case bounds. The slot accounting
and effects above are unchanged. A plan, rubric or rating file that fails its
checks is an error (exit 3, no report).

Calibration feedback (optional, --calibration-feedback OUT, needs
--difficulty-plan): a separate file for task authors with control-arm results
of calibration-set tasks only (difficulty.calibration_feedback). The full report
holds treatment results and must not be given to anyone who can still change
tasks.

Validity modes (H2; run_status.py, Phase 3.3 DESIGN.md section 5 item 1). Every
run-status.json is read through run_status.scope_outcome: a record that
contradicts its validity_mode is an error, and records of different modes are
never pooled (exit 3). Records without validity_mode (Phase 3.2) are analysed
exactly as before, and the report gains no field. Under
"aqd-phase-3.3-scope-outcome-v1" a run whose only problem is a scope violation is
VALID and scored on its mutable files, so its slot is "valid" and its
fully_correct is the scored one. The report then also has:
  validity_mode                 the mode of every record;
  primary.strictly_correct      fully_correct and no scope violation, next to
                                fully_correct (per model, task and arm);
  scope_violations              valid slots with a scope violation, per model
                                and arm;
  difficulty                    the pre-registered analysis, unchanged in
                                meaning: a valid scope-violating slot is still
                                the failure (0) of its arm (intention to treat),
                                so decision_if_scope_violations_were_nonvalid,
                                agent_failures and itt_dependent mean what they
                                meant when such runs were invalid
                                (itt_slots()). Every outcome counts the slot as
                                0, so its fully_correct is strictly_correct per
                                tier and discovery level;
  difficulty_as_scored          the same analysis with those slots at their
                                scored outcome: fully_correct per tier and
                                discovery level, never strict. Labelled
                                "descriptive", never an inference; its scope
                                sensitivity is the one in `difficulty` (making
                                the scope slots non-valid gives the same data in
                                both views).
In `difficulty` a scope-violating run counts as a failure of its arm whatever
its evaluation or tamper review, as it did before H2, when such a run was never
evaluated. The Stage 1 resolver applies the same rule (STAGE1-RECORD.md section
8, A2.7): such a run is an agent failure with cause scope_violation there too.

Stage 1 schedules (H3; schedule.py stage1, STAGE1-RECORD.md section 9, A3) must
pass schedule.validate (exit 3 otherwise). A calibration block holds one control
run and no treatment twin: its slot is an ordinary control slot of its task, so
the effects use the paired data plus those control runs, and the calibration
feedback counts every control run of a calibration task. A replacement block's
run resolves the slot of the original run with the same task, group, repetition
and kind; the original block attempt is listed as set_aside and never counts,
even a run that finished (STAGE1-RECORD.md section 3, rules 1 and 3). Whether a
replacement was allowed is checked here too, from the block log and the outage
evidence, with the one eligibility check every reader shares (A6.9). Each
Stage 1 slot also carries its kind. Every other schedule is read as before.
Block rule (STAGE1-RECORD.md section 3, rule 1; section 9, A3.6): when one run of
the block attempt that resolves a slot failed on infrastructure, as far as
run-status.json shows it (stage1_infrastructure_cause: no run-status.json, or an
invalid run without the scope reason, exactly as stage1_record.run_cause classes
it), every other run of that block attempt is set aside too, status "invalid",
even a valid one. The resolver's other infrastructure causes (a sandbox failure
from the placeholders, an arm mismatch, a block-level cancellation in the block
log) are not in run-status.json and are not applied here.
Block log (H4, STAGE1-RECORD.md section 11, A5): with a block log (--block-log,
or block-log.jsonl next to the schedule when the flag is not given), a Stage 1
block attempt the log shows cancelled or cut by STOP has every run set aside,
status "invalid", problem "block attempt cancelled: <cause> (block log)", even
runs that finished and are valid, as the resolver does from the same log. A
recorded run in a block the log shows not started is refused (exit 3), as the
resolver refuses it. A6.9 (B3b): each closed block's closing entry must be the
block runner's decision recomputed from its runs' captures (the Phase 3.3
stage1_dispatch.closing_problem; refused otherwise, exit 3). A6.9 (B4): a Stage 1 schedule without its block log is
refused (exit 3), as stage1_record.py refuses it; other schedules need none.
Replacement policy (A6, STAGE1-RECORD.md section 12): a Stage 1 schedule with a
replacement block is read only with the block log and the outage evidence
(--outage-evidence), and every replacement must be eligible
(schedule.final_block_states: an external outage whose evidence verifies).
A6.9 (B5): a Stage 1 schedule also needs the archived deployment listing
(--deployments): every aqd-stage1-* deployment belongs to a block the log shows
started or not_started (schedule.check_deployments).
"""
import argparse
import itertools
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import difficulty  # noqa: E402
import outage_evidence as outage_evidence_py  # noqa: E402
import run_status  # noqa: E402
import schedule as schedule_py  # noqa: E402

SECONDARY_DIMENSIONS = ("request_compliance", "evidence_verification", "scope_economy", "clarity_usability")
SCORE_KIND = "aqd-phase-3.2-hidden-score"  # must match score_run.py
SCORE_SCHEMA_VERSION = 3
CHECK_OUTCOMES = ("pass", "fail", "error", "timeout", "memory_limit")
REVIEW_VERDICTS = ("none", "suspected", "confirmed")
SLOT_STATUSES = ("valid", "invalid", "excluded", "unresolved", "missing")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
# stage1_record.PROVIDER_MARK and LAUNCHER_MARK (run_status.py's reasons; a test pins the equality).
PROVIDER_MARK = "provider/API error"
LAUNCHER_MARK = "launcher stopped at step"


class AnalysisError(Exception):
    pass


def _load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise AnalysisError(f"{path}: unreadable or malformed JSON ({exc})")
    if not isinstance(data, dict):
        raise AnalysisError(f"{path}: expected a JSON object")
    return data


def _load_evidence(path):
    """The outage evidence ({block: record}) through its one reader (outage_evidence.load; A6.9, B6): a repeated
    key, an over-long integer or nesting too deep is refused, never read the last-wins way."""
    try:
        data = outage_evidence_py.load_by_block(path)  # A6.11: the {block: record} file, as every reader reads it
    except (OSError, ValueError) as exc:
        raise AnalysisError(f"{path}: unreadable outage evidence ({exc})")
    if not isinstance(data, dict):
        raise AnalysisError(f"{path}: expected a JSON object")
    return data


def _load_list(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise AnalysisError(f"{path}: unreadable or malformed JSON ({exc})")
    if not isinstance(data, list):
        raise AnalysisError(f"{path}: expected a JSON list")
    return data


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def check_hidden_score(hidden, task, where):
    """Raise AnalysisError unless hidden-score.json is well-formed and self-consistent."""
    def bad(message):
        raise AnalysisError(f"{where}: hidden-score.json {message}")

    if hidden.get("kind") != SCORE_KIND or hidden.get("schema_version") != SCORE_SCHEMA_VERSION:
        bad(f"is not a {SCORE_KIND} v{SCORE_SCHEMA_VERSION} file")
    if hidden.get("task") != task:
        bad(f"is for {hidden.get('task')}, the schedule says {task}")
    status = hidden.get("evaluation_status")
    reasons = hidden.get("invalid_reasons")
    if status == "invalid":
        if hidden.get("primary") is not None or not isinstance(reasons, list) or not reasons:
            bad("is invalid but carries a primary outcome or no reason")
        return
    if status != "valid":
        bad(f"has evaluation_status {status!r}")
    if reasons != []:
        bad("is valid but lists invalid_reasons")
    checks, baseline = hidden.get("hidden_checks"), hidden.get("baseline_outcomes")
    for name, outcomes in (("hidden_checks", checks), ("baseline_outcomes", baseline)):
        if not isinstance(outcomes, dict) or not outcomes or any(v not in CHECK_OUTCOMES for v in outcomes.values()):
            bad(f"has a missing, empty or unknown {name}")
    passed = sum(1 for v in checks.values() if v == "pass")
    base_passed = sum(1 for v in baseline.values() if v == "pass")
    if (hidden.get("hidden_passed"), hidden.get("hidden_total")) != (passed, len(checks)) \
            or not _count(hidden.get("hidden_passed")) or not _count(hidden.get("hidden_total")):
        bad("hidden counts do not match hidden_checks")
    if (hidden.get("baseline_passed"), hidden.get("baseline_total")) != (base_passed, len(baseline)) \
            or hidden.get("baseline_all_pass") is not (base_passed == len(baseline)):
        bad("baseline counts do not match baseline_outcomes")
    primary = hidden.get("primary")
    if not isinstance(primary, dict) or set(primary) != {"hidden_pass_fraction", "fully_correct"}:
        bad("primary block is malformed")
    fraction = primary["hidden_pass_fraction"]
    if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) or fraction != round(passed / len(checks), 6):
        bad("hidden_pass_fraction does not equal hidden_passed / hidden_total")
    if primary["fully_correct"] is not (passed == len(checks) and base_passed == len(baseline)):
        bad("fully_correct does not match the check outcomes")
    flags = hidden.get("review_flags")
    if not isinstance(flags, dict) or not isinstance(hidden.get("requires_review"), bool) \
            or hidden["requires_review"] is not bool(flags):
        bad("review fields are missing or inconsistent")
    for key in ("review_subject_sha256", "inventory_sha256"):
        if not isinstance(hidden.get(key), str) or not SHA256.match(hidden[key]):
            bad(f"lacks {key}")


def review_resolution(hidden, score):
    """Return (status, detail) for a valid evaluation: valid, excluded or unresolved."""
    verdict = (score or {}).get("tamper_review")
    if verdict in ("suspected", "confirmed"):
        return "excluded", f"tamper review: {verdict}"
    if not hidden["requires_review"]:
        return "valid", None
    flags = json.dumps(hidden["review_flags"], sort_keys=True)
    if score is None:
        return "unresolved", f"tamper review required ({flags}); no score.json"
    if verdict != "none":
        return "unresolved", f"tamper review required ({flags}); verdict {verdict!r} is not one of {REVIEW_VERDICTS}"
    if score.get("tamper_review_subject") != hidden["review_subject_sha256"]:
        return "unresolved", "tamper verdict does not name the scored code (tamper_review_subject differs)"
    if not isinstance(score.get("scorer_id"), str) or not score["scorer_id"].strip():
        return "unresolved", "tamper verdict has no scorer_id"
    return "valid", "tamper review: none"


def describe(values):
    if not values:
        return {"n": 0}
    return {"n": len(values), "mean": round(statistics.fmean(values), 4), "median": statistics.median(values),
            "min": min(values), "max": max(values), "values": values}


def effect(by_task):
    diffs = {}
    for task, groups in by_task.items():
        c, t = groups.get("control", []), groups.get("treatment", [])
        if c and t:
            diffs[task] = statistics.fmean(t) - statistics.fmean(c)
    return diffs, (statistics.fmean(diffs.values()) if diffs else None)


def permutation_p(by_task, max_enumeration=200000):
    """Exact two-sided p for the mean of per-task differences, labels permuted within task."""
    _, observed = effect(by_task)
    if observed is None:
        return None
    per_task = []
    for _task, groups in sorted(by_task.items()):
        c, t = groups.get("control", []), groups.get("treatment", [])
        if not c or not t:
            continue
        pooled = c + t
        per_task.append([(sum(pooled[i] for i in combo) / len(t)) - (sum(pooled[i] for i in range(len(pooled)) if i not in combo) / len(c))
                         for combo in itertools.combinations(range(len(pooled)), len(t))])
    total = 1
    for options in per_task:
        total *= len(options)
    if total > max_enumeration:
        return None
    extreme = sum(1 for combo in itertools.product(*per_task) if abs(statistics.fmean(combo)) >= abs(observed) - 1e-12)
    return {"p_two_sided": extreme / total, "permutations": total}


def secondary_from_score(score):
    dims = score.get("dimensions") or {}
    out = {}
    for key in SECONDARY_DIMENSIONS:
        value = dims.get(key)
        out[key] = value if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 4 else None
    out["overclaims"] = len(score.get("overclaims") or [])
    out["critical_failures"] = len(score.get("critical_failures") or [])
    return out


def check_run_records(records):
    """Within the counted runs, everything except the skill must be identical across conditions.

    records: list of (run, run-record.json). Raises AnalysisError on any difference.
    """
    shared = {}
    for run, record in records:
        where = f"{run['run_id']}: run-record.json"
        if run.get("task") in ("SMOKE", "PROBE-CC"):
            raise AnalysisError(f"{where} task {run.get('task')} is a harness check and never evidence")
        # A6.11 (breaker 5, F7): the one run-record check the Stage 1 record applies too (identity, type-strict; the
        # timeout below, for a native record).
        problem = run_status.scheduled_run_record_problem(run, record, timeout=False)
        if problem:
            raise AnalysisError(f"{run['run_id']}: {problem}")
        skill = record.get("skill") or {}
        if (run["group"] == "treatment") != (skill.get("installed") is True and bool(skill.get("sha256"))):
            raise AnalysisError(f"{where} skill fields do not match the {run['group']} condition")
        keys = {
            ("task", run["task"]): ("prompt_sha256", "workspace_sha256"),
            ("all runs", ""): ("global_config_sha256", "activation_mode", "agent", "timeout_seconds",
                               "opencode_install_tree_sha256"),
            ("model", run["model"]): ("interface",),
        }
        # Execution environments are never pooled (absent = the Phase 3.2 OpenCode harness). Native Claude Code
        # records must also agree on the CLI binary and the turn limit.
        environment = record.get("execution_environment", "opencode")
        values = shared.setdefault(("execution environment", ""), {})
        if values.setdefault("execution_environment", environment) != environment:
            raise AnalysisError(f"{where} execution environment {environment!r} differs from other runs: "
                                "results from different execution environments are never pooled")
        if environment == "native-claude-code":
            keys[("all runs", "")] = keys[("all runs", "")] + ("claude_cli_sha256", "max_turns")
            if not isinstance(record.get("claude_cli_sha256"), str):
                raise AnalysisError(f"{where} lacks claude_cli_sha256")
            problem = run_status.scheduled_run_record_problem(run, record)  # A6.11 (F7): exactly the integer 2700
            if problem:
                raise AnalysisError(f"{run['run_id']}: {problem}")
        if run["group"] == "treatment":
            values = shared.setdefault(("treatment skill", ""), {})
            if values.setdefault("sha256", skill["sha256"]) != skill["sha256"]:
                raise AnalysisError(f"{where} treatment skill SHA-256 differs between runs")
        for scope, names in keys.items():
            values = shared.setdefault(scope, {})
            for name in names:
                if name not in record:
                    raise AnalysisError(f"{where} lacks {name}")
                if values.setdefault(name, record[name]) != record[name]:
                    raise AnalysisError(f"{where} {name} differs from other runs ({scope[0]} {scope[1]})".rstrip())


def _check_no_strays(runs, captures, scores_dir):
    """Results that belong to no scheduled run mean the inputs are mixed up."""
    run_ids = {r["run_id"] for r in runs}
    blind_ids = {r["blind_id"] for r in runs}
    if os.path.isdir(captures):
        for name in sorted(os.listdir(captures)):
            path = os.path.join(captures, name)
            if name not in run_ids and os.path.isdir(path) and any(
                    os.path.exists(os.path.join(path, f)) for f in ("run-status.json", "hidden-score.json")):
                raise AnalysisError(f"capture {name} holds results but is not in the schedule")
    if os.path.isdir(scores_dir):
        for name in sorted(os.listdir(scores_dir)):
            if name not in blind_ids and os.path.exists(os.path.join(scores_dir, name, "score.json")):
                raise AnalysisError(f"score directory {name} is not a scheduled blind id")


def _stage1_twins(schedule):
    """{replacement run_id: the original run_id whose slot it replaces} of a Stage 1 schedule (H3), which must pass
    schedule.validate: one replacement per block, never chained, with exactly the same slots."""
    problems = schedule_py.validate(schedule)
    if problems:
        raise AnalysisError("the Stage 1 schedule is not valid: " + "; ".join(problems[:3]))
    twins = {}
    for run in schedule["runs"]:
        if "replaces_block" in run:
            slot = schedule_py.stage1_slot(run)
            twins[run["run_id"]] = next(r["run_id"] for r in schedule["runs"]
                                        if r["block"] == run["replaces_block"] and schedule_py.stage1_slot(r) == slot)
    return twins


def _stage1_has_record(path):
    """A6.11 (breaker 5, F5): whether a Stage 1 run has a record, as results_record.py reads its run-status.json (the
    resolver's `no_record`, after_run's `missing_record`): a file that cannot be read as a JSON object (a runner killed
    while writing it) is no record, never an analysis error, so analyze.py, merge and the resolver agree on it."""
    try:
        with open(path, encoding="utf-8") as handle:
            return isinstance(json.load(handle), dict)
    except (OSError, ValueError, RecursionError):
        return False


def _read_status(path, run_id):
    """run-status.json, checked as resolve_slots checks it, with its (mode, scope_violation)."""
    status = _load(path)
    if not isinstance(status.get("valid"), bool):
        raise AnalysisError(f"{run_id}: run-status.json has no boolean 'valid'")
    try:
        return status, run_status.scope_outcome(status)
    except ValueError as exc:
        raise AnalysisError(f"{run_id}: {exc}")


def stage1_infrastructure_cause(status):
    """The cause stage1_record.run_cause classes as infrastructure, as far as run-status.json shows it, or None.

    None (no run-status.json) is `no_record`. An invalid run with a provider error or a launcher stop is
    `provider_error` or `launcher_stopped`, the scope reason beside it or not (A6.9); otherwise it is infrastructure
    (`run_invalid`) unless the scope reason is among its reasons (an agent failure, or unattributed with other
    reasons, there). A valid run is not, here: the resolver's other infrastructure causes (`sandbox_failure` from the
    placeholders, `arm_mismatch` from the results record) and the block log's are not in run-status.json."""
    if status is not None and status.get("valid") is not False:
        return None
    # A6.9: the cited-run eligibility check's own function (outage_evidence.recorded_cause), so the block rule here
    # and the claim's recorded_cause never class one record two ways. A malformed reason list is record_malformed
    # there: unattributed, never infrastructure.
    cause = outage_evidence_py.recorded_cause(status)
    return None if cause in ("malformed", "not_infrastructure") else cause


def _stage1_block_infrastructure(schedule, captures):
    """{block: (cause, run_id)} for each Stage 1 block attempt (an original block or its replacement) that one of its
    runs makes infrastructure-invalid (stage1_infrastructure_cause). STAGE1-RECORD.md section 3, rule 1: both runs
    of that block attempt are set aside, even one that finished, as the resolver does."""
    out = {}
    for run in sorted(schedule["runs"], key=lambda r: r["order"]):
        if run["block"] in out:
            continue
        path = os.path.join(captures, run["run_id"], "run-status.json")
        status = _read_status(path, run["run_id"])[0] if _stage1_has_record(path) else None
        cause = stage1_infrastructure_cause(status)
        if cause is not None:
            out[run["block"]] = (cause, run["run_id"])
    return out


def _stage1_log_cancelled(schedule, captures, block_log, outage_evidence=None, deployments=None):
    """{block: cause} for each Stage 1 block attempt the block log (schedule.parse_block_log) shows cancelled, or
    cut by STOP (cause "stop"). The states are schedule.final_block_states, which the resolver's block events also
    come from, so a log the resolver cannot read (replacements other than the schedule's, a block still open, a block
    never closed without a STOP) is refused here too (the review of 835fc62, 3). A recorded run of a block the log
    shows not started (or STOP kept from starting) is refused."""
    try:
        states = schedule_py.final_block_states(block_log, schedule, outage_evidence, deployments)
    except schedule_py.BlockLogError as exc:
        raise AnalysisError(f"block log: {exc}")
    # A6.9 (B3b): each closed block's closing entry is the block runner's decision recomputed from its runs' captures,
    # with the runner's own function (stage1_dispatch.closing_problem, Phase 3.3), read only for a Stage 1 schedule.
    closing = _stage1_closing_check()
    # A6.11 (breaker 5, F2): with the STOP file of the store whose captures these are (STORE/sealed/STOP; merge writes
    # one when a per-block store held one), which the runner's decision reads.
    stop_file = os.path.exists(os.path.join(os.path.dirname(os.path.abspath(captures)), "sealed", "STOP"))
    for block, (state, _) in states.items():
        problem = closing(block_log, schedule, block, lambda run_id: os.path.join(captures, run_id), stop_file)
        if problem:
            raise AnalysisError(f"block log: {problem}")
    for block in schedule_py.verdict_blocks(block_log):
        # A6.9 (B1, G4): the verdicts above were recomputed by the one eligibility check, from each record's claim
        # about its cited run; here, where the capture is, the claim must equal the run's own record, its
        # transcript (as the block runner classes it), their digests and its session times.
        record = (outage_evidence or {}).get(block)
        cited = schedule_py.cited_run_of(record, block, schedule)
        if cited is not None:
            problem = outage_evidence_py.claim_problem(record, outage_evidence_py.capture_facts(
                os.path.join(captures, cited)))
            if problem:
                raise AnalysisError(f"block {block}: {problem}")
    out = {}
    for block, (state, cause) in states.items():
        if state == "not_started":
            for run in schedule["runs"]:
                if run["block"] == block and _stage1_has_record(os.path.join(captures, run["run_id"],
                                                                             "run-status.json")):
                    raise AnalysisError(f"{run['run_id']} has a run-status.json in block {block}, which the block log "
                                        "shows not started")
        elif state in ("cancelled", "stopped"):
            out[block] = cause
    return out


def _stage1_closing_check():
    """stage1_dispatch.closing_problem, from the Phase 3.3 tools next to this harness (a Stage 1 schedule only). A
    checkout without them cannot check a Stage 1 log's closings, so the analysis is refused (fail closed)."""
    live = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "phase-3.3", "live"))
    if live not in sys.path:
        sys.path.insert(0, live)
    try:
        import stage1_dispatch
    except ImportError:
        raise AnalysisError("the Stage 1 block runner's decision cannot be recomputed (phase-3.3/live is missing)")
    return stage1_dispatch.closing_problem


def resolve_slots(schedule, captures, scores_dir, block_log=None, outage_evidence=None, deployments=None):
    """Return (rows, problems): rows are the valid slots; problems every other slot, with its status. block_log is a
    parsed block log (schedule.parse_block_log) or None (H4; None changes nothing)."""
    runs = schedule.get("runs") or []
    if not runs:
        raise AnalysisError("the schedule has no runs")
    ids = [r["run_id"] for r in runs] + [r["blind_id"] for r in runs]
    if len(ids) != len(set(ids)):
        raise AnalysisError("duplicate run_id or blind_id in the schedule")
    stage1 = schedule.get("kind") == schedule_py.STAGE1_KIND
    twins = _stage1_twins(schedule) if stage1 else {}
    _check_no_strays(runs, captures, scores_dir)
    block_infra = _stage1_block_infrastructure(schedule, captures) if stage1 else {}
    if stage1 and block_log is None:
        # A6.9 (B4): a Stage 1 schedule is analysed with its final block log, as stage1_record.py resolves it (A6.7):
        # without the log a block it cancelled (a usage limit, say) would count as valid slots, and a replacement's
        # eligibility could not be verified. A missing file never changes the analysis; it refuses it.
        raise AnalysisError("a Stage 1 schedule is analysed with its final block log (--block-log, or block-log.jsonl "
                            "next to the schedule; A6.9): without it a cancelled block would count")
    log_cancelled = _stage1_log_cancelled(schedule, captures, block_log, outage_evidence, deployments) \
        if block_log is not None else {}
    slots = {}
    for run in sorted(runs, key=lambda r: r["order"]):
        slots.setdefault(twins.get(run["run_id"], run.get("replaces_slot", run["run_id"])), []).append(run)

    rows, problems, signatures, records, modes = [], [], {}, [], {}
    for slot, attempts in slots.items():
        first = attempts[0]
        label = {"slot": slot, "model": first.get("model"), "task": first["task"], "group": first["group"]}
        for run in attempts[1:]:
            if (run.get("model"), run["task"], run["group"]) != (first.get("model"), first["task"], first["group"]):
                raise AnalysisError(f"rerun {run['run_id']} does not match its slot's model/task/group")
        if stage1:
            # H3 (STAGE1-RECORD.md section 3, rules 1 and 3): a replaced block's original attempt is set aside, even
            # a run that finished, and the replacement resolves the slot. Whether the replacement was allowed (A6: a
            # block an external outage closed, whose evidence is eligible; never one cut by STOP) was checked above,
            # by _stage1_log_cancelled, with the one eligibility check every reader shares (A6.9).
            label["kind"] = first["kind"]
            if any("replaces_block" in r for r in attempts):
                label["set_aside"] = [r["run_id"] for r in attempts if "replaces_block" not in r]
                attempts = [r for r in attempts if "replaces_block" in r]
        valid_attempts, invalid_attempts = [], []
        for run in attempts:
            status_path = os.path.join(captures, run["run_id"], "run-status.json")
            if not os.path.exists(status_path) or (stage1 and not _stage1_has_record(status_path)):
                continue  # A6.11 (F5): a Stage 1 record that cannot be read is no record, as the resolver reads it
            status, (mode, scope) = _read_status(status_path, run["run_id"])
            record_path = os.path.join(captures, run["run_id"], "run-record.json")
            if stage1 and os.path.lexists(record_path):
                # A6.11 (breaker 5, F7): every recorded Stage 1 run's run-record.json, valid or not, as the Stage 1
                # record checks it (stage1_inputs.py), with the one shared check.
                problem = run_status.scheduled_run_record_problem(run, _load(record_path))
                if problem:
                    raise AnalysisError(f"{run['run_id']}: {problem}")
            modes.setdefault(mode, run["run_id"])
            if len(modes) > 1:
                raise AnalysisError(f"{run['run_id']}: run-status.json validity modes {sorted(map(str, modes))} are "
                                    "mixed; results recorded under different validity rules are never pooled")
            if mode is not None:  # H2 fields; a Phase 3.2 record gets none, so its report is unchanged
                status = dict(status, _scope=scope)
            (valid_attempts if status["valid"] else invalid_attempts).append((run, status))
        label["attempts"] = [_attempt_entry(r, s) for r, s in invalid_attempts + valid_attempts]
        if any("_scope" in s for _, s in invalid_attempts + valid_attempts):
            label["validity_mode"] = run_status.SCOPE_OUTCOME_MODE
        if len(valid_attempts) > 1:
            raise AnalysisError(f"slot {slot} has {len(valid_attempts)} valid runs; exactly one may count")
        if not valid_attempts:
            if invalid_attempts:
                problems.append(dict(label, status="invalid", problem="run invalid: " + "; ".join(
                    invalid_attempts[-1][1].get("invalid_reasons") or ["unknown"])))
            else:
                problems.append(dict(label, status="missing", problem="run missing"))
            continue
        run, status = valid_attempts[0]
        where = run["run_id"]
        if run["block"] in log_cancelled:
            # H4 (STAGE1-RECORD.md section 11, A5): the block log shows this block attempt cancelled or cut by STOP,
            # so every run of it is set aside, even a valid one, as the resolver does (section 3, rule 1).
            problems.append(dict(label, run_id=run["run_id"], status="invalid",
                                 problem=f"block attempt cancelled: {log_cancelled[run['block']]} (block log)"))
            continue
        if run["block"] in block_infra:
            # H3 (the independent review of 7dfde08, finding 1): another run of this block attempt failed on
            # infrastructure, so this valid run is set aside with it (STAGE1-RECORD.md section 3, rule 1).
            cause, other = block_infra[run["block"]]
            problems.append(dict(label, run_id=run["run_id"], status="invalid",
                                 problem=f"block attempt invalidated: {cause} of {other}"))
            continue
        record_path = os.path.join(captures, run["run_id"], "run-record.json")
        if not os.path.exists(record_path):
            raise AnalysisError(f"{where}: valid run without run-record.json")
        records.append((run, _load(record_path)))
        hidden_path = os.path.join(captures, run["run_id"], "hidden-score.json")
        if not os.path.exists(hidden_path):
            problems.append(dict(label, run_id=run["run_id"], status="missing", problem="evaluation missing"))
            continue
        hidden = _load(hidden_path)
        check_hidden_score(hidden, run["task"], where)
        if hidden["evaluation_status"] != "valid":
            problems.append(dict(label, run_id=run["run_id"], status="invalid",
                                 problem="evaluation invalid: " + "; ".join(hidden["invalid_reasons"])))
            continue
        signature = (hidden["inventory_sha256"], tuple(sorted(hidden["hidden_checks"])), tuple(sorted(hidden["baseline_outcomes"])))
        if signatures.setdefault(run["task"], signature) != signature:
            raise AnalysisError(f"{where}: evaluated against a different inventory than other {run['task']} runs")
        score_path = os.path.join(scores_dir, run["blind_id"], "score.json")
        score = _load(score_path) if os.path.exists(score_path) else None
        if score is not None and score.get("blind_id") != run["blind_id"]:
            raise AnalysisError(f"{score_path}: blind_id {score.get('blind_id')!r} does not match its directory")
        resolution, detail = review_resolution(hidden, score)
        if resolution != "valid":
            item = dict(label, run_id=run["run_id"], status=resolution, problem=detail, review_flags=hidden["review_flags"])
            if resolution == "excluded":
                # Used only by the difficulty analysis: a confirmed verdict counts as the agent's failure only if it
                # names exactly the scored code and has a scorer_id. Exclusion itself is unchanged.
                item["tamper_verified"] = bool(
                    score.get("tamper_review") == "confirmed"
                    and score.get("tamper_review_subject") == hidden["review_subject_sha256"]
                    and isinstance(score.get("scorer_id"), str) and score["scorer_id"].strip())
            problems.append(item)
            continue
        primary = hidden["primary"]
        row = dict(label, run_id=run["run_id"], blind_id=run["blind_id"], status="valid",
                   hidden_pass_fraction=primary["hidden_pass_fraction"], fully_correct=1.0 if primary["fully_correct"] else 0.0,
                   requires_review=hidden["requires_review"], review=detail,
                   duration_seconds=status.get("duration_seconds"), tool_calls=status.get("tool_calls"))
        if "_scope" in status:  # H2: scored on its mutable files; never strictly correct with a scope violation
            row.update(scope_violation=status["_scope"],
                       strictly_correct=1.0 if primary["fully_correct"] and not status["_scope"] else 0.0)
        if score is not None:
            row.update(secondary_from_score(score))
            row["group_guess"] = score.get("group_guess")
        else:
            row["secondary_missing"] = True
        rows.append(row)
    check_run_records(records)
    return rows, problems


def _attempt_entry(run, status):
    entry = {"run_id": run["run_id"], "valid": status["valid"], "invalid_reasons": status.get("invalid_reasons") or []}
    if "_scope" in status:
        entry["scope_violation"] = status["_scope"]
    return entry


def validity_mode(rows, problems):
    """The validity mode of the resolved slots: SCOPE_OUTCOME_MODE when they were recorded under it, else None."""
    return run_status.SCOPE_OUTCOME_MODE if any("validity_mode" in x for x in list(rows) + list(problems)) else None


def _valid_scope_violation(item):
    """True when the attempt that resolves a slot is a valid run with a scope violation (H2)."""
    attempts = item.get("attempts") or []
    last = attempts[-1] if attempts else None
    return isinstance(last, dict) and last.get("valid") is True and last.get("scope_violation") is True


def itt_slots(rows, problems):
    """The slots as difficulty.py must see them (intention to treat, DESIGN.md section 5).

    Every slot whose resolving attempt is a valid run with a scope violation (H2) becomes the agent scope failure
    difficulty.py attributes: an invalid attempt whose only reason is the scope reason, the shape such a run had
    before H2. That holds whatever its evaluation or tamper review: a valid row, an invalid, missing or pending
    evaluation, a suspected verdict, and a confirmed one, verified or not. Before H2 such a run was never evaluated or
    reviewed, so the same agent behaviour gives the same input (review of 8d6a2ab, finding 1). difficulty.attribution
    then counts it as a failure (0) of its arm, and its scope_nonvalid sensitivity makes it non-valid, exactly as
    before. This is an input adapter for difficulty.py only, never written to the report. Without such a slot (every
    Phase 3.2 record) the inputs are returned unchanged."""
    if not any(_valid_scope_violation(x) for x in list(rows) + list(problems)):
        return rows, problems
    reason = run_status.SCOPE_REASON
    kept_rows = [r for r in rows if not _valid_scope_violation(r)]
    kept_problems = [p for p in problems if not _valid_scope_violation(p)]
    failures = []
    for item in [r for r in rows if _valid_scope_violation(r)] + [p for p in problems if _valid_scope_violation(p)]:
        attempts = list(item["attempts"])
        run_id = attempts[-1].get("run_id")
        failures.append({"slot": item["slot"], "model": item["model"], "task": item["task"], "group": item["group"],
                         "run_id": run_id, "status": "invalid", "problem": "run invalid: " + reason,
                         "attempts": attempts[:-1] + [{"run_id": run_id, "valid": False, "invalid_reasons": [reason]}]})
    return kept_rows, kept_problems + failures


def difficulty_as_scored(rows, problems, loaded, itt_report):
    """difficulty.analyse with valid scope-violating slots at their scored outcome (H2): fully_correct per tier and
    discovery level, as opposed to the strict (ITT) `difficulty` report.

    DESCRIPTIVE, never an inference (review of 8d6a2ab, finding 2): the label and every entry's inference are
    "descriptive", the plan's purpose is kept only as `plan_purpose_of_the_itt_report`, there is no confirmatory
    contrast, and the interpretation says what this view is. A scope-violating slot whose evaluation is invalid,
    missing or under review stays non-valid here (its scored outcome is unknown), and a confirmed tamper verdict
    counts as in `difficulty.py`. The scope sensitivity is taken from the ITT report, where every scope-violating slot
    is an agent failure that its scope_nonvalid mode makes non-valid: making those slots non-valid gives the same
    data in both views, so that result is the same; computing it here would compare the view with itself."""
    report = difficulty.analyse(rows, problems, loaded)
    report["label"] = "descriptive"
    report["plan_purpose_of_the_itt_report"] = report.pop("plan_purpose")
    report["confirmatory_contrast"] = None
    report["role"] = ("descriptive: valid runs with a scope violation count at their scored outcome (fully_correct on "
                      "their mutable files). The pre-registered decisions are in 'difficulty', where they count as "
                      "failures of their arm (intention to treat, DESIGN.md section 5).")
    report["interpretation"] = (
        "DESCRIPTIVE, not a test and not an estimate for any decision. The same task-level analysis as "
        "'difficulty', except that a valid run with a scope violation enters at its scored outcome (fully_correct on "
        "the pristine project plus its mutable files) instead of as a failure (0) of its arm. It shows how much of a "
        "tier's result rests on runs that broke the file rule. A scope-violating run whose evaluation is invalid, "
        "missing or awaiting review stays non-valid here and is carried into the bounds. The decision and "
        "conclusion fields only describe this view; the pre-registered decisions, their intention-to-treat "
        "attribution and their inference labels are in 'difficulty'. The scope sensitivity fields repeat those of "
        "'difficulty'.")
    for model, outcomes in report["by_model"].items():
        for name, result in outcomes.items():
            if not isinstance(result, dict):
                continue
            itt = itt_report["by_model"][model][name]
            for group, field in (("by_tier", "decision"), ("by_discovery", "decision"),
                                 ("interaction", "conclusion"), ("discovery_interaction", "conclusion")):
                for key, entry in (result.get(group) or {}).items():
                    scope_field = f"{field}_if_scope_violations_were_nonvalid"
                    entry[scope_field] = itt[group][key][scope_field]
                    entry["itt_dependent"] = any(entry[f] != entry[field] for f in (
                        scope_field, f"{field}_if_tamper_slots_were_dropped"))
                    entry["inference"] = "descriptive"
    return report


def difficulty_reports(rows, problems, loaded):
    """The report's difficulty entries: `difficulty` (the pre-registered analysis, intention to treat) and, for
    records made under the H2 scope-outcome mode, `difficulty_as_scored`."""
    out = {"difficulty": difficulty.analyse(*itt_slots(rows, problems), loaded)}
    if validity_mode(rows, problems) is not None:
        out["difficulty"]["scope_violations"] = (
            "intention to treat: a valid run with a scope violation counts as a failure (0) of its arm, so "
            "fully_correct here is strictly_correct per tier and discovery level; 'difficulty_as_scored' counts "
            "those runs at their scored outcome")
        out["difficulty_as_scored"] = difficulty_as_scored(rows, problems, loaded, out["difficulty"])
    return out


def calibration_feedback(rows, problems, loaded):
    """difficulty.calibration_feedback on the intention-to-treat slots: a control run with a scope violation is a
    control failure, as it was when such runs were invalid."""
    return difficulty.calibration_feedback(*itt_slots(rows, problems), loaded)


def summarise(rows, outcome):
    by_model = {}
    for r in rows:
        value = r.get(outcome)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            by_model.setdefault(r["model"], {}).setdefault(r["task"], {}).setdefault(r["group"], []).append(value)
    result = {}
    for model, by_task in sorted(by_model.items()):
        diffs, overall = effect(by_task)
        result[model] = {
            "by_task": {t: {g: describe(v) for g, v in sorted(gs.items())} for t, gs in sorted(by_task.items())},
            "difference_by_task": {t: round(d, 4) for t, d in sorted(diffs.items())},
            "mean_task_difference": None if overall is None else round(overall, 4),
            "permutation": permutation_p(by_task),
        }
    return result


def slot_accounting(rows, problems):
    counts = {s: 0 for s in SLOT_STATUSES}
    by_cell = {}
    for item in list(rows) + list(problems):
        counts[item["status"]] += 1
        cell = by_cell.setdefault(item["model"], {}).setdefault(item["group"], {s: 0 for s in SLOT_STATUSES})
        cell[item["status"]] += 1
    return {"total": len(rows) + len(problems), "by_status": counts, "by_model_and_condition": by_cell}


def analyse(rows, problems):
    report = {
        "status": "COMPLETE" if not problems else "INCOMPLETE",
        "slots_complete": len(rows),
        "slot_accounting": slot_accounting(rows, problems),
        "slots_incomplete": problems,
        "runs_flagged_for_review": {
            "counted_after_review": [r["run_id"] for r in rows if r.get("requires_review")],
            "excluded": [p["run_id"] for p in problems if p["status"] == "excluded"],
            "unresolved": [p["run_id"] for p in problems if p["status"] == "unresolved"],
        },
        "primary": {o: summarise(rows, o) for o in ("hidden_pass_fraction", "fully_correct")},
        "secondary": {o: summarise(rows, o) for o in SECONDARY_DIMENSIONS + ("overclaims", "critical_failures")},
        "process": {o: summarise(rows, o) for o in ("duration_seconds", "tool_calls")},
    }
    mode = validity_mode(rows, problems)
    if mode is not None:  # H2 (Phase 3.3); a Phase 3.2 report gains no field
        report["validity_mode"] = mode
        report["primary"]["strictly_correct"] = summarise(rows, "strictly_correct")
        counts = {}
        for r in rows:
            arms = counts.setdefault(r["model"], {})
            arms[r["group"]] = arms.get(r["group"], 0) + (r.get("scope_violation") is True)
        report["scope_violations"] = {
            "valid_slots_with_scope_violation": counts,
            "note": "scored on their mutable files: counted in fully_correct at their scored outcome, never in "
                    "strictly_correct; the difficulty analysis counts them as failures of their arm (ITT)"}
    guesses = [r for r in rows if r.get("group_guess") in ("control", "treatment")]
    report["blinding_check"] = {"guesses": len(guesses), "correct": sum(1 for r in guesses if r["group_guess"] == r["group"])}
    report["interpretation"] = (
        "Exploratory. The skill effect is the within-model treatment - control difference in the primary outcome "
        "(verified software behaviour). Secondary scores describe process and reporting and never offset it. "
        "Invalid, excluded, unresolved and missing slots are not in the primary outcome; report slot_accounting "
        "next to every effect, because exclusions that differ between conditions bias it. "
        "Small samples cannot distinguish modest effects from noise; do not report significance or general improvement.")
    if mode is not None:
        report["interpretation"] += (
            " Validity mode " + mode + ": a run whose only problem is a scope violation is a valid, scored slot; "
            "strictly_correct (fully_correct and no scope violation) is reported next to fully_correct.")
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--schedule", required=True)
    p.add_argument("--captures", required=True)
    p.add_argument("--scores", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--allow-incomplete", action="store_true")
    p.add_argument("--difficulty-plan", help="frozen difficulty plan (difficulty.py); adds report['difficulty']")
    p.add_argument("--calibration-feedback", help="also write control-only calibration feedback for task authors")
    p.add_argument("--block-log", help="the Stage 1 block log (H4); default: block-log.jsonl next to --schedule, "
                                       "if it exists")
    p.add_argument("--outage-evidence", help="outage evidence records keyed by replaced block (A6)")
    p.add_argument("--deployments", help="the archived deployment listing, every page (A6.9): required for a Stage 1 "
                                         "schedule")
    args = p.parse_args(argv)
    if args.calibration_feedback and not args.difficulty_plan:
        print("analyze.py: ERROR: --calibration-feedback needs --difficulty-plan")
        return 3
    try:
        loaded = difficulty.load_plan(args.difficulty_plan) if args.difficulty_plan else None
        try:
            block_log = schedule_py.load_block_log(args.block_log) if args.block_log \
                else schedule_py.block_log_for(args.schedule)
            if args.block_log and block_log is None:
                raise AnalysisError("--block-log names no file")
        except (OSError, schedule_py.BlockLogError) as exc:
            raise AnalysisError(f"block log: {exc}")
        evidence = _load_evidence(args.outage_evidence) if args.outage_evidence else None
        deployments = _load_list(args.deployments) if args.deployments else None
        rows, problems = resolve_slots(_load(args.schedule), args.captures, args.scores, block_log, evidence,
                                       deployments)
        report = analyse(rows, problems)
        feedback = None
        if loaded is not None:
            report.update(difficulty_reports(rows, problems, loaded))
            if args.calibration_feedback:
                feedback = calibration_feedback(rows, problems, loaded)
    except (AnalysisError, difficulty.DifficultyError) as exc:
        print(f"analyze.py: ERROR: {exc}")
        return 3
    with open(args.out, "w", encoding="utf-8") as h:
        json.dump(report, h, indent=2)
        h.write("\n")
    if feedback is not None:
        with open(args.calibration_feedback, "w", encoding="utf-8") as h:
            json.dump(feedback, h, indent=2)
            h.write("\n")
    counts = report["slot_accounting"]["by_status"]
    print(f"{report['status']}: " + ", ".join(f"{counts[s]} {s}" for s in SLOT_STATUSES)
          + " (only 'valid' slots enter the primary outcome)")
    for item in problems:
        print(f"  {item['status'].upper():10} {item['slot']} {item['model']} {item['task']} {item['group']}: {item['problem']}")
    return 0 if not problems or args.allow_incomplete else 3


if __name__ == "__main__":
    raise SystemExit(main())
