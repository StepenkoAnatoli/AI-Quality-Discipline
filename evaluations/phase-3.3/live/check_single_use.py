#!/usr/bin/env python3
"""Single use of a live environment (aqd-cc-live-probe, or aqd-cc-live-smoke with --name): refuse if it has EVER had a deployment
other than this job's own.

    python3 -I check_single_use.py --deployments deployments.json

Input: GitHub REST "List deployments" for ?environment=aqd-cc-live-probe (per_page=100). GitHub creates one
deployment record for each job that targets an environment, when the job is queued, approved or not. So in the one
authorised run exactly ONE record exists: this job's. Two or more means an earlier live dispatch (failed, cancelled,
rejected at the approval prompt, or passed) already consumed the approval; a new dispatch, even with new workflow
run and attempt numbers, is refused. Zero, or a response of an unexpected shape, also refuses (fail closed).
Runs before the token is written. The server-side record cannot be reset by editing the repository; reopening the
probe needs a new reviewed amendment (LIVE-PROBE.md section 6).

Stage 1 (harness item H4; STAGE1-RECORD.md section 11, A5): one environment per block attempt (owner decision 5),
aqd-stage1-<block> for B01..B16 and each replacement Bnn-R, so the same rule gives "each block attempt, and so each of
its run IDs, at most once":

    python3 -I check_single_use.py --deployments deployments.json --stage1-block B03

A replacement block has its own environment and its own new run IDs, so it is a first deployment too. The stage-wide
rules (no concurrent block, every earlier block closed in the block log) are stage1_dispatch.check_dispatch.
"""
import argparse
import json
import re
import sys

NAME = "aqd-cc-live-probe"
NAMES = (NAME, "aqd-cc-live-smoke", "aqd-cc-live-pilot")  # probe, SMOKE and the G1 pilot
STAGE1_PREFIX = "aqd-stage1-"  # task_pack.ENV_PREFIX (a test pins the equality)
_STAGE1_BLOCK = re.compile(r"B[0-9]{2}(-R)?")


def check(deployments, name=NAME):
    return _check(deployments, name, name in NAMES)


def check_stage1(deployments, block):
    """Single use of the Stage 1 environment of one block attempt (aqd-stage1-<block>)."""
    known = isinstance(block, str) and bool(_STAGE1_BLOCK.fullmatch(block))
    return _check(deployments, STAGE1_PREFIX + (block if known else "?"), known)


def _check(deployments, name, known):
    if not isinstance(deployments, list) or not all(isinstance(d, dict) for d in deployments):
        return ["the deployments listing is missing or of an unexpected shape"]
    if len(deployments) >= 100:
        return ["the deployments listing is full (100): refusing rather than paging"]
    if not known:
        return ["unknown environment name"]
    if any(d.get("environment") != name for d in deployments):
        return [f"the listing holds deployments of another environment (the query must filter {name})"]
    if not deployments:
        return ["no deployment record for this job (unexpected; refusing)"]
    if len(deployments) > 1:
        return [f"{len(deployments)} deployments to {name}: an earlier live dispatch already used the approval"]
    return []


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--deployments", required=True)
    p.add_argument("--name", choices=NAMES, default=NAME)
    p.add_argument("--stage1-block", help="a Stage 1 block attempt (B01..B16, Bnn-R): checks aqd-stage1-<block>")
    args = p.parse_args(argv)
    try:
        with open(args.deployments, encoding="utf-8") as h:
            data = json.load(h)
    except (OSError, ValueError):
        data = None
    if args.stage1_block is not None:
        reasons, name = check_stage1(data, args.stage1_block), STAGE1_PREFIX + args.stage1_block
    else:
        reasons, name = check(data, args.name), args.name
    for r in reasons:
        print(f"single use: {r}")
    print("single use: " + (f"first and only deployment of environment {name}" if not reasons else "REFUSED"))
    return 0 if not reasons else 1


if __name__ == "__main__":
    sys.exit(main())
