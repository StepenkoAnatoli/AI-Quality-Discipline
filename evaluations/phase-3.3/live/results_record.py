#!/usr/bin/env python3
"""Per-run results record for Phase 3.3 (STAGE0-PLAN.md H1 and H6; STAGE0-SOLO.md D3). Offline, no model, no network.

    python3 -I results_record.py --store OPERATOR_STORE --schedule SCHEDULE.json --out results.json \
        [--bundle BUNDLE.tar.gz.gpg]

Schema v2 (2026-11-30, STAGE1-RECORD.md amendment A1) adds `timeout_seconds` and `placeholder_findings` per run and
`runner_image` per dispatch; every v1 field is unchanged.

One record file per store, that is per dispatch: one sealed schedule, one encrypted bundle. --schedule must be
byte-identical to STORE/sealed/schedule.json, or the tool refuses (a wrong schedule would otherwise record every run
as missing).

Reads only the harness's own per-run records under STORE/captures/<run>/ (run-status.json, export-checks.json,
run-record.json) and, for the placeholder size check, STORE/captures/<run>/project-final/<name>. Writes one
machine-readable record per scheduled run: validity with the harness's invalid reasons, arm, invocation (`invoked` = a Skill call was issued;
`loaded` = the skill text reached the session, PILOT-G1-AUDIT.md A1), tokens, duration and workspace findings.
Never code, diffs, transcripts or file contents: names, counts, booleans, ids and the harness's reason strings.
The file holds treatment results: under STAGE0-SOLO.md §2.5 it is produced only at analysis time. The console shows
counts only.

A run aborted before its export was analysed (for example at the auth check) still has run-status.json: its verdict
and reasons are kept, with export-checks.json listed in `missing_files` and the export fields null. A run with no
run-status.json is `recorded: false`; nothing is guessed.

H1, unexpected files as an outcome:
  * the 17 known sandbox placeholders (the same names as check_smoke.PLACEHOLDERS) are excluded only when captured
    as regular files of exactly 0 bytes;
  * a placeholder name that is not such a file stays in `unexpected_files` and is also listed in
    `placeholders_not_empty`. The 17 names are also checked directly in the captured workspace, because
    manifest.verify files a symlink under "symlink" and a FIFO or device under "special", never under "unexpected",
    and run_status.py drops empty finding lists, so an empty `workspace_findings` cannot mean "checked and clean";
  * every other unexpected file is listed by name;
  * for each placeholder that is not such a file, `placeholder_findings` keeps its type, size and SHA-256, never its
    content (owner decision 7, G3-GAP-CHECK.md §6: a non-empty placeholder is a sandbox failure, reviewed by hand).

D3, tokens: `total_prompt_tokens` = input + cache_read + cache_write from the session's final usage record, the prompt
tokens processed whatever the cache state. It is null when any part is missing, never a partial sum, and
`tokens_missing_reason` says why (a timed-out session has no final usage record).

H6, retention (partial): `bundle_sha256` is computed from the encrypted bundle file given, and `schedule_sha256` from
the schedule's bytes. The bundle must be the encrypted file: a name that does not end in .gpg, or a file that starts
like a gzip or tar archive (a decrypted bundle), is refused. `runner_image` is the GitHub-hosted runner image
(ImageOS, ImageVersion) when the environment provides it, null otherwise: a hosted image cannot be pinned by digest,
so it is recorded per dispatch (FREEZE-RECORD.md, live agent sandbox). Scores are joined by stage1_inputs.py.

Timeout: `timeout_seconds` comes from the launcher's run-record.json (null when the launcher stopped before writing
it). The Stage 1 path refuses any run whose timeout is not the pre-registered 2700 s (stage1_record.py).

Scope violation (detection only; H2 scoring is separate): `scope_violation` is true when the harness's reasons include
"immutable files changed or missing" (run_status.py).

This is a record, not a verdict: exit 0 when written, 2 when refused.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import sys

SCHEMA = "aqd-phase-3.3-run-results-v2"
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


def placeholder_finding(cap, name):
    """Type, size and SHA-256 of a placeholder that is not a zero-byte regular file. Never its content."""
    path = os.path.join(cap, "project-final", name)
    out = {"name": name, "type": "missing", "size": None, "sha256": None}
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


def record_run(cap, run_id, task, group):
    rec = {"run_id": run_id, "task": task, "group": group}
    if not os.path.isdir(cap):
        rec.update(recorded=False, missing_files=["capture"])
        return rec
    status = _load(os.path.join(cap, "run-status.json"))
    checks = _load(os.path.join(cap, "export-checks.json"))
    missing = [name for name, data in (("run-status.json", status), ("export-checks.json", checks)) if data is None]
    rec["missing_files"] = missing
    if status is None:
        # Without run-status.json there is no verdict at all; nothing is guessed.
        rec["recorded"] = False
        return rec
    checks = checks or {}
    reasons = [str(r) for r in (status.get("invalid_reasons") or [])]
    findings = status.get("workspace_findings") or {}
    raw_unexpected = [str(n) for n in (findings.get("unexpected") or [])]
    unexpected, excluded, bad = split_unexpected(cap, raw_unexpected)
    # Decision 7 must not depend on how the post-run check filed a placeholder: manifest.verify files a symlink under
    # "symlink" and a FIFO or device under "special", never under "unexpected", and run_status.py drops empty lists,
    # so {} cannot tell "checked and clean" from "never checked". Every placeholder in the captured workspace is
    # therefore also checked directly; anything there that is not a zero-byte regular file is a sandbox failure.
    for name in sorted(PLACEHOLDERS - set(bad)):
        try:
            st = os.lstat(os.path.join(cap, "project-final", name))
        except OSError:
            continue  # absent from the capture: nothing was written through it
        if not (stat.S_ISREG(st.st_mode) and st.st_size == 0):
            bad.append(name)
            if name not in unexpected:
                unexpected.append(name)
    bad.sort()
    unexpected.sort()
    tokens = status.get("tokens") if isinstance(status.get("tokens"), dict) else {}
    launch = _load(os.path.join(cap, "run-record.json")) or {}  # the launcher's record; absent if it stopped early
    tool_counts = checks.get("tool_counts") if isinstance(checks.get("tool_counts"), dict) else {}
    duration = status.get("duration_seconds")
    rec.update(
        recorded=True,
        valid=status.get("valid") is True,
        invalid_reasons=reasons,
        scope_violation=SCOPE_REASON in reasons,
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
        placeholder_findings=[placeholder_finding(cap, name) for name in bad],
        timeout_seconds=_int(launch.get("timeout_seconds")),
        symlink_findings=len(findings.get("symlink") or []),
        special_findings=len(findings.get("special") or []))
    return rec


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def bundle_sha256(path):
    """SHA-256 of the ENCRYPTED bundle. A decrypted bundle (gzip or tar) or a name without .gpg is refused, so the
    recorded hash is always of the sealed file (G3-GAP-CHECK.md H6: Stage 1 bundles stay sealed until analysis)."""
    if not os.path.basename(path).endswith(".gpg"):
        raise ValueError("--bundle must be the encrypted .gpg bundle")
    with open(path, "rb") as h:
        head = h.read(512)
    if head[:2] == b"\x1f\x8b" or head[257:262] == b"ustar":
        raise ValueError("--bundle is a gzip or tar archive, not the encrypted bundle")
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
    records = []
    for r in sorted(runs, key=lambda r: r.get("order", 0)):
        run_id = r.get("run_id")
        if not isinstance(run_id, str) or not re.match(r"^r-[0-9a-f]{10}$", run_id):
            raise ValueError("a scheduled run has a malformed run_id")
        records.append(record_run(os.path.join(store, "captures", run_id), run_id, r.get("task"), r.get("group")))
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
