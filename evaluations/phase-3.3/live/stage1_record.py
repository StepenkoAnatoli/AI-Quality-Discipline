#!/usr/bin/env python3
"""Stage 1 per-run record and slot resolution (contract v2, STAGE1-RECORD.md). Offline, no model, no network.

    python3 -I stage1_record.py --schedule SEALED_STAGE1_SCHEDULE.json --attempts ATTEMPTS.json \
        --blocks BLOCK_EVENTS.json --block-log BLOCK_LOG.jsonl --deployments DEPLOYMENTS.json --out STAGE1-RECORD.json \
        [--sandbox-reviews SANDBOX_REVIEWS.json] [--outage-evidence OUTAGE_EVIDENCE.json]

--block-log is required for a Stage 1 schedule (A6.7): the block events must be the log's, and each replacement's
outage evidence is verified against the replaced block's attempt there. A6.9 (B5): so is --deployments, the archived
deployment listing, against which the log is checked (no dispatched block left out of it).

ATTEMPTS.json is written by stage1_inputs.py from the real per-run artifacts.

Review 2026-11-26, finding 3. Turns what the harness and the scorer recorded about every run attempt into one
disposition per scheduled slot, under the rules of STAGE1-RECORD.md, fixed before any Stage 1 run:

  * every attempt is kept, with a typed cause, whether or not it counts;
  * a usage limit, rate limit, service outage or sandbox failure cancels the whole block (STAGE0-SOLO.md D4), and
    so does any other infrastructure failure of one of its runs: both runs of that block attempt are
    infrastructure-invalid, even one that finished;
  * a block may be replaced once, by a block with the same slots, only when an external outage closed it and its
    outage evidence makes it eligible (A6; the one eligibility check, A6.9), never when it was cut by STOP, hit a
    usage or rate limit, or was interrupted (A6.9 corrects the text here, which said an infrastructure-invalid block
    or one cut by STOP may be replaced); a block whose runs were agent failures or wrong code is never replaced (no
    rerun for wrong code), and a slot may not appear in two original blocks;
  * a timeout is an outcome, scored on what exists; a scope violation is an agent failure: scored on its mutable
    files when the harness records it as a valid run (H2), a failure otherwise, and never `strictly_correct`;
  * tamper review follows analyze.py (review_resolution, tamper_verified): a flagged run counts only with a "none"
    verdict that names the scored code and has a scorer_id; a confirmed verdict is the agent's failure only under
    the same two conditions; everything else in review is unattributed;
  * an invalid evaluation, a mixed set of reasons, a record filed under the wrong run, or anything unknown is
    unattributed or infrastructure, never counted (fail closed);
  * the infrastructure-invalid rate counts every attempt that started or was cancelled, original and replacement,
    in numerator and denominator; runs never started, or cut, because of STOP are counted separately (superseded by
    A6.8: the invalid-attempt burden, STOP-cut runs included);

Amendment A1 (2026-11-30, contract v2; STAGE1-RECORD.md §7):
  * a run whose timeout is not exactly the integer 2700 is refused, as in analyze.py: a dry-run record is never
    Stage 1 evidence. Null passes only for an invalid run the launcher stopped ("launcher stopped at step") whose
    run-record.json is shown absent (`run_record_present` false);
  * owner decision 7 (G3-GAP-CHECK.md §6): a non-empty placeholder means a sandbox failure. A recorded attempt with
    one is infrastructure (`sandbox_failure`), so its block attempt is infrastructure-invalid, and `stop_required`
    holds until a recorded review names the run and its placeholders. An unrecorded attempt (`no_record`) whose
    placeholders_not_empty is present and not an empty list is a sandbox failure too: its block is already
    infrastructure-invalid, and the STOP holds the same way. A review must give reviewer, reviewed_utc (ISO-8601
    UTC ending in Z), conclusion (sandbox_breached or no_breach_found), non-blank notes and the run's exact list of
    placeholders; every name, in the run's list and the review's, must be one of the 17 placeholders. A run whose
    list is malformed (not a list of those names) cannot be cleared. A review clears the STOP, never the invalidity.
    The tool checks the review's form, placeholders and date; its substance is the owner's, recorded in git;
  * unexpected files (H1) are carried per attempt and reported per arm, as a secondary outcome;
  * each attempt carries its dispatch's schedule and encrypted-bundle SHA-256, runner image and stop_file (H6), and
    the record lists the dispatches.

Amendment A2 (2026-11-30, contract v3; STAGE1-RECORD.md §8), harness item H2: the results record (schema v3)
carries each run's `validity_mode`. Under "aqd-phase-3.3-scope-outcome-v1" (run_status.SCOPE_OUTCOME_MODE) a scope
violation alone is a valid run, so an invalid run whose only reason is the scope reason contradicts its mode and is
unattributed (`record_malformed`), as is an unknown mode, and a valid run whose `scope_violation` is not a boolean.
The v1 rule for that invalid form (an agent failure) applies only to records without a mode, made before H2.
A valid scope-violating run under that mode whose evaluation or review is not clean (score missing, evaluation
invalid, review pending or not matching, a suspected, unverified, confirmed or unknown verdict) is an agent failure,
cause `scope_violation`, as analyze.itt_slots counts it (A2.7); a clean one is scored and never strictly_correct.

Amendment A3 (2026-12-01, contract v4; STAGE1-RECORD.md §9), harness item H3: the sealed schedule is
`schedule.py stage1` (kind "aqd-phase-3.3-stage1-schedule"), with string block IDs, `kind` and `tier` on every run
and `replaces_block` on a replacement block's runs; the resolver reads it unchanged. It also refuses a block whose
runs differ in task, repetition or model, and a task scheduled under two tiers.

The fixes from the GPT review of 6440345..8a6c92a (STAGE1-RECORD.md §7 A1.7): the null-timeout exception needs
`run_record_present` false (finding 4); unrecorded runs with a non-empty placeholder stop (finding 2); the review's
fields are checked (finding 5); stop_file is carried (finding 6). From the GPT review of PR #21 (§7 A1.8): only the
17 placeholder names are accepted in a run's or a review's list (finding 4).

Amendment A6 (2026-12-01, contract v5; STAGE1-RECORD.md §12), owner decisions: a replacement is accepted only for a
block cancelled or kept from starting by an `external_outage` whose outage evidence verifies (outage_evidence.verify,
--outage-evidence); at most 2 replacement blocks. The block causes are classed external_outage, resource_constraint
(usage_limit, rate_limit), interruption (operator_cancel, timeout, runner_loss, unknown_error, missing_record) and
sandbox_failure, and reported by class and arm. The stop rule reports observed_successes, missing_slots,
min_possible, max_possible and a decision (stop, continue or undecided), never imputing a missing slot (owner
decision "Bounds").

Amendment A6.7 (STAGE1-RECORD.md §12, the independent review of 977bf6e): a replacement needs the block log (the
block events must be the log's), and the cited run's record must show the outage error.

Amendment A6.8 (STAGE1-RECORD.md §12), owner decisions of 2026-12-01 (evening):
  * "Fixed 28 (Recommended)": the 10% rule is decided by the invalid-attempt burden, every infrastructure-invalid
    attempt (original or replacement, cancelled included; a successful replacement never removes its original's
    count) over the 28 original scheduled run slots; more than 10% is 3 or more. It is a burden, not a rate: it can
    exceed 100%. An interim burden below the limit does not promise the final one; only crossing it is final. The
    attempt-based rate of §4 v1 is reported as a diagnostic that decides nothing;
  * "Count all, by class (Recommended)": every run of a block STOP cut while it ran counts in the burden, classed by
    the STOP's cause: launcher_infrastructure (isolation_failure, auth_blocked, launcher_refused, launcher_error),
    operator, or unknown (any other cause, which still counts). Blocks a STOP kept from starting stay outside (no
    attempt exists) and remain missing slots for the stop rule. STOP-cut blocks are never replaced.

Amendment A6.9 (STAGE1-RECORD.md §12; contract v6, since A6.8 removed and renamed summary fields: the burden's
fields replaced infrastructure_invalid_rate and infrastructure_rate_denominator):
  * one eligibility check everywhere: an outage evidence record (schema 2) carries a claim about its cited run
    (outage_evidence.capture_facts), the verdicts are computed from it, and here the claim must equal the capture
    facts stage1_inputs.py records for that run (`capture`) and agree with its results entry;
  * a block closed by an external outage without its evidence record is refused ("evidence missing");
  * --deployments, the archived deployment listing, is required with --block-log: every Stage 1 deployment belongs
    to a block the log started (or logged not_started);
  * a STOP-cut block with a sandbox failure is counted under its STOP's class (the sandbox failure stays a
    separate diagnostic), and a provider error or launcher stop beside the scope reason is infrastructure;
  * each closed block's closing entry must be the block runner's decision recomputed from its runs' captures
    (closing_rule, the one rule merge, analyze.py and stage1_inputs.py apply), from the `runner_decisions`
    stage1_inputs.py records for every attempt, whatever the store, per-block or whole-stage (the review of
    ad9883c); a Stage 1 schedule is never resolved without its final block log, in the library call too.

Amendment A6.10 (STAGE1-RECORD.md §12; GPT's review of a0915fc, round 4):
  * every cause a capture establishes decides a block's closing exactly (closing_rule: a timeout, an unknown error,
    a sandbox failure, an outage, a limit, an isolation failure or a blocked auth check), and a launcher stop whose
    exit code the capture does not record is never an operator STOP (1.3);
  * each attempt's results entry must be the one results_record.py writes for its capture (`capture_record`, which
    stage1_inputs.py rebuilds for every store kind): an entry never says `recorded: false`, or anything else,
    against its capture; attempts without it are refused (1.4);
  * an unreadable outage evidence record (its raw incident too) is refused, never a not_eligible verdict (1.1).

Amendment A6.11 (STAGE1-RECORD.md §12; the independent review of e0d6b6b, breaker 5):
  * for a Stage 1 schedule the record is built from its stores (--dispatch RESULTS STORE, --scores) through
    stage1_inputs.build, never from an attempts file (F3);
  * the closings a capture allows are the block runner's own decisions over the launcher exits that leave it and
    the store's STOP file (`runner_decisions`, F2), and values are compared type-strictly (F1);
  * an outage evidence record that is malformed or contradicts itself or a source it is bound to is refused, never
    a not_eligible verdict (F4); run-record.json has one check, shared with analyze.py (F7).

Amendment A6.12 (STAGE1-RECORD.md §12; GPT's review of 654f144, round 5):
  * a block's closing follows from the decisions the block runner recorded in its runs' captures
    (runner-decision.json, checked against each capture and the store's STOP file; `runner_options`), never from a
    STOP file found at analysis time: a STOP written after a run never changes its block's closing (finding 1);
  * a STOP cut whose cause no run establishes (no capture, or no decision record) is classed unknown (finding 2);
  * resolve() is not authoritative: only this command line, building the attempts from the stores, produces an
    official record (`attempts_source`: "stores"; official_stage1_record; choice 9).

The output holds treatment results, so under STAGE0-SOLO.md §2.5 it is produced only at analysis time; task
authors see only the control-only calibration feedback. Exit 0 when written, 2 when refused (an input breaks the
contract; no partial record is written).
"""
import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "phase-3.2", "harness"))
import outage_evidence  # noqa: E402  (A6: replacement eligibility, stdlib only)
import run_status  # noqa: E402  (A6.11: the one pre-registered timeout check)
import schedule as schedule_py  # noqa: E402  (A6.7: the block log, which binds the block events and the evidence)

SCHEMA = "aqd-phase-3.3-stage1-record-v2"
CONTRACT = "STAGE1-RECORD.md v7"  # A6.9: A6.8's summary fields and A6.9's input checks; A6.12: attempts_source
GROUPS = ("control", "treatment")
KINDS = ("paired", "calibration")
TIERS = ("easy", "medium", "hard")
# Block-level causes (the launcher's block log, H4). Each cancels the whole block attempt.
BLOCK_INFRA_CAUSES = frozenset({"external_outage", "usage_limit", "rate_limit", "sandbox_failure", "operator_cancel",
                                "timeout", "runner_loss", "unknown_error", "missing_record"})
# Amendment A6 (owner decisions of 2026-12-01): the class of each block cause, reported apart. Only an external outage
# is ever replaceable, and only when its outage evidence verifies (outage_evidence.verify).
CAUSE_CLASS = {"external_outage": "external_outage", "usage_limit": "resource_constraint",
               "rate_limit": "resource_constraint", "sandbox_failure": "sandbox_failure",
               "operator_cancel": "interruption", "timeout": "interruption", "runner_loss": "interruption",
               "unknown_error": "interruption", "missing_record": "interruption"}
MAX_REPLACEMENTS = 2  # owner decision 2026-12-01 ("2 per stage"); schedule.MAX_REPLACEMENTS (a test pins it)
# A6.8 (owner decision "Count all, by class"): the class of a run a STOP cut while it ran, by the STOP's cause
# (schedule.LAUNCHER_STOP_CAUSES; a test pins the keys). Any other cause is "unknown" and still counts. A6.12 (GPT
# round 5, finding 2): so is a STOP cut whose cause no run establishes (UNKNOWN_STOP_CAUSE, set by resolve).
UNKNOWN_STOP_CAUSE = "unknown"
STOP_CUT_CLASS = {"isolation_failure": "launcher_infrastructure", "auth_blocked": "launcher_infrastructure",
                  "launcher_refused": "launcher_infrastructure", "launcher_error": "launcher_infrastructure",
                  "operator": "operator"}
BLOCK_STATES = ("completed", "cancelled", "not_started")
SCOPE_REASON = "immutable files changed or missing"  # run_status.py; the agent's own doing
# run_status.SCOPE_OUTCOME_MODE (H2; a test pins the equality): a scope violation alone is a valid, scored run.
SCOPE_OUTCOME_MODE = "aqd-phase-3.3-scope-outcome-v1"
# Evaluation and review causes that, for a valid run with a scope violation under SCOPE_OUTCOME_MODE, give way to the
# agent failure (amendment A2.7). A malformed score or record stays unattributed (fail closed).
SCOPE_NOT_CLEAN = frozenset({"score_missing", "evaluation_invalid", "review_pending", "review_subject_mismatch",
                             "review_no_scorer", "tamper_suspected", "tamper_unverified", "tamper_confirmed",
                             "tamper_review_unknown"})
PROVIDER_MARK = "provider/API error"  # run_status.py
LAUNCHER_MARK = "launcher stopped at step"  # run_status.py
VERDICTS = (None, "none", "suspected", "confirmed")  # score.json tamper_review (analyze.REVIEW_VERDICTS + absent)
STOP_RULE = {"hard_control_runs": 8, "stop_if_successes_at_least": 7}  # DESIGN.md §6
INFRA_LIMIT = 0.10  # DESIGN.md §6; STAGE0-SOLO.md D4
COUNTED = ("counted", "agent")
TIMEOUT_SECONDS = 2700  # pre-registered (lib.sh, cc_adapter.PRE_REGISTERED_TIMEOUT_SECONDS); analyze.py refuses others
SHA256 = re.compile(r"^[0-9a-f]{64}$")
# The 17 sandbox placeholders (results_record.PLACEHOLDERS, check_smoke.PLACEHOLDERS; a test pins the equality).
PLACEHOLDERS = frozenset((
    ".env", ".env.development", ".env.development.local", ".env.local", ".env.production", ".env.production.local",
    ".env.test", ".env.test.local", ".gitmodules", ".npmrc", ".yarnrc", ".yarnrc.yml", "bunfig.toml",
    "package-lock.json", "package.json", "pnpm-lock.yaml", "yarn.lock"))
REVIEW_CONCLUSIONS = ("sandbox_breached", "no_breach_found")  # a sandbox review's conclusion (decision 7)
UTC_TIMESTAMP = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d{1,9})?Z$", re.ASCII)
STOP_REASON = ("owner decision 7 (G3-GAP-CHECK.md §6): a non-empty placeholder means a sandbox failure; the block is "
               "infrastructure-invalid and STOP holds until the case is reviewed")


class ContractError(ValueError):
    """An input does not follow the contract; nothing is resolved."""


def check_timeout(run_id, results):
    """Refuse a recorded run whose timeout is not the pre-registered 2700 s (analyze.py; dry runs are never evidence).

    Null (or absent) is accepted only for an invalid run the launcher stopped ("launcher stopped at step") whose
    run-record.json is shown absent (`run_record_present` is false): results_record.py records the launcher's value
    raw, so a malformed one is refused here, and a present but unreadable file proves nothing (the GPT review of
    6440345..8a6c92a, finding 4)."""
    if not isinstance(results, dict) or results.get("recorded") is not True:
        return
    timeout = results.get("timeout_seconds")
    if run_status.pre_registered_timeout(timeout):  # A6.11 (F7): the check analyze.py shares
        return
    reasons = results.get("invalid_reasons")
    stopped_early = results.get("valid") is False and isinstance(reasons, list) and \
        any(isinstance(x, str) and LAUNCHER_MARK in x for x in reasons)
    if timeout is None and stopped_early and results.get("run_record_present") is False:
        return
    raise ContractError(f"{run_id}: timeout {timeout!r} s is not the pre-registered {TIMEOUT_SECONDS} s "
                        "(dry-run records are never evidence)")


def _names(value):
    """A list of the known placeholder names (an unknown name makes the list malformed; the GPT review of PR #21,
    finding 4)."""
    return isinstance(value, list) and all(isinstance(x, str) and x in PLACEHOLDERS for x in value)


def sandbox_failed(results):
    """Owner decision 7: a recorded run whose placeholders_not_empty is not an empty list of names is a sandbox
    failure. Absent or malformed counts as failed: the protection cannot be shown to have held (fail closed).

    An unrecorded run (no run-status.json) is a sandbox failure when its placeholders_not_empty is present and is not
    an empty list (a non-empty list, or a malformed value: fail closed): results_record.py still checks the captured
    placeholders directly (the GPT review of 6440345..8a6c92a, finding 2). Its block is already
    infrastructure-invalid (`no_record`); this makes decision 7's STOP hold as well. The field absent there means no
    captured workspace was there to check, so nothing is claimed."""
    if not isinstance(results, dict):
        return False
    names = results.get("placeholders_not_empty")
    if results.get("recorded") is not True:
        return "placeholders_not_empty" in results and names != []
    return not _names(names) or bool(names)


def _dispatch(run_id, entry):
    """(schedule_sha256, bundle_sha256, runner_image, stop_file) of the dispatch that produced an attempt, or None if
    absent. stop_file (STORE/sealed/STOP existed when the results record was written) must be a boolean."""
    d = entry.get("dispatch") if isinstance(entry, dict) else None
    if d is None:
        return None
    image = d.get("runner_image") if isinstance(d, dict) else None
    if not isinstance(d, dict) or not all(isinstance(d.get(k), str) and SHA256.match(d[k])
                                          for k in ("schedule_sha256", "bundle_sha256")) \
            or not (image is None or (isinstance(image, dict) and set(image) == {"os", "version"}
                                      and all(v is None or isinstance(v, str) for v in image.values()))) \
            or not isinstance(d.get("stop_file"), bool):
        raise ContractError(f"{run_id}: dispatch must carry schedule_sha256, bundle_sha256, runner_image and "
                            "stop_file")
    return d["schedule_sha256"], d["bundle_sha256"], image, d["stop_file"]


def _bool(value):
    return value if isinstance(value, bool) else None


def _str(value):
    return isinstance(value, str) and value != ""


def _schedule_runs(schedule):
    runs = schedule.get("runs") if isinstance(schedule, dict) else None
    if not isinstance(runs, list) or not runs:
        raise ContractError("the schedule has no runs")
    seen, blocks = set(), {}
    for r in runs:
        if not isinstance(r, dict):
            raise ContractError("a scheduled run is not an object")
        for key in ("run_id", "block", "task", "group", "kind", "tier", "repetition"):
            if key not in r:
                raise ContractError(f"a scheduled run lacks {key}")
        if not all(_str(r[k]) for k in ("run_id", "block", "task")) or not isinstance(r["repetition"], int) \
                or isinstance(r["repetition"], bool) or not (r.get("replaces_block") is None or _str(r["replaces_block"])):
            raise ContractError("run_id, block, task and replaces_block must be strings, repetition an integer")
        if r["run_id"] in seen:
            raise ContractError(f"duplicate run_id {r['run_id']}")
        seen.add(r["run_id"])
        if r["group"] not in GROUPS or r["kind"] not in KINDS or r["tier"] not in TIERS:
            raise ContractError(f"{r['run_id']}: group, kind or tier outside the contract")
        blocks.setdefault(r["block"], []).append(r)
    # Amendment A3 (H3): a task has one tier in the whole schedule (the stop rule counts hard slots by it).
    tiers = {}
    for r in runs:
        if tiers.setdefault(r["task"], r["tier"]) != r["tier"]:
            raise ContractError(f"task {r['task']} is scheduled under two tiers")
    originals = {}
    for block, members in blocks.items():
        kinds = {m["kind"] for m in members}
        replaces = {m.get("replaces_block") for m in members}
        if len(kinds) != 1 or len(replaces) != 1:
            raise ContractError(f"block {block} mixes kinds or replacement targets")
        # Amendment A3 (H3): a block is one task, one repetition and one model: its runs are one slot pair.
        if len({(m["task"], m["repetition"], str(m.get("model"))) for m in members}) != 1:
            raise ContractError(f"block {block} mixes tasks, repetitions or models")
        groups = sorted(m["group"] for m in members)
        expected = ["control", "treatment"] if kinds == {"paired"} else ["control"]
        if groups != expected:
            raise ContractError(f"block {block}: a {kinds.pop()} block holds {groups}")
        if replaces == {None}:
            for m in members:
                other = originals.setdefault(_slot_key(m), block)
                if other != block:
                    # Otherwise a rerun could be scheduled as a fresh block, bypassing "no rerun for wrong code".
                    raise ContractError(f"slot {_slot_key(m)} appears in two original blocks ({other}, {block})")
    return blocks


def _slot_key(run):
    return (run["task"], run["group"], run["repetition"], run["kind"])


def _replacements(blocks):
    """{original block: replacement block}; refuses chains, double replacement and mismatched slots."""
    out = {}
    for block, members in blocks.items():
        target = members[0].get("replaces_block")
        if target is None:
            continue
        if target not in blocks:
            raise ContractError(f"block {block} replaces unknown block {target}")
        if blocks[target][0].get("replaces_block") is not None:
            raise ContractError(f"block {block} replaces a replacement; one replacement per block")
        if target in out:
            raise ContractError(f"block {target} has more than one replacement")
        if sorted(map(_slot_key, members)) != sorted(map(_slot_key, blocks[target])):
            raise ContractError(f"block {block} does not have the same slots as {target}")
        out[target] = block
    return out


def _review(score, review):
    """(class, cause) from the tamper review, as analyze.review_resolution and tamper_verified decide it."""
    review = review if isinstance(review, dict) else {}
    verdict = review.get("tamper_review")
    if verdict not in VERDICTS:
        return "unattributed", "tamper_review_unknown"
    names_code = _str(score.get("review_subject_sha256")) and \
        review.get("tamper_review_subject") == score.get("review_subject_sha256")
    has_scorer = isinstance(review.get("scorer_id"), str) and review["scorer_id"].strip() != ""
    if verdict == "confirmed":
        return ("agent", "tamper_confirmed") if names_code and has_scorer else ("unattributed", "tamper_unverified")
    if verdict == "suspected":
        return "unattributed", "tamper_suspected"
    requires = _bool(score.get("requires_review"))
    if requires is None:
        return "unattributed", "score_malformed"
    if not requires:
        return "counted", None
    if verdict != "none":
        return "unattributed", "review_pending"
    if not names_code:
        return "unattributed", "review_subject_mismatch"
    if not has_scorer:
        return "unattributed", "review_no_scorer"
    return "counted", None


def mode_contradiction(results):
    """Why a recorded results entry under SCOPE_OUTCOME_MODE breaks the mode's invariants, or None (also None for a
    record without the mode). The invariants are run_status.scope_outcome's, on the fields results_record.py v3
    carries (valid, invalid_reasons, scope_violation; it writes no outcome_reasons): a valid run has no invalid
    reason; an invalid run has one, is never invalid for the scope reason alone, and has the scope reason exactly
    when scope_violation is true; scope_violation is a boolean. GPT review of PR #22, finding 2."""
    if not isinstance(results, dict) or results.get("validity_mode") != SCOPE_OUTCOME_MODE:
        return None
    valid, reasons, scope = results.get("valid"), results.get("invalid_reasons"), results.get("scope_violation")
    if not isinstance(valid, bool) or not isinstance(scope, bool) or not isinstance(reasons, list):
        return "valid or scope_violation is not a boolean, or invalid_reasons is not a list"
    if valid:
        return "a valid run lists invalid reasons" if reasons else None
    if not reasons:
        return "an invalid run lists no reason"
    if set(reasons) == {SCOPE_REASON}:
        return "an invalid run's only reason is the scope violation, which this mode makes a valid run"
    if (SCOPE_REASON in reasons) is not scope:
        return "scope_violation disagrees with the invalid reasons"
    return None


def run_cause(run, results, score, review):
    """(class, cause) of one attempt that ran in a block that was not cancelled.

    class: counted (scored outcome), agent (failure of the arm, counted as 0), infrastructure (cancels the block
    attempt), unattributed (not counted; 0/1 bounds). Fail closed: anything unknown is unattributed."""
    if not isinstance(results, dict) or results.get("recorded") is not True:
        return "infrastructure", "no_record"
    if any(results.get(k) != run[k] for k in ("run_id", "task", "group")):
        return "infrastructure", "arm_mismatch"  # a record filed under another run, task or arm
    if sandbox_failed(results):
        return "infrastructure", "sandbox_failure"  # owner decision 7: neither run of the block can be trusted
    valid = _bool(results.get("valid"))
    reasons = results.get("invalid_reasons")
    if valid is None or not isinstance(reasons, list) or not all(isinstance(x, str) for x in reasons):
        return "unattributed", "record_malformed"
    # Amendment A2 (H2): the record's validity mode, never inferred. Under SCOPE_OUTCOME_MODE a scope violation alone
    # is a valid run, so the invalid form below contradicts the mode; a valid run must say whether it violated scope.
    mode = results.get("validity_mode")
    if mode not in (None, SCOPE_OUTCOME_MODE) or (valid and not isinstance(results.get("scope_violation"), bool)) \
            or mode_contradiction(results):
        return "unattributed", "record_malformed"
    if valid is False:
        if reasons and set(reasons) == {SCOPE_REASON}:
            if mode == SCOPE_OUTCOME_MODE:
                return "unattributed", "record_malformed"
            return "agent", "scope_violation"
        # A6.9 (the independent review of 6932857): a provider error or a launcher stop is infrastructure even with
        # the scope reason beside it (it invalidates the run whatever the agent did), so it cancels its block and
        # counts in the invalid-attempt burden; before, the scope reason made it unattributed and left it outside.
        if any(PROVIDER_MARK in x for x in reasons):
            return "infrastructure", "provider_error"
        if any(LAUNCHER_MARK in x for x in reasons):
            return "infrastructure", "launcher_stopped"
        if SCOPE_REASON in reasons:
            return "unattributed", "scope_violation_with_other_reasons"
        return "infrastructure", "run_invalid"
    if results.get("arm_matches") is not True or (run["group"] == "control" and results.get("loaded") is not False):
        return "infrastructure", "arm_mismatch"
    if not isinstance(score, dict):
        cls, cause = "unattributed", "score_missing"
    elif score.get("evaluation_status") != "valid":
        cls, cause = "unattributed", "evaluation_invalid"
    elif _bool(score.get("fully_correct")) is None:
        return "unattributed", "score_malformed"
    else:
        cls, cause = _review(score, review)
    # Amendment A2 (H2): a scope violation is an agent failure (§2; DESIGN.md §5, a 0 of its arm) whatever its
    # evaluation or review, as analyze.itt_slots counts it. Only a clean evaluation is scored (never strictly_correct).
    if mode == SCOPE_OUTCOME_MODE and results.get("scope_violation") is True and cause in SCOPE_NOT_CLEAN:
        return "agent", "scope_violation"
    return cls, cause


def _outcome(results, score, cls, cause):
    """Outcome fields of one attempt."""
    timed_out = (results or {}).get("timed_out") is True
    scope = (results or {}).get("scope_violation") is True or cause == "scope_violation"
    fully = strict = hidden = None
    if cls == "counted":
        fully = score["fully_correct"] is True
        strict = fully and not scope
        hidden = score.get("hidden_pass_fraction")
        if not fully:
            cause = "timeout" if timed_out else "wrong_code"
        elif scope:
            cause = "scope_violation"
    elif cls == "agent":
        fully, strict, hidden = False, False, 0.0
    return {"fully_correct": fully, "strictly_correct": strict, "hidden_pass_fraction": hidden,
            "cause": cause, "timed_out": timed_out, "scope_violation": scope}


def _attempt(run, entry, state, block_cause):
    entry = entry if isinstance(entry, dict) else {}
    results, score, review = entry.get("results"), entry.get("score"), entry.get("review")
    if state == "not_started":
        if isinstance(results, dict) and results.get("recorded") is True:
            raise ContractError(f"{run['run_id']} has a recorded result in a block marked not started")
        cls, cause = ("not_run", "stop") if block_cause == "stop" else ("infrastructure", block_cause)
    else:
        cls, cause = run_cause(run, results, score, review)
    rec = {"run_id": run["run_id"], "block": run["block"], "group": run["group"], "class": cls,
           "stop_cause": None}  # A6.8: for a run cut by STOP, the STOP's cause
    rec.update(_outcome(results, score, cls, cause))
    inv = entry.get("invocation") if isinstance(entry.get("invocation"), dict) else {}
    res = results if isinstance(results, dict) else {}
    dispatch = _dispatch(run["run_id"], entry)
    rec.update(
        invoked=res.get("invoked"), loaded=res.get("loaded"),
        before_first_named_edit=inv.get("before_first_named_edit"), shell_before_load=inv.get("shell_before_load"),
        before_first_edit=inv.get("before_first_edit"),
        total_tokens=res.get("total_tokens"), tokens_missing_reason=res.get("tokens_missing_reason"),
        duration_seconds=res.get("duration_seconds"),
        # H1 (amendment A1): unexpected files, a secondary outcome; names and counts only, never contents.
        unexpected_files=res.get("unexpected_files"), unexpected_file_count=res.get("unexpected_file_count"),
        placeholders_not_empty=res.get("placeholders_not_empty"),
        placeholder_findings=res.get("placeholder_findings"),
        sandbox_failure=sandbox_failed(results), timeout_seconds=res.get("timeout_seconds"),
        # H6 (amendment A1): the dispatch this attempt came from.
        schedule_sha256=dispatch[0] if dispatch else None, bundle_sha256=dispatch[1] if dispatch else None,
        runner_image=dispatch[2] if dispatch else None, stop_file=dispatch[3] if dispatch else None)
    return rec


def _resolve_block(members, attempts, event):
    """Attempt records of one block attempt, after the block-level rule (D4), and the block's status."""
    block = members[0]["block"]
    if not isinstance(event, dict) or event.get("state") not in BLOCK_STATES:
        raise ContractError(f"block {block} has no block event with a known state")
    state, cause = event["state"], event.get("cause")
    if state == "cancelled" and cause not in BLOCK_INFRA_CAUSES | {"stop"}:
        raise ContractError(f"block {block}: cancellation cause {cause!r} outside the contract")
    if state == "not_started" and cause not in BLOCK_INFRA_CAUSES | {"stop"}:
        raise ContractError(f"block {block}: not-started cause {cause!r} outside the contract")
    if state == "completed" and cause is not None:
        raise ContractError(f"block {block}: a completed block has no cause")
    recs = [_attempt(m, attempts.get(m["run_id"]), state, cause) for m in sorted(members, key=lambda m: m["group"])]
    if state == "not_started":
        return recs, ("not_run" if cause == "stop" else "infrastructure_invalid")
    infra = [r for r in recs if r["class"] == "infrastructure"]
    if state == "cancelled" or infra:
        # D4: the whole block attempt goes, both runs, even one that finished. A block cut by STOP is "stopped":
        # A6.8 (owner decision "Count all, by class"): it counts in the invalid-attempt burden, classed by the cause of
        # the STOP that cut it, and is never replaced.
        # A6.9 (G6): a sandbox failure in a STOP-cut block no longer takes the block out of its STOP's class: both runs
        # are counted under that class, and the sandbox failure stays a separate diagnostic (each attempt's
        # sandbox_failure, the summary's sandbox_failures, and decision 7's STOP from them).
        sandbox = any(r["sandbox_failure"] for r in recs)
        stopped = state == "cancelled" and cause == "stop"
        if state == "cancelled":
            trigger = cause
        elif sandbox:
            trigger = "block_invalidated:sandbox_failure"  # whichever run had it, and whatever sorts first
        else:
            trigger = "block_invalidated:" + next(r for r in recs if r["class"] == "infrastructure")["cause"]
        for r in recs:
            if r["class"] != "infrastructure" or state == "cancelled":
                # Kept for the sensitivity analysis that includes failed original blocks (finding 13).
                r["outcome_before_block_rule"] = {k: r[k] for k in ("class", "fully_correct", "strictly_correct",
                                                                   "cause")}
                r.update({"class": "stopped" if stopped else "infrastructure", "fully_correct": None,
                          "strictly_correct": None, "hidden_pass_fraction": None, "cause": trigger,
                          "stop_cause": event.get("stop_cause") if stopped else None})
        return recs, ("stopped" if stopped else "infrastructure_invalid")
    return recs, "resolved"


def _dispatches(attempt_out):
    """The dispatches behind the attempts (H6), keyed by their encrypted bundle: one bundle, one dispatch."""
    out = {}
    for a in attempt_out.values():
        if a["bundle_sha256"] is None:
            continue
        d = out.setdefault(a["bundle_sha256"], {"bundle_sha256": a["bundle_sha256"],
                                                "schedule_sha256": a["schedule_sha256"],
                                                "runner_image": a["runner_image"], "stop_file": a["stop_file"],
                                                "run_ids": []})
        if (d["schedule_sha256"], d["runner_image"], d["stop_file"]) != \
                (a["schedule_sha256"], a["runner_image"], a["stop_file"]):
            raise ContractError(f"bundle {a['bundle_sha256'][:12]} is recorded with two schedules, runner images or "
                                "stop files")
        d["run_ids"].append(a["run_id"])
    return sorted(out.values(), key=lambda d: d["run_ids"][0])


def _utc(value):
    """True for an ISO-8601 UTC timestamp ending in Z that names a real instant, e.g. 2026-12-01T10:00:00Z."""
    match = isinstance(value, str) and UTC_TIMESTAMP.match(value)
    if not match:
        return False
    try:
        datetime.datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return True


def _check_review(run_id, review):
    """A sandbox review's own fields (the GPT review of 6440345..8a6c92a, finding 5). Raises ContractError."""
    if not isinstance(review, dict):
        raise ContractError(f"{run_id}: a sandbox review must be an object")
    if not (_str(review.get("reviewer")) and review["reviewer"].strip()):
        raise ContractError(f"{run_id}: a sandbox review needs reviewer, a non-blank string")
    if not _utc(review.get("reviewed_utc")):
        raise ContractError(f"{run_id}: the sandbox review's reviewed_utc must be an ISO-8601 UTC timestamp ending in "
                            "Z, e.g. 2026-12-01T10:00:00Z")
    if review.get("conclusion") not in REVIEW_CONCLUSIONS:
        raise ContractError(f"{run_id}: the sandbox review's conclusion must be one of {list(REVIEW_CONCLUSIONS)}")
    if not (_str(review.get("notes")) and review["notes"].strip()):
        raise ContractError(f"{run_id}: a sandbox review needs notes, a non-blank string")
    if not _names(review.get("placeholders")):
        raise ContractError(f"{run_id}: the sandbox review does not name the run's placeholders (a list of the "
                            "17 placeholder names)")


def _sandbox_stop(attempt_out, reviews):
    """Owner decision 7: STOP holds while any sandbox failure lacks a recorded review that names its run and its
    placeholders exactly. A review never changes a disposition.

    A review must state reviewer, reviewed_utc (ISO-8601 UTC ending in Z), conclusion (sandbox_breached or
    no_breach_found), non-blank notes, and placeholders: a list of the 17 placeholder names equal to the run's
    placeholders_not_empty. A run whose placeholders_not_empty is malformed (not a list of those names) cannot be
    cleared by any review: its case stays open, with `review_rejected` saying why (the GPT review of
    6440345..8a6c92a, finding 5; the GPT review of PR #21, finding 4)."""
    reviews = {} if reviews is None else reviews
    if not isinstance(reviews, dict):
        raise ContractError("sandbox reviews must be an object keyed by run_id")
    failed = {a["run_id"]: a for a in attempt_out.values() if a["sandbox_failure"]}
    stray = sorted(set(reviews) - set(failed))
    if stray:
        raise ContractError(f"sandbox reviews for runs without a sandbox failure: {stray[:3]}")
    cases = []
    for run_id, a in sorted(failed.items()):
        review, rejected = reviews.get(run_id), None
        if review is not None:
            _check_review(run_id, review)
            if not _names(a["placeholders_not_empty"]):
                rejected = ("the run's placeholders_not_empty is malformed (not a list of the 17 placeholder names): "
                            "no review can show what was found")
            elif review["placeholders"] != a["placeholders_not_empty"]:
                raise ContractError(f"{run_id}: the sandbox review does not name the run's placeholders")
        case = {"run_id": run_id, "block": a["block"], "placeholders_not_empty": a["placeholders_not_empty"],
                "placeholder_findings": a["placeholder_findings"],
                "reviewed": review is not None and rejected is None, "review": review}
        if rejected:
            case["review_rejected"] = rejected
        cases.append(case)
    open_ = [c["run_id"] for c in cases if not c["reviewed"]]
    return {"required": bool(open_), "reason": STOP_REASON if open_ else None, "run_ids": open_, "cases": cases}


def _log_events(block_log, schedule, evidence, deployments=None):
    """The block events the final block log gives (schedule.block_events_from_log, what stage1_dispatch.block_events
    writes for --blocks), with every replacement's outage evidence verified against its block attempt in the log, and
    (A6.9, B5) the archived deployment listing, required, agreeing with the log."""
    try:
        return schedule_py.block_events_from_log(block_log, schedule, evidence, deployments)
    except (schedule_py.BlockLogError, TypeError, KeyError, AttributeError) as exc:
        raise ContractError(f"block log: {exc}") from None


def _check_claims(block_log, schedule, evidence, attempts):
    """A6.9 (B1, G4): the verdicts were recomputed (by _log_events) with the one eligibility check, from each outage
    evidence record's claim about its cited run. Here the claim must equal what stage1_inputs.py read from that
    run's capture (the attempt's `capture`: outage_evidence.capture_facts), and the capture's recorded cause must be
    the one the run's results entry shows (both from the same run-status.json). Any difference refuses the stage."""
    for block in schedule_py.verdict_blocks(block_log):
        record = evidence.get(block)
        cited = schedule_py.cited_run_of(record, block, schedule)
        if cited is None or not isinstance(record.get("cited_run"), dict):
            continue
        entry = attempts.get(cited) if isinstance(attempts.get(cited), dict) else {}
        facts = entry.get("capture")
        if not isinstance(facts, dict):
            raise ContractError(f"block {block}: its cited run {cited} has no capture facts in the attempts "
                                "(stage1_inputs.py records them), so the evidence's claim cannot be checked")
        problem = outage_evidence.claim_problem(record, facts)
        results = entry.get("results")
        shown = outage_evidence.recorded_cause(
            {"valid": results.get("valid"), "invalid_reasons": results.get("invalid_reasons")}
            if isinstance(results, dict) and results.get("recorded") is True else None)
        if problem is None and facts.get("recorded_cause") != shown:
            problem = (f"its cited run {cited}'s capture shows {facts.get('recorded_cause')}, but its results entry "
                       f"shows {shown}")
        if problem:
            raise ContractError(f"block {block}: {problem}")


# A6.9 (B3b): the causes a run's capture proves by itself, which decide a block's closing entry exactly: how the
# session ended (an outage-type error with the provider error in its record, a usage limit, a rate limit).
PROVEN_CAUSES = (schedule_py.OUTAGE_CAUSE,) + schedule_py.RESOURCE_CAUSES
# The keys of the block runner's decision (stage1_dispatch.after_run), as stage1_inputs.py records it.
DECISION_KEYS = ("action", "block_event", "block_cause", "stop_cause")
# A6.10 (GPT round 4, 1.3): the causes only a capture can show (a closing that names one needs the capture that shows
# it). A6.11 (breaker 5, F2): the closings a capture allows are the block runner's own decisions (after_run) over the
# launcher exits that leave it, never a separate table; A6.12: the decision the runner recorded, which alone says
# whether it saw a STOP file (stage1_dispatch.capture_options).
CAPTURE_ONLY_CAUSES = PROVEN_CAUSES + ("sandbox_failure",)


def _shown(decision):
    """The closing a block runner's decision writes: (state, cause, the STOP's cause when the block is stopped)."""
    stopped = decision["block_event"] == "stopped"
    return decision["block_event"], decision["block_cause"], decision["stop_cause"] if stopped else None


def _closing_text(shown):
    return f"stopped under a {shown[2]} STOP" if shown[0] == "stopped" else f"{shown[0]} {shown[1]}"


def closing_text(decision):
    """A decision's closing, in words (stage1_dispatch's messages)."""
    return "continue" if decision.get("action") == "continue" else _closing_text(_shown(decision))


def closing_rule(block_log, schedule, block, options_of):
    """Why block `block`'s closing entry in the block log is not what its runs give, or None (closing_check)."""
    return closing_check(block_log, schedule, block, options_of)[0]


def closing_check(block_log, schedule, block, options_of):
    """A6.9 (B3b, the independent review of 6932857): (why block `block`'s closing entry in the block log is not what
    its runs give, or None; whether its runs establish the closing's cause). The one rule merge, analyze.py,
    stage1_inputs.py and the resolver apply. options_of(run) is stage1_dispatch.capture_options: None when the run has
    no capture, else {"recorded": whether the runner's decision record gave it, "decisions": [...]}.
    A6.12 (GPT round 5, finding 1): the closing follows from the runner's recorded decisions exactly. A6.11 accepted
    after_run's decisions with and without the STOP file a store holds at analysis time, so a STOP written after two
    clean runs could cut their block; now only the record says whether the runner saw a STOP file. The runner runs
    the block's runs in order and closes it at the first decision that is not "continue" (no later run has a
    capture). The closing is accepted, and its cause established, when for some run every run before it continued,
    no run after it has a capture, and the run's decisions include the logged closing exactly: its recorded decision,
    or, for a capture without a record, one after_run gives on an exit that leaves the capture without a STOP file.
    It is accepted, its cause not established (stage1_record.resolve then reports its STOP's class as unknown:
    GPT round 5, finding 2), when the closing is an interruption (`stopped` under any STOP, or `cancelled` with a
    cause other than one only a capture shows) and the run has no capture, or a capture without the runner's record
    whose decisions include continuing or a missing record (the capture cannot tell why it stopped). When every run
    was captured and continued, the log `completes` the block; an interruption logged after them is accepted, its
    cause not established, only when the last run has no record. (An earlier run's record changes nothing here: a run
    that continued reads the same with or without one, and a block closed at a run with a later capture is
    refused.)"""
    state, cause = block_log["state"].get(block, (None, None))
    if state not in ("completed", "cancelled", "stopped"):
        return None, True
    stop_cause = block_log["stop_cut"].get(block) if state == "stopped" else None
    logged = (state, cause, stop_cause)
    interruption = state == "stopped" or (state == "cancelled" and cause not in CAPTURE_ONLY_CAUSES)
    runs = sorted((r for r in schedule["runs"] if r["block"] == block), key=lambda r: r["order"])
    options = [options_of(r) for r in runs]

    def decisions(o):
        return o["decisions"] if o is not None else []

    def continues(o):
        return any(dec["action"] == "continue" for dec in decisions(o))

    def exact(o):
        return any(_shown(dec) == logged for dec in decisions(o) if dec["action"] != "continue")

    def untold(o):
        return o is None or (not o["recorded"] and any(dec["action"] == "continue"
                                                         or dec["block_cause"] == "missing_record"
                                                         for dec in o["decisions"]))

    for c in range(len(runs) + 1):
        if c == len(runs):
            if state == "completed":
                return None, True
            if interruption and runs and not options[-1]["recorded"]:
                return None, False
            break
        if all(o is None for o in options[c + 1:]):
            if exact(options[c]):
                return None, True
            if interruption and untold(options[c]):
                return None, False
        if not continues(options[c]):
            break
    # Refused: say why, at the run where the runner closes the block (its first that cannot continue).
    first = next((i for i, o in enumerate(options) if not continues(o)), None)
    text = f"{state} {cause}" + (f" (STOP {stop_cause})" if stop_cause else "") if cause else state
    if first is not None and any(o is not None for o in options[first + 1:]):
        return (f"block {block}: a run has a capture after the run at which the runner closes the block "
                f"({runs[first]['run_id']})"), True
    if first is None:
        if state == "cancelled" and cause in CAPTURE_ONLY_CAUSES:
            return f"block {block}: the log cancels it with {cause}, which no capture of its runs shows", True
        return (f"block {block}: the runner recorded `continue` for every run of the block, so it completes the block; "
                f"the log closes it {text} (A6.12: a STOP written after the runner decided never changes a "
                "closing)"), True
    if options[first] is None:
        if state == "completed":
            return (f"block {block}: the log completes it, but the runner closes it at {runs[first]['run_id']} "
                    "(no capture)"), True
        return f"block {block}: the log cancels it with {cause}, which no capture of its runs shows", True
    run_id = runs[first]["run_id"]
    closings = [_shown(dec) for dec in options[first]["decisions"] if dec["action"] != "continue"]
    if options[first]["recorded"]:
        return (f"block {block}: the runner recorded {_closing_text(closings[0])} for {run_id} (its decision "
                f"record); the log closes it {text}"), True
    if len(closings) == 1 and closings[0][0] == "stopped":
        return (f"block {block}: the capture of {run_id} shows the launcher stopped it ({closings[0][2]}), so the "
                f"runner stops the block under a {closings[0][2]} STOP; the log closes it {text}"), True
    if len(closings) == 1 and closings[0][1] in PROVEN_CAUSES:
        shown = closings[0][1]
        return (f"block {block}: the capture of {run_id} shows the session ended on {shown}, so the runner cancels "
                f"the block with {shown}; the log closes it {text}"), True
    if state == "cancelled" and cause in CAPTURE_ONLY_CAUSES:
        return (f"block {block}: the log cancels it with {cause}, which no capture of its runs shows (the capture "
                f"of {run_id} gives {', '.join(_closing_text(s) for s in closings)})"), True
    if state == "completed":
        return (f"block {block}: the log completes it, but the runner closes it at {run_id} "
                f"({' or '.join(s[1] if s[0] == 'cancelled' else s[2] for s in closings)})"), True
    if len(closings) == 1:
        return (f"block {block}: the capture of {run_id} shows the session ended on {closings[0][1]}, so the runner "
                f"cancels the block with {closings[0][1]}; the log closes it {text}"), True
    return (f"block {block}: the capture of {run_id} allows only the runner's closings "
            f"{', '.join(_closing_text(s) for s in closings)} (after_run over the launcher exits that leave it, "
            f"without a STOP file: it has no decision record); the log closes it {text}"), True


def decision_shape(decision):
    """A6.12: whether `decision` has the shape of after_run's decision (stage1_dispatch.recorded_decision too)."""
    return isinstance(decision, dict) and sorted(decision) == sorted(DECISION_KEYS) \
        and decision["action"] in ("continue", "stop") and all(v is None or isinstance(v, str) for v in decision.values())


def _runner_options(attempts, run):
    """What stage1_inputs.py recorded for a run's capture (its `runner_options`, stage1_dispatch.capture_options).
    A run with no attempt has no capture, as analyze.py reads a run without a capture directory; an attempt without a
    well-formed value (null for a run without a capture) is refused (attempts written before A6.12, or not by
    stage1_inputs.py)."""
    if run["run_id"] not in attempts:
        return None
    entry = attempts[run["run_id"]]
    options = entry.get("runner_options", "?") if isinstance(entry, dict) else "?"
    if options is None:
        return None
    if isinstance(options, dict) and sorted(options) == ["decisions", "recorded"] \
            and type(options["recorded"]) is bool and isinstance(options["decisions"], list) and options["decisions"] \
            and all(map(decision_shape, options["decisions"])) \
            and (not options["recorded"] or len(options["decisions"]) == 1):
        return options
    raise ContractError(f"{run['run_id']}: the attempt has no well-formed runner_options (stage1_inputs.py records "
                        "what the run's capture and the runner's decision record give, A6.12)")


def _check_capture_records(attempts):
    """A6.10 (GPT round 4, 1.4): each attempt's results entry must be the one results_record.py writes for its capture
    (the attempt's `capture_record`, which stage1_inputs.py rebuilds from the capture, for every store kind), so an
    entry can never say `recorded: false` (or anything else) against its capture. Attempts without it did not come
    through that check, and are refused, as attempts without a runner decision are."""
    for run_id, entry in sorted(attempts.items()):
        if not isinstance(entry, dict) or "capture_record" not in entry:
            raise ContractError(f"{run_id}: the attempt has no capture_record (stage1_inputs.py rebuilds the results "
                                "entry from the run's capture, A6.10)")
        if not outage_evidence.same(entry["capture_record"], entry.get("results")):  # A6.11 (F1): type-strict
            raise ContractError(f"{run_id}: the results entry is not what its capture gives (capture_record): a "
                                "results entry never contradicts its capture (A6.10)")


def _check_closings(block_log, schedule, attempts):
    """A6.9 (B3b, the review of ad9883c): each closed block's closing entry in the log must be the block runner's
    decision recomputed from its runs' captures (closing_check, on what stage1_inputs.py recorded), for every
    Stage 1 store, per-block or whole-stage, as merge and analyze.py check it. Refused otherwise. A6.12 (GPT round 5,
    finding 2): returns the blocks cut by a STOP whose cause no run establishes (no capture, or no decision record):
    their STOP's class is reported as unknown, whatever cause the log names."""
    unknown = set()
    for block in sorted(block_log["state"]):
        problem, established = closing_check(block_log, schedule, block, lambda run: _runner_options(attempts, run))
        if problem:
            raise ContractError(f"block log: {problem}")
        if not established and block_log["state"][block][0] == "stopped":
            unknown.add(block)
    return unknown


def resolve(schedule, attempts, block_events, sandbox_reviews=None, outage_evidence_by_block=None, block_log=None,
            deployments=None):
    """block_log: the parsed final block log (schedule.parse_block_log). A6.7: when given, the block events must be
    exactly the log's; a schedule with a replacement block needs it, since the outage evidence is bound to the
    replaced block's attempt in the log. A6.9: a Stage 1 schedule always needs it, and each closed block's closing
    entry must match the attempts' runner decisions (_check_closings).

    A6.12 (GPT round 5, choice 9): this library function is NOT AUTHORITATIVE for Stage 1. It trusts the attempts it
    is given in-process, so its output is marked "attempts_source": "in_process" and is never an official Stage 1
    record. The only route to one is this module's command line, which builds the attempts from the stores itself
    (stage1_inputs.build, with every check of the results entries, the captures and the runner's decision records)
    and marks its output "attempts_source": "stores" (official_stage1_record)."""
    blocks = _schedule_runs(schedule)
    if not isinstance(attempts, dict) or not isinstance(block_events, dict):
        raise ContractError("attempts and block events must be objects keyed by run_id and block")
    known_runs = {r["run_id"] for ms in blocks.values() for r in ms}
    stray = sorted(set(attempts) - known_runs) + sorted(set(block_events) - set(blocks))
    if stray:
        raise ContractError(f"records for runs or blocks not in the schedule: {stray[:3]}")
    for run_id, entry in sorted(attempts.items()):
        check_timeout(run_id, entry.get("results") if isinstance(entry, dict) else None)
    replacement = _replacements(blocks)
    if len(replacement) > MAX_REPLACEMENTS:
        raise ContractError(f"{len(replacement)} replacement blocks: at most {MAX_REPLACEMENTS} per stage (A6)")
    evidence = outage_evidence_by_block if isinstance(outage_evidence_by_block, dict) else {}
    if isinstance(schedule, dict) and schedule.get("kind") == schedule_py.STAGE1_KIND and block_log is None:
        # A6.9 (the review of ad9883c): the library call too, as analyze.py refuses it (B4): every check of the log
        # (the closings, the verdicts, the claims, the listing) needs it.
        raise ContractError("a Stage 1 schedule is resolved with its final block log (--block-log, A6.7)")
    if replacement and block_log is None:
        raise ContractError("a schedule with a replacement block needs the block log: the outage evidence is bound to "
                            "the replaced block's attempt there (A6.7)")
    if block_log is not None and _log_events(block_log, schedule, evidence, deployments) != block_events:
        # A6.7: the --blocks file is the log's, never a separate claim (a cause relabelled there would move a block
        # in or out of the infrastructure rate, or make it look replaceable). The log, its replacement verdicts
        # (A6.8) and their evidence are read first, before any block is resolved.
        raise ContractError("the block events are not the block log's (stage1_dispatch.py block-events)")
    if block_log is not None:
        _check_capture_records(attempts)  # A6.10 (1.4): no results entry contradicts its capture
        unknown = _check_closings(block_log, schedule, attempts)  # A6.9 (B3b): every store, per-block or whole-stage
        # A6.12 (GPT round 5, finding 2): a STOP cut whose cause no run establishes is classed unknown, never by the
        # cause the log names (the operator writes the log).
        block_events = {b: dict(e, stop_cause=UNKNOWN_STOP_CAUSE) if b in unknown else e
                        for b, e in block_events.items()}
    block_out, attempt_out = {}, {}
    for block, members in blocks.items():
        recs, status = _resolve_block(members, attempts, block_events.get(block))
        block_out[block] = status
        for r in recs:
            attempt_out[r["run_id"]] = r
    if block_log is not None:
        _check_claims(block_log, schedule, evidence, attempts)

    slots = []
    for block, members in blocks.items():
        if members[0].get("replaces_block") is not None:
            continue
        repl = replacement.get(block)
        for m in sorted(members, key=lambda m: m["group"]):
            chain = [attempt_out[m["run_id"]]]
            if repl is not None:
                twin = next(x for x in blocks[repl] if _slot_key(x) == _slot_key(m))
                chain.append(attempt_out[twin["run_id"]])
            last = chain[-1]
            counted = last["class"] in COUNTED
            slots.append({
                "slot": f"{block}:{m['group']}", "task": m["task"], "tier": m["tier"], "group": m["group"],
                "kind": m["kind"], "repetition": m["repetition"], "attempts": [a["run_id"] for a in chain],
                "resolving_attempt": last["run_id"], "replaced": repl is not None, "counted": counted,
                "disposition": last["class"] if last["class"] != "counted" else "scored",
                "cause": last["cause"], "timed_out": last["timed_out"], "scope_violation": last["scope_violation"],
                "fully_correct": last["fully_correct"] if counted else None,
                "strictly_correct": last["strictly_correct"] if counted else None,
                "hidden_pass_fraction": last["hidden_pass_fraction"] if counted else None})
    stop = _sandbox_stop(attempt_out, sandbox_reviews)
    dispatches = _dispatches(attempt_out)
    recorded = [r for r, e in attempts.items() if isinstance(e, dict) and isinstance(e.get("results"), dict)
                and e["results"].get("recorded") is True]
    return {"schema": SCHEMA, "contract": CONTRACT, "attempts_source": "in_process",  # A6.12: main() sets its own
            "stop_required": stop["required"], "stop": stop,
            "dispatches": dispatches,
            # H6: every recorded attempt names the encrypted bundle and the schedule of its dispatch.
            "retention_complete": all(attempt_out[r]["bundle_sha256"] is not None for r in recorded),
            "slots": slots, "attempts": list(attempt_out.values()),
            "blocks": block_out,
            "summary": summarize(slots, attempt_out,
                                 sum("replaces_block" not in m for ms in blocks.values() for m in ms))}


def official_stage1_record(record):
    """A6.12 (GPT round 5, choice 9): whether a Stage 1 record is official: written by this module's command line from
    the stores ("attempts_source": "stores"), under this contract. A record resolve() produced in-process from
    attempts it was handed, or one from an attempts file, is not. Every reader of a Stage 1 record checks this."""
    return isinstance(record, dict) and record.get("attempts_source") == "stores" \
        and record.get("schema") == SCHEMA and record.get("contract") == CONTRACT


def _unexpected(final):
    known = [a for a in final if isinstance(a["unexpected_file_count"], int)
             and not isinstance(a["unexpected_file_count"], bool) and isinstance(a["unexpected_files"], list)]
    names = {}
    for a in known:
        for name in a["unexpected_files"]:
            names[str(name)] = names.get(str(name), 0) + 1
    return {"runs_with_unexpected_files": sum(a["unexpected_file_count"] > 0 for a in known),
            "files": sum(a["unexpected_file_count"] for a in known), "runs_recorded": len(known),
            "runs_not_recorded": len(final) - len(known), "by_name": dict(sorted(names.items()))}


def _infra_class(attempt):
    """The class of an attempt in the invalid-attempt burden. A6.8 (owner decision "Count all, by class"): a run a
    STOP cut while it ran is classed by the STOP's cause: launcher_infrastructure, operator, or unknown (any cause
    not recognised, which still counts); A6.9 (G6): also when it had a sandbox failure, which is reported apart
    (sandbox_failures). A6.7 (finding 8): otherwise a sandbox failure first (the attempt's own flag,
    or the block rule's trigger for its sibling); then the class of the cause the block rule gave it (the block's
    cause when the block was cancelled or kept from starting); otherwise run_level (a run-level cause that
    invalidated a block that completed)."""
    if attempt["class"] == "stopped":
        return STOP_CUT_CLASS.get(attempt["stop_cause"], "unknown")
    cause = attempt["cause"]
    if attempt["sandbox_failure"] or cause == "block_invalidated:sandbox_failure":
        return "sandbox_failure"
    return CAUSE_CLASS.get(cause, "run_level")


def summarize(slots, attempts, original_slots=None):
    started = [a for a in attempts.values() if a["class"] not in ("not_run", "stopped")]
    infra = [a for a in started if a["class"] == "infrastructure"]
    # A6.8, owner decision "Fixed 28 (Recommended)": the invalid-attempt burden decides the 10% rule. Its numerator
    # is every infrastructure-invalid attempt, original or replacement, cancelled included, and (owner decision
    # "Count all, by class") every run of a block a STOP cut while it ran; a successful replacement never removes its
    # original's count. Its denominator is fixed: the original scheduled run slots (28 in Stage 1). More than 10% is
    # 3 or more. It is a burden, not a rate (it can exceed 100%): an interim burden below the limit does not promise
    # the final one, and only crossing it is final. Runs a STOP kept from starting stay outside: no attempt exists.
    burden = [a for a in attempts.values() if a["class"] in ("infrastructure", "stopped")]
    denominator = original_slots if original_slots else len(slots)
    value = len(burden) / denominator if denominator else None
    # The attempt-based rate of §4 v1 (STAGE0-SOLO.md D4), kept as a diagnostic that decides nothing: invalid
    # attempts over every attempt that started or was cancelled, originals and replacements, STOP-cut runs outside.
    rate = len(infra) / len(started) if started else None
    by_class = {}
    for a in burden:
        c = _infra_class(a)
        by_class.setdefault(c, {"control": 0, "treatment": 0})[a["group"]] += 1
    per_arm = {}
    for g in GROUPS:
        s = [x for x in slots if x["group"] == g]
        counted = [x for x in s if x["counted"]]
        # Process measures describe the attempt that resolves each counted slot, never a cancelled original.
        final = [attempts[x["resolving_attempt"]] for x in counted]
        a = [x for x in started if x["group"] == g]
        per_arm[g] = {
            "slots": len(s), "counted": len(counted), "not_counted": len(s) - len(counted),
            "fully_correct": sum(x["fully_correct"] is True for x in counted),
            "strictly_correct": sum(x["strictly_correct"] is True for x in counted),
            "agent_failures": sum(x["disposition"] == "agent" for x in counted),
            "timeouts": sum(x["timed_out"] for x in counted),
            "scope_violations": sum(x["scope_violation"] for x in counted),
            "attempts": len(a), "infrastructure_invalid_attempts": sum(x["group"] == g for x in burden),
            "token_records_complete": sum(x["total_tokens"] is not None for x in final),
            "token_records_missing": sum(x["total_tokens"] is None for x in final),
            "invocation_denominator": len(final),
            "invoked": sum(x["invoked"] is True for x in final), "loaded": sum(x["loaded"] is True for x in final),
            "loaded_before_first_edit": sum(x["before_first_edit"] is True for x in final),
            # H1 (amendment A1), secondary outcome over the same attempts: runs that left unexpected files, how
            # many files, and by name; runs whose count is not recorded are counted apart, never as zero.
            "unexpected_files": _unexpected(final)}
    hard = [x for x in slots if x["tier"] == "hard" and x["group"] == "control"]
    # Owner decision, 2026-12-01: "stop rule: strictly_correct" (STAGE1-RECORD.md §8, A2.12). A hard control success
    # is fully correct AND has no scope violation, as the control-only calibration feedback (ITT) counts it.
    succ = sum(x["strictly_correct"] is True for x in hard)
    open_ = sum(not x["counted"] for x in hard)
    need = STOP_RULE["stop_if_successes_at_least"]
    return {
        "attempts_started_or_cancelled": len(started), "infrastructure_invalid_attempts": len(burden),
        "invalid_attempt_burden": value, "invalid_attempt_burden_denominator": denominator,
        "infrastructure_limit_exceeded": value is not None and value > INFRA_LIMIT,
        # A6.8: the attempt-based rate of §4 v1, a diagnostic that decides nothing.
        "attempt_based_rate_diagnostic": {
            "decides_nothing": True, "invalid_attempts": len(infra), "attempts_started_or_cancelled": len(started),
            "rate": rate},
        # A6: the infrastructure-invalid attempts by class and arm (resource constraints reported apart, by arm).
        "infrastructure_invalid_by_class": {c: by_class[c] for c in sorted(by_class)},
        "not_run_after_stop": sum(a["class"] == "not_run" for a in attempts.values()),
        "cut_by_stop": sum(a["class"] == "stopped" for a in attempts.values()),
        "sandbox_failures": sum(a["sandbox_failure"] for a in attempts.values()),
        "per_arm": per_arm,
        "hard_control_stop_rule": stop_rule_bounds(len(hard), succ, open_)}


def stop_rule_bounds(slots, successes, missing):
    """The hard-control stop rule by bounds (owner decision 2026-12-01, "Bounds"): never imputed. The missing slots
    (not counted, for any reason) could each have been a success or not, so the outcome lies in [min_possible,
    max_possible]. The rule is decided when both ends fall on the same side of the unchanged threshold (>= 7 of 8),
    and undecided, the stage inconclusive, only when they straddle it."""
    need = STOP_RULE["stop_if_successes_at_least"]
    low, high = successes, successes + missing
    full = slots == STOP_RULE["hard_control_runs"]
    decided = full and (low >= need) == (high >= need)
    return {"rule": STOP_RULE, "slots": slots, "successes": successes, "not_counted": missing,
            "observed_successes": successes, "missing_slots": missing, "min_possible": low, "max_possible": high,
            "stop_if_all_open_fail": low >= need, "stop_if_all_open_succeed": high >= need,
            "decided": decided, "decision": ("stop" if low >= need else "continue") if decided else "undecided"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--schedule", required=True)
    p.add_argument("--attempts", help="the attempts (stage1_inputs.py) of a schedule other than Stage 1; never for a "
                                      "Stage 1 schedule, whose attempts are built here from its stores (A6.11)")
    p.add_argument("--dispatch", nargs=2, action="append", metavar=("RESULTS_JSON", "STORE"),
                   help="A6.11: for a Stage 1 schedule, each dispatch's results record and decrypted store, from "
                        "which the attempts are built here (stage1_inputs.build), so no attempts file is trusted")
    p.add_argument("--scores", help="A6.11: the scores directory, with --dispatch")
    p.add_argument("--blocks", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--sandbox-reviews", help="recorded reviews of sandbox failures, keyed by run_id (decision 7)")
    p.add_argument("--outage-evidence", help="outage evidence records keyed by replaced block (A6); a replacement "
                                             "without verified evidence is refused")
    p.add_argument("--block-log", help="the final block log (A6.7): required for a Stage 1 schedule; the block events "
                                       "must be the log's, and replacements are verified against it")
    p.add_argument("--deployments", help="the archived deployment listing, every page (A6.9): required with "
                                         "--block-log; every Stage 1 deployment belongs to a block the log started")
    args = p.parse_args(argv)
    try:
        loaded = []
        for path in (args.schedule, args.attempts, args.blocks, args.sandbox_reviews):
            if path is None:
                loaded.append(None)
                continue
            with open(path, encoding="utf-8") as h:
                loaded.append(json.load(h))
        # A6.9 (B6): the outage evidence through its one reader (a repeated key is refused, never read last-wins).
        loaded.append(None if args.outage_evidence is None else outage_evidence.load_by_block(args.outage_evidence))
        log = None if args.block_log is None else schedule_py.load_block_log(args.block_log)
        if args.block_log is not None and log is None:
            raise ContractError("no block log at --block-log")
        if isinstance(loaded[0], dict) and loaded[0].get("kind") == schedule_py.STAGE1_KIND:
            # A6.11 (breaker 5, F3): a Stage 1 record is built from its stores, here, never from an attempts file:
            # editing a file's results, capture_record, runner_decisions and capture alike would move a run out of
            # the counts while analyze.py, reading the captures, counts it.
            if args.attempts is not None:
                raise ContractError("a Stage 1 record is built from its stores (--dispatch RESULTS STORE, --scores), "
                                    "never from an attempts file (A6.11)")
            if not args.dispatch or args.scores is None:
                raise ContractError("a Stage 1 record needs its stores: --dispatch RESULTS STORE for each dispatch, "
                                    "and --scores (A6.11)")
            if log is not None:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # also under python3 -I
                import stage1_inputs  # here: stage1_inputs.py imports this module
                with open(args.block_log, "rb") as h:
                    loaded[1] = stage1_inputs.build([tuple(x) for x in args.dispatch], args.scores, h.read(),
                                                    loaded[0])
            else:
                loaded[1] = {}  # resolve refuses a Stage 1 schedule without its block log
        elif args.attempts is None:
            raise ContractError("--attempts is required for a schedule other than Stage 1")
        deployments = None
        if args.deployments is not None:
            with open(args.deployments, encoding="utf-8") as h:
                deployments = json.load(h)
        result = resolve(*loaded, block_log=log, deployments=deployments)
        # A6.12 (GPT round 5, choice 9): only this command line produces an official Stage 1 record, built from the
        # stores; resolve() alone marks its output "in_process", which is never one.
        result["attempts_source"] = "stores" if args.dispatch else "attempts_file"
    except (OSError, ValueError) as exc:
        print(f"[stage1] refused: {exc}", file=sys.stderr)
        return 2
    except (TypeError, KeyError, AttributeError) as exc:  # malformed shapes the checks above did not foresee
        print(f"[stage1] refused: malformed input ({type(exc).__name__})", file=sys.stderr)
        return 2
    with open(args.out, "w", encoding="utf-8") as h:
        json.dump(result, h, indent=2, sort_keys=True)
        h.write("\n")
    s = result["summary"]
    print(f"[stage1] {len(result['slots'])} slots, {s['attempts_started_or_cancelled']} attempts, "
          f"{s['infrastructure_invalid_attempts']} infrastructure-invalid; written to {args.out}")
    if result["stop_required"]:
        print(f"[stage1] STOP: sandbox failure in {len(result['stop']['run_ids'])} run(s) not yet reviewed "
              "(owner decision 7); see stop.cases", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
