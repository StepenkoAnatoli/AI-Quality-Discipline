"""Regression tests for A6.12 (STAGE1-RECORD.md section 12): GPT's review of 654f144 (round 5). Finding 1: a STOP file
written after the block runner decided can never change a block's closing (the runner records each decision in the
run's capture, and the closing follows from the recorded decisions). Finding 2: a STOP cut whose cause no run
establishes is classed unknown. Choice 9: only the command line produces an official Stage 1 record. Offline: no
model, no network."""
import json
import os
import shutil
import subprocess
import sys
import unittest

LIVE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.abspath(os.path.join(LIVE, "..", "..", "phase-3.2", "harness"))
sys.path.insert(0, LIVE)
sys.path.insert(0, HARNESS)
import a6_fixtures as fx  # noqa: E402
import analyze  # noqa: E402
import schedule  # noqa: E402
import stage1_dispatch as d  # noqa: E402
import stage1_inputs as si  # noqa: E402
import stage1_record as s1  # noqa: E402
import test_stage1_a610 as a610  # noqa: E402  (its fixtures; its tests are not re-run from here)
import test_stage1_dispatch as td  # noqa: E402
import test_stage1_schedule as ts  # noqa: E402

KILLED, TIMEOUT_REASON = a610.ExactClosingTests.KILLED, a610.ExactClosingTests.TIMEOUT_REASON
LATE_STOP = "the runner recorded `continue` for every run of the block"
CLEAN = {"action": "continue", "block_event": None, "block_cause": None, "stop_cause": None}


def cli(*args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env)


def stopped(stop_cause):
    return {"action": "stop", "block_event": "stopped", "block_cause": "stop", "stop_cause": stop_cause}


class Stage(a610.Base):
    """A whole Stage 1 store and one store per block. Block A's runs are captured as `shape` gives them, each with the
    decision record the block runner writes (unless the test says otherwise); every other block ran cleanly."""

    def setUp(self):
        super().setUp()
        self.a = self.paired[0]
        self.runs = sorted(self.blocks[self.a], key=lambda r: r["order"])
        self.scores = self.path("scores")
        os.makedirs(self.scores)
        self.whole = ts.Stage1Store(self.tmp, "whole", self.sched, self.scores)
        self.stores = {b: ts.Stage1Store(self.tmp, f"b-{b}", schedule.make_block_schedule(self.sched, b), self.scores)
                       for b in self.order}

    def each(self):
        return (self.whole, self.stores[self.a])

    def decide(self, run, code=0, stop=False):
        """The runner's decision for `run` in both stores, recorded in its capture (stage1_dispatch.record_decision)."""
        out = []
        for store in self.each():
            path = os.path.join(store.cap(run), d.DECISION_RECORD)
            if os.path.exists(path):
                os.remove(path)
            out.append(d.record_decision(code, store.cap(run), run["run_id"], run["task"], run["group"], stop))
        self.assertEqual(out[0], out[1])
        return out[0]

    def drop(self, run):
        for store in self.each():
            if os.path.isdir(store.cap(run)):
                shutil.rmtree(store.cap(run))

    def write_record(self, run, text):
        for store in self.each():
            with open(os.path.join(store.cap(run), d.DECISION_RECORD), "w") as h:
                h.write(text)

    def stop_file(self, present=True):
        for store in self.each():
            path = os.path.join(store.root, "sealed", "STOP")
            if present:
                with open(path, "w") as h:
                    h.write("STOP written by the operator\n")
            elif os.path.exists(path):
                os.remove(path)

    def steps(self, closing):
        """Block A closed as `closing` gives it ("completed", or a decision that stops it); every other block ran."""
        a = self.a
        if closing == "completed":
            head = td.ran(a)
        elif closing["block_event"] == "stopped":
            head = [("started", a, None, None), ("stop", None, closing["stop_cause"], None),
                    ("stopped", a, "stop", None), ("stop_cleared", None, None, "reviewed")]
        else:
            cause = closing["block_cause"]
            head = [("started", a, None, None), ("stop", None, cause, None), ("cancelled", a, cause, None),
                    ("stop_cleared", None, None, td.COOL if cause in schedule.RESOURCE_CAUSES else "reviewed")]
        return [s for x in self.order for s in (head if x == a else td.ran(x))]  # in the sealed order

    def readers(self, steps):
        """{reader: None, or its refusal}, in-process: analyze.py on the whole store, the Stage 1 record built from it
        (stage1_inputs.build, then resolve), and merge of the per-block stores."""
        log = self.log(steps)
        listing = fx.listing(log)
        for store in self.stores.values():
            with open(os.path.join(store.root, "sealed", schedule.BLOCK_LOG_NAME), "wb") as h:
                h.write(self.log_bytes)
        out = {}

        def ask(name, fn):
            try:
                fn()
                out[name] = None
            except (ValueError, analyze.AnalysisError) as exc:
                out[name] = str(exc)
        ask("analyze", lambda: analyze.resolve_slots(self.sched, os.path.join(self.whole.root, "captures"),
                                                     self.scores, log, {}, listing))
        ask("record", lambda: self.record(log))
        ask("merge", lambda: d.merge(schedule.schedule_bytes(self.sched), self.log_bytes,
                                     [s.root for s in self.stores.values()],
                                     self.path(f"merged-{len(os.listdir(self.tmp))}"), {}, deployments=listing))
        return out

    def record(self, log, store=None):
        store = store or self.whole
        listing = fx.listing(log)
        return s1.resolve(self.sched, si.build([(store.results(), store.root)], self.scores),
                          d.block_events(log, self.sched, {}, listing), block_log=log, deployments=listing)

    def command_lines(self, steps):
        """{command: (exit code, output)}: stage1_record.py from the per-block stores, merge of them, and analyze.py on
        the whole store."""
        log = self.log(steps)
        for store in self.stores.values():
            with open(os.path.join(store.root, "sealed", schedule.BLOCK_LOG_NAME), "wb") as h:
                h.write(self.log_bytes)
        n = len(os.listdir(self.tmp))
        p = {name: self.path(f"{name}-{n}") for name in ("log", "sched", "deps", "blocks", "ev", "out")}
        os.makedirs(p["out"])
        with open(p["log"], "wb") as h:
            h.write(self.log_bytes)
        with open(p["sched"], "wb") as h:
            h.write(schedule.schedule_bytes(self.sched))
        for name, value in (("deps", fx.listing(log)), ("ev", {}),
                            ("blocks", d.block_events(log, self.sched, {}, fx.listing(log)))):
            with open(p[name], "w") as h:
                json.dump(value, h)
        common = ["--block-log", p["log"], "--deployments", p["deps"], "--outage-evidence", p["ev"]]
        runs = {
            "stage1_record.py": (os.path.join(LIVE, "stage1_record.py"), "--schedule", p["sched"],
                                 *[x for s in self.stores.values() for x in ("--dispatch", s.results(), s.root)],
                                 "--scores", self.scores, "--blocks", p["blocks"], *common, "--out",
                                 os.path.join(p["out"], "rec.json")),
            "merge": (os.path.join(LIVE, "stage1_dispatch.py"), "merge", "--schedule", p["sched"], "--log", p["log"],
                      "--deployments", p["deps"], "--out", os.path.join(p["out"], "merged"),
                      *[x for s in self.stores.values() for x in ("--store", s.root)]),
            "analyze.py": (os.path.join(HARNESS, "analyze.py"), "--schedule", p["sched"], "--captures",
                           os.path.join(self.whole.root, "captures"), "--scores", self.scores, "--allow-incomplete",
                           *common, "--out", os.path.join(p["out"], "report.json")),
        }
        out = {}
        for name, args in runs.items():
            proc = cli(*args)
            out[name] = (proc.returncode, proc.stdout + proc.stderr)
        self.out_dir = p["out"]
        return out


class LateStopTests(Stage):
    """Finding 1 (GPT's regression): a paired block whose two runs finished cleanly, the runner deciding `continue`
    after each with no STOP file; the operator then creates sealed/STOP, and the results record's stop_file is true.
    A6.11 read the STOP file as one the runner might have seen and accepted a STOP cut after the two runs (both runs out
    of the counts, the burden up by two). Now the closing follows from the runner's recorded decisions: the block stays
    completed, in every reader, in-process and on the command lines."""

    def setUp(self):
        super().setUp()
        for run in self.runs:
            self.assertEqual(self.decide(run, 0, False), CLEAN)

    def test_a_stop_file_written_after_the_runner_decided_never_changes_the_closing(self):
        honest = self.steps("completed")
        self.assertEqual(self.readers(honest), {"analyze": None, "record": None, "merge": None})
        self.stop_file()  # the operator's STOP, after both decisions
        for store in self.each():
            with open(store.results()) as h:
                self.assertIs(json.load(h)["stop_file"], True)  # the results record says what the store holds
        self.assertEqual(self.readers(honest), {"analyze": None, "record": None, "merge": None})
        rec = self.record(self.log(honest))
        self.assertEqual(rec["blocks"][self.a], "resolved")
        self.assertEqual(rec["summary"]["infrastructure_invalid_attempts"], 0)
        for cut in (stopped("launcher_error"), stopped("operator")):
            with self.subTest(closing=cut["stop_cause"]):
                answers = self.readers(self.steps(cut))
                for reader, answer in answers.items():
                    with self.subTest(reader=reader):
                        self.assertIn(LATE_STOP, answer or "")
                for command, (code, output) in self.command_lines(self.steps(cut)).items():
                    with self.subTest(command=command):
                        self.assertNotEqual(code, 0, output[-400:])
                        self.assertIn(LATE_STOP, output)
                        self.assertNotIn("Traceback", output)
                        self.assertEqual(os.listdir(self.out_dir), [])
        for command, (code, output) in self.command_lines(honest).items():
            with self.subTest(command=command, closing="completed"):
                self.assertEqual(code, 0, output[-400:])


class HonestStopTests(Stage):
    """An honest STOP the runner saw when it decided still stops the block: after a clean first run with the STOP
    file present, after_run gives `stopped` under a launcher_error STOP, the runner records it, and every reader
    accepts that closing, its class established (launcher_infrastructure)."""

    def test_a_stop_present_when_the_runner_decided_still_stops_the_block(self):
        self.stop_file()
        decision = self.decide(self.runs[0], 0, True)
        self.assertEqual(decision, stopped("launcher_error"))
        self.drop(self.runs[1])  # the block stopped: its next run never started
        steps = self.steps(decision)
        self.assertEqual(self.readers(steps), {"analyze": None, "record": None, "merge": None})
        s = self.record(self.log(steps))["summary"]
        self.assertEqual(s["infrastructure_invalid_by_class"],
                         {"launcher_infrastructure": {"control": 1, "treatment": 1}})
        # The runner's decision with another STOP file than the one it saw is refused, as an operator's STOP is.
        for closing in ("completed", stopped("operator")):
            with self.subTest(closing=closing):
                answers = self.readers(self.steps(closing))
                self.assertEqual([k for k, v in answers.items() if v is None], [], answers)


class DecisionRecordCheckTests(Stage):
    """Each reader checks the runner's decision record against the capture it is in: its exit must be one the launcher
    leaves with that capture, its decision after_run's for that exit, capture and STOP file, and a STOP file it says
    the runner saw must be in the store. A record that fails is refused, never read."""

    def setUp(self):
        super().setUp()
        first = self.runs[0]
        for store in self.each():  # killed by the timeout while still retrying: after_run cancels with timeout
            store.native(first, status={"valid": False, "invalid_reasons": [TIMEOUT_REASON], "timed_out": True})
            fx.ended_on(store.cap(first), KILLED)
        self.drop(self.runs[1])
        self.decision = self.decide(first, 1, False)
        self.assertEqual(self.decision["block_cause"], "timeout")
        self.honest = self.steps(self.decision)
        self.assertEqual(self.readers(self.honest), {"analyze": None, "record": None, "merge": None})

    def record_text(self, **change):
        good = {"kind": d.DECISION_KIND, "schema_version": d.DECISION_SCHEMA, "run_id": self.runs[0]["run_id"],
                "exit_code": 1, "stop_file_present": False, "decision": self.decision}
        good.update(change)
        return json.dumps(good)

    def test_a_record_that_contradicts_its_capture_is_refused(self):
        cases = {
            "a decision after_run never gives here": (self.record_text(decision=CLEAN), "not after_run's decision"),
            "an exit the capture cannot come from": (self.record_text(exit_code=21), "names exit 21"),
            "a boolean exit": (self.record_text(exit_code=True), "malformed"),
            "another run": (self.record_text(run_id=self.runs[1]["run_id"]), "malformed or names another run"),
            "another kind": (self.record_text(kind="aqd-phase-3.3-stage1-record"), "malformed"),
            "a decision of the wrong shape": (self.record_text(decision={"action": "stop"}), "malformed"),
            "a repeated key": (self.record_text()[:-1] + ', "exit_code": 1}', "unreadable"),
            "not JSON": ("{", "unreadable"),
            "a STOP file the store does not hold": (
                self.record_text(stop_file_present=True,
                                 decision=d.after_run(1, self.whole.cap(self.runs[0]), self.runs[0]["run_id"],
                                                      self.runs[0]["task"], self.runs[0]["group"], True)),
                "STOP file existed when it decided"),
        }
        for name, (text, why) in cases.items():
            with self.subTest(case=name):
                self.write_record(self.runs[0], text)
                for reader, answer in self.readers(self.honest).items():
                    with self.subTest(reader=reader):
                        self.assertRegex(answer or "", why)

    def test_a_sandbox_failure_is_recorded_with_the_launchers_exit_22(self):
        # The launcher exits 22, never 0 or 1, when the Bash sandbox could not start: an exit 0 record for that capture
        # is refused even though after_run gives the same decision on it.
        first = self.runs[0]
        for store in self.each():
            store.native(first)
            with open(os.path.join(store.cap(first), "export-checks.json"), "w") as h:
                json.dump({"group": first["group"], "sandbox_failures": 1, "tool_counts": {}}, h)
        self.assertEqual(d.possible_exits(self.whole.cap(first)), (22,))
        self.stop_file()  # the launcher's own STOP on exit 22
        decision = self.decide(first, 22, True)
        self.assertEqual(decision["block_cause"], "sandbox_failure")
        steps = self.steps(decision)
        self.assertEqual(self.readers(steps), {"analyze": None, "record": None, "merge": None})
        self.write_record(first, json.dumps({"kind": d.DECISION_KIND, "schema_version": 1, "run_id": first["run_id"],
                                             "exit_code": 0, "stop_file_present": False, "decision": decision}))
        for reader, answer in self.readers(steps).items():
            with self.subTest(reader=reader):
                self.assertRegex(answer or "", "names exit 0")

    def test_the_writer_records_once_and_only_where_a_capture_exists(self):
        run = self.runs[0]
        with open(os.path.join(self.whole.cap(run), d.DECISION_RECORD)) as h:
            record = json.load(h)
        self.assertEqual(record, {"kind": d.DECISION_KIND, "schema_version": 1, "run_id": run["run_id"], "exit_code": 1,
                                  "stop_file_present": False, "decision": self.decision})
        with self.assertRaisesRegex(d.DispatchError, "already decided"):
            d.record_decision(1, self.whole.cap(run), run["run_id"], run["task"], run["group"], False)
        missing = self.path("never-created")
        self.assertEqual(d.record_decision(2, missing, run["run_id"], run["task"], run["group"], False),
                         stopped("launcher_refused"))
        self.assertFalse(os.path.exists(missing))
        # The command the workflow calls writes it too.
        later = self.runs[1]
        self.whole.native(later)
        proc = cli(os.path.join(LIVE, "stage1_dispatch.py"), "after-run", "--exit", "0", "--capture",
                   self.whole.cap(later), "--run-id", later["run_id"], "--task", later["task"], "--group",
                   later["group"], "--stop-file", self.path("no-such-stop"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), CLEAN)
        self.assertEqual(d.recorded_decision(self.whole.cap(later), later), CLEAN)


class MissingDecisionRecordTests(Stage):
    """A capture without the runner's decision record (the job lost before the runner decided) is ambiguous: it allows
    only the closings after_run gives on the exits that leave it without a STOP file, which establish their cause, or
    an interruption when the capture cannot tell why the block stopped (it shows a clean run or a missing record),
    whose STOP is then classed unknown. A STOP-file-based closing is never read from it."""

    def classes(self, steps):
        return self.record(self.log(steps))["summary"]["infrastructure_invalid_by_class"]

    def test_a_capture_that_proves_its_cause_allows_only_that_closing(self):
        first = self.runs[0]
        for store in self.each():
            store.native(first, status={"valid": False, "invalid_reasons": [TIMEOUT_REASON], "timed_out": True})
            fx.ended_on(store.cap(first), KILLED)
        self.drop(self.runs[1])
        timeout = {"action": "stop", "block_event": "cancelled", "block_cause": "timeout", "stop_cause": "timeout"}
        self.assertEqual(self.readers(self.steps(timeout)), {"analyze": None, "record": None, "merge": None})
        self.assertEqual(self.classes(self.steps(timeout)), {"interruption": {"control": 1, "treatment": 1}})
        for cut in (stopped("launcher_error"), stopped("operator")):  # A6.11 accepted the first with a STOP file
            with self.subTest(closing=cut["stop_cause"]):
                self.stop_file()
                answers = self.readers(self.steps(cut))
                self.assertEqual([k for k, v in answers.items() if v is None], [], answers)

    def test_a_capture_that_cannot_tell_allows_an_interruption_of_unknown_class(self):
        # The last run's record is missing (the job lost after its launcher ended): a STOP cut after it stands, classed
        # unknown, whatever STOP the log names; the block's completion stands too.
        self.decide(self.runs[0], 0, False)  # the second run has no record
        self.assertIsNone(d.recorded_decision(self.whole.cap(self.runs[1]), self.runs[1]))
        self.assertEqual(self.readers(self.steps("completed")), {"analyze": None, "record": None, "merge": None})
        for cut in ("launcher_error", "operator"):
            with self.subTest(closing=cut):
                steps = self.steps(stopped(cut))
                self.assertEqual(self.readers(steps), {"analyze": None, "record": None, "merge": None})
                self.assertEqual(self.classes(steps), {"unknown": {"control": 1, "treatment": 1}})


class UnknownClassTests(Stage):
    """Finding 2: with no capture, any interruption was accepted and the STOP cause the log names decided the class
    (`operator` or, changed to launcher_error, `launcher_infrastructure`). It is now unknown, whatever the log names,
    in the record's attempts and its summary (analyze.py reports no class)."""

    def test_an_interruption_no_capture_establishes_is_classed_unknown(self):
        self.drop(self.runs[0])
        self.drop(self.runs[1])
        for cut in ("operator", "launcher_error", "isolation_failure"):
            with self.subTest(stop=cut):
                steps = self.steps(stopped(cut))
                self.assertEqual(self.readers(steps), {"analyze": None, "record": None, "merge": None})
                rec = self.record(self.log(steps))
                self.assertEqual(rec["summary"]["infrastructure_invalid_by_class"],
                                 {"unknown": {"control": 1, "treatment": 1}})
                self.assertEqual({a["stop_cause"] for a in rec["attempts"] if a["block"] == self.a}, {"unknown"})
        codes = self.command_lines(self.steps(stopped("operator")))
        self.assertEqual(codes["stage1_record.py"][0], 0, codes["stage1_record.py"][1][-400:])
        with open(os.path.join(self.out_dir, "rec.json")) as h:
            summary = json.load(h)["summary"]
        self.assertEqual(summary["infrastructure_invalid_by_class"], {"unknown": {"control": 1, "treatment": 1}})


class OfficialRecordTests(Stage):
    """Choice 9: resolve() trusts the attempts it is handed, so it is not authoritative. Its output says
    "attempts_source": "in_process"; only the command line, which builds the attempts from the stores, writes
    "stores", and official_stage1_record accepts only that, under this contract."""

    def test_only_the_command_line_from_the_stores_writes_an_official_record(self):
        for run in self.runs:
            self.decide(run, 0, False)
        steps = self.steps("completed")
        rec = self.record(self.log(steps))
        self.assertEqual(rec["attempts_source"], "in_process")
        self.assertFalse(s1.official_stage1_record(rec))
        codes = self.command_lines(steps)
        self.assertEqual(codes["stage1_record.py"][0], 0, codes["stage1_record.py"][1][-400:])
        with open(os.path.join(self.out_dir, "rec.json")) as h:
            official = json.load(h)
        self.assertEqual(official["attempts_source"], "stores")
        self.assertTrue(s1.official_stage1_record(official))
        self.assertEqual(official["contract"], "STAGE1-RECORD.md v7")
        for change in ({"attempts_source": "attempts_file"}, {"contract": "STAGE1-RECORD.md v6"}):
            with self.subTest(change=change):
                self.assertFalse(s1.official_stage1_record(dict(official, **change)))
        self.assertIn("NOT AUTHORITATIVE", s1.resolve.__doc__)


if __name__ == "__main__":
    unittest.main()
