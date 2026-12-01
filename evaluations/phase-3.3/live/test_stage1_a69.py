"""Regression tests for A6.9 (STAGE1-RECORD.md section 12): the fixes from the independent review of 6932857 (B1 to
B8) and the external review of the same head (G2 to G8), one class per finding. Offline: no model, no network; the
status-page incidents are synthetic (a6_fixtures.py)."""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

LIVE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.abspath(os.path.join(LIVE, "..", "..", "phase-3.2", "harness"))
sys.path.insert(0, LIVE)
sys.path.insert(0, HARNESS)
import a6_fixtures as fx  # noqa: E402
import outage_evidence as oe  # noqa: E402
import schedule  # noqa: E402
import stage1_dispatch as d  # noqa: E402
import stage1_record as s1  # noqa: E402
import test_stage1_dispatch as td  # noqa: E402  (its fixtures; its tests are not re-run from here)
import test_stage1_record as tr  # noqa: E402
import test_stage1_schedule as ts  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.sched = ts.stage1()
        self.blocks = ts.blocks_of(self.sched)
        self.order = list(self.blocks)
        self.paired = [b for b in self.order if self.blocks[b][0]["kind"] == "paired"]
        self.calib = [b for b in self.order if self.blocks[b][0]["kind"] == "calibration"]

    def path(self, name):
        return os.path.join(self.tmp, name)

    def write(self, steps, sched=None, name=None):
        return td.write_log(self.path(name or f"log-{len(os.listdir(self.tmp))}"), sched or self.sched, steps)

    def log(self, steps, sched=None):
        return schedule.parse_block_log(self.write(steps, sched))

    def control(self, block):
        return next(r for r in self.blocks[block] if r["group"] == "control")

    def treatment(self, block):
        return next(r for r in self.blocks[block] if r["group"] == "treatment")

    def cli(self, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env)

    def dump(self, name, value):
        path = self.path(name)
        with open(path, "w") as h:
            h.write(value) if isinstance(value, str) else json.dump(value, h)
        return path


class B6OneEvidenceReaderTests(Base):
    """B6: every reader of outage evidence uses the one reader that refuses a repeated key (never last-wins), and an
    over-long integer or deep nesting in the raw incident JSON is unreadable (exit 2), never a parser crash."""

    def test_replace_block_refuses_a_repeated_key(self):
        b = self.order[0]
        log_path = self.path("block-log.jsonl")
        td.write_log(log_path, self.sched, [("started", b, None, None), ("stop", None, "external_outage", None),
                                            ("cancelled", b, "external_outage", None)])
        good = fx.for_attempt(schedule.load_block_log(log_path), b, run_id=self.control(b)["run_id"])
        twice = json.dumps(good).replace('"run_id": ', '"run_id": "r-ffffffffff", "run_id": ', 1)
        sched_path = self.dump("schedule.json", json.dumps(self.sched, indent=2) + "\n")
        proc = self.cli(os.path.join(HARNESS, "schedule.py"), "replace-block", "--schedule", sched_path, "--block", b,
                        "--reason", "outage", "--block-log", log_path, "--outage-evidence", self.dump("ev.json", twice))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("repeated", proc.stderr)
        with open(sched_path) as h:
            self.assertEqual(json.load(h), self.sched)  # nothing appended

    def test_the_block_keyed_evidence_file_is_read_by_the_one_reader(self):
        twice = self.dump("ev.json", '{"B01": {"block": "B01"}, "B01": {"block": "B01"}}')
        steps = [s for b in self.order for s in td.ran(b)]
        log_path = self.path("final.jsonl")
        td.write_log(log_path, self.sched, steps)
        sched_path = self.dump("schedule.json", schedule.schedule_bytes(self.sched).decode())
        proc = self.cli(os.path.join(LIVE, "stage1_dispatch.py"), "block-events", "--log", log_path, "--schedule",
                        sched_path, "--out", self.path("events.json"), "--outage-evidence", twice)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("repeated", proc.stderr)
        self.assertFalse(os.path.exists(self.path("events.json")))
        empty = self.dump("empty.json", {})
        proc = self.cli(os.path.join(LIVE, "stage1_record.py"), "--schedule", sched_path, "--attempts", empty,
                        "--blocks", empty, "--block-log", log_path, "--outage-evidence", twice, "--out",
                        self.path("rec.json"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("repeated", proc.stderr)
        proc = self.cli(os.path.join(HARNESS, "analyze.py"), "--schedule", sched_path, "--captures",
                        self.path("none"), "--scores", self.path("none"), "--out", self.path("report.json"),
                        "--block-log", log_path, "--outage-evidence", twice)
        self.assertEqual(proc.returncode, 3)
        self.assertIn("repeated", proc.stdout)
        with self.assertRaisesRegex(oe.EvidenceUnreadable, "repeated"):
            oe.load(twice)

    def test_a_huge_integer_or_deep_nesting_in_the_raw_json_is_unreadable(self):
        b = self.order[0]
        log_path = self.path("block-log.jsonl")
        td.write_log(log_path, self.sched, [("started", b, None, None), ("stop", None, "external_outage", None),
                                            ("cancelled", b, "external_outage", None)])
        good = fx.for_attempt(schedule.load_block_log(log_path), b, run_id=self.control(b)["run_id"])
        raw = json.loads(good["incident"]["raw_json"])
        for name, text in (("a huge integer", json.dumps(raw)[:-1] + ', "n": ' + "9" * 5000 + "}"),
                           ("deep nesting", json.dumps(raw)[:-1] + ', "n": ' + "[" * 100000 + "]" * 100000 + "}"),
                           ("NaN", json.dumps(raw)[:-1] + ', "n": NaN}')):
            with self.subTest(case=name):
                record = copy.deepcopy(good)
                record["incident"]["raw_json"] = text
                proc = self.cli(os.path.join(HARNESS, "outage_evidence.py"), "verify", "--evidence",
                                self.dump("ev.json", record), "--block-log", log_path, "--block", b)
                self.assertEqual((proc.returncode, proc.stderr), (2, ""))
                self.assertIn("unreadable", proc.stdout)
                with self.assertRaises(oe.EvidenceUnreadable):
                    oe.verify(record, b, schedule.block_attempt(schedule.load_block_log(log_path), b))


if __name__ == "__main__":
    unittest.main()
