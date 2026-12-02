"""Regression tests for A6.8 (STAGE1-RECORD.md section 12): the owner decisions of 2026-12-01 (evening). The
invalid-attempt burden over the 28 original run slots decides the 10% rule ("Fixed 28"); every run of a STOP-cut
block counts in it, classed by the STOP's cause ("Count all, by class"); replacement is automatic: every block closed
by an external outage gets a computed verdict before the next dispatch ("Automatic"). Offline: no model, no
network; the status-page incidents are synthetic (a6_fixtures.py)."""
import copy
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

    def write(self, steps, sched=None):
        return td.write_log(self.path(f"log-{len(os.listdir(self.tmp))}"), sched or self.sched, steps)

    def log(self, steps, sched=None):
        return schedule.parse_block_log(self.write(steps, sched))

    def control(self, block):
        return next(r for r in self.blocks[block] if r["group"] == "control")

    def attempts(self, sched, cited=(), skip=()):
        """Every run recorded clean, but the cited runs (the provider error) and the runs in `skip` (never ran)."""
        out = {}
        for r in sched["runs"]:
            if r["run_id"] in skip:
                continue
            entry = tr.invalid(fx.PROVIDER_REASON) if r["run_id"] in cited else tr.ok(True)
            entry["results"].update(run_id=r["run_id"], task=r["task"], group=r["group"])
            out[r["run_id"]] = tr.stamp_v2(entry)
        return out

    def resolve(self, sched, log, evidence=None, cited=(), skip=()):
        attempts = fx.with_capture_facts(self.attempts(sched, cited, skip), evidence)  # A6.9: captures that agree
        fx.with_runner_decisions(attempts, log, sched)  # A6.9 (B3b): with the log's closings too
        return s1.resolve(sched, attempts, d.block_events(log, sched, evidence, fx.listing(log)),
                          outage_evidence_by_block=evidence, block_log=log, deployments=fx.listing(log))


class BurdenTests(Base):
    """Decision 1, "Fixed 28 (Recommended)": the invalid-attempt burden decides; the attempt-based rate decides
    nothing."""

    def test_three_of_28_exceeds_even_where_the_attempt_based_rate_does_not(self):
        p, c = self.paired[0], self.calib[0]
        sched = copy.deepcopy(self.sched)
        for b in (p, c):
            schedule.add_block_replacement(sched, b, "outage")
        log = schedule.parse_block_log(ts.outage_log(self.path("two"), sched, p, replaced=(p, c),
                                                     fail={c: "external_outage"}))
        # A6.9 (B3b): each outage ended its block's first run, where the runner closed the block.
        first = {b: self.blocks[b][0]["run_id"] for b in (p, c)}
        ev = {b: fx.for_attempt(log, b, run_id=first[b]) for b in (p, c)}
        lost = {r["run_id"] for r in self.blocks[p][1:]}
        s = self.resolve(sched, log, ev, cited=set(first.values()), skip=lost)["summary"]
        self.assertEqual((s["infrastructure_invalid_attempts"], s["invalid_attempt_burden_denominator"]), (3, 28))
        self.assertAlmostEqual(s["invalid_attempt_burden"], 3 / 28)
        self.assertIs(s["infrastructure_limit_exceeded"], True)
        diag = s["attempt_based_rate_diagnostic"]
        self.assertEqual((diag["invalid_attempts"], diag["attempts_started_or_cancelled"], diag["decides_nothing"]),
                         (3, 31, True))
        self.assertLess(diag["rate"], 0.10)  # within 10% by attempts, and still exceeded
        for gone in ("infrastructure_invalid_rate", "infrastructure_rate_denominator",
                     "infrastructure_rate_fixed_denominator_pending_owner_decision"):
            self.assertNotIn(gone, s)

    def test_the_diagnostic_never_decides(self):
        # The stage ends under a STOP after a few blocks: 2 invalid attempts of a few started is more than 10% by
        # attempts, and 2 of 28 by the burden (7%) is within the limit.
        first = self.order[:6]
        b = next(x for x in first if x in self.paired)
        steps = [s for x in first for s in (self.cut(x) if x == b else td.ran(x))]
        log = self.log(steps + [("stop", None, "operator", None)])
        unstarted = {r["run_id"] for x in self.order[6:] for r in self.blocks[x]}
        s = self.resolve(self.sched, log, skip=unstarted)["summary"]
        self.assertEqual(s["infrastructure_invalid_attempts"], 2)
        self.assertGreater(s["attempt_based_rate_diagnostic"]["rate"], 0.10)
        self.assertIs(s["infrastructure_limit_exceeded"], False)

    def cut(self, block, cause="usage_limit"):
        return [("started", block, None, None), ("stop", None, cause, None), ("cancelled", block, cause, None),
                ("stop_cleared", None, None, td.COOL)]

    def test_the_burden_can_exceed_one(self):
        slots = [{"group": "control", "counted": False, "tier": "easy"}]
        attempts = {f"a{i}": {"class": "infrastructure", "group": "control", "sandbox_failure": False,
                              "cause": "usage_limit", "stop_cause": None} for i in range(3)}
        s = s1.summarize(slots, attempts, original_slots=1)
        self.assertEqual((s["invalid_attempt_burden"], s["infrastructure_limit_exceeded"]), (3.0, True))

    def test_the_docstring_cites_the_owner_decision(self):
        self.assertIn('"Fixed 28 (Recommended)"', s1.__doc__)
        self.assertIn('"Count all, by class (Recommended)"', s1.__doc__)


class StopCutTests(Base):
    """Decision 2, "Count all, by class (Recommended)": every run of a STOP-cut block counts, by the STOP's cause."""

    def stage(self, stop_cause):
        b = self.paired[0]
        steps = []
        for x in self.order:
            steps += [("started", x, None, None), ("stop", None, stop_cause, None), ("stopped", x, "stop", None),
                      ("stop_cleared", None, None, "reviewed")] if x == b else td.ran(x)
        return b, self.log(steps)

    def test_each_launcher_or_operator_stop_counts_by_class(self):
        # A6.12 (GPT round 5, finding 2): a STOP's class is the cause a runner's decision establishes; none names an
        # operator, so an operator's STOP is classed unknown (STOP_CUT_CLASS still maps it, for a decision that would).
        expected = {"isolation_failure": "launcher_infrastructure", "auth_blocked": "launcher_infrastructure",
                    "launcher_refused": "launcher_infrastructure", "launcher_error": "launcher_infrastructure",
                    "operator": "unknown"}
        self.assertEqual(set(s1.STOP_CUT_CLASS), set(schedule.LAUNCHER_STOP_CAUSES))
        for cause, cls in expected.items():
            with self.subTest(cause=cause):
                b, log = self.stage(cause)
                events = d.block_events(log, self.sched, None, fx.listing(log))
                self.assertEqual(events[b], {"state": "cancelled", "cause": "stop", "stop_cause": cause})
                s = self.resolve(self.sched, log)["summary"]
                self.assertEqual((s["infrastructure_invalid_attempts"], s["cut_by_stop"]), (2, 2))
                self.assertEqual(s["infrastructure_invalid_by_class"], {cls: {"control": 1, "treatment": 1}})
                self.assertEqual(s["per_arm"]["control"]["infrastructure_invalid_attempts"], 1)

    def test_an_unrecognised_stop_cause_still_counts(self):
        runs = tr.pair("b1") + tr.pair("b2", rep=2)
        attempts = {r["run_id"]: tr.ok(True) for r in runs}
        for cause in (None, "mystery"):
            with self.subTest(stop_cause=cause):
                event = {"state": "cancelled", "cause": "stop"}
                if cause:
                    event["stop_cause"] = cause
                s = tr.Stage1RecordTests.resolve(self, runs, copy.deepcopy(attempts),
                                                 {"b1": event, "b2": tr.done()})["summary"]
                self.assertEqual(s["infrastructure_invalid_by_class"], {"unknown": {"control": 1, "treatment": 1}})
                self.assertEqual(s["invalid_attempt_burden"], 0.5)

    def test_blocks_a_stop_kept_from_starting_stay_outside_and_stay_missing(self):
        calib = self.calib[0]
        cut = [x for x in self.order if x != calib][0]
        before = self.order[:self.order.index(cut)]
        steps = [s for x in before for s in td.ran(x)]
        log = self.log(steps + [("started", cut, None, None), ("stop", None, "operator", None),
                                ("stopped", cut, "stop", None)])
        unstarted = {r["run_id"] for x in self.order[self.order.index(cut) + 1:] for r in self.blocks[x]}
        s = self.resolve(self.sched, log, skip=unstarted)["summary"]
        cut_runs = len(self.blocks[cut])
        self.assertEqual(s["infrastructure_invalid_attempts"], cut_runs)  # only the cut block's runs
        self.assertEqual(s["not_run_after_stop"], 28 - cut_runs - sum(len(self.blocks[x]) for x in before))
        self.assertGreater(s["hard_control_stop_rule"]["missing_slots"], 0)

    def test_a_stop_cut_block_is_never_replaced(self):
        b, log = self.stage("operator")
        with self.assertRaisesRegex(d.DispatchError, "only a block closed by an external_outage"):
            self.write([("started", b, None, None), ("stop", None, "operator", None), ("stopped", b, "stop", None),
                        ("replaced", b, None, "x")])
        with self.assertRaisesRegex(d.DispatchError, "only a block closed by an external_outage"):
            self.write([("started", b, None, None), ("stop", None, "operator", None), ("stopped", b, "stop", None),
                        ("not_replaced", b, "not_eligible", None)])


class VerdictTests(Base):
    """Decision 4, "Automatic (Recommended)": every block closed by an external outage gets a computed replacement
    verdict before the next dispatch; nobody chooses it."""

    def closed(self, block, verdict=None):
        steps = [("started", block, None, None), ("stop", None, "external_outage", None),
                 ("cancelled", block, "external_outage", None)]
        return steps + ([verdict] if verdict else []) + [("stop_cleared", None, None, "reviewed")]

    def test_a_verdict_is_due_before_the_next_dispatch(self):
        b1, b2 = self.order[:2]
        for name, first in (("cancelled", self.closed(b1)),
                            ("not_started", [("not_started", b1, "external_outage", None),
                                             ("stop", None, "external_outage", None),
                                             ("stop_cleared", None, None, "reviewed")])):
            with self.subTest(case=name):
                for nxt in (("started", b2, None, None), ("not_started", b2, "operator_cancel", None)):
                    with self.assertRaisesRegex(d.DispatchError, "no replacement verdict yet"):
                        self.write(first + [nxt])
                data = self.write(first)
                log = schedule.parse_block_log(data)
                self.assertEqual(log["due"], b1)
                self.assertEqual(schedule.blocks_held_back(log, self.order), set(self.order))
                with self.assertRaisesRegex(schedule.BlockLogError, "verdict is missing"):
                    schedule.final_block_states(log, self.sched, None, fx.listing(log))
                approval = td.filled(d.build_approval(self.sched, td.pins(), td.fake_delivery()))
                deps = [td.deployment("aqd-stage1-" + x, i) for i, x in enumerate((b1, b2), start=1)]
                reasons = d.check_dispatch(b2, approval, self.sched, td.write_log(self.path(f"l0-{name}"),
                                                                                  self.sched, []), data, deps)
                self.assertTrue(any("no replacement verdict" in r for r in reasons))

    def test_only_the_due_block_gets_a_verdict_once(self):
        b1, b2 = self.order[:2]
        for name, steps in (
                ("a block closed by a usage limit", [("started", b1, None, None), ("stop", None, "usage_limit", None),
                                                     ("cancelled", b1, "usage_limit", None),
                                                     ("not_replaced", b1, "not_eligible", None)]),
                ("a completed block", td.ran(b1) + [("not_replaced", b1, "not_eligible", None)]),
                ("a second verdict", self.closed(b1, td.verdict(b1)) + [("not_replaced", b1, "not_eligible", None)]),
                ("a later verdict", self.closed(b1)[:3] + [("not_replaced", b2, "not_eligible", None)]),
                ("cap_reached under the cap", self.closed(b1, ("not_replaced", b1, "cap_reached", None))),
                ("no reason code", self.closed(b1, ("not_replaced", b1, None, "chosen by hand"))),
                ("another reason", self.closed(b1, ("not_replaced", b1, "operator_choice", None)))):
            with self.subTest(case=name):
                with self.assertRaises(d.DispatchError):
                    self.write(steps)
        log = self.log(self.closed(b1, td.verdict(b1)) + td.ran(b2))  # the verdict due, once, then the next dispatch
        self.assertEqual((log["due"], log["state"][b2]), (None, ("completed", None)))

    def test_the_cap_gives_cap_reached(self):
        a, b, c = self.order[:3]
        sched = copy.deepcopy(self.sched)
        for x in (a, b):
            schedule.add_block_replacement(sched, x, "outage")
        two = self.closed(a, td.verdict(a, True)) + self.closed(b, td.verdict(b, True))
        with self.assertRaisesRegex(d.DispatchError, "already has its 2 replacements"):
            self.write(two + self.closed(c, td.verdict(c, True)), sched)
        rest = [s for x in self.order[3:] for s in td.ran(x)] + [s for x in (a, b) for s in td.ran(x + "-R")]
        log = self.log(two + self.closed(c, ("not_replaced", c, "cap_reached", None)) + rest, sched)
        ev = {x: fx.for_attempt(log, x, run_id=self.control(x)["run_id"]) for x in (a, b, c)}
        schedule.final_block_states(log, sched, ev, fx.listing(log))  # c is eligible, and the cap is reached
        with self.assertRaisesRegex(schedule.BlockLogError, "give not_replaced not_eligible"):  # c: no incident
            schedule.final_block_states(log, sched, dict(ev, **{c: fx.no_incident(log, c, run_id=self.control(c)[
                "run_id"])}), fx.listing(log))
        with self.assertRaisesRegex(schedule.BlockLogError, "evidence missing"):  # A6.9 (B3a): never not_eligible
            schedule.final_block_states(log, sched, {x: ev[x] for x in (a, b)}, fx.listing(log))
        wrong = self.log(two + self.closed(c, td.verdict(c)) + rest, sched)
        ev_wrong = {x: fx.for_attempt(wrong, x, run_id=self.control(x)["run_id"]) for x in (a, b, c)}
        with self.assertRaisesRegex(schedule.BlockLogError, "give not_replaced cap_reached"):
            schedule.final_block_states(wrong, sched, ev_wrong, fx.listing(wrong))

    def stage(self, verdict, replaced):
        """B01 closed by an external outage with `verdict`, every other block run; with its replacement if any."""
        b = self.order[0]
        sched = copy.deepcopy(self.sched)
        if replaced:
            schedule.add_block_replacement(sched, b, "outage")
        steps = self.closed(b, verdict) + [s for x in self.order[1:] for s in td.ran(x)]
        if replaced:
            steps += td.ran(b + "-R")
        log = self.log(steps, sched)
        return b, sched, log, {b: fx.for_attempt(log, b, run_id=self.control(b)["run_id"])}

    def test_every_reader_recomputes_the_verdict(self):
        b = self.order[0]
        cases = (
            ("an eligible block logged not replaced", td.verdict(b), False, True, "give replaced"),
            ("a block without a matching incident logged replaced", td.verdict(b, True), True, False,
             "not replacement-eligible"),
            # A6.9 (B3a): a missing record is refused, whatever the verdict.
            ("a block whose record is missing", td.verdict(b), False, None, "evidence missing"))
        captures, scores = self.path("caps"), self.path("scores")
        os.makedirs(captures)
        os.makedirs(scores)
        for name, verdict, replaced, with_evidence, message in cases:
            with self.subTest(case=name):
                b, sched, log, ev = self.stage(verdict, replaced)
                if with_evidence is None:
                    ev = {}
                elif not with_evidence:
                    ev = {b: fx.no_incident(log, b, run_id=self.control(b)["run_id"])}
                with self.assertRaisesRegex(schedule.BlockLogError, message):
                    schedule.final_block_states(log, sched, ev, fx.listing(log))
                with self.assertRaisesRegex(d.DispatchError, message):
                    d.block_events(log, sched, ev, fx.listing(log))
                with self.assertRaisesRegex(s1.ContractError, message):
                    s1.resolve(sched, {}, {}, outage_evidence_by_block=ev, block_log=log, deployments=fx.listing(log))
                with self.assertRaisesRegex(analyze.AnalysisError, message):
                    analyze.resolve_slots(sched, captures, scores, log, ev, fx.listing(log))
                approval = td.filled(d.build_approval(sched, td.pins(), td.fake_delivery()))
                deps = [td.deployment("aqd-stage1-" + x, i) for i, x in enumerate(self.order, start=1)]
                reasons = d.check_dispatch(self.order[-1], approval, sched, td.write_log(self.path(f"g-{name}"),
                                                                                         sched, []),
                                           td.write_log(self.path(f"n-{name}"), sched,
                                                        self.closed(b, verdict)), deps, outage_evidence=ev)
                self.assertTrue(any(message in r for r in reasons), reasons)
        # No matching incident (A6.9: a record whose incident is null) only ever gives not replaced; with the
        # evidence, replaced.
        b, sched, log, ev = self.stage(td.verdict(b), False)
        schedule.final_block_states(log, sched, {b: fx.no_incident(log, b, run_id=self.control(b)["run_id"])}, fx.listing(log))
        b, sched, log, ev = self.stage(td.verdict(b, True), True)
        schedule.final_block_states(log, sched, ev, fx.listing(log))

    def test_a_replacement_block_is_never_replaced(self):
        a = self.order[0]
        sched = copy.deepcopy(self.sched)
        schedule.add_block_replacement(sched, a, "outage")
        steps = self.closed(a, td.verdict(a, True)) + [s for x in self.order[1:] for s in td.ran(x)]
        r = a + "-R"
        with self.assertRaisesRegex(d.DispatchError, "never itself replaced"):
            self.write(steps + self.closed(r, td.verdict(r, True)), sched)
        log = self.log(steps + self.closed(r, td.verdict(r)), sched)
        ev = {a: fx.for_attempt(log, a, run_id=self.control(a)["run_id"]),
              r: fx.for_attempt(log, r, run_id=next(x["run_id"] for x in sched["runs"] if x["block"] == r))}
        self.assertEqual(schedule.final_block_states(log, sched, ev, fx.listing(log))[r], ("cancelled", "external_outage"))


if __name__ == "__main__":
    unittest.main()
