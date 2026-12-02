"""Tests for amendment A6 (STAGE1-RECORD.md section 12): the owner decisions of 2026-12-01 on Stage 1 replacement and
interruption policy. The cause taxonomy, replacement eligibility derived from outage evidence (never supplied), the
cap of 2 replacement blocks, the fixed-denominator infrastructure rate, and the stop rule by bounds. Offline: no
model, no network; the status-page incidents are synthetic (a6_fixtures.py)."""
import copy
import json
import os
import shutil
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
import stage1_record as s1  # noqa: E402
import test_stage1_dispatch as td  # noqa: E402  (its fixtures; its tests are not re-run from here)
import test_stage1_record as tr  # noqa: E402
import test_stage1_schedule as ts  # noqa: E402

COOL = td.COOL
UTC = td.UTC


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.sched = ts.stage1()
        self.blocks = ts.blocks_of(self.sched)
        self.order = list(self.blocks)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def log(self, steps, sched=None, name=None):
        return td.write_log(self.path(name or f"log-{len(os.listdir(self.tmp))}"), sched or self.sched, steps)

    def cut(self, block, cause, note=COOL, replaced=False):
        """A block cancelled by `cause` under its STOP; A6.8: after an external outage, its verdict first."""
        return [("started", block, None, None), ("stop", None, cause, None), ("cancelled", block, cause, None)] \
            + ([td.verdict(block, replaced)] if cause == "external_outage" else []) \
            + [("stop_cleared", None, None, note)]


class TaxonomyTests(Base):
    def test_the_causes_and_their_classes_are_shared(self):
        self.assertEqual(set(schedule.BLOCK_CANCEL_CAUSES), set(s1.BLOCK_INFRA_CAUSES))
        self.assertEqual(set(s1.CAUSE_CLASS), set(s1.BLOCK_INFRA_CAUSES))
        self.assertEqual({c for c, k in s1.CAUSE_CLASS.items() if k == "resource_constraint"},
                         set(schedule.RESOURCE_CAUSES))
        self.assertEqual({c for c, k in s1.CAUSE_CLASS.items() if k == "interruption"},
                         set(schedule.INTERRUPTION_CAUSES))
        self.assertEqual({c for c, k in s1.CAUSE_CLASS.items() if k == "external_outage"}, {schedule.OUTAGE_CAUSE})
        self.assertEqual((s1.MAX_REPLACEMENTS, schedule.MAX_REPLACEMENTS), (2, 2))
        self.assertNotIn("service_outage", s1.BLOCK_INFRA_CAUSES)

    def test_every_cancellation_stops_the_stage(self):
        b1 = self.order[0]
        for cause in schedule.BLOCK_CANCEL_CAUSES:
            with self.subTest(cause=cause):
                with self.assertRaisesRegex(d.DispatchError, "needs the stage STOP with that cause logged before it"):
                    self.log([("started", b1, None, None), ("cancelled", b1, cause, None)])
                self.log([("started", b1, None, None), ("stop", None, cause, None), ("cancelled", b1, cause, None)])

    def test_a_resource_stop_is_cleared_only_after_a_recorded_cool_down(self):
        b1 = self.order[0]
        for cause in schedule.RESOURCE_CAUSES:
            for note in ("reviewed", "cool-down until 2026-12-01T09:00:00Z", "cool-down until 2026-12-32T10:00:00Z",
                         "cool-down 2026-12-01T11:00:00Z"):
                with self.subTest(cause=cause, note=note):
                    with self.assertRaisesRegex(d.DispatchError, "cool-down"):
                        self.log(self.cut(b1, cause, note))
            self.log(self.cut(b1, cause, "cool-down until 2026-12-01T10:30:00Z; reviewed"))
        self.log(self.cut(b1, "unknown_error", "reviewed in git"))  # other STOPs need no cool-down

    def test_the_runner_stops_the_stage_on_every_cause(self):
        sub = schedule.make_block_schedule(self.sched, self.order[1])
        store = ts.Stage1Store(self.tmp, "s", sub, self.path("scores"), skip=["x"])
        run = sub["runs"][0]
        # A6.9 (B1): a session that ends on an error is recorded with the provider error (run_status.py), and an
        # outage is an outage only when that record agrees with the transcript.
        store.native(run, status={"valid": False, "invalid_reasons": [fx.PROVIDER_REASON]})
        cap = store.cap(run)
        transcript = os.path.join(cap, "driver", "transcript.ndjson")

        def ended(result, retries=()):
            with open(transcript, "w") as h:
                for e in [{"type": "system", "subtype": "init"}, {"type": "assistant", "message": {"content": []}}] \
                        + [{"type": "system", "subtype": "api_retry", "error": r} for r in retries] + [result]:
                    h.write(json.dumps(e) + "\n")
            return d.after_run(1, cap, run["run_id"], run["task"], run["group"], False)
        error = {"type": "result", "subtype": "error_during_execution", "is_error": True}
        for name, out, cause in (
                ("usage limit", ended(dict(error, result="You've hit your usage limit")), "usage_limit"),
                ("rate limit", ended(error, ["rate_limit"]), "rate_limit"),
                ("outage-type error", ended(error, ["overloaded"]), "external_outage"),
                ("unknown error", ended(dict(error, result="something else")), "unknown_error")):
            with self.subTest(case=name):
                self.assertEqual(out, {"action": "stop", "block_event": "cancelled", "block_cause": cause,
                                       "stop_cause": cause})
        os.remove(os.path.join(cap, "run-status.json"))
        self.assertEqual(d.after_run(0, cap, run["run_id"], run["task"], run["group"], False)["block_cause"],
                         "missing_record")


class EvidenceTests(Base):
    def test_a_valid_record_is_eligible_and_each_rule_refuses(self):
        b = self.order[0]
        att, skipped = fx.attempt(), fx.attempt("not_started")  # the block attempts the default windows match
        self.assertTrue(oe.eligible(fx.evidence(b), b, att))
        self.assertTrue(oe.eligible(fx.github_evidence(b), b, skipped))
        self.assertTrue(oe.eligible(fx.evidence(b, resolved=None), b, att))  # an ongoing incident
        # A6.10 (GPT round 4, 1.5): the run's error is its cited run's actual terminal error, whose HTTP status the
        # capture must establish; a record without one (and so a capture without one) is no longer eligible.
        self.assertFalse(oe.eligible(fx.evidence(b, http_status=None), b, att))

        def edit(record, path, value):
            r = copy.deepcopy(record)
            target = r
            for k in path[:-1]:
                target = target[k]
            target[path[-1]] = value
            return r
        good = fx.evidence(b)
        before = ("2026-12-01T08:00:00Z", "2026-12-01T09:00:00Z")
        after = ("2026-12-01T12:30:00Z", "2026-12-01T13:00:00Z")
        cases = {
            "a usage limit": (good, dict(att, cause="usage_limit")),
            "a rate limit": (good, dict(att, cause="rate_limit")),
            "an interruption": (good, dict(att, cause="operator_cancel")),
            "a STOP cut": (good, dict(att, state="stopped", cause="stop")),
            # A6.11 (F4): a consistent record (its claim's terminal error is the same error) is not eligible; the
            # same error edited into run_error alone contradicts the claim and is refused.
            "a rate-limit error type": (fx.evidence(b, error_type="rate_limit_error"), att),
            "HTTP 429": (fx.evidence(b, http_status=429), att),
            "a generic error": (fx.evidence(b, error_type="error"), att),
            "a rate-limit error type the claim does not show": (edit(good, ("run_error", "error_type"),
                                                                     "rate_limit_error"), att),
            "HTTP 429 the claim does not show": (edit(good, ("run_error", "http_status"), 429), att),
            "an unknown source": (edit(good, ("run_error", "source"), "runner"), att),
            "a CLI error without its run": (edit(good, ("run_id",), None), att),
            "a malformed run id": (edit(good, ("run_id",), "r-1"), att),
            "a boolean HTTP status": (edit(good, ("run_error", "http_status"), True), att),
            "a blank request id": (edit(good, ("run_error", "request_id"), " "), att),
            "a malformed error time": (edit(good, ("run_error", "utc"), "2026-12-01 10:05:00"), att),
            "another provider": (fx.evidence(b, provider="github", component="Actions"), att),
            "an irrelevant component": (fx.evidence(b, component="claude.ai"), att),
            # A6.9 (G2): where the JSON came from is the signed fetch's request URL, never page.url inside it.
            "another status page": (edit(good, ("provenance", "request_url"),
                                         "https://status.example.com/api/v2/incidents/inc-test-0001.json"), att),
            "another incident": (edit(good, ("incident", "incident_id"), "inc-other"), att),
            "a component the incident does not list": (edit(good, ("incident", "raw_json"),
                                                            fx.raw_incident(component="Claude Code")), att),
            "another start": (edit(good, ("incident", "started_utc"), "2026-12-01T09:00:00Z"), att),
            "another end": (edit(good, ("incident", "resolved_utc"), "2026-12-01T13:00:00Z"), att),
            "an end the raw incident lacks": (edit(good, ("incident", "resolved_utc"), None), att),
            "raw JSON that is not JSON": (edit(good, ("incident", "raw_json"), "{"), att),
            "raw JSON that is not text": (edit(good, ("incident", "raw_json"), {}), att),
            "an error outside the window": (fx.evidence(b, error_at="2026-12-01T11:00:00Z"), att),
            "a window before the incident": (fx.evidence(b, window=before, error_at="2026-12-01T08:30:00Z"),
                                             fx.attempt(start=before[0], end=before[1])),
            "a window after the incident": (fx.evidence(b, window=after, error_at="2026-12-01T12:45:00Z"),
                                            fx.attempt(start=after[0], end=after[1])),
            "a replacement block": (fx.evidence(b + "-R"), att),
            "another block": (fx.evidence(self.order[1]), att),
            "an extra key": (dict(good, note="x"), att),
            "another kind": (dict(good, kind="aqd-phase-3.3-stage1-record"), att),
            "another schema": (dict(good, schema_version=2), att),  # A6.10: schema 3 (the claim's terminal error)
            "a boolean schema": (dict(good, schema_version=True), att),
            "not a record": ([], att),
            "no attempt": (good, None),
        }
        # A6.11 (breaker 5, F4): an internally consistent record whose facts do not qualify is not eligible; a record
        # that is malformed, unreadable or contradicts itself or a source it is bound to is refused (EvidenceRefused),
        # never a verdict, so editing evidence never chooses `not_replaced`.
        not_eligible = {"a usage limit", "a rate limit", "an interruption", "a STOP cut", "a rate-limit error type",
                        "HTTP 429", "a generic error", "another provider", "an irrelevant component",
                        "a window before the incident", "a window after the incident", "no attempt",
                        "a replacement block"}
        for name, (record, attempt) in cases.items():
            with self.subTest(case=name):
                block = b + "-R" if name == "a replacement block" else b
                if name in not_eligible:
                    self.assertFalse(oe.eligible(record, block, attempt))
                else:
                    with self.assertRaises(oe.EvidenceRefused):
                        oe.eligible(record, block, attempt)

    def test_the_command_line(self):
        b1 = self.order[0]
        log_path = self.path("log.jsonl")
        log = schedule.parse_block_log(td.write_log(log_path, self.sched, self.cut(b1, "external_outage")))
        path = self.path("e.json")
        with open(path, "w") as h:
            json.dump(fx.for_attempt(log, b1, run_id=self.blocks[b1][0]["run_id"]), h)
        self.assertEqual(oe.main(["verify", "--evidence", path, "--block-log", log_path, "--block", b1]), 0)
        usage = self.path("usage.jsonl")
        td.write_log(usage, self.sched, self.cut(b1, "usage_limit"))
        self.assertEqual(oe.main(["verify", "--evidence", path, "--block-log", usage, "--block", b1]), 1)
        self.assertEqual(oe.main(["verify", "--evidence", self.path("none"), "--block-log", log_path,
                                  "--block", b1]), 2)
        self.assertEqual(oe.main(["verify", "--evidence", path, "--block-log", self.path("none"), "--block", b1]), 2)


class EligibilityTests(Base):
    def test_only_an_external_outage_is_ever_replaced_in_the_log(self):
        b1 = self.order[0]
        rest = [e for b in self.order[1:] for e in td.ran(b)]
        for name, closing in (
                ("a usage limit, after its cool-down", self.cut(b1, "usage_limit")),
                ("a rate limit", self.cut(b1, "rate_limit")),
                ("an operator cancel", self.cut(b1, "operator_cancel")),
                ("a timeout", self.cut(b1, "timeout")),
                ("runner loss", self.cut(b1, "runner_loss")),
                ("an unknown error", self.cut(b1, "unknown_error")),
                ("a missing record", self.cut(b1, "missing_record")),
                ("a sandbox failure", self.cut(b1, "sandbox_failure")),
                ("a STOP cut", [("started", b1, None, None), ("stop", None, "operator", None),
                                ("stopped", b1, "stop", None), ("stop_cleared", None, None, "reviewed")]),
                ("a refused dispatch", td.skipped(b1, "operator_cancel")),
                ("a completed block", td.ran(b1))):
            with self.subTest(case=name):
                with self.assertRaisesRegex(d.DispatchError, "only a block closed by an external_outage is replaced"):
                    self.log(closing + rest + [("replaced", b1, None, "x")])
        self.log(self.cut(b1, "external_outage", replaced=True) + rest)

    def test_eligibility_is_verified_wherever_a_replacement_is_read(self):
        b1 = self.order[0]
        sched = copy.deepcopy(self.sched)
        cited = self.blocks[b1][0]  # A6.9 (B3b): the outage ended b1's first run, where the runner closed it
        log_steps = self.cut(b1, "external_outage", replaced=True) + [e for b in self.order[1:] for e in td.ran(b)]
        log = schedule.parse_block_log(self.log(log_steps, name="before"))
        ev = {b1: fx.for_attempt(log, b1, run_id=cited["run_id"])}
        # replace-block: derived from the log and the evidence, never supplied.
        for bad, why in ((None, "keys"), (fx.for_attempt(log, b1, error_type="rate_limit_error",
                                                         run_id=cited["run_id"]), "outage-type"),
                         (fx.for_attempt(log, b1, run_id=self.blocks[self.order[1]][0]["run_id"]), "not block"),
                         (fx.evidence(b1, run_id=cited["run_id"]), "the window")):
            with self.subTest(replace_block=why):  # A6.11 (F4): a malformed record is refused outright
                with self.assertRaisesRegex(ValueError, "not replacement-eligible|outage evidence is refused"):
                    schedule.replace_block_verified(copy.deepcopy(sched), b1, "x", log, bad)
        usage = schedule.parse_block_log(self.log(self.cut(b1, "usage_limit"), name="usage"))
        with self.assertRaisesRegex(ValueError, "not replacement-eligible"):
            schedule.replace_block_verified(copy.deepcopy(sched), b1, "x", usage, ev[b1])
        with self.assertRaisesRegex(ValueError, "not this schedule's"):
            schedule.replace_block_verified(copy.deepcopy(sched), b1, "x", dict(log, seed="ab"), ev[b1])
        with self.assertRaisesRegex(ValueError, "completed in the block log: not replaceable"):
            schedule.replace_block_verified(copy.deepcopy(sched), self.order[1], "x", log, ev[b1])
        schedule.replace_block_verified(sched, b1, "verified outage", log, ev[b1])
        final = schedule.parse_block_log(self.log(log_steps + td.ran(b1 + "-R"), sched=sched, name="final"))
        # The final states (analyze.py and the resolver's block events), and the gate.
        for evidence, ok in ((None, False), ({b1: fx.for_attempt(log, b1, run_id="r-0000000000")}, False),
                             (ev, True)):
            with self.subTest(final_states=ok):
                if ok:
                    schedule.final_block_states(final, sched, evidence, fx.listing(final))
                else:  # A6.9 (B3a): no record is refused as missing; A6.11 (F4): another block's run is refused
                    with self.assertRaisesRegex(schedule.BlockLogError,
                                                "not replacement-eligible|evidence missing|cites a run that is not"):
                        schedule.final_block_states(final, sched, evidence, fx.listing(final))
        # The resolver: no log, no evidence, or evidence citing another block's run, is refused; the cited run's own
        # record shows the provider error (A6.7).
        runs = [r for r in sched["runs"]]
        events = d.block_events(final, sched, ev, fx.listing(final))
        attempts = {}  # A6.9 (B3b): every run that started (no other run of b1), as stage1_inputs.py gives them
        for r in sched["runs"]:
            if r["block"] == b1 and r["run_id"] != cited["run_id"]:
                continue
            entry = tr.invalid(fx.PROVIDER_REASON) if r["run_id"] == cited["run_id"] else tr.ok(True)
            entry["results"].update(run_id=r["run_id"], task=r["task"], group=r["group"])
            attempts[r["run_id"]] = tr.stamp_v2(entry)
        fx.with_capture_facts(attempts, ev)  # A6.9: what stage1_inputs.py reads from a capture that agrees
        fx.with_runner_decisions(attempts, final, sched)  # A6.9 (B3b): and the runner decisions it recomputes
        with self.assertRaisesRegex(s1.ContractError, "resolved with its final block log"):
            s1.resolve(sched, copy.deepcopy(attempts), events, outage_evidence_by_block=ev)
        with self.assertRaisesRegex(s1.ContractError, "evidence missing"):  # A6.9 (B3a)
            s1.resolve(sched, copy.deepcopy(attempts), events, block_log=final, deployments=fx.listing(final))
        with self.assertRaisesRegex(s1.ContractError, "not block"):
            s1.resolve(sched, copy.deepcopy(attempts), events, block_log=final, outage_evidence_by_block={
                b1: fx.for_attempt(log, b1, run_id=self.blocks[self.order[1]][0]["run_id"])}, deployments=fx.listing(final))
        s1.resolve(sched, attempts, events, outage_evidence_by_block=ev, block_log=final, deployments=fx.listing(final))
        self.assertEqual(len(runs), 28 + len(self.blocks[b1]))
        # analyze.py: a schedule with a replacement block is never read without the log and the evidence.
        captures, scores = self.path("caps"), self.path("sc")
        os.makedirs(captures)
        os.makedirs(scores)
        with self.assertRaisesRegex(analyze.AnalysisError, "final block log"):
            analyze.resolve_slots(sched, captures, scores)
        with self.assertRaisesRegex(analyze.AnalysisError, "evidence missing"):  # A6.9 (B3a)
            analyze.resolve_slots(sched, captures, scores, final, None, fx.listing(final))
        # A6.9: on a whole store whose block b1 ended at its first run (the runner spends no other run of it).
        first = self.blocks[b1][0]
        scores = self.path("sc2")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, "st", sched, scores, skip={r["run_id"] for r in self.blocks[b1][1:]})
        captures = os.path.join(store.root, "captures")
        claimed = {b1: fx.for_attempt(final, b1, run_id=first["run_id"])}
        with self.assertRaisesRegex(analyze.AnalysisError, "no capture of its runs shows"):  # a clean capture (B3b)
            analyze.resolve_slots(sched, captures, scores, final, claimed, fx.listing(final))
        honest = {b1: fx.outage_capture(store, first, final, b1)}  # its record, transcript and session times
        with self.assertRaisesRegex(analyze.AnalysisError, "its cited run"):  # A6.9: the claim is not the capture
            analyze.resolve_slots(sched, captures, scores, final, claimed, fx.listing(final))
        analyze.resolve_slots(sched, captures, scores, final, honest, fx.listing(final))

    def test_clearing_a_stop_never_makes_a_block_eligible(self):
        b1 = self.order[0]
        steps = self.cut(b1, "usage_limit") + [e for b in self.order[1:] for e in td.ran(b)]
        with self.assertRaisesRegex(d.DispatchError, "only a block closed by an external_outage"):
            self.log(steps + [("stop", None, "operator", None), ("stop_cleared", None, None, "all clear"),
                              ("replaced", b1, None, "cleared")])


class CapTests(Base):
    def three(self):
        s = copy.deepcopy(self.sched)
        targets = self.order[:3]
        for b in targets[:2]:
            schedule.add_block_replacement(s, b, "x")
        third = [dict(r, block=targets[2] + "-R", replaces_block=targets[2], replacement_reason="x",
                      run_id="r-" + r["run_id"][2:][::-1], blind_id="b-" + r["blind_id"][2:][::-1],
                      order=len(s["runs"]) + i + 1)
                 for i, r in enumerate(self.blocks[targets[2]])]
        s["runs"].extend(third)
        return s, targets

    def test_at_most_two_replacement_blocks(self):
        s, targets = self.three()
        self.assertTrue(any("at most 2" in p for p in schedule.validate(s)))
        with self.assertRaisesRegex(ValueError, "already has 2 replacement blocks"):
            two = copy.deepcopy(self.sched)
            for b in targets:
                schedule.add_block_replacement(two, b, "x")
        steps = self.cut(targets[0], "external_outage", replaced=True) \
            + self.cut(targets[1], "external_outage", replaced=True)
        with self.assertRaisesRegex(d.DispatchError, "already has its 2 replacements"):
            self.log(steps + self.cut(targets[2], "external_outage", replaced=True))
        events = {b: {"state": "completed"} for b in ts.blocks_of(s)}
        events.update({b: {"state": "cancelled", "cause": "external_outage"} for b in targets})
        ev = {b: fx.evidence(b, run_id=self.blocks[b][0]["run_id"]) for b in targets}  # the cap is checked first
        with self.assertRaisesRegex(s1.ContractError, "at most 2"):
            s1.resolve({"runs": s["runs"]}, {}, events, outage_evidence_by_block=ev)


class RateTests(unittest.TestCase):
    """The 10% rule. A6.8 (owner decision "Fixed 28"): the invalid-attempt burden over the 28 original run slots
    decides; the attempt-based rate of §4 v1 is a diagnostic."""

    def schedule(self, replaced=()):
        runs = []
        for i in range(1, 15):
            runs += tr.pair(f"b{i}", rep=i)
        for b in replaced:
            runs += tr.pair(b + "r", rep=int(b[1:]), replaces=b, prefix=b + "r")
        return runs

    def resolve(self, runs, events, evidence=None, attempts=None):
        attempts = attempts if attempts is not None else {r["run_id"]: tr.ok(True) for r in runs}
        return tr.Stage1RecordTests.resolve(self, runs, attempts, events, evidence=evidence)

    def test_three_infrastructure_attempts_of_28_exceed_the_limit(self):
        runs = self.schedule()
        base = {f"b{i}": tr.done() for i in range(1, 15)}
        attempts = {r["run_id"]: tr.ok(True) for r in runs}
        attempts["b1-t"] = tr.invalid("session ended with a provider/API error (x)")  # 2 infrastructure attempts
        s = self.resolve(runs, base, attempts=attempts)["summary"]
        self.assertEqual((s["infrastructure_invalid_attempts"], s["invalid_attempt_burden_denominator"]), (2, 28))
        self.assertFalse(s["infrastructure_limit_exceeded"])  # 2/28 = 7%
        events = dict(base, b2={"state": "cancelled", "cause": "usage_limit"})  # + 2: a resource constraint counts
        s = self.resolve(runs, events, attempts=copy.deepcopy(attempts))["summary"]
        self.assertEqual(s["infrastructure_invalid_attempts"], 4)
        self.assertTrue(s["infrastructure_limit_exceeded"])
        self.assertEqual(s["infrastructure_invalid_by_class"]["resource_constraint"], {"control": 1, "treatment": 1})
        self.assertEqual(s["infrastructure_invalid_by_class"]["run_level"], {"control": 1, "treatment": 1})
        # Exactly 3 of 28 exceeds (more than 10%): 13 paired blocks and two one-run calibration blocks.
        runs = [r for i in range(1, 14) for r in tr.pair(f"b{i}", rep=i)]
        runs += [tr.run(f"b{i}-c", f"b{i}", "control", task="H5", kind="calibration", rep=i) for i in (14, 15)]
        events = {f"b{i}": tr.done() for i in range(1, 16)}
        events.update(b1={"state": "cancelled", "cause": "rate_limit"}, b14={"state": "cancelled", "cause": "timeout"})
        s = self.resolve(runs, events)["summary"]
        self.assertEqual((s["infrastructure_invalid_attempts"], s["invalid_attempt_burden_denominator"]), (3, 28))
        self.assertTrue(s["infrastructure_limit_exceeded"])

    def test_a_successful_replacement_never_erases_the_original_count(self):
        resolve, _, _ = tr.Stage1RecordTests.replaced_stage(self)  # a real schedule and log (A6.7)
        s = resolve()["summary"]
        self.assertEqual((s["infrastructure_invalid_attempts"], s["invalid_attempt_burden_denominator"]), (2, 28))
        self.assertEqual(s["attempt_based_rate_diagnostic"]["attempts_started_or_cancelled"], 30)
        resolve, _, _ = tr.Stage1RecordTests.replaced_stage(self, fail="rate_limit")  # the failed one counts too
        s = resolve()["summary"]
        self.assertEqual(s["infrastructure_invalid_attempts"], 4)
        self.assertTrue(s["infrastructure_limit_exceeded"])
        self.assertEqual(sorted(s["infrastructure_invalid_by_class"]), ["external_outage", "resource_constraint"])

    def test_an_interruption_and_a_stop_cut_both_count(self):
        runs = self.schedule()
        events = {f"b{i}": tr.done() for i in range(1, 15)}
        events.update(b1={"state": "cancelled", "cause": "runner_loss"}, b2={"state": "cancelled", "cause": "stop"})
        s = self.resolve(runs, events)["summary"]
        # A6.8 ("Count all, by class"): the STOP-cut block counts too; with no STOP cause given, as unknown.
        self.assertEqual((s["infrastructure_invalid_attempts"], s["cut_by_stop"]), (4, 2))
        self.assertEqual(s["infrastructure_invalid_by_class"], {"interruption": {"control": 1, "treatment": 1},
                                                                "unknown": {"control": 1, "treatment": 1}})


class StopRuleBoundsTests(unittest.TestCase):
    def test_every_split_of_0_to_8_missing_slots(self):
        for missing in range(0, 9):
            for successes in range(0, 9 - missing):
                with self.subTest(missing=missing, successes=successes):
                    r = s1.stop_rule_bounds(8, successes, missing)
                    self.assertEqual((r["observed_successes"], r["missing_slots"], r["min_possible"],
                                      r["max_possible"]), (successes, missing, successes, successes + missing))
                    expected = "stop" if successes >= 7 else "continue" if successes + missing < 7 else "undecided"
                    self.assertEqual(r["decision"], expected)
                    self.assertEqual(r["decided"], expected != "undecided")
        self.assertEqual(s1.stop_rule_bounds(7, 7, 0)["decision"], "undecided")  # not the 8 slots: never decided

    def test_the_resolver_reports_the_bounds(self):
        runs = []
        for i in range(1, 9):
            runs += [tr.run(f"c{i}-c", f"c{i}", "control", task="H4", tier="hard", kind="calibration", rep=i)]
        attempts = {f"c{i}-c": tr.ok(True) for i in range(1, 9)}
        attempts["c8-c"] = tr.ok(False)
        events = {f"c{i}": tr.done() for i in range(1, 9)}
        events["c7"] = {"state": "cancelled", "cause": "usage_limit"}  # one missing slot
        stop = tr.Stage1RecordTests.resolve(self, runs, attempts, events)["summary"]["hard_control_stop_rule"]
        self.assertEqual((stop["observed_successes"], stop["missing_slots"], stop["min_possible"],
                          stop["max_possible"], stop["decision"]), (6, 1, 6, 7, "undecided"))
        attempts["c8-c"] = tr.ok(True)
        stop = tr.Stage1RecordTests.resolve(self, runs, attempts, events)["summary"]["hard_control_stop_rule"]
        self.assertEqual((stop["min_possible"], stop["decision"]), (7, "stop"))


if __name__ == "__main__":
    unittest.main()
