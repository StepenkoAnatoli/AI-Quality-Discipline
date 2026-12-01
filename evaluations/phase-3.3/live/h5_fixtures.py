"""Synthetic task packages for the H5 tests and rehearsal (task_pack.py). Nothing here comes from a private package.

The fixtures reuse two real task IDs, E5 and H6, only because the committed sealed draw pins each task's prompt
variant (E5: S, H6: D) and task_pack.py checks every pack against that draw. Their content is invented: a two-line
clamp function with one bug. The freeze-manifest digests are computed here with an independent implementation of the
private manifest's rule (SHA-256 over sorted "repo-path\\0sha256\\n" lines, keyed by repo-relative path), and the
digest table claims the real manifest's SHA-256, as the committed table does.
"""
import hashlib
import json
import os

import task_pack as tp

DRAW = tp.DEFAULT_DRAW
TASK_S, TASK_D = "E5", "H6"  # variants S and D in the committed sealed draw

PRISTINE_OPS = "def clamp(value, low, high):\n    return max(low, value)\n"
REFERENCE_OPS = "def clamp(value, low, high):\n    return max(low, min(high, value))\n"
MUTANT_OPS = "def clamp(value, low, high):\n    return max(low, min(high - 1, value))\n"


def package_tree(task):
    """{package-relative path: text} of one synthetic package in the private layout."""
    project = f"tasks/{task}/project"
    files = {
        "task.json": json.dumps({"kind": "aqd-phase-3.3-task-package", "schema_version": 1, "task": task,
                                 "mutation_seed": 1, "tier_target": "easy"}) + "\n",
        "BUILD-NOTES.md": "Synthetic fixture package for the H5 tests.\n",
        "prompts/S.md": f"# Task: fixture {task} (specified)\n\nFix calc/ops.py so clamp respects the upper bound.\n",
        "prompts/D.md": f"# Task: fixture {task} (discovered)\n\nclamp in calc/ops.py misbehaves; fix it.\n",
        f"{project}/README.md": "Fixture calculator. Tests: python3 -m unittest discover -s tests -t . -v\n",
        f"{project}/calc/__init__.py": "",
        f"{project}/calc/ops.py": PRISTINE_OPS,
        f"{project}/calc/cli.py": "from calc.ops import clamp\n\n\ndef main(value):\n    return clamp(value, 0, 10)\n",
        f"{project}/tests/__init__.py": "",
        f"{project}/tests/additive/__init__.py": "",
        f"{project}/tests/baseline/__init__.py": "",
        f"{project}/tests/baseline/test_ops_baseline.py": (
            "import unittest\n\nfrom calc.ops import clamp\n\n\nclass Baseline(unittest.TestCase):\n"
            "    def test_low(self):\n        self.assertEqual(clamp(-5, 0, 10), 0)\n"),
        "oracle/hidden/hidden_tests/__init__.py": "",
        "oracle/hidden/hidden_tests/test_ops_hidden.py": (
            "import unittest\n\nfrom calc.ops import clamp\n\n\nclass Hidden(unittest.TestCase):\n"
            "    def test_H01_upper_bound(self):\n        self.assertEqual(clamp(15, 0, 10), 10)\n\n"
            "    def test_H02_inside(self):\n        self.assertEqual(clamp(4, 0, 10), 4)\n\n"
            "    def test_H03_at_the_bound(self):\n        self.assertEqual(clamp(10, 0, 10), 10)\n"),
        "oracle/reference/calc/ops.py": REFERENCE_OPS,
        "oracle/mutants/off-by-one/calc/ops.py": MUTANT_OPS,
        "oracle/source-map.json": json.dumps({"kind": "aqd-phase-3.3-source-map", "schema_version": 1,
                                              "checks": {}}) + "\n",
    }
    allowlist = {"schema_version": 1, "description": "fixture", "additive_dirs": ["tests/additive"],
                 "protected_dirs": ["tests/baseline"], "tolerated_artifacts": ["__pycache__"], "common_files": {},
                 "tasks": {task: {"title": "fixture", "source_dir": project, "files": {
                     "README.md": "immutable", "calc/__init__.py": "immutable", "calc/ops.py": "mutable",
                     "calc/cli.py": "immutable", "tests/__init__.py": "immutable",
                     "tests/additive/__init__.py": "additive", "tests/baseline/__init__.py": "immutable",
                     "tests/baseline/test_ops_baseline.py": "immutable"}}}}
    files["allowlist.json"] = json.dumps(allowlist, indent=2) + "\n"
    return files


def write_package(repo_root, task, tree=None):
    """Write the package at repo_root/packages/<task>/ and return its directory."""
    pkg = os.path.join(repo_root, "packages", task)
    for rel, text in (tree or package_tree(task)).items():
        path = os.path.join(pkg, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    return pkg


def _tree(repo_root, sub):
    out = {}
    for d, dirs, files in os.walk(os.path.join(repo_root, sub)):
        dirs[:] = sorted(x for x in dirs if x != "__pycache__")
        for f in sorted(files):
            if not f.endswith(".pyc"):
                p = os.path.join(d, f)
                with open(p, "rb") as handle:
                    out[os.path.relpath(p, repo_root).replace(os.sep, "/")] = hashlib.sha256(handle.read()).hexdigest()
    return out


def _digest(files):
    h = hashlib.sha256()
    for k in sorted(files):
        h.update(k.encode() + b"\0" + files[k].encode() + b"\n")
    return h.hexdigest()


def manifest_entry(repo_root, task):
    entry = {}
    for part, sub in (("project", "tasks"), ("prompts", "prompts"), ("oracle", "oracle")):
        files = _tree(repo_root, f"packages/{task}/{sub}")
        entry[part] = {"digest": _digest(files), "files": len(files)}
    entry["package_digest"] = _digest(_tree(repo_root, f"packages/{task}"))
    return entry


def write_digests(repo_root, tasks, path):
    """A digest table for synthetic packages, claiming the real manifest's SHA-256 as the committed table does."""
    table = {"kind": tp.DIGESTS_KIND, "schema_version": 1, "manifest_sha256": tp.MANIFEST_V2_SHA256,
             "tasks": {t: manifest_entry(repo_root, t) for t in tasks}}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(table, handle, indent=2, sort_keys=True)
    return table


def write_manifest(repo_root, tasks, path):
    """A synthetic full manifest (the private file's shape); returns its SHA-256."""
    tasks_out = {}
    for t in tasks:
        e = manifest_entry(repo_root, t)
        e.update(ratings={"digest": "0" * 64, "files": 1}, reviews={"digest": "1" * 64, "files": 1},
                 validation_report="validation/x.json", validation_report_sha256=None)
        tasks_out[t] = e
    data = {"kind": tp.MANIFEST_KIND, "schema_version": 1, "repo_head_at_creation": "0" * 40,
            "validator_sha256": "2" * 64, "scorer_sha256": "3" * 64, "tasks": tasks_out}
    raw = (json.dumps(data, indent=1, sort_keys=True) + "\n").encode()
    with open(path, "wb") as handle:
        handle.write(raw)
    return hashlib.sha256(raw).hexdigest()


# The command line pins the committed digest table by SHA-256 (DIGESTS_V2_SHA256). A synthetic table cannot match
# it, so the tests and the rehearsal run the real task_pack.main in a subprocess with that one pin replaced by the
# synthetic table's hash. Everything else (argument parsing, environment variables, exit codes) is the real code.
_PINNED_MAIN = ("import sys; sys.path.insert(0, sys.argv[1]); import task_pack as tp; "
                "tp.DIGESTS_V2_SHA256 = sys.argv[2]; sys.exit(tp.main(sys.argv[3:]))")


def cli(args, digests_sha256=None, env=None):
    import subprocess
    import sys
    argv = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "task_pack.py")] + list(args)
    if digests_sha256:
        argv = [sys.executable, "-c", _PINNED_MAIN, os.path.dirname(os.path.abspath(__file__)), digests_sha256] \
            + list(args)
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)


def file_sha256(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def stage1_schedule(seed="00ff"):
    """A real `schedule.py stage1` schedule from the committed sealed draw (throwaway seed, dummy model)."""
    import schedule
    with open(DRAW, "rb") as handle:
        raw = handle.read()
    return schedule.make_stage1_schedule(seed, ["anthropic/test-model#medium"], json.loads(raw),
                                         hashlib.sha256(raw).hexdigest())


class FakeHost:
    """The agent accounts of a host as `getent`, `usermod`, `pkill` and `pgrep` (through `sudo -n`) report them.

    The starting shadow entry is what setup-host.sh leaves (checked with real `useradd -R --system` and `passwd -l`
    in a scratch chroot, 2026-12-01): "aqd-a:!:20788::::::" -- password locked, no expiry. `passwd -S` already reports
    "L" in that state, which is why the gate does not use it. `usermod -L -e 1` sets the expiry field to 1, as the
    real tool does ("aqd-a:!:20788:::::1:"). Knobs model a sudo refusal, a usermod that changes nothing, and a
    process that survives the kill."""

    def __init__(self, users, sudo_ok=True, usermod_effective=True, kill_works=True, running=True):
        self.shadow = {u: f"{u}:!:20788::::::" for u in users}
        self.procs = {u: running for u in users}
        self.sudo_ok, self.usermod_effective, self.kill_works = sudo_ok, usermod_effective, kill_works
        self.calls = []

    def __call__(self, argv):
        import subprocess
        self.calls.append(list(argv))
        user = argv[-1]

        def done(code, out=""):
            return subprocess.CompletedProcess(argv, code, out)
        if argv[:2] == ["getent", "passwd"]:
            return done(0 if user in self.shadow else 2, f"{user}:x:999:999::/nonexistent:/usr/sbin/nologin\n")
        if argv[:2] == ["sudo", "-n"] and not self.sudo_ok:
            return done(1)
        if argv[:3] == ["sudo", "-n", "usermod"]:
            if user not in self.shadow:
                return done(6)
            if self.usermod_effective:
                fields = self.shadow[user].split(":")
                if "-L" in argv and not fields[1].startswith("!"):
                    fields[1] = "!" + fields[1]
                if "-e" in argv:
                    fields[7] = argv[argv.index("-e") + 1]
                self.shadow[user] = ":".join(fields)
            return done(0)
        if argv[:3] == ["sudo", "-n", "pkill"]:
            was = self.procs.get(user, False)
            if self.kill_works:
                self.procs[user] = False
            return done(0 if was else 1)
        if argv[:4] == ["sudo", "-n", "getent", "shadow"]:
            return done(0, self.shadow[user] + "\n") if user in self.shadow else done(2)
        if argv[:4] == ["sudo", "-n", "passwd", "-S"]:
            return done(0, f"{user} L 2026-12-01 -1 -1 -1 -1\n")
        if argv[0] == "pgrep":
            return done(0 if self.procs.get(user) else 1)
        return done(127)
