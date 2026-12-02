"""Regression tests for A6.10 (STAGE1-RECORD.md section 12): the fixes from GPT's review of a0915fc (round 4,
findings 1.1 to 1.6) and the owner's decision of 2026-12-02, one class per finding. Offline: no model, no network;
the status-page incidents are synthetic (a6_fixtures.py)."""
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
import test_stage1_a69 as a69  # noqa: E402  (its fixtures; its tests are not re-run from here)
import test_stage1_dispatch as td  # noqa: E402
import test_stage1_schedule as ts  # noqa: E402


class Base(a69.Base):
    def transcript(self, *events):
        path = self.path(f"t-{len(os.listdir(self.tmp))}.ndjson")
        with open(path, "w") as h:
            for e in ({"type": "system", "subtype": "init"},) + events:
                h.write(json.dumps(e) + "\n")
        return path


TURN = {"type": "assistant", "message": {"content": []}}
ERROR_END = {"type": "result", "subtype": "error_during_execution", "is_error": True}


def retry(error):
    return {"type": "system", "subtype": "api_retry", "error": error}


class AnyLimitInTheSessionTests(Base):
    """1.6, decided by the owner on 2026-12-02: "Any limit in the session (Recommended)". A usage or rate limit
    anywhere in a session that ended on an error (or was killed) makes it a resource constraint, never replaced; before,
    only the retries after the last turn counted (GPT's test gap 6)."""

    def test_a_recovered_limit_then_an_outage_is_a_resource_constraint(self):
        for limit, cause in (("rate_limit", "rate_limit"), ("usage limit reached", "usage_limit")):
            with self.subTest(limit=limit):
                path = self.transcript(TURN, retry(limit), TURN, retry("overloaded"), ERROR_END)
                self.assertEqual(d.classify_session(path), cause)
        # Killed while still retrying overloads, after a recovered limit: A6.11 (the owner's decision of 2026-12-02,
        # "No, timeouts stay scored"): a killed session keeps A6.9's rules, so its trailing retries decide: timeout.
        self.assertEqual(d.classify_session(self.transcript(TURN, retry("rate_limit"), TURN, retry("overloaded"))),
                         "timeout")

    def test_without_a_limit_the_outage_stands_and_a_clean_end_stays_clean(self):
        self.assertEqual(d.classify_session(self.transcript(TURN, retry("overloaded"), TURN, retry("overloaded"),
                                                            ERROR_END)), "external_outage")
        clean = {"type": "result", "subtype": "success", "is_error": False, "result": "done"}
        self.assertIsNone(d.classify_session(self.transcript(TURN, retry("rate_limit"), TURN, clean)))


# A6.10 (1.1): each kind of text the one reader refuses (outage_evidence.loads).
UNREADABLE = {
    "a repeated key": '{"incident": {"id": "one", "id": "two"}}',
    "malformed JSON": '{"incident": {"id": "one"',
    "an over-long integer": '{"incident": {"id": "one", "n": 1' + "0" * 40 + "}}",
    "NaN": '{"incident": {"id": "one", "n": NaN}}',
    "nesting too deep": "[" * 100000 + "]" * 100000,
}


def cli(*args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env)


class UnreadableEvidenceRefusesTests(td.PerBlockStoreBase):
    """1.1 (GPT round 4): EvidenceUnreadable is an EvidenceError, and eligibility_problem returned it as an ordinary
    reason, so `not_replaced not_eligible` was accepted for a corrupted embedded incident. Now the verifier reads the
    raw incident first, and every reader refuses an unreadable one; none computes a verdict from it. The calibration
    block here is logged not_started by an external outage, with its verdict `not_replaced not_eligible` (GPT's test
    gap 1: a logged negative verdict)."""

    def bad(self, raw):
        record = fx.for_attempt(self.log, self.calib)
        record["incident"]["raw_json"] = raw
        return dict(self.evidence, **{self.calib: record})

    def readers(self, ev):
        """{reader: its answer}: the refusal's text, or None when it accepts the stage."""
        listing = fx.listing(self.log)
        out = {}

        def ask(name, fn):
            try:
                result = fn()
                out[name] = "; ".join(result) or None if isinstance(result, list) else None
            except (ValueError, analyze.AnalysisError) as exc:  # EvidenceUnreadable is a ValueError: named here
                out[name] = ("EvidenceUnreadable: " if isinstance(exc, oe.EvidenceUnreadable) else "") + str(exc)
        ask("eligibility_problem", lambda: schedule.eligibility_problem(self.log, ev, self.calib, self.sched) and None)
        ask("check_replacement_verdicts", lambda: schedule.check_replacement_verdicts(self.log, ev, self.sched))
        ask("final_block_states", lambda: schedule.final_block_states(self.log, self.sched, ev, listing) and None)
        ask("block-events", lambda: d.block_events(self.log, self.sched, ev, listing) and None)
        ask("replace-block", lambda: schedule.replace_block_verified(copy.deepcopy(self.sched), self.calib, "x",
                                                                    self.log, ev[self.calib]))
        approval = td.filled(d.build_approval(self.sched, td.pins(), td.fake_delivery()))
        opened = self.log_bytes.split(b"\n", 1)[0] + b"\n"
        ask("gate", lambda: d.check_dispatch(self.order_last, approval, self.sched, opened, self.log_bytes, listing,
                                             outage_evidence=ev))
        roots = [s.root for s in self.stores.values()]
        ask("merge", lambda: d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, roots,
                                     self.path(f"m-{len(os.listdir(self.tmp))}"), ev, deployments=listing))
        ask("resolver", lambda: s1.resolve(self.sched, self.attempts(), d.block_events(self.log, self.sched,
                                                                                       self.evidence, listing),
                                           outage_evidence_by_block=ev, block_log=self.log, deployments=listing))
        ask("analyze", lambda: analyze.resolve_slots(self.sched, os.path.join(self.merged(), "captures"), self.scores,
                                                     self.log, ev, listing))
        return out

    def merged(self):
        """The analysis store, merged with the honest evidence."""
        path = self.path("merged")
        if not os.path.isdir(path):
            d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, [s.root for s in self.stores.values()],
                    path, self.evidence, deployments=fx.listing(self.log))
        return path

    @property
    def order_last(self):
        return list(ts_blocks(self.sched))[-1]

    def test_every_reader_refuses_an_unreadable_embedded_incident(self):
        honest = self.readers(self.evidence)
        self.assertEqual({k: v for k, v in honest.items() if k not in ("gate", "replace-block")},
                         {k: None for k in honest if k not in ("gate", "replace-block")})
        for kind, raw in UNREADABLE.items():
            answers = self.readers(self.bad(raw))
            for reader, answer in answers.items():
                with self.subTest(kind=kind, reader=reader):
                    self.assertRegex(answer or "", "unreadable")
        record, attempt = self.bad(UNREADABLE["a repeated key"])[self.calib], schedule.block_attempt(self.log, self.calib)
        with self.assertRaises(oe.EvidenceUnreadable):  # the verifier, before any other check
            oe.verify(record, self.calib, attempt)
        with self.assertRaises(oe.EvidenceUnreadable):  # the audit: its helper too, never just False
            oe.eligible(record, self.calib, attempt)

    def test_unreadable_is_refused_whatever_else_the_record_fails(self):
        # The raw incident is read before any other rule: an unreadable one is refused even when a rule the verifier
        # checks earlier (here: a rate limit is not an outage-type error) would also find the record not eligible.
        ev = self.bad(UNREADABLE["a repeated key"])
        ev[self.calib]["run_error"]["error_type"] = "rate_limit_error"
        with self.assertRaises(oe.EvidenceUnreadable):
            schedule.eligibility_problem(self.log, ev, self.calib, self.sched)
        with self.assertRaisesRegex(schedule.BlockLogError, "unreadable"):
            schedule.final_block_states(self.log, self.sched, ev, fx.listing(self.log))

    def files(self, text):
        """The command lines' inputs, with the outage evidence file's text as given."""
        paths = {"ev": self.path(f"ev-{len(os.listdir(self.tmp))}.json")}
        with open(paths["ev"], "w") as h:
            h.write(text)
        for name, data in (("log", self.log_bytes), ("sched", schedule.schedule_bytes(self.sched))):
            paths[name] = self.path(f"{name}.bin")
            with open(paths[name], "wb") as h:
                h.write(data)
        for name, value in (("deps", fx.listing(self.log)), ("attempts", self.attempts()),
                            ("blocks", d.block_events(self.log, self.sched, self.evidence, fx.listing(self.log)))):
            paths[name] = self.path(f"{name}.json")
            with open(paths[name], "w") as h:
                json.dump(value, h)
        return paths

    def command_lines(self, p):
        """{command: (exit code, its output)} on the inputs `p`; nothing is written by a refused command."""
        out_dir = self.path(f"out-{len(os.listdir(self.tmp))}")
        os.makedirs(out_dir)
        sched_copy = os.path.join(out_dir, "schedule.json")
        shutil.copy(p["sched"], sched_copy)
        runs = {
            "verify": (os.path.join(HARNESS, "outage_evidence.py"), "verify", "--evidence", p["single"],
                       "--block-log", p["log"], "--block", self.calib),
            "replace-block": (os.path.join(HARNESS, "schedule.py"), "replace-block", "--schedule", sched_copy,
                              "--block", self.calib, "--reason", "x", "--block-log", p["log"], "--outage-evidence",
                              p["single"]),
            "block-events": (os.path.join(LIVE, "stage1_dispatch.py"), "block-events", "--log", p["log"],
                             "--schedule", p["sched"], "--out", os.path.join(out_dir, "events.json"),
                             "--deployments", p["deps"], "--outage-evidence", p["ev"]),
            "merge": (os.path.join(LIVE, "stage1_dispatch.py"), "merge", "--schedule", p["sched"], "--log", p["log"],
                      "--out", os.path.join(out_dir, "merged"), "--deployments", p["deps"], "--outage-evidence",
                      p["ev"], *[x for s in self.stores.values() for x in ("--store", s.root)]),
            # A6.11 (F3): a Stage 1 record is built from its stores, never from an attempts file.
            "stage1_record.py": (os.path.join(LIVE, "stage1_record.py"), "--schedule", p["sched"],
                                 *[x for s in self.stores.values() for x in ("--dispatch", s.results(), s.root)],
                                 "--scores", self.scores, "--blocks", p["blocks"], "--block-log", p["log"],
                                 "--deployments", p["deps"], "--outage-evidence", p["ev"], "--out",
                                 os.path.join(out_dir, "rec.json")),
            "analyze.py": (os.path.join(HARNESS, "analyze.py"), "--schedule", p["sched"], "--captures",
                           os.path.join(self.merged(), "captures"), "--scores", self.scores, "--allow-incomplete",
                           "--block-log", p["log"], "--deployments", p["deps"], "--outage-evidence", p["ev"],
                           "--out", os.path.join(out_dir, "report.json")),
        }
        answers = {name: cli(*args) for name, args in runs.items()}
        with open(sched_copy, "rb") as h:
            self.assertEqual(h.read(), schedule.schedule_bytes(self.sched))  # replace-block appended nothing
        self.assertEqual(os.listdir(out_dir), ["schedule.json"])
        return {name: (proc.returncode, proc.stdout + proc.stderr) for name, proc in answers.items()}

    def test_every_command_line_refuses_unreadable_evidence(self):
        record = fx.for_attempt(self.log, self.calib)
        good = json.dumps(dict(self.evidence, **{self.calib: record}))
        file_level = {  # the evidence file itself
            "a repeated key": good[:-1] + ", " + json.dumps(self.calib) + ": " + json.dumps(record) + "}",
            "malformed JSON": good[:-2],
            "an over-long integer": good[:-1] + ', "n": 1' + "0" * 40 + "}",
            "NaN": good[:-1] + ', "n": NaN}',
            "nesting too deep": "[" * 100000 + "]" * 100000,
        }
        embedded = {kind: json.dumps(self.bad(raw)) for kind, raw in UNREADABLE.items()}
        refused = {"verify": 2, "replace-block": 1, "block-events": 1, "merge": 1, "stage1_record.py": 2,
                   "analyze.py": 3}
        for where, texts in (("the evidence file", file_level), ("the embedded incident", embedded)):
            for kind, text in texts.items():
                p = self.files(text)
                try:
                    single = json.dumps(json.loads(text)[self.calib])  # the record alone, for verify and replace-block
                except (ValueError, RecursionError):
                    single = text
                p["single"] = self.path(f"single-{len(os.listdir(self.tmp))}.json")
                with open(p["single"], "w") as h:
                    h.write(single if where == "the embedded incident" else text)
                for name, (code, output) in self.command_lines(p).items():
                    with self.subTest(where=where, kind=kind, command=name):
                        self.assertEqual(code, refused[name], output[-300:])
                        self.assertRegex(output, "unreadable")


# A6.10 (1.4): decision-bearing fields of a recorded results entry, each flipped from what the capture gives.
FLIPS = {"recorded": False, "invoked": True, "loaded": True, "arm_matches": False, "timed_out": True,
         "model_ok": False, "placeholders_not_empty": [".env"], "unexpected_file_count": 3, "run_record_present": False,
         "total_tokens": 1, "duration_seconds": 1.5}


def edited(results_path, run_id, **change):
    """A copy of a results record with one run's entry changed. Returns its path."""
    with open(results_path, encoding="utf-8") as h:
        record = json.load(h)
    entry = next(e for e in record["runs"] if e["run_id"] == run_id)
    entry.update(change)
    path = results_path[:-5] + "-edited-" + "-".join(sorted(change)) + ".json"
    with open(path, "w", encoding="utf-8") as h:
        json.dump(record, h)
    return path


class ResultsEntryIsItsCaptureTests(Base):
    """1.4 (GPT round 4, the most serious): stage1_inputs.py checked a results entry against its capture only when the
    entry said `recorded: true`, so changing an honest entry to `recorded: false` made the resolver class a genuine,
    recorded run infrastructure (no_record) and set its whole block aside, while analyze.py, reading the capture, could
    count it. Now every entry, of every store kind, must equal the one results_record.py writes for its capture, and
    the resolver refuses attempts that did not come through that check (GPT's test gap 5)."""

    def whole_stage(self):
        steps = [s for b in self.order for s in td.ran(b)]
        log = self.log(steps)
        scores = self.path(f"scores-{len(os.listdir(self.tmp))}")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, f"store-{len(os.listdir(self.tmp))}", self.sched, scores)
        return log, store, scores

    def test_an_honest_entry_changed_to_unrecorded_is_refused_before_resolution(self):
        log, store, scores = self.whole_stage()
        honest = si.build([(store.results(), store.root)], scores)
        rec = s1.resolve(self.sched, honest, d.block_events(log, self.sched, {}, fx.listing(log)), block_log=log,
                         deployments=fx.listing(log))
        self.assertEqual(rec["summary"]["infrastructure_invalid_attempts"], 0)
        run = self.blocks[self.paired[0]][0]["run_id"]
        self.assertIs(honest[run]["results"]["recorded"], True)
        for field, value in FLIPS.items():
            if honest[run]["results"].get(field) == value:
                value = not value  # a boolean the capture already gives: its opposite
            with self.subTest(field=field):
                with self.assertRaisesRegex(s1.ContractError, "is not what its capture gives"):
                    si.build([(edited(store.results(), run, **{field: value}), store.root)], scores)
        for field, value in (("valid", False), ("invalid_reasons", ["model did not match"])):
            with self.subTest(field=field):  # refused as before, by the check against run-status.json
                with self.assertRaises(s1.ContractError):
                    si.build([(edited(store.results(), run, **{field: value}), store.root)], scores)
        # The command line refuses it too, and writes nothing.
        out = self.path("attempts.json")
        proc = a69.Base.cli(self, "-I", si.__file__, "--dispatch", edited(store.results(), run, recorded=False),
                            store.root, "--scores", scores, "--out", out)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("is not what its capture gives", proc.stderr)
        self.assertFalse(os.path.exists(out))

    def test_the_stop_file_is_what_the_store_holds(self):
        log, store, scores = self.whole_stage()
        with open(store.results(), encoding="utf-8") as h:
            record = json.load(h)
        record["stop_file"] = True  # the store has no sealed/STOP
        path = self.path("stop.json")
        with open(path, "w", encoding="utf-8") as h:
            json.dump(record, h)
        with self.assertRaisesRegex(s1.ContractError, "stop_file is not what the store holds"):
            si.build([(path, store.root)], scores)

    def test_the_resolver_refuses_attempts_that_did_not_come_through_the_check(self):
        log, store, scores = self.whole_stage()
        attempts = si.build([(store.results(), store.root)], scores)
        run = self.blocks[self.paired[0]][0]["run_id"]
        events = d.block_events(log, self.sched, {}, fx.listing(log))
        for name, change in (("no capture_record", lambda a: a[run].pop("capture_record")),
                             ("an entry changed after the check", lambda a: a[run]["results"].update(recorded=False))):
            with self.subTest(case=name):
                bad = copy.deepcopy(attempts)
                change(bad)
                with self.assertRaisesRegex(s1.ContractError, "capture_record|is not what its capture gives"):
                    s1.resolve(self.sched, bad, events, block_log=log, deployments=fx.listing(log))


class PerBlockResultsEntryTests(td.PerBlockStoreBase):
    """1.4 on a per-block store: the same rule, whatever the store kind."""

    def test_an_entry_changed_to_unrecorded_is_refused(self):
        block = next(b for b in self.stores if b != self.paired)
        store = self.stores[block]
        run = next(r["run_id"] for r in self.sched["runs"] if r["block"] == block)
        dispatches = [(s.results() if s is not store else edited(s.results(), run, recorded=False), s.root)
                      for s in self.stores.values()]
        with self.assertRaisesRegex(s1.ContractError, "is not what its capture gives"):
            si.build(dispatches, self.scores, self.log_bytes, self.sched)
        self.attempts()  # the honest stores pass


class ExactClosingTests(Base):
    """1.3 (GPT round 4): the closing rule matched only an outage or a limit exactly, and capture_decision reduced
    every launcher stop to "launcher", so a capture-proven timeout or a launcher failure could be logged as an operator
    STOP and move its runs into the operator class of the burden. Now every cause the capture establishes is matched
    exactly; a launcher stop whose exit code the capture does not record allows only the runner's closings for it,
    never an operator STOP (GPT's test gap 4). Each case is read by merge, analyze.py and the Stage 1 record."""

    KILLED = a69.B1OneEligibilityTests.KILLED
    TIMEOUT_REASON = a69.B1OneEligibilityTests.TIMEOUT_REASON

    def closing(self, stop, event, cause=None):
        """Block A (the first) closed after its first run: a STOP with `stop`, then `event` (stopped, or cancelled
        with `cause`); every other block ran."""
        a = self.order[0]
        head = [("started", a, None, None), ("stop", None, stop, None),
                (event, a, "stop" if event == "stopped" else cause, None), ("stop_cleared", None, None, "reviewed")]
        return head + [s for x in self.order[1:] for s in td.ran(x)]

    def readers(self, steps, shape):
        """{reader: None, or its refusal}: the log from `steps`, block A's first run captured as `shape` gives it,
        A's later runs never started."""
        log = self.log(steps)
        a = self.order[0]
        first, never = self.blocks[a][0], {r["run_id"] for r in self.blocks[a][1:]}
        listing = fx.listing(log)
        out = {}

        def ask(name, fn):
            try:
                fn()
                out[name] = None
            except (ValueError, analyze.AnalysisError) as exc:
                out[name] = str(exc)
        n = len(os.listdir(self.tmp))
        scores = self.path(f"scores-{n}")
        os.makedirs(scores)
        whole = ts.Stage1Store(self.tmp, f"whole-{n}", self.sched, scores, skip=never)
        shape(whole, first)
        ask("analyze", lambda: analyze.resolve_slots(self.sched, os.path.join(whole.root, "captures"), scores, log, {},
                                                     listing))
        ask("record", lambda: s1.resolve(self.sched, si.build([(whole.results(), whole.root)], scores),
                                         d.block_events(log, self.sched, {}, listing), block_log=log,
                                         deployments=listing))
        roots = []
        for block in self.order:
            store = ts.Stage1Store(self.tmp, f"b{n}-{block}", schedule.make_block_schedule(self.sched, block), scores,
                                   skip=never)
            with open(os.path.join(store.root, "sealed", schedule.BLOCK_LOG_NAME), "wb") as h:
                h.write(self.log_bytes)
            if block == a:
                shape(store, first)
            roots.append(store.root)
        ask("merge", lambda: d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, roots,
                                     self.path(f"merged-{n}"), {}, deployments=listing))
        return out

    def timeout(self, store, run):
        """Killed by the 2700 s timeout while the CLI was still retrying: the runner cancels with timeout."""
        store.native(run, status={"valid": False, "invalid_reasons": [self.TIMEOUT_REASON], "timed_out": True})
        fx.ended_on(store.cap(run), self.KILLED)

    @staticmethod
    def launcher(step):
        def shape(store, run):
            store.native(run, status={"valid": False, "invalid_reasons": [f"launcher stopped at step '{step}'"]})
        return shape

    def assert_refused(self, answers, text):
        for reader, answer in answers.items():
            with self.subTest(reader=reader):
                self.assertRegex(answer or "", text)

    def assert_accepted(self, answers):
        self.assertEqual(answers, {"analyze": None, "record": None, "merge": None})

    def test_a_capture_proven_timeout_is_never_an_operator_stop(self):
        self.assert_refused(self.readers(self.closing("operator", "stopped"), self.timeout),
                            "shows the session ended on timeout, so the runner cancels the block with timeout; the "
                            "log closes it stopped")
        self.assert_accepted(self.readers(self.closing("timeout", "cancelled", "timeout"), self.timeout))

    def test_a_launcher_failure_is_never_an_operator_stop(self):
        # A step that does not tell the exit code: only the runner's closings for it (exit 1, 2 or any other).
        build_home = self.launcher("build-home")
        self.assert_refused(self.readers(self.closing("operator", "stopped"), build_home),
                            # A6.11 (F2): after_run's own closings for the exits that leave the capture (1, 2, other)
                            "allows only the runner's closings cancelled unknown_error, stopped under a launcher_refused "
                            "STOP, stopped under a launcher_error STOP")
        self.assert_accepted(self.readers(self.closing("launcher_error", "stopped"), build_home))
        self.assert_accepted(self.readers(self.closing("unknown_error", "cancelled", "unknown_error"), build_home))
        # The token scan's stop is exactly an isolation failure (exit 21): no other STOP, operator or launcher.
        token_leak = self.launcher("token-leak")
        for stop in ("operator", "launcher_error"):
            with self.subTest(stop=stop):
                self.assert_refused(self.readers(self.closing(stop, "stopped"), token_leak),
                                    r"shows the launcher stopped it \(isolation_failure\), so the runner stops the "
                                    "block under a isolation_failure STOP")
        self.assert_accepted(self.readers(self.closing("isolation_failure", "stopped"), token_leak))

    def test_the_exact_launcher_causes_and_where_the_capture_cannot_tell(self):
        a = self.order[0]
        first = self.blocks[a][0]
        scores = self.path("scores-l")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, "launcher", self.sched, scores,
                               skip={r["run_id"] for r in self.blocks[a][1:]})
        capture = lambda rid: os.path.join(store.root, "captures", rid)  # noqa: E731
        unknown = (1, 2, d.OTHER_EXIT)  # A6.11 (F2): a step that does not tell the exit code
        for reasons, exits in (
                (["launcher stopped at step 'token-leak'"], (21,)),
                (["api_checks exit 3", "launcher stopped at step 'auth-check'"], (20,)),
                (["api_checks exit 99", "launcher stopped at step 'auth-check'"], unknown),  # never ran
                (["launcher stopped at step 'verify-pre'"], unknown)):
            with self.subTest(reasons=reasons):
                store.native(first, status={"valid": False, "invalid_reasons": reasons})
                self.assertEqual(d.possible_exits(store.cap(first)), exits)
                decision = {21: "isolation_failure", 20: "auth_blocked"}.get(exits[0])
                if decision == "auth_blocked":
                    for stop, ok in (("auth_blocked", True), ("launcher_error", False), ("operator", False)):
                        log = self.log(self.closing(stop, "stopped"))
                        self.assertEqual(d.closing_problem(log, self.sched, a, capture) is None, ok, stop)
        # A capture whose record is missing cannot tell why (a runner killed mid-run leaves the same): an operator
        # STOP or an interruption stands, never `completed` or a cause only a capture shows.
        os.remove(os.path.join(store.cap(first), "run-status.json"))
        self.assertIn("missing_record", [x["block_cause"]
                                         for x in d.capture_options(store.cap(first), first)["decisions"]])
        for steps, ok in ((self.closing("operator", "stopped"), True),
                          (self.closing("operator_cancel", "cancelled", "operator_cancel"), True),
                          (self.closing("sandbox_failure", "cancelled", "sandbox_failure"), False)):
            with self.subTest(closing=steps[2]):
                self.assertEqual(d.closing_problem(self.log(steps), self.sched, a, capture) is None, ok)

    def test_where_the_capture_cannot_tell_the_operator_stop_stands(self):
        # The block's first run captured and continuing, the next never started (the STOP came between them): the
        # operator STOP stands, as before; the capture cannot tell otherwise.
        steps = self.closing("operator", "stopped")
        self.assert_accepted(self.readers(steps, lambda store, run: None))


class DeploymentHistoryTests(Base):
    """1.2 (GPT round 4): the gate checked single use for the block it dispatches and for blocks logged not_started,
    but not for blocks that had started, and never bound an earlier outage dispatch record to its listed deployment,
    so it accepted histories every final reader refuses. One validator now serves both
    (schedule.check_deployment_history): in progress at the gate, final in final_block_states; only the current and
    later blocks differ (GPT's test gaps 2 and 3)."""

    def gate(self, block, steps, deployments, evidence=None):
        approval = td.filled(d.build_approval(self.sched, td.pins(), td.fake_delivery()))
        log0 = td.write_log(self.path(f"log0-{len(os.listdir(self.tmp))}"), self.sched, [])
        log_now = self.write(steps)
        return d.check_dispatch(block, approval, self.sched, log0, log_now, deployments, outage_evidence=evidence)

    def test_a_duplicate_deployment_of_an_earlier_completed_block_refuses_the_next_dispatch(self):
        first, second = self.order[:2]
        steps = td.ran(first)
        log = self.log(steps)
        honest = fx.listing(log, [fx.deployment("aqd-stage1-" + second, 50)])
        self.assertEqual(self.gate(second, steps, honest), [])
        twice = honest + [fx.deployment("aqd-stage1-" + first, 51)]
        reasons = self.gate(second, steps, twice)
        self.assertTrue(any(f"block {first} is in the block log, but its environment holds 2 deployments" in r
                            for r in reasons), reasons)
        # The final readers refuse the same history, on the finished log.
        final = self.log([s for x in self.order for s in td.ran(x)])
        with self.assertRaisesRegex(schedule.BlockLogError, f"block {first} is in the block log, but its environment "
                                                            "holds 2 deployments"):
            schedule.final_block_states(final, self.sched, None, fx.listing(final, [twice[-1]]))
        # An earlier started block with no deployment at all is refused too.
        self.assertTrue(any("holds 0 deployments" in r for r in self.gate(second, steps, honest[1:])))

    def test_an_earlier_dispatch_record_that_is_not_its_listed_deployment_refuses_the_next_dispatch(self):
        first, second = self.order[:2]
        steps = td.skipped(first)
        log = self.log(steps)
        ev = {first: fx.no_incident(log, first)}
        listing = fx.listing(log, [fx.deployment("aqd-stage1-" + second, 50)])
        self.assertEqual(self.gate(second, steps, listing, ev), [])
        for name, change in (("another ID", {"id": 77}), ("another created_at", {"created_at": "2026-12-01T11:11:11Z"})):
            with self.subTest(listing=name):
                bad = [dict(dep, **change) if dep["environment"] == "aqd-stage1-" + first else dep for dep in listing]
                reasons = self.gate(second, steps, bad, ev)
                self.assertTrue(any(f"block {first}'s outage evidence names a dispatch that is not its deployment in "
                                    "the listing" in r for r in reasons), reasons)

    def test_only_the_current_and_later_blocks_differ_between_the_modes(self):
        first, second, third = self.order[:3]
        steps = td.ran(first)
        log = self.log(steps)
        # A later block's environment may hold a deployment the gate refused: tolerated while the stage runs...
        later = fx.listing(log, [fx.deployment("aqd-stage1-" + second, 50), fx.deployment("aqd-stage1-" + third, 60)])
        self.assertEqual(self.gate(second, steps, later), [])
        schedule.check_deployment_history(log, self.sched, later, current=second)
        # ...and refused by the final readers while the log never started that block.
        with self.assertRaisesRegex(schedule.BlockLogError, f"aqd-stage1-({second}|{third}), but the block log never "
                                                            "started"):
            schedule.check_deployment_history(log, self.sched, later)
        # The block being dispatched holds exactly its own deployment.
        with self.assertRaisesRegex(schedule.BlockLogError, f"block {second} is being dispatched, but its environment "
                                                            "holds 2 deployments"):
            schedule.check_deployment_history(log, self.sched, later + [fx.deployment("aqd-stage1-" + second, 51)],
                                              current=second)


class TerminalErrorTests(Base):
    """1.5 (GPT round 4): the claim had the run's digests, its session end and its session times, not its actual
    error, so a run error at any time inside the session and the incident was accepted. Now the capture's facts carry
    the session's actual terminal error (type, HTTP status, request ID, time: outage_evidence.terminal_error), and the
    run's error must be exactly it; a capture that does not establish it makes the outage not eligible."""

    SESSION = ("2026-12-01T10:00:00Z", "2026-12-01T10:16:00Z")

    def capture(self, transcript):
        cap = self.path(f"cap-{len(os.listdir(self.tmp))}")
        os.makedirs(os.path.join(cap, "driver"))
        with open(os.path.join(cap, "run-status.json"), "w") as h:
            json.dump(dict({"valid": False, "invalid_reasons": [fx.PROVIDER_REASON]}, **fx.session(self.SESSION)), h)
        fx.ended_on(cap, transcript)
        return cap

    def record(self, cap, error_at, **kw):
        """Evidence for block B01 citing `error_at`, its claim the capture's own facts (as part B's job builds it)."""
        return fx.evidence(self.order[0], error_at=error_at, window=("2026-12-01T10:00:00Z", "2026-12-01T10:20:00Z"),
                           cited=oe.capture_facts(cap), **kw)

    def test_gpts_example_a_time_inside_the_session_is_not_the_actual_error(self):
        # The session 10:00-10:16; the incident resolved at 10:05; the actual terminal overload at 10:15.
        cap = self.capture(fx.outage_transcript("2026-12-01T10:15:00Z"))
        self.assertEqual(oe.capture_facts(cap)["terminal_error"], fx.terminal("2026-12-01T10:15:00Z"))
        attempt = fx.attempt(start="2026-12-01T10:00:00Z", end="2026-12-01T10:20:00Z")
        resolved = "2026-12-01T10:05:00Z"
        with self.assertRaisesRegex(oe.EvidenceError, "not its cited run's actual terminal error"):
            oe.verify(self.record(cap, "2026-12-01T10:04:00Z", resolved=resolved), self.order[0], attempt)
        with self.assertRaises(oe.EvidenceError):  # the actual error is after the incident: not eligible either
            oe.verify(self.record(cap, "2026-12-01T10:15:00Z", resolved=resolved), self.order[0], attempt)
        # A claim that the error was at 10:04 passes the record alone, but is not the capture: every reader that
        # reads the capture refuses it (claim_problem).
        forged = self.record(cap, "2026-12-01T10:04:00Z", resolved=resolved)
        forged["cited_run"]["terminal_error"] = fx.terminal("2026-12-01T10:04:00Z")
        oe.verify(forged, self.order[0], attempt)  # the fixtures' test-only attestation hook is set here
        self.assertRegex(oe.claim_problem(forged, oe.capture_facts(cap)), "terminal_error")

    def test_the_terminal_error_is_the_last_retry_and_its_claim_has_its_shape(self):
        two = fx.outage_transcript("2026-12-01T10:05:00Z").replace(
            '{"type": "system", "subtype": "api_retry"',
            '{"type": "system", "subtype": "api_retry", "error": "overloaded", "error_type": "api_error", '
            '"error_status": 500, "request_id": "req_early", "timestamp": "2026-12-01T10:02:00Z"}\n'
            '{"type": "system", "subtype": "api_retry"', 1)
        cap = self.capture(two)
        self.assertEqual(oe.capture_facts(cap)["terminal_error"], fx.terminal("2026-12-01T10:05:00Z"))
        attempt = fx.attempt(start="2026-12-01T10:00:00Z", end="2026-12-01T10:20:00Z")
        record = self.record(cap, "2026-12-01T10:05:00Z")
        record["cited_run"]["terminal_error"] = {"utc": "2026-12-01T10:05:00Z"}
        with self.assertRaisesRegex(oe.EvidenceError, "terminal_error is not null or an object"):
            oe.verify(record, self.order[0], attempt)

    def test_a_capture_that_does_not_establish_the_error_is_never_eligible(self):
        attempt = fx.attempt(start="2026-12-01T10:00:00Z", end="2026-12-01T10:20:00Z")
        for name, transcript in (("no time", fx.outage_transcript()),
                                 ("no HTTP status", fx.outage_transcript("2026-12-01T10:05:00Z", status=None)),
                                 ("no type", fx.outage_transcript("2026-12-01T10:05:00Z", error_type=None))):
            with self.subTest(case=name):
                cap = self.capture(transcript)
                with self.assertRaisesRegex(oe.EvidenceError, "does not establish the actual terminal error"):
                    oe.verify(self.record(cap, "2026-12-01T10:05:00Z"), self.order[0], attempt)
        cap = self.capture(fx.outage_transcript("2026-12-01T10:05:00Z"))
        oe.verify(self.record(cap, "2026-12-01T10:05:00Z"), self.order[0], attempt)  # established and equal
        for name, change in (("type", {"error_type": "api_error"}), ("status", {"http_status": 503}),
                             ("request ID", {"request_id": "req_other"})):
            with self.subTest(differs=name):
                record = self.record(cap, "2026-12-01T10:05:00Z")
                record["run_error"].update(change)
                with self.assertRaisesRegex(oe.EvidenceError, "not its cited run's actual terminal error"):
                    oe.verify(record, self.order[0], attempt)


def ts_blocks(sched):
    out = {}
    for r in sorted(sched["runs"], key=lambda r: r["order"]):
        out.setdefault(r["block"], []).append(r)
    return out


if __name__ == "__main__":
    unittest.main()
