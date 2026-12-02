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


if __name__ == "__main__":
    unittest.main()
