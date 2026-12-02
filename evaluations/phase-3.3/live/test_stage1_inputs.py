"""Tests for stage1_inputs.py: real per-run artifacts -> the Stage 1 resolver's attempts (STAGE1-RECORD.md §1, §7).

Synthetic stores only, laid out as the harness writes them: no model, no network, no credential, no private task
material. The end-to-end cases go store -> results_record.build -> stage1_inputs.build -> stage1_record.resolve."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

LIVE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.join(LIVE, "..", "..", "phase-3.2", "harness")
sys.path.insert(0, LIVE)
sys.path.insert(0, HARNESS)
import aqd_common  # noqa: E402
import pack_evidence  # noqa: E402
import results_record as rr  # noqa: E402
import schedule  # noqa: E402
import score_run  # noqa: E402
import stage1_inputs as si  # noqa: E402
import stage1_record as s1  # noqa: E402

MODEL = "anthropic/test-model#medium"  # a placeholder reference; parse_model checks the shape only
IMAGE = {"ImageOS": "ubuntu24", "ImageVersion": "20261124.1.0"}
SUBJECT = "c0de" * 16
SKILL_TEXT = "\n".join(aqd_common.SKILL_SENTINELS)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as h:
        h.write(data if isinstance(data, str) else json.dumps(data))


def hidden_score(task, fraction=1.0, flags=None, evaluation="valid"):
    """A hidden-score.json as score_run.py writes it (4 hidden checks, 2 baseline); the outcome is under primary."""
    report = {"schema_version": score_run.SCORE_SCHEMA_VERSION, "kind": score_run.SCORE_KIND, "task": task,
              "evaluation_status": evaluation, "invalid_reasons": [], "primary": None}
    if evaluation != "valid":
        report["invalid_reasons"] = ["evaluator error: x"]
        return report
    passed = int(round(fraction * 4))
    report.update({"inventory_sha256": "cd" * 32, "review_subject_sha256": SUBJECT, "review_flags": flags or {},
                   "requires_review": bool(flags), "hidden_checks": {f"H{i:02d}": "pass" if i <= passed else "fail"
                                                                     for i in range(1, 5)},
                   "hidden_passed": passed, "hidden_total": 4, "baseline_outcomes": {"b1": "pass", "b2": "pass"},
                   "baseline_passed": 2, "baseline_total": 2, "baseline_all_pass": True,
                   "primary": {"hidden_pass_fraction": round(passed / 4, 6), "fully_correct": passed == 4}})
    return report


def transcript(group):
    events = [{"type": "system", "subtype": "init"}]
    if group == "treatment":
        events += [{"type": "assistant", "message": {"content": [
                       {"type": "tool_use", "id": "s", "name": "Skill", "input": {"skill": "aqd:code-discipline"}}]}},
                   {"type": "user", "message": {"content": [
                       {"type": "tool_result", "tool_use_id": "s", "content": SKILL_TEXT}]}}]
    events.append({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "e", "name": "Edit", "input": {"file_path": "a.py"}}]}})
    return "".join(json.dumps(e) + "\n" for e in events)


class Store:
    """One dispatch: a sealed schedule, the captures the launcher and scorer write, and its encrypted bundle."""

    def __init__(self, root, name, tasks, seed, scores):
        self.root, self.scores = os.path.join(root, name), scores
        self.schedule = schedule.make_schedule(seed, [MODEL], tasks, 2, counterbalance=True)
        self.schedule_path = os.path.join(self.root, "sealed", "schedule.json")
        write(self.schedule_path, json.dumps(self.schedule, indent=2))
        self.bundle = os.path.join(root, f"aqd-{name}.tar.gz.gpg")
        with open(self.bundle, "wb") as h:
            # A complete OpenPGP message shaped as gpg --symmetric --cipher-algo AES256 writes it: a Symmetric-Key
            # Encrypted Session Key packet (old format, tag 3, 13 octets: v4, AES256, iterated-salted S2K, SHA-512,
            # salt, count), then one Symmetrically Encrypted Integrity Protected Data packet (new format, tag 18,
            # version 1, 65 octets: at least the 41 a v1 packet needs) whose bytes make each store's bundle hash
            # distinct.
            data = b"\x01" + hashlib.sha256(name.encode()).digest() * 2
            h.write(b"\x8c\x0d\x04\x09\x03\x0a" + hashlib.sha256(name.encode()).digest()[:8] + b"\xff"
                    + b"\xd2" + bytes([len(data)]) + data)
        for run in self.schedule["runs"]:
            self.make(run)

    def run(self, task, rep, group):
        return next(r for r in self.schedule["runs"]
                    if (r["task"], r["repetition"], r["group"]) == (task, rep, group))

    def cap(self, run):
        return os.path.join(self.root, "captures", run["run_id"])

    def make(self, run, fraction=1.0, extra=(), flags=None, verdict="not required", hidden=True, **over):
        cap, group = self.cap(run), run["group"]
        status = {"valid": True, "model_ok": True, "invalid_reasons": [], "timed_out": False, "duration_seconds": 600,
                  "activation": "AVAILABLE" if group == "treatment" else "NOT_APPLICABLE",
                  "tokens": {"input": 10, "output": 500, "cache_read": 0, "cache_write": 0},
                  "workspace_findings": {"unexpected": sorted(rr.PLACEHOLDERS) + list(extra)},
                  # Amendment A2 (H2): the native launcher records every Stage 1 run under the scope-outcome mode.
                  "validity_mode": "aqd-phase-3.3-scope-outcome-v1", "scope_violation": False, "outcome_reasons": []}
        status.update(over.pop("status", {}))
        write(os.path.join(cap, "run-status.json"), status)
        write(os.path.join(cap, "export-checks.json"),
              {"group": group, "invoked": group == "treatment", "skill_text_loaded": group == "treatment",
               "tool_counts": {"Edit": 2}})
        # The launcher's run record names its run, task, group and model (A6.11, F7: checked as analyze.py does).
        write(os.path.join(cap, "run-record.json"), {"run_id": run["run_id"], "task": run.get("task"),
                                                     "group": run.get("group"), "model": run.get("model"),
                                                     "timeout_seconds": 2700, **over.pop("record", {})})
        for name in rr.PLACEHOLDERS:
            write(os.path.join(cap, "project-final", name), "")
        write(os.path.join(cap, "driver", "transcript.ndjson"), transcript(group))
        path = os.path.join(cap, "hidden-score.json")
        if hidden:
            write(path, hidden_score(run["task"], fraction, flags))
        elif os.path.exists(path):
            os.remove(path)
        write(os.path.join(self.scores, run["blind_id"], "score.json"),
              {"blind_id": run["blind_id"], "task": run["task"], "tamper_review": verdict,
               "tamper_review_subject": SUBJECT, "scorer_id": "scorer-1" if verdict == "none" else ""})

    def results(self, bundle=True, environ=None):
        """results_record.py on this store; returns the path of the written record."""
        data = rr.build(self.root, self.schedule_path, self.bundle if bundle else None,
                        environ=IMAGE if environ is None else environ)
        path = self.root + "-results.json"
        write(path, data)
        return path

    def stage1_runs(self):
        return [{"run_id": r["run_id"], "block": f"{os.path.basename(self.root)}-{r['block']}", "task": r["task"],
                 "tier": "hard", "group": r["group"], "kind": "paired", "repetition": r["repetition"]}
                for r in self.schedule["runs"]]


class Stage1InputsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.scores = os.path.join(self.tmp, "scores")
        os.makedirs(self.scores)
        self.a = Store(self.tmp, "store-a", ["H1"], "a1" * 16, self.scores)
        self.b = Store(self.tmp, "store-b", ["H6"], "b2" * 16, self.scores)

    def inputs(self):
        return si.build([(self.a.results(), self.a.root), (self.b.results(), self.b.root)], self.scores)

    def resolve(self, attempts, reviews=None):
        runs = self.a.stage1_runs() + self.b.stage1_runs()
        return s1.resolve({"runs": runs}, attempts, {r["block"]: {"state": "completed"} for r in runs}, reviews)

    def slot(self, record, store, task, rep, group):
        run_id = store.run(task, rep, group)["run_id"]
        return next(x for x in record["slots"] if x["resolving_attempt"] == run_id)

    def attempt(self, record, store, task, rep, group):
        run_id = store.run(task, rep, group)["run_id"]
        return next(x for x in record["attempts"] if x["run_id"] == run_id)

    # ------------------------------------------------------------------ end to end
    def test_end_to_end_dispositions(self):
        a, b = self.a, self.b
        a.make(a.run("H1", 1, "control"), fraction=0.5)  # wrong code; its score.json still holds the template
        a.make(a.run("H1", 1, "treatment"), flags={"x.py": ["sys.modules"]}, verdict="none")  # reviewed, counts
        a.make(a.run("H1", 2, "treatment"), extra=["notes.md"])  # H1: an unexpected file, a secondary outcome
        b.make(b.run("H6", 1, "control"))
        write(os.path.join(b.cap(b.run("H6", 1, "control")), "project-final", "package.json"), "{}")  # decision 7
        b.make(b.run("H6", 2, "control"), flags={"x.py": ["conftest"]}, verdict="REQUIRED: none|suspected|confirmed")
        b.make(b.run("H6", 2, "treatment"), hidden=False)  # valid run, never scored
        record = self.resolve(self.inputs())

        c = self.slot(record, a, "H1", 1, "control")
        self.assertEqual((c["disposition"], c["cause"], c["fully_correct"], c["hidden_pass_fraction"]),
                         ("scored", "wrong_code", False, 0.5))
        t = self.slot(record, a, "H1", 1, "treatment")
        self.assertEqual((t["disposition"], t["fully_correct"], t["strictly_correct"], t["hidden_pass_fraction"]),
                         ("scored", True, True, 1.0))  # lifted from score_run.py's `primary`
        self.assertEqual(self.slot(record, a, "H1", 2, "treatment")["disposition"], "scored")
        self.assertEqual(self.attempt(record, a, "H1", 2, "treatment")["unexpected_files"], ["notes.md"])

        self.assertEqual(self.slot(record, b, "H6", 1, "control")["cause"], "sandbox_failure")
        self.assertEqual(self.slot(record, b, "H6", 1, "treatment")["cause"], "block_invalidated:sandbox_failure")
        self.assertEqual(record["blocks"]["store-b-" + str(b.run("H6", 1, "control")["block"])],
                         "infrastructure_invalid")
        self.assertIs(record["stop_required"], True)
        self.assertEqual(record["stop"]["run_ids"], [b.run("H6", 1, "control")["run_id"]])
        finding = record["stop"]["cases"][0]["placeholder_findings"][0]
        self.assertEqual((finding["name"], finding["size"], finding["sha256"]),
                         ("package.json", 2, hashlib.sha256(b"{}").hexdigest()))

        self.assertEqual(self.slot(record, b, "H6", 2, "control")["cause"], "review_pending")
        self.assertEqual(self.slot(record, b, "H6", 2, "treatment")["cause"], "score_missing")

        arm = record["summary"]["per_arm"]
        self.assertEqual((arm["treatment"]["counted"], arm["treatment"]["fully_correct"]), (2, 2))
        self.assertEqual(arm["treatment"]["unexpected_files"]["by_name"], {"notes.md": 1})
        self.assertEqual((arm["treatment"]["loaded"], arm["treatment"]["loaded_before_first_edit"]), (2, 2))
        self.assertEqual((arm["control"]["counted"], arm["control"]["fully_correct"]), (2, 1))

        # H6: both dispatches, their encrypted-bundle hashes and the runner image.
        self.assertEqual([d["bundle_sha256"] for d in record["dispatches"]],
                         [rr._sha256_file(s.bundle) for s in (a, b)])
        self.assertEqual(record["dispatches"][0]["runner_image"], {"os": "ubuntu24", "version": "20261124.1.0"})
        self.assertEqual(sorted(record["dispatches"][0]["run_ids"]), sorted(r["run_id"] for r in a.schedule["runs"]))
        with open(a.schedule_path, "rb") as h:
            self.assertEqual(record["dispatches"][0]["schedule_sha256"], hashlib.sha256(h.read()).hexdigest())
        self.assertIs(record["retention_complete"], True)

        # A recorded review clears the STOP; the block stays infrastructure-invalid.
        failed = b.run("H6", 1, "control")["run_id"]
        record = self.resolve(self.inputs(), {failed: {"placeholders": ["package.json"], "reviewer": "owner",
                                                       "reviewed_utc": "2026-12-01T10:00:00Z",
                                                       "conclusion": "no_breach_found",
                                                       "notes": "fixture write; sandbox mount intact"}})
        self.assertIs(record["stop_required"], False)
        self.assertEqual(self.slot(record, b, "H6", 1, "control")["cause"], "sandbox_failure")

    def test_missing_artifacts_fail_closed(self):
        a = self.a
        shutil.rmtree(a.cap(a.run("H1", 1, "control")))  # no capture at all
        a.make(a.run("H1", 2, "control"))
        write(os.path.join(a.cap(a.run("H1", 2, "control")), "hidden-score.json"),
              hidden_score("H1", evaluation="invalid"))
        os.remove(os.path.join(a.cap(a.run("H1", 2, "treatment")), "driver", "transcript.ndjson"))
        shutil.rmtree(os.path.join(self.scores, a.run("H1", 2, "treatment")["blind_id"]))  # no score.json: unflagged
        attempts = self.inputs()
        self.assertEqual(attempts[a.run("H1", 2, "treatment")["run_id"]]["invocation"], {"missing": True})
        record = self.resolve(attempts)
        self.assertEqual(self.slot(record, a, "H1", 1, "control")["cause"], "no_record")
        self.assertEqual(self.slot(record, a, "H1", 2, "control")["cause"], "evaluation_invalid")
        t = self.slot(record, a, "H1", 2, "treatment")
        self.assertEqual((t["disposition"], t["fully_correct"]), ("scored", True))
        self.assertIsNone(self.attempt(record, a, "H1", 2, "treatment")["before_first_edit"])

    def test_a_dry_run_or_unrecorded_timeout_is_refused_and_an_early_stop_is_not(self):
        a = self.a
        a.make(a.run("H1", 1, "control"), record={"timeout_seconds": 60})
        with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
            self.inputs()
        a.make(a.run("H1", 1, "control"))
        os.remove(os.path.join(a.cap(a.run("H1", 1, "control")), "run-record.json"))
        with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
            self.inputs()  # a valid run without run-record.json
        a.make(a.run("H1", 1, "control"), status={"valid": False,
                                                  "invalid_reasons": ["launcher stopped at step 'build-home'"]})
        os.remove(os.path.join(a.cap(a.run("H1", 1, "control")), "run-record.json"))
        record = self.resolve(self.inputs())
        self.assertEqual(self.slot(record, a, "H1", 1, "control")["cause"], "launcher_stopped")

    # ------------------------------------------------------------------ the GPT review of 6440345..8a6c92a
    def test_an_unrecorded_run_with_a_written_placeholder_stops_end_to_end(self):
        # Finding 2: no run-status.json, so the run is unrecorded; its captured placeholders are still checked, the
        # adapter passes the entry through, and decision 7's STOP fires.
        b = self.b
        lost = b.run("H6", 1, "treatment")
        cap = b.cap(lost)
        os.remove(os.path.join(cap, "run-status.json"))
        write(os.path.join(cap, "project-final", ".npmrc"), "//registry/:_authToken=x\n")
        attempts = self.inputs()
        res = attempts[lost["run_id"]]["results"]
        self.assertEqual((res["recorded"], res["placeholders_not_empty"]), (False, [".npmrc"]))
        record = self.resolve(attempts)
        self.assertEqual(self.slot(record, b, "H6", 1, "treatment")["cause"], "no_record")
        self.assertEqual(self.slot(record, b, "H6", 1, "control")["cause"], "block_invalidated:sandbox_failure")
        self.assertEqual((record["stop_required"], record["stop"]["run_ids"]), (True, [lost["run_id"]]))
        self.assertEqual(record["stop"]["cases"][0]["placeholder_findings"][0]["size"], 25)
        record = self.resolve(attempts, {lost["run_id"]: {
            "placeholders": [".npmrc"], "reviewer": "owner", "reviewed_utc": "2026-12-01T10:00:00Z",
            "conclusion": "sandbox_breached", "notes": "the placeholder bind mount was missing"}})
        self.assertIs(record["stop_required"], False)

    def test_a_symlinked_placeholder_lost_in_packaging_stops_end_to_end(self):
        # Finding 1, the realistic path: manifest.verify filed .env under "symlink", and pack_evidence.py did not
        # archive it, so it is absent from the decrypted capture.
        a = self.a
        run = a.run("H1", 2, "control")
        a.make(run, status={"workspace_findings": {"unexpected": sorted(rr.PLACEHOLDERS - {".env"}),
                                                   "symlink": [".env"]}})
        os.remove(os.path.join(a.cap(run), "project-final", ".env"))
        record = self.resolve(self.inputs())
        self.assertEqual(self.slot(record, a, "H1", 2, "control")["cause"], "sandbox_failure")
        self.assertEqual(record["stop"]["cases"][0]["placeholder_findings"],
                         [{"name": ".env", "type": "symlink", "size": None, "sha256": None}])
        self.assertIs(record["stop_required"], True)

    def test_a_malformed_launcher_timeout_is_refused_not_nulled(self):
        # Finding 4: "2700" or 2700.0 in run-record.json used to become null and pass as "stopped early".
        a = self.a
        early = {"valid": False, "invalid_reasons": ["launcher stopped at step 'build-home'"]}
        for value in ("2700", 2700.0, True):
            a.make(a.run("H1", 1, "control"), status=early, record={"timeout_seconds": value})
            with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
                self.inputs()
        a.make(a.run("H1", 1, "control"), status=early)
        write(os.path.join(a.cap(a.run("H1", 1, "control")), "run-record.json"), "{truncated")
        with self.assertRaisesRegex(s1.ContractError, "pre-registered 2700"):
            self.inputs()  # present but unreadable: absence is not proven

    def test_the_stop_file_reaches_each_attempt_and_dispatch(self):
        # Finding 6: STORE/sealed/STOP, recorded by results_record.py, is carried through the adapter and resolver.
        write(os.path.join(self.b.root, "sealed", "STOP"), "")
        record = self.resolve(self.inputs())
        self.assertEqual([d["stop_file"] for d in record["dispatches"]], [False, True])
        self.assertIs(self.attempt(record, self.b, "H6", 1, "control")["stop_file"], True)
        self.assertIs(self.attempt(record, self.a, "H1", 1, "control")["stop_file"], False)

    # ------------------------------------------------------------------ the GPT review of PR #21
    def test_a_symlinked_placeholder_packaged_without_run_status_stops_end_to_end(self):
        # Finding 3, the realistic path: no run-status.json, so no post-run findings; pack_evidence.py records the
        # symlinked placeholder in evidence-manifest.json and does not archive it, so after extraction it is absent.
        a = self.a
        run = a.run("H1", 1, "treatment")
        os.remove(os.path.join(a.cap(run), "run-status.json"))
        env = os.path.join(a.cap(run), "project-final", ".env")
        os.remove(env)
        os.symlink("/dev/null", env)
        archive = os.path.join(self.tmp, "capture.tar.gz")
        code, manifest = pack_evidence.pack(a.root, [r["run_id"] for r in a.schedule["runs"]], archive, kind="smoke")
        self.assertEqual(code, 3)  # incomplete: run-status.json and the operator files are missing
        rel = f"captures/{run['run_id']}/project-final/.env"
        self.assertIn({"path": rel, "problem": pack_evidence.SYMLINK}, manifest["files"])
        extracted = os.path.join(self.tmp, "extracted", "store-a")
        with tarfile.open(archive, "r:gz") as tar:
            if hasattr(tarfile, "data_filter"):
                tar.extractall(extracted, filter="data")
            else:  # a Python without extraction filters
                tar.extractall(extracted)
        self.assertFalse(os.path.lexists(os.path.join(extracted, rel)))
        self.assertTrue(os.path.isfile(os.path.join(extracted, "evidence-manifest.json")))
        a.root, a.schedule_path = extracted, os.path.join(extracted, "sealed", "schedule.json")
        record = self.resolve(self.inputs())
        self.assertEqual(self.slot(record, a, "H1", 1, "treatment")["cause"], "no_record")
        self.assertEqual(self.slot(record, a, "H1", 1, "control")["cause"], "block_invalidated:sandbox_failure")
        self.assertEqual((record["stop_required"], record["stop"]["run_ids"]), (True, [run["run_id"]]))
        self.assertEqual(record["stop"]["cases"][0]["placeholder_findings"],
                         [{"name": ".env", "type": "symlink", "size": None, "sha256": None}])

    def test_a_results_record_without_a_boolean_stop_file_is_refused(self):
        # Finding 5: a missing or malformed stop_file used to become false.
        path = self.a.results()
        with open(path) as h:
            data = json.load(h)
        for value in ("missing", None, "true", 1, 0):
            changed = dict(data)
            if value == "missing":
                del changed["stop_file"]
            else:
                changed["stop_file"] = value
            write(path, changed)
            self.refuse("stop_file", [(path, self.a.root)])

    # ------------------------------------------------------------------ derived from the code that writes the fields
    def test_the_score_is_lifted_from_the_scorers_primary_block(self):
        lifted = si.lift_score(hidden_score("H1", 0.75, flags={"a.py": ["x"]}))
        self.assertEqual(lifted, {"evaluation_status": "valid", "fully_correct": False, "hidden_pass_fraction": 0.75,
                                  "requires_review": True, "review_subject_sha256": SUBJECT,
                                  "inventory_sha256": "cd" * 32})
        self.assertEqual(si.lift_score(hidden_score("H1", evaluation="invalid"))["fully_correct"], None)
        with open(os.path.join(HARNESS, "score_run.py"), encoding="utf-8") as h:
            source = h.read()
        self.assertIn('report["primary"] = {\n        "hidden_pass_fraction"', source)
        for key in si.SCORE_FIELDS:
            self.assertIn(f'"{key}"', source)

    def test_the_review_reads_blind_packets_template_as_no_verdict(self):
        with open(os.path.join(HARNESS, "blind_packet.py"), encoding="utf-8") as h:
            source = h.read()
        for template in si.UNREVIEWED_TEMPLATES:
            self.assertIn(f'"{template}"', source)
            self.assertIsNone(si.review_entry({"tamper_review": template})["tamper_review"])
        for verdict in ("none", "suspected", "confirmed", "maybe"):
            self.assertEqual(si.review_entry({"tamper_review": verdict})["tamper_review"], verdict)

    # ------------------------------------------------------------------ amendment A2 (H2)
    def test_h2_a_valid_scope_violation_is_scored_end_to_end_and_never_strictly_correct(self):
        a = self.a
        scope = {"scope_violation": True, "outcome_reasons": ["immutable files changed or missing"]}
        a.make(a.run("H1", 1, "treatment"), status=scope)  # its mutable files pass every check
        a.make(a.run("H1", 2, "treatment"), fraction=0.5, status=scope)
        attempts = self.inputs()
        res = attempts[a.run("H1", 1, "treatment")["run_id"]]["results"]
        self.assertEqual((res["valid"], res["validity_mode"], res["scope_violation"], res["invalid_reasons"]),
                         (True, "aqd-phase-3.3-scope-outcome-v1", True, []))
        record = self.resolve(attempts)
        t = self.slot(record, a, "H1", 1, "treatment")
        self.assertEqual((t["disposition"], t["cause"], t["counted"], t["fully_correct"], t["strictly_correct"],
                          t["hidden_pass_fraction"]), ("scored", "scope_violation", True, True, False, 1.0))
        t = self.slot(record, a, "H1", 2, "treatment")
        self.assertEqual((t["cause"], t["fully_correct"], t["strictly_correct"], t["scope_violation"]),
                         ("wrong_code", False, False, True))
        arm = record["summary"]["per_arm"]["treatment"]
        self.assertEqual((arm["fully_correct"], arm["strictly_correct"], arm["scope_violations"],
                          arm["agent_failures"]), (3, 2, 2, 0))

    def test_h2_the_stage1_record_and_analyze_agree_on_every_scope_violation(self):
        # The same store read by both: stage1_inputs -> stage1_record, and analyze.resolve_slots -> itt_slots (the
        # input of the pre-registered difficulty analysis). A valid scope-violating run is an agent failure in both,
        # whatever its evaluation or review; with a clean one it is scored, never strictly correct.
        import analyze
        import difficulty
        scores = os.path.join(self.tmp, "scores-x")
        os.makedirs(scores)
        x = Store(self.tmp, "store-x", ["H1"], "c3" * 16, scores)
        target = x.run("H1", 1, "control")
        scope = {"scope_violation": True, "outcome_reasons": ["immutable files changed or missing"]}
        flags = {"x.py": ["sys.modules"]}

        def review(**fields):
            path = os.path.join(scores, target["blind_id"], "score.json")
            with open(path, encoding="utf-8") as h:
                data = json.load(h)
            write(path, dict(data, **fields))

        cases = {
            "clean": (lambda: x.make(target, status=scope), "scored"),
            "score_missing": (lambda: x.make(target, status=scope, hidden=False), "agent"),
            "evaluation_invalid": (lambda: (x.make(target, status=scope), write(
                os.path.join(x.cap(target), "hidden-score.json"), hidden_score("H1", evaluation="invalid"))), "agent"),
            "review_pending": (lambda: x.make(target, status=scope, flags=flags,
                                              verdict="REQUIRED: none|suspected|confirmed"), "agent"),
            "review_subject_mismatch": (lambda: (x.make(target, status=scope, flags=flags, verdict="none"),
                                                 review(tamper_review_subject="beef" * 16)), "agent"),
            "review_no_scorer": (lambda: (x.make(target, status=scope, flags=flags, verdict="none"),
                                          review(scorer_id="")), "agent"),
            "tamper_suspected": (lambda: x.make(target, status=scope, verdict="suspected"), "agent"),
            "tamper_unverified": (lambda: x.make(target, status=scope, verdict="confirmed"), "agent"),
            "tamper_confirmed": (lambda: (x.make(target, status=scope, verdict="confirmed"),
                                          review(scorer_id="scorer-1")), "agent"),
            "tamper_review_unknown": (lambda: x.make(target, status=scope, verdict="maybe"), "agent"),
        }
        native = {"interface": "claude-code 2.1.330", "execution_environment": "native-claude-code", "model": MODEL,
                  "activation_mode": "cc-skill-available", "agent": "claude-code-print",
                  "opencode_install_tree_sha256": None, "claude_cli_sha256": "11" * 32, "max_turns": 200,
                  "prompt_sha256": "22" * 32, "workspace_sha256": "33" * 32, "global_config_sha256": "44" * 32}
        for name, (make, disposition) in cases.items():
            with self.subTest(case=name):
                for run in x.schedule["runs"]:  # analyze.py needs complete run records
                    treatment = run["group"] == "treatment"
                    x.make(run, record=dict(native, task=run["task"], group=run["group"], skill={
                        "installed": treatment, "sha256": "55" * 32 if treatment else None}))
                make()
                record = dict(native, task="H1", group="control", skill={"installed": False, "sha256": None})
                write(os.path.join(x.cap(target), "run-record.json"), dict(record, run_id=target["run_id"],
                                                                         timeout_seconds=2700))
                attempts = si.build([(x.results(), x.root)], scores)
                stage1 = s1.resolve({"runs": x.stage1_runs()}, attempts,
                                    {r["block"]: {"state": "completed"} for r in x.stage1_runs()})
                slot = next(s for s in stage1["slots"] if s["resolving_attempt"] == target["run_id"])
                self.assertEqual((slot["disposition"], slot["cause"], slot["counted"], slot["strictly_correct"]),
                                 (disposition, "scope_violation", True, False))
                rows, problems = analyze.resolve_slots(x.schedule, os.path.join(x.root, "captures"), scores)
                itt_rows, itt_problems = analyze.itt_slots(rows, problems)
                # analyze.py's ITT input: an agent scope failure in every case, a 0 like strictly_correct above.
                self.assertNotIn(target["run_id"], [r["run_id"] for r in itt_rows])
                item = next(p for p in itt_problems if p.get("run_id") == target["run_id"])
                self.assertEqual((difficulty.attribution(item), difficulty._agent_kind(item)), ("agent", "scope"))
                if disposition == "scored":  # a clean evaluation: scored on its mutable files in both
                    row = next(r for r in rows if r["run_id"] == target["run_id"])
                    self.assertEqual((row["fully_correct"], row["strictly_correct"]), (1.0, 0.0))
                    self.assertIs(slot["fully_correct"], True)
                else:  # an agent failure in both, counted as 0
                    self.assertEqual((slot["fully_correct"], slot["hidden_pass_fraction"]), (False, 0.0))
                    # analyze.py's primary outcome has no scored value for it either, except an unknown verdict on
                    # an unflagged run, which analyze.review_resolution ignores (the resolver refuses unknown
                    # verdicts whatever the flags; that difference predates H2 and is not about scope).
                    if name != "tamper_review_unknown":
                        self.assertNotIn(target["run_id"], [r["run_id"] for r in rows])

    def test_h2_the_stop_rule_and_the_calibration_feedback_count_the_same_control_successes(self):
        # Owner decision, 2026-12-01: "stop rule: strictly_correct" (A2.12). One store read both ways: the Stage 1
        # stop rule's hard control successes, and analyze.py's control-only calibration feedback (ITT).
        import analyze
        scores = os.path.join(self.tmp, "scores-y")
        os.makedirs(scores)
        y = Store(self.tmp, "store-y", ["H1"], "d4" * 16, scores)
        native = {"interface": "claude-code 2.1.330", "execution_environment": "native-claude-code", "model": MODEL,
                  "activation_mode": "cc-skill-available", "agent": "claude-code-print",
                  "opencode_install_tree_sha256": None, "claude_cli_sha256": "11" * 32, "max_turns": 200,
                  "prompt_sha256": "22" * 32, "workspace_sha256": "33" * 32, "global_config_sha256": "44" * 32}
        scope = {"scope_violation": True, "outcome_reasons": ["immutable files changed or missing"]}
        plan = {"plan": {}, "rubric_sha256": "00" * 32,
                "tasks": {"H1": {"tier": "hard", "set": "calibration", "provenance": "prospective"}}}
        for scoped_reps, expected in (((1,), 1), ((), 2), ((1, 2), 0)):
            with self.subTest(scope_violations_in_reps=scoped_reps):
                for run in y.schedule["runs"]:  # every run fully correct; analyze.py needs complete run records
                    treatment = run["group"] == "treatment"
                    extra = {"status": scope} if run["group"] == "control" and run["repetition"] in scoped_reps \
                        else {}
                    y.make(run, record=dict(native, task=run["task"], group=run["group"], skill={
                        "installed": treatment, "sha256": "55" * 32 if treatment else None}), **extra)
                attempts = si.build([(y.results(), y.root)], scores)
                record = s1.resolve({"runs": y.stage1_runs()}, attempts,
                                    {r["block"]: {"state": "completed"} for r in y.stage1_runs()})
                stop = record["summary"]["hard_control_stop_rule"]
                rows, problems = analyze.resolve_slots(y.schedule, os.path.join(y.root, "captures"), scores)
                feedback = analyze.calibration_feedback(rows, problems, plan)["by_model"][MODEL]["H1"]
                self.assertEqual((stop["slots"], stop["not_counted"]), (2, 0))
                self.assertEqual(stop["successes"], expected)
                self.assertEqual(feedback["control_successes"], stop["successes"])

    def test_h2_a_results_record_that_contradicts_its_mode_or_its_store_is_refused(self):
        # GPT review of PR #22, finding 2: the adapter refuses a results entry that breaks the mode's invariants, and
        # one that disagrees with the store's own run-status.json (read through run_status.scope_outcome).
        a = self.a
        target = a.run("H1", 1, "control")
        a.make(target, status={"scope_violation": True, "outcome_reasons": ["immutable files changed or missing"]})
        cases = {
            "the reviewer's reproducer": {"scope_violation": False,
                                          "invalid_reasons": ["immutable files changed or missing"]},
            "invalid, a scope flag without the scope reason": {"valid": False, "invalid_reasons": ["x"]},
            "a scope violation recorded as none (consistent, but not what the store says)": {"scope_violation": False},
            "valid recorded for an invalid run": {"valid": True, "scope_violation": True, "invalid_reasons": []},
        }
        out = os.path.join(self.tmp, "attempts.json")
        for name, change in cases.items():
            with self.subTest(case=name):
                path = a.results()
                with open(path, encoding="utf-8") as h:
                    data = json.load(h)
                entry = next(e for e in data["runs"] if e["run_id"] == target["run_id"])
                self.assertEqual((entry["valid"], entry["scope_violation"]), (True, True))
                entry.update(change)
                write(path, data)
                if name == "valid recorded for an invalid run":
                    a.make(target, status={"valid": False, "scope_violation": True, "outcome_reasons": [],
                                           "invalid_reasons": ["immutable files changed or missing",
                                                               "launcher stopped at step 'capture'"]})
                with self.assertRaisesRegex(s1.ContractError, target["run_id"]):
                    si.build([(path, a.root), (self.b.results(), self.b.root)], self.scores)
                self.assertEqual(si.main(["--dispatch", path, a.root, "--dispatch", self.b.results(), self.b.root,
                                          "--scores", self.scores, "--out", out]), 2)
                self.assertFalse(os.path.exists(out))
                a.make(target, status={"scope_violation": True,
                                       "outcome_reasons": ["immutable files changed or missing"]})
        self.inputs()  # the untouched record is accepted

    def test_h2_a_run_recorded_without_the_scope_outcome_mode_is_refused(self):
        a = self.a
        path = os.path.join(a.cap(a.run("H1", 2, "control")), "run-status.json")
        with open(path, encoding="utf-8") as h:
            status = json.load(h)
        for key in ("validity_mode", "scope_violation", "outcome_reasons"):
            status.pop(key)
        write(path, status)  # the Phase 3.2 rules: a scope violation alone would be invalid and never scored
        with self.assertRaisesRegex(s1.ContractError, "validity mode None"):
            self.inputs()
        out = os.path.join(self.tmp, "attempts.json")
        argv = ["--dispatch", self.a.results(), self.a.root, "--scores", self.scores, "--out", out]
        self.assertEqual(si.main(argv), 2)
        self.assertFalse(os.path.exists(out))

    def test_the_recorded_keys_are_what_results_record_writes(self):
        data = rr.build(self.a.root, self.a.schedule_path)
        for rec in data["runs"]:
            self.assertEqual(set(rec), set(si.RECORDED_KEYS))
        self.assertEqual(data["schema"], "aqd-phase-3.3-run-results-v3")  # amendment A2 (H2): validity_mode

    # ------------------------------------------------------------------ refusals: nothing is written
    def refuse(self, message, dispatches=None):
        dispatches = dispatches or [(self.a.results(), self.a.root), (self.b.results(), self.b.root)]
        with self.assertRaisesRegex(s1.ContractError, message):
            si.build(dispatches, self.scores)
        out = os.path.join(self.tmp, "attempts.json")
        argv = sum((["--dispatch", r, s] for r, s in dispatches), []) + ["--scores", self.scores, "--out", out]
        self.assertEqual(si.main(argv), 2)
        self.assertFalse(os.path.exists(out))

    def test_results_records_that_stage1_cannot_use_are_refused(self):
        path = self.a.results()
        with open(path) as h:
            data = json.load(h)
        write(path, dict(data, schema="aqd-phase-3.3-run-results-v1"))
        self.refuse("schema", [(path, self.a.root)])
        self.refuse("ENCRYPTED bundle", [(self.a.results(bundle=False), self.a.root)])
        self.refuse("not written from the store", [(self.a.results(), self.b.root)])
        self.refuse("two dispatches", [(self.a.results(), self.a.root), (self.a.results(), self.a.root)])
        write(path, dict(data, runs=data["runs"][1:]))
        self.refuse("exactly the store's scheduled runs", [(path, self.a.root)])
        entry = dict(data["runs"][0])
        del entry["placeholders_not_empty"]
        write(path, dict(data, runs=[entry] + data["runs"][1:]))
        self.refuse("lacks", [(path, self.a.root)])
        write(path, dict(data, runner_image="ubuntu24"))
        self.refuse("runner_image", [(path, self.a.root)])

    def test_scores_that_analyze_would_refuse_are_refused(self):
        run = self.a.run("H1", 1, "treatment")
        bad = hidden_score("H1")
        bad["primary"]["fully_correct"] = False
        write(os.path.join(self.a.cap(run), "hidden-score.json"), bad)
        self.refuse("fully_correct does not match")
        write(os.path.join(self.a.cap(run), "hidden-score.json"), hidden_score("H6"))
        self.refuse("is for H6")
        write(os.path.join(self.a.cap(run), "hidden-score.json"), dict(hidden_score("H1"), inventory_sha256="99" * 32))
        self.refuse("different inventory")
        write(os.path.join(self.a.cap(run), "hidden-score.json"), "{not json")
        self.refuse("unreadable or malformed")

    def test_review_files_that_analyze_would_refuse_are_refused(self):
        run = self.a.run("H1", 1, "treatment")
        write(os.path.join(self.scores, run["blind_id"], "score.json"), {"blind_id": "b-00000000"})
        self.refuse("does not match its directory")
        self.a.make(run)
        write(os.path.join(self.scores, "b-ffffffff", "score.json"), {"blind_id": "b-ffffffff"})
        self.refuse("not a scheduled blind id")
        shutil.rmtree(self.scores)
        self.refuse("not a directory")

    # ------------------------------------------------------------------ command line, adapter then resolver
    def test_cli_end_to_end(self):
        out = os.path.join(self.tmp, "attempts.json")
        argv = ["--dispatch", self.a.results(), self.a.root, "--dispatch", self.b.results(), self.b.root,
                "--scores", self.scores, "--out", out]
        proc = subprocess.run([sys.executable, "-I", si.__file__] + argv, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        runs = self.a.stage1_runs() + self.b.stage1_runs()
        paths = {"s": {"runs": runs}, "b": {r["block"]: {"state": "completed"} for r in runs}}
        for name, data in paths.items():
            paths[name] = os.path.join(self.tmp, name + ".json")
            write(paths[name], data)
        record = os.path.join(self.tmp, "record.json")
        proc = subprocess.run([sys.executable, "-I", s1.__file__, "--schedule", paths["s"], "--attempts", out,
                               "--blocks", paths["b"], "--out", record], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(record) as h:
            data = json.load(h)
        self.assertEqual((data["schema"], data["stop_required"]), ("aqd-phase-3.3-stage1-record-v2", False))
        self.assertTrue(all(x["disposition"] == "scored" for x in data["slots"]))
        self.assertEqual(len(data["slots"]), 8)


if __name__ == "__main__":
    unittest.main()
