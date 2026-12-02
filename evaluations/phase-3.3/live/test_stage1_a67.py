"""Regression tests for A6.7 (STAGE1-RECORD.md section 12): the fixes from the independent review of 977bf6e, one
class per finding, each built from the reviewer's reproduction. Offline: no model, no network; the status-page
incidents are synthetic (a6_fixtures.py). Where a case must show what 977bf6e accepted, its raw incident times are
whole seconds (".000"), so that only the A6.7 rule refuses it."""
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
import analyze  # noqa: E402
import outage_evidence as oe  # noqa: E402
import schedule  # noqa: E402
import stage1_dispatch as d  # noqa: E402
import stage1_record as s1  # noqa: E402
import test_stage1_dispatch as td  # noqa: E402  (its fixtures; its tests are not re-run from here)
import test_stage1_record as tr  # noqa: E402
import test_stage1_schedule as ts  # noqa: E402


def whole(record, **over):
    """The record with its raw incident at whole-second times (as 977bf6e's fixtures had them)."""
    r = copy.deepcopy(record)
    inc = r["incident"]
    page = "https://status.anthropic.com" if inc["provider"] == "anthropic" else "https://www.githubstatus.com"
    inc["raw_json"] = fx.raw_incident(inc["incident_id"], inc["component"], page, over.get("started",
                                      inc["started_utc"]), inc["resolved_utc"], start_ms=".000", end_ms=".000")
    return fx.seal(r)  # A6.9 (G2): the fetch's digest is the raw JSON's


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.sched = ts.stage1()
        self.blocks = ts.blocks_of(self.sched)
        self.order = list(self.blocks)
        self.b1, self.b2 = self.order[:2]
        self.control = next(r["run_id"] for r in self.blocks[self.b1] if r["group"] == "control")

    def path(self, name):
        return os.path.join(self.tmp, name)

    def log(self, steps, name=None):
        """A log written by the fixture helper (entries a minute apart), parsed."""
        return schedule.parse_block_log(td.write_log(self.path(name or f"log-{len(os.listdir(self.tmp))}"),
                                                     self.sched, steps))

    def timed(self, steps, name=None):
        """A log with each step's own time: (event, block, cause, note, utc). Returns the bytes."""
        path = self.path(name or f"timed-{len(os.listdir(self.tmp))}")
        d.append_log(path, "opened", note=f"seed={self.sched['seed']}", utc="2026-12-01T00:00:00Z")
        for event, block, cause, note, utc in steps:
            d.append_log(path, event, block, cause, note, utc=utc)
        with open(path, "rb") as h:
            return h.read()

    def cut(self, block, cause, note=td.COOL):
        return [("started", block, None, None), ("stop", None, cause, None), ("cancelled", block, cause, None),
                ("stop_cleared", None, None, note)]

    def replace(self, log, evidence, block=None):
        return schedule.replace_block_verified(copy.deepcopy(self.sched), block or self.b1, "outage", log, evidence)


class F1MillisecondsTests(Base):
    """Finding 1: real status pages give milliseconds; the verifier compares whole seconds."""

    def test_an_incident_whose_times_carry_milliseconds_is_eligible(self):
        log = self.log(self.cut(self.b1, "external_outage"))
        ev = fx.for_attempt(log, self.b1, run_id=self.control)
        self.assertIn('.796Z"', ev["incident"]["raw_json"])
        self.assertIn('.312Z"', ev["incident"]["raw_json"])
        self.assertEqual(len(self.replace(log, ev)), len(self.blocks[self.b1]))
        for ms in (".000", ".999", ".5"):  # any fraction floors to the cited second
            with self.subTest(ms=ms):
                rec = copy.deepcopy(ev)
                rec["incident"]["raw_json"] = fx.raw_incident(start_ms=ms, end_ms=ms)
                self.replace(log, fx.seal(rec))
        # The status.claude.com example: 10:34:01.796 is cited as 10:34:01, never as 10:34:02.
        att = fx.attempt(start="2026-11-27T10:34:00Z", end="2026-11-27T10:40:00Z")
        raw = fx.raw_incident(started="2026-11-27T10:34:01Z", resolved="2026-11-27T11:00:00Z")
        good = fx.evidence(self.b1, window=("2026-11-27T10:34:00Z", "2026-11-27T10:40:00Z"),
                           error_at="2026-11-27T10:35:00Z", started="2026-11-27T10:34:01Z",
                           resolved="2026-11-27T11:00:00Z", raw=raw)
        self.assertTrue(oe.eligible(good, self.b1, att))
        late = copy.deepcopy(good)
        late["incident"]["started_utc"] = "2026-11-27T10:34:02Z"
        with self.assertRaises(oe.EvidenceRefused):  # A6.11 (F4): it contradicts its own raw incident: refused
            oe.eligible(late, self.b1, att)


class F2BindingTests(Base):
    """Finding 2: the evidence is bound to the block attempt the log records, and to the cited run's own record."""

    def test_a_the_window_is_the_block_attempt_in_the_log(self):
        u = "2026-12-20T15:%02d:00Z"
        log = schedule.parse_block_log(self.timed([
            ("started", self.b1, None, None, u % 0), ("stop", None, "external_outage", None, u % 5),
            ("cancelled", self.b1, "external_outage", None, u % 5), ("stop_cleared", None, None, "reviewed", u % 6)]))
        stale = whole(fx.evidence(self.b1, run_id=self.control))  # an incident and window 19 days earlier
        with self.assertRaisesRegex(ValueError, "the window is not"):
            self.replace(log, stale)
        incident = dict(started="2026-12-20T14:00:00Z", resolved="2026-12-20T16:00:00Z")
        for window in ((u % 1, u % 5), (u % 0, u % 4), (u % 0, u % 6)):  # one end off by a minute or less
            with self.subTest(window=window):
                rec = whole(fx.evidence(self.b1, run_id=self.control, window=window, error_at=u % 2, **incident))
                with self.assertRaisesRegex(ValueError, "the window is not"):
                    self.replace(log, rec)
        self.replace(log, whole(fx.evidence(self.b1, run_id=self.control, window=(u % 0, u % 5), error_at=u % 2,
                                            **incident)))
        self.assertEqual(schedule.block_attempt(log, self.b1), {"state": "cancelled", "cause": "external_outage",
                                                                "start_utc": u % 0, "end_utc": u % 5,
                                                                "verdict_utc": None})

    def test_b_the_error_lies_inside_the_incident(self):
        u = "2026-12-01T09:%02d:00Z"
        log = schedule.parse_block_log(self.timed([
            ("started", self.b1, None, None, u % 0), ("stop", None, "external_outage", None, u % 40),
            ("cancelled", self.b1, "external_outage", None, u % 40)]))
        early = whole(fx.evidence(self.b1, run_id=self.control, window=(u % 0, u % 40), error_at=u % 10))
        with self.assertRaisesRegex(ValueError, "not inside the incident"):  # the incident starts at 09:30
            self.replace(log, early)
        self.replace(log, fx.evidence(self.b1, run_id=self.control, window=(u % 0, u % 40), error_at=u % 31))
        ended = fx.evidence(self.b1, run_id=self.control, window=(u % 0, u % 40), error_at=u % 35,
                            resolved="2026-12-01T09:33:00Z")
        with self.assertRaisesRegex(ValueError, "not inside the incident"):
            self.replace(log, ended)

    def test_c_the_cited_run_is_recorded_with_the_error(self):
        # Corrected by A6.9 (B1, B2): a GitHub-sourced record for a block that started is never eligible (no recorded
        # field shows a GitHub-caused failure of a run), so only the provider-error CLI case resolves.
        for source, record, ok in (
                ("cli", tr.ok(True), False), ("cli", tr.ok(False), False),
                ("cli", tr.invalid("api_checks exit 1"), False), ("cli", tr.invalid(fx.PROVIDER_REASON), True),
                ("github", tr.ok(True), False), ("github", tr.ok(False), False),
                ("github", tr.invalid("api_checks exit 1"), False)):
            with self.subTest(source=source, record=record["results"].get("invalid_reasons"), ok=ok):
                if source == "github":
                    with self.assertRaisesRegex(d.DispatchError, "GitHub-caused failure"):  # the log's events
                        tr.Stage1RecordTests.replaced_stage(self, cited_record=record, source=source)
                    continue
                resolve, _, _ = tr.Stage1RecordTests.replaced_stage(self, cited_record=record, source=source)
                if ok:
                    resolve()
                else:
                    with self.assertRaisesRegex(s1.ContractError, "its cited run"):
                        resolve()
        # analyze.py: the cited run's own capture (A6.9: its record, its transcript and its session times, as the
        # record's claim states them), on a whole store whose block ended at its first run.
        sched = copy.deepcopy(self.sched)
        schedule.add_block_replacement(sched, self.b1, "outage")
        log = schedule.parse_block_log(ts.outage_log(self.path("final"), sched, self.b1, replaced=(self.b1,)))
        att = schedule.block_attempt(log, self.b1)
        first = self.blocks[self.b1][0]
        scores = self.path("scores")
        os.makedirs(scores)
        store = ts.Stage1Store(self.tmp, "st", sched, scores, skip={r["run_id"] for r in self.blocks[self.b1][1:]})
        captures, cap = os.path.join(store.root, "captures"), store.cap(first)
        fx.ended_on(cap, fx.outage_transcript(att["start_utc"]))  # A6.10 (1.5): the terminal error at the cited time
        status = os.path.join(cap, "run-status.json")
        times = fx.session((att["start_utc"], att["end_utc"]))
        refused = "its cited run|no capture of its runs shows|does not match the run's capture"
        for body, ok in (({"valid": True, "invalid_reasons": []}, False), (None, False),
                         ({"valid": False, "invalid_reasons": ["api_checks exit 1"]}, False),
                         ({"valid": False, "invalid_reasons": [fx.PROVIDER_REASON]}, True)):
            with self.subTest(analyze=body, ok=ok):
                if body is None:
                    os.remove(status) if os.path.exists(status) else None
                else:
                    with open(status, "w") as h:
                        json.dump(dict(body, **times), h)
                honest = {self.b1: fx.for_attempt(log, self.b1, run_id=first["run_id"], capture=cap)}
                if ok:
                    analyze.resolve_slots(sched, captures, scores, log, honest, fx.listing(log))
                else:  # the block runner would not cancel it with external_outage, and its honest claim is not
                    # eligible, so the log's closing and its `replaced` are refused
                    with self.assertRaisesRegex(analyze.AnalysisError, refused):
                        analyze.resolve_slots(sched, captures, scores, log, honest, fx.listing(log))
                    # and a claim that the run ended on the provider error is not its capture either
                    with self.assertRaisesRegex(analyze.AnalysisError, refused):
                        analyze.resolve_slots(sched, captures, scores, log, {self.b1: fx.for_attempt(log, self.b1, run_id=first["run_id"])}, fx.listing(log))
                github = {self.b1: fx.github_evidence(self.b1, run_id=first["run_id"], error_at=att["start_utc"],
                                                      window=(att["start_utc"], att["end_utc"]),
                                                      cited=honest[self.b1]["cited_run"])}
                with self.assertRaisesRegex(analyze.AnalysisError, "GitHub-caused failure|" + refused):
                    analyze.resolve_slots(sched, captures, scores, log, github, fx.listing(log))

    def test_d_a_started_block_names_its_run(self):
        log = self.log(self.cut(self.b1, "external_outage"))
        att = schedule.block_attempt(log, self.b1)
        github = whole(fx.github_evidence(self.b1, window=(att["start_utc"], att["end_utc"]),
                                          error_at=att["start_utc"]))
        with self.assertRaisesRegex(ValueError, "names the run"):
            self.replace(log, github)
        cited = copy.deepcopy(github)
        cited["run_id"] = self.control  # a GitHub outage that cut a run it names
        cited["cited_run"] = fx.claim((att["start_utc"], att["end_utc"]), recorded_cause="run_invalid")
        cited["dispatch"] = None  # a block that started has no dispatch record (A6.9)
        with self.assertRaisesRegex(ValueError, "GitHub-caused failure"):  # corrected by A6.9 (B2): never, yet
            self.replace(log, cited)

    def test_e_a_block_that_never_started_has_no_cli_evidence(self):
        log = self.log(td.skipped(self.b1))
        att = schedule.block_attempt(log, self.b1)
        opened, closing = log["entries"][0], log["entries"][1]  # the attempt runs from when the block became due
        self.assertEqual(att, {"state": "not_started", "cause": "external_outage", "start_utc": opened["utc"],
                               "end_utc": closing["utc"], "verdict_utc": log["entries"][3]["utc"]})
        self.assertNotEqual(opened["utc"], closing["utc"])
        window = dict(window=(att["start_utc"], att["end_utc"]), error_at=att["start_utc"])
        for name, record in (("a GitHub record naming a run", fx.github_evidence(self.b1, run_id=self.control,
                                                                                  **window)),
                             ("a CLI record naming no run", fx.evidence(self.b1, run_id=None, **window))):
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, "never started"):
                    self.replace(log, record)
        cli = whole(fx.evidence(self.b1, run_id=self.control, window=(att["start_utc"], att["end_utc"]),
                                error_at=att["start_utc"]))
        with self.assertRaisesRegex(ValueError, "never started"):
            self.replace(log, cli)
        self.replace(log, fx.for_attempt(log, self.b1))  # a GitHub outage, no run


class F2TranscriptTests(td.PerBlockStoreBase):
    """Finding 2: where the cited run's transcript exists (the per-block stores merged for analyze.py), its own
    classification agrees with the evidence: a CLI-sourced outage ended the session on an outage-type error."""

    def test_merge_checks_the_cited_runs_transcript(self):
        final = schedule.schedule_bytes(self.sched)
        roots = [s.root for s in self.stores.values()]
        cited = self.evidence[self.paired]["run_id"]
        path = os.path.join(self.stores[self.paired].root, "captures", cited, "driver", "transcript.ndjson")
        with open(path) as h:
            original = h.read()  # the outage transcript the record's claim describes
        error = {"type": "result", "subtype": "error_during_execution", "is_error": True}
        for name, events in (
                ("a clean end", [{"type": "result", "subtype": "success", "is_error": False, "result": "done"}]),
                ("a rate limit", [{"type": "system", "subtype": "api_retry", "error": "rate_limit"}, error]),
                ("a timeout", [{"type": "system", "subtype": "api_retry", "error": "timeout"}, error]),
                ("no transcript", None)):
            with self.subTest(case=name):
                if events is None:
                    os.remove(path)
                else:
                    with open(path, "w") as h:
                        h.write("".join(json.dumps(e) + "\n" for e in events))
                # A6.9: the record's claim (the outage transcript's digest and session end) is not the capture,
                # and the capture does not show the outage the log closes the block with (B3b): refused either way.
                with self.assertRaisesRegex(d.DispatchError, "does not match the run's capture|no capture of its "
                                                             "runs shows|so the runner cancels the block"):
                    d.merge(final, self.log_bytes, roots, self.path(f"m-{name}"), self.evidence, deployments=fx.listing(schedule.parse_block_log(self.log_bytes)))
        with open(path, "w") as h:
            h.write(original)
        with self.assertRaisesRegex(d.DispatchError, "evidence missing"):  # A6.9 (B3a)
            d.merge(final, self.log_bytes, roots, self.path("m-none"), deployments=fx.listing(schedule.parse_block_log(self.log_bytes)))  # a replacement needs its evidence
        self.assertEqual(d.merge(final, self.log_bytes, roots, self.path("m-ok"), self.evidence, deployments=fx.listing(schedule.parse_block_log(self.log_bytes)))["blocks"],
                         sorted(self.stores))


class F3StopCauseTests(Base):
    """Finding 3: a closing entry under a STOP is tied to the STOP's cause."""

    def test_a_cancellation_takes_the_stops_own_cause(self):
        u = "2026-12-01T10:%02d:00Z"
        for name, steps in (
                ("an operator STOP, cleared without a cool-down", [
                    ("started", self.b1, None, None, u % 0), ("stop", None, "operator", None, u % 1),
                    ("cancelled", self.b1, "usage_limit", None, u % 1),
                    ("stop_cleared", None, None, "reviewed", u % 2), ("started", self.b2, None, None, u % 2)]),
                ("a limit relabelled as an outage", [
                    ("started", self.b1, None, None, u % 0), ("stop", None, "usage_limit", None, u % 1),
                    ("cancelled", self.b1, "external_outage", None, u % 1)])):
            with self.subTest(case=name):
                with self.assertRaisesRegex(d.DispatchError, "with that cause"):
                    self.timed(steps)

    def test_a_block_cause_stop_never_closes_a_block_as_stopped(self):
        # r7: logged `stopped` under the limits' STOPs, three paired blocks would leave the rate (0 attempts); only
        # the honest `cancelled` is accepted, and it counts.
        paired = [b for b in self.order if self.blocks[b][0]["kind"] == "paired"][:3]
        for cause in schedule.BLOCK_CANCEL_CAUSES:
            with self.subTest(cause=cause):
                with self.assertRaisesRegex(d.DispatchError, "no launcher or operator STOP"):
                    self.log([("started", self.b1, None, None), ("stop", None, cause, None),
                              ("stopped", self.b1, "stop", None)])
        log = schedule.parse_block_log(ts.outage_log(self.path("limits"), self.sched, paired[0], cause="usage_limit",
                                                     fail={b: "usage_limit" for b in paired[1:]}))
        # A6.9 (B3b): each limited block's first run is the one that hit the limit (its capture shows it); the
        # runner spent no other run of it.
        attempts = {r["run_id"]: tr.ok(True) for r in self.sched["runs"]
                    if r["block"] not in paired or r is self.blocks[r["block"]][0]}
        for r in self.sched["runs"]:
            if r["run_id"] in attempts:
                attempts[r["run_id"]]["results"].update(run_id=r["run_id"], task=r["task"], group=r["group"])
                tr.stamp_v2(attempts[r["run_id"]])
        fx.with_runner_decisions(attempts, log, self.sched)  # what stage1_inputs.py recomputes from the captures
        s = s1.resolve(self.sched, attempts, d.block_events(log, self.sched, None, fx.listing(log)), block_log=log, deployments=fx.listing(log))["summary"]
        self.assertEqual((s["infrastructure_invalid_attempts"], s["infrastructure_limit_exceeded"]), (6, True))
        self.assertEqual(s["cut_by_stop"], 0)


class F4NotStartedStopTests(Base):
    """Finding 4: a not_started entry raises the stage STOP with its cause, on the very next line."""

    def test_the_next_entry_is_the_stop_with_its_cause(self):
        for cause in [c for c in schedule.BLOCK_CANCEL_CAUSES if c != "sandbox_failure"]:
            with self.subTest(cause=cause):
                with self.assertRaisesRegex(d.DispatchError, "the next entry is `stop` with that cause"):
                    self.log([("not_started", self.b1, cause, None), ("started", self.b2, None, None)])
                other = "operator" if cause != "operator" else "unknown_error"
                with self.assertRaisesRegex(d.DispatchError, "the next entry is `stop` with that cause"):
                    self.log([("not_started", self.b1, cause, None), ("stop", None, other, None)])
                log = self.log(td.skipped(self.b1, cause) + td.ran(self.b2))
                self.assertEqual(log["state"][self.b1], ("not_started", cause))

    def test_until_the_stop_line_is_there_nothing_moves(self):
        data = td.write_log(self.path("pending"), self.sched, [("not_started", self.b1, "operator_cancel", None)])
        log = schedule.parse_block_log(data)
        self.assertEqual(log["pending"], (self.b1, "operator_cancel"))
        approval = td.filled(d.build_approval(self.sched, td.pins(), td.fake_delivery()))
        log0 = td.write_log(self.path("log0"), self.sched, [])
        deps = [td.deployment("aqd-stage1-" + b, i) for i, b in enumerate((self.b1, self.b2), start=1)]
        reasons = d.check_dispatch(self.b2, approval, self.sched, log0, data, deps)
        self.assertTrue(any("without its STOP line" in r for r in reasons))
        with self.assertRaisesRegex(schedule.BlockLogError, "STOP line is missing"):
            schedule.final_block_states(log, self.sched, None, fx.listing(log))
        self.assertEqual(schedule.blocks_held_back(log, self.order), set(self.order))
        done = td.write_log(self.path("done"), self.sched, td.skipped(self.b1, "operator_cancel"))
        self.assertEqual(d.check_dispatch(self.b2, approval, self.sched, log0, done, deps), [])


class F5TimeTests(Base):
    """Finding 5: the log's times never go back; a cool-down ends after its STOP and the clearing waits for it."""

    def test_times_and_cool_downs(self):
        u = "2026-12-01T10:%02d:00Z"
        head = [("started", self.b1, None, None, u % 0), ("stop", None, "usage_limit", None, u % 5),
                ("cancelled", self.b1, "usage_limit", None, u % 5)]
        for name, tail, message in (
                ("a backdated STOP", [("stop_cleared", None, None, "cool-down until 2026-12-01T10:30:00Z",
                                       "2026-12-01T09:00:00Z")], "never go back"),
                ("a cool-down ending at the STOP", [("stop_cleared", None, None, f"cool-down until {u % 5}",
                                                     u % 6)], "later than the STOP"),
                ("a clearing inside the cool-down", [("stop_cleared", None, None,
                                                      "cool-down until 2026-12-02T10:00:00Z", u % 6)],
                 "no earlier than that time")):
            with self.subTest(case=name):
                with self.assertRaisesRegex(d.DispatchError, message):
                    self.timed(head + tail)
        with self.assertRaisesRegex(d.DispatchError, "never go back"):
            self.timed([("started", self.b1, None, None, u % 9), ("completed", self.b1, None, None, u % 8)])
        with self.assertRaisesRegex(d.DispatchError, "cool-down"):  # an impossible end, cleared even after it
            self.timed(head + [("stop_cleared", None, None, "cool-down until 2026-12-32T10:00:00Z",
                                "2027-01-01T00:00:00Z")])
        ok = self.timed(head + [("stop_cleared", None, None, "cool-down until 2026-12-01T10:30:00Z", u % 30),
                                ("started", self.b2, None, None, u % 30)])
        self.assertEqual(schedule.parse_block_log(ok)["open"], self.b2)


class F6TimeoutTests(Base):
    """Finding 6: an api_retry timeout is an unknown error (an interruption), never an outage."""

    def transcript(self, events, raw=None):
        path = self.path(f"t-{len(os.listdir(self.tmp))}.ndjson")
        with open(path, "w") as h:
            for e in events:
                h.write(json.dumps(e) + "\n")
            if raw:
                h.write(raw)
        return path

    def test_a_timeout_retry_is_an_unknown_error(self):
        path = self.transcript([{"type": "system", "subtype": "init"}, {"type": "assistant", "message": {}},
                                {"type": "system", "subtype": "api_retry", "error": "timeout"},
                                {"type": "result", "subtype": "error_during_execution", "is_error": True,
                                 "result": "Request timed out"}])
        self.assertEqual(d.classify_session(path), "unknown_error")
        self.assertNotIn("timeout", d.OUTAGE_ERRORS)
        self.assertNotIn("timeout", [t for ts_ in oe.OUTAGE_ERROR_TYPES.values() for t in ts_])


class F7RateTests(Base):
    """Finding 7, as decided after it by the owner (A6.8, "Fixed 28 (Recommended)"): the invalid-attempt burden over
    the 28 original run slots decides the 10% rule; the attempt-based rate of §4 v1 is a diagnostic only."""

    def outages(self, blocks):
        """Each block in `blocks` cancelled by a verified external outage and replaced cleanly; the cited control run
        recorded with the provider error, a paired block's treatment run never started. Returns the summary.
        A6.9 (B3b): the cited run is the block's first run, where the runner closed the block; no other run started."""
        sched = copy.deepcopy(self.sched)
        for x in blocks:
            schedule.add_block_replacement(sched, x, "outage")
        log = schedule.parse_block_log(ts.outage_log(self.path("o-" + "-".join(blocks)), sched, blocks[0],
                                                     replaced=blocks, fail={x: "external_outage" for x in blocks}))
        cited = {x: self.blocks[x][0] for x in blocks}
        ev = {x: fx.for_attempt(log, x, run_id=cited[x]["run_id"]) for x in blocks}
        attempts = {}
        for r in sched["runs"]:
            if r["block"] in blocks and r["run_id"] != cited[r["block"]]["run_id"]:
                continue
            entry = tr.invalid(fx.PROVIDER_REASON) if r in cited.values() else tr.ok(True)
            entry["results"].update(run_id=r["run_id"], task=r["task"], group=r["group"])
            attempts[r["run_id"]] = tr.stamp_v2(entry)
        fx.with_capture_facts(attempts, ev)  # A6.9: captures that agree with the records' claims
        fx.with_runner_decisions(attempts, log, sched)  # A6.9 (B3b): and with the log's closings
        return s1.resolve(sched, attempts, d.block_events(log, sched, ev, fx.listing(log)), outage_evidence_by_block=ev,
                          block_log=log, deployments=fx.listing(log))["summary"]

    def burden(self, s):
        diag = s["attempt_based_rate_diagnostic"]
        return (s["infrastructure_invalid_attempts"], s["invalid_attempt_burden_denominator"],
                s["infrastructure_limit_exceeded"], diag["attempts_started_or_cancelled"])

    def test_the_cap_and_the_burden(self):
        paired = [x for x in self.order if self.blocks[x][0]["kind"] == "paired"]
        calib = next(x for x in self.order if self.blocks[x][0]["kind"] == "calibration")
        self.assertEqual(self.burden(self.outages(paired[:1])), (2, 28, False, 30))  # one paired outage
        self.assertEqual(self.burden(self.outages(paired[:2])), (4, 28, True, 32))  # two: exceeded either way
        s = self.outages([paired[0], calib])  # 3 of 28 exceeds; the diagnostic's 3 of 31 decides nothing
        self.assertEqual(self.burden(s), (3, 28, True, 31))
        self.assertAlmostEqual(s["invalid_attempt_burden"], 3 / 28)
        self.assertAlmostEqual(s["attempt_based_rate_diagnostic"]["rate"], 3 / 31)
        self.assertIs(s["attempt_based_rate_diagnostic"]["decides_nothing"], True)
        self.assertNotIn("infrastructure_invalid_rate", s)
        self.assertIn('"Fixed 28 (Recommended)"', s1.__doc__)


class ResolverCommandLineTests(Base):
    """A6.7: the resolver's --block-log, required for a Stage 1 schedule, and never silently missing."""

    def test_a_named_block_log_must_exist(self):
        runs = tr.pair("b1")
        attempts = {}
        for r in runs:
            attempts[r["run_id"]] = tr.stamp_v2(tr.ok(True))
            attempts[r["run_id"]]["results"].update(run_id=r["run_id"], task=r["task"], group=r["group"])
        paths = {}
        for name, data in (("s", {"runs": runs}), ("a", attempts), ("b", {"b1": tr.done()})):
            paths[name] = self.path(name + ".json")
            with open(paths[name], "w") as h:
                json.dump(data, h)
        cmd = [sys.executable, "-I", s1.__file__, "--schedule", paths["s"], "--attempts", paths["a"], "--blocks",
               paths["b"], "--out", self.path("out.json")]
        self.assertEqual(subprocess.run(cmd, capture_output=True, text=True).returncode, 0)
        proc = subprocess.run(cmd + ["--block-log", self.path("missing.jsonl")], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no block log", proc.stderr)


class F8ClassTests(Base):
    """Finding 8: a sandbox failure cut by STOP is reported as a sandbox failure, for both runs of its block."""

    def test_a_sandbox_failure_cut_by_stop(self):
        runs = []
        for i in range(1, 15):
            runs += tr.pair(f"b{i}", rep=i)
        attempts = {r["run_id"]: tr.ok(True) for r in runs}
        attempts["b1-c"]["results"]["placeholders_not_empty"] = [".env"]
        events = {f"b{i}": tr.done() for i in range(1, 15)}
        events["b1"] = {"state": "cancelled", "cause": "stop"}
        s = tr.Stage1RecordTests.resolve(self, runs, attempts, events)["summary"]
        self.assertEqual(s["sandbox_failures"], 1)
        # Corrected by A6.9 (G6): a STOP-cut block is classed by its STOP (here none is named: unknown), and the
        # sandbox failure is the separate diagnostic above.
        self.assertEqual(s["infrastructure_invalid_by_class"], {"unknown": {"control": 1, "treatment": 1}})
        # In a block cancelled for another cause, the run with the sandbox failure is classed by it first.
        events["b1"] = {"state": "cancelled", "cause": "usage_limit"}
        s = tr.Stage1RecordTests.resolve(self, runs, copy.deepcopy(attempts), events)["summary"]
        self.assertEqual(s["infrastructure_invalid_by_class"], {"sandbox_failure": {"control": 1, "treatment": 0},
                                                                "resource_constraint": {"control": 0, "treatment": 1}})


class F9TypeTests(Base):
    """Finding 9: every field is type-checked, so a malformed record is refused, never a crash."""

    def test_malformed_fields_are_refused_not_crashes(self):
        log = self.log(self.cut(self.b1, "external_outage"))
        good = whole(fx.for_attempt(log, self.b1, run_id=self.control))
        self.replace(log, good)
        bad = {}
        for path, value in ((("run_error", "source"), ["cli"]), (("run_error", "error_type"), ["api_error"]),
                            (("incident", "provider"), ["anthropic"]), (("incident", "component"), ["Claude Code"]),
                            (("run_error", "http_status"), 529.0), (("schema_version",), 1.0),
                            (("incident", "incident_id"), 7)):
            r = copy.deepcopy(good)
            target = r
            for k in path[:-1]:
                target = target[k]
            target[path[-1]] = value
            bad[f"{path[-1]}={value!r}"] = r
        for name, page in (("no page url", {"id": "p1"}), ("a page url that is not text", {"url": 7})):
            r = copy.deepcopy(good)
            raw = json.loads(r["incident"]["raw_json"])
            raw["page"] = page
            r["incident"]["raw_json"] = json.dumps(raw)
            bad[name] = r
        for ident in (7, "", None):  # the cited ID equals the raw one, but is not an ID
            r = copy.deepcopy(good)
            raw = json.loads(r["incident"]["raw_json"])
            raw["incident"]["id"] = r["incident"]["incident_id"] = ident
            r["incident"]["raw_json"] = json.dumps(raw)
            bad[f"incident id {ident!r}"] = r
        dup = copy.deepcopy(good)
        raw = json.loads(dup["incident"]["raw_json"])
        dup["incident"]["raw_json"] = json.dumps(raw)[:-1] + ', "incident": ' + json.dumps(raw["incident"]) + "}"
        bad["a duplicate key"] = dup
        for name, record in bad.items():
            with self.subTest(case=name):
                # A6.10 (GPT round 4, 1.1): an unreadable raw incident is refused as unreadable, never a verdict.
                # A6.11 (F4): a malformed record is refused too, never a not_eligible verdict.
                expected = "outage evidence is unreadable" if name == "a duplicate key" else \
                    "not replacement-eligible|outage evidence is refused"
                with self.assertRaisesRegex(ValueError, expected):
                    self.replace(log, record)
        # The command line keeps its exit codes: 1 for a malformed record, never a traceback. A6.9 (G2): 1 for the
        # good record too, since the command line never reaches the test-only attestation hook (part A).
        log_path, ev_path = self.path("cli-log"), self.path("cli-ev")
        td.write_log(log_path, self.sched, self.cut(self.b1, "external_outage"))
        twice = json.dumps(good)[:-1] + ', "block": ' + json.dumps(good["block"]) + "}"  # a repeated key
        # A6.11 (F4): a malformed record is refused (exit 2); the good one is not eligible (1: unverified attestation).
        for record, code in ((bad["source=['cli']"], 2), (good, 1), (twice, 2)):
            with open(ev_path, "w") as h:
                h.write(record) if isinstance(record, str) else json.dump(record, h)
            proc = subprocess.run([sys.executable, os.path.join(HARNESS, "outage_evidence.py"), "verify",
                                   "--evidence", ev_path, "--block-log", log_path, "--block", self.b1],
                                  capture_output=True, text=True)
            self.assertEqual((proc.returncode, proc.stderr), (code, ""))


class F10WeakTestTests(Base):
    """Finding 10: the rules a broken-on-purpose pass showed untested."""

    def test_the_error_is_not_before_the_attempt(self):
        att = fx.attempt()  # 10:00 to 10:20; the incident runs 09:30 to 12:00
        with self.assertRaises(oe.EvidenceRefused):  # A6.11 (F4): an error before its own session: refused
            oe.eligible(fx.evidence(self.b1, error_at="2026-12-01T09:45:00Z"), self.b1, att)
        self.assertTrue(oe.eligible(fx.evidence(self.b1, error_at="2026-12-01T10:00:00Z"), self.b1, att))

    def test_a_raw_time_without_a_time_zone_is_refused(self):
        att = fx.attempt()
        for field in ("started_at", "resolved_at"):
            with self.subTest(field=field):
                raw = json.loads(fx.raw_incident())
                raw["incident"][field] = raw["incident"][field].rstrip("Z")
                rec = fx.evidence(self.b1, raw=json.dumps(raw))
                with self.assertRaises(oe.EvidenceRefused):  # A6.11 (F4): a malformed raw time: refused
                    oe.eligible(rec, self.b1, att)

    def test_the_help_names_the_a6_causes(self):
        for args in ([], ["classify"]):
            out = subprocess.run([sys.executable, "-I", d.__file__] + args + ["--help"], capture_output=True,
                                 text=True).stdout
            with self.subTest(args=args):
                self.assertNotIn("service outage", out)
                self.assertIn("outage-type", out)


class AlsoTests(Base):
    """The suggested fail-closed hardening: malformed transcripts, and block events bound to the log."""

    def test_a_malformed_transcript_line_is_an_unknown_error(self):
        path = self.path("bad.ndjson")
        with open(path, "w") as h:
            h.write(json.dumps({"type": "system", "subtype": "init"}) + "\n")
            h.write("{not json\n")
            h.write(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok"}) + "\n")
        self.assertEqual(d.classify_session(path), "unknown_error")
        self.assertTrue(d.terminal_cli_error(path))
        with open(path, "a") as h:
            h.write("{truncated last line")  # a killed session's tail is dropped, not counted
        self.assertEqual(d.classify_session(path), "unknown_error")

    def test_the_block_events_are_the_logs(self):
        resolve, b, events = tr.Stage1RecordTests.replaced_stage(self)
        resolve()
        other = next(x for x in events if x not in (b, b + "-R"))
        for name, changed in (("a cause relabelled", {b: {"state": "cancelled", "cause": "usage_limit"}}),
                              ("a completed block cut", {other: {"state": "cancelled", "cause": "stop"}}),
                              ("an extra field", {b: dict(events[b], note="x")})):
            with self.subTest(case=name):
                ev = dict(events, **changed)
                with self.assertRaisesRegex(s1.ContractError, "not the block log's"):
                    resolve(events=ev)


if __name__ == "__main__":
    unittest.main()
