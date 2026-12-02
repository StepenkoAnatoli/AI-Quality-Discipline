"""Regression tests for A6.10 (STAGE1-RECORD.md section 12): the fixes from GPT's review of a0915fc (round 4,
findings 1.1 to 1.6) and the owner's decision of 2026-12-02, one class per finding. Offline: no model, no network;
the status-page incidents are synthetic (a6_fixtures.py)."""
import json
import os
import sys
import unittest

LIVE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.abspath(os.path.join(LIVE, "..", "..", "phase-3.2", "harness"))
sys.path.insert(0, LIVE)
sys.path.insert(0, HARNESS)
import stage1_dispatch as d  # noqa: E402
import test_stage1_a69 as a69  # noqa: E402  (its fixtures; its tests are not re-run from here)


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
        # Killed while still retrying overloads, after a recovered limit: a resource constraint too.
        self.assertEqual(d.classify_session(self.transcript(TURN, retry("rate_limit"), TURN, retry("overloaded"))),
                         "rate_limit")

    def test_without_a_limit_the_outage_stands_and_a_clean_end_stays_clean(self):
        self.assertEqual(d.classify_session(self.transcript(TURN, retry("overloaded"), TURN, retry("overloaded"),
                                                            ERROR_END)), "external_outage")
        clean = {"type": "result", "subtype": "success", "is_error": False, "result": "done"}
        self.assertIsNone(d.classify_session(self.transcript(TURN, retry("rate_limit"), TURN, clean)))


if __name__ == "__main__":
    unittest.main()
