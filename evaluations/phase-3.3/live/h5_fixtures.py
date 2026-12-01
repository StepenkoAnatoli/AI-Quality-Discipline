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
