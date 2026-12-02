"""Regression tests for A6.11 (STAGE1-RECORD.md section 12): the fixes from the independent review of e0d6b6b
(breaker 5, findings 1 to 8 and its notes) and the owner's decision of 2026-12-02 on timeouts, one class per finding.
Offline: no model, no network; the status-page incidents are synthetic (a6_fixtures.py)."""
import copy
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
import outage_evidence as oe  # noqa: E402
import schedule  # noqa: E402
import stage1_dispatch as d  # noqa: E402
import stage1_inputs as si  # noqa: E402
import stage1_record as s1  # noqa: E402
import test_stage1_a610 as a610  # noqa: E402  (its fixtures; its tests are not re-run from here)
import test_stage1_a69 as a69  # noqa: E402  (its fixtures, likewise)
import test_stage1_dispatch as td  # noqa: E402
import test_stage1_schedule as ts  # noqa: E402

TURN, ERROR_END, retry = a610.TURN, a610.ERROR_END, a610.retry


def cli(*args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env)


class TimeoutsStayScoredTests(a610.Base):
    """The owner's decision of 2026-12-02: "No, timeouts stay scored (Recommended)". The rule that any limit in the
    session makes it a resource constraint (A6.10) covers sessions that ended on an error; a session the timeout killed
    keeps A6.9's rules (the breaker's m11 case, now the intended behaviour)."""

    def test_a_killed_session_keeps_a69s_rules(self):
        cases = (
            ((TURN, retry("rate_limit"), TURN), None),  # m11: an earlier recovered limit, no trailing retry: scored
            ((TURN, retry("rate_limit"), TURN, retry("overloaded")), "timeout"),  # still retrying: an interruption
            ((TURN, retry("overloaded"), retry("rate_limit")), "rate_limit"),  # trailing retries that are limits
            ((TURN, retry("usage limit reached")), "usage_limit"),
            ((TURN,), None))  # a plain timeout: a scored outcome
        for events, cause in cases:
            with self.subTest(events=[e.get("error") or e["type"] for e in events]):
                self.assertEqual(d.classify_session(self.transcript(*events)), cause)

    def test_a_session_that_ended_on_an_error_still_counts_any_limit(self):
        self.assertEqual(d.classify_session(self.transcript(TURN, retry("rate_limit"), TURN, retry("overloaded"),
                                                            ERROR_END)), "rate_limit")


class TypeStrictTests(a610.Base):
    """F1 (blocking): stage1_inputs.py and the resolver compared a results entry with its rebuild by ==, where
    1 == True and 0 == False, while the resolver reads `recorded is not True`, `arm_matches is not True` and a control's
    `loaded is not False`; so `"recorded": 1`, `"arm_matches": 1` or a control's `"loaded": 0` set an honest block
    aside while analyze.py counted it. Every value rebuilt or recorded is now compared type-strictly
    (outage_evidence.same: canonical JSON)."""

    def test_an_int_for_a_bool_is_refused_before_resolution(self):
        log, store, scores = a610.ResultsEntryIsItsCaptureTests.whole_stage(self)
        honest = si.build([(store.results(), store.root)], scores)
        b = self.paired[0]
        control = next(r["run_id"] for r in self.blocks[b] if r["group"] == "control")
        self.assertIs(honest[control]["results"]["loaded"], False)
        for field, value in (("recorded", 1), ("arm_matches", 1), ("loaded", 0)):
            with self.subTest(field=field):
                with self.assertRaisesRegex(s1.ContractError, "is not what its capture gives"):
                    si.build([(a610.edited(store.results(), control, **{field: value}), store.root)], scores)
        # The resolver's own check is type-strict too: a capture_record of True against results 1.
        events = d.block_events(log, self.sched, {}, fx.listing(log))
        bad = copy.deepcopy(honest)
        bad[control]["results"]["recorded"] = 1
        with self.assertRaisesRegex(s1.ContractError, "is not what its capture gives"):
            s1.resolve(self.sched, bad, events, block_log=log, deployments=fx.listing(log))

    def test_the_audit_the_claim_and_the_deployment_id_are_compared_type_strictly(self):
        self.assertTrue(oe.same({"a": 1, "b": [True]}, {"b": [True], "a": 1}))
        for a, b in ((1, True), (0, False), (529, 529.0), (None, False)):
            with self.subTest(pair=(a, b)):
                self.assertFalse(oe.same(a, b))
        facts = fx.claim()
        claim = copy.deepcopy(facts)
        claim["terminal_error"]["http_status"] = 529.0
        self.assertRegex(oe.claim_problem({"run_id": "r-x", "cited_run": claim}, facts) or "", "terminal_error")
        # A not_started block's dispatch record naming deployment True, where the listing holds deployment 1.
        first = self.order[0]
        log = self.log(td.skipped(first) + [s for x in self.order[1:] for s in td.ran(x)])
        ev = {first: fx.no_incident(log, first)}
        listing = fx.listing(log)
        dep = next(x for x in listing if x["environment"] == "aqd-stage1-" + first)
        ev[first]["dispatch"]["deployment_id"] = True
        dep["id"] = 1
        with self.assertRaisesRegex(schedule.BlockLogError, "not its deployment in the listing"):
            schedule.check_deployments(log, self.sched, listing, ev)


OVERFLOW = "9999-12-31T23:59:59-01:00"  # an ISO 8601 time with no UTC instant


class EscapingExceptionsTests(td.PerBlockStoreBase):
    """F6: a lone surrogate in the raw incident (UnicodeEncodeError when hashed), a status-page or deployment time with
    no UTC instant (OverflowError) escaped as tracebacks, and verify exited 1, its NOT ELIGIBLE code. Now the one reader
    refuses text not encodable as UTF-8, an out-of-range time is unreadable, and every command refuses with its own
    code (verify 2, replace-block 1, block-events 1, merge 1, stage1_record.py 2, analyze.py 3), never a traceback."""

    bad = a610.UnreadableEvidenceRefusesTests.bad
    files = a610.UnreadableEvidenceRefusesTests.files
    command_lines = a610.UnreadableEvidenceRefusesTests.command_lines
    merged = a610.UnreadableEvidenceRefusesTests.merged
    REFUSED = {"verify": 2, "replace-block": 1, "block-events": 1, "merge": 1, "stage1_record.py": 2, "analyze.py": 3}

    def inputs(self):
        raw = json.loads(fx.for_attempt(self.log, self.calib)["incident"]["raw_json"])
        surrogate = json.dumps(raw)[:-2] + ', "name2": "\ud800"}}'
        raw["incident"]["started_at"] = OVERFLOW
        return {"a lone surrogate in the raw incident": surrogate, "an incident start with no UTC instant": json.dumps(raw)}

    def test_every_command_refuses_with_its_own_code(self):
        for name, raw in self.inputs().items():
            ev = self.bad(raw)
            p = self.files(json.dumps(ev))
            p["single"] = self.path(f"single-{len(os.listdir(self.tmp))}.json")
            with open(p["single"], "w") as h:
                h.write(json.dumps(ev[self.calib]))
            for command, (code, output) in self.command_lines(p).items():
                with self.subTest(input=name, command=command):
                    self.assertEqual(code, self.REFUSED[command], output[-300:])
                    self.assertNotIn("Traceback", output)
                    self.assertRegex(output, "unreadable")
        # A deployment created_at with no UTC instant: every reader of the listing refuses it.
        listing = fx.listing(self.log)
        for dep in listing:
            if dep["environment"] == "aqd-stage1-" + self.calib:
                dep["created_at"] = OVERFLOW
        p = self.files(json.dumps(self.evidence))
        with open(p["deps"], "w") as h:
            json.dump(listing, h)
        p["single"] = p["ev"]
        for command, (code, output) in self.command_lines(p).items():
            if command in ("verify", "replace-block"):
                continue  # they do not read the listing
            with self.subTest(input="a deployment created_at with no UTC instant", command=command):
                self.assertEqual(code, self.REFUSED[command], output[-300:])
                self.assertNotIn("Traceback", output)
        with self.assertRaisesRegex(schedule.BlockLogError, "not its deployment in the listing"):
            schedule.final_block_states(self.log, self.sched, self.evidence, listing)
        approval = td.filled(d.build_approval(self.sched, td.pins(), td.fake_delivery()))
        last = list(ts.blocks_of(self.sched))[-1]
        reasons = d.check_dispatch(last, approval, self.sched, self.log_bytes.split(b"\n", 1)[0] + b"\n",
                                   self.log_bytes, listing, outage_evidence=self.evidence)
        self.assertTrue(any("not its deployment in the listing" in r for r in reasons), reasons)
        with self.assertRaisesRegex(analyze.AnalysisError, "not its deployment in the listing"):
            analyze.resolve_slots(self.sched, os.path.join(self.merged(), "captures"), self.scores, self.log,
                                  self.evidence, listing)


class TruncatedRecordTests(a610.Base):
    """F5: a run-status.json cut short (the runner killed while writing it): after_run cancels the block with
    missing_record, and the resolver and merge read the run as no record, but analyze.py refused the analysis as
    malformed JSON. analyze.py now reads it as results_record.py does (no record), so all three agree."""

    closing = a610.ExactClosingTests.closing
    readers = a610.ExactClosingTests.readers
    assert_accepted = a610.ExactClosingTests.assert_accepted

    @staticmethod
    def truncated(store, run):
        path = os.path.join(store.cap(run), "run-status.json")
        with open(path, "rb") as h:
            data = h.read()
        with open(path, "wb") as h:
            h.write(data[: len(data) // 2])

    def test_every_reader_accepts_the_runners_log_and_sets_the_block_aside(self):
        a = self.order[0]
        first = self.blocks[a][0]
        holder = {}

        def decide(store, run):
            self.truncated(store, run)
            holder["decision"] = d.after_run(1, store.cap(run), run["run_id"], run["task"], run["group"], False)
        self.readers(self.closing("operator", "stopped"), decide)
        self.assertEqual(holder["decision"]["block_cause"], "missing_record")
        steps = self.closing("missing_record", "cancelled", "missing_record")
        self.assert_accepted(self.readers(steps, self.truncated))
        # Both readers set the block aside: the run has no record.
        log = self.log(steps)
        scores = self.path("scores-t")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, "trunc", self.sched, scores, skip={r["run_id"] for r in self.blocks[a][1:]})
        self.truncated(store, first)
        rows, problems = analyze.resolve_slots(self.sched, os.path.join(store.root, "captures"), scores, log, {},
                                               fx.listing(log))
        self.assertFalse([r for r in rows if r["run_id"] in {x["run_id"] for x in self.blocks[a]}])
        rec = s1.resolve(self.sched, si.build([(store.results(), store.root)], scores),
                         d.block_events(log, self.sched, {}, fx.listing(log)), block_log=log,
                         deployments=fx.listing(log))
        self.assertEqual(rec["blocks"][a], "infrastructure_invalid")


class OneRunRecordCheckTests(a610.Base):
    """F7: run-record.json was checked two ways: analyze.py compared the timeout with != 2700 (2700.0 passed) and
    checked the run's identity fields; the Stage 1 record required the integer and never checked identity. Both now
    apply run_status.scheduled_run_record_problem: the identity fields (type-strict) and exactly the integer 2700."""

    def test_both_readers_refuse_what_either_refused(self):
        for name, change, text in (("timeout_seconds 2700.0", {"timeout_seconds": 2700.0}, "pre-registered 2700"),
                                   ("timeout_seconds true", {"timeout_seconds": True}, "pre-registered 2700"),
                                   ("another model", {"model": "anthropic/other-model#high"}, "model .* differs"),
                                   ("another task", {"task": "H9"}, "task .* differs")):
            with self.subTest(case=name):
                log, store, scores = a610.ResultsEntryIsItsCaptureTests.whole_stage(self)
                run = self.blocks[self.paired[0]][0]
                path = os.path.join(store.cap(run), "run-record.json")
                with open(path) as h:
                    record = json.load(h)
                record.update(change)
                with open(path, "w") as h:
                    json.dump(record, h)
                with self.assertRaisesRegex(analyze.AnalysisError, text):
                    analyze.resolve_slots(self.sched, os.path.join(store.root, "captures"), scores, log, {},
                                          fx.listing(log))
                with self.assertRaisesRegex(s1.ContractError, text):
                    si.build([(store.results(), store.root)], scores)

    closing = a610.ExactClosingTests.closing
    readers = a610.ExactClosingTests.readers
    timeout = a610.ExactClosingTests.timeout
    KILLED, TIMEOUT_REASON = a610.ExactClosingTests.KILLED, a610.ExactClosingTests.TIMEOUT_REASON

    def test_an_invalid_recorded_runs_record_is_checked_too(self):
        # Every recorded run's run-record.json, valid or not: here a run the timeout killed while still retrying,
        # whose block the runner cancels with timeout (accepted by all three readers when its record is the schedule's).
        steps = self.closing("timeout", "cancelled", "timeout")
        self.assertEqual(self.readers(steps, self.timeout), {"analyze": None, "record": None, "merge": None})

        def other_model(store, run):
            self.timeout(store, run)
            path = os.path.join(store.cap(run), "run-record.json")
            with open(path) as h:
                record = json.load(h)
            record["model"] = "anthropic/other-model#high"
            with open(path, "w") as h:
                json.dump(record, h)
        answers = self.readers(steps, other_model)
        for reader in ("analyze", "record"):
            with self.subTest(reader=reader):
                self.assertRegex(answers[reader] or "", "model .* differs")


class ReadabilityFirstTests(a610.Base):
    """F8 (the breaker's m14): verify reads the raw incident before every other check, the record's kind, schema and
    block included, so an unreadable incident beside any of them is refused, never one more not_eligible reason."""

    def test_an_unreadable_incident_is_refused_before_the_kind_the_schema_and_the_block(self):
        b = self.order[0]
        attempt = fx.attempt()
        for name, change in (("kind", {"kind": "aqd-phase-3.3-stage1-record"}), ("schema", {"schema_version": 2}),
                             ("block", {"block": self.order[1]}), ("keys", {"note": "x"})):
            with self.subTest(wrong=name):
                record = dict(fx.evidence(b), **change)
                record["incident"]["raw_json"] = '{"incident": {"id": "one", "id": "two"}}'
                with self.assertRaises(oe.EvidenceUnreadable):
                    oe.verify(record, b, attempt)


class EnvironmentCaseTests(a610.Base):
    """The breaker's note (a): GitHub environment names are case-insensitive, but the deployment validator matched
    `aqd-stage1-` exactly, so a stray AQD-Stage1-B03 deployment was ignored. It now counts for B03's environment."""

    def test_a_deployment_in_another_letter_case_is_the_same_environment(self):
        first, second = self.order[:2]
        steps = [s for x in self.order for s in td.ran(x)]
        log = self.log(steps)
        honest = fx.listing(log)
        schedule.check_deployments(log, self.sched, honest)
        for env in ("AQD-Stage1-" + first, "aqd-stage1-" + first.lower(), "AQD-STAGE1-" + first.upper()):
            with self.subTest(environment=env):
                with self.assertRaisesRegex(schedule.BlockLogError, f"block {first} is in the block log, but its "
                                                                    "environment holds 2 deployments"):
                    schedule.check_deployments(log, self.sched, honest + [fx.deployment(env, 900)])
        with self.assertRaisesRegex(schedule.BlockLogError, "AQD-STAGE1-B99, but the block log never started"):
            schedule.check_deployments(log, self.sched, honest + [fx.deployment("AQD-STAGE1-B99", 901)])
        # The gate too, in progress.
        early = td.ran(first)
        listing = fx.listing(self.log(early), [fx.deployment("aqd-stage1-" + second, 50),
                                                fx.deployment("Aqd-Stage1-" + first, 51)])
        reasons = a610.DeploymentHistoryTests.gate(self, second, early, listing)
        self.assertTrue(any(f"block {first} is in the block log, but its environment holds 2" in r for r in reasons),
                        reasons)


class NonObjectEvidenceTests(td.PerBlockStoreBase):
    """The breaker's note (b): analyze.py refused an outage evidence file that is not a JSON object, the other readers
    read it as no evidence. Every reader of the {block: record} file now refuses it (outage_evidence.load_by_block)."""

    files = a610.UnreadableEvidenceRefusesTests.files
    command_lines = a610.UnreadableEvidenceRefusesTests.command_lines
    merged = a610.UnreadableEvidenceRefusesTests.merged

    def test_every_reader_refuses_a_non_object_evidence_file(self):
        refused = {"block-events": 1, "merge": 1, "stage1_record.py": 2, "analyze.py": 3}
        for text in ("[]", "1", '"x"', "null"):
            p = self.files(text)
            p["single"] = p["ev"]
            answers = self.command_lines(p)
            for command, code in refused.items():
                with self.subTest(text=text, command=command):
                    self.assertEqual(answers[command][0], code, answers[command][1][-300:])
                    self.assertIn("not a JSON object", answers[command][1])


class RunnerClosingMatrixTests(a610.Base):
    """F2: the closing rule refused logs the block runner writes: (a) exit 0 or 1 with a STOP file and a run-level
    infrastructure run or a killed session (after_run: `stopped` under launcher_error), a regression from a0915fc;
    (b) exit 1 from the launcher's `die` after a session that ended on a rate limit (`cancelled rate_limit`). The
    accepted closings are now after_run's own decisions over the launcher exits that leave a capture and the store's
    STOP file. One matrix: each launcher exit (0, 1, 20, 21, 22, any other), with and without a STOP file, and each run
    outcome (clean, killed, a limit, an outage, a sandbox failure, a missing or a cut-short record). The log after_run
    writes is accepted by merge, analyze.py and the Stage 1 record, and an operator STOP in place of a cause the
    capture proves is refused by all three. A6.12 (GPT round 5, finding 1): each case carries the decision record the
    runner writes (stage1_dispatch.record_decision), for each exit the capture can come from and the STOP file as the
    runner saw it (the launcher writes its own on exits 20, 21 and 22), and every relabelling is refused."""

    KILLED, TIMEOUT_REASON = a610.ExactClosingTests.KILLED, a610.ExactClosingTests.TIMEOUT_REASON
    OTHER = 3  # an exit code the launcher does not name (stage1_dispatch.OTHER_EXIT; after_run: launcher_error)
    EXITS = (0, 1, 20, 21, 22, OTHER)
    OUTCOMES = ("clean", "killed", "limit", "outage", "sandbox failure", "missing record", "cut-short record")

    def setUp(self):
        super().setUp()
        self.a = self.order[0]
        self.first, self.later = self.blocks[self.a][0], self.blocks[self.a][1:]
        self.scores = self.path("scores")
        os.makedirs(self.scores)
        never = {r["run_id"] for r in self.later}
        self.whole = ts.Stage1Store(self.tmp, "whole", self.sched, self.scores, skip=never)
        self.stores = {b: ts.Stage1Store(self.tmp, f"b-{b}", schedule.make_block_schedule(self.sched, b), self.scores,
                                         skip=never) for b in self.order}

    @staticmethod
    def edit_status(store, run, **change):
        path = os.path.join(store.cap(run), "run-status.json")
        with open(path) as h:
            status = json.load(h)
        reasons = change.pop("reasons", None)
        status.update(change)
        if reasons is not None:
            status.update(valid=False, invalid_reasons=list(status.get("invalid_reasons") or []) + reasons)
        with open(path, "w") as h:
            json.dump(status, h)

    def shape(self, store, outcome, code):
        run = self.first
        store.native(run)
        if outcome == "killed":
            store.native(run, status={"valid": False, "invalid_reasons": [self.TIMEOUT_REASON], "timed_out": True})
            fx.ended_on(store.cap(run), self.KILLED)
        elif outcome in ("limit", "outage"):
            store.native(run, status={"valid": False, "invalid_reasons": [fx.PROVIDER_REASON]})
            fx.ended_on(store.cap(run), fx.USAGE_TRANSCRIPT if outcome == "limit" else fx.OUTAGE_TRANSCRIPT)
        if outcome == "sandbox failure" or code == 22:
            with open(os.path.join(store.cap(run), "export-checks.json"), "w") as h:
                json.dump({"group": run["group"], "sandbox_failures": 1, "tool_counts": {}}, h)
        if code == 21:
            self.edit_status(store, run, reasons=["launcher stopped at step 'token-leak'"])
        elif code == 20:
            self.edit_status(store, run, invalid_reasons=[], reasons=["api_checks exit 3",
                                                                       "launcher stopped at step 'auth-check'"])
        elif code == self.OTHER and outcome not in ("missing record", "cut-short record"):
            self.edit_status(store, run, reasons=["launcher stopped at step 'stop'"])
        path = os.path.join(store.cap(run), "run-status.json")
        if outcome == "missing record":
            os.remove(path)
        elif outcome == "cut-short record":
            with open(path, "rb") as h:
                data = h.read()
            with open(path, "wb") as h:
                h.write(data[: len(data) // 2])

    def cases(self):
        for outcome in self.OUTCOMES:
            for code in self.EXITS:
                if outcome in ("missing record", "cut-short record") and code not in (0, 1, self.OTHER):
                    continue  # the launcher writes run-status.json on the paths that exit 20, 21 and 22
                if code == 20 and outcome != "clean":
                    continue  # the subscription auth check fails before the session
                for stop in ((True,) if code in (20, 21, 22) else (False, True)):  # 20, 21, 22: the launcher's STOP
                    yield outcome, code, stop

    @staticmethod
    def decide(store, run, code, stop):
        """The runner's decision for `run`, recorded in its capture as the block runner records it (A6.12)."""
        path = os.path.join(store.cap(run), d.DECISION_RECORD)
        if os.path.exists(path):
            os.remove(path)
        return d.record_decision(code, store.cap(run), run["run_id"], run["task"], run["group"], stop)

    def prepare(self, outcome, code, stop):
        """Shape block A's first run in the whole store and in A's own store, as the launcher leaves it, with the STOP
        file and the runner's decision record; None when the launcher never leaves that capture on that exit."""
        for store in (self.whole, self.stores[self.a]):
            self.shape(store, outcome, code)
        if (code if code in d.NAMED_EXITS else d.OTHER_EXIT) not in d.possible_exits(self.whole.cap(self.first)):
            return None
        decisions = []
        for store in (self.whole, self.stores[self.a]):
            stop_path = os.path.join(store.root, "sealed", "STOP")
            if stop:
                with open(stop_path, "w") as h:
                    h.write("STOP\n")
            elif os.path.exists(stop_path):
                os.remove(stop_path)
            decisions.append(self.decide(store, self.first, code, stop))
            for run in self.later:  # the runner spends A's later runs only when the first continues
                if decisions[-1]["action"] == "continue":
                    store.native(run)
                    self.decide(store, run, 0, stop)
                elif os.path.isdir(store.cap(run)):
                    shutil.rmtree(store.cap(run))
        self.assertEqual(decisions[0], decisions[1])
        self.assertEqual(decisions[0], d.after_run(code, self.whole.cap(self.first), self.first["run_id"],
                                                   self.first["task"], self.first["group"], stop))
        return decisions[0]

    def steps(self, decision):
        a = self.a
        if decision["action"] == "continue":
            head = td.ran(a)
        elif decision["block_event"] == "stopped":
            head = [("started", a, None, None), ("stop", None, decision["stop_cause"], None), ("stopped", a, "stop", None),
                    ("stop_cleared", None, None, "reviewed")]
        else:
            cause = decision["block_cause"]
            head = [("started", a, None, None), ("stop", None, cause, None), ("cancelled", a, cause, None)]
            head += [td.verdict(a)] if cause == "external_outage" else []
            head += [("stop_cleared", None, None, td.COOL if cause in schedule.RESOURCE_CAUSES else "reviewed")]
        return head + [s for x in self.order[1:] for s in td.ran(x)]

    def readers(self, steps):
        log = self.log(steps)
        listing = fx.listing(log)
        ev = {}
        if log["state"][self.a] == ("cancelled", "external_outage"):
            ev = {self.a: fx.no_incident(log, self.a, run_id=self.first["run_id"], capture=self.whole.cap(self.first))}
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
                                                     self.scores, log, ev, listing))
        ask("record", lambda: s1.resolve(self.sched, si.build([(self.whole.results(), self.whole.root)], self.scores),
                                         d.block_events(log, self.sched, ev, listing), outage_evidence_by_block=ev,
                                         block_log=log, deployments=listing))
        ask("merge", lambda: d.merge(schedule.schedule_bytes(self.sched), self.log_bytes,
                                     [s.root for s in self.stores.values()],
                                     self.path(f"merged-{len(os.listdir(self.tmp))}"), ev, deployments=listing))
        return out

    def test_analyze_reads_the_merged_stores_stop_file(self):
        # Exit 1 with a STOP file and a session the timeout killed while retrying: after_run stops the block under a
        # launcher_error STOP. merge carries the per-block store's STOP file into the merged store, where analyze.py
        # reads it; without it, the runner's decision record (which says it saw one) is refused (A6.12).
        decision = self.prepare("killed", 1, True)
        self.assertEqual((decision["block_event"], decision["stop_cause"]), ("stopped", "launcher_error"))
        log = self.log(self.steps(decision))
        for store in self.stores.values():
            with open(os.path.join(store.root, "sealed", schedule.BLOCK_LOG_NAME), "wb") as h:
                h.write(self.log_bytes)
        out = self.path("merged-stop")
        d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, [s.root for s in self.stores.values()], out, {},
                deployments=fx.listing(log))
        self.assertTrue(os.path.exists(os.path.join(out, "sealed", "STOP")))
        analyze.resolve_slots(self.sched, os.path.join(out, "captures"), self.scores, log, {}, fx.listing(log))
        os.remove(os.path.join(out, "sealed", "STOP"))
        with self.assertRaisesRegex(analyze.AnalysisError, "STOP file existed when it decided"):
            analyze.resolve_slots(self.sched, os.path.join(out, "captures"), self.scores, log, {}, fx.listing(log))

    def test_every_closing_the_runner_writes_is_accepted_and_no_relabelling_is(self):
        cases = 0
        for outcome, code, stop in self.cases():
            decision = self.prepare(outcome, code, stop)
            if decision is None:
                continue
            cases += 1
            with self.subTest(outcome=outcome, exit=code, stop_file=stop, decision=decision):
                self.assertEqual(self.readers(self.steps(decision)), {"analyze": None, "record": None, "merge": None})
            # A6.12: the runner's record establishes every closing, so no other closing stands: an operator's STOP in
            # place of its decision (after both runs continued, the STOP written after them: GPT's case), or the
            # runner's own decision with another STOP file than the one it saw.
            relabels = [{"action": "stop", "block_event": "stopped", "block_cause": "stop", "stop_cause": "operator"}]
            other = d.after_run(code, self.whole.cap(self.first), self.first["run_id"], self.first["task"],
                                self.first["group"], not stop)
            if other != decision:
                relabels.append(other)
            for relabel in relabels:
                with self.subTest(outcome=outcome, exit=code, stop_file=stop, relabelled=relabel):
                    answers = self.readers(self.steps(relabel))
                    self.assertEqual([k for k, v in answers.items() if v is None], [], answers)
        self.assertEqual(cases, 49)  # the combinations the launcher can leave (possible_exits)

class AttemptsFromTheStoresTests(a610.Base):
    """F3: the resolver trusted attempts.json: editing a run's `results` and `capture_record` alike (its runner
    decisions and capture facts too) set an honest block aside while analyze.py counted it. stage1_record.py now builds
    a Stage 1 record's attempts from the stores itself (stage1_inputs.build) and refuses an attempts file."""

    def test_an_edited_attempts_file_is_never_read_and_the_stores_decide(self):
        log, store, scores = a610.ResultsEntryIsItsCaptureTests.whole_stage(self)
        b = self.paired[0]
        run = self.blocks[b][0]["run_id"]
        attempts = si.build([(store.results(), store.root)], scores)
        for key in ("results", "capture_record"):  # the breaker's edit: both alike, as stage1_inputs.py writes them
            attempts[run][key] = {k: attempts[run][key][k] for k in ("run_id", "task", "group")}
            attempts[run][key].update(recorded=False, missing_files=["run-status.json"], placeholders_not_empty=[],
                                      placeholder_findings=[])
        edited = self.dump("attempts.json", attempts)
        paths = {"sched": self.dump("sched.json", json.dumps(self.sched, indent=2) + "\n"),
                 "blocks": self.dump("blocks.json", d.block_events(log, self.sched, {}, fx.listing(log))),
                 "deps": self.dump("deps.json", fx.listing(log)), "ev": self.dump("ev.json", {})}
        log_path = self.path("final.jsonl")
        with open(log_path, "wb") as h:
            h.write(self.log_bytes)
        common = ["--schedule", paths["sched"], "--blocks", paths["blocks"], "--block-log", log_path,
                  "--deployments", paths["deps"], "--outage-evidence", paths["ev"]]
        out = self.path("rec.json")
        proc = cli("-I", s1.__file__, *common, "--attempts", edited, "--out", out)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("never from an attempts file", proc.stderr)
        self.assertFalse(os.path.exists(out))
        proc = cli("-I", s1.__file__, *common, "--dispatch", store.results(), store.root, "--out", out)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("needs its stores", proc.stderr)  # --scores too
        proc = cli("-I", s1.__file__, *common, "--dispatch", store.results(), store.root, "--scores", scores,
                   "--out", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(out, encoding="utf-8") as h:
            record = json.load(h)
        self.assertEqual(record["blocks"][b], "resolved")
        self.assertEqual(record["summary"]["infrastructure_invalid_attempts"], 0)


class RefusedNeverAVerdictTests(a69.OutageStage):
    """F4: any readable edit of a field nothing bound turned an eligible block's computed verdict into `not_replaced
    not_eligible`, which every reader accepted, so the operator chose (against owner decision 5). A6.11: a record that
    contradicts itself or a source it is bound to is refused by every reader (EvidenceRefused), whatever else is true
    of it; only a consistent record whose facts do not qualify is not eligible. With the test-only attestation hook
    (a6_fixtures), which accepts the honest records as part B's verifier would."""

    def refused_everywhere(self, log, sched, records, why):
        with self.assertRaisesRegex(schedule.BlockLogError, f"outage evidence is refused: .*{why}.*never a "
                                                            "not_eligible verdict"):
            schedule.final_block_states(log, sched, records, fx.listing(log))

    def verify_cli(self, record, block):
        log_path = self.path(f"log-cli-{len(os.listdir(self.tmp))}")
        with open(log_path, "wb") as h:
            h.write(self.log_bytes)
        proc = cli(oe.__file__, "verify", "--evidence", self.dump(f"ev-cli-{len(os.listdir(self.tmp))}.json", record),
                   "--block-log", log_path, "--block", block)
        return proc.returncode, proc.stdout

    def test_the_breakers_dispatch_edits_are_refused(self):
        b = self.order[0]
        log = self.log(td.skipped(b, replaced=False) + [s for x in self.order[1:] for s in td.ran(x)])
        record = fx.for_attempt(log, b)  # an eligible record of a block a GitHub outage kept from starting
        self.assertIsNone(schedule.eligibility_problem(log, {b: record}, b, self.sched))
        with self.assertRaisesRegex(schedule.BlockLogError, "the verdict is computed, never chosen"):
            schedule.final_block_states(log, self.sched, {b: record}, fx.listing(log))
        # Outside the tests no verifier exists (part A): the same honest record is not eligible, exit 1.
        self.assertEqual(self.verify_cli(record, b)[0], 1)
        for key, value, why in (("run_attempt", 2, "first attempt"), ("workflow_run_id", 0, "workflow_run_id"),
                                ("completed_utc", "2026-01-01T00:00:00Z", "dispatch's own interval")):
            edited = copy.deepcopy(record)
            edited["dispatch"][key] = value
            with self.subTest(dispatch=key):
                with self.assertRaisesRegex(oe.EvidenceRefused, why):
                    oe.verify(edited, b, schedule.block_attempt(log, b))
                self.refused_everywhere(log, self.sched, {b: edited}, why)
                code, out = self.verify_cli(edited, b)
                self.assertEqual(code, 2, out)
                self.assertIn("outage evidence: refused:", out)

    def test_a_cli_records_error_that_is_not_its_claims_is_refused_by_every_reader(self):
        verdict = ("not_replaced", self.order[0], "not_eligible", None)
        for field, value in (("request_id", "req_another"), ("error_type", "api_error"), ("http_status", 503),
                             ("utc", None)):
            with self.subTest(run_error=field):
                sched, log, store, scores, ev, head = self.stage(verdict)
                b = self.b
                self.assertIsNone(schedule.eligibility_problem(log, ev, b, sched))  # honest: replaced, not this
                if value is None:  # a second later, still inside the session and the attempt
                    att = schedule.block_attempt(log, b)
                    value = att["start_utc"][:-3] + "01Z"
                ev[b]["run_error"][field] = value
                answers = self.readers(sched, log, store, scores, ev, head)
                self.assertEqual([k for k, v in answers.items() if v is None], [], answers)
                for name in ("final_block_states", "resolver", "analyze", "gate"):
                    self.assertIn("not its cited run's actual terminal error", answers[name], name)

    def test_a_contradiction_is_refused_even_beside_a_fact_that_does_not_qualify(self):
        b = self.order[0]
        log = self.log(td.skipped(b, replaced=False) + [s for x in self.order[1:] for s in td.ran(x)])
        att = schedule.block_attempt(log, b)
        record = fx.for_attempt(log, b)
        # A consistent record whose error is not an outage-type error (its dispatch failed the same way): not
        # eligible, so `not_replaced not_eligible` is accepted.
        generic = copy.deepcopy(record)
        generic["run_error"]["error_type"] = generic["dispatch"]["failure_type"] = "startup_failure"
        self.assertRegex(schedule.eligibility_problem(log, {b: generic}, b, self.sched), "not an outage-type error")
        schedule.final_block_states(log, self.sched, {b: generic}, fx.listing(log))
        # The same record with a contradiction too: refused, whichever check comes first.
        both = copy.deepcopy(generic)
        both["dispatch"]["run_attempt"] = 2
        self.refused_everywhere(log, self.sched, {b: both}, "first attempt")
        # A null incident is a fact (no matching incident): not eligible. Beside a contradiction, or with a fetch
        # it cannot have, refused.
        null = fx.no_incident(log, b)
        self.assertRegex(schedule.eligibility_problem(log, {b: null}, b, self.sched), "no matching status-page")
        schedule.final_block_states(log, self.sched, {b: null}, fx.listing(log))
        for name, edit, why in (("a dispatch retried", ("dispatch", "run_attempt", 2), "first attempt"),
                                ("a fetch of no incident", ("provenance", None, record["provenance"]),
                                 "no fetch of one")):
            bad = copy.deepcopy(null)
            if edit[1] is None:
                bad[edit[0]] = edit[2]
            else:
                bad[edit[0]][edit[1]] = edit[2]
            with self.subTest(null_incident=name):
                with self.assertRaises(oe.EvidenceRefused):
                    oe.verify(bad, b, att)
                self.refused_everywhere(log, self.sched, {b: bad}, why)
        # An irrelevant component the raw incident does not list: refused, never "not one the run depends on".
        other = copy.deepcopy(record)
        other["incident"]["component"] = "Pages"
        with self.assertRaisesRegex(oe.EvidenceRefused, "does not list the cited component"):
            oe.verify(other, b, att)

    def test_a_record_citing_another_blocks_run_is_refused(self):
        sched, log, store, scores, ev, head = self.stage(("not_replaced", self.order[0], "not_eligible", None))
        b = self.b
        ev[b]["run_id"] = self.blocks[self.order[1]][0]["run_id"]  # its claim is then compared with no capture
        ev[b]["cited_run"]["recorded_cause"] = "run_invalid"  # and it would be not eligible
        self.refused_everywhere(log, sched, ev, "cites a run that is not block")
        answers = self.readers(sched, log, store, scores, ev, head)
        self.assertEqual([k for k, v in answers.items() if v is None], [], answers)

    def test_no_verifier_is_not_eligible_and_a_failed_verification_is_refused(self):
        b = self.order[0]
        log = self.log(td.skipped(b, replaced=False) + [s for x in self.order[1:] for s in td.ran(x)])
        att, record = schedule.block_attempt(log, b), fx.for_attempt(log, b)
        hook = oe._ATTESTATION_VERIFIER
        self.addCleanup(setattr, oe, "_ATTESTATION_VERIFIER", hook)
        oe._ATTESTATION_VERIFIER = None  # part A: no verifier exists
        self.assertEqual(oe.attestation_problem(record["provenance"]), oe.UNVERIFIED_ATTESTATION)
        with self.assertRaises(oe.EvidenceError) as caught:
            oe.verify(record, b, att)
        self.assertNotIsInstance(caught.exception, oe.EvidenceRefused)
        schedule.final_block_states(log, self.sched, {b: record}, fx.listing(log))  # not_replaced not_eligible
        oe._ATTESTATION_VERIFIER = lambda provenance: "the bundle's signature does not verify"  # part B, failing
        with self.assertRaisesRegex(oe.EvidenceRefused, "the attestation failed verification: the bundle's"):
            oe.verify(record, b, att)
        self.refused_everywhere(log, self.sched, {b: record}, "failed verification")
        oe._ATTESTATION_VERIFIER = lambda provenance: None  # part B, passing
        oe.verify(record, b, att)


if __name__ == "__main__":
    unittest.main()
