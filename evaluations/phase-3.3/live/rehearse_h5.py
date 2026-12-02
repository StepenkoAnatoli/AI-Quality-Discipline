#!/usr/bin/env python3
"""Offline H5 rehearsal (STAGE1-RECORD.md section 10, A4.7): one synthetic block from pack to score, with fixtures.

    python3 rehearse_h5.py WORK_DIR     -> one line per step; exit 0 only if every step behaved as required

Steps, each through the real command line or the exact harness snippet:
  1. pack       task_pack.py build on a synthetic private package (task E5, drawn variant S), pins and approval entry
  2. verify     task_pack.py verify with both packs read from environment variables, as the job reads its secrets
  3. deliver    task_pack.py deliver-task (both secrets: raw pins first, hidden pack unopened) writes the
                operator-only task root (AQD_TASK_ROOT)
  4. setup      setup-host.sh's own pristine-store loop, run as written with AQD_TASK_ROOT and AQD_TASKS=E5: the
                pristine project holds TASK.md = the drawn prompt, and the run approval's prompt and workspace SHA-256
                equal the approval's task_delivery pins
  5. sealed     task_pack.py deliver-hidden is refused while a run remains: the sealed schedule is a real
                `schedule.py stage1` schedule; refused with no run done, with one run of E5's block missing, and for an
                empty schedule (the independent review of d0d9738, finding 1)
  6. runs       SIMULATED: every run's run-status.json; E5's block has two captures (control: the reference solution,
                treatment: a mutant), no agent, no model
  7. unlocked   an agent account that EXISTS as setup-host.sh leaves it (password locked, `passwd -S` says L, no
                expiry) is refused by verify_locked; the lockdown is refused when sudo refuses or usermod changes
                nothing, and when a process survives the kill; the real command line on this host refuses an account
                that does not exist (finding 2)
  8. lock       SIMULATED host (h5_fixtures.FakeHost): deliver-hidden itself locks and expires every account and kills
                its processes, verifies that, and writes the hidden pack into the empty operator-only evaluator
  9. score      score-all.sh's own evaluator checks and score_run.py command, run as written, with a `docker` shim
                that runs each test as a local process in the scoring tree. Docker isolation is NOT exercised here
                (tests/test_sandbox.py and score-all.sh's self-test do that on a Docker host).
Not exercised: GitHub environments and secrets, the workflow, real account lockdown (usermod -L -e 1, pkill: run on a
simulated host), the Docker sandbox. The synthetic digest table is pinned in the command line's subprocess
(h5_fixtures.cli) in place of the committed table's SHA-256.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import h5_fixtures as fx  # noqa: E402
import task_pack as tp  # noqa: E402

HARNESS = os.path.abspath(tp.HARNESS)
TASK = fx.TASK_S
OPS = {"control": fx.REFERENCE_OPS, "treatment": fx.MUTANT_OPS}
USERS = ["aqd-a", "aqd-b", "aqd-eval"]
FAKE_IMAGE = "python:3.12-slim@sha256:" + "0" * 64

DOCKER_SHIM = r'''#!/usr/bin/env python3
# Rehearsal-only stand-in for `docker`: runs the scorer's command as a local process. NO isolation.
import os, subprocess, sys
a = sys.argv[1:]
if a and a[0] == "inspect":
    print("false"); sys.exit(0)
if a and a[0] in ("rm", "kill"):
    sys.exit(0)
if not a or a[0] != "run":
    sys.exit(2)
vols, i = {}, 1
pairs = {"--name", "--label", "--network", "--cap-drop", "--security-opt", "--pids-limit", "--memory",
         "--memory-swap", "--cpus", "--user", "--tmpfs", "--shm-size", "-e", "-w"}
while i < len(a):
    if a[i] == "-v":
        host, cont = a[i + 1].split(":")[:2]
        vols[cont] = host
        i += 2
    elif a[i] in pairs:
        i += 2
    elif a[i] in ("-i", "--read-only"):
        i += 1
    else:
        break
cmd = a[i + 1:]
assert cmd[0] == "python"
argv = [sys.executable] + [vols["/out"] + x[4:] if x.startswith("/out") else x for x in cmd[1:]]
env = {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "LANG": "C.UTF-8",
       "HOME": "/tmp"}
sys.exit(subprocess.run(argv, cwd=vols["/work"], env=env, stdin=sys.stdin).returncode)
'''


def cli(*args, digests_sha256, env=None):
    return fx.cli(args, digests_sha256=digests_sha256, env=env)


def setup_snippet():
    with open(os.path.join(HARNESS, "setup-host.sh"), encoding="utf-8") as h:
        text = h.read()
    start = text.index("for task in $AQD_TASKS; do")
    return text[start:text.index("\ndone\n", start) + len("\ndone\n")]


def score_snippet():
    """score-all.sh's per-run evaluator checks and score_run.py command, exactly as written."""
    with open(os.path.join(HARNESS, "score-all.sh"), encoding="utf-8") as h:
        text = h.read()
    start = text.index('    [[ -d "$AQD_EVALUATOR/hidden_tests/$TASK/hidden_tests" ]]')
    end = text.index("    RC=$?", start)
    return text[start:end] + "    RC=$?\n    echo \"RC=$RC\"\n"


def rehearse(work):
    steps = []

    def step(name, ok, detail=""):
        steps.append({"step": name, "ok": bool(ok), "detail": detail})
        if not ok:
            raise AssertionError(f"{name}: {detail}")

    private = os.path.join(work, "private")
    operator = os.path.join(work, "operator")
    os.makedirs(private)
    os.makedirs(operator, mode=0o700)
    os.chmod(operator, 0o700)
    fx.write_package(private, TASK)
    digests = os.path.join(work, "digests.json")
    fx.write_digests(private, [TASK], digests)
    out = os.path.join(work, "packs")
    common = ["--draw", fx.DRAW, "--digests", digests]
    pin = fx.file_sha256(digests)

    # 1. pack
    p = cli("build", "--package", os.path.join(private, "packages", TASK), "--task", TASK, "--out-dir", out, *common,
            digests_sha256=pin)
    step("pack", p.returncode == 0, p.stderr.strip())
    approval = os.path.join(work, "approval.json")
    p = cli("approval-entry", "--pins", os.path.join(out, f"{TASK}.pins.json"), *common, digests_sha256=pin)
    step("approval-entry", p.returncode == 0, p.stderr.strip())
    with open(approval, "w", encoding="utf-8") as h:
        h.write(p.stdout)
    delivery = json.loads(p.stdout)["task_delivery"]

    # 2. verify, the packs read from environment variables as the job reads its secrets
    env = dict(os.environ)
    for kind, var in (("task", tp.TASK_SECRET), ("hidden", tp.HIDDEN_SECRET)):
        with open(os.path.join(out, f"{TASK}.{kind}.b64"), encoding="ascii") as h:
            env[var] = h.read()
    packs = ["--task", TASK, "--task-pack-env", tp.TASK_SECRET, "--hidden-pack-env", tp.HIDDEN_SECRET]
    p = cli("verify", *packs, "--approval", approval, *common, digests_sha256=pin, env=env)
    step("verify (task pack opened; hidden pack checked by its pin, not opened)",
         p.returncode == 0 and "(not opened)" in p.stdout, p.stderr.strip())

    # 3. deliver the task pack
    task_root = os.path.join(operator, "task-root")
    p = cli("deliver-task", *packs, "--dest", task_root, "--approval", approval, *common, digests_sha256=pin, env=env)
    step("deliver-task", p.returncode == 0 and stat.S_IMODE(os.stat(task_root).st_mode) == 0o700, p.stderr.strip())

    # 4. setup-host.sh's pristine-store loop, as written
    store = os.path.join(operator, "store")
    script = (f'source "{HARNESS}/lib.sh"\nCOMMIT=0000000000000000000000000000000000000000\n'
              f'install -d -m 0700 "$AQD_OPERATOR"\ninstall -d -m 0700 "$AQD_PRISTINE" "$AQD_SEALED"\n'
              f'{setup_snippet()}')
    p = subprocess.run(["bash", "-c", script], env=dict(os.environ, AQD_OPERATOR=store, AQD_TASK_ROOT=task_root,
                                                         AQD_TASKS=TASK), stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True)
    pristine = os.path.join(store, "pristine", TASK)
    step("setup-host loop", p.returncode == 0 and os.path.isfile(os.path.join(pristine, "manifest.json")), p.stdout)
    with open(os.path.join(pristine, "manifest.json"), encoding="utf-8") as h:
        manifest = json.load(h)
    prompt = os.path.join(pristine, "project", tp.PROMPT_NAME)
    entry = delivery["tasks"][TASK]
    run_approval = {"run_id": "r-0000000c01", "task": TASK, "prompt_sha256": tp._sha_file(prompt),
                    "workspace_sha256": manifest["workspace_sha256"]}
    category = {f["path"]: f["category"] for f in manifest["files"]}.get(tp.PROMPT_NAME)
    step("prompt and workspace pins", category == "immutable"
         and tp.check_run_against_delivery(run_approval, delivery) == []
         and entry["prompt_sha256"] == tp.sha256(fx.package_tree(TASK)["prompts/S.md"].encode()),
         "TASK.md is not the drawn prompt, not immutable, or the workspace differs from the approval")

    # 5. the hidden pack stays sealed while a run remains (a real Stage 1 schedule; E5 is a calibration task)
    sealed = os.path.join(store, "sealed")
    captures = os.path.join(store, "captures")
    evaluator = os.path.join(store, "evaluator")
    os.makedirs(captures, mode=0o700)
    os.makedirs(evaluator, mode=0o700)
    stage1 = fx.stage1_schedule()
    sched = os.path.join(sealed, "schedule.json")
    with open(sched, "w", encoding="utf-8") as h:
        json.dump(stage1, h)
    block = sorted(r["block"] for r in stage1["runs"] if r["task"] == TASK)[0]
    runs = {r["run_id"]: r["group"] for r in stage1["runs"] if r["block"] == block}
    step("E5's block is a pair", sorted(runs.values()) == ["control", "treatment"], str(runs))
    hidden_args = [*packs, "--dest", evaluator, "--approval", approval, "--schedule", sched, "--captures", captures,
                   "--agent-users", "aqd-h5-rehearsal-none", *common]
    p = cli("deliver-hidden", *hidden_args, digests_sha256=pin, env=env)
    step("sealed while runs remain", p.returncode == 1 and "runs remain" in p.stderr and not os.listdir(evaluator),
         p.stderr.strip())
    variants, draw_sha = tp.load_draw(fx.DRAW)
    dig, dig_sha = tp.load_digests(digests, expected_digests_sha256=pin)
    hidden_data = tp.decode_b64(env[tp.HIDDEN_SECRET])
    tpk, _ = tp.verify_before_runs(TASK, tp.decode_b64(env[tp.TASK_SECRET]), hidden_data, variants, dig, delivery,
                                   dig_sha, draw_sha)

    def deliver(schedule_path, host):
        tp.deliver_hidden(TASK, tpk, hidden_data, evaluator, schedule_path, captures, USERS, dig, delivery, dig_sha,
                          draw_sha, run=host)

    def refused(why, schedule_path=sched, host=None, check=None):
        host = host or fx.FakeHost(USERS)
        try:
            if check:
                check(host)
            else:
                deliver(schedule_path, host)
            return False
        except tp.PackError as exc:
            return why in str(exc) and not os.listdir(evaluator)

    empty = os.path.join(sealed, "empty-schedule.json")
    with open(empty, "w", encoding="utf-8") as h:
        json.dump({"runs": []}, h)
    step("sealed: an empty schedule", refused("not a valid sealed schedule", empty))

    # 6. simulated runs: every run of the schedule finished; E5's block holds the reference and a mutant
    for run in stage1["runs"]:
        cap = os.path.join(captures, run["run_id"])
        os.makedirs(cap)
        if run["run_id"] in runs:
            shutil.copytree(os.path.join(pristine, "project"), os.path.join(cap, "project-final"))
            with open(os.path.join(cap, "project-final", "calc", "ops.py"), "w", encoding="utf-8") as h:
                h.write(OPS[runs[run["run_id"]]])
    last = sorted(runs)[-1]
    for run in stage1["runs"]:
        if run["run_id"] != last:
            with open(os.path.join(captures, run["run_id"], "run-status.json"), "w", encoding="utf-8") as h:
                json.dump({"valid": True}, h)
    step("sealed: one run of the block remains", refused("runs remain in this task's block"))
    with open(os.path.join(captures, last, "run-status.json"), "w", encoding="utf-8") as h:
        json.dump({"valid": True}, h)
    step("simulated runs", True)

    # 7. not locked down: an account as setup-host.sh leaves it, sudo refused, a no-op usermod, a surviving process
    step("refused: accounts as setup leaves them (passwd -S says L)",
         refused("not locked and expired", check=lambda host: tp.verify_locked(USERS, run=host)))
    step("refused: sudo refuses the lockdown", refused("could not be locked", host=fx.FakeHost(USERS, sudo_ok=False)))
    step("refused: usermod changes nothing", refused("not locked and expired",
                                                     host=fx.FakeHost(USERS, usermod_effective=False)))
    saved = tp.LOCK_SETTLE_TRIES
    tp.LOCK_SETTLE_TRIES = 1
    try:
        step("refused: a process survives the kill", refused("still runs a process",
                                                              host=fx.FakeHost(USERS, kill_works=False)))
    finally:
        tp.LOCK_SETTLE_TRIES = saved
    p = cli("deliver-hidden", *hidden_args, digests_sha256=pin, env=env)
    step("refused on this host: no such account (real commands)", p.returncode == 1 and "missing" in p.stderr
         and not os.listdir(evaluator), p.stderr.strip())

    # 8. the lockdown, by deliver-hidden itself on the simulated host, then the hidden pack
    host = fx.FakeHost(USERS)
    deliver(sched, host)
    locked = all(host.shadow[u].split(":")[7] == "1" and not host.procs[u] for u in USERS) \
        and all(["sudo", "-n", "usermod", "-L", "-e", "1", u] in host.calls for u in USERS)
    step("hidden pack after the lockdown",
         locked and os.path.isfile(os.path.join(evaluator, "inventory", f"{TASK}.json"))
         and os.path.isdir(os.path.join(evaluator, "hidden_tests", TASK, "hidden_tests")))

    # 9. score-all.sh's evaluator checks and score_run.py command, as written, with the docker shim
    shim = tempfile.mkdtemp(prefix="aqd-h5-docker-", dir=work)
    with open(os.path.join(shim, "docker"), "w", encoding="utf-8") as h:
        h.write(DOCKER_SHIM)
    os.chmod(os.path.join(shim, "docker"), 0o755)
    results = {}
    for run_id, group in runs.items():
        cap = os.path.join(captures, run_id)
        script = (f'source "{HARNESS}/lib.sh"\nPY="$(python_bin)"\nIMAGE="{FAKE_IMAGE}"\nTASK="{TASK}"\n'
                  f'CAP="{cap}"\n{score_snippet()}')
        p = subprocess.run(["bash", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           env=dict(os.environ, AQD_OPERATOR=store, AQD_TASK_ROOT=task_root,
                                    PATH=shim + os.pathsep + os.environ["PATH"]))
        with open(os.path.join(cap, "hidden-score.json"), encoding="utf-8") as h:
            score = json.load(h)
        results[group] = score
        step(f"score {group}", "RC=0" in p.stdout and score["evaluation_status"] == "valid", p.stdout[-2000:])
    control, treatment = results["control"], results["treatment"]
    step("scores", control["hidden_passed"] == control["hidden_total"] == 3
         and treatment["hidden_passed"] < treatment["hidden_total"]
         and control["baseline_passed"] == control["baseline_total"] == 1,
         f"control {control['hidden_passed']}/{control['hidden_total']}, "
         f"treatment {treatment['hidden_passed']}/{treatment['hidden_total']}")
    return steps


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: rehearse_h5.py WORK_DIR", file=sys.stderr)
        return 2
    os.makedirs(argv[0], exist_ok=True)
    work = tempfile.mkdtemp(prefix="h5-rehearsal-", dir=argv[0])
    try:
        steps = rehearse(work)
    except AssertionError as exc:
        print(f"H5 REHEARSAL FAILED: {exc}")
        return 1
    for s in steps:
        print(f"ok  {s['step']}")
    print(f"H5 rehearsal passed: {len(steps)} steps (runs, lock and Docker simulated; see the module docstring)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
