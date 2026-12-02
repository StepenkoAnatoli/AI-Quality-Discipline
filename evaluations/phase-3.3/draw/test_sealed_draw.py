"""Tests for the sealed calibration/confirmatory and S/D variant draws (DESIGN.md §4). Offline; synthetic tasks only."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sealed_draw as sd  # noqa: E402

CAL = {"easy": 2, "medium": 2, "hard": 2}


def tiers(easy=7, medium=13, hard=8):
    tasks = {}
    for prefix, n, tier in (("e", easy, "easy"), ("m", medium, "medium"), ("h", hard, "hard")):
        for i in range(n):
            tasks[f"{prefix}{i:02d}"] = tier
    return tasks


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, tasks, name="tiers.json", **extra):
        path = os.path.join(self.dir, name)
        doc = {"kind": sd.INPUT_KIND, "schema_version": sd.SCHEMA, "tasks": tasks, **extra}
        with open(path, "w") as h:
            json.dump(doc, h)
        return path


class DrawTests(Base):
    def test_seed_matches_the_g2_convention(self):
        # G2-BUILD.md §1: seed = first 16 hex digits of SHA-256(label)
        import hashlib
        label = "aqd-phase-3.3-g2-pilot-batch-v1"
        self.assertEqual(sd.seed_for(label), int(hashlib.sha256(label.encode()).hexdigest()[:16], 16))

    def test_same_label_same_draw(self):
        path = self.write(tiers())
        a, b = sd.build(path, "label-x", CAL), sd.build(path, "label-x", CAL)
        self.assertEqual(sd.canonical_bytes(a), sd.canonical_bytes(b))

    def test_input_order_does_not_matter(self):
        t = tiers()
        p1 = self.write(t, "a.json")
        p2 = self.write(dict(reversed(list(t.items()))), "b.json")
        self.assertEqual(sd.build(p1, "L", CAL)["tasks"], sd.build(p2, "L", CAL)["tasks"])

    def test_different_labels_give_different_draws(self):
        path = self.write(tiers())
        draws = {json.dumps(sd.build(path, f"label-{i}", CAL)["tasks"], sort_keys=True) for i in range(20)}
        self.assertGreater(len(draws), 15)

    def test_set_sizes_per_tier(self):
        draw = sd.build(self.write(tiers()), "L", {"easy": 2, "medium": 2, "hard": 4})
        for tier, n, k in (("easy", 7, 2), ("medium", 13, 2), ("hard", 8, 4)):
            c = draw["counts"][tier]
            self.assertEqual(c["calibration"]["S"] + c["calibration"]["D"], k)
            self.assertEqual(c["confirmatory"]["S"] + c["confirmatory"]["D"], n - k)

    def test_variants_balanced_within_every_tier_and_set(self):
        path = self.write(tiers())
        for i in range(200):
            draw = sd.build(path, f"bal-{i}", CAL)
            for tier in sd.TIERS:
                for s in sd.SETS:
                    c = draw["counts"][tier][s]
                    self.assertLessEqual(abs(c["S"] - c["D"]), 1, (i, tier, s, c))
            for task, a in draw["tasks"].items():
                self.assertIn(a["variant"], sd.VARIANTS)

    def test_odd_groups_favour_neither_variant(self):
        path = self.write(tiers(easy=7, medium=13, hard=8))
        extra = {"S": 0, "D": 0}
        for i in range(400):
            c = sd.build(path, f"odd-{i}", CAL)["counts"]["easy"]["confirmatory"]  # 5 tasks
            extra["S" if c["S"] > c["D"] else "D"] += 1
        self.assertGreater(extra["S"], 150)
        self.assertGreater(extra["D"], 150)

    def test_every_task_assigned_once_with_its_tier(self):
        t = tiers()
        draw = sd.build(self.write(t), "L", CAL)
        self.assertEqual(set(draw["tasks"]), set(t))
        for task, a in draw["tasks"].items():
            self.assertEqual(a["tier"], t[task])

    def test_record_carries_label_seed_and_input_hash(self):
        path = self.write(tiers())
        draw = sd.build(path, "L", CAL)
        import hashlib
        with open(path, "rb") as h:
            self.assertEqual(draw["input_sha256"], hashlib.sha256(h.read()).hexdigest())
        self.assertEqual(draw["label"], "L")
        self.assertEqual(draw["seed_hex"], hashlib.sha256(b"L").hexdigest()[:16])

    def test_golden_draw_is_pinned(self):
        # Pins the algorithm: any change to the order of draws changes this and must be deliberate.
        tasks = {"a": "easy", "b": "easy", "c": "easy", "d": "medium", "e": "medium", "f": "medium",
                 "g": "hard", "h": "hard", "i": "hard"}
        draw = sd.build(self.write(tasks), "golden", {"easy": 1, "medium": 1, "hard": 1})
        got = {k: (v["set"], v["variant"]) for k, v in draw["tasks"].items()}
        self.assertEqual(got, GOLDEN)


GOLDEN = {"a": ("confirmatory", "S"), "b": ("calibration", "D"), "c": ("confirmatory", "D"),
          "d": ("confirmatory", "D"), "e": ("calibration", "D"), "f": ("confirmatory", "S"),
          "g": ("confirmatory", "S"), "h": ("confirmatory", "D"), "i": ("calibration", "S")}


class RefusalTests(Base):
    def refused(self, fn, *a):
        with self.assertRaises(sd.DrawError):
            fn(*a)

    def test_refuses_too_many_calibration_tasks(self):
        self.refused(sd.build, self.write(tiers(easy=2)), "L", CAL)

    def test_refuses_zero_calibration(self):
        self.refused(sd.build, self.write(tiers()), "L", {"easy": 0, "medium": 2, "hard": 2})

    def test_refuses_unknown_tier(self):
        self.refused(sd.load_tiers, self.write({"x": "extreme"}))

    def test_refuses_wrong_kind(self):
        path = os.path.join(self.dir, "bad.json")
        with open(path, "w") as h:
            json.dump({"kind": "other", "schema_version": 1, "tasks": {"a": "easy"}}, h)
        self.refused(sd.load_tiers, path)

    def test_refuses_empty_label(self):
        self.refused(sd.seed_for, "  ")

    def test_parse_calibration(self):
        self.assertEqual(sd.parse_calibration("easy=2,medium=2,hard=4"), {"easy": 2, "medium": 2, "hard": 4})
        for bad in ("easy=2,medium=2", "easy=2,medium=2,hard=x", "easy=2,easy=2,hard=2", "huge=1"):
            self.refused(sd.parse_calibration, bad)


class VerifyAndCliTests(Base):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = sd.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_draw_then_verify(self):
        path = self.write(tiers())
        out = os.path.join(self.dir, "draw.json")
        self.assertEqual(self.run_cli("draw", "--tiers", path, "--label", "L", "--calibration",
                                      "easy=2,medium=2,hard=2", "--out", out)[0], 0)
        self.assertEqual(self.run_cli("verify", "--tiers", path, "--draw", out)[0], 0)

    def test_draw_never_overwrites(self):
        path = self.write(tiers())
        out = os.path.join(self.dir, "draw.json")
        args = ("draw", "--tiers", path, "--label", "L", "--calibration", "easy=2,medium=2,hard=2", "--out", out)
        self.assertEqual(self.run_cli(*args)[0], 0)
        self.assertEqual(self.run_cli(*args)[0], 2)

    def test_verify_refuses_tampering(self):
        path = self.write(tiers())
        out = os.path.join(self.dir, "draw.json")
        self.run_cli("draw", "--tiers", path, "--label", "L", "--calibration", "easy=2,medium=2,hard=2", "--out", out)
        with open(out) as h:
            draw = json.load(h)
        task = sorted(draw["tasks"])[0]
        draw["tasks"][task]["variant"] = "D" if draw["tasks"][task]["variant"] == "S" else "S"
        with open(out, "w") as h:
            json.dump(draw, h)
        rc, _, err = self.run_cli("verify", "--tiers", path, "--draw", out)
        self.assertEqual(rc, 2)
        self.assertIn("does not match", err)

    def test_verify_refuses_a_changed_input(self):
        path = self.write(tiers())
        out = os.path.join(self.dir, "draw.json")
        self.run_cli("draw", "--tiers", path, "--label", "L", "--calibration", "easy=2,medium=2,hard=2", "--out", out)
        t = tiers()
        t["e00"] = "medium"
        self.write(t)  # same path
        self.assertEqual(self.run_cli("verify", "--tiers", path, "--draw", out)[0], 2)

    def test_verify_refuses_a_bad_calibration_field(self):
        path = self.write(tiers())
        out = os.path.join(self.dir, "draw.json")
        self.run_cli("draw", "--tiers", path, "--label", "L", "--calibration", "easy=2,medium=2,hard=2", "--out", out)
        with open(out) as h:
            draw = json.load(h)
        draw["calibration_per_tier"]["hard"] = "2"
        with open(out, "w") as h:
            json.dump(draw, h)
        self.assertEqual(self.run_cli("verify", "--tiers", path, "--draw", out)[0], 2)



class SpecTests(Base):
    """752f426 review, finding 1: `verify` took the label and counts from the draw itself, so a draw run with any
    label passed. With --spec it must match the spec committed before the draw."""

    def spec(self, label="L", calibration="easy=2,medium=2,hard=2", tiers_file="tiers.json"):
        path = os.path.join(self.dir, "spec.json")
        with open(path, "w") as h:
            json.dump({"kind": sd.SPEC_KIND, "schema_version": sd.SCHEMA, "label": label,
                       "calibration": calibration, "tiers_file": tiers_file}, h)
        return path

    def drawn(self, label="L", calibration="easy=2,medium=2,hard=2"):
        path = self.write(tiers())
        out = os.path.join(self.dir, "draw.json")
        if os.path.exists(out):
            os.remove(out)
        self.assertEqual(self.run_cli("draw", "--tiers", path, "--label", label, "--calibration", calibration,
                                      "--out", out)[0], 0)
        return path, out

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = sd.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_matching_spec_verifies(self):
        path, out = self.drawn()
        self.assertEqual(self.run_cli("verify", "--tiers", path, "--draw", out, "--spec", self.spec())[0], 0)

    def test_another_label_is_refused(self):
        path, out = self.drawn(label="not-the-spec-label")
        self.assertEqual(self.run_cli("verify", "--tiers", path, "--draw", out)[0], 0)  # self-consistent alone
        rc, _, err = self.run_cli("verify", "--tiers", path, "--draw", out, "--spec", self.spec())
        self.assertEqual(rc, 2)
        self.assertIn("is not the committed label", err)

    def test_other_counts_are_refused(self):
        path, out = self.drawn(calibration="easy=3,medium=2,hard=1")
        rc, _, err = self.run_cli("verify", "--tiers", path, "--draw", out, "--spec", self.spec())
        self.assertEqual(rc, 2)
        self.assertIn("calibration counts", err)

    def test_another_input_file_is_refused(self):
        path, out = self.drawn()
        other = self.write(tiers(), name="other.json")
        import shutil
        shutil.copy(path, other)
        rc, _, err = self.run_cli("verify", "--tiers", other, "--draw", out, "--spec", self.spec())
        self.assertEqual(rc, 2)
        self.assertIn("is not the committed input", err)


class CommittedDrawTests(unittest.TestCase):
    """The committed sealed draw recomputes from DRAW-SPEC.json's label, counts and input (run in CI)."""

    def test_committed_draw_verifies_against_its_spec(self):
        spec = sd.load_spec(os.path.join(HERE, "DRAW-SPEC.json"))
        tiers_path = os.path.join(HERE, spec["tiers_file"])
        draws = sorted(f for f in os.listdir(HERE) if f.startswith("draw-") and f.endswith(".json"))
        self.assertEqual(draws, ["draw-2026-11-30.json"])
        draw_path = os.path.join(HERE, draws[0])
        draw = sd.verify(tiers_path, draw_path, os.path.join(HERE, "DRAW-SPEC.json"))
        self.assertEqual(sum(1 for _ in draw["tasks"]), 28)

    def test_committed_draw_and_input_are_pinned_by_content(self):
        # verify --spec checks the input by path; a tiers file edited in place and redrawn under the spec's label
        # would still verify. The content is pinned here: the draw run once in 3ac48de, from the input committed
        # in 4541792, and the analysis plan's sealed_draw pin.
        import hashlib

        def sha(path):
            with open(path, "rb") as h:
                return hashlib.sha256(h.read()).hexdigest()
        draw_path = os.path.join(HERE, "draw-2026-11-30.json")
        self.assertEqual(sha(draw_path), "78071b4a817cd8518780bfeff9f4cbfee41703d10c3a506c22cd1dea2da6f43b")
        tiers_sha = "4fb70e617a8a05f799985baca3fc7a94d0b1c5ea14873096e5e0c12b188091b2"
        self.assertEqual(sha(os.path.join(HERE, "tiers-2026-11-30.json")), tiers_sha)
        with open(draw_path, encoding="utf-8") as h:
            self.assertEqual(json.load(h)["input_sha256"], tiers_sha)
        with open(os.path.join(HERE, "..", "analysis-plan-phase3.3.json"), encoding="utf-8") as h:
            self.assertEqual(json.load(h)["sealed_draw"]["sha256"], sha(draw_path))


if __name__ == "__main__":
    unittest.main()
