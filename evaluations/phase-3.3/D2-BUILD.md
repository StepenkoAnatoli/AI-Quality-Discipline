# D2: build record of the remaining tasks (2026-11-26 to 2026-11-29)

**Status:**
- **Built offline under the solo protocol** (`STAGE0-SOLO.md` §2): the 18 tasks re-briefed in `D2-REBRIEF.md`, plus 3 easy tasks under its overshoot rule (§5). With the six pilot tasks (`G2-BUILD.md`) the benchmark has 27 tasks.
- **No model ran on any task.** No live run, no scoring of an agent, no Stage 1 dispatch, no API billing. Every session ran on the owner's Claude subscription; the cross-provider roles ran in the owner's ChatGPT.
- **Freeze:** §7. The benchmark is frozen and hash-bound before any experimental result is collected (owner requirement 5, 2026-11-28).
- **Every validation result here** comes from the oracle validator in the pinned scoring container, with every mechanical mutation site and the scorer as of public commit `ab57f35` (§4).

**This is a public record.** It holds only task IDs, the public briefs (`D2-REBRIEF.md`), counts, composite ratings and tiers. The prompts, hidden tests, obligation lists, solutions, per-factor ratings and the revision ledger stay in the private repository `aqd-private-tasks` until the runs that use them are complete (`DESIGN.md` §6).

**The owner's principle (2026-11-28, verbatim):** "Do not optimize the benchmark to make any particular model or code-discipline pass. Our objective is unbiased, reproducible evidence." Every change below was made to make a check match its stated source, or to close a coverage gap the audit found, never to change which kind of solution passes.

## 1. Roles

| Role (`STAGE0-SOLO.md` §2.1) | Sessions per task | Model or provider |
|---|---|---|
| Builder | 1 (plus revision rounds in the same session) | the model under test (Opus) |
| Pre-run reviewer | 1 | Opus |
| Alternative correct design | 2 | **Sonnet**, and **GPT** (Temporary Chat, no connector, blind) |
| Realistic wrong implementations | 2 | Opus, and **GPT** (same chat as its alternative) |
| Clause-coverage audit | 1 per group of tasks | **GPT** (normal chat, read-only through the connector, at a fixed commit) |
| Raters | 2, plus a third on a boundary or a factor gap | one Opus and one Sonnet; fresh sessions with blind labels |

**Isolation, as in the pilot:**
- each Claude session ran on its own orphan branch holding only what its role may see;
- the alternative and mutant roles never saw the hidden tests, the reference, the D prompt, the source map or the ratings;
- the GPT alternative and mutant roles worked from a bundle with the same contents, in a Temporary Chat with the connector off;
- raters never saw any solution, and saw tasks only under blind labels.

## 2. Results per task (final container validation)

"Alternatives" counts designs that pass every hidden and visible check, out of those built. "Mutants" counts realistic wrong implementations that fail at least one hidden check. "Mechanical" counts mechanical mutants caught by a hidden check, out of those scored; the rest are caught only by the visible tests, or are survivors examined one by one and recorded as equivalent.

| Task | Hidden checks | Alternatives | Mutants caught (of which GPT) | Mechanical caught by hidden checks | Survivors (all equivalent) | Consensus composite (third rating) | Tier |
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
| E9 | pending | pending | pending | pending | pending | pending | pending |
| E10 | pending | pending | pending | pending | pending | pending | pending |
| E11 | pending | pending | pending | pending | pending | pending | pending |

**The pilot six** (`G2-BUILD.md`) were given the same GPT roles and validated again in the same container on the same scorer: E4 14 checks, 42 of 42 mechanical; E6 13, 37 of 37; M3 16, 43 of 51; M6 16, 47 of 49; H4 16, 89 of 105; H6 27, 66 of 77. In each, both alternatives pass and every realistic mutant (Claude and GPT) is caught. Tiers: E4 and E6 easy; M3, M6, H4 and H6 hard.

**Tiers of the 24 tasks rated so far:** easy 5 (E3, E4, E5, E6, E8), medium 11 (E1, E2, E7, M1, M2, M4, M5, M7, M8, M9, M10), hard 8 (H1–H6, M3, M6). A task keeps its rated tier whatever its brief said (`DESIGN.md` §3). E1, E2 and E7 were briefed easy and rated medium, which is why E9–E11 were built (§5).

## 3. What the process caught

**Pre-run reviewers** asked for revisions in most packages before any alternative existed. The classes were those of the pilot: prompt example values reused in hidden checks; obligations tested but not stated in S; checks stricter than their D source; mutable files whose untouched code no check protected.

**Alternative-triggered check revisions (T7): 1 in the 21 new tasks.**
- M1 (medium): a Sonnet alternative failed one check. A fresh source-only reviewer, who saw no candidate code, ruled that the check demanded more than its source, and the builder narrowed it.
- Two other alternatives failed a check (H2, M7). In both, the source-only reviewer ruled the check demanded only its source; each alternative's author fixed the alternative from the obligation list, and the checks stand.
- No GPT alternative failed a check.

**Realistic wrong implementations that passed every check, before the revisions:**
- in the 18 tasks: 12 Claude mutants, in 7 tasks (E1 3, E5 1, E8 2, M4 2, M8 2, H2 1, H3 1), and no GPT mutant;
- in the pilot six: 4 GPT mutants (E6 1, M6 2, H6 1).

A check was added or extended for the obligation each one broke. These are mutants, not alternatives, so they do not count under T7. They are still adaptations to model-generated behaviour, and every one is in the private revision ledger.

One further GPT mutant in E8 broke only the error-precedence obligation the owner withdrew on 2026-11-28, because its bundle predates the decision. It is excluded, with a note, rather than given a check with no source.

**Mechanical survivors:** routed to the builders, who added or extended checks, or explained each remaining survivor as equivalent. Every survivor in §2 is examined and recorded as equivalent.

**The GPT clause-coverage audits** split every rule of every S prompt into clauses and judged whether an assertion covers it. Under the routing rule the owner approved on 2026-11-26:
- first audit (pilot six): 22 items routed to builders;
- second audit (the 18 tasks, 2026-11-29): 10 coverage gaps routed to builders, 1 over-strict check routed to its builder (H1), 2 over-strictness items decided by the owner (§6), and 3 recorded as limitations or found not to hold.

## 4. The scorer change (public `ab57f35`)

Investigating M8 (owner, 2026-11-28) found a scoring asymmetry: a test that ran out of time was a valid failure, but a test process killed for its memory limit made the whole evaluation INVALID, and so unattributed. Code that loops while allocating memory would never have been scored as a failure. This is a property of the scorer, not of M8.

**The owner's decision (2026-11-28):** "fix the scorer for memory kills". Since then:
- a test that exits non-zero and whose container Docker records as killed for its memory limit (`State.OOMKilled`) is a valid `memory_limit` failure of that check;
- an exit status of 0 keeps its usual meaning;
- every other crash stays INVALID.

Details are in `../phase-3.2/SPECIFICATION.md` §7, `../phase-3.2/RISK-REGISTER.md` R18 and `STAGE1-RECORD.md` §2. Every package was validated again with this scorer. In M8, the four mechanical mutants that had been unscorable are now scored and caught (unscorable 0, was 4).

## 5. The overshoot tasks E9–E11

After the re-rating (§2), easy had 5 of its 8 tasks. Under the overshoot rule (`D2-REBRIEF.md` §2), building continues until every tier has at least 8 tasks, with at most 4 extra tasks. The owner approved three (2026-11-29, "build E9–E11 as proposed"):
- one per family whose easy task had moved to medium;
- with the easy factor budget fixed before building (composite 3–5, a single function, at most 6 numbered rules);
- rated only after the full cycle of review, alternatives, mutants, GPT roles, coverage audit and container validation.

If any of them rates medium, a fourth is built, which the cap allows. If easy still has fewer than 8 after that, the shortfall is recorded, not worked around.

## 6. Owner decisions on the oracles (2026-11-28 and 2026-11-29)

Every decision is recorded verbatim in the private ledger. In outline:
- **Removed or relaxed, because no S or D sentence stated what the check asserted:** an assertion in M7, a subcase in M5, a check in E8 (error precedence), an assertion in E5, and checks in H5 and H3 relaxed to accept designs the prompts allow (a `not_started` row, no requirement that open creates no file, and store-owned scratch files with correct names). Mandatory clean-up and foreign-file protection checks are kept.
- **Kept:** M10 H08 ("The assertion checks transaction ordering through the public Ledger API, not IDs displayed in statements") and H2's snapshot cadence.
- **Relaxed after the second audit:** H5, which accepts either phase after the last non-empty batch.
- **Investigated:** E2's coverage of very large digit-only inputs (a reference defect was fixed, and the check extended), and E8's "however large" requirement (the reference no longer depends on Python's integer-to-text digit limit, and amounts of more than 5,000 digits are now tested).
- **Prompts:** left frozen, except where a genuine specification defect required revision. A prompt or oracle change after rating sends the task back to the raters (`REVIEW-2026-11-26.md` §3 rule 3).

**Before and after each change**, the package was validated again against the reference, every alternative, the pristine project and every mutant, and the per-mutant catches were compared. No legitimate requirement lost coverage. Every earlier mutant is still caught, by the same checks or more.

## 7. Freeze

The final benchmark is frozen and hash-bound before any experimental result is collected:
- the manifest records, per task, the SHA-256 of every package file and the final container validation report;
- the manifest's own hash is published here.

*Pending: the manifest hash, once E9–E11 complete.*

## 8. Limitations, stated plainly

1. **E2 (and E11): S and D overlap.** The project README repeats the task's rules, so the D variant sees them too. The D ratings (F6) were made with the README present. The difference between the S and D variants of these tasks is smaller than elsewhere; analyse it with that in mind.
2. **M10 H08 has an S-only gap.** The check needs `Ledger.transactions` to include reversals. D states this; S does not. The owner kept the check. An S-variant failure of H08 should be reported separately.
3. **H3:**
   - The visible test `test_put_get` still asserts that the store holds only its log after plain puts. It belongs to the immutable pristine project. A design keeping a correctly named scratch file, which the hidden checks now allow, fails that visible test. This lowers `fully_correct`, not `hidden_pass_fraction`.
   - Its crash sweeps count I/O units from after `Store.open`.
4. **H5's race harness** needs more than one SQL statement per operation. Every correct operation has at least a read and a write, so this always holds for correct code. The harness's cost grows roughly with the square of the statements per operation.
5. **M8's hidden calls** run under a forked 5-second watchdog. The reference runs in milliseconds, and scoring is on Linux.
6. **E9 does not test attempt 1025 with a cap of 1e308.** At that edge of float range the reference returns the cap.
7. **E10 does not test `bytes` input.** The prompt's rule does not decide whether `bytes` is a malformed name or a type error; the alternative reads it as the former.
8. **The scorer:**
   - it needs a cgroup v2 host with no other memory pressure, since a host-wide OOM kill could look like the container's own;
   - a scorer killed with SIGKILL can leave a container behind, as no handler can run.
9. **Author influence (T1) remains.** The orchestrator, which knows the skill and the hypothesis, wrote the briefs, routed every finding and selected which mechanical survivors to examine first. The GPT roles and the blind coverage audit reduce model-family bias (T1/T3); they do not remove it.
10. **The ratings are model-rater agreement (T2)**, not inter-human reliability.
11. **No human independent review** beyond the owner's decisions. Spot check 1 (pilot) was a GPT review adopted by the owner.
