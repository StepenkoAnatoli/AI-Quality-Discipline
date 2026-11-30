#!/usr/bin/env python3
"""Per-run results record for Phase 3.3 (STAGE0-PLAN.md H1 and H6; STAGE0-SOLO.md D3). Offline, no model, no network.

    python3 -I results_record.py --store OPERATOR_STORE --schedule SCHEDULE.json --out results.json \
        [--bundle BUNDLE.tar.gz.gpg]

Schema v2 (2026-11-30, STAGE1-RECORD.md amendment A1) adds `timeout_seconds`, `run_record_present` and
`placeholder_findings` per run and `runner_image` per dispatch; every v1 field is unchanged. Schema v3 (2026-11-30,
amendment A2, harness item H2) adds `validity_mode` per recorded run and reads `scope_violation` through
run_status.scope_outcome; every v2 field keeps its name and meaning. The fixes from the GPT
review of 6440345..8a6c92a (findings 1 to 4, STAGE1-RECORD.md §7 A1.7), from the GPT review of PR #21 (findings
1 to 3, §7 A1.8) and from the GPT review of eb0ac0c (findings 1 and 2, §7 A1.9) are described below where they
apply.

One record file per store, that is per dispatch: one sealed schedule, one encrypted bundle. --schedule must be
byte-identical to STORE/sealed/schedule.json, or the tool refuses (a wrong schedule would otherwise record every run
as missing).

Reads only the harness's own per-run records under STORE/captures/<run>/ (run-status.json, export-checks.json,
run-record.json), for the placeholder size check STORE/captures/<run>/project-final/<name>, and pack_evidence.py's
STORE/evidence-manifest.json (the archive root, after extraction) when the store has one. Writes one
machine-readable record per scheduled run: validity with the harness's invalid reasons, arm, invocation (`invoked` = a Skill call was issued;
`loaded` = the skill text reached the session, PILOT-G1-AUDIT.md A1), tokens, duration and workspace findings.
Never code, diffs, transcripts or file contents: names, counts, booleans, ids and the harness's reason strings.
The file holds treatment results: under STAGE0-SOLO.md §2.5 it is produced only at analysis time. The console shows
counts only.

A run aborted before its export was analysed (for example at the auth check) still has run-status.json: its verdict
and reasons are kept, with export-checks.json listed in `missing_files` and the export fields null. A run with no
run-status.json is `recorded: false`; no verdict is guessed. Its placeholders are still checked: directly in its
captured workspace (project-final) if that exists, and through the evidence manifest. When either was there to
check, the entry carries `placeholders_not_empty` and `placeholder_findings` (review finding 2; PR #21 review finding
3): stage1_record.py treats a non-empty list there as a sandbox failure.

H1, unexpected files as an outcome:
  * the 17 known sandbox placeholders (the same names as check_smoke.PLACEHOLDERS) are excluded only when captured
    as regular files of exactly 0 bytes;
  * a placeholder name that is not such a file stays in `unexpected_files` and is also listed in
    `placeholders_not_empty`. Four sources are read, because manifest.verify files a symlink under "symlink" and a
    FIFO or device under "special", never under "unexpected", and run_status.py drops empty finding lists, so an
    empty `workspace_findings` cannot mean "checked and clean":
      - a placeholder name in the findings' "unexpected" list that is not a zero-byte regular file in the capture
        (absent counts as not such a file);
      - a placeholder name in the findings' "symlink" or "special" list, on that finding alone (review finding 1):
        pack_evidence.py archives regular files only, so after extraction such a placeholder is absent from the
        capture and a direct check would see nothing;
      - a placeholder present in the captured workspace that is not a zero-byte regular file (lstat, never
        followed); one absent from the capture, the findings and the evidence manifest is not listed;
      - a placeholder that STORE/evidence-manifest.json records with a problem (entry path
        captures/<run>/project-final/<name>, problem not null): pack_evidence.py did not archive it cleanly. This
        holds with or without run-status.json (PR #21 review, finding 3). A store without a manifest adds nothing;
        a manifest that cannot be read, or does not have exactly the shape pack_evidence.py writes (schema 2, its
        top-level keys and each entry's fields; manifest_shape_error), is refused (eb0ac0c review, finding 2);
  * every other unexpected file is listed by name;
  * for each placeholder that is not such a file, `placeholder_findings` keeps its type, size and SHA-256, never its
    content (owner decision 7, G3-GAP-CHECK.md §6: a non-empty placeholder is a sandbox failure, reviewed by hand).
    The type comes from the capture (file, symlink, directory, special); when the file is absent from the capture it
    is the findings' kind ("symlink" or "special") if the post-run check filed it there, else the manifest's
    ("symlink" for "symlink (not followed)", "special" for "not a regular file", "not_archived" for any other
    problem), else "missing".

D3, tokens: `total_prompt_tokens` = input + cache_read + cache_write from the session's final usage record, the prompt
tokens processed whatever the cache state. It is null when any part is missing, never a partial sum, and
`tokens_missing_reason` says why (a timed-out session has no final usage record).

H6, retention (partial): `bundle_sha256` is computed from the encrypted bundle file given, and `schedule_sha256` from
the schedule's bytes. The bundle file is checked for the structure of an encrypted OpenPGP message (review finding
3; PR #21 review, findings 1 and 2; eb0ac0c review, finding 1): its name ends in .gpg, and openpgp_encrypted_message
checks its framing (every packet header walked, the lengths consuming the file exactly), its packet order (one or
more session key packets, tag 1 or 3, then one encrypted-data packet, tag 9, 18 or 20, ending the file), the
versions, and structural minimums for what gpg writes (bundle_sha256 lists them); an armored file must decode
strictly to bytes that pass the same check (_dearmor). A gzip or tar archive is refused with its own message. This
guards against recording the hash of the wrong file, such as the decrypted archive; it is not cryptographic proof
that the file is encrypted. That proof is made where the bundle is made: the workflow's "Package and encrypt the
evidence" step (.github/workflows/phase3-cc-smoke.yml) decrypts the bundle right after encrypting it and compares
the result with the archive (gpg -d ... | cmp). `runner_image` is the GitHub-hosted runner image
(ImageOS, ImageVersion) when the environment provides it, null otherwise: a hosted image cannot be pinned by digest,
so it is recorded per dispatch (FREEZE-RECORD.md, live agent sandbox). Scores are joined by stage1_inputs.py.

Timeout: `timeout_seconds` is the launcher's run-record.json value, recorded raw (null when the file is absent,
unreadable or lacks the field), and `run_record_present` is true when run-record.json exists at all, even unreadable
(review finding 4). The Stage 1 path refuses any run whose timeout is not exactly the integer 2700 (stage1_record.py),
so a malformed value such as 2700.0, "2700" or true is refused, never turned into null; null passes only for an
invalid launcher-stopped run whose run-record.json is absent.

Scope violation (H2): `validity_mode` is run-status.json's own field, null when absent (the Phase 3.2 rules, every
record made before H2). Without it, `scope_violation` is true when the harness's reasons include "immutable files
changed or missing" (run_status.py), as in schema v2. Under "aqd-phase-3.3-scope-outcome-v1" a run whose only problem
is a scope violation is VALID with run-status.json's `scope_violation` true, and the reason is in its
`outcome_reasons`, not in `invalid_reasons`: `scope_violation` is then read from that field, through
run_status.scope_outcome, the function the harness's consumers share. A run-status.json that contradicts its mode
(for example valid with the scope reason among its invalid reasons, or a scope_violation that is not a boolean) is
refused: no results record is written.

This is a record, not a verdict: exit 0 when written, 2 when refused.
"""
import argparse
import base64
import hashlib
import io
import json
import os
import re
import stat
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I keeps this directory off the path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "phase-3.2", "harness"))
import pack_evidence  # noqa: E402  (the evidence manifest is checked against its writer, not a copy of it)
import run_status  # noqa: E402  (run-status.json is read with its writer's own validity-mode check)

SCHEMA = "aqd-phase-3.3-run-results-v3"
PLACEHOLDERS = frozenset((
    ".env", ".env.development", ".env.development.local", ".env.local", ".env.production", ".env.production.local",
    ".env.test", ".env.test.local", ".gitmodules", ".npmrc", ".yarnrc", ".yarnrc.yml", "bunfig.toml",
    "package-lock.json", "package.json", "pnpm-lock.yaml", "yarn.lock"))
SCOPE_REASON = "immutable files changed or missing"  # run_status.py
RUNNER_IMAGE_VALUE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _load(path):
    try:
        with open(path, encoding="utf-8") as h:
            data = json.load(h)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def split_unexpected(cap, names):
    """Returns (unexpected files with zero-byte placeholders removed, excluded placeholders, bad placeholders)."""
    kept, excluded, bad = [], [], []
    for name in sorted(set(names)):
        if name in PLACEHOLDERS:
            try:
                st = os.lstat(os.path.join(cap, "project-final", name))
                empty_file = stat.S_ISREG(st.st_mode) and st.st_size == 0  # lstat: a symlink is never "empty"
            except OSError:
                empty_file = False
            if empty_file:
                excluded.append(name)
                continue
            bad.append(name)
        kept.append(name)
    return kept, excluded, bad


def placeholder_finding(cap, name, reported=None):
    """Type, size and SHA-256 of a placeholder that is not a zero-byte regular file. Never its content.

    `reported` is the post-run check's kind for the name ("symlink" or "special"), if any. pack_evidence.py archives
    regular files only, so a placeholder filed as a symlink or a special file is absent from the decrypted capture;
    its type then comes from that finding instead of "missing"."""
    path = os.path.join(cap, "project-final", name)
    out = {"name": name, "type": reported or "missing", "size": None, "sha256": None}
    try:
        st = os.lstat(path)
    except OSError:
        return out
    if stat.S_ISLNK(st.st_mode):
        out["type"] = "symlink"  # never followed
    elif stat.S_ISREG(st.st_mode):
        out.update(type="file", size=st.st_size)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as h:
                digest = hashlib.sha256()
                for chunk in iter(lambda: h.read(1 << 20), b""):
                    digest.update(chunk)
            out["sha256"] = digest.hexdigest()
        except OSError:
            pass
    elif stat.S_ISDIR(st.st_mode):
        out["type"] = "directory"
    else:
        out["type"] = "special"
    return out


def total_prompt_tokens(tokens):
    parts = [_int((tokens or {}).get(k)) for k in ("input", "cache_read", "cache_write")]
    return None if any(p is None for p in parts) else sum(parts)


def total_tokens(tokens):
    """total prompt tokens + output tokens (the D3 token-volume measure); null when any part is missing."""
    prompt, output = total_prompt_tokens(tokens), _int((tokens or {}).get("output"))
    return None if prompt is None or output is None else prompt + output


def tokens_missing_reason(status, tokens):
    """None when the D3 total (prompt and output) is complete; otherwise why not. A timed-out session has no final
    usage record. Review 2026-11-26, finding 3: output tokens missing used to leave this null."""
    if total_tokens(tokens) is not None:
        return None
    if status.get("timed_out") is True:
        return "timed_out"
    return "no usage record" if not tokens else "incomplete usage record"


def placeholders_in_capture(cap, skip=()):
    """The placeholders present in the captured workspace that are not zero-byte regular files (lstat, never
    followed). A placeholder absent from the capture is not listed: nothing was written through it."""
    bad = []
    for name in sorted(PLACEHOLDERS - set(skip)):
        try:
            st = os.lstat(os.path.join(cap, "project-final", name))
        except OSError:
            continue
        if not (stat.S_ISREG(st.st_mode) and st.st_size == 0):
            bad.append(name)
    return bad


def _finding_names(findings, kind):
    value = findings.get(kind)
    return [str(n) for n in value] if isinstance(value, list) else []


RUN_ID = re.compile(r"^r-[0-9a-f]{10}$")  # as pack_evidence.main and the schedule write it
MANIFEST = "evidence-manifest.json"  # pack_evidence.py writes it at the archive root: STORE/ after extraction
MANIFEST_KINDS = {"symlink (not followed)": "symlink", "not a regular file": "special"}  # pack_evidence.py problems


MANIFEST_KEYS = frozenset({"schema", "run_id", "created_utc", "files", "required", "missing", "problems",
                           "token_shaped_files", "status"})  # pack_evidence.pack, always written
MANIFEST_STATUS = ("complete", "incomplete", "no-evidence", "exposure-suspected")
ENTRY_KEYS = frozenset({"path", "problem", "size", "sha256", "token_shaped"})


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def manifest_shape_error(data):
    """Why `data` is not an evidence manifest as pack_evidence.pack writes it, or None. Fail closed:
      * an object with schema 2 (the integer) and exactly the keys pack_evidence.py writes: run_id (a string or
        null), created_utc (a string), files, required, missing and problems (lists), token_shaped_files (a count),
        status (complete, incomplete, no-evidence or exposure-suspected); optionally note (a string, for
        no-evidence), and kind (smoke or pilot) together with run_ids (a list of strings);
      * each files entry an object with path (a string) and problem (null or a string), optionally size (a count)
        and sha256 (64 lowercase hex) together, and token_shaped (true); size and sha256 always when problem is
        null (the entry was archived)."""
    if not isinstance(data, dict):
        return "not an object"
    keys = set(data)
    if MANIFEST_KEYS - keys:
        return f"missing {sorted(MANIFEST_KEYS - keys)}"
    if keys - MANIFEST_KEYS - {"note", "kind", "run_ids"}:
        return f"unknown keys {sorted(keys - MANIFEST_KEYS - {'note', 'kind', 'run_ids'})}"
    if type(data["schema"]) is not int or data["schema"] != 2:  # not 2.0, "2" or true
        return "schema is not 2"
    if not (data["run_id"] is None or isinstance(data["run_id"], str)) or not isinstance(data["created_utc"], str) \
            or not all(isinstance(data[k], list) for k in ("files", "required", "missing", "problems")) \
            or not _count(data["token_shaped_files"]) or data["status"] not in MANIFEST_STATUS \
            or not isinstance(data.get("note", ""), str):
        return "a top-level field has the wrong type or value"
    if ("kind" in data) != ("run_ids" in data) or ("kind" in data and (
            data["kind"] not in ("smoke", "pilot") or not isinstance(data["run_ids"], list)
            or not all(isinstance(r, str) for r in data["run_ids"]))):
        return "kind and run_ids"
    for entry in data["files"]:
        if not isinstance(entry, dict) or not {"path", "problem"} <= set(entry) or set(entry) - ENTRY_KEYS:
            return "a files entry lacks path or problem, or has unknown keys"
        archived = "size" in entry or "sha256" in entry
        if not isinstance(entry["path"], str) or not (entry["problem"] is None or isinstance(entry["problem"], str)) \
                or entry.get("token_shaped", True) is not True \
                or (entry["problem"] is None and not archived) \
                or (archived and not (_count(entry.get("size")) and isinstance(entry.get("sha256"), str)
                                      and re.match(r"^[0-9a-f]{64}$", entry["sha256"]))):
            return "a files entry has the wrong types"
    # pack_evidence.pack's invariants (GPT review of b8e3a8e): right types are not enough, the values must be ones the
    # packager can write. This catches corruption and packaging bugs; a forged manifest inside a forged bundle is
    # outside what any reader-side check can stop (the bundle's integrity rests on the workflow, STAGE1-RECORD.md A1.5).
    paths = [e["path"] for e in data["files"]]
    if paths != sorted(set(paths)):
        return "files are not sorted by path, or a path appears twice"
    # required is recomputed with the packager's own function for this manifest's mode and runs (final GPT review of
    # PR #21): a probe names its run in run_id; smoke and pilot name theirs in run_ids.
    kind = data.get("kind", "probe")
    runs = data["run_ids"] if "kind" in data else [data["run_id"]]
    if kind == "probe" and not isinstance(data["run_id"], str) or kind != "probe" and data["run_id"] is not None \
            or not runs or len(runs) != len(set(runs)) \
            or not all(isinstance(r, str) and RUN_ID.match(r) for r in runs):  # the packager's own run-ID format
        return "run_id or run_ids does not fit the manifest's kind"
    if data["required"] != pack_evidence.required(runs, kind):
        return "required is not what pack_evidence.required() gives for this manifest's kind and runs"
    if data["status"] == "no-evidence":
        if paths or data["missing"] or data["problems"] or data["token_shaped_files"]:
            return "a no-evidence manifest lists evidence"
        return None
    required, missing = data["required"], data["missing"]
    if not all(isinstance(r, str) for r in required + missing):
        return "required or missing holds a non-string"
    archived = set(paths)
    if missing != [r for r in required if r not in archived]:  # exactly how pack_evidence.pack builds it
        return "missing is not exactly the required paths that were not archived, in order"
    # Every problem the packager derives from an entry must be in problems: any problem of a required file, and any
    # problem other than an unfollowed symlink of another file. problems may hold more (walk errors and malformed
    # required files, which the entries do not show), so this is containment, not equality.
    reported = {(p.get("path"), p.get("problem")) for p in data["problems"] if isinstance(p, dict)}
    req = set(required)
    for e in data["files"]:
        if e["problem"] is not None and (e["path"] in req or e["problem"] != pack_evidence.SYMLINK) \
                and (e["path"], e["problem"]) not in reported:
            return f"the problem of {e['path']} is not in problems"
    if data["token_shaped_files"] != sum(1 for e in data["files"] if e.get("token_shaped")):
        return "token_shaped_files does not match the entries"
    expected = "exposure-suspected" if data["token_shaped_files"] else \
        "incomplete" if missing or data["problems"] else "complete"
    if data["status"] != expected:
        return f"status {data['status']!r} does not follow from the manifest (expected {expected!r})"
    return None


def packed_placeholders(store, scheduled_runs=None):
    """{run_id: {placeholder: kind}} for each placeholder that pack_evidence.py recorded with a problem in
    STORE/evidence-manifest.json (entry path captures/<run>/project-final/<name>, problem not null), so it was not
    archived cleanly: "symlink (not followed)" gives "symlink", "not a regular file" gives "special", any other problem
    "not_archived". {} when the store has no manifest (a store that was never packaged); a manifest that cannot be read
    or does not have the shape pack_evidence.py writes (manifest_shape_error) is refused (the GPT review of PR #21,
    finding 3; the GPT review of eb0ac0c, finding 2)."""
    path = os.path.join(store, MANIFEST)
    if not os.path.lexists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as h:
            data = json.load(h)
    except (OSError, ValueError):
        raise ValueError(f"{MANIFEST} in the store is unreadable or malformed")
    problem = manifest_shape_error(data)
    if problem:
        raise ValueError(f"{MANIFEST} in the store is not what pack_evidence.py writes: {problem}")
    # Completeness (final GPT review of 0a1d11b): the manifest must name exactly the runs of the store's sealed schedule,
    # which build() has already verified. A manifest for fewer runs is self-consistent but describes less than the
    # dispatch did. The schedule, not a table of run counts, is the authority (Stage 1 dispatch sizes are H4's to set).
    if scheduled_runs is not None:
        named = data["run_ids"] if "kind" in data else [data["run_id"]]
        if sorted(named) != sorted(scheduled_runs):
            raise ValueError(f"{MANIFEST} in the store does not name exactly the runs of the sealed schedule")
    out = {}
    for entry in data["files"]:
        parts = entry["path"].split("/")
        if len(parts) == 4 and parts[0] == "captures" and parts[2] == "project-final" and parts[3] in PLACEHOLDERS \
                and entry.get("problem") is not None:
            out.setdefault(parts[1], {})[parts[3]] = MANIFEST_KINDS.get(str(entry["problem"]), "not_archived")
    return out


def _unrecorded_placeholders(rec, cap, packed):
    """Decision 7 without run-status.json: the captured placeholders (checked directly) and those the evidence
    manifest did not archive. The fields are set only when there was something to check."""
    bad = set(packed)
    if os.path.isdir(os.path.join(cap, "project-final")):
        bad.update(placeholders_in_capture(cap))
    elif not packed:
        return
    rec.update(placeholders_not_empty=sorted(bad),
               placeholder_findings=[placeholder_finding(cap, n, packed.get(n)) for n in sorted(bad)])


def record_run(cap, run_id, task, group, packed=None):
    """One run's record. `packed`: {placeholder: kind} from the evidence manifest (packed_placeholders)."""
    packed = packed or {}
    rec = {"run_id": run_id, "task": task, "group": group}
    if not os.path.isdir(cap):
        rec.update(recorded=False, missing_files=["capture"])
        _unrecorded_placeholders(rec, cap, packed)
        return rec
    status = _load(os.path.join(cap, "run-status.json"))
    checks = _load(os.path.join(cap, "export-checks.json"))
    missing = [name for name, data in (("run-status.json", status), ("export-checks.json", checks)) if data is None]
    rec["missing_files"] = missing
    if status is None:
        # Without run-status.json there is no verdict at all; nothing is guessed. The captured placeholders are still
        # checked (the GPT review of 6440345..8a6c92a, finding 2): decision 7 must not wait for a verdict file.
        # The evidence manifest counts too (the GPT review of PR #21, finding 3).
        rec["recorded"] = False
        _unrecorded_placeholders(rec, cap, packed)
        return rec
    checks = checks or {}
    reasons = [str(r) for r in (status.get("invalid_reasons") or [])]
    scope = SCOPE_REASON in reasons
    if "validity_mode" in status or "scope_violation" in status or "outcome_reasons" in status:
        try:  # H2: read under the record's own mode, never inferred
            _, scope = run_status.scope_outcome(status)
        except ValueError as exc:
            raise ValueError(f"{run_id}: {exc}")
    findings = status.get("workspace_findings") if isinstance(status.get("workspace_findings"), dict) else {}
    unexpected, excluded, bad = split_unexpected(cap, _finding_names(findings, "unexpected"))
    # Decision 7 must not depend on how the post-run check filed a placeholder: manifest.verify files a symlink under
    # "symlink" and a FIFO or device under "special", never under "unexpected". pack_evidence.py archives regular
    # files only, so such a placeholder is ABSENT from the decrypted capture: a placeholder name the post-run check
    # filed under "symlink" or "special" is a sandbox failure on that finding alone (the GPT review of
    # 6440345..8a6c92a, finding 1).
    # pack_evidence.py's manifest records the same placeholders when it does not archive them (the GPT review of
    # PR #21, finding 3).
    reported = {}
    for kind in ("symlink", "special"):
        for name in _finding_names(findings, kind):
            if name in PLACEHOLDERS:
                reported.setdefault(name, kind)
    for name, kind in packed.items():
        reported.setdefault(name, kind)
    for name in sorted(reported):
        if name in excluded:
            excluded.remove(name)
        if name not in bad:
            bad.append(name)
        if name not in unexpected:
            unexpected.append(name)
    # run_status.py drops empty lists, so {} cannot tell "checked and clean" from "never checked". Every placeholder
    # in the captured workspace is therefore also checked directly; anything there that is not a zero-byte regular
    # file is a sandbox failure.
    for name in placeholders_in_capture(cap, skip=bad):
        bad.append(name)
        if name not in unexpected:
            unexpected.append(name)
    bad.sort()
    unexpected.sort()
    tokens = status.get("tokens") if isinstance(status.get("tokens"), dict) else {}
    # The launcher's record; absent if it stopped early. Its timeout is kept raw, so the resolver's exact-int check
    # refuses a malformed value, and `run_record_present` says whether the file exists at all (even unreadable): only
    # its absence lets a null timeout through (the GPT review of 6440345..8a6c92a, finding 4).
    run_record = os.path.join(cap, "run-record.json")
    launch = _load(run_record) or {}
    tool_counts = checks.get("tool_counts") if isinstance(checks.get("tool_counts"), dict) else {}
    duration = status.get("duration_seconds")
    rec.update(
        recorded=True,
        valid=status.get("valid") is True,
        invalid_reasons=reasons,
        validity_mode=status.get("validity_mode"),
        scope_violation=scope,
        model_ok=status.get("model_ok") is True,
        timed_out=status.get("timed_out") is True,
        activation=status.get("activation"),
        arm_matches=checks.get("group") == group if checks else None,
        invoked=checks.get("invoked") is True if checks else None,  # a Skill CALL was issued (PILOT-G1-AUDIT.md A1)
        loaded=checks.get("skill_text_loaded") is True if checks else None,  # the skill text reached the session
        tool_calls=sum(v for v in (_int(x) for x in tool_counts.values()) if v is not None) if checks else None,
        tool_counts={str(k): v for k, v in tool_counts.items() if _int(v) is not None},
        tokens={k: _int(tokens.get(k)) for k in ("input", "output", "cache_read", "cache_write")},
        total_prompt_tokens=total_prompt_tokens(tokens),
        total_tokens=total_tokens(tokens),
        tokens_missing_reason=tokens_missing_reason(status, tokens),
        duration_seconds=duration if isinstance(duration, (int, float)) and not isinstance(duration, bool) else None,
        unexpected_files=unexpected,
        unexpected_file_count=len(unexpected),
        placeholders_excluded=len(excluded),
        placeholders_not_empty=bad,
        placeholder_findings=[placeholder_finding(cap, name, reported.get(name)) for name in bad],
        timeout_seconds=launch.get("timeout_seconds"),
        run_record_present=os.path.lexists(run_record),
        symlink_findings=len(_finding_names(findings, "symlink")),
        special_findings=len(_finding_names(findings, "special")))
    return rec


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


ESK_VERSIONS = {1: (3, 6), 3: (4, 5, 6)}  # Public-Key / Symmetric-Key Encrypted Session Key (RFC 4880, RFC 9580)
DATA_VERSIONS = {9: None, 18: (1, 2), 20: (1,)}  # SED (no version octet), SEIPD, AEAD Encrypted Data
# Structural minimums (the GPT review of eb0ac0c, finding 1): a packet with the right framing and version but too
# short to hold what gpg puts in it is refused. Not a full parser, and not proof of encryption.
SYMMETRIC_CIPHERS = frozenset({1, 2, 3, 4, 7, 8, 9, 10, 11, 12, 13})  # RFC 4880 §9.2 (RFC 5581 Camellia); never 0
S2K_HASHES = frozenset({1, 2, 3, 8, 9, 10, 11, 12, 14})  # RFC 4880 §9.4, RFC 9580 SHA3
S2K_OCTETS = {0: 2, 1: 10, 3: 11}  # RFC 4880 §3.7.1: type + hash; + 8-octet salt; + count octet
ESK_MIN = {(1, 3): 42,  # version, 8-octet key ID, algorithm, an encrypted session key of at least 32 octets
           (1, 6): 35,  # version, key-version length octet, algorithm, an encrypted session key of at least 32
           (3, 5): 33,  # version, cipher, AEAD algorithm, a 2-octet S2K, a 12-octet IV, a 16-octet tag at least
           (3, 6): 33}
DATA_MIN = {(18, 1): 41,  # version, a 16-octet block (AES) + 2 repeated octets, the 22-octet MDC packet
            (18, 2): 52,  # version, cipher, AEAD algorithm, chunk size, 32-octet salt, 16-octet final tag
            (20, 1): 32,  # version, cipher, AEAD algorithm, chunk size, a 12-octet IV, 16-octet final tag at least
            (9, None): 11}  # an 8-octet block + 2 repeated octets, and at least one octet of data
ARMOR_BEGIN, ARMOR_END = b"-----BEGIN PGP MESSAGE-----", b"-----END PGP MESSAGE-----"


def _octets(handle, n):
    data = handle.read(n)
    if len(data) != n:
        raise ValueError("truncated")
    return data


def _skip(handle, n, size):
    start = handle.tell()
    if start + n > size:
        raise ValueError("truncated")
    handle.seek(start + n)


def _packet(handle, size):
    """Reads one packet header at the handle's position and skips its body. Returns (tag, the body's first octets
    (up to 16, from its first chunk), body length). Raises ValueError for a truncated packet, an indeterminate
    length, or partial lengths on a packet that may not use them (RFC 4880 §4.2)."""
    ctb = _octets(handle, 1)[0]
    if not ctb & 0x80:
        raise ValueError("not a packet header")
    lengths, body_start = [], None
    if ctb & 0x40:  # new format: tag in bits 5-0
        tag = ctb & 0x3F
        while True:
            first = _octets(handle, 1)[0]
            if first < 192:
                length, final = first, True
            elif first < 224:
                length, final = ((first - 192) << 8) + _octets(handle, 1)[0] + 192, True
            elif first == 255:
                length, final = int.from_bytes(_octets(handle, 4), "big"), True
            else:
                # A partial body length: only for data packets, the first one at least 512 octets (§4.2.2.4).
                length, final = 1 << (first & 0x1F), False
                if tag not in DATA_VERSIONS or (not lengths and length < 512):
                    raise ValueError("partial body length")
            if body_start is None:
                body_start = handle.tell()
            lengths.append(length)
            _skip(handle, length, size)
            if final:
                break
    else:  # old format: tag in bits 5-2, length type in bits 1-0
        tag, length_type = (ctb >> 2) & 0x0F, ctb & 0x03
        if length_type == 3:
            raise ValueError("indeterminate length")
        lengths.append(int.from_bytes(_octets(handle, 1 << length_type), "big"))
        body_start = handle.tell()
        _skip(handle, lengths[0], size)
    end = handle.tell()
    handle.seek(body_start)
    head = _octets(handle, min(16, lengths[0]))
    handle.seek(end)
    return tag, head, sum(lengths)


def _esk_ok(tag, head, length):
    """A session key packet of a known version, long enough for its fields. SKESK v4 (what gpg --symmetric writes):
    a known cipher, then a complete S2K specifier of type 0, 1 or 3 with a known hash; an encrypted session key may
    follow. Other versions: ESK_MIN octets at least."""
    if not head or head[0] not in ESK_VERSIONS[tag]:
        return False
    if (tag, head[0]) != (3, 4):
        return length >= ESK_MIN[(tag, head[0])]
    if length < 4 or head[1] not in SYMMETRIC_CIPHERS or head[2] not in S2K_OCTETS or head[3] not in S2K_HASHES:
        return False
    return length >= 2 + S2K_OCTETS[head[2]]


def _data_ok(tag, head, length):
    """An encrypted-data packet of a known version, at least DATA_MIN octets long."""
    version = None if DATA_VERSIONS[tag] is None else (head[0] if head else None)
    if version is not None and version not in DATA_VERSIONS[tag] or (tag, version) not in DATA_MIN:
        return False
    return length >= DATA_MIN[(tag, version)]


def openpgp_encrypted_message(handle, size):
    """True when the `size` octets readable from `handle` have the structure of one encrypted OpenPGP message: one
    or more Public-Key (tag 1) or Symmetric-Key (tag 3) Encrypted Session Key packets that pass _esk_ok, then exactly
    one encrypted-data packet (tag 9, 18 or 20) that passes _data_ok and ends the file. Every packet is walked from
    the first octet, with old-format (tag in bits 5-2; 1-, 2- or 4-octet length) or new-format headers
    (tag in bits 5-0; 1-, 2- or 5-octet length, or partial body lengths for the data packet only, the first at least
    512 octets, closed by a final length). The lengths must consume the file exactly: no truncation, no trailing
    octet. An indeterminate (old-format type 3) length is refused (RFC 4880 §4.2). Structure only: no packet is
    decrypted or authenticated."""
    tags = []
    try:
        while handle.tell() < size:
            tag, head, length = _packet(handle, size)
            if tag in ESK_VERSIONS:
                if tags and tags[-1] not in ESK_VERSIONS or not _esk_ok(tag, head, length):
                    return False
            elif tag in DATA_VERSIONS:
                if not tags or tags[-1] not in ESK_VERSIONS or not _data_ok(tag, head, length):
                    return False
            else:
                return False
            tags.append(tag)
    except ValueError:
        return False
    return handle.tell() == size and len(tags) >= 2 and tags[-1] in DATA_VERSIONS


def _dearmor(data):
    """The binary message inside ASCII armor (RFC 4880 §6.2), or None. The BEGIN line, armor headers up to the
    blank line, base64 lines, an optional CRC24 line starting with "=" (not checked), the END line and nothing but
    whitespace after it."""
    lines = data.replace(b"\r\n", b"\n").split(b"\n")
    if lines[0].rstrip() != ARMOR_BEGIN:
        return None
    try:
        blank = next(i for i, line in enumerate(lines) if i > 0 and not line.strip())
        end = next(i for i, line in enumerate(lines) if line.rstrip() == ARMOR_END)
    except StopIteration:
        return None
    if blank > end or any(line.strip() for line in lines[end + 1:]) \
            or not all(b": " in line for line in lines[1:blank]):
        return None
    body = [line.strip() for line in lines[blank + 1:end]]
    if body and body[-1].startswith(b"="):
        body = body[:-1]
    try:
        return base64.b64decode(b"".join(body), validate=True)
    except ValueError:
        return None


def bundle_sha256(path):
    """SHA-256 of the ENCRYPTED bundle (G3-GAP-CHECK.md H6: Stage 1 bundles stay sealed until analysis). The GPT
    review of 6440345..8a6c92a (finding 3), of PR #21 (findings 1 and 2) and of eb0ac0c (finding 1).

    What is checked, and nothing more:
      * the name ends in .gpg; a file that starts like gzip or tar (a decrypted bundle) is refused by name;
      * framing: binary, every packet header walked from the first octet to the last (old- and new-format lengths;
        partial lengths only on the data packet, the first at least 512 octets; no indeterminate length), the
        lengths consuming the file exactly; or ASCII armor (BEGIN line, "Key: value" headers to a blank line, strict
        base64, an optional CRC24 line that is not checked, END line, only whitespace after) whose decoded bytes pass
        the binary check;
      * packet order: one or more session key packets (tag 1 or 3), then exactly one encrypted-data packet (tag 9, 18
        or 20) ending the file;
      * versions: PKESK 3 or 6, SKESK 4, 5 or 6, SEIPD 1 or 2, AEAD 1 (SED has none);
      * structural minimums: SKESK v4 has a known cipher octet (never 0) and a complete S2K specifier of type 0
        (hash), 1 (hash + 8-octet salt) or 3 (hash + salt + count) with a known hash (RFC 4880 §3.7.1), an encrypted
        session key optionally after it; other session key packets and the data packets are at least ESK_MIN and
        DATA_MIN octets long (PKESK v3 42, PKESK v6 35, SKESK v5 and v6 33; SEIPD v1 41 = version + a 16-octet
        block + 2 + the 22-octet MDC packet, SEIPD v2 52, AEAD 32, SED 11).
    This guards against recording the hash of the wrong file (the decrypted archive, a plaintext file, a truncated
    upload); it is not cryptographic proof of encryption. Encryption is proven where the bundle is made: the "Package
    and encrypt the evidence" step of .github/workflows/phase3-cc-smoke.yml decrypts it right after encrypting it and
    compares (gpg -d ... | cmp)."""
    if not os.path.basename(path).endswith(".gpg"):
        raise ValueError("--bundle must be the encrypted .gpg bundle")
    with open(path, "rb") as h:
        head = h.read(512)
        size = os.fstat(h.fileno()).st_size
        if head[:2] == b"\x1f\x8b" or head[257:262] == b"ustar":
            raise ValueError("--bundle is a gzip or tar archive, not the encrypted bundle")
        if head.startswith(ARMOR_BEGIN):
            h.seek(0)
            binary = _dearmor(h.read())
            ok = binary is not None and openpgp_encrypted_message(io.BytesIO(binary), len(binary))
        else:
            h.seek(0)
            ok = openpgp_encrypted_message(h, size)
    if not ok:
        raise ValueError("--bundle is not an OpenPGP encrypted message: its framing, packet order, versions or "
                         "packet sizes do not match one (session key packets, then one encrypted data packet ending "
                         "the file; binary or armored)")
    return _sha256_file(path)


def runner_image(environ):
    """{os, version} of the GitHub-hosted runner image (ImageOS, ImageVersion), or None when neither is set."""
    values = {key: environ.get(var) for key, var in (("os", "ImageOS"), ("version", "ImageVersion"))}
    if not any(values.values()):
        return None
    return {k: v if isinstance(v, str) and RUNNER_IMAGE_VALUE.match(v) else None for k, v in values.items()}


def build(store, schedule_path, bundle_path=None, environ=None):
    """One record file per store: one dispatch, one sealed schedule, one encrypted bundle. `environ` defaults to
    os.environ and is read only for the runner image."""
    with open(schedule_path, "rb") as h:
        raw = h.read()
    sealed = os.path.join(store, "sealed", "schedule.json")
    try:
        with open(sealed, "rb") as h:
            sealed_raw = h.read()
    except OSError:
        raise ValueError("the store has no sealed/schedule.json")
    if hashlib.sha256(sealed_raw).digest() != hashlib.sha256(raw).digest():
        raise ValueError("--schedule is not the schedule sealed in this store")
    schedule = json.loads(raw.decode("utf-8"))
    runs = schedule.get("runs") if isinstance(schedule, dict) else None
    if not isinstance(runs, list) or not runs:
        raise ValueError("the schedule has no runs")
    records, packed = [], packed_placeholders(store, [r.get("run_id") for r in runs])
    for r in sorted(runs, key=lambda r: r.get("order", 0)):
        run_id = r.get("run_id")
        if not isinstance(run_id, str) or not re.match(r"^r-[0-9a-f]{10}$", run_id):
            raise ValueError("a scheduled run has a malformed run_id")
        records.append(record_run(os.path.join(store, "captures", run_id), run_id, r.get("task"), r.get("group"),
                                  packed.get(run_id)))
    return {"schema": SCHEMA, "schedule_sha256": hashlib.sha256(raw).hexdigest(),
            "bundle_sha256": bundle_sha256(bundle_path) if bundle_path else None,
            "runner_image": runner_image(os.environ if environ is None else environ),
            "stop_file": os.path.exists(os.path.join(store, "sealed", "STOP")), "runs": records}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--store", required=True)
    p.add_argument("--schedule", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--bundle", help="the encrypted evidence bundle (.gpg) of this dispatch; its SHA-256 is recorded")
    args = p.parse_args(argv)
    try:
        result = build(args.store, args.schedule, args.bundle)
    except (OSError, ValueError) as exc:
        print(f"[results] refused: {exc}", file=sys.stderr)
        return 2
    with open(args.out, "w", encoding="utf-8") as h:
        json.dump(result, h, indent=2, sort_keys=True)
        h.write("\n")
    # Counts only: per-run rows (which include treatment results) stay in the file (STAGE0-SOLO.md §2.5).
    recorded = sum(1 for rec in result["runs"] if rec.get("recorded"))
    print(f"[results] {recorded} of {len(result['runs'])} scheduled runs recorded; written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
