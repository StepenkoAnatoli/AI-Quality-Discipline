#!/usr/bin/env python3
"""Stage 1 multi-run dispatch, the offline core (harness item H4, part A; STAGE1-RECORD.md section 11, amendment A5).
No model, no network, no credential: everything here reads files and prints; nothing dispatches anything.

    stage1_dispatch.py approval --schedule F --task-delivery F --skill F --cli-version V --cli-sha256 H
                                --cli-tarball-sha256 H --out NEW_FILE
        Build the unfilled Stage 1 approval from the sealed Stage 1 schedule and the pins (the owner then fills
        approved_by, approved_utc and reviewed_commit in a one-file commit; the job never writes it).
    stage1_dispatch.py check-approval --approval F --schedule F --skill F [--approval-sha256 H] [--template]
        The job's check: the approval lists exactly the schedule's runs, each once, with its block, environment,
        task, arm and model, the schedule's SHA-256, the pins and the task_delivery section; and nothing else.
    stage1_dispatch.py plan --schedule F
        One dispatch per block attempt: block, environment, task, kind and run IDs, in schedule order.
    stage1_dispatch.py block-schedule --schedule F --block B --out NEW_FILE
        The sealed schedule of one dispatch (schedule.make_block_schedule).
    stage1_dispatch.py log --log F --event E [--block B] [--cause C] [--note TEXT] [--utc T]
        Append one entry to a block log (schedule.parse_block_log rules; the file is created by `opened`).
    stage1_dispatch.py log-check --log F [--schedule F] [--prefix F ...]
        Check a block log, against a schedule, and that each older copy (--prefix) is a byte prefix of it.
    stage1_dispatch.py block-events --log F --schedule F --deployments F --out NEW_FILE [--outage-evidence F]
        The --blocks input of stage1_record.py, from the final block log and the archived deployment listing.
    stage1_dispatch.py check-dispatch --block B --approval F --approval-sha256 H --schedule F --skill F
                                      --log-at-approval F --log-now F --deployments F [--block-schedule F]
                                      [--outage-evidence F]
        The stage-wide gate of one dispatch: approval, block log, single use and no concurrent or earlier open block.
    stage1_dispatch.py classify --transcript F
        A usage limit, rate limit, outage-type error (external_outage, replaceable only with verified outage
        evidence) or unknown error that ended a session, from its stream-json transcript; "none" otherwise.
    stage1_dispatch.py after-run --exit N --capture DIR --run-id R --task T --group G [--stop-file F]
        What the block runner does after one run: continue, cancel the block (D4) or stop the stage. A6.12: the
        decision, the exit and whether the STOP file existed are recorded in the run's capture (runner-decision.json).
    stage1_dispatch.py merge --schedule FINAL --log F --deployments F --store DIR [--store DIR ...] --out NEW_DIR
                             [--outage-evidence F]
        One analysis store (sealed/schedule.json, sealed/block-log.jsonl, captures/) from the per-block stores, for
        analyze.py. stage1_inputs.py reads the per-block stores directly (one --dispatch each).

Exit codes: 0 done or passed, 1 refused, 2 usage or malformed input.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.abspath(os.path.join(HERE, "..", "..", "phase-3.2", "harness"))
sys.path.insert(0, HERE)
sys.path.insert(0, HARNESS)
import cc_adapter  # noqa: E402
import check_single_use  # noqa: E402
import outage_evidence  # noqa: E402
import results_record  # noqa: E402
import schedule  # noqa: E402
import stage1_record  # noqa: E402
import task_pack  # noqa: E402

APPROVAL_KIND = "aqd-phase-3.3-stage1-approval"
APPROVAL_SCHEMA_VERSION = 1
# Repository paths of the committed Stage 1 files (made at the freeze; none exists yet).
APPROVAL_PATH = "evaluations/phase-3.3/live/stage1-approval.json"  # check_approval_commit.STAGE1_APPROVAL_PATH
SCHEDULE_PATH = "evaluations/phase-3.3/live/stage1-schedule.json"
BLOCK_LOG_PATH = "evaluations/phase-3.3/live/stage1-block-log.jsonl"
SKILL_PATH = "skills/code-discipline/SKILL.md"
APPROVAL_KEYS = ("kind", "schema_version", "schedule", "pins", "blocks", "approved_runs", "task_delivery",
                 "approved_by", "approved_utc", "reviewed_commit", "note")
OWNER_FIELDS = ("approved_by", "approved_utc", "reviewed_commit")
PIN_KEYS = ("manifest_sha256", "draw_sha256", "digests_sha256", "skill_sha256", "cli_version", "cli_sha256",
            "cli_tarball_sha256")
# Each approved run: cc_adapter.APPROVAL_KEYS (so the launcher's check-approval reads this file unchanged as
# $AQD_SEALED/cc-run-approved.json), plus where it runs.
RUN_KEYS = tuple(cc_adapter.APPROVAL_KEYS) + ("block", "environment", "tier", "kind")
NOTE = ("TEMPLATE until the owner fills approved_by, approved_utc (YYYY-MM-DDTHH:MM:SSZ) and reviewed_commit (the "
        "40-hex reviewed commit, the approval commit's only parent) in ONE commit that changes only this file. It "
        "approves every run listed, and nothing else; a replacement block needs a new approval. Built by "
        "stage1_dispatch.py approval; checked by stage1_dispatch.py check-approval and check_approval_commit.py.")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_HEX40 = re.compile(r"[0-9a-f]{40}")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
MAX_DEPLOYMENTS = 100  # check_single_use: a full page is refused rather than paged
# A block attempt is closed for the gate once it is completed, cancelled or stopped, or logged not_started: that
# includes a block whose dispatch was refused, or died, before its first run (its deployment exists, nothing ran;
# the review of 835fc62, 4). Such a block may be replaced, like any block that never started.
CLOSED_FOR_DISPATCH = ("completed", "cancelled", "stopped", "not_started")


class DispatchError(ValueError):
    """An input breaks a Stage 1 dispatch rule; nothing is written or allowed."""


def _real_instant(utc):
    try:
        datetime.datetime.strptime(utc, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()


def _json_bytes(data, what):
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise DispatchError(f"{what} is not JSON") from None


def _write_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


# ------------------------------------------------------------------ the sealed Stage 1 schedule

def load_stage1(schedule_bytes_):
    """The sealed Stage 1 schedule from its committed bytes: valid, and in the exact form schedule.py writes (so the
    SHA-256 the approval pins is the SHA-256 every block schedule records)."""
    sched = _json_bytes(schedule_bytes_, "the Stage 1 schedule")
    if not isinstance(sched, dict) or sched.get("kind") != schedule.STAGE1_KIND:
        raise DispatchError("not a Stage 1 schedule (schedule.py stage1)")
    problems = schedule.validate_stage1(sched)
    if problems:
        raise DispatchError("the Stage 1 schedule is not valid: " + problems[0])
    if schedule.stage1_canonical_bytes(sched) != schedule_bytes_:
        raise DispatchError("the Stage 1 schedule is not in the form schedule.py writes")
    return sched


def blocks_in_order(sched):
    out = {}
    for run in sorted(sched["runs"], key=lambda r: r["order"]):
        out.setdefault(run["block"], []).append(run)
    return out


def dispatch_plan(sched):
    """One dispatch per block attempt (owner decision 5): its environment, task, kind and run IDs, in the sealed order
    (schedule.stage1_block_sequence: originals in schedule order, then replacements in their originals' order)."""
    plan, runs_of = [], blocks_in_order(sched)
    for block in schedule.stage1_block_sequence(sched):
        runs = runs_of[block]
        plan.append({"block": block, "environment": task_pack.block_environment(block), "task": runs[0]["task"],
                     "tier": runs[0]["tier"], "kind": runs[0]["kind"],
                     "replaces_block": runs[0].get("replaces_block"), "run_ids": [r["run_id"] for r in runs]})
    return plan


# ------------------------------------------------------------------ the Stage 1 approval

def _check_pins(pins, sched):
    if not isinstance(pins, dict) or sorted(pins) != sorted(PIN_KEYS):
        raise DispatchError(f"the pins are not exactly {list(PIN_KEYS)}")
    for key in PIN_KEYS:
        value = pins[key]
        ok = isinstance(value, str) and (_VERSION.fullmatch(value) if key == "cli_version" else _HEX64.fullmatch(value))
        if not ok:
            raise DispatchError(f"pin {key} is malformed")
    if pins["manifest_sha256"] != task_pack.MANIFEST_V2_SHA256:
        raise DispatchError("pin manifest_sha256 is not the freeze manifest v2")
    if pins["digests_sha256"] != task_pack.DIGESTS_V2_SHA256:
        raise DispatchError("pin digests_sha256 is not the committed digest table")
    if pins["draw_sha256"] != schedule.SEALED_DRAW["sha256"] or pins["draw_sha256"] != sched["design"]["draw"]["sha256"]:
        raise DispatchError("pin draw_sha256 is not the committed sealed draw of the schedule")


def _check_delivery_section(delivery, pins, sched, variants):
    keys = {"kind", "schema_version", "manifest_sha256", "digests_sha256", "draw_sha256", "tasks"}
    if not isinstance(delivery, dict) or set(delivery) != keys or delivery["kind"] != task_pack.DELIVERY_KIND \
            or delivery["schema_version"] != task_pack.SCHEMA_VERSION or isinstance(delivery["schema_version"], bool):
        raise DispatchError("the task_delivery section is malformed (task_pack.make_task_delivery)")
    for key in ("manifest_sha256", "digests_sha256", "draw_sha256"):
        if delivery[key] != pins[key]:
            raise DispatchError(f"task_delivery {key} differs from the approval's pins")
    tasks = delivery["tasks"]
    if not isinstance(tasks, dict) or sorted(tasks) != sorted({r["task"] for r in sched["runs"]}):
        raise DispatchError("task_delivery does not pin exactly the schedule's tasks")
    for task, entry in tasks.items():
        if not isinstance(entry, dict) or sorted(entry) != sorted(task_pack.ENTRY_KEYS):
            raise DispatchError(f"{task}: the task_delivery entry is malformed")
        if entry["variant"] != variants.get(task):
            raise DispatchError(f"{task}: the task_delivery variant is not the drawn one")
        for key in task_pack.ENTRY_KEYS:
            if key.endswith("_sha256") and not (isinstance(entry[key], str) and _HEX64.fullmatch(entry[key])):
                raise DispatchError(f"{task}: task_delivery {key} is not a SHA-256")
            if key.endswith("_bytes") and not (isinstance(entry[key], int) and not isinstance(entry[key], bool)
                                               and entry[key] > 0):
                raise DispatchError(f"{task}: task_delivery {key} is not a positive size")


def build_approval(sched, pins, delivery, variants=None):
    """The unfilled Stage 1 approval: a function of the sealed schedule, the pins and the task_delivery section."""
    if variants is None:
        variants, _ = task_pack.load_draw(task_pack.DEFAULT_DRAW)
    problems = schedule.validate_stage1(sched)
    if problems:
        raise DispatchError("the Stage 1 schedule is not valid: " + problems[0])
    _check_pins(pins, sched)
    _check_delivery_section(delivery, pins, sched, variants)
    plan = dispatch_plan(sched)
    blocks = {d["block"]: {k: d[k] for k in ("environment", "task", "tier", "kind", "replaces_block", "run_ids")}
              for d in plan}
    approved = []
    for run in sorted(sched["runs"], key=lambda r: r["order"]):
        pinned = delivery["tasks"][run["task"]]
        approved.append({"run_id": run["run_id"], "task": run["task"], "group": run["group"], "model": run["model"],
                         "prompt_sha256": pinned["prompt_sha256"], "cli_sha256": pins["cli_sha256"],
                         "workspace_sha256": pinned["workspace_sha256"], "block": run["block"],
                         "environment": blocks[run["block"]]["environment"], "tier": run["tier"],
                         "kind": run["kind"]})
    return {"kind": APPROVAL_KIND, "schema_version": APPROVAL_SCHEMA_VERSION,
            "schedule": {"path": SCHEDULE_PATH, "sha256": sha256(schedule.schedule_bytes(sched)),
                         "seed": sched["seed"], "runs": len(approved), "blocks": len(blocks)},
            "pins": dict(pins), "blocks": blocks, "approved_runs": approved,
            "task_delivery": json.loads(json.dumps(delivery)),
            "approved_by": "", "approved_utc": "", "reviewed_commit": "", "note": NOTE}


def check_approval(approval_bytes, schedule_bytes_, skill_bytes, expected_sha256=None, template=False, variants=None):
    """Reasons to refuse the Stage 1 approval (empty when it passes). The job runs this before any secret is used.

    Required: the approval's SHA-256 is the one the owner typed (when given); it is exactly build_approval(schedule,
    its pins, its task_delivery), so it lists every run of the committed sealed schedule once, in order, with block,
    environment, task, arm, model, prompt, workspace and CLI, the schedule's SHA-256, and nothing else; the skill pin
    is the checked-out canonical skill; and the owner's fields are filled (or, with template, all empty)."""
    if expected_sha256 is not None and sha256(approval_bytes) != expected_sha256:
        return ["the approval's SHA-256 is not the pinned one"]
    try:
        sched = load_stage1(schedule_bytes_)
        approval = _json_bytes(approval_bytes, "the approval")
    except DispatchError as exc:
        return [str(exc)]
    if not isinstance(approval, dict) or sorted(approval) != sorted(APPROVAL_KEYS):
        return [f"the approval's keys are not {list(APPROVAL_KEYS)}"]
    reasons = []
    by, utc, reviewed = (approval[k] for k in OWNER_FIELDS)
    if template:
        if (by, utc, reviewed) != ("", "", ""):
            reasons.append("the template's owner fields are not empty")
    else:
        if not isinstance(by, str) or not by.strip():
            reasons.append("approved_by is empty: an unfilled template is not an approval")
        if not isinstance(utc, str) or not _UTC.fullmatch(utc) or not _real_instant(utc):
            reasons.append("approved_utc is not YYYY-MM-DDTHH:MM:SSZ, a real instant")
        if not isinstance(reviewed, str) or not _HEX40.fullmatch(reviewed):
            reasons.append("reviewed_commit is not a 40-hex commit")
    runs = approval["approved_runs"]
    ids = [e.get("run_id") for e in runs if isinstance(e, dict)] if isinstance(runs, list) else []
    if not isinstance(runs, list) or len(ids) != len(runs) or len(set(ids)) != len(ids):
        reasons.append("approved_runs does not name each run once")
    elif sorted(ids) != sorted(r["run_id"] for r in sched["runs"]):
        reasons.append("approved_runs are not exactly the sealed schedule's runs")
    try:
        expected = build_approval(sched, approval["pins"], approval["task_delivery"], variants)
    except (DispatchError, task_pack.PackError, TypeError, KeyError, AttributeError) as exc:
        return reasons + [f"the approval cannot be rebuilt from the schedule and its pins: {exc}"]
    expected.update({k: approval[k] for k in OWNER_FIELDS})
    differ = [k for k in APPROVAL_KEYS if _canon(approval[k]) != _canon(expected[k])]
    if differ:
        reasons.append(f"the approval differs from the one the schedule and its pins give, in: {differ}")
    for entry in runs if isinstance(runs, list) else []:
        if isinstance(entry, dict):
            reasons.extend(task_pack.check_run_against_delivery(entry, approval["task_delivery"]))
    if not isinstance(skill_bytes, (bytes, bytearray)) or sha256(skill_bytes) != approval["pins"].get("skill_sha256"):
        reasons.append("the canonical skill is not the one the approval pins")
    return reasons


# ------------------------------------------------------------------ the block log

def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def append_log(path, event, block=None, cause=None, note=None, utc=None):
    """Append one entry. The file is created only by `opened`; every later line must keep the whole log valid
    (schedule.parse_block_log). Written with O_APPEND and fsync; nothing is ever rewritten."""
    exists = os.path.lexists(path)
    if exists and (os.path.islink(path) or not os.path.isfile(path)):
        raise DispatchError("the block log is not a regular file")
    data = _read(path) if exists else b""
    if not exists and event != "opened":
        raise DispatchError("there is no block log: it is created by an `opened` entry")
    entry = {"seq": len(data.splitlines()) + 1, "prev_sha256": sha256(data), "utc": utc or now_utc(),
             "event": event, "block": block, "cause": cause, "note": note}
    line = schedule.block_log_line(entry)
    try:
        schedule.parse_block_log(data + line)
    except schedule.BlockLogError as exc:
        raise DispatchError(f"refused: {exc}") from None
    flags = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | (os.O_CREAT | os.O_EXCL if not exists else 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "ab") as handle:
        if handle.tell() != len(data):
            raise DispatchError("the block log changed while it was being appended to")
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
    return entry


def check_prefix(older, newer):
    """An older copy of the block log must be a byte prefix of a newer one (append-only)."""
    if not newer.startswith(older):
        raise DispatchError("an earlier copy of the block log is not a prefix of the later one (it was edited)")


def block_events(log, sched, outage_evidence=None, deployments=None):
    """The --blocks input of stage1_record.py from the final block log (schedule.block_events_from_log, which the
    resolver's --block-log also reads): a block cut by STOP is `cancelled` with cause `stop` and its STOP's cause.
    A6.9 (B5): with the archived deployment listing, which must agree with the log."""
    try:
        return schedule.block_events_from_log(log, sched, outage_evidence, deployments)
    except schedule.BlockLogError as exc:
        raise DispatchError(str(exc)) from None


# ------------------------------------------------------------------ the dispatch gate

def check_block_schedule(sub, block, approval):
    """Reasons to refuse a dispatch's sealed block schedule: it must validate, be this block's, and record the SHA-256
    of exactly the schedule the approval pins (the review of 835fc62, 8)."""
    problems = schedule.validate(sub) if isinstance(sub, dict) and sub.get("kind") == schedule.STAGE1_BLOCK_KIND \
        else ["not a block schedule"]
    if problems:
        return ["the block schedule: " + problems[0]]
    reasons = []
    if sub["block"] != block:
        reasons.append("the block schedule is another block's")
    if sub["stage1_schedule_sha256"] != (approval.get("schedule") or {}).get("sha256"):
        reasons.append("the block schedule was not cut from the schedule the approval pins")
    return reasons


def check_dispatch(block, approval, sched, log_at_approval, log_now, deployments, block_schedule=None,
                   outage_evidence=None):
    """Reasons to refuse one block's dispatch (empty when it may start). `approval` passed check_approval; the logs
    are bytes (the copy in the approval commit, and main's at dispatch); `deployments` is GitHub's "List deployments"
    for the whole repository (no environment filter). Refused:
      * a block that is not in the approval;
      * a block log that is malformed, belongs to another schedule, or does not extend the approval commit's copy;
      * a STOP in force; a block the log already names (replay); another block still open (concurrent dispatch:
        refused by the order rule, since an open block is always the first one not yet closed);
      * a replacement block whose original the log has not `replaced`;
      * A6.10 (GPT round 4, 1.2), the deployment history (schedule.check_deployment_history, in progress): this
        environment with other than exactly one deployment (replay, re-dispatch); a block the log has attempted
        (started, closed or not_started) whose environment does not hold exactly one deployment; an earlier
        not_started block whose outage dispatch record does not name its listed deployment;
      * a deployment to an aqd-stage1-* environment the approval does not name (which also refuses an approval that
        binds this block to another environment: this job's own deployment is then unnamed);
      * a block whose predecessors in the sealed order (schedule.stage1_block_sequence) are not all closed in the
        log. A deployed block not yet due is tolerated: its dispatch was refused by this same rule, and when it is due
        it can only be logged not_started (its environment is spent);
      * a block logged not_started whose environment does not hold exactly one deployment: not_started records a
        dispatch refused or dead before its first run, so it needs that deployment as evidence; a block never
        dispatched cannot be closed to bring a later one forward (GPT review round 1 of 02c8ac8, finding 1);
      * with `block_schedule`: a dispatch's sealed block schedule that is not this block's cut of the approved
        schedule (check_block_schedule);
      * a log whose replacements are not all eligible: each must be an external outage whose outage evidence
        verifies (A6; outage_evidence: {block: record})."""
    blocks = approval.get("blocks") if isinstance(approval, dict) else None
    if not isinstance(blocks, dict) or block not in blocks:
        return ["the block is not in the approval"]
    try:
        env = task_pack.block_environment(block)
    except task_pack.PackError:
        return ["the block name is malformed"]
    # The approval binds the block to aqd-stage1-<block> (check_approval rebuilds it); a deployment to any other
    # environment name is refused below as one the approval does not name.
    try:
        before = schedule.parse_block_log(log_at_approval)
        log = schedule.parse_block_log(log_now)
        check_prefix(log_at_approval, log_now)
        schedule.check_block_log_against(before, sched, exact=False)
        schedule.check_block_log_against(log, sched)
        # A6: every replacement in the log (and so in the approved schedule) must be eligible: closed by an external
        # outage whose evidence (outage_evidence: {block: record}, committed with the log) verifies.
        schedule.check_replacement_verdicts(log, outage_evidence, sched)
    except (schedule.BlockLogError, DispatchError) as exc:
        return [f"block log: {exc}"]
    reasons = []
    if log["stop"] is not None:
        reasons.append(f"a STOP ({log['stop']}) is in force in the block log: it holds every later block")
    if log["due"] is not None:
        # A6.8: the replacement verdict on a block closed by an external outage comes before the next dispatch.
        reasons.append(f"block {log['due']} was closed by an external outage and has no replacement verdict yet")
    if log["pending"] is not None:
        # A6.7 (finding 4): a not_started entry is followed at once by its STOP; until that line is there the block
        # is not resolved, and nothing else is dispatched.
        reasons.append(f"block {log['pending'][0]} is logged not_started without its STOP line: log `stop "
                       f"{log['pending'][1]}` first")
    if block in log["state"]:
        reasons.append(f"the block log already shows this block {log['state'][block][0]}: a block attempt runs once")
    # An open block in the log is always the first unclosed block of the sealed order (check_block_log_against), so
    # the order rule below refuses every other block while it is open, and the rule above refuses the block itself.
    # A replacement block before `replaced` of its original: check_block_log_against above requires the log's
    # replacements to equal the approved schedule's, so such a log is refused there.
    # The sealed random block order (A3.1, A3.2): every block before this one in the sealed sequence must already be
    # closed in the log (the review of 835fc62, 5).
    earlier = []
    for name in schedule.stage1_block_sequence(sched):
        if name == block:
            break
        if log["state"].get(name, (None,))[0] not in CLOSED_FOR_DISPATCH:
            earlier.append(name)
    if earlier:
        reasons.append(f"blocks earlier in the sealed schedule order are not closed in the block log: {earlier[:3]}")
    if not isinstance(deployments, list) or not all(isinstance(d, dict) for d in deployments) \
            or len(deployments) >= MAX_DEPLOYMENTS:
        return reasons + ["the deployments listing is missing, of an unexpected shape, or full (no paging)"]
    # A6.11 (breaker 5, note a): GitHub environment names are case-insensitive, so AQD-Stage1-B03 is aqd-stage1-B03.
    stage = [d for d in deployments
             if str(d.get("environment", "")).lower().startswith(check_single_use.STAGE1_PREFIX.lower())]
    known = {str(b["environment"]).lower() for b in blocks.values() if isinstance(b, dict)}
    if {str(d.get("environment")).lower() for d in stage} - known:
        reasons.append("a deployment exists for a Stage 1 environment the approval does not name")
    try:
        # A6.10 (GPT round 4, 1.2): the one deployment-history validator, in progress: this block's environment holds
        # exactly this dispatch's deployment; every block the log has attempted (started, closed or not_started) holds
        # exactly one; and every earlier not_started block's outage dispatch record names its listed deployment. The
        # final readers apply the same validator in its final mode (schedule.check_deployments).
        schedule.check_deployment_history(log, sched, stage, outage_evidence, current=block)
    except schedule.BlockLogError as exc:
        reasons.append(f"deployment history: {exc}")
    if block_schedule is not None:
        reasons.extend(check_block_schedule(block_schedule, block, approval))
    return reasons


# ------------------------------------------------------------------ usage-limit detection and the block runner

# The session classification is outage_evidence's (A6.9: moved there so that analyze.py, the gate, merge and the
# resolver read a cited run's transcript with the same function as the block runner). These names stay here for the
# callers and tests that use them. An unrecognised session-ending error stays a run-level provider error, which the
# resolver already makes infrastructure (block_invalidated:provider_error): a miss changes the cause's label and
# whether the runner skips the block's second run, never whether a run counts.
USAGE_PATTERNS = outage_evidence.USAGE_PATTERNS
RATE_ERRORS = outage_evidence.RATE_ERRORS
OUTAGE_ERRORS = outage_evidence.OUTAGE_ERRORS
UNKNOWN_ERRORS = outage_evidence.UNKNOWN_ERRORS
_retry_cause = outage_evidence._retry_cause
classify_session = outage_evidence.classify_session
# Module-level names: merge's and check_dispatch's own parameter `outage_evidence` (the records) shadows the module.
_capture_facts = outage_evidence.capture_facts
_claim_problem = outage_evidence.claim_problem


def _stop_cancel(cause):
    """Stop the stage with `cause`, then cancel the block with the same cause (A6)."""
    return {"action": "stop", "block_event": "cancelled", "block_cause": cause, "stop_cause": cause}


def terminal_cli_error(transcript):
    """True when the session's last result event is one the CLI marked as an error (is_error true), other than the
    turn limit: an error the CLI reported, whether or not classify_session recognises it as a limit."""
    if not os.path.isfile(transcript):
        return False
    events, bad = cc_adapter.read_events(transcript, allow_truncated_tail=True)
    if bad:
        return True  # A6.7: a transcript with a malformed line is never read as a clean end
    result = next((e for e in reversed(events) if e.get("type") == "result"), None)
    return isinstance(result, dict) and result.get("is_error") is True \
        and cc_adapter.result_outcome(result) != "max_turns"


def after_run(exit_code, capture, run_id, task, group, stop_file_present):
    """The block runner's decision after one launcher exit (launch-run-cc.sh codes). Since A6 (owner decisions of
    2026-12-01: "Any interruption STOPs the stage") every decision but "continue" stops the stage: the STOP is logged
    first, then the block's closing entry, and the STOP holds every later dispatch until a stop_cleared entry.
      * continue: exit 0 or 1, and the resolver would not class the run as infrastructure (stage1_record.run_cause),
        and the CLI did not end the session on an error;
      * cancelled, with the same STOP cause: a usage or rate limit (a resource constraint: never replaceable; its
        STOP is cleared only after a recorded cool-down), an outage-type error (external_outage: replaceable only if
        its outage evidence verifies; A6.9: only when the run's own record shows the provider error too, else
        unknown_error), a session killed while still retrying (timeout, A6.9), a non-empty placeholder or exit 22
        (sandbox_failure, decision 7), a missing, unreadable or malformed run record (missing_record), and any run
        the resolver classes as run-level infrastructure or any session the CLI ended on an error it did not
        recognise (unknown_error);
      * stopped: exit 21 (isolation failure), exit 20 (auth or billing blocked), exit 2 (the launcher refused), any
        other exit, or a STOP file the harness wrote (A6.9: unless the session itself ended on a usage limit, a rate
        limit or an outage, which decides, so the decision on those is a function of the capture alone).
    The exit-0/1 decision is run_decision, which merge and the analysis recompute from the captures (A6.9, B3b)."""
    if exit_code in (0, 1):
        return run_decision(capture, run_id, task, group, stop_file_present)
    if exit_code == 22:
        return _stop_cancel("sandbox_failure")
    stop_cause = {21: "isolation_failure", 20: "auth_blocked", 2: "launcher_refused"}.get(exit_code, "launcher_error")
    return {"action": "stop", "block_event": "stopped", "block_cause": "stop", "stop_cause": stop_cause}


def run_decision(capture, run_id, task, group, stop_file_present=False):
    """after_run's decision for a launcher exit of 0 or 1, from the run's capture (and whether a STOP file exists)."""
    # The launcher writes run-status.json on every exit path, so a missing, unreadable or malformed one is an
    # interruption (A6: missing_record): the block is cancelled under the STOP it raises, never replaceable.
    broken = _stop_cancel("missing_record")
    try:
        record = results_record.record_run(capture, run_id, task, group)
    except (OSError, ValueError, TypeError, AttributeError):  # a record results_record.py cannot read
        return broken
    placeholders = record.get("placeholders_not_empty")
    if placeholders != [] and (placeholders is not None or record.get("recorded") is True):
        # Decision 7 first, recorded or not: a written placeholder, or a malformed list, is a sandbox failure.
        return _stop_cancel("sandbox_failure")
    checks = results_record._load(os.path.join(capture, "export-checks.json"))
    if isinstance(checks, dict) and checks.get("sandbox_failures") not in (None, 0):
        # A6.9: the Bash sandbox could not start: the launcher exits 22 (never 0 or 1) on exactly this, so the
        # decision recomputed from the capture is the one after_run gave on that exit.
        return _stop_cancel("sandbox_failure")
    # A missing, unreadable or non-object run-status.json reads as {} here; `valid` must be a real boolean, which
    # record_run does not check (it reads `valid is True`).
    status = results_record._load(os.path.join(capture, "run-status.json")) or {}
    if not isinstance(status.get("valid"), bool):
        return broken
    transcript = os.path.join(capture, "driver", "transcript.ndjson")
    cause = classify_session(transcript)
    run_class, run_cause = stage1_record.run_cause({"run_id": run_id, "task": task, "group": group}, record, None,
                                                   None)
    if cause == "external_outage" and (run_class, run_cause) != ("infrastructure", "provider_error"):
        # A6.9 (B1): an outage only when the run's own record agrees with its transcript: the provider error
        # run_status.py records when a session ends on one. Otherwise the runner, the resolver and the
        # eligibility check could disagree about the same run; it is an interruption, never replaced.
        cause = "unknown_error"
    if cause in PROVEN_CAUSES:
        return _stop_cancel(cause)  # A6: a resource constraint or an outage stops the stage too
    if stop_file_present:
        return {"action": "stop", "block_event": "stopped", "block_cause": "stop", "stop_cause": "launcher_error"}
    if cause is not None:
        return _stop_cancel(cause)
    # Anything the resolver will class as run-level infrastructure (stage1_record.run_cause, the resolver's own
    # function, on the same results entry: provider_error, launcher_stopped, run_invalid, arm_mismatch,
    # no_record), and any session the CLI ended on an error it did not recognise as a limit, cancels the block
    # now: that block attempt is infrastructure-invalid whatever its other run does, so the other run is never
    # spent (GPT review round 2 of a0b9564, finding 3). The run keeps its own cause in the record
    # (outcome_before_block_rule). A6: an unknown or unverified error is an interruption, unknown_error.
    if run_class == "infrastructure" or terminal_cli_error(transcript):
        return _stop_cancel("unknown_error")
    return {"action": "continue", "block_event": None, "block_cause": None, "stop_cause": None}


# A6.9 (B3b): the causes a run's capture proves by itself (stage1_record.PROVEN_CAUSES, where the closing rule is).
PROVEN_CAUSES = stage1_record.PROVEN_CAUSES


# A6.10 (GPT round 4, 1.3): the launcher steps whose stop tells its exit code (launch-run-cc.sh): the token scan of
# finish() (exit 21, an isolation failure) and the subscription auth check (exit 20, when it ran: api_checks exit N
# with N other than the launcher's initial 99).
_LAUNCHER_STEP = re.compile(re.escape(stage1_record.LAUNCHER_MARK) + r" '([^']*)'")
_API_EXIT = re.compile(r"api_checks exit (-?[0-9]+)")
OTHER_EXIT = 3  # any exit code launch-run-cc.sh does not name (after_run: a launcher_error STOP)


NAMED_EXITS = (0, 1, 2, 20, 21, 22)  # the exit codes launch-run-cc.sh names; any other is OTHER_EXIT to after_run


def possible_exits(capture):
    """A6.11 (breaker 5, F2): the launcher exits (launch-run-cc.sh) that leave this capture: a run that reached its end
    (no launcher stop) exits 0 or 1, run_status.py's verdict, or, A6.12, 22 alone when the Bash sandbox could not
    start (sandbox_failures in export-checks.json: the launcher exits 22 on exactly this, never 0 or 1); a launcher
    stop at the token scan exits 21; at a subscription auth check that ran and failed, 20; at any other step 1 (die),
    2 or any other code (a command that failed under `set -e`, or a signal); a run whose run-status.json is missing or
    unreadable (the launcher writes one on every exit path it reaches) 0, 1 or any other code (killed before or while
    writing it). A6.12: the exit the runner's decision record names must be one of these."""
    status = results_record._load(os.path.join(capture, "run-status.json"))
    if status is None:
        return (0, 1, OTHER_EXIT)
    reasons = status.get("invalid_reasons")
    if isinstance(reasons, list) and any(isinstance(x, str) and stage1_record.LAUNCHER_MARK in x for x in reasons):
        steps = [m.group(1) for x in reasons if isinstance(x, str) for m in [_LAUNCHER_STEP.search(x)] if m]
        api = [int(m.group(1)) for x in reasons if isinstance(x, str) for m in [_API_EXIT.fullmatch(x)] if m]
        if steps == ["token-leak"]:
            return (21,)
        if steps == ["auth-check"] and len(api) == 1 and api[0] not in (0, 99):
            return (20,)
        return (1, 2, OTHER_EXIT)
    checks = results_record._load(os.path.join(capture, "export-checks.json"))
    if isinstance(checks, dict) and checks.get("sandbox_failures") not in (None, 0):
        return (22,)
    return (0, 1)


# A6.12 (GPT round 5, finding 1): the block runner's own record of each decision, written into the run's capture when
# it decides (record_decision; the `after-run` command the workflow calls), and part of the capture part B attests.
DECISION_RECORD = "runner-decision.json"
DECISION_KIND = "aqd-phase-3.3-runner-decision"
DECISION_SCHEMA = 1
DECISION_RECORD_KEYS = ("kind", "schema_version", "run_id", "exit_code", "stop_file_present", "decision")


def record_decision(exit_code, capture, run_id, task, group, stop_file_present):
    """after_run's decision, written as the run's decision record (DECISION_RECORD) into its capture directory, with
    the launcher's exit code and whether the STOP file existed when the runner decided. A run is decided once: an
    existing record is never replaced. A run whose launcher left no capture directory (refused before it created
    one) gets no record: there is nothing to bind it to. Returns the decision."""
    decision = after_run(exit_code, capture, run_id, task, group, stop_file_present)
    if os.path.isdir(capture):
        record = {"kind": DECISION_KIND, "schema_version": DECISION_SCHEMA, "run_id": run_id, "exit_code": exit_code,
                  "stop_file_present": bool(stop_file_present), "decision": decision}
        try:
            with open(os.path.join(capture, DECISION_RECORD), "x", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True) + "\n")
        except FileExistsError:
            raise DispatchError(f"{run_id}: the run was already decided ({DECISION_RECORD} exists)") from None
    return decision


def recorded_decision(capture, run, stop_file=False):
    """A6.12 (GPT round 5, finding 1): the decision the block runner recorded for `run` in its capture
    (DECISION_RECORD), checked against the capture: None when the capture has no record; raises DispatchError when
    the record is unreadable or malformed, names another run, names an exit the capture cannot have
    (possible_exits), records a STOP file the store (`stop_file`) does not hold, or records a decision other than
    after_run's for its own exit, capture and STOP file."""
    path = os.path.join(capture, DECISION_RECORD)
    if not os.path.lexists(path):
        return None
    raw = outage_evidence._regular_bytes(path)
    try:
        record = outage_evidence.loads(raw if raw is not None else b"", "the runner's decision record")
    except outage_evidence.EvidenceError as exc:
        raise DispatchError(f"{run['run_id']}: {exc}") from None
    if not isinstance(record, dict) or sorted(record) != sorted(DECISION_RECORD_KEYS) \
            or record["kind"] != DECISION_KIND or not outage_evidence.same(record["schema_version"], DECISION_SCHEMA) \
            or not outage_evidence.same(record["run_id"], run["run_id"]) \
            or type(record["exit_code"]) is not int or not 0 <= record["exit_code"] <= 255 \
            or type(record["stop_file_present"]) is not bool or not stage1_record.decision_shape(record["decision"]):
        raise DispatchError(f"{run['run_id']}: the runner's decision record is malformed or names another run")
    code = record["exit_code"]
    if (code if code in NAMED_EXITS else OTHER_EXIT) not in possible_exits(capture):
        raise DispatchError(f"{run['run_id']}: the runner's decision record names exit {code}, which the launcher "
                            f"never leaves with this capture (possible: {list(possible_exits(capture))})")
    if record["stop_file_present"] and not stop_file:
        raise DispatchError(f"{run['run_id']}: the runner's decision record says a STOP file existed when it decided, "
                            "but the store holds none (STORE/sealed/STOP)")
    expected = after_run(code, capture, run["run_id"], run["task"], run["group"], record["stop_file_present"])
    if not outage_evidence.same(record["decision"], expected):
        raise DispatchError(f"{run['run_id']}: the runner's decision record is not after_run's decision for its exit "
                            f"{code}, its capture and its STOP file ({stage1_record.closing_text(expected)})")
    return record["decision"]


def capture_options(capture, run, stop_file=False):
    """A6.12 (GPT round 5, finding 1): what one run's capture tells the closing rule (stage1_record.closing_rule):
    None when the run has no capture (it never started); {"recorded": true, "decisions": [the runner's recorded
    decision]} when the capture holds the runner's decision record (recorded_decision: raises DispatchError on one
    that contradicts its capture); otherwise, the job lost before the runner decided, {"recorded": false,
    "decisions": after_run's decisions over the exits that leave the capture, without a STOP file}. A STOP file the
    store holds now is never read as one the runner saw: only the record says whether it did (A6.11's reading of
    both is gone). stage1_inputs.py records it for every attempt (`runner_options`), so the resolver applies the
    same rule as merge and analyze.py."""
    if not os.path.isdir(capture):
        return None
    decision = recorded_decision(capture, run, stop_file)
    if decision is not None:
        return {"recorded": True, "decisions": [decision]}
    out = []
    for code in possible_exits(capture):
        decision = after_run(code, capture, run["run_id"], run["task"], run["group"], False)
        if decision not in out:
            out.append(decision)
    return {"recorded": False, "decisions": out}


def closing_problem(log, sched, block, capture_dir, stop_file=False):
    """A6.9 (B3b, the independent review of 6932857): why block `block`'s closing entry in the log is not what its
    runs' captures give, or None: stage1_record.closing_rule (the one rule; the resolver applies it to the options
    stage1_inputs.py records) on each run's capture_options, from its capture directory, capture_dir(run_id), and
    whether the store holds a STOP file (A6.12: only to check a decision record that says the runner saw one)."""
    try:
        return stage1_record.closing_rule(log, sched, block,
                                          lambda run: capture_options(capture_dir(run["run_id"]), run, stop_file))
    except DispatchError as exc:
        return f"block {block}: {exc}"


# ------------------------------------------------------------------ the analysis store

def _store_schedule(store):
    path = os.path.join(store, "sealed", "schedule.json")
    try:
        sub = _json_bytes(_read(path), f"{store}: sealed/schedule.json")
    except OSError:
        raise DispatchError(f"{store}: no sealed/schedule.json") from None
    if not isinstance(sub, dict) or sub.get("kind") != schedule.STAGE1_BLOCK_KIND or schedule.validate(sub):
        raise DispatchError(f"{store}: the sealed schedule is not a valid block schedule")
    return sub


def check_store_log(store, sub, final_log, final):
    """A per-block store against the final schedule and log: schedule.check_dispatch_log (its block schedule a cut
    of the final schedule or an earlier version; its own block log present, a regular file, valid for its schedule,
    a byte prefix of the final log, recording its block as started). Raises DispatchError."""
    path = os.path.join(store, "sealed", schedule.BLOCK_LOG_NAME)
    try:
        data = _read(path) if os.path.isfile(path) and not os.path.islink(path) else None
        schedule.check_dispatch_log(sub, data, final_log, final)
    except (OSError, schedule.BlockLogError) as exc:
        raise DispatchError(f"{store}: {exc}") from None


def merge(final_bytes, log_bytes, stores, out, outage_evidence=None, deployments=None):
    """One analysis store for analyze.py from the per-block stores: their captures, the final Stage 1 schedule and
    the final block log. Refused: a store whose block schedule was not cut from a version of the final schedule
    (the same seed and design, its runs a prefix of the final runs, its block's runs the final ones), a store whose
    own block log is missing, malformed, not a prefix of the final log or silent on its block (check_store_log), two
    stores of one block, a capture outside its store's block, a block the log shows dispatched without a store, a store of a
    block the log never started, or an output directory that exists. A6.7: with a replacement in the log, the outage
    evidence must verify against the log. A6.9 (B3b): each block's closing entry is the block runner's decision
    recomputed from its runs' captures (closing_problem). A6.9 (B1, G4): every replacement verdict is recomputed with the one
    eligibility check (schedule.check_replacement_verdicts), and each outage-closed block's evidence claim about its
    cited run must equal that run's capture here (outage_evidence.claim_problem: its record, its transcript, their
    digests, its session times). A6.9 (B5, G5): the stage is read with schedule.final_block_states, as every reader
    reads it: a verdict still due, a block still open, and an archived deployment listing (required) that does not
    agree with the log are refused."""
    sched = load_stage1(final_bytes)
    try:
        log = schedule.parse_block_log(log_bytes)
        schedule.check_block_log_against(log, sched)
    except schedule.BlockLogError as exc:
        raise DispatchError(f"block log: {exc}") from None
    if log["due"] is not None:
        # A6.9 (G5): a block closed by an external outage whose replacement verdict is still due: the stage is not
        # finished, and the verdict could still go either way, so nothing is merged for analysis.
        raise DispatchError(f"block log: block {log['due']} was closed by an external outage and its replacement "
                            "verdict is still due: the stage is not finished")
    seen = {}
    for store in stores:
        sub = _store_schedule(store)
        block = sub["block"]
        if block in seen:
            raise DispatchError(f"block {block} has two stores")
        if log["state"].get(block, (None,))[0] in (None, "not_started"):
            raise DispatchError(f"{store}: the block log never started block {block}")
        captures = os.path.join(store, "captures")
        names = sorted(os.listdir(captures)) if os.path.isdir(captures) else []
        stray = sorted(set(names) - {r["run_id"] for r in sub["runs"]})
        if stray:
            raise DispatchError(f"{store}: captures outside its block ({len(stray)})")
        check_store_log(store, sub, log_bytes, sched)  # the check stage1_inputs.py shares (A5.12)
        seen[block] = (store, names)
    dispatched = sorted(b for b, (state, _) in log["state"].items() if state != "not_started")
    missing = [b for b in dispatched if b not in seen]
    if missing:
        raise DispatchError(f"blocks dispatched without a store: {missing[:3]}")
    for block, (store, _) in sorted(seen.items()):
        # A6.9 (B3b): each block's closing entry is the runner's decision recomputed from its runs' captures.
        problem = closing_problem(log, sched, block, lambda run_id, store=store: os.path.join(store, "captures",
                                                                                               run_id),
                                  os.path.exists(os.path.join(store, "sealed", "STOP")))  # A6.11 (F2)
        if problem:
            raise DispatchError(f"block log: {problem}")
    try:
        schedule.final_block_states(log, sched, outage_evidence, deployments)  # the verdicts, the listing (B5)
    except schedule.BlockLogError as exc:
        raise DispatchError(f"block log: {exc}") from None
    for block in schedule.verdict_blocks(log):
        cited = schedule.cited_run_of((outage_evidence or {}).get(block), block, sched)
        if cited is not None and block in seen:
            problem = _claim_problem(outage_evidence[block],
                                     _capture_facts(os.path.join(seen[block][0], "captures", cited)))
            if problem:
                raise DispatchError(f"block {block}: {problem}")
    if os.path.lexists(out):
        raise DispatchError("the output directory exists")
    os.makedirs(os.path.join(out, "sealed"), mode=0o700)
    os.makedirs(os.path.join(out, "captures"), mode=0o700)
    _write_new(os.path.join(out, "sealed", "schedule.json"), final_bytes)
    _write_new(os.path.join(out, "sealed", schedule.BLOCK_LOG_NAME), log_bytes)
    stopped = [block for block, (store, _) in sorted(seen.items())
               if os.path.exists(os.path.join(store, "sealed", "STOP"))]
    if stopped:
        # A6.11 (breaker 5, F2): the runner's decision depends on a STOP file, so analyze.py reads the closings with
        # the STOP files the per-block stores held (A6.12: to check a decision record that says the runner saw one).
        _write_new(os.path.join(out, "sealed", "STOP"), ("STOP files of the per-block stores: " + ", ".join(stopped)
                                                        + "\n").encode("utf-8"))
    for block, (store, names) in sorted(seen.items()):
        for name in names:
            src = os.path.join(store, "captures", name)
            if not stat.S_ISDIR(os.lstat(src).st_mode):
                raise DispatchError(f"{store}: a capture is not a directory")
            shutil.copytree(src, os.path.join(out, "captures", name), symlinks=True)
    return {"blocks": sorted(seen), "captures": sum(len(n) for _, n in seen.values())}


# ------------------------------------------------------------------ command line

def _load_json_file(path, what):
    try:
        return _json_bytes(_read(path), what)
    except OSError:
        raise DispatchError(f"{what} is unreadable") from None


def _load_evidence(path):
    """The outage evidence file ({block: record}), read by the one reader that refuses a repeated key, an over-long
    integer or nesting too deep (outage_evidence.load; A6.9, B6), never the last-wins way."""
    try:
        return outage_evidence.load_by_block(path)  # A6.11: a non-object is refused, as every reader refuses it
    except OSError:
        raise DispatchError("the outage evidence is unreadable") from None
    except outage_evidence.EvidenceError as exc:  # the one reader's refusal, which says why it is unreadable
        raise DispatchError(str(exc)) from None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("approval")
    for name in ("--schedule", "--task-delivery", "--skill", "--cli-version", "--cli-sha256", "--cli-tarball-sha256",
                 "--out"):
        s.add_argument(name, required=True)
    s = sub.add_parser("check-approval")
    for name in ("--approval", "--schedule", "--skill"):
        s.add_argument(name, required=True)
    s.add_argument("--approval-sha256")
    s.add_argument("--template", action="store_true", help="check the unfilled template (owner fields empty)")
    s = sub.add_parser("plan")
    s.add_argument("--schedule", required=True)
    s = sub.add_parser("block-schedule")
    for name in ("--schedule", "--block", "--out"):
        s.add_argument(name, required=True)
    s = sub.add_parser("log")
    s.add_argument("--log", required=True)
    s.add_argument("--event", required=True, choices=schedule.BLOCK_EVENTS + schedule.STAGE_EVENTS)
    for name in ("--block", "--cause", "--note", "--utc"):
        s.add_argument(name)
    s = sub.add_parser("log-check")
    s.add_argument("--log", required=True)
    s.add_argument("--schedule")
    s.add_argument("--prefix", action="append", default=[])
    s = sub.add_parser("block-events")
    for name in ("--log", "--schedule", "--out"):
        s.add_argument(name, required=True)
    s.add_argument("--deployments", required=True, help="the archived deployment listing, every page (A6.9)")
    s.add_argument("--outage-evidence", help="outage evidence records keyed by replaced block (A6)")
    s = sub.add_parser("check-dispatch")
    for name in ("--block", "--approval", "--approval-sha256", "--schedule", "--skill", "--log-at-approval",
                 "--log-now", "--deployments"):
        s.add_argument(name, required=True)
    s.add_argument("--block-schedule", help="the dispatch's sealed block schedule, checked against the approval")
    s.add_argument("--outage-evidence", help="outage evidence records keyed by replaced block (A6)")
    what = "the usage limit, rate limit, outage-type or unknown error that ended a session (A6, A6.7)"
    s = sub.add_parser("classify", help=what, description=what)
    s.add_argument("--transcript", required=True)
    s = sub.add_parser("after-run")
    s.add_argument("--exit", type=int, required=True)
    for name in ("--capture", "--run-id", "--task", "--group"):
        s.add_argument(name, required=True)
    s.add_argument("--stop-file")
    s = sub.add_parser("merge")
    for name in ("--schedule", "--log", "--out"):
        s.add_argument(name, required=True)
    s.add_argument("--deployments", required=True, help="the archived deployment listing, every page (A6.9)")
    s.add_argument("--store", action="append", required=True)
    s.add_argument("--outage-evidence", help="outage evidence records keyed by replaced block (A6, A6.7)")
    args = p.parse_args(argv)
    try:
        return _run(args)
    except (DispatchError, task_pack.PackError, schedule.BlockLogError) as exc:
        print(f"[stage1-dispatch] refused: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"[stage1-dispatch] refused: unreadable or unwritable input ({type(exc).__name__})", file=sys.stderr)
        return 2


def _run(args):
    if args.command == "approval":
        sched = load_stage1(_read(args.schedule))
        delivery = _load_json_file(args.task_delivery, "the task_delivery section")
        pins = {"manifest_sha256": delivery.get("manifest_sha256") if isinstance(delivery, dict) else None,
                "draw_sha256": delivery.get("draw_sha256") if isinstance(delivery, dict) else None,
                "digests_sha256": delivery.get("digests_sha256") if isinstance(delivery, dict) else None,
                "skill_sha256": sha256(_read(args.skill)), "cli_version": args.cli_version,
                "cli_sha256": args.cli_sha256, "cli_tarball_sha256": args.cli_tarball_sha256}
        approval = build_approval(sched, pins, delivery)
        _write_new(args.out, (json.dumps(approval, indent=2) + "\n").encode("utf-8"))
        print(f"[stage1-dispatch] approval template written: {len(approval['approved_runs'])} runs in "
              f"{len(approval['blocks'])} blocks; schedule {approval['schedule']['sha256']}")
        return 0
    if args.command == "check-approval":
        reasons = check_approval(_read(args.approval), _read(args.schedule), _read(args.skill), args.approval_sha256,
                                 template=args.template)
        for r in reasons:
            print(f"approval: {r}")
        print("stage 1 approval: " + ("VERIFIED" if not reasons else "REFUSED"))
        return 0 if not reasons else 1
    if args.command == "plan":
        print(json.dumps(dispatch_plan(load_stage1(_read(args.schedule))), indent=2))
        return 0
    if args.command == "block-schedule":
        sched = load_stage1(_read(args.schedule))
        try:
            sub = schedule.make_block_schedule(sched, args.block)
        except ValueError as exc:
            raise DispatchError(str(exc)) from None
        _write_new(args.out, schedule.schedule_bytes(sub))
        print(f"[stage1-dispatch] block schedule {args.block}: {len(sub['runs'])} run(s)")
        return 0
    if args.command == "log":
        entry = append_log(args.log, args.event, args.block, args.cause, args.note, args.utc)
        print(schedule.block_log_line(entry).decode("ascii"), end="")
        return 0
    if args.command == "log-check":
        data = _read(args.log)
        log = schedule.parse_block_log(data)
        if args.schedule:
            schedule.check_block_log_against(log, load_stage1(_read(args.schedule)))
        for older in args.prefix:
            check_prefix(_read(older), data)
        print(f"[stage1-dispatch] block log valid: {len(log['entries'])} entries; STOP "
              f"{'in force (' + log['stop'] + ')' if log['stop'] else 'not in force'}; open block {log['open']}")
        return 0
    if args.command == "block-events":
        sched = load_stage1(_read(args.schedule))
        evidence = _load_evidence(args.outage_evidence) if args.outage_evidence else None
        events = block_events(schedule.parse_block_log(_read(args.log)), sched, evidence,
                              _load_json_file(args.deployments, "the deployment listing"))
        _write_new(args.out, (json.dumps(events, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        print(f"[stage1-dispatch] block events for {len(events)} blocks written")
        return 0
    if args.command == "check-dispatch":
        approval_bytes, schedule_raw = _read(args.approval), _read(args.schedule)
        reasons = check_approval(approval_bytes, schedule_raw, _read(args.skill), args.approval_sha256)
        if not reasons:
            try:
                deployments = json.loads(_read(args.deployments).decode("utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                deployments = None
            sub = _load_json_file(args.block_schedule, "the block schedule") if args.block_schedule else None
            reasons = check_dispatch(args.block, json.loads(approval_bytes.decode("utf-8")),
                                     load_stage1(schedule_raw), _read(args.log_at_approval), _read(args.log_now),
                                     deployments, sub,
                                     _load_evidence(args.outage_evidence) if args.outage_evidence else None)
        for r in reasons:
            print(f"dispatch: {r}")
        print(f"stage 1 dispatch of block {args.block}: " + ("ALLOWED" if not reasons else "REFUSED"))
        return 0 if not reasons else 1
    if args.command == "classify":
        print(classify_session(args.transcript) or "none")
        return 0
    if args.command == "after-run":
        stop = bool(args.stop_file) and os.path.exists(args.stop_file)
        # A6.12: the decision is recorded in the run's capture (record_decision) before it is printed.
        decision = record_decision(args.exit, args.capture, args.run_id, args.task, args.group, stop)
        print(json.dumps(decision, sort_keys=True))
        return 0
    if args.command == "merge":
        evidence = _load_evidence(args.outage_evidence) if args.outage_evidence else None
        summary = merge(_read(args.schedule), _read(args.log), args.store, args.out, evidence,
                        _load_json_file(args.deployments, "the deployment listing"))
        print(f"[stage1-dispatch] merged {len(summary['blocks'])} block store(s), {summary['captures']} capture(s)")
        return 0
    raise AssertionError(args.command)


if __name__ == "__main__":
    sys.exit(main())
