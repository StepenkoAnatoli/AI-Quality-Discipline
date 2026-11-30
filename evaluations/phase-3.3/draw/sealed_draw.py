#!/usr/bin/env python3
"""Sealed calibration/confirmatory draw and S/D variant draw for the frozen Phase 3.3 benchmark (DESIGN.md §4, §9).

    python3 sealed_draw.py draw   --tiers TIERS.json --label LABEL --calibration easy=2,medium=2,hard=2 --out DRAW.json
    python3 sealed_draw.py verify --tiers TIERS.json --draw DRAW.json [--spec DRAW-SPEC.json]

What it does, in one fixed order, from one seeded generator:
  1. for each tier (easy, medium, hard), the task IDs sorted, then `calibration[tier]` of them sampled for the
     calibration set; the rest are confirmatory (DESIGN.md §4; D2-REBRIEF.md §2 for a tier with more than 8 tasks);
  2. for each tier and set, the tasks shuffled, the first half given variant S and the rest D. When a group has an odd
     number of tasks, one more draw decides whether S or D gets the extra task, so neither variant is favoured
     (DESIGN.md §4: "half S and half D within each tier and set").

The seed is the first 16 hex digits of SHA-256(label), as for the G2 pilot draw (G2-BUILD.md §1). The label is fixed
and committed before the draw is run, so the result cannot be chosen by trying labels: the commit history shows the
label existed before any draw output did. `verify` recomputes a draw from its label and input and refuses any
difference, including a changed input file. With `--spec` it also refuses a draw whose label, calibration counts or
input file differ from the spec committed before the draw (DRAW-SPEC.json), so a draw run with any other label or
counts cannot pass as the sealed one. Nothing here reads outcomes; there are none before Stage 1.
"""
import os
import argparse
import hashlib
import json
import random
import sys

INPUT_KIND = "aqd-phase-3.3-draw-input"
DRAW_KIND = "aqd-phase-3.3-sealed-draw"
SPEC_KIND = "aqd-phase-3.3-draw-spec"
SCHEMA = 1
TIERS = ("easy", "medium", "hard")
SETS = ("calibration", "confirmatory")
VARIANTS = ("S", "D")


class DrawError(Exception):
    """The input or the request cannot produce a trustworthy draw."""


def seed_for(label):
    if not isinstance(label, str) or not label.strip():
        raise DrawError("the label must be a non-empty string")
    return int(hashlib.sha256(label.encode("utf-8")).hexdigest()[:16], 16)


def canonical_bytes(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def load_tiers(path):
    with open(path, "rb") as h:
        raw = h.read()
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise DrawError(f"{path}: not JSON ({exc})")
    if not isinstance(data, dict) or data.get("kind") != INPUT_KIND or data.get("schema_version") != SCHEMA:
        raise DrawError(f"{path}: expected kind {INPUT_KIND!r}, schema_version {SCHEMA}")
    tasks = data.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        raise DrawError(f"{path}: 'tasks' must be a non-empty object of task ID -> tier")
    for task, tier in tasks.items():
        if not isinstance(task, str) or not task or task != task.strip():
            raise DrawError(f"{path}: bad task ID {task!r}")
        if tier not in TIERS:
            raise DrawError(f"{path}: task {task}: unknown tier {tier!r} (expected one of {', '.join(TIERS)})")
    return tasks, hashlib.sha256(raw).hexdigest()


def parse_calibration(text):
    out = {}
    for part in (text or "").split(","):
        name, sep, value = part.strip().partition("=")
        if not sep or name not in TIERS or name in out:
            raise DrawError(f"--calibration: expected easy=N,medium=N,hard=N, got {text!r}")
        try:
            out[name] = int(value)
        except ValueError:
            raise DrawError(f"--calibration: {name}: {value!r} is not an integer")
    if set(out) != set(TIERS):
        raise DrawError("--calibration must give a count for every tier: easy, medium and hard")
    return out


def make_draw(tasks, label, calibration):
    by_tier = {t: sorted(k for k, v in tasks.items() if v == t) for t in TIERS}
    for tier in TIERS:
        k, n = calibration[tier], len(by_tier[tier])
        if not 1 <= k < n:
            raise DrawError(f"tier {tier}: {k} calibration task(s) from {n}; need at least 1 and at least one "
                            "confirmatory task left")
    rng = random.Random(seed_for(label))
    assignment = {}
    for tier in TIERS:
        calib = set(rng.sample(by_tier[tier], calibration[tier]))
        groups = {"calibration": sorted(calib), "confirmatory": sorted(set(by_tier[tier]) - calib)}
        for set_name in SETS:
            group = groups[set_name]
            order = rng.sample(group, len(group))
            n_s = len(group) // 2
            if len(group) % 2:
                n_s += rng.randrange(2)  # which variant gets the odd task
            for i, task in enumerate(order):
                assignment[task] = {"tier": tier, "set": set_name, "variant": "S" if i < n_s else "D"}
    counts = {tier: {s: {v: sum(1 for a in assignment.values() if a == {"tier": tier, "set": s, "variant": v})
                         for v in VARIANTS} for s in SETS} for tier in TIERS}
    return {"tasks": {k: assignment[k] for k in sorted(assignment)}, "counts": counts}


def build(tiers_path, label, calibration):
    tasks, input_sha = load_tiers(tiers_path)
    body = make_draw(tasks, label, calibration)
    return {"kind": DRAW_KIND, "schema_version": SCHEMA, "label": label,
            "seed_hex": hashlib.sha256(label.encode("utf-8")).hexdigest()[:16],
            "input_sha256": input_sha, "calibration_per_tier": dict(calibration), **body}


def load_spec(path):
    with open(path, encoding="utf-8") as h:
        spec = json.load(h)
    if not isinstance(spec, dict) or spec.get("kind") != SPEC_KIND or spec.get("schema_version") != SCHEMA:
        raise DrawError(f"{path}: not a {SPEC_KIND} file")
    for key in ("label", "calibration", "tiers_file"):
        if not isinstance(spec.get(key), str) or not spec[key]:
            raise DrawError(f"{path}: {key} must be a non-empty string")
    return spec


def check_spec(spec_path, tiers_path, draw):
    """The draw must use exactly the label, counts and input file committed in the spec before the draw."""
    spec = load_spec(spec_path)
    if draw.get("label") != spec["label"]:
        raise DrawError(f"{spec_path}: the draw's label {draw.get('label')!r} is not the committed label "
                        f"{spec['label']!r}")
    if draw.get("calibration_per_tier") != parse_calibration(spec["calibration"]):
        raise DrawError(f"{spec_path}: the draw's calibration counts {draw.get('calibration_per_tier')} are not the "
                        f"committed {spec['calibration']!r}")
    named = os.path.join(os.path.dirname(os.path.abspath(spec_path)), spec["tiers_file"])
    if not (os.path.isfile(named) and os.path.samefile(named, tiers_path)):
        raise DrawError(f"{spec_path}: --tiers {tiers_path} is not the committed input {spec['tiers_file']}")


def verify(tiers_path, draw_path, spec_path=None):
    with open(draw_path, encoding="utf-8") as h:
        draw = json.load(h)
    if not isinstance(draw, dict) or draw.get("kind") != DRAW_KIND or draw.get("schema_version") != SCHEMA:
        raise DrawError(f"{draw_path}: not a {DRAW_KIND} file")
    calib = draw.get("calibration_per_tier")
    if (not isinstance(calib, dict) or set(calib) != set(TIERS)
            or not all(isinstance(calib[t], int) and not isinstance(calib[t], bool) for t in TIERS)):
        raise DrawError(f"{draw_path}: calibration_per_tier must give an integer for every tier")
    if spec_path is not None:
        check_spec(spec_path, tiers_path, draw)
    expected = build(tiers_path, draw.get("label"), {t: calib[t] for t in TIERS})
    if canonical_bytes(expected) != canonical_bytes(draw):
        diff = sorted(k for k in set(expected) | set(draw) if expected.get(k) != draw.get(k))
        raise DrawError(f"{draw_path}: does not match a fresh draw from its label and input (differs in: "
                        f"{', '.join(diff)})")
    return draw


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draw")
    d.add_argument("--tiers", required=True)
    d.add_argument("--label", required=True)
    d.add_argument("--calibration", required=True)
    d.add_argument("--out", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--tiers", required=True)
    v.add_argument("--draw", required=True)
    v.add_argument("--spec", help="DRAW-SPEC.json committed before the draw; its label, counts and input must match")
    a = p.parse_args(argv)
    try:
        if a.cmd == "draw":
            result = build(a.tiers, a.label, parse_calibration(a.calibration))
            with open(a.out, "x", encoding="utf-8") as h:  # never overwrite an earlier draw
                json.dump(result, h, indent=1, sort_keys=True)
                h.write("\n")
            print(json.dumps(result["counts"], sort_keys=True))
        else:
            verify(a.tiers, a.draw, a.spec)
            print("[draw] verified")
    except (DrawError, OSError, ValueError) as exc:
        print(f"[draw] refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
