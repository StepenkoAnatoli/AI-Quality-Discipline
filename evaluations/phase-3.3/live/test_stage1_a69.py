"""Regression tests for A6.9 (STAGE1-RECORD.md section 12): the fixes from the independent review of 6932857 (B1 to
B8) and the external review of the same head (G2 to G8), one class per finding. Offline: no model, no network; the
status-page incidents are synthetic (a6_fixtures.py)."""
import copy
import hashlib
import json
import os
import re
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
import analyze  # noqa: E402
import outage_evidence as oe  # noqa: E402
import schedule  # noqa: E402
import stage1_dispatch as d  # noqa: E402
import stage1_inputs as si  # noqa: E402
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
        self.log_bytes = self.write(steps, sched)  # the last log written, for the command lines
        return schedule.parse_block_log(self.log_bytes)

    def control(self, block):
        return next(r for r in self.blocks[block] if r["group"] == "control")

    def treatment(self, block):
        return next(r for r in self.blocks[block] if r["group"] == "treatment")

    def cli(self, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, *args], capture_output=True, text=True, env=env)

    def timed(self, steps, sched=None):
        """A log whose steps carry their own times: (event, block, cause, note, utc). Returns it parsed."""
        sched = sched or self.sched
        path = self.path(f"timed-{len(os.listdir(self.tmp))}")
        d.append_log(path, "opened", note=f"seed={sched['seed']}", utc="2026-12-01T10:00:00Z")
        for event, block, cause, note, utc in steps:
            d.append_log(path, event, block, cause, note, utc=utc)
        with open(path, "rb") as h:
            return schedule.parse_block_log(h.read())

    def attempts(self, sched=None, special=None, skip=()):
        """Every run recorded clean (fully correct), but those in `special` ({run_id: entry}) and `skip` (never ran)."""
        out = {}
        for r in (sched or self.sched)["runs"]:
            if r["run_id"] in skip:
                continue
            entry = copy.deepcopy((special or {}).get(r["run_id"], tr.ok(True)))
            entry["results"].update(run_id=r["run_id"], task=r["task"], group=r["group"])
            out[r["run_id"]] = tr.stamp_v2(entry)
        return out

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
        deps = self.dump("deployments.json", fx.listing(schedule.load_block_log(log_path)))
        proc = self.cli(os.path.join(LIVE, "stage1_dispatch.py"), "block-events", "--log", log_path, "--schedule",
                        sched_path, "--out", self.path("events.json"), "--outage-evidence", twice,
                        "--deployments", deps)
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


class B1SessionEndTests(Base):
    """B1 (the honest failure): a run the 2700 s timeout killed while the CLI was still retrying overloads is a
    timeout, never an external_outage; any resource-constraint retry makes a resource constraint; and the runner's
    external_outage needs the run's own record to agree, so the runner, the resolver and the eligibility check never
    disagree about one run."""

    TIMEOUT_REASON = "provider, billing or session error (infrastructure failure)"  # cc_adapter.analyse_transcript

    def transcript(self, *events, tail=None):
        path = self.path(f"t-{len(os.listdir(self.tmp))}.ndjson")
        with open(path, "w") as h:
            for e in ({"type": "system", "subtype": "init"}, {"type": "assistant", "message": {"content": []}}) + events:
                h.write(json.dumps(e) + "\n")
            if tail:
                h.write(tail)
        return path

    def retry(self, error):
        return {"type": "system", "subtype": "api_retry", "error": error}

    def capture(self, transcript, reasons):
        block = self.order[1]
        sub = schedule.make_block_schedule(self.sched, block)
        store = ts.Stage1Store(self.tmp, f"s{len(os.listdir(self.tmp))}", sub, self.path("scores"), skip=["x"])
        run = sub["runs"][0]
        store.native(run, status={"valid": not reasons, "invalid_reasons": list(reasons), "timed_out": True})
        shutil.copy(transcript, os.path.join(store.cap(run), "driver", "transcript.ndjson"))
        return store.cap(run), run

    def test_a_session_killed_while_retrying_overloads_is_a_timeout(self):
        killed = self.transcript(self.retry("overloaded"), self.retry("overloaded"))
        cut = self.transcript(self.retry("overloaded"), tail='{"type": "system", "subt')  # the kill cut a line
        for path in (killed, cut):
            with self.subTest(path=os.path.basename(path)):
                self.assertEqual(d.classify_session(path), "timeout")
        cap, run = self.capture(killed, [self.TIMEOUT_REASON])
        out = d.after_run(1, cap, run["run_id"], run["task"], run["group"], False)
        self.assertEqual(out, {"action": "stop", "block_event": "cancelled", "block_cause": "timeout",
                               "stop_cause": "timeout"})
        self.assertEqual(s1.CAUSE_CLASS["timeout"], "interruption")  # never replaced
        entry = tr.invalid(self.TIMEOUT_REASON)
        entry["results"].update(run_id=run["run_id"], task=run["task"], group=run["group"])
        self.assertEqual(s1.run_cause(run, tr.stamp_v2(entry)["results"], None, None),
                         ("infrastructure", "run_invalid"))
        # A killed session that was not retrying is a valid timeout outcome, as before.
        self.assertIsNone(d.classify_session(self.transcript()))

    def test_any_resource_retry_makes_a_resource_constraint(self):
        error = {"type": "result", "subtype": "error_during_execution", "is_error": True}
        for name, events, cause in (
                ("rate limits, then overloads", [self.retry("rate_limit"), self.retry("overloaded"), error],
                 "rate_limit"),
                ("an overload text after a rate limit", [self.retry("rate_limit"),
                                                         dict(error, result="API Error: 529 Overloaded")],
                 "rate_limit"),
                ("killed after rate limits and overloads", [self.retry("rate_limit"), self.retry("overloaded")],
                 "rate_limit"),
                ("a usage limit retry, then overloads", [self.retry("You've hit your usage limit"),
                                                         self.retry("overloaded"), error], "usage_limit")):
            with self.subTest(case=name):
                self.assertEqual(d.classify_session(self.transcript(*events)), cause)
        self.assertEqual(d.classify_session(self.transcript(self.retry("overloaded"), error)), "external_outage")

    def test_an_outage_needs_the_runs_own_record_to_agree(self):
        path = self.path("outage.ndjson")
        with open(path, "w") as h:
            h.write(fx.OUTAGE_TRANSCRIPT)
        for reasons, cause in (([], "unknown_error"), (["api_checks exit 1"], "unknown_error"),
                               ([fx.PROVIDER_REASON], "external_outage")):
            with self.subTest(reasons=reasons):
                cap, run = self.capture(path, reasons)
                self.assertEqual(d.after_run(1, cap, run["run_id"], run["task"], run["group"], False)["block_cause"],
                                 cause)


class G6StopCutSandboxTests(Base):
    """G6: a STOP-cut block that also had a sandbox failure is counted under its STOP's class; the sandbox failure is
    kept as a separate diagnostic (the attempt's flag, sandbox_failures, decision 7's STOP)."""

    def test_a_stop_cut_block_with_a_sandbox_failure_keeps_its_stops_class(self):
        b = self.paired[0]
        steps = []
        for x in self.order:
            # A6.12: a launcher's STOP, which the runner's decision establishes (an operator's is classed unknown).
            steps += [("started", x, None, None), ("stop", None, "launcher_error", None), ("stopped", x, "stop", None),
                      ("stop_cleared", None, None, "reviewed")] if x == b else td.ran(x)
        log = self.log(steps)
        attempts = self.attempts()
        attempts[self.control(b)["run_id"]]["results"]["placeholders_not_empty"] = [".env"]
        fx.with_runner_decisions(attempts, log, self.sched)
        rec = s1.resolve(self.sched, attempts, d.block_events(log, self.sched, None, fx.listing(log)), block_log=log, deployments=fx.listing(log))
        s = rec["summary"]
        self.assertEqual(s["infrastructure_invalid_by_class"],
                         {"launcher_infrastructure": {"control": 1, "treatment": 1}})
        self.assertEqual((s["infrastructure_invalid_attempts"], s["cut_by_stop"], rec["blocks"][b]), (2, 2, "stopped"))
        self.assertEqual(s["sandbox_failures"], 1)  # the separate diagnostic
        self.assertIs(rec["stop_required"], True)  # decision 7's STOP still holds until the review
        flagged = {a["run_id"]: a["sandbox_failure"] for a in rec["attempts"] if a["block"] == b}
        self.assertEqual(flagged, {self.control(b)["run_id"]: True, self.treatment(b)["run_id"]: False})


class B7StopCutClassTests(Base):
    """B7 (a test gap): a block cut by one STOP, which was then cleared, keeps that STOP's class when the stage ends
    under a different STOP; the class is never read from the STOP in force at the end."""

    def test_the_class_is_the_cutting_stops_even_when_the_stage_ends_under_another(self):
        first, last = self.order[0], self.order[-1]
        steps = [("started", first, None, None), ("stop", None, "isolation_failure", None),
                 ("stopped", first, "stop", None), ("stop_cleared", None, None, "reviewed")]
        steps += [s for x in self.order[1:-1] for s in td.ran(x)]
        steps += [("started", last, None, None), ("stop", None, "operator", None), ("stopped", last, "stop", None)]
        log = self.log(steps)
        events = d.block_events(log, self.sched, None, fx.listing(log))
        self.assertEqual(events[first], {"state": "cancelled", "cause": "stop", "stop_cause": "isolation_failure"})
        self.assertEqual(events[last], {"state": "cancelled", "cause": "stop", "stop_cause": "operator"})
        attempts = fx.with_runner_decisions(self.attempts(), log, self.sched)
        s = s1.resolve(self.sched, attempts, events, block_log=log, deployments=fx.listing(log))["summary"]
        by_class = {c: sum(v.values()) for c, v in s["infrastructure_invalid_by_class"].items()}
        # A6.12 (GPT round 5, finding 2): no runner decision establishes an operator's STOP, so its class is unknown.
        self.assertEqual(by_class, {"launcher_infrastructure": len(self.blocks[first]),
                                    "unknown": len(self.blocks[last])})


class ScopeWithProviderErrorTests(Base):
    """The breaker's note, confirmed: an invalid run with both the scope reason and a provider error (or a launcher
    stop) was unattributed, so it neither cancelled its block nor counted in the burden. It is infrastructure."""

    def test_an_infrastructure_mark_beside_the_scope_reason_is_infrastructure(self):
        import analyze
        mode = s1.SCOPE_OUTCOME_MODE
        b = self.paired[0]
        for mark, cause in ((fx.PROVIDER_REASON, "provider_error"), ("launcher stopped at step 'x'",
                                                                       "launcher_stopped")):
            with self.subTest(cause=cause):
                mixed = tr.invalid(s1.SCOPE_REASON, mark)
                mixed["results"].update(validity_mode=mode, scope_violation=True)
                attempts = self.attempts(special={self.control(b)["run_id"]: mixed})
                self.assertIsNone(s1.mode_contradiction(attempts[self.control(b)["run_id"]]["results"]))
                runs = [dict(r, block="b1") for r in self.blocks[b]]
                rec = s1.resolve({"runs": runs}, {r["run_id"]: attempts[r["run_id"]] for r in runs},
                                 {"b1": tr.done()})
                control = next(x for x in rec["slots"] if x["group"] == "control")
                self.assertEqual((control["disposition"], control["cause"]), ("infrastructure", cause))
                self.assertEqual(rec["blocks"]["b1"], "infrastructure_invalid")  # its block is cancelled (D4)
                self.assertEqual(rec["summary"]["infrastructure_invalid_attempts"], 2)  # and both count
                status = {"valid": False, "invalid_reasons": [s1.SCOPE_REASON, mark]}
                self.assertEqual(analyze.stage1_infrastructure_cause(status), cause)  # analyze.py's block rule agrees
        other = tr.invalid(s1.SCOPE_REASON, "no export analysed")  # any other mix stays unattributed
        other["results"].update(run_id="x", task="H4", group="control")
        self.assertEqual(s1.run_cause({"run_id": "x", "task": "H4", "group": "control"},
                                      tr.stamp_v2(other)["results"], None, None),
                         ("unattributed", "scope_violation_with_other_reasons"))


class G5MergeVerdictDueTests(td.PerBlockStoreBase):
    """G5: merge refuses a final log whose replacement verdict is still due (log["due"])."""

    def test_merge_refuses_a_log_with_a_verdict_due(self):
        seq = td.sealed_sequence(self.sched)
        upto = seq[:seq.index(self.paired) + 1]
        due_log = self.snapshots[self.paired]  # the log as the paired block's dispatch closed it: no verdict yet
        self.assertEqual(schedule.parse_block_log(due_log)["due"], self.paired)
        stores = [self.stores[b].root for b in upto if b in self.stores]
        with self.assertRaisesRegex(d.DispatchError, "verdict is still due"):
            d.merge(schedule.schedule_bytes(self.first_version()), due_log, stores, self.path("m-due"),
                    self.evidence, deployments=fx.listing(schedule.parse_block_log(due_log)))
        self.assertFalse(os.path.exists(self.path("m-due")))


class B4AnalyzeNeedsTheLogTests(Base):
    """B4: analyze.py refuses a Stage 1 schedule without its block log (as stage1_record.py does); before, a block
    the log cancelled for a usage limit counted as valid slots when the log was left out."""

    def test_a_stage1_schedule_is_never_analysed_without_its_block_log(self):
        scores = self.path("scores")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, "stage1", self.sched, scores)  # every run recorded valid
        b = next(x for x in self.paired if self.blocks[x][0]["tier"] == "hard")
        fx.ended_on(store.cap(self.blocks[b][-1]), fx.USAGE_TRANSCRIPT)  # its last run hit the usage limit
        steps = []
        for x in self.order:
            steps += [("started", x, None, None), ("stop", None, "usage_limit", None),
                      ("cancelled", x, "usage_limit", None), ("stop_cleared", None, None, td.COOL)] \
                if x == b else td.ran(x)
        log_path = self.path("final-block-log.jsonl")
        td.write_log(log_path, self.sched, steps)
        cmd = [os.path.join(HARNESS, "analyze.py"), "--schedule", store.schedule_path, "--captures",
               os.path.join(store.root, "captures"), "--scores", scores, "--allow-incomplete"]
        proc = self.cli(*cmd, "--out", self.path("r0.json"))
        self.assertEqual(proc.returncode, 3)
        self.assertIn("final block log", proc.stdout)
        self.assertFalse(os.path.exists(self.path("r0.json")))
        deps = self.dump("deployments.json", fx.listing(schedule.load_block_log(log_path)))
        proc = self.cli(*cmd, "--out", self.path("r1.json"), "--block-log", log_path, "--deployments", deps)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout.startswith("INCOMPLETE: 26 valid, 2 invalid"), proc.stdout)


class OutageStage(Base):
    """A whole Stage 1 store whose first block was cancelled by an external outage; its cited control run's capture
    is written as given; the verdict, then every other block, follow in the log (and the replacement block when the
    verdict is `replaced`)."""

    def stage(self, verdict, transcript=fx.OUTAGE_TRANSCRIPT, reasons=(fx.PROVIDER_REASON,), claim=None):
        b = self.order[0]
        cited = self.blocks[b][0]  # the block's first run, where the outage ended it; the runner spends no other
        lost = {r["run_id"] for r in self.blocks[b][1:]}
        sched = copy.deepcopy(self.sched)
        if verdict and verdict[0] == "replaced":
            schedule.add_block_replacement(sched, b, "outage")
        cause = getattr(self, "closing_cause", "external_outage")
        head = [("started", b, None, None), ("stop", None, cause, None), ("cancelled", b, cause, None)] \
            + ([verdict] if verdict else []) + [("stop_cleared", None, None, "reviewed")]
        rest = [x for x in self.order[1:]] + ([b + "-R"] if verdict and verdict[0] == "replaced" else [])
        log = self.log(head + [s for x in rest for s in td.ran(x)], sched)
        scores = self.path(f"scores-{len(os.listdir(self.tmp))}")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, f"store-{len(os.listdir(self.tmp))}", sched, scores, skip=lost)
        att = schedule.block_attempt(log, b)
        store.native(cited, status=dict({"valid": not reasons, "invalid_reasons": list(reasons), "timed_out": True},
                                        **fx.session((att["start_utc"], att["end_utc"]))))
        path = os.path.join(store.cap(cited), "driver", "transcript.ndjson")
        if transcript == fx.OUTAGE_TRANSCRIPT:  # A6.10 (1.5): its terminal error at the time the record cites
            transcript = fx.outage_transcript(att["start_utc"])
        if transcript is None:
            os.remove(path)
        else:
            with open(path, "w") as h:
                h.write(transcript)
        ev = fx.for_attempt(log, b, run_id=cited["run_id"], capture=store.cap(cited))
        if claim is not None:  # a dict, or (A6.10) a function of the block attempt
            ev["cited_run"].update(claim(att) if callable(claim) else claim)
        self.b, self.cited, self.lost = b, cited, lost
        return sched, log, store, scores, ({b: ev} if verdict else {}), head

    def readers(self, sched, log, store, scores, ev, head):
        """Each reader's answer on one stage: None when it accepts it, else the refusal's text."""
        out = {}

        def ask(name, fn):
            try:
                fn()
                out[name] = None
            except (ValueError, analyze.AnalysisError) as exc:
                out[name] = str(exc)
        ask("final_block_states", lambda: schedule.final_block_states(log, sched, ev, fx.listing(log)))
        ask("resolver", lambda: s1.resolve(sched, si.build([(store.results(), store.root)], scores),
                                           d.block_events(log, sched, ev, fx.listing(log)), outage_evidence_by_block=ev,
                                           block_log=log, deployments=fx.listing(log)))
        ask("analyze", lambda: analyze.resolve_slots(sched, os.path.join(store.root, "captures"), scores, log, ev, fx.listing(log)))
        approval = td.filled(d.build_approval(sched, td.pins(), td.fake_delivery()))
        deps = [td.deployment("aqd-stage1-" + x, i) for i, x in enumerate(self.order[:2], start=1)]
        reasons = d.check_dispatch(self.order[1], approval, sched, self.write([], sched), self.write(head, sched),
                                   deps, outage_evidence=ev)
        out["gate"] = "; ".join(reasons) or None
        return out


class B1OneEligibilityTests(OutageStage):
    """B1 / G4: one eligibility computation everywhere, which includes the cited run's own record and its transcript.
    The gate decides from the record's claim about its cited run; every reader that sees the capture checks the claim
    against it. Breaker r1: the run killed by the timeout while still retrying overloads deadlocked the stage."""

    TIMEOUT_REASON = "provider, billing or session error (infrastructure failure)"
    KILLED = "".join(json.dumps(e) + "\n" for e in (
        {"type": "system", "subtype": "init"}, {"type": "assistant", "message": {"content": []}},
        {"type": "system", "subtype": "api_retry", "error": "overloaded"},
        {"type": "system", "subtype": "api_retry", "error": "overloaded"}))

    def test_the_honest_timeout_case_resolves_the_same_way_everywhere(self):
        # The runner now cancels the block with `timeout` (an interruption): no verdict is due; every reader agrees.
        self.closing_cause = "timeout"
        answers = self.readers(*self.stage(None, self.KILLED, (self.TIMEOUT_REASON,)))
        self.assertEqual(answers, {"final_block_states": None, "resolver": None, "analyze": None, "gate": None})
        # The log the runner wrote before A6.9 (external_outage): its honest claim gives not_eligible wherever the
        # verdict is computed from the claim, and every reader that sees the capture refuses the closing itself
        # (B3b): analyze.py, and the resolver on the whole-stage store's attempts (the review of ad9883c).
        self.closing_cause = "external_outage"
        answers = self.readers(*self.stage(("not_replaced", self.order[0], "not_eligible", None), self.KILLED,
                                           (self.TIMEOUT_REASON,)))
        self.assertEqual({k: v for k, v in answers.items() if k not in ("analyze", "resolver")},
                         {"final_block_states": None, "gate": None})
        for name in ("analyze", "resolver"):
            with self.subTest(reader=name):
                self.assertRegex(answers[name] or "", "no capture of its runs shows")
        # `replaced` is refused by every reader, the gate included: no verdict pleases one and not another.
        answers = self.readers(*self.stage(("replaced", self.order[0], None, "x"), self.KILLED,
                                           (self.TIMEOUT_REASON,)))
        for name, answer in answers.items():
            with self.subTest(reader=name):
                self.assertRegex(answer or "", "not replacement-eligible|no capture of its runs shows")

    def test_cli_evidence_citing_a_clean_run_is_never_eligible(self):
        clean = '{"type": "result", "subtype": "success", "is_error": false, "result": "done"}\n'
        sched, log, store, scores, ev, head = self.stage(("not_replaced", self.order[0], "not_eligible", None),
                                                         clean, ())
        self.assertEqual(ev[self.b]["cited_run"]["recorded_cause"], "not_infrastructure")
        with self.assertRaisesRegex(ValueError, "not replacement-eligible: its cited run's own record"):
            schedule.replace_block_verified(copy.deepcopy(self.sched), self.b, "x", log, ev[self.b])
        # A claim that the clean run ended on the provider error is refused wherever the capture is read.
        false = lambda att: {"recorded_cause": "provider_error", "session_end": "external_outage",  # noqa: E731
                             "terminal_error": fx.terminal(att["start_utc"])}  # A6.10 (1.5): all it would need
        answers = self.readers(*self.stage(("replaced", self.order[0], None, "x"), clean, (), claim=false))
        self.assertIsNone(answers["gate"])  # the gate cannot see the capture: it decides from the claim
        for name in ("resolver", "analyze"):  # analyze.py also recomputes the closing (B3b) from the clean capture
            with self.subTest(reader=name):
                self.assertRegex(answers[name] or "", "does not match the run's capture|no capture of its runs shows")

    def test_analyze_checks_the_cited_runs_transcript(self):
        # G4: analyze.py read the cited run's run-status.json but not its transcript, so a direct analyze.py run
        # accepted a replacement whose transcript was missing or clean.
        clean = '{"type": "result", "subtype": "success", "is_error": false, "result": "done"}\n'
        for name, transcript in (("missing", None), ("clean", clean)):
            with self.subTest(transcript=name):
                sched, log, store, scores, ev, head = self.stage(
                    ("replaced", self.order[0], None, "x"), transcript,
                    claim=lambda att: {"session_end": "external_outage", "transcript_sha256": "b2" * 32,
                                       "terminal_error": fx.terminal(att["start_utc"])})
                with self.assertRaisesRegex(analyze.AnalysisError, "does not match the run's capture|no capture of "
                                                                   "its runs shows"):
                    analyze.resolve_slots(sched, os.path.join(store.root, "captures"), scores, log, ev, fx.listing(log))


class B2GitHubBindingTests(Base):
    """B2 / G3 (breaker r3): GitHub-sourced evidence is bound to a GitHub-caused failure and to times the operator does
    not write. A cited run with no record is a runner loss, never eligible; a block that started has no recorded field
    that shows a GitHub-caused failure yet, so its GitHub evidence is never eligible; a block that never started needs
    its dispatch's own GitHub record, and the error must lie inside that record's times, not only the log's."""

    INCIDENT = ("2026-12-03T14:30:00Z", "2026-12-03T16:00:00Z")
    RAW = dict(started=INCIDENT[0], resolved=INCIDENT[1], incident_id="inc-gh-1")

    def raw(self):
        return fx.raw_incident("inc-gh-1", "Actions", "https://www.githubstatus.com", *self.INCIDENT)

    def test_a_runner_loss_logged_late_is_never_a_github_outage(self):
        p = self.paired[0]
        before = [s for x in self.order[:self.order.index(p)] for s in td.ran(x)]
        times = [f"2026-12-01T10:{i + 1:02d}:00Z" for i in range(len(before))]
        log = self.timed([s + (u,) for s, u in zip(before, times)] + [
            ("started", p, None, None, "2026-12-01T11:00:00Z"),
            # two days later, during a GitHub incident, the operator logs the closing
            ("stop", None, "external_outage", None, "2026-12-03T15:00:00Z"),
            ("cancelled", p, "external_outage", None, "2026-12-03T15:00:00Z")])
        att = schedule.block_attempt(log, p)
        lost = self.blocks[p][1]
        missing = oe.capture_facts(self.path("never-recorded"))  # the runner was lost: no capture at all
        self.assertEqual(missing["recorded_cause"], "no_record")
        record = fx.github_evidence(p, run_id=lost["run_id"], window=(att["start_utc"], att["end_utc"]),
                                    error_at="2026-12-03T14:45:00Z", cited=missing, raw=self.raw(), **self.RAW)
        record["dispatch"] = None
        with self.assertRaisesRegex(ValueError, "runner loss"):
            schedule.replace_block_verified(copy.deepcopy(self.sched), p, "x", log, record)
        recorded = dict(missing, recorded_cause="launcher_stopped", run_status_sha256="c3" * 32,
                        session_started_utc=att["start_utc"], session_ended_utc=att["end_utc"])
        with self.assertRaisesRegex(ValueError, "GitHub-caused failure"):
            schedule.replace_block_verified(copy.deepcopy(self.sched), p, "x", log, dict(record, cited_run=recorded))

    def test_a_never_started_block_is_bound_to_its_dispatch_record(self):
        first = self.order[0]
        # The operator spent the block's environment on day 1 (the dispatch failed before its first run) and logs
        # it not_started two days later, during a GitHub incident: the log's window is two days long.
        log = self.timed([("not_started", first, "external_outage", None, "2026-12-03T15:00:00Z"),
                          ("stop", None, "external_outage", None, "2026-12-03T15:00:00Z")])
        att = schedule.block_attempt(log, first)
        window = (att["start_utc"], att["end_utc"])
        self.assertEqual(window, ("2026-12-01T10:00:00Z", "2026-12-03T15:00:00Z"))

        def record(dispatch, error_at="2026-12-03T14:45:00Z"):
            return fx.github_evidence(first, window=window, error_at=error_at, raw=self.raw(), dispatch=dispatch,
                                      **self.RAW)
        day1 = fx.dispatch_record(first, ("2026-12-01T10:05:00Z", "2026-12-01T10:09:00Z"), "2026-12-01T10:08:00Z")
        cases = {
            "no dispatch record": (record(None), "dispatch's own GitHub record"),
            "the true dispatch, an error two days later": (record(day1), "not the dispatch record's own failure"),
            "an error inside the true dispatch, before the incident": (
                record(day1, "2026-12-01T10:08:00Z"), "not inside the incident"),
            "a dispatch record of another block": (record(fx.dispatch_record(
                self.order[1], window, "2026-12-03T14:45:00Z")), "environment"),
            "a re-run attempt": (record(fx.dispatch_record(first, window, "2026-12-03T14:45:00Z", run_attempt=2)),
                                 "first attempt"),
            "an error outside the dispatch's own interval": (record(fx.dispatch_record(
                first, ("2026-12-03T14:50:00Z", "2026-12-03T14:59:00Z"), "2026-12-03T14:45:00Z")),
                "inside the dispatch's own interval"),
        }
        for name, (rec, why) in cases.items():
            with self.subTest(case=name):
                with self.assertRaisesRegex(oe.EvidenceError, why):
                    oe.verify(rec, first, att)
        # A dispatch that really failed during the incident: its own record's times hold the error.
        honest = fx.dispatch_record(first, ("2026-12-03T14:40:00Z", "2026-12-03T14:50:00Z"), "2026-12-03T14:45:00Z")
        oe.verify(record(honest), first, att)


class B3aEvidenceMissingTests(Base):
    """B3 (a) (breaker r2): leaving an eligible block's evidence record out turned its verdict into not_eligible and
    moved the cap to later blocks, so the operator chose. A missing record is a refusal ("evidence missing"); only a
    record that fails verification gives not_eligible."""

    def stage(self, replaced):
        a, b, c = self.order[:3]
        sched = copy.deepcopy(self.sched)
        for x in replaced:
            schedule.add_block_replacement(sched, x, "outage")
        log = schedule.parse_block_log(ts.outage_log(self.path("log-" + "".join(replaced)), sched, None,
                                                     replaced=replaced, fail={x: "external_outage" for x in (a, b, c)}))
        ev = {x: fx.for_attempt(log, x, run_id=self.control(x)["run_id"]) for x in (a, b, c)}
        return sched, log, ev

    def test_withholding_an_eligible_blocks_record_is_refused(self):
        a, b, c = self.order[:3]
        sched, log, ev = self.stage((a, b))
        schedule.final_block_states(log, sched, ev, fx.listing(log))  # the honest log: a and b replaced, c cap_reached
        sched, log, ev = self.stage((b, c))  # the operator's log: a not_eligible, b and c replaced
        with self.assertRaisesRegex(schedule.BlockLogError, "give replaced"):
            schedule.final_block_states(log, sched, ev, fx.listing(log))
        withheld = {x: ev[x] for x in (b, c)}
        for name, read in (
                ("final_block_states", lambda: schedule.final_block_states(log, sched, withheld, fx.listing(log))),
                ("check_replacement_verdicts (the gate, merge)",
                 lambda: schedule.check_replacement_verdicts(log, withheld, sched)),
                ("block-events", lambda: d.block_events(log, sched, withheld, fx.listing(log))),
                ("the resolver", lambda: s1.resolve(sched, {}, {}, outage_evidence_by_block=withheld,
                                                    block_log=log, deployments=fx.listing(log)))):
            with self.subTest(reader=name):
                with self.assertRaisesRegex(ValueError, "evidence missing"):
                    read()
        # A record that fails verification (no matching incident) gives not_eligible, as before.
        failed = dict(withheld, **{a: fx.no_incident(log, a, run_id=self.control(a)["run_id"])})
        schedule.final_block_states(log, sched, failed, fx.listing(log))


class G2ProvenanceTests(OutageStage):
    """G2 (owner decision of 2026-12-01, "Signed fetch + public re-check (Recommended)"): the incident JSON is
    official only through a signed fetch. A record needs its provenance; every offline check of it holds; and the
    attestation is unverified in part A, so every record is not eligible there. The test-only hook that marks the
    fixtures' synthetic attestation verified cannot be reached from a command line or production code."""

    GPT = ('{"page":{"url":"https://status.anthropic.com"},"incident":{"id":"fabricated-incident",'
           '"started_at":"2026-12-01T10:00:00Z","resolved_at":null,"components":[{"name":"Claude API '
           '(api.anthropic.com)"}]}}')
    UNVERIFIED = "dd" * 32  # an attestation bundle nobody verified

    def edit(self, record, path, value):
        r = copy.deepcopy(record)
        target = r
        for k in path[:-1]:
            target = target[k]
        target[path[-1]] = value
        return r

    def test_gpts_fabricated_incident_is_refused(self):
        b, att = self.order[0], fx.attempt()
        fabricated = fx.evidence(b, raw=self.GPT, incident_id="fabricated-incident", started="2026-12-01T10:00:00Z",
                                 resolved=None)
        with self.assertRaisesRegex(oe.EvidenceError, "no provenance"):
            oe.verify(dict(fabricated, provenance=None), b, att)
        signed = fx.seal(fabricated)  # even a well-formed fetch record: its attestation is nobody's
        signed["provenance"]["attestation"]["bundle_sha256"] = self.UNVERIFIED
        with self.assertRaisesRegex(oe.EvidenceError, "attestation is unverified"):
            oe.verify(signed, b, att)

    def test_each_offline_check_of_the_fetch_refuses(self):
        b, att = self.order[0], fx.attempt()
        good = fx.evidence(b)
        oe.verify(good, b, att)  # the fixtures' attestation, which only the test-only hook accepts
        url = "https://status.anthropic.com/api/v2/incidents/inc-test-0001.json"
        cases = {
            "no provenance": (("provenance",), None, "no provenance"),
            "another host": (("provenance", "request_url"), url.replace("status.anthropic.com", "status.example.com"),
                             "allowed official status host"),
            "the other provider's host": (("provenance", "request_url"),
                                          url.replace("status.anthropic.com", "www.githubstatus.com"),
                                          "allowed official status host"),
            "plain http": (("provenance", "request_url"), url.replace("https", "http"), "allowed official"),
            "a port": (("provenance", "request_url"), url.replace(".com/", ".com:8443/"), "allowed official"),
            "a query": (("provenance", "request_url"), url + "?x=1", "allowed official"),
            "a user": (("provenance", "request_url"), url.replace("https://", "https://u@"), "allowed official"),
            "a path naming another incident": (("provenance", "request_url"), url.replace("inc-test-0001", "inc-2"),
                                               "per-incident API URL of the cited incident"),
            "the list of incidents": (("provenance", "request_url"),
                                      "https://status.anthropic.com/api/v2/incidents.json", "per-incident API URL"),
            "a digest mismatch": (("provenance", "response_sha256"), "ee" * 32, "SHA-256 of the raw JSON"),
            "a digest that is not hex": (("provenance", "response_sha256"), "x", "SHA-256 of the raw JSON"),
            "fetched before the attempt closed": (("provenance", "fetched_utc"), "2026-12-01T10:19:59Z",
                                                  "before the block attempt closed"),
            "a run ID of zero": (("provenance", "attestation", "workflow_run_id"), 0, "workflow run ID"),
            "a run ID that is text": (("provenance", "attestation", "workflow_run_id"), "8000000001",
                                      "workflow run ID"),
            "a boolean run ID": (("provenance", "attestation", "workflow_run_id"), True, "workflow run ID"),
            "a workflow path outside the workflows": (("provenance", "attestation", "workflow_path"), "run.yml",
                                                      "workflow path"),
            "a short commit": (("provenance", "attestation", "workflow_commit"), "c0ffee", "40-hex commit"),
            "a bundle digest that is not hex": (("provenance", "attestation", "bundle_sha256"), "b", "bundle"),
            "an unverified attestation": (("provenance", "attestation", "bundle_sha256"), self.UNVERIFIED,
                                          "attestation is unverified"),
        }
        for name, (path, value, why) in cases.items():
            with self.subTest(case=name):
                with self.assertRaisesRegex(oe.EvidenceError, why):
                    oe.verify(self.edit(good, path, value), b, att)
        # Fetched after the verdict entry (when the log gives one): refused; at the verdict's time: accepted.
        with self.assertRaisesRegex(oe.EvidenceError, "after the block's replacement verdict"):
            oe.verify(good, b, dict(att, verdict_utc="2026-12-01T10:19:59Z"))
        oe.verify(good, b, dict(att, verdict_utc="2026-12-01T10:20:00Z"))
        # The allow-list holds the Anthropic page's new host too, by an explicit entry.
        oe.verify(self.edit(good, ("provenance", "request_url"), url.replace("anthropic", "claude")), b, att)

    def unverified(self, verdict):
        sched, log, store, scores, ev, head = self.stage(verdict)
        ev[self.b]["provenance"]["attestation"]["bundle_sha256"] = self.UNVERIFIED
        return sched, log, store, scores, ev, head

    def test_an_unverified_attestation_gives_not_eligible_everywhere(self):
        answers = self.readers(*self.unverified(("not_replaced", self.order[0], "not_eligible", None)))
        self.assertEqual(answers, {"final_block_states": None, "resolver": None, "analyze": None, "gate": None})
        answers = self.readers(*self.unverified(("replaced", self.order[0], None, "x")))
        for name, answer in answers.items():
            with self.subTest(reader=name):
                self.assertRegex(answer or "", "not replacement-eligible: the incident's attestation is unverified")

    def test_the_hook_is_unreachable_outside_the_tests(self):
        production = []
        for root in (HARNESS, LIVE):
            for name in sorted(os.listdir(root)):
                if name.endswith(".py") and not name.startswith("test_") and name not in ("a6_fixtures.py",
                                                                                         "h5_fixtures.py"):
                    with open(os.path.join(root, name), encoding="utf-8") as h:
                        production.append((name, h.read()))
        self.assertGreater(len(production), 20)
        for name, text in production:
            with self.subTest(module=name):
                # No production module imports the fixtures, nor names the hook (outage_evidence defines it).
                self.assertIsNone(re.search(r"^\s*(import|from)\s+a6_fixtures", text, re.M))
                self.assertFalse(name != "outage_evidence.py" and "_ATTESTATION_VERIFIER" in text)
        source = dict(production)["outage_evidence.py"]
        self.assertEqual(source.count("_ATTESTATION_VERIFIER = "), 1)  # its definition: None
        self.assertIn("_ATTESTATION_VERIFIER = None", source)
        self.assertIsNone(re.search(r"os\.environ|getenv", source))  # no environment variable reaches it
        # A fresh process (as every command line is) has no verifier, so the same perfect record is refused there.
        proc = self.cli("-I", "-c", f"import sys; sys.path.insert(0, {HARNESS!r}); import outage_evidence as o; "
                                    "print(o._ATTESTATION_VERIFIER)")
        self.assertEqual(proc.stdout.strip(), "None")
        b = self.order[0]
        log_path = self.path("log.jsonl")
        td.write_log(log_path, self.sched, [("started", b, None, None), ("stop", None, "external_outage", None),
                                            ("cancelled", b, "external_outage", None)])
        record = fx.for_attempt(schedule.load_block_log(log_path), b, run_id=self.control(b)["run_id"])
        schedule.replace_block_verified(copy.deepcopy(self.sched), b, "x", schedule.load_block_log(log_path), record)
        proc = self.cli(os.path.join(HARNESS, "schedule.py"), "replace-block", "--schedule",
                        self.dump("s.json", json.dumps(self.sched, indent=2) + "\n"), "--block", b, "--reason", "x",
                        "--block-log", log_path, "--outage-evidence", self.dump("ev.json", record))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("attestation is unverified", proc.stderr)


class G2MergeTests(td.PerBlockStoreBase):
    """G2 at merge: a replaced block whose record's attestation is unverified is not eligible there either."""

    def test_merge_refuses_a_replacement_whose_attestation_is_unverified(self):
        ev = copy.deepcopy(self.evidence)
        ev[self.paired]["provenance"]["attestation"]["bundle_sha256"] = "dd" * 32
        roots = [s.root for s in self.stores.values()]
        with self.assertRaisesRegex(d.DispatchError, "not replacement-eligible: the incident's attestation is "
                                                     "unverified"):
            d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, roots, self.path("m"), ev, deployments=fx.listing(schedule.parse_block_log(self.log_bytes)))


class B3bClosingTests(Base):
    """B3 (b) (breaker r2b): the block log's closing entry is the operator's; a block whose run ended on an outage
    could be logged `stop operator` + `stopped`, so no verdict was ever due. merge and the analysis (stage1_inputs.py,
    analyze.py) recompute each closed block's runner decision from its captures, with after_run's own function, and
    refuse a closing that does not match."""

    def stage(self, closing, transcript, reasons=(fx.PROVIDER_REASON,)):
        """Block A (the first) ended at its first run with `transcript`; logged with `closing` steps; every other
        block ran. A whole store with A's later runs never started."""
        a = self.order[0]
        steps = closing(a) + [s for x in self.order[1:] for s in td.ran(x)]
        log = self.log(steps)
        scores = self.path(f"scores-{len(os.listdir(self.tmp))}")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, f"st-{len(os.listdir(self.tmp))}", self.sched, scores,
                               skip={r["run_id"] for r in self.blocks[a][1:]})
        att = schedule.block_attempt(log, a)
        first = self.blocks[a][0]
        store.native(first, status=dict({"valid": not reasons, "invalid_reasons": list(reasons)},
                                        **fx.session((att["start_utc"] or "2026-12-01T10:00:00Z",
                                                      att["end_utc"] or "2026-12-01T10:20:00Z"))))
        fx.ended_on(store.cap(first), transcript)
        return a, log, store, scores

    def analyze(self, log, store, scores, ev=None):
        return analyze.resolve_slots(self.sched, os.path.join(store.root, "captures"), scores, log, ev or {}, fx.listing(log))

    def test_an_outage_relabelled_as_an_operator_stop_is_refused(self):
        relabelled = lambda a: [("started", a, None, None), ("stop", None, "operator", None),  # noqa: E731
                                ("stopped", a, "stop", None), ("stop_cleared", None, None, "reviewed")]
        a, log, store, scores = self.stage(relabelled, fx.OUTAGE_TRANSCRIPT)
        self.assertIsNone(log["due"])  # no verdict is ever due for it in the log
        cap = store.cap(self.blocks[a][0])
        self.assertEqual(d.after_run(1, cap, self.blocks[a][0]["run_id"], self.blocks[a][0]["task"],
                                     self.blocks[a][0]["group"], False)["block_cause"], "external_outage")
        with self.assertRaisesRegex(analyze.AnalysisError, "ended on external_outage, so the runner cancels the "
                                                           "block with external_outage; the log closes it stopped"):
            self.analyze(log, store, scores)
        # The closing the runner gives (cancelled external_outage, then its verdict) passes the closing check.
        honest = lambda a: [("started", a, None, None), ("stop", None, "external_outage", None),  # noqa: E731
                            ("cancelled", a, "external_outage", None), ("not_replaced", a, "not_eligible", None),
                            ("stop_cleared", None, None, "reviewed")]
        a, log, store, scores = self.stage(honest, fx.OUTAGE_TRANSCRIPT)
        self.analyze(log, store, scores, {a: fx.no_incident(log, a, run_id=self.blocks[a][0]["run_id"],
                                                            capture=store.cap(self.blocks[a][0]))})

    def test_the_runner_decision_is_a_function_of_the_capture(self):
        # A STOP file no longer hides how the session ended: an outage or a limit the capture shows decides first.
        a, log, store, scores = self.stage(lambda a: [("started", a, None, None), ("stop", None, "operator", None),
                                                      ("stopped", a, "stop", None),
                                                      ("stop_cleared", None, None, "reviewed")], fx.OUTAGE_TRANSCRIPT)
        first = self.blocks[a][0]
        decide = lambda stop: d.after_run(1, store.cap(first), first["run_id"], first["task"],  # noqa: E731
                                          first["group"], stop)
        self.assertEqual((decide(True)["block_cause"], decide(False)["block_cause"]),
                         ("external_outage", "external_outage"))
        fx.ended_on(store.cap(first), fx.USAGE_TRANSCRIPT)
        self.assertEqual(decide(True)["block_cause"], "usage_limit")
        # The Bash sandbox that could not start (the launcher's exit 22) reads the same from the capture.
        with open(os.path.join(store.cap(first), "export-checks.json"), "w") as h:
            json.dump({"group": first["group"], "sandbox_failures": 1, "tool_counts": {}}, h)
        self.assertEqual(d.run_decision(store.cap(first), first["run_id"], first["task"], first["group"])
                         ["block_cause"], "sandbox_failure")
        self.assertEqual(d.after_run(22, store.cap(first), first["run_id"], first["task"], first["group"], False)
                         ["block_cause"], "sandbox_failure")

    def test_the_closing_rules(self):
        a = self.order[0]
        runs = self.blocks[a]
        cut = {"started": [("started", a, None, None)]}
        closings = {
            "completed": cut["started"] + [("completed", a, None, None)],
            "stopped": cut["started"] + [("stop", None, "operator", None), ("stopped", a, "stop", None)],
            "operator_cancel": cut["started"] + [("stop", None, "operator_cancel", None),
                                                 ("cancelled", a, "operator_cancel", None)],
            "usage_limit": cut["started"] + [("stop", None, "usage_limit", None),
                                             ("cancelled", a, "usage_limit", None)],
        }
        logs = {k: self.log(v) for k, v in closings.items()}
        root = self.path("caps")
        for r in runs:
            os.makedirs(os.path.join(root, r["run_id"]))
        scores = self.path("scores-x")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, "rules", self.sched, scores)  # every run recorded clean

        def problem(name, capture=lambda rid: store.cap(next(r for r in runs if r["run_id"] == rid))):
            return d.closing_problem(logs[name], self.sched, a, capture)
        # Every run continued: completed, or an interruption after the runs; never a cause no capture shows.
        for name in ("completed", "stopped", "operator_cancel"):
            with self.subTest(runs="continued", closing=name):
                self.assertIsNone(problem(name))
        self.assertRegex(problem("usage_limit"), "which no capture of its runs shows")
        # The last run ended on a usage limit: only `cancelled usage_limit`.
        fx.ended_on(store.cap(runs[-1]), fx.USAGE_TRANSCRIPT)
        self.assertIsNone(problem("usage_limit"))
        for name in ("completed", "stopped", "operator_cancel"):
            with self.subTest(runs="usage limit", closing=name):
                self.assertRegex(problem(name), "ended on usage_limit")
        # A run with no capture closes the block (an interruption): never completed.
        missing = lambda rid: self.path("none-" + rid)  # noqa: E731
        self.assertRegex(problem("completed", missing), "the log completes it")
        self.assertIsNone(problem("operator_cancel", missing))
        if len(runs) == 2:  # a run captured after the run at which the runner closed the block
            fx.ended_on(store.cap(runs[0]), fx.USAGE_TRANSCRIPT)
            self.assertRegex(problem("usage_limit"), "a run has a capture after")


class B3bMergeTests(td.PerBlockStoreBase):
    """B3 (b) at merge and stage1_inputs.py: the closing is recomputed from the per-block store's captures."""

    def test_merge_and_the_inputs_recompute_the_closing(self):
        cited = self.blocks[self.paired][0]
        fx.ended_on(self.stores[self.paired].cap(cited), fx.USAGE_TRANSCRIPT)  # the run ended on a usage limit
        roots = [s.root for s in self.stores.values()]
        message = "ended on usage_limit, so the runner cancels the block with usage_limit"
        with self.assertRaisesRegex(d.DispatchError, message):
            d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, roots, self.path("m"), self.evidence, deployments=fx.listing(schedule.parse_block_log(self.log_bytes)))
        with self.assertRaisesRegex(s1.ContractError, message):
            self.attempts()


class WholeStageClosingTests(OutageStage):
    """The review of ad9883c (the shape of G4): the closing recompute (B3b) ran in merge, analyze.py and
    stage1_inputs.py's per-block branch only. A whole-stage Stage 1 store (merge's output, or one built by hand) was
    read by stage1_inputs.py "exactly as before", and stage1_record.py never recomputed a closing, so on the same store
    and final log the Stage 1 record accepted what analyze.py refused. stage1_inputs.py now records every attempt's
    runner decision, recomputed from its capture, and the resolver applies the one closing rule to them
    (stage1_record.closing_rule), whatever the store."""

    KILLED, TIMEOUT_REASON = B1OneEligibilityTests.KILLED, B1OneEligibilityTests.TIMEOUT_REASON
    RELABEL = "ended on external_outage, so the runner cancels the block with external_outage; the log closes it stopped"

    def older_log(self):
        """Breaker r1: the session the timeout killed while still retrying, logged `cancelled external_outage` (the
        runner's decision before A6.9) with its honest claim and the not_eligible verdict."""
        self.closing_cause = "external_outage"
        return self.stage(("not_replaced", self.order[0], "not_eligible", None), self.KILLED, (self.TIMEOUT_REASON,))

    def relabelled(self, honest=False):
        """Breaker r2 (b): block A's first run ended on an outage (its provider error recorded); the log closes A as
        an operator STOP cut, so no verdict is ever due (or, honest, as the runner does). A whole store, A's later runs
        never started. Returns (sched, log, store, scores, evidence)."""
        a = self.order[0]
        closing = [("started", a, None, None), ("stop", None, "external_outage", None),
                   ("cancelled", a, "external_outage", None), ("not_replaced", a, "not_eligible", None),
                   ("stop_cleared", None, None, "reviewed")] if honest else \
            [("started", a, None, None), ("stop", None, "operator", None), ("stopped", a, "stop", None),
             ("stop_cleared", None, None, "reviewed")]
        a, log, store, scores = B3bClosingTests.stage(self, lambda _: closing, fx.OUTAGE_TRANSCRIPT)
        first = self.blocks[a][0]
        ev = {a: fx.no_incident(log, a, run_id=first["run_id"], capture=store.cap(first))} if honest else {}
        return self.sched, log, store, scores, ev

    def resolve(self, sched, log, store, scores, ev):
        """stage1_inputs.build on the whole-stage store (no final log needed, as before), then the resolver."""
        attempts = si.build([(store.results(), store.root)], scores)
        return s1.resolve(sched, attempts, d.block_events(log, sched, ev, fx.listing(log)), outage_evidence_by_block=ev,
                          block_log=log, deployments=fx.listing(log))

    def command_lines(self, sched, log, store, scores, ev):
        """stage1_inputs.py, then stage1_record.py, each in its own process. Returns stage1_record.py's process."""
        attempts, out = self.path(f"att-{len(os.listdir(self.tmp))}.json"), self.path(f"rec-{len(os.listdir(self.tmp))}")
        proc = self.cli("-I", si.__file__, "--dispatch", store.results(), store.root, "--scores", scores, "--out",
                        attempts)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        log_path = self.path(f"final-{len(os.listdir(self.tmp))}.jsonl")
        with open(log_path, "wb") as h:
            h.write(self.log_bytes)
        sched_path = self.dump(f"sched-{len(os.listdir(self.tmp))}.json", json.dumps(sched, indent=2) + "\n")
        blocks = self.dump(f"blocks-{len(os.listdir(self.tmp))}.json", d.block_events(log, sched, ev, fx.listing(log)))
        deps = self.dump(f"deps-{len(os.listdir(self.tmp))}.json", fx.listing(log))
        evidence = self.dump(f"ev-{len(os.listdir(self.tmp))}.json", ev)
        # A6.11 (F3): stage1_record.py builds the attempts from the store itself, never from an attempts file.
        proc = self.cli("-I", s1.__file__, "--schedule", sched_path, "--dispatch", store.results(), store.root,
                        "--scores", scores, "--blocks", blocks, "--block-log", log_path, "--deployments", deps,
                        "--outage-evidence", evidence, "--out", out)
        self.assertEqual(os.path.exists(out), proc.returncode == 0)
        return proc

    def test_the_older_log_is_refused_by_the_record_as_by_analyze(self):
        sched, log, store, scores, ev, _ = self.older_log()
        self.assertIsNone(store.schedule.get("block"))  # a whole-stage store: no block schedule, no own block log
        self.assertFalse(os.path.exists(os.path.join(store.root, "sealed", schedule.BLOCK_LOG_NAME)))
        message = "block B01: the log cancels it with external_outage, which no capture of its runs shows"
        with self.assertRaisesRegex(analyze.AnalysisError, message):
            analyze.resolve_slots(sched, os.path.join(store.root, "captures"), scores, log, ev, fx.listing(log))
        with self.assertRaisesRegex(s1.ContractError, message):
            self.resolve(sched, log, store, scores, ev)
        proc = self.command_lines(sched, log, store, scores, ev)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn(message, proc.stderr)

    def test_the_relabelled_outage_is_refused_by_the_record_as_by_analyze(self):
        sched, log, store, scores, ev = self.relabelled()
        self.assertIsNone(log["due"])  # no verdict is ever due for it in the log
        with self.assertRaisesRegex(analyze.AnalysisError, self.RELABEL):
            analyze.resolve_slots(sched, os.path.join(store.root, "captures"), scores, log, ev, fx.listing(log))
        with self.assertRaisesRegex(s1.ContractError, self.RELABEL):
            self.resolve(sched, log, store, scores, ev)
        proc = self.command_lines(sched, log, store, scores, ev)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn(self.RELABEL, proc.stderr)

    def test_the_runners_own_closings_still_resolve(self):
        # The honest logs of both cases (the timeout; the outage cancelled, then not eligible: no incident matched).
        self.closing_cause = "timeout"
        honest = self.stage(None, self.KILLED, (self.TIMEOUT_REASON,))[:5]
        self.resolve(*honest)
        self.assertEqual(self.command_lines(*honest).returncode, 0)
        honest = self.relabelled(honest=True)
        rec = self.resolve(*honest)
        self.assertEqual(rec["blocks"][self.order[0]], "infrastructure_invalid")
        proc = self.command_lines(*honest)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_attempts_without_the_runner_decision_are_refused(self):
        sched, log, store, scores, ev = self.relabelled(honest=True)
        attempts = si.build([(store.results(), store.root)], scores)
        first = self.blocks[self.order[0]][0]["run_id"]
        # A6.12: a capture without the runner's decision record gives after_run's decisions without a STOP file.
        self.assertEqual(attempts[first]["runner_options"],
                         {"recorded": False, "decisions": [fx.runner_decision("external_outage")]})
        events = d.block_events(log, sched, ev, fx.listing(log))
        stop = fx.runner_decision("external_outage")
        for name, value in (("missing", None), ("malformed", {"recorded": False, "decisions": [{"action": "stop"}]}),
                            ("a list", [stop]), ("empty", {"recorded": False, "decisions": []}),
                            ("an int for a bool", {"recorded": 0, "decisions": [stop]}),
                            ("two recorded", {"recorded": True, "decisions": [stop, fx.runner_decision()]}),
                            ("an extra key", {"recorded": False, "decisions": [stop], "note": "x"})):
            with self.subTest(decision=name):
                bad = copy.deepcopy(attempts)
                if value is None:
                    del bad[first]["runner_options"]  # attempts written before A6.12
                else:
                    bad[first]["runner_options"] = value
                with self.assertRaisesRegex(s1.ContractError, "no well-formed runner_options"):
                    s1.resolve(sched, bad, events, outage_evidence_by_block=ev, block_log=log,
                               deployments=fx.listing(log))
        # A run with no attempt at all reads as a run without a capture, as analyze.py reads a missing capture: the
        # outage the log names is then shown by no capture, and refused.
        withheld = {k: v for k, v in attempts.items() if k != first}
        with self.assertRaisesRegex(s1.ContractError, "which no capture of its runs shows"):
            s1.resolve(sched, withheld, events, outage_evidence_by_block=ev, block_log=log, deployments=fx.listing(log))
        # So is a completed block one of whose runs has no attempt (its capture withheld): the record refuses it as
        # analyze.py refuses the same store without that capture.
        done = self.blocks[self.order[1]][0]["run_id"]
        message = f"block {self.order[1]}: the log completes it, but the runner closes it at {done} \\(no capture\\)"
        withheld = {k: v for k, v in attempts.items() if k != done}
        with self.assertRaisesRegex(s1.ContractError, message):
            s1.resolve(sched, withheld, events, outage_evidence_by_block=ev, block_log=log, deployments=fx.listing(log))
        shutil.rmtree(store.cap(self.blocks[self.order[1]][0]))
        with self.assertRaisesRegex(analyze.AnalysisError, message):
            analyze.resolve_slots(sched, os.path.join(store.root, "captures"), scores, log, ev, fx.listing(log))

    def test_the_resolver_never_reads_a_stage1_schedule_without_its_log(self):
        # The library call, as analyze.py's (B4): every check of the log (the closings among them) needs it.
        with self.assertRaisesRegex(s1.ContractError, "resolved with its final block log"):
            s1.resolve(self.sched, {}, {b: {"state": "completed"} for b in self.order})


class B5DeploymentListingTests(Base):
    """B5 (breaker r5): a block that was dispatched could be left out of the final log, which ending under a STOP then
    read as kept from starting (outside the burden). The archived deployment listing is a required input of every
    Stage 1 reader, and every aqd-stage1-* deployment belongs to a block the log shows started or not_started."""

    def cut(self, x):
        return [("started", x, None, None), ("stop", None, "usage_limit", None), ("cancelled", x, "usage_limit", None),
                ("stop_cleared", None, None, td.COOL)]

    def test_a_dispatched_block_left_out_of_the_log_is_refused(self):
        calib, last = self.calib[0], self.order[-1]
        body = [s for x in self.order[:-1] for s in (self.cut(x) if x == calib else td.ran(x))]
        honest = self.log(body + [("started", last, None, None), ("stop", None, "usage_limit", None),
                                  ("cancelled", last, "usage_limit", None)])
        doctored = self.log(body + [("stop", None, "operator", None)])  # the last block's dispatch left out
        listing = fx.listing(honest)  # GitHub's own record: the last block was dispatched
        self.assertEqual(schedule.final_block_states(honest, self.sched, None, listing)[last],
                         ("cancelled", "usage_limit"))
        skip = {r["run_id"] for r in self.blocks[last]}
        for name, read in (
                ("final_block_states", lambda: schedule.final_block_states(doctored, self.sched, None, listing)),
                ("block-events", lambda: d.block_events(doctored, self.sched, None, listing)),
                ("the resolver", lambda: s1.resolve(self.sched, self.attempts(skip=skip),
                                                    d.block_events(doctored, self.sched, None, fx.listing(doctored)),
                                                    block_log=doctored, deployments=listing))):
            with self.subTest(reader=name):
                with self.assertRaisesRegex(ValueError, f"aqd-stage1-{last}, but the block log never started"):
                    read()
        # The listing is required: a Stage 1 stage is never read without it.
        with self.assertRaisesRegex(schedule.BlockLogError, "deployment listing is required"):
            schedule.final_block_states(honest, self.sched)
        # And it agrees with the log the other way: one deployment for each block the log started (single use).
        with self.assertRaisesRegex(schedule.BlockLogError, "holds 2 deployments"):
            schedule.final_block_states(honest, self.sched, None, listing + [fx.deployment("aqd-stage1-" + last, 99)])
        with self.assertRaisesRegex(schedule.BlockLogError, "holds 0 deployments"):
            schedule.final_block_states(honest, self.sched, None, [x for x in listing
                                                                   if x["environment"] != "aqd-stage1-" + last])

    def test_a_never_started_blocks_dispatch_record_is_its_listed_deployment(self):
        first = self.order[0]
        log = self.log(td.skipped(first) + [s for x in self.order[1:] for s in td.ran(x)])
        record = fx.no_incident(log, first)  # its dispatch record names the block's deployment
        listing = fx.listing(log)
        schedule.final_block_states(log, self.sched, {first: record}, listing)
        for key, value in (("deployment_id", 4242), ("created_utc", "2026-12-01T09:00:00Z")):
            with self.subTest(changed=key):
                bad = copy.deepcopy(record)
                bad["dispatch"][key] = value
                # A6.11 (F4): the record's own dispatch check (verify) may refuse it first, as created before the
                # block became due; either way a refusal, never a verdict.
                with self.assertRaisesRegex(schedule.BlockLogError,
                                            "not its deployment in the listing|before its block became due"):
                    schedule.final_block_states(log, self.sched, {first: bad}, listing)


class B8StaleTextTests(unittest.TestCase):
    """B8: the code's own text no longer says that replace-block leaves eligibility to the resolver, or that a block
    cut by STOP may be replaced."""

    def test_the_stale_sentences_are_gone(self):
        with open(os.path.join(HARNESS, "analyze.py"), encoding="utf-8") as h:
            analyze_source = h.read()
        for name, text in (("schedule.py", schedule.__doc__), ("stage1_record.py", s1.__doc__),
                           ("analyze.py", analyze_source)):
            with self.subTest(module=name):
                self.assertNotIn("resolver's check", text)
                self.assertNotIn("or one cut by STOP, may be replaced", text)
                self.assertNotIn("infrastructure-invalid or stopped", text)
        self.assertIn("the one eligibility check", schedule.__doc__)


class G8ContractTests(unittest.TestCase):
    """G8: A6.8 removed and renamed summary fields, so the record's contract is v6. A6.12 added the record's
    attempts_source (GPT round 5, choice 9), so it is v7."""

    def test_the_contract_is_v6(self):
        self.assertEqual(s1.CONTRACT, "STAGE1-RECORD.md v7")
        runs = tr.pair("b1")
        attempts = {r["run_id"]: tr.ok(True) for r in runs}
        r = tr.Stage1RecordTests.resolve(self, runs, attempts, {"b1": tr.done()})
        self.assertEqual(r["contract"], "STAGE1-RECORD.md v7")
        for gone in ("infrastructure_invalid_rate", "infrastructure_rate_denominator"):
            self.assertNotIn(gone, r["summary"])


class ClaimRuleTests(Base):
    """B1 (added after the broken-on-purpose pass): each rule of the cited-run claim, reached on its own, and the
    capture facts the claim is compared with."""

    def test_each_rule_of_the_claim(self):
        b, att = self.order[0], fx.attempt()
        good = fx.evidence(b)
        oe.verify(good, b, att)
        cases = {
            "the session did not end on an outage": ({"session_end": "rate_limit"}, "transcript shows rate_limit"),
            "the record is a run_invalid": ({"recorded_cause": "run_invalid"}, "own record shows run_invalid"),
            "no run status digest": ({"run_status_sha256": None}, "names no run status or no transcript"),
            "no transcript digest": ({"transcript_sha256": None}, "names no run status or no transcript"),
            "no session start": ({"session_started_utc": None}, "no session start and end"),
            "no session end": ({"session_ended_utc": None}, "no session start and end"),
            "an error before the session": ({"session_started_utc": "2026-12-01T10:05:01Z"},  # the error: 10:05
                                            "not inside its cited run's own session"),
            "an error after the session": ({"session_ended_utc": "2026-12-01T10:04:59Z",
                                            "session_started_utc": "2026-12-01T09:00:00Z"},
                                           "not inside its cited run's own session"),
            "a digest that is not hex": ({"run_status_sha256": "x"}, "not null or a SHA-256"),
            "an unknown recorded cause": ({"recorded_cause": "mystery"}, "not one capture_facts gives"),
            "an extra key": ({"note": "x"}, "claim keys"),
        }
        for name, (change, why) in cases.items():
            with self.subTest(case=name):
                record = copy.deepcopy(good)
                record["cited_run"].update(change)
                with self.assertRaisesRegex(oe.EvidenceError, why):
                    oe.verify(record, b, att)
        with self.assertRaisesRegex(oe.EvidenceError, "claim keys"):
            oe.verify(dict(good, cited_run=None), b, att)

    def test_the_capture_facts(self):
        cap = self.path("cap")
        os.makedirs(os.path.join(cap, "driver"))
        self.assertEqual(oe.capture_facts(cap), {"run_status_sha256": None, "transcript_sha256": None,
                                                 "recorded_cause": "no_record", "session_end": None,
                                                 "session_started_utc": None, "session_ended_utc": None,
                                                 "terminal_error": None})
        status = dict({"valid": False, "invalid_reasons": [fx.PROVIDER_REASON]},
                      **fx.session(("2026-12-01T10:00:00Z", "2026-12-01T10:20:00Z")))
        with open(os.path.join(cap, "run-status.json"), "w") as h:
            json.dump(status, h)
        for transcript, end in ((fx.OUTAGE_TRANSCRIPT, "external_outage"), (fx.USAGE_TRANSCRIPT, "usage_limit"),
                                (B1OneEligibilityTests.KILLED, "timeout"),
                                ('{"type": "result", "subtype": "success", "is_error": false}\n', None)):
            with self.subTest(session_end=end):
                fx.ended_on(cap, transcript)
                facts = oe.capture_facts(cap)
                self.assertEqual(facts["session_end"], end)
                self.assertEqual(facts["transcript_sha256"], hashlib.sha256(transcript.encode()).hexdigest())
        with open(os.path.join(cap, "run-status.json"), "rb") as h:
            self.assertEqual(facts["run_status_sha256"], hashlib.sha256(h.read()).hexdigest())
        self.assertEqual((facts["recorded_cause"], facts["session_started_utc"], facts["session_ended_utc"]),
                         ("provider_error", "2026-12-01T10:00:00Z", "2026-12-01T10:20:00Z"))
        for body, cause in (({"valid": True, "invalid_reasons": []}, "not_infrastructure"),
                            ({"valid": False, "invalid_reasons": ["api_checks exit 1"]}, "run_invalid"),
                            ({"valid": False, "invalid_reasons": ["launcher stopped at step 'x'"]}, "launcher_stopped"),
                            ({"valid": "no"}, "malformed")):
            with self.subTest(recorded_cause=cause):
                with open(os.path.join(cap, "run-status.json"), "w") as h:
                    json.dump(body, h)
                self.assertEqual(oe.capture_facts(cap)["recorded_cause"], cause)

    def test_the_resolver_refuses_a_cited_run_without_capture_facts(self):
        resolve, b, _ = tr.Stage1RecordTests.replaced_stage(self)
        resolve()  # the cited run's capture facts agree with the claim (a6_fixtures.with_capture_facts)
        with self.assertRaisesRegex(s1.ContractError, "has no capture facts"):
            resolve(capture=False)


class ClaimMergeTests(td.PerBlockStoreBase):
    """B1 at merge (added after the broken-on-purpose pass): a claim that differs from the capture only in a digest
    (the closing and the verdict agree) is refused there."""

    def test_merge_refuses_a_claim_that_is_not_the_capture(self):
        ev = copy.deepcopy(self.evidence)
        ev[self.paired]["cited_run"]["run_status_sha256"] = "c3" * 32
        roots = [s.root for s in self.stores.values()]
        listing = fx.listing(self.log)
        with self.assertRaisesRegex(d.DispatchError, "does not match the run's capture"):
            d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, roots, self.path("m"), ev,
                    deployments=listing)
        d.merge(schedule.schedule_bytes(self.sched), self.log_bytes, roots, self.path("m2"), self.evidence,
                deployments=listing)


class DispatchRecordRuleTests(Base):
    """B2 (added after the broken-on-purpose pass): the dispatch record's remaining rules, each on its own."""

    def test_the_dispatch_record_rules(self):
        b = self.order[0]
        skipped = fx.attempt("not_started")
        good = fx.github_evidence(b)
        oe.verify(good, b, skipped)
        early = copy.deepcopy(good)
        early["dispatch"]["created_utc"] = "2026-12-01T09:59:59Z"  # before the block became due
        with self.assertRaisesRegex(oe.EvidenceError, "before its block became due"):
            oe.verify(early, b, skipped)
        cli = fx.evidence(b, dispatch=fx.dispatch_record(b))  # a block that started has no dispatch record
        with self.assertRaisesRegex(oe.EvidenceError, "belongs to a block that never started"):
            oe.verify(cli, b, fx.attempt())

    def test_an_integer_longer_than_32_digits_is_unreadable(self):
        with self.assertRaisesRegex(oe.EvidenceUnreadable, "more than 32 digits"):
            oe.loads('{"n": ' + "9" * 33 + "}")
        self.assertEqual(oe.loads('{"n": ' + "9" * 32 + "}"), {"n": int("9" * 32)})


class ClosingRuleTests(Base):
    """B3 (b) (added after the broken-on-purpose pass): the order rule and the launcher's own stops, each on its own."""

    def store(self, name):
        scores = self.path("scores-" + name)
        os.makedirs(scores)
        return ts.Stage1Store(self.tmp, name, self.sched, scores)

    def test_no_run_has_a_capture_after_the_closing_run(self):
        p = self.paired[0]
        store = self.store("order")
        fx.ended_on(store.cap(self.blocks[p][0]), fx.USAGE_TRANSCRIPT)  # the first run hit the limit...
        log = self.log([("started", p, None, None), ("stop", None, "usage_limit", None),
                        ("cancelled", p, "usage_limit", None)])
        capture = lambda rid: os.path.join(store.root, "captures", rid)  # noqa: E731
        self.assertRegex(d.closing_problem(log, self.sched, p, capture), "a run has a capture after")  # ...the second ran
        shutil.rmtree(store.cap(self.blocks[p][1]))
        self.assertIsNone(d.closing_problem(log, self.sched, p, capture))

    def test_a_launcher_stop_is_a_stop_cut_whatever_the_session_shows(self):
        b = self.paired[0]
        store = self.store("launcher")
        first = self.blocks[b][0]
        shutil.rmtree(store.cap(self.blocks[b][1]))
        fx.ended_on(store.cap(first), fx.USAGE_TRANSCRIPT)
        log = self.log([("started", b, None, None), ("stop", None, "isolation_failure", None),
                        ("stopped", b, "stop", None)])
        capture = lambda rid: os.path.join(store.root, "captures", rid)  # noqa: E731
        # Exit 21 after the session: the token scan failed and the launcher rewrote the record at its step.
        store.native(first, status={"valid": False, "invalid_reasons": ["launcher stopped at step 'token-leak'"]})
        fx.ended_on(store.cap(first), fx.USAGE_TRANSCRIPT)
        # A6.10 (1.3), A6.11 (F2): the exact STOP the runner gives (the token scan: exit 21).
        self.assertEqual([x["stop_cause"] for x in d.capture_options(store.cap(first), first)["decisions"]],
                         ["isolation_failure"])
        self.assertIsNone(d.closing_problem(log, self.sched, b, capture))
        store.native(first)  # the launcher reached its end: the usage limit decides, never a STOP cut
        fx.ended_on(store.cap(first), fx.USAGE_TRANSCRIPT)
        self.assertRegex(d.closing_problem(log, self.sched, b, capture), "ended on usage_limit")


class ListingMergeTests(td.PerBlockStoreBase):
    """B5 at merge (added after the broken-on-purpose pass): merge reads the listing as every reader does."""

    def test_merge_needs_a_listing_that_agrees_with_the_log(self):
        roots = [s.root for s in self.stores.values()]
        final = schedule.schedule_bytes(self.sched)
        with self.assertRaisesRegex(d.DispatchError, "deployment listing is required"):
            d.merge(final, self.log_bytes, roots, self.path("m0"), self.evidence)
        extra = fx.listing(self.log, [fx.deployment("aqd-stage1-" + self.calib + "-R", 999)])
        with self.assertRaisesRegex(d.DispatchError, "never started"):
            d.merge(final, self.log_bytes, roots, self.path("m1"), self.evidence, deployments=extra)
        d.merge(final, self.log_bytes, roots, self.path("m2"), self.evidence, deployments=fx.listing(self.log))


if __name__ == "__main__":
    unittest.main()
