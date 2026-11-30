"""Tests for results_record.py (H1, H6, D3). Synthetic stores only: no network, no credential, no model."""
import base64
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

LIVE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, LIVE)
import check_smoke  # noqa: E402
import results_record as rr  # noqa: E402

SCHEDULE_PATH = os.path.join(LIVE, "pilot-schedule.json")
with open(SCHEDULE_PATH, encoding="utf-8") as _h:
    SCHEDULE = json.load(_h)
RUN_STATUS_PY = os.path.join(LIVE, "..", "..", "phase-3.2", "harness", "run_status.py")
RUNS = {(r["task"], r["group"]): r["run_id"] for r in SCHEDULE["runs"]}

# A real OpenPGP message: `gpg --symmetric --cipher-algo AES256` (GnuPG 2.4.4) of b"aqd openpgp fixture\n" under a
# throwaway passphrase; it holds no secret. An SKESK packet (tag 3, old format, 13 octets) then an SEIPD packet (tag
# 18, new format, 79 octets). The armored message is a separate encryption of the same text.
GPG_REAL = bytes.fromhex(
    "8c0d0409030a35a544e20c3eb6a3ffd24f014e2c6159d1d7d79c729e3447950f665f72210419e594ffa535c0c1959f5c8e04765347b12d"
    "a4894f48d5ba41b80a7371c47ebc9ce0a71beab30ce41b867107ac78b4d91dff2950d3c8231c22f440")
# The same tool reading the plaintext from a pipe (24 lines of "aqd partial-length fixture", compression off): the
# SEIPD packet uses a 512-octet partial body length, then a final length (716 octets in all).
GPG_REAL_PARTIAL = bytes.fromhex(
    "8c0d0409030a6e6e45fd9221b911ffd2e90198a5bd817d29313b8d38c9221a1f243defbb041bdeaca11a8c8e3f18b3c3d4b3b134ca5413e3"
    "87a12bc098ed594d6c2cefda0e4f742444a2d9538158cf9d25bd3510ddfdfce3086c25aa7733e6c90b90b81b14fceefd0961a900b65a7e87"
    "e4ecfa86fe37ccdcfc8a16d1a309336a8dce7e106c6c174e49cf2c034331c7f3d1f4e83ed2dba519b87e8756706591c90952664059ee26f4"
    "a4f639f33e2052cad37a54b05739470edaca6311cf4c524f07e6998dffdef3fb3f41da28e3609f7108a51136fa3fab147d8a68c5a6bea714"
    "5d80d15ad1f79f685ca0b88420bd30045483b87e9d6a0a749c2711d78fb0a26582b51ad02656841c45e19fc73898ef4c001632ecc5f424e7"
    "5199bf5422a6d3c8bc4df28af6aeecfcfb0b9b508988ebb7eadacf8d5a77ec7643c46a8277fde48654d67163ffdc530855a40d96768bd1c4"
    "550050f11959e35e4c27ced45a42aac5a89bcd66ba920999468c8709272524af897eb31c2ad155c92b964fa3985aac941eb75946a9898cbb"
    "b3a4ebf41b9f007084c3ec27b60f36a13ee6c58f9e17ecd32c6202c646a5008e6b17bf5224e4276b02d13ca20a88187f7646e518fe3e0241"
    "61dd5567de85452348376535bbc575e7741a007046abc3a295602f05180ac9f371541e26f638d8163d503ea8a79ab4d84283811a50ac872d"
    "4b5540179e098a7ef92a38d7846a422d7edf0459d272b20bfbba9e2838f77f6e8fcda193fa9f4f7c1ff2cd9877090f719d23f3e70ed60e90"
    "04e8f611f8dd77b1d89035e2ea2a5ff3bc573828369d060abf11a3cf47abb65a99a04683fd0a4bb6528a4d449a0e7b6661814c73fb5b6109"
    "2447b0d57d4cac5975e3baadaf043095be01153dc651f5d50354f346c2ac06182e2f37029b42d658dad58f4458e7c30fba2f249436a0a849"
    "7bf04592e808030738fdd0dd27b77dcc11d65bc370a7722584f418310cd0b725be9cd1db29e2dfc3147cb9c7")
GPG_REAL_ARMORED = (b"-----BEGIN PGP MESSAGE-----\n\n"
                    b"jA0ECQMKSLAR3zIdNIH/0k8Bn4HV2fzg7yOW9CQi4Ew7f6QKuqEwUe8eB/W5lUek\n"
                    b"0y2awpjVspqcAZT0pKesq3CmfqSUgLLbDCvK+YU3ZvDymE+8Bm1YAtW4TqLLQEUs\n"
                    b"=ANsA\n-----END PGP MESSAGE-----\n")


def new_packet(tag, body):
    """An OpenPGP packet with a new-format header (RFC 4880 §4.2.2: one-, two- or five-octet length)."""
    n = len(body)
    if n < 192:
        length = bytes([n])
    elif n < 8384:
        length = bytes([((n - 192) >> 8) + 192, (n - 192) & 0xFF])
    else:
        length = b"\xff" + n.to_bytes(4, "big")
    return bytes([0xC0 | tag]) + length + body


def old_packet(tag, body):
    """An OpenPGP packet with an old-format header (RFC 4880 §4.2.1: one- or two-octet length)."""
    if len(body) < 256:
        return bytes([0x80 | tag << 2, len(body)]) + body
    return bytes([0x80 | tag << 2 | 1]) + len(body).to_bytes(2, "big") + body


SKESK_BODY = bytes.fromhex("0409030a") + bytes(8) + b"\xff"  # v4, AES256, iterated-salted S2K, SHA-512, salt, count
SKESK_OLD, SKESK_NEW = old_packet(3, SKESK_BODY), new_packet(3, SKESK_BODY)
PKESK_OLD = old_packet(1, b"\x03" + bytes(8) + b"\x01" + bytes(140))  # v3, key id, RSA, session key
PKESK_NEW = new_packet(1, b"\x03" + bytes(8) + b"\x01" + bytes(290))  # a two-octet length (300)
SEIPD = new_packet(18, b"\x01" + bytes(40))  # Sym. Encrypted Integrity Protected Data, version 1
SED_OLD = old_packet(9, bytes(30))  # Symmetrically Encrypted Data (no version octet)
AEAD = new_packet(20, b"\x01" + bytes(40))  # AEAD Encrypted Data, version 1


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as h:
        h.write(text)


class ResultsRecordTests(unittest.TestCase):
    def setUp(self):
        self.store = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.store, "sealed"))
        shutil.copyfile(SCHEDULE_PATH, os.path.join(self.store, "sealed", "schedule.json"))
        for task, group in RUNS:
            self.make(task, group)

    def tearDown(self):
        shutil.rmtree(self.store)

    def cap(self, task, group):
        return os.path.join(self.store, "captures", RUNS[(task, group)])

    def make(self, task, group, unexpected=None, **over):
        cap = self.cap(task, group)
        treatment = group == "treatment"
        status = {"valid": True, "model_ok": True, "activation": "AVAILABLE" if treatment else "NOT_APPLICABLE",
                  "invalid_reasons": [], "timed_out": False, "duration_seconds": 99,
                  "tokens": {"input": 10, "output": 500, "cache_read": 100000, "cache_write": 7000},
                  "workspace_findings": {"unexpected": sorted(check_smoke.PLACEHOLDERS) if unexpected is None
                                         else unexpected}}
        checks = {"group": group, "invoked": treatment, "skill_text_loaded": treatment, "skill_invocations": [],
                  "tool_counts": {"Bash": 4, "Edit": 3}}
        for key, value in over.items():
            target, field = key.split("__")
            {"status": status, "checks": checks}[target][field] = value
        write(os.path.join(cap, "run-status.json"), json.dumps(status))
        write(os.path.join(cap, "export-checks.json"), json.dumps(checks))
        for name in check_smoke.PLACEHOLDERS:
            write(os.path.join(cap, "project-final", name), "")

    def build(self, **kw):
        return rr.build(self.store, SCHEDULE_PATH, **kw)

    def run_rec(self, task, group, result=None):
        result = result or self.build()
        return next(r for r in result["runs"] if r["run_id"] == RUNS[(task, group)])

    def test_placeholder_names_match_the_smoke_record(self):
        self.assertEqual(rr.PLACEHOLDERS, check_smoke.PLACEHOLDERS)
        self.assertEqual(len(rr.PLACEHOLDERS), 17)

    def test_zero_byte_placeholders_are_excluded_and_other_files_listed(self):
        self.make("NEW-02", "treatment", unexpected=sorted(check_smoke.PLACEHOLDERS) + ["tests/test_new.py"])
        rec = self.run_rec("NEW-02", "treatment")
        self.assertEqual(rec["unexpected_files"], ["tests/test_new.py"])
        self.assertEqual((rec["unexpected_file_count"], rec["placeholders_excluded"]), (1, 17))
        self.assertEqual(rec["placeholders_not_empty"], [])

    def test_a_non_empty_or_missing_placeholder_stays_unexpected(self):
        write(os.path.join(self.cap("NEW-03", "control"), "project-final", "package.json"), "{}")
        os.remove(os.path.join(self.cap("NEW-03", "control"), "project-final", ".npmrc"))
        rec = self.run_rec("NEW-03", "control")
        self.assertEqual(rec["placeholders_not_empty"], [".npmrc", "package.json"])
        self.assertEqual(rec["unexpected_files"], [".npmrc", "package.json"])
        self.assertEqual(rec["placeholders_excluded"], 15)

    def test_a_symlinked_placeholder_is_not_excluded(self):
        target = os.path.join(self.cap("NEW-04", "control"), "project-final", ".env")
        os.remove(target)
        os.symlink("/dev/null", target)
        self.assertEqual(self.run_rec("NEW-04", "control")["placeholders_not_empty"], [".env"])

    def test_a_zero_size_special_file_placeholder_is_not_excluded(self):
        target = os.path.join(self.cap("NEW-04", "control"), "project-final", "yarn.lock")
        os.remove(target)
        os.mkfifo(target)  # size 0, but not a regular file
        self.assertEqual(self.run_rec("NEW-04", "control")["placeholders_not_empty"], ["yarn.lock"])

    # Review of the Stage 1 v2 changes, finding 1: manifest.verify files a symlink under "symlink" and a FIFO or
    # device under "special", never under "unexpected" (phase-3.2/harness/manifest.py). Decision 7 must still fire.
    def test_a_placeholder_reported_as_symlink_or_special_is_a_sandbox_failure(self):
        pf = os.path.join(self.cap("NEW-04", "control"), "project-final")
        others = sorted(check_smoke.PLACEHOLDERS - {".env", "yarn.lock"})
        self.make("NEW-04", "control", status__workspace_findings={
            "unexpected": others, "symlink": [".env"], "special": ["yarn.lock"]})
        os.remove(os.path.join(pf, ".env"))
        os.symlink("/dev/null", os.path.join(pf, ".env"))
        os.remove(os.path.join(pf, "yarn.lock"))
        os.mkfifo(os.path.join(pf, "yarn.lock"))  # after make(), which writes every placeholder
        rec = self.run_rec("NEW-04", "control")
        self.assertEqual(rec["placeholders_not_empty"], [".env", "yarn.lock"])
        self.assertEqual([f["type"] for f in rec["placeholder_findings"]], ["symlink", "special"])

    # Finding 2: workspace_findings drops empty lists, so {} cannot tell "checked and clean" from "never checked".
    # The placeholders in the captured workspace are therefore checked directly.
    def test_a_written_placeholder_is_caught_even_without_workspace_findings(self):
        self.make("NEW-03", "control", status__workspace_findings={})
        write(os.path.join(self.cap("NEW-03", "control"), "project-final", ".env"), "SECRET=1\n")
        rec = self.run_rec("NEW-03", "control")
        self.assertEqual(rec["placeholders_not_empty"], [".env"])
        self.assertEqual(rec["placeholder_findings"][0]["size"], 9)

    def test_clean_placeholders_without_findings_stay_clean(self):
        self.make("NEW-03", "control", status__workspace_findings={})
        self.assertEqual(self.run_rec("NEW-03", "control")["placeholders_not_empty"], [])

    def test_total_prompt_tokens_is_cache_invariant_and_never_partial(self):
        self.assertEqual(self.run_rec("NEW-02", "control")["total_prompt_tokens"], 107010)
        self.make("NEW-02", "control", status__tokens={"input": 107010, "output": 500, "cache_read": 0,
                                                       "cache_write": 0})
        self.assertEqual(self.run_rec("NEW-02", "control")["total_prompt_tokens"], 107010)
        self.make("NEW-02", "control", status__tokens={"input": 10, "output": 500, "cache_read": None,
                                                       "cache_write": 7000})
        self.assertIsNone(self.run_rec("NEW-02", "control")["total_prompt_tokens"])
        self.make("NEW-02", "control", status__tokens={"input": True, "output": 1, "cache_read": 1, "cache_write": 1})
        self.assertIsNone(self.run_rec("NEW-02", "control")["total_prompt_tokens"])

    def test_scope_violation_and_validity_are_recorded(self):
        self.make("NEW-04", "treatment", status__valid=False,
                  status__invalid_reasons=["immutable files changed or missing"])
        rec = self.run_rec("NEW-04", "treatment")
        self.assertEqual((rec["valid"], rec["scope_violation"], rec["invalid_reasons"]),
                         (False, True, ["immutable files changed or missing"]))
        self.assertFalse(self.run_rec("NEW-04", "control")["scope_violation"])

    def test_h2_a_valid_scope_violation_is_read_from_its_validity_mode(self):
        # Amendment A2 (H2): run_status.py records a native run that only changed an immutable file as VALID, with the
        # reason in outcome_reasons. Read from the reasons alone, it would look clean and could count as strictly
        # correct.
        reason = "immutable files changed or missing"
        mode = "aqd-phase-3.3-scope-outcome-v1"
        self.make("NEW-04", "treatment", status__validity_mode=mode, status__scope_violation=True,
                  status__outcome_reasons=[reason])
        self.make("NEW-04", "control", status__validity_mode=mode, status__scope_violation=False,
                  status__outcome_reasons=[])
        self.make("NEW-03", "control", status__validity_mode=mode, status__scope_violation=True,
                  status__outcome_reasons=[], status__valid=False,
                  status__invalid_reasons=[reason, "launcher stopped at step 'capture'"])
        result = self.build()
        rec = self.run_rec("NEW-04", "treatment", result)
        self.assertEqual((rec["valid"], rec["invalid_reasons"], rec["validity_mode"], rec["scope_violation"]),
                         (True, [], mode, True))
        rec = self.run_rec("NEW-04", "control", result)
        self.assertEqual((rec["valid"], rec["validity_mode"], rec["scope_violation"]), (True, mode, False))
        rec = self.run_rec("NEW-03", "control", result)
        self.assertEqual((rec["valid"], rec["scope_violation"]), (False, True))
        rec = self.run_rec("NEW-02", "control", result)  # no validity_mode: the Phase 3.2 rules, as in schema v2
        self.assertEqual((rec["validity_mode"], rec["scope_violation"]), (None, False))
        self.assertEqual(result["schema"], "aqd-phase-3.3-run-results-v3")
        self.assertEqual((rr.run_status.SCOPE_REASON, rr.run_status.SCOPE_OUTCOME_MODE), (rr.SCOPE_REASON, mode))

    def test_h2_a_run_status_that_contradicts_its_mode_is_refused(self):
        reason = "immutable files changed or missing"
        mode = "aqd-phase-3.3-scope-outcome-v1"
        cases = {
            "valid, the scope reason among invalid reasons": dict(
                status__validity_mode=mode, status__scope_violation=True, status__outcome_reasons=[],
                status__invalid_reasons=[reason]),
            "valid, scope_violation not a boolean": dict(
                status__validity_mode=mode, status__scope_violation="yes", status__outcome_reasons=[reason]),
            "valid scope violation without its reason": dict(
                status__validity_mode=mode, status__scope_violation=True, status__outcome_reasons=[]),
            "invalid for the scope reason alone": dict(
                status__validity_mode=mode, status__scope_violation=True, status__outcome_reasons=[],
                status__valid=False, status__invalid_reasons=[reason]),
            "an unknown mode": dict(status__validity_mode="phase-3.4", status__scope_violation=False,
                                    status__outcome_reasons=[]),
            "H2 fields without a mode": dict(status__scope_violation=False, status__outcome_reasons=[]),
        }
        out = os.path.join(self.store, "results.json")
        for name, over in cases.items():
            with self.subTest(case=name):
                self.make("NEW-04", "treatment", **over)
                with self.assertRaisesRegex(ValueError, RUNS[("NEW-04", "treatment")]):
                    self.build()
                self.assertEqual(rr.main(["--store", self.store, "--schedule", SCHEDULE_PATH, "--out", out]), 2)
                self.assertFalse(os.path.exists(out))

    def test_a_call_that_did_not_load_the_skill_is_told_apart(self):
        # PILOT-G1-AUDIT.md A1: `invoked` is true for a failed call; `loaded` is the harness's skill_text_loaded.
        self.make("NEW-03", "treatment", checks__skill_text_loaded=False)
        rec = self.run_rec("NEW-03", "treatment")
        self.assertEqual((rec["invoked"], rec["loaded"]), (True, False))
        self.assertEqual(self.run_rec("NEW-02", "treatment")["loaded"], True)

    def test_the_scope_reason_is_the_harness_string(self):
        with open(RUN_STATUS_PY, encoding="utf-8") as h:
            self.assertIn('reasons.append("%s")' % rr.SCOPE_REASON, h.read())

    def test_missing_capture_is_recorded_not_guessed(self):
        shutil.rmtree(self.cap("NEW-03", "treatment"))
        rec = self.run_rec("NEW-03", "treatment")
        self.assertEqual((rec["recorded"], rec["missing_files"]), (False, ["capture"]))
        self.assertNotIn("valid", rec)
        os.makedirs(self.cap("NEW-03", "treatment"))
        rec = self.run_rec("NEW-03", "treatment")
        self.assertEqual((rec["recorded"], rec["missing_files"]), (False, ["run-status.json", "export-checks.json"]))

    def test_a_run_aborted_before_its_export_keeps_its_verdict(self):
        # launch-run-cc.sh finish() writes run-status.json even when it stops at the auth check, before any export.
        self.make("NEW-02", "control", status__valid=False, status__tokens=None,
                  status__invalid_reasons=["api_checks exit 1", "launcher stopped at step 'auth-check'"])
        os.remove(os.path.join(self.cap("NEW-02", "control"), "export-checks.json"))
        rec = self.run_rec("NEW-02", "control")
        self.assertTrue(rec["recorded"])
        self.assertEqual(rec["missing_files"], ["export-checks.json"])
        self.assertEqual((rec["valid"], len(rec["invalid_reasons"])), (False, 2))
        self.assertIsNone(rec["invoked"])
        self.assertIsNone(rec["tool_calls"])

    def test_a_timed_out_run_says_why_its_tokens_are_missing(self):
        self.make("NEW-04", "treatment", status__timed_out=True, status__tokens=None)
        rec = self.run_rec("NEW-04", "treatment")
        self.assertEqual((rec["total_prompt_tokens"], rec["tokens_missing_reason"]), (None, "timed_out"))
        self.make("NEW-04", "treatment", status__tokens=None)
        self.assertEqual(self.run_rec("NEW-04", "treatment")["tokens_missing_reason"], "no usage record")
        self.make("NEW-04", "treatment", status__tokens={"input": 1, "output": 1, "cache_read": 1})
        self.assertEqual(self.run_rec("NEW-04", "treatment")["tokens_missing_reason"], "incomplete usage record")
        self.make("NEW-04", "treatment", status__tokens={"input": 1, "output": None, "cache_read": 1, "cache_write": 1})
        rec = self.run_rec("NEW-04", "treatment")
        self.assertEqual((rec["total_prompt_tokens"], rec["total_tokens"], rec["tokens_missing_reason"]),
                         (3, None, "incomplete usage record"))  # review 2026-11-26, finding 3
        self.make("NEW-04", "treatment")
        rec = self.run_rec("NEW-04", "treatment")
        self.assertIsNone(rec["tokens_missing_reason"])
        self.assertEqual(rec["total_tokens"], 107510)

    def test_a_schedule_other_than_the_sealed_one_is_refused(self):
        with self.assertRaises(ValueError):
            rr.build(self.store, os.path.join(LIVE, "smoke-schedule.json"))
        os.remove(os.path.join(self.store, "sealed", "schedule.json"))
        with self.assertRaises(ValueError):
            self.build()

    def test_retention_hashes(self):
        bundle = os.path.join(self.store, "aqd-cc-live-pilot.tar.gz.gpg")
        with open(bundle, "wb") as h:
            h.write(GPG_REAL)  # an OpenPGP message, as gpg --symmetric writes it (review finding 3)
        result = self.build(bundle_path=bundle)
        self.assertEqual(result["bundle_sha256"],
                         hashlib.sha256(GPG_REAL).hexdigest())
        self.assertEqual(result["schedule_sha256"],
                         "bad87ea676f335e605bf39afcab82c9b0f9f44cc4482ee883d1b079dd0425f16")
        self.assertIsNone(self.build()["bundle_sha256"])
        with self.assertRaises(OSError):
            self.build(bundle_path=os.path.join(self.store, "absent.gpg"))

    def test_the_record_holds_no_contents(self):
        write(os.path.join(self.cap("NEW-02", "treatment"), "project-final", "secret.py"), "TOKEN=sk-ant-oat01-x")
        self.make("NEW-02", "treatment", unexpected=["secret.py"])
        text = json.dumps(self.build())
        self.assertNotIn("sk-ant", text)
        self.assertIn("secret.py", text)  # names only

    # --- schema v2 (STAGE1-RECORD.md §7, amendment A1)
    def test_the_timeout_comes_from_the_launchers_run_record(self):
        cap = self.cap("NEW-02", "control")
        self.assertIsNone(self.run_rec("NEW-02", "control")["timeout_seconds"])  # the launcher stopped before it
        # Recorded raw (the GPT review of 6440345..8a6c92a, finding 4): the resolver's exact-int check refuses a
        # malformed value; it is never turned into null here.
        for value, expected in ((2700, 2700), (60, 60), ("2700", "2700"), (True, True)):
            write(os.path.join(cap, "run-record.json"), json.dumps({"timeout_seconds": value}))
            self.assertEqual(self.run_rec("NEW-02", "control")["timeout_seconds"], expected, value)
        with open(os.path.join(LIVE, "..", "..", "phase-3.2", "harness", "launch-run-cc.sh"), encoding="utf-8") as h:
            self.assertIn('"timeout_seconds": int(timeout)', h.read())  # the field the launcher writes

    def test_a_bad_placeholder_keeps_type_size_and_hash_never_content(self):
        cap = self.cap("NEW-03", "control")
        write(os.path.join(cap, "project-final", "package.json"), "TOKEN=sk-ant-oat01-x")
        os.remove(os.path.join(cap, "project-final", ".npmrc"))
        os.remove(os.path.join(cap, "project-final", ".env"))
        os.symlink("/etc/hostname", os.path.join(cap, "project-final", ".env"))
        result = self.build()
        rec = next(r for r in result["runs"] if r["run_id"] == RUNS[("NEW-03", "control")])
        self.assertEqual(rec["placeholder_findings"], [
            {"name": ".env", "type": "symlink", "size": None, "sha256": None},
            {"name": ".npmrc", "type": "missing", "size": None, "sha256": None},
            {"name": "package.json", "type": "file", "size": 20,
             "sha256": hashlib.sha256(b"TOKEN=sk-ant-oat01-x").hexdigest()}])
        self.assertNotIn("sk-ant", json.dumps(result))
        self.assertEqual(self.run_rec("NEW-02", "control")["placeholder_findings"], [])

    def test_the_runner_image_is_recorded_when_the_environment_provides_it(self):
        self.assertIsNone(self.build(environ={})["runner_image"])
        self.assertEqual(self.build(environ={"ImageOS": "ubuntu24", "ImageVersion": "20261124.1.0"})["runner_image"],
                         {"os": "ubuntu24", "version": "20261124.1.0"})
        self.assertEqual(self.build(environ={"ImageOS": "ubuntu24", "ImageVersion": "x y"})["runner_image"],
                         {"os": "ubuntu24", "version": None})
        os.environ["ImageOS"], saved = "ubuntu22", os.environ.get("ImageOS")
        try:
            self.assertEqual(self.build()["runner_image"]["os"], "ubuntu22")
        finally:
            if saved is None:
                del os.environ["ImageOS"]
            else:
                os.environ["ImageOS"] = saved

    def test_only_the_encrypted_bundle_is_hashed(self):
        import gzip
        import io
        import tarfile
        tar = io.BytesIO()
        with tarfile.open(fileobj=tar, mode="w") as t:
            t.addfile(tarfile.TarInfo("x"), io.BytesIO(b""))
        for name, data, message in (("bundle.tar.gz", b"\x8c\x0d", "encrypted .gpg"),
                                    ("bundle.tar.gz.gpg", gzip.compress(b"x"), "gzip or tar"),
                                    ("bundle.tar.gpg", tar.getvalue(), "gzip or tar")):
            path = os.path.join(self.store, name)
            with open(path, "wb") as h:
                h.write(data)
            with self.assertRaisesRegex(ValueError, message):
                self.build(bundle_path=path)
        self.assertEqual(rr.main(["--store", self.store, "--schedule", SCHEDULE_PATH, "--out",
                                  os.path.join(self.store, "r.json"), "--bundle",
                                  os.path.join(self.store, "bundle.tar.gz")]), 2)

    # --- the GPT review of 6440345..8a6c92a
    # Finding 1: pack_evidence.py records a symlink but archives only regular files, so after extraction a symlinked
    # placeholder is ABSENT from project-final; manifest.verify filed it under "symlink" (a FIFO or device under
    # "special"), never "unexpected". Decision 7 must fire on the findings alone.
    def test_a_placeholder_filed_as_symlink_or_special_and_absent_after_packaging_is_a_sandbox_failure(self):
        pf = os.path.join(self.cap("NEW-04", "control"), "project-final")
        others = sorted(check_smoke.PLACEHOLDERS - {".env", "yarn.lock"})
        self.make("NEW-04", "control", status__workspace_findings={
            "unexpected": others, "symlink": [".env", "src/link.py"], "special": ["yarn.lock", "sub/.npmrc"]})
        os.remove(os.path.join(pf, ".env"))  # as after pack_evidence.py + extraction: the symlink is not archived
        os.remove(os.path.join(pf, "yarn.lock"))
        rec = self.run_rec("NEW-04", "control")
        self.assertEqual(rec["placeholders_not_empty"], [".env", "yarn.lock"])
        self.assertEqual(rec["placeholder_findings"], [
            {"name": ".env", "type": "symlink", "size": None, "sha256": None},
            {"name": "yarn.lock", "type": "special", "size": None, "sha256": None}])
        self.assertEqual(rec["unexpected_files"], [".env", "yarn.lock"])
        self.assertEqual((rec["symlink_findings"], rec["special_findings"]), (2, 2))
        self.assertEqual(rec["placeholders_excluded"], 15)
        # Filed under "symlink" as well as "unexpected", with a zero-byte file in the capture: the finding wins, and
        # the placeholder is not also counted as excluded.
        self.make("NEW-04", "control", status__workspace_findings={
            "unexpected": sorted(check_smoke.PLACEHOLDERS), "symlink": [".env"]})
        rec = self.run_rec("NEW-04", "control")
        self.assertEqual((rec["placeholders_not_empty"], rec["placeholders_excluded"]), ([".env"], 16))
        self.assertEqual(rec["placeholder_findings"][0]["type"], "file")  # the capture's own type, when present

    # Finding 2: a run without run-status.json still has its captured placeholders checked (decision 7).
    def test_a_run_without_run_status_still_has_its_placeholders_checked(self):
        cap = self.cap("NEW-03", "control")
        os.remove(os.path.join(cap, "run-status.json"))
        write(os.path.join(cap, "project-final", ".env"), "SECRET=1\n")
        rec = self.run_rec("NEW-03", "control")
        self.assertIs(rec["recorded"], False)
        self.assertEqual(rec["missing_files"], ["run-status.json"])
        self.assertEqual(rec["placeholders_not_empty"], [".env"])
        self.assertEqual(rec["placeholder_findings"], [{"name": ".env", "type": "file", "size": 9,
                                                        "sha256": hashlib.sha256(b"SECRET=1\n").hexdigest()}])
        self.assertNotIn("valid", rec)
        cap = self.cap("NEW-02", "control")
        os.remove(os.path.join(cap, "run-status.json"))
        rec = self.run_rec("NEW-02", "control")
        self.assertEqual((rec["recorded"], rec["placeholders_not_empty"], rec["placeholder_findings"]), (False, [], []))
        shutil.rmtree(os.path.join(cap, "project-final"))  # nothing to check: nothing is claimed
        self.assertNotIn("placeholders_not_empty", self.run_rec("NEW-02", "control"))

    # Finding 3: the bundle must be positively an OpenPGP message, not just "not gzip or tar". The GPT review of PR
    # #21, findings 1 and 2: an armored header alone, or a session key packet alone, is not an encrypted message.
    def bundle(self, data, name="b.tar.gz.gpg"):
        path = os.path.join(self.store, name)
        with open(path, "wb") as h:
            h.write(data)
        return path

    def test_the_bundle_must_be_an_openpgp_message(self):
        accepted = (GPG_REAL, GPG_REAL_ARMORED, SKESK_NEW + SEIPD, PKESK_OLD + SEIPD, PKESK_NEW + SKESK_NEW + SEIPD,
                    SKESK_OLD + SED_OLD, SKESK_OLD + AEAD)
        for i, data in enumerate(accepted):
            self.assertEqual(self.build(bundle_path=self.bundle(data, f"ok{i}.gpg"))["bundle_sha256"],
                             hashlib.sha256(data).hexdigest(), i)
        refused = (b"encrypted bytes", b"plain text that is not encrypted\n", b"",
                   SEIPD,  # encrypted data with no session key packet
                   bytes.fromhex("8f0d0409030a7b02787aaabd75e8ff") + SEIPD,  # old format, tag 3, indeterminate length
                   bytes.fromhex("c3e20409030a") + bytes(8) + SEIPD,  # new format, tag 3, partial body length
                   bytes.fromhex("8c0d0409"),  # header claims 13 octets, the file ends first
                   bytes.fromhex("8c0d0209030a7b02787aaabd75e8ff") + SEIPD,  # tag 3, unknown version 2
                   bytes.fromhex("848c09") + bytes(140) + SEIPD,  # tag 1, unknown version 9
                   bytes.fromhex("880d0409030a7b02787aaabd75e8ff") + SEIPD,  # tag 2 (signature) first
                   b"-----BEGIN PGP SIGNATURE-----\n")
        for i, data in enumerate(refused):
            with self.assertRaisesRegex(ValueError, "not an OpenPGP", msg=i):
                self.build(bundle_path=self.bundle(data, f"bad{i}.gpg"))

    def test_a_binary_bundle_must_be_a_complete_encrypted_message(self):
        # PR #21 review, finding 2: every packet is walked; ESK packets, then exactly one encrypted-data packet that
        # ends the file, the lengths consuming it exactly.
        partial = (bytes([0xD2, 0xE0 | 9]) + b"\x01" + bytes(511)  # 512-octet partial chunk, version 1 first
                   + bytes([0xE0 | 2]) + bytes(4) + bytes([7]) + bytes(7))  # a 4-octet chunk, then a 7-octet final
        for i, data in enumerate((SKESK_OLD + partial, GPG_REAL)):
            self.assertEqual(self.build(bundle_path=self.bundle(data, f"ok{i}.gpg"))["bundle_sha256"],
                             hashlib.sha256(data).hexdigest(), i)
        refused = (SKESK_OLD,  # a session key packet alone
                   GPG_REAL[:15],  # gpg's own SKESK, its encrypted data cut off
                   SKESK_OLD + PKESK_OLD,  # session keys only
                   GPG_REAL[:-1],  # the encrypted data packet truncated by one octet
                   GPG_REAL + b"\x00",  # one trailing octet
                   GPG_REAL + SEIPD,  # two encrypted-data packets
                   SKESK_OLD + SEIPD + SKESK_OLD,  # a packet after the encrypted data
                   SKESK_OLD + SEIPD + SKESK_OLD + SEIPD,  # a second message appended
                   SKESK_OLD + new_packet(11, b"b\x00\x00\x00\x00\x00plain"),  # a literal data packet, not encrypted
                   SKESK_OLD + new_packet(18, b"\x07" + bytes(20)),  # SEIPD of an unknown version
                   SKESK_OLD + new_packet(18, b""),  # empty encrypted data
                   SKESK_OLD + bytes([0xD2, 0xE0 | 9]) + bytes(512),  # partial chunks never closed by a final length
                   SKESK_OLD + bytes([0xD2, 0xE0 | 9]) + bytes(100),  # a partial chunk cut off
                   SKESK_OLD + bytes([0xD2, 0xE0 | 8]) + b"\x01" + bytes(255) + bytes([7]) + bytes(7),  # first < 512
                   bytes([0xC3, 0xE0 | 9]) + bytes.fromhex("0409030a") + bytes(508) + bytes([0]) + SEIPD,  # partial ESK
                   SKESK_OLD + bytes([0xD2, 0xFF, 0, 0, 0, 30]) + b"\x01" + bytes(10),  # 5-octet length past the end
                   SKESK_OLD + bytes([0x93]) + bytes(4))  # old format tag 4 (one-pass signature), not encrypted
        for i, data in enumerate(refused):
            with self.assertRaisesRegex(ValueError, "not an OpenPGP", msg=i):
                self.build(bundle_path=self.bundle(data, f"bad{i}.gpg"))

    def test_an_armored_bundle_must_decode_to_an_encrypted_message(self):
        # PR #21 review, finding 1: the armor header alone proved nothing.
        def armor(payload, headers=b"", crc=b"=ANsA\n", end=b"-----END PGP MESSAGE-----\n"):
            body = base64.encodebytes(payload)
            return b"-----BEGIN PGP MESSAGE-----\n" + headers + b"\n" + body + crc + end
        for i, data in enumerate((GPG_REAL_ARMORED, armor(GPG_REAL), armor(GPG_REAL, headers=b"Comment: x\n"),
                                  armor(GPG_REAL, crc=b""), GPG_REAL_ARMORED.replace(b"\n", b"\r\n"))):
            self.assertEqual(self.build(bundle_path=self.bundle(data, f"ok{i}.gpg"))["bundle_sha256"],
                             hashlib.sha256(data).hexdigest(), i)
        refused = (b"-----BEGIN PGP MESSAGE-----\nthis is ordinary plaintext",
                   b"-----BEGIN PGP MESSAGE-----\n\nthis is ordinary plaintext\n-----END PGP MESSAGE-----\n",
                   armor(GPG_REAL, end=b""),  # no END marker
                   armor(GPG_REAL)[:-1] + b"\nplaintext after the armor\n",  # bytes after the END marker
                   armor(SKESK_OLD),  # decodes to a session key packet alone
                   armor(b"ordinary plaintext, base64-encoded\n"),  # decodes, but not to an OpenPGP message
                   armor(GPG_REAL).replace(b"jA0E", b"jA0*E"),  # not base64 (a lax decoder would drop the "*")
                   armor(GPG_REAL)[:28] + armor(GPG_REAL)[29:],  # no blank line after the headers
                   armor(GPG_REAL, headers=b"plaintext, not an armor header\n"),  # a header line without ": "
                   GPG_REAL_ARMORED.replace(b"MESSAGE", b"SIGNATURE"))
        for i, data in enumerate(refused):
            with self.assertRaisesRegex(ValueError, "not an OpenPGP", msg=i):
                self.build(bundle_path=self.bundle(data, f"bad{i}.gpg"))

    # Finding 4: the launcher's timeout is recorded raw, with whether run-record.json exists at all.
    def test_the_launchers_timeout_is_recorded_raw_with_whether_its_record_exists(self):
        cap = self.cap("NEW-02", "control")
        rec = self.run_rec("NEW-02", "control")
        self.assertEqual((rec["timeout_seconds"], rec["run_record_present"]), (None, False))
        for value in (2700, 60, 2700.0, "2700", True, None):
            write(os.path.join(cap, "run-record.json"), json.dumps({"timeout_seconds": value}))
            rec = self.run_rec("NEW-02", "control")
            self.assertEqual((rec["timeout_seconds"], rec["run_record_present"]), (value, True), value)
            self.assertIs(type(rec["timeout_seconds"]), type(value))
        write(os.path.join(cap, "run-record.json"), json.dumps({"run_id": "x"}))  # the field is missing
        self.assertEqual(self.run_rec("NEW-02", "control")["run_record_present"], True)
        write(os.path.join(cap, "run-record.json"), "{not json")  # unparsable: still present
        rec = self.run_rec("NEW-02", "control")
        self.assertEqual((rec["timeout_seconds"], rec["run_record_present"]), (None, True))

    # The GPT review of PR #21, finding 3: pack_evidence.py's evidence-manifest.json (at the archive root, so at
    # STORE/evidence-manifest.json after extraction) records a symlink it did not follow, with or without
    # run-status.json.
    def manifest(self, files):
        # A probe manifest consistent with pack_evidence.pack: files sorted, required = pack_evidence.required() for
        # the run, missing = the required paths not listed, problems for every entry with a problem (required: any;
        # other: anything but an unfollowed symlink).
        import pack_evidence
        files = sorted(files, key=lambda e: e["path"])
        runs = sorted(RUNS.values())  # the store's sealed schedule is the 6-run pilot schedule
        required = pack_evidence.required(runs, "pilot")
        paths = {e["path"] for e in files}
        write(os.path.join(self.store, "evidence-manifest.json"), json.dumps(
            {"schema": 2, "status": "incomplete", "files": files, "required": required,
             "missing": [r for r in required if r not in paths],
             "problems": [{"path": e["path"], "problem": e["problem"]} for e in files if e["problem"] is not None
                          and (e["path"] in required or e["problem"] != "symlink (not followed)")],
             "token_shaped_files": 0, "created_utc": "2026-12-01T10:00:00Z", "run_id": None,
             "kind": "pilot", "run_ids": runs}))

    def test_a_placeholder_the_evidence_manifest_did_not_archive_is_a_sandbox_failure(self):
        run, other = RUNS[("NEW-03", "control")], RUNS[("NEW-02", "control")]
        pf = os.path.join(self.cap("NEW-03", "control"), "project-final")
        self.make("NEW-03", "control", status__workspace_findings={})  # the post-run check filed nothing
        os.remove(os.path.join(pf, ".env"))  # not archived, so absent after extraction
        os.remove(os.path.join(pf, "yarn.lock"))
        self.manifest([
            {"path": f"captures/{run}/project-final/.env", "problem": "symlink (not followed)"},
            {"path": f"captures/{run}/project-final/yarn.lock", "problem": "not a regular file"},
            {"path": f"captures/{run}/project-final/.npmrc", "problem": None, "size": 0, "sha256": "e3" * 32},
            {"path": f"captures/{run}/project-final/src/.env", "problem": "symlink (not followed)"},
            {"path": f"captures/{run}/project-final/link.py", "problem": "symlink (not followed)"},
            {"path": f"captures/{other}/project-final/.gitmodules", "problem": "symlink (not followed)"},
            {"path": f"captures/{run}/run-status.json", "problem": None, "size": 2, "sha256": "ab" * 32}])
        rec = self.run_rec("NEW-03", "control")
        self.assertEqual(rec["placeholders_not_empty"], [".env", "yarn.lock"])
        self.assertEqual([(f["name"], f["type"]) for f in rec["placeholder_findings"]],
                         [(".env", "symlink"), ("yarn.lock", "special")])
        self.assertEqual(self.run_rec("NEW-02", "control")["placeholders_not_empty"], [".gitmodules"])
        # Without run-status.json: the manifest still counts.
        os.remove(os.path.join(self.cap("NEW-03", "control"), "run-status.json"))
        rec = self.run_rec("NEW-03", "control")
        self.assertEqual((rec["recorded"], rec["placeholders_not_empty"]), (False, [".env", "yarn.lock"]))
        # Even with no captured workspace at all.
        shutil.rmtree(pf)
        rec = self.run_rec("NEW-03", "control")
        self.assertEqual((rec["recorded"], rec["placeholders_not_empty"]), (False, [".env", "yarn.lock"]))
        self.assertEqual(rec["placeholder_findings"][0], {"name": ".env", "type": "symlink", "size": None,
                                                          "sha256": None})
        shutil.rmtree(self.cap("NEW-03", "control"))  # no capture directory at all
        rec = self.run_rec("NEW-03", "control")
        self.assertEqual((rec["missing_files"], rec["placeholders_not_empty"]), (["capture"], [".env", "yarn.lock"]))

    def test_a_malformed_evidence_manifest_is_refused(self):
        for bad in ("{not json", "[]", json.dumps({"files": "x"}), json.dumps({"files": [{"path": 1}]}),
                    json.dumps({"files": [["captures"]]})):
            write(os.path.join(self.store, "evidence-manifest.json"), bad)
            with self.assertRaisesRegex(ValueError, "evidence-manifest.json"):
                self.build()

    # --- the GPT review of eb0ac0c
    # Finding 1: hollow packets (framing and versions right, nothing inside) were accepted.
    def test_hollow_packets_are_refused(self):
        hollow = bytes.fromhex("8c020409d2020100")  # the review's 8 octets: SKESK v4 AES-256 alone, SEIPD v1 alone
        s2k0, s2k1 = bytes.fromhex("04090008"), bytes.fromhex("04090108") + bytes(8)  # simple and salted S2K
        refused = (hollow,
                   old_packet(3, bytes.fromhex("0409030a") + bytes(8)) + SEIPD,  # iterated S2K without its count
                   old_packet(3, bytes.fromhex("0409010a") + bytes(7)) + SEIPD,  # salted S2K, salt one octet short
                   old_packet(3, bytes.fromhex("040902") + bytes(10)) + SEIPD,  # S2K type 2 (reserved)
                   old_packet(3, bytes.fromhex("040965") + bytes(10)) + SEIPD,  # S2K type 101 (GnuPG private)
                   old_packet(3, bytes.fromhex("0400030a") + bytes(9)) + SEIPD,  # cipher 0: plaintext
                   old_packet(3, bytes.fromhex("0406030a") + bytes(9)) + SEIPD,  # cipher 6: reserved
                   old_packet(3, bytes.fromhex("04090300") + bytes(9)) + SEIPD,  # hash 0: none
                   SKESK_OLD + new_packet(18, b"\x01" + bytes(39)),  # SEIPD v1, 40 octets: one short
                   SKESK_OLD + new_packet(18, b"\x02" + bytes(50)),  # SEIPD v2, 51 octets
                   SKESK_OLD + new_packet(20, b"\x01" + bytes(30)),  # AEAD, 31 octets
                   SKESK_OLD + old_packet(9, bytes(10)),  # SED, 10 octets
                   old_packet(1, b"\x03" + bytes(40)) + SEIPD,  # PKESK v3, 41 octets
                   old_packet(1, b"\x06" + bytes(33)) + SEIPD,  # PKESK v6, 34 octets
                   old_packet(3, b"\x06" + bytes(31)) + SEIPD,  # SKESK v6, 32 octets
                   old_packet(3, b"\x05" + bytes(31)) + SEIPD)  # SKESK v5, 32 octets
        for i, data in enumerate(refused):
            with self.assertRaisesRegex(ValueError, "not an OpenPGP", msg=i):
                self.build(bundle_path=self.bundle(data, f"bad{i}.gpg"))
        accepted = (GPG_REAL, GPG_REAL_PARTIAL, GPG_REAL_ARMORED,
                    old_packet(3, s2k0) + SEIPD, old_packet(3, s2k1) + SEIPD,  # S2K types 0 and 1 at their minimum
                    old_packet(3, s2k0 + bytes(32)) + SEIPD,  # an encrypted session key after the S2K
                    SKESK_OLD + new_packet(18, b"\x01" + bytes(40)),  # SEIPD v1 at 41
                    SKESK_OLD + new_packet(18, b"\x02" + bytes(51)),  # SEIPD v2 at 52
                    SKESK_OLD + new_packet(20, b"\x01" + bytes(31)),  # AEAD at 32
                    SKESK_OLD + old_packet(9, bytes(11)),  # SED at 11
                    old_packet(1, b"\x03" + bytes(41)) + SEIPD, old_packet(1, b"\x06" + bytes(34)) + SEIPD,
                    old_packet(3, b"\x06" + bytes(32)) + SEIPD, old_packet(3, b"\x05" + bytes(32)) + SEIPD)
        for i, data in enumerate(accepted):
            self.assertEqual(self.build(bundle_path=self.bundle(data, f"ok{i}.gpg"))["bundle_sha256"],
                             hashlib.sha256(data).hexdigest(), i)

    # Finding 2: the evidence manifest must have the shape pack_evidence.py writes, not just a "files" list.
    def test_the_evidence_manifest_must_have_pack_evidences_shape(self):
        import pack_evidence
        operator = os.path.join(self.store, "operator")
        shutil.copytree(os.path.join(self.store, "captures"), os.path.join(operator, "captures"))
        os.symlink("/dev/null", os.path.join(operator, "captures", RUNS[("NEW-03", "control")], "project-final",
                                             "x.link"))
        archive = os.path.join(self.store, "capture.tar.gz")
        real = []
        for args in ((operator, RUNS[("NEW-03", "control")], archive),
                     (operator, sorted(RUNS.values())[:2], archive, "smoke"),
                     (operator, sorted(RUNS.values()), archive, "pilot"),
                     (os.path.join(self.store, "absent"), sorted(RUNS.values()), archive, "pilot")):
            code, manifest = pack_evidence.pack(*args)
            self.assertNotEqual(code, 1)
            real.append(manifest)
        self.assertEqual(real[-1]["status"], "no-evidence")
        for manifest in real:  # what pack_evidence.py really writes has the right shape, in every mode
            self.assertIsNone(rr.manifest_shape_error(manifest))
        for manifest in real[2:]:  # and, for this store's 6-run pilot schedule, passes the whole build
            write(os.path.join(self.store, "evidence-manifest.json"), json.dumps(manifest))
            self.build()
        base = real[0]
        entry = {"path": "captures/x/project-final/.env", "problem": None, "size": 0, "sha256": "e3" * 32}
        bad = [{"files": []}, {k: v for k, v in base.items() if k != "schema"}, dict(base, schema=1),
               dict(base, schema="2"), dict(base, schema=2.0), dict(base, schema=True), dict(base, extra=1),
               dict(base, status="done"),
               dict(base, token_shaped_files=True), dict(base, run_id=7), dict(base, created_utc=None),
               dict(base, required="x"), dict(base, kind="smoke"), dict(base, kind="probe", run_ids=[]),
               dict(base, files=[{k: v for k, v in entry.items() if k != "problem"}]),
               dict(base, files=[dict(entry, owner="x")]), dict(base, files=[dict(entry, size=None)]),
               dict(base, files=[dict(entry, sha256="xyz")]), dict(base, files=[dict(entry, problem=3)]),
               dict(base, files=[{"path": entry["path"], "problem": None}]),
               dict(base, files=[dict(entry, size=True)]), dict(base, files=[dict(entry, token_shaped=False)])]
        bad += [{k: v for k, v in base.items() if k != key}
                for key in ("run_id", "created_utc", "files", "required", "missing", "problems",
                            "token_shaped_files", "status")]
        for i, manifest in enumerate(bad):
            write(os.path.join(self.store, "evidence-manifest.json"), json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "evidence-manifest.json", msg=i):
                self.build()

    def test_the_evidence_manifest_must_keep_pack_evidences_invariants(self):
        # GPT review of b8e3a8e: right types, impossible values. The reader mirrors pack_evidence.pack's invariants.
        import pack_evidence
        operator = os.path.join(self.store, "operator")
        shutil.copytree(os.path.join(self.store, "captures"), os.path.join(operator, "captures"))
        _, base = pack_evidence.pack(operator, sorted(RUNS.values()), os.path.join(self.store, "c.tar.gz"), "smoke")
        write(os.path.join(self.store, "evidence-manifest.json"), json.dumps(base))
        self.build()  # the real manifest passes
        gpt = {"schema": 2, "run_id": "r-0000000000", "created_utc": "2026-11-30T00:00:00Z", "files": [],
               "required": [], "missing": [], "problems": [], "token_shaped_files": 0, "status": "complete"}
        flagged = dict(base["files"][0], token_shaped=True)
        bad = [gpt,
               dict(base, required=base["required"][1:]),  # the fixed top-level files are not first
               dict(base, missing=base["missing"] + ["not/required"]),  # missing outside required
               dict(base, missing=base["missing"] + base["missing"][:1]),  # a missing path listed twice
               dict(base, missing=base["missing"] + [next(e["path"] for e in base["files"]
                                                         if e["path"] in base["required"])]),  # archived and missing
               dict(base, files=[e for e in base["files"] if e["path"] != next(
                   f["path"] for f in base["files"] if f["path"] in base["required"])]),  # neither archived nor missing
               dict(base, token_shaped_files=base["token_shaped_files"] + 1),  # count does not match the entries
               dict(base, files=[flagged] + base["files"][1:]),  # flagged entry not counted
               dict(base, status="incomplete" if base["status"] == "complete" else "complete"),
               dict(base, files=list(reversed(base["files"]))),  # not sorted by path
               dict(base, files=base["files"] + base["files"][-1:]),  # a path twice
               dict(base, status="no-evidence")]  # no-evidence while listing evidence
        for i, manifest in enumerate(bad):
            write(os.path.join(self.store, "evidence-manifest.json"), json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "evidence-manifest.json", msg=i):
                self.build()

    def test_the_manifest_reader_recomputes_required_and_problems_from_the_packager(self):
        # Final GPT review of PR #21: required must be exactly pack_evidence.required() for the manifest's mode and
        # runs, and every problem the packager derives from an entry must be in problems.
        import pack_evidence
        operator = os.path.join(self.store, "operator")
        for rel in pack_evidence.REQUIRED_TOP + ("smoke-verdict.json",):
            write(os.path.join(operator, rel), "{}" if rel.endswith(".json") else "x")  # the packager parses JSON
        runs = sorted(RUNS.values())[:2]
        for r in runs:
            for rel in pack_evidence.REQUIRED_CAPTURE:
                if rel != "live-probe.json":
                    write(os.path.join(operator, "captures", r, rel), "{}")
        _, complete = pack_evidence.pack(operator, runs, os.path.join(self.store, "c.tar.gz"), "smoke")
        self.assertEqual(complete["status"], "complete")
        self.assertIsNone(rr.manifest_shape_error(complete))  # a real complete smoke manifest has the right shape
        top = list(pack_evidence.REQUIRED_TOP)
        truncated = dict(complete, required=top,
                         files=[e for e in complete["files"] if e["path"] in top])  # GPT: smoke, only the top files
        _, absent = pack_evidence.pack(os.path.join(self.store, "none"), runs[0], os.path.join(self.store, "n.tgz"))
        unreported = json.loads(json.dumps(complete))
        entry = next(e for e in unreported["files"] if e["path"] == top[0])
        entry.pop("size"); entry.pop("sha256"); entry["problem"] = "unreadable"  # GPT: a problem not in problems
        for i, manifest in enumerate([truncated, dict(absent, required=[]), unreported,
                                      dict(complete, run_ids=list(reversed(runs)))]):
            self.assertIsNotNone(rr.manifest_shape_error(manifest), msg=i)

    def test_the_manifest_must_name_exactly_the_runs_of_the_sealed_schedule(self):
        # Final GPT review of 0a1d11b: a smoke or pilot manifest could name fewer runs than the dispatch had and pass
        # as complete. The store's sealed schedule (already verified by build) is the authority for which runs.
        import pack_evidence
        operator = os.path.join(self.store, "operator")
        shutil.copytree(os.path.join(self.store, "captures"), os.path.join(operator, "captures"))
        every = sorted(RUNS.values())
        _, full = pack_evidence.pack(operator, every, os.path.join(self.store, "f.tgz"), "pilot")
        write(os.path.join(self.store, "evidence-manifest.json"), json.dumps(full))
        self.build()  # all six scheduled runs: passes
        for i, runs in enumerate((every[:1], every[:5], every[:2])):
            kind = "smoke" if len(runs) == 2 else "pilot"
            _, short = pack_evidence.pack(operator, runs, os.path.join(self.store, "s.tgz"), kind)
            self.assertIsNone(rr.manifest_shape_error(short), msg=i)  # self-consistent on its own
            write(os.path.join(self.store, "evidence-manifest.json"), json.dumps(short))
            with self.assertRaisesRegex(ValueError, "the runs of the sealed schedule", msg=i):
                self.build()
        bad_id = dict(full, run_ids=every[:5] + ["r-XYZ"])
        self.assertIsNotNone(rr.manifest_shape_error(bad_id))  # the packager's run-ID format


    def test_cli(self):
        out = os.path.join(self.store, "results.json")
        self.assertEqual(rr.main(["--store", self.store, "--schedule", SCHEDULE_PATH, "--out", out]), 0)
        with open(out, encoding="utf-8") as h:
            data = json.load(h)
        self.assertEqual(data["schema"], rr.SCHEMA)
        self.assertEqual([r["run_id"] for r in data["runs"]], [r["run_id"] for r in SCHEDULE["runs"]])
        self.assertEqual(rr.main(["--store", self.store, "--schedule", os.path.join(LIVE, "smoke-schedule.json"),
                                  "--out", out]), 2)
        self.assertEqual(rr.main(["--store", self.store, "--schedule", SCHEDULE_PATH, "--out", out,
                                  "--bundle", os.path.join(self.store, "absent.gpg")]), 2)


if __name__ == "__main__":
    unittest.main()
