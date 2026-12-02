#!/usr/bin/env python3
"""Combine one run's captured artifacts into run-status.json (operator-only).

    run_status.py --capture DIR --group control|treatment --started EPOCH \
                  --ended EPOCH --api-exit N --driver-exit N --step TEXT

Pre-registered validity rules (SPECIFICATION.md section 6.2). A run is VALID only if:
  * api_checks exited 0 (provider/model/variant available; skill isolation);
  * the driver reached idle (status "idle") or the pre-registered timeout
    ("timeout" is a valid outcome, scored on what exists); a pending
    permission request or driver error is an infrastructure failure;
  * export_checks says valid (pre-registered model+variant on every
    assistant message; treatment skill text in context; no skill text in
    control);
  * the post-run manifest verification shows every immutable file intact;
  * the HOME configuration listing equals the expected listing;
  * run-record.json names the model (with its parts), interface version,
    prompt, workspace and global-config SHA-256, and the skill SHA-256 for
    treatment or null for control, consistent with the run.
Anything else is INVALID with reasons; the operator decides about a rerun
under the rerun rules, never silently.

--interface claude-code (Phase 3.3, native Claude Code; default opencode keeps
Phase 3.2 unchanged): the interface string is "claude-code X.Y.Z", the run
record must name execution_environment "native-claude-code", the listing is of
the run's CLAUDE_CONFIG_DIR/skills (exactly the canonical skill for treatment,
empty for control), and export-checks.json comes from cc_adapter.py.

Validity modes (H2; evaluations/phase-3.3/DESIGN.md section 5, item 1). The interface selects the mode, and the
mode is recorded:
  opencode     the Phase 3.2 rules above, unchanged: an immutable file changed or missing makes the run INVALID.
               Nothing is added to run-status.json, so every Phase 3.2 record stays byte-identical. A record without
               `validity_mode` was made under these rules: every OpenCode record, and the native probe, SMOKE and
               pilot records made before H2.
  claude-code  `validity_mode` "aqd-phase-3.3-scope-outcome-v1" (SCOPE_OUTCOME_MODE): a scope violation is an
               outcome, not an exclusion. A run whose ONLY invalid reason would be "immutable files changed or
               missing" is VALID, with `scope_violation` true and the reason kept in `outcome_reasons`. It is scored
               like any valid run (score-all.sh), on the pristine project plus the task's mutable files only
               (score_run.py), and is never strictly_correct (analyze.py). With any other reason the run stays
               INVALID: the scope reason stays in `invalid_reasons` (the Stage 1 resolver leaves such a run
               unattributed) and `outcome_reasons` is empty. So does a scope violation whose verify-post.json is not
               manifest.verify's complete post-run report for the run's own task (post_report_problem: exactly its
               top-level keys, schema_version, kind and phase "post", the run record's task, a well-formed files
               map, integrity_ok false, every findings key a list of paths, an immutable finding), and one whose
               post-run findings list
               any symlink or special entry, with a reason naming them: score_run.build_tree checks only the
               mutable file itself for a link, so a symlinked parent directory could feed it code from outside the
               agent's tree. `scope_violation` is recorded for every run in this mode.
Why the interface selects it: Phase 3.3 runs only on the native CLI (DESIGN.md section 5, amendment of 2026-11-30)
and every Phase 3.2 record is OpenCode, so the two map one to one. A separate switch would allow combinations no
analysis covers (OpenCode runs under the new rule, native runs under the old one). Consumers never infer the mode:
they read `validity_mode` and check the fields against it (scope_outcome()).
"""
import argparse
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aqd_common as c  # noqa: E402
import manifest as manifest_mod  # noqa: E402  (verify-post.json is re-run with its own writer, not a copy)

SHA256 = re.compile(r"^[0-9a-f]{64}$")
INTERFACES = {"opencode": re.compile(r"^opencode [0-9]+\.[0-9]+\.[0-9]+$"),
              "claude-code": re.compile(r"^claude-code [0-9]+\.[0-9]+\.[0-9]+$")}
INTERFACE = INTERFACES["opencode"]
SCOPE_REASON = "immutable files changed or missing"  # the agent's own doing (the prompts forbid it)
SCOPE_OUTCOME_MODE = "aqd-phase-3.3-scope-outcome-v1"
# The validity mode each interface's runs are recorded under (None: the Phase 3.2 rules, nothing recorded).
VALIDITY_MODES = {"opencode": None, "claude-code": SCOPE_OUTCOME_MODE}
# The findings keys manifest.verify writes (a test pins them to its output). In the H2 mode a scope violation is a
# valid run only on a complete post-run report with no symlink and no special entry (post_report_problem).
# The post-run report manifest.verify writes (pinned to its real output by a test): its top-level keys, schema
# version, kind and per-file statuses (post_report_problem).
VERIFY_REPORT_KEYS = ("schema_version", "kind", "phase", "task", "integrity_ok", "findings", "files")
VERIFY_SCHEMA_VERSION = 1
VERIFY_KIND = "aqd-phase-3.2-verify-report"
VERIFY_FILE_STATUSES = ("unchanged", "immutable_modified", "mutable_changed", "additive_changed", "additive_new",
                        "tolerated", "unexpected")
VERIFY_FINDING_KEYS = ("immutable_modified", "immutable_missing", "mutable_changed", "mutable_missing",
                       "additive_changed", "additive_missing", "additive_new", "tolerated", "unexpected", "symlink",
                       "special")


def _load(path):
    """Parsed JSON object, or None when absent, malformed or not an object (each then invalidates the run)."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def expected_home_listing(group, interface="opencode"):
    if interface == "claude-code":  # the arm plugin (--plugin-dir); CLAUDE_CONFIG_DIR/skills must stay empty
        listing = ["arm-plugin/.claude-plugin", "arm-plugin/.claude-plugin/plugin.json", "arm-plugin/skills"]
        if group == "treatment":
            listing += ["arm-plugin/skills/code-discipline", "arm-plugin/skills/code-discipline/SKILL.md"]
        return sorted(listing)
    listing = ["opencode", "opencode/opencode.jsonc"]
    if group == "treatment":
        listing += ["opencode/skills", "opencode/skills/code-discipline", "opencode/skills/code-discipline/SKILL.md"]
    return sorted(listing)


PRE_REGISTERED_TIMEOUT = 2700  # seconds: the pre-registered run timeout; a dry run's shorter one is never evidence


def pre_registered_timeout(value):
    """A6.11 (breaker 5, F7): exactly the integer 2700, never a boolean or a float (2700.0)."""
    return type(value) is int and value == PRE_REGISTERED_TIMEOUT


def scheduled_run_record_problem(run, record, timeout=True):
    """A6.11 (breaker 5, F7): the one check of a run's run-record.json against its scheduled run, which analyze.py and
    the Stage 1 record (stage1_inputs.py; stage1_record.check_timeout for the timeout) apply alike: the record is a
    JSON object, its run_id, task, group and model are the schedule's (type-strict), and (with `timeout`) its
    timeout_seconds is exactly the pre-registered integer. None when it holds, else the reason."""
    if not isinstance(record, dict):
        return "run-record.json is not a JSON object"
    for key in ("run_id", "task", "group", "model"):
        if type(record.get(key)) is not type(run.get(key)) or record.get(key) != run.get(key):
            return f"run-record.json {key} {record.get(key)!r} differs from the schedule's {run.get(key)!r}"
    if timeout and not pre_registered_timeout(record.get("timeout_seconds")):
        return (f"run-record.json timeout {record.get('timeout_seconds')!r} s is not the pre-registered "
                f"{PRE_REGISTERED_TIMEOUT} s (dry-run records are never evidence)")
    return None


def check_run_record(record, group, export_model_ref, interface="opencode"):
    """Reasons the run record is incomplete or contradicts the run (empty when sound)."""
    if record is None:
        return ["no run-record.json"]
    reasons = []
    for key in ("prompt_sha256", "workspace_sha256", "global_config_sha256"):
        if not isinstance(record.get(key), str) or not SHA256.match(record[key]):
            reasons.append(f"run record lacks {key}")
    if record.get("group") != group:
        reasons.append("run record names a different group")
    if not INTERFACES[interface].match(str(record.get("interface", ""))):
        reasons.append("run record lacks the interface version")
    if interface == "claude-code" and record.get("execution_environment") != "native-claude-code":
        reasons.append("run record does not name the native-claude-code execution environment")
    try:
        provider, model_id, variant = c.parse_model(record.get("model"))
        if (record.get("model_provider"), record.get("model_id"), record.get("model_variant")) != (provider, model_id, variant):
            reasons.append("run record model fields disagree with its model reference")
    except ValueError:
        reasons.append("run record has no valid model reference")
    if export_model_ref is not None and record.get("model") != export_model_ref:
        reasons.append("run record model differs from the model the export was checked against")
    skill = record.get("skill") or {}
    if group == "treatment":
        if skill.get("installed") is not True or not isinstance(skill.get("sha256"), str) or not SHA256.match(skill["sha256"]):
            reasons.append("treatment run record lacks the skill SHA-256")
    elif skill.get("installed") is not False or skill.get("sha256") is not None:
        reasons.append("control run record says a skill was installed")
    return reasons


def build_status(capture, group, started, ended, api_exit, driver_exit, step, interface="opencode",
                 manifest_path=None):
    reasons = []
    driver = _load(os.path.join(capture, "driver", "driver-result.json")) or {}
    export_checks = _load(os.path.join(capture, "export-checks.json"))
    post = _load(os.path.join(capture, "verify-post.json"))
    listing_path = os.path.join(capture, "home-config-listing.txt")
    listing = None
    if os.path.exists(listing_path):
        with open(listing_path, encoding="utf-8") as handle:
            listing = sorted(line.strip() for line in handle if line.strip())

    if api_exit != 0:
        reasons.append(f"api_checks exit {api_exit}")
    status = driver.get("status")
    if status not in ("idle", "timeout"):
        reasons.append(f"driver status {status!r} (exit {driver_exit})")
    # A rejected key, quota, rate limit or provider outage ends the session
    # with an error. That is an infrastructure failure, never a model outcome
    # (a valid zero would count it as wrong code). A timeout interrupts the
    # session on purpose, so its outcome stays valid.
    if status == "idle" and (driver.get("outcome") == "failed" or (export_checks or {}).get("errors")):
        reasons.append("session ended with a provider/API error (infrastructure failure; see export-checks.json errors)")
    if export_checks is None:
        reasons.append("no export analysed")
    elif not export_checks.get("valid"):
        reasons.extend(export_checks.get("invalid_reasons") or ["export checks failed"])
    if post is None:
        reasons.append("no post-run manifest verification")
    elif not post.get("integrity_ok"):
        reasons.append("immutable files changed or missing")
    if listing is None:
        reasons.append("no HOME configuration listing")
    elif listing != expected_home_listing(group, interface):
        reasons.append("unexpected HOME configuration entries: "
                       f"{sorted(set(listing) ^ set(expected_home_listing(group, interface)))}")
    if step != "done":
        reasons.append(f"launcher stopped at step {step!r}")
    run_record = _load(os.path.join(capture, "run-record.json"))
    reasons.extend(check_run_record(run_record, group, (export_checks or {}).get("model_ref"), interface))

    tools = (export_checks or {}).get("tool_counts") or {}
    mode = VALIDITY_MODES[interface]
    scope = SCOPE_REASON in reasons
    outcome_reasons = []
    if mode == SCOPE_OUTCOME_MODE and reasons == [SCOPE_REASON]:
        findings = post.get("findings")
        problem = post_report_problem(post, (run_record or {}).get("task"))
        linked = {} if problem else {kind: findings[kind] for kind in ("symlink", "special") if findings[kind]}
        if problem:
            # An incomplete, malformed or foreign report proves nothing about links (GPT review of PR #22, finding 1,
            # and of 648e052).
            reasons.append(f"scope violation with an incomplete, malformed or foreign post-run report ({problem}): "
                           "never a valid, scored run (the absence of symlink and special entries is not shown)")
        elif linked:
            # score_run.build_tree checks islink on the mutable file only, so a symlinked parent directory would let
            # it read the scored code from outside the agent's tree (review of 8d6a2ab, finding 4). Not scorable.
            reasons.append(f"scope violation with symlink or special workspace entries {linked}: never a valid, "
                           "scored run (score_run.py would follow a symlinked directory)")
        else:
            unconfirmed = reverify_problem(capture, manifest_path, run_record)
            if unconfirmed:
                # The report must be manifest.verify's own output for this run's captured tree (GPT review of
                # db5dfee): a well-formed report is not enough.
                reasons.append(f"scope violation not confirmed by re-running manifest.verify ({unconfirmed}): never a "
                               "valid, scored run")
            else:
                reasons, outcome_reasons = [], [SCOPE_REASON]  # an outcome of a valid run, not an exclusion (H2)
    status = {
        "schema_version": 1,
        "valid": not reasons,
        "invalid_reasons": reasons,
        "timed_out": status == "timeout",
        "activation": (export_checks or {}).get("activation"),
        "model_ok": (export_checks or {}).get("model_ok"),
        "reasoning_tokens_observed": (export_checks or {}).get("reasoning_tokens_observed"),
        "duration_seconds": max(0, ended - started),
        "tool_calls": sum(tools.values()),
        "tokens": (export_checks or {}).get("tokens"),
        "workspace_findings": {k: v for k, v in _record_findings(post, mode).items() if v},
        "session_id": driver.get("session_id"),
        "api_export": driver.get("api_export"),
    }
    if mode is not None:  # the Phase 3.2 (OpenCode) record gets no new field: it stays byte-identical
        status.update(validity_mode=mode, scope_violation=scope, outcome_reasons=outcome_reasons)
        # A6.9 (STAGE1-RECORD.md section 12, B2): the session's own start and end, written on the runner: a Stage 1
        # replacement's outage evidence is bound to them (outage_evidence.capture_facts), never only to the block
        # log's times, which the operator writes.
        status.update(session_started_utc=_utc(started), session_ended_utc=_utc(ended))
    return status


def _utc(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def post_report_problem(post, task):
    """Why verify-post.json cannot show that a scope violation's workspace is free of symlink and special entries,
    or None. It must be manifest.verify's complete post-run report for the run's own task (`task`, from the run
    record) that failed only on immutable files:
      * an object with exactly VERIFY_REPORT_KEYS;
      * schema_version VERIFY_SCHEMA_VERSION (an integer), kind VERIFY_KIND, phase "post", task equal to `task`
        (a non-empty string);
      * files an object mapping each path to exactly {"sha256": 64 hex, "status": one of VERIFY_FILE_STATUSES}
        (it can be empty: manifest.verify lists no symlink or special entry there);
      * integrity_ok false;
      * findings holding exactly VERIFY_FINDING_KEYS, each a sorted list of distinct strings, with at least one
        immutable_modified or immutable_missing entry;
      * files and findings agreeing as manifest.verify derives them (_files_findings_disagreement).
    GPT review of PR #22 (finding 1) and of 648e052 (the report's envelope)."""
    if not isinstance(post, dict):
        return "the report is not an object"
    if set(post) != set(VERIFY_REPORT_KEYS):
        missing = sorted(set(VERIFY_REPORT_KEYS) - set(post))
        extra = sorted(set(post) - set(VERIFY_REPORT_KEYS))
        return f"report keys differ from manifest.verify's (missing {missing}, unknown {extra})"
    version = post["schema_version"]
    if not isinstance(version, int) or isinstance(version, bool) or version != VERIFY_SCHEMA_VERSION:
        return f"schema_version {version!r} is not {VERIFY_SCHEMA_VERSION}"
    if post["kind"] != VERIFY_KIND:
        return f"kind {post['kind']!r} is not {VERIFY_KIND}"
    if post["phase"] != "post":
        return f"phase {post['phase']!r} is not 'post'"
    if not isinstance(task, str) or not task:
        return "the run record names no task to check the report against"
    if post["task"] != task:
        return f"the report is for task {post['task']!r}, the run record says {task!r}"
    files = post["files"]
    if not isinstance(files, dict):  # it may be empty: links and special files are never listed in it
        return "files is not an object"
    for rel, entry in files.items():
        if not isinstance(rel, str) or not isinstance(entry, dict) or set(entry) != {"sha256", "status"} \
                or not isinstance(entry["sha256"], str) or not SHA256.match(entry["sha256"]) \
                or entry["status"] not in VERIFY_FILE_STATUSES:
            return f"files entry {rel!r} is not {{sha256, status}} as manifest.verify writes it"
    if post["integrity_ok"] is not False:
        return "integrity_ok is not false"
    findings = post["findings"]
    if not isinstance(findings, dict):
        return "findings is not an object"
    if set(findings) != set(VERIFY_FINDING_KEYS):
        missing = sorted(set(VERIFY_FINDING_KEYS) - set(findings))
        extra = sorted(set(findings) - set(VERIFY_FINDING_KEYS))
        return f"findings keys differ from manifest.verify's (missing {missing}, unknown {extra})"
    bad = sorted(k for k, v in findings.items() if not isinstance(v, list) or not all(isinstance(x, str) for x in v))
    if bad:
        return f"findings {bad} are not lists of paths"
    disagreement = _files_findings_disagreement(files, findings)
    if disagreement:
        return disagreement
    if not (findings["immutable_modified"] or findings["immutable_missing"]):
        return "no immutable file is listed as modified or missing"
    return None


# The findings manifest.verify derives from the status it writes for a file in `files`.
VERIFY_FILE_DERIVED = ("immutable_modified", "mutable_changed", "additive_changed", "additive_new", "tolerated",
                       "unexpected")
VERIFY_MISSING = ("immutable_missing", "mutable_missing", "additive_missing")


def _files_findings_disagreement(files, findings):
    """Why `files` and `findings` cannot be one manifest.verify post-run report, or None (GPT review of c1f6212).

    What manifest.verify does, and so what is checked:
      * every list is written as sorted(set(...));
      * a regular file goes into `files` with a status, and into findings[status] unless it is "unchanged": so each
        of VERIFY_FILE_DERIVED equals the paths of that status in `files`, exactly. The one exception: an immutable
        file replaced by a symlink is listed under immutable_modified AND symlink, and never in `files`;
      * a symlink or special entry is listed under symlink or special only, never in `files`, and never both;
      * a *_missing path is an expected path that was not seen at all: never in `files`, symlink or special, and in
        one category only.
    Not derivable from the report alone: whether every expected path is accounted for (that needs the manifest), so a
    missing path omitted from *_missing cannot be detected here."""
    unsorted = sorted(k for k, v in findings.items() if v != sorted(set(v)))
    if unsorted:
        return f"findings {unsorted} are not sorted lists of distinct paths"
    links, special, present = set(findings["symlink"]), set(findings["special"]), set(files)
    for key in VERIFY_FILE_DERIVED:
        derived = {rel for rel, entry in files.items() if entry["status"] == key}
        listed = set(findings[key])
        unexplained = listed - derived - (links if key == "immutable_modified" else set())
        if derived - listed or unexplained:
            return (f"findings {key} disagree with files (in files only: {sorted(derived - listed)}, "
                    f"in findings only: {sorted(unexplained)})")
    if links & special or (links | special) & present:
        return "a path is listed as a symlink or special entry and also as a file, or as both"
    missing = [set(findings[k]) for k in VERIFY_MISSING]
    if any(m & (present | links | special) for m in missing) or \
            sum(len(m) for m in missing) != len(set().union(*missing)):
        return "a path listed as missing was also seen, or is missing in two categories"
    return None


def reverify_problem(capture, manifest_path, run_record):
    """Why verify-post.json is not shown to be manifest.verify's post-run report on this run's captured tree, or None.

    launch-run-cc.sh runs `manifest.py verify --manifest "$MANIFEST" --tree "$CAP/project-final" --phase post --out
    "$CAP/verify-post.json"` and passes the same $MANIFEST to run_status.py (--manifest). Here, in the H2 mode only:
      * the task manifest must be a project manifest for the run record's task, whose workspace_sha256 is the run
        record's and is the hash of its own files (manifest.workspace_sha256), so it is the manifest the run used;
      * manifest.verify is re-run on CAP/project-final for the post phase. It reads only the tree and the manifest and
        writes no timestamp, so the result is deterministic;
      * verify-post.json must equal the re-run byte for byte, as manifest.py writes a report (_write_json: sorted keys,
        indent 2, UTF-8, a final newline).
    A missing or unreadable manifest or tree, a verify error or any difference is a problem (GPT review of db5dfee)."""
    if not manifest_path:
        return "no task manifest was given (--manifest)"
    try:
        with open(manifest_path, encoding="utf-8") as handle:
            task_manifest = json.load(handle)
    except (OSError, ValueError) as exc:
        return f"the task manifest cannot be read ({type(exc).__name__})"
    if not isinstance(task_manifest, dict) or task_manifest.get("kind") != "aqd-phase-3.2-project-manifest":
        return "the task manifest is not a project manifest"
    record = run_record if isinstance(run_record, dict) else {}
    if task_manifest.get("task") != record.get("task"):
        return f"the task manifest is for {task_manifest.get('task')!r}, the run record says {record.get('task')!r}"
    try:
        own_hash = manifest_mod.workspace_sha256(task_manifest["files"])
    except (KeyError, TypeError, AttributeError):
        return "the task manifest's files are malformed"
    if task_manifest.get("workspace_sha256") != own_hash:
        return "the task manifest's workspace_sha256 is not the hash of its files"
    if own_hash != record.get("workspace_sha256"):
        return "the task manifest is not the run's: its workspace_sha256 differs from the run record's"
    tree = os.path.join(capture, "project-final")
    if not os.path.isdir(tree) or os.path.islink(tree):
        return "the captured tree project-final is missing"
    try:
        report = manifest_mod.verify(task_manifest, tree, "post")
    except Exception as exc:  # any verify failure leaves the report unconfirmed, never valid
        return f"manifest.verify failed ({type(exc).__name__})"
    expected = (json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        with open(os.path.join(capture, "verify-post.json"), "rb") as handle:
            written = handle.read()
    except OSError:
        return "verify-post.json cannot be read"
    if written != expected:
        return "verify-post.json differs from manifest.verify re-run on the captured tree"
    return None


def _record_findings(post, mode):
    """workspace_findings' source. Phase 3.2 keeps its expression unchanged; the H2 mode tolerates a malformed one."""
    if mode is None:
        return (post or {}).get("findings") or {}
    findings = (post or {}).get("findings") if isinstance(post, dict) else None
    return findings if isinstance(findings, dict) else {}


def scope_outcome(status):
    """(validity_mode, scope_violation) of a run-status.json, read from its fields and checked against its mode.

    No `validity_mode` key: the Phase 3.2 rules. A scope violation is the scope reason among invalid_reasons, and the
    H2 fields must be absent. `validity_mode` SCOPE_OUTCOME_MODE: `scope_violation` (a boolean) and `outcome_reasons`
    must agree with `valid` and `invalid_reasons` exactly as build_status writes them. Anything else raises
    ValueError: a record that contradicts its mode is never read under either rule."""
    if not isinstance(status, dict):
        raise ValueError("run-status.json is not an object")
    if "validity_mode" not in status:
        if "scope_violation" in status or "outcome_reasons" in status:
            raise ValueError("run-status.json has H2 fields (scope_violation, outcome_reasons) but no validity_mode")
        reasons = status.get("invalid_reasons")
        return None, isinstance(reasons, list) and SCOPE_REASON in reasons
    mode = status["validity_mode"]
    if mode != SCOPE_OUTCOME_MODE:
        raise ValueError(f"run-status.json has an unknown validity_mode {mode!r}")
    valid, reasons = status.get("valid"), status.get("invalid_reasons")
    scope, outcome = status.get("scope_violation"), status.get("outcome_reasons")
    if not isinstance(valid, bool) or not isinstance(scope, bool) or not isinstance(outcome, list) \
            or not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
        raise ValueError(f"run-status.json ({mode}) lacks a boolean valid or scope_violation, or a reason list")
    if valid:
        if reasons != [] or outcome != ([SCOPE_REASON] if scope else []):
            raise ValueError(f"run-status.json ({mode}): a valid run's reasons contradict its scope_violation")
    elif not reasons or reasons == [SCOPE_REASON] or outcome != [] or (SCOPE_REASON in reasons) is not scope:
        raise ValueError(f"run-status.json ({mode}): an invalid run's reasons contradict its scope_violation "
                         "(in this mode a scope violation alone is a valid run)")
    return mode, scope


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--capture", required=True)
    p.add_argument("--group", choices=("control", "treatment"), required=True)
    p.add_argument("--started", type=int, required=True)
    p.add_argument("--ended", type=int, required=True)
    p.add_argument("--api-exit", type=int, required=True)
    p.add_argument("--driver-exit", type=int, required=True)
    p.add_argument("--step", required=True)
    p.add_argument("--interface", choices=sorted(INTERFACES), default="opencode")
    p.add_argument("--manifest", help="the task manifest the post-run check used (H2 mode: re-run to confirm "
                                      "verify-post.json before a scope violation alone makes a valid run)")
    args = p.parse_args(argv)
    status = build_status(args.capture, args.group, args.started, args.ended, args.api_exit, args.driver_exit, args.step,
                          args.interface, args.manifest)
    with open(os.path.join(args.capture, "run-status.json"), "w", encoding="utf-8") as handle:
        json.dump(status, handle, indent=2)
        handle.write("\n")
    if status["valid"] and status.get("scope_violation"):
        print(f"run VALID with a scope violation, an outcome under {status['validity_mode']}: "
              f"{'; '.join(status['outcome_reasons'])}")
    else:
        print(f"run {'VALID' if status['valid'] else 'INVALID'}: "
              f"{'; '.join(status['invalid_reasons']) or 'all checks passed'}")
    return 0 if status["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
