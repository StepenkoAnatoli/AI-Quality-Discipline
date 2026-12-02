#!/usr/bin/env python3
"""Per-attempt inputs of the Stage 1 record, built from the real per-run artifacts (STAGE1-RECORD.md §1 and §7).
Offline, no model, no network. Run on DECRYPTED stores, at analysis time only (the output holds treatment results,
STAGE0-SOLO.md §2.5).

    python3 -I stage1_inputs.py --dispatch RESULTS.json STORE [--dispatch RESULTS.json STORE ...] \
        --scores SCORES_DIR --out ATTEMPTS.json [--stage1-schedule FINAL_SCHEDULE --block-log FINAL_BLOCK_LOG]

A per-block Stage 1 store (its sealed schedule a block schedule, H4) is read only with --stage1-schedule and
--block-log (schedule.check_dispatch_log, the check stage1_dispatch.py merge uses too; STAGE1-RECORD.md A5.11,
A5.12): its block schedule must be a cut of the final schedule or an earlier version of it, and its own
sealed/block-log.jsonl a valid log of its own schedule, a byte prefix of the final block log, recording its block as
started. A6.9 (B3b): the block's closing entry in the final log must be the block runner's decision recomputed from
the store's captures (stage1_dispatch.closing_problem). Every other store is read exactly as before; for every store,
whole-stage ones included, each attempt carries what its run's capture and the runner's decision record give
(`runner_options`), and stage1_record.py refuses a final log whose closing entries do not match them (the review of
ad9883c; A6.12).

One --dispatch per dispatch: the results record that results_record.py (schema v3) wrote for it, with --bundle set to
the ENCRYPTED bundle, and the decrypted operator store it describes. The output is the --attempts input of
stage1_record.py: {run_id: {"results", "score", "review", "invocation", "dispatch", "capture", "runner_options",
"capture_record"}}.

Where each part comes from, field names taken from the code that writes them:
  results     the run's entry in the results record, unchanged. An unrecorded entry (no run-status.json) is passed
              through as written, with the placeholders_not_empty and placeholder_findings results_record.py found in
              the captured workspace and the evidence manifest, so stage1_record.py can apply decision 7's STOP to it
              (the GPT review of 6440345..8a6c92a, finding 2; the GPT review of PR #21, finding 3);
  score       STORE/captures/<run>/hidden-score.json (score_run.py), checked with analyze.check_hidden_score as
              analyze.py checks it. score_run.py nests the outcome under `primary`; it is lifted to the top level,
              where stage1_record.run_cause and _outcome read it: evaluation_status, fully_correct,
              hidden_pass_fraction, requires_review, review_subject_sha256 (and inventory_sha256). null when the
              file is absent (a valid run then resolves as `score_missing`);
  review      SCORES_DIR/<blind_id>/score.json (blind_packet.py's template, filled by the scorer), as analyze.py reads
              it: tamper_review, tamper_review_subject, scorer_id. The two placeholder strings blind_packet.py writes
              before anyone has reviewed ("not required", "REQUIRED: ...") mean "no verdict recorded" and become
              null, which is how analyze.review_resolution treats them; any other value is kept, so an unknown verdict
              stays unattributed. null when the file is absent;
  invocation  inspect_invocation.inspect_run on the run's transcript (load timing), with disagrees_with_harness
              against the results record; {"missing": true} without a transcript;
  dispatch    schedule_sha256, bundle_sha256, runner_image and stop_file of the results record (H6);
  capture     A6.9 (B1): outage_evidence.capture_facts of the run's capture directory (its run-status.json and
              transcript digests, recorded cause, how its session ended, its session times), against which
              stage1_record.py checks an outage evidence record's claim about its cited run;
  runner_options  A6.9 (B3b), A6.12 (GPT round 5, finding 1): stage1_dispatch.capture_options of the run's capture
              directory: the decision the runner recorded there (runner-decision.json, checked against the capture
              and the store's STOP file), or, without a record, after_run's decisions over the launcher exits that
              leave the capture, without a STOP file; null without a capture. stage1_record.py checks each block's
              closing entry in the final log against them (stage1_record.closing_check).

Fail closed. Refused, nothing written (exit 2): a results record that is not schema v3, has no 64-hex schedule or
ENCRYPTED-bundle hash, has no boolean stop_file (never defaulted; the GPT review of PR #21, finding 5), or does not
match the store's sealed schedule; a run listed twice or missing from its record;
a recorded entry without a field results_record.py writes (`run_record_present` and `validity_mode` included); a
recorded entry whose `validity_mode` is not "aqd-phase-3.3-scope-outcome-v1" (amendment A2, H2: under the Phase 3.2
rules a scope violation is never scored, so fully_correct and strictly_correct could not be told apart); a recorded
entry that breaks that mode's invariants (stage1_record.mode_contradiction) or differs from the store's own
run-status.json in valid, invalid_reasons, validity_mode or scope_violation (A2.8); a timeout
other than the
integer 2700, unless null for an invalid launcher-stopped run without run-record.json (stage1_record.check_timeout);
a hidden-score.json or score.json that analyze.py would refuse (malformed, for another task, a different inventory
for the same task, a blind_id other than its directory); a score directory no scheduled run owns; a missing --scores
directory. Everything else is passed on for stage1_record.py to classify, where missing
or malformed values are unattributed or infrastructure, never counted.
"""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "..", "phase-3.2", "harness"))
import analyze  # noqa: E402
import inspect_invocation  # noqa: E402
import outage_evidence  # noqa: E402
import results_record  # noqa: E402
import run_status  # noqa: E402
import schedule  # noqa: E402
import stage1_dispatch  # noqa: E402  (A6.9: the block runner's decision, recomputed from the captures)
import stage1_record  # noqa: E402

ContractError = stage1_record.ContractError
# blind_packet.py's score.json template before a verdict is recorded (analyze.py: not a verdict).
UNREVIEWED_TEMPLATES = ("not required", "REQUIRED: none|suspected|confirmed")
# Every key results_record.record_run writes for a recorded run (schema v3).
RECORDED_KEYS = ("run_id", "task", "group", "recorded", "missing_files", "valid", "invalid_reasons", "validity_mode",
                 "scope_violation",
                 "model_ok", "timed_out", "activation", "arm_matches", "invoked", "loaded", "tool_calls",
                 "tool_counts", "tokens", "total_prompt_tokens", "total_tokens", "tokens_missing_reason",
                 "duration_seconds", "unexpected_files", "unexpected_file_count", "placeholders_excluded",
                 "placeholders_not_empty", "placeholder_findings", "timeout_seconds", "run_record_present",
                 "symlink_findings", "special_findings")
SCORE_FIELDS = ("evaluation_status", "requires_review", "review_subject_sha256", "inventory_sha256")
REVIEW_FIELDS = ("tamper_review", "tamper_review_subject", "scorer_id")


def _load(path, what):
    try:
        with open(path, encoding="utf-8") as h:
            data = json.load(h)
    except (OSError, ValueError) as exc:
        raise ContractError(f"{what} {path} is unreadable or malformed ({type(exc).__name__})")
    if not isinstance(data, dict):
        raise ContractError(f"{what} {path} is not a JSON object")
    return data


def _sha(value):
    return isinstance(value, str) and stage1_record.SHA256.match(value) is not None


def lift_score(hidden):
    """The hidden-score summary at the top level, where stage1_record reads it (score_run.py nests it under primary)."""
    primary = hidden.get("primary") if isinstance(hidden.get("primary"), dict) else {}
    out = {k: hidden.get(k) for k in SCORE_FIELDS}
    out.update(fully_correct=primary.get("fully_correct"), hidden_pass_fraction=primary.get("hidden_pass_fraction"))
    return out


def review_entry(score):
    """The tamper verdict as analyze.review_resolution reads it, with blind_packet.py's unfilled template as null."""
    out = {k: score.get(k) for k in REVIEW_FIELDS}
    if out["tamper_review"] in UNREVIEWED_TEMPLATES:
        out["tamper_review"] = None
    return out


def capture_record(cap, run, packed):
    """A6.10 (GPT round 4, 1.4): the results entry results_record.py writes for this capture
    (results_record.record_run, with the store's evidence-manifest findings, `packed`, as results_record.build reads
    them). A results entry must equal it, whatever it says about itself: `recorded` is decided by the capture."""
    try:
        return results_record.record_run(cap, run.get("run_id"), run.get("task"), run.get("group"), packed)
    except (OSError, ValueError) as exc:
        raise ContractError(f"{run.get('run_id')}: its capture cannot be read as results_record.py reads it: {exc}")


def check_against_store(run_id, res, store):
    """A recorded entry must keep its mode's invariants (stage1_record.mode_contradiction) and say what the store's
    own run-status.json says, read through run_status.scope_outcome: valid, invalid_reasons, validity_mode and
    scope_violation (GPT review of PR #22, finding 2)."""
    problem = stage1_record.mode_contradiction(res)
    if problem:
        raise ContractError(f"{run_id}: the results entry contradicts its validity mode: {problem}")
    status = _load(os.path.join(store, "captures", run_id, "run-status.json"), "run status")
    try:
        mode, scope = run_status.scope_outcome(status)
    except ValueError as exc:
        raise ContractError(f"{run_id}: {exc}")
    recorded = (res.get("valid"), res.get("invalid_reasons"), res.get("validity_mode"), res.get("scope_violation"))
    stored = (status.get("valid"), [str(r) for r in status.get("invalid_reasons") or []], mode, scope)
    if recorded != stored:
        raise ContractError(f"{run_id}: the results entry (valid, invalid_reasons, validity_mode, scope_violation) "
                            "differs from the store's run-status.json")


def _dispatch_info(results, store, path, final_log=None, final_schedule=None):
    if results.get("schema") != results_record.SCHEMA:
        raise ContractError(f"{path}: results record schema {results.get('schema')!r}, need {results_record.SCHEMA}")
    if not _sha(results.get("schedule_sha256")) or not _sha(results.get("bundle_sha256")):
        raise ContractError(f"{path}: Stage 1 needs the schedule hash and the ENCRYPTED bundle hash (results_record.py "
                            "--bundle)")
    image = results.get("runner_image")
    if not (image is None or (isinstance(image, dict) and set(image) == {"os", "version"})):
        raise ContractError(f"{path}: runner_image is malformed")
    if not isinstance(results.get("stop_file"), bool):  # never defaulted (the GPT review of PR #21, finding 5)
        raise ContractError(f"{path}: stop_file must be present and a boolean")
    try:
        with open(os.path.join(store, "sealed", "schedule.json"), "rb") as h:
            raw = h.read()
    except OSError:
        raise ContractError(f"{store}: no sealed/schedule.json")
    if hashlib.sha256(raw).hexdigest() != results["schedule_sha256"]:
        raise ContractError(f"{path} was not written from the store {store} (sealed schedule differs)")
    try:
        sealed = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise ContractError(f"{store}: sealed/schedule.json is malformed")
    runs = sealed.get("runs") if isinstance(sealed, dict) else None
    if not isinstance(runs, list) or not all(isinstance(r, dict) for r in runs):
        raise ContractError(f"{store}: the sealed schedule has no runs")
    if not outage_evidence.same(results["stop_file"], os.path.exists(os.path.join(store, "sealed", "STOP"))):
        # A6.10 (GPT round 4, 1.4): the record says what the store holds, as results_record.build reads it.
        raise ContractError(f"{path}: stop_file is not what the store holds (STORE/sealed/STOP)")
    dispatch = {"schedule_sha256": results["schedule_sha256"], "bundle_sha256": results["bundle_sha256"],
                "runner_image": image, "stop_file": results["stop_file"]}
    if sealed.get("kind") == schedule.STAGE1_BLOCK_KIND:
        # H4 (STAGE1-RECORD.md A5.11, A5.12): a per-block Stage 1 dispatch store is read only with the final Stage 1
        # schedule and the final block log, through the one check merge also uses (schedule.check_dispatch_log).
        if final_log is None or final_schedule is None:
            raise ContractError(f"{store}: a per-block Stage 1 store needs --stage1-schedule and --block-log (the "
                                "final Stage 1 schedule and block log)")
        path = os.path.join(store, "sealed", schedule.BLOCK_LOG_NAME)
        try:
            with open(path, "rb") as h:
                own = h.read() if not os.path.islink(path) else None
        except OSError:
            own = None
        try:
            log = schedule.check_dispatch_log(sealed, own, final_log, final_schedule)
            # A6.9 (B3b): the block's closing entry in the final log is the block runner's decision recomputed from
            # this store's captures (stage1_dispatch.closing_problem, the check merge applies too).
            problem = stage1_dispatch.closing_problem(schedule.parse_block_log(final_log), final_schedule,
                                                      sealed["block"],
                                                      lambda run_id: os.path.join(store, "captures", run_id),
                                                      results["stop_file"])
        except schedule.BlockLogError as exc:
            raise ContractError(f"{store}: {exc}")
        if problem:
            raise ContractError(f"{store}: {problem}")
    return dispatch, {r.get("run_id"): r for r in runs}


def _runner_options(capture, run, stop_file):
    """stage1_dispatch.capture_options, a decision record that contradicts its capture refused (A6.12)."""
    try:
        return stage1_dispatch.capture_options(capture, run, stop_file)
    except stage1_dispatch.DispatchError as exc:
        raise ContractError(str(exc)) from None


def build(dispatches, scores_dir, final_log=None, final_schedule=None):
    """dispatches: [(results record path, store path)]. Returns the attempts object for stage1_record.resolve.
    final_log and final_schedule: the final Stage 1 block log (bytes) and the final Stage 1 schedule (parsed), both
    required when a store holds a per-block Stage 1 schedule."""
    if final_schedule is not None and (not isinstance(final_schedule, dict)
                                       or final_schedule.get("kind") != schedule.STAGE1_KIND
                                       or schedule.validate(final_schedule)):
        raise ContractError("--stage1-schedule is not a valid Stage 1 schedule")
    if not os.path.isdir(scores_dir):
        raise ContractError(f"--scores {scores_dir} is not a directory")
    attempts, blind_ids, inventories = {}, set(), {}
    for path, store in dispatches:
        results = _load(path, "results record")
        dispatch, sealed = _dispatch_info(results, store, path, final_log, final_schedule)
        try:
            packed = results_record.packed_placeholders(store, list(sealed))
        except (OSError, ValueError) as exc:
            raise ContractError(f"{store}: the evidence manifest cannot be read as results_record.py reads it: {exc}")
        entries = results.get("runs")
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise ContractError(f"{path}: runs is not a list of objects")
        if sorted(str(e.get("run_id")) for e in entries) != sorted(str(r) for r in sealed):
            raise ContractError(f"{path}: the record does not list exactly the store's scheduled runs")
        for res in entries:
            run_id = res["run_id"]
            run = sealed[run_id]
            if run_id in attempts:
                raise ContractError(f"{run_id} appears in two dispatches")
            if res.get("recorded") is True:
                lacking = [k for k in RECORDED_KEYS if k not in res]
                if lacking:
                    raise ContractError(f"{run_id}: the results entry lacks {lacking[:3]} (not results_record.py v3)")
                if res["validity_mode"] != stage1_record.SCOPE_OUTCOME_MODE:
                    # Amendment A2 (H2): under the Phase 3.2 rules a scope violation is never scored, so the record
                    # could not report fully_correct and strictly_correct separately (DESIGN.md §5, item 1).
                    raise ContractError(f"{run_id}: recorded under validity mode {res['validity_mode']!r}; a Stage 1 "
                                        f"run must be recorded under {stage1_record.SCOPE_OUTCOME_MODE} (H2)")
                check_against_store(run_id, res, store)
            stage1_record.check_timeout(run_id, res)
            record = results_record._load(os.path.join(store, "captures", run_id, "run-record.json"))
            if res.get("recorded") is True and record is not None:
                # A6.11 (breaker 5, F7): the one run-record check analyze.py applies too (identity, timeout); a record
                # present but unreadable was refused just above (check_timeout: its absence is not proven).
                problem = run_status.scheduled_run_record_problem(run, record)
                if problem:
                    raise ContractError(f"{run_id}: {problem}")
            cap = os.path.join(store, "captures", run_id)
            rebuilt = capture_record(cap, run, packed.get(run_id))
            if not outage_evidence.same(rebuilt, res):  # A6.11 (F1): type-strict, never ==, where 1 == True
                # A6.10 (GPT round 4, 1.4): every store kind, unconditionally: an entry that says `recorded: false`
                # beside a recorded capture (or differs in any other field) would move a run out of the counts.
                differ = sorted(k for k in set(rebuilt) | set(res) if not outage_evidence.same(rebuilt.get(k, "?"),
                                                                                                 res.get(k, "?")))
                raise ContractError(f"{run_id}: the results entry is not what its capture gives, as results_record.py "
                                    f"reads it ({', '.join(differ[:5])} differ): a results entry never contradicts its "
                                    "capture")
            score = None
            hidden_path = os.path.join(cap, "hidden-score.json")
            if os.path.exists(hidden_path):
                hidden = _load(hidden_path, "hidden score")
                try:
                    analyze.check_hidden_score(hidden, run.get("task"), run_id)
                except analyze.AnalysisError as exc:
                    raise ContractError(str(exc))
                if hidden["evaluation_status"] == "valid":
                    signature = (hidden["inventory_sha256"], tuple(sorted(hidden["hidden_checks"])),
                                 tuple(sorted(hidden["baseline_outcomes"])))
                    if inventories.setdefault(run.get("task"), signature) != signature:
                        raise ContractError(f"{run_id}: evaluated against a different inventory than other "
                                            f"{run.get('task')} runs")
                score = lift_score(hidden)
            review, blind = None, run.get("blind_id")
            if not isinstance(blind, str) or not blind or blind in blind_ids:
                raise ContractError(f"{run_id}: missing or duplicate blind_id in the sealed schedule")
            blind_ids.add(blind)
            score_path = os.path.join(scores_dir, blind, "score.json")
            if os.path.exists(score_path):
                filled = _load(score_path, "score file")
                if filled.get("blind_id") != blind:
                    raise ContractError(f"{score_path}: blind_id {filled.get('blind_id')!r} does not match its "
                                        "directory")
                review = review_entry(filled)
            invocation = inspect_invocation.inspect_run(cap) if res.get("recorded") is True else {"missing": True}
            if not invocation.get("missing"):
                invocation["disagrees_with_harness"] = (res.get("invoked") is not invocation["called"]
                                                        or res.get("loaded") is not invocation["loaded"])
            attempts[run_id] = {"results": res, "score": score, "review": review, "invocation": invocation,
                                "dispatch": dispatch, "capture": outage_evidence.capture_facts(cap),
                                # A6.9 (B3b): for every store, per-block or whole-stage; the resolver checks each
                                # block's closing entry against these (stage1_record.closing_rule).
                                # A6.12: the runner's recorded decision (or, without a record, what the capture
                                # allows without a STOP file).
                                "runner_options": _runner_options(cap, run, results["stop_file"]),
                                # A6.10 (1.4): the entry rebuilt from the capture, which the resolver requires and
                                # compares with `results`.
                                "capture_record": rebuilt}
    for name in sorted(os.listdir(scores_dir)):
        if name not in blind_ids and os.path.exists(os.path.join(scores_dir, name, "score.json")):
            raise ContractError(f"score directory {name} is not a scheduled blind id of these dispatches")
    return attempts


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dispatch", nargs=2, action="append", required=True, metavar=("RESULTS_JSON", "STORE"))
    p.add_argument("--scores", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--block-log", help="the final Stage 1 block log; required for per-block Stage 1 stores (H4)")
    p.add_argument("--stage1-schedule", help="the final Stage 1 schedule; required for per-block Stage 1 stores (H4)")
    args = p.parse_args(argv)
    try:
        final_log = final_schedule = None
        if args.block_log:
            with open(args.block_log, "rb") as h:
                final_log = h.read()
        if args.stage1_schedule:
            with open(args.stage1_schedule, encoding="utf-8") as h:
                final_schedule = json.load(h)
        attempts = build([tuple(d) for d in args.dispatch], args.scores, final_log, final_schedule)
    except (OSError, ValueError) as exc:
        print(f"[stage1-inputs] refused: {exc}", file=sys.stderr)
        return 2
    except (TypeError, KeyError, AttributeError) as exc:  # malformed shapes the checks above did not foresee
        print(f"[stage1-inputs] refused: malformed input ({type(exc).__name__})", file=sys.stderr)
        return 2
    with open(args.out, "w", encoding="utf-8") as h:
        json.dump(attempts, h, indent=2, sort_keys=True)
        h.write("\n")
    print(f"[stage1-inputs] {len(attempts)} attempts from {len(args.dispatch)} dispatch(es); written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
