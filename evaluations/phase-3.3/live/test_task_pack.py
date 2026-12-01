"""Tests for task_pack.py (harness item H5; STAGE1-RECORD.md section 10, A4): deterministic packs, verification
against the freeze manifest's digests, the draw and the approval pins, safe delivery, the lock gate for the hidden
pack, the owner's secret commands, and AQD_TASK_ROOT. Synthetic fixture packages only (h5_fixtures.py); no secret,
no network, no model."""
import copy
import io
import json
import lzma
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

LIVE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, LIVE)
import h5_fixtures as fx  # noqa: E402
import rehearse_h5  # noqa: E402
import task_pack as tp  # noqa: E402

HARNESS = os.path.abspath(tp.HARNESS)
PHASE32 = os.path.dirname(HARNESS)
# SHA-256 of the three harness scripts at 1fb0481, before H5. With AQD_TASK_ROOT taken back out (the lib.sh default
# line removed, $AQD_TASK_ROOT read as $AQD_PHASE_ROOT), the current scripts must be these bytes.
BEFORE_H5 = {"lib.sh": "a04db7321e112467a8436592e82f40bba9e98c71fae6b5b8a04a6d1e2150b3f6",
             "setup-host.sh": "e06e493f1aa0868954302316e6ad5805e0fde5ce57645210d9e4bb748d3d3e5b",
             "score-all.sh": "654fc36c01658a287ff0cc6f834ecfc072ec490e181dee46ece7c852023bad41"}


def raw_pack(entries, compress=True):
    """A pack written by hand, for refusals: entries are TarInfo-like dicts {name, data, type, linkname, mtime}."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for e in entries:
            info = tarfile.TarInfo(e["name"])
            data = e.get("data", b"")
            info.type = e.get("type", tarfile.REGTYPE)
            info.linkname = e.get("linkname", "")
            info.size = len(data) if info.type == tarfile.REGTYPE else 0
            info.mtime = e.get("mtime", 0)
            info.mode = e.get("mode", 0o644)
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(data) if info.type == tarfile.REGTYPE else None)
    raw = buf.getvalue()
    return lzma.compress(raw, format=lzma.FORMAT_XZ, filters=tp.XZ_FILTERS) if compress else raw


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        os.chmod(self.tmp, 0o700)
        self.repo = os.path.join(self.tmp, "private")
        for t in (fx.TASK_S, fx.TASK_D):
            fx.write_package(self.repo, t)
        self.digests_path = os.path.join(self.tmp, "digests.json")
        fx.write_digests(self.repo, [fx.TASK_S, fx.TASK_D], self.digests_path)
        self.variants, self.draw_sha = tp.load_draw(fx.DRAW)
        # The synthetic table stands in for the committed one: its hash replaces the pin for this test only.
        with mock.patch.object(tp, "DIGESTS_V2_SHA256", fx.file_sha256(self.digests_path), create=True):
            self.digests, self.digests_sha = tp.load_digests(self.digests_path)

    def pkg(self, task=fx.TASK_S):
        return os.path.join(self.repo, "packages", task)

    def build(self, task=fx.TASK_S, variant=None):
        return tp.build_packs(self.pkg(task), task, variant or self.variants[task])

    def verify(self, task_data, hidden_data=None, task=fx.TASK_S, digests=None, delivery=None):
        return tp.verify(task, task_data, hidden_data, self.variants, digests or self.digests, delivery,
                         self.digests_sha, self.draw_sha)

    def delivery_for(self, task=fx.TASK_S):
        t, h = self.build(task)
        _, _, summary = self.verify(t, h, task=task)
        return tp.make_task_delivery({task: tp.delivery_entry(summary)}, self.digests_sha, self.draw_sha)

    def refused(self, fn, needle):
        with self.assertRaises(tp.PackError) as ctx:
            fn()
        self.assertIn(needle, str(ctx.exception))

    def members(self, data):
        return tp.read_members(data)

    def repack(self, data, change):
        files = self.members(data)
        change(files)
        return tp.pack_bytes(files)

    def repack_meta(self, data, change):
        def edit(files):
            meta = json.loads(files[tp.PACK_MEMBER])
            change(meta)
            files[tp.PACK_MEMBER] = tp._json_bytes(meta)
        return self.repack(data, edit)


class DeterminismTests(Fixture):
    def test_the_same_package_gives_the_same_bytes(self):
        a = self.build()
        b = self.build()
        self.assertEqual(a, b)
        copy_root = os.path.join(self.tmp, "copy")
        fx.write_package(copy_root, fx.TASK_S)
        os.utime(os.path.join(copy_root, "packages", fx.TASK_S, "allowlist.json"), (1, 1))  # mtimes do not matter
        self.assertEqual(tp.build_packs(os.path.join(copy_root, "packages", fx.TASK_S), fx.TASK_S, "S"), a)

    def test_members_have_fixed_metadata_and_order(self):
        task, _ = self.build()
        raw = lzma.decompress(task)
        with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
            infos = tar.getmembers()
        self.assertEqual([i.name for i in infos], sorted(i.name for i in infos))
        for i in infos:
            self.assertEqual((i.mtime, i.mode, i.uid, i.gid, i.uname, i.gname, i.type),
                             (0, 0o644, 0, 0, "", "", tarfile.REGTYPE))

    def test_cache_files_in_the_package_are_ignored_as_the_manifest_ignores_them(self):
        a = self.build()
        cache = os.path.join(self.pkg(), "tasks", fx.TASK_S, "project", "calc", "__pycache__")
        os.makedirs(cache)
        with open(os.path.join(cache, "ops.cpython-312.pyc"), "wb") as h:
            h.write(b"\0")
        self.assertEqual(self.build(), a)

    def test_the_task_pack_carries_only_the_drawn_prompt(self):
        task, hidden = self.build()
        names = set(self.members(task))
        self.assertIn("prompts/S.md", names)
        self.assertNotIn("prompts/D.md", names)
        self.assertFalse(any(n.startswith("oracle/") for n in names))
        meta = json.loads(self.members(task)[tp.PACK_MEMBER])
        self.assertEqual(list(meta["complement"]["prompts"]), ["prompts/D.md"])
        hidden_names = set(self.members(hidden))
        self.assertEqual({n.split("/")[0] for n in hidden_names}, {"hidden_tests", "inventory", tp.PACK_MEMBER})
        oracle = json.loads(self.members(hidden)[tp.PACK_MEMBER])["complement"]["oracle"]
        self.assertNotIn("prompts", json.dumps(oracle))


class RoundTripTests(Fixture):
    def test_verify_deliver_and_layout(self):
        for task in (fx.TASK_S, fx.TASK_D):
            with self.subTest(task=task):
                t, h = self.build(task)
                tpk, hpk, summary = self.verify(t, h, task=task)
                variant = self.variants[task]
                tree = fx.package_tree(task)
                self.assertEqual(summary["prompt_sha256"], tp.sha256(tree[f"prompts/{variant}.md"].encode()))
                parent = os.path.join(self.tmp, f"op-{task}")
                os.mkdir(parent, 0o700)
                root = os.path.join(parent, "task-root")
                tp.deliver_task(tpk, task, root)
                project = os.path.join(root, "tasks", task, "project")
                with open(os.path.join(project, "TASK.md"), encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), tree[f"prompts/{variant}.md"])
                for rel, text in tree.items():
                    if rel.startswith(f"tasks/{task}/project/"):
                        with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as fh:
                            self.assertEqual(fh.read(), text)
                with open(os.path.join(root, "allowlist.json"), encoding="utf-8") as fh:
                    allowlist = json.load(fh)
                self.assertEqual(allowlist["tasks"][task]["files"]["TASK.md"], "immutable")
                # manifest.py (setup-host.sh) on the task root: every file present, the workspace hash pinned
                import manifest as manifest_mod
                self.assertEqual(manifest_mod.check_sources(root), [])
                built = manifest_mod.build(root, task)
                self.assertEqual(built["workspace_sha256"], summary["workspace_sha256"])
                for d, dirs, files in os.walk(root):
                    self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
                    for f in files:
                        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, f)).st_mode), 0o600)
                ev = os.path.join(parent, "evaluator")
                os.mkdir(ev, 0o700)
                tp.write_tree(ev, tp.hidden_root_files(hpk))
                self.assertTrue(os.path.isdir(os.path.join(ev, "hidden_tests", task, "hidden_tests")))
                with open(os.path.join(ev, "inventory", f"{task}.json"), encoding="utf-8") as fh:
                    inv = json.load(fh)
                import score_run
                self.assertEqual(score_run.hidden_file_hashes(os.path.join(ev, "hidden_tests", task)),
                                 inv["hidden_files"])
                self.assertEqual(inv["created_utc"], tp.INVENTORY_CREATED_UTC)

    def test_base64_round_trip_tolerates_a_trailing_newline_only(self):
        t, _ = self.build()
        text = tp.b64(t).decode() + "\n"
        self.assertEqual(tp.decode_b64(text), t)
        self.refused(lambda: tp.decode_b64(text[:-5] + "!!!!\n"), "not valid base64")
        self.refused(lambda: tp.decode_b64(""), "empty")

    def test_the_full_manifest_and_the_digest_table_give_the_same_entry(self):
        path = os.path.join(self.tmp, "manifest.json")
        sha = fx.write_manifest(self.repo, [fx.TASK_S, fx.TASK_D], path)
        table, file_sha = tp.load_digests(path, expected_manifest_sha256=sha)
        self.assertEqual(file_sha, sha)
        self.assertEqual(table["tasks"], self.digests["tasks"])
        t, h = self.build()
        self.verify(t, h, digests=table)
        self.refused(lambda: tp.load_digests(path), "not the freeze manifest v2")


class VerifyRefusalTests(Fixture):
    """Each rule of the verifier, broken once."""

    def test_container_refusals(self):
        good = self.members(self.build()[0])
        reg = [{"name": n, "data": d} for n, d in sorted(good.items())]
        cases = {
            "path traversal": (reg + [{"name": "tasks/../../x", "data": b"x"}], "leaves its root"),
            "absolute path": (reg + [{"name": "/etc/x", "data": b"x"}], "absolute path"),
            "symlink": (reg + [{"name": "tasks/E5/project/link", "type": tarfile.SYMTYPE, "linkname": "/etc"}],
                        "holds a link"),
            "hard link": (reg + [{"name": "tasks/E5/project/hard", "type": tarfile.LNKTYPE,
                                  "linkname": "allowlist.json"}], "holds a link"),
            "directory": (reg + [{"name": "tasks/E5/project/dir", "type": tarfile.DIRTYPE}], "not a regular file"),
            "fifo": (reg + [{"name": "tasks/E5/project/fifo", "type": tarfile.FIFOTYPE}], "not a regular file"),
            "duplicate": (reg + [reg[0]], "duplicate member"),
            "cache file": (reg + [{"name": "tasks/E5/project/calc/x.pyc", "data": b"x"}], "unsafe member name"),
            "cache directory": (reg + [{"name": "tasks/E5/project/calc/__pycache__/x.py", "data": b"x"}],
                                "unsafe member name"),
            "hidden name": (reg + [{"name": "tasks/E5/project/.env", "data": b"x"}], "unsafe member name"),
            "backslash": (reg + [{"name": "tasks/E5/project/a\\b", "data": b"x"}], "leaves its root"),
            "unsorted": (list(reversed(reg)), "canonical form"),
            "mtime": ([dict(reg[0], mtime=5)] + reg[1:], "canonical form"),
            "mode": ([dict(reg[0], mode=0o755)] + reg[1:], "canonical form"),
        }
        for name, (entries, needle) in cases.items():
            with self.subTest(name):
                self.refused(lambda: tp.read_members(raw_pack(entries)), needle)

    def test_long_member_names_are_refused_not_crashed(self):
        """The independent review of d0d9738, finding 4: a GNU or PAX long name is a refusal (exit 1), not a crash."""
        good = self.members(self.build()[0])
        long_name = "tasks/E5/project/" + "d" * 180 + ".py"  # one component longer than USTAR can hold
        self.assertEqual(len(long_name), 200)
        self.assertLessEqual(len(long_name), tp.MAX_NAME)
        for fmt in (tarfile.GNU_FORMAT, tarfile.PAX_FORMAT):
            with self.subTest(fmt=fmt):
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w", format=fmt) as tar:
                    for name, data in sorted({**good, long_name: b"x"}.items()):
                        info = tarfile.TarInfo(name)
                        info.size, info.mtime, info.mode, info.uname, info.gname = len(data), 0, 0o644, "", ""
                        tar.addfile(info, io.BytesIO(data))
                data = lzma.compress(buf.getvalue(), format=lzma.FORMAT_XZ, filters=tp.XZ_FILTERS)
                self.refused(lambda: tp.read_members(data), "canonical form")
                path = os.path.join(self.tmp, f"long-{fmt}.b64")
                with open(path, "wb") as fh:
                    fh.write(tp.b64(data))
                p = fx.cli(["check", "--task", fx.TASK_S, "--task-pack-file", path, "--digests", self.digests_path,
                            "--draw", fx.DRAW], digests_sha256=self.digests_sha)
                self.assertEqual(p.returncode, 1, p.stderr)
        self.refused(lambda: tp.pack_bytes({long_name: b""}), "too long")

    def test_the_xz_decoder_has_a_memory_limit(self):
        """GPT review round 1 of 02d8f35, finding 2: a stream declaring a dictionary above XZ_MEMLIMIT is refused."""
        import zlib
        data = bytearray(self.build()[0])
        size = (data[12] + 1) * 4                       # the block header follows the 12-byte stream header
        self.assertEqual((data[14], data[15]), (0x21, 0x01))  # one LZMA2 filter, one property byte: the dictionary
        data[16] = 32                                   # 2 << (32 // 2 + 11) = 256 MiB
        data[12 + size - 4:12 + size] = zlib.crc32(bytes(data[12:12 + size - 4])).to_bytes(4, "little")
        self.refused(lambda: tp.read_members(bytes(data)), "more decoder memory than allowed")
        path = os.path.join(self.tmp, "big-dictionary.b64")
        with open(path, "wb") as fh:
            fh.write(tp.b64(bytes(data)))
        p = fx.cli(["check", "--task", fx.TASK_S, "--task-pack-file", path, "--digests", self.digests_path,
                    "--draw", fx.DRAW], digests_sha256=self.digests_sha)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("decoder memory", p.stderr)
        self.assertGreaterEqual(tp.XZ_MEMLIMIT, 2163352)  # the measured need of every real pack (2 MiB dictionary)
        self.assertLess(tp.XZ_MEMLIMIT, 3 * 1024 * 1024)
        # a stream from the library's default preset (8 MiB dictionary) is refused too
        self.refused(lambda: tp.read_members(lzma.compress(tp.tar_bytes({"a": b"x"}), format=lzma.FORMAT_XZ)),
                     "more decoder memory than allowed")

    def test_the_builder_declares_a_dictionary_of_at_most_max_tar_bytes(self):
        """A preset regression (preset 9 alone declares 64 MiB) is caught: every pack's LZMA2 filter declares at most
        MAX_TAR_BYTES, and the packs decode within the limit."""
        for data in self.build() + self.build(fx.TASK_D):
            self.assertEqual(data[:6], b"\xfd7zXZ\0")
            self.assertEqual((data[14], data[15]), (0x21, 0x01))  # LZMA2, one property byte
            code = data[16]
            dict_size = (2 | (code & 1)) << (code // 2 + 11)
            self.assertLessEqual(dict_size, tp.MAX_TAR_BYTES)
            self.assertEqual(dict_size, tp.XZ_DICT_SIZE)
            tp.read_members(data)

    def test_stream_refusals(self):
        good = self.build()[0]
        self.refused(lambda: tp.read_members(good[:-10]), "")
        self.refused(lambda: tp.read_members(good + good), "trailing data")
        self.refused(lambda: tp.read_members(b"not an xz stream " * 4), "not a readable xz")
        bomb = lzma.compress(b"\0" * (tp.MAX_TAR_BYTES + 10240), format=lzma.FORMAT_XZ, filters=tp.XZ_FILTERS)
        self.refused(lambda: tp.read_members(bomb), "beyond its size limit")
        not_tar = lzma.compress(b"x" * 1024, format=lzma.FORMAT_XZ, filters=tp.XZ_FILTERS)
        self.refused(lambda: tp.read_members(not_tar), "")
        self.refused(lambda: tp.decode_b64("A" * (tp.MAX_B64_BYTES + 4)), "48 KB")
        many = [{"name": f"tasks/E5/project/f{i:04d}", "data": b""} for i in range(tp.MAX_MEMBERS + 1)]
        self.refused(lambda: tp.read_members(raw_pack(many)), "too many members")

    def test_oversized_package_is_refused_at_build(self):
        big = os.path.join(self.pkg(), "tasks", fx.TASK_S, "project", "calc", "blob.py")
        with open(big, "wb") as h:
            h.write(os.urandom(40 * 1024))
        self.refused(self.build, "48 KB")

    def test_task_pack_layout_and_manifest(self):
        t, h = self.build()
        prompt = "prompts/S.md"
        proj = f"tasks/{fx.TASK_S}/project/"
        cases = {
            "extra file": (lambda f: f.__setitem__(proj + "calc/extra.py", b"x = 1\n"), "allowlist does not list"),
            "extra outside layout": (lambda f: f.__setitem__("oracle/reference/calc/ops.py", b"x"),
                                     "outside its layout"),
            "missing file": (lambda f: f.pop(proj + "calc/cli.py"), "allowlist does not list"),
            "missing prompt": (lambda f: f.pop(prompt), "lacks the drawn prompt"),
            "modified project": (lambda f: f.__setitem__(proj + "calc/cli.py", b"changed\n"), "project digest"),
            "modified prompt": (lambda f: f.__setitem__(prompt, b"another prompt\n"), "prompts digest"),
            "prompt in the project": (lambda f: f.__setitem__(proj + "TASK.md", b"x"), "already holds TASK.md"),
            "no PACK.json": (lambda f: f.pop(tp.PACK_MEMBER), "has no PACK.json"),
        }
        for name, (change, needle) in cases.items():
            with self.subTest(name):
                self.refused(lambda: self.verify(self.repack(t, change)), needle)
        # Kept in step: the allowlist edited to match an extra file still fails the project digest.
        def extra_listed(f):
            f[proj + "calc/extra.py"] = b"x = 1\n"
            a = json.loads(f["allowlist.json"])
            a["tasks"][fx.TASK_S]["files"]["calc/extra.py"] = "immutable"
            f["allowlist.json"] = tp._json_bytes(a)
        self.refused(lambda: self.verify(self.repack(t, extra_listed)), "project file count")

    def test_wrong_variant_and_relabelled_prompt(self):
        wrong, _ = self.build(variant="D")
        self.refused(lambda: self.verify(wrong), "another prompt variant than the draw (S)")

        def relabel(f):  # the D text shipped under the drawn S name, with the hashes kept consistent
            meta = json.loads(f[tp.PACK_MEMBER])
            f["prompts/S.md"] = f.pop("prompts/D.md")
            other = meta["complement"]["prompts"]["prompts/S.md"]
            meta.update(variant="S", complement={"prompts": {"prompts/D.md": other}})
            f[tp.PACK_MEMBER] = tp._json_bytes(meta)
        self.refused(lambda: self.verify(self.repack(wrong, relabel)), "prompts digest")

    def test_pack_metadata(self):
        t, h = self.build()
        cases = {
            "other task": (lambda m: m.update(task=fx.TASK_D), "another task"),
            "unknown field": (lambda m: m.update(note="x"), "unknown fields"),
            "kind": (lambda m: m.update(kind=tp.HIDDEN_PACK_KIND), "not a task pack"),
            "schema": (lambda m: m.update(schema_version=2), "not a task pack"),
            "other prompt hash": (lambda m: m["complement"]["prompts"].update({"prompts/D.md": "0" * 64}),
                                  "prompts digest"),
            "extra complement": (lambda m: m["complement"]["prompts"].update({"prompts/X.md": "0" * 64}),
                                 "prompts file count"),
            "complement is the drawn prompt": (lambda m: m["complement"]["prompts"].update({"prompts/S.md": "0" * 64}),
                                               "outside its part"),
            "complement outside prompts": (lambda m: m["complement"].update(prompts={"oracle/x": "0" * 64}),
                                           "outside its part"),
            "bad hash": (lambda m: m["complement"]["prompts"].update({"prompts/D.md": "XYZ"}), "outside its part"),
            "extra complement part": (lambda m: m["complement"].update(oracle={}), "complement is malformed"),
        }
        for name, (change, needle) in cases.items():
            with self.subTest(name):
                self.refused(lambda: self.verify(self.repack_meta(t, change)), needle)
        self.refused(lambda: self.verify(t, task=fx.TASK_D), "another task")

    def test_allowlist_rules(self):
        t, h = self.build()
        def edit(change):
            def apply(f):
                a = json.loads(f["allowlist.json"])
                change(a)
                f["allowlist.json"] = tp._json_bytes(a)
            return self.repack(t, apply)
        spec = lambda a: a["tasks"][fx.TASK_S]  # noqa: E731
        cases = {
            "second task": (lambda a: a["tasks"].update(X1=spec(a)), "single-task allowlist"),
            "source dir": (lambda a: spec(a).update(source_dir="tasks/X/project"), "single-task allowlist"),
            "common file": (lambda a: a.update(common_files={"x": {"source": "y", "category": "immutable"}}),
                            "single-task allowlist"),
            "TASK.md listed": (lambda a: spec(a)["files"].update({"TASK.md": "immutable"}), "already lists TASK.md"),
            "unknown category": (lambda a: spec(a)["files"].update({"calc/cli.py": "writable"}), "unknown category"),
            "no mutable file": (lambda a: spec(a)["files"].update({"calc/ops.py": "immutable"}), "no mutable file"),
            "unsafe path": (lambda a: spec(a)["files"].update({"../x": "immutable"}), "malformed"),
        }
        for name, (change, needle) in cases.items():
            with self.subTest(name):
                self.refused(lambda: self.verify(edit(change)), needle)
        # A category change keeps the project digest (the allowlist is not part of it): the task pack alone cannot
        # prove the allowlist. The hidden pack's whole-package digest does, and so does the approval pin.
        swapped = edit(lambda a: spec(a)["files"].update({"calc/cli.py": "mutable"}))
        self.verify(swapped)
        rebound = self.repack_meta(h, lambda m: m.update(task_pack_sha256=tp.sha256(swapped)))
        self.refused(lambda: self.verify(swapped, rebound), "whole-package digest")
        self.refused(lambda: self.verify(swapped, delivery=self.delivery_for()), "task_pack_sha256 differs")

    def test_hidden_pack(self):
        t, h = self.build()
        tests = f"hidden_tests/{fx.TASK_S}/hidden_tests/"
        inv = f"inventory/{fx.TASK_S}.json"
        def inventory(change):
            def apply(f):
                data = json.loads(f[inv])
                change(data)
                f[inv] = tp._json_bytes(data)
            return apply
        cases = {
            "modified hidden test": (lambda f: f.__setitem__(tests + "__init__.py", b"# x\n"), "hidden-file hashes"),
            "extra hidden test": (lambda f: f.__setitem__(tests + "test_more.py", b""), "hidden-file hashes"),
            "outside layout": (lambda f: f.__setitem__("hidden_tests/H6/hidden_tests/x.py", b""), "outside its layout"),
            "no inventory": (lambda f: f.pop(inv), "lacks its inventory"),
            "inventory of another task": (inventory(lambda d: d.update(task=fx.TASK_D)), "inventory is malformed"),
            "inventory without ids": (inventory(lambda d: d.update(hidden_ids=[])), "inventory is malformed"),
        }
        for name, (change, needle) in cases.items():
            with self.subTest(name):
                self.refused(lambda: self.verify(t, self.repack(h, change)), needle)

        def consistent(f):  # a changed hidden test with the inventory updated to match: the oracle digest refuses
            f[tests + "__init__.py"] = b"# x\n"
            data = json.loads(f[inv])
            data["hidden_files"]["hidden_tests/__init__.py"] = tp.sha256(b"# x\n")
            f[inv] = tp._json_bytes(data)
        self.refused(lambda: self.verify(t, self.repack(h, consistent)), "oracle digest")
        meta_cases = {
            "other task pack": (lambda m: m.update(task_pack_sha256="0" * 64), "another task pack"),
            "oracle complement changed": (lambda m: m["complement"]["oracle"].update(
                {"oracle/source-map.json": "0" * 64}), "oracle digest"),
            "oracle complement dropped": (lambda m: m["complement"]["oracle"].pop("oracle/source-map.json"),
                                          "oracle file count"),
            "complement claims a hidden file": (lambda m: m["complement"]["oracle"].update(
                {"oracle/hidden/x.py": "0" * 64}), "outside its part"),
            "package complement changed": (lambda m: m["complement"]["package"].update({"task.json": "0" * 64}),
                                           "whole-package digest"),
            "package complement in tasks/": (lambda m: m["complement"]["package"].update({"tasks/x": "0" * 64}),
                                             "outside its part"),
            "package complement is the allowlist": (lambda m: m["complement"]["package"].update(
                {"allowlist.json": "0" * 64}), "outside its part"),
            "unknown field": (lambda m: m.update(variant="S"), "unknown fields"),
        }
        for name, (change, needle) in meta_cases.items():
            with self.subTest(name):
                self.refused(lambda: self.verify(t, self.repack_meta(h, change)), needle)
        other_t, other_h = self.build(fx.TASK_D)
        self.refused(lambda: self.verify(t, other_h), "another task")

    def test_manifest_mismatch(self):
        t, h = self.build()
        for part, key in (("project", "digest"), ("project", "files"), ("prompts", "digest"), ("prompts", "files"),
                          ("oracle", "digest"), ("oracle", "files"), ("package_digest", None)):
            with self.subTest(part=part, key=key):
                d = copy.deepcopy(self.digests)
                if key is None:
                    d["tasks"][fx.TASK_S][part] = "f" * 64
                elif key == "files":
                    d["tasks"][fx.TASK_S][part][key] += 1
                else:
                    d["tasks"][fx.TASK_S][part][key] = "f" * 64
                self.refused(lambda: self.verify(t, h, digests=d), "freeze manifest")
        d = copy.deepcopy(self.digests)
        del d["tasks"][fx.TASK_S]
        self.refused(lambda: self.verify(t, h, digests=d), "not a task of the freeze manifest")

    def test_digest_table_and_draw_pins(self):
        with open(self.digests_path, encoding="utf-8") as fh:
            table = json.load(fh)
        bad = os.path.join(self.tmp, "bad.json")
        for change, needle in ((lambda x: x.update(manifest_sha256="0" * 64), "not the projection"),
                               (lambda x: x.update(extra=1), "not a manifest digest table"),
                               (lambda x: x["tasks"][fx.TASK_S]["project"].update(files=0), "malformed"),
                               (lambda x: x["tasks"][fx.TASK_S].pop("oracle"), "malformed")):
            x = copy.deepcopy(table)
            change(x)
            with open(bad, "w", encoding="utf-8") as fh:
                json.dump(x, fh)
            self.refused(lambda: tp.load_digests(bad, expected_digests_sha256=fx.file_sha256(bad)), needle)
        draw = os.path.join(self.tmp, "draw.json")
        with open(fx.DRAW, encoding="utf-8") as fh:
            d = json.load(fh)
        d["tasks"][fx.TASK_S]["variant"] = "D"
        with open(draw, "w", encoding="utf-8") as fh:
            json.dump(d, fh)
        self.refused(lambda: tp.load_draw(draw), "not the committed sealed draw")

    def test_approval_pins(self):
        t, h = self.build()
        good = self.delivery_for()
        self.verify(t, h, delivery=good)
        self.verify(t, delivery=good)  # before the runs: the task pack alone against its pins
        for key, value, needle in (("task_pack_sha256", "0" * 64, "task_pack_sha256 differs"),
                                   ("task_pack_bytes", 1, "task_pack_bytes differs"),
                                   ("hidden_pack_sha256", "0" * 64, "hidden_pack_sha256 differs"),
                                   ("hidden_pack_bytes", 1, "hidden_pack_bytes differs"),
                                   ("variant", "D", "variant differs"),
                                   ("prompt_sha256", "0" * 64, "prompt_sha256 differs"),
                                   ("workspace_sha256", "0" * 64, "workspace_sha256 differs")):
            with self.subTest(key):
                d = copy.deepcopy(good)
                d["tasks"][fx.TASK_S][key] = value
                self.refused(lambda: self.verify(t, h, delivery=d), needle)
        for change, needle in ((lambda d: d.update(digests_sha256="0" * 64), "another freeze manifest or digest"),
                               (lambda d: d.update(manifest_sha256="0" * 64), "another freeze manifest or digest"),
                               (lambda d: d.update(draw_sha256="0" * 64), "another sealed draw"),
                               (lambda d: d["tasks"].pop(fx.TASK_S), "does not pin this task"),
                               (lambda d: d["tasks"][fx.TASK_S].pop("variant"), "does not pin this task"),
                               (lambda d: d.update(kind="x"), "malformed"),
                               (lambda d: d.update(extra=1), "malformed")):
            d = copy.deepcopy(good)
            change(d)
            self.refused(lambda: self.verify(t, h, delivery=d), needle)

    def test_run_approvals_name_the_delivered_prompt_and_workspace(self):
        good = self.delivery_for()
        e = good["tasks"][fx.TASK_S]
        run = {"run_id": "r-0000000001", "task": fx.TASK_S, "prompt_sha256": e["prompt_sha256"],
               "workspace_sha256": e["workspace_sha256"]}
        self.assertEqual(tp.check_run_against_delivery(run, good), [])
        self.assertEqual(len(tp.check_run_against_delivery(dict(run, prompt_sha256="0" * 64), good)), 1)
        self.assertEqual(len(tp.check_run_against_delivery(dict(run, workspace_sha256="0" * 64), good)), 1)
        self.assertEqual(len(tp.check_run_against_delivery(dict(run, task=fx.TASK_D), good)), 1)

    def test_build_refuses_a_malformed_package(self):
        cases = {
            "TASK.md in the project": (f"tasks/{fx.TASK_S}/project/TASK.md", "x", "already holds TASK.md"),
            "file outside the project": (f"tasks/{fx.TASK_S}/other.txt", "x", "outside tasks/<ID>/project/"),
            "third prompt": ("prompts/X.md", "x", "exactly prompts/S.md"),
            "file beside hidden_tests": ("oracle/hidden/notes.md", "x", "outside hidden_tests/"),
        }
        for name, (rel, text, needle) in cases.items():
            with self.subTest(name):
                root = os.path.join(self.tmp, name.replace(" ", "-"))
                tree = fx.package_tree(fx.TASK_S)
                tree[rel] = text
                pkg = fx.write_package(root, fx.TASK_S, tree)
                self.refused(lambda: tp.build_packs(pkg, fx.TASK_S, "S"), needle)
        root = os.path.join(self.tmp, "link")
        pkg = fx.write_package(root, fx.TASK_S)
        os.symlink("/etc/hostname", os.path.join(pkg, "tasks", fx.TASK_S, "project", "calc", "l.py"))
        self.refused(lambda: tp.build_packs(pkg, fx.TASK_S, "S"), "link")
        self.refused(lambda: tp.build_packs(self.pkg(), fx.TASK_S, "X"), "unknown task or variant")


class DeliveryTests(Fixture):
    def setUp(self):
        super().setUp()
        t, h = self.build()
        self.tpk, self.hpk, _ = self.verify(t, h)
        self.hdata = h
        self.delivery = self.delivery_for()
        self.op = os.path.join(self.tmp, "op")
        os.mkdir(self.op, 0o700)

    def test_task_root_refusals(self):
        root = os.path.join(self.op, "root")
        os.mkdir(root)
        self.refused(lambda: tp.deliver_task(self.tpk, fx.TASK_S, root), "already exists")
        os.symlink(self.tmp, os.path.join(self.op, "link"))
        self.refused(lambda: tp.deliver_task(self.tpk, fx.TASK_S, os.path.join(self.op, "link")), "already exists")
        shared = os.path.join(self.tmp, "shared")
        os.mkdir(shared, 0o755)
        os.chmod(shared, 0o755)
        self.refused(lambda: tp.deliver_task(self.tpk, fx.TASK_S, os.path.join(shared, "root")), "operator-only")
        self.assertEqual(os.listdir(shared), [])

    def test_write_tree_never_follows_a_link(self):
        dest = os.path.join(self.op, "dest")
        os.mkdir(dest, 0o700)
        outside = os.path.join(self.tmp, "outside")
        os.mkdir(outside)
        os.symlink(outside, os.path.join(dest, "tasks"))
        self.refused(lambda: tp.write_tree(dest, {"tasks/x": b"x"}), "link")
        self.assertEqual(os.listdir(outside), [])
        self.refused(lambda: tp.write_tree(dest, {"../x": b"x"}), "unsafe path")
        stray = os.path.join(self.op, "stray")
        os.mkdir(stray, 0o700)
        with open(os.path.join(stray, "planted"), "wb") as fh:
            fh.write(b"x")
        os.chmod(os.path.join(stray, "planted"), 0o600)
        self.refused(lambda: tp.write_tree(stray, {"a": b"x"}), "differs from the verified pack")

    def evaluator(self, mode=0o700):
        ev = os.path.join(self.op, "evaluator")
        os.mkdir(ev, mode)
        os.chmod(ev, mode)
        return ev

    def schedule(self, finished=None):
        """A real Stage 1 schedule (E5 is in two paired blocks); run-status.json for every run except `finished`'s
        complement: None = all runs finished, else only that many runs of E5's first block."""
        sched = os.path.join(self.op, "schedule.json")
        caps = os.path.join(self.op, "captures")
        shutil.rmtree(caps, ignore_errors=True)
        os.makedirs(caps)
        stage1 = fx.stage1_schedule()
        with open(sched, "w", encoding="utf-8") as fh:
            json.dump(stage1, fh)
        block = sorted(r["block"] for r in stage1["runs"] if r["task"] == fx.TASK_S)[0]
        mine = [r for r in stage1["runs"] if r["block"] == block]
        skip = set() if finished is None else {r["run_id"] for r in mine[finished:]}
        for r in stage1["runs"]:
            if r["run_id"] not in skip:
                os.makedirs(os.path.join(caps, r["run_id"]))
                with open(os.path.join(caps, r["run_id"], "run-status.json"), "w", encoding="utf-8") as fh:
                    fh.write("{}")
        return sched, caps

    USERS = ["aqd-a", "aqd-b", "aqd-eval"]

    def deliver(self, ev, sched, caps, host=None, users=None, hidden=None):
        return tp.deliver_hidden(fx.TASK_S, self.tpk, self.hdata if hidden is None else hidden, ev, sched, caps,
                                 self.USERS if users is None else users, self.digests, self.delivery,
                                 self.digests_sha, self.draw_sha, run=host or fx.FakeHost(self.USERS))

    def test_the_hidden_pack_is_not_decompressed_before_the_gates(self):
        """GPT review round 1 of 02d8f35, finding 1 (owner decision 6): before the runs and the lockdown, the hidden
        pack is checked only by its pinned SHA-256 and size. A pinned 'hidden pack' that is not even xz passes every
        step before the gates, and read_members never sees it until they have passed."""
        junk = b"not an xz stream, only pinned " * 4
        delivery = copy.deepcopy(self.delivery)
        delivery["tasks"][fx.TASK_S].update(hidden_pack_sha256=tp.sha256(junk), hidden_pack_bytes=len(junk))
        seen = []
        real = tp.read_members

        def spy(data):
            seen.append(tp.sha256(data))
            return real(data)
        task_data = self.tpk.data
        with mock.patch.object(tp, "read_members", spy):
            tpk, summary = tp.verify_before_runs(fx.TASK_S, task_data, junk, self.variants, self.digests, delivery,
                                                 self.digests_sha, self.draw_sha)
            self.assertEqual(summary["hidden_pack_sha256"], tp.sha256(junk))
            ev = self.evaluator()
            sched, caps = self.schedule(1)  # one run of the block left: refused at the schedule gate
            self.refused(lambda: tp.deliver_hidden(fx.TASK_S, tpk, junk, ev, sched, caps, self.USERS, self.digests,
                                                   delivery, self.digests_sha, self.draw_sha,
                                                   run=fx.FakeHost(self.USERS)), "runs remain")
            sched, caps = self.schedule()  # accounts as setup leaves them, usermod refused: refused at the lockdown
            self.refused(lambda: tp.deliver_hidden(fx.TASK_S, tpk, junk, ev, sched, caps, self.USERS, self.digests,
                                                   delivery, self.digests_sha, self.draw_sha,
                                                   run=fx.FakeHost(self.USERS, sudo_ok=False)), "could not be locked")
            self.assertNotIn(tp.sha256(junk), seen)
            # after both gates, and only then, the junk is opened, and refused
            self.refused(lambda: tp.deliver_hidden(fx.TASK_S, tpk, junk, ev, sched, caps, self.USERS, self.digests,
                                                   delivery, self.digests_sha, self.draw_sha,
                                                   run=fx.FakeHost(self.USERS)), "not a readable xz")
        self.assertIn(tp.sha256(junk), seen)
        self.assertEqual(os.listdir(ev), [])
        # a hidden pack whose raw bytes differ from the pin is refused before the gates, unopened
        other = self.hdata + b"\0"
        seen.clear()
        with mock.patch.object(tp, "read_members", spy):
            self.refused(lambda: tp.verify_before_runs(fx.TASK_S, task_data, other, self.variants, self.digests,
                                                       self.delivery, self.digests_sha, self.draw_sha),
                         "hidden_pack_sha256 differs")
            self.refused(lambda: self.deliver(ev, sched, caps, hidden=other), "hidden_pack_sha256 differs")
        self.assertNotIn(tp.sha256(other), seen)

    def test_a_pinned_but_wrong_hidden_pack_is_refused_after_the_gates(self):
        """Pinned bytes are not trusted blindly: after the gates the hidden pack is fully verified (here: a hidden
        test changed, the approval pinned to the changed pack, as a mistaken approval would)."""
        files = tp.read_members(self.hdata)
        name = f"hidden_tests/{fx.TASK_S}/hidden_tests/__init__.py"
        files[name] = b"# changed\n"
        bad = tp.pack_bytes(files)
        delivery = copy.deepcopy(self.delivery)
        delivery["tasks"][fx.TASK_S].update(hidden_pack_sha256=tp.sha256(bad), hidden_pack_bytes=len(bad))
        ev = self.evaluator()
        sched, caps = self.schedule()
        self.refused(lambda: tp.deliver_hidden(fx.TASK_S, self.tpk, bad, ev, sched, caps, self.USERS, self.digests,
                                               delivery, self.digests_sha, self.draw_sha,
                                               run=fx.FakeHost(self.USERS)), "hidden-file hashes")
        self.assertEqual(os.listdir(ev), [])
        self.refused(lambda: tp.verify_before_runs(fx.TASK_S, self.tpk.data, bad, self.variants, self.digests, None,
                                                   self.digests_sha, self.draw_sha), "malformed")

    def test_verify_before_runs_has_no_path_without_the_hidden_pack(self):
        """GPT review round 2 of b8fad8c, finding 1."""
        with mock.patch.object(tp, "read_members", side_effect=AssertionError("decompressed")):
            self.refused(lambda: tp.verify_before_runs(fx.TASK_S, self.tpk.data, None, self.variants, self.digests,
                                                       self.delivery, self.digests_sha, self.draw_sha),
                         "hidden pack is required")

    def test_raw_pins_are_checked_before_any_decompression(self):
        """GPT review round 1 of 02d8f35, finding 2: wherever an approval pin exists, the raw SHA-256 comes first."""
        junk = b"\xfd7zXZ\0 junk that is not the pinned task pack"
        for fn in (lambda: tp.verify(fx.TASK_S, junk, None, self.variants, self.digests, self.delivery,
                                     self.digests_sha, self.draw_sha),
                   lambda: tp.verify_before_runs(fx.TASK_S, junk, self.hdata, self.variants, self.digests,
                                                 self.delivery, self.digests_sha, self.draw_sha)):
            with mock.patch.object(tp, "read_members", side_effect=AssertionError("decompressed")):
                self.refused(fn, "task_pack_sha256 differs")

    def test_the_hidden_pack_stays_sealed_until_the_block_has_finished(self):
        ev = self.evaluator()
        for finished in (0, 1):
            sched, caps = self.schedule(finished)
            host = fx.FakeHost(self.USERS)
            self.refused(lambda: self.deliver(ev, sched, caps, host), "runs remain in this task's block")
            self.assertEqual(host.calls, [])  # nothing is locked down before the runs have finished
        sched, caps = self.schedule()
        self.refused(lambda: self.deliver(ev, os.path.join(self.op, "none.json"), caps), "unreadable")
        # E5's block finished, another block of the sealed schedule not: `schedule.py next` still has a run
        with open(sched, encoding="utf-8") as fh:
            other = next(r for r in json.load(fh)["runs"] if r["task"] != fx.TASK_S)
        os.remove(os.path.join(caps, other["run_id"], "run-status.json"))
        host = fx.FakeHost(self.USERS)
        self.refused(lambda: self.deliver(ev, sched, caps, host), "scheduled runs remain")
        self.assertEqual((host.calls, os.listdir(ev)), ([], []))

    def test_a_replaced_block_of_the_task_is_set_aside(self):
        """A replaced block's runs that never started do not keep the hidden pack sealed; its replacement's do."""
        import schedule
        ev = self.evaluator()
        sched, caps = self.schedule()
        with open(sched, encoding="utf-8") as fh:
            stage1 = json.load(fh)
        block = sorted(r["block"] for r in stage1["runs"] if r["task"] == fx.TASK_S)[0]
        replacement = schedule.add_block_replacement(stage1, block, "service outage")
        self.assertEqual(schedule.validate(stage1), [])
        with open(sched, "w", encoding="utf-8") as fh:
            json.dump(stage1, fh)
        for r in stage1["runs"]:
            if r["block"] == block:
                shutil.rmtree(os.path.join(caps, r["run_id"]))  # the original never started
        self.refused(lambda: self.deliver(ev, sched, caps), "runs remain in this task's block")
        for r in replacement:
            os.makedirs(os.path.join(caps, r["run_id"]))
            with open(os.path.join(caps, r["run_id"], "run-status.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")
        self.deliver(ev, sched, caps)
        self.assertEqual(sorted(os.listdir(ev)), ["hidden_tests", "inventory"])

    def test_an_empty_or_foreign_schedule_is_refused(self):
        """The independent review of d0d9738, finding 1: `schedule.py next` alone exits 3 for these."""
        ev = self.evaluator()
        _, caps = self.schedule()
        for name, data, needle in (("empty", {"runs": []}, "not a valid sealed schedule"),
                                   ("not a list", {"runs": {}}, "not a valid sealed schedule"),
                                   ("hand-made", {"runs": [{"order": 1, "block": "B01", "task": fx.TASK_S,
                                                            "group": "control", "run_id": "r-000000000c"}]},
                                    "not a valid sealed schedule")):
            path = os.path.join(self.op, f"{name}.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            host = fx.FakeHost(self.USERS)
            self.refused(lambda: self.deliver(ev, path, caps, host), needle)
            self.assertEqual(host.calls, [])
        sched, caps = self.schedule()
        other = fx.stage1_schedule()
        self.assertNotIn("E1", {r["task"] for r in other["runs"]})
        self.refused(lambda: tp.runs_finished(sched, caps, "E1"), "no run of this task")
        self.assertEqual(os.listdir(ev), [])

    def test_accounts_as_setup_leaves_them_are_not_locked_down(self):
        """The independent review of d0d9738, finding 2: setup-host.sh already leaves `passwd -S` at L."""
        ev = self.evaluator()
        sched, caps = self.schedule()
        # No process left and `passwd -S` at L, as right after setup: the hidden pack must still stay sealed.
        idle = fx.FakeHost(self.USERS, usermod_effective=False, running=False)
        self.refused(lambda: self.deliver(ev, sched, caps, idle), "not locked and expired")
        self.assertEqual(os.listdir(ev), [])
        fresh = fx.FakeHost(self.USERS, running=False)
        self.assertTrue(all(fresh(["sudo", "-n", "passwd", "-S", u]).stdout.split()[1] == "L" for u in self.USERS))
        self.refused(lambda: tp.verify_locked(self.USERS, run=fresh), "not locked and expired")
        for host, needle in ((fx.FakeHost(self.USERS, sudo_ok=False), "could not be locked"),
                             (fx.FakeHost(self.USERS, usermod_effective=False), "not locked and expired"),
                             (fx.FakeHost(["aqd-a"]), "missing")):
            self.refused(lambda: self.deliver(ev, sched, caps, host), needle)
        saved = tp.LOCK_SETTLE_TRIES
        tp.LOCK_SETTLE_TRIES = 1
        self.addCleanup(setattr, tp, "LOCK_SETTLE_TRIES", saved)
        self.refused(lambda: self.deliver(ev, sched, caps, fx.FakeHost(self.USERS, kill_works=False)),
                     "still runs a process")
        self.refused(lambda: self.deliver(ev, sched, caps, users=[]), "no agent users")
        self.refused(lambda: self.deliver(ev, sched, caps, users=["Bad User"]), "malformed")
        self.assertEqual(os.listdir(ev), [])

    def test_verify_locked_reads_the_shadow_entry(self):
        def host(line, pgrep=1, rc=0):
            return lambda argv: subprocess.CompletedProcess(
                argv, pgrep if argv[0] == "pgrep" else rc, line + "\n")
        today = int(__import__("time").time() // 86400)
        good = "aqd-a:!:20788:::::1:"
        tp.verify_locked(["aqd-a"], run=host(good))
        for line, needle in (("aqd-a:!:20788::::::", "not locked and expired"),        # as setup leaves it
                             ("aqd-a:$6$x:20788:::::1:", "not locked and expired"),   # expired, not locked
                             (f"aqd-a:!:20788:::::{today + 30}:", "not locked and expired"),  # expires later
                             ("aqd-b:!:20788:::::1:", "not locked and expired"),      # another account
                             ("aqd-a:!:20788", "not locked and expired")):            # truncated
            self.refused(lambda: tp.verify_locked(["aqd-a"], run=host(line)), needle)
        self.refused(lambda: tp.verify_locked(["aqd-a"], run=host(good, rc=1)), "not locked and expired")
        self.refused(lambda: tp.verify_locked(["aqd-a"], run=host(good, pgrep=0)), "still runs a process")
        self.refused(lambda: tp.verify_locked(["aqd-a"], run=host(good, pgrep=2)), "still runs a process")

    def test_the_lockdown_then_the_hidden_pack(self):
        ev = self.evaluator()
        sched, caps = self.schedule()
        host = fx.FakeHost(self.USERS)
        self.deliver(ev, sched, caps, host)
        self.assertEqual(sorted(os.listdir(ev)), ["hidden_tests", "inventory"])
        for u in self.USERS:
            self.assertIn(["sudo", "-n", "usermod", "-L", "-e", "1", u], host.calls)
            self.assertIn(["sudo", "-n", "pkill", "-KILL", "-u", u], host.calls)
            self.assertEqual(host.shadow[u].split(":")[7], "1")
            self.assertFalse(host.procs[u])
        self.refused(lambda: self.deliver(ev, sched, caps), "not empty")

    def test_the_evaluator_must_be_operator_only(self):
        sched, caps = self.schedule()
        ev = self.evaluator(0o755)
        self.refused(lambda: self.deliver(ev, sched, caps), "operator-only")
        os.rmdir(ev)
        with open(ev, "wb") as fh:
            fh.write(b"")
        os.chmod(ev, 0o600)
        self.refused(lambda: self.deliver(ev, sched, caps), "operator-only")
        os.remove(ev)
        target = os.path.join(self.tmp, "elsewhere")
        os.mkdir(target, 0o700)
        os.symlink(target, os.path.join(self.op, "evaluator"))
        self.refused(lambda: self.deliver(os.path.join(self.op, "evaluator"), sched, caps), "operator-only")


class CommandLineTests(Fixture):
    def setUp(self):
        super().setUp()
        self.out = os.path.join(self.tmp, "packs")
        self.common = ["--draw", fx.DRAW, "--digests", self.digests_path]
        p = self.cli("build", "--package", self.pkg(), "--task", fx.TASK_S, "--out-dir", self.out, *self.common)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = self.cli("build", "--package", self.pkg(fx.TASK_D), "--task", fx.TASK_D, "--out-dir", self.out,
                     *self.common)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = self.cli("approval-entry", "--pins", *[os.path.join(self.out, f"{t}.pins.json")
                                                   for t in (fx.TASK_S, fx.TASK_D)], *self.common)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.approval = os.path.join(self.tmp, "approval.json")
        with open(self.approval, "w", encoding="utf-8") as fh:
            fh.write(p.stdout)

    def cli(self, *args, env=None):
        return fx.cli(args, digests_sha256=fx.file_sha256(self.digests_path), env=env)

    def pack_file(self, task, kind):
        return os.path.join(self.out, f"{task}.{kind}.b64")

    def test_build_outputs(self):
        for t in (fx.TASK_S, fx.TASK_D):
            for kind in ("task", "hidden"):
                self.assertEqual(stat.S_IMODE(os.stat(self.pack_file(t, kind)).st_mode), 0o600)
            with open(os.path.join(self.out, f"{t}.pins.json"), encoding="utf-8") as fh:
                pins = json.load(fh)
            with open(self.pack_file(t, "task"), "rb") as fh:
                self.assertEqual(pins["task_pack"]["sha256"], tp.sha256(tp.decode_b64(fh.read())))
            self.assertTrue(pins["task_pack"]["within_16k_b64"])
        p = self.cli("build", "--package", self.pkg(), "--task", fx.TASK_S, "--out-dir", self.out, *self.common)
        self.assertEqual(p.returncode, 2)  # never overwrites
        p = self.cli("build", "--package", self.pkg(), "--task", "Z9", "--out-dir", self.out, *self.common)
        self.assertEqual(p.returncode, 1)

    def test_verify_from_files_and_environment(self):
        p = self.cli("verify", "--task", fx.TASK_S, "--task-pack-file", self.pack_file(fx.TASK_S, "task"),
                     "--hidden-pack-file", self.pack_file(fx.TASK_S, "hidden"), "--approval", self.approval,
                     *self.common)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("matches its pinned SHA-256 (not opened)", p.stdout)
        with open(self.pack_file(fx.TASK_D, "task"), encoding="ascii") as fh:
            env = dict(os.environ, AQD_TASK_PACK_B64=fh.read())
        p = self.cli("verify", "--task", fx.TASK_S, "--task-pack-env", "AQD_TASK_PACK_B64", "--approval",
                     self.approval, *self.common, env=env)
        self.assertEqual(p.returncode, 1)
        self.assertIn("REFUSED", p.stderr)
        p = self.cli("verify", "--task", fx.TASK_S, "--task-pack-file", self.pack_file(fx.TASK_S, "task"),
                     *self.common)
        self.assertEqual(p.returncode, 2)  # the live job's verify always needs the approval
        self.assertEqual(p.stdout, "")
        p = self.cli("verify", "--task", fx.TASK_S, "--task-pack-env", "AQD_UNSET_FOR_TEST", "--approval",
                     self.approval, *self.common)
        self.assertEqual(p.returncode, 1)
        self.assertIn("empty", p.stderr)

    def test_the_live_commands_require_the_hidden_pack_and_its_pin(self):
        """GPT review round 2 of b8fad8c, finding 1: `verify` and `deliver-task` refuse (exit 1) without the hidden
        pack, and `deliver-task` refuses a hidden pack whose raw bytes differ from the pin before writing anything,
        without opening it."""
        task = ["--task", fx.TASK_S, "--task-pack-file", self.pack_file(fx.TASK_S, "task"), "--approval", self.approval,
                *self.common]
        p = self.cli("verify", *task)
        self.assertEqual(p.returncode, 1)
        self.assertIn("no hidden pack given", p.stderr)
        op = os.path.join(self.tmp, "op2")
        os.mkdir(op, 0o700)
        root = os.path.join(op, "task-root")
        junk = os.path.join(self.tmp, "junk-hidden.b64")
        with open(junk, "wb") as fh:
            fh.write(tp.b64(b"not the pinned hidden pack, and not xz either " * 3))
        p = self.cli("deliver-task", *task, "--hidden-pack-file", junk, "--dest", root)
        self.assertEqual(p.returncode, 1)
        self.assertIn("hidden_pack_sha256 differs", p.stderr)  # refused on the pin, not "not a readable xz"
        self.assertFalse(os.path.lexists(root))
        p = self.cli("deliver-task", *task, "--hidden-pack-file", self.pack_file(fx.TASK_D, "hidden"), "--dest", root)
        self.assertEqual(p.returncode, 1)
        self.assertIn("hidden_pack_sha256 differs", p.stderr)
        self.assertFalse(os.path.lexists(root))

    def test_verify_never_opens_the_hidden_pack(self):
        """GPT review round 1 of 02d8f35, finding 1, through the command line: a pinned 'hidden pack' that is not even
        xz passes `verify` (only its SHA-256 and size are checked); `check`, offline, opens it and refuses."""
        junk = b"not an xz stream, only pinned " * 4
        with open(self.approval, encoding="utf-8") as fh:
            approval = json.load(fh)
        approval["task_delivery"]["tasks"][fx.TASK_S].update(hidden_pack_sha256=tp.sha256(junk),
                                                              hidden_pack_bytes=len(junk))
        path, junk_file = os.path.join(self.tmp, "junk-approval.json"), os.path.join(self.tmp, "junk.b64")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(approval, fh)
        with open(junk_file, "wb") as fh:
            fh.write(tp.b64(junk))
        args = ["--task", fx.TASK_S, "--task-pack-file", self.pack_file(fx.TASK_S, "task"), "--hidden-pack-file",
                junk_file, "--approval", path, *self.common]
        p = self.cli("verify", *args)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("(not opened)", p.stdout)
        p = self.cli("check", *args)
        self.assertEqual(p.returncode, 1)
        self.assertIn("not a readable xz", p.stderr)

    def test_messages_never_quote_member_names_or_content(self):
        with open(self.pack_file(fx.TASK_S, "hidden"), "rb") as fh:
            hidden = tp.decode_b64(fh.read())
        files = tp.read_members(hidden)
        name = f"hidden_tests/{fx.TASK_S}/hidden_tests/test_ops_hidden.py"
        files[name] = files[name] + b"# SECRET-MARKER\n"
        bad = os.path.join(self.tmp, "bad.b64")
        with open(bad, "wb") as fh:
            fh.write(tp.b64(tp.pack_bytes(files)))
        p = self.cli("check", "--task", fx.TASK_S, "--task-pack-file", self.pack_file(fx.TASK_S, "task"),
                     "--hidden-pack-file", bad, *self.common)
        self.assertEqual(p.returncode, 1)
        for leak in ("SECRET-MARKER", "test_ops_hidden", "clamp"):
            self.assertNotIn(leak, p.stdout + p.stderr)

    def test_deliver_task_and_hidden_through_the_command_line(self):
        op = os.path.join(self.tmp, "op")
        os.mkdir(op, 0o700)
        root = os.path.join(op, "task-root")
        args = ["--task", fx.TASK_S, "--task-pack-file", self.pack_file(fx.TASK_S, "task")]
        hidden_file = ["--hidden-pack-file", self.pack_file(fx.TASK_S, "hidden")]
        p = self.cli("deliver-task", *args, *hidden_file, "--dest", root, *self.common)
        self.assertEqual(p.returncode, 2)  # --approval is required
        p = self.cli("deliver-task", *args, "--dest", root, "--approval", self.approval, *self.common)
        self.assertEqual(p.returncode, 1)  # the hidden pack is required (GPT review round 2 of b8fad8c)
        self.assertIn("no hidden pack given", p.stderr)
        self.assertFalse(os.path.lexists(root))
        p = self.cli("deliver-task", *args, *hidden_file, "--dest", root, "--approval", self.approval, *self.common)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isfile(os.path.join(root, "tasks", fx.TASK_S, "project", "TASK.md")))
        ev = os.path.join(op, "evaluator")
        os.mkdir(ev, 0o700)
        hidden = ["--hidden-pack-file", self.pack_file(fx.TASK_S, "hidden"), "--dest", ev, "--approval",
                  self.approval, "--agent-users", "aqd-h5-test-no-such-user", *self.common]
        # An empty schedule is refused before any account is touched (the review of d0d9738, finding 1).
        empty = os.path.join(op, "empty.json")
        with open(empty, "w", encoding="utf-8") as fh:
            json.dump({"runs": []}, fh)
        p = self.cli("deliver-hidden", *args, *hidden, "--schedule", empty, "--captures", op)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("not a valid sealed schedule", p.stderr)
        # A finished real schedule; the real lockdown on this host: an account that does not exist is refused.
        sched = os.path.join(op, "schedule.json")
        stage1 = fx.stage1_schedule()
        with open(sched, "w", encoding="utf-8") as fh:
            json.dump(stage1, fh)
        caps = os.path.join(op, "captures")
        for r in stage1["runs"]:
            os.makedirs(os.path.join(caps, r["run_id"]))
            with open(os.path.join(caps, r["run_id"], "run-status.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")
        p = self.cli("deliver-hidden", *args, *hidden, "--schedule", sched, "--captures", caps)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("missing", p.stderr)
        self.assertEqual(os.listdir(ev), [])
        p = self.cli("deliver-hidden", *args, "--dest", ev, "--approval", self.approval, "--schedule", sched,
                     "--captures", op, "--agent-users", "aqd-a", *self.common)
        self.assertEqual(p.returncode, 1)
        self.assertIn("no hidden pack", p.stderr)

    def test_verify_against_the_manifest_refuses_approval_pins(self):
        p = self.cli("check", "--task", fx.TASK_S, "--task-pack-file", self.pack_file(fx.TASK_S, "task"),
                     "--approval", self.approval, "--manifest", self.digests_path, "--draw", fx.DRAW)
        self.assertEqual(p.returncode, 1)
        self.assertIn("committed digest table", p.stderr)

    def stage1_schedule(self):
        return fx.stage1_schedule()

    def test_secret_commands_for_the_owner(self):
        import schedule
        sched = self.stage1_schedule()
        tasks = sorted({r["task"] for r in sched["runs"]})
        self.assertIn(fx.TASK_S, tasks)
        self.assertIn(fx.TASK_D, tasks)
        two = dict(sched, runs=[r for r in sched["runs"] if r["task"] in (fx.TASK_S, fx.TASK_D)])
        variants, _ = tp.load_draw(fx.DRAW)
        delivery = tp.load_delivery(self.approval)
        lines = tp.secret_commands("example-owner/example-repo", two, self.out, variants, self.digests, delivery,
                                   self.digests_sha, self.draw_sha)
        blocks = sorted({r["block"] for r in two["runs"]})
        cmds = [line for line in lines if line.startswith("gh secret set")]
        self.assertEqual(len(cmds), 2 * len(blocks))
        for block in blocks:
            env = tp.block_environment(block)
            self.assertEqual(sum(f"--env {env} " in c for c in cmds), 2)
        for c in cmds:
            self.assertRegex(c, r"^gh secret set (AQD_TASK_PACK_B64|AQD_HIDDEN_PACK_B64) --repo example-owner/"
                                r"example-repo --env aqd-stage1-B[0-9]{2} < /\S+\.(task|hidden)\.b64$")
        text = "\n".join(lines)
        with open(self.pack_file(fx.TASK_S, "task"), encoding="ascii") as fh:
            self.assertNotIn(fh.read().strip()[:40], text)
        # through the command line, with the full schedule: tasks without packs are refused
        sched_path = os.path.join(self.tmp, "schedule.json")
        with open(sched_path, "w", encoding="utf-8") as fh:
            json.dump(sched, fh)
        p = self.cli("secret-commands", "--repo", "example-owner/example-repo", "--schedule", sched_path,
                     "--packs", self.out, "--approval", self.approval, *self.common)
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("gh secret set", p.stdout)
        # a tampered pack file is refused before any command is printed
        with open(self.pack_file(fx.TASK_D, "hidden"), "rb") as fh:
            files = tp.read_members(tp.decode_b64(fh.read()))
        files[f"inventory/{fx.TASK_D}.json"] = files[f"inventory/{fx.TASK_D}.json"].replace(b"2026", b"2027")
        os.chmod(self.pack_file(fx.TASK_D, "hidden"), 0o600)
        with open(self.pack_file(fx.TASK_D, "hidden"), "wb") as fh:
            fh.write(tp.b64(tp.pack_bytes(files)))
        self.refused(lambda: tp.secret_commands("example-owner/example-repo", two, self.out, variants, self.digests,
                                                delivery, self.digests_sha, self.draw_sha), "differs from the approval")
        for repo in ("", "no-slash", "a/b; rm -rf /", "a/b c"):
            self.refused(lambda: tp.secret_commands(repo, two, self.out, variants, self.digests, delivery,
                                                    self.digests_sha, self.draw_sha), "OWNER/NAME")
        self.assertEqual(schedule.validate(sched), [])

    def test_block_environment_names(self):
        self.assertEqual(tp.block_environment("B01"), "aqd-stage1-B01")
        self.assertEqual(tp.block_environment("B16-R"), "aqd-stage1-B16-R")
        for bad in ("B1", "b01", "B01-R-R", "B01\n", "../B01"):
            self.refused(lambda: tp.block_environment(bad), "malformed")


class CommittedDigestTableTests(unittest.TestCase):
    def test_the_committed_table_is_pinned_by_its_sha256(self):
        """The independent review of d0d9738, finding 3."""
        self.assertEqual(fx.file_sha256(tp.DEFAULT_DIGESTS), tp.DIGESTS_V2_SHA256)
        with open(tp.DEFAULT_DIGESTS, encoding="utf-8") as fh:
            table = json.load(fh)
        table["tasks"]["E5"]["project"]["digest"] = "f" * 64  # still claims manifest v2, still well formed
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        bad = os.path.join(tmp, "manifest-v2-digests.json")
        with open(bad, "w", encoding="utf-8") as fh:
            json.dump(table, fh, indent=2, sort_keys=True)
        with self.assertRaises(tp.PackError) as ctx:
            tp.load_digests(bad)
        self.assertIn("not the committed one", str(ctx.exception))
        p = fx.cli(["check", "--task", "E5", "--task-pack-file", bad, "--digests", bad])
        self.assertEqual(p.returncode, 1)
        self.assertIn("not the committed one", p.stderr)

    def test_the_committed_table_is_the_v2_projection_for_the_28_tasks(self):
        import schedule
        table, _ = tp.load_digests(tp.DEFAULT_DIGESTS)
        self.assertEqual(table["manifest_sha256"], tp.MANIFEST_V2_SHA256)
        self.assertEqual(sorted(table["tasks"]), sorted(schedule.PHASE33_TASKS))
        with open(os.path.join(LIVE, "..", "FREEZE-RECORD.md"), encoding="utf-8") as fh:
            self.assertIn(tp.MANIFEST_V2_SHA256, fh.read())
        variants, sha = tp.load_draw(tp.DEFAULT_DRAW)
        self.assertEqual(sha, schedule.SEALED_DRAW["sha256"])
        self.assertEqual(sorted(variants), sorted(schedule.PHASE33_TASKS))


class TaskRootOptInTests(unittest.TestCase):
    """AQD_TASK_ROOT: unset is the Phase 3.2 behaviour byte for byte; set, only task sources and the allowlist move."""

    def read(self, name):
        with open(os.path.join(HARNESS, name), "rb") as fh:
            return fh.read()

    def test_unset_the_scripts_are_the_pre_h5_bytes(self):
        lib = self.read("lib.sh").decode()
        default = re.search(r"(?:# [^\n]*\n)*AQD_TASK_ROOT=\"\$\{AQD_TASK_ROOT:-\$AQD_PHASE_ROOT\}\"\n", lib)
        self.assertIsNotNone(default)
        self.assertEqual(tp.sha256(lib.replace(default.group(0), "").encode()), BEFORE_H5["lib.sh"])
        for name in ("setup-host.sh", "score-all.sh"):
            text = self.read(name)
            self.assertEqual(tp.sha256(text.replace(b"$AQD_TASK_ROOT", b"$AQD_PHASE_ROOT")), BEFORE_H5[name], name)
        self.assertEqual(self.read("setup-host.sh").count(b"$AQD_TASK_ROOT"), 2)
        self.assertEqual(self.read("score-all.sh").count(b"$AQD_TASK_ROOT"), 1)
        # the sandbox self-test and config stay on the phase root
        self.assertIn(b'-s "$AQD_PHASE_ROOT/tests"', self.read("score-all.sh"))
        self.assertIn(b'"$AQD_PHASE_ROOT/config/global-opencode.jsonc"', self.read("setup-host.sh"))
        for name in os.listdir(HARNESS):
            if name.endswith((".sh", ".py")) and name not in ("lib.sh", "setup-host.sh", "score-all.sh"):
                self.assertNotIn(b"AQD_TASK_ROOT", self.read(name), name)

    def lib_value(self, env):
        p = subprocess.run(["bash", "-c", f'source "{HARNESS}/lib.sh"; printf "%s|%s" "$AQD_TASK_ROOT" '
                                          '"$AQD_PHASE_ROOT"'], env=env, stdout=subprocess.PIPE, text=True)
        return p.stdout.split("|")

    def test_lib_default(self):
        base = {k: v for k, v in os.environ.items() if k != "AQD_TASK_ROOT"}
        task_root, phase_root = self.lib_value(base)
        self.assertEqual(task_root, phase_root)
        self.assertEqual(os.path.realpath(phase_root), os.path.realpath(PHASE32))
        task_root, _ = self.lib_value(dict(base, AQD_TASK_ROOT=""))
        self.assertEqual(task_root, phase_root)
        task_root, _ = self.lib_value(dict(base, AQD_TASK_ROOT="/x/task-root"))
        self.assertEqual(task_root, "/x/task-root")

    def run_setup_loop(self, tmp, tasks, task_root=None):
        script = (f'source "{HARNESS}/lib.sh"\nCOMMIT=0000000000000000000000000000000000000000\n'
                  f'install -d -m 0700 "$AQD_OPERATOR" "$AQD_PRISTINE" "$AQD_SEALED"\n{rehearse_h5.setup_snippet()}')
        env = {k: v for k, v in os.environ.items() if k != "AQD_TASK_ROOT"}
        env.update(AQD_OPERATOR=os.path.join(tmp, "store"), AQD_TASKS=tasks)
        if task_root:
            env["AQD_TASK_ROOT"] = task_root
        return subprocess.run(["bash", "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True)

    def test_setup_host_loop_unset_builds_from_the_phase_root_as_before(self):
        import manifest as manifest_mod
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        p = self.run_setup_loop(tmp, "SMOKE")
        self.assertEqual(p.returncode, 0, p.stdout)
        with open(os.path.join(tmp, "store", "pristine", "SMOKE", "manifest.json"), encoding="utf-8") as fh:
            built = json.load(fh)
        expected = manifest_mod.build(PHASE32, "SMOKE", "0" * 40)
        for m in (built, expected):
            m.pop("generated_utc")
        self.assertEqual(built, expected)

    def test_setup_host_loop_reads_the_task_root_when_set(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        os.chmod(tmp, 0o700)
        repo = os.path.join(tmp, "private")
        fx.write_package(repo, fx.TASK_S)
        task_data, _ = tp.build_packs(os.path.join(repo, "packages", fx.TASK_S), fx.TASK_S, "S",
                                      inventory_bytes=b"{}")
        root = os.path.join(tmp, "task-root")
        tp.deliver_task(tp.open_pack(task_data, "task"), fx.TASK_S, root)
        p = self.run_setup_loop(tmp, fx.TASK_S, root)
        self.assertEqual(p.returncode, 0, p.stdout)
        project = os.path.join(tmp, "store", "pristine", fx.TASK_S, "project")
        with open(os.path.join(project, "TASK.md"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), fx.package_tree(fx.TASK_S)["prompts/S.md"])
        # the same task is unknown to the phase root: without AQD_TASK_ROOT the loop refuses it
        p = self.run_setup_loop(os.path.join(tmp, "again"), fx.TASK_S)
        self.assertNotEqual(p.returncode, 0)


class RehearsalTests(unittest.TestCase):
    def test_the_h5_rehearsal_passes(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        steps = rehearse_h5.rehearse(tmp)
        self.assertEqual([s["step"] for s in steps if not s["ok"]], [])
        self.assertEqual(len(steps), 20)
        self.assertIn("score treatment", [s["step"] for s in steps])


if __name__ == "__main__":
    unittest.main()
