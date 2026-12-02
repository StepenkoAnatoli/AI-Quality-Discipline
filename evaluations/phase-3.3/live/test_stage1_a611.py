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


if __name__ == "__main__":
    unittest.main()
