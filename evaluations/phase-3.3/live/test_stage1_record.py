"""Rehearsal cases for the Stage 1 record contract (STAGE1-RECORD.md; review 2026-11-26, finding 3).

Synthetic records only: no model, no network, no private task material. Each case is one situation the contract
must resolve the same way before and after Stage 1 runs."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stage1_record as s1  # noqa: E402

import a6_fixtures  # noqa: E402
import schedule  # noqa: E402  (on sys.path through stage1_record)
import stage1_dispatch  # noqa: E402
import test_stage1_schedule as ts  # noqa: E402  (its fixtures; its tests are not re-run from here)

SCOPE = s1.SCOPE_REASON
PROVIDER = "session ended with a provider/API error (x)"


def run(run_id, block, group, task="H4", tier="hard", kind="paired", rep=1, replaces=None):
    r = {"run_id": run_id, "block": block, "task": task, "tier": tier, "group": group, "kind": kind,
         "repetition": rep}
    if replaces:
        r["replaces_block"] = replaces
    return r


def pair(block, task="H4", tier="hard", rep=1, replaces=None, prefix=None):
    p = prefix or block
    return [run(f"{p}-c", block, "control", task, tier, rep=rep, replaces=replaces),
            run(f"{p}-t", block, "treatment", task, tier, rep=rep, replaces=replaces)]


def ok(fully=True, timed_out=False, scope=False, tokens=1000, invoked=False, loaded=False, before=None):
    return {"results": {"recorded": True, "valid": True, "invalid_reasons": [], "timed_out": timed_out,
                        "scope_violation": scope, "arm_matches": True, "invoked": invoked, "loaded": loaded,
                        "total_tokens": None if timed_out else tokens,
                        "tokens_missing_reason": "timed_out" if timed_out else None, "duration_seconds": 100},
            "score": {"evaluation_status": "valid", "fully_correct": fully, "requires_review": False,
                      "review_subject_sha256": "c0de" * 16, "hidden_pass_fraction": 1.0 if fully else 0.5},
            "review": None, "invocation": {"before_first_edit": before}}


def reviewed(entry, verdict, subject="c0de" * 16, scorer="scorer-1", flagged=False):
    entry["score"]["requires_review"] = flagged
    entry["review"] = {"tamper_review": verdict, "tamper_review_subject": subject, "scorer_id": scorer}
    return entry


def invalid(*reasons):
    return {"results": {"recorded": True, "valid": False, "invalid_reasons": list(reasons), "timed_out": False,
                        "scope_violation": SCOPE in reasons, "arm_matches": True, "total_tokens": 900}}


def done():
    return {"state": "completed"}


def stamp_v2(entry):
    """Amendment A1 (contract v2): results_record.py v2 writes the run's timeout and its non-empty placeholders into
    every recorded entry; stamp the clean values, as it would for a run with an intact sandbox."""
    res = entry.get("results") if isinstance(entry, dict) else None
    if isinstance(res, dict) and res.get("recorded") is True:
        res.setdefault("timeout_seconds", 2700)
        res.setdefault("run_record_present", True)  # the launcher wrote run-record.json (review finding 4)
        res.setdefault("placeholders_not_empty", [])
    return entry


REVIEW = {"reviewer": "owner", "reviewed_utc": "2026-12-01T10:00:00Z", "conclusion": "no_breach_found",
          "notes": "bind mount failed before the run; fixed"}


class Stage1RecordTests(unittest.TestCase):
    def resolve(self, runs, attempts, blocks, stamp=True, evidence=None):
        # results_record.py writes run_id, task and group into each entry; stamp them as it would.
        if stamp:
            by_id = {r["run_id"]: r for r in runs}
            for run_id, entry in attempts.items():
                res = entry.get("results") if isinstance(entry, dict) else None
                if isinstance(res, dict) and run_id in by_id:
                    for k in ("run_id", "task", "group"):
                        res.setdefault(k, by_id[run_id][k])
                stamp_v2(entry)
        return s1.resolve({"runs": runs}, attempts, blocks, outage_evidence_by_block=evidence)

    def slot(self, result, name):
        return next(x for x in result["slots"] if x["slot"] == name)

    def replaced_stage(self, fail=None, cited_record=None, evidence=True, source="cli"):
        """A6.7: a real Stage 1 schedule whose first paired block B was cancelled by an external outage and
        replaced: its final block log (the replacement block B-R cancelled by `fail`, if given), the outage evidence
        bound to B's attempt, and every run recorded clean but B's: its control run ended on the provider error the
        evidence cites (or `cited_record`), its treatment run never started. Returns (resolve, B, the log's block
        events)."""
        sched = ts.stage1()
        blocks = ts.blocks_of(sched)
        # A6.9 (B3b): the first paired block whose first run is its control run, which the outage ended (the
        # runner closes the block there, so its treatment run never started).
        b = next(x for x, ms in blocks.items() if ms[0]["kind"] == "paired" and ms[0]["group"] == "control")
        schedule.add_block_replacement(sched, b, "verified outage")
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        log = schedule.parse_block_log(ts.outage_log(os.path.join(tmp, "log.jsonl"), sched, b, replaced=(b,),
                                                     fail={b + "-R": fail} if fail else None))
        cited = next(r["run_id"] for r in blocks[b] if r["group"] == "control")
        lost = next(r["run_id"] for r in blocks[b] if r["group"] == "treatment")
        ev = {b: a6_fixtures.for_attempt(log, b, run_id=cited)} if evidence else None
        if evidence and source == "github":  # a GitHub outage that cut the run it names
            att = schedule.block_attempt(log, b)
            ev = {b: a6_fixtures.github_evidence(b, run_id=cited, window=(att["start_utc"], att["end_utc"]),
                                                 error_at=att["start_utc"])}

        def resolve(attempts=None, events=None, evidence=ev, block_log=log, capture=True):
            entries = {r["run_id"]: ok(True) for r in sched["runs"] if r["run_id"] != lost}
            entries[cited] = cited_record if cited_record is not None else invalid(PROVIDER)
            entries.update(attempts or {})
            by_id = {r["run_id"]: r for r in sched["runs"]}
            for run_id, entry in entries.items():
                for k in ("run_id", "task", "group"):
                    entry["results"].setdefault(k, by_id[run_id][k])
                stamp_v2(entry)
            if capture:  # A6.9: a capture that agrees with the record's claim
                a6_fixtures.with_capture_facts(entries, ev)
            if block_log is not None:  # A6.9 (B3b): and runner decisions that agree with the log's closings
                a6_fixtures.with_runner_decisions(entries, block_log, sched)
            return s1.resolve(sched, entries, log_events if events is None else events,
                              outage_evidence_by_block=evidence, block_log=block_log, deployments=None if block_log is None else a6_fixtures.listing(block_log))
        log_events = stage1_dispatch.block_events(log, sched, ev, a6_fixtures.listing(log)) if evidence else None
        return resolve, b, log_events

    def test_a_completed_block_is_scored(self):
        r = self.resolve(pair("b1"), {"b1-c": ok(False), "b1-t": ok(True, invoked=True, loaded=True, before=True)},
                         {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["disposition"], "scored")
        self.assertEqual(self.slot(r, "b1:control")["cause"], "wrong_code")
        self.assertIs(self.slot(r, "b1:treatment")["strictly_correct"], True)
        arm = r["summary"]["per_arm"]["treatment"]
        self.assertEqual((arm["invoked"], arm["loaded"], arm["loaded_before_first_edit"]), (1, 1, 1))

    def test_block_cancellation_invalidates_both_runs_and_keeps_the_original_outcome(self):
        # A usage limit hit the treatment run; the control had already finished and passed.
        r = self.resolve(pair("b1"), {"b1-c": ok(True)}, {"b1": {"state": "cancelled", "cause": "usage_limit"}})
        for g in ("control", "treatment"):
            self.assertEqual(self.slot(r, f"b1:{g}")["disposition"], "infrastructure")
            self.assertFalse(self.slot(r, f"b1:{g}")["counted"])
        c = next(a for a in r["attempts"] if a["run_id"] == "b1-c")
        self.assertEqual(c["outcome_before_block_rule"]["fully_correct"], True)
        self.assertEqual(c["cause"], "usage_limit")
        self.assertEqual(r["blocks"]["b1"], "infrastructure_invalid")
        self.assertEqual(r["summary"]["invalid_attempt_burden"], 1.0)

    def test_one_infrastructure_failure_invalidates_the_whole_block(self):
        r = self.resolve(pair("b1"), {"b1-c": ok(True), "b1-t": invalid("session ended with a provider/API error (x)")},
                         {"b1": done()})
        self.assertEqual(self.slot(r, "b1:treatment")["cause"], "provider_error")
        self.assertEqual(self.slot(r, "b1:control")["cause"], "block_invalidated:provider_error")
        self.assertFalse(self.slot(r, "b1:control")["counted"])

    def test_replacement_block_supplies_the_slots_and_the_original_is_kept(self):
        resolve, b, events = self.replaced_stage()
        rc = b + "-R"
        # A6: a replacement counts only after an external outage whose evidence verifies; never without it, never
        # without the block log it is bound to (A6.7), never with block events that are not the log's.
        with self.assertRaisesRegex(s1.ContractError, "evidence missing"):  # A6.9 (B3a)
            resolve(evidence={})
        with self.assertRaisesRegex(s1.ContractError, "resolved with its final block log"):  # A6.9: any Stage 1
            resolve(block_log=None)
        with self.assertRaisesRegex(s1.ContractError, "not the block log's"):
            resolve(events=dict(events, **{b: {"state": "cancelled", "cause": "rate_limit"}}))
        r = resolve()
        c = self.slot(r, f"{b}:control")
        self.assertEqual((c["replaced"], c["counted"], len(c["attempts"])), (True, True, 2))
        self.assertEqual(r["blocks"][b], "infrastructure_invalid")
        self.assertEqual(r["blocks"][rc], "resolved")
        self.assertEqual(len(r["slots"]), 28)
        s = r["summary"]
        self.assertEqual((s["attempts_started_or_cancelled"], s["infrastructure_invalid_attempts"]), (30, 2))

    def test_a_failed_replacement_leaves_the_slot_in_the_bounds(self):
        resolve, b, _ = self.replaced_stage(fail="usage_limit")
        r = resolve()
        self.assertEqual(self.slot(r, f"{b}:control")["disposition"], "infrastructure")
        self.assertEqual(self.slot(r, f"{b}:control")["cause"], "usage_limit")

    def test_wrong_code_is_never_replaced(self):
        runs = pair("b1") + pair("b1r", replaces="b1")
        # A6.7: a replacement is read only with the block log, which never replaces a completed block.
        with self.assertRaisesRegex(s1.ContractError, "needs the block log"):
            self.resolve(runs, {"b1-c": ok(False), "b1-t": ok(False), "b1r-c": ok(True), "b1r-t": ok(True)},
                         {"b1": done(), "b1r": done()})
        sched = ts.stage1()
        b = next(iter(ts.blocks_of(sched)))
        schedule.add_block_replacement(sched, b, "wrong code")
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp))
        path = os.path.join(tmp, "l")
        stage1_dispatch.append_log(path, "opened", note=f"seed={sched['seed']}", utc="2026-12-01T10:00:00Z")
        for step in (("started", b, None, None), ("completed", b, None, None)):
            stage1_dispatch.append_log(path, *step, utc="2026-12-01T10:01:00Z")
        with self.assertRaisesRegex(stage1_dispatch.DispatchError, "only a block closed by an external_outage"):
            stage1_dispatch.append_log(path, "replaced", b, None, "wrong code", utc="2026-12-01T10:02:00Z")

    def test_one_replacement_per_block(self):
        runs = pair("b1") + pair("b1r", replaces="b1") + pair("b1s", replaces="b1")
        with self.assertRaisesRegex(s1.ContractError, "more than one replacement"):
            self.resolve(runs, {}, {})
        runs = pair("b1") + pair("b1r", replaces="b1") + pair("b1s", replaces="b1r")
        with self.assertRaisesRegex(s1.ContractError, "replaces a replacement"):
            self.resolve(runs, {}, {})

    def test_a_replacement_must_have_the_same_slots(self):
        runs = pair("b1") + pair("b1r", task="H6", replaces="b1")
        with self.assertRaisesRegex(s1.ContractError, "same slots"):
            self.resolve(runs, {}, {})

    def test_a_timeout_is_an_outcome_with_its_token_record_missing(self):
        r = self.resolve(pair("b1"), {"b1-c": ok(True), "b1-t": ok(False, timed_out=True)}, {"b1": done()})
        t = self.slot(r, "b1:treatment")
        self.assertEqual((t["counted"], t["cause"], t["fully_correct"]), (True, "timeout", False))
        arm = r["summary"]["per_arm"]["treatment"]
        self.assertEqual((arm["timeouts"], arm["token_records_missing"]), (1, 1))
        a = next(x for x in r["attempts"] if x["run_id"] == "b1-t")
        self.assertEqual((a["tokens_missing_reason"], a["cause"]), ("timed_out", "timeout"))

    def test_scope_violation_is_an_agent_failure_in_both_harness_forms(self):
        # Before H2 the harness marks the run invalid; after H2 it is valid and scored on its mutable files.
        r = self.resolve(pair("b1"), {"b1-c": invalid(SCOPE), "b1-t": ok(True, scope=True)}, {"b1": done()})
        c, t = self.slot(r, "b1:control"), self.slot(r, "b1:treatment")
        self.assertEqual((c["disposition"], c["cause"], c["fully_correct"], c["strictly_correct"]),
                         ("agent", "scope_violation", False, False))
        self.assertEqual((t["disposition"], t["cause"], t["fully_correct"], t["strictly_correct"]),
                         ("scored", "scope_violation", True, False))
        self.assertEqual(r["blocks"]["b1"], "resolved")

    def test_scope_violation_with_another_reason_is_unattributed(self):
        r = self.resolve(pair("b1"), {"b1-c": invalid(SCOPE, "no export analysed"), "b1-t": ok(True)},
                         {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["disposition"], "unattributed")
        self.assertTrue(self.slot(r, "b1:treatment")["counted"])

    def test_tamper_and_evaluation_states(self):
        conf, susp, bad = reviewed(ok(True), "confirmed"), reviewed(ok(True), "suspected"), ok(True)
        bad["score"] = {"evaluation_status": "invalid"}
        runs = pair("b1") + pair("b2", rep=2)
        r = self.resolve(runs, {"b1-c": conf, "b1-t": susp, "b2-c": bad, "b2-t": ok(True)},
                         {"b1": done(), "b2": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "tamper_confirmed")
        self.assertEqual(self.slot(r, "b1:control")["fully_correct"], False)
        self.assertEqual(self.slot(r, "b1:treatment")["disposition"], "unattributed")
        self.assertEqual(self.slot(r, "b2:control")["cause"], "evaluation_invalid")
        self.assertEqual(r["blocks"]["b2"], "resolved")  # an evaluator error is not rerun by running the agent again

    def test_a_control_that_loaded_the_skill_is_an_arm_failure(self):
        r = self.resolve(pair("b1"), {"b1-c": ok(True, loaded=True), "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "arm_mismatch")
        self.assertEqual(r["blocks"]["b1"], "infrastructure_invalid")

    def test_stop_leaves_later_blocks_not_run_and_outside_the_rate(self):
        runs = pair("b1") + pair("b2", rep=2)
        r = self.resolve(runs, {"b1-c": ok(True), "b1-t": ok(True)},
                         {"b1": done(), "b2": {"state": "not_started", "cause": "stop"}})
        self.assertEqual(self.slot(r, "b2:control")["disposition"], "not_run")
        s = r["summary"]
        self.assertEqual((s["attempts_started_or_cancelled"], s["not_run_after_stop"]), (2, 2))
        self.assertEqual(s["invalid_attempt_burden"], 0.0)  # A6.8: a block STOP kept from starting is outside

    def test_a_missing_record_in_a_completed_block_is_infrastructure(self):
        r = self.resolve(pair("b1"), {"b1-c": ok(True)}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:treatment")["cause"], "no_record")
        self.assertEqual(r["blocks"]["b1"], "infrastructure_invalid")

    def test_hard_control_stop_rule_uses_bounds(self):
        runs, attempts, blocks = [], {}, {}
        for i in range(8):
            b = f"k{i}"
            runs.append(run(f"{b}-c", b, "control", task="H4" if i < 4 else "H6", kind="calibration", rep=i))
            blocks[b] = done()
            attempts[f"{b}-c"] = ok(i < 6)
        rule = self.resolve(runs, attempts, blocks)["summary"]["hard_control_stop_rule"]
        self.assertEqual((rule["successes"], rule["decided"], rule["stop_if_all_open_fail"],
                          rule["stop_if_all_open_succeed"]), (6, True, False, False))
        attempts["k7-c"] = invalid("launcher stopped at step 'x'")
        attempts["k6-c"] = ok(True)
        rule = self.resolve(runs, attempts, blocks)["summary"]["hard_control_stop_rule"]
        # 7 successes and k7 open: the rule fires under both bounds.
        self.assertEqual((rule["successes"], rule["not_counted"], rule["decided"]), (7, 1, True))
        attempts["k6-c"] = invalid("launcher stopped at step 'x'")
        rule = self.resolve(runs, attempts, blocks)["summary"]["hard_control_stop_rule"]
        self.assertEqual((rule["successes"], rule["not_counted"], rule["decided"]), (6, 2, False))
        self.assertEqual((rule["stop_if_all_open_fail"], rule["stop_if_all_open_succeed"]), (False, True))
        # Fewer than 8 hard control slots never decide the rule, even at 7 of 7.
        for i in range(7):
            attempts[f"k{i}-c"] = ok(True)
        rule = self.resolve(runs[:7], {k: v for k, v in attempts.items() if k != "k7-c"},
                            {k: v for k, v in blocks.items() if k != "k7"})["summary"]["hard_control_stop_rule"]
        self.assertEqual((rule["slots"], rule["successes"], rule["decided"]), (7, 7, False))

    def test_contract_violations_are_refused(self):
        with self.assertRaisesRegex(s1.ContractError, "lacks tier"):
            s1.resolve({"runs": [{"run_id": "a", "block": "b", "task": "t", "group": "control", "kind": "paired",
                                  "repetition": 1}]}, {}, {})
        with self.assertRaisesRegex(s1.ContractError, "holds"):
            self.resolve(pair("b1")[:1], {}, {"b1": done()})
        with self.assertRaisesRegex(s1.ContractError, "not in the schedule"):
            self.resolve(pair("b1"), {"zz": ok()}, {"b1": done()})
        with self.assertRaisesRegex(s1.ContractError, "no block event"):
            self.resolve(pair("b1"), {}, {})
        with self.assertRaisesRegex(s1.ContractError, "outside the contract"):
            self.resolve(pair("b1"), {}, {"b1": {"state": "cancelled", "cause": "the agent was slow"}})

    def test_cli_writes_a_versioned_record_or_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            paths = {}
            for name, data in (("s", {"runs": pair("b1")}), ("a", {"b1-c": stamp_v2(ok()), "b1-t": stamp_v2(ok())}),
                               ("b", {"b1": done()})):
                paths[name] = os.path.join(d, name + ".json")
                with open(paths[name], "w") as h:
                    json.dump(data, h)
            out = os.path.join(d, "out.json")
            cmd = [sys.executable, "-I", s1.__file__, "--schedule", paths["s"], "--attempts", paths["a"],
                   "--blocks", paths["b"], "--out", out]
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            with open(out) as h:
                self.assertEqual(json.load(h)["schema"], "aqd-phase-3.3-stage1-record-v2")
            with open(paths["b"], "w") as h:
                json.dump({}, h)
            os.remove(out)
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(os.path.exists(out))

    # ------------------------------------------------ cases added after the adversarial review (2026-11-26)

    def test_a_flagged_run_counts_only_with_a_verdict_that_names_the_scored_code(self):
        cases = [(None, {}, "review_pending"), ("none", {"subject": "beef" * 16}, "review_subject_mismatch"),
                 ("none", {"scorer": " "}, "review_no_scorer"), ("none", {}, None)]
        for verdict, kw, cause in cases:
            entry = ok(True)
            if verdict is None:
                entry["score"]["requires_review"] = True
            else:
                reviewed(entry, verdict, flagged=True, **kw)
            r = self.resolve(pair("b1"), {"b1-c": entry, "b1-t": ok(True)}, {"b1": done()})
            c = self.slot(r, "b1:control")
            self.assertEqual((c["counted"], c["cause"]), (cause is None, cause), verdict)

    def test_an_unverified_confirmed_verdict_is_not_the_agents_failure(self):
        for kw in ({"subject": None}, {"scorer": None}):
            r = self.resolve(pair("b1"), {"b1-c": reviewed(ok(True), "confirmed", **kw), "b1-t": ok(True)},
                             {"b1": done()})
            self.assertEqual(self.slot(r, "b1:control")["disposition"], "unattributed")
        r = self.resolve(pair("b1"), {"b1-c": reviewed(ok(True), "maybe"), "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "tamper_review_unknown")

    def test_a_slot_in_two_original_blocks_is_refused(self):
        with self.assertRaisesRegex(s1.ContractError, "two original blocks"):
            self.resolve(pair("b1") + pair("b2"), {}, {"b1": done(), "b2": done()})

    def test_a_record_filed_under_the_wrong_run_is_an_arm_failure(self):
        swapped = ok(True)
        swapped["results"].update(run_id="b1-c", task="H4", group="control")
        r = self.resolve(pair("b1"), {"b1-c": ok(True), "b1-t": swapped}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:treatment")["cause"], "arm_mismatch")
        bad = ok(True)
        bad["results"]["arm_matches"] = False
        r = self.resolve(pair("b1"), {"b1-c": ok(True), "b1-t": bad}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:treatment")["cause"], "arm_mismatch")

    def test_process_measures_describe_the_attempt_that_counts(self):
        resolve, b, _ = self.replaced_stage()
        treatment = next(r for r in ts.blocks_of(ts.stage1())[b] if r["group"] == "treatment")
        r = resolve({treatment["run_id"]: ok(True, timed_out=True, invoked=True, loaded=True, before=True)})
        arm = r["summary"]["per_arm"]["treatment"]
        # 12 counted treatment slots; the replaced slot's process measures are its replacement's, never the
        # cancelled original's (which invoked and loaded the skill and timed out).
        self.assertEqual((arm["invocation_denominator"], arm["invoked"], arm["loaded"]), (12, 0, 0))
        self.assertEqual((arm["token_records_complete"], arm["token_records_missing"]), (12, 0))
        self.assertEqual(arm["attempts"], 13)

    def test_scope_and_timeout_counts_come_from_the_run_not_its_cause(self):
        r = self.resolve(pair("b1") + pair("b2", rep=2),
                         {"b1-c": ok(False, scope=True), "b1-t": ok(True, timed_out=True),
                          "b2-c": ok(False, scope=True, timed_out=True), "b2-t": ok(True)},
                         {"b1": done(), "b2": done()})
        arm = r["summary"]["per_arm"]
        self.assertEqual((arm["control"]["scope_violations"], arm["control"]["timeouts"]), (2, 1))
        self.assertEqual(arm["treatment"]["timeouts"], 1)
        self.assertIs(self.slot(r, "b1:control")["scope_violation"], True)

    def test_a_block_cut_by_stop_counts_in_the_burden_and_is_never_replaced(self):
        # Corrected by A6: a block cut by STOP is never replaceable, whatever evidence is offered (A6.7: the log
        # refuses its `replaced` entry, and the resolver reads a replacement only with that log).
        sched = ts.stage1()
        b = next(iter(ts.blocks_of(sched)))
        path = os.path.join(tempfile.mkdtemp(), "log.jsonl")
        self.addCleanup(lambda: __import__("shutil").rmtree(os.path.dirname(path)))
        stage1_dispatch.append_log(path, "opened", note=f"seed={sched['seed']}", utc="2026-12-01T10:00:00Z")
        for step in (("started", b, None, None), ("stop", None, "operator", None), ("stopped", b, "stop", None)):
            stage1_dispatch.append_log(path, *step, utc="2026-12-01T10:01:00Z")
        with self.assertRaisesRegex(stage1_dispatch.DispatchError, "only a block closed by an external_outage"):
            stage1_dispatch.append_log(path, "replaced", b, None, "x", utc="2026-12-01T10:02:00Z")
        r = self.resolve(pair("b1"), {"b1-c": ok(True)}, {"b1": {"state": "cancelled", "cause": "stop"}})
        self.assertEqual(r["blocks"]["b1"], "stopped")
        s = r["summary"]
        # A6.8 ("Count all, by class"): both runs count in the burden; with no STOP cause given, as unknown.
        self.assertEqual((s["cut_by_stop"], s["attempts_started_or_cancelled"], s["invalid_attempt_burden"]),
                         (2, 0, 1.0))
        self.assertEqual(s["infrastructure_invalid_by_class"], {"unknown": {"control": 1, "treatment": 1}})

    def test_a_block_marked_not_started_cannot_hide_recorded_runs(self):
        with self.assertRaisesRegex(s1.ContractError, "not started"):
            self.resolve(pair("b1"), {"b1-c": ok(True)}, {"b1": {"state": "not_started", "cause": "stop"}})

    def test_a_block_that_never_started_for_infrastructure_counts_in_the_rate(self):
        r = self.resolve(pair("b1") + pair("b2", rep=2), {"b1-c": ok(True), "b1-t": ok(True)},
                         {"b1": done(), "b2": {"state": "not_started", "cause": "external_outage"}})
        self.assertEqual(r["blocks"]["b2"], "infrastructure_invalid")
        self.assertEqual(r["summary"]["invalid_attempt_burden"], 0.5)

    def test_malformed_scores_and_reasons_are_never_counted(self):
        bad = ok(True)
        bad["score"]["fully_correct"] = "yes"
        odd = invalid({"reason": "x"})
        r = self.resolve(pair("b1"), {"b1-c": bad, "b1-t": odd}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "score_malformed")
        self.assertEqual(self.slot(r, "b1:treatment")["cause"], "record_malformed")
        unflagged = ok(True)
        del unflagged["score"]["requires_review"]
        r = self.resolve(pair("b1"), {"b1-c": unflagged, "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "score_malformed")

    def test_unknown_blocks_and_replacement_targets_are_refused(self):
        with self.assertRaisesRegex(s1.ContractError, "replaces unknown block"):
            self.resolve(pair("b1r", replaces="b9"), {}, {"b1r": done()})
        with self.assertRaisesRegex(s1.ContractError, "not in the schedule"):
            self.resolve(pair("b1"), {}, {"b1": done(), "b9": done()})
        with self.assertRaisesRegex(s1.ContractError, "must be strings"):
            self.resolve([dict(x, block=["b1"]) for x in pair("b1")], {}, {})


def dispatched(entry, bundle="b0" * 32, schedule="5c" * 32, image=None, stop_file=False):
    entry["dispatch"] = {"schedule_sha256": schedule, "bundle_sha256": bundle, "runner_image": image,
                         "stop_file": stop_file}
    return entry


class AmendmentA1Tests(unittest.TestCase):
    """STAGE1-RECORD.md §7, amendment A1 (2026-11-30): timeout guard, owner decision 7, H1 and H6 in the record."""
    resolve = Stage1RecordTests.resolve
    slot = Stage1RecordTests.slot

    def stamped(self, runs, run_id, entry, v2=True):
        """Stamp an entry as results_record.py would, without going through resolve()."""
        by_id = {r["run_id"]: r for r in runs}
        for k in ("run_id", "task", "group"):
            entry["results"].setdefault(k, by_id[run_id][k])
        return stamp_v2(entry) if v2 else entry

    def attempt(self, r, run_id):
        return next(a for a in r["attempts"] if a["run_id"] == run_id)

    # --- the timeout guard (INTEGRATION-DRYRUN.md; analyze.py line 251)
    def test_a_run_whose_timeout_is_not_2700_is_refused(self):
        for bad in (60, 2699, "2700", True, 2700.0):
            entry = ok(True)
            entry["results"]["timeout_seconds"] = bad
            with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
                self.resolve(pair("b1"), {"b1-c": entry, "b1-t": ok(True)}, {"b1": done()})
        # A valid run with no recorded timeout (null, or the field absent) is refused too.
        entry = ok(True)
        entry["results"]["timeout_seconds"] = None
        with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
            self.resolve(pair("b1"), {"b1-c": entry, "b1-t": ok(True)}, {"b1": done()})
        runs = pair("b1")
        entry = self.stamped(runs, "b1-c", ok(True), v2=False)
        entry["results"]["placeholders_not_empty"] = []
        with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
            s1.resolve({"runs": runs}, {"b1-c": entry, "b1-t": self.stamped(runs, "b1-t", ok(True))}, {"b1": done()})
        # An agent failure is refused as well: a dry-run scope violation must not count as a 0.
        entry = invalid(SCOPE)
        entry["results"]["timeout_seconds"] = 120
        with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
            self.resolve(pair("b1"), {"b1-c": entry, "b1-t": ok(True)}, {"b1": done()})

    def test_a_null_timeout_is_accepted_only_for_a_run_stopped_before_its_run_record(self):
        early = invalid("launcher stopped at step 'build-home'")
        early["results"].update(timeout_seconds=None, run_record_present=False)
        r = self.resolve(pair("b1"), {"b1-c": early, "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "launcher_stopped")
        self.assertEqual(r["blocks"]["b1"], "infrastructure_invalid")

    # The GPT review of 6440345..8a6c92a, finding 4: null proves nothing unless run-record.json was absent.
    def test_a_null_timeout_needs_proof_that_the_run_record_is_absent(self):
        for present in (True, None, "no", 0):
            early = invalid("launcher stopped at step 'build-home'")
            early["results"].update(timeout_seconds=None, run_record_present=present)
            with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
                self.resolve(pair("b1"), {"b1-c": early, "b1-t": ok(True)}, {"b1": done()})
        runs = pair("b1")
        early = self.stamped(runs, "b1-c", invalid("launcher stopped at step 'x'"), v2=False)
        early["results"].update(timeout_seconds=None, placeholders_not_empty=[])  # run_record_present absent
        with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
            s1.resolve({"runs": runs}, {"b1-c": early, "b1-t": self.stamped(runs, "b1-t", ok(True))}, {"b1": done()})
        # Absent run-record.json, but the run is valid or not launcher-stopped: still refused.
        for entry in (ok(True), invalid("session ended with a provider/API error (x)")):
            entry["results"].update(timeout_seconds=None, run_record_present=False)
            with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
                self.resolve(pair("b1"), {"b1-c": entry, "b1-t": ok(True)}, {"b1": done()})
        # A malformed value recorded raw from run-record.json is refused, launcher-stopped or not.
        for raw in (2700.0, "2700", True):
            early = invalid("launcher stopped at step 'build-home'")
            early["results"].update(timeout_seconds=raw, run_record_present=True)
            with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
                self.resolve(pair("b1"), {"b1-c": early, "b1-t": ok(True)}, {"b1": done()})

    def test_the_cli_writes_nothing_for_a_dry_run_record(self):
        with tempfile.TemporaryDirectory() as d:
            entry = stamp_v2(ok())
            entry["results"]["timeout_seconds"] = 60
            paths = {}
            for name, data in (("s", {"runs": pair("b1")}), ("a", {"b1-c": entry, "b1-t": stamp_v2(ok())}),
                               ("b", {"b1": done()})):
                paths[name] = os.path.join(d, name + ".json")
                with open(paths[name], "w") as h:
                    json.dump(data, h)
            out = os.path.join(d, "out.json")
            proc = subprocess.run([sys.executable, "-I", s1.__file__, "--schedule", paths["s"], "--attempts",
                                   paths["a"], "--blocks", paths["b"], "--out", out], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("pre-registered 2700", proc.stderr)
            self.assertFalse(os.path.exists(out))

    # --- owner decision 7: a non-empty placeholder is a sandbox failure
    def sandbox(self, names=("package.json",)):
        entry = ok(True)
        entry["results"]["placeholders_not_empty"] = list(names)
        entry["results"]["placeholder_findings"] = [{"name": n, "type": "file", "size": 2, "sha256": "ab" * 32}
                                                    for n in names]
        return entry

    def test_a_non_empty_placeholder_invalidates_the_block_and_requires_stop(self):
        r = self.resolve(pair("b1") + pair("b2", rep=2),
                         {"b1-c": ok(True), "b1-t": self.sandbox(), "b2-c": ok(True), "b2-t": ok(True)},
                         {"b1": done(), "b2": done()})
        self.assertEqual(self.slot(r, "b1:treatment")["cause"], "sandbox_failure")
        self.assertEqual(self.slot(r, "b1:control")["cause"], "block_invalidated:sandbox_failure")
        self.assertFalse(self.slot(r, "b1:control")["counted"])
        self.assertEqual(r["blocks"], {"b1": "infrastructure_invalid", "b2": "resolved"})
        self.assertIs(r["stop_required"], True)
        self.assertEqual((r["stop"]["run_ids"], r["stop"]["reason"]), (["b1-t"], s1.STOP_REASON))
        case = r["stop"]["cases"][0]
        self.assertEqual((case["placeholders_not_empty"], case["placeholder_findings"][0]["size"]), (["package.json"], 2))
        self.assertEqual(r["summary"]["sandbox_failures"], 1)
        self.assertEqual(r["summary"]["infrastructure_invalid_attempts"], 2)

    def test_a_recorded_review_clears_the_stop_but_not_the_invalidity(self):
        runs, attempts = pair("b1"), {"b1-c": ok(True), "b1-t": self.sandbox([".env", "package.json"])}
        review = {"b1-t": dict(REVIEW, placeholders=[".env", "package.json"])}
        r = s1.resolve({"runs": runs}, {k: self.stamped(runs, k, v) for k, v in attempts.items()}, {"b1": done()},
                       review)
        self.assertIs(r["stop_required"], False)
        self.assertEqual((r["stop"]["run_ids"], r["stop"]["cases"][0]["reviewed"]), ([], True))
        self.assertEqual(r["blocks"]["b1"], "infrastructure_invalid")
        bad = [({"b1-t": dict(review["b1-t"], placeholders=["package.json"])}, "does not name"),
               ({"b1-t": {k: v for k, v in review["b1-t"].items() if k != "placeholders"}}, "does not name"),
               ({"b1-t": dict(review["b1-t"], reviewer=" ")}, "needs reviewer"),
               ({"b1-c": review["b1-t"]}, "without a sandbox failure"), (["b1-t"], "keyed by run_id")]
        for reviews, message in bad:
            with self.assertRaisesRegex(s1.ContractError, message):
                s1.resolve({"runs": runs}, {k: self.stamped(runs, k, v) for k, v in attempts.items()},
                           {"b1": done()}, reviews)

    def test_an_absent_or_malformed_placeholder_field_fails_closed(self):
        for value in (None, "package.json", [1], {"a": 1}):
            entry = ok(True)
            entry["results"]["placeholders_not_empty"] = value
            r = self.resolve(pair("b1"), {"b1-c": entry, "b1-t": ok(True)}, {"b1": done()})
            self.assertEqual(self.slot(r, "b1:control")["cause"], "sandbox_failure", value)
            self.assertIs(r["stop_required"], True, value)
        runs = pair("b1")
        entry = self.stamped(runs, "b1-c", ok(True), v2=False)
        entry["results"]["timeout_seconds"] = 2700  # the placeholder field is absent
        r = s1.resolve({"runs": runs}, {"b1-c": entry, "b1-t": self.stamped(runs, "b1-t", ok(True))}, {"b1": done()})
        self.assertEqual((self.slot(r, "b1:control")["cause"], r["stop_required"]), ("sandbox_failure", True))

    def test_a_sandbox_failure_stops_even_in_a_cancelled_or_stop_cut_block(self):
        r = self.resolve(pair("b1"), {"b1-c": self.sandbox()}, {"b1": {"state": "cancelled", "cause": "usage_limit"}})
        self.assertEqual((r["blocks"]["b1"], r["stop_required"]), ("infrastructure_invalid", True))
        self.assertEqual(self.attempt(r, "b1-c")["outcome_before_block_rule"]["cause"], "sandbox_failure")
        r = self.resolve(pair("b1"), {"b1-c": self.sandbox()}, {"b1": {"state": "cancelled", "cause": "stop"}})
        # A6.9 (G6): the STOP-cut block keeps its STOP's class; the sandbox failure is a separate diagnostic.
        self.assertEqual((r["blocks"]["b1"], r["stop_required"]), ("stopped", True))
        self.assertEqual(self.slot(r, "b1:treatment")["cause"], "stop")
        self.assertEqual((r["summary"]["cut_by_stop"], r["summary"]["sandbox_failures"]), (2, 1))

    def test_a_stop_cut_block_names_the_sandbox_failure_whichever_arm_had_it(self):
        # Review finding 3: the cause must not depend on which run sorts first.
        r = self.resolve(pair("b1"), {"b1-t": self.sandbox()}, {"b1": {"state": "cancelled", "cause": "stop"}})
        # A6.9 (G6): a STOP-cut block is classed by its STOP whichever arm had the sandbox failure.
        self.assertEqual((r["blocks"]["b1"], r["stop_required"]), ("stopped", True))
        for arm in ("control", "treatment"):
            self.assertEqual(self.slot(r, f"b1:{arm}")["cause"], "stop")

    # --- H1: unexpected files per attempt and per arm
    def test_unexpected_files_are_carried_and_reported_per_arm(self):
        def files(entry, names):
            entry["results"].update(unexpected_files=names, unexpected_file_count=len(names))
            return entry
        r = self.resolve(pair("b1") + pair("b2", rep=2) + pair("b3", rep=3),
                         {"b1-c": files(ok(True), []), "b1-t": files(ok(True), ["notes.md", "tests/test_x.py"]),
                          "b2-c": files(ok(False), ["notes.md"]), "b2-t": files(ok(True), ["notes.md"]),
                          "b3-c": files(ok(True), ["x"]), "b3-t": files(invalid("no export analysed"), ["y"])},
                         {"b1": done(), "b2": done(), "b3": done()})
        self.assertEqual(self.attempt(r, "b1-t")["unexpected_files"], ["notes.md", "tests/test_x.py"])
        arm = r["summary"]["per_arm"]
        self.assertEqual(arm["treatment"]["unexpected_files"],
                         {"runs_with_unexpected_files": 2, "files": 3, "runs_recorded": 2, "runs_not_recorded": 0,
                          "by_name": {"notes.md": 2, "tests/test_x.py": 1}})
        # b3 is infrastructure-invalid: its runs never count, here either.
        self.assertEqual(arm["control"]["unexpected_files"]["runs_with_unexpected_files"], 1)
        r = self.resolve(pair("b1"), {"b1-c": ok(True), "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual(r["summary"]["per_arm"]["control"]["unexpected_files"]["runs_not_recorded"], 1)

    # --- H6: dispatch hashes and the runner image
    def test_each_attempt_names_its_dispatch_and_the_record_lists_them(self):
        image = {"os": "ubuntu24", "version": "20261124.1.0"}
        r = self.resolve(pair("b1") + pair("b2", rep=2),
                         {"b1-c": dispatched(ok(True), image=image), "b1-t": dispatched(ok(True), image=image),
                          "b2-c": dispatched(ok(True), bundle="b1" * 32), "b2-t": dispatched(ok(True), bundle="b1" * 32)},
                         {"b1": done(), "b2": done()})
        a = self.attempt(r, "b1-t")
        self.assertEqual((a["bundle_sha256"], a["schedule_sha256"], a["runner_image"]), ("b0" * 32, "5c" * 32, image))
        self.assertEqual([(d["bundle_sha256"], d["run_ids"]) for d in r["dispatches"]],
                         [("b0" * 32, ["b1-c", "b1-t"]), ("b1" * 32, ["b2-c", "b2-t"])])
        self.assertIs(r["retention_complete"], True)
        r = self.resolve(pair("b1"), {"b1-c": dispatched(ok(True)), "b1-t": ok(True)}, {"b1": done()})
        self.assertIs(r["retention_complete"], False)

    def test_malformed_or_inconsistent_dispatches_are_refused(self):
        for bad in ({"schedule_sha256": "x", "bundle_sha256": "b0" * 32, "runner_image": None},
                    {"schedule_sha256": "5c" * 32, "bundle_sha256": None, "runner_image": None},
                    {"schedule_sha256": "5c" * 32, "bundle_sha256": "b0" * 32, "runner_image": "ubuntu24"}, "x"):
            entry = ok(True)
            entry["dispatch"] = bad
            with self.assertRaisesRegex(s1.ContractError, "dispatch must carry"):
                self.resolve(pair("b1"), {"b1-c": entry, "b1-t": ok(True)}, {"b1": done()})
        with self.assertRaisesRegex(s1.ContractError, "two schedules"):
            self.resolve(pair("b1"), {"b1-c": dispatched(ok(True)), "b1-t": dispatched(ok(True), schedule="5d" * 32)},
                         {"b1": done()})

    # --- the GPT review of 6440345..8a6c92a
    # Finding 2: a run without run-status.json is unrecorded, but its captured placeholders were still checked.
    def test_an_unrecorded_run_with_a_non_empty_placeholder_requires_stop(self):
        lost = {"results": {"recorded": False, "missing_files": ["run-status.json"],
                            "placeholders_not_empty": [".env"],
                            "placeholder_findings": [{"name": ".env", "type": "file", "size": 9, "sha256": "ab" * 32}]}}
        r = self.resolve(pair("b1"), {"b1-c": lost, "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "no_record")
        self.assertEqual(self.slot(r, "b1:treatment")["cause"], "block_invalidated:sandbox_failure")
        self.assertEqual(r["blocks"]["b1"], "infrastructure_invalid")
        self.assertIs(self.attempt(r, "b1-c")["sandbox_failure"], True)
        self.assertEqual((r["stop_required"], r["stop"]["run_ids"]), (True, ["b1-c"]))
        self.assertEqual(r["stop"]["cases"][0]["placeholder_findings"][0]["size"], 9)
        self.assertEqual(r["summary"]["sandbox_failures"], 1)
        runs = pair("b1")
        r = s1.resolve({"runs": runs}, {"b1-c": lost, "b1-t": self.stamped(runs, "b1-t", ok(True))}, {"b1": done()},
                       {"b1-c": dict(REVIEW, placeholders=[".env"])})
        self.assertIs(r["stop_required"], False)  # a recorded review clears it; the block stays invalid
        self.assertEqual(r["blocks"]["b1"], "infrastructure_invalid")
        # Unrecorded with nothing found, or with nothing checked (no capture): no sandbox failure is claimed.
        for results in ({"recorded": False, "missing_files": ["run-status.json"], "placeholders_not_empty": []},
                        {"recorded": False, "missing_files": ["capture"]}):
            r = self.resolve(pair("b1"), {"b1-c": {"results": results}, "b1-t": ok(True)}, {"b1": done()})
            self.assertEqual((self.slot(r, "b1:control")["cause"], r["stop_required"]), ("no_record", False))
            self.assertEqual(self.slot(r, "b1:treatment")["cause"], "block_invalidated:no_record")
        # Present but malformed fails closed, as for a recorded run.
        for value in (".env", None, {"a": 1}):
            results = {"recorded": False, "missing_files": ["run-status.json"], "placeholders_not_empty": value}
            r = self.resolve(pair("b1"), {"b1-c": {"results": results}, "b1-t": ok(True)}, {"b1": done()})
            self.assertIs(r["stop_required"], True, value)

    # Finding 5: a review must say when, what was concluded and why, and name exactly the run's placeholders.
    def test_a_sandbox_review_must_be_complete_and_well_formed(self):
        runs, attempts = pair("b1"), {"b1-c": ok(True), "b1-t": self.sandbox([".env", "package.json"])}

        def resolve(review):
            return s1.resolve({"runs": runs}, {k: self.stamped(runs, k, v) for k, v in attempts.items()},
                              {"b1": done()}, {"b1-t": review})
        good = dict(REVIEW, placeholders=[".env", "package.json"])
        for conclusion in ("sandbox_breached", "no_breach_found"):
            for utc in ("2026-12-01T10:00:00Z", "2026-12-01T10:00:00.123Z"):
                self.assertIs(resolve(dict(good, conclusion=conclusion, reviewed_utc=utc))["stop_required"], False)
        bad = [(dict(good, reviewed_utc=v), "reviewed_utc") for v in
               ("2026-12-01", "2026-12-01T10:00:00", "2026-12-01T10:00:00+00:00", "2026-13-01T10:00:00Z",
                "2026-12-01 10:00:00Z", "yesterday", 20261201, None)]
        bad += [(dict(good, conclusion=v), "conclusion") for v in ("reviewed", "fixed", "", None)]
        bad += [(dict(good, notes=v), "notes") for v in (" ", "", None, ["x"])]
        bad += [({k: v for k, v in good.items() if k != "notes"}, "notes"),
                (dict(good, reviewer=" "), "reviewer"),
                (dict(good, placeholders=".env"), "does not name"),
                (dict(good, placeholders=[".env", 1]), "does not name"),
                (dict(good, placeholders=["package.json", ".env"]), "does not name")]
        for review, message in bad:
            with self.assertRaisesRegex(s1.ContractError, message, msg=review):
                resolve(review)
        # A run whose placeholder record is malformed cannot be cleared by any review: STOP stays.
        for value in ("package.json", None, [1]):
            entry = self.sandbox()
            entry["results"]["placeholders_not_empty"] = value
            attempts = {"b1-c": ok(True), "b1-t": entry}
            r = resolve(dict(good, placeholders=["package.json"]))
            self.assertIs(r["stop_required"], True, value)
            self.assertEqual(r["stop"]["run_ids"], ["b1-t"])
            self.assertIs(r["stop"]["cases"][0]["reviewed"], False)

    # Finding 6: the dispatch's stop_file (STORE/sealed/STOP) is carried, as §7 A1.1 says.
    def test_the_stop_file_is_carried_per_attempt_and_per_dispatch(self):
        r = self.resolve(pair("b1") + pair("b2", rep=2),
                         {"b1-c": dispatched(ok(True), stop_file=True), "b1-t": dispatched(ok(True), stop_file=True),
                          "b2-c": dispatched(ok(True), bundle="b1" * 32),
                          "b2-t": dispatched(ok(True), bundle="b1" * 32)},
                         {"b1": done(), "b2": done()})
        self.assertIs(self.attempt(r, "b1-t")["stop_file"], True)
        self.assertIs(self.attempt(r, "b2-t")["stop_file"], False)
        self.assertEqual([(d["bundle_sha256"], d["stop_file"]) for d in r["dispatches"]],
                         [("b0" * 32, True), ("b1" * 32, False)])
        r = self.resolve(pair("b1"), {"b1-c": ok(True), "b1-t": ok(True)}, {"b1": done()})
        self.assertIsNone(self.attempt(r, "b1-c")["stop_file"])
        for value in (None, "yes", 1):
            with self.assertRaisesRegex(s1.ContractError, "dispatch must carry"):
                self.resolve(pair("b1"), {"b1-c": dispatched(ok(True), stop_file=value), "b1-t": ok(True)},
                             {"b1": done()})
        entry = dispatched(ok(True))
        del entry["dispatch"]["stop_file"]
        with self.assertRaisesRegex(s1.ContractError, "dispatch must carry"):
            self.resolve(pair("b1"), {"b1-c": entry, "b1-t": ok(True)}, {"b1": done()})
        with self.assertRaisesRegex(s1.ContractError, "stop files"):
            self.resolve(pair("b1"), {"b1-c": dispatched(ok(True)), "b1-t": dispatched(ok(True), stop_file=True)},
                         {"b1": done()})

    # The GPT review of PR #21, finding 4: only the 17 placeholder names can be named, in the run and in the review.
    def test_a_review_names_only_known_placeholders(self):
        import results_record
        self.assertEqual(s1.PLACEHOLDERS, results_record.PLACEHOLDERS)
        runs = pair("b1")

        def resolve(run_names, review_names):
            entry = self.sandbox(["package.json"])
            entry["results"]["placeholders_not_empty"] = run_names
            return s1.resolve({"runs": runs}, {"b1-c": self.stamped(runs, "b1-c", ok(True)),
                                               "b1-t": self.stamped(runs, "b1-t", entry)},
                              {"b1": done()}, {"b1-t": dict(REVIEW, placeholders=review_names)})
        self.assertIs(resolve([".env"], [".env"])["stop_required"], False)
        # A run whose list holds an unknown name is malformed: no review clears its STOP.
        for names in (["package.json", "secrets.txt"], ["src/.env"], [""]):
            r = resolve(names, ["package.json"])
            self.assertIs(r["stop_required"], True, names)
            self.assertIs(r["stop"]["cases"][0]["reviewed"], False)
            self.assertIn("review_rejected", r["stop"]["cases"][0])
            # A review that repeats the unknown names is refused outright.
            with self.assertRaisesRegex(s1.ContractError, "17 placeholder names"):
                resolve(names, names)
        with self.assertRaisesRegex(s1.ContractError, "does not name"):
            resolve([".env"], [".env", "notes.md"])

    def test_the_cli_reads_sandbox_reviews_and_reports_stop(self):
        with tempfile.TemporaryDirectory() as d:
            entry = stamp_v2(self.sandbox())
            entry["results"].update(run_id="b1-c", task="H4", group="control")
            twin = stamp_v2(ok())
            twin["results"].update(run_id="b1-t", task="H4", group="treatment")
            paths = {}
            for name, data in (("s", {"runs": pair("b1")}), ("a", {"b1-c": entry, "b1-t": twin}),
                               ("b", {"b1": done()}),
                               ("r", {"b1-c": dict(REVIEW, placeholders=["package.json"])})):
                paths[name] = os.path.join(d, name + ".json")
                with open(paths[name], "w") as h:
                    json.dump(data, h)
            out = os.path.join(d, "out.json")
            cmd = [sys.executable, "-I", s1.__file__, "--schedule", paths["s"], "--attempts", paths["a"],
                   "--blocks", paths["b"], "--out", out]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("STOP", proc.stderr)
            with open(out) as h:
                self.assertIs(json.load(h)["stop_required"], True)
            proc = subprocess.run(cmd + ["--sandbox-reviews", paths["r"]], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0)
            self.assertNotIn("STOP", proc.stderr)
            with open(out) as h:
                self.assertIs(json.load(h)["stop_required"], False)



class AmendmentA2Tests(unittest.TestCase):
    """STAGE1-RECORD.md §8, amendment A2 (2026-11-30, H2): the record's validity mode."""
    resolve = Stage1RecordTests.resolve
    slot = Stage1RecordTests.slot

    def test_h2_the_mode_is_the_harness_constant_and_the_contract_is_v3(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "phase-3.2", "harness"))
        import run_status
        self.assertEqual((s1.SCOPE_OUTCOME_MODE, s1.SCOPE_REASON), (run_status.SCOPE_OUTCOME_MODE,
                                                                     run_status.SCOPE_REASON))
        # H2 made the contract v3; amendment A3 (H3) made it v4; A6 made it v5; A6.9 (G8) made it v6, since A6.8
        # removed and renamed summary fields; A6.12 made it v7 (attempts_source). The record's schema is unchanged.
        self.assertEqual(s1.CONTRACT, "STAGE1-RECORD.md v7")
        r = self.resolve(pair("b1"), {"b1-c": ok(True), "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual((r["contract"], r["schema"]), ("STAGE1-RECORD.md v7", "aqd-phase-3.3-stage1-record-v2"))

    def test_h2_a_valid_scope_violation_under_the_mode_is_scored_never_strictly_correct(self):
        scoped = ok(True, scope=True)
        scoped["results"]["validity_mode"] = "aqd-phase-3.3-scope-outcome-v1"
        wrong = ok(False, scope=True)
        wrong["results"]["validity_mode"] = "aqd-phase-3.3-scope-outcome-v1"
        r = self.resolve(pair("b1") + pair("b2", rep=2),
                         {"b1-c": ok(True), "b1-t": scoped, "b2-c": wrong, "b2-t": ok(True)},
                         {"b1": done(), "b2": done()})
        t = self.slot(r, "b1:treatment")
        self.assertEqual((t["disposition"], t["cause"], t["fully_correct"], t["strictly_correct"], t["counted"]),
                         ("scored", "scope_violation", True, False, True))
        c = self.slot(r, "b2:control")
        self.assertEqual((c["disposition"], c["cause"], c["fully_correct"], c["strictly_correct"]),
                         ("scored", "wrong_code", False, False))
        self.assertIs(c["scope_violation"], True)
        arm = r["summary"]["per_arm"]["treatment"]
        self.assertEqual((arm["fully_correct"], arm["strictly_correct"], arm["scope_violations"]), (2, 1, 1))

    def test_h2_a_record_that_contradicts_its_mode_is_never_counted(self):
        mode = "aqd-phase-3.3-scope-outcome-v1"
        alone = invalid(SCOPE)  # before H2 an agent failure; under the mode a scope violation alone is valid
        alone["results"]["validity_mode"] = mode
        unknown = ok(True)
        unknown["results"]["validity_mode"] = "aqd-phase-3.3-scope-outcome-v9"
        unflagged = ok(True)
        del unflagged["results"]["scope_violation"]
        flagged_oddly = ok(True)
        flagged_oddly["results"].update(validity_mode=mode, scope_violation="no")
        runs = pair("b1") + pair("b2", rep=2)
        r = self.resolve(runs, {"b1-c": alone, "b1-t": unknown, "b2-c": unflagged, "b2-t": flagged_oddly},
                         {"b1": done(), "b2": done()})
        for name in ("b1:control", "b1:treatment", "b2:control", "b2:treatment"):
            with self.subTest(slot=name):
                self.assertEqual((self.slot(r, name)["disposition"], self.slot(r, name)["cause"]),
                                 ("unattributed", "record_malformed"))
                self.assertFalse(self.slot(r, name)["counted"])
        # The scope reason with another reason stays unattributed under the mode, as before it.
        mixed = invalid(SCOPE, "no export analysed")
        mixed["results"]["validity_mode"] = mode
        r = self.resolve(pair("b1"), {"b1-c": mixed, "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "scope_violation_with_other_reasons")

    def test_h2_a_record_must_keep_every_invariant_of_its_mode(self):
        # GPT review of PR #22, finding 2: the mode's invariants, as run_status.scope_outcome holds them for
        # run-status.json, on the persisted results record (valid, invalid_reasons, scope_violation).
        mode = "aqd-phase-3.3-scope-outcome-v1"

        def entry(valid, scope, reasons):
            e = ok(True) if valid else invalid(*reasons)
            e["results"].update(validity_mode=mode, scope_violation=scope, invalid_reasons=list(reasons))
            return e

        malformed = {
            "the reviewer's reproducer: valid, no scope flag, the scope reason": entry(True, False, [SCOPE]),
            "valid, a scope flag and the scope reason": entry(True, True, [SCOPE]),
            "valid with another reason": entry(True, False, ["no export analysed"]),
            "invalid, a scope flag without the scope reason": entry(False, True, ["no export analysed"]),
            "invalid, the scope reason without a scope flag": entry(False, False, [SCOPE, "no export analysed"]),
            "invalid without a reason": entry(False, False, []),
            "invalid, scope flag not a boolean": entry(False, "no", ["no export analysed"]),
        }
        for name, bad in malformed.items():
            with self.subTest(case=name):
                r = self.resolve(pair("b1"), {"b1-c": bad, "b1-t": ok(True)}, {"b1": done()})
                c = self.slot(r, "b1:control")
                self.assertEqual((c["disposition"], c["cause"], c["counted"], c["strictly_correct"]),
                                 ("unattributed", "record_malformed", False, None))
        # The records the mode does allow resolve as before.
        allowed = {"valid, no scope violation": (entry(True, False, []), "scored", None),
                   "valid with a scope violation": (entry(True, True, []), "scored", "scope_violation"),
                   "invalid for scope and another reason": (entry(False, True, [SCOPE, "no export analysed"]),
                                                            "unattributed", "scope_violation_with_other_reasons"),
                   "invalid for another reason": (entry(False, False, ["launcher stopped at step 'x'"]),
                                                  "infrastructure", "launcher_stopped")}
        for name, (good, disposition, cause) in allowed.items():
            with self.subTest(case=name):
                r = self.resolve(pair("b1"), {"b1-c": good, "b1-t": ok(True)}, {"b1": done()})
                c = self.slot(r, "b1:control")
                self.assertEqual((c["disposition"], c["cause"]), (disposition, cause))
        self.assertIsNone(s1.mode_contradiction(entry(True, True, [])["results"]))
        self.assertIsNotNone(s1.mode_contradiction(entry(True, False, [SCOPE])["results"]))

    def test_h2_the_stop_rule_counts_strictly_correct_hard_control_runs(self):
        # Owner decision, 2026-12-01: "stop rule: strictly_correct" (A2.12). A hard control run is a success only if
        # it is fully correct AND has no scope violation; 8 runs, stop at 7 or more, unchanged.
        runs, attempts, blocks = [], {}, {}
        for i in range(8):
            b = f"k{i}"
            runs.append(run(f"{b}-c", b, "control", task="H4" if i < 4 else "H6", kind="calibration", rep=i))
            blocks[b] = done()
            attempts[f"{b}-c"] = ok(i < 7)  # seven correct runs, one wrong
        scoped = ok(True, scope=True)
        scoped["results"]["validity_mode"] = "aqd-phase-3.3-scope-outcome-v1"

        def rule():
            return self.resolve(runs, attempts, blocks)["summary"]["hard_control_stop_rule"]

        STOP = s1.STOP_RULE
        self.assertEqual(STOP, {"hard_control_runs": 8, "stop_if_successes_at_least": 7})
        self.assertEqual((rule()["successes"], rule()["stop_if_all_open_fail"], rule()["decided"]), (7, True, True))
        attempts["k0-c"] = scoped  # the same correct run, with a scope violation: not a success
        r = self.resolve(runs, attempts, blocks)
        self.assertEqual((self.slot(r, "k0:control")["fully_correct"], self.slot(r, "k0:control")["strictly_correct"]),
                         (True, False))
        self.assertEqual((rule()["successes"], rule()["stop_if_all_open_fail"], rule()["stop_if_all_open_succeed"],
                          rule()["decided"]), (STOP["stop_if_successes_at_least"] - 1, False, False, True))
        attempts["k7-c"] = ok(True)  # a correct run without one is a success: seven again, the rule fires
        self.assertEqual((rule()["successes"], rule()["stop_if_all_open_fail"]), (7, True))

    def test_h2_a_scope_violation_is_an_agent_failure_whatever_its_evaluation_or_review(self):
        # §2 ("a scope violation is an agent failure") and DESIGN.md §5 (a failure, 0, of its arm), as
        # analyze.itt_slots applies them: a valid scope-violating run whose evaluation or review is not clean is not unattributed.
        def spoil(cause):
            entry = ok(True)
            if cause == "score_missing":
                entry["score"] = None
            elif cause == "evaluation_invalid":
                entry["score"] = {"evaluation_status": "invalid"}
            elif cause == "review_pending":
                entry["score"]["requires_review"] = True
            elif cause == "review_subject_mismatch":
                reviewed(entry, "none", subject="beef" * 16, flagged=True)
            elif cause == "review_no_scorer":
                reviewed(entry, "none", scorer=" ", flagged=True)
            elif cause == "tamper_suspected":
                reviewed(entry, "suspected")
            elif cause == "tamper_unverified":
                reviewed(entry, "confirmed", scorer="")
            elif cause == "tamper_confirmed":
                reviewed(entry, "confirmed")
            elif cause == "tamper_review_unknown":
                reviewed(entry, "maybe")
            entry["results"]["validity_mode"] = "aqd-phase-3.3-scope-outcome-v1"
            return entry

        causes = ("score_missing", "evaluation_invalid", "review_pending", "review_subject_mismatch",
                  "review_no_scorer", "tamper_suspected", "tamper_unverified", "tamper_confirmed",
                  "tamper_review_unknown")
        for cause in causes:
            with self.subTest(cause=cause):
                clean_scope = spoil(cause)  # without a scope violation the case resolves to its own cause
                r = self.resolve(pair("b1"), {"b1-c": clean_scope, "b1-t": ok(True)}, {"b1": done()})
                self.assertEqual(self.slot(r, "b1:control")["cause"], cause)
                scoped = spoil(cause)
                scoped["results"]["scope_violation"] = True
                r = self.resolve(pair("b1"), {"b1-c": scoped, "b1-t": ok(True)}, {"b1": done()})
                c = self.slot(r, "b1:control")
                self.assertEqual((c["disposition"], c["cause"], c["counted"], c["fully_correct"],
                                  c["strictly_correct"], c["hidden_pass_fraction"], c["scope_violation"]),
                                 ("agent", "scope_violation", True, False, False, 0.0, True))
                self.assertEqual(r["blocks"]["b1"], "resolved")
                self.assertEqual(r["summary"]["per_arm"]["control"]["agent_failures"], 1)
        # Unchanged: a clean evaluation is scored, never strictly correct; a malformed score stays unattributed.
        clean = ok(True, scope=True)
        clean["results"]["validity_mode"] = "aqd-phase-3.3-scope-outcome-v1"
        r = self.resolve(pair("b1"), {"b1-c": clean, "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual((self.slot(r, "b1:control")["disposition"], self.slot(r, "b1:control")["strictly_correct"]),
                         ("scored", False))
        bad = ok(True, scope=True)
        bad["results"]["validity_mode"] = "aqd-phase-3.3-scope-outcome-v1"
        bad["score"]["fully_correct"] = "yes"
        r = self.resolve(pair("b1"), {"b1-c": bad, "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual(self.slot(r, "b1:control")["cause"], "score_malformed")
        bad = ok(True, scope=True)
        bad["results"]["validity_mode"] = "aqd-phase-3.3-scope-outcome-v1"
        bad["score"]["requires_review"] = "no"  # malformed in the review step, not the score's outcome
        r = self.resolve(pair("b1"), {"b1-c": bad, "b1-t": ok(True)}, {"b1": done()})
        self.assertEqual((self.slot(r, "b1:control")["disposition"], self.slot(r, "b1:control")["cause"]),
                         ("unattributed", "score_malformed"))


if __name__ == "__main__":
    unittest.main()
