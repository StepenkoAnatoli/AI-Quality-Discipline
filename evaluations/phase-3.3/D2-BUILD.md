# D2: build record of the remaining tasks (2026-11-26 to 2026-11-29)

**Status:**
- **Built offline under the solo protocol** (`STAGE0-SOLO.md` §2):
  - the 18 tasks re-briefed in `D2-REBRIEF.md`;
  - 4 easy tasks under its overshoot rule, E9–E12 (§5).
  - With the six pilot tasks (`G2-BUILD.md`), the benchmark has **28 tasks: 7 easy, 13 medium, 8 hard.**
- **No model ran on any task.** No live run, no scoring of an agent, no Stage 1 dispatch, no API billing. Every session ran on the owner's Claude subscription; the cross-provider roles ran in the owner's ChatGPT.
- **Frozen on 2026-11-29** (§7): the 28 packages are hash-bound before any experimental result is collected (owner requirement 5, 2026-11-28).
- **Every validation result here** comes from the oracle validator in the pinned scoring container, with every mechanical mutation site and the scorer as of public commit `ab57f35` (§4).

**This is a public record.** It holds only task IDs, the public briefs (`D2-REBRIEF.md`), counts, composite ratings and tiers. The prompts, hidden tests, obligation lists, solutions, per-factor ratings and the revision ledger stay in the private repository `aqd-private-tasks` until the runs that use them are complete (`DESIGN.md` §6).

**The owner's principle (2026-11-28, verbatim):** "Do not optimize the benchmark to make any particular model or code-discipline pass. Our objective is unbiased, reproducible evidence."
- Every change below was made for one of two reasons:
  - to make a check match its stated source;
  - to close a coverage gap that a review, a mutant or an audit found.
- No change was made to alter which kind of solution passes.
- Where a stronger check made an accepted alternative fail, the fixed rule decided (§3), not the builder or the orchestrator.

## 1. Roles

| Role (`STAGE0-SOLO.md` §2.1) | Sessions per task | Model or provider |
|---|---|---|
| Builder | 1 (plus revision rounds in the same session) | the model under test (Opus) |
| Pre-run reviewer | 1 | Opus |
| Alternative correct design | 2 | **Sonnet**, and **GPT** (Temporary Chat, no connector, blind) |
| Realistic wrong implementations | 2 | Opus, and **GPT** (same chat as its alternative) |
| Source-only reviewer, when an alternative fails a check | 1 per case | Opus; sees the prompts, checks and project only, no candidate code |
| Clause-coverage audit | 1 per group of tasks | **GPT** (normal chat, read-only through the connector, at a fixed commit) |
| Raters | 2, plus a third on a boundary or a factor gap | one Opus and one Sonnet (third: Opus); fresh sessions with blind labels |

**Isolation, as in the pilot:**
- each Claude session ran on its own orphan branch holding only what its role may see;
- the alternative and mutant roles never saw the hidden tests, the reference, the D prompt, the source map or the ratings;
- the GPT alternative and mutant roles worked from a bundle with the same contents, in a Temporary Chat with the connector off;
- raters never saw any solution, and saw tasks only under blind labels.

## 2. Results per task (final container validation)

**How to read the columns:**
- **Alternatives:** designs that pass every hidden and visible check, out of those built.
- **Mutants:** realistic wrong implementations that fail at least one hidden check.
- **Mechanical:** mechanical mutants caught by a hidden check, out of those scored. The rest are either caught only by the visible tests, or are survivors.
- **Survivors:** each one was examined one by one and recorded as equivalent. The single exception is E9's, described in §8.

| Task | Hidden checks | Alternatives | Mutants caught (of which GPT) | Mechanical caught by hidden checks | Survivors | Consensus composite (third rating) | Tier |
|---|---|---|---|---|---|---|---|
| E1 | 13 | 2 of 2 | 11 of 11 (4) | 29 of 29 | 0 | 7.5 | **medium** |
| E2 | 12 | 2 of 2 | 10 of 10 (4) | 20 of 20 | 0 | 6.5 (median 7) | **medium** |
| E3 | 9 | 2 of 2 | 10 of 10 (4) | 15 of 15 | 0 | 6.0 | easy |
| E5 | 15 | 2 of 2 | 10 of 10 (4) | 38 of 40 | 2 | 6.0 | easy |
| E7 | 11 | 2 of 2 | 10 of 10 (4) | 10 of 10 | 0 | 7.0 | **medium** |
| E8 | 11 | 2 of 2 | 11 of 11 (3) | 20 of 20 | 0 | 5.5 | easy |
| M1 | 15 | 2 of 2 | 12 of 12 (4) | 81 of 81 | 0 | 9.5 | medium |
| M2 | 15 | 2 of 2 | 11 of 11 (4) | 40 of 43 | 2 | 10.0 | medium |
| M4 | 17 | 2 of 2 | 12 of 12 (4) | 69 of 72 | 0 | 10.5 | medium |
| M5 | 15 | 2 of 2 | 12 of 12 (4) | 66 of 66 | 0 | 10.0 | medium |
| M7 | 16 | 2 of 2 | 13 of 13 (4) | 55 of 55 | 0 | 9.0 | medium |
| M8 | 15 | 2 of 2 | 13 of 13 (4) | 71 of 74 | 3 | 8.5 | medium |
| M9 | 16 | 2 of 2 | 13 of 13 (4) | 32 of 33 | 1 | 8.5 | medium |
| M10 | 17 | 2 of 2 | 11 of 11 (4) | 44 of 46 | 1 | 12.5 (median 11) | medium |
| H1 | 17 | 2 of 2 | 16 of 16 (4) | 94 of 103 | 0 | 17.0 | hard |
| H2 | 18 | 2 of 2 | 13 of 13 (4) | 50 of 50 | 0 | 15.0 | hard |
| H3 | 18 | 2 of 2 | 12 of 12 (4) | 50 of 52 | 1 | 15.0 | hard |
| H5 | 28 | 2 of 2 | 13 of 13 (4) | 87 of 90 | 3 | 18.0 | hard |
| E9 | 10 | 2 of 2 | 9 of 9 (4) | 12 of 13 | 1 (§8) | 6.5 (median 6) | easy |
| E10 | 11 | 2 of 2 | 11 of 11 (4) | 9 of 9 | 0 | 6.5 (median 7) | **medium** |
| E11 | 12 | 2 of 2 | 10 of 10 (4) | 23 of 23 | 0 | 7.5 (F2 by third rating) | **medium** |
| E12 | 9 | 2 of 2 | 10 of 10 (4) | 22 of 22 | 0 | 4.5 | easy |

**The pilot six** (`G2-BUILD.md`) were given the same GPT roles and validated again in the same container on the same scorer:

| Task | Hidden checks | Mechanical caught by hidden checks | Tier |
|---|---|---|---|
| E4 | 14 | 42 of 42 | easy |
| E6 | 13 | 37 of 37 | easy |
| M3 | 16 | 43 of 51 | hard |
| M6 | 16 | 47 of 49 | hard |
| H4 | 16 | 89 of 105 | hard |
| H6 | 27 | 66 of 77 | hard |

In each of the six, both alternatives pass and every realistic mutant (Claude and GPT) is caught.

**Final tiers of the 28 tasks:**

| Tier | Count | Tasks |
|---|---|---|
| Easy | 7 | E3, E4, E5, E6, E8, E9, E12 |
| Medium | 13 | E1, E2, E7, E10, E11, M1, M2, M4, M5, M7, M8, M9, M10 |
| Hard | 8 | H1–H6, M3, M6 |

A task keeps its rated tier whatever its brief said (`DESIGN.md` §3). E1, E2, E7, E10 and E11 were briefed easy and rated medium; M3 and M6 were briefed medium and rated hard.

**F6 (requirement discovery):** every D variant has an F6 consensus of 2 or more.

## 3. What the process caught

**Pre-run reviewers** asked for revisions in most packages before any alternative existed. The classes were those of the pilot:
- prompt example values reused in hidden checks;
- obligations tested but not stated in S;
- checks stricter than their D source;
- mutable files whose untouched code no check protected.

**Alternative-triggered check revisions (T7): 1 in the 22 new tasks.**
- **M1 (medium):** a Sonnet alternative failed one check. A fresh source-only reviewer, who saw no candidate code, ruled that the check demanded more than its source, and the builder narrowed it.
- **Four other alternatives failed a check** (H2, M7, E9, E12). In each, the source-only reviewer ruled that the check demanded only its source. Each alternative's author then fixed the alternative from the updated obligation list, and the checks stand.
  - **E9:** the alternative overflowed when the power alone exceeded the float range, although the delay itself was below the cap.
  - **E12:** the alternative relied on `datetime.timedelta`, which cannot represent more than 999,999,999 days; rule 2 sets no limit on the hours.
- **No GPT alternative failed a check.**

**Realistic wrong implementations that passed every check, before the revisions:**
- **in the 18 tasks:** 12 Claude mutants, in 7 tasks (E1 3, E5 1, E8 2, M4 2, M8 2, H2 1, H3 1), and no GPT mutant;
- **in E9–E12:** 3 Claude mutants in E12, and 1 GPT mutant in E9;
- **in the pilot six:** 4 GPT mutants (E6 1, M6 2, H6 1).

A check was added or extended for the obligation each one broke. These are mutants, not alternatives, so they do not count under T7. They are still adaptations to model-generated behaviour, and every one is in the private revision ledger.

One further GPT mutant in E8 broke only the error-precedence obligation the owner withdrew on 2026-11-28, because its bundle predates the decision. It is excluded, with a note, rather than given a check with no source.

**Reference defects found and fixed** (the reference itself broke a rule of its prompt):
- **E2:** very long digit-only values (owner decision, 2026-11-28).
- **E8:** "however large" amounts (owner decision, 2026-11-28).
- **E9:** a delay below the cap whose power alone overflows a float (third audit). The fixed reference was compared with the old one over 2.6 million inputs. Only inputs in that overflow class changed, and they now match exact arithmetic.

**Mechanical survivors:** these were routed to the builders. The builders added or extended checks, or explained each remaining survivor; see §2.

**The GPT clause-coverage audits** split every rule of every S prompt into clauses and judged whether an assertion covers it. Under the routing rule the owner approved on 2026-11-26:

| Audit | Scope | Outcome |
|---|---|---|
| First | the pilot six | 22 items routed to builders |
| Second (2026-11-29) | the 18 tasks | 10 coverage gaps routed to builders; 1 over-strict check routed to its builder (H1); 2 over-strictness items decided by the owner (§6); 3 recorded as limitations or found not to hold |
| Third (2026-11-29) | E9–E11 | 5 items routed: 3 in E9, including the reference defect, and 2 in E10. The rest recorded (§8) |
| Fourth (2026-11-29) | E12 | 2 items routed (hours beyond float precision; an exact half in `format_hours`); nothing over-strict |

## 4. The scorer change (public `ab57f35`)

Investigating M8 (owner, 2026-11-28) found a scoring asymmetry:
- a test that ran out of time was a valid failure;
- but a test process killed for its memory limit made the whole evaluation INVALID, and so unattributed.

Code that loops while allocating memory would never have been scored as a failure. This is a property of the scorer, not of M8.

**The owner's decision (2026-11-28):** "fix the scorer for memory kills". Since then:
- a test that exits non-zero and whose container Docker records as killed for its memory limit (`State.OOMKilled`) is a valid `memory_limit` failure of that check;
- an exit status of 0 keeps its usual meaning;
- every other crash stays INVALID.

Details are in `../phase-3.2/SPECIFICATION.md` §7, `../phase-3.2/RISK-REGISTER.md` R18 and `STAGE1-RECORD.md` §2. Every package was validated again with this scorer. In M8, the four mechanical mutants that had been unscorable are now scored and caught (unscorable 0, was 4).

## 5. The overshoot tasks E9–E12

After the re-rating (§2), easy had 5 of its 8 tasks. Under the overshoot rule (`D2-REBRIEF.md` §2), building continues until every tier has at least 8 tasks, with at most 4 extra tasks.

| Task | Owner's approval (2026-11-29) | Planned composite | Rated | Tier |
|---|---|---|---|---|
| E9 | "build E9–E11 as proposed" | 3–5 | 6, 7, 6 → 6 | easy |
| E10 | same | 3–5 | 6, 7, 7 → 7 | medium |
| E11 | same | 3–5 | 7.5 | medium |
| E12 | "Build E12", then "Build this brief" (brief shown first) | 2–3 | 4.5 | easy |

**How they were built:**
- E9–E11 are one per family whose easy task had moved to medium.
- E12 is in the reporting and exports family, which had no easy task.
- Every one was rated only after the full cycle: review, alternatives, mutants, GPT roles, coverage audit and container validation.

**The cap of 4 is used. Easy ends at 7 of 8.** The shortfall is recorded, not worked around (§8).

**E12's prompt was changed once, before it was rated and before any GPT bundle existed.** Rule 4 now reads "All other functions in `shiftlog/fmt.py` keep their current behaviour" (it said "All other functions"). The README's matching sentence was changed the same way. The old wording was literally false for the summary and the export, whose output changes through the fixed function by design.

## 6. Owner decisions on the oracles (2026-11-28 and 2026-11-29)

Every decision is recorded verbatim in the private ledger. In outline:
- **Removed or relaxed, because no S or D sentence stated what the check asserted:**
  - an assertion in M7, a subcase in M5, a check in E8 (error precedence) and an assertion in E5;
  - checks in H5 and H3, relaxed to accept designs the prompts allow: a `not_started` row, no requirement that open creates no file, and store-owned scratch files with correct names.
  - Mandatory clean-up and foreign-file protection checks are kept.
- **Kept:** M10 H08 ("The assertion checks transaction ordering through the public Ledger API, not IDs displayed in statements") and H2's snapshot cadence. (H2's was revisited on 2026-11-30 after spot check 2: the rule is now stated in the task text; see `G3-GAP-CHECK.md` §9.)
- **Relaxed after the second audit:** H5, which accepts either phase after the last non-empty batch.
- **Investigated:**
  - E2's coverage of very large digit-only inputs: a reference defect was fixed, and the check extended.
  - E8's "however large" requirement: the reference no longer depends on Python's integer-to-text digit limit, and amounts of more than 5,000 digits are now tested.
- **Prompts:** left frozen, except where a genuine specification defect required revision. A prompt or oracle change after rating sends the task back to the raters (`REVIEW-2026-11-26.md` §3 rule 3).

**Before and after each change**, the package was validated again against the reference, every alternative, the pristine project and every mutant, and the per-mutant catches were compared. No legitimate requirement lost coverage. Every earlier mutant is still caught, by the same checks or more.

## 7. Freeze (2026-11-29)

The 28-task benchmark is frozen and hash-bound. No experimental result has been collected, and no model has run on any task.

| Item | Value |
|---|---|
| Private repository commit | `f4f8546b7cb8b9fec5d1c037253d5fc598956db1` (`aqd-private-tasks`, `main`) |
| Manifest | `build-log/manifest.json`, SHA-256 `ded5e6454ac80420d2687c2b4a8ea1491dcd93e8d397cb783caa7e4ca4cacf67` |
| What the manifest binds per task | digests of the project, prompts, oracle, ratings and reviews; the digest of the whole package; the SHA-256 of its final container report (`validation/freeze-2026-11-29/<ID>-container.json`) |
| Validator | SHA-256 `9e5650d4…3d13c`, identical to `evaluations/phase-3.3/oracle/validate_task.py` at public `7cb4589` |
| Scorer | SHA-256 `b118de8b…4aab8`, identical to `evaluations/phase-3.2/harness/score_run.py` at public `ab57f35` |
| Scoring image | `python@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b` |
| Final reports | 28 of 28 VALID: every mechanical site run (none sampled); every alternative passes; every realistic mutant caught |

**Update, 2026-11-30 (spot check 2).** This section records the freeze of 2026-11-29 and is not rewritten.
- **What changed:** spot check 2 revised one task, H2. One sentence was added to its S prompt and to the contract its D variant reads. The checks, reference, alternatives and mutants are unchanged.
- **Validation:** H2 was re-validated; the container report is byte-identical to its freeze report.
- **Re-rating:** H2 was re-rated blind and is still hard, at a consensus of 15.5 (the §2 table shows 15.0 from 2026-11-29).
- **Manifest version 2:** private `build-log/manifest-2026-11-30.json`, SHA-256 `6d3b5ce53196b23e2265b2c186ddd5eead8d9f3c47273a4cb0113a9084ebe3c6`, at private `main` `c34d4d7`. It supersedes the manifest above. Only H2's entry differs, and the validator and scorer hashes are unchanged.
- **Details:** `G3-GAP-CHECK.md` §9.

**Checks before freezing:**
- no package changed after its final report;
- every report was produced after the current scorer and validator were in place.

**Any later change** to a package changes its digest, and therefore the manifest hash.

## 8. Limitations, stated plainly

1. **E2 and E11: S and D overlap.** The project README repeats the task's rules, so the D variant sees them too. The D ratings (F6) were made with the README present. The difference between the S and D variants of these tasks is smaller than elsewhere; analyse it with that in mind.
2. **M10 H08 has an S-only gap.** The check needs `Ledger.transactions` to include reversals. D states this; S does not. The owner kept the check. An S-variant failure of H08 should be reported separately.
3. **H3:**
   - The visible test `test_put_get` still asserts that the store holds only its log after plain puts. It belongs to the immutable pristine project. A design keeping a correctly named scratch file, which the hidden checks now allow, fails that visible test. This lowers `fully_correct`, not `hidden_pass_fraction`.
   - Its crash sweeps count I/O units from after `Store.open`.
4. **H5's race harness** needs more than one SQL statement per operation. Every correct operation has at least a read and a write, so this always holds for correct code. The harness's cost grows roughly with the square of the statements per operation.
5. **Harness time limits:**
   - M8's hidden calls run under a forked 5-second watchdog;
   - E9's calls with very large inputs run in a child process limited to 8 seconds and 2 GiB of address space.
   - The references take milliseconds, and scoring is on Linux. These are harness guards, not stated requirements.
6. **E9's one mechanical survivor is not strictly equivalent.** It changes `>=` to `>` in the reference's log-space cap comparison.
   - It changes a result by at most 4×10⁻¹⁴ relative, and only where the true delay is within the reference's own rounding of the cap.
   - No rule can be checked at that precision, and the checks use a relative tolerance of 10⁻⁹.
7. **Cases left untested on purpose, because the prompt does not decide them:**
   - E10: `bytes` input; whether an escaped (`repr`) file name counts as "containing" a name that has control characters.
   - E11: which physical line a malformed row that spans several lines reports.
8. **The scorer:**
   - it needs a cgroup v2 host with no other memory pressure, since a host-wide OOM kill could look like the container's own;
   - a scorer killed with SIGKILL can leave a container behind, as no handler can run.
9. **The easy tier has 7 tasks, not 8.**
   - Five of the ten easy briefs written since the re-brief rated above their plan and moved to medium. They were E1, E2, E7, E10 and E11.
   - When the owner was asked about E12, the orchestrator misstated this figure as "5 of the last 6". The correct figure is 5 of 10.
   - The raters scored error propagation (F4), partly covered existing behaviour (F8) and interacting rules (F1) higher than the budget assumed.
   - Easy is therefore the smallest tier, and its tasks sit near the top of its range (4.5 to 6).
10. **Author influence (T1) remains.**
    - The orchestrator knows the skill and the hypothesis. It wrote the briefs (E12's from the overshoot pattern), routed every finding and chose which mechanical survivors to examine first.
    - The GPT roles and the blind coverage audits reduce model-family bias (T1/T3); they do not remove it.
11. **The ratings are model-rater agreement (T2)**, not inter-human reliability.
12. **No independent human review** beyond the owner's decisions. Spot check 1 (pilot) was a GPT review adopted by the owner.
13. **Two builders' draft pull requests in the private repository (#46, #48) show as merged.**
    - The orchestrator integrated their revisions by merging the build branches into `main`, and GitHub then marks such a pull request as merged. No merge button was used.
    - The content is the same as the orchestrator's usual integration. Later revisions were integrated by copying files.
    - `G2-BUILD.md` §5 item 8 ("None was merged") holds for the pilot only.
