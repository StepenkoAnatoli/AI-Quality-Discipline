#!/usr/bin/env python3
"""Create and read the sealed run schedule.

    schedule.py create --out SEALED_DIR/schedule.json --models REF[,REF...]
                       [--tasks NEW-01,NEW-02,NEW-03] [--repetitions N] [--seed HEX] [--counterbalance]
    schedule.py next   --schedule FILE --captures DIR     # first run without run-status.json (exit 3: none)
    schedule.py get    --schedule FILE --run-id ID --key model|task|group|env|blind_id|repetition|block
    schedule.py rerun  --schedule FILE --run-id ID --reason TEXT
    schedule.py stage1 --out SEALED_DIR/schedule.json --models REF --draw SEALED_DRAW.json [--seed HEX]
    schedule.py replace-block --schedule FILE --block ID --reason TEXT   # Stage 1 only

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
    unknown block. Whether the original was infrastructure-invalid or stopped is
    the Stage 1 resolver's check (stage1_record.py, from the block log), not
    this tool's. Per-run reruns (`rerun`, replaces_slot) are refused for Stage 1.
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
            entries = add_block_replacement(schedule, args.block, args.reason)
        except ValueError as exc:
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
