"""Tests for the Stage 1 multi-run dispatch, offline core (harness item H4, part A; STAGE1-RECORD.md section 11, A5).

The Stage 1 approval, the per-block dispatch (block schedules), the block log and the `next` / scoring-gate / analyze
rules that read it, single use per block environment against recorded-shape and fake GitHub responses, usage-limit
detection from the mock CLI's output, and the merge of per-block stores. Offline: no model, no network, no
credential, no private task material. The seed is a throwaway; the CLI hashes and the pack hashes are fake."""
import copy
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

LIVE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.abspath(os.path.join(LIVE, "..", "..", "phase-3.2", "harness"))
ROOT = os.path.abspath(os.path.join(LIVE, "..", "..", ".."))
sys.path.insert(0, LIVE)
sys.path.insert(0, HARNESS)
import analyze  # noqa: E402
import cc_adapter  # noqa: E402
import check_approval_commit as cac  # noqa: E402
import check_single_use as su  # noqa: E402
import results_record as rr  # noqa: E402
import schedule  # noqa: E402
import stage1_dispatch as d  # noqa: E402
import stage1_inputs as si  # noqa: E402
import stage1_record as s1  # noqa: E402
import task_pack  # noqa: E402
import test_check_approval_commit as tcac  # noqa: E402  (its git helpers; its tests are not re-run from here)
import test_stage1_schedule as ts  # noqa: E402  (its fixtures)
import a6_fixtures  # noqa: E402

MODEL = ts.MODEL
UTC = "2026-12-01T10:00:00Z"
LATE = "2026-12-01T23:00:00Z"  # for an entry appended after a write_log log (A6.7: the log's times never go back)
# A6: every cancellation comes with a stage STOP, and a resource STOP is cleared with a cool-down note.
COOL = "cool-down until 2026-12-01T11:00:00Z; reviewed in git"
with open(os.path.join(ROOT, d.SKILL_PATH), "rb") as _h:
    SKILL_BYTES = _h.read()
MOCK = os.path.join(LIVE, "..", "dryrun", "mock_claude.py")
VARIANTS = {t: m["variant"] for t, m in ts.DRAW["tasks"].items()}


def fake_delivery():
    """A task_delivery section for the six calibration tasks, with the drawn variants and fake pack hashes."""
    entries = {}
    for task in sorted(ts.CALIBRATION):
        h = lambda what: hashlib.sha256(f"{task}-{what}".encode()).hexdigest()  # noqa: E731
        entries[task] = {"variant": VARIANTS[task], "task_pack_sha256": h("task"), "task_pack_bytes": 9000,
                         "hidden_pack_sha256": h("hidden"), "hidden_pack_bytes": 7000,
                         "prompt_sha256": h("prompt"), "workspace_sha256": h("workspace")}
    return task_pack.make_task_delivery(entries, task_pack.DIGESTS_V2_SHA256, ts.DRAW_SHA)


def pins(**over):
    p = {"manifest_sha256": task_pack.MANIFEST_V2_SHA256, "draw_sha256": ts.DRAW_SHA,
         "digests_sha256": task_pack.DIGESTS_V2_SHA256, "skill_sha256": hashlib.sha256(SKILL_BYTES).hexdigest(),
         "cli_version": "2.1.330", "cli_sha256": "cd" * 32, "cli_tarball_sha256": "ef" * 32}
    p.update(over)
    return p


def filled(approval):
    a = copy.deepcopy(approval)
    a.update(approved_by="owner-login", approved_utc="2026-12-02T09:00:00Z", reviewed_commit="a" * 40)
    return a


def jbytes(value):
    return (json.dumps(value, indent=2) + "\n").encode("utf-8")


def later(utc, seconds=60):
    t = datetime.datetime.strptime(utc, "%Y-%m-%dT%H:%M:%SZ") + datetime.timedelta(seconds=seconds)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def log_times(steps, start=UTC):
    """(step, utc) for log steps, a minute apart from `start` (exclusive). A6.7: the log's times never go back, and a
    stop_cleared whose note gives a cool-down is logged at its end, not before."""
    utc, out = start, []
    for step in steps:
        utc = later(utc)
        cool = schedule._COOL_DOWN.search(step[3] or "") if step[0] == "stop_cleared" else None
        if cool and schedule._real_utc(cool.group(1)) and cool.group(1) > utc:
            utc = cool.group(1)
        out.append((step, utc))
    return out


def write_log(path, sched, steps):
    """A block log: opened for this schedule at UTC, then (event, block, cause, note) steps, a minute apart."""
    d.append_log(path, "opened", note=f"seed={sched['seed']}", utc=UTC)
    for (event, block, cause, note), utc in log_times(steps):
        d.append_log(path, event, block, cause, note, utc=utc)
    with open(path, "rb") as h:
        return h.read()


def ran(block):
    return [("started", block, None, None), ("completed", block, None, None)]


def verdict(block, replaced=False):
    """A6.8: the replacement verdict on a block closed by an external outage, due before the next dispatch."""
    return ("replaced", block, None, "verified external outage") if replaced else \
        ("not_replaced", block, "not_eligible", None)


def skipped(block, cause="external_outage", replaced=False):
    """A6.7: a block logged not_started raises the stage STOP with its cause on the very next line; the review (for a
    resource constraint, the cool-down) then clears it. A6.8: after an external outage, its verdict comes first."""
    note = COOL if cause in schedule.RESOURCE_CAUSES else "review in git"
    return [("not_started", block, cause, None), ("stop", None, cause, None)] \
        + ([verdict(block, replaced)] if cause == "external_outage" else []) + [("stop_cleared", None, None, note)]


def tcac_transcript(group):
    """The clean transcript the synthetic stores write for a run of `group` (test_stage1_inputs.transcript)."""
    return ts.base.transcript(group)


def sealed_sequence(sched):
    """The sealed block order, written out independently of schedule.stage1_block_sequence (which a test pins to it):
    original blocks in schedule order, then replacement blocks in their originals' order."""
    blocks = ts.blocks_of(sched)
    originals = [b for b, ms in blocks.items() if "replaces_block" not in ms[0]]
    return originals + sorted((b for b, ms in blocks.items() if "replaces_block" in ms[0]),
                              key=lambda b: originals.index(blocks[b][0]["replaces_block"]))


def deployment(env, i=1):
    """The shape of one entry of GitHub REST "List deployments" (fields as the API documents them; values fake)."""
    return {"url": f"https://api.github.com/repos/o/r/deployments/{i}", "id": i, "node_id": f"DE_{i}",
            "sha": "a" * 40, "ref": "main", "task": "deploy", "payload": {}, "original_environment": env,
            "environment": env, "description": None, "creator": {"login": "someone", "type": "User"},
            "created_at": "2026-12-02T09:00:00Z", "updated_at": "2026-12-02T09:00:00Z",
            "statuses_url": f"https://api.github.com/repos/o/r/deployments/{i}/statuses",
            "repository_url": "https://api.github.com/repos/o/r", "transient_environment": False,
            "production_environment": False}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.sched = ts.stage1()
        self.blocks = ts.blocks_of(self.sched)
        self.order = list(self.blocks)
        self.paired = next(b for b, ms in self.blocks.items() if ms[0]["kind"] == "paired" and ms[0]["tier"] == "hard")
        self.calib = next(b for b, ms in self.blocks.items() if ms[0]["kind"] == "calibration")

    def path(self, name):
        return os.path.join(self.tmp, name)

    def before(self, block, sched=None):
        """Steps that run every block before `block` in the sealed order (schedule.stage1_block_sequence)."""
        seq = sealed_sequence(sched or self.sched)
        return [e for b in seq[:seq.index(block)] for e in ran(b)]

    def in_order(self, special=None, sched=None):
        """Steps for every block in the sealed order: special[block] where given, else started and completed."""
        special = special or {}
        return [e for b in sealed_sequence(sched or self.sched) for e in special.get(b, ran(b))]


# ------------------------------------------------------------------ block schedules (the dispatch mapping)

class BlockScheduleTests(Base):
    def test_every_block_attempt_is_one_dispatch_with_its_own_environment(self):
        schedule.add_block_replacement(self.sched, self.paired, "usage limit")
        plan = d.dispatch_plan(self.sched)
        self.assertEqual([p["block"] for p in plan], list(ts.blocks_of(self.sched)))
        self.assertEqual(len(plan), 17)
        for p in plan:
            self.assertEqual(p["environment"], task_pack.block_environment(p["block"]))
            self.assertEqual(p["environment"], "aqd-stage1-" + p["block"])
        repl = plan[-1]
        self.assertEqual((repl["block"], repl["replaces_block"]), (self.paired + "-R", self.paired))
        original = next(p for p in plan if p["block"] == self.paired)
        self.assertFalse(set(repl["run_ids"]) & set(original["run_ids"]))  # its own new run IDs
        self.assertEqual(sorted(i for p in plan for i in p["run_ids"]), sorted(r["run_id"] for r in self.sched["runs"]))

    def test_a_block_schedule_holds_only_its_blocks_runs_and_validates(self):
        schedule.add_block_replacement(self.sched, self.calib, "outage")
        for block, runs in ts.blocks_of(self.sched).items():
            with self.subTest(block=block):
                sub = schedule.make_block_schedule(self.sched, block)
                self.assertEqual(schedule.validate(sub), [])
                self.assertEqual(sub["runs"], runs)
                self.assertEqual(sub["stage1_schedule_sha256"],
                                 hashlib.sha256(schedule.schedule_bytes(self.sched)).hexdigest())
                self.assertEqual(sub["design"]["models"], [MODEL])  # what preflight-cc.sh reads
        with self.assertRaisesRegex(ValueError, "unknown block"):
            schedule.make_block_schedule(self.sched, "B99")
        with self.assertRaisesRegex(ValueError, "not a valid Stage 1 schedule"):
            schedule.make_block_schedule(dict(self.sched, seed="XYZ"), "B01")

    def test_a_block_schedule_that_is_not_exactly_its_cut_is_refused(self):
        sub = schedule.make_block_schedule(self.sched, self.paired)
        other = next(r for r in self.sched["runs"] if r["block"] != self.paired)

        def edit(fn):
            x = copy.deepcopy(sub)
            fn(x)
            return x
        cases = {
            "a run of another block": edit(lambda x: x["runs"].append(copy.deepcopy(other))),
            "a run dropped": edit(lambda x: x["runs"].pop()),
            "the runs swapped": edit(lambda x: x["runs"].reverse()),
            "a run's arm changed": edit(lambda x: x["runs"][0].update(group="treatment" if x["runs"][0]["group"]
                                                                       == "control" else "control")),
            "a run id changed": edit(lambda x: x["runs"][0].update(run_id="r-0000000000")),
            "another block named": edit(lambda x: x.update(block=other["block"])),
            "a malformed block": edit(lambda x: x.update(block="B1")),
            "an unknown block": edit(lambda x: x.update(block="B99")),
            "the recorded SHA-256": edit(lambda x: x.update(stage1_schedule_sha256="ab" * 32)),
            "the design": edit(lambda x: x["design"].update(models=["anthropic/other#high"])),
            "the environments": edit(lambda x: x.update(env_for_group={"control": "env-a", "treatment": "env-b"}
                                                        if x["env_for_group"]["control"] == "env-b"
                                                        else {"control": "env-b", "treatment": "env-a"})),
            "an invalid embedded schedule": edit(lambda x: x["stage1_schedule"].update(seed="5eed")),
            "an extra key": edit(lambda x: x.update(note="x")),
            "schema_version true": edit(lambda x: x.update(schema_version=True)),
            "schema_version 2": edit(lambda x: x.update(schema_version=2)),
        }
        for name, bad in cases.items():
            with self.subTest(case=name):
                self.assertNotEqual(schedule.validate(bad), [])
        for junk in ({"kind": schedule.STAGE1_BLOCK_KIND}, dict(sub, stage1_schedule=None),
                     dict(sub, stage1_schedule=[]), dict(sub, runs=None), dict(sub, block=None)):
            self.assertNotEqual(schedule.validate(junk), [])  # never raises

    def test_the_tools_read_a_block_schedule(self):
        # preflight-cc.sh step 4 (validate, then design.models), `schedule.py get` and `next`, as the dispatch runs them.
        sub = schedule.make_block_schedule(self.sched, self.paired)
        sealed = self.path("sealed")
        os.makedirs(sealed)
        path = os.path.join(sealed, "schedule.json")
        with open(path, "wb") as h:
            h.write(schedule.schedule_bytes(sub))
        snippet = ('import json, sys; sys.path.insert(0, sys.argv[1]); import schedule\n'
                   'problems = schedule.validate(json.load(open(sys.argv[2], encoding="utf-8")))\n'
                   '[print("preflight-cc: schedule: " + p, file=sys.stderr) for p in problems]; '
                   'sys.exit(1 if problems else 0)')
        with open(os.path.join(HARNESS, "preflight-cc.sh"), encoding="utf-8") as h:
            preflight = h.read()
        self.assertIn(snippet.split("\n")[1], preflight)
        proc = subprocess.run([sys.executable, "-c", snippet, HARNESS, path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        py = os.path.join(HARNESS, "schedule.py")
        first = sub["runs"][0]
        proc = subprocess.run([sys.executable, py, "get", "--schedule", path, "--run-id", first["run_id"],
                               "--key", "task"], capture_output=True, text=True)
        self.assertEqual(proc.stdout.strip(), first["task"])
        captures = self.path("captures")
        os.makedirs(captures)
        proc = subprocess.run([sys.executable, py, "next", "--schedule", path, "--captures", captures],
                              capture_output=True, text=True)
        self.assertEqual((proc.returncode, proc.stdout.strip()), (0, first["run_id"]))

    def test_the_cli_writes_the_plan_and_a_block_schedule(self):
        sched_path = self.path("stage1.json")
        with open(sched_path, "wb") as h:
            h.write(schedule.schedule_bytes(self.sched))
        cli = [sys.executable, "-I", d.__file__]
        proc = subprocess.run(cli + ["plan", "--schedule", sched_path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)), 16)
        out = self.path("b.json")
        proc = subprocess.run(cli + ["block-schedule", "--schedule", sched_path, "--block", self.paired, "--out", out],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(out, encoding="utf-8") as h:
            self.assertEqual(json.load(h), schedule.make_block_schedule(self.sched, self.paired))
        again = subprocess.run(cli + ["block-schedule", "--schedule", sched_path, "--block", self.paired, "--out", out],
                               capture_output=True, text=True)
        self.assertNotEqual(again.returncode, 0)  # never overwrites
        with open(sched_path, "wb") as h:  # not the form schedule.py writes
            h.write(json.dumps(self.sched).encode())
        proc = subprocess.run(cli + ["plan", "--schedule", sched_path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)


# ------------------------------------------------------------------ the block log

class BlockLogTests(Base):
    def test_a_whole_stage_replays_to_the_resolvers_block_events(self):
        schedule.add_block_replacement(self.sched, self.paired, "usage limit")
        schedule.add_block_replacement(self.sched, self.calib, "outage")
        others = [b for b in self.order if b not in (self.paired, self.calib)]
        last, stopped = others[-2], others[-1]
        seq = sealed_sequence(self.sched)
        first_r = seq[16]
        steps = self.in_order({
            self.paired: [("started", self.paired, None, None), ("stop", None, "external_outage", None),
                          ("cancelled", self.paired, "external_outage", None), verdict(self.paired, replaced=True),
                          ("stop_cleared", None, None, "review in git")],
            self.calib: skipped(self.calib, replaced=True),
            last: [("started", last, None, None), ("stop", None, "sandbox_failure", None),
                   ("cancelled", last, "sandbox_failure", None), ("stop_cleared", None, None, "review in git")],
            stopped: [("started", stopped, None, None), ("stop", None, "operator", None),
                      ("stopped", stopped, "stop", None), ("stop_cleared", None, None, "review in git")],
            first_r: ran(first_r)}) + [("stop", None, "operator", None)]
        data = write_log(self.path("log"), self.sched, steps)
        log = schedule.parse_block_log(data)
        self.assertEqual((log["stop"], log["open"], len(log["entries"])), ("operator", None, len(steps) + 1))
        evidence = {self.paired: a6_fixtures.for_attempt(log, self.paired,
                                                         run_id=self.blocks[self.paired][0]["run_id"]),
                    self.calib: a6_fixtures.for_attempt(log, self.calib)}
        with self.assertRaisesRegex(d.DispatchError, "evidence missing"):
            d.block_events(log, self.sched, None, a6_fixtures.listing(log))  # A6: no replacement without its verified evidence (A6.9: refused)
        events = d.block_events(log, self.sched, evidence, a6_fixtures.listing(log))
        self.assertEqual(events[self.paired], {"state": "cancelled", "cause": "external_outage"})
        self.assertEqual(events[self.calib], {"state": "not_started", "cause": "external_outage"})
        self.assertEqual(events[last], {"state": "cancelled", "cause": "sandbox_failure"})
        self.assertEqual(events[stopped], {"state": "cancelled", "cause": "stop", "stop_cause": "operator"})
        self.assertEqual(events[self.paired + "-R"], {"state": "completed"})
        self.assertEqual(sorted(events), sorted(ts.blocks_of(self.sched)))
        for e in events.values():  # every one is a state and cause the resolver accepts
            self.assertIn(e["state"], s1.BLOCK_STATES)
            self.assertIn(e.get("cause"), set(s1.BLOCK_INFRA_CAUSES) | {"stop", None})

    def test_the_causes_are_the_resolvers(self):
        self.assertEqual(set(schedule.BLOCK_CANCEL_CAUSES), set(s1.BLOCK_INFRA_CAUSES))
        self.assertEqual(su.STAGE1_PREFIX, task_pack.ENV_PREFIX)

    def test_block_rules_are_refused(self):
        p, c = self.paired, self.calib
        o = next(b for b in self.order if b not in (p, c))
        cases = {
            "a block started twice (replay)": ran(p) + [("started", p, None, None)],
            "a start while a STOP holds": [("stop", None, "operator", None), ("started", p, None, None)],
            "two blocks open at once": [("started", p, None, None), ("started", o, None, None)],
            "completed without a start": [("completed", p, None, None)],
            "cancelled without a start": [("cancelled", p, "usage_limit", None)],
            "completed twice": ran(p) + [("completed", p, None, None)],
            "stopped without a STOP": [("started", p, None, None), ("stopped", p, "stop", None)],
            "not started after it started": [("started", p, None, None), ("not_started", p, "external_outage", None)],
            "not started by STOP without a STOP": [("not_started", p, "stop", None)],
            "a completed block replaced (no rerun for wrong code)": ran(p) + [("replaced", p, None, "x")],
            "an open block replaced": [("started", p, None, None), ("replaced", p, None, "x")],
            "a block replaced twice": skipped(p) + [("replaced", p, None, "x"), ("replaced", p, None, "y")],
            "a replacement replaced": skipped(p) + [("replaced", p, None, "x")] + skipped(p + "-R")
            + [("replaced", p + "-R", None, "y")],
            "a replacement started before `replaced`": skipped(p) + [("started", p + "-R", None, None)],
            "a replacement not started before `replaced`": [("not_started", p + "-R", "external_outage", None)],
            "a STOP set twice": [("stop", None, "operator", None), ("stop", None, "operator", None)],
            "a STOP cleared that never held": [("stop_cleared", None, None, "review")],
            "a STOP cleared while a block is open": [("started", p, None, None), ("stop", None, "operator", None),
                                                     ("stop_cleared", None, None, "review")],
        }
        for name, steps in cases.items():
            with self.subTest(case=name):
                path = self.path(f"log-{abs(hash(name))}")
                with self.assertRaises(d.DispatchError):
                    write_log(path, self.sched, steps)

    def test_entry_shapes_are_refused(self):
        p = self.paired
        good = write_log(self.path("good"), self.sched, ran(p))
        lines = good.splitlines(keepends=True)

        def entry(i):
            return json.loads(lines[i])

        def rechain(entries, renumber=True):
            out = b""
            for i, e in enumerate(entries, start=1):
                e = dict(e, seq=i if renumber else e["seq"], prev_sha256=hashlib.sha256(out).hexdigest())
                out += schedule.block_log_line(e)
            return out

        def with_entry(i, **over):
            es = [entry(k) for k in range(len(lines))]
            es[i].update(over)
            return rechain(es, renumber="seq" not in over)
        bad = {
            "an edited line": good.replace(b'"completed"', b'"cancelled"'),
            "an edited time (the next line's chain)": lines[0] + lines[1].replace(b"10:01:00", b"10:01:30") + lines[2],
            "a date without zero padding": with_entry(1, utc="2026-12-1T10:00:00Z"),
            "a dropped line": lines[0] + lines[2],
            "reordered lines": lines[0] + lines[2] + lines[1],
            "no final newline": good[:-1],
            "empty": b"",
            "not ASCII JSON": lines[0] + b"\xff\n",
            "spaces (not canonical)": lines[0] + json.dumps(entry(1)).encode() + b"\n",
            "no opened entry": rechain([entry(1), entry(2)]),
            "a second opened entry": rechain([entry(0), entry(0)]),
            "the opened note": with_entry(0, note="seed=XYZ"),
            "a bad seq": with_entry(1, seq=7),
            "seq true": with_entry(1, seq=True),
            "a bad utc": with_entry(1, utc="2026-12-01 10:00:00"),
            "an impossible utc": with_entry(1, utc="2026-02-30T10:00:00Z"),
            "an unknown event": with_entry(1, event="paused"),
            "an unknown cause": with_entry(1, event="cancelled", cause="wrong_code"),
            "a cause on completed": with_entry(2, cause="usage_limit"),
            "a block on a stage event": with_entry(1, event="stop", cause="operator"),
            "no block on a block event": with_entry(1, block=None),
            "a malformed block": with_entry(1, block="B1"),
            "a blank note": with_entry(1, note=" "),
            "an extra key": rechain([entry(0), dict(entry(1), by="x"), entry(2)]),
        }
        for name, data in bad.items():
            with self.subTest(case=name):
                with self.assertRaises(schedule.BlockLogError):
                    schedule.parse_block_log(data)
        for event, cause in (("replaced", None), ("stop_cleared", None)):
            with self.subTest(note_required=event):
                with self.assertRaises(schedule.BlockLogError):
                    # A6.8: the verdict is due right after the not_started entry's STOP; only its note is missing.
                    steps = [("not_started", p, "external_outage", None), ("stop", None, "external_outage", None)] \
                        if event == "replaced" else [("stop", None, "operator", None)]
                    data = write_log(self.path(f"n-{event}"), self.sched, steps)
                    line = {"seq": len(steps) + 2, "prev_sha256": hashlib.sha256(data).hexdigest(), "utc": LATE,
                            "event": event, "block": p if event == "replaced" else None, "cause": cause, "note": "x"}
                    schedule.parse_block_log(data + schedule.block_log_line(line))  # with its note, accepted
                    schedule.parse_block_log(data + schedule.block_log_line(dict(line, note=None)))

    def test_appending_is_append_only_and_never_rewrites(self):
        path = self.path("log")
        with self.assertRaisesRegex(d.DispatchError, "created by an `opened`"):
            d.append_log(path, "started", self.paired, utc=UTC)
        before = write_log(path, self.sched, ran(self.paired))
        with self.assertRaises(d.DispatchError):
            d.append_log(path, "started", self.paired, utc=LATE)  # replay
        with open(path, "rb") as h:
            self.assertEqual(h.read(), before)  # a refused entry writes nothing
        d.append_log(path, "started", self.calib, utc=LATE)
        with open(path, "rb") as h:
            after = h.read()
        d.check_prefix(before, after)
        with self.assertRaises(d.DispatchError):
            d.check_prefix(after, before)
        with self.assertRaises(d.DispatchError):
            d.check_prefix(before.replace(b"completed", b"cancelled"), after)
        os.symlink(path, self.path("link"))
        with self.assertRaisesRegex(d.DispatchError, "not a regular file"):
            d.append_log(self.path("link"), "completed", self.calib, utc=LATE)

    def test_a_log_of_another_schedule_or_an_unfinished_stage_is_refused(self):
        log = schedule.parse_block_log(write_log(self.path("a"), self.sched, self.before(self.paired)
                                                 + ran(self.paired)))
        other = ts.stage1("abcd" * 8)
        with self.assertRaisesRegex(schedule.BlockLogError, "seed differs"):
            schedule.check_block_log_against(log, other)
        stray = schedule.parse_block_log(write_log(self.path("b"), self.sched, skipped("B17")))
        with self.assertRaisesRegex(schedule.BlockLogError, "does not have"):
            schedule.check_block_log_against(stray, self.sched)
        repl = schedule.parse_block_log(write_log(self.path("c"), self.sched, skipped(self.paired, replaced=True)))
        with self.assertRaisesRegex(schedule.BlockLogError, "no replacement block"):
            schedule.check_block_log_against(repl, self.sched)
        with self.assertRaisesRegex(schedule.BlockLogError, "Stage 1 schedule only"):
            schedule.check_block_log_against(log, {"kind": "aqd-phase-3.2-sealed-schedule"})
        # block_events: an open block; a block never closed without a STOP; replacements that differ.
        with self.assertRaisesRegex(d.DispatchError, "still open"):
            d.block_events(schedule.parse_block_log(write_log(self.path("d"), self.sched, self.before(self.paired)
                                                              + [("started", self.paired, None, None)])), self.sched)
        with self.assertRaisesRegex(d.DispatchError, "no entry and no STOP"):
            d.block_events(schedule.parse_block_log(write_log(self.path("a2"), self.sched, ran(self.order[0]))),
                           self.sched)
        stopped = schedule.parse_block_log(write_log(self.path("e"), self.sched, ran(self.order[0])
                                                     + [("stop", None, "operator", None)]))
        events = d.block_events(stopped, self.sched, None, a6_fixtures.listing(stopped))
        self.assertEqual(events[self.order[-1]], {"state": "not_started", "cause": "stop"})
        schedule.add_block_replacement(self.sched, self.calib, "x")
        with self.assertRaisesRegex(d.DispatchError, "no `replaced` entry"):
            d.block_events(stopped, self.sched, None, a6_fixtures.listing(stopped))

    def test_the_cli_appends_checks_and_writes_events(self):
        sched_path = self.path("stage1.json")
        with open(sched_path, "wb") as h:
            h.write(schedule.schedule_bytes(self.sched))
        log = self.path("log")
        cli = [sys.executable, "-I", d.__file__]

        def run(*args):
            return subprocess.run(cli + list(args), capture_output=True, text=True)
        self.assertEqual(run("log", "--log", log, "--event", "opened", "--note", f"seed={self.sched['seed']}",
                             "--utc", UTC).returncode, 0)
        early = self.path("early")
        shutil.copy(log, early)
        for b in self.order[:-1]:
            for event in ("started", "completed"):
                proc = run("log", "--log", log, "--event", event, "--block", b)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["event"], event)  # the line, printed for the job's log
        refused = run("log", "--log", log, "--event", "started", "--block", self.order[0])
        self.assertEqual(refused.returncode, 1)
        self.assertIn("a block attempt starts once", refused.stderr)
        self.assertEqual(run("log-check", "--log", log, "--schedule", sched_path, "--prefix", early).returncode, 0)
        with open(early, "ab") as h:
            h.write(b"x")
        self.assertEqual(run("log-check", "--log", log, "--prefix", early).returncode, 1)
        out = self.path("events.json")
        deps = self.path("deployments.json")  # A6.9 (B5): the archived listing (here, as the final log implies it)
        with open(deps, "w") as h:
            json.dump(a6_fixtures.listing(schedule.load_block_log(log)), h)
        self.assertEqual(run("block-events", "--log", log, "--schedule", sched_path, "--out", out, "--deployments",
                             deps).returncode, 1)
        self.assertEqual(run("log", "--log", log, "--event", "not_started", "--block", self.order[-1], "--cause",
                             "external_outage").returncode, 0)
        # A6.7: until its STOP line is there, the block is not resolved.
        self.assertEqual(run("block-events", "--log", log, "--schedule", sched_path, "--out", out, "--deployments",
                             deps).returncode, 1)
        self.assertEqual(run("log", "--log", log, "--event", "stop", "--cause", "external_outage").returncode, 0)
        # A6.8: nor until its replacement verdict is there.
        self.assertEqual(run("block-events", "--log", log, "--schedule", sched_path, "--out", out, "--deployments",
                             deps).returncode, 1)
        self.assertEqual(run("log", "--log", log, "--event", "not_replaced", "--block", self.order[-1], "--cause",
                             "not_eligible").returncode, 0)
        # A6.9 (B3a): never without the block's outage evidence record (here no incident matched it).
        self.assertEqual(run("block-events", "--log", log, "--schedule", sched_path, "--out", out, "--deployments",
                             deps).returncode, 1)
        ev = self.path("ev.json")
        with open(ev, "w") as h:
            json.dump({self.order[-1]: a6_fixtures.no_incident(schedule.load_block_log(log), self.order[-1])}, h)
        refused = run("block-events", "--log", log, "--schedule", sched_path, "--out", out, "--outage-evidence", ev,
                      "--deployments", deps)  # the not_started block's deployment is not in the listing
        self.assertEqual(refused.returncode, 1)
        self.assertIn("holds 0 deployments", refused.stderr)
        final = a6_fixtures.listing(schedule.load_block_log(log))
        with open(deps, "w") as h:  # a deployment to an environment no block of the log ever started
            json.dump(final + [a6_fixtures.deployment("aqd-stage1-" + self.order[0] + "-R", 999)], h)
        refused = run("block-events", "--log", log, "--schedule", sched_path, "--out", out, "--outage-evidence", ev,
                      "--deployments", deps)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("never started", refused.stderr)
        with open(deps, "w") as h:
            json.dump(final, h)
        proc = run("block-events", "--log", log, "--schedule", sched_path, "--out", out, "--outage-evidence", ev,
                   "--deployments", deps)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(out, encoding="utf-8") as h:
            self.assertEqual(len(json.load(h)), 16)


# ------------------------------------------------------------------ `next`, the scoring gate and the hidden pack

class NextAndGateTests(Base):
    def setUp(self):
        super().setUp()
        self.sealed = self.path("sealed")
        self.captures = self.path("captures")
        os.makedirs(self.sealed)
        os.makedirs(self.captures)
        self.schedule_path = os.path.join(self.sealed, "schedule.json")
        self.log_path = os.path.join(self.sealed, schedule.BLOCK_LOG_NAME)

    def use(self, sched):
        with open(self.schedule_path, "wb") as h:
            h.write(schedule.schedule_bytes(sched))

    def finish(self, run):
        os.makedirs(os.path.join(self.captures, run["run_id"]), exist_ok=True)
        with open(os.path.join(self.captures, run["run_id"], "run-status.json"), "w") as h:
            h.write("{}")

    def next_run(self):
        proc = subprocess.run([sys.executable, os.path.join(HARNESS, "schedule.py"), "next", "--schedule",
                               self.schedule_path, "--captures", self.captures], capture_output=True, text=True)
        return proc.returncode, proc.stdout.strip()

    def test_without_a_block_log_next_is_unchanged(self):
        self.use(self.sched)
        first = sorted(self.sched["runs"], key=lambda r: r["order"])[0]
        self.assertEqual(self.next_run(), (0, first["run_id"]))
        for r in self.sched["runs"]:
            self.finish(r)
        self.assertEqual(self.next_run(), (3, ""))
        # Phase 3.2 schedules: no block log, the same answers as before.
        p32 = schedule.make_schedule("ab" * 8, [MODEL], ["NEW-02"], 1, counterbalance=True)
        with open(self.schedule_path, "w") as h:
            json.dump(p32, h, indent=2)
        self.assertEqual(self.next_run()[0], 0)

    def test_next_skips_the_unstarted_runs_of_a_cancelled_or_stopped_block(self):
        sub = schedule.make_block_schedule(self.sched, self.paired)
        self.use(sub)
        first, second = sub["runs"]
        self.finish(first)
        write_log(self.log_path, self.sched, self.before(self.paired) + [("started", self.paired, None, None)])
        self.assertEqual(self.next_run(), (0, second["run_id"]))  # the block is open: its second run is next
        d.append_log(self.log_path, "stop", None, "usage_limit", utc=LATE)
        d.append_log(self.log_path, "cancelled", self.paired, "usage_limit", utc=LATE)
        self.assertEqual(self.next_run(), (3, ""))  # the scoring gate opens: no run will ever start in this block
        os.remove(self.log_path)
        write_log(self.log_path, self.sched, self.before(self.paired) + [
            ("started", self.paired, None, None), ("stop", None, "operator", None),
            ("stopped", self.paired, "stop", None)])
        self.assertEqual(self.next_run(), (3, ""))  # a stopped block that is never replaced

    def test_a_stop_holds_every_unstarted_block_of_the_full_schedule(self):
        self.use(self.sched)
        write_log(self.log_path, self.sched, ran(self.order[0]) + [("stop", None, "sandbox_failure", None)])
        for r in self.blocks[self.order[0]]:
            self.finish(r)
        self.assertEqual(self.next_run(), (3, ""))
        d.append_log(self.log_path, "stop_cleared", note="review recorded in git", utc=LATE)
        self.assertEqual(self.next_run(), (0, self.blocks[self.order[1]][0]["run_id"]))

    def test_a_malformed_or_foreign_block_log_fails_closed(self):
        self.use(self.sched)
        write_log(self.log_path, self.sched, ran(self.order[0]))
        with open(self.log_path, "ab") as h:
            h.write(b"{}\n")
        self.assertEqual(self.next_run()[0], 2)
        os.remove(self.log_path)
        write_log(self.log_path, ts.stage1("abcd" * 8), [])
        self.assertEqual(self.next_run()[0], 2)
        os.remove(self.log_path)
        os.symlink(self.path("nowhere"), self.log_path)
        self.assertEqual(self.next_run()[0], 2)
        os.remove(self.log_path)
        valid = self.path("valid-log")
        write_log(valid, self.sched, ran(self.order[0]))
        os.symlink(valid, self.log_path)  # a link to a valid log is refused too
        self.assertEqual(self.next_run()[0], 2)

    def test_the_hidden_pack_gate_releases_a_closed_block_and_nothing_else(self):
        sub = schedule.make_block_schedule(self.sched, self.paired)
        task = sub["runs"][0]["task"]
        self.use(sub)
        self.finish(sub["runs"][0])
        with self.assertRaisesRegex(task_pack.PackError, "runs remain"):
            task_pack.runs_finished(self.schedule_path, self.captures, task)  # no block log: as before
        write_log(self.log_path, self.sched, self.before(self.paired) + [("started", self.paired, None, None)])
        with self.assertRaisesRegex(task_pack.PackError, "runs remain"):
            task_pack.runs_finished(self.schedule_path, self.captures, task)  # still open
        d.append_log(self.log_path, "stop", None, "usage_limit", utc=LATE)
        d.append_log(self.log_path, "cancelled", self.paired, "usage_limit", utc=LATE)
        task_pack.runs_finished(self.schedule_path, self.captures, task)  # the finished run can be scored
        with open(self.log_path, "ab") as h:
            h.write(b"junk\n")
        with self.assertRaisesRegex(task_pack.PackError, "block log"):
            task_pack.runs_finished(self.schedule_path, self.captures, task)
        # A block that never started has nothing to score: the hidden pack stays sealed.
        shutil.rmtree(self.captures)
        os.makedirs(self.captures)
        os.remove(self.log_path)
        write_log(self.log_path, self.sched, self.before(self.paired) + skipped(self.paired))
        with self.assertRaisesRegex(task_pack.PackError, "no run of this task has finished"):
            task_pack.runs_finished(self.schedule_path, self.captures, task)


# ------------------------------------------------------------------ the resolver across per-block stores, and analyze

class PerBlockStoreBase(Base):
    """One store per block attempt, each with its block schedule and its own dispatch log (fixtures only)."""

    def setUp(self):
        super().setUp()
        self.scores = self.path("scores")
        os.makedirs(self.scores)
        schedule.add_block_replacement(self.sched, self.paired, "usage limit during the second run")
        self.stores = {}
        never = {self.blocks[self.paired][1]["run_id"]}
        self.dropped = None
        seq = sealed_sequence(self.sched)
        for block in ts.blocks_of(self.sched):
            if block == self.calib:  # an outage kept it from starting, and it is never replaced: no dispatch
                continue
            # A6.8: the paired block's verdict (replaced) is logged right after it closes, and replace-block extends
            # the schedule before the next dispatch: every later dispatch is cut from the extended schedule.
            later = seq.index(block) > seq.index(self.paired)
            sub = schedule.make_block_schedule(self.sched if later else self.first_version(), block)
            self.stores[block] = ts.Stage1Store(self.tmp, f"store-{block}", sub, self.scores, skip=never)
        # The final log, in the sealed order; each dispatch's own log (STORE/sealed/block-log.jsonl) is the final log
        # as it stood when that dispatch closed its block, as the job writes it (A5.3, A5.11).
        special = {self.paired: [("started", self.paired, None, None), ("stop", None, "external_outage", None),
                                 ("cancelled", self.paired, "external_outage", None)],
                   self.calib: skipped(self.calib)}
        # After the dispatch's own job: the verdict (A6.8) and the review that clears the STOP.
        after = {self.paired: [verdict(self.paired, replaced=True), ("stop_cleared", None, None, "review in git")]}
        path = self.path("block-log.jsonl")
        d.append_log(path, "opened", note=f"seed={self.sched['seed']}", utc=UTC)
        self.snapshots, utc = {}, UTC
        for b in sealed_sequence(self.sched):
            for (event, block, cause, note), utc in log_times(special.get(b, ran(b)), utc):
                d.append_log(path, event, block, cause, note, utc=utc)
            with open(path, "rb") as h:
                self.snapshots[b] = h.read()
            for (event, block, cause, note), utc in log_times(after.get(b, []), utc):
                d.append_log(path, event, block, cause, note, utc=utc)
            if b in self.stores:
                self.give_log(self.stores[b], b)
        with open(path, "rb") as h:
            self.log_bytes = h.read()
        self.log = schedule.parse_block_log(self.log_bytes)
        # A6: the replacement of the paired block is eligible only with its verified outage evidence, bound to its
        # attempt in the log (A6.7), and the cited run's own record shows the provider error.
        # A6.9: the record's claim about its cited run is that run's own capture (record, transcript, session times).
        cited = self.blocks[self.paired][0]
        self.evidence = {self.paired: a6_fixtures.outage_capture(self.stores[self.paired], cited, self.log,
                                                                 self.paired),
                         # A6.9 (B3a): the block an outage kept from starting has its record too (no incident
                         # matched it, so it is not eligible); a missing record would be refused.
                         self.calib: a6_fixtures.no_incident(self.log, self.calib)}

    def give_log(self, store, block, data=None):
        with open(os.path.join(store.root, "sealed", schedule.BLOCK_LOG_NAME), "wb") as h:
            h.write(self.snapshots[block] if data is None else data)

    def first_version(self):
        """The Stage 1 schedule before the replacement block was appended (the original blocks' dispatches)."""
        v = copy.deepcopy(self.sched)
        v["runs"] = [r for r in v["runs"] if "replaces_block" not in r]
        return v

    def attempts(self):
        return si.build([(s.results(), s.root) for s in self.stores.values()], self.scores, self.log_bytes,
                        self.sched)


class PerBlockStoreTests(PerBlockStoreBase):
    """results_record.py and stage1_inputs.py read the per-block stores unchanged, stage1_record.py resolves them with
    the block events from the log, and merge + analyze.py agree."""

    def test_results_record_lists_exactly_each_block_schedules_runs(self):
        for block, store in self.stores.items():
            with self.subTest(block=block):
                with open(store.results(), encoding="utf-8") as h:
                    rec = json.load(h)
                self.assertEqual(sorted(r["run_id"] for r in rec["runs"]),
                                 sorted(r["run_id"] for r in self.sched["runs"] if r["block"] == block))

    def test_the_resolver_reads_the_per_block_stores_and_the_block_log(self):
        rec = s1.resolve(self.sched, self.attempts(), d.block_events(self.log, self.sched, self.evidence, a6_fixtures.listing(self.log)),
                         outage_evidence_by_block=self.evidence, block_log=self.log, deployments=a6_fixtures.listing(self.log))
        self.assertEqual(len(rec["slots"]), 28)
        self.assertEqual(rec["blocks"][self.paired], "infrastructure_invalid")
        self.assertEqual(rec["blocks"][self.calib], "infrastructure_invalid")
        self.assertEqual(rec["blocks"][self.paired + "-R"], "resolved")
        replaced = [x for x in rec["slots"] if x["replaced"]]
        self.assertEqual(len(replaced), 2)
        self.assertTrue(all(x["counted"] for x in replaced))
        lost = [x for x in rec["slots"] if not x["counted"]]
        self.assertEqual(len(lost), 1)  # the calibration slot an outage kept from starting, never replaced
        self.assertEqual(len(rec["dispatches"]), len(self.stores))  # one encrypted bundle per block store
        for dispatch in rec["dispatches"]:
            self.assertEqual(len({self.run_block(r) for r in dispatch["run_ids"]}), 1)

    def run_block(self, run_id):
        return next(r["block"] for r in self.sched["runs"] if r["run_id"] == run_id)

    def test_a_run_in_two_stores_is_refused(self):
        dup = ts.Stage1Store(self.tmp, "dup", schedule.make_block_schedule(self.first_version(), self.order[1]),
                             self.scores)
        self.give_log(dup, self.order[1])
        stores = list(self.stores.values()) + [dup]
        with self.assertRaisesRegex(s1.ContractError, "appears in two dispatches"):
            si.build([(s.results(), s.root) for s in stores], self.scores, self.log_bytes, self.sched)

    def test_merge_gives_analyze_the_resolvers_slots(self):
        out = self.path("merged")
        final = schedule.schedule_bytes(self.sched)
        summary = d.merge(final, self.log_bytes, [s.root for s in self.stores.values()], out, self.evidence, deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))
        self.assertEqual(len(summary["blocks"]), len(self.stores))
        with open(os.path.join(out, "sealed", "schedule.json"), "rb") as h:
            self.assertEqual(h.read(), final)
        rec = s1.resolve(self.sched, self.attempts(), d.block_events(self.log, self.sched, self.evidence, a6_fixtures.listing(self.log)),
                         outage_evidence_by_block=self.evidence, block_log=self.log, deployments=a6_fixtures.listing(self.log))
        rows, problems = analyze.resolve_slots(self.sched, os.path.join(out, "captures"), self.scores, self.log, self.evidence, a6_fixtures.listing(self.log))
        self.assertEqual(sorted(r["run_id"] for r in rows),
                         sorted(x["resolving_attempt"] for x in rec["slots"] if x["counted"]))
        self.assertEqual(len(rows) + len(problems), 28)

    def test_merge_refuses_what_does_not_add_up(self):
        final = schedule.schedule_bytes(self.sched)
        roots = [s.root for s in self.stores.values()]
        foreign = ts.Stage1Store(self.tmp, "foreign", schedule.make_block_schedule(ts.stage1("abcd" * 8), "B01"),
                                 self.path("scores2"))
        twin = ts.Stage1Store(self.tmp, "twin", schedule.make_block_schedule(self.first_version(), self.order[1]),
                              self.path("scores3"))
        self.give_log(twin, self.order[1])  # a valid dispatch log: refused for being the block's second store
        cases = {
            "a store of another schedule": roots + [foreign.root],
            "two stores of one block": roots + [twin.root],
            "a dispatched block without its store": roots[1:],
        }
        for name, stores in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(d.DispatchError):
                    d.merge(final, self.log_bytes, stores, self.path(f"m-{abs(hash(name))}"), self.evidence, deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))
        # The same block, cut from a schedule version the final one does not extend (another replacement appended).
        b = next(x for x in self.order if x not in (self.paired, self.calib))
        v = self.first_version()
        schedule.add_block_replacement(v, b, "a replacement the final schedule does not have")
        alt = ts.Stage1Store(self.tmp, "alt", schedule.make_block_schedule(v, b), self.path("scores5"))
        with self.assertRaisesRegex(d.DispatchError, "earlier version"):
            d.merge(final, self.log_bytes, [s.root for k, s in self.stores.items() if k != b] + [alt.root],
                    self.path("m-version"), deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))
        stray = os.path.join(roots[0], "captures", "r-0000000000")
        os.makedirs(stray)
        with self.assertRaisesRegex(d.DispatchError, "captures outside"):
            d.merge(final, self.log_bytes, roots, self.path("m-stray"), self.evidence, deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))
        shutil.rmtree(stray)
        os.makedirs(self.path("exists"))
        with self.assertRaisesRegex(d.DispatchError, "exists"):
            d.merge(final, self.log_bytes, roots, self.path("exists"), self.evidence, deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))
        unstarted = ts.Stage1Store(self.tmp, "unstarted", schedule.make_block_schedule(self.first_version(),
                                                                                         self.calib),
                                   self.path("scores4"))
        with self.assertRaisesRegex(d.DispatchError, "never started"):
            d.merge(final, self.log_bytes, roots + [unstarted.root], self.path("m-unstarted"), self.evidence, deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))


class AnalyzeAgreesTests(Base):
    """STAGE1-RECORD.md A3.6: analyze.py and the resolver could differ on a block-level cancellation of a block whose
    runs all have records. With the block log they agree; without it analyze.py refuses a Stage 1 schedule (A6.9,
    B4; before, it counted the cancelled block's valid runs)."""

    def setUp(self):
        super().setUp()
        self.scores = self.path("scores")
        os.makedirs(self.scores)
        self.store = ts.Stage1Store(self.tmp, "stage1", self.sched, self.scores)
        self.captures = os.path.join(self.store.root, "captures")
        self.hard = [b for b, ms in self.blocks.items() if ms[0]["tier"] == "hard"]

    def log_for(self, outcomes):
        steps = []
        for b in self.order:
            event, cause = outcomes.get(b, ("completed", None))
            steps.append(("started", b, None, None))
            if event in ("stopped", "cancelled"):  # A6: every cancellation comes with its STOP, logged first
                steps.append(("stop", None, "operator" if event == "stopped" else cause, None))
            steps.append((event, b, cause, None))
            if event in ("stopped", "cancelled"):
                steps.append(("stop_cleared", None, None, COOL))
        return schedule.parse_block_log(write_log(self.path(f"log-{len(os.listdir(self.tmp))}"), self.sched, steps))

    def agree(self, log):
        attempts = si.build([(self.store.results(), self.store.root)], self.scores)
        rec = s1.resolve(self.sched, attempts, d.block_events(log, self.sched, None, a6_fixtures.listing(log)), block_log=log, deployments=a6_fixtures.listing(log))
        rows, problems = analyze.resolve_slots(self.sched, self.captures, self.scores, log, None, a6_fixtures.listing(log))
        self.assertEqual(sorted(r["run_id"] for r in rows),
                         sorted(x["resolving_attempt"] for x in rec["slots"] if x["counted"]))
        plan = {"plan": {}, "rubric_sha256": "00" * 32,
                "tasks": {t: {"tier": tier, "set": "calibration", "provenance": "prospective"}
                          for t, tier in ts.CALIBRATION.items()}}
        feedback = analyze.calibration_feedback(rows, problems, plan)["by_model"][MODEL]
        stop = rec["summary"]["hard_control_stop_rule"]
        self.assertEqual(sum(feedback[t]["control_successes"] for t in ts.HARD), stop["successes"])
        self.assertEqual(sum(feedback[t]["control_nonvalid_slots"] for t in ts.HARD), stop["not_counted"])
        return rec, rows, problems

    def test_a_cancelled_or_stopped_block_with_every_run_recorded(self):
        for event, cause in (("cancelled", "usage_limit"), ("cancelled", "operator_cancel"), ("stopped", "stop")):
            for block in (self.paired, self.calib):
                with self.subTest(event=event, cause=cause, kind=self.blocks[block][0]["kind"]):
                    # A6.9 (B3b): the block's last run shows the usage limit the log closes it with; the other
                    # closings (an operator cancel, a STOP cut) may follow runs that continued.
                    for x in (self.paired, self.calib):  # the shared store's transcripts, reset
                        a6_fixtures.ended_on(self.store.cap(self.blocks[x][-1]),
                                             tcac_transcript(self.blocks[x][-1]["group"]))
                    if cause == "usage_limit":
                        a6_fixtures.ended_on(self.store.cap(self.blocks[block][-1]), a6_fixtures.USAGE_TRANSCRIPT)
                    log = self.log_for({block: (event, cause)})
                    rec, rows, problems = self.agree(log)
                    ids = {r["run_id"] for r in self.blocks[block]}
                    self.assertFalse(ids & {r["run_id"] for r in rows})
                    for item in (p for p in problems if p.get("run_id") in ids):
                        self.assertEqual(item["problem"], f"block attempt cancelled: {cause} (block log)")
                    # Without the log analyze.py once counted the block's valid runs (A3.6); A6.9 (B4) refuses.
                    with self.assertRaisesRegex(analyze.AnalysisError, "final block log"):
                        analyze.resolve_slots(self.sched, self.captures, self.scores)

    def test_a_completed_log_changes_nothing(self):
        log = self.log_for({})
        rows, problems = analyze.resolve_slots(self.sched, self.captures, self.scores, log, None, a6_fixtures.listing(log))
        self.assertEqual((len(rows), problems), (28, []))
        with self.assertRaisesRegex(analyze.AnalysisError, "final block log"):  # A6.9 (B4): never without it
            analyze.resolve_slots(self.sched, self.captures, self.scores)
        self.agree(log)

    def test_a_recorded_run_in_a_block_logged_not_started_is_refused_by_both(self):
        steps = self.in_order({self.paired: skipped(self.paired)})
        log = schedule.parse_block_log(write_log(self.path("ns"), self.sched, steps))
        ev = {self.paired: a6_fixtures.no_incident(log, self.paired)}  # A6.9 (B3a): its record is there
        with self.assertRaisesRegex(analyze.AnalysisError, "not started"):
            analyze.resolve_slots(self.sched, self.captures, self.scores, log, ev, a6_fixtures.listing(log))
        attempts = si.build([(self.store.results(), self.store.root)], self.scores)
        with self.assertRaisesRegex(s1.ContractError, "not started"):
            s1.resolve(self.sched, attempts, d.block_events(log, self.sched, ev, a6_fixtures.listing(log)), outage_evidence_by_block=ev,
                       block_log=log, deployments=a6_fixtures.listing(log))

    def test_analyze_reads_the_block_log_from_the_flag_or_next_to_the_schedule(self):
        a6_fixtures.ended_on(self.store.cap(self.blocks[self.paired][-1]), a6_fixtures.USAGE_TRANSCRIPT)  # A6.9 (B3b)
        log_path = self.path("flag-log.jsonl")
        write_log(log_path, self.sched, [(e, b, c, n) for b in self.order
                                         for e, b, c, n in (ran(b) if b != self.paired else
                                                            [("started", b, None, None),
                                                             ("stop", None, "usage_limit", None), ("cancelled", b, "usage_limit", None), ("stop_cleared", None, None, COOL)])])
        out = self.path("report.json")
        cmd = [sys.executable, os.path.join(HARNESS, "analyze.py"), "--schedule", self.store.schedule_path,
               "--captures", self.captures, "--scores", self.scores, "--out", out, "--allow-incomplete"]
        plain = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(plain.returncode, 3, plain.stdout)  # A6.9 (B4): a Stage 1 schedule needs its block log
        self.assertIn("final block log", plain.stdout)
        deps = self.path("deployments.json")
        with open(deps, "w") as h:
            json.dump(a6_fixtures.listing(schedule.load_block_log(log_path)), h)
        no_listing = subprocess.run(cmd + ["--block-log", log_path], capture_output=True, text=True)
        self.assertEqual(no_listing.returncode, 3)  # A6.9 (B5): the archived deployment listing is required
        self.assertIn("deployment listing is required", no_listing.stdout)
        cmd += ["--deployments", deps]
        flagged = subprocess.run(cmd + ["--block-log", log_path], capture_output=True, text=True)
        self.assertIn("block attempt cancelled: usage_limit (block log)", flagged.stdout)
        shutil.copy(log_path, os.path.join(os.path.dirname(self.store.schedule_path), schedule.BLOCK_LOG_NAME))
        sibling = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(sibling.stdout, flagged.stdout)
        missing = subprocess.run(cmd + ["--block-log", self.path("none")], capture_output=True, text=True)
        self.assertEqual(missing.returncode, 3)

    def test_a_block_log_on_a_phase_32_schedule_is_refused(self):
        log = self.log_for({})
        p32 = schedule.make_schedule("ab" * 8, [MODEL], ["NEW-02"], 1, counterbalance=True)
        with self.assertRaisesRegex(analyze.AnalysisError, "Stage 1 schedule only"):
            analyze.resolve_slots(p32, self.path("no-captures"), self.path("no-scores"), log, None, a6_fixtures.listing(log))


# ------------------------------------------------------------------ the Stage 1 approval

class ApprovalTests(Base):
    def setUp(self):
        super().setUp()
        self.delivery = fake_delivery()
        self.raw = schedule.schedule_bytes(self.sched)
        self.template = d.build_approval(self.sched, pins(), self.delivery)

    def check(self, approval, raw=None, skill=SKILL_BYTES, **kw):
        data = approval if isinstance(approval, bytes) else jbytes(approval)
        return d.check_approval(data, self.raw if raw is None else raw, skill, **kw)

    def test_the_approval_lists_every_run_once_with_its_block_environment_and_pins(self):
        a = self.template
        self.assertEqual(sorted(a), sorted(d.APPROVAL_KEYS))
        self.assertEqual([e["run_id"] for e in a["approved_runs"]],
                         [r["run_id"] for r in sorted(self.sched["runs"], key=lambda r: r["order"])])
        self.assertEqual(a["schedule"]["sha256"], hashlib.sha256(self.raw).hexdigest())
        self.assertEqual((a["schedule"]["runs"], a["schedule"]["blocks"]), (28, 16))
        for e in a["approved_runs"]:
            self.assertEqual(sorted(e), sorted(d.RUN_KEYS))
            self.assertEqual(e["environment"], "aqd-stage1-" + e["block"])
            self.assertEqual(task_pack.check_run_against_delivery(e, a["task_delivery"]), [])
        self.assertEqual(self.check(a, template=True), [])
        self.assertNotEqual(self.check(a), [])  # an unfilled template is not an approval
        self.assertEqual(self.check(filled(a)), [])
        self.assertEqual(self.check(filled(a), template=True), ["the template's owner fields are not empty"])
        data = jbytes(filled(a))
        self.assertEqual(self.check(data, expected_sha256=hashlib.sha256(data).hexdigest()), [])
        self.assertEqual(self.check(data, expected_sha256="00" * 32), ["the approval's SHA-256 is not the pinned one"])

    def test_the_unchanged_launcher_accepts_each_approved_run(self):
        # launch-run-cc.sh reads $AQD_SEALED/cc-run-approved.json with cc_adapter check-approval; the Stage 1
        # approval is that file, so the launcher needs no change.
        a = filled(self.template)
        for e in a["approved_runs"]:
            self.assertEqual(cc_adapter.check_approval(a, e["run_id"], e["task"], e["group"], e["model"],
                                                       e["prompt_sha256"], e["cli_sha256"], e["workspace_sha256"]),
                             [])
        e = a["approved_runs"][0]
        self.assertNotEqual(cc_adapter.check_approval(a, e["run_id"], e["task"], e["group"], e["model"],
                                                      e["prompt_sha256"], "00" * 32, e["workspace_sha256"]), [])

    def test_anything_else_is_refused(self):
        good = filled(self.template)

        def edit(fn):
            a = copy.deepcopy(good)
            fn(a)
            return a
        first = good["approved_runs"][0]
        other_task = next(t for t in ts.CALIBRATION if t != first["task"])
        cases = {
            "a run dropped": edit(lambda a: a["approved_runs"].pop()),
            "a run twice": edit(lambda a: a["approved_runs"].append(copy.deepcopy(a["approved_runs"][0]))),
            "a run not in the schedule": edit(lambda a: a["approved_runs"][0].update(run_id="r-0000000000")),
            "the runs reordered": edit(lambda a: a["approved_runs"].reverse()),
            "another arm": edit(lambda a: a["approved_runs"][0].update(
                group="treatment" if first["group"] == "control" else "control")),
            "another model": edit(lambda a: a["approved_runs"][0].update(model="anthropic/other#high")),
            "another task": edit(lambda a: a["approved_runs"][0].update(task=other_task)),
            "another block": edit(lambda a: a["approved_runs"][0].update(block="B99")),
            "another environment": edit(lambda a: a["approved_runs"][0].update(environment="aqd-cc-live-pilot")),
            "another prompt": edit(lambda a: a["approved_runs"][0].update(prompt_sha256="00" * 32)),
            "another CLI on one run": edit(lambda a: a["approved_runs"][0].update(cli_sha256="00" * 32)),
            "an extra run field": edit(lambda a: a["approved_runs"][0].update(note="x")),
            "the schedule's SHA-256": edit(lambda a: a["schedule"].update(sha256="00" * 32)),
            "the run count as a float": edit(lambda a: a["schedule"].update(runs=28.0)),
            "the schedule path": edit(lambda a: a["schedule"].update(path="other.json")),
            "a block's environment": edit(lambda a: a["blocks"][self.paired].update(environment="aqd-stage1-B99")),
            "a block's run IDs": edit(lambda a: a["blocks"][self.paired]["run_ids"].reverse()),
            "a block dropped": edit(lambda a: a["blocks"].pop(self.paired)),
            "the manifest pin": edit(lambda a: a["pins"].update(manifest_sha256="00" * 32)),
            "the digest table pin": edit(lambda a: a["pins"].update(digests_sha256="00" * 32)),
            "the draw pin": edit(lambda a: a["pins"].update(draw_sha256="00" * 32)),
            "a malformed CLI version": edit(lambda a: a["pins"].update(cli_version="latest")),
            "a malformed CLI pin": edit(lambda a: a["pins"].update(cli_sha256="CD" * 32)),
            "an extra pin": edit(lambda a: a["pins"].update(image_sha256="00" * 32)),
            "a task without pinned packs": edit(lambda a: a["task_delivery"]["tasks"].pop(first["task"])),
            "a task the schedule does not have": edit(lambda a: a["task_delivery"]["tasks"].update(
                E1=dict(a["task_delivery"]["tasks"][first["task"]], variant=VARIANTS["E1"]))),
            "the other variant": edit(lambda a: a["task_delivery"]["tasks"][first["task"]].update(
                variant="D" if VARIANTS[first["task"]] == "S" else "S")),
            "task_delivery pins another draw": edit(lambda a: a["task_delivery"].update(draw_sha256="00" * 32)),
            "a malformed pack size": edit(lambda a: a["task_delivery"]["tasks"][first["task"]].update(
                task_pack_bytes=True)),
            "an extra top-level field": edit(lambda a: a.update(extra=1)),
            "the note": edit(lambda a: a.update(note="approved")),
            "no approver": edit(lambda a: a.update(approved_by=" ")),
            "a malformed date": edit(lambda a: a.update(approved_utc="2026-12-02")),
            "a malformed reviewed commit": edit(lambda a: a.update(reviewed_commit="abc")),
            "not an object": [],
        }
        for key in ("manifest_sha256", "digests_sha256", "draw_sha256"):
            # The pin and task_delivery changed together, consistently: only the committed value refuses it.
            cases[f"another {key}, consistently"] = edit(lambda a, k=key: (a["pins"].update({k: "00" * 32}),
                                                                         a["task_delivery"].update({k: "00" * 32})))
        for name, bad in cases.items():
            with self.subTest(case=name):
                self.assertNotEqual(self.check(bad), [])
        self.assertIn("approved_runs does not name each run once", self.check(cases["a run twice"]))
        self.assertIn("approved_runs are not exactly the sealed schedule's runs",
                      self.check(cases["a run not in the schedule"]))
        with self.subTest(case="not JSON"):
            self.assertNotEqual(self.check(b"{"), [])
        with self.subTest(case="another skill"):
            self.assertNotEqual(self.check(good, skill=SKILL_BYTES + b"\n"), [])
        with self.subTest(case="a schedule not in schedule.py's form"):
            self.assertNotEqual(self.check(good, raw=json.dumps(self.sched).encode()), [])
        with self.subTest(case="another (valid) schedule"):
            self.assertNotEqual(self.check(good, raw=schedule.schedule_bytes(ts.stage1("abcd" * 8))), [])
        with self.subTest(case="a replacement appended after the approval"):
            later = copy.deepcopy(self.sched)
            schedule.add_block_replacement(later, self.paired, "x")
            self.assertNotEqual(self.check(good, raw=schedule.schedule_bytes(later)), [])

    def test_a_replacement_block_needs_a_new_approval_that_lists_its_runs(self):
        schedule.add_block_replacement(self.sched, self.paired, "usage limit")
        raw = schedule.schedule_bytes(self.sched)
        a = filled(d.build_approval(self.sched, pins(), self.delivery))
        self.assertEqual(self.check(a, raw=raw), [])
        repl = a["blocks"][self.paired + "-R"]
        self.assertEqual((repl["environment"], repl["replaces_block"]),
                         ("aqd-stage1-" + self.paired + "-R", self.paired))
        self.assertEqual(a["schedule"]["runs"], 30)

    def test_the_cli_builds_the_template_and_checks_it(self):
        sched_path, delivery_path, skill_path = self.path("s.json"), self.path("t.json"), self.path("SKILL.md")
        with open(sched_path, "wb") as h:
            h.write(self.raw)
        with open(delivery_path, "w") as h:
            json.dump(self.delivery, h)
        with open(skill_path, "wb") as h:
            h.write(SKILL_BYTES)
        out = self.path("approval.json")
        cli = [sys.executable, "-I", d.__file__]
        build = cli + ["approval", "--schedule", sched_path, "--task-delivery", delivery_path, "--skill", skill_path,
                       "--cli-version", "2.1.330", "--cli-sha256", "cd" * 32, "--cli-tarball-sha256", "ef" * 32,
                       "--out", out]
        proc = subprocess.run(build, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(out, encoding="utf-8") as h:
            self.assertEqual(json.load(h), self.template)
        self.assertNotEqual(subprocess.run(build, capture_output=True).returncode, 0)  # never overwrites
        check = cli + ["check-approval", "--approval", out, "--schedule", sched_path, "--skill", skill_path]
        self.assertEqual(subprocess.run(check + ["--template"], capture_output=True).returncode, 0)
        refused = subprocess.run(check, capture_output=True, text=True)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("REFUSED", refused.stdout)
        self.assertNotIn(self.template["approved_runs"][0]["prompt_sha256"], refused.stdout)  # names, never values

    def test_the_approval_commit_check_takes_the_stage1_approval(self):
        # check_approval_commit.py: the owner's one-file commit on the reviewed template, at the Stage 1 path.
        self.assertEqual(cac.STAGE1_APPROVAL_PATH, d.APPROVAL_PATH)
        self.assertIsNone(cac.RUNS_PER_APPROVAL[d.APPROVAL_PATH])
        repo = self.path("repo")
        os.makedirs(repo)
        tcac.git(repo, "init", "-q", "-b", "work")
        tcac.write(repo, d.APPROVAL_PATH, jbytes(self.template).decode())
        tcac.git(repo, "add", "-A")
        tcac.git(repo, "commit", "-q", "-m", "reviewed")
        reviewed = tcac.git(repo, "rev-parse", "HEAD")

        def approve(approval):
            tcac.git(repo, "checkout", "-q", "--detach", reviewed)
            tcac.write(repo, d.APPROVAL_PATH, jbytes(approval).decode())
            tcac.git(repo, "commit", "-q", "-am", "owner approval")
            return tcac.git(repo, "rev-parse", "HEAD")
        good = filled(self.template)
        good["reviewed_commit"] = reviewed
        head = approve(good)
        self.assertEqual(cac.check(repo, head, approval_path=d.APPROVAL_PATH), [])
        bad = copy.deepcopy(good)
        bad["approved_runs"].pop()
        head = approve(bad)
        self.assertNotEqual(cac.check(repo, head, approval_path=d.APPROVAL_PATH), [])
        # An empty run list is never an approval, even where the count is not fixed.
        tcac.git(repo, "checkout", "-q", "--detach", reviewed)
        tcac.write(repo, d.APPROVAL_PATH, jbytes(dict(self.template, approved_runs=[])).decode())
        tcac.git(repo, "commit", "-q", "-am", "empty template")
        empty_reviewed = tcac.git(repo, "rev-parse", "HEAD")
        tcac.write(repo, d.APPROVAL_PATH, jbytes(dict(filled(self.template), approved_runs=[],
                                                      reviewed_commit=empty_reviewed)).decode())
        tcac.git(repo, "commit", "-q", "-am", "owner approval")
        self.assertNotEqual(cac.check(repo, tcac.git(repo, "rev-parse", "HEAD"), approval_path=d.APPROVAL_PATH), [])
        # The three reviewed live paths keep their fixed counts.
        self.assertEqual([cac.RUNS_PER_APPROVAL[p] for p in cac.APPROVAL_PATHS[:3]], [1, 2, 6])


# ------------------------------------------------------------------ single use per block environment, the gate

class DispatchGateTests(Base):
    def setUp(self):
        super().setUp()
        self.approval = filled(d.build_approval(self.sched, pins(), fake_delivery()))
        self.log0 = write_log(self.path("log0"), self.sched, [])
        self.first, self.second = self.order[0], self.order[1]

    def gate(self, block, log_now, deployments, log_at_approval=None, approval=None, sched=None, evidence=None):
        return d.check_dispatch(block, approval or self.approval, sched or self.sched,
                                self.log0 if log_at_approval is None else log_at_approval, log_now, deployments,
                                outage_evidence=evidence)

    def env(self, block):
        return "aqd-stage1-" + block

    def test_the_first_dispatch_of_a_block_is_allowed(self):
        self.assertEqual(self.gate(self.first, self.log0, [deployment(self.env(self.first))]), [])
        # Deployments of other, non-Stage-1 environments are not this gate's business.
        self.assertEqual(self.gate(self.first, self.log0, [deployment(self.env(self.first)),
                                                           deployment("aqd-cc-live-pilot", 2)]), [])

    def test_a_replayed_or_second_dispatch_of_a_block_is_refused(self):
        env = self.env(self.first)
        self.assertTrue(self.gate(self.first, self.log0, [deployment(env, 1), deployment(env, 2)]))
        self.assertTrue(self.gate(self.first, self.log0, []))  # no record of this job: fail closed
        log = write_log(self.path("l1"), self.sched, ran(self.first))
        self.assertTrue(self.gate(self.first, log, [deployment(env)]))  # the log already has it

    def test_a_concurrent_dispatch_or_an_unrecorded_earlier_one_is_refused(self):
        both = [deployment(self.env(self.first), 1), deployment(self.env(self.second), 2)]
        self.assertTrue(self.gate(self.second, self.log0, both))  # the first one's outcome is not in the log
        log = write_log(self.path("l1"), self.sched, [("started", self.first, None, None)])
        self.assertTrue(self.gate(self.second, log, both))  # still open
        self.assertTrue(self.gate(self.second, log, [deployment(self.env(self.second))]))  # open, even unlisted
        # A later block's environment was deployed (an out-of-order dispatch its own gate refused) and nothing was
        # logged. Since A5.11 that does not hold the earlier block (it would deadlock: the later block can only be
        # logged not_started when it is due); the order rule is what refused the later dispatch.
        self.assertEqual(self.gate(self.first, self.log0, [deployment(self.env(self.first), 1),
                                                           deployment(self.env(self.second), 2)]), [])
        later = write_log(self.path("l1b"), self.sched, [("started", self.second, None, None)])
        reasons = self.gate(self.first, later, [deployment(self.env(self.first))])  # a later block open, unlisted
        self.assertTrue(any("out of the sealed order" in r for r in reasons))  # since A5.11, an invalid log
        log = write_log(self.path("l2"), self.sched, ran(self.first))
        self.assertEqual(self.gate(self.second, log, both), [])
        log = write_log(self.path("l3"), self.sched, [("started", self.first, None, None),
                                                      ("stop", None, "usage_limit", None), ("cancelled", self.first, "usage_limit", None), ("stop_cleared", None, None, COOL)])
        self.assertEqual(self.gate(self.second, log, both), [])
        log = write_log(self.path("l4"), self.sched, [("not_started", self.first, "external_outage", None)])
        self.assertTrue(self.gate(self.second, log, both))  # A6.7: not until its STOP line is there
        log = write_log(self.path("l4b"), self.sched, skipped(self.first))
        # A dispatch refused (or dead) before its first run is honestly logged not_started (the review of 835fc62,
        # 4): its deployment exists and nothing ran; once its STOP is cleared, the next block may go. A6.9 (B3a):
        # with its outage evidence record (here no incident matched), never without it.
        ev = {self.first: a6_fixtures.no_incident(schedule.parse_block_log(log), self.first)}
        self.assertTrue(any("evidence missing" in r for r in self.gate(self.second, log, both)))
        # A6.10 (1.2): the gate binds the not_started block's dispatch record to its listed deployment (its ID and
        # created_at), as the final readers do; the listing the log implies, and this dispatch's own deployment.
        self.assertTrue(any("not its deployment in the listing" in r for r in self.gate(self.second, log, both,
                                                                                         evidence=ev)))
        listing = a6_fixtures.listing(schedule.parse_block_log(log), [deployment(self.env(self.second), 99)])
        self.assertEqual(self.gate(self.second, log, listing, evidence=ev), [])

    def test_a_stop_in_the_committed_log_holds_every_later_dispatch(self):
        steps = [("started", self.first, None, None), ("stop", None, "sandbox_failure", None),
                 ("cancelled", self.first, "sandbox_failure", None)]
        log = write_log(self.path("l1"), self.sched, steps)
        deps = [deployment(self.env(self.first), 1), deployment(self.env(self.second), 2)]
        reasons = self.gate(self.second, log, deps)
        self.assertTrue(any("STOP" in r for r in reasons))
        log = write_log(self.path("l2"), self.sched, steps + [("stop_cleared", None, None, "review in git")])
        self.assertEqual(self.gate(self.second, log, deps), [])

    def test_a_replacement_block_has_its_own_environment_and_waits_for_replaced(self):
        plain, plain_approval = copy.deepcopy(self.sched), self.approval
        schedule.add_block_replacement(self.sched, self.first, "usage limit")
        approval = filled(d.build_approval(self.sched, pins(), fake_delivery()))
        repl = self.first + "-R"
        deps = [deployment(self.env(b), i) for i, b in enumerate(self.order, start=1)] + [deployment(self.env(repl), 99)]
        closed = [("started", self.first, None, None), ("stop", None, "external_outage", None),
                  ("cancelled", self.first, "external_outage", None)]
        rest = []
        for b in self.order[1:]:
            rest += ran(b)  # a replacement comes after every original block (A3.2)
        evidence = {self.first: a6_fixtures.for_attempt(schedule.parse_block_log(
            write_log(self.path("l0"), self.sched, closed)), self.first, run_id=self.blocks[self.first][0]["run_id"])}
        # A6.8: until the closed block's verdict is logged, nothing more is dispatched.
        reasons = self.gate(self.order[1], write_log(self.path("l0b"), self.sched, closed), deps,
                            approval=plain_approval, sched=plain, evidence=evidence)
        self.assertTrue(any("no replacement verdict" in r for r in reasons))
        # A verdict that disagrees with the evidence (not_replaced for an eligible block) is refused.
        log = write_log(self.path("l1"), self.sched, closed + [verdict(self.first), ("stop_cleared", None, None, "r")]
                        + rest)
        self.assertTrue(self.gate(repl, log, deps, approval=approval, evidence=evidence))
        log = write_log(self.path("l2"), self.sched, closed + [verdict(self.first, replaced=True),
                                                               ("stop_cleared", None, None, "r")] + rest)
        self.assertEqual(self.gate(repl, log, deps, approval=approval, evidence=evidence), [])
        self.assertTrue(self.gate(repl, log, deps, approval=approval))  # A6: no evidence, no replacement
        self.assertTrue(self.gate(self.first, log, deps, approval=approval, evidence=evidence))  # never again

    def test_the_log_and_the_listing_must_add_up(self):
        own = [deployment(self.env(self.first))]
        ahead = write_log(self.path("l0"), self.sched, ran(self.first))
        reasons = self.gate(self.first, self.log0, own, log_at_approval=ahead)  # main's log lost lines
        self.assertTrue(any("not a prefix" in r for r in reasons))
        stray = write_log(self.path("l5"), self.sched, skipped("B17"))
        self.assertTrue(self.gate(self.first, stray, own))  # main's log names a block the schedule does not have
        crowded = [deployment("aqd-cc-live-pilot", i) for i in range(2, 101)] + own
        self.assertTrue(self.gate(self.first, self.log0, crowded))  # a full page: refused rather than paged
        edited = write_log(self.path("l1"), self.sched, [])
        other = write_log(self.path("l2"), ts.stage1("abcd" * 8), [])
        self.assertTrue(self.gate(self.first, edited, own, log_at_approval=edited + b"x"))
        self.assertTrue(self.gate(self.first, other, own, log_at_approval=other))  # another schedule's log
        self.assertTrue(self.gate(self.first, self.log0, own + [deployment("aqd-stage1-B99", 2)]))  # unknown block
        self.assertTrue(self.gate("B99", self.log0, own))  # not in the approval
        self.assertTrue(self.gate(self.first, self.log0, own,
                                  approval=dict(self.approval, blocks=dict(
                                      self.approval["blocks"],
                                      **{self.first: dict(self.approval["blocks"][self.first],
                                                          environment="aqd-cc-live-pilot")}))))
        for bad in (None, {"message": "Bad credentials"}, ["x"], [deployment(self.env(self.first), i)
                                                                  for i in range(100)]):
            with self.subTest(listing=str(bad)[:40]):
                self.assertTrue(self.gate(self.first, self.log0, bad))

    def test_single_use_per_block_environment(self):
        own = deployment("aqd-stage1-B03")
        self.assertEqual(su.check_stage1([own], "B03"), [])
        self.assertTrue(su.check_stage1([own, dict(own, id=2)], "B03"))
        self.assertTrue(su.check_stage1([], "B03"))
        self.assertTrue(su.check_stage1([own], "B04"))  # another block's record
        self.assertEqual(su.check_stage1([deployment("aqd-stage1-B03-R")], "B03-R"), [])
        for bad in ("B3", "B03-RR", "b03", None, "B03\n"):
            self.assertEqual(su.check_stage1([own], bad), ["unknown environment name"])
        self.assertTrue(su.check([dict(own, environment="aqd-stage1-B03")], "aqd-stage1-B03"))  # not a live name
        cli = [sys.executable, "-I", su.__file__, "--deployments"]
        path = self.path("deps.json")
        for data, block, code in (([own], "B03", 0), ([own, dict(own, id=2)], "B03", 1), ([own], "B3", 1)):
            with open(path, "w") as h:
                json.dump(data, h)
            proc = subprocess.run(cli + [path, "--stage1-block", block], capture_output=True, text=True)
            self.assertEqual(proc.returncode, code, proc.stdout)
        with open(path, "w") as h:
            json.dump([own], h)
        proc = subprocess.run(cli + [path, "--stage1-block", "B03"], capture_output=True, text=True)
        self.assertIn("first and only deployment of environment aqd-stage1-B03", proc.stdout)

    def test_the_cli_gate(self):
        sched_path, approval_path, skill = self.path("s.json"), self.path("a.json"), self.path("SKILL.md")
        log0, deps = self.path("log0"), self.path("deps.json")
        with open(sched_path, "wb") as h:
            h.write(schedule.schedule_bytes(self.sched))
        data = jbytes(self.approval)
        with open(approval_path, "wb") as h:
            h.write(data)
        with open(skill, "wb") as h:
            h.write(SKILL_BYTES)
        with open(deps, "w") as h:
            json.dump([deployment(self.env(self.first))], h)
        cmd = [sys.executable, "-I", d.__file__, "check-dispatch", "--block", self.first, "--approval", approval_path,
               "--approval-sha256", hashlib.sha256(data).hexdigest(), "--schedule", sched_path, "--skill", skill,
               "--log-at-approval", log0, "--log-now", log0, "--deployments", deps]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("ALLOWED", proc.stdout)
        cmd[cmd.index("--approval-sha256") + 1] = "00" * 32
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("REFUSED", proc.stdout)


# ------------------------------------------------------------------ usage-limit detection and the block runner

class UsageLimitTests(Base):
    def mock_transcript(self, **scenario):
        """The mock CLI's real stream-json output for a scenario (dryrun/mock_claude.py, run as a copy)."""
        where = tempfile.mkdtemp(dir=self.tmp)
        shutil.copy(MOCK, where)
        sc = {"model": "test-model", "token_sha256": "0" * 64, "skip_isolation_probe": True}
        sc.update(scenario)
        with open(os.path.join(where, "scenario.json"), "w") as h:
            json.dump(sc, h)
        project, plugin = os.path.join(where, "project"), os.path.join(where, "plugin")
        os.makedirs(project)
        os.makedirs(plugin)
        proc = subprocess.run([sys.executable, "-I", os.path.join(where, "mock_claude.py"), "-p", "--plugin-dir",
                               plugin], input=b"a prompt", cwd=project, capture_output=True,
                              env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
        path = os.path.join(where, "transcript.ndjson")
        with open(path, "wb") as h:
            h.write(proc.stdout)
        return path

    def test_the_default_mock_transcript_is_unchanged(self):
        path = self.mock_transcript()
        with open(path, encoding="utf-8") as h:
            events = [json.loads(line) for line in h]
        self.assertFalse(any(e.get("subtype") == "api_retry" for e in events))
        self.assertNotIn("result", events[-1])
        self.assertEqual(list(events[-1]), ["type", "subtype", "is_error", "num_turns", "session_id",
                                            "total_cost_usd", "usage", "modelUsage"])
        self.assertIsNone(d.classify_session(path))

    def test_a_session_that_ended_on_a_limit_or_an_outage_is_classified(self):
        error = ["error_during_execution", True]
        cases = {
            "usage limit text": ({"result": error, "result_text": "You've hit your usage limit"}, "usage_limit"),
            "out of extra usage": ({"result": error, "result_text": "Out of extra usage"}, "usage_limit"),
            # A successful result's text is the agent's own: never a limit (the review of 835fc62, 2).
            "legacy usage message as a success": ({"result_text": "Claude AI usage limit reached|1764600000"}, None),
            "legacy usage message as an error": ({"result": error,
                                                  "result_text": "Claude AI usage limit reached|1764600000"},
                                                 "usage_limit"),
            "an error subtype the CLI did not mark is_error": ({"result": ["error_during_execution", False],
                                                               "result_text": "usage limit"}, None),
            "rate limited retries": ({"result": error, "api_retries": ["rate_limit"] * 3}, "rate_limit"),
            "rate limit text": ({"result": error, "result_text": "API Error: 429 rate limit exceeded"},
                                "rate_limit"),
            "overloaded": ({"result": error, "api_retries": ["overloaded", "overloaded"]}, "external_outage"),
            "server errors": ({"result": error, "api_retries": ["server_error"]}, "external_outage"),
            "an unknown error": ({"result": error}, None),
            "an unknown retry": ({"result": error, "api_retries": ["mystery"]}, None),
            "a recovered retry": ({"api_retries": ["rate_limit"]}, None),
            "an agent that mentions a usage limit": ({"result_text": "I added a usage limit check."}, None),
            "max turns": ({"result": ["error_max_turns", True], "result_text": "usage limit"}, None),
        }
        for name, (scenario, cause) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(d.classify_session(self.mock_transcript(**scenario)), cause)
        self.assertIsNone(d.classify_session(self.path("missing.ndjson")))

    def test_a_limit_anywhere_in_a_session_that_ended_on_an_error_decides(self):
        # A6.10, the owner's decision of 2026-12-02 ("Any limit in the session (Recommended)"): before it, only the
        # retries after the last turn counted, and this session was None.
        path = self.path("early.ndjson")
        with open(path, "w") as h:
            for e in ({"type": "system", "subtype": "init"},
                      {"type": "system", "subtype": "api_retry", "error": "rate_limit"},
                      {"type": "assistant", "message": {"content": []}},
                      {"type": "result", "subtype": "error_during_execution", "is_error": True}):
                h.write(json.dumps(e) + "\n")
        self.assertEqual(d.classify_session(path), "rate_limit")  # recovered early, then ended on an error

    def test_a_killed_session_still_retrying_is_classified_from_its_retries(self):
        path = self.path("t.ndjson")
        with open(path, "w") as h:
            h.write(json.dumps({"type": "system", "subtype": "init"}) + "\n")
            h.write(json.dumps({"type": "assistant", "message": {"content": []}}) + "\n")
            h.write(json.dumps({"type": "system", "subtype": "api_retry", "error": "rate_limit"}) + "\n")
            h.write('{"type": "system", "subt')  # the kill cut the last line
        self.assertEqual(d.classify_session(path), "rate_limit")

    def store_run(self, **kw):
        sub = schedule.make_block_schedule(self.sched, self.paired)
        store = ts.Stage1Store(self.tmp, f"s{len(os.listdir(self.tmp))}", sub, self.path("scores"), skip=["x"])
        run = sub["runs"][0]
        store.native(run, **kw)
        return store.cap(run), run

    def decide(self, exit_code, cap, run, stop=False):
        return d.after_run(exit_code, cap, run["run_id"], run["task"], run["group"], stop)

    def test_the_block_runner_continues_cancels_or_stops(self):
        cap, run = self.store_run()
        self.assertEqual(self.decide(0, cap, run)["action"], "continue")
        self.assertEqual(self.decide(1, cap, run)["action"], "continue")  # invalid: recorded, the resolver decides
        with open(os.path.join(cap, "driver", "transcript.ndjson"), "w") as h:
            h.write(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True,
                                "result": "You've hit your usage limit"}) + "\n")
        self.assertEqual(self.decide(1, cap, run),  # A6: a resource constraint STOPs the stage (a pause)
                         {"action": "stop", "block_event": "cancelled", "block_cause": "usage_limit",
                          "stop_cause": "usage_limit"})
        for code, event, cause in ((22, "cancelled", "sandbox_failure"), (21, "stopped", "isolation_failure"),
                                   (20, "stopped", "auth_blocked"), (2, "stopped", "launcher_refused"),
                                   (9, "stopped", "launcher_error")):
            with self.subTest(exit=code):
                out = self.decide(code, cap, run)
                self.assertEqual((out["action"], out["block_event"], out["stop_cause"]), ("stop", event, cause))
        cap, run = self.store_run()
        self.assertEqual(self.decide(0, cap, run, stop=True)["stop_cause"], "launcher_error")

    def test_a_written_placeholder_stops_the_stage(self):
        cap, run = self.store_run()
        with open(os.path.join(cap, "project-final", ".npmrc"), "w") as h:
            h.write("registry=x\n")
        out = self.decide(0, cap, run)
        self.assertEqual((out["action"], out["block_event"], out["block_cause"], out["stop_cause"]),
                         ("stop", "cancelled", "sandbox_failure", "sandbox_failure"))
        cap, run = self.store_run(status={"validity_mode": "unknown-mode"})
        self.assertEqual(self.decide(0, cap, run)["action"], "stop")  # a record results_record.py refuses

    def test_every_decision_is_a_valid_block_log_entry(self):
        # What the runner logs after a decision must pass the block log's own rules.
        cap, run = self.store_run()
        for code in (0, 1, 2, 9, 20, 21, 22):
            out = self.decide(code, cap, run)
            if out["action"] == "continue":
                continue
            with self.subTest(exit=code):
                path = self.path(f"log-{code}")
                steps = self.before(self.paired) + [("started", self.paired, None, None)]
                if out["stop_cause"]:
                    steps.append(("stop", None, out["stop_cause"], None))
                steps.append((out["block_event"], self.paired, out["block_cause"], None))
                schedule.check_block_log_against(schedule.parse_block_log(write_log(path, self.sched, steps)),
                                                 self.sched)

    def test_the_cli(self):
        cap, run = self.store_run()
        cli = [sys.executable, "-I", d.__file__]
        proc = subprocess.run(cli + ["after-run", "--exit", "21", "--capture", cap, "--run-id", run["run_id"],
                                     "--task", run["task"], "--group", run["group"]], capture_output=True, text=True)
        self.assertEqual(json.loads(proc.stdout)["stop_cause"], "isolation_failure")
        proc = subprocess.run(cli + ["classify", "--transcript", self.mock_transcript(api_retries=["overloaded"],
                                                                                      result=["x", True])],
                              capture_output=True, text=True)
        self.assertEqual(proc.stdout.strip(), "external_outage")



# ------------------------------------------------------------------ the independent review of 835fc62

class ReviewOf835fc62Tests(Base):
    """One regression test per finding of the independent breaker review of 835fc62 (STAGE1-RECORD.md A5.10)."""

    def setUp(self):
        super().setUp()
        self.approval = filled(d.build_approval(self.sched, pins(), fake_delivery()))
        self.log0 = write_log(self.path("log0"), self.sched, [])

    def deps(self, *blocks):
        return [deployment("aqd-stage1-" + b, i) for i, b in enumerate(blocks, start=1)]

    def test_1_a_sandbox_failure_cancellation_needs_the_stop_before_it(self):
        b1, b2 = self.order[:2]
        with self.assertRaisesRegex(d.DispatchError, "needs the stage STOP with that cause logged before it"):
            write_log(self.path("a"), self.sched, [("started", b1, None, None),
                                                   ("cancelled", b1, "sandbox_failure", None)])
        with self.assertRaises(d.DispatchError):  # since A6 not a not_started cause at all
            write_log(self.path("b"), self.sched, [("not_started", b1, "sandbox_failure", None)])
        # The runner's order: the STOP, then the block entry. Dropping the last line leaves the block open, and
        # dropping both leaves it open too: the next block is refused either way.
        full = write_log(self.path("c"), self.sched, [("started", b1, None, None),
                                                      ("stop", None, "sandbox_failure", None),
                                                      ("cancelled", b1, "sandbox_failure", None)])
        lines = full.splitlines(keepends=True)
        for keep in (len(lines), len(lines) - 1, len(lines) - 2):
            with self.subTest(lines=keep):
                self.assertTrue(d.check_dispatch(b2, self.approval, self.sched, self.log0, b"".join(lines[:keep]),
                                                 self.deps(b1, b2)))

    def test_2_a_successful_result_never_cancels_a_block(self):
        path = self.path("t.ndjson")
        text = "Claude AI usage limit reached|1764600000"
        for result in ({"type": "result", "subtype": "success", "is_error": False, "result": text},
                       {"type": "result", "subtype": "success", "is_error": False, "result": "You've hit your limit"},
                       {"type": "result", "subtype": "error_during_execution", "is_error": False,
                        "result": "usage limit"}):
            with self.subTest(result=result):
                with open(path, "w") as h:
                    h.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text",
                                                                                       "text": text}]}}) + "\n")
                    h.write(json.dumps(result) + "\n")
                self.assertIsNone(d.classify_session(path))

    def test_3_analyze_refuses_what_the_resolver_refuses(self):
        scores = self.path("scores")
        os.makedirs(scores)
        # A completed block replaced (a rerun for wrong code): no `replaced` entry in the log.
        sched = copy.deepcopy(self.sched)
        schedule.add_block_replacement(sched, self.paired, "wrong code")
        store = ts.Stage1Store(self.tmp, "st", sched, scores)
        steps = [e for b in self.order for e in ran(b)]
        log = schedule.parse_block_log(write_log(self.path("l1"), sched, steps))
        with self.assertRaisesRegex(analyze.AnalysisError, "no `replaced` entry"):
            analyze.resolve_slots(sched, os.path.join(store.root, "captures"), scores, log, None, a6_fixtures.listing(log))
        with self.assertRaisesRegex(d.DispatchError, "no `replaced` entry"):
            d.block_events(log, sched, None, a6_fixtures.listing(log))
        with self.assertRaisesRegex(schedule.BlockLogError, "no `replaced` entry"):
            schedule.check_block_log_against(log, sched)
        # A block left open, and a block never closed without a STOP.
        scores2 = self.path("scores2")
        os.makedirs(scores2)
        store2 = ts.Stage1Store(self.tmp, "st2", self.sched, scores2)
        caps = os.path.join(store2.root, "captures")
        for name, steps, message in (
                ("open", [e for b in self.order[:-1] for e in ran(b)] + [("started", self.order[-1], None, None)],
                 "still open"),
                ("unclosed", [e for b in self.order[:-1] for e in ran(b)], "no entry and no STOP")):
            with self.subTest(case=name):
                log = schedule.parse_block_log(write_log(self.path(name), self.sched, steps))
                with self.assertRaisesRegex(analyze.AnalysisError, message):
                    analyze.resolve_slots(self.sched, caps, scores2, log, None, a6_fixtures.listing(log))
                with self.assertRaisesRegex(d.DispatchError, message):
                    d.block_events(log, self.sched, None, a6_fixtures.listing(log))

    def test_4_a_dispatch_refused_before_its_first_run_has_an_honest_path_and_is_never_replaced(self):
        b1 = self.order[0]
        # B01's dispatch was refused by its own gate: its deployment exists, nothing ran. Logged honestly.
        steps = skipped(b1, "operator_cancel")
        log = write_log(self.path("l1"), self.sched, steps)
        for i, b in enumerate(self.order[1:], start=1):
            with self.subTest(block=b):
                self.assertEqual(d.check_dispatch(b, self.approval, self.sched, self.log0, log,
                                                  self.deps(*self.order[:i + 1])), [])
            steps += ran(b)
            log = write_log(self.path(f"l-{b}"), self.sched, steps)
        # Corrected by A6 (owner decision "Adopt consensus"): a refused dispatch is an interruption, never replaced.
        # `replaced` is refused in the log, and replace-block refuses it whatever evidence is offered.
        with self.assertRaisesRegex(d.DispatchError, "only a block closed by an external_outage is replaced"):
            write_log(self.path("l-final"), self.sched, steps + [("replaced", b1, None, "refused before its run")])
        with self.assertRaisesRegex(ValueError, "not replacement-eligible"):
            parsed = schedule.parse_block_log(log)
            schedule.replace_block_verified(copy.deepcopy(self.sched), b1, "refused", parsed,
                                            a6_fixtures.for_attempt(parsed, b1))

    def test_5_the_sealed_block_order_is_enforced(self):
        last, first = self.order[-1], self.order[0]
        reasons = d.check_dispatch(last, self.approval, self.sched, self.log0, self.log0, self.deps(last))
        self.assertTrue(any("earlier in the sealed schedule order" in r for r in reasons))
        self.assertEqual(d.check_dispatch(first, self.approval, self.sched, self.log0, self.log0, self.deps(first)),
                         [])
        # Replacements: after every original, and in their own schedule order.
        sched = copy.deepcopy(self.sched)
        a, b = self.order[2], self.order[5]
        schedule.add_block_replacement(sched, b, "x")
        schedule.add_block_replacement(sched, a, "y")
        approval = filled(d.build_approval(sched, pins(), fake_delivery()))
        steps = []
        for blk in self.order:
            steps += skipped(blk, replaced=True) if blk in (a, b) else ran(blk)
        log = write_log(self.path("l"), sched, steps)
        originals = [x for x in self.order if x not in (a, b)]
        parsed = schedule.parse_block_log(log)  # A6: verified GitHub outages, bound to each block's attempt
        ev = {a: a6_fixtures.for_attempt(parsed, a), b: a6_fixtures.for_attempt(parsed, b)}
        # replace-block ran for b first, so b-R is first in the schedule; the sealed order follows the originals
        # (a before b), so a-R goes first (A5.11): the order of replace-block calls chooses nothing.
        reasons = d.check_dispatch(b + "-R", approval, sched, self.log0, log, self.deps(*originals, b + "-R"),
                                   outage_evidence=ev)
        self.assertTrue(any("earlier in the sealed schedule order" in r for r in reasons))
        # a and b are logged not_started: their refused dispatches' deployments are the evidence, named by their
        # dispatch records (A6.10, 1.2: the gate binds them as the final readers do).
        listing = a6_fixtures.listing(parsed, [deployment("aqd-stage1-" + a + "-R", 999)])
        self.assertEqual(d.check_dispatch(a + "-R", approval, sched, self.log0, log, listing, outage_evidence=ev), [])
        deps = self.deps(*self.order, a + "-R")
        partial = write_log(self.path("p"), sched, steps[:2])  # most originals not closed yet
        self.assertTrue(d.check_dispatch(a + "-R", approval, sched, self.log0, partial, deps, outage_evidence=ev))

    def test_6_the_log_must_end_with_a_newline(self):
        with self.assertRaisesRegex(schedule.BlockLogError, "newline"):
            schedule.parse_block_log(self.log0[:-1] + b"X")

    def test_7_timestamps_are_ascii_digits_and_real_instants(self):
        with self.assertRaises(d.DispatchError):
            d.append_log(self.path("u"), "opened", note=f"seed={self.sched['seed']}",
                         utc="٢٠٢٦-12-01T10:00:00Z")
        raw = schedule.schedule_bytes(self.sched)
        for utc in ("2026-99-99T99:99:99Z", "2026-02-30T10:00:00Z", "٢٠٢٦-12-02T09:00:00Z"):
            with self.subTest(utc=utc):
                a = dict(self.approval, approved_utc=utc)
                self.assertIn("approved_utc is not YYYY-MM-DDTHH:MM:SSZ, a real instant",
                              d.check_approval(jbytes(a), raw, SKILL_BYTES))

    def test_8_a_block_schedule_records_the_approved_schedules_sha256(self):
        reordered = dict(reversed(list(self.sched.items())))
        sub = schedule.make_block_schedule(reordered, self.order[0])
        self.assertIn("not in the form schedule.py writes", schedule.validate(sub)[0])
        with self.assertRaisesRegex(d.DispatchError, "form schedule.py writes"):
            d.load_stage1(schedule.schedule_bytes(reordered))
        runs_reordered = dict(self.sched, runs=[dict(reversed(list(r.items()))) for r in self.sched["runs"]])
        self.assertNotEqual(schedule.validate(schedule.make_block_schedule(runs_reordered, self.order[0])), [])
        good = schedule.make_block_schedule(self.sched, self.order[0])
        self.assertEqual(schedule.validate(good), [])
        self.assertEqual(d.check_block_schedule(good, self.order[0], self.approval), [])
        self.assertTrue(d.check_block_schedule(good, self.order[1], self.approval))
        other = schedule.make_block_schedule(ts.stage1("abcd" * 8), self.order[0])
        self.assertTrue(d.check_block_schedule(other, self.order[0], self.approval))
        self.assertTrue(d.check_block_schedule({"kind": "x"}, self.order[0], self.approval))
        reasons = d.check_dispatch(self.order[0], self.approval, self.sched, self.log0, self.log0,
                                   self.deps(self.order[0]), other)
        self.assertIn("the block schedule was not cut from the schedule the approval pins", reasons)
        # The command line takes it as --block-schedule.
        files = {}
        for name, data in (("s", schedule.schedule_bytes(self.sched)), ("a", jbytes(self.approval)),
                           ("k", SKILL_BYTES), ("l", self.log0), ("d", jbytes(self.deps(self.order[0]))),
                           ("good", schedule.schedule_bytes(good)), ("other", schedule.schedule_bytes(other))):
            files[name] = self.path(f"cli-{name}")
            with open(files[name], "wb") as h:
                h.write(data)
        cmd = [sys.executable, "-I", d.__file__, "check-dispatch", "--block", self.order[0], "--approval", files["a"],
               "--approval-sha256", hashlib.sha256(jbytes(self.approval)).hexdigest(), "--schedule", files["s"],
               "--skill", files["k"], "--log-at-approval", files["l"], "--log-now", files["l"], "--deployments",
               files["d"], "--block-schedule"]
        self.assertEqual(subprocess.run(cmd + [files["good"]], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(cmd + [files["other"]], capture_output=True).returncode, 1)

    def test_9_a_missing_or_malformed_run_record_stops_the_block(self):
        cap = self.path("cap")
        # As amended by A6: a missing or corrupt record is an interruption (missing_record) that STOPs the stage, and
        # the block is cancelled under that STOP (never replaceable).
        broken = {"action": "stop", "block_event": "cancelled", "block_cause": "missing_record",
                  "stop_cause": "missing_record"}
        self.assertEqual(d.after_run(0, self.path("nope"), "r-0000000001", "E5", "control", False), broken)
        os.makedirs(cap)
        self.assertEqual(d.after_run(1, cap, "r-0000000001", "E5", "control", False), broken)
        for content in ("[]", "null", '{"valid": "yes"}', "{", '{"invalid_reasons": []}'):
            with self.subTest(run_status=content):
                with open(os.path.join(cap, "run-status.json"), "w") as h:
                    h.write(content)
                self.assertEqual(d.after_run(0, cap, "r-0000000001", "E5", "control", False), broken)
        # Decision 7 still comes first: an unrecorded run with a written placeholder is a sandbox failure.
        os.remove(os.path.join(cap, "run-status.json"))
        os.makedirs(os.path.join(cap, "project-final"))
        with open(os.path.join(cap, "project-final", ".env"), "w") as h:
            h.write("X=1\n")
        self.assertEqual(d.after_run(0, cap, "r-0000000001", "E5", "control", False)["block_cause"], "sandbox_failure")
        # What the runner then logs is valid, an interruption that is never replaceable.
        b1 = self.order[0]
        log = schedule.parse_block_log(write_log(self.path("l"), self.sched, [
            ("started", b1, None, None), ("stop", None, "missing_record", None),
            ("cancelled", b1, "missing_record", None)]))
        self.assertEqual(log["state"][b1], ("cancelled", "missing_record"))



# ------------------------------------------------------------------ GPT review round 1 of 02c8ac8

class GptRound1Of02c8ac8Tests(PerBlockStoreBase):
    """Regression tests for the three blocking findings of GPT review round 1 of 02c8ac8 (STAGE1-RECORD.md A5.11)."""

    def setUp(self):
        super().setUp()
        self.approval = filled(d.build_approval(ts.stage1(), pins(), fake_delivery()))
        self.plain = ts.stage1()
        self.log0 = write_log(self.path("log0"), self.plain, [])

    def deps(self, *blocks):
        return [deployment("aqd-stage1-" + b, i) for i, b in enumerate(blocks, start=1)]

    # finding 1: a fabricated not_started, and the sealed order in the log itself
    def test_f1_a_not_started_without_its_refused_dispatch_is_refused(self):
        b1, b2, b3 = self.order[:3]
        fake = write_log(self.path("f1"), self.plain, skipped(b1, "operator_cancel"))
        reasons = d.check_dispatch(b2, self.approval, self.plain, self.log0, fake, self.deps(b2))
        self.assertIn(f"deployment history: block {b1} is in the block log, but its environment holds 0 deployments "
                      "in the listing (exactly one: single use)", reasons)  # A6.10 (1.2): the one validator
        fake2 = write_log(self.path("f2"), self.plain, skipped(b1, "operator_cancel") + skipped(b2, "operator_cancel"))
        self.assertTrue(d.check_dispatch(b3, self.approval, self.plain, self.log0, fake2, self.deps(b1, b3)))
        self.assertTrue(d.check_dispatch(b3, self.approval, self.plain, self.log0, fake2,
                                         self.deps(b1, b2, b3) + [deployment("aqd-stage1-" + b2, 9)]))  # two
        # The honest path: the refused dispatch's deployment is there.
        self.assertEqual(d.check_dispatch(b2, self.approval, self.plain, self.log0, fake, self.deps(b1, b2)), [])

    def test_f1_closures_follow_the_sealed_order_in_the_log(self):
        b1, b2, b5 = self.order[0], self.order[1], self.order[4]
        for name, steps in (("not_started out of order", [("not_started", b5, "operator_cancel", None)]),
                            ("started out of order", [("started", b5, None, None)]),
                            ("a block skipped", ran(b1) + [("not_started", b5, "external_outage", None)])):
            with self.subTest(case=name):
                log = schedule.parse_block_log(write_log(self.path(name), self.plain, steps))
                with self.assertRaisesRegex(schedule.BlockLogError, "out of the sealed order"):
                    schedule.check_block_log_against(log, self.plain)
                reasons = d.check_dispatch(b2, self.approval, self.plain, self.log0,
                                           write_log(self.path(name + "2"), self.plain, steps), self.deps(b1, b5, b2))
                self.assertTrue(any("out of the sealed order" in r for r in reasons))
        # An explicit `not_started ... stop` is no longer an entry: a STOP-held block stays in its place.
        with self.assertRaises(d.DispatchError):
            write_log(self.path("ns-stop"), self.plain, ran(b1) + [("stop", None, "operator", None),
                                                                   ("not_started", b2, "stop", None)])
        held = write_log(self.path("held"), self.plain, ran(b1) + [("stop", None, "operator", None),
                                                                   ("stop_cleared", None, None, "review in git")])
        self.assertEqual(d.check_dispatch(b2, self.approval, self.plain, self.log0, held, self.deps(b1, b2)), [])
        self.assertTrue(d.check_dispatch(self.order[2], self.approval, self.plain, self.log0, held,
                                         self.deps(b1, self.order[2])))

    def test_f1_the_sealed_sequence_puts_replacements_in_their_originals_order(self):
        sched = copy.deepcopy(self.plain)
        late, early = self.order[9], self.order[3]
        schedule.add_block_replacement(sched, late, "x")
        schedule.add_block_replacement(sched, early, "y")
        seq = schedule.stage1_block_sequence(sched)
        self.assertEqual(seq, self.order + [early + "-R", late + "-R"])
        self.assertEqual(seq, sealed_sequence(sched))
        self.assertEqual([p["block"] for p in d.dispatch_plan(sched)], seq)

    # finding 2: a STOP cannot be passed by completing the open block
    def test_f2_under_a_stop_an_open_block_closes_only_as_stopped(self):
        b1 = self.order[0]
        # As amended by A6.7 (finding 3): under a STOP the open block is never completed; it is cancelled with the
        # STOP's own cause (a block cause), or stopped under a launcher or operator STOP only.
        for stop in schedule.STOP_CAUSES:
            note = COOL if stop in schedule.RESOURCE_CAUSES else "review in git"
            closings = [("completed", b1, None, None), ("stopped", b1, "stop", None)] \
                + [("cancelled", b1, c, None) for c in schedule.BLOCK_CANCEL_CAUSES]
            for closing in closings:
                allowed = closing == ("cancelled", b1, stop, None) or \
                    (closing[0] == "stopped" and stop in schedule.LAUNCHER_STOP_CAUSES)
                with self.subTest(stop=stop, closing=closing, allowed=allowed):
                    steps = [("started", b1, None, None), ("stop", None, stop, None), closing,
                             ("stop_cleared", None, None, note)]
                    path = self.path(f"s-{stop}-{closing[0]}-{closing[2]}")
                    if allowed:
                        write_log(path, self.plain, steps)
                    else:
                        with self.assertRaises(d.DispatchError):
                            write_log(path, self.plain, steps)
        # The runner never logs a STOP and then completed: since A6 every decision but "continue" stops the stage and
        # closes the block as stopped, or as cancelled with the STOP's own cause.
        cap = self.path("cap")
        os.makedirs(cap)
        for code in (0, 1, 2, 9, 20, 21, 22):
            out = d.after_run(code, cap, "r-0000000001", "E5", "control", code == 9)
            with self.subTest(exit=code):
                self.assertEqual(out["stop_cause"] is not None, out["action"] == "stop")
                if out["action"] == "stop":
                    self.assertTrue((out["block_event"], out["block_cause"]) == ("stopped", "stop")
                                    or (out["block_event"], out["block_cause"]) == ("cancelled", out["stop_cause"]))

    # finding 3: each per-block store's own block log
    def test_f3_merge_and_the_resolver_verify_each_dispatch_log(self):
        final = schedule.schedule_bytes(self.sched)
        target = self.order[3] if self.order[3] not in (self.paired, self.calib) else self.order[4]
        store = self.stores[target]
        seq = sealed_sequence(self.sched)
        before = self.snapshots[seq[seq.index(target) - 1]]
        lied = write_log(self.path("lied"), self.sched, self.before(target)
                         + [("started", target, None, None), ("stop", None, "usage_limit", None), ("cancelled", target, "usage_limit", None), ("stop_cleared", None, None, COOL)])
        cases = {
            "a missing dispatch log": None,
            "a malformed dispatch log": self.snapshots[target][:-1] + b"X",
            "a valid log that is not a prefix (cancelled there, completed in the final log)": lied,
            "a prefix silent on its block": before,
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                path = os.path.join(store.root, "sealed", schedule.BLOCK_LOG_NAME)
                if data is None:
                    os.remove(path)
                else:
                    self.give_log(store, target, data)
                with self.assertRaises(d.DispatchError):
                    d.merge(final, self.log_bytes, [s.root for s in self.stores.values()],
                            self.path(f"m-{abs(hash(name))}"), deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))
                with self.assertRaises(s1.ContractError):
                    self.attempts()
                self.give_log(store, target)
        # A link to a valid log is refused too (the store's own file is the evidence).
        path = os.path.join(store.root, "sealed", schedule.BLOCK_LOG_NAME)
        os.remove(path)
        copy_path = self.path("linked-log")
        with open(copy_path, "wb") as h:
            h.write(self.snapshots[target])
        os.symlink(copy_path, path)
        with self.assertRaises(d.DispatchError):
            d.merge(final, self.log_bytes, [s.root for s in self.stores.values()], self.path("m-link"),
                    self.evidence, deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))
        with self.assertRaises(s1.ContractError):
            self.attempts()
        os.remove(path)
        self.give_log(store, target)
        # stage1_inputs refuses a block schedule that does not validate.
        sealed_path = os.path.join(store.root, "sealed", "schedule.json")
        with open(sealed_path, "rb") as h:
            good_sealed = h.read()
        bad = json.loads(good_sealed)
        bad["stage1_schedule_sha256"] = "ab" * 32
        with open(sealed_path, "wb") as h:
            h.write(schedule.schedule_bytes(bad))
        with self.assertRaisesRegex(s1.ContractError, "not a valid block schedule"):
            self.attempts()
        with open(sealed_path, "wb") as h:
            h.write(good_sealed)
        out = self.path("m-ok")
        d.merge(final, self.log_bytes, [s.root for s in self.stores.values()], out,
                self.evidence, deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))  # every valid prefix passes
        self.assertEqual(len(self.attempts()), 29)  # every run but the never-dispatched calibration block's
        with self.assertRaisesRegex(s1.ContractError, "needs --stage1-schedule and --block-log"):
            si.build([(s.results(), s.root) for s in self.stores.values()], self.scores)
        # The command line takes it as --block-log.
        cmd = [sys.executable, "-I", si.__file__, "--scores", self.scores, "--out", self.path("att.json")]
        for s_ in self.stores.values():
            cmd += ["--dispatch", s_.results(), s_.root]
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
        final_path = self.path("final-schedule.json")
        with open(final_path, "wb") as h:
            h.write(final)
        self.assertEqual(subprocess.run(cmd + ["--block-log", self.path("block-log.jsonl")],
                                        capture_output=True).returncode, 2)  # the final schedule is needed too
        self.assertEqual(subprocess.run(cmd + ["--block-log", self.path("block-log.jsonl"), "--stage1-schedule",
                                               final_path], capture_output=True).returncode, 0)



# ------------------------------------------------------------------ GPT review round 2 of a0b9564

class GptRound2OfA0b9564Tests(PerBlockStoreBase):
    """Regression tests for GPT review round 2 of a0b9564 (STAGE1-RECORD.md A5.12)."""

    def setUp(self):
        super().setUp()
        self.plain = ts.stage1()
        self.approval = filled(d.build_approval(self.plain, pins(), fake_delivery()))
        self.log0 = write_log(self.path("log0"), self.plain, [])

    def deps(self, *blocks):
        return [deployment("aqd-stage1-" + b, i) for i, b in enumerate(blocks, start=1)]

    # finding 1: no not_started of any kind while a STOP is in force
    def test_f1_no_not_started_while_a_stop_holds(self):
        b1, b2, b3 = self.order[:3]
        cut = [("started", b1, None, None), ("stop", None, "operator", None), ("stopped", b1, "stop", None)]
        for cause in ("operator_cancel", "runner_loss", "external_outage"):
            with self.subTest(cause=cause):
                with self.assertRaisesRegex(d.DispatchError, "while a STOP"):
                    write_log(self.path(f"ns-{cause}"), self.plain, cut + [("not_started", b2, cause, None)])
        # The stage ends under the STOP: B02 has no entry and resolves as kept from starting by it, never replaceable.
        ended = schedule.parse_block_log(write_log(self.path("ended"), self.plain, cut))
        events = d.block_events(ended, self.plain, None, a6_fixtures.listing(ended))
        self.assertEqual(events[b2], {"state": "not_started", "cause": "stop"})
        self.assertEqual(events[b1], {"state": "cancelled", "cause": "stop", "stop_cause": "operator"})
        with self.assertRaises(d.DispatchError):  # B02 cannot be logged replaced (it is not closed)
            write_log(self.path("repl"), self.plain, cut + [("replaced", b2, None, "x")])
        # A dispatch of B02 refused during the STOP is logged at its own place after stop_cleared, where the gate
        # checks its deployment.
        honest = write_log(self.path("honest"), self.plain, cut + [("stop_cleared", None, None, "review in git")]
                           + skipped(b2, "operator_cancel"))
        self.assertEqual(d.check_dispatch(b3, self.approval, self.plain, self.log0, honest, self.deps(b1, b2, b3)), [])
        self.assertTrue(d.check_dispatch(b3, self.approval, self.plain, self.log0, honest, self.deps(b1, b3)))

    # finding 2: the store's block schedule and its own log are bound to each other and to the final schedule
    def test_f2_a_store_from_another_schedule_is_refused_by_stage1_inputs(self):
        target = next(b for b in self.order if b not in (self.paired, self.calib))
        foreign_sub = schedule.make_block_schedule(ts.stage1("abcd" * 8), target)
        foreign = ts.Stage1Store(self.tmp, "foreign", foreign_sub, self.path("scores-f"))
        self.give_log(foreign, target)  # a valid dispatch log of the FINAL schedule's stage, a prefix of its log
        stores = [s for b, s in self.stores.items() if b != target] + [foreign]
        with self.assertRaisesRegex(s1.ContractError, "not cut from the final Stage 1 schedule"):
            si.build([(s.results(), s.root) for s in stores], self.scores, self.log_bytes, self.sched)
        with self.assertRaises(d.DispatchError):
            d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, [s.root for s in stores], self.path("m"), deployments=a6_fixtures.listing(schedule.parse_block_log(self.log_bytes)))
        # The final log alone is not enough, and the final schedule must be a valid Stage 1 schedule.
        mine = [(s.results(), s.root) for s in self.stores.values()]
        with self.assertRaisesRegex(s1.ContractError, "needs --stage1-schedule and --block-log"):
            si.build(mine, self.scores, self.log_bytes)
        for bad in (dict(self.sched, seed="XYZ"), {"runs": []}, []):
            with self.subTest(final=str(bad)[:30]):
                with self.assertRaisesRegex(s1.ContractError, "not a valid Stage 1 schedule"):
                    si.build(mine, self.scores, self.log_bytes, bad)

    def test_f2_a_dispatch_log_must_be_valid_for_its_own_schedule_version(self):
        # The final log records `replaced` early (right after the cancellation), and a later original block's store
        # was cut from the first version, which has no replacement: its own log, a prefix of the final log, replaces
        # a block its schedule does not hold. The dispatch's gate would have refused this; the store check does too.
        special = {self.paired: [("started", self.paired, None, None), ("stop", None, "external_outage", None),
                          ("cancelled", self.paired, "external_outage", None), ("stop_cleared", None, None, "review in git"),
                                 ("replaced", self.paired, None, "usage limit")]}
        seq = sealed_sequence(self.sched)
        nxt = seq[seq.index(self.paired) + 1]
        if nxt == self.calib or nxt.endswith("-R"):
            nxt = None  # no plain original right after the cancelled block: the cancelled block's own store is used
        path = self.path("early-replaced")
        d.append_log(path, "opened", note=f"seed={self.sched['seed']}", utc=UTC)
        snapshot, utc = None, UTC
        for b in seq:
            steps = special.get(b, ran(b)) if b != self.calib else skipped(self.calib)
            for (event, block, cause, note), utc in log_times(steps, utc):
                d.append_log(path, event, block, cause, note, utc=utc)
            if b == (nxt or self.paired):
                with open(path, "rb") as h:
                    snapshot = h.read()
        with open(path, "rb") as h:
            final_log = h.read()
        block = nxt or self.paired
        sub = schedule.make_block_schedule(self.first_version(), block)
        with self.assertRaisesRegex(schedule.BlockLogError, "no replacement block"):
            schedule.check_dispatch_log(sub, snapshot, final_log, self.sched)
        # The same log with the store cut from the version that holds the replacement passes.
        if nxt is not None:
            schedule.check_dispatch_log(schedule.make_block_schedule(self.sched, block), snapshot, final_log,
                                        self.sched)

    # finding 3: what the resolver will class as run-level infrastructure cancels the block at once
    def store_run(self, status=None, transcript=None):
        sub = schedule.make_block_schedule(self.plain, self.order[1])
        store = ts.Stage1Store(self.tmp, f"r{len(os.listdir(self.tmp))}", sub, self.path("scores-r"), skip=["x"])
        run = sub["runs"][0]
        store.native(run, status=status or {})
        if transcript is not None:
            with open(os.path.join(store.cap(run), "driver", "transcript.ndjson"), "w") as h:
                h.write("".join(json.dumps(e) + "\n" for e in transcript))
        return store, sub, run

    def test_f3_an_unrecognised_cli_error_or_a_run_level_infrastructure_cause_cancels_the_block(self):
        unknown_error = [{"type": "system", "subtype": "init"},
                         {"type": "assistant", "message": {"model": "m", "content": []}},
                         {"type": "result", "subtype": "error_during_execution", "is_error": True,
                          "result": "API Error: something nobody anticipated"}]
        provider = {"valid": False, "invalid_reasons": [
            "session ended with a provider/API error (infrastructure failure; see export-checks.json errors)"]}
        cases = {
            "an unrecognised CLI error, recorded as a provider error": (1, provider, unknown_error),
            "an unrecognised CLI error, whatever run-status.json says": (0, None, unknown_error),
            "a provider error in run-status.json": (1, provider, None),
            "another run-level invalid reason": (1, {"valid": False, "invalid_reasons": ["model did not match"]},
                                                 None),
            "a launcher stop": (1, {"valid": False, "invalid_reasons": ["launcher stopped at step 'run'"]}, None),
        }
        for name, (code, status, transcript) in cases.items():
            with self.subTest(case=name):
                store, sub, run = self.store_run(status, transcript)
                self.assertIsNone(d.classify_session(os.path.join(store.cap(run), "driver", "transcript.ndjson")))
                out = d.after_run(code, store.cap(run), run["run_id"], run["task"], run["group"], False)
                self.assertEqual((out["action"], out["block_event"], out["block_cause"], out["stop_cause"]),
                                 ("stop", "cancelled", "unknown_error", "unknown_error"))
                # Integration: logged as the runner logs it, `next` hands out no second run, so it is never spent.
                sealed = os.path.join(store.root, "sealed")
                log_path = os.path.join(sealed, schedule.BLOCK_LOG_NAME)
                if os.path.exists(log_path):
                    os.remove(log_path)
                write_log(log_path, self.plain, self.before(sub["block"], self.plain) + [
                    ("started", sub["block"], None, None), ("stop", None, out["stop_cause"], None),
                    (out["block_event"], sub["block"], out["block_cause"], None)])
                proc = subprocess.run([sys.executable, os.path.join(HARNESS, "schedule.py"), "next", "--schedule",
                                       store.schedule_path, "--captures", os.path.join(store.root, "captures")],
                                      capture_output=True, text=True)
                self.assertEqual((proc.returncode, proc.stdout.strip()), (3, ""))
        # The agent's own outcomes never cancel: a scope violation alone (a valid run under the mode), a valid run.
        scope = "immutable files changed or missing"
        max_turns = [{"type": "system", "subtype": "init"},
                     {"type": "assistant", "message": {"model": "m", "content": []}},
                     {"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 200}]
        success = [{"type": "system", "subtype": "init"},
                   {"type": "assistant", "message": {"model": "m", "content": []}},
                   {"type": "result", "subtype": "success", "is_error": False, "num_turns": 3}]
        for name, status, transcript in (("a scope violation", {"scope_violation": True, "outcome_reasons": [scope]},
                                          None),
                                         ("a valid run", None, None),
                                         ("a clean success result", None, success),
                                         ("the turn limit (an outcome the CLI marks is_error)", None, max_turns)):
            with self.subTest(case=name):
                store, sub, run = self.store_run(status, transcript)
                self.assertEqual(d.after_run(0, store.cap(run), run["run_id"], run["task"], run["group"],
                                             False)["action"], "continue")


if __name__ == "__main__":
    unittest.main()
