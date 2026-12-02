"""Tests for the Stage 1 calibration schedule kind (harness item H3; G3-GAP-CHECK.md §1, STAGE1-RECORD.md §9 A3).

schedule.py stage1 -> schedule.validate (the native preflight) -> synthetic stores -> results_record.build ->
stage1_inputs.build -> stage1_record.resolve, and analyze.py on the same stores. Offline: no model, no network, no
credential, no private task material. The seeds here are throwaway values; the sealed Stage 1 schedule is made at the
freeze with the seed procedure decided there, not here."""
import copy
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

LIVE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.abspath(os.path.join(LIVE, "..", "..", "phase-3.2", "harness"))
DRAW_PATH = os.path.join(LIVE, "..", "draw", "draw-2026-11-30.json")
sys.path.insert(0, LIVE)
sys.path.insert(0, HARNESS)
import analyze  # noqa: E402
import schedule  # noqa: E402
import a6_fixtures  # noqa: E402
import stage1_dispatch  # noqa: E402
import stage1_inputs as si  # noqa: E402
import stage1_record as s1  # noqa: E402
import test_stage1_inputs as base  # noqa: E402  (its fixtures; its test classes are not re-run from here)

MODEL = base.MODEL
SEED = "5eed" * 8  # throwaway
with open(DRAW_PATH, "rb") as _h:
    DRAW_RAW = _h.read()
DRAW = json.loads(DRAW_RAW)
DRAW_SHA = hashlib.sha256(DRAW_RAW).hexdigest()
CALIBRATION = {t: m["tier"] for t, m in DRAW["tasks"].items() if m["set"] == "calibration"}
HARD = sorted(t for t, tier in CALIBRATION.items() if tier == "hard")
NATIVE = {"interface": "claude-code 2.1.330", "execution_environment": "native-claude-code", "model": MODEL,
          "activation_mode": "cc-skill-available", "agent": "claude-code-print", "opencode_install_tree_sha256": None,
          "claude_cli_sha256": "11" * 32, "max_turns": 200, "prompt_sha256": "22" * 32,
          "workspace_sha256": "33" * 32, "global_config_sha256": "44" * 32}


def stage1(seed=SEED):
    return schedule.make_stage1_schedule(seed, [MODEL], DRAW, DRAW_SHA)


def forged_schedules():
    """Self-consistent Stage 1 schedules made from edited draws: another calibration set (repro_validate.py case 1),
    tiers moved within the sealed set, and the sealed set under another draw hash."""
    other = {"E1": "easy", "E2": "easy", "M1": "medium", "M2": "medium", "E3": "hard", "E4": "hard"}
    moved = dict(CALIBRATION, H1="medium", M4="hard")
    ref = {"label": DRAW["label"], "sha256": DRAW_SHA}
    return [schedule._stage1_schedule(SEED, MODEL, other, dict(ref, sha256="ab" * 32)),
            schedule._stage1_schedule(SEED, MODEL, moved, ref),
            schedule._stage1_schedule(SEED, MODEL, CALIBRATION, dict(ref, sha256="ab" * 32))]


def outage_log(path, sched, cut, cause="external_outage", lost=None, replaced=(), tail=(), fail=None):
    """A6: a block log in the sealed order where `cut` was cancelled by `cause` under its STOP, `lost` (if any) was
    kept from starting by an external outage (its not_started entry followed by its STOP, A6.7), the blocks in
    `fail` ({block: cause}) were cancelled by that cause under their STOP, and every other block completed; `tail`
    steps follow. A6.8: a block closed by an external outage gets its replacement verdict right after its STOP:
    `replaced` for the blocks in `replaced`, otherwise `not_replaced` (cap_reached once the stage has 2, else
    not_eligible). Each entry is a minute after the one before, and a resource STOP clears with a cool-down that ends
    30 minutes later (A6.7: the log's times never go back). Returns the bytes."""
    clock = [datetime.datetime(2026, 12, 1, 10, 0, 0)]

    def tick(minutes=1):
        clock[0] += datetime.timedelta(minutes=minutes)
        return clock[0].strftime("%Y-%m-%dT%H:%M:%SZ")
    stage1_dispatch.append_log(path, "opened", note=f"seed={sched['seed']}", utc=tick(0))
    blocks = blocks_of(sched)
    originals = [b for b, ms in blocks.items() if "replaces_block" not in ms[0]]
    repls = sorted((b for b, ms in blocks.items() if "replaces_block" in ms[0]),
                   key=lambda b: originals.index(blocks[b][0]["replaces_block"]))
    fail = dict(fail or {})
    if cut is not None:
        fail[cut] = cause
    stop, done = [None], []

    def verdict(b):
        if b in replaced:
            done.append(b)
            return [("replaced", b, None, "verified external outage")]
        return [("not_replaced", b, "cap_reached" if len(done) >= 2 else "not_eligible", None)]
    for b in originals + repls:
        if b in fail:
            steps = [("started", b, None, None), ("stop", None, fail[b], None), ("cancelled", b, fail[b], None)]
            steps += (verdict(b) if fail[b] == "external_outage" else []) + [("stop_cleared", None, None, None)]
        elif b == lost:
            steps = [("not_started", b, "external_outage", None), ("stop", None, "external_outage", None)]
            steps += verdict(b) + [("stop_cleared", None, None, None)]
        else:
            steps = [("started", b, None, None), ("completed", b, None, None)]
        for event, block, c, n in steps + (list(tail) if b == (originals + repls)[-1] else []):
            utc = tick()
            if event == "stop":
                stop[0] = c
            if event == "stop_cleared" and n is None:
                if stop[0] in schedule.RESOURCE_CAUSES:
                    utc = tick(30)
                    n = f"cool-down until {utc}; reviewed"
                else:
                    n = "reviewed"
            stage1_dispatch.append_log(path, event, block, c, n, utc=utc)
    with open(path, "rb") as h:
        return h.read()


# A6.9 (B3b): analyze.py's refusal of a log that completes a block its runner would have closed at a run.
CLOSING_REFUSED = "the log completes it, but the runner closes it|a run has a capture after the run"


def blocks_of(sched):
    out = {}
    for r in sorted(sched["runs"], key=lambda r: r["order"]):
        out.setdefault(r["block"], []).append(r)
    return out


class Stage1Store(base.Store):
    """base.Store with a given sealed schedule (the Stage 1 kind) instead of make_schedule's."""

    def __init__(self, root, name, sched, scores, skip=()):
        self.root, self.scores, self.schedule = os.path.join(root, name), scores, sched
        self.schedule_path = os.path.join(self.root, "sealed", "schedule.json")
        base.write(self.schedule_path, json.dumps(sched, indent=2) + "\n")
        self.bundle = os.path.join(root, f"aqd-{name}.tar.gz.gpg")
        data = b"\x01" + hashlib.sha256(name.encode()).digest() * 2
        with open(self.bundle, "wb") as h:  # the same OpenPGP-shaped fake bundle as base.Store
            h.write(b"\x8c\x0d\x04\x09\x03\x0a" + hashlib.sha256(name.encode()).digest()[:8] + b"\xff"
                    + b"\xd2" + bytes([len(data)]) + data)
        for run in sched["runs"]:
            if run["run_id"] not in skip:
                self.native(run)

    def native(self, run, **kw):
        """A run with the complete native run record analyze.py needs."""
        treatment = run["group"] == "treatment"
        record = dict(NATIVE, task=run["task"], group=run["group"],
                      skill={"installed": treatment, "sha256": "55" * 32 if treatment else None})
        record.update(kw.pop("record", {}))
        self.make(run, record=record, **kw)


class Stage1ScheduleShapeTests(unittest.TestCase):
    def test_the_stage1_schedule_from_the_sealed_draw_is_the_28_run_design(self):
        # DESIGN.md §6: 2 calibration tasks per tier x 2 runs per arm (24 paired runs), plus 2 control-only runs on
        # each hard calibration task (4 runs): 28 runs, 8 of them hard control runs for the stop rule.
        s = stage1()
        self.assertEqual(schedule.validate(s), [])
        self.assertEqual((s["kind"], s["schema_version"], s["seed"]), (schedule.STAGE1_KIND, 1, SEED))
        self.assertEqual(s["design"]["tiers"], CALIBRATION)
        self.assertEqual(s["design"]["draw"], {"label": DRAW["label"], "sha256": DRAW_SHA})
        self.assertEqual(s["design"]["calibration_control_runs"], {t: 2 for t in HARD})
        runs = s["runs"]
        self.assertEqual(len(runs), 28)
        for r in runs:
            self.assertEqual(sorted(r), sorted(schedule.STAGE1_RUN_KEYS))
            self.assertEqual(r["tier"], CALIBRATION[r["task"]])
            self.assertIsInstance(r["block"], str)
            self.assertEqual(r["env"], s["env_for_group"][r["group"]])
        blocks = blocks_of(s)
        paired = {b: ms for b, ms in blocks.items() if ms[0]["kind"] == "paired"}
        calib = {b: ms for b, ms in blocks.items() if ms[0]["kind"] == "calibration"}
        self.assertEqual((len(blocks), len(paired), len(calib)), (16, 12, 4))
        for ms in paired.values():
            self.assertEqual(sorted(m["group"] for m in ms), ["control", "treatment"])
            self.assertEqual(len({(m["task"], m["repetition"]) for m in ms}), 1)
        self.assertEqual(sorted((ms[0]["task"], ms[0]["repetition"], ms[0]["group"], len(ms)) for ms in calib.values()),
                         sorted((t, rep, "control", 1) for t in HARD for rep in (3, 4)))
        self.assertEqual(sorted((r["task"], r["repetition"]) for ms in paired.values() for r in ms[:1]),
                         sorted((t, rep) for t in CALIBRATION for rep in (1, 2)))
        hard_control = [r for r in runs if r["tier"] == "hard" and r["group"] == "control"]
        self.assertEqual(len(hard_control), s1.STOP_RULE["hard_control_runs"])
        self.assertEqual(schedule.STAGE1_HARD_CONTROL_RUNS, s1.STOP_RULE["hard_control_runs"])
        self.assertEqual((schedule.RUN_KINDS, schedule.TIERS), (s1.KINDS, s1.TIERS))
        # Counterbalanced as `create --counterbalance`: per task one treatment-first and one control-first block.
        firsts = [ms[0] for ms in paired.values()]
        for task in CALIBRATION:
            self.assertEqual(sorted(f["group"] for f in firsts if f["task"] == task), ["control", "treatment"])
        # Deterministic in the seed (the seed is recorded; how the freeze derives it is decided there).
        again = stage1()
        self.assertEqual(again["runs"], s["runs"])
        self.assertNotEqual(stage1("0f" * 16)["runs"], s["runs"])

    def test_many_seeds_give_valid_balanced_schedules(self):
        for seed in range(40):
            s = stage1(f"{seed:032x}")
            self.assertEqual(schedule.validate(s), [], seed)
            ids = [r["run_id"] for r in s["runs"]] + [r["blind_id"] for r in s["runs"]]
            self.assertEqual(len(ids), len(set(ids)))

    def test_the_design_and_the_draw_are_checked_when_the_schedule_is_made(self):
        with self.assertRaisesRegex(ValueError, "exactly one model"):
            schedule.make_stage1_schedule(SEED, [MODEL, "xai/grok-4"], DRAW, DRAW_SHA)
        with self.assertRaisesRegex(ValueError, "lowercase hex"):
            schedule.make_stage1_schedule("5EED", [MODEL], DRAW, DRAW_SHA)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            schedule.make_stage1_schedule(SEED, [MODEL], DRAW, "x")
        # Only the committed sealed draw (the independent review of 7dfde08, finding 2).
        three_hard = copy.deepcopy(DRAW)
        three_hard["tasks"]["H2"]["set"] = "calibration"
        with self.assertRaisesRegex(ValueError, "hard tier has 3"):
            schedule.make_stage1_schedule(SEED, [MODEL], three_hard, DRAW_SHA)
        with self.assertRaisesRegex(ValueError, "not a sealed draw"):
            schedule.make_stage1_schedule(SEED, [MODEL], dict(DRAW, kind="x"), DRAW_SHA)
        moved = copy.deepcopy(DRAW)  # a consistent draw, but not the sealed one
        moved["tasks"]["H1"]["tier"] = "medium"
        moved["tasks"]["M4"]["tier"] = "hard"
        for draw, sha in ((moved, DRAW_SHA), (moved, hashlib.sha256(json.dumps(moved).encode()).hexdigest()),
                          (DRAW, "00" * 32), (dict(DRAW, label="aqd-phase-3.3-sealed-draw-v2"), DRAW_SHA)):
            with self.assertRaisesRegex(ValueError, "not the committed sealed draw"):
                schedule.make_stage1_schedule(SEED, [MODEL], draw, sha)

    def test_the_pinned_sealed_draw_is_the_committed_file(self):
        self.assertEqual(schedule.SEALED_DRAW, {"label": DRAW["label"], "sha256": DRAW_SHA})
        self.assertEqual(schedule.SEALED_CALIBRATION_TIERS, CALIBRATION)
        self.assertEqual(DRAW_SHA, "78071b4a817cd8518780bfeff9f4cbfee41703d10c3a506c22cd1dea2da6f43b")

    def test_phase_32_schedules_are_unchanged(self):
        # The committed probe, SMOKE and pilot schedules regenerate byte for byte from their recorded design.
        for name in ("probe", "smoke", "pilot"):
            with open(os.path.join(LIVE, f"{name}-schedule.json"), "rb") as h:
                raw = h.read()
            d = json.loads(raw)
            s = schedule.make_schedule(d["seed"], d["design"]["models"], d["design"]["tasks"],
                                       d["design"]["repetitions"], d["design"].get("counterbalanced", False))
            s["created_utc"] = d["created_utc"]
            self.assertEqual((json.dumps(s, indent=2) + "\n").encode(), raw, name)
            self.assertEqual(schedule.validate(d), [], name)
        # Counterbalanced output, pinned at 31f7f12 (before H3); the default design is pinned in test_difficulty.py.
        for args, expected in (
                (("12" * 16, ["anthropic/claude-test#high"], ["NEW-01", "NEW-02", "NEW-03", "NEW-04"], 3, True),
                 "7424fbb26e93848329490f724a86cbcff6e48a25221ce8b8e5c84d2e230a578d"),
                (("ab" * 16, ["anthropic/claude-test#high", "xai/grok-4"], ["E5", "E9", "M4", "M10", "H1", "H6"], 2,
                  True), "c00384504dd71a306a474d15a2277b63f359f0b0ea509cac412a0e5a9ecbaaa6")):
            s = schedule.make_schedule(*args)
            s.pop("created_utc")
            self.assertEqual(hashlib.sha256(json.dumps(s, sort_keys=True).encode()).hexdigest(), expected)


class Stage1ValidationTests(unittest.TestCase):
    """Each malformed Stage 1 schedule is refused, by schedule.validate and so by the native preflight."""

    def refused(self, mutate, expected, sched=None):
        s = copy.deepcopy(sched or stage1())
        mutate(s)
        problems = schedule.validate(s)
        self.assertTrue(any(expected in p for p in problems), (expected, problems))

    def test_malformed_original_blocks_are_refused(self):
        s = stage1()
        blocks = blocks_of(s)
        calib = next(b for b, ms in blocks.items() if ms[0]["kind"] == "calibration")
        paired = next(b for b, ms in blocks.items() if ms[0]["kind"] == "paired")
        other = next(b for b, ms in blocks.items() if ms[0]["kind"] == "paired" and b != paired
                     and ms[0]["task"] != blocks[paired][0]["task"])

        def runs_of(x, block):
            return [r for r in x["runs"] if r["block"] == block]

        def set_group(x, block, group):
            r = runs_of(x, block)[0]
            r["group"], r["env"] = group, x["env_for_group"][group]

        def both_control(x):
            for r in runs_of(x, paired):
                r["group"], r["env"] = "control", x["env_for_group"]["control"]

        def calib_twin(x):  # a second control run in a calibration block
            r = dict(runs_of(x, calib)[0], run_id="r-00000000aa", blind_id="b-000000aa", order=len(x["runs"]) + 1)
            x["runs"].append(r)

        def drop(x, keep):
            x["runs"] = [r for r in x["runs"] if keep(r)]
            for i, r in enumerate(sorted(x["runs"], key=lambda r: r["order"]), start=1):
                r["order"] = i

        def drop_calibration(x):  # 7 hard control runs: the stop rule could never be decided
            drop(x, lambda r: r["block"] != calib)

        def drop_treatment(x):  # a paired block without its treatment run
            drop(x, lambda r: not (r["block"] == paired and r["group"] == "treatment"))

        def mix_tasks(x):
            a, b = runs_of(x, paired)[1], runs_of(x, other)[1]
            a["task"], a["tier"], a["repetition"] = b["task"], b["tier"], b["repetition"]

        def wrong_tier(x):
            for r in x["runs"]:
                if r["task"] == "E5":
                    r["tier"] = "hard"

        def calibration_on_easy(x):
            for r in runs_of(x, calib):
                r["task"], r["tier"] = "E5", "easy"

        def treatment_first_everywhere(x):
            for b in blocks:
                ms = sorted(runs_of(x, b), key=lambda r: r["order"])
                if len(ms) == 2 and ms[0]["group"] == "control":
                    ms[0]["order"], ms[1]["order"] = ms[1]["order"], ms[0]["order"]

        def split_block(x):  # a paired block whose runs are not consecutive
            a = runs_of(x, paired)[1]
            c = runs_of(x, calib)[0]
            a["order"], c["order"] = c["order"], a["order"]

        cases = [
            (lambda x: set_group(x, calib, "treatment"), "a calibration block holds ['treatment']"),
            (calib_twin, "a calibration block holds ['control', 'control']"),
            (both_control, "a paired block holds ['control', 'control']"),
            (drop_treatment, "a paired block holds ['control'], not ['control', 'treatment']"),
            (drop_calibration, "hard control runs, found 7"),
            (mix_tasks, "its runs differ in task"),
            (wrong_tier, "is not a calibration task of tier hard"),
            (calibration_on_easy, "the original slots are not"),
            (treatment_first_everywhere, "first arms are not balanced"),
            (split_block, "its runs are not consecutive"),
            (lambda x: runs_of(x, paired)[0].pop("kind"), "keys are not"),
            (lambda x: runs_of(x, paired)[0].pop("tier"), "keys are not"),
            (lambda x: runs_of(x, paired)[0].update(replaces_slot="r-0000000000"), "keys are not"),
            (lambda x: runs_of(x, paired)[0].update(kind="extra"), "group, kind or tier outside"),
            (lambda x: [r.update(block=int(r["block"][1:])) for r in x["runs"]], "must be strings"),
            (lambda x: runs_of(x, paired)[1].update(run_id=runs_of(x, paired)[0]["run_id"]), "duplicate identifiers"),
            (lambda x: runs_of(x, paired)[0].update(run_id="r-123"), "run_id must be"),
            (lambda x: x["runs"][0].update(model="xai/grok-4"), "model is not the design's"),
            (lambda x: x["design"].update(models=[MODEL, "xai/grok-4"]), "exactly one model"),
            (lambda x: x["design"].update(repetitions=3), "design repetitions is not 2"),
            (lambda x: x["design"]["calibration_control_runs"].update(H1=1), "two per hard calibration task"),
            (lambda x: x["design"].update(counterbalanced=False), "is counterbalanced"),
            (lambda x: x["design"].update(draw={"label": "x"}), "design draw is not the committed"),
            (lambda x: x["design"]["draw"].update(sha256="00" * 32), "design draw is not the committed"),
            (lambda x: x.update(seed=x["seed"] + "\n"), "not lowercase hex"),
            (lambda x: runs_of(x, paired)[0].update(run_id=runs_of(x, paired)[0]["run_id"] + "\n"),
             "run_id must be"),
            (lambda x: runs_of(x, paired)[0].update(blind_id=runs_of(x, paired)[0]["blind_id"] + "\n"),
             "run_id must be"),
            (lambda x: x["design"]["tiers"].update(H1="medium"), "tier has"),
            (lambda x: x.update(seed="0f" * 16), "not what the recorded seed gives"),
            (lambda x: x.update(seed="XYZ"), "not lowercase hex"),
            (lambda x: x.update(env_for_group={"control": "env-a", "treatment": "env-a"}), "not a bijection"),
            (lambda x: x.update(extra=1), "Stage 1 schedule keys"),
            (lambda x: x.update(schema_version=2), "schema_version"),
            (lambda x: x.update(runs=[]), "no runs"),
        ]
        for mutate, expected in cases:
            with self.subTest(expected=expected):
                self.refused(mutate, expected, s)

    def test_a_schedule_from_another_draw_is_refused(self):
        # The independent review of 7dfde08, finding 2 (repro_validate.py case 1): a schedule built, consistently,
        # from an edited draw must not pass because it is self-consistent.
        for schedule_ in forged_schedules():
            with self.subTest(tiers=schedule_["design"]["tiers"], draw=schedule_["design"]["draw"]["sha256"][:8]):
                problems = schedule.validate(schedule_)
                self.assertTrue(any("committed sealed draw" in p for p in problems), problems)
        self.assertEqual(schedule.validate(stage1()), [])

    def test_a_reordered_but_balanced_schedule_is_not_the_seeds(self):
        # Swapping two whole blocks keeps every structural rule; only the rebuild from the seed sees it.
        s = stage1()
        paired = [b for b, ms in blocks_of(s).items() if ms[0]["kind"] == "paired"]
        first, second = paired[0], paired[1]

        def swap(x):
            ms = blocks_of(x)
            for p, q in zip(ms[first], ms[second]):
                p["order"], q["order"] = q["order"], p["order"]
                p["block"], q["block"] = q["block"], p["block"]
        self.refused(swap, "not what the recorded seed gives", s)
        swapped = copy.deepcopy(s)
        swap(swapped)
        self.assertEqual(schedule.validate(swapped), ["the original blocks are not what the recorded seed gives for "
                                                      "this design"])

    def test_validate_never_raises_on_malformed_input(self):
        s = stage1()
        for value in (None, 1, "x", [], {"kind": schedule.STAGE1_KIND},
                      dict(s, design=None), dict(s, runs=[1]), dict(s, runs=[{}]), dict(s, env_for_group=[])):
            with self.subTest(value=str(value)[:40]):
                if isinstance(value, dict) and value.get("kind") == schedule.STAGE1_KIND:
                    self.assertTrue(schedule.validate(value))
                else:
                    self.assertTrue(schedule.validate_stage1(value))

    def test_phase_32_validation_still_accepts_pairs_only(self):
        # Without the Stage 1 kind, a schedule is checked exactly as before: a lone control block is refused.
        s = schedule.make_schedule("ab" * 16, [MODEL], ["NEW-02"], 1, counterbalance=True)
        s["runs"] = [r for r in s["runs"] if r["group"] == "control"]
        self.assertTrue(any("not one control and one treatment" in p for p in schedule.validate(s)))
        mislabelled = stage1()
        mislabelled["kind"] = "aqd-phase-3.2-sealed-schedule"  # a Stage 1 schedule cannot pass as Phase 3.2
        self.assertTrue(schedule.validate(mislabelled))


class Stage1ReplacementTests(unittest.TestCase):
    def test_a_replacement_block_has_exactly_the_same_slots(self):
        s = stage1()
        blocks = blocks_of(s)
        paired = next(b for b, ms in blocks.items() if ms[0]["kind"] == "paired")
        calib = next(b for b, ms in blocks.items() if ms[0]["kind"] == "calibration")
        added = schedule.add_block_replacement(s, paired, "usage limit during the treatment run")
        self.assertEqual(schedule.validate(s), [])
        with self.assertRaisesRegex(ValueError, "already has its one replacement"):
            schedule.add_block_replacement(s, paired, "again")
        self.assertEqual([r["order"] for r in added], [29, 30])
        for new, old in zip(added, blocks[paired]):
            self.assertEqual({k: new[k] for k in ("task", "tier", "kind", "repetition", "group", "env", "model")},
                             {k: old[k] for k in ("task", "tier", "kind", "repetition", "group", "env", "model")})
            self.assertEqual((new["block"], new["replaces_block"]), (paired + "-R", paired))
            self.assertNotIn(new["run_id"], [r["run_id"] for r in blocks[paired]])
        added = schedule.add_block_replacement(s, calib, "service outage before the block started")
        self.assertEqual([(r["group"], r["kind"]) for r in added], [("control", "calibration")])
        self.assertEqual(schedule.validate(s), [])
        self.assertEqual(schedule.replaced_blocks(s), {paired, calib})
        # A6 ("2 per stage"): a third replacement block is refused, by the tool and by validate().
        third = next(b for b, ms in blocks.items() if b not in (paired, calib))
        with self.assertRaisesRegex(ValueError, "already has 2 replacement blocks"):
            schedule.add_block_replacement(s, third, "a third")
        with self.assertRaisesRegex(ValueError, "never itself replaced"):
            schedule.add_block_replacement(s, paired + "-R", "chain")
        with self.assertRaisesRegex(ValueError, "unknown block"):
            schedule.add_block_replacement(s, "B99", "x")
        with self.assertRaisesRegex(ValueError, "needs a reason"):
            schedule.add_block_replacement(stage1(), paired, " ")
        with self.assertRaisesRegex(ValueError, "never single runs"):
            schedule.add_rerun(stage1(), s["runs"][0]["run_id"], "x")
        with self.assertRaisesRegex(ValueError, "Stage 1 schedules only"):
            schedule.add_block_replacement(schedule.make_schedule("ab" * 16, [MODEL], ["NEW-02"], 1), 1, "x")
        broken = stage1()
        broken["runs"][0]["tier"] = "medium" if broken["runs"][0]["tier"] != "medium" else "easy"
        with self.assertRaisesRegex(ValueError, "not a valid Stage 1 schedule"):
            schedule.add_block_replacement(broken, paired, "x")

    def test_malformed_replacement_blocks_are_refused(self):
        s = stage1()
        blocks = blocks_of(s)
        paired = next(b for b, ms in blocks.items() if ms[0]["kind"] == "paired")
        other = next(b for b, ms in blocks.items() if ms[0]["kind"] == "paired" and b != paired
                     and ms[0]["task"] != blocks[paired][0]["task"])
        schedule.add_block_replacement(s, paired, "usage limit")
        repl = paired + "-R"

        def members(x, block):
            return [r for r in x["runs"] if r["block"] == block]

        def other_slots(x):
            for r, o in zip(members(x, repl), blocks[other]):
                r["task"], r["tier"], r["repetition"] = o["task"], o["tier"], o["repetition"]

        def second(x):  # a second replacement block of the same original
            for r in members(x, repl):
                x["runs"].append(dict(r, block=paired + "-R2", run_id="r-" + r["run_id"][2:][::-1],
                                      blind_id="b-" + r["blind_id"][2:][::-1], order=len(x["runs"]) + 1))

        def chain(x):
            for r in members(x, repl):
                x["runs"].append(dict(r, block=repl + "-R", replaces_block=repl, run_id="r-" + r["run_id"][2:][::-1],
                                      blind_id="b-" + r["blind_id"][2:][::-1], order=len(x["runs"]) + 1))

        def before(x):  # the replacement moved ahead of the block it replaces
            for r in x["runs"]:
                if r["block"] != repl:
                    r["order"] += 2
            for i, r in enumerate(members(x, repl), start=1):
                r["order"] = i

        def swap_arms(x):  # the replacement's two runs in the other arm order
            a, b = members(x, repl)
            a["order"], b["order"] = b["order"], a["order"]

        cases = [
            (other_slots, "does not have the same slots"),
            (second, "must be named"),
            (chain, "replaces a replacement"),
            (lambda x: [r.update(replaces_block="B99") for r in members(x, repl)], "replaces unknown block B99"),
            (lambda x: [r.update(block="Bxx") for r in members(x, repl)], "must be named"),
            (lambda x: members(x, repl)[0].update(replacement_reason=""), "replacement_reason must be"),
            (lambda x: members(x, repl)[0].pop("replacement_reason"), "keys are not"),
            (lambda x: members(x, repl)[0].update(replaces_block=other), "differ in task"),
            (lambda x: members(x, repl)[0].update(env="env-b" if members(x, repl)[0]["env"] == "env-a" else "env-a"),
             "env does not match"),
            (before, "replacement block is ordered before"),
            (swap_arms, "does not have the same slots"),
            (lambda x: members(x, repl)[0].update(run_id=members(x, repl)[0]["run_id"] + "\n"), "run_id must be"),
        ]
        for mutate, expected in cases:
            with self.subTest(expected=expected):
                x = copy.deepcopy(s)
                mutate(x)
                problems = schedule.validate(x)
                self.assertTrue(any(expected in p for p in problems), (expected, problems))


class Stage1CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = schedule.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_stage1_replace_block_get_and_next(self):
        path = os.path.join(self.tmp, "schedule.json")
        code, out, err = self.cli("stage1", "--out", path, "--models", MODEL, "--draw", DRAW_PATH, "--seed", SEED)
        self.assertEqual(code, 0, err)
        with open(path, encoding="utf-8") as h:
            s = json.load(h)
        s.pop("created_utc")
        expected = stage1()
        expected.pop("created_utc")
        self.assertEqual(s, expected)
        # Never overwrites a schedule.
        self.assertEqual(self.cli("stage1", "--out", path, "--models", MODEL, "--draw", DRAW_PATH)[0], 2)
        other = os.path.join(self.tmp, "other.json")
        code, _, err = self.cli("stage1", "--out", other, "--models", f"{MODEL},xai/grok-4", "--draw", DRAW_PATH)
        self.assertEqual((code, os.path.exists(other)), (2, False))
        self.assertIn("exactly one model", err)
        bad_draw = os.path.join(self.tmp, "draw.json")
        with open(bad_draw, "w", encoding="utf-8") as h:
            json.dump(dict(DRAW, tasks=dict(DRAW["tasks"], H2=dict(DRAW["tasks"]["H2"], set="calibration"))), h)
        self.assertEqual(self.cli("stage1", "--out", other, "--models", MODEL, "--draw", bad_draw)[0], 2)
        code, out, err = self.cli("stage1", "--out", os.path.join(self.tmp, "seedless.json"), "--models", MODEL,
                                  "--draw", DRAW_PATH)
        self.assertEqual(code, 0, err)  # no seed given: a CSPRNG seed, recorded

        with open(path, encoding="utf-8") as h:
            s = json.load(h)
        ordered = sorted(s["runs"], key=lambda r: r["order"])
        cut = next(r for r in ordered if r["kind"] == "paired")
        block = cut["block"]
        members = [r for r in ordered if r["block"] == block]
        caps = os.path.join(self.tmp, "caps")

        def finished(run):
            os.makedirs(os.path.join(caps, run["run_id"]), exist_ok=True)
            open(os.path.join(caps, run["run_id"], "run-status.json"), "w").close()
        # Every run before the first paired block finished; that block's first run finished and its second was
        # cancelled by a usage limit, so it never started.
        for r in ordered[:ordered.index(members[0]) + 1]:
            finished(r)
        # A6: replace-block takes the block log and the outage evidence, and derives eligibility from them.
        log_path, ev_path = os.path.join(self.tmp, "log.jsonl"), os.path.join(self.tmp, "evidence.json")
        log = schedule.parse_block_log(outage_log(log_path, s, block))
        with open(ev_path, "w") as h:
            json.dump(a6_fixtures.for_attempt(log, block, run_id=members[0]["run_id"]), h)
        args = ["replace-block", "--schedule", path, "--block", block, "--reason", "verified outage"]
        with self.assertRaises(SystemExit):
            self.cli(*args)  # without the log and the evidence
        bad_log = os.path.join(self.tmp, "usage-log.jsonl")
        outage_log(bad_log, s, block, cause="usage_limit")
        self.assertEqual(self.cli(*args, "--block-log", bad_log, "--outage-evidence", ev_path)[0], 1)
        code, out, _ = self.cli(*args, "--block-log", log_path, "--outage-evidence", ev_path)
        self.assertEqual(code, 0)
        with open(path, encoding="utf-8") as h:
            s = json.load(h)
        self.assertEqual(schedule.validate(s), [])
        new_ids = out.split()
        self.assertEqual(new_ids, [r["run_id"] for r in s["runs"] if r.get("replaces_block") == block])
        self.assertEqual(len(new_ids), 2)
        self.assertEqual(self.cli("replace-block", "--schedule", path, "--block", block, "--reason", "again",
                                  "--block-log", log_path, "--outage-evidence", ev_path)[0], 1)
        self.assertEqual(self.cli("rerun", "--schedule", path, "--run-id", members[1]["run_id"], "--reason", "x")[0], 1)
        # `next` never starts the cancelled run of the replaced block: it goes on with the next original block.
        code, out, _ = self.cli("next", "--schedule", path, "--captures", caps)
        self.assertEqual((code, out.strip()), (0, ordered[ordered.index(members[1]) + 1]["run_id"]))
        for r in ordered:
            if r["block"] != block:
                finished(r)
        self.assertEqual(self.cli("next", "--schedule", path, "--captures", caps)[1].strip(), new_ids[0])
        self.assertEqual(self.cli("get", "--schedule", path, "--run-id", new_ids[0], "--key", "task")[1].strip(),
                         cut["task"])
        self.assertEqual(self.cli("get", "--schedule", path, "--run-id", new_ids[0], "--key", "block")[1].strip(),
                         block + "-R")


class NativePreflightTests(unittest.TestCase):
    """preflight-cc.sh step 4 validates the sealed schedule with schedule.validate; run that exact snippet."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        with open(os.path.join(HARNESS, "preflight-cc.sh"), encoding="utf-8") as h:
            script = h.read()
        m = re.search(r"\"\$PY\" -c '(import json, sys; sys\.path\.insert\(0, sys\.argv\[1\]\); import schedule\n"
                      r".*?)' \\\n\s+\"\$AQD_HARNESS\" \"\$SCHEDULE\" \|\| die \"the sealed schedule is not valid\"",
                      script, re.S)
        self.assertIsNotNone(m, "preflight-cc.sh no longer validates the schedule with schedule.validate")
        self.snippet = m.group(1)

    def preflight(self, sched):
        path = os.path.join(self.tmp, "schedule.json")
        with open(path, "w", encoding="utf-8") as h:
            json.dump(sched, h)
        return subprocess.run([sys.executable, "-I", "-c", self.snippet, HARNESS, path], capture_output=True,
                              text=True)

    def test_the_native_preflight_accepts_calibration_blocks_and_nothing_looser(self):
        s = stage1()
        self.assertEqual(self.preflight(s).returncode, 0, self.preflight(s).stderr)
        schedule.add_block_replacement(s, next(b for b, ms in blocks_of(s).items() if ms[0]["kind"] == "calibration"),
                                       "service outage")
        self.assertEqual(self.preflight(s).returncode, 0)
        calib = next(r for r in s["runs"] if r["kind"] == "calibration")
        for mutate in (lambda x, r: r.update(group="treatment", env=x["env_for_group"]["treatment"]),
                       lambda x, r: r.update(kind="paired"),
                       lambda x, r: x["runs"].append(dict(r, run_id="r-00000000aa", blind_id="b-000000aa",
                                                          order=len(x["runs"]) + 1))):
            x = copy.deepcopy(s)
            mutate(x, next(r for r in x["runs"] if r["run_id"] == calib["run_id"]))
            proc = self.preflight(x)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("preflight-cc: schedule:", proc.stderr)
        for forged in forged_schedules():  # the independent review of 7dfde08, finding 2
            proc = self.preflight(forged)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("committed sealed draw", proc.stderr)
        with open(os.path.join(LIVE, "pilot-schedule.json"), encoding="utf-8") as h:
            pilot = json.load(h)
        self.assertEqual(self.preflight(pilot).returncode, 0)
        pilot["runs"] = [r for r in pilot["runs"] if r["group"] == "control"]  # Phase 3.2 kind: pairs only
        self.assertEqual(self.preflight(pilot).returncode, 1)


class Stage1EndToEndTests(unittest.TestCase):
    """schedule.py stage1 -> stores -> results_record -> stage1_inputs -> stage1_record, and analyze.py."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.scores = os.path.join(self.tmp, "scores")
        os.makedirs(self.scores)
        self.sched = stage1()
        blocks = blocks_of(self.sched)
        # A paired hard block cancelled by a usage limit after its first run finished, and a calibration block an
        # outage kept from starting: both replaced once, later, by blocks with the same slots.
        self.cut = next(b for b, ms in blocks.items() if ms[0]["kind"] == "paired" and ms[0]["tier"] == "hard")
        self.lost = next(b for b, ms in blocks.items() if ms[0]["kind"] == "calibration")
        self.cut_runs, self.lost_runs = blocks[self.cut], blocks[self.lost]
        schedule.add_block_replacement(self.sched, self.cut, "usage limit during the second run")
        schedule.add_block_replacement(self.sched, self.lost, "service outage before the block started")
        self.assertEqual(schedule.validate(self.sched), [])
        never = [self.cut_runs[1]["run_id"]] + [r["run_id"] for r in self.lost_runs]
        self.store = Stage1Store(self.tmp, "stage1", self.sched, self.scores, skip=never)
        self.events = {b: {"state": "completed"} for b in blocks_of(self.sched)}
        # A6: only a verified external outage is replaceable: the cut block by the run's own error and a matching
        # status-page incident, the lost block by a GitHub Actions incident before its dispatch reached a run.
        self.events[self.cut] = {"state": "cancelled", "cause": "external_outage"}
        self.events[self.lost] = {"state": "not_started", "cause": "external_outage"}
        self.log = schedule.parse_block_log(outage_log(os.path.join(self.tmp, "block-log.jsonl"), self.sched,
                                                       self.cut, lost=self.lost, replaced=(self.cut, self.lost)))
        # A6.7: the evidence is bound to each block's attempt in the log, and the cited run's own record shows the
        # provider error the session ended on.
        # A6.9: the record's claim about its cited run is that run's own capture.
        self.evidence = {self.cut: a6_fixtures.outage_capture(self.store, self.cut_runs[0], self.log, self.cut),
                         self.lost: a6_fixtures.for_attempt(self.log, self.lost)}

    def record(self, events=None):
        attempts = si.build([(self.store.results(), self.store.root)], self.scores)
        return s1.resolve(self.sched, attempts, events or self.events, outage_evidence_by_block=self.evidence,
                          block_log=self.log, deployments=a6_fixtures.listing(self.log))

    def analyze(self, sched=None):
        """analyze.py on the store, with the block log and the outage evidence (A6)."""
        return analyze.resolve_slots(sched or self.sched, os.path.join(self.store.root, "captures"), self.scores,
                                     self.log, self.evidence, a6_fixtures.listing(self.log))

    def test_the_resolver_reads_the_produced_schedule_unchanged(self):
        # One hard calibration control run (not the one never started) is wrong code.
        hard_fail = next(r for r in self.sched["runs"] if r["kind"] == "calibration" and "replaces_block" not in r
                         and r["block"] != self.lost)
        self.store.native(hard_fail, fraction=0.5)
        rec = self.record()
        slots = rec["slots"]
        self.assertEqual(len(slots), 28)
        self.assertEqual(sorted((x["kind"], x["group"]) for x in slots).count(("calibration", "control")), 4)
        self.assertNotIn(("calibration", "treatment"), [(x["kind"], x["group"]) for x in slots])
        self.assertEqual(rec["blocks"][self.cut], "infrastructure_invalid")
        self.assertEqual(rec["blocks"][self.lost], "infrastructure_invalid")
        for original in self.cut_runs + self.lost_runs:
            slot = next(x for x in slots if x["attempts"][0] == original["run_id"])
            self.assertIs(slot["replaced"], True)
            self.assertEqual(len(slot["attempts"]), 2)
            twin = next(r for r in self.sched["runs"] if r.get("replaces_block") == original["block"]
                        and r["group"] == original["group"])
            self.assertEqual((slot["resolving_attempt"], slot["disposition"]), (twin["run_id"], "scored"))
        finished = next(a for a in rec["attempts"] if a["run_id"] == self.cut_runs[0]["run_id"])
        # A6.7: the cited run ended on the provider error its evidence cites; kept, never counted.
        before = finished["outcome_before_block_rule"]
        self.assertEqual((before["class"], before["cause"]), ("infrastructure", "provider_error"))
        self.assertTrue(all(x["counted"] for x in slots))
        stop = rec["summary"]["hard_control_stop_rule"]
        self.assertEqual((stop["slots"], stop["successes"], stop["not_counted"], stop["decided"]), (8, 7, 0, True))
        self.assertIs(stop["stop_if_all_open_fail"], True)  # 7 of 8: the tasks are not hard for this model
        arm = rec["summary"]["per_arm"]
        self.assertEqual((arm["control"]["slots"], arm["treatment"]["slots"]), (16, 12))
        # 28 scheduled + 3 replacement attempts started or were cancelled, 3 of them infrastructure-invalid.
        self.assertEqual(rec["summary"]["infrastructure_invalid_attempts"], 3)

        # analyze.py reads the same schedule: the replaced slots resolve from their replacements, the set-aside
        # originals never count, calibration slots need no treatment twin, and the counted runs are the resolver's.
        rows, problems = self.analyze()
        self.assertEqual((len(rows), problems), (28, []))
        self.assertEqual(sorted(r["run_id"] for r in rows),
                         sorted(x["resolving_attempt"] for x in slots if x["counted"]))
        self.assert_analyze_agrees(rec)
        aside = sorted(a for r in rows for a in r.get("set_aside", []))
        self.assertEqual(aside, sorted(r["run_id"] for r in self.cut_runs + self.lost_runs))
        self.assertEqual(sorted(r["kind"] for r in rows).count("calibration"), 4)
        plan = {"plan": {}, "rubric_sha256": "00" * 32,
                "tasks": {t: {"tier": tier, "set": "calibration", "provenance": "prospective"}
                          for t, tier in CALIBRATION.items()}}
        feedback = analyze.calibration_feedback(rows, problems, plan)["by_model"][MODEL]
        self.assertEqual({t: feedback[t]["control_runs"] for t in CALIBRATION},
                         {t: 4 if tier == "hard" else 2 for t, tier in CALIBRATION.items()})
        self.assertEqual(sum(feedback[t]["control_successes"] for t in HARD), stop["successes"])
        self.assertNotIn("treatment", json.dumps(feedback).replace("treatment results are withheld", ""))
        report = analyze.analyse(rows, problems)
        self.assertEqual(report["status"], "COMPLETE")
        for task in CALIBRATION:
            n = report["primary"]["fully_correct"][MODEL]["by_task"][task]
            self.assertEqual((n["control"]["n"], n["treatment"]["n"]),
                             (4 if CALIBRATION[task] == "hard" else 2, 2))

    def assert_analyze_agrees(self, rec):
        """analyze.py's counted slots and calibration feedback equal the resolver's counted slots and stop rule."""
        rows, problems = self.analyze()
        self.assertEqual(sorted(r["run_id"] for r in rows),
                         sorted(x["resolving_attempt"] for x in rec["slots"] if x["counted"]))
        self.assertEqual(len(rows) + len(problems), len(rec["slots"]))
        plan = {"plan": {}, "rubric_sha256": "00" * 32,
                "tasks": {t: {"tier": tier, "set": "calibration", "provenance": "prospective"}
                          for t, tier in CALIBRATION.items()}}
        feedback = analyze.calibration_feedback(rows, problems, plan)["by_model"][MODEL]
        stop = rec["summary"]["hard_control_stop_rule"]
        self.assertEqual(sum(feedback[t]["control_successes"] for t in HARD), stop["successes"])
        self.assertEqual(sum(feedback[t]["control_nonvalid_slots"] for t in HARD), stop["not_counted"])
        return rows, problems, stop

    def test_analyze_sets_aside_the_runs_of_a_block_attempt_that_failed_on_infrastructure(self):
        # The independent review of 7dfde08, finding 1 (repro_disagree.py, repro_disagree2.py): a completed block
        # whose treatment run is invalid for an infrastructure reason, and a replacement block whose treatment run
        # is. The resolver sets the whole block attempt aside (rule 1); so must analyze.py, or its calibration
        # feedback shows a control success the stop rule does not count.
        blocks = blocks_of(self.sched)
        done = next(b for b, ms in blocks.items() if ms[0]["kind"] == "paired" and ms[0]["tier"] == "hard"
                    and b != self.cut)
        repl = blocks[self.cut + "-R"]
        wrong = next(r for r in self.sched["runs"] if r["kind"] == "calibration" and "replaces_block" not in r
                     and r["block"] != self.lost)
        self.store.native(wrong, fraction=0.5)
        cases = {
            "provider error": {"valid": False, "invalid_reasons": [
                "session ended with a provider/API error (infrastructure failure; see export-checks.json errors)"]},
            "launcher stopped": {"valid": False, "invalid_reasons": ["launcher stopped at step 'run'"]},
            "other run-level": {"valid": False, "invalid_reasons": ["provider error: HTTP 529 overloaded"]},
        }
        for name, status in cases.items():
            for block in (blocks[done], repl):
                with self.subTest(case=name, block=block[0]["block"]):
                    for r in self.sched["runs"]:  # reset every recorded run
                        if r["run_id"] not in [x["run_id"] for x in self.cut_runs + self.lost_runs]:
                            self.store.native(r, fraction=0.5 if r is wrong else 1.0)
                    treatment = next(r for r in block if r["group"] == "treatment")
                    self.store.native(treatment, status=status)
                    # A6.9 (B3b): the block runner cancels a block at a run that failed on infrastructure, so a
                    # log that completes the block is refused wherever the captures are read: analyze.py, and the
                    # Stage 1 record from the runner decisions stage1_inputs.py recomputes for every store (the
                    # review of ad9883c). The block rule itself (D4) is tested on block events in
                    # test_stage1_record.py; under the closing rule no Stage 1 log reaches it this way.
                    decisions = si.build([(self.store.results(), self.store.root)], self.scores)[
                        treatment["run_id"]]["runner_options"]["decisions"]
                    self.assertNotIn(a6_fixtures.runner_decision(), decisions)  # the runner stops there
                    with self.assertRaisesRegex(s1.ContractError, CLOSING_REFUSED):
                        self.record()
                    with self.assertRaisesRegex(analyze.AnalysisError, CLOSING_REFUSED):
                        self.analyze()
        treatment = next(r for r in blocks[done] if r["group"] == "treatment")
        control = next(r for r in blocks[done] if r["group"] == "control")

        def reset():
            for r in self.sched["runs"]:
                if r["run_id"] not in [x["run_id"] for x in self.cut_runs + self.lost_runs]:
                    self.store.native(r, fraction=0.5 if r is wrong else 1.0)
        # A run of a completed block without run-status.json is `no_record` there: its sibling is set aside too.
        reset()
        os.remove(os.path.join(self.store.cap(treatment), "run-status.json"))
        with self.assertRaisesRegex(s1.ContractError, CLOSING_REFUSED):  # A6.9 (B3b), as above
            self.record()
        with self.assertRaisesRegex(analyze.AnalysisError, CLOSING_REFUSED):
            self.analyze()
        # A scope violation is the agent's outcome, never infrastructure: alone (a valid run under the mode) or with
        # another reason (unattributed there), the block stands in both and its control run counts.
        scope = "immutable files changed or missing"
        for status in ({"scope_violation": True, "outcome_reasons": [scope]},
                       {"valid": False, "invalid_reasons": [scope, "model did not match"], "scope_violation": True}):
            with self.subTest(scope_status=status):
                reset()
                self.store.native(treatment, status=status)
                rec = self.record()
                self.assertEqual(rec["blocks"][done], "resolved")
                rows, _, stop = self.assert_analyze_agrees(rec)
                self.assertEqual((stop["successes"], stop["not_counted"]), (7, 0))
                self.assertIn(control["run_id"], [r["run_id"] for r in rows])

    def test_the_marks_are_the_resolvers(self):
        self.assertEqual((analyze.PROVIDER_MARK, analyze.LAUNCHER_MARK), (s1.PROVIDER_MARK, s1.LAUNCHER_MARK))

    def test_a_replacement_of_a_completed_block_is_refused(self):
        events = dict(self.events, **{self.cut: {"state": "completed"}})
        # The cut block's second run has no record, so mark the block completed with both runs recorded.
        self.store.native(self.cut_runs[1])
        # A6.7: the block events are the log's, and the log never replaces a completed block (no rerun for wrong
        # code), so the claim is refused as soon as it differs from the log.
        with self.assertRaisesRegex(s1.ContractError, "not the block log's"):
            self.record(events)

    def test_analyze_refuses_a_malformed_stage1_schedule(self):
        bad = copy.deepcopy(self.sched)
        calib = next(r for r in bad["runs"] if r["kind"] == "calibration" and "replaces_block" not in r)
        calib["group"], calib["env"] = "treatment", bad["env_for_group"]["treatment"]
        with self.assertRaisesRegex(analyze.AnalysisError, "Stage 1 schedule is not valid"):
            analyze.resolve_slots(bad, os.path.join(self.store.root, "captures"), self.scores)

    def test_the_command_lines_read_the_sealed_stage1_schedule(self):
        attempts = os.path.join(self.tmp, "attempts.json")
        proc = subprocess.run([sys.executable, "-I", si.__file__, "--dispatch", self.store.results(),
                               self.store.root, "--scores", self.scores, "--out", attempts],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        events = os.path.join(self.tmp, "blocks.json")
        base.write(events, self.events)
        out = os.path.join(self.tmp, "record.json")
        # A6.11 (F3): a Stage 1 record is built from its stores; an attempts file is refused.
        proc = subprocess.run([sys.executable, "-I", s1.__file__, "--schedule", self.store.schedule_path,
                               "--attempts", attempts, "--blocks", events, "--out", out], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("never from an attempts file", proc.stderr)
        cmd = [sys.executable, "-I", s1.__file__, "--schedule", self.store.schedule_path, "--dispatch",
               self.store.results(), self.store.root, "--scores", self.scores, "--blocks", events, "--out", out]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)  # A6.7: a Stage 1 schedule is resolved with its block log
        self.assertIn("--block-log", proc.stderr)
        deps = os.path.join(self.tmp, "deployments.json")  # A6.9 (B5): the archived deployment listing
        base.write(deps, a6_fixtures.listing(self.log))
        cmd += ["--block-log", os.path.join(self.tmp, "block-log.jsonl"), "--deployments", deps]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)  # A6: the replacements need their outage evidence
        evidence = os.path.join(self.tmp, "evidence.json")
        base.write(evidence, self.evidence)
        proc = subprocess.run(cmd + ["--outage-evidence", evidence], capture_output=True, text=True)
        # A6.9 (G2): the command line never reaches the test-only attestation hook, so in part A no replacement is
        # eligible there: the attestation is unverified until part B verifies it.
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("attestation is unverified", proc.stderr)
        self.assertFalse(os.path.exists(out))
        # The same command, in this process (the fixtures' hook accepts their synthetic attestation).
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(s1.main(cmd[3:] + ["--outage-evidence", evidence]), 0)
        with open(out, encoding="utf-8") as h:
            self.assertEqual(len(json.load(h)["slots"]), 28)


class ResolverBlockCoherenceTests(unittest.TestCase):
    """Amendment A3: the resolver refuses blocks that are not one slot pair, and a task under two tiers."""

    def resolve(self, runs):
        return s1.resolve({"runs": runs}, {}, {r["block"]: {"state": "not_started", "cause": "stop"} for r in runs})

    def run_(self, run_id, block, group, task="H1", tier="hard", kind="paired", rep=1, **extra):
        return dict({"run_id": run_id, "block": block, "task": task, "tier": tier, "group": group, "kind": kind,
                     "repetition": rep}, **extra)

    def test_a_block_is_one_task_one_repetition_one_model(self):
        good = [self.run_("a", "B1", "control", model=MODEL), self.run_("b", "B1", "treatment", model=MODEL)]
        self.assertEqual(len(self.resolve(good)["slots"]), 2)
        for change in ({"task": "H6"}, {"repetition": 2}, {"model": "anthropic/other#high"}):
            with self.subTest(change=change):
                runs = copy.deepcopy(good)
                runs[1].update(change)
                with self.assertRaisesRegex(s1.ContractError, "mixes tasks, repetitions or models"):
                    self.resolve(runs)

    def test_a_task_has_one_tier(self):
        runs = [self.run_("a", "B1", "control"), self.run_("b", "B1", "treatment"),
                self.run_("c", "B2", "control", tier="medium", kind="calibration", rep=3)]
        with self.assertRaisesRegex(s1.ContractError, "two tiers"):
            self.resolve(runs)


if __name__ == "__main__":
    unittest.main()
