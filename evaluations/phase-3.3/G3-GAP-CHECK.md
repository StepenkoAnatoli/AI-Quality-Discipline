# Gate G3: gap check before Stage 1 (2026-11-30)

**Status:** a read-only check of branch `ccr-9debe5c3-6udhlu` at `6a87f27`. Nothing was changed, run live or dispatched.
- **Tests:** all offline tests pass (Phase 3.3 `live/` 197; Phase 3.2 `test_harness` 68, `test_scoring` 49, `test_difficulty` 69). `test_sandbox` needs Docker and was not run here.
- **The gate itself** (`STAGE0-PLAN.md` §5, G3): every harness item of §4 merged with green CI and mock rehearsals, and the `DESIGN.md` §9 freeze recorded, before any Stage 1 run.
- **The finding:** G3 is not met. The 28-task benchmark is frozen (`D2-BUILD.md` §7), but the harness path that Stage 1 would run does not exist yet.

The names H1–H6 below are the **harness items** of `STAGE0-PLAN.md` §4, not the benchmark tasks with the same names.

## 0. A cost risk to close now, independent of G3

`.github/workflows/phase3-ab-run.yml` on `main` is the Phase 3.2 A/B run.
- **What it uses:** **repository** secrets `ANTHROPIC_API_KEY`, `AQD_NEW04_HIDDEN_B64` and `AQD_RESULTS_PASSPHRASE` (lines 478–480, 589, 659, 722–723).
- **Its only guards:** a manual dispatch from `main`, attempt 1, and typing `RUN-NEW04-AB` (lines 483–486). It has no environment, no required reviewer and no single-use check.
- **The risk:** if those secrets still exist, one dispatch spends API money. Their existence cannot be checked from here.
- **The owner's step:** in the repository's Settings → Secrets and variables → Actions, delete `ANTHROPIC_API_KEY`, and the other two if Phase 3.2 is finished.
- **The code step:** retire the workflow file in a reviewed PR.

## 1. Harness items (`STAGE0-PLAN.md` §4)

| Item | Status | What exists | What is missing | Effort |
|---|---|---|---|---|
| **H1** unexpected files as an outcome | partial | `live/results_record.py` excludes the 17 zero-byte placeholders by name, size and file type, and lists everything else; tested | Nothing calls `results_record.py`. `stage1_record.py` and the analysis drop the field, so it is not reported per arm (`DESIGN.md` §7). What a non-empty placeholder means in Stage 1 is undecided | small |
| **H2** scope violation as an outcome, `strictly_correct` | built offline 2026-11-30 (branch `harness/h2-scope-outcome`, not merged) | Before: the Stage 1 resolver (`stage1_record.py`) and `difficulty.py` treated it as a 0 for the arm. Now: `run_status.py` records native runs under the validity mode `aqd-phase-3.3-scope-outcome-v1`, where a scope violation alone is a valid run (`scope_violation: true`) that `score-all.sh` scores on its mutable files. Phase 3.2 records are byte-identical. `analyze.py` reports `strictly_correct` next to `fully_correct`, and `results_record.py`, `stage1_inputs.py` and `stage1_record.py` read the mode (`STAGE1-RECORD.md` §8, A2; `DESIGN.md` §5, note of 2026-11-30) | Review, merge with green CI. **Owner decision, 2026-12-01:** "stop rule: strictly_correct". The hard-control stop rule counts a run as a success only when it is fully correct and has no scope violation, which matches the calibration feedback (`STAGE1-RECORD.md` §8, A2.12). **Follow-up:** `score_run.build_tree` follows a symlinked parent directory; H2 keeps such runs invalid, and realpath containment in the scorer needs a new scorer version and manifest (§8, A2.6). **Post-run report:** `run_status.py` re-runs `manifest.verify` on the captured tree against the run's task manifest and requires byte equality, so the report describes this run's captured tree. The residual boundary is the captured tree itself: it is harness-written and sealed in the encrypted bundle, and only operator-level tampering could replace it, as for the rest of the capture (`STAGE1-RECORD.md` §8, A2.11) | medium |
| **H3** control-only calibration schedule kind | **merged 2026-12-01** (PR #23, fast-forward to `1fb0481`: `7dfde08` and the review fixes; CI green on `1fb0481`) | Before: `schedule.py --counterbalance` made paired blocks only; its output was refused by `stage1_record.py`, and the native preflight accepted pairs only. Now: `schedule.py stage1` builds the 28-run Stage 1 schedule from the sealed draw's calibration set for one model: 12 counterbalanced paired blocks and 4 calibration blocks of one control run on the hard tasks, with `kind` and `tier` on every run. `replace-block` appends the one replacement of a block (`replaces_block`). `schedule.validate` (and so `preflight-cc.sh`) accepts it only from the committed sealed draw (pinned label, SHA-256 and calibration set) and rebuilds it from the recorded seed; `stage1_record.py` resolves it unchanged; `analyze.py` resolves replaced slots from their replacements and sets aside the other runs of a block attempt with an infrastructure failure visible in run-status.json. Phase 3.2 output is byte-identical (`STAGE1-RECORD.md` §9, A3; fixes from the independent review of 7dfde08 in A3.6) | The freeze seed procedure (`FREEZE-RECORD.md`, "Before the freeze", item 4). For H4: the block log. `analyze.py` has none, so it can still differ from the resolver on a sandbox failure, an arm mismatch or a block-level cancellation of a block whose runs all have records. `schedule.py next` must skip, and the scoring gate must release, the unstarted runs of a cancelled or stopped block that is not replaced. Also: how a dispatch's sealed schedule maps to one block | medium |
| **H4** multi-run live dispatch | **part A built offline 2026-12-01** (branch `harness/h4-block-dispatch`, not merged); part B missing | Three single-list live jobs (probe, SMOKE, pilot), each with: a typed-confirmation guard, an approval-commit check, environment verification, a single-use environment, a step-scoped token and encrypted evidence. The offline resolver `stage1_record.py`. **Part A** (`STAGE1-RECORD.md` §11, A5): `live/stage1_dispatch.py`: the Stage 1 approval listing every run ID with block, environment, pins and H5's `task_delivery`, built from and checked against the sealed schedule; one dispatch per block attempt (`aqd-stage1-<block>`, owner decision 5), whose sealed block schedule validates on its own; a hash-chained, append-only block log, read by `schedule.py next`, the scoring and hidden-pack gates and `analyze.py` (one shared `final_block_states` with the resolver); single use per block environment, and a stage gate refusing replayed, repeated, concurrent, out-of-order and unlogged dispatches; a STOP that persists in the committed block log; usage-limit detection from CLI-authored signals only (texts not yet verified against the pinned CLI). Fixes from the independent review of `835fc62` in A5.10 | **Part B, still missing:** the gated live job and its script; `check_environment.py` and `pack_evidence.py` for the Stage 1 names; H4's own security audit (neither pack secret nor the token reaches an agent process, captures authenticity, the usage-limit texts against the pinned CLI); the full mock rehearsal of `STAGE1-RECORD.md` (finding 3). Still open from H3: `analyze.py` differs from the resolver on an arm mismatch and on a sandbox failure found only at analysis time | **large** |
| **H5** private task delivery | **merged 2026-12-01** (PR #24, fast-forward to `425e621`, after an independent review and four GPT rounds; CI green on `425e621`) | Before: the task list (`AQD_TASKS`), the consumer side of the hidden-pack layout in `score-all.sh` and the Phase 3.2 `hidden_pack.py` precedent. **Done:** the 28 IDs in `KNOWN_TASKS` (PR #21, `schedule.py` `PHASE33_TASKS`). Now: `AQD_TASK_ROOT` (unset gives the Phase 3.2 bytes, pinned by test); `live/task_pack.py`: deterministic task and hidden packs per task, a verifier against the sealed draw, the freeze manifest v2's digests (committed projection `live/manifest-v2-digests.json`) and the approval's `task_delivery` pins; delivery of the task root before the runs and of the hidden pack only after every run and the agent-account lock; the owner's `gh secret set` commands, printed only, never run from a session. Tests, broken-on-purpose rules and an offline rehearsal from pack to score. All 28 real packs verify against manifest v2; the largest is 15,264 B in base64 (task pack) and 13,416 B (hidden pack) (`STAGE1-RECORD.md` §10, A4). Fixes from the independent review of `d0d9738` (A4.9): the hidden-pack gate validates the schedule and requires every run of the blocks holding the task to have finished; the tool locks the agent accounts down itself and checks they are locked, expired and have no process (the old `passwd -S` check was already true after setup); the digest table is pinned by `DIGESTS_V2_SHA256`; over-long member names are refused | For H4: the per-block job calling `verify`, `deliver-task` and `deliver-hidden`; the per-block environments and their secrets; the approval with `task_delivery`; a security audit that neither secret reaches an agent process. No live job has ever scored | small (H4 wiring) |
| **H6** retention | partial | `results_record.py` hashes a bundle and the schedule; tested | Archiving is manual: artifacts are kept 1 day, and the hashes were copied by hand for the probe, SMOKE and pilot. `pack_evidence.py` has no Stage 1 kind. The Stage 1 record carries no bundle hashes. Hashing must happen before decryption, because Stage 1 bundles stay sealed until the confirmatory analysis | small–medium |

**A missing link across H1, H2 and H6:**
- No tool builds the per-run input that `stage1_record.py` expects.
- The scorer writes `fully_correct` and `hidden_pass_fraction` under `primary`, and the resolver reads them at the top level.
- An adapter with tests is needed (small).

## 2. The freeze record (`DESIGN.md` §9)

| Item | Tooling | State |
|---|---|---|
| Rubric, ratings and plan frozen, pinned by SHA-256; `status: frozen`, confirmatory inference sets | `difficulty.load_plan` enforces all three | **Drafted 2026-11-30** (§8): `analysis-plan-phase3.3.json` pins the rubric, the private ratings file and the draw. It loads as draft and as frozen. It is set to frozen after spot check 2 (§7) |
| Private hashes | | **Done**: `D2-BUILD.md` §7 |
| Skill SHA-256, model ID and variant, CLI version, sandbox image digest | The pins exist in the workflow, the approvals and `score-all.sh` | **Collected 2026-11-30** in the draft `FREEZE-RECORD.md` §3 and checked by an independent review. The live runner image cannot be pinned by digest; it is recorded per run via H6 |
| Thresholds, purpose, power, stop rules | Plan fields are checked. The stop rule is hard-coded in `stage1_record.py` | The stop rule is settled (§6, decision 1). The overhead, critical-regression and non-inferiority thresholds and the main contrast are not yet plan fields (draft `FREEZE-RECORD.md`, "Before the freeze", item 2) |
| Seeded counterbalanced schedule | `--counterbalance` exists and is tested | Blocked by H3. Stage 1 and Stage 2 schedules go into the freeze commit itself (`FREEZE-RECORD.md`, draft) |
| S/D variant draw | `draw/sealed_draw.py`, 21 tests (27 after the §8 review) | **Done 2026-11-30** (§8) |
| Sealed calibration/confirmatory draw | `draw/sealed_draw.py` | **Done 2026-11-30** (§8) |

## 3. Review items still open

| Source | Item | Blocks Stage 1? |
|---|---|---|
| Finding 3 (`REVIEW-2026-11-26.md`) | End-to-end rehearsal of the Stage 1 record | Yes. Waits for the H4 rehearsal |
| Finding 4 | The "semantic check-to-obligation review" is still open in the review table. The coverage audits (`D2-BUILD.md` §3) do this work; close it explicitly | Record-keeping only |
| Finding 13 | The sensitivity analysis that includes failed original blocks. The data is kept; no analysis reads it | Yes, before the plan freezes |
| Finding 14 | Per-turn usage for interrupted sessions | Yes; built with the H4 instrumentation |
| Finding 15 | The stop-rule design | Settled: §6 decision 1 (2 × 4, clustered table) |
| Finding 17 | The qualified G1 timing claim | No |
| `STAGE1-RECORD.md` §6 | Ratify the rerun rule; `replaces_block` in `schedule.py`; `analyze.py` reads slots through the resolver | Yes |
| `INTEGRATION-DRYRUN.md` | The analysis guard that rejects any timeout other than 2700 s | No: `analyze.py` already refuses it (line 251). The Stage 1 resolver gets the same guard with H1/H6 |
| `PRE-LIVE-AUDIT.md` | Its accepted residual risks (self-approval; an approval file binds values but does not prove identity; token revocation cannot be verified) | Re-assess in the H4 audit, since multi-dispatch makes them more serious |

## 4. Decisions for the owner

1. **The cost risk in §0:** delete the repository secrets, and retire the A/B workflow.
2. **The Stage 1 stop-rule design** (finding 15): keep 2 tasks × 4 repetitions with the clustered table, or 4 hard calibration tasks × 2.
3. **How Stage 1 runs are paid for.** `DESIGN.md` §10 estimates about $29, with a $60 cap. Nothing runs without written approval of the model, the run count and the cap.
4. **Public or private prompts.** `DESIGN.md` §11 says prompts are public by design. `G2-BUILD.md` and `D2-BUILD.md` keep prompts and projects private until the runs are complete. This decides whether H5 must deliver the projects and prompts as well as the hidden tests.
5. **The rerun rule** of `STAGE1-RECORD.md`: ratify it as written, or narrow it.
6. **The run ledger design for H4:**
   - (a) one shared stage environment, with a ledger that maps each deployment to its block; this relies on GitHub behaviour that must first be verified;
   - (b) one environment per block, about 32, which reuses the proven single-use check but means heavier set-up.
7. **The H5 transport:**
   - an environment-scoped secret per task pack;
   - a read-only, step-scoped credential to the private repository at the frozen commit;
   - scoring offline in the pinned container on the owner's machine (which needs a cgroup v2 host).
8. **A non-empty placeholder file in Stage 1:** a flag in the results, or an invalid run.

## 5. Suggested order of work (all offline, each a reviewed PR)

1. **§0:** the owner's step takes minutes; the PR retiring the workflow is small.
2. **Small items:**
   - the per-run adapter for the scorer's output;
   - H1 carried into the Stage 1 record;
   - H6 hashing;
   - the 28 IDs in the scheduler;
   - the two sealed draws;
   - the timeout guard.
3. **H2 and H3** (medium each), with `replaces_block`.
4. **H5** (medium), once decisions 4 and 7 are made.
5. **H4** (large), once decisions 2, 5 and 6 are made, with its own security audit and the full mock rehearsal, which also closes finding 3.
6. **The freeze record and the frozen plan** (§2). Then G3 can be assessed.

**Rough total:** one to two weeks of agent work including review cycles, plus the owner's decisions and environment set-up. No model run, no spending and no live dispatch is needed for any of it.

## 6. Owner decisions (2026-11-30)

The owner asked for the option that does the most for the project, not the easiest one, and answered "Adopt all (Recommended)" to these:

| # | Decision | Reason |
|---|---|---|
| 1 | **Stop rule: keep 2 hard calibration tasks × 4 control runs** (option a), and report the clustered table | 4 × 2 would leave 4 confirmatory hard tasks, against the 6 per tier that Stage 2 is designed for. A false stop costs an offline rebuild. A false go-on is still caught in Stage 2 by the ceiling and discriminating-share rules |
| 2 | **Payment:** the owner's Claude subscription, through the dedicated `claude setup-token` token held in the environment, with usage credits off (`STAGE0-PLAN.md` F4) | The dollar figures in `DESIGN.md` §10 date from Phase 3.2's API billing. The only API-billing path left is `phase3-ab-run.yml` (§0) |
| 3 | **Prompts and projects stay private until the runs are complete** (owner: "yes until done private") | H5 therefore delivers each task's project and prompt before the runs, and its hidden tests after. `DESIGN.md` §11 is amended |
| 4 | **The rerun rule of `STAGE1-RECORD.md` is ratified as written:** a run-level infrastructure cause cancels the whole block | It keeps control and treatment paired, and keeps exclusions from depending on the arm. It is bounded by a single replacement, the 10% stop and the sensitivity analysis |
| 5 | **H4 ledger: one environment per block** | It reuses the single-use check proven in three live runs, fails closed by construction, needs no unverified GitHub behaviour, and gives each environment only its own task. The cost is setting up about 16 environments, scripted for the owner and verified by `check_environment.py` |
| 6 | **H5 transport: environment secrets per block**, holding a task pack (project and drawn prompt) and a hidden pack, both pinned by SHA-256 in the approval and checked against the freeze manifest | The hidden pack is decoded only after both runs and the agent-account lock (the Phase 3.2 pattern), and scored in the pinned container in the same job. Measured: each pack is at most 16 KB in base64. A read-only key would expose the whole private repository; scoring on the owner's machine needs a cgroup v2 host and manual steps |
| 7 | **A non-empty placeholder means a sandbox failure:** the block becomes infrastructure-invalid, and an automatic STOP holds until the case is reviewed | The 17 files exist only because the sandbox creates them empty to block writes. A non-empty one means that protection failed, so neither run can be trusted. This matches SMOKE and D4. The record keeps the file's size and hash, never its content |

## 7. Found during this check: spot check 2 was not done

**Done on 2026-11-30;** see §9.

`STAGE0-SOLO.md` §2.4 requires **sealed spot check 2 before the freeze**: 1 task per tier, drawn by a script from the 18 non-pilot tasks, with prompt and obligations read by the owner plus obligation-to-assertion mappings, about 1.5 hours. The package freeze of 2026-11-29 (`D2-BUILD.md` §7) was made without it, and that is an orchestration oversight.
- No result exists yet, so it can still be done properly before G3.
- If it finds an unreasonable obligation, the package is revised under the usual rules and re-frozen as a new manifest version.
- It comes **before** the analysis plan is frozen, because a revision would change that task's ratings file.

## 8. Done on 2026-11-30, at the owner's request ("then do it now")

**The sealed draws** (`DESIGN.md` §4):
- **Committed before the run:** the tool `draw/sealed_draw.py` (21 offline tests, in CI; 27 after the review below), its input `draw/tiers-2026-11-30.json` (the 28 tiers of `D2-BUILD.md` §2) and `draw/DRAW-SPEC.json` (label `aqd-phase-3.3-sealed-draw-v1`, 2 calibration tasks per tier), all in commit `4541792`.
- **The run:** once, in the next commit, `3ac48de`. `draw/draw-2026-11-30.json` has SHA-256 `78071b4a817cd8518780bfeff9f4cbfee41703d10c3a506c22cd1dea2da6f43b`, and `verify` reproduces it.

| Tier | Calibration | Confirmatory |
|---|---|---|
| Easy | E5 (S), E9 (D) | E3 (D), E4 (D), E6 (S), E8 (D), E12 (S) |
| Medium | M4 (S), M10 (D) | E1 (D), E2 (D), E7 (D), E10 (D), E11 (D), M1 (S), M2 (S), M5 (S), M7 (D), M8 (S), M9 (S) |
| Hard | H1 (S), H6 (D) | H2 (D), H3 (S), H4 (D), H5 (S), M3 (S), M6 (D) |

Within every tier and set, the S and D counts differ by at most one. The draw stands as drawn. E2 and E11 drew D, the two tasks whose README repeats the rules (`D2-BUILD.md` §8 item 1), so their discovery contrast is weaker than elsewhere.

**A defect found and fixed: the analysis tool did not implement the ratified consensus rule.**
- `difficulty.py` required an integer consensus per factor. The rule ratified on 2026-11-26 is the unrounded sum of per-factor means, with a third rater at a boundary or a factor gap. Rounding a half point either way can change a tier (the M6 case that the amendment fixed), so no faithful integer file could be written.
- The fix is an opt-in `consensus_rule: "mean-sum-v2"`. It recomputes the ratified rule from the raw rater scores, refuses a stated consensus, and requires a third rater at a tier boundary or a factor gap. (As first committed in `752f426` it did not yet do so at a discovery boundary; see "Independent review" below.)
- Files without the field behave as before: all 69 existing tests pass unchanged, and 8 new tests cover the rule (22 after the review below; 91 in all).

**The plan ratings file:**
- **Built** by a script from the final blind ratings and the drawn variant of each task, with every source file's SHA-256 recorded. It is private. The first build had SHA-256 `2a25d2eab3cfa6e2f1609a69795aef16d1723d51fcdd4c62a3d829ab0de4a273`; after the review below, the rebuild that adds each rater's role has SHA-256 `2970c75975e54a3ce115f65980906fb04206e360bc2a5de80d26ff23060dc0ae`. The two differ only in the roles. After spot check 2, a third build takes H2's re-rating (§9) and is the one the plan now pins.
- **Checked:** `difficulty.py` recomputes the tier of all 28 tasks and agrees with every tier on record, including the four boundary cases: E9 6.5 easy; E2 and E10 6.5 medium; M10 12.5 medium.
- **The variants:** every D variant has a discovery score of at least 2, and every S variant at most 0.5.
- **Re-rating:** every task's final rating is newer than its last prompt or oracle change, so none needed re-rating. Intrinsic scores are identical across S and D for every rater.

**The plan:** `analysis-plan-phase3.3.json`, a draft.
- **What it uses:** primary `fully_correct`; secondary `hidden_pass_fraction`; MID 0.2; harm 0.1; 95% confidence; `min_discriminating_share` 0.45; inference set `confirmatory`; purpose `estimation` (`STAGE0-SOLO.md` D2).
- **Freezing:** it is set to frozen in the same commit as the rest of the §9 record, after spot check 2.
- **The draw pin:** `load_plan` checks the pinned draw's SHA-256 and refuses any rated task whose tier, set or variant differs from the draw (since the review below).

**Independent review of `752f426`** (a fresh-context adversarial reviewer, 2026-11-30). It found four defects. None changes a tier, a set or a variant in the plan ratings file. All four are fixed, with regression tests that fail on `752f426`:
1. **The draw pin was not checked.** `load_plan` ignored `sealed_draw`, so a changed or missing draw, or a task moved between sets, still loaded. `sealed_draw.py verify` took the label and counts from the draw itself, so a draw run with another label also verified.
   - **Fix:** `load_plan` pins the draw by SHA-256. Each rated task must be in the draw with the drawn tier, set and variant, and every drawn task must be rated. A ratings file built from another draw (`draw_sha256`) is refused. `verify --spec DRAW-SPEC.json` refuses any other label or counts, and any input other than the named file. It checks the input by path, not content, so a test run in CI also pins by content: the draw's SHA-256 `78071b4a…`, the input's SHA-256 `4fb70e61…` (as committed in `4541792`) and the plan's pin. The test also verifies the committed draw against its spec.
2. **No third rater at a discovery boundary.** An F6 value of 1.5 was classified "discovered" from two raters, and a third rater's F6 was ignored. That breaks §3 rule 2 ("uses the same consensus") and the E6 precedent (`REVIEW-2026-11-26.md` §6: 2, 1 and 2 give 2).
   - **Fix:** a discovery value strictly between two levels requires the third rater. The level and the reported value come from the median of the three raters' discovery sums. No drawn variant has F6 at 1.5.
3. **The primary pair was taken by list position.** Listing the third rater first could change a tier.
   - **Fix:** under `mean-sum-v2` every rater states a `role`: exactly two `primary` and at most one `third`. The order of the list no longer matters. For the seven three-rater tasks, all six orderings gave the same tier before the fix.
4. **The boundary test assumed unit weights.**
   - **Fix:** `mean-sum-v2` refuses a rubric unless every weight is 1 and every cut point is an integer. The shipped rubric meets both.
- **A second fresh review of the fixes** found nothing that changes a result, and four low items, all fixed:
  - the input pinned by content, as above;
  - the new draw tests now also run when the file is run directly;
  - a fractional top cut point is no longer refused, since it is never a boundary;
  - a stale test count in §2.
- **Checked after the fixes:** the fixed tool loads the plan with the rebuilt ratings file and gives the same tier, score, discovery level and discovery value for all 28 tasks as `752f426` gave on the first build. The tiers split 7/13/8. All sets and variants match the draw. Every D variant has a discovery value of at least 2.0, and every S variant at most 0.5.

## 9. Spot check 2 (2026-11-30)

**The draw:** sealed, one task per tier from the 18 non-pilot tasks, with the spec committed before the draw in the private repository. It picked E8 (easy), E11 (medium) and H2 (hard).

**The review:**
- **Who:** GPT, in a Temporary Chat with connectors off, given only the review sheet. The owner adopted the result as their own decision with one change. As with spot check 1, this is a cross-provider model check endorsed by the owner, not an independent human reading.
- **What it covered:** 41 obligations, each judged "reasonable" or "not" against the S prompt, and 9 sampled obligation-to-assertion mappings, each judged "only" or "more".

**The result:**

| Task | Obligations accepted | Mappings "only" |
|---|---|---|
| E8 | 11 of 11 | 3 of 3 |
| E11 | 12 of 12 | 3 of 3 |
| H2 | 17 of 18 | 3 of 3 |

- **E8, one obligation GPT marked "not":** the owner accepted it. The check tests behaviour the project already has, in a file the agent may not change, and the prompt asks for that behaviour to be kept.
- **H2, one obligation "not":** the checks required that no snapshot be saved below the threshold. Neither the S prompt nor the contract file the D variant reads says so; it was the builder's inferred converse of "at least".

**H2 revisits an earlier decision.** On 2026-11-29 the owner kept these checks (coverage-audit item O4, `D2-BUILD.md` §6). The owner decided again with that decision in view, choosing "H2 not, state the rule". What was new since then:
- the sealed draw put H2 in the confirmatory set as D, whose contract has the same gap;
- an unstated rule that can only be recovered from the old code would lean toward the code-discipline hypothesis, against the owner's rule: "Do not optimize the benchmark to make any particular model or code-discipline pass".

**The revision:** H2's builder added one sentence, stating the rule, to the S prompt and to the contract. Nothing else changed: not the D prompt, the checks, the reference, the alternatives or the mutants.
- **Validation:** VALID locally and in the pinned container. The container report is byte-identical to the 2026-11-29 freeze report: every candidate gives the same result on every check, mechanical mutation is 50 of 50, and the source map has no problems.
- **Re-rating:** blind, under a fresh label, by two fresh raters. The intrinsic composites were 15 and 16, so the consensus is 15.5 and H2 is **hard**, as before. D is "discovered" at 3.0 and S "specified" at 0.0. No factor gap or boundary arose, so no third rater was needed. Both transcripts were audited and show no exposure.
- **The sealed draw stands:** H2's tier did not change.

**Rebuilt and checked:**
- **The plan ratings,** third build, SHA-256 `e8c9af8c5abbb3c9040dc6f500c9a05d67f96225b5354879b6c40f6cc8a6f44b`, now pinned by `analysis-plan-phase3.3.json`. Only H2's entry differs from the second build. `difficulty.py` gives tiers 7/13/8, every set and variant matches the draw, every D variant has a discovery value of at least 2.0 and every S variant at most 0.5.
- **Manifest version 2:** private `build-log/manifest-2026-11-30.json`, SHA-256 `6d3b5ce53196b23e2265b2c186ddd5eead8d9f3c47273a4cb0113a9084ebe3c6`. It supersedes the 2026-11-29 manifest, and only H2's entry differs. The validator and scorer hashes are unchanged.
- **The sealed draw's input file** keeps citing the 2026-11-29 manifest. It was sealed before the draw, and the tiers it records are unchanged.

**Review before merge:** GPT, with the GitHub connector, reviewed the private changes up to the integrated revision and approved them with no findings. The orchestrator checked the points its answer skipped, and the commits after it: the re-rating and the manifest.

**Next:** the plan stays a draft. A freeze prepared on 2026-11-30 was withdrawn before it was pushed, after an independent review found it premature (finding 13 and H1–H6 come first, and §7 thresholds were missing from the plan). The values and the remaining steps are in the draft `FREEZE-RECORD.md`.
