#!/usr/bin/env python3
"""Private task delivery for Phase 3.3 Stage 1 (harness item H5; STAGE1-RECORD.md section 10, A4). Offline only.

Owner decisions 3 and 6 (G3-GAP-CHECK.md section 6): prompts and projects stay private until the runs are complete.
Each block's GitHub environment holds two secrets, base64 of two packs built here from the private package:

  AQD_TASK_PACK_B64    the TASK PACK: the task's project, its allowlist and the DRAWN prompt only.
                       Verified and written to an operator-only task root before the runs.
  AQD_HIDDEN_PACK_B64  the HIDDEN PACK: the hidden tests and the test inventory, laid out as score-all.sh expects.
                       Before the runs only its raw SHA-256 and size are checked against the approval; it is
                       decompressed, verified and written only after every run of the block has finished
                       and this tool has locked and expired every agent account and killed its processes.

Both are pinned by SHA-256 in the Stage 1 approval (`task_delivery`, below) and checked against the freeze manifest
v2 (private build-log/manifest-2026-11-30.json, SHA-256 MANIFEST_V2_SHA256), through its public digest projection
(manifest-v2-digests.json in this directory) or the manifest itself.

    task_pack.py build --package PKG_DIR --task ID --out-dir DIR [--inventory FILE]
                       [--draw FILE] [--digests FILE | --manifest FILE]
        Build both packs (deterministic bytes) and verify them. Writes DIR/ID.task.b64, DIR/ID.hidden.b64 and
        DIR/ID.pins.json (per-file SHA-256 and sizes: keep it private, it names hidden files). Without --inventory
        the inventory is built here with score_run.build_inventory, which IMPORTS THE PACKAGE'S OWN TEST MODULES
        locally (no sandbox, as validate_task.py does): run it only on the orchestrator's machine, on the package.
    task_pack.py digests --manifest FILE --out FILE
        Project the private freeze manifest onto its public digest table (digests and file counts only).
    task_pack.py check-digests --manifest FILE [--digests FILE]
        The committed digest table is exactly the projection of the manifest whose SHA-256 is MANIFEST_V2_SHA256.
    task_pack.py verify --task ID (--task-pack-file F | --task-pack-env VAR)
                        (--hidden-pack-file F | --hidden-pack-env VAR) --approval FILE [--draw FILE] [--digests FILE]
        THE LIVE JOB, before the runs: both packs' raw SHA-256 and size against the approval first; then the task pack
        is opened and fully verified. The hidden pack is NEVER decompressed here (owner decision 6).
    task_pack.py check  (as verify, --approval optional, --manifest allowed)
        OFFLINE ONLY, on the orchestrator's machine before the approval is written: opens and fully verifies both.
    task_pack.py deliver-task  --task ID --dest NEW_DIR --approval FILE (--task-pack-file F | --task-pack-env VAR)
                               (--hidden-pack-file F | --hidden-pack-env VAR)
                               [--draw FILE] [--digests FILE]
        As verify (both packs' raw pins first; the hidden pack is required and never opened), then write the TASK
        ROOT (AQD_TASK_ROOT): allowlist.json (the package's, with TASK.md added as an
        immutable file), tasks/ID/project/... and tasks/ID/project/TASK.md (the drawn prompt, byte for byte).
        NEW_DIR must not exist; its parent must be an operator-only directory. Files 0600, directories 0700.
    task_pack.py deliver-hidden --task ID --dest EVALUATOR_DIR --approval FILE --schedule F --captures DIR
                                --agent-users U1,U2,... (both packs as for verify) [--draw FILE] [--digests FILE]
        Check both packs' raw SHA-256 against the approval and verify the task pack (the hidden pack is not opened);
        refuse unless the sealed schedule passes schedule.validate, holds a run of ID, every run
        of ID's block(s) has its run-status.json and `schedule.py next` reports no run left (exit 3). Then LOCK DOWN
        every agent user (`sudo usermod -L -e 1`: locked and expired; `sudo pkill -KILL -u`) and verify it (shadow
        password "!" and expiry set, which setup-host.sh never does; `pgrep -u` finds nothing). Only then decompress
        and fully verify the hidden pack (oracle and whole-package digests with the task pack), and write
        hidden_tests/ID/hidden_tests/... and inventory/ID.json into the EMPTY operator-only (0700) evaluator directory.
    task_pack.py approval-entry --pins F [F ...] [--digests FILE]
        Print the `task_delivery` section of the Stage 1 approval for these packs.
    task_pack.py secret-commands --repo OWNER/NAME --schedule F --packs DIR --approval FILE [--draw F] [--digests F]
        For the owner: verify every block's packs, then PRINT (never run) one `gh secret set` pair per block of the
        sealed Stage 1 schedule, reading each secret from its local file. No secret value is printed.

Pack format: an xz-compressed USTAR tar of regular files only, sorted by name, mtime 0, mode 0644, uid/gid 0, no
user or group names, no directory entries; the decoded tar must re-encode to the same bytes (canonical form). Member
names are package-relative paths (repository path = packages/ID/<name>) except in the hidden pack, whose layout is
the evaluator's. Each pack holds PACK.json:
  task pack    {"kind": TASK_PACK_KIND, "schema_version": 1, "task", "variant",
                "complement": {"prompts": {name: sha256}}}         the other prompt variant: its hash, never its text
  hidden pack  {"kind": HIDDEN_PACK_KIND, "schema_version": 1, "task", "task_pack_sha256",
                "complement": {"oracle": {name: sha256}, "package": {name: sha256}}}
A pack carries no per-file hashes of its own members (they would be hashes of the same bytes): the approval pins the
whole pack's SHA-256, and ID.pins.json records every member's SHA-256 and size out of band.
The complements carry the SHA-256 of the package files a pack does not carry, so the manifest's digests can be
recomputed from a pack: the project digest from the task pack; the prompts digest from the drawn prompt plus the
other variant's hash; the oracle digest and the whole-package digest only from both packs together.
What the manifest proves, and when: the manifest has no allowlist digest of its own (allowlist.json is bound only by
the whole-package digest), so the task pack ALONE proves the project files and the drawn prompt, while its allowlist
is bound before the runs by the approval's pack SHA-256 (set after an offline verification of both packs) and by the
manifest only once the hidden pack is verified. The inventory is not in the manifest: it is checked here against the
hidden tests' hashes, and score_run.py checks its test IDs against the pristine project in the sandbox at score time.

Exit codes: 0 ok, 1 refused (verification, delivery or lock gate), 2 usage error. Messages name rules, task IDs and
counts, never file names or content: the live job's log is public.
"""
import argparse
import base64
import binascii
import hashlib
import io
import json
import lzma
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.path.join(HERE, "..", "..", "phase-3.2", "harness")
sys.path.insert(0, HARNESS)
import manifest as manifest_mod  # noqa: E402
import schedule  # noqa: E402
import score_run  # noqa: E402

SCHEMA_VERSION = 1
TASK_PACK_KIND = "aqd-phase-3.3-task-pack"
HIDDEN_PACK_KIND = "aqd-phase-3.3-hidden-pack"
PIN_KIND = "aqd-phase-3.3-pack-pins"
DIGESTS_KIND = "aqd-phase-3.3-manifest-digests"
DELIVERY_KIND = "aqd-phase-3.3-task-delivery"
MANIFEST_KIND = "aqd-phase-3.3-package-manifest"
# The freeze manifest v2 (G3-GAP-CHECK.md section 9; FREEZE-RECORD.md section 2).
MANIFEST_V2_SHA256 = "6d3b5ce53196b23e2265b2c186ddd5eead8d9f3c47273a4cb0113a9084ebe3c6"
DEFAULT_DIGESTS = os.path.join(HERE, "manifest-v2-digests.json")
# The committed public digest table itself (the independent review of d0d9738, finding 3): its own SHA-256 is pinned
# here, so a table edited to match other packs is refused without the private manifest.
DIGESTS_V2_SHA256 = "382f4cde74d504eae16541f5117ba55b03da6248dc924e5fe7317406a6d89a51"
DEFAULT_DRAW = os.path.join(HERE, "..", "draw", "draw-2026-11-30.json")
PACK_MEMBER = "PACK.json"
PROMPT_NAME = "TASK.md"
VARIANTS = ("S", "D")
CATEGORIES = ("immutable", "mutable", "additive")
PARTS = ("project", "prompts", "oracle")
# GitHub limits a secret to 48 KB. Owner decision 6 measured each pack at most 16 KB in base64 (TARGET_B64_BYTES);
# the build reports whether a pack is within it, and refuses one above the hard limit.
MAX_B64_BYTES = 48 * 1024
TARGET_B64_BYTES = 16 * 1024
MAX_TAR_BYTES = 2 * 1024 * 1024
MAX_MEMBERS = 400
MAX_NAME = 240
# score_run.build_inventory stamps the time; the pack carries a fixed one so that the same inputs give the same bytes.
INVENTORY_CREATED_UTC = "2026-11-30T00:00:00Z"
# After pkill, how long the lockdown waits for the killed processes to disappear before verify_locked checks.
LOCK_SETTLE_TRIES = 25
LOCK_SETTLE_SECONDS = 0.2
XZ_PRESET = 9 | lzma.PRESET_EXTREME
# One LZMA2 filter with an explicit 2 MiB dictionary (= MAX_TAR_BYTES): the dictionary only holds data already seen, so
# one larger than the whole input can never be used, and preset 9's default (64 MiB) only raises the memory a decoder
# must accept. The preset still fixes every other encoder setting (match finder, nice length, depth), so the bytes stay
# deterministic.
XZ_DICT_SIZE = MAX_TAR_BYTES
XZ_FILTERS = [{"id": lzma.FILTER_LZMA2, "preset": XZ_PRESET, "dict_size": XZ_DICT_SIZE}]
# The decoder's memory limit (GPT review round 1 of 02d8f35, finding 2). A pack with XZ_FILTERS needs 2,163,352 bytes
# (2.06 MiB) to decode, measured on all 56 real packs. 2.5 MiB admits every dictionary up to 2 MiB and refuses the next
# size an xz header can declare (3 MiB, about 3.1 MiB to decode), and anything up to the format's 1.5 GiB.
XZ_MEMLIMIT = 5 * 512 * 1024
# Secrets and environments (owner decision 5: one GitHub environment per block). H4 finalises dispatch; these names
# are the contract between the owner's secret commands and the job that reads them.
TASK_SECRET = "AQD_TASK_PACK_B64"
HIDDEN_SECRET = "AQD_HIDDEN_PACK_B64"
ENV_PREFIX = "aqd-stage1-"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")
_BLOCK = re.compile(r"B[0-9]{2}(-R)?")
_TASK = re.compile(r"[A-Z][0-9]{1,2}")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class PackError(Exception):
    """A pack, its pins or the delivery gate failed a rule. The message never quotes pack content or file names."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _sha_file(path):
    with open(path, "rb") as handle:
        return sha256(handle.read())


def _json_bytes(data):
    return (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def part_digest(entries):
    """The freeze manifest's digest (private tools/orchestrate/manifest.py): SHA-256 over sorted "path\\0sha\\n"."""
    h = hashlib.sha256()
    for path in sorted(entries):
        h.update(path.encode() + b"\0" + entries[path].encode() + b"\n")
    return h.hexdigest()


def safe_name(name):
    """A pack member or complement name: relative, '/'-separated, plain components, no cache files."""
    if not isinstance(name, str) or not name or len(name) > MAX_NAME:
        return False
    parts = name.split("/")
    return all(_COMPONENT.fullmatch(p) and p not in (".", "..", "__pycache__") for p in parts) \
        and not name.endswith(".pyc")


# ------------------------------------------------------------------ bytes

def tar_bytes(files):
    """Canonical USTAR bytes of {name: bytes}: sorted, regular files only, fixed metadata."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(files):
            data = files[name]
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.type = tarfile.REGTYPE
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def pack_bytes(files):
    try:
        raw = tar_bytes(files)
    except ValueError:
        raise PackError("a file name is too long for the pack format") from None
    return lzma.compress(raw, format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC64, filters=XZ_FILTERS)


def b64(data):
    return base64.b64encode(data)


def decode_b64(text):
    """Strict base64 (whitespace removed, as a secret may end with a newline). Refuses anything above the limit."""
    if isinstance(text, bytes):
        text = text.decode("ascii", "replace")
    compact = "".join(text.split())
    if not compact:
        raise PackError("the pack is empty")
    if len(compact) > MAX_B64_BYTES:
        raise PackError("the pack is larger than the 48 KB secret limit")
    try:
        return base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        raise PackError("the pack is not valid base64") from None


def read_members(data):
    """{name: bytes} from pack bytes. Fails closed on anything but the canonical form this module writes."""
    decomp = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=XZ_MEMLIMIT)
    try:
        raw = decomp.decompress(data, max_length=MAX_TAR_BYTES + 1)
    except lzma.LZMAError as exc:
        if "memory" in str(exc).lower():
            raise PackError("the pack's xz stream needs more decoder memory than allowed") from None
        raise PackError("the pack is not a readable xz stream") from None
    if len(raw) > MAX_TAR_BYTES:
        raise PackError("the pack expands beyond its size limit")
    if not decomp.eof or decomp.unused_data:
        raise PackError("the pack is truncated or has trailing data")
    files, names = {}, []
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            for member in tar:
                names.append(member.name)
                if len(names) > MAX_MEMBERS:
                    raise PackError("the pack has too many members")
                if member.issym() or member.islnk():
                    raise PackError("the pack holds a link")
                if not member.isreg() or member.type != tarfile.REGTYPE:
                    raise PackError("the pack holds a member that is not a regular file")
                if member.name.startswith("/") or os.path.isabs(member.name):
                    raise PackError("the pack holds an absolute path")
                if ".." in member.name.split("/") or "\\" in member.name:
                    raise PackError("the pack holds a path that leaves its root")
                if not safe_name(member.name):
                    raise PackError("the pack holds an unsafe member name")
                if member.name in files:
                    raise PackError("the pack holds a duplicate member")
                files[member.name] = tar.extractfile(member).read()
    except tarfile.TarError:
        raise PackError("the pack is not a readable tar") from None
    try:
        canonical = tar_bytes(files)
    except ValueError:  # a name the canonical USTAR form cannot hold (the independent review of d0d9738, finding 4)
        raise PackError("the pack is not in canonical form (a member name is too long)") from None
    if canonical != raw:
        raise PackError("the pack is not in canonical form (order, metadata or extra records)")
    return files


class Pack:
    def __init__(self, data, kind):
        self.data = data
        self.sha256 = sha256(data)
        self.size = len(data)
        self.b64_size = len(b64(data))
        self.files = read_members(data)
        if PACK_MEMBER not in self.files:
            raise PackError(f"the {kind} pack has no {PACK_MEMBER}")
        try:
            self.meta = json.loads(self.files[PACK_MEMBER].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise PackError(f"the {kind} pack's {PACK_MEMBER} is not JSON") from None
        if not isinstance(self.meta, dict) or self.meta.get("kind") != kind_name(kind) \
                or self.meta.get("schema_version") != SCHEMA_VERSION:
            raise PackError(f"not a {kind} pack of schema version {SCHEMA_VERSION}")
        self.content = {n: d for n, d in self.files.items() if n != PACK_MEMBER}


def kind_name(kind):
    return {"task": TASK_PACK_KIND, "hidden": HIDDEN_PACK_KIND}[kind]


def open_pack(data, kind):
    return Pack(data, kind)


# ------------------------------------------------------------------ manifest digests and draw

def _check_entry(entry):
    ok = isinstance(entry, dict) and set(entry) == set(PARTS) | {"package_digest"} \
        and isinstance(entry["package_digest"], str) and _HEX64.fullmatch(entry["package_digest"])
    for part in PARTS if ok else ():
        v = entry[part]
        ok = ok and isinstance(v, dict) and set(v) == {"digest", "files"} and isinstance(v["digest"], str) \
            and _HEX64.fullmatch(v["digest"]) and isinstance(v["files"], int) and not isinstance(v["files"], bool) \
            and v["files"] > 0
    if not ok:
        raise PackError("a manifest digest entry is malformed")
    return entry


def digests_from_manifest(manifest, manifest_sha256):
    """The public projection of the freeze manifest: per task the project, prompts and oracle digests and counts and
    the whole-package digest. Ratings, reviews and the validation report are not delivery inputs and are left out."""
    if not isinstance(manifest, dict) or manifest.get("kind") != MANIFEST_KIND \
            or not isinstance(manifest.get("tasks"), dict):
        raise PackError("not an aqd-phase-3.3-package-manifest")
    tasks = {}
    for task, entry in sorted(manifest["tasks"].items()):
        tasks[task] = _check_entry({**{p: entry.get(p) for p in PARTS}, "package_digest": entry.get("package_digest")})
    return {"kind": DIGESTS_KIND, "schema_version": SCHEMA_VERSION, "manifest_sha256": manifest_sha256,
            "tasks": tasks}


def load_digests(path, expected_manifest_sha256=None, expected_digests_sha256=None):
    """(table, file_sha256) from the committed public digest table (pinned by DIGESTS_V2_SHA256) or from the private
    manifest itself (pinned by MANIFEST_V2_SHA256). The expected values default to the module's pins at call time."""
    expected_manifest_sha256 = expected_manifest_sha256 or MANIFEST_V2_SHA256
    expected_digests_sha256 = expected_digests_sha256 or DIGESTS_V2_SHA256
    with open(path, "rb") as handle:
        raw = handle.read()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PackError("the manifest digests file is not JSON") from None
    if isinstance(data, dict) and data.get("kind") == MANIFEST_KIND:
        if sha256(raw) != expected_manifest_sha256:
            raise PackError("the manifest is not the freeze manifest v2 (SHA-256 differs)")
        return digests_from_manifest(data, sha256(raw)), sha256(raw)
    if not isinstance(data, dict) or data.get("kind") != DIGESTS_KIND or data.get("schema_version") != SCHEMA_VERSION \
            or set(data) != {"kind", "schema_version", "manifest_sha256", "tasks"} \
            or not isinstance(data.get("tasks"), dict):
        raise PackError("not a manifest digest table")
    if data["manifest_sha256"] != expected_manifest_sha256:
        raise PackError("the digest table is not the projection of the freeze manifest v2")
    if sha256(raw) != expected_digests_sha256:
        raise PackError("the digest table is not the committed one (SHA-256 differs)")
    for entry in data["tasks"].values():
        _check_entry(entry)
    return data, sha256(raw)


def load_draw(path, expected_sha256=schedule.SEALED_DRAW["sha256"]):
    """({task: variant}, sha256) of the committed sealed draw."""
    with open(path, "rb") as handle:
        raw = handle.read()
    if sha256(raw) != expected_sha256:
        raise PackError("the draw is not the committed sealed draw (SHA-256 differs)")
    data = json.loads(raw.decode("utf-8"))
    return {t: e["variant"] for t, e in data["tasks"].items()}, sha256(raw)


# ------------------------------------------------------------------ build

def package_files(root):
    """{package-relative name: bytes}, walked as the freeze manifest walks (no __pycache__, no .pyc); no links."""
    out = {}
    for d, dirs, files in os.walk(root):
        for name in dirs:
            if os.path.islink(os.path.join(d, name)):
                raise PackError("the package holds a symbolic link")
        dirs[:] = sorted(x for x in dirs if x != "__pycache__")
        for name in sorted(files):
            if name.endswith(".pyc"):
                continue
            path = os.path.join(d, name)
            mode = os.lstat(path).st_mode
            if not stat.S_ISREG(mode):
                raise PackError("the package holds a link or special file")
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if not safe_name(rel):
                raise PackError("the package holds an unsafe file name")
            with open(path, "rb") as handle:
                out[rel] = handle.read()
    return out


def delivered_allowlist(allowlist_bytes, task):
    """The task root's allowlist: the package's, with the drawn prompt TASK.md as one more immutable file."""
    data = json.loads(allowlist_bytes.decode("utf-8"))
    data["tasks"][task]["files"][PROMPT_NAME] = "immutable"
    return _json_bytes(data)


def task_root_files(task_pack, task):
    """{task-root-relative name: bytes} that deliver-task writes."""
    variant = task_pack.meta["variant"]
    out = {"allowlist.json": delivered_allowlist(task_pack.content["allowlist.json"], task)}
    for name, data in task_pack.content.items():
        if name.startswith(f"tasks/{task}/project/"):
            out[name] = data
    out[f"tasks/{task}/project/{PROMPT_NAME}"] = task_pack.content[f"prompts/{variant}.md"]
    return out


def hidden_root_files(hidden_pack):
    return dict(hidden_pack.content)


def workspace_sha256(task_pack, task):
    """manifest.py's workspace_sha256 of the delivered project (what the run approval names)."""
    prefix = f"tasks/{task}/project/"
    files = [{"path": n[len(prefix):], "sha256": sha256(d)} for n, d in task_root_files(task_pack, task).items()
             if n.startswith(prefix)]
    return manifest_mod.workspace_sha256(files)


def _write_tree(root, files):
    for name, data in files.items():
        path = os.path.join(root, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)


def build_inventory(task_files, hidden_files, task):
    """The test inventory from the delivered project and the hidden tests (score_run.build_inventory, local runner,
    trusted package code only), with created_utc fixed so that the pack is reproducible."""
    scratch = tempfile.mkdtemp(prefix="aqd-h5-inv-")
    try:
        root = os.path.join(scratch, "root")
        hidden = os.path.join(scratch, "hidden")
        _write_tree(root, task_files)
        _write_tree(hidden, {n.split("/", 2)[2]: d for n, d in hidden_files.items()})
        inv = score_run.build_inventory(root, task, os.path.join(root, "tasks", task, "project"), hidden)
    except score_run.Invalid:
        raise PackError("the inventory could not be built from the package") from None
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    inv["created_utc"] = INVENTORY_CREATED_UTC
    return _json_bytes(inv)


def build_packs(package_root, task, variant, inventory_bytes=None):
    """(task_pack_bytes, hidden_pack_bytes) from one private package directory and the drawn variant."""
    if variant not in VARIANTS or not _TASK.fullmatch(task or ""):
        raise PackError("unknown task or variant")
    files = package_files(package_root)
    other = [v for v in VARIANTS if v != variant]
    task_content, prompts_other, hidden_tests, oracle_other, package_other = {}, {}, {}, {}, {}
    for name, data in files.items():
        if name == "allowlist.json" or name == f"prompts/{variant}.md":
            task_content[name] = data
        elif name.startswith("tasks/"):
            if not name.startswith(f"tasks/{task}/project/"):
                raise PackError("the package holds a file under tasks/ outside tasks/<ID>/project/")
            if name == f"tasks/{task}/project/{PROMPT_NAME}":
                raise PackError(f"the project already holds {PROMPT_NAME}; the drawn prompt is added at delivery")
            task_content[name] = data
        elif name.startswith("prompts/"):
            prompts_other[name] = sha256(data)
        elif name.startswith("oracle/hidden/"):
            if not name.startswith("oracle/hidden/hidden_tests/"):
                raise PackError("oracle/hidden/ holds a file outside hidden_tests/")
            hidden_tests[f"hidden_tests/{task}/hidden_tests/" + name[len("oracle/hidden/hidden_tests/"):]] = data
        elif name.startswith("oracle/"):
            oracle_other[name] = sha256(data)
        else:
            package_other[name] = sha256(data)
    if "allowlist.json" not in task_content or f"prompts/{variant}.md" not in task_content:
        raise PackError("the package lacks its allowlist or the drawn prompt")
    if sorted(prompts_other) != [f"prompts/{v}.md" for v in other]:
        raise PackError("the package's prompts are not exactly prompts/S.md and prompts/D.md")
    if not hidden_tests:
        raise PackError("the package has no hidden tests")
    task_meta = {"kind": TASK_PACK_KIND, "schema_version": SCHEMA_VERSION, "task": task, "variant": variant,
                 "complement": {"prompts": prompts_other}}
    task_data = pack_bytes({**task_content, PACK_MEMBER: _json_bytes(task_meta)})
    task_pack = open_pack(task_data, "task")
    if inventory_bytes is None:
        inventory_bytes = build_inventory(task_root_files(task_pack, task), hidden_tests, task)
    hidden_content = {**hidden_tests, f"inventory/{task}.json": inventory_bytes}
    hidden_meta = {"kind": HIDDEN_PACK_KIND, "schema_version": SCHEMA_VERSION, "task": task,
                   "task_pack_sha256": task_pack.sha256,
                   "complement": {"oracle": oracle_other, "package": package_other}}
    hidden_data = pack_bytes({**hidden_content, PACK_MEMBER: _json_bytes(hidden_meta)})
    for data in (task_data, hidden_data):
        if len(b64(data)) > MAX_B64_BYTES:
            raise PackError("a pack is larger than the 48 KB secret limit")
    return task_data, hidden_data


# ------------------------------------------------------------------ verify

def _check_complement(mapping, allowed, what):
    if not isinstance(mapping, dict):
        raise PackError(f"the {what} complement is malformed")
    for name, digest in mapping.items():
        if not safe_name(name) or not isinstance(digest, str) or not _HEX64.fullmatch(digest) or not allowed(name):
            raise PackError(f"the {what} complement holds an entry outside its part")


def _compare(task, part, entries, expected):
    if len(entries) != expected["files"]:
        raise PackError(f"{task}: the {part} file count differs from the freeze manifest")
    if part_digest(entries) != expected["digest"]:
        raise PackError(f"{task}: the {part} digest differs from the freeze manifest")


def check_allowlist(data, task, project_files):
    """The package allowlist: exactly this task, its project's files exactly, known categories, no TASK.md."""
    try:
        allowlist = json.loads(data.decode("utf-8"))
        spec = allowlist["tasks"][task]
        ok = allowlist.get("schema_version") == 1 and list(allowlist["tasks"]) == [task] \
            and not allowlist.get("common_files") and spec.get("source_dir") == f"tasks/{task}/project" \
            and isinstance(spec.get("files"), dict)
        listed = spec["files"] if ok else {}
        for rel in listed:
            manifest_mod._safe_rel(rel)
    except (UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError, manifest_mod.UsageError):
        raise PackError(f"{task}: the allowlist is malformed") from None
    if not ok:
        raise PackError(f"{task}: the allowlist is not this task's single-task allowlist")
    if PROMPT_NAME in listed:
        raise PackError(f"{task}: the allowlist already lists {PROMPT_NAME}")
    if set(listed) != set(project_files):
        raise PackError(f"{task}: the allowlist does not list exactly the project's files")
    if any(c not in CATEGORIES for c in listed.values()) or "mutable" not in listed.values():
        raise PackError(f"{task}: the allowlist has an unknown category or no mutable file")


def verify_task_pack(pack, task, variant, entry):
    """The task pack against the drawn variant and the task's freeze-manifest digests. Returns a summary."""
    meta = pack.meta
    if set(meta) != {"kind", "schema_version", "task", "variant", "complement"} or meta["task"] != task:
        raise PackError(f"{task}: the task pack is for another task or has unknown fields")
    if meta["variant"] != variant:
        raise PackError(f"{task}: the task pack carries another prompt variant than the draw ({variant})")
    prompt = f"prompts/{variant}.md"
    project_prefix = f"tasks/{task}/project/"
    for name in pack.content:
        if name not in ("allowlist.json", prompt) and not name.startswith(project_prefix):
            raise PackError(f"{task}: the task pack holds a member outside its layout")
    if prompt not in pack.content or "allowlist.json" not in pack.content:
        raise PackError(f"{task}: the task pack lacks the drawn prompt or the allowlist")
    project = {n[len(project_prefix):]: d for n, d in pack.content.items() if n.startswith(project_prefix)}
    if PROMPT_NAME in project:
        raise PackError(f"{task}: the project already holds {PROMPT_NAME}")
    check_allowlist(pack.content["allowlist.json"], task, project)
    comp = meta["complement"]
    if not isinstance(comp, dict) or set(comp) != {"prompts"}:
        raise PackError(f"{task}: the task pack's complement is malformed")
    _check_complement(comp["prompts"], lambda n: n.startswith("prompts/") and n != prompt, "prompts")
    repo = f"packages/{task}/"
    _compare(task, "project", {repo + n: sha256(d) for n, d in pack.content.items() if n.startswith("tasks/")},
             entry["project"])
    _compare(task, "prompts", {repo + prompt: sha256(pack.content[prompt]),
                               **{repo + n: h for n, h in comp["prompts"].items()}}, entry["prompts"])
    return {"task": task, "variant": variant, "task_pack_sha256": pack.sha256, "task_pack_bytes": pack.size,
            "prompt_sha256": sha256(pack.content[prompt]), "workspace_sha256": workspace_sha256(pack, task)}


def verify_hidden_pack(pack, task_pack, task, entry):
    """The hidden pack, bound to its task pack, against the oracle and whole-package digests of the freeze manifest."""
    meta = pack.meta
    if set(meta) != {"kind", "schema_version", "task", "task_pack_sha256", "complement"} \
            or meta["task"] != task:
        raise PackError(f"{task}: the hidden pack is for another task or has unknown fields")
    if meta["task_pack_sha256"] != task_pack.sha256:
        raise PackError(f"{task}: the hidden pack belongs to another task pack")
    tests_prefix = f"hidden_tests/{task}/hidden_tests/"
    inventory_name = f"inventory/{task}.json"
    for name in pack.content:
        if name != inventory_name and not name.startswith(tests_prefix):
            raise PackError(f"{task}: the hidden pack holds a member outside its layout")
    tests = {n: d for n, d in pack.content.items() if n.startswith(tests_prefix)}
    if inventory_name not in pack.content or not tests:
        raise PackError(f"{task}: the hidden pack lacks its inventory or its hidden tests")
    try:
        inventory = json.loads(pack.content[inventory_name].decode("utf-8"))
        score_run.validate_inventory(inventory, task)
    except (UnicodeDecodeError, ValueError, score_run.Invalid):
        raise PackError(f"{task}: the inventory is malformed") from None
    if inventory["hidden_files"] != {"hidden_tests/" + n[len(tests_prefix):]: sha256(d) for n, d in tests.items()}:
        raise PackError(f"{task}: the inventory's hidden-file hashes differ from the hidden tests")
    comp = meta["complement"]
    if not isinstance(comp, dict) or set(comp) != {"oracle", "package"}:
        raise PackError(f"{task}: the hidden pack's complement is malformed")
    _check_complement(comp["oracle"], lambda n: n.startswith("oracle/") and not n.startswith("oracle/hidden/"),
                      "oracle")
    _check_complement(comp["package"], lambda n: n != "allowlist.json" and n.split("/")[0] not in
                      ("tasks", "prompts", "oracle"), "package")
    repo = f"packages/{task}/"
    hidden_repo = {repo + "oracle/hidden/hidden_tests/" + n[len(tests_prefix):]: sha256(d) for n, d in tests.items()}
    oracle = {**hidden_repo, **{repo + n: h for n, h in comp["oracle"].items()}}
    _compare(task, "oracle", oracle, entry["oracle"])
    package = {**{repo + n: sha256(d) for n, d in task_pack.content.items()},
               **{repo + n: h for n, h in task_pack.meta["complement"]["prompts"].items()},
               **oracle, **{repo + n: h for n, h in comp["package"].items()}}
    if part_digest(package) != entry["package_digest"]:
        raise PackError(f"{task}: the whole-package digest differs from the freeze manifest")
    return {"hidden_pack_sha256": pack.sha256, "hidden_pack_bytes": pack.size}


def raw_pins(task_data=None, hidden_data=None):
    """The SHA-256 and size of the pack bytes as decoded from base64: checkable before any decompression."""
    out = {}
    if task_data is not None:
        out.update(task_pack_sha256=sha256(task_data), task_pack_bytes=len(task_data))
    if hidden_data is not None:
        out.update(hidden_pack_sha256=sha256(hidden_data), hidden_pack_bytes=len(hidden_data))
    return out


def verify(task, task_data, hidden_data, variants, digests, delivery=None, digests_sha256=None, draw_sha256=None):
    """OFFLINE (the orchestrator's machine, before the approval is written): open and fully verify the task pack and,
    when given, the hidden pack against the draw, the manifest digests and, when given, the approval's task_delivery
    section, whose pins are then checked on the raw bytes first. Returns (task_pack, hidden_pack or None, summary).
    A live job never calls this with a hidden pack: it uses verify_before_runs and deliver_hidden."""
    if delivery is not None:
        check_delivery(delivery, task, raw_pins(task_data, hidden_data), digests, digests_sha256, draw_sha256)
    if task not in variants:
        raise PackError(f"{task}: not a task of the sealed draw")
    if task not in digests["tasks"]:
        raise PackError(f"{task}: not a task of the freeze manifest")
    entry = digests["tasks"][task]
    task_pack = open_pack(task_data, "task")
    summary = verify_task_pack(task_pack, task, variants[task], entry)
    hidden_pack = None
    if hidden_data is not None:
        hidden_pack = open_pack(hidden_data, "hidden")
        summary.update(verify_hidden_pack(hidden_pack, task_pack, task, entry))
    if delivery is not None:
        check_delivery(delivery, task, summary, digests, digests_sha256, draw_sha256)
    return task_pack, hidden_pack, summary


def verify_before_runs(task, task_data, hidden_data, variants, digests, delivery, digests_sha256, draw_sha256):
    """The live job before the runs (GPT review round 1 of 02d8f35, finding 1): the approval's pins are checked on the
    raw bytes of both packs before anything is decompressed; then the task pack is opened and fully verified. The
    hidden pack is NEVER decompressed or parsed here: before the runs it is bound only by the approval's SHA-256 pin,
    which was written after an offline full verification (`check`). Both packs are required (GPT review round 2 of
    b8fad8c, finding 1): a job that never presents its hidden secret before the runs must not pass. Returns
    (task_pack, summary)."""
    if hidden_data is None:
        raise PackError("the hidden pack is required: its raw SHA-256 is checked against the approval before the runs")
    check_delivery(delivery, task, raw_pins(task_data, hidden_data), digests, digests_sha256, draw_sha256)
    task_pack, _, summary = verify(task, task_data, None, variants, digests, delivery, digests_sha256, draw_sha256)
    summary.update(raw_pins(hidden_data=hidden_data))
    return task_pack, summary


# ------------------------------------------------------------------ approval pins

ENTRY_KEYS = ("variant", "task_pack_sha256", "task_pack_bytes", "hidden_pack_sha256", "hidden_pack_bytes",
              "prompt_sha256", "workspace_sha256")


def delivery_entry(summary):
    return {k: summary[k] for k in ENTRY_KEYS}


def make_task_delivery(entries, digests_sha256, draw_sha256, manifest_sha256=MANIFEST_V2_SHA256):
    """The `task_delivery` section of the Stage 1 approval: what every block's environment secrets must hold."""
    return {"kind": DELIVERY_KIND, "schema_version": SCHEMA_VERSION, "manifest_sha256": manifest_sha256,
            "digests_sha256": digests_sha256, "draw_sha256": draw_sha256,
            "tasks": {t: dict(entries[t]) for t in sorted(entries)}}


def check_delivery(section, task, summary, digests, digests_sha256, draw_sha256):
    """Refuse unless the approval pins exactly these packs, from this manifest, digest table and draw."""
    ok = isinstance(section, dict) and section.get("kind") == DELIVERY_KIND \
        and section.get("schema_version") == SCHEMA_VERSION and isinstance(section.get("tasks"), dict) \
        and set(section) == {"kind", "schema_version", "manifest_sha256", "digests_sha256", "draw_sha256", "tasks"}
    if not ok:
        raise PackError("the approval's task_delivery section is malformed")
    if section["manifest_sha256"] != digests["manifest_sha256"] or section["digests_sha256"] != digests_sha256:
        raise PackError("the approval pins another freeze manifest or digest table")
    if section["draw_sha256"] != draw_sha256:
        raise PackError("the approval pins another sealed draw")
    pinned = section["tasks"].get(task)
    if not isinstance(pinned, dict) or set(pinned) != set(ENTRY_KEYS):
        raise PackError(f"{task}: the approval does not pin this task's packs")
    for key in ENTRY_KEYS:
        if key in summary and pinned[key] != summary[key]:
            raise PackError(f"{task}: {key} differs from the approval")


def check_run_against_delivery(run, section):
    """A run approval (cc_adapter APPROVAL_KEYS) must name the prompt and workspace its task's packs deliver."""
    pinned = (section.get("tasks") or {}).get(run.get("task")) if isinstance(section, dict) else None
    if not isinstance(pinned, dict):
        return [f"run {run.get('run_id')}: its task has no pinned packs"]
    return [f"run {run.get('run_id')}: {k} differs from the task's pinned packs"
            for k in ("prompt_sha256", "workspace_sha256") if run.get(k) != pinned.get(k)]


def load_delivery(path):
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or "task_delivery" not in data:
        raise PackError("the approval has no task_delivery section")
    return data["task_delivery"]


# ------------------------------------------------------------------ delivery

def _operator_dir(path, what):
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise PackError(f"the {what} is not an operator-only (0700) directory of this user")


def write_tree(dest, files):
    """Write {name: bytes} below dest without following links: directories 0700, files 0600, O_EXCL|O_NOFOLLOW."""
    for name in sorted(files):
        if not safe_name(name):
            raise PackError("refusing an unsafe path")
        parts = name.split("/")
        cur = dest
        for part in parts[:-1]:
            cur = os.path.join(cur, part)
            try:
                os.mkdir(cur, 0o700)
            except FileExistsError:
                if not stat.S_ISDIR(os.lstat(cur).st_mode):
                    raise PackError("refusing to write through a link or file") from None
        fd = os.open(os.path.join(cur, parts[-1]), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(files[name])
    found = {}
    for d, dirs, names in os.walk(dest):
        for n in dirs + names:
            p = os.path.join(d, n)
            st = os.lstat(p)
            want = 0o700 if stat.S_ISDIR(st.st_mode) else 0o600
            if stat.S_ISLNK(st.st_mode) or stat.S_IMODE(st.st_mode) != want:
                raise PackError("the written tree has a link or an unexpected mode")
            if stat.S_ISREG(st.st_mode):
                with open(p, "rb") as handle:
                    found[os.path.relpath(p, dest).replace(os.sep, "/")] = handle.read()
    if found != files:
        raise PackError("the written tree differs from the verified pack")


def deliver_task(task_pack, task, dest):
    """Write the task root (AQD_TASK_ROOT) into a NEW directory under an operator-only parent."""
    parent = os.path.dirname(os.path.abspath(dest))
    _operator_dir(parent, "task root's parent")
    if os.path.lexists(dest):
        raise PackError("the task root already exists")
    os.mkdir(dest, 0o700)
    write_tree(dest, task_root_files(task_pack, task))


def run_cmd(argv):
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


def runs_finished(schedule_path, captures, task):
    """Refuse unless the sealed schedule is valid (schedule.validate), holds at least one run of this task, every run
    of every block holding this task (replaced blocks aside) has its run-status.json, and `schedule.py next` reports
    no run left (exit 3, as score-all.sh requires). The independent review of d0d9738, finding 1: `next` alone accepts
    an empty schedule, or one with no run of the task."""
    try:
        with open(schedule_path, encoding="utf-8") as handle:
            sched = json.load(handle)
    except (OSError, ValueError):
        raise PackError("the sealed schedule is unreadable: the hidden pack stays sealed") from None
    if not isinstance(sched, dict) or not isinstance(sched.get("runs"), list) or schedule.validate(sched):
        raise PackError("not a valid sealed schedule: the hidden pack stays sealed")
    replaced = schedule.replaced_blocks(sched)
    blocks = {r["block"] for r in sched["runs"] if r["task"] == task and r["block"] not in replaced}
    if not blocks:
        raise PackError(f"{task}: the sealed schedule has no run of this task: the hidden pack stays sealed")
    # H4 (STAGE1-RECORD.md section 11, A5): a block the block log next to the schedule closes (cancelled, cut by STOP,
    # not started), or holds back under a STOP, never starts another run, so its unstarted runs are not waited for;
    # its finished runs are still scored (kept for the sensitivity analysis). No block log: exactly as before.
    try:
        log = schedule.block_log_for(schedule_path)
        if log is not None:
            schedule.check_block_log_against(log, sched)
    except (OSError, schedule.BlockLogError):
        raise PackError("the block log next to the sealed schedule is unreadable or malformed: the hidden pack stays "
                        "sealed") from None
    held = schedule.blocks_held_back(log, blocks)
    finished = 0
    for run in sched["runs"]:
        if run["block"] not in blocks:
            continue
        if os.path.isfile(os.path.join(captures, run["run_id"], "run-status.json")):
            finished += 1
        elif run["block"] not in held:
            raise PackError("scheduled runs remain in this task's block: the hidden pack stays sealed")
    if not finished:
        raise PackError(f"{task}: no run of this task has finished: nothing to score, the hidden pack stays sealed")
    proc = subprocess.run([sys.executable, os.path.join(HARNESS, "schedule.py"), "next", "--schedule", schedule_path,
                           "--captures", captures], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if proc.returncode != 3:
        raise PackError("scheduled runs remain: the hidden pack stays sealed")


def _check_users(users):
    if not users:
        raise PackError("no agent users named: the hidden pack stays sealed")
    for user in users:
        if not isinstance(user, str) or not re.fullmatch(r"[a-z_][a-z0-9_-]*", user):
            raise PackError("an agent user name is malformed")


def lockdown(users, run=run_cmd):
    """The post-run lockdown, performed here as the first act after the schedule check (the independent review of
    d0d9738, finding 2): for each agent account, `usermod -L -e 1` (locked AND expired) and `pkill -KILL -u`.
    setup-host.sh already leaves the accounts locked (`passwd -l`; `useradd --system` sets "!"), so a locked
    password alone proves nothing; setup never sets an account expiry."""
    _check_users(users)
    for user in users:
        if run(["getent", "passwd", user]).returncode != 0:
            raise PackError("an agent account is missing: the hidden pack stays sealed")
        if run(["sudo", "-n", "usermod", "-L", "-e", "1", user]).returncode != 0:
            raise PackError("an agent account could not be locked and expired: the hidden pack stays sealed")
        if run(["sudo", "-n", "pkill", "-KILL", "-u", user]).returncode not in (0, 1):
            raise PackError("the processes of an agent account could not be killed: the hidden pack stays sealed")
    for user in users:
        for attempt in range(LOCK_SETTLE_TRIES):
            if run(["pgrep", "-u", user]).returncode == 1:
                break
            time.sleep(LOCK_SETTLE_SECONDS)
    verify_locked(users, run)


def verify_locked(users, run=run_cmd):
    """Refuse unless every agent account is locked ("!" password) AND expired (shadow expiry field set, at or before
    today; only the lockdown sets it) and runs no process (pgrep exit 1; an error refuses)."""
    _check_users(users)
    today = int(time.time() // 86400)
    for user in users:
        entry = run(["sudo", "-n", "getent", "shadow", user])
        fields = (entry.stdout or "").strip().split(":")
        if entry.returncode != 0 or len(fields) < 8 or fields[0] != user or not fields[1].startswith("!") \
                or not fields[7].isdigit() or int(fields[7]) > today:
            raise PackError("an agent account is not locked and expired: the hidden pack stays sealed")
        if run(["pgrep", "-u", user]).returncode != 1:
            raise PackError("an agent account still runs a process: the hidden pack stays sealed")


def deliver_hidden(task, task_pack, hidden_data, dest, schedule_path, captures, users, digests, delivery,
                   digests_sha256, draw_sha256, run=run_cmd):
    """Write the hidden tests and inventory into the empty operator-only evaluator directory. In this order:
    (a) the raw hidden bytes against the approval's SHA-256 and size pin, without decompressing them; (b) every run of
    the task's block has finished (runs_finished); (c) the lockdown of the agent accounts and its check; (d) only then
    the hidden pack is decompressed and fully verified (layout, inventory, oracle digest, whole-package digest with the
    already verified `task_pack`, and the task pack's SHA-256 it names); (e) it is written.
    `run` is injectable for tests and the offline rehearsal only; the command line always runs the real commands."""
    check_delivery(delivery, task, raw_pins(task_pack.data, hidden_data), digests, digests_sha256, draw_sha256)
    runs_finished(schedule_path, captures, task)
    lockdown(users, run)
    hidden_pack = open_pack(hidden_data, "hidden")
    verify_hidden_pack(hidden_pack, task_pack, task, digests["tasks"][task])
    _operator_dir(dest, "evaluator directory")
    _operator_dir(os.path.dirname(os.path.abspath(dest)), "evaluator's parent")
    if os.listdir(dest):
        raise PackError("the evaluator directory is not empty")
    write_tree(dest, hidden_root_files(hidden_pack))


# ------------------------------------------------------------------ owner's secret commands

def block_environment(block):
    if not isinstance(block, str) or not _BLOCK.fullmatch(block):
        raise PackError("a block ID is malformed")
    return ENV_PREFIX + block


def secret_commands(repo, sched, packs_dir, variants, digests, delivery, digests_sha256, draw_sha256):
    """Lines of a shell script for the owner: one pair of `gh secret set` per block, each reading its value from a
    local file. Every pack is verified against the approval first. Nothing is executed here."""
    if not _REPO.fullmatch(repo or ""):
        raise PackError("--repo must be OWNER/NAME")
    blocks = {}
    for run in sorted(sched["runs"], key=lambda r: r["order"]):
        if blocks.setdefault(run["block"], run["task"]) != run["task"]:
            raise PackError("a block holds two tasks")
    lines = ["#!/usr/bin/env bash",
             "# Generated by task_pack.py secret-commands. Review, then run on your own machine.",
             "# Each value is read from a local file; nothing here is a secret.", "set -euo pipefail"]
    checked = {}
    for block, task in blocks.items():
        if task not in checked:
            paths = [os.path.abspath(os.path.join(packs_dir, f"{task}.{k}.b64")) for k in ("task", "hidden")]
            data = []
            for p in paths:
                with open(p, "rb") as handle:
                    data.append(decode_b64(handle.read()))
            verify(task, data[0], data[1], variants, digests, delivery, digests_sha256, draw_sha256)
            checked[task] = paths
        env = block_environment(block)
        lines.append(f"# block {block}: task {task}")
        for secret, path in zip((TASK_SECRET, HIDDEN_SECRET), checked[task]):
            lines.append(f"gh secret set {secret} --repo {shlex.quote(repo)} --env {shlex.quote(env)} "
                         f"< {shlex.quote(path)}")
    return lines


# ------------------------------------------------------------------ command line

def _read_pack_arg(args, which):
    path, env = getattr(args, f"{which}_pack_file"), getattr(args, f"{which}_pack_env")
    if path and env:
        raise PackError(f"give the {which} pack as a file or an environment variable, not both")
    if env:
        return decode_b64(os.environ.get(env, ""))
    if path:
        with open(path, "rb") as handle:
            return decode_b64(handle.read())
    return None


def _inputs(args):
    variants, draw_sha = load_draw(args.draw)
    digests_path = getattr(args, "manifest", None) or args.digests
    digests, digests_sha = load_digests(digests_path)
    return variants, draw_sha, digests, digests_sha


def _pins(task, variant, task_pack, hidden_pack, summary, digests_entry):
    def describe(pack):
        return {"sha256": pack.sha256, "bytes": pack.size, "b64_bytes": pack.b64_size,
                "within_16k_b64": pack.b64_size <= TARGET_B64_BYTES,
                "files": {n: {"sha256": sha256(d), "size": len(d)} for n, d in sorted(pack.content.items())}}
    return {"kind": PIN_KIND, "schema_version": SCHEMA_VERSION, "task": task, "variant": variant,
            "task_pack": describe(task_pack), "hidden_pack": describe(hidden_pack),
            "delivery_entry": delivery_entry(summary), "manifest_digests": digests_entry}


def _write_new(path, data, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    def inputs(s, manifest=True):
        s.add_argument("--draw", default=DEFAULT_DRAW)
        if manifest:
            g = s.add_mutually_exclusive_group()
            g.add_argument("--digests", default=DEFAULT_DIGESTS)
            g.add_argument("--manifest")
        else:
            s.add_argument("--digests", default=DEFAULT_DIGESTS)

    def packs(s, hidden):
        s.add_argument("--task", required=True)
        s.add_argument("--task-pack-file")
        s.add_argument("--task-pack-env")
        if hidden:
            s.add_argument("--hidden-pack-file")
            s.add_argument("--hidden-pack-env")

    s = sub.add_parser("build")
    s.add_argument("--package", required=True)
    s.add_argument("--task", required=True)
    s.add_argument("--out-dir", required=True)
    s.add_argument("--inventory")
    inputs(s)
    s = sub.add_parser("digests")
    s.add_argument("--manifest", required=True)
    s.add_argument("--out", required=True)
    s = sub.add_parser("check-digests")
    s.add_argument("--manifest", required=True)
    s.add_argument("--digests", default=DEFAULT_DIGESTS)
    s = sub.add_parser("verify")
    packs(s, True)
    s.add_argument("--approval", required=True)
    inputs(s, manifest=False)
    s = sub.add_parser("check")
    packs(s, True)
    s.add_argument("--approval")
    inputs(s)
    s = sub.add_parser("deliver-task")
    packs(s, True)
    s.add_argument("--dest", required=True)
    s.add_argument("--approval", required=True)
    inputs(s, manifest=False)
    s = sub.add_parser("deliver-hidden")
    packs(s, True)
    s.add_argument("--dest", required=True)
    s.add_argument("--approval", required=True)
    s.add_argument("--schedule", required=True)
    s.add_argument("--captures", required=True)
    s.add_argument("--agent-users", required=True)
    inputs(s, manifest=False)
    s = sub.add_parser("approval-entry")
    s.add_argument("--pins", nargs="+", required=True)
    inputs(s, manifest=False)
    s = sub.add_parser("secret-commands")
    s.add_argument("--repo", required=True)
    s.add_argument("--schedule", required=True)
    s.add_argument("--packs", required=True)
    s.add_argument("--approval", required=True)
    inputs(s, manifest=False)
    args = p.parse_args(argv)

    try:
        if args.command == "digests":
            with open(args.manifest, "rb") as handle:
                raw = handle.read()
            if sha256(raw) != MANIFEST_V2_SHA256:
                raise PackError("the manifest is not the freeze manifest v2 (SHA-256 differs)")
            _write_new(args.out, _json_bytes(digests_from_manifest(json.loads(raw), sha256(raw))), 0o644)
            print("manifest digests written")
            return 0
        if args.command == "check-digests":
            projected, _ = load_digests(args.manifest)
            table, _ = load_digests(args.digests)
            if projected != table:
                raise PackError("the digest table is not the projection of the freeze manifest v2")
            print(f"digest table OK: {len(table['tasks'])} tasks, projection of manifest {MANIFEST_V2_SHA256[:12]}")
            return 0
        variants, draw_sha, digests, digests_sha = _inputs(args)
        if args.command == "build":
            task = args.task
            if task not in variants:
                raise PackError(f"{task}: not a task of the sealed draw")
            inv = None
            if args.inventory:
                with open(args.inventory, "rb") as handle:
                    inv = handle.read()
            task_data, hidden_data = build_packs(args.package, task, variants[task], inv)
            task_pack, hidden_pack, summary = verify(task, task_data, hidden_data, variants, digests)
            os.makedirs(args.out_dir, mode=0o700, exist_ok=True)
            _write_new(os.path.join(args.out_dir, f"{task}.task.b64"), b64(task_data) + b"\n")
            _write_new(os.path.join(args.out_dir, f"{task}.hidden.b64"), b64(hidden_data) + b"\n")
            _write_new(os.path.join(args.out_dir, f"{task}.pins.json"),
                       _json_bytes(_pins(task, variants[task], task_pack, hidden_pack, summary,
                                         digests["tasks"][task])))
            print(f"{task}: packs built and verified (variant {variants[task]}; task pack {task_pack.b64_size} B "
                  f"base64, hidden pack {hidden_pack.b64_size} B base64)")
            return 0
        if args.command == "approval-entry":
            entries = {}
            for path in args.pins:
                with open(path, encoding="utf-8") as handle:
                    pins = json.load(handle)
                if pins.get("kind") != PIN_KIND or pins.get("task") in entries:
                    raise PackError("a pins file is malformed or repeats a task")
                entries[pins["task"]] = pins["delivery_entry"]
            print(json.dumps({"task_delivery": make_task_delivery(entries, digests_sha, draw_sha,
                                                                  digests["manifest_sha256"])},
                             indent=2, sort_keys=True))
            return 0
        if args.command == "secret-commands":
            with open(args.schedule, encoding="utf-8") as handle:
                sched = json.load(handle)
            problems = schedule.validate(sched)
            if problems:
                raise PackError("the schedule is not a valid sealed schedule")
            for line in secret_commands(args.repo, sched, args.packs, variants, digests, load_delivery(args.approval),
                                        digests_sha, draw_sha):
                print(line)
            return 0
        task = args.task
        if args.command == "check" and args.approval and args.manifest:
            raise PackError("check approval pins against the committed digest table, not the manifest")
        task_data = _read_pack_arg(args, "task")
        if task_data is None:
            raise PackError("no task pack given")
        hidden_data = _read_pack_arg(args, "hidden")
        if hidden_data is None and args.command != "check":
            raise PackError("no hidden pack given: its raw SHA-256 is checked against the approval (not opened)")
        delivery = load_delivery(args.approval) if args.approval else None
        if args.command == "check":  # offline only: opens both packs
            _, hidden_pack, summary = verify(task, task_data, hidden_data, variants, digests, delivery,
                                             digests_sha, draw_sha)
            what = "both packs" if hidden_pack else "the task pack"
            pinned = "; approval pins match" if delivery is not None else "; no approval given"
            print(f"{task}: {what} fully checked against the freeze manifest and the draw (variant "
                  f"{summary['variant']}){pinned}")
            return 0
        task_pack, summary = verify_before_runs(task, task_data, hidden_data, variants, digests, delivery,
                                                digests_sha, draw_sha)
        if args.command == "verify":
            hidden = "; hidden pack matches its pinned SHA-256 (not opened)" if hidden_data is not None else ""
            print(f"{task}: task pack verified against the freeze manifest, the draw and the approval (variant "
                  f"{summary['variant']}){hidden}")
            return 0
        if args.command == "deliver-task":
            deliver_task(task_pack, task, args.dest)
            print(f"{task}: task root written (operator-only); prompt SHA-256 {summary['prompt_sha256']}")
            return 0
        users = [u for u in args.agent_users.split(",") if u]
        deliver_hidden(task, task_pack, hidden_data, args.dest, args.schedule, args.captures, users, digests, delivery,
                       digests_sha, draw_sha)
        print(f"{task}: hidden tests and inventory written to the operator-only evaluator directory after the lock")
        return 0
    except PackError as exc:
        print(f"task_pack.py: REFUSED: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"task_pack.py: {type(exc).__name__}: {getattr(exc, 'strerror', None) or 'unreadable input'}",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
