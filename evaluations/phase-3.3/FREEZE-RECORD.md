# Phase 3.3 freeze record (`DESIGN.md` §9): DRAFT, not in force

**Status: draft.** The analysis plan is still `status: "draft"`. This file collects the values the freeze will record, so they can be checked early. It becomes the freeze record, in **one commit** with the plan set to frozen, once every item in "Before the freeze" below is done and the owner has approved the freeze (`STAGE0-SOLO.md` §2.4: "Approve the freeze … once"). Until then, any value here may still change, and each change is visible in git history.

**Why not frozen on 2026-11-30.** A freeze was prepared that day and withdrawn before it was pushed. An independent review found that it came before steps that `G3-GAP-CHECK.md` itself places first: the finding-13 sensitivity analysis ("before the plan freezes", §3) and the harness items (§5 step 6). The review also found that it left out §7 thresholds the plan must carry, and that its addendum and amendment rules were too loose.

## Before the freeze

1. **Finding 13:** the sensitivity analysis that includes failed original blocks (`G3-GAP-CHECK.md` §3).
2. **The remaining §7 thresholds in the plan, not only here:**
   - acceptable overhead: median per-task treatment/control token-volume ratio ≤ 1.5 and wall-time ratio ≤ 1.5, with `total_prompt_tokens` as defined in `STAGE0-SOLO.md` D3, and "inconclusive when censoring could change it";
   - the critical-regression limit: a critical defect class present in treatment and absent in control, on ≥ 2 tasks;
   - the non-inferiority margin: −0.10, the same as harm;
   - the one named main contrast that `STAGE0-SOLO.md` D2 requires for `purpose: "estimation"`.

   `load_plan` needs fields and checks for them.
3. **Harness items H1–H6** (`G3-GAP-CHECK.md` §5), including H3, so that the seeded counterbalanced **Stage 1 and Stage 2 schedules** both exist and go into the freeze commit itself, with no addendum.
4. **A seed nobody can choose by trial:** derive each schedule's seed from a committed label together with a value fixed only after that commit, such as the commit's own hash. `schedule.py` takes `--seed` only, so this needs a small helper and a test. The sealed draw's label has the same weakness: it could in principle be tried offline before it was committed. State that as a limitation of the draw.
5. **Pins that are checked, not only written down.** Add a CI test that recomputes every hash this record names and compares it with the files. The Stage 1 job checks the same pins, and the model reference it runs with, against this record.
6. **Plan ratings:** rebuild them so their note names manifest version 2 (`6d3b5ce5…`), not the superseded `ded5e645…`, and re-pin.
7. **Review finding 4** (`G3-GAP-CHECK.md` §3): the semantic review of each check against its obligation. Close it explicitly, or record why it stays open.
8. **The Phase 3.2 A/B workflow** (`G3-GAP-CHECK.md` §0 and §5 step 1): the owner deleted its repository secret `ANTHROPIC_API_KEY` on 2026-11-30. Retire `phase3-ab-run.yml` on `main`, or record why it stays. This is an operational risk, not a scientific input, and is tracked here so it is not lost.
9. **Harness hardening follow-ups** from the H2 reviews (`STAGE1-RECORD.md` §8), none of them blocking:
   - `score_run.build_tree` should check that each mutable file resolves inside the agent's tree. This needs a new scorer version and manifest;
   - `run_status.reverify_problem` should check the manifest's `schema_version`;
   - the launcher should pin the manifest file's SHA-256 at the first verify and re-check it when re-verifying.
10. **The owner's approval of the freeze**, quoted in the freeze commit.

**After the freeze,** the only permitted change is the one `DESIGN.md` §9 itself names: an evaluator defect is fixed in a new oracle or scorer version, both scores are kept, and the change is recorded as a dated amendment with the owner's approval. Nothing else in the record changes.

## The values as of 2026-11-30

All of these were checked against the files by an independent review that day. Harness code is deliberately not pinned yet, because H1–H6 will change it: `analyze.py`, `live/stage1_record.py`, `live/results_record.py`, `schedule.py`, `run_status.py` and the launcher.

### 1. Rubric, ratings, prompts and plan (§9 item 1)

| Item | Value |
|---|---|
| Analysis plan | `analysis-plan-phase3.3.json`, `inference_sets: ["confirmatory"]`. It is set to `status: "frozen"` and hashed in the freeze commit |
| Rubric | `difficulty-rubric.json`, SHA-256 `2d1f960dc364086a9958e7b3e1245415de5c8b749840c97768e8a285da1d2412` (pinned by the plan) |
| Ratings | private, third build (`G3-GAP-CHECK.md` §9), SHA-256 `e8c9af8c5abbb3c9040dc6f500c9a05d67f96225b5354879b6c40f6cc8a6f44b` (pinned by the plan). Two prospective blind raters per task, plus a third where the ratified rule requires one. To be rebuilt before the freeze (item 6) |
| Consensus rule | `consensus_rule: "mean-sum-v2"` in `evaluations/phase-3.2/harness/difficulty.py`, SHA-256 `55e079df7cb923182e1408401e4071a4577f45b681dc80c40c0ebb81d1b1ebe0` |
| Tiers | 7 easy, 13 medium, 8 hard, recomputed by `difficulty.py` from the ratings and matching every recorded tier |
| Task projects and prompts | private. They are bound by the manifest (§2) and published when the runs that use them are complete (owner decision 3, 2026-11-30) |

### 2. Private hashes (§9 item 2)

| Item | Value |
|---|---|
| Manifest | private `build-log/manifest-2026-11-30.json` (version 2), SHA-256 `6d3b5ce53196b23e2265b2c186ddd5eead8d9f3c47273a4cb0113a9084ebe3c6`, at private `main` `c34d4d7`. It binds per task the project, the prompts, the oracle (hidden tests, inventories, references, alternatives, mutants, source map), the ratings, the reviews and the final container report |
| Superseded | private `build-log/manifest.json`, SHA-256 `ded5e645…cacf67` (`D2-BUILD.md` §7). Only H2's entry differs (spot check 2) |
| Oracle validator | `evaluations/phase-3.3/oracle/validate_task.py` (equal to private `tools/phase-3.3/oracle/validate_task.py`), SHA-256 `9e5650d465d701dda804efb465fca16bfb99b50b2cef20190e1b7bf867f3d13c`, the same as in both manifests |
| Scorer | `evaluations/phase-3.2/harness/score_run.py`, SHA-256 `b118de8bb6f6dc01f2d0db3aa1b87c5b6d531abc1fe9b2dbd44b3d8cbb44aab8`, the same as in both manifests |

### 3. Agent, skill and environment (§9 item 3)

| Item | Value |
|---|---|
| Canonical skill | `skills/code-discipline/SKILL.md`, SHA-256 `d050d00fa8564b08cac71ca221368568420c731c830ef19667a760d5f7ebc842`. It equals `AQD_CANONICAL_SKILL_SHA256` in `.github/workflows/phase3-cc-smoke.yml`, which every job checks before use |
| Agent CLI | Claude Code `2.1.330`: tarball SHA-256 `40ff30c5768723958032132065e6fcdd1e2dc3a2b3ff9a0bf36c6620ef1c40ef`, binary SHA-256 `f390eaa0814e6a1bff74cbb47acb74cb9c89d30ced809fe0af5af00c7bfe8ebb`. These are `AQD_CLI_VERSION`, `AQD_CLI_TARBALL_SHA256` and `AQD_CLI_SHA256` in the same workflow, and both hashes are verified before use |
| Model and variant | the model reference set as `MODEL_REF` in `dryrun/dryrun-cc.sh` and carried in the `model` field of every approved schedule (probe, SMOKE, pilot). Variant `medium`, passed as `--effort` by `cc_adapter.model_parts`. The same reference is used for both arms and every task. At the freeze, the Stage 1 and Stage 2 schedules carry it, and the Stage 1 job checks it (item 5) |
| Scoring image | `python@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b`, the same as in the freeze reports |
| Dry-run image | built from `ubuntu@sha256:9c7f200c07e3d4a03e7249d2c16bf66a51120fb876aa2242cf31451412543289` (`dryrun/Dockerfile`) |
| Live agent sandbox | the GitHub-hosted `ubuntu-24.04` runner, with per-condition OS users and the launcher's isolation (`DESIGN.md` §5). **Limitation:** a hosted runner image cannot be pinned by digest. The image version each live job ran on must be recorded in its evidence (H6) |

### 4. Thresholds, purpose, stop rules and draws (§9 item 4)

| Item | Value |
|---|---|
| Outcomes | primary `fully_correct`; secondary `hidden_pass_fraction` |
| Thresholds (§7) | in the plan: MID 0.2; harm 0.1; confidence 0.95; `min_discriminating_share` 0.45. Still to be added to the plan: overhead, critical regression, non-inferiority and the main contrast ("Before the freeze", item 2) |
| Purpose | `estimation` (no power claim) |
| Stop rule after Stage 1 (§6) | **stop if ≥ 7 of the 8 hard-task control runs succeed**, where success means `strictly_correct` (fully correct and no scope violation; owner decision 2026-12-01, "stop rule: strictly_correct", `STAGE1-RECORD.md` A2.12) (2 hard calibration tasks × 4 control runs; owner decision 1, 2026-11-30). The clustered operating characteristics in §6 are the ones to cite. Implemented as `STOP_RULE = {"hard_control_runs": 8, "stop_if_successes_at_least": 7}` in `live/stage1_record.py` |
| Other §6 stop conditions | an oracle rejects a solution an independent reviewer judges correct: new oracle version, re-scored separately. An infrastructure invalid-run rate above 10%: fix the harness before Stage 2 |
| Calibration/confirmatory and S/D draw (§4) | `draw/draw-2026-11-30.json`, SHA-256 `78071b4a817cd8518780bfeff9f4cbfee41703d10c3a506c22cd1dea2da6f43b`. Run once from `draw/DRAW-SPEC.json` (SHA-256 `bf171483dce06692255e7b7c339dee3ed732642d9195907f262999524e2dd354`), committed before the draw, and the input `draw/tiers-2026-11-30.json` (SHA-256 `4fb70e617a8a05f799985baca3fc7a94d0b1c5ea14873096e5e0c12b188091b2`). The tool is `draw/sealed_draw.py`, SHA-256 `794fb710442209fa7be88df97d50cf6abd2580368a214e5522485fe4742184a3`. A CI test pins the draw and its input by content, and `load_plan` refuses any rated task whose tier, set or variant differs from the draw. Limitation: the label was fixed by commit, not by a later public value ("Before the freeze", item 4) |
| Counterbalanced schedules | Stage 1 and Stage 2: pending (H3, then item 4) |

### 5. How to check the values

From a checkout of this commit:
- `sha256sum` each file named above;
- `python3 evaluations/phase-3.3/draw/sealed_draw.py verify --spec evaluations/phase-3.3/draw/DRAW-SPEC.json --tiers evaluations/phase-3.3/draw/tiers-2026-11-30.json --draw evaluations/phase-3.3/draw/draw-2026-11-30.json`;
- with the private ratings file at `evaluations/phase-3.3/ratings-phase3.3.json`, run `difficulty.load_plan` on the plan. It must load all 28 tasks.

At the freeze these checks become a CI test ("Before the freeze", item 5).
