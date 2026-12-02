#!/usr/bin/env python3
"""Create and read the sealed run schedule.

    schedule.py create --out SEALED_DIR/schedule.json --models REF[,REF...]
                       [--tasks NEW-01,NEW-02,NEW-03] [--repetitions N] [--seed HEX] [--counterbalance]
    schedule.py next   --schedule FILE --captures DIR     # first run without run-status.json (exit 3: none;
                                                       #   exit 2: a malformed block log next to FILE)
    schedule.py get    --schedule FILE --run-id ID --key model|task|group|env|blind_id|repetition|block
    schedule.py rerun  --schedule FILE --run-id ID --reason TEXT
    schedule.py stage1 --out SEALED_DIR/schedule.json --models REF --draw SEALED_DRAW.json [--seed HEX]
    schedule.py replace-block --schedule FILE --block ID --reason TEXT --block-log LOG --outage-evidence FILE
                                                       # Stage 1 only; eligibility is derived (A6)

REF is provider/model[#variant] (Claude: anthropic/..., Grok: xai/...).
Smoke pilot: --tasks NEW-02 --repetitions 1 with both models = 4 runs.

Design (pre-registered):
  * models x tasks x repetitions blocks; each block holds one control and one
    treatment run of the same model and task, in random order; block order is
    random. The skill effect is only ever estimated within one model: control
    and treatment of a block share model, task, interface and settings.
  * Which OS user / environment label (env-a / env-b) hosts which group is
    random and recorded only here.
  * run_id (r-<10 hex>) appears in operator files and in the agent's working
    path; blind_id (b-<8 hex>) is a second, independent label used only in
    scorer packets, so packets cannot be matched to run order or logs.
  * --counterbalance (Phase 3.3 proposal; off by default, so every Phase 3.2
    schedule is reproduced byte for byte): which arm runs first is balanced
    instead of drawn independently per block. For every model and task, the
    treatment-first blocks number floor(reps/2) or ceil(reps/2); the odd extras
    are split so each model, and the whole schedule, differ by at most one; which blocks get
    which order is random. This removes the arm/position confound (in Phase 3.2
    treatment ran first in 4/4 pairs by chance).
The seed is generated with the OS CSPRNG unless given, and is recorded.

Phase 3.3 Stage 1 (harness item H3; DESIGN.md section 6, STAGE1-RECORD.md
sections 1 and 3, amendment A3). `stage1` builds the 28-run calibration
schedule from the sealed draw's calibration set (two tasks per tier) for ONE
model, and nothing else; `create` and every Phase 3.2 schedule are unchanged.
  * Paired blocks: every calibration task x 2 repetitions, one control and one
    treatment run each (kind "paired"), counterbalanced by the same rule as
    --counterbalance (_balanced_first_arms): per task one treatment-first and
    one control-first block, so 6 of each in all.
  * Calibration blocks: two extra blocks per HARD calibration task, each ONE
    control run (kind "calibration", repetitions 3 and 4), so the stop rule has
    8 hard control runs. Block order over all 16 blocks is random.
  * Every run has order, block ("B01".."B16", a string), model, task, tier
    (from the draw), kind, repetition, group, env, run_id and blind_id. The
    design records the draw's label and SHA-256, the tiers and the counts.
  * Only the committed sealed draw: its label, SHA-256 and calibration set are
    pinned (SEALED_DRAW, SEALED_CALIBRATION_TIERS), and both `stage1` and
    validate() refuse a schedule of any other draw or calibration set.
  * The seed is handled as in `create` (given or CSPRNG, recorded); how the
    freeze derives it is decided separately. validate() rebuilds the original
    blocks from the recorded seed and design and refuses any difference.
  * `replace-block` appends the ONE replacement of a block: a block "<ID>-R"
    with exactly the same slots (task, group, repetition, kind, tier, model,
    env) and new ids, each run carrying replaces_block and replacement_reason.
    It refuses a second replacement, a replacement of a replacement and an
    unknown block. A6 (A6.9): it also refuses a block that is not
    replacement-eligible, by the one eligibility check every reader shares
    (replace_block_verified, eligibility_problem): closed by an external outage
    in the block log, its outage evidence verified. Per-run reruns (`rerun`,
    replaces_slot) are refused for Stage 1.

Phase 3.3 Stage 1 dispatch (harness item H4, part A; STAGE1-RECORD.md section
11, amendment A5). One dispatch runs one block attempt:
  * its sealed schedule is a block schedule (kind
    "aqd-phase-3.3-stage1-block-schedule", make_block_schedule): only that
    block's runs, plus the whole Stage 1 schedule it was cut from and that
    schedule's SHA-256; validate() accepts it only if it is exactly that cut of
    a valid Stage 1 schedule;
  * an optional block log next to the sealed schedule (block-log.jsonl,
    parse_block_log) records every block attempt (started, completed,
    cancelled, stopped, not_started, replaced) and the stage's STOP. `next`
    skips every run of a block the log closes, and of every unstarted block
    while a STOP is in force; a malformed log makes `next` exit 2. Without a
    block log every command behaves exactly as before.

Stage 1 replacement policy (STAGE1-RECORD.md section 12, amendment A6; owner
decisions of 2026-12-01). A block is replaced only after an external outage
verified by outage_evidence.py (the run's own error and an official status-page
incident); never after a usage or rate limit, an interruption, a sandbox
failure or a STOP cut. At most 2 replacement blocks per stage, one per original
block. Every cancellation comes with a stage STOP, logged first; a resource
STOP is cleared only with a cool-down note. `replace-block` takes the block log
and the outage evidence and refuses unless the evidence verifies.
"""
import argparse
import datetime
import hashlib
import json
import os
import random
import re
import secrets
import sys

from aqd_common import parse_model
import outage_evidence

TASKS = ("NEW-01", "NEW-02", "NEW-03")
# Tasks a schedule may name explicitly. The default design (TASKS) is the pre-registered pilot.
# The 28 frozen Phase 3.3 tasks (evaluations/phase-3.3/draw/tiers-2026-11-30.json; a test pins the two equal). IDs
# only: they may be named explicitly, and the default design above is unchanged.
PHASE33_TASKS = tuple(f"E{i}" for i in range(1, 13)) + tuple(f"M{i}" for i in range(1, 11)) \
    + tuple(f"H{i}" for i in range(1, 7))
KNOWN_TASKS = TASKS + ("NEW-04", "SMOKE", "PROBE-CC") + PHASE33_TASKS  # SMOKE, PROBE-CC: harness checks only
REPETITIONS = 3
GROUPS = ("control", "treatment")


def _balanced_first_arms(rng, blocks, repetitions):
    """{block: arm that runs first}, balanced per (model, task), per model and overall (module docstring).

    With odd repetitions each (model, task) has one 'extra' block. Within a model the extras are split evenly;
    when a model has an odd number of tasks, its leftover extra alternates between arms across models (random
    start), so the whole schedule also differs by at most one."""
    models = sorted({model for model, _, _ in blocks})
    odd_arm = rng.choice(GROUPS)
    first = {}
    for model in models:
        tasks = sorted({task for m, task, _ in blocks if m == model})
        extras = []
        if repetitions % 2:
            extras = ["treatment"] * (len(tasks) // 2) + ["control"] * (len(tasks) // 2)
            if len(tasks) % 2:
                extras.append(odd_arm)
                odd_arm = "control" if odd_arm == "treatment" else "treatment"
            rng.shuffle(extras)
        for index, task in enumerate(tasks):
            arms = ["treatment"] * (repetitions // 2) + ["control"] * (repetitions // 2)
            if repetitions % 2:
                arms.append(extras[index])
            rng.shuffle(arms)
            for rep, arm in zip(range(1, repetitions + 1), arms):
                first[(model, task, rep)] = arm
    return first


def make_schedule(seed_hex, models, tasks=TASKS, repetitions=REPETITIONS, counterbalance=False):
    for ref in models:
        parse_model(ref)
    if len(set(models)) != len(models) or not models:
        raise ValueError("models must be a non-empty list without duplicates")
    unknown = sorted(set(tasks) - set(KNOWN_TASKS))
    if unknown or not tasks or repetitions < 1:
        raise ValueError(f"bad design: tasks={tasks} repetitions={repetitions}")
    rng = random.Random(int(seed_hex, 16))
    envs = ["env-a", "env-b"]
    rng.shuffle(envs)
    env_for = dict(zip(GROUPS, envs))
    blocks = [(model, task, rep) for model in models for task in tasks for rep in range(1, repetitions + 1)]
    rng.shuffle(blocks)
    first_arm = _balanced_first_arms(rng, blocks, repetitions) if counterbalance else None
    used = set()

    def fresh(prefix, nbytes):
        while True:
            value = f"{prefix}-{rng.getrandbits(nbytes * 8):0{nbytes * 2}x}"
            if value not in used:
                used.add(value)
                return value

    runs = []
    for block_index, (model, task, rep) in enumerate(blocks, start=1):
        if first_arm is None:
            order = list(GROUPS)
            rng.shuffle(order)
        else:
            order = sorted(GROUPS, key=lambda g: g != first_arm[(model, task, rep)])
        for group in order:
            runs.append({"order": len(runs) + 1, "block": block_index, "model": model, "task": task, "repetition": rep,
                         "group": group, "env": env_for[group], "run_id": fresh("r", 5), "blind_id": fresh("b", 4)})
    design = {"models": list(models), "tasks": list(tasks), "repetitions": repetitions, "groups": list(GROUPS)}
    if counterbalance:
        design["counterbalanced"] = True
    return {
        "schema_version": 2,
        "kind": "aqd-phase-3.2-sealed-schedule",
        "seed": seed_hex,
        "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "design": design,
        "env_for_group": env_for,
        "runs": runs,
    }


MAX_RERUNS_PER_SLOT = 1


def add_rerun(schedule, run_id, reason):
    """Append a replacement for an infrastructure-invalid run (same slot, new ids)."""
    if schedule.get("kind") == STAGE1_KIND:
        raise ValueError("Stage 1 replaces whole blocks, never single runs: use replace-block")
    runs = schedule["runs"]
    original = next((r for r in runs if r["run_id"] == run_id), None)
    if original is None:
        raise ValueError(f"unknown run id {run_id}")
    slot = original.get("replaces_slot", original["run_id"])
    attempts = sum(1 for r in runs if r.get("replaces_slot") == slot)
    if attempts >= MAX_RERUNS_PER_SLOT:
        raise ValueError(f"slot {slot} already has {attempts} rerun(s); the protocol allows {MAX_RERUNS_PER_SLOT}")
    used = {r["run_id"] for r in runs} | {r["blind_id"] for r in runs}
    while True:
        new_run, new_blind = f"r-{secrets.token_hex(5)}", f"b-{secrets.token_hex(4)}"
        if new_run not in used and new_blind not in used:
            break
    entry = {k: original[k] for k in ("block", "model", "task", "repetition", "group", "env")}
    entry.update({"order": len(runs) + 1, "run_id": new_run, "blind_id": new_blind, "replaces_slot": slot,
                  "replaces_run": run_id, "rerun_reason": reason})
    runs.append(entry)
    return entry


def validate(schedule):
    if isinstance(schedule, dict) and schedule.get("kind") == STAGE1_KIND:
        return validate_stage1(schedule)  # H3; every other schedule is checked exactly as before
    if isinstance(schedule, dict) and schedule.get("kind") == STAGE1_BLOCK_KIND:
        return validate_block_schedule(schedule)  # H4: one dispatch's sealed schedule, one block of Stage 1
    runs = [r for r in schedule["runs"] if "replaces_slot" not in r]
    design = schedule.get("design") or {}
    models, tasks, reps = design.get("models") or [], design.get("tasks") or [], design.get("repetitions") or 0
    problems = []
    if not models or not tasks or reps < 1:
        return ["schedule has no design section"]
    expected = len(models) * len(tasks) * reps * len(GROUPS)
    if len(runs) != expected:
        problems.append(f"expected {expected} runs, found {len(runs)}")
    for model in models:
        for task in tasks:
            for group in GROUPS:
                n = sum(1 for r in runs if r.get("model") == model and r["task"] == task and r["group"] == group)
                if n != reps:
                    problems.append(f"{model}/{task}/{group}: {n} runs")
    for block in {r["block"] for r in runs}:
        members = [r for r in runs if r["block"] == block]
        if sorted(r["group"] for r in members) != sorted(GROUPS) or len({(r["model"], r["task"]) for r in members}) != 1:
            problems.append(f"block {block} is not one control and one treatment of the same model and task")
    every = schedule["runs"]
    ids = [r["run_id"] for r in every] + [r["blind_id"] for r in every]
    if len(ids) != len(set(ids)):
        problems.append("duplicate identifiers")
    envs = schedule["env_for_group"]
    if sorted(envs.values()) != ["env-a", "env-b"]:
        problems.append("group/environment mapping is not a bijection")
    for r in runs:
        if r["env"] != envs[r["group"]]:
            problems.append(f"{r['run_id']}: env does not match group")
    if design.get("counterbalanced"):
        first = {}
        for r in sorted(runs, key=lambda r: r["order"]):
            first.setdefault(r["block"], r)
        def unbalanced(selected):
            n = sum(r["group"] == "treatment" for r in selected)
            return abs(2 * n - len(selected)) > 1
        if unbalanced(list(first.values())):
            problems.append("counterbalanced schedule: treatment-first and control-first blocks differ by more than one")
        for model in models:
            if unbalanced([r for r in first.values() if r["model"] == model]):
                problems.append(f"counterbalanced schedule: {model} first arms are not balanced")
            for task in tasks:
                if unbalanced([r for r in first.values() if r["model"] == model and r["task"] == task]):
                    problems.append(f"counterbalanced schedule: {model}/{task} first arms are not balanced")
    return problems


# ------------------------------------------------------------------ Phase 3.3 Stage 1 (harness item H3)

STAGE1_KIND = "aqd-phase-3.3-stage1-schedule"
STAGE1_SCHEMA_VERSION = 1
STAGE1_STAGE = "stage1-calibration"
DRAW_KIND = "aqd-phase-3.3-sealed-draw"  # draw/sealed_draw.py
TIERS = ("easy", "medium", "hard")
RUN_KINDS = ("paired", "calibration")  # stage1_record.KINDS
# DESIGN.md section 6: two calibration tasks per tier, two runs per arm (24 paired runs), and two extra control-only
# runs on each hard calibration task (4 runs), so the stop rule has 8 hard control runs; 28 runs in all.
STAGE1_TASKS_PER_TIER = 2
STAGE1_REPETITIONS = 2
STAGE1_CALIBRATION_CONTROL_RUNS = {"hard": 2}
STAGE1_HARD_CONTROL_RUNS = 8  # stage1_record.STOP_RULE["hard_control_runs"] (a test pins the equality)
STAGE1_KEYS = ("schema_version", "kind", "seed", "created_utc", "design", "env_for_group", "runs")
STAGE1_DESIGN_KEYS = ("stage", "models", "tasks", "tiers", "repetitions", "calibration_control_runs", "groups",
                      "counterbalanced", "draw")
STAGE1_RUN_KEYS = ("order", "block", "model", "task", "tier", "kind", "repetition", "group", "env", "run_id",
                   "blind_id")
STAGE1_REPLACEMENT_KEYS = STAGE1_RUN_KEYS + ("replaces_block", "replacement_reason")
REPLACEMENT_SUFFIX = "-R"
# The committed sealed draw, evaluations/phase-3.3/draw/draw-2026-11-30.json (G3-GAP-CHECK.md section 8): a Stage 1
# schedule is made from it and from nothing else. A test pins these values to the committed file; validate() and so
# the native preflight check every Stage 1 schedule against them (the independent review of 7dfde08, finding 2).
SEALED_DRAW = {"label": "aqd-phase-3.3-sealed-draw-v1",
               "sha256": "78071b4a817cd8518780bfeff9f4cbfee41703d10c3a506c22cd1dea2da6f43b"}
SEALED_CALIBRATION_TIERS = {"E5": "easy", "E9": "easy", "M10": "medium", "M4": "medium", "H1": "hard", "H6": "hard"}
# Used with fullmatch only: "$" also accepts a trailing newline (the independent review of 7dfde08, finding 4).
_SEED = re.compile(r"[0-9a-f]+")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_RUN_ID = re.compile(r"r-[0-9a-f]{10}")
_BLIND_ID = re.compile(r"b-[0-9a-f]{8}")
_BLOCK = re.compile(r"B[0-9]{2}")


def _int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def stage1_tier_problems(tiers):
    """Problems with a {task: tier} calibration set: Phase 3.3 task IDs, known tiers, two tasks per tier."""
    if not isinstance(tiers, dict) or not tiers:
        return ["the calibration set is empty or not an object"]
    problems = [f"{t}: not a Phase 3.3 task" for t in sorted(map(str, tiers)) if t not in PHASE33_TASKS]
    problems += [f"{t}: tier {v!r} is not one of {TIERS}" for t, v in sorted(tiers.items(), key=str)
                 if not isinstance(v, str) or v not in TIERS]
    for tier in TIERS:
        n = sum(v == tier for v in tiers.values())
        if n != STAGE1_TASKS_PER_TIER:
            problems.append(f"the {tier} tier has {n} calibration tasks, Stage 1 needs {STAGE1_TASKS_PER_TIER}")
    return problems


def stage1_tiers(draw):
    """{task: tier} of the sealed draw's calibration set (draw/sealed_draw.py). Raises ValueError otherwise."""
    if not isinstance(draw, dict) or draw.get("kind") != DRAW_KIND or not isinstance(draw.get("tasks"), dict):
        raise ValueError(f"not a sealed draw of kind {DRAW_KIND}")
    tiers = {}
    for task, meta in draw["tasks"].items():
        if not isinstance(meta, dict) or meta.get("set") not in ("calibration", "confirmatory") \
                or meta.get("tier") not in TIERS:
            raise ValueError(f"draw entry {task!r} is malformed")
        if meta["set"] == "calibration":
            tiers[task] = meta["tier"]
    problems = stage1_tier_problems(tiers)
    if problems:
        raise ValueError("the draw's calibration set is not the Stage 1 design: " + "; ".join(problems))
    return tiers


def _stage1_extra(tier):
    return STAGE1_CALIBRATION_CONTROL_RUNS.get(tier, 0)


def _stage1_original_runs(seed_hex, model, tiers):
    """(tasks, env_for_group, runs) of the original Stage 1 blocks: deterministic in the seed, model and tiers."""
    rng = random.Random(int(seed_hex, 16))
    envs = ["env-a", "env-b"]
    rng.shuffle(envs)
    env_for = dict(zip(GROUPS, envs))
    tasks = sorted(tiers, key=lambda t: (TIERS.index(tiers[t]), t))
    reps = STAGE1_REPETITIONS
    paired = [(model, task, rep) for task in tasks for rep in range(1, reps + 1)]
    extra = [(model, task, rep) for task in tasks for rep in range(reps + 1, reps + 1 + _stage1_extra(tiers[task]))]
    blocks = [(b, "paired") for b in paired] + [(b, "calibration") for b in extra]
    rng.shuffle(blocks)
    # The same counterbalancing as `create --counterbalance`, over the paired blocks; calibration blocks hold one
    # control run and have no arm order.
    first_arm = _balanced_first_arms(rng, paired, reps)
    used = set()

    def fresh(prefix, nbytes):
        while True:
            value = f"{prefix}-{rng.getrandbits(nbytes * 8):0{nbytes * 2}x}"
            if value not in used:
                used.add(value)
                return value

    runs = []
    for index, ((m, task, rep), kind) in enumerate(blocks, start=1):
        groups = sorted(GROUPS, key=lambda g: g != first_arm[(m, task, rep)]) if kind == "paired" else ["control"]
        for group in groups:
            runs.append({"order": len(runs) + 1, "block": f"B{index:02d}", "model": m, "task": task,
                         "tier": tiers[task], "kind": kind, "repetition": rep, "group": group,
                         "env": env_for[group], "run_id": fresh("r", 5), "blind_id": fresh("b", 4)})
    return tasks, env_for, runs


def _stage1_schedule(seed_hex, model, tiers, draw_ref):
    """The Stage 1 schedule for a calibration set; make_stage1_schedule checks that it is the sealed draw's."""
    tasks, env_for, runs = _stage1_original_runs(seed_hex, model, tiers)
    design = {"stage": STAGE1_STAGE, "models": [model], "tasks": tasks, "tiers": {t: tiers[t] for t in tasks},
              "repetitions": STAGE1_REPETITIONS,
              "calibration_control_runs": {t: _stage1_extra(tiers[t]) for t in tasks if _stage1_extra(tiers[t])},
              "groups": list(GROUPS), "counterbalanced": True, "draw": dict(draw_ref)}
    return {
        "schema_version": STAGE1_SCHEMA_VERSION,
        "kind": STAGE1_KIND,
        "seed": seed_hex,
        "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "design": design,
        "env_for_group": env_for,
        "runs": runs,
    }


def make_stage1_schedule(seed_hex, models, draw, draw_sha256):
    """The Stage 1 calibration schedule (module docstring) from the committed sealed draw, for exactly one model.
    `draw` is the draw's content and `draw_sha256` the SHA-256 of its bytes; both must be the sealed draw's."""
    for ref in models:
        parse_model(ref)
    if len(models) != 1:
        raise ValueError("a Stage 1 schedule has exactly one model (the resolver's slots carry no model)")
    if not isinstance(seed_hex, str) or not _SEED.fullmatch(seed_hex):
        raise ValueError("the seed must be lowercase hex")
    if not isinstance(draw_sha256, str) or not _SHA256.fullmatch(draw_sha256):
        raise ValueError("the draw's SHA-256 must be 64 lowercase hex")
    tiers = stage1_tiers(draw)
    if {"label": draw.get("label"), "sha256": draw_sha256} != SEALED_DRAW or tiers != SEALED_CALIBRATION_TIERS:
        raise ValueError(f"not the committed sealed draw ({SEALED_DRAW['label']}, SHA-256 "
                         f"{SEALED_DRAW['sha256'][:12]}...): its label, hash or calibration set differs")
    return _stage1_schedule(seed_hex, models[0], tiers, SEALED_DRAW)


def _stage1_design_problems(design):
    if not isinstance(design, dict) or sorted(design) != sorted(STAGE1_DESIGN_KEYS):
        return [f"Stage 1 design keys are not {list(STAGE1_DESIGN_KEYS)}"]
    problems = []
    if design["stage"] != STAGE1_STAGE:
        problems.append(f"design stage is not {STAGE1_STAGE}")
    models = design["models"]
    if not isinstance(models, list) or len(models) != 1 or not isinstance(models[0], str):
        problems.append("a Stage 1 schedule has exactly one model")
    else:
        try:
            parse_model(models[0])
        except ValueError as exc:
            problems.append(f"model: {exc}")
    tiers = design["tiers"]
    tier_problems = stage1_tier_problems(tiers)
    problems += tier_problems
    if not tier_problems:
        if design["tasks"] != sorted(tiers, key=lambda t: (TIERS.index(tiers[t]), t)):
            problems.append("design tasks are not the calibration tasks in tier order")
        if design["calibration_control_runs"] != {t: _stage1_extra(v) for t, v in tiers.items() if _stage1_extra(v)}:
            problems.append("design calibration_control_runs is not two per hard calibration task")
    if not _int(design["repetitions"]) or design["repetitions"] != STAGE1_REPETITIONS:
        problems.append(f"design repetitions is not {STAGE1_REPETITIONS}")
    if design["groups"] != list(GROUPS):
        problems.append(f"design groups are not {list(GROUPS)}")
    if design["counterbalanced"] is not True:
        problems.append("a Stage 1 schedule is counterbalanced")
    if design["draw"] != SEALED_DRAW:
        problems.append("design draw is not the committed sealed draw's label and SHA-256")
    if not tier_problems and tiers != SEALED_CALIBRATION_TIERS:
        problems.append("design tiers are not the committed sealed draw's calibration set")
    return problems


def _stage1_run_problems(r, envs):
    replacement = "replaces_block" in r
    keys = STAGE1_REPLACEMENT_KEYS if replacement else STAGE1_RUN_KEYS
    where = r["run_id"] if isinstance(r.get("run_id"), str) else "a run"
    if sorted(r) != sorted(keys):
        return [f"{where}: keys are not {list(keys)} (Stage 1 has no per-run rerun, replaces_slot)"]
    problems = []
    if not _int(r["order"]) or not _int(r["repetition"]) or r["repetition"] < 1:
        problems.append(f"{where}: order and repetition must be integers")
    if not isinstance(r["run_id"], str) or not _RUN_ID.fullmatch(r["run_id"]) \
            or not isinstance(r["blind_id"], str) or not _BLIND_ID.fullmatch(r["blind_id"]):
        problems.append(f"{where}: run_id must be r-<10 hex> and blind_id b-<8 hex>")
    if not isinstance(r["block"], str) or not r["block"] or not isinstance(r["task"], str) \
            or not isinstance(r["model"], str):
        problems.append(f"{where}: block, task and model must be strings")
    if r["group"] not in GROUPS or r["kind"] not in RUN_KINDS or r["tier"] not in TIERS:
        problems.append(f"{where}: group, kind or tier outside the design")
    elif r["env"] != envs[r["group"]]:
        problems.append(f"{where}: env does not match group")
    if replacement and (not isinstance(r["replaces_block"], str) or not isinstance(r["replacement_reason"], str)
                        or not r["replacement_reason"].strip()):
        problems.append(f"{where}: replaces_block and replacement_reason must be non-empty strings")
    return problems


def stage1_slot(r):
    """A Stage 1 slot, as stage1_record._slot_key: (task, group, repetition, kind)."""
    return (r["task"], r["group"], r["repetition"], r["kind"])


def validate_stage1(schedule):
    """Problems with a Stage 1 schedule (an empty list when it is valid). Never raises on malformed input."""
    if not isinstance(schedule, dict) or sorted(schedule) != sorted(STAGE1_KEYS):
        return [f"Stage 1 schedule keys are not {list(STAGE1_KEYS)}"]
    if not _int(schedule["schema_version"]) or schedule["schema_version"] != STAGE1_SCHEMA_VERSION:
        return [f"Stage 1 schedule schema_version is not {STAGE1_SCHEMA_VERSION}"]
    if not isinstance(schedule["seed"], str) or not _SEED.fullmatch(schedule["seed"]):
        return ["the recorded seed is not lowercase hex"]
    if not isinstance(schedule["created_utc"], str):
        return ["created_utc is not a string"]
    design = schedule["design"]
    problems = _stage1_design_problems(design)
    if problems:
        return problems
    envs = schedule["env_for_group"]
    if not isinstance(envs, dict) or sorted(envs) != sorted(GROUPS) \
            or sorted(map(str, envs.values())) != ["env-a", "env-b"]:
        return ["group/environment mapping is not a bijection"]
    runs = schedule["runs"]
    if not isinstance(runs, list) or not runs or not all(isinstance(r, dict) for r in runs):
        return ["the schedule has no runs, or a run is not an object"]
    for r in runs:
        problems += _stage1_run_problems(r, envs)
    if problems:
        return problems

    model, tiers, reps = design["models"][0], design["tiers"], design["repetitions"]
    ids = [r["run_id"] for r in runs] + [r["blind_id"] for r in runs]
    if len(ids) != len(set(ids)):
        problems.append("duplicate identifiers")
    if sorted(r["order"] for r in runs) != list(range(1, len(runs) + 1)):
        return problems + ["orders are not 1..N"]
    blocks = {}
    for r in sorted(runs, key=lambda r: r["order"]):
        blocks.setdefault(r["block"], []).append(r)
        if r["model"] != model:
            problems.append(f"{r['run_id']}: model is not the design's")
        if tiers.get(r["task"]) != r["tier"]:
            problems.append(f"{r['run_id']}: task {r['task']} is not a calibration task of tier {r['tier']}")
    for block, members in blocks.items():
        orders = [m["order"] for m in members]
        if orders != list(range(orders[0], orders[0] + len(orders))):
            problems.append(f"block {block}: its runs are not consecutive")
        if len({(m["task"], m["tier"], m["kind"], m["repetition"], m.get("replaces_block")) for m in members}) != 1:
            problems.append(f"block {block}: its runs differ in task, tier, kind, repetition or replaced block")
            continue
        kind, groups = members[0]["kind"], sorted(m["group"] for m in members)
        expected = sorted(GROUPS) if kind == "paired" else ["control"]
        if groups != expected:
            problems.append(f"block {block}: a {kind} block holds {groups}, not {expected}")
    if problems:
        return problems

    originals = [r for r in runs if "replaces_block" not in r]
    original_blocks = {b: ms for b, ms in blocks.items() if "replaces_block" not in ms[0]}
    if any(not _BLOCK.fullmatch(b) for b in original_blocks):
        problems.append("original block ids must be B<2 digits>")
    want = sorted([(t, g, rep, "paired") for t in tiers for g in GROUPS for rep in range(1, reps + 1)]
                  + [(t, "control", rep, "calibration") for t in tiers
                     for rep in range(reps + 1, reps + 1 + _stage1_extra(tiers[t]))])
    if sorted(map(stage1_slot, originals)) != want:
        problems.append("the original slots are not every calibration task x 2 paired repetitions plus 2 "
                        "control-only calibration runs per hard task (a slot is missing, extra or in two blocks)")
    hard_control = sum(r["tier"] == "hard" and r["group"] == "control" for r in originals)
    if hard_control != STAGE1_HARD_CONTROL_RUNS:
        problems.append(f"the stop rule needs {STAGE1_HARD_CONTROL_RUNS} hard control runs, found {hard_control}")
    replacement_blocks = {r["block"] for r in runs if "replaces_block" in r}
    if len(replacement_blocks) > MAX_REPLACEMENTS:
        problems.append(f"{len(replacement_blocks)} replacement blocks: at most {MAX_REPLACEMENTS} per stage (A6)")
    if max(r["order"] for r in originals) != len(originals):
        problems.append("a replacement block is ordered before an original block")
    # Counterbalancing (as `create --counterbalance`), over the paired blocks only: with 2 repetitions, each task has
    # one treatment-first and one control-first block, which also balances the whole schedule.
    first = [ms[0] for ms in original_blocks.values() if ms[0]["kind"] == "paired"]
    for task in tiers:
        n = sum(r["group"] == "treatment" for r in first if r["task"] == task)
        if 2 * n != reps:
            problems.append(f"counterbalanced schedule: {model}/{task} first arms are not balanced")
    # The original blocks are exactly what the recorded seed gives for this design.
    if not problems:
        _, env_for, rebuilt = _stage1_original_runs(schedule["seed"], model, tiers)
        if env_for != envs or rebuilt != sorted(originals, key=lambda r: r["order"]):
            problems.append("the original blocks are not what the recorded seed gives for this design")

    # Replacement blocks (STAGE1-RECORD.md section 3, rule 2): one per block, never chained, exactly the same slots.
    for block, members in blocks.items():
        target = members[0].get("replaces_block")
        if target is None:
            continue
        if target not in blocks:
            problems.append(f"block {block} replaces unknown block {target}")
        elif target not in original_blocks:
            problems.append(f"block {block} replaces a replacement; one replacement per block")
        elif block != target + REPLACEMENT_SUFFIX:
            problems.append(f"replacement block {block} must be named {target + REPLACEMENT_SUFFIX}")
        else:
            def shape(ms):  # in order, so the original's arm order too (the independent review of 7dfde08, 3)
                return [(m["task"], m["group"], m["repetition"], m["kind"], m["tier"], m["model"], m["env"])
                        for m in sorted(ms, key=lambda m: m["order"])]
            if shape(members) != shape(blocks[target]):
                problems.append(f"block {block} does not have the same slots as {target}")
    return problems


def replaced_blocks(schedule):
    """The blocks of a Stage 1 schedule that have their replacement (empty for any other schedule)."""
    if not isinstance(schedule, dict) or schedule.get("kind") != STAGE1_KIND:
        return set()
    return {r["replaces_block"] for r in schedule["runs"] if "replaces_block" in r}


def replace_block_verified(schedule, block, reason, log, evidence):
    """What `replace-block` runs (A6): the block log (parsed) must show `block` closed by an external outage, and the
    outage evidence must verify it (eligibility_problem); then add_block_replacement. Eligibility is derived here,
    never supplied: a reason, an operator's note or a cleared STOP grants nothing. A6.8: it follows the log's
    `replaced` verdict, before the next dispatch; every reader then requires the schedule and the log to agree."""
    if not isinstance(log, dict) or log.get("seed") != schedule.get("seed"):
        raise ValueError("the block log is not this schedule's")
    state, _ = log["state"].get(block, (None, None))
    if state not in ("cancelled", "not_started"):
        raise ValueError(f"block {block} is {state or 'not closed'} in the block log: not replaceable")
    try:
        problem = eligibility_problem(log, {block: evidence}, block, schedule)
    except outage_evidence.EvidenceRefused as exc:  # A6.10 (1.1), A6.11 (F4): refused, never a verdict
        what = "unreadable" if isinstance(exc, outage_evidence.EvidenceUnreadable) else "refused"
        raise ValueError(f"block {block}'s outage evidence is {what}: {exc}") from None
    if problem:
        raise ValueError(f"block {block} is not replacement-eligible: {problem}")
    return add_block_replacement(schedule, block, reason)


def add_block_replacement(schedule, block, reason):
    """Append the one replacement of a Stage 1 block (same slots, new ids); returns its runs."""
    if not isinstance(schedule, dict) or schedule.get("kind") != STAGE1_KIND:
        raise ValueError("block replacement is for Stage 1 schedules only (Phase 3.2 uses `rerun`)")
    problems = validate_stage1(schedule)
    if problems:
        raise ValueError("the schedule is not a valid Stage 1 schedule: " + problems[0])
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("a replacement needs a reason")
    runs = schedule["runs"]
    members = sorted((r for r in runs if r["block"] == block), key=lambda r: r["order"])
    if not members:
        raise ValueError(f"unknown block {block}")
    if "replaces_block" in members[0]:
        raise ValueError(f"block {block} is a replacement; a replacement is never itself replaced")
    new_block = block + REPLACEMENT_SUFFIX
    if any(r["block"] == new_block for r in runs):
        raise ValueError(f"block {block} already has its one replacement ({new_block})")
    if len({r["block"] for r in runs if "replaces_block" in r}) >= MAX_REPLACEMENTS:
        raise ValueError(f"the schedule already has {MAX_REPLACEMENTS} replacement blocks (A6: 2 per stage)")
    used = {r["run_id"] for r in runs} | {r["blind_id"] for r in runs}
    added = []
    for original in members:
        while True:
            new_run, new_blind = f"r-{secrets.token_hex(5)}", f"b-{secrets.token_hex(4)}"
            if new_run not in used and new_blind not in used:
                used |= {new_run, new_blind}
                break
        entry = {k: original[k] for k in STAGE1_RUN_KEYS}
        entry.update({"order": len(runs) + len(added) + 1, "block": new_block, "run_id": new_run,
                      "blind_id": new_blind, "replaces_block": block, "replacement_reason": reason})
        added.append(entry)
    runs.extend(added)
    return added


# ------------------------------------------------------------------ Phase 3.3 Stage 1 dispatch (harness item H4, part A)
#
# One dispatch per block attempt (owner decision 5, G3-GAP-CHECK.md section 6): the dispatch's sealed schedule is a
# BLOCK SCHEDULE, which holds only that block's runs (so results_record.py's rule "a store's record lists exactly its
# sealed schedule's runs" holds per dispatch) and embeds the whole Stage 1 schedule it was cut from, so validate() can
# check it on its own: the embedded schedule must pass validate_stage1, its SHA-256 (of the bytes this tool writes)
# must be recorded, and the block schedule must equal make_block_schedule(embedded, block) exactly.
#
# The BLOCK LOG (block-log.jsonl) is the operator's append-only record of every block attempt (STAGE1-RECORD.md
# section 11, A5): one canonical JSON object per line, each naming the SHA-256 of every byte before it, so an edit or
# a dropped line is visible and an older copy must be a byte prefix of a newer one. Without a block log every path
# below behaves exactly as before.

STAGE1_BLOCK_KIND = "aqd-phase-3.3-stage1-block-schedule"
STAGE1_BLOCK_KEYS = ("schema_version", "kind", "block", "design", "env_for_group", "stage1_schedule_sha256",
                     "stage1_schedule", "runs")
_ANY_BLOCK = re.compile(r"B[0-9]{2}(-R)?")
BLOCK_LOG_NAME = "block-log.jsonl"  # next to the sealed schedule: $AQD_SEALED/block-log.jsonl
BLOCK_LOG_KEYS = ("seq", "prev_sha256", "utc", "event", "block", "cause", "note")
BLOCK_EVENTS = ("started", "completed", "cancelled", "stopped", "not_started", "replaced", "not_replaced")
# A6.8 (owner decision "Automatic (Recommended)"): every block closed by an external outage gets a replacement verdict
# before the next dispatch: `replaced`, or `not_replaced` with one of these reason codes. Nobody chooses it: the code
# recomputes it from the outage evidence and the log (check_replacement_verdicts) and refuses a log that disagrees.
VERDICT_REASONS = ("not_eligible", "cap_reached")
STAGE_EVENTS = ("opened", "stop", "stop_cleared")
# The block causes (STAGE1-RECORD.md section 12, amendment A6; owner decisions of 2026-12-01). Each cancels the whole
# block attempt (D4: block atomicity is unchanged); = stage1_record.BLOCK_INFRA_CAUSES (a test pins the equality).
OUTAGE_CAUSE = "external_outage"  # replaceable only when outage_evidence.verify says so
RESOURCE_CAUSES = ("usage_limit", "rate_limit")  # a resource constraint: never replaceable; pauses the stage
INTERRUPTION_CAUSES = ("operator_cancel", "timeout", "runner_loss", "unknown_error", "missing_record")  # never
BLOCK_CANCEL_CAUSES = (OUTAGE_CAUSE,) + RESOURCE_CAUSES + ("sandbox_failure",) + INTERRUPTION_CAUSES
# Why the stage stopped. A STOP holds every later block until a stop_cleared entry with a note (the review; for a
# resource constraint, the cool-down). Since A6 every cancellation comes with a STOP, logged before it.
# A6.7 (the independent review of 977bf6e, finding 3): a block open under a STOP closes as `cancelled` with the
# STOP's own cause (a block cause), or as `stopped` only under a launcher or operator STOP (never under a block cause,
# which would move the block out of the infrastructure rate).
LAUNCHER_STOP_CAUSES = ("isolation_failure", "auth_blocked", "launcher_refused", "launcher_error", "operator")
STOP_CAUSES = BLOCK_CANCEL_CAUSES + LAUNCHER_STOP_CAUSES
CLOSED_STATES = ("cancelled", "stopped", "not_started")
MAX_REPLACEMENTS = 2  # owner decision 2026-12-01 ("2 per stage"): at most 2 replacement blocks, one per original
_COOL_DOWN = re.compile(r"cool-down until ([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z)")
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")  # ASCII digits only (\d is Unicode)
_LOG_SEED = re.compile(r"seed=([0-9a-f]+)")


class BlockLogError(ValueError):
    """The block log is malformed or breaks a block rule; nothing that depends on it may proceed."""


def schedule_bytes(schedule):
    """The bytes this tool writes for a schedule (json.dump, indent 2, and a newline)."""
    return (json.dumps(schedule, indent=2) + "\n").encode("utf-8")


def stage1_canonical_bytes(schedule):
    """The bytes schedule.py writes for this (valid) Stage 1 schedule: its keys in the order stage1 and replace-block
    write them and its runs in `order`. A copy with the same content in another key or list order has other bytes,
    and so another SHA-256 than the committed schedule the approval pins (the independent review of 835fc62, 8)."""
    canon = {k: schedule[k] for k in STAGE1_KEYS}
    design = schedule["design"]
    canon["design"] = {k: design[k] for k in STAGE1_DESIGN_KEYS}
    canon["design"]["tiers"] = {t: design["tiers"][t] for t in design["tasks"]}
    canon["design"]["draw"] = {k: design["draw"][k] for k in ("label", "sha256")}
    canon["env_for_group"] = {g: schedule["env_for_group"][g] for g in GROUPS}
    canon["runs"] = [{k: r[k] for k in (STAGE1_REPLACEMENT_KEYS if "replaces_block" in r else STAGE1_RUN_KEYS)}
                     for r in sorted(schedule["runs"], key=lambda r: r["order"])]
    return schedule_bytes(canon)


def make_block_schedule(schedule, block):
    """The sealed schedule of one dispatch: block `block` of the valid Stage 1 schedule `schedule`."""
    problems = validate_stage1(schedule)
    if problems:
        raise ValueError("the schedule is not a valid Stage 1 schedule: " + problems[0])
    runs = [dict(r) for r in sorted(schedule["runs"], key=lambda r: r["order"]) if r["block"] == block]
    if not runs:
        raise ValueError(f"unknown block {block}")
    full = json.loads(json.dumps(schedule))
    return {"schema_version": STAGE1_SCHEMA_VERSION, "kind": STAGE1_BLOCK_KIND, "block": block,
            "design": full["design"], "env_for_group": full["env_for_group"],
            "stage1_schedule_sha256": hashlib.sha256(schedule_bytes(schedule)).hexdigest(),
            "stage1_schedule": full, "runs": runs}


def validate_block_schedule(sub):
    """Problems with a block schedule (empty when valid): it must be exactly make_block_schedule of the Stage 1
    schedule it embeds, and that schedule must be valid. Never raises on malformed input."""
    if not isinstance(sub, dict) or sorted(sub) != sorted(STAGE1_BLOCK_KEYS):
        return [f"block schedule keys are not {list(STAGE1_BLOCK_KEYS)}"]
    if not _int(sub["schema_version"]) or sub["schema_version"] != STAGE1_SCHEMA_VERSION:
        return [f"block schedule schema_version is not {STAGE1_SCHEMA_VERSION}"]
    # make_block_schedule refuses an embedded schedule that validate_stage1 refuses, and a block it does not hold.
    full = sub["stage1_schedule"]
    try:
        expected = make_block_schedule(full, sub["block"])
    except (TypeError, ValueError) as exc:
        return [f"the block schedule cannot be rebuilt: {exc}"]
    if schedule_bytes(full) != stage1_canonical_bytes(full):
        return ["the embedded Stage 1 schedule is not in the form schedule.py writes (key or run order), so its "
                "SHA-256 is not the committed schedule's"]
    if json.dumps(sub, sort_keys=True) != json.dumps(expected, sort_keys=True):
        return ["the block schedule is not exactly its block's runs of the embedded Stage 1 schedule (runs, design, "
                "environments or the recorded SHA-256 differ)"]
    return []


def block_log_line(entry):
    """The one canonical form of a block log line."""
    return (json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def _log_entry_problem(entry, seq, prev):
    if not isinstance(entry, dict) or sorted(entry) != sorted(BLOCK_LOG_KEYS):
        return f"keys are not {list(BLOCK_LOG_KEYS)}"
    if not _int(entry["seq"]) or entry["seq"] != seq:
        return f"seq is not {seq}"
    if entry["prev_sha256"] != prev:
        return "prev_sha256 is not the SHA-256 of the log before it (an edit, a dropped or a reordered line)"
    utc = entry["utc"]
    if not isinstance(utc, str) or not _UTC.fullmatch(utc):
        return "utc is not YYYY-MM-DDTHH:MM:SSZ"
    try:
        datetime.datetime.strptime(utc, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return "utc is not a real instant"
    event, block, cause, note = entry["event"], entry["block"], entry["cause"], entry["note"]
    if event not in BLOCK_EVENTS + STAGE_EVENTS:
        return f"unknown event {event!r}"
    if note is not None and (not isinstance(note, str) or not note.strip()):
        return "note is not null or a non-blank string"
    if event in STAGE_EVENTS:
        if block is not None:
            return f"a {event} entry names no block"
    elif not isinstance(block, str) or not _ANY_BLOCK.fullmatch(block):
        return f"a {event} entry needs a block B<2 digits> or B<2 digits>-R"
    # not_started takes an infrastructure cause only: a block a STOP kept from starting is NOT logged (it stays in its
    # place in the sealed order and runs after stop_cleared, or is read as not_started/stop if the stage ends under the
    # STOP; final_block_states). An explicit entry could take blocks out of the order (GPT round 1 of 02c8ac8, 1).
    allowed = {"cancelled": BLOCK_CANCEL_CAUSES,
               "not_started": tuple(c for c in BLOCK_CANCEL_CAUSES if c != "sandbox_failure"),
               "stopped": ("stop",), "stop": STOP_CAUSES, "not_replaced": VERDICT_REASONS}.get(event, (None,))
    if cause not in allowed:
        return f"cause {cause!r} is not allowed for {event}"
    if event in ("replaced", "stop_cleared") and note is None:
        return f"a {event} entry needs a note (the reason or the review)"
    if event == "opened" and not (isinstance(note, str) and _LOG_SEED.fullmatch(note)):
        return "the opened entry's note is not seed=<the Stage 1 seed>"
    return None


def parse_block_log(data):
    """Check a block log (bytes) line by line and replay it. Returns {"entries", "seed", "state" {block: (state,
    cause)}, "replaced" {block: reason}, "stop" (the cause in force, or None), "open" (the block started and not yet
    closed, or None)}. Raises BlockLogError on the first problem.

    Rules: the first entry, and only it, is `opened`. A block is started at most once, only while no STOP is in force
    and no other block is open, and a replacement (Bnn-R) only after `replaced Bnn`. Only a started block is completed,
    cancelled or stopped. A6.7 (the independent review of 977bf6e): `cancelled` only under the STOP with its own cause;
    `stopped` only under a launcher or operator STOP (LAUNCHER_STOP_CAUSES); a block that never started is logged
    not_started (a block cause other than sandbox_failure, never while a STOP holds) and the very next entry is the
    `stop` with that cause. Only an original block closed by an external_outage is replaced, at most twice per stage.
    A STOP is set by `stop` and lifted only by `stop_cleared` with a note; a resource STOP's note gives a cool-down
    that ends after the STOP, and the clearing is logged no earlier than its end. The entries' times never go back.
    A6.8 (owner decision "Automatic"): a block closed by an external_outage gets its replacement verdict before the
    next dispatch, `replaced` or `not_replaced` (not_eligible, or cap_reached once the stage has its 2); which one is
    recomputed from the outage evidence by check_replacement_verdicts wherever the evidence is read."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise BlockLogError("the block log is empty (it opens with an `opened` entry)")
    if not data.endswith(b"\n"):
        raise BlockLogError("the block log does not end with a newline (a truncated or altered last line)")
    out = {"entries": [], "seed": None, "state": {}, "replaced": {}, "stop": None, "stop_utc": None, "open": None,
           "pending": None, "stop_cut": {}, "due": None}
    offset = 0
    for seq, raw in enumerate(data[:-1].split(b"\n"), start=1):
        line = raw + b"\n"
        try:
            entry = json.loads(raw.decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            raise BlockLogError(f"line {seq}: not a JSON object in ASCII") from None
        problem = _log_entry_problem(entry, seq, hashlib.sha256(data[:offset]).hexdigest())
        if problem is None and block_log_line(entry) != line:
            problem = "not in the canonical form (sorted keys, no spaces)"
        if problem is None and out["entries"] and entry["utc"] < out["entries"][-1]["utc"]:
            # A6.7 (finding 5): the log's times never go back, so a STOP cannot be backdated before its cool-down.
            problem = "utc is earlier than the entry before it (the log's times never go back)"
        if problem is None:
            problem = _replay(out, entry, seq)
        if problem is not None:
            raise BlockLogError(f"line {seq}: {problem}")
        out["entries"].append(entry)
        offset += len(line)
    return out


def _real_utc(value):
    try:
        datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _replay(out, entry, seq):
    event, block, cause = entry["event"], entry["block"], entry["cause"]
    if (event == "opened") != (seq == 1):
        return "the log opens with exactly one `opened` entry, and only there"
    if event == "opened":
        out["seed"] = _LOG_SEED.fullmatch(entry["note"]).group(1)
        return None
    if out["pending"] is not None:
        # A6.7 (finding 4): a not_started entry raises the stage STOP with its own cause, on the very next line.
        held, why = out["pending"]
        if event != "stop" or cause != why:
            return f"block {held} was logged not_started ({why}): the next entry is `stop` with that cause"
        out["pending"] = None
    if event == "stop":
        if out["stop"] is not None:
            return "a STOP is already in force"
        out["stop"], out["stop_utc"] = cause, entry["utc"]
        return None
    if event == "stop_cleared":
        if out["stop"] is None:
            return "no STOP is in force"
        if out["open"] is not None:
            return f"block {out['open']} is still open: close it before the STOP is cleared"
        if out["stop"] in RESOURCE_CAUSES:
            # A6: a resource constraint pauses the stage; its clearing note records the cool-down, which ends no
            # earlier than the STOP itself.
            # A6.7 (finding 5): the cool-down ends after the STOP, and the clearing is logged no earlier than its end
            # (with the log's times never going back, no block starts inside it).
            match = _COOL_DOWN.search(entry["note"])
            if not match or not _real_utc(match.group(1)) or match.group(1) <= out["stop_utc"] \
                    or entry["utc"] < match.group(1):
                return ("a resource STOP is cleared only with a note `cool-down until YYYY-MM-DDTHH:MM:SSZ`, later "
                        "than the STOP, and no earlier than that time")
        out["stop"] = None
        return None
    state = out["state"].get(block, (None, None))[0]
    if event == "cancelled" and out["stop"] != cause:
        # A6 (owner decision: "Any interruption STOPs the stage"), and decision 7 before it: every cancellation comes
        # with the stage STOP, logged BEFORE the block entry; a log that lost the STOP line is refused rather than read
        # as "no STOP" (the review of 835fc62, 1). A6.7 (finding 3): with the STOP's own cause, so a limit is never
        # relabelled as an outage, nor an operator STOP's block as a limit cleared without its cool-down.
        return f"block {block}: a cancellation ({cause}) needs the stage STOP with that cause logged before it"
    if event in ("started", "not_started") and out["due"] is not None:
        # A6.8: the verdict on a block closed by an external outage comes before the next dispatch, so the verdicts
        # follow the blocks' closing order and no eligible block waits for a later one.
        return (f"block {out['due']} was closed by an external outage and has no replacement verdict yet (`replaced` "
                "or `not_replaced`): it is logged before the next dispatch")
    if event == "started":
        if state is not None:
            return f"block {block} was already {state}: a block attempt starts once (no replay)"
        if out["stop"] is not None:
            return f"block {block} cannot start: a STOP ({out['stop']}) is in force"
        if out["open"] is not None:
            return f"block {block} cannot start while block {out['open']} is open (no concurrent block)"
        if block.endswith(REPLACEMENT_SUFFIX) and block[:-len(REPLACEMENT_SUFFIX)] not in out["replaced"]:
            return f"replacement block {block} starts only after `replaced {block[:-len(REPLACEMENT_SUFFIX)]}`"
        out["open"] = block
    elif event in ("completed", "cancelled", "stopped"):
        if state != "started":
            return f"block {block} is {state or 'not started'}: only a started block is {event}"
        if event == "stopped" and out["stop"] not in LAUNCHER_STOP_CAUSES:
            return (f"block {block} is logged as cut by STOP, but no launcher or operator STOP is in force (under a "
                    "block cause the block is cancelled with it)")
        if event == "stopped":
            out["stop_cut"][block] = out["stop"]  # A6.8: the STOP that cut it, which classes it in the burden
        if out["stop"] is not None and event == "completed":
            # A STOP cuts the open block: it is never `completed` after the STOP, which would let a block count past
            # it (GPT review round 1 of 02c8ac8, finding 2; since A6 every cancellation needs the STOP).
            return f"block {block}: while a STOP is in force, an open block closes only as stopped or cancelled"
        out["open"] = None
    elif event == "not_started":
        if state is not None:
            return f"block {block} was already {state}"
        if out["stop"] is not None:
            # No not_started of any kind while a STOP holds (GPT review round 2 of a0b9564, finding 1): a STOP-held
            # block stays unlogged (final_block_states reads it as not_started/stop if the stage ends so), and a
            # dispatch refused during the STOP is logged at its own place after stop_cleared, where the gate checks
            # its deployment. Otherwise it would read as an infrastructure cause, replaceable, and never be checked.
            return f"block {block}: no not_started entry while a STOP ({out['stop']}) is in force"
        if block.endswith(REPLACEMENT_SUFFIX) and block[:-len(REPLACEMENT_SUFFIX)] not in out["replaced"]:
            return f"replacement block {block} exists only after `replaced {block[:-len(REPLACEMENT_SUFFIX)]}`"
        out["pending"] = (block, cause)
    elif event in ("replaced", "not_replaced"):
        if block != out["due"]:
            # A6 ("Adopt consensus"): only an external outage is ever replaceable, and only once the outage evidence
            # verifies (final_block_states, replace_block_verified, the resolver, analyze.py, the gate). A usage or
            # rate limit, an interruption, a sandbox failure, a STOP cut or wrong code never is. A6.8: the verdict
            # is the one due, once, before the next dispatch.
            return (f"block {block} is {state or 'not started'}"
                    f"{' (' + str(out['state'][block][1]) + ')' if state else ''}: only a block closed by an "
                    "external_outage is replaced, and only as its verdict, due before the next dispatch")
        if event == "replaced" and block.endswith(REPLACEMENT_SUFFIX):
            return f"block {block} is a replacement; a replacement is never itself replaced"
        full = len(out["replaced"]) >= MAX_REPLACEMENTS
        if event == "replaced" and full:
            return f"the stage already has its {MAX_REPLACEMENTS} replacements (owner decision: 2 per stage)"
        if cause == "cap_reached" and not full:
            return f"block {block}: cap_reached, but the stage has {len(out['replaced'])} of its replacements"
        if event == "replaced":
            out["replaced"][block] = entry["note"]
        out["due"] = None
        return None
    if cause == OUTAGE_CAUSE:  # a cancelled or not_started entry
        out["due"] = block  # A6.8: its replacement verdict is due before the next dispatch
    out["state"][block] = (event, cause)
    return None


def load_block_log(path):
    """The parsed block log at path, or None when there is no file (the Phase 3.2 path)."""
    if not os.path.lexists(path):
        return None
    if os.path.islink(path) or not os.path.isfile(path):
        raise BlockLogError("the block log is not a regular file")
    with open(path, "rb") as handle:
        return parse_block_log(handle.read())


def block_log_for(schedule_path):
    """The block log that sits next to a sealed schedule ($AQD_SEALED/block-log.jsonl), or None."""
    return load_block_log(os.path.join(os.path.dirname(os.path.abspath(schedule_path)), BLOCK_LOG_NAME))


def blocks_held_back(log, blocks):
    """The blocks among `blocks` whose unstarted runs must never start: closed in the log (cancelled, stopped or not
    started), and, while a STOP is in force, every block the log has not started. Empty without a log."""
    if log is None:
        return set()
    held = {b for b in blocks if log["state"].get(b, (None,))[0] in CLOSED_STATES}
    if log["stop"] is not None or log["pending"] is not None or log["due"] is not None:
        held |= {b for b in blocks if b not in log["state"]}
    return held


def stage1_block_sequence(schedule):
    """The sealed order of a Stage 1 schedule's block attempts: the original blocks in schedule order (A3.1), then the
    replacement blocks in the order of the blocks they replace (A3.2). Replacements follow their originals' order, not
    the order `replace-block` happened to be run in, so the operator cannot choose it either."""
    first = {}
    for run in sorted(schedule["runs"], key=lambda r: r["order"]):
        first.setdefault(run["block"], run)
    originals = [b for b, r in first.items() if "replaces_block" not in r]
    replacements = sorted((b for b, r in first.items() if "replaces_block" in r),
                          key=lambda b: originals.index(first[b]["replaces_block"]))
    return originals + replacements


def check_block_log_against(log, schedule, exact=True):
    """Refuse a block log that does not belong to this Stage 1 schedule (or block schedule): another seed, a block the
    schedule does not have, or `replaced` entries that are not exactly the schedule's replacement blocks (with
    exact=False, an OLDER log may lack some: the copy in an approval commit made before a later `replaced`)."""
    full = schedule.get("stage1_schedule") if schedule.get("kind") == STAGE1_BLOCK_KIND else schedule
    if not isinstance(full, dict) or full.get("kind") != STAGE1_KIND:
        raise BlockLogError("a block log belongs to a Stage 1 schedule only")
    if log["seed"] != full.get("seed"):
        raise BlockLogError("the block log was opened for another Stage 1 schedule (seed differs)")
    blocks = {r["block"] for r in full["runs"]}
    stray = sorted(set(log["state"]) - blocks)
    if stray:
        raise BlockLogError(f"the block log names blocks the schedule does not have: {stray[:3]}")
    missing = sorted(b for b in log["replaced"] if b + REPLACEMENT_SUFFIX not in blocks)
    if missing:
        raise BlockLogError(f"the block log replaces {missing[:3]}, but the schedule holds no replacement block")
    unlogged = sorted(r["replaces_block"] for r in full["runs"] if "replaces_block" in r
                      and r["replaces_block"] not in log["replaced"])
    if exact and unlogged:
        raise BlockLogError(f"the schedule replaces {sorted(set(unlogged))[:3]}, but the block log has no `replaced` "
                            "entry for it (a replacement of a block that resolved normally is a rerun for wrong code)")
    # The sealed order, in the log itself (GPT review round 1 of 02c8ac8, finding 1): a block is started, or logged
    # not_started, only when it is the first block of stage1_block_sequence that is not yet closed. So no block can be
    # closed early, honestly or not, to bring a later one forward.
    sequence, closed = stage1_block_sequence(full), set()
    for entry in log["entries"]:
        event, block = entry["event"], entry["block"]
        if event in ("started", "not_started"):
            due = next((b for b in sequence if b not in closed), None)
            if block != due:
                raise BlockLogError(f"line {entry['seq']}: block {block} is {event} out of the sealed order (the next "
                                    f"block is {due})")
        if event in ("completed", "cancelled", "stopped", "not_started"):
            closed.add(block)


def check_block_schedule_version(sub, final):
    """A per-block store's block schedule against the final Stage 1 schedule: it must validate, its embedded schedule
    must be the final one or an earlier version of it (its runs, in order, a prefix of the final runs: replace-block
    only appends, and validate_stage1 rebuilds the originals from the seed and design), so its block's runs are the
    final schedule's. Raises BlockLogError. Shared by stage1_dispatch.merge and stage1_inputs.py."""
    if not isinstance(sub, dict) or sub.get("kind") != STAGE1_BLOCK_KIND or validate(sub):
        raise BlockLogError("the store's sealed schedule is not a valid block schedule")
    final_runs = sorted(final["runs"], key=lambda r: r["order"])
    version = sorted(sub["stage1_schedule"]["runs"], key=lambda r: r["order"])
    if json.dumps(final_runs[:len(version)], sort_keys=True) != json.dumps(version, sort_keys=True):
        raise BlockLogError(f"block {sub['block']}'s block schedule was not cut from the final Stage 1 schedule or an "
                            "earlier version of it")
    # The block's runs are then the final schedule's: validate() requires them to be exactly the embedded schedule's
    # runs of the block, all of which lie in that prefix (replace-block adds new blocks, never runs to a block).


def check_dispatch_log(sub, dispatch_log, final_log, final):
    """A per-block dispatch store (its block schedule `sub` and its own block log, STORE/sealed/block-log.jsonl,
    bytes) against the final Stage 1 schedule `final` and the final committed log (bytes): the block schedule is a cut
    of the final schedule or an earlier version (check_block_schedule_version); the store's log is present, valid, a
    log of the store's own schedule version (seed, blocks, sealed order and replacements, exactly as the dispatch's
    gate checked them), a byte prefix of the final log, and records the store's block as started (a store exists only
    for a dispatch that started its block). Raises BlockLogError (GPT review round 1 of 02c8ac8, finding 3; round 2
    of a0b9564, finding 2: before, a log of another schedule could pass with a final log of that schedule)."""
    check_block_schedule_version(sub, final)
    # A missing log (None) is refused by parse_block_log.
    log = parse_block_log(dispatch_log)
    check_block_log_against(log, sub)
    if not final_log.startswith(dispatch_log):
        raise BlockLogError(f"the block log of block {sub['block']}'s dispatch is not a prefix of the final log (the "
                            "final log was edited after the dispatch)")
    if not any(e["event"] == "started" and e["block"] == sub["block"] for e in log["entries"]):
        raise BlockLogError(f"the block log of block {sub['block']}'s dispatch does not record that block started")
    return log


def block_attempt(log, block):
    """The attempt of `block` as the block log records it, which its outage evidence is bound to (A6.7, the
    independent review of 977bf6e, finding 2): {"state", "cause", "start_utc", "end_utc"}. A block that started runs
    from its `started` entry to its closing entry; a block logged not_started, from the entry before that one (the
    moment it became due) to the not_started entry. Times are None for a block in any other state. A6.9 (G2):
    verdict_utc is the time of the block's replacement verdict entry, or None (the incident is fetched no later)."""
    state, cause = log["state"].get(block, (None, None))
    out = {"state": state, "cause": cause, "start_utc": None, "end_utc": None, "verdict_utc": None}
    entries = log["entries"]
    for i, entry in enumerate(entries):
        if entry["block"] != block:
            continue
        if entry["event"] in ("replaced", "not_replaced"):
            out["verdict_utc"] = entry["utc"]
        elif entry["event"] == "started":
            out["start_utc"] = entry["utc"]
        elif entry["event"] in ("cancelled", "not_started"):  # a block closes once
            out["end_utc"] = entry["utc"]
            if entry["event"] == "not_started":
                out["start_utc"] = entries[i - 1]["utc"]
    return out


def evidence_run_problem(record, block, schedule):
    """The cited run of an outage evidence record must be a run of the replaced block (or null, for a GitHub outage
    before any run, which outage_evidence.verify checks). None when it is; a reason otherwise."""
    run_id = record.get("run_id") if isinstance(record, dict) else None
    full = schedule.get("stage1_schedule") if schedule.get("kind") == STAGE1_BLOCK_KIND else schedule
    if run_id is not None and run_id not in [r["run_id"] for r in full["runs"] if r["block"] == block]:
        return f"the evidence cites a run that is not block {block}'s"
    return None


def verdict_blocks(log):
    """The blocks the log gives a replacement verdict (`replaced` or `not_replaced`), in the log's order: once the
    stage is finished, every block closed by an external outage (A6.8)."""
    return [e["block"] for e in log["entries"] if e["event"] in ("replaced", "not_replaced")]


def cited_run_of(record, block, schedule):
    """The run an outage evidence record cites, when it is one of `block`'s runs (so its capture is the one the
    record's claim is compared with: outage_evidence.claim_problem); None otherwise (no run, or not the block's, which
    eligibility_problem refuses: A6.11)."""
    run_id = record.get("run_id") if isinstance(record, dict) else None
    if not isinstance(run_id, str) or evidence_run_problem(record, block, schedule):
        return None
    return run_id


def eligibility_problem(log, evidence, block, schedule=None):
    """None when `block` is replacement-eligible: closed by an external outage in the log, its outage evidence record
    (evidence: {block: record}) verifying against its attempt there, and its cited run one of the block's (when the
    schedule is given). Otherwise the reason. No record (no matching incident) is never eligible. A6.10 (GPT round 4,
    1.1): an unreadable record (outage_evidence.EvidenceUnreadable, a subclass of EvidenceError) is never a reason: it
    propagates, and every caller refuses it (check_replacement_verdicts, replace_block_verified), so corrupting the
    evidence can never make a verdict not_eligible. A6.11 (breaker 5, F4): neither is a record that is malformed or
    contradicts itself or a bound source (outage_evidence.EvidenceRefused), a record citing a run that is not the
    block's among them."""
    try:
        outage_evidence.verify(evidence.get(block), block, block_attempt(log, block))
        reason = None
    except outage_evidence.EvidenceRefused:  # A6.10 (1.1), A6.11 (F4): unreadable, malformed or contradicting
        raise
    except outage_evidence.EvidenceError as exc:
        reason = str(exc)
    # A6.11 (breaker 5, F4): a record citing a run that is not the block's contradicts the schedule, so it is refused
    # whatever else is true of it (its claim is then compared with no capture: cited_run_of), never not eligible.
    wrong_run = evidence_run_problem(evidence.get(block), block, schedule) if schedule is not None else None
    if wrong_run:
        raise outage_evidence.EvidenceRefused(wrong_run)
    return reason


def check_replacement_verdicts(log, evidence, schedule=None):
    """Raise BlockLogError unless every replacement verdict in the log is the one the code computes (A6.8, owner
    decision "Automatic"): in the log's order (the blocks' closing order), a block closed by an external outage is
    `replaced` when it is replacement-eligible (eligibility_problem) and the stage has fewer than MAX_REPLACEMENTS,
    `not_replaced cap_reached` when it is eligible and the cap is reached, and `not_replaced not_eligible` otherwise.
    A6: a replaced block's evidence verifies. A6.9 (B3a, the independent review of 6932857): every block closed by
    an external outage has its evidence record, and a missing one refuses the log ("evidence missing"); only a record
    that fails verification gives not_eligible (A6.11, breaker 5, F4: only a consistent one; a record that is
    malformed or contradicts itself or a source it is bound to is refused, as an unreadable one is). Otherwise leaving an eligible block's record out would turn its
    verdict into not_eligible and move the cap to a later block: the operator would choose. "No matching incident" is
    a record whose incident is null."""
    evidence = evidence if isinstance(evidence, dict) else {}
    replaced = 0
    for entry in log["entries"]:
        if entry["event"] not in ("replaced", "not_replaced"):
            continue
        block = entry["block"]
        if block not in evidence:
            raise BlockLogError(f"block {block} was closed by an external outage, but its outage evidence record is "
                                "missing (evidence missing): its verdict is computed from the record, never from its "
                                "absence")
        try:
            problem = eligibility_problem(log, evidence, block, schedule)
        except outage_evidence.EvidenceRefused as exc:
            # A6.10 (GPT round 4, 1.1): unreadable evidence refuses the log; it never makes a computed not_eligible.
            # A6.11 (breaker 5, F4): so does a record that is malformed or contradicts itself or a bound source.
            what = "unreadable" if isinstance(exc, outage_evidence.EvidenceUnreadable) else "refused"
            raise BlockLogError(f"block {block}'s outage evidence is {what}: {exc} (refused, never a not_eligible "
                                "verdict)") from None
        if problem is None:
            expected = ("replaced", None) if replaced < MAX_REPLACEMENTS else ("not_replaced", "cap_reached")
        else:
            expected = ("not_replaced", "not_eligible")
        actual = (entry["event"], entry["cause"])
        if actual != expected:
            if entry["event"] == "replaced":
                raise BlockLogError(f"block {block} was replaced but is not replacement-eligible: {problem}")
            raise BlockLogError(f"block {block}'s verdict is {' '.join(filter(None, actual))}, but the outage evidence "
                                f"and the log give {' '.join(filter(None, expected))} (the verdict is computed, never "
                                "chosen)")
        replaced += entry["event"] == "replaced"


STAGE1_ENV_PREFIX = outage_evidence.STAGE1_ENV_PREFIX  # aqd-stage1-<block>


def check_deployments(log, schedule, deployments, evidence=None):
    """A6.9 (B5, the independent review of 6932857): the archived GitHub deployment listing of the whole repository
    (every page, as "List deployments" returns it; the shape check_dispatch takes) against the final block log:
    check_deployment_history in its final mode. Raises BlockLogError."""
    check_deployment_history(log, schedule, deployments, evidence)


def check_deployment_history(log, schedule, deployments, evidence=None, current=None):
    """A6.10 (GPT round 4, 1.2): the one validator of the Stage 1 deployment history, for the gate (in progress:
    `current` is the block it is dispatching; stage1_dispatch.check_dispatch) and for every reader of the final log
    (final: `current` is None; check_deployments, from final_block_states). In both modes:
      * the listing is a list of GitHub deployments, and every aqd-stage1-* deployment is to a block of the schedule;
      * every block the log has attempted (started, closed, or logged not_started: a dispatch that died before its
        first run) holds exactly one deployment (single use);
      * a not_started block's outage evidence names that deployment in its dispatch record (its ID and created_at,
        GitHub's own time).
    Only the current and later blocks differ. Final: no aqd-stage1-* deployment to a block outside the log, so a
    dispatched block can never be left out of it (read as kept from starting by a STOP, outside the burden). In
    progress: `current` holds exactly one deployment (this dispatch's own), and a later block's environment may hold a
    deployment the gate refused (when that block is due it can only be logged not_started). Raises BlockLogError."""
    if not isinstance(deployments, list) or not all(isinstance(d, dict) for d in deployments):
        raise BlockLogError("the archived deployment listing is required for a Stage 1 stage (a list of GitHub "
                            "deployments; A6.9): without it a dispatched block could be left out of the log")
    full = schedule.get("stage1_schedule") if schedule.get("kind") == STAGE1_BLOCK_KIND else schedule
    blocks = {r["block"] for r in full["runs"]}
    # A6.11 (breaker 5, note a): GitHub environment names are case-insensitive, so AQD-Stage1-b03 is aqd-stage1-B03's
    # environment: a deployment to it counts for B03 (a second one refuses single use), never as a stranger's.
    by_name = {b.lower(): b for b in blocks}
    by_block = {}
    for dep in deployments:
        env = dep.get("environment")
        if not isinstance(env, str) or not env.lower().startswith(STAGE1_ENV_PREFIX.lower()):
            continue
        block = by_name.get(env[len(STAGE1_ENV_PREFIX):].lower(), env[len(STAGE1_ENV_PREFIX):])
        if block not in blocks or (current is None and block not in log["state"]):
            raise BlockLogError(f"the deployment listing holds a deployment to {env}, but the block log never "
                                "started that block nor logged it not_started (a dispatched block left out of the "
                                "log, or an environment the schedule does not have)")
        by_block.setdefault(block, []).append(dep)
    for block in sorted(set(log["state"]) | ({current} if current is not None else set())):
        if len(by_block.get(block, [])) != 1:
            where = "is being dispatched" if block == current and block not in log["state"] else "is in the block log"
            raise BlockLogError(f"block {block} {where}, but its environment holds {len(by_block.get(block, []))} "
                                "deployments in the listing (exactly one: single use)")
    for block, (state, _) in sorted(log["state"].items()):
        record = (evidence or {}).get(block) if isinstance(evidence, dict) else None
        dispatch = record.get("dispatch") if isinstance(record, dict) else None
        if state != "not_started" or not isinstance(dispatch, dict):
            continue
        dep = by_block[block][0]
        try:
            created = outage_evidence._status_time(dep.get("created_at"), "deployment created_at")
        except outage_evidence.EvidenceError:
            created = None
        if not outage_evidence.same(dispatch.get("deployment_id"), dep.get("id")) or created is None \
                or dispatch.get("created_utc") != created.strftime("%Y-%m-%dT%H:%M:%SZ"):
            raise BlockLogError(f"block {block}'s outage evidence names a dispatch that is not its deployment in the "
                                "listing (its ID and created_at, GitHub's own time)")


def final_block_states(log, schedule, evidence=None, deployments=None):
    """{block: (state, cause)} for every block of a finished Stage 1 stage, read from its final block log: what
    stage1_record.py and analyze.py both read (the review of 835fc62, 3). Refused: a log of another schedule or
    whose replacements are not exactly the schedule's; a block still open; a block with no entry while no STOP holds
    (it must be logged not_started); a replacement whose outage evidence does not verify (A6). With a STOP in force,
    a block with no entry was kept from starting by it. A6.9 (B5): the archived deployment listing is required and
    must agree with the log (check_deployments)."""
    check_block_log_against(log, schedule)
    check_replacement_verdicts(log, evidence, schedule)
    if log["open"] is not None:
        raise BlockLogError(f"block {log['open']} is still open: the stage is not finished")
    if log["pending"] is not None:
        raise BlockLogError(f"block {log['pending'][0]} was logged not_started, but its STOP line is missing: the "
                            "stage is not finished")
    if log["due"] is not None:
        raise BlockLogError(f"block {log['due']} was closed by an external outage, but its replacement verdict is "
                            "missing: the stage is not finished")
    out = {}
    for run in sorted(schedule["runs"], key=lambda r: r["order"]):
        block = run["block"]
        if block in out:
            continue
        state, cause = log["state"].get(block, (None, None))
        if state is None:
            if log["stop"] is None:
                raise BlockLogError(f"block {block} has no entry and no STOP holds: log it (not_started) first")
            state, cause = "not_started", "stop"
        out[block] = (state, cause)
    check_deployments(log, schedule, deployments, evidence)
    return out


def block_events_from_log(log, schedule, evidence=None, deployments=None):
    """The resolver's block events from the final block log: {block: {"state", "cause"?, "stop_cause"?}} for every
    block of the schedule, from final_block_states. A block cut by STOP is the resolver's `cancelled` with cause
    `stop` and the cause of the STOP that cut it (A6.8: it counts in the invalid-attempt burden, classed by it).
    Shared by stage1_dispatch.py block-events and stage1_record.py --block-log (A6.7). Raises BlockLogError."""
    events = {}
    for block, (state, cause) in final_block_states(log, schedule, evidence, deployments).items():
        if state == "stopped":
            events[block] = {"state": "cancelled", "cause": "stop", "stop_cause": log["stop_cut"][block]}
        else:
            events[block] = {"state": state} if cause is None else {"state": state, "cause": cause}
    return events


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--out", required=True)
    create.add_argument("--seed")
    create.add_argument("--models", required=True, help="comma-separated provider/model[#variant]")
    create.add_argument("--tasks", default=",".join(TASKS))
    create.add_argument("--repetitions", type=int, default=REPETITIONS)
    create.add_argument("--counterbalance", action="store_true",
                        help="balance which arm runs first (Phase 3.3 proposal; Phase 3.2 schedules never use it)")
    rerun = sub.add_parser("rerun")
    rerun.add_argument("--schedule", required=True)
    rerun.add_argument("--run-id", required=True)
    rerun.add_argument("--reason", required=True)
    stage1 = sub.add_parser("stage1", help="the Phase 3.3 Stage 1 calibration schedule from the sealed draw (H3)")
    stage1.add_argument("--out", required=True)
    stage1.add_argument("--seed")
    stage1.add_argument("--models", required=True, help="exactly one provider/model[#variant]")
    stage1.add_argument("--draw", required=True, help="the sealed draw (draw/draw-*.json); its SHA-256 is recorded")
    replace = sub.add_parser("replace-block", help="append the one replacement of a Stage 1 block")
    replace.add_argument("--schedule", required=True)
    replace.add_argument("--block", required=True)
    replace.add_argument("--reason", required=True)
    replace.add_argument("--block-log", required=True, help="the Stage 1 block log (A6: eligibility is derived)")
    replace.add_argument("--outage-evidence", required=True, help="the block's outage evidence record (A6)")
    show = sub.add_parser("next")
    show.add_argument("--schedule", required=True)
    show.add_argument("--captures", required=True)
    get = sub.add_parser("get")
    get.add_argument("--schedule", required=True)
    get.add_argument("--run-id", required=True)
    get.add_argument("--key", required=True, choices=("model", "task", "group", "env", "blind_id", "repetition", "block"))
    args = p.parse_args(argv)
    if args.command == "get":
        with open(args.schedule, encoding="utf-8") as handle:
            schedule = json.load(handle)
        run = next((r for r in schedule["runs"] if r["run_id"] == args.run_id), None)
        if run is None:
            print(f"schedule.py: unknown run id {args.run_id}", file=sys.stderr)
            return 1
        print(run[args.key])
        return 0
    if args.command == "rerun":
        with open(args.schedule, encoding="utf-8") as handle:
            schedule = json.load(handle)
        try:
            entry = add_rerun(schedule, args.run_id, args.reason)
        except ValueError as exc:
            print(f"schedule.py: {exc}", file=sys.stderr)
            return 1
        tmp = args.schedule + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(schedule, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, args.schedule)
        print(entry["run_id"])
        return 0
    if args.command == "replace-block":
        with open(args.schedule, encoding="utf-8") as handle:
            schedule = json.load(handle)
        try:
            evidence = outage_evidence.load(args.outage_evidence)  # A6.9 (B6): the one reader, no repeated key
            entries = replace_block_verified(schedule, args.block, args.reason, load_block_log(args.block_log),
                                             evidence)
        except (OSError, ValueError) as exc:
            print(f"schedule.py: {exc}", file=sys.stderr)
            return 1
        tmp = args.schedule + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(schedule, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, args.schedule)
        print(" ".join(e["run_id"] for e in entries))
        return 0
    if args.command == "next":
        with open(args.schedule, encoding="utf-8") as handle:
            schedule = json.load(handle)
        # A replaced Stage 1 block is set aside: a run of it that never started must not start now.
        replaced = replaced_blocks(schedule)
        # H4: so is every block the block log next to the schedule closes (cancelled, stopped, not started), and,
        # while it holds a STOP, every block it has not started. No block log: exactly as before.
        try:
            log = block_log_for(args.schedule)
            if log is not None:
                check_block_log_against(log, schedule)
        except (OSError, BlockLogError) as exc:
            print(f"schedule.py: block log: {exc}", file=sys.stderr)
            return 2
        replaced |= blocks_held_back(log, {r["block"] for r in schedule["runs"]})
        for run in sorted(schedule["runs"], key=lambda r: r["order"]):
            if run["block"] in replaced:
                continue
            if not os.path.exists(os.path.join(args.captures, run["run_id"], "run-status.json")):
                print(run["run_id"])
                return 0
        return 3
    if os.path.exists(args.out):
        print(f"schedule.py: refusing to overwrite {args.out}", file=sys.stderr)
        return 2
    seed = args.seed or secrets.token_hex(16)
    try:
        if args.command == "stage1":
            with open(args.draw, "rb") as handle:
                raw = handle.read()
            draw, draw_sha256 = json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()
            schedule = make_stage1_schedule(seed, [m for m in args.models.split(",") if m], draw, draw_sha256)
        else:
            schedule = make_schedule(seed, [m for m in args.models.split(",") if m],
                                     [t for t in args.tasks.split(",") if t], args.repetitions, args.counterbalance)
    except (OSError, ValueError) as exc:
        print(f"schedule.py: {exc}", file=sys.stderr)
        return 2
    problems = validate(schedule)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    with open(args.out, "x", encoding="utf-8") as handle:
        json.dump(schedule, handle, indent=2)
        handle.write("\n")
    print(f"schedule written: {len(schedule['runs'])} runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
