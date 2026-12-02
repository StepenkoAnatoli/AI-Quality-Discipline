# Stage 1 per-run record and slot resolution: contract v1 (draft, 2026-11-26)

**Amended 2026-11-30 (amendment A1, §7): contract v2, record schema `aqd-phase-3.3-stage1-record-v2`.** Sections 1–6 are v1 as fixed before any run; §7 lists every change, each with its source.

**Amended 2026-11-30 (amendment A2, §8): contract v3, harness item H2.** A scope violation alone is a valid, scored run under the recorded validity mode; §8 lists the changes.

**Amended 2026-12-01 (amendment A3, §9): contract v4, harness item H3.** The sealed Stage 1 schedule is `schedule.py stage1`, with calibration blocks of one control run and `replaces_block` on replacement blocks; §9 lists the changes.

**Status:**
- **A proposal, to be ratified at the G3 freeze** (`STAGE0-PLAN.md` §5). It answers finding 3 of the external review (`REVIEW-2026-11-26.md`).
- **Implemented and unit-rehearsed offline:** `live/stage1_record.py`, tested by `live/test_stage1_record.py`. The tests use synthetic records only: no model, no network, no private task material.
- **Not yet rehearsed end to end** through a launcher. That needs the multi-dispatch design (H4), which does not exist yet. The H4 mock rehearsal must produce the inputs below, and this resolver must read them unchanged.

**Why it exists:** `results_record.py` describes single runs. Stage 1 also needs:
- how each scheduled slot is resolved when a block is cancelled or replaced;
- what counts as the agent's failure and what is infrastructure;
- which records hold scores, load timing and token completeness.

Without these rules fixed in advance, those choices would be made after the outcomes are known.

## 1. Inputs

| Input | Source | Contents |
|---|---|---|
| Sealed Stage 1 schedule | `schedule.py` with the control-only kind (H3) | Every run has `run_id`, `block`, `task`, `tier`, `group`, `kind` (`paired` or `calibration`) and `repetition`. A replacement block's runs also have `replaces_block` |
| Attempts | `results_record.py`, the scorer (`score_run.py`), the tamper review (`score.json`), `inspect_invocation.py` | Per `run_id`: `results`, the results-record entry, whose own `run_id`, `task` and `group` must match the schedule; `score`, the hidden-score summary (`evaluation_status`, `fully_correct`, `hidden_pass_fraction`, `requires_review`, `review_subject_sha256`); `review`, the tamper verdict (`tamper_review`, `tamper_review_subject`, `scorer_id`); `invocation`, the load-timing fields |
| Block events | The H4 launcher's block log | Per block: `state` is `completed`, `cancelled` or `not_started`, and `cause` is one of the causes in §2 |

**What a block holds:**
- a paired block holds exactly one control run and one treatment run;
- a calibration block holds one control run.

**Records outside the schedule:** a record for a run or a block that is not in the schedule is refused.

## 2. Typed causes

| Class | Cause | Counted? | Meaning |
|---|---|---|---|
| scored | none, `wrong_code`, `timeout`, `scope_violation` | yes | A valid run with a valid evaluation. A timeout is an outcome, scored on what exists. A hidden or baseline test the sandbox killed for its memory limit is a `memory_limit` failure of that check inside a valid evaluation (`score_run.py`, 2026-11-28), not an `evaluation_invalid`. A scope violation in a run the harness records as valid (after H2) is scored on its mutable files and is never `strictly_correct` |
| agent | `scope_violation` (the harness marks the run invalid for that reason alone, before H2), `tamper_confirmed` (only when the verdict names the scored code and has a `scorer_id`, as in `analyze.py`) | yes, as a failure | The arm's own failure (intention to treat, `DESIGN.md` §8) |
| infrastructure | `usage_limit`, `rate_limit`, `service_outage`, `sandbox_failure`, `operator_cancel` (block level); `provider_error`, `launcher_stopped`, `run_invalid`, `arm_mismatch`, `no_record` (run level) | no | Makes the whole **block attempt** infrastructure-invalid (§3) |
| unattributed | `evaluation_invalid`, `score_missing`, `review_pending`, `review_subject_mismatch`, `review_no_scorer`, `tamper_suspected`, `tamper_unverified`, `tamper_review_unknown`, `scope_violation_with_other_reasons`, malformed records | no | Not counted, carried into the 0/1 bounds. **Fail closed:** anything unknown lands here |
| not run | `stop` | no | The block never started because of STOP |
| stopped | `stop` | no | STOP cut the block while it ran. Both runs are set aside, as for a cancelled block, but outside the infrastructure rate |

**`arm_mismatch`:** a control that loaded the skill, a run whose arm check is not positive, or a record filed under another run, task or arm is a harness failure, never an outcome.

**Tamper review** follows `analyze.py` (`review_resolution`, `tamper_verified`). A flagged run (`requires_review`) counts only with a `none` verdict that names the scored code and has a `scorer_id`.

## 3. Block and slot rules

1. **Block cancellation** (`STAGE0-SOLO.md` D4):
   - A usage limit, rate limit, service outage or sandbox failure cancels the block.
   - So does any other infrastructure failure of one of its runs.
   - **Both runs** of that block attempt become infrastructure-invalid, even one that finished.
   - The finished run's outcome is kept in the record (`outcome_before_block_rule`) for the sensitivity analysis that includes failed original blocks (review finding 13). It never counts in the primary analysis.
2. **Replacement:** an infrastructure-invalid block, or one STOP cut or kept from starting, may be replaced **once**, at a later time, by a block with exactly the same slots (task, group, repetition and kind).
   - A slot may appear in only one original block, so a rerun cannot be scheduled as a fresh block.
   - No chains: a replacement is never itself replaced.
   - No second replacement of the same block.
   - Agent failures and wrong code are never replaced. A replacement of a block that resolved normally is refused: **no rerun for wrong code**.
3. **Slot resolution:** each slot resolves from its last attempt, which is the replacement if there is one. If the replacement also fails on infrastructure, the slot is not counted and goes into the 0/1 bounds.
4. **Evaluator problems are not rerun.** An invalid evaluation or a pending review is resolved by re-scoring or by reviewing, never by running the agent again. The slot stays unattributed until then.
5. **STOP:** blocks that never started because of STOP are `not_run`; a block STOP cut while it ran is `stopped`. Both are listed, and kept out of the infrastructure rate. A block marked as not started that has a recorded run is refused.

## 4. Outputs (`aqd-phase-3.3-stage1-record-v1`)

**Per slot:**
- `disposition`;
- `cause`;
- the attempt IDs, in order, and the attempt that resolves the slot;
- `replaced`;
- `counted`;
- `timed_out` and `scope_violation`;
- `fully_correct`, `strictly_correct` (= `fully_correct` and no scope violation) and `hidden_pass_fraction`.

**Per attempt:**
- class, cause, `timed_out`, `scope_violation`;
- `invoked`, `loaded`, `before_first_named_edit`, `shell_before_load` and `before_first_edit`;
- `total_tokens`, `tokens_missing_reason` and duration.

**Summary:**
- **Infrastructure-invalid rate:** the numerator and the denominator count every attempt that started or was cancelled, original and replacement. More than 10% sets `infrastructure_limit_exceeded` (`DESIGN.md` §6).
- **Per arm:**
  - counted and uncounted slots;
  - `fully_correct` and `strictly_correct` successes;
  - agent failures, timeouts and scope violations;
  - complete and missing token records, for the D3 censoring check;
  - invoked, loaded and loaded before the first edit, with their denominator.
  - **Counted over** the attempts that resolve counted slots, never a cancelled original. Timeouts and scope violations are counted from the runs' own flags.
- **Hard-control stop rule (≥ 7 of 8):**
  - the successes, and the slots that did not count;
  - whether the rule fires if every such slot failed, and if every one succeeded;
  - `decided`, which is true only when both bounds agree and all 8 slots exist.

**Who may see this record:** it holds treatment results, so it is produced only at analysis time (`STAGE0-SOLO.md` §2.5). Task authors see only the control-only calibration feedback (`DESIGN.md` §6).

## 5. Rehearsal cases (`live/test_stage1_record.py`, 29 tests)

**Cases:**
- a completed block;
- a cancelled block with one finished run;
- one run's provider error cancelling its block;
- a replacement that resolves the block, and one that fails again;
- a refused rerun of wrong code, a refused duplicate slot, refused double and chained replacements, and a replacement with different slots or of an unknown block;
- a timeout, with its token record missing;
- a scope violation in both harness forms, and one with another reason;
- tamper review: confirmed, verified or not; suspected; unknown; a flagged run with no verdict, with a verdict for other code, or with no scorer;
- an invalid evaluation, and malformed scores and reasons;
- a control that loaded the skill, a failed arm check, and a record filed under another run;
- process measures taken from the attempt that counts;
- STOP before a block, during a block, and a "not started" block with a recorded run;
- a block that never started because of an outage;
- the stop rule, decided and undecided under its bounds, and undecided with fewer than 8 slots;
- malformed inputs and records for unknown runs or blocks;
- the command line, both writing a record and refusing.

**Independent review (2026-11-26):** a fresh-context adversarial review of the first version found nine defects. Among them:
- flagged runs were scored as normal results, because the code read the wrong field name;
- an unverified "confirmed" verdict counted;
- a rerun could be scheduled as a fresh block;
- a record filed under the wrong run was not detected;
- process counts included cancelled attempts;
- STOP during a block could not be recorded.

It also showed that 11 of 13 rules it broke on purpose still passed the tests. All nine defects are fixed in this version.

**Do the tests catch a broken rule?** 21 rules were then broken on purpose, one at a time. Each break made at least one test fail.

## 6. Open before ratification

- **Rerun rule:** the run-level infrastructure causes cancelling the whole block goes beyond D4's wording ("a usage limit, rate limit or service outage"). It is proposed because it keeps the handling symmetric, as D4 intends. The owner ratifies or narrows it. **Ratified as written by the owner on 2026-11-30** (`G3-GAP-CHECK.md` §6, decision 4).
- **`schedule.py`:** it records reruns per slot (`replaces_slot`). H3/H4 must add `replaces_block`, and `analyze.py` must read slots through this resolver, or prove it gives the same result.
- **The H4 mock rehearsal:** it must produce real attempt and block-event files for each case in §5 and resolve them with this tool.

## 7. Amendment A1 (2026-11-30): contract v2

**Why:** the harness items H1 and H6 and the timeout guard (`G3-GAP-CHECK.md` §1 and §5 step 2), and owner decision 7 of 2026-11-30 (`G3-GAP-CHECK.md` §6). No Stage 1 run exists, so no outcome is known. The v1 rules of §1–§6 are unchanged except where this section says so.

**Contract and schemas:**
- `CONTRACT = "STAGE1-RECORD.md v2"`;
- the record's schema is `aqd-phase-3.3-stage1-record-v2`;
- the results record (`results_record.py`) is `aqd-phase-3.3-run-results-v2`.

Every v1 field keeps its name and meaning.

**A1.1 Inputs are built by a tested adapter.** `live/stage1_inputs.py` builds the attempts of §1 from the real per-run artifacts of each dispatch: the results record (`results_record.py`, with `--bundle` set to the encrypted bundle), the decrypted store, and the scorers' `score.json` files.
- `score` is the scorer's `hidden-score.json`, checked as `analyze.py` checks it. `score_run.py` writes `fully_correct` and `hidden_pass_fraction` under `primary`; the adapter lifts them to the top level, where the resolver reads them.
- `review` is the `score.json` that `analyze.py` reads. The two placeholder strings that `blind_packet.py` writes before a verdict is recorded (`"not required"`, `"REQUIRED: none|suspected|confirmed"`) mean "no verdict", as in `analyze.py`.
- `invocation` is `inspect_invocation.inspect_run` on the run's transcript.
- Each attempt also carries its `dispatch`: `schedule_sha256`, `bundle_sha256`, `runner_image` and `stop_file` from its results record. The results record's `stop_file` must be present and a boolean; it is never defaulted (A1.8). The resolver carries `stop_file` (a boolean, required whenever `dispatch` is given) into each attempt and each `dispatches` entry (A1.7).
- An unrecorded entry (no `run-status.json`) is passed through as `results_record.py` wrote it, with the placeholders it found in the captured workspace (A1.3).
- **Refused, nothing written:**
  - a results record that is not v2, lacks the encrypted bundle's hash, lacks a boolean `stop_file`, or does not match its store;
  - a recorded entry without a field `results_record.py` writes;
  - a score or review file that `analyze.py` would refuse;
  - a score directory no scheduled run owns.

**A1.2 The timeout guard.**
- **The rule:** a recorded run whose `timeout_seconds` is not exactly the pre-registered 2700 is refused (`ContractError`, no record written), whatever its validity. This is the guard `analyze.py` applies, so a dry-run record can never become Stage 1 evidence.
- **The source:** the value comes from the launcher's `run-record.json`, recorded raw: `2700.0`, `"2700"` or `true` stays as written and is refused by the exact-integer check, never turned into null. `run_record_present` is true when `run-record.json` exists, even if it cannot be read.
- **The one exception:** null is accepted only for an invalid run whose reasons include "launcher stopped at step" **and** whose `run_record_present` is `false`. The launcher stops some runs before it writes `run-record.json`, and such a run is infrastructure and never counts. A null with `run_record_present` true, absent or not a boolean is refused.

**A1.3 A non-empty placeholder is a sandbox failure.** Owner decision 7, verbatim: "A non-empty placeholder means a sandbox failure: the block becomes infrastructure-invalid, and an automatic STOP holds until the case is reviewed."
- **The attempt:** a recorded attempt whose `placeholders_not_empty` is not an empty list is infrastructure, with cause `sandbox_failure`.
- **How a placeholder is found:** `results_record.py` lists a placeholder in `placeholders_not_empty` when any of these holds:
  - its name is in the post-run findings' `unexpected` list and it is not a zero-byte regular file in the capture;
  - its name is in the findings' `symlink` or `special` list, on that finding alone. `manifest.verify` files a symlink there and a FIFO or device there, never under `unexpected`, and `pack_evidence.py` archives regular files only, so after extraction such a placeholder is absent from the capture;
  - it is present in the captured workspace and is not a zero-byte regular file (checked directly, without following links), because an empty findings object cannot tell "checked" from "not checked";
  - `pack_evidence.py`'s `evidence-manifest.json` records it with a problem. The manifest sits at the archive root, so at `STORE/evidence-manifest.json` after extraction, and the entry's path is `captures/<run>/project-final/<name>`. A problem means the file was not archived cleanly: `"symlink (not followed)"` gives type `symlink`, `"not a regular file"` gives `special`, and any other problem gives `not_archived`. A store without a manifest (never packaged) adds nothing. A manifest that cannot be read, or that does not have exactly the shape `pack_evidence.py` writes, is refused (A1.9).
  Found by the independent review of this amendment (finding 1, and finding 2), by the GPT review of 6440345..8a6c92a (A1.7) and by the GPT review of PR #21 (A1.8).
- **An unrecorded run is checked too:** without `run-status.json` the run is `recorded: false` (cause `no_record`), and there are no post-run findings. The direct check still runs if its captured workspace exists, and the evidence manifest counts whether or not it does. A `placeholders_not_empty` that is present and not an empty list makes it a sandbox failure (`sandbox_failure: true`): its block is already infrastructure-invalid through `no_record`, the other run's cause is `block_invalidated:sandbox_failure`, and the STOP holds. With neither a captured workspace nor a manifest entry, the field is absent and nothing is claimed.
- **The block's cause:** when a block cut by STOP contains a sandbox failure, every slot's cause is `block_invalidated:sandbox_failure`, whichever run had it (review finding 3).
  - An absent or malformed field counts the same way (fail closed).
  - By rule §3.1 its whole block attempt is infrastructure-invalid, even when STOP cut the block.
- **The STOP:** the record carries `stop_required` and `stop` (`required`, `reason`, `run_ids`, `cases`).
  - Each case keeps the run's placeholder names.
  - From `results_record.py`, each case also keeps each file's type, size and SHA-256, never its content.
- **Only a recorded review clears the STOP.** A review is an entry in `--sandbox-reviews`, keyed by the run.
  - It must give `placeholders`, a list of names, each one of the 17 placeholders, equal to the run's `placeholders_not_empty`; `reviewer`, a non-blank string; `reviewed_utc`, an ISO-8601 UTC timestamp ending in `Z` (for example `2026-12-01T10:00:00Z`); `conclusion`, one of `"sandbox_breached"` or `"no_breach_found"`; and `notes`, a non-blank string.
  - A review never changes a disposition: the block stays infrastructure-invalid.
  - A review for a run without a sandbox failure, or one that does not match or lacks a field, is refused (no record written).
  - A run whose `placeholders_not_empty` is malformed cannot be cleared by any review: its case stays open, with `review_rejected` saying why, and the STOP holds. Malformed means not a list, or holding a name that is not one of the 17 placeholders.
  - The tool checks the review's form, its exact placeholders and its date. The substance of the review is the owner's responsibility, recorded in git.
- **Limit:** this record is made at analysis time. Halting the next block during the runs is the launcher's job (H4), which must apply the same rule.

**A1.4 Unexpected files (H1; `DESIGN.md` §5 item 2, §7 secondary outcome).**
- **Per attempt:** `unexpected_files`, `unexpected_file_count`, `placeholders_not_empty` and `placeholder_findings`.
- **Per arm,** over the attempts that resolve counted slots, `unexpected_files` reports:
  - runs with any unexpected file;
  - the number of files;
  - the count by name;
  - runs whose count was not recorded, which are never read as zero.

**A1.5 Retention (H6).**
- **Per attempt:** its dispatch's `schedule_sha256`, `bundle_sha256`, `runner_image` and `stop_file`.
- **The record** lists `dispatches`, one per encrypted bundle, with its run IDs and `stop_file`. One bundle recorded with two schedules, two runner images or two `stop_file` values is refused.
- **`retention_complete`** is true only when every recorded attempt names its bundle.
- **Encrypted file only:** `results_record.py` records a bundle's hash only if the file has the structure of an encrypted OpenPGP message. The `--bundle` name must end in `.gpg`.
  - **What it is for:** the check guards against recording the hash of the wrong file, such as the decrypted archive, a plaintext file or a truncated upload. It checks structure only: no packet is decrypted or authenticated, so it is not cryptographic proof of encryption.
  - **Where encryption is proven:** where the bundle is made. The "Package and encrypt the evidence" step of `.github/workflows/phase3-cc-smoke.yml` decrypts the bundle right after encrypting it and compares the result with the archive (`gpg -d … | cmp`).
  - **Framing, binary:** every packet is read from the first octet to the last. Old-format headers (RFC 4880 §4.2.1) give 1-, 2- or 4-octet lengths; an indeterminate length is refused. New-format headers (§4.2.2) give 1-, 2- or 5-octet lengths. Partial body lengths are allowed only on the encrypted-data packet: the first chunk is at least 512 octets, and a final length closes the chain.
  - **Packet order and versions:** one or more Public-Key (tag 1, version 3 or 6) or Symmetric-Key (tag 3, version 4, 5 or 6) Encrypted Session Key packets. Then exactly one encrypted-data packet that ends the file: tag 9 (no version octet), tag 18 (version 1 or 2) or tag 20 (version 1).
  - **Structural minimums,** for what gpg writes (A1.9). This is not a full parser.
    - A Symmetric-Key packet of version 4 (what `gpg --symmetric` writes) needs:
      - a known cipher octet: 1–4 or 7–13, never 0 (plaintext);
      - then a complete S2K specifier with a known hash (RFC 4880 §3.7.1): type 0 is the hash; type 1 is the hash and an 8-octet salt; type 3 is the hash, the salt and a count octet.
      - The body is at least that long, and an encrypted session key may follow.
    - Every other packet needs a minimum body length:

      | Packet | Minimum body | Why |
      |---|---|---|
      | Public-Key, version 3 | 42 octets | version, 8-octet key ID, algorithm, an encrypted session key of at least 32 octets |
      | Public-Key, version 6 | 35 octets | version, key-version length octet, algorithm, at least 32 |
      | Symmetric-Key, versions 5 and 6 | 33 octets | version, cipher, AEAD algorithm, a 2-octet S2K, a 12-octet IV, a 16-octet tag |
      | SEIPD version 1 | 41 octets | version, a 16-octet AES block, 2 repeated octets, the 22-octet MDC packet |
      | SEIPD version 2 | 52 octets | version, three algorithm octets, a 32-octet salt, a 16-octet final tag |
      | AEAD | 32 octets | version, three algorithm octets, a 12-octet IV, a 16-octet final tag |
      | SED | 11 octets | an 8-octet block, 2 repeated octets, one octet of data |
  - **Lengths:** the lengths must consume the file exactly, with no truncation and no trailing octet.
  - **Armored:**
    - the file starts with `-----BEGIN PGP MESSAGE-----`;
    - armor headers (`Key: value`) run up to a blank line;
    - then come the base64 lines and an optional CRC24 line starting with `=`, which is not checked;
    - then `-----END PGP MESSAGE-----`, with only whitespace after it.
    - The base64 must decode strictly, and the decoded bytes must pass the binary check.
  - **gpg's output:** `gpg --symmetric --cipher-algo AES256`, as the workflows run it, writes a tag-3 packet followed by a tag-18 packet. Three real messages of that form are test fixtures: one binary, one armored, and one with partial body lengths.
  - **Refused:** anything else, including:
    - plaintext;
    - a gzip or tar archive;
    - a session key packet alone;
    - hollow packets with the right framing and versions but nothing inside;
    - an armor header around plaintext;
    - trailing or missing bytes.
- **The runner image:**
  - `runner_image` is `{os, version}` from the runner's `ImageOS` and `ImageVersion`, or null when the environment does not provide them;
  - it is recorded only if `results_record.py` runs on the runner itself, and H4 decides where that happens.

**A1.6 Other fields:**
- each attempt also carries `timeout_seconds`, `sandbox_failure` and `stop_file`;
- each recorded results entry also carries `run_record_present`;
- the summary adds `sandbox_failures`.

**A1.7 Fixes from the GPT review of 6440345..8a6c92a (2026-11-30).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that failed before it.
1. **A symlinked or special placeholder lost in packaging** is a sandbox failure on the post-run finding alone; its `placeholder_findings` type comes from that finding when the file is absent from the capture (A1.3).
2. **A run without `run-status.json`** still has its captured placeholders checked, and a non-empty result makes decision 7's STOP hold (A1.3).
3. **The bundle check is positive:** an OpenPGP message is required, not just "not gzip or tar" (A1.5).
4. **The timeout is recorded raw,** with `run_record_present`; the null exception needs that field false (A1.2).
5. **A sandbox review is checked field by field,** and a malformed placeholder record cannot be cleared (A1.3).
6. **`stop_file` is carried** into each attempt and dispatch entry, as A1.1 said (A1.1, A1.5).

**A1.8 Fixes from the GPT review of PR #21 (2026-11-30).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that failed before it.
1. **An armored bundle is decoded,** not accepted on its header: the END marker is required, and the base64 body must decode to bytes that pass the binary check (A1.5).
2. **A binary bundle is walked packet by packet:** session key packets, then exactly one encrypted-data packet, consuming the file exactly. A session key packet alone is refused (A1.5). This checks framing and order only; A1.9 adds structural minimums, and neither is proof of encryption.
3. **The evidence manifest counts:** a placeholder that `pack_evidence.py` recorded with a problem (a symlink it did not follow, or a non-regular file) is a sandbox failure for its run, recorded or not (A1.3).
4. **Only the 17 placeholder names:** a run's list or a review's list with another name is malformed. A review that names one is refused, and the run's STOP cannot be cleared (A1.3).
5. **`stop_file` is never defaulted:** a results record without a boolean `stop_file` is refused (A1.1).

**A1.9 Fixes from the GPT review of eb0ac0c (2026-11-30).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that failed before it.
1. **Hollow packets are refused.** The review's 8-octet example was accepted: a Symmetric-Key packet holding only version 4 and AES-256, then an SEIPD packet holding only version 1 and one octet. A1.5 now lists the structural minimums. Its wording says what is checked, and that the check is not proof of encryption: the workflow proves encryption by decrypting and comparing.
2. **The evidence manifest must have the shape `pack_evidence.py` writes.**
   - The top level must be exactly:
     - `schema` equal to the integer 2;
     - `run_id`, a string or null;
     - `created_utc`, a string;
     - `files`, `required`, `missing` and `problems`, each a list;
     - `token_shaped_files`, a count;
     - `status`: `complete`, `incomplete`, `no-evidence` or `exposure-suspected`;
     - optionally `note`, a string;
     - optionally `kind` (`smoke` or `pilot`), only together with `run_ids`, a list of strings.
   - Each `files` entry needs:
     - `path`, a string;
     - `problem`, null or a string;
     - optionally `size` (a count) and `sha256` (64 hex), together, and required when `problem` is null;
     - optionally `token_shaped`, true.
   - Anything else is refused and no results record is written. That includes `{"files": []}` alone.
   - Real `pack_evidence.pack` output passes, for the probe, smoke, pilot and no-evidence forms.

**A1.10 Fix from the GPT review of b8e3a8e (2026-11-30).** No Stage 1 run exists, so no outcome is known. The evidence manifest must also hold the values `pack_evidence.pack` can write, not only the right types:
- `files` sorted by path, each path once;
- a `no-evidence` manifest lists no files, missing paths, problems or token-shaped files;
- `required` equals exactly `pack_evidence.required(runs, kind)` for the manifest's own mode and runs. The reader imports the packager's function rather than a copy, so the two cannot drift. A probe names its run in `run_id`; smoke and pilot name theirs in `run_ids`, with `run_id` null. This was added after the final GPT review of PR #21, which showed that a smoke manifest listing only the top-level files, and a no-evidence manifest with an empty `required`, both passed;
- the run IDs have the packager's format (`r-` and 10 hex digits). When `results_record.py` builds a store's record, the manifest must name **exactly the runs of the store's sealed schedule**, which it has already verified. A manifest for fewer runs is self-consistent but describes less than the dispatch did, so it is refused (final GPT review of 0a1d11b). The schedule is the authority, not the packager's table of run counts: Stage 1 dispatch sizes are H4's to set;
- outside `no-evidence`, `missing` is exactly the required paths that were not archived, in order;
- every problem the packager derives from an entry is in `problems`: any problem of a required file, and any problem other than an unfollowed symlink of another file. `problems` may hold more, because the packager also adds walk errors and malformed required files that the entries do not show. So this is containment, not equality (also from the final GPT review of PR #21);
- `token_shaped_files` equals the number of entries marked `token_shaped`;
- `status` follows from these: `exposure-suspected` if any file is token-shaped, else `incomplete` if anything is missing or has a problem, else `complete`.

Anything else is refused and no results record is written. This catches corruption and packaging bugs. A forged manifest inside a forged bundle is outside what a reader-side check can stop: the bundle's integrity rests on the workflow (A1.5). The regression tests (`test_the_evidence_manifest_must_keep_pack_evidences_invariants`, `test_the_manifest_reader_recomputes_required_and_problems_from_the_packager`, `test_the_manifest_must_name_exactly_the_runs_of_the_sealed_schedule`) cover the review's example (a "complete" manifest with nothing required) and one case per rule. The validator of b8e3a8e accepted each of them. A real smoke manifest still passes. The older end-to-end manifest fixture was made consistent with these rules. It was hand-built with unsorted files and an empty `required` list, which the real packager never writes. It is now a pilot manifest for the store's six scheduled runs, with `required` from `pack_evidence.required()`. The shape test checks the probe and smoke forms with the shape check alone, because the test store holds a pilot schedule.

**Tests:**
- `live/test_stage1_record.py` has 11 new cases.
- `live/test_stage1_inputs.py` (10 cases) covers the adapter. It includes an end-to-end case: synthetic stores → `results_record.build` → `stage1_inputs.build` → `stage1_record.resolve`, with the expected dispositions.
- `live/test_results_record.py` has 4 new cases.
- **The v1 rehearsal cases are unchanged,** except for two things:
  - their helper now stamps the fields a v2 results record always holds (`timeout_seconds` 2700, `placeholders_not_empty` empty, and since A1.7 `run_record_present` true);
  - the command-line case expects schema v2.
- **18 of the new rules were broken on purpose, one at a time.** Each break made at least one test fail.
- **A1.7 added 12 cases,** 4 in each of `live/test_results_record.py`, `live/test_stage1_record.py` and `live/test_stage1_inputs.py`; each failed before its fix. Existing cases changed only where A1.7 changes the contract:
  - fake bundles are now OpenPGP-shaped;
  - sandbox reviews carry the new fields;
  - the null-timeout case states `run_record_present` false;
  - the raw-timeout case expects `"2700"` and `true` kept, not nulled.
- **25 of the A1.7 rules were broken on purpose, one at a time** (in a scratch copy, running these three test files). Each break made at least one test fail.
- **A1.8 added 7 cases:**
  - 4 in `live/test_results_record.py`: complete binary messages, armored messages, the evidence manifest, and a malformed manifest;
  - 1 in `live/test_stage1_record.py`: review names;
  - 2 in `live/test_stage1_inputs.py`: the realistic path, packaged with `pack_evidence.pack`, extracted, with no `run-status.json`; and a missing or malformed `stop_file`.
- Each A1.8 case failed on 6bc8850.
- **Existing cases changed in A1.8:**
  - the bundle fixtures are now complete messages: a real gpg message embedded as bytes, or session key packets followed by an encrypted-data packet;
  - in the A1.7 bundle case, each accepted fixture is a complete message, and each refused fixture is followed by an encrypted-data packet, so it is refused for its own reason.
- **27 of the A1.8 rules were broken on purpose, one at a time.** Each break made at least one test fail.
- **A1.9 added 2 cases,** both in `live/test_results_record.py`: hollow packets (with the review's example and near-misses on both sides of each minimum), and the manifest shape (with real `pack_evidence.pack` output). Each failed on eb0ac0c.
  - A real gpg message with partial body lengths (716 octets) is a new fixture.
  - The adapter's fake bundle grew to a 65-octet SEIPD packet, because the old 33-octet one is below the new minimum.
- **29 of the A1.9 rules were broken on purpose, one at a time.** Each break made at least one test fail.

## 8. Amendment A2 (2026-11-30): contract v3, harness item H2

**Why:** harness item H2 (`G3-GAP-CHECK.md` §1; `DESIGN.md` §5 item 1). Before H2 the harness made every scope violation an invalid run, so the "valid run with a scope violation" form that §2 already names could not arise, and such a run was never scored. No Stage 1 run exists, so no outcome is known. §1–§7 are unchanged except where this section says so.

**Contract and schemas:**
- `CONTRACT = "STAGE1-RECORD.md v3"`;
- the results record (`results_record.py`) is `aqd-phase-3.3-run-results-v3`;
- the record's own schema stays `aqd-phase-3.3-stage1-record-v2`: no output field changes.

**A2.1 The validity mode is recorded, never inferred.**
- `run_status.py` writes run-status.json under the mode of its interface:
  - `opencode` (Phase 3.2): the rules and the file are unchanged, and no field is added;
  - `claude-code` (the native launcher, `launch-run-cc.sh`): `validity_mode` `"aqd-phase-3.3-scope-outcome-v1"`, with `scope_violation` (a boolean) and `outcome_reasons` on every run.
- Under that mode:
  - a run whose only invalid reason would be `immutable files changed or missing` is **valid**, with `scope_violation` true and the reason in `outcome_reasons`, not in `invalid_reasons`;
  - with any other reason the run stays invalid, the scope reason stays in `invalid_reasons`, and `outcome_reasons` is empty. The resolver leaves it unattributed (`scope_violation_with_other_reasons`), as in §2.
  - a scope violation whose post-run findings list any `symlink` or `special` entry also stays invalid (A2.6, finding 4). The scope reason stays first in `invalid_reasons`, followed by a reason that names those entries, and `score-all.sh` does not score the run.
  - so does a scope violation whose post-run report is incomplete, malformed or foreign (A2.8 finding 1, A2.9). verify-post.json must be `manifest.verify`'s complete post-run report for the run's own task (`run_status.post_report_problem`):
    - exactly its top-level keys (`VERIFY_REPORT_KEYS`);
    - `schema_version` the integer 1, `kind` `"aqd-phase-3.2-verify-report"` and `phase` `"post"`;
    - `task` equal to the task named in the launcher's run-record.json. A run record without a task fails;
    - `files` an object mapping each path to exactly `{sha256, status}`: a 64-hex digest and one of `manifest.verify`'s statuses. It may be empty, because links and special files are never listed there;
    - `integrity_ok` false;
    - `findings` holding exactly `VERIFY_FINDING_KEYS`, each a sorted list of distinct strings, with at least one `immutable_modified` or `immutable_missing` entry;
    - `files` and `findings` agreeing as `manifest.verify` derives them (A2.10);
    - and, deciding, the report being exactly what `manifest.verify` writes when re-run on this run's captured tree, `CAP/project-final`, against the task manifest the launcher used (A2.11).
    The added reason names the first problem found.
- **Why the interface selects the mode:** Phase 3.3 runs only on the native CLI (`DESIGN.md` §5, amendment of 2026-11-30), and every Phase 3.2 record is OpenCode. A separate switch would allow combinations that no analysis covers.
- **One reader:** `run_status.scope_outcome` reads the mode and checks the fields against it. `results_record.py` and `analyze.py` use it. A run-status.json that contradicts its mode is refused: no results record or report is written.

**A2.2 Scoring.** `score-all.sh` scores every run whose run-status.json says `valid`, so a valid scope-violating run is scored like any other.
- `score_run.py` builds the scored tree from the pristine project plus only the task's mutable files (`build_tree`). An agent's change to an immutable file never reaches the scored code (`test_scoring.py`, `test_only_mutable_file_is_scored_and_additive_tests_run_separately`).
- `score_run.py` and `score-all.sh` are unchanged.

**A2.3 The results record (schema v3).**
- Each recorded run carries `validity_mode`: run-status.json's own value, or null when the field is absent (the Phase 3.2 rules).
- `scope_violation`:
  - under the mode, it is read from run-status.json's `scope_violation` through `run_status.scope_outcome`;
  - without a mode, it is read from the reasons, as in v2.
- Every v2 field keeps its name and meaning.

**A2.4 Stage 1 inputs.** `stage1_inputs.py` refuses, with nothing written:
- a results record that is not v3;
- a recorded entry without `validity_mode`;
- a recorded entry whose `validity_mode` is not `"aqd-phase-3.3-scope-outcome-v1"`. A record made under the Phase 3.2 rules never scores a scope violation, so it cannot report `fully_correct` and `strictly_correct` separately.

**A2.5 The resolver (`run_cause`).** Each of these is `unattributed` with cause `record_malformed`, never counted:
- a `validity_mode` other than null or `"aqd-phase-3.3-scope-outcome-v1"`;
- under that mode, an invalid run whose only reason is the scope reason. The mode makes such a run valid, so the record contradicts itself. The v1 rule in §2 (an agent failure) still applies to records without a mode, made before H2;
- a valid run whose `scope_violation` is not a boolean.

Under the mode, a valid run with `scope_violation` true resolves in one of three ways (A2.7):
- **Its evaluation and review are clean:** it is `scored`, and never `strictly_correct`.
- **They are not clean:** the causes `score_missing`, `evaluation_invalid`, `review_pending`, `review_subject_mismatch`, `review_no_scorer`, `tamper_suspected`, `tamper_unverified`, a verified `tamper_confirmed`, or `tamper_review_unknown`. It is then `agent` with cause `scope_violation` (`fully_correct`, `strictly_correct` and `hidden_pass_fraction` are false, false and 0).
- **Its score is malformed** (`score_malformed`): it stays unattributed, failing closed.

**What does not change:**
- A valid run with `scope_violation` true and a clean evaluation and review is `scored` (otherwise an agent failure, A2.7). It counts in `fully_correct` at its scored outcome, never in `strictly_correct`. Its cause is `scope_violation` when its code is fully correct, as §2 and `_outcome` already had it.
- **The stop rule counts `strictly_correct`** (owner decision, 2026-12-01; A2.12).
  - A hard control run is a success only if it is fully correct **and** has no scope violation. A fully correct run with a scope violation is not a success.
  - The calibration feedback (`analyze.calibration_feedback`, intention to treat) counts the same run as a control failure, so the two now agree.
  - The thresholds are unchanged: 8 hard control runs, stop at 7 or more.
  - Before this decision the two disagreed about this one case (review of 8d6a2ab, finding 3).

**`analyze.py` (outside this contract, for the same records):**
- Records of different validity modes are never pooled.
- The report adds `validity_mode`, `primary.strictly_correct` and `scope_violations`.
- The difficulty analysis still counts a valid scope-violating slot as a failure of its arm (intention to treat). `decision_if_scope_violations_were_nonvalid`, `agent_failures` and `itt_dependent` therefore mean what `DESIGN.md` §5 says. Its `fully_correct` per tier and discovery level is the `strictly_correct` one.
- `difficulty_as_scored` reports the scored `fully_correct` per tier and discovery level. Its label and the inference of every entry are `descriptive`, and its interpretation says it is not a test (A2.6, finding 2). It carries the same scope sensitivity.
- **In the difficulty analysis, a scope violation counts as a failure of its arm whatever its evaluation or tamper review** (A2.6, finding 1). That covers an invalid, missing or pending evaluation, a "suspected" verdict, and a "confirmed" one, verified or not. Before H2 such a run was never evaluated or reviewed, so the same agent behaviour gives the same report as before H2.
- **This resolver applies the same rule** (A2.7). A valid scope-violating run under the mode whose evaluation or review is not clean is an agent failure with cause `scope_violation`, the disposition `analyze.itt_slots` gives it.

**A2.6 Fixes from the independent review of 8d6a2ab (2026-11-30).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that failed on 8d6a2ab.
1. **Intention to treat, whatever the evaluation** (`analyze.itt_slots`). At 8d6a2ab only a valid row with a scope violation was turned into an agent failure. A scope-violating run whose evaluation was invalid, missing or pending, or whose tamper verdict was "suspected" or an unverified "confirmed", became a non-valid slot. That slot was imputed both 0 and 1, where before H2 it was a failure (0). Now every slot whose resolving attempt is a valid run with a scope violation takes the pre-H2 shape, including one with a verified "confirmed" verdict. Before H2 that run was never reviewed and was a scope failure, so it stays a scope failure here, not a tamper failure. Test: `test_a_scope_violation_is_a_failure_of_its_arm_whatever_its_evaluation_or_review`, the reviewer's case (four hard tasks, one control scope run each), which gives exactly the pre-H2 report for each status. The same is shown through `analyze.main` for an invalid evaluation and a "suspected" verdict.
2. **The scored view is labelled descriptive.** It kept `label` "confirmatory", `plan_purpose` "confirmation" and the ITT interpretation. Now `label` and every entry's `inference` are "descriptive", the purpose survives only as `plan_purpose_of_the_itt_report`, and the interpretation says what the view is.
3. **The stop rule and the calibration feedback** disagreed about one case. Neither metric was changed then. The owner decided the stop rule's metric on 2026-12-01 (A2.12).
4. **A symlinked directory is never scored.** `score_run.build_tree` checks `islink` on the mutable file itself, not on its parent directories. A mutable file under a symlinked directory is read from wherever the link points. H2 made such a run reachable: replacing a directory with a link removes its immutable files, which is a scope violation alone, so the run was valid and scored.
   - **The fix:** in the scope-outcome mode, `run_status.py` makes a scope violation valid only when the post-run findings list no `symlink` and no `special` entry. Otherwise the run stays invalid, with a reason naming them. Test: `test_a_scope_violation_with_a_symlinked_directory_stays_invalid_and_is_not_scored`, with a real `manifest.verify` of a tree whose `jobqueue/` is a link, and `score-all.sh`'s gate.
   - **Not changed:** `score_run.py`. Its SHA-256 is bound by the private manifest and the draft freeze record.
   - **Follow-up, not done:** harden the scorer itself (realpath containment of every path `build_tree` reads, parents included). That needs a new scorer version, a new private manifest entry and a new freeze-record hash.
   - **Still exposed, and not made worse by H2:** a valid run without a scope violation whose mutable file sits under a symlinked directory. That case, and Phase 3.2, are as they were.

**A2.7 The resolver applies §2's rule whatever the evaluation (2026-11-30, the orchestrator's decision).** This implements text that is already ratified; it adds no new rule:
- §2 of v1: "a scope violation is an agent failure";
- `DESIGN.md` §5: a slot whose run broke the file rule counts as a failure (0) of its arm.

**Before:** at 8a7907c, `run_cause` classified a valid run by its evaluation and review first. So a valid scope-violating run with an unclean evaluation or review was unattributed. With a verified confirmed verdict it was an agent failure, but with cause `tamper_confirmed`. `analyze.itt_slots` counted all of these as agent scope failures.

**Now:** `run_cause` gives `agent` / `scope_violation` for the causes in `SCOPE_NOT_CLEAN` when the run is valid, under the mode, with `scope_violation` true.

**Unchanged:**
- a clean evaluation is still scored, never `strictly_correct`;
- the scope reason together with another reason stays unattributed;
- a malformed score stays unattributed;
- an arm mismatch stays infrastructure;
- the stop-rule metric, which the owner decided afterwards (A2.12).

**Tests,** each failing on 8a7907c:
- `live/test_stage1_record.py`, `test_h2_a_scope_violation_is_an_agent_failure_whatever_its_evaluation_or_review`, one subtest per cause. Each first checks that the same entry without a scope violation resolves to that cause.
- `live/test_stage1_inputs.py`, `test_h2_the_stage1_record_and_analyze_agree_on_every_scope_violation`. One real store is read both ways: `stage1_inputs.py` → `stage1_record.py`, and `analyze.resolve_slots` → `itt_slots`. There is one subtest per cause, plus the clean case.
  - **Every case:** the Stage 1 slot and the ITT input of `analyze.py` agree. The resolver gives an agent failure, or a scored slot that is not strictly correct, and `analyze.py` gives an agent scope failure.
  - **The clean case:** both also score the run on its mutable files.
  - **One difference in `analyze.py`'s primary outcome, which predates H2 and is not about scope.** An unknown verdict on an unflagged run is ignored by `analyze.review_resolution` (the run stays a scored row). The resolver refuses an unknown verdict whatever the flags.

**A2.8 Fixes from the GPT review of PR #22 (head dd5c1b0, 2026-12-01).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that failed on dd5c1b0.
1. **Missing findings are not proof of no links** (`run_status.post_report_problem`, named `findings_problem` at 648e052).
   - **The defect:** at dd5c1b0 a native run whose verify-post.json was only `{"integrity_ok": false}` had the scope reason alone. It was made valid, because absent findings read as "no symlink and no special entry".
   - **The fix:** in the scope-outcome mode, a scope violation becomes a valid run only when the post-run report has the complete findings object described in A2.1, with `symlink` and `special` empty. At 648e052 only the findings and `integrity_ok` were checked; A2.9 adds the rest of the report.
   - **Anything else** keeps the run invalid: the scope reason comes first, then a reason naming the problem.
   - **Phase 3.2 records are unchanged.**
   - **Tests:** `test_harness.py`, `ScopeFindingsGateTests`. They cover the reviewer's reproducer; findings missing, empty, null or not an object; a key missing, not a list, holding a non-string, or unknown; `integrity_ok` missing; and no immutable finding. None of these is selected by `score-all.sh`'s gate. A real `manifest.verify` report of a scope-only change is still valid and scored, and its findings keys are pinned to `VERIFY_FINDING_KEYS`.
2. **The resolver checks every invariant of the mode** (`stage1_record.mode_contradiction`).
   - **The defect:** a recorded entry with `valid` true, the mode, `scope_violation` false and the scope reason in `invalid_reasons` was counted, and was strictly correct.
   - **The fix:** `run_status.scope_outcome`'s invariants now apply to the fields `results_record.py` v3 carries; it writes no `outcome_reasons`.
     - `scope_violation` is a boolean;
     - a valid run lists no invalid reason;
     - an invalid run lists one, is never invalid for the scope reason alone, and carries the scope reason exactly when `scope_violation` is true.
     - An invalid run with the scope reason and another reason correctly has `scope_violation` true, as `run_status.py` writes it.
   - **Any contradiction** is unattributed, with cause `record_malformed`.
   - **`stage1_inputs.py`** refuses such an entry. It also refuses an entry whose `valid`, `invalid_reasons`, `validity_mode` or `scope_violation` differs from the store's own run-status.json, read through `run_status.scope_outcome`.
   - **Tests:**
     - `test_h2_a_record_must_keep_every_invariant_of_its_mode`: the reproducer and each invariant, plus the records the mode allows;
     - `test_h2_a_results_record_that_contradicts_its_mode_or_its_store_is_refused`: the reproducer, a contradiction, and two entries that are self-consistent but differ from the store.
3. **The gate checks know the mode.** `check_smoke.py` and `check_pilot.py` now fail a run whose `validity_mode` is present and is not `"aqd-phase-3.3-scope-outcome-v1"`. A null or absent mode (a record made before H2) still passes. Tests: one per checker.

**A2.9 Fix from the GPT review of 648e052 (2026-12-01).** No Stage 1 run exists, so no outcome is known. The regression tests failed on 648e052.
- **The defect:** `findings_problem` checked only `integrity_ok` and the `findings` object. A report with complete findings but no `schema_version`, `kind`, `phase`, `task` or `files`, or with `phase` "pre", still made a scope-only run valid. That contradicted the claim of "a complete `manifest.verify` report".
- **The fix:** `post_report_problem(post, task)` checks the whole report, as A2.1 now lists. The task comes from the launcher's run-record.json. A run record without a task fails the check, so the run stays invalid.
- **Unchanged:** Phase 3.2 records.
- **Tests** (`test_harness.py`, `ScopeFindingsGateTests`):
  - `test_the_report_envelope_is_what_manifest_verify_writes` pins `VERIFY_REPORT_KEYS`, the schema version, the kind and the file statuses to a real `manifest.verify` post-run report;
  - `test_an_incomplete_or_foreign_report_envelope_keeps_a_scope_violation_invalid` covers the reviewer's reproducer (findings complete, no envelope), each envelope key missing, an unknown key, another kind, schema version 2, "1" or true, phase "pre", another task or none, malformed `files` and file entries, and a run record without a task. Each stays invalid and is not selected by `score-all.sh`'s gate. The same real report, whole, is still valid.

**A2.10 From the GPT review of c1f6212 (2026-12-01).** No Stage 1 run exists, so no outcome is known.

**1. `files` and `findings` must agree** (`run_status._files_findings_disagreement`).
- **The defect:** at c1f6212 the two were checked only for shape. Marking the modified immutable file `unchanged` in `files`, while `findings` still listed it, made a scope-only run valid.
- **What `manifest.verify` derives, and so what is now required:**
  - every findings list is sorted, with no duplicate;
  - each of `immutable_modified`, `mutable_changed`, `additive_changed`, `additive_new`, `tolerated` and `unexpected` equals exactly the paths of that status in `files`. The one exception: an immutable file replaced by a symlink, which `manifest.verify` lists under `immutable_modified` and `symlink` and never in `files`;
  - a `symlink` or `special` path is never in `files`, and never both;
  - a `*_missing` path was never seen, so it is in no other list and in one missing category only.
- **Not derivable from the report alone:** whether every expected path is accounted for. That needs the task's manifest, so a missing path left out of every `*_missing` list cannot be detected here.
- **Any disagreement** keeps the run invalid, with a reason naming it.
- **Tests** (`test_harness.py`, `ScopeFindingsGateTests`):
  - `test_files_and_findings_must_agree_as_manifest_verify_writes_them` covers the reviewer's reproducer, a finding for a file absent from `files`, a changed file missing from its finding, statuses swapped between categories, a finding moved to another category, every overlap the rules forbid, an `immutable_modified` path that is neither a file nor a link, and an unsorted or duplicated list. Each case must be refused for this reason and not by a later rule. All failed on c1f6212. The genuine report still passes.
  - `test_a_genuine_report_with_a_symlinked_immutable_file_is_consistent` checks the exception on a real `manifest.verify` report. That run stays invalid through the symlink rule of A2.6.

**2. Provenance.** This part claimed that the reader could not prove the report came from this run. That was an overstatement, and A2.11 replaces it. Re-running `manifest.verify` on the captured tree proves the report describes this run's captured workspace, with no change to the report format.

**A2.11 The post-run report is re-run, not only read (the GPT review of db5dfee, 2026-12-01).** No Stage 1 run exists, so no outcome is known. The regression tests failed on db5dfee.

**The defects:**
- `post_report_problem` still accepted reports `manifest.verify` could never write. The reviewer's example: the modified immutable file marked `unchanged`, `immutable_modified` emptied, and a ghost path under `immutable_missing`. Missing-path membership and the status against the manifest's category and hash were not checked.
- A2.10 overstated the provenance limit.

**The fix** (`run_status.reverify_problem`, H2 mode only), replacing piecemeal checks with the root one:
- `launch-run-cc.sh` already writes verify-post.json with `manifest.py verify --manifest "$MANIFEST" --tree "$CAP/project-final" --phase post`. It now also passes `--manifest "$MANIFEST"` to both `run_status.py` calls. The run record carries no manifest path, so that is how run_status learns it.
- **The manifest is bound to the run.** It must be a project manifest for the run record's task. Its `workspace_sha256` must be the hash of its own files, and equal the run record's `workspace_sha256`.
- **`manifest.verify` is re-run** on `CAP/project-final` for the post phase. verify-post.json must equal the re-run byte for byte, as `manifest.py` writes a report: sorted keys, indent 2, UTF-8, a final newline.
- **Determinism:** `verify` reads only the tree and the manifest, sorts every list, and writes no timestamp.
- **Any of these keeps the run invalid**, with a reason starting "scope violation not confirmed by re-running manifest.verify": no manifest given; a manifest that is unreadable, of another kind, for another task, or bound to another workspace; a missing captured tree; a verify error; or any difference.
- **The structural checks of A2.8–A2.10 are kept, not removed.** They run first and are cheap, and their reasons say what is wrong. The re-run is the check that decides.
- **Phase 3.2 records are unchanged.**

**Tests** (`test_harness.py`, `ScopeFindingsGateTests`, `test_the_report_must_be_manifest_verify_rerun_on_the_captured_tree`):
- **Reports that pass every structural check but are refused by the re-run:**
  - the reviewer's ghost-path reproducer;
  - a changed file reported unchanged, with the findings adjusted to match;
  - a consistent report from another run of the same task, whose tree differs.
- **The same content written in another format.**
- **Manifest cases,** each refused for its own reason: no manifest; a missing manifest; a manifest that is not JSON, not a project manifest, for another task, or bound to another workspace; files that do not match the stated `workspace_sha256`; the right files with a wrong stated `workspace_sha256`; malformed files; and files on which `manifest.verify` raises (no category).
- **Tree cases:** the captured tree missing; the tree changed after verify-post.json was written.
- **The genuine run:** a real `manifest.verify` on a real captured tree is still valid.
- **On db5dfee:** those test cases error there, because `build_status` gained a parameter. Calling the old signature on the same captures shows the defect itself: the ghost-path report, the changed-file report, another run's report and a missing tree all made the run valid.
- **`test_cc_adapter.py`:** the launcher test now requires `--manifest "$MANIFEST"` in both `run_status.py` calls, and the post-run verify on `$CAP/project-final`.

**What remains: the residual trust boundary.**
- **What is proven:** the report describes the tree in `CAP/project-final`, against the task manifest the run record names.
- **What is not proven:** that this tree is what the agent left. The launcher copies the agent's project there (`tar` from `$PROJECT`) after the session and the process kill, outside the agent's sandbox. The capture is then sealed in the encrypted evidence bundle.
- **So** a different tree needs operator-level tampering with the capture, before the bundle is sealed. That is the same boundary as every other capture file, including the code that is scored.

**A2.12 The stop rule counts `strictly_correct` (owner decision, 2026-12-01).** The owner's words: "stop rule: strictly_correct". No Stage 1 run exists, so no outcome is known.
- **The rule:** `stage1_record.summarize` (`hard_control_stop_rule`) counts a hard control slot as a success only when its `strictly_correct` is true: fully correct and no scope violation.
- **Unchanged:** the thresholds in `STOP_RULE` (8 hard control runs, stop at 7 or more); the 0/1 bounds over slots that did not count; and `decided`.
- **Why:**
  - It restores the pre-H2 behaviour of the ratified rule. A scope-violating run was then invalid (an agent failure), so it was never a success.
  - It matches the calibration feedback, which counts such a run as a control failure (intention to treat).
- **Tests,** both failing on b8cf79a:
  - `live/test_stage1_record.py`, `test_h2_the_stop_rule_counts_strictly_correct_hard_control_runs`. A correct hard control run with a scope violation is not a success, and one without is. The rule fires at 7 strict successes, and not when one of them has a scope violation.
  - `live/test_stage1_inputs.py`, `test_h2_the_stop_rule_and_the_calibration_feedback_count_the_same_control_successes`. One store is read both ways: `stage1_inputs` → `stage1_record`, and `analyze.resolve_slots` → `analyze.calibration_feedback`. With no, one or two scope-violating hard control runs, the stop rule's successes equal the feedback's `control_successes`.

**Tests,** each failing on `edda9dd`:
- `live/test_results_record.py`, 2 cases: the valid form, read from its mode; a contradicting run-status.json, refused;
- `live/test_stage1_inputs.py`, 2 cases: end to end, store → `results_record.build` → `stage1_inputs.build` → `stage1_record.resolve`, a valid scope violation scored and never `strictly_correct`; a run recorded without the mode, refused;
- `live/test_stage1_record.py`, 2 cases: the contract version and the mode constant (equal to `run_status.SCOPE_OUTCOME_MODE`); records that contradict their mode;
- `live/test_check_smoke.py` and `live/test_check_pilot.py`, 1 case each: a valid run with a scope violation still fails the SMOKE and pilot harness checks, which need the files intact.

A third `live/test_stage1_record.py` case pins the resolver's existing handling of a valid scope violation under the mode (`scored`, never `strictly_correct`). It passes on `edda9dd`, which is the point: H2 produces what the resolver already expected.

The A2.6 regression tests are in `phase-3.2/tests` (`test_difficulty.py`, 3 new cases; `test_harness.py`, 1 new case). Each failed on 8d6a2ab.

**Existing cases changed:**
- the `live/test_stage1_inputs.py` store fixture writes run-status.json in the H2 form, as the native launcher now does;
- the recorded-keys case expects schema v3.

## 9. Amendment A3 (2026-12-01): contract v4, harness item H3

**Why:** harness item H3 (`G3-GAP-CHECK.md` §1; `DESIGN.md` §5 item 3 and §6). Before H3, `schedule.py` made paired blocks only, with integer block IDs and no `kind`, `tier` or `replaces_block`, so its output was refused here and the 4 control-only runs of Stage 1 could not be scheduled. No Stage 1 run exists, so no outcome is known. §1–§8 are unchanged except where this section says so.

**Contract and schemas:**
- `CONTRACT = "STAGE1-RECORD.md v4"`;
- the record's schema stays `aqd-phase-3.3-stage1-record-v2`, and the results record stays v3: no output field changes.

**A3.1 The sealed Stage 1 schedule is `schedule.py stage1`.**
- **Input:** the sealed draw (`draw/draw-2026-11-30.json`) and exactly one model. The draw's calibration set must be two tasks per tier; the draw's label and the SHA-256 of its bytes are recorded in `design.draw`. Since A3.6 only the committed sealed draw is accepted (its pinned label, SHA-256 and calibration set); the helper `check_stage1_against_draw` of `7dfde08`, which nothing called, is removed.
- **Top level:** `schema_version` 1, `kind` `"aqd-phase-3.3-stage1-schedule"`, `seed`, `created_utc`, `design`, `env_for_group`, `runs`, and nothing else.
- **Runs:** each has exactly `order`, `block`, `model`, `task`, `tier`, `kind`, `repetition`, `group`, `env`, `run_id` and `blind_id`. `block` is a string (`B01`–`B16`), `tier` is the draw's tier, `kind` is `paired` or `calibration`.
- **The 28-run design** (`DESIGN.md` §6):
  - 12 paired blocks: each calibration task × repetitions 1 and 2, one control and one treatment run each;
  - 4 calibration blocks: repetitions 3 and 4 of each hard calibration task, each one control run;
  - so 16 control runs, 12 treatment runs, and 8 hard control runs for the stop rule (`STOP_RULE`).
- **Order:** the 16 blocks are in random order. A block's runs are consecutive.
- **Counterbalancing:** the paired blocks use the rule of `create --counterbalance` (`_balanced_first_arms`): each task has one treatment-first and one control-first block. Calibration blocks have no arm order.
- **The seed:** handled as by `create`: given, or drawn from the OS CSPRNG, and recorded. How the freeze derives it is a separate pre-freeze item (`FREEZE-RECORD.md`, "Before the freeze", item 4); H3 does not decide it, and no Stage 1 schedule has been made for the experiment.
- **`schedule.validate`** refuses anything else, and checks the original blocks against a rebuild from the recorded seed and design, so a reordered, relabelled or hand-edited schedule is refused even when every structural rule holds. It never raises on malformed input. Without the Stage 1 `kind`, a schedule is validated exactly as before (pairs only).
- **Phase 3.2 is unchanged:** `create`, with or without `--counterbalance`, gives byte-identical output. The committed probe, SMOKE and pilot schedules regenerate byte for byte, and two counterbalanced outputs are pinned by hash.

**A3.2 Replacement blocks (§3 rule 2).** `schedule.py replace-block --block ID --reason TEXT` appends a block `ID-R`:
- exactly the same slots as `ID`: task, group, repetition and kind, and also tier, model and env, in the original's arm order, with new `run_id` and `blind_id` from the OS CSPRNG;
- each run also carries `replaces_block` (`ID`) and `replacement_reason` (non-blank);
- it is ordered after every original block.

**Refused by the tool and by `validate`:** a second replacement of a block, a replacement of a replacement, an unknown block, other slots, another name, an empty reason, and a replacement placed before the originals. `rerun` (per-run, `replaces_slot`) is refused for a Stage 1 schedule, and `replaces_slot` is an unknown key there.

**Not the tool's to check:** whether the replaced block was infrastructure-invalid, cut by STOP or kept from starting. The tool has no block log. This resolver still refuses the replacement of a block that resolved normally (§3 rule 2, "no rerun for wrong code"), from the block events.

**`schedule.py next`** skips every run of a replaced block, so a run of a cancelled block that never started is never started later; the replacement's runs come after the originals.

**A3.3 The resolver reads the produced schedule unchanged, and checks two more rules.**
- **Read unchanged:** the schedule `schedule.py stage1` writes, with its replacement blocks, resolves as §1–§8 describe. The extra fields (`order`, `model`, `env`, `blind_id`, `replacement_reason`) are ignored.
- **New, refused** (`ContractError`, nothing written):
  - a block whose runs differ in task, repetition or model. Before A3 a "paired" block could hold the control of one task and the treatment of another;
  - a task scheduled under two tiers, since the stop rule counts hard slots by their tier.

**A3.4 The native preflight.** `preflight-cc.sh` step 4 validates the sealed schedule with `schedule.validate`, so it now accepts a Stage 1 schedule, calibration blocks included.
- **Refused as before or more strictly:** a calibration block holding a treatment run, two runs, or kind `paired` with one run; a paired block without both arms; and a Phase 3.2 schedule that is not all pairs.
- **Per run, unchanged:** the approval (`cc_adapter.check_approval`), the launcher's `schedule.py get` and the preflight fingerprint (`schedule_sha256`, task manifests). A `replace-block` changes the schedule's hash, so the preflight must be run again before a replacement block, as for `rerun` (`INTEGRATION-DRYRUN.md`).

**A3.5 `analyze.py` and the calibration feedback.**
- **Validation:** a schedule of the Stage 1 kind must pass `schedule.validate`; otherwise exit 3.
- **Calibration slots:** a calibration slot is a control slot of its task with no treatment twin, and nothing expects one. Effects, the difficulty analysis and the calibration feedback work per task. The feedback therefore counts 4 control runs for each hard calibration task and 2 for the others.
- **Replacements:** a replacement run resolves the slot of the original run with the same task, group, repetition and kind. The original attempt is listed as `set_aside` and never counts, even a run that finished (§3 rules 1 and 3).
  - Before A3, analyze.py made each replacement run a slot of its own. In the end-to-end case below that gave 29 valid slots and one missing slot, for 28 scheduled slots.
- **Each Stage 1 slot** also carries its `kind`.
- **The block rule** (§3 rule 1; added by A3.6): see A3.6 for when `analyze.py` and this resolver count the same runs.

**Tests:** `live/test_stage1_schedule.py`, 18 cases.
- **Failing on `31f7f12`:** each fails there, except the Phase 3.2 pin, which passes on both, as a pin should.
- **What they cover:** the 28-run shape from the real draw, with a throwaway seed; 40 seeds; 30 malformed originals; 10 malformed replacements; the tool's refusals; the command line (`stage1`, `replace-block`, `next`, `get`); and the exact `preflight-cc.sh` snippet.
- **End to end:** `schedule.py stage1` → store → `results_record.build` → `stage1_inputs.build` → `stage1_record.resolve`, with a paired hard block cancelled by a usage limit after its first run and a calibration block kept from starting by an outage, both replaced.
  - **The resolver:** 28 slots, both replaced slots resolved by their replacements, and the stop rule decided on 8 slots.
  - **analyze.py, on the same store:** 28 valid slots, whose runs are exactly the resolver's counted resolving attempts; the 3 set-aside originals; and calibration feedback whose hard control successes equal the stop rule's in this case. A3.6 states when that equality holds in general.
- **The block rules:** one test shows the resolver refuses a replacement of a completed block, and two cover A3.3.
- **Existing tests:** one changed. `test_h2_the_mode_is_the_harness_constant_and_the_contract_is_v3` now expects contract v4.
- **Broken on purpose:** 42 of the new rules were broken one at a time in a scratch copy, running `live/test_stage1*.py`. Each break made at least one test fail.
- **Checks dropped as redundant:** three rules made no test fail when broken, because another rule already implies them, so they were removed rather than kept untested:
  - the 28-run count (the exact slot set implies it);
  - overall arm balance (per-task balance at 2 repetitions implies it);
  - a draw re-check in the command line (it compared a schedule with the draw it was just made from).

**Still open** (as amended by A3.6):
- **For H4:**
  - **The block log:** `analyze.py` has none. A block cancelled, or cut by STOP, after all its runs have a run-status.json, and never replaced, keeps a valid run in `analyze.py` that is set aside here. A run that never started has no run-status.json, so it already sets its siblings aside in both (A3.6). The two can differ in that case until `analyze.py` reads slots through this resolver (§6), or takes the block log.
  - **`schedule.py next` and the block log:** `next` skips the runs of a *replaced* block only. A cancelled or STOP-cut block attempt that is not (yet) replaced still has its unstarted runs handed out by `next`. H4's block log must make `next` (or whatever launches the runs) skip every run of a cancelled or stopped block attempt. It must also open the scoring gate for a stopped block that is never replaced, since `score-all.sh` waits until `next` has no run left.
  - **Dispatch:** H4 decides which runs a dispatch's sealed schedule holds, given one environment per block (`G3-GAP-CHECK.md` §6, decision 5). `results_record.py` requires a store's record to list exactly its sealed schedule's runs.
  - **Approval:** the Stage 1 approval listing every run ID.
- **At the freeze:** the seed procedure.

**A3.6 Fixes from the independent review of 7dfde08 (2026-12-01).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that failed on `7dfde08`.

1. **`analyze.py` applies the block rule (§3 rule 1) as far as run-status.json shows it.**
   - **The defect:** a block attempt marked completed (an original block, or a replacement) whose treatment run was invalid for an infrastructure reason, such as a provider error. The resolver sets the whole block attempt aside (`block_invalidated:run_invalid`), but `analyze.py` counted the valid control run. In the reviewer's case the calibration feedback showed 7 of 8 hard control successes, while the stop rule had 6 and one slot not counted, so it was undecided.
   - **The fix:** for a Stage 1 schedule, `analyze.stage1_infrastructure_cause` classes each run of a block attempt as `stage1_record.run_cause` does, on what run-status.json shows:
     - no run-status.json is `no_record`;
     - an invalid run is `provider_error`, `launcher_stopped` or `run_invalid`, with the resolver's own marks (a test pins them equal);
     - an invalid run with the scope reason is not infrastructure. With other reasons it is unattributed in both. Alone, under the mode, it contradicts the mode: `analyze.py` and `stage1_inputs.py` refuse it, and the resolver leaves it unattributed (A2.5).
     - a valid run is not infrastructure here.
   - **When one run is,** every other run of that block attempt is set aside, even a valid one. Its slot is `invalid`, with problem `block attempt invalidated: <cause> of <run_id>`. It is not counted in the effects, the difficulty analysis or the calibration feedback, which carries it as a non-valid control slot. That is what the resolver does.
   - **When `analyze.py` and this resolver agree:** they count the same runs, and the feedback's hard control successes and non-valid hard control slots equal the stop rule's `successes` and `not_counted`, when every infrastructure cause of the block attempts is visible in run-status.json. That is a missing record or an invalid run.
   - **When they can differ:** the resolver also uses three things that run-status.json does not show:
     - a sandbox failure from the placeholders (decision 7, A1.3);
     - an arm mismatch from the results record (`arm_matches`, a control that loaded the skill);
     - a block-level cause in the block log (a cancelled or stopped block whose runs all have records).

     With any of these the two can differ, until `analyze.py` reads slots through this resolver (§6, H4). The stop rule is the resolver's.
2. **The sealed draw is checked, not only recorded.**
   - **The defect:** `design.draw` was recorded but checked against nothing: `check_stage1_against_draw` had no caller, and `validate` rebuilt the schedule from its own `design.tiers`. A schedule built consistently from an edited draw passed `validate` and the native preflight, for example with an easy task labelled hard.
   - **The fix, one authoritative place:** `schedule.py` pins the committed draw: `SEALED_DRAW` (its label and SHA-256 `78071b4a…`) and `SEALED_CALIBRATION_TIERS` (E5, E9 easy; M4, M10 medium; H1, H6 hard). A test pins both to the committed file.
     - `validate_stage1` requires `design.draw` to equal `SEALED_DRAW` and `design.tiers` to equal `SEALED_CALIBRATION_TIERS`. The native preflight calls `validate`, so it applies the same check with no second copy.
     - `make_stage1_schedule`, and so `schedule.py stage1`, refuses any draw whose label, hash or calibration set differs.
     - The unused helper is removed.
   - A new sealed draw would need a reviewed change to these pins.
3. **A replacement keeps the original's arm order.** Its runs are compared with the original's in `order` sequence, not sorted, so swapping the replacement's two runs is refused (A3.2).
4. **No trailing newline in identifiers.** The seed, SHA-256, run and blind IDs and block IDs are matched with `fullmatch`. With `$`, `"r-…\n"` validated but could not be launched.
5. **Recorded as open, no code:** `schedule.py next` still hands out the unstarted runs of a cancelled or STOP-cut block attempt that is not (yet) replaced. That is now an explicit H4 requirement under "Still open" above.

**Tests** (`live/test_stage1_schedule.py`, 22 cases now):
- **New and changed cases:**
  - `test_analyze_sets_aside_the_runs_of_a_block_attempt_that_failed_on_infrastructure`, with subtests:
    - a provider error, a launcher stop and another run-level reason, each in a completed original block and in a replacement block;
    - a run of a completed block with no run-status.json;
    - a scope violation alone, and with another reason, where the block stands.

    Each checks that `analyze.py`'s counted runs equal the resolver's, and that the feedback's hard control successes and non-valid slots equal the stop rule's. The first end-to-end case now checks the same.
  - `test_a_schedule_from_another_draw_is_refused`: another calibration set, moved tiers, and another draw hash, each refused by `validate`. The real draw passes.
  - The preflight case runs the same forged schedules through the exact `preflight-cc.sh` snippet.
  - `test_the_pinned_sealed_draw_is_the_committed_file`.
  - `test_the_marks_are_the_resolvers`.
  - New subtests in the malformed-schedule cases: the draw hash, a trailing newline in the seed, run ID and blind ID, and a replacement in the other arm order.
  - `test_the_design_and_the_draw_are_checked_when_the_schedule_is_made` (from `7dfde08`) now expects a refusal for every draw that is not the committed one, where it used the removed helper.
- **Failing on `7dfde08`:** each new case fails or errors there: 15 failing subtests or cases and 4 errors. The two scope subtests pass there as well: they guard the scope exclusion, and are the ones that catch its mutant.
- **Broken on purpose:** 14 of the rules added here were broken one at a time, and each made a test fail. Two needed new subtests first: a missing record (`no_record`) and the scope exclusion. The 40 applicable mutants of `7dfde08` are still all caught; its two draw-check mutants target code this fix replaced.

## 10. Amendment A4 (2026-12-01): harness item H5

**Why:** harness item H5, private task delivery (`G3-GAP-CHECK.md` §1; owner decisions 3, 5 and 6 of §6). The prompts and projects stay private until the runs are complete, so each block's environment must deliver its task's project and drawn prompt before the runs and its hidden tests after them, both pinned in the approval and checked against the freeze manifest v2. Before H5 the harness read tasks only from the public checkout, and nothing could build, verify or deliver a private task. No Stage 1 run exists, so no outcome is known. §1–§9 are unchanged.

**Contract and schemas:**
- the resolver is unchanged: `CONTRACT = "STAGE1-RECORD.md v4"`, the record stays `aqd-phase-3.3-stage1-record-v2` and the results record v3. A4 changes no input or output of the record;
- new, all schema version 1: the packs `aqd-phase-3.3-task-pack` and `aqd-phase-3.3-hidden-pack`, the public digest table `aqd-phase-3.3-manifest-digests`, and the approval section `aqd-phase-3.3-task-delivery`;
- the tool is `live/task_pack.py`; the synthetic fixtures are `live/h5_fixtures.py`; the rehearsal is `live/rehearse_h5.py`.

**A4.1 `AQD_TASK_ROOT`** (the design of `INTEGRATION-DRYRUN.md` §7, item 1).
- **Where it is read:** `lib.sh` sets `AQD_TASK_ROOT="${AQD_TASK_ROOT:-$AQD_PHASE_ROOT}"`. Only `setup-host.sh` (`manifest.py build` and `materialize`) and `score-all.sh` (`score_run.py score --phase-root`) read it. The sandbox self-test (`$AQD_PHASE_ROOT/tests`) and `config/` stay on `AQD_PHASE_ROOT`.
- **Unset, or empty:** the Phase 3.2 behaviour byte for byte. A test removes the default line from `lib.sh` and reads `$AQD_TASK_ROOT` as `$AQD_PHASE_ROOT` in the other two scripts, and gets exactly the bytes of the three scripts at `1fb0481` (pinned SHA-256). A second test runs `setup-host.sh`'s own task loop, unset, on SMOKE: the manifest equals `manifest.py build` on the phase root.
- **The task list:** `AQD_TASKS` (unchanged) names the block's task. The 28 IDs are already in `schedule.py` `PHASE33_TASKS` (PR #21).

**A4.2 The task root of a block.**
- **Layout:** each Phase 3.3 package carries its own single-task `allowlist.json` with `source_dir` `tasks/<ID>/project`, so the delivered task root is a phase root for one task:
  - `allowlist.json`: the package's allowlist, with `"TASK.md": "immutable"` added to the task's files (JSON, sorted keys);
  - `tasks/<ID>/project/...`: the package's project, byte for byte;
  - `tasks/<ID>/project/TASK.md`: the drawn prompt, byte for byte.
- **Why `TASK.md`:** the packages hold no `TASK.md` ("the chosen prompt is added at delivery", private `BUILDING.md`). The native launcher sends `$AQD_PRISTINE/<ID>/project/TASK.md` as the prompt, names its SHA-256 in the run approval, and checks that the agent cannot write it (`launch-run-cc.sh`). So the prompt is located exactly as for every earlier task, and the launcher is unchanged.
- **Where:** a new directory under an operator-only parent, for example `$AQD_OPERATOR/task-root`; directories 0700, files 0600. Then `AQD_TASK_ROOT=$AQD_OPERATOR/task-root AQD_TASKS=<ID> setup-host.sh`.
- **The S and D variants of a task never meet in one block:** the draw fixes one variant per task (`draw/draw-2026-11-30.json`), and the task pack carries only that one.

**A4.3 The packs** (`task_pack.py build`, on the orchestrator's machine, from one private package and the draw).
- **Task pack:** `allowlist.json`, `tasks/<ID>/project/...` and `prompts/<V>.md` for the drawn variant `V`, plus `PACK.json` (task, variant, and the SHA-256 of the other prompt file: its hash, never its text).
- **Hidden pack:** `hidden_tests/<ID>/hidden_tests/...` and `inventory/<ID>.json`, the layout `score-all.sh` expects, plus `PACK.json` (task, the task pack's SHA-256, and the SHA-256 of every package file neither pack carries: the rest of the oracle, `task.json`, `BUILD-NOTES.md`).
- **Bytes:** xz (one LZMA2 filter, 2 MiB dictionary, preset 9 extreme; A4.10) of a USTAR tar of regular files only, sorted, mtime 0, mode 0644, uid and gid 0, no names, no directory entries. Reading requires the decoded tar to re-encode to the same bytes. The same package gives the same bytes: rebuilt twice with Python 3.13, and once each with 3.11 and 3.12, all 56 packs were identical.
- **Out of band:** `<ID>.pins.json` records every member's SHA-256 and size. It names hidden files, so it stays private. The packs carry no per-file hashes of their own members: the approval pins the whole pack.
- **Size:** the build refuses a pack above GitHub's 48 KB secret limit and reports whether it is within decision 6's 16 KB.

**A4.4 The inventory.** `score_run.py inventory` runs test discovery with the local runner, not Docker: it imports only the pristine project and the hidden tests, which are trusted package code, as `validate_task.py` does.
- `build` makes it from the delivered task root (`TASK.md` included) with `score_run.build_inventory`, and fixes `created_utc` so that the pack is reproducible. `--inventory FILE` takes a prebuilt one instead.
- **Checked at delivery:** `score_run.validate_inventory`, and its `hidden_files` must equal the hashes of the pack's hidden tests.
- **Checked at score time, unchanged:** `score_run.py score` lists the pristine project's tests in the sandbox and makes the evaluation INVALID if the IDs differ from the inventory.
- **Not in the freeze manifest:** the manifest binds the hidden tests, not an inventory.

**A4.5 The verifier and what the freeze manifest proves.** The manifest binds per task the digest and file count of `packages/<ID>/tasks` (`project`), `prompts` and `oracle`, and a digest of the whole package directory. It has no per-file hashes. The packs' complements make each digest recomputable (`part_digest`: the private `manifest.py` rule, SHA-256 over sorted `path\0sha256\n` lines).

| Proven | From | When |
|---|---|---|
| The project, every file and nothing else | the task pack alone: `project` digest and count | before the runs |
| The drawn prompt is the committed `prompts/<V>.md` of that task | the drawn prompt's hash and the other variant's hash: `prompts` digest and count. The path is in the digest, so the other variant's text under the drawn name fails | before the runs |
| The variant is the drawn one | the committed sealed draw, pinned by SHA-256 (`schedule.SEALED_DRAW`) | before the runs |
| The hidden tests | the hidden pack's tests and the oracle complement: `oracle` digest and count | only after the runs and the lockdown, when the hidden pack is first opened. Before that, the pack is bound by the approval's SHA-256 pin (A4.10) |
| The allowlist, and both packs together being the frozen package | the whole-package digest, from both packs and the complements | with the hidden pack, after the lockdown. The offline `check` proves it before the approval is written |

- **Not provable from the manifest alone:**
  - the allowlist before the hidden pack is verified. The manifest has no allowlist digest of its own. Before the runs, the allowlist is bound by the approval's pin of the task pack, and that pin is written only after an offline verification of both packs. A test shows that a category change keeps the `project` digest, and is refused by the whole-package digest and by the pin;
  - the inventory (A4.4);
  - that the other prompt and the rest of the oracle are what their hashes say: only their hashes are needed, and a wrong hash fails the digest.
- **The public digest table:** `live/manifest-v2-digests.json` is the projection of manifest v2: per task, the three digests with their counts and the whole-package digest. It holds hashes and counts only, and was built from the private manifest by `task_pack.py digests`. `check-digests --manifest` proves the projection offline. The live job checks the packs against this table, since it has no private file; the approval pins the table's SHA-256 (A4.7). A test checks that it covers exactly the 28 tasks and names manifest `6d3b5ce5…`.

**A4.6 Transport: the order of decoding.**
- **Secrets** (decision 5: one GitHub environment per block): `AQD_TASK_PACK_B64` and `AQD_HIDDEN_PACK_B64`, environment-scoped, so every block's environment uses the same names. The environment of block `Bnn` (or `Bnn-R`) is `aqd-stage1-Bnn` (`block_environment`). H4 makes the environments and may rename them; only this function changes.
- **Before the runs** (as corrected by A4.10):
  - `verify` reads both secrets from the environment; both are required (A4.11). It checks the raw SHA-256 and size of both packs against the approval before anything is decompressed, then opens and fully verifies the task pack. **The hidden pack is not decompressed or parsed** (owner decision 6).
  - `deliver-task` takes both secrets too and does the same before it writes the task root. A hidden pack whose raw bytes differ from the pin is refused before anything is written (A4.11).
  - The full verification of both packs together is `check`, run offline on the orchestrator's machine before the approval is written.
- **After the runs** (as corrected by A4.9 and A4.10): `deliver-hidden` first checks the raw SHA-256 and size of both packs against the approval, without decompressing the hidden pack, then:
  1. **The schedule.** It refuses unless the sealed schedule passes `schedule.validate`, holds at least one run of the task, every run of every block holding the task has its `run-status.json` (a replaced block is set aside, as `schedule.py next` sets it aside), and `schedule.py next` reports no run left (exit 3, as `score-all.sh` requires). The sealed schedule must therefore both validate, as the native preflight already requires, and be finished. H4 decides which runs a dispatch's schedule holds.
  2. **The lockdown, done by the tool itself.** For every named agent user it runs `sudo -n usermod -L -e 1` (locked and expired) and `sudo -n pkill -KILL -u`, then waits up to 5 s for `pgrep -u` to find nothing. It refuses if an account does not exist (`getent passwd`), or if `usermod` or `pkill` fails.
  3. **The check.** For each user, `sudo -n getent shadow` must name that user, with a password starting with `!` and an expiry field set to a day not after today. `pgrep -u` must exit 1; an error refuses.
     - **Why the expiry:** `setup-host.sh` already leaves every agent account locked (`useradd --system` sets `!`, and it runs `passwd -l`), so `passwd -S` reports `L` from setup onward. Only this lockdown sets an expiry. Checked with the real `useradd -R --system`, `passwd -l` and `usermod -L -e 1` in a scratch chroot: `aqd-a:!:20788::::::` after setup, and `aqd-a:!:20788:::::1:` after the lockdown. `passwd -S` reports `L` in both.
     - **What the expiry does and does not do:** on this host (root, sudo), `sudo -n -u` still ran a command as an expired account. The expiry is the evidence that the lockdown ran, and it should block PAM account checks for the agent account (su, login, cron); that blocking was not verified here. What guarantees that no agent code runs when the hidden tests appear is the finished schedule, since only the operator's launcher starts agent processes, together with the kill and the `pgrep` check.
  4. **Only now is the hidden pack decompressed and fully verified:** layout, inventory, the `oracle` digest, the whole-package digest together with the task pack, and the task pack's SHA-256 named in its `PACK.json` (A4.10).
  5. **The evaluator directory** must be empty, 0700 and the operator's, under an operator-only parent.

  Only then does it write the hidden tests and the inventory, with no link followed and nothing beyond the verified files. This mirrors the Phase 3.2 decode step (`phase3-ab-run.yml` on `main`), with the lockdown done and checked by the tool itself. The account commands can be replaced only through the library call, which the tests and the rehearsal use with a simulated host (`h5_fixtures.FakeHost`). The command line always runs the real commands.
  - **Phase 3.2 is unchanged:** `score-all.sh` still runs its own `usermod -L` before scoring.
- **The owner's script:** `task_pack.py secret-commands --repo OWNER/NAME --schedule SCHEDULE --packs DIR --approval FILE` verifies every block's packs against the approval, then prints a shell script with one pair of `gh secret set NAME --repo … --env aqd-stage1-Bnn < DIR/<ID>.<kind>.b64` lines per block. Nothing is executed, no value is printed, and the repository name is an argument, never a file in the repository. The owner reviews and runs it on their own machine, after H4's environments exist.

**A4.7 Approval pins.** The Stage 1 approval (H4) gets one top-level section, `task_delivery`:
- `kind` `aqd-phase-3.3-task-delivery`, `schema_version` 1;
- `manifest_sha256`, the SHA-256 of the digest table (`digests_sha256`) and of the draw (`draw_sha256`);
- `tasks`, per task: `variant`, `task_pack_sha256`, `task_pack_bytes`, `hidden_pack_sha256`, `hidden_pack_bytes`, `prompt_sha256` and `workspace_sha256`.

`task_pack.py approval-entry --pins …` prints it. `deliver-task` and `deliver-hidden` refuse without it, and refuse any field that differs. `check_run_against_delivery` checks that a run approval (`cc_adapter` `APPROVAL_KEYS`) names the prompt and workspace that its task's packs deliver. H4 lists every run ID and calls it.

**A4.8 Refused** (exit 1; the message names the rule and the task, never a file name or content):
- **The secret:** empty; not base64; above 48 KB.
- **The archive:** raw SHA-256 or size other than the approval's pin, checked before decompression wherever an approval is given (A4.10); not xz; truncated; trailing data; a decompression bomb, meaning output beyond 2 MB or an xz stream needing more than 2.5 MiB of decoder memory (A4.10); more than 400 members; a symbolic or hard link; a directory, device or FIFO; an absolute path; `..` or a backslash; a dot-file, `__pycache__` or `.pyc` name; a duplicate member; non-canonical order or metadata.
- **The task pack:**
  - another task, kind or schema, or an unknown field;
  - a variant other than the drawn one;
  - a member outside the layout; a missing prompt or allowlist; `TASK.md` already in the project;
  - an allowlist that is not this task's single-task allowlist, does not list exactly the project's files, has an unknown category, no mutable file or common files, or already lists `TASK.md`;
  - a complement entry outside its part;
  - a `project` or `prompts` digest or count that differs from the manifest.
- **The hidden pack:**
  - another task or task pack;
  - a member outside the layout; no inventory or hidden tests;
  - a malformed inventory, or inventory hashes that differ from the hidden tests;
  - a complement entry outside its part;
  - an `oracle` or whole-package digest or count that differs.
- **The inputs:**
  - a draw other than the committed one;
  - a manifest whose SHA-256 is not v2's; a digest table that does not claim v2;
  - an approval section that is malformed, or pins another manifest, table or draw, or other pack values;
  - approval pins checked against the full manifest rather than the committed table.
- **Delivery:**
  - a task root that exists, or a parent that is not operator-only;
  - a write through a link, or an unsafe path;
  - a written tree that differs from the pack;
  - the hidden pack:
    - before every run of the task's block, and of the sealed schedule, has finished;
    - with a schedule that does not validate or holds no run of the task;
    - with an agent account missing, not locked and expired after the lockdown, or still running a process;
    - with no agent users named;
    - into an evaluator directory that is not empty, not operator-only or not a directory (as amended by A4.9).
- **The owner's script:** a repository name that is not `OWNER/NAME`; a block holding two tasks; a malformed block ID; any pack failing verification.
- **The build:** a link in the package; `TASK.md` in the project; files under `tasks/` outside the project; prompts other than `S.md` and `D.md`; files in `oracle/hidden/` outside `hidden_tests/`; a pack above 48 KB.

**Tests:** `live/test_task_pack.py`, 37 cases with subtests, synthetic packages only (`h5_fixtures.py`). They reuse two real task IDs, E5 and H6, because the committed draw pins each task's variant (E5 S, H6 D); the content is invented.
- **What they cover:**
  - determinism and fixed metadata;
  - the round trip through `manifest.py` and `score_run.hidden_file_hashes`;
  - every refusal above, including a manifest mismatch in each part and count, the wrong variant, and the other variant's text under the drawn name;
  - the hidden pack refused before both runs and before the lock;
  - the command line, with packs read from files and from environment variables;
  - messages that never quote a member name or content;
  - the owner's commands for a real `schedule.py stage1` schedule;
  - the committed digest table;
  - `AQD_TASK_ROOT` (A4.1);
  - the rehearsal below.
- **Where they run:** the `mock` job of `phase3-cc-smoke.yml` already runs `discover -s evaluations/phase-3.3/live -p "test_*.py"`, so no workflow changed. They pass on Python 3.11, 3.12 and 3.13.
- **Broken on purpose:** 79 rules were broken one at a time in a scratch copy (73 in `task_pack.py`, and 6 in `lib.sh`, `setup-host.sh` and `score-all.sh`). The first pass caught 75. The 4 survivors were:
  - `__pycache__` names;
  - the unknown category, which a case removing the only mutable file had masked;
  - the evaluator as a regular file;
  - the re-read of the written tree.

  Each got a test, and then every one of the 79 made a test fail.

**The H5 rehearsal** (`live/rehearse_h5.py`, run by the tests and runnable alone): one synthetic block from pack to score.
- **The steps:**
  - pack, and the approval entry;
  - `verify` with both packs read from environment variables, as the job reads secrets;
  - `deliver-task`;
  - `setup-host.sh`'s own task loop with `AQD_TASK_ROOT`: `TASK.md` is immutable, and the run approval's prompt and workspace hashes equal the pins;
  - `deliver-hidden` refused while a run remains;
  - two simulated runs: control returns the reference, treatment a mutant;
  - `deliver-hidden` refused before the lockdown: by the real commands on this host for an account that does not exist; and, on a simulated host, for accounts as setup leaves them, a refused `sudo`, a `usermod` that changes nothing, and a process that survives (as amended by A4.9);
  - a simulated lock, then the hidden pack;
  - `score-all.sh`'s own per-run evaluator checks and `score_run.py` command, as written, against the task root and the evaluator. Control scores 3 of 3 and treatment fails a check, both as VALID evaluations.
- **What is simulated or not exercised:**
  - the runs (no agent, no model) and the lockdown (`usermod -L -e 1`, `pkill`), which runs on a simulated host;
  - Docker: a `docker` stand-in runs each test as a local process in the scoring tree, so the isolation is not exercised here. `tests/test_sandbox.py` and `score-all.sh`'s self-test do that on a Docker host;
  - GitHub environments, secrets and the workflow (H4).

**The 28 real packages** (offline, in a scratch directory outside both repositories; only IDs, hashes and sizes recorded):
- **Built and verified:** all 28 task packs (each task's drawn variant) and all 28 hidden packs, against the private manifest v2 itself: 28 of 28. `check-digests` confirms the committed table is its projection.
- **Cross-version:** Python 3.11 and 3.12 verify the packs built with 3.13, and rebuilds with 3.11 and 3.12 are byte-identical.
- **Base64 sizes:**

  | Pack | Largest | Smallest |
  |---|---|---|
  | Task pack | 15,264 B (H1) | 6,160 B (E9) |
  | Hidden pack | 13,424 B (H5) | 4,156 B (E12) |

  These are the sizes of the packs as built with the dictionary of A4.10.

  So every pack is within decision 6's 16 KB (16,384 B). The largest pair for one environment is 27,000 B (H1).
- **The pack set:** SHA-256 over the sorted lines `ID task_pack_sha256 hidden_pack_sha256` is `7c659cf3cc7bca1aa66ff28cab965d96a77ec934062d925d8510053b64a3d555` (A4.10).
- **Delivered and scored:** each of the 28 was delivered and run through `setup-host.sh`'s loop, decoded after a simulated lock, and scored through `score-all.sh`'s command with the local stand-in for Docker, on the private reference solution and on the pristine project.
  - **The reference:** every hidden and baseline check passed, as VALID evaluations.
  - **The pristine project:** failed at least one hidden check in every task.
  - **What this shows:** adding `TASK.md` and the task-root layout do not change what the checks see. It is not a run of the pinned scoring container, and it ran on the local Python 3.13.

**Still open:**
- **For H4:**
  - the per-block job: it must call `verify` (the task pack in full, the hidden pack by its pin only) before launching any agent, `deliver-task` before setup, and `deliver-hidden` after the runs, with `AQD_TASK_ROOT` and `AQD_TASKS` set and `--agent-users` naming every agent account;
  - the approval listing every run ID, with the `task_delivery` section and `check_run_against_delivery`;
  - creating the per-block environments, and checking with `check_environment.py` that they hold the two secrets;
  - each dispatch's sealed schedule holding only its block's runs, which the lock gate relies on;
  - its security audit should re-check that neither secret reaches an agent process: the job's environment, command-line arguments, logs, subprocesses, `sudo` and the launcher's environment scrubbing;
  - the authenticity of the captures directory: every `run-status.json` must be written by the operator's launcher, and impossible for an agent or anything else to place in advance, since the release gate trusts it;
  - the binding of each environment to its block: an environment's secrets must serve only its own block's dispatch;
  - no concurrent dispatch, and no replay of a dispatch;
  - the approval, `task_delivery` included, committed and pinned before dispatch, never generated by the job.
- **Before the freeze:**
  - build the packs once from the frozen private commit, on the orchestrator's machine;
  - record the pack hashes in the approval, not in this file;
  - re-run `check-digests` if the manifest is ever re-versioned. A new manifest needs a reviewed change of `MANIFEST_V2_SHA256` and of the table.
- **Not verified here:**
  - whether `gh secret set --env` needs the environment to exist first (the command is only printed);
  - the inventories built in the pinned container (score time re-checks their IDs there).

**A4.9 Fixes from the independent review of `d0d9738` (2026-12-01).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that fails on `d0d9738`.

1. **The hidden pack's schedule gate accepted an empty schedule, or one without the task.**
   - **The defect:** `schedule.py next` exits 3 for `{"runs": []}`, and never sees the task. The command-line test passed only because the agent user did not exist on the test host.
   - **The fix:** `runs_finished` (A4.6, step 1), before any account is touched.
   - **Tests:**
     - an empty, a non-list and a hand-made one-run schedule are refused, and no account command runs;
     - a valid schedule without the task is refused;
     - one unfinished run in the task's block is refused, and so is one in another block;
     - a replaced block of the task is set aside;
     - the command-line case now uses a finished `schedule.py stage1` schedule.
2. **The "locked" check was true from setup onward.** `passwd -S` reports `L` as soon as `setup-host.sh` has run, so the check proved nothing about the post-run lockdown. The tests and rehearsal refused only because `aqd-a` does not exist on a test host.
   - **The fix:** the tool does the lockdown itself and checks a state that setup never creates: an expired account (A4.6, steps 2 and 3, including what the expiry does not do).
   - **Tests:** they use `FakeHost`, which models real `getent`, `usermod`, `pkill` and `pgrep` output. Its starting shadow entry is the one the real tools gave in the chroot. Refused:
     - accounts as setup leaves them, idle and reporting `L`: `d0d9738` delivered the hidden pack here;
     - a refused `sudo`; a `usermod` that changes nothing; a surviving process; a missing account;
     - shadow entries that are unlocked, expire later, name another account or are truncated.

     The rehearsal now shows "the account exists but is not locked down → refused", not "the account is missing".
   - **The same weakness, recorded, not fixed:** the Phase 3.2 A/B workflow's decode step (`phase3-ab-run.yml` on `main`) checks `passwd -S` = `L`, which `setup-host.sh` already makes true. Its lockdown step did run `usermod -L` and `pkill` just before. Retiring that workflow is tracked in `FREEZE-RECORD.md`, "Before the freeze", item 8.
3. **The public digest table's own SHA-256 was pinned nowhere.** `load_digests` trusted the table's own `manifest_sha256`.
   - **The fix:** `DIGESTS_V2_SHA256` = `382f4cde74d504eae16541f5117ba55b03da6248dc924e5fe7317406a6d89a51`, checked by `load_digests`.
   - **Tests:** the committed file hashes to the pin, and a copy with one digest changed is refused by `load_digests` and by `verify`, with no private file.
   - **What it costs:** the tests and the rehearsal run the real `task_pack.main` in a subprocess with that one pin replaced by the synthetic table's hash (`h5_fixtures.cli`).
4. **A member name too long for USTAR crashed with `ValueError`, exit 2, instead of a refusal.**
   - **The fix:** reading and building both raise `PackError`, exit 1.
   - **Tests:** a 200-character name, one component longer than USTAR can hold, in GNU and PAX form; and the build.

**Tests now:** `live/test_task_pack.py` has 44 cases; the live suite has 333.
- **Failing on `d0d9738`:** the new and changed cases fail or error there. The finding-2 case fails on its assertion: the hidden pack was delivered.
- **Broken on purpose:** 28 of the rules added here were broken one at a time.
  - **First pass:** 25 were caught. Each of the 3 survivors got a test: an unfinished run in another block (`schedule.py next`), the single-component long name, and the replaced block.
  - **Then:** all 28 were caught.
  - **Not broken on purpose:** the wait for killed processes to disappear, which no offline test can observe.
  - **The 79 mutants of A4, rerun on the fixed code:**
    - 72 still apply, and all are caught;
    - 6 targeted the replaced `passwd -S` gate, and their rules are now in the 28 above;
    - 1 targeted the canonical-form check, which was restructured. Re-targeted at the new code, it is caught.
- **The 28 real packages:** rebuilt, byte-identical to before, so every hash and size in this section stands. Verified 28 of 28 against the private manifest v2, and `check-digests` passes. The deliver-and-score pass was repeated with the lockdown on the simulated host: 28 of 28, with the reference fully correct and the pristine project failing at least one hidden check in every task.

**A4.10 Fixes from GPT review round 1 of `02d8f35` (2026-12-01).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that fails at `02d8f35`.

1. **The hidden pack was decompressed before the release gate.**
   - **The defect:** `verify`, and `deliver-hidden` before its gates, opened the hidden pack, decompressing it into memory. Owner decision 6 allows that only after both runs and the lockdown.
   - **The fix:**
     - `verify` (the live job, before the runs) and `deliver-task` check both packs' raw SHA-256 and size against the approval first. They then open and fully verify only the task pack (`verify_before_runs`). `verify` now requires `--approval`.
     - `deliver-hidden` checks the raw pins, then runs the schedule gate and the lockdown, and only then decompresses and fully verifies the hidden pack (A4.6).
     - The full check of both packs is the new offline subcommand `check`. `build` and `secret-commands` also open both packs, offline, before the approval exists.
   - **The trust argument:** before the runs, the hidden pack is bound by the approval's SHA-256 pin, which is written only after an offline full verification (`check`). After the lockdown, the hidden pack is verified again in full, including the whole-package relationship with the task pack, before anything is written.
   - **Tests:** a pinned "hidden pack" that is not xz at all passes `verify` and `verify_before_runs`. `read_members` is spied on and never sees it until both gates have passed, through a refusal at the schedule gate and one at the lockdown; only then is it opened and refused. A hidden pack whose raw bytes differ from the pin is refused unopened. `check` opens and refuses the same junk. A well-formed but wrong hidden pack, pinned by a mistaken approval, is refused after the gates by its full verification.
   - **Removed as redundant:** the separate "approval required" checks in `verify_before_runs` and `deliver_hidden`, since `check_delivery` refuses a missing section. Also removed: a re-check of the pins after opening, which re-hashed bytes already checked. Breaking these on purpose made no test fail, because the remaining code already enforces them.
2. **No memory limit on the xz decoder.**
   - **The builder's dictionary:** one LZMA2 filter with an explicit `dict_size` of 2 MiB (`XZ_DICT_SIZE` = `MAX_TAR_BYTES`); preset 9 extreme still fixes every other encoder setting, and the check type is CRC64.
     - **Why 2 MiB:** the dictionary only holds data already seen, and a pack's tar is at most `MAX_TAR_BYTES` (2 MiB), so a larger dictionary can never be used. Preset 9's default of 64 MiB only raised the memory a decoder had to accept, to 67,175,064 bytes per pack.
     - **No pack hash was pinned anywhere** (no approval exists yet), so the change was made now rather than left to the owner.
   - **The limit:** `XZ_MEMLIMIT` = 2.5 MiB (2,621,440 bytes).
     - **Measured:** every one of the 56 real packs needs exactly 2,163,352 bytes (2.06 MiB) to decode, so the limit leaves about 21% margin.
     - **What it admits:** every dictionary up to 2 MiB. It refuses the next size an xz header can declare (3 MiB, about 3.1 MiB to decode), and everything up to the format's 1.5 GiB.
   - **The packs, rebuilt:** byte-identical across two builds with Python 3.13 and one each with 3.11 and 3.12. The base64 sizes barely moved from the 64 MiB-dictionary packs: task packs by 0 B, hidden packs by −8 to +12 B (A4.5 table). The pack-set digest changed, as expected, from `51d7f507…8957` to `7c659cf3…d555` (A4.5). No pack hash had been pinned anywhere.
   - **The raw SHA-256 comes first:** wherever an approval pin is available, it is checked before decompression, for both packs, in the live pre-run commands `verify` and `deliver-task` (both through `verify_before_runs`) and in `deliver-hidden`. The offline `check` opens and fully verifies both packs.
   - **Tests:**
     - an xz stream whose block header declares a 256 MiB dictionary, with its CRC fixed, is refused (`PackError`, exit 1, "more decoder memory than allowed");
     - so is a stream from the library's default preset (8 MiB dictionary);
     - every pack the builder makes declares exactly a 2 MiB dictionary, so a regression to preset 9's 64 MiB is caught;
     - decompression is never reached when the raw pin differs.
3. **There was no automated test of a real lockdown.**
   - **The fix:** `live/realhost_lockdown_check.py`, opt-in. It is skipped unless `AQD_H5_REAL_LOCKDOWN=1` and root or passwordless sudo, and is not in CI. Its name does not match `test_*.py`, because the CI job that discovers `live/test_*.py` refuses any skip.
   - **What it does:**
     - creates two throwaway users with random `h5lockt…` names, using `setup-host.sh`'s `useradd` flags and then `passwd -l`;
     - starts `sleep 600` as one of them;
     - runs the real `lockdown` and `verify_locked`, with no simulated host;
     - checks that the process is gone and the shadow entry shows `!` and expiry 1;
     - checks that `verify_locked` refuses the second user, which was set up only;
     - always deletes both users.
   - **Run once on this host (2026-12-01, as root):** passed. Both users reported `passwd -S` `L` after setup.
     - The target's shadow entry: `…:!:20788::::::` with a process running, then `…:!:20788:::::1:` with `pgrep` exit 1 after the lockdown.
     - `verify_locked` passed on the target and refused the set-up-only user ("not locked and expired").
     - Both users were deleted.

     This is the evidence for the real lockdown; the unit tests and the rehearsal use the simulated host.

**Tests now:** `live/test_task_pack.py` has 50 cases; the live suite has 339; the opt-in real-lockdown test is 1 more.
- **Failing at `02d8f35`:**
  - `verify` accepting a pinned junk hidden pack fails there on its assertion: exit 1, "not a readable xz stream";
  - the raw-pin-first test fails there with "decompressed";
  - the memory-limit test fails there with "PackError not raised";
  - the decompression-spy test errors, because `verify_before_runs` does not exist there.
- **Broken on purpose:** 15 rules were broken one at a time on the first pass.
  - 10 were caught.
  - Of the 5 survivors:
    - 3 were redundant checks, removed as described above;
    - the command line requiring `--approval` got a test;
    - the full verification of the hidden pack after the gates got a test.
  - After that, and with 2 mutants re-targeted at changed code, all 12 remaining rules were caught.
  - **Rerun on this code:**
    - the A4 set: 71 apply and are caught; 2 more were re-targeted at changed code and are caught; 6 target the superseded `passwd -S` gate;
    - the A4.9 set: 28 of 28 caught.
- **The 28 real packages:**
  - rebuilt with the 2 MiB dictionary: new pack hashes and the new pack-set digest; sizes in A4.5;
  - `check` against the private manifest v2: 28 of 28;
  - `verify` in job mode, against an approval section built from their pins, in scratch: 28 of 28;
  - the deliver-and-score pass, repeated: 28 of 28, with the reference fully correct and the pristine project failing at least one hidden check in every task.

**A4.11 Fixes from GPT review round 2 of `b8fad8c` (2026-12-01).** No Stage 1 run exists, so no outcome is known. Each fix has a regression test that fails at `b8fad8c`.

1. **The live pre-run commands did not require the hidden pack's raw pin.**
   - **The defect:**
     - `verify` took the hidden pack as an optional argument;
     - `deliver-task` could not take it at all;
     - `verify_before_runs` checked the hidden pin only when given a hidden pack.

     So a job could pass every pre-run step without ever presenting a hidden secret that matches the approval.
   - **The fix:**
     - `verify_before_runs` refuses without the hidden pack; there is no path that skips it;
     - `verify` and `deliver-task` both require it, from `--hidden-pack-file` or `--hidden-pack-env`. Without it they refuse with exit 1 ("no hidden pack given"), not a usage error, because either option can supply it;
     - `deliver-task` checks both raw pins, with the hidden pack unopened, before it writes anything.
   - **Updated to match:** the rehearsal passes both secrets to `deliver-task`. `secret-commands` already sets both secrets in every block's environment.
   - **Tests:**
     - `verify` and `deliver-task` without the hidden pack are refused, and no task root is written;
     - `deliver-task` with a hidden pack whose raw bytes differ from the pin is refused with "hidden_pack_sha256 differs", not with a parse error, so the pack was not opened, and no task root is written;
     - `verify_before_runs` refuses `None` without decompressing anything.
   - **Broken on purpose:** 4 rules, all caught.
   - **Counts:** `live/test_task_pack.py` now has 52 cases and the live suite 341.
   - **The 28 real packages:** the packs are byte-identical to those of A4.10. `check` against the private manifest v2, job-mode `verify` with both secrets, and deliver-and-score each pass 28 of 28.
2. **Stale figures:** A4.8 named 72 MiB. It now names the 2.5 MiB limit. The 64 MiB and 72 MiB figures remain only where A4.10 records the history.
3. **Operational conditions the security argument depends on** (stressed by the review):
   - **The offline procedure comes first.** `build`, then `check` (both packs, opened, against the private manifest v2), then `approval-entry` and `secret-commands`, all on the orchestrator's machine, before the approval is written. Before the runs the live job checks the hidden pack only against the approval's SHA-256 pin. That pin is worth only as much as the offline full check that preceded it. An approval written for packs that were never checked offline would let an unverified hidden pack through until after the lockdown. It is still fully verified there, before anything is written.
   - **The allowlist is bound to the frozen package only after the lockdown,** when the whole-package digest is re-proved with the hidden pack. Before that, during the runs that use it, the allowlist is bound only by the approval's pin of the task pack. The manifest has no allowlist digest of its own (A4.5).

## 11. Amendment A5 (2026-12-01): harness item H4, part A

**Why:** harness item H4, multi-run live dispatch (`G3-GAP-CHECK.md` §1; `STAGE0-PLAN.md` §4 and F5; owner decisions 4, 5, 6 and 7 of `G3-GAP-CHECK.md` §6). Stage 1 has 28 runs of up to 45 minutes, which do not fit one 6-hour job, and the probe, SMOKE and pilot jobs run one fixed list in one single-use environment. H4 is split in two. **Part A**, this amendment, is the offline core: the Stage 1 approval, the per-block dispatch, the block log and the H3 follow-ups that read it, single use per block environment, a STOP that survives the runner, and usage-limit detection. **Part B** is the gated live job, its security audit and the full mock rehearsal (A5.9). Nothing here is live: no model, no network, no credential, no dispatch, and no workflow changed. No Stage 1 run exists, so no outcome is known. §1–§10 are unchanged.

**Contract and schemas:**
- the resolver is unchanged: `CONTRACT = "STAGE1-RECORD.md v4"`, the record stays `aqd-phase-3.3-stage1-record-v2` and the results record v3. Its `--blocks` input (§1, "Block events") now has a producer, the block log (A5.3);
- new, schema version 1: the approval `aqd-phase-3.3-stage1-approval` (A5.1), the block schedule `aqd-phase-3.3-stage1-block-schedule` (A5.2) and the block log `block-log.jsonl` (A5.3);
- the tool is `live/stage1_dispatch.py`; `schedule.py` holds the block schedule and the block log, so that `next`, the native preflight, `analyze.py` and `task_pack.py` read them with no second copy; the tests are `live/test_stage1_dispatch.py`.

**A5.1 The Stage 1 approval** (`stage1_dispatch.py approval`, then `check-approval`).
- **What it is:** one JSON document for the whole stage, at `evaluations/phase-3.3/live/stage1-approval.json`. It is a pure function of three inputs, `build_approval(schedule, pins, task_delivery)`, plus the owner's three fields:
  - `schedule`: `path` (`evaluations/phase-3.3/live/stage1-schedule.json`), `sha256` of the committed schedule's bytes, `seed`, and the counts of runs and blocks;
  - `pins`: `manifest_sha256` (`task_pack.MANIFEST_V2_SHA256`), `draw_sha256` (`schedule.SEALED_DRAW`, and the schedule's own `design.draw`), `digests_sha256` (`task_pack.DIGESTS_V2_SHA256`), `skill_sha256` (the canonical `skills/code-discipline/SKILL.md`), `cli_version`, `cli_sha256` and `cli_tarball_sha256`;
  - `blocks`: per block attempt, its `environment` (`aqd-stage1-<block>`, `task_pack.block_environment`), `task`, `tier`, `kind`, `replaces_block` and `run_ids` in order;
  - `approved_runs`: every run of the schedule, once, in schedule order, with `run_id`, `task`, `group`, `model`, `prompt_sha256`, `cli_sha256` and `workspace_sha256` (exactly `cc_adapter.APPROVAL_KEYS`) plus `block`, `environment`, `tier` and `kind`. The prompt and workspace come from `task_delivery`, the CLI from `pins`;
  - `task_delivery`: H5's section (`task_pack.make_task_delivery`, A4.7), for exactly the schedule's tasks, each with the drawn variant;
  - `approved_by`, `approved_utc`, `reviewed_commit` (empty in the template) and a fixed `note`.
- **The launcher reads it unchanged:** because each entry carries `cc_adapter.APPROVAL_KEYS`, the job installs the committed file as `$AQD_SEALED/cc-run-approved.json`, and `launch-run-cc.sh`'s `check-approval` accepts each run and refuses another CLI hash (a test runs `cc_adapter.check_approval` on every run).
- **Who writes it:** the owner, never the job. The tool prints the unfilled template from the committed schedule and the pins (`approval --schedule --task-delivery --skill --cli-version --cli-sha256 --cli-tarball-sha256 --out`, never overwriting). The template is committed in a reviewed commit; the owner fills the three fields in a one-file commit on top of it, as for the pilot.
- **The checks the job runs** (part B wires them; both refuse anything else):
  - `check_approval_commit.py --approval-path evaluations/phase-3.3/live/stage1-approval.json`: the approval is the owner's one-file commit on the reviewed template, unchanged except the owner's fields. The Stage 1 path takes any non-empty run count (`RUNS_PER_APPROVAL` is `None` for it), because the count follows the schedule; the three live paths keep 1, 2 and 6;
  - `stage1_dispatch.py check-approval`: the approval's SHA-256 is the one given (`--approval-sha256`; part B takes it from the owner's typed confirmation, A5.9); the schedule is valid and in the exact form `schedule.py` writes, key and run order included (`schedule.stage1_canonical_bytes`; A5.10, finding 8), so its SHA-256 is the one every block schedule records; the approval names each run once and exactly the schedule's runs; it is **exactly** `build_approval` of the schedule, its own pins and its own `task_delivery`, compared as canonical JSON, so another order, a float count, an extra field or a changed note is refused; every run passes `check_run_against_delivery`; the skill in the checkout is the pinned one; and the owner's fields are filled (`approved_utc` `YYYY-MM-DDTHH:MM:SSZ` in ASCII digits and a real instant, A5.10 finding 7; `reviewed_commit` 40 hex). Messages name fields, tasks and blocks, never a hash or a file's content.
- **A replacement block needs a new approval.** `replace-block` changes the schedule's SHA-256 and adds new run IDs, so the old approval no longer matches the schedule and is refused; the new one lists the replacement's runs and environment (`aqd-stage1-Bnn-R`). This matches A3.4: the preflight must run again before a replacement block.

**A5.2 One dispatch per block attempt** (owner decision 5).
- **The plan:** `stage1_dispatch.py plan` lists one dispatch per block attempt in schedule order, B01–B16 and each `Bnn-R`, each with its own environment `aqd-stage1-<block>` and its run IDs. A replacement has its own environment and its own new run IDs.
- **The dispatch's sealed schedule is a block schedule** (`schedule.make_block_schedule`, `stage1_dispatch.py block-schedule`): `kind` `aqd-phase-3.3-stage1-block-schedule`, `block`, `design` and `env_for_group` (copied, because `preflight-cc.sh` reads `design.models`), `stage1_schedule` (the whole Stage 1 schedule it was cut from), `stage1_schedule_sha256` (the SHA-256 of that schedule's bytes as `schedule.py` writes them) and `runs`: only that block's runs, unchanged and in order.
- **Why it embeds the whole schedule:** `schedule.validate` must accept a dispatch's sealed schedule on its own, because the native preflight, `task_pack.runs_finished` and `analyze.py` all call it. A cut of 1 or 2 runs cannot be rebuilt from the seed, but the embedded schedule can. So `validate` (through `validate_block_schedule`) requires the embedded schedule to pass `validate_stage1` (the seed rebuild and the sealed draw included) and to be in `schedule.py`'s byte form (A5.10, finding 8), and the block schedule to equal `make_block_schedule(embedded, block)` exactly, compared as canonical JSON. `stage1_dispatch.check_block_schedule` (and `check-dispatch --block-schedule`) also checks that a dispatch's block schedule is this block's and records the SHA-256 the approval pins. A run of another block, a dropped or swapped run, a changed arm or run ID, another design or environment mapping, a wrong SHA-256, an unknown or malformed block, an extra key and a boolean `schema_version` are each refused. It never raises on malformed input.
- **What reads it unchanged:** `preflight-cc.sh` step 4 (the exact snippet, run by a test), `schedule.py get` and `next`, `score-all.sh`, `blind_packet.py` and `results_record.py`, whose record then lists exactly the block's runs (A3 "Dispatch" and A1.10: the evidence manifest must name exactly the sealed schedule's runs).
- **The resolver across per-block stores:** no merge is needed. `stage1_inputs.py` already takes one `--dispatch RESULTS STORE` per dispatch and refuses a run that appears in two; `stage1_record.py` takes the final Stage 1 schedule and the block events (A5.3). A test builds one store per block attempt (16 stores: 15 original blocks and one replacement; the 16th original block was never dispatched), runs `results_record.build` on each, `stage1_inputs.build` on all, and resolves them: 28 slots, both replaced slots resolved by the replacement, the never-started block infrastructure-invalid, and one `dispatches` entry per block store, each holding one block's runs.
- **The merge, for `analyze.py` only** (`stage1_dispatch.py merge --schedule FINAL --log LOG --store DIR ... --out NEW_DIR`): `analyze.py` reads one schedule and one captures directory, so the merge writes the final schedule, the final block log and every store's captures into a new directory. Refused, nothing written: a store whose block schedule was cut from another Stage 1 schedule (seed, design or environments), or from a version whose runs are not a prefix of the final runs (`replace-block` only appends); a block's runs that differ from the final schedule's; two stores of one block; a capture outside its store's block; a block the log shows dispatched without its store; a store of a block the log never started; an output directory that exists. Links are copied as links, never followed. A test checks that `analyze.py` on the merged store counts exactly the resolver's counted attempts.

**A5.3 The block log** (`schedule.parse_block_log`; written with `stage1_dispatch.py log`).
- **Format:** JSON Lines, ASCII, one entry per line, the last one ending with a newline (A5.10, finding 6), times in ASCII digits (finding 7), in canonical form (sorted keys, no spaces), each with exactly `seq` (1, 2, …), `prev_sha256` (the SHA-256 of every byte of the log before this line), `utc` (`YYYY-MM-DDTHH:MM:SSZ`, a real instant), `event`, `block`, `cause` and `note`. The file ends with a newline. An edited, dropped, reordered or non-canonical line breaks the chain, so an older copy must be a byte prefix of a newer one (`check_prefix`, `log-check --prefix`).
- **Events:**

  | Event | Block | Cause | Rule |
  |---|---|---|---|
  | `opened` | none | none | the first line and only there; note `seed=<the Stage 1 seed>` |
  | `started` | yes | none | once per block attempt (no replay); never while a STOP holds; never while another block is open (no concurrent block); a `Bnn-R` only after `replaced Bnn`; and, against the schedule, only for the first block of the sealed order not yet closed (A5.11, finding 1) |
  | `completed` | yes | none | only after `started`, and never while a STOP holds (A5.11, finding 2) |
  | `cancelled` | yes | a D4 cause: `usage_limit`, `rate_limit`, `service_outage`, `sandbox_failure`, `operator_cancel` (= `stage1_record.BLOCK_INFRA_CAUSES`, pinned by a test) | only after `started`; with `sandbox_failure`, only while a STOP holds, so the STOP line comes first (A5.10, finding 1); with any other cause, never while a STOP holds (A5.11, finding 2) |
  | `stopped` | yes | `stop` | only after `started`, and only while a STOP holds |
  | `not_started` | yes | a D4 cause (`sandbox_failure` only while a STOP holds). **Corrected by A5.11 (finding 1):** `stop` is no longer a cause here; a block a STOP keeps from starting is not logged. **Corrected by A5.12 (finding 1):** no `not_started` of any kind while a STOP holds | only for a block never started whose dispatch was refused or died before its first run (`operator_cancel`; A5.10, finding 4); only for the first block of the sealed order not yet closed; and the gate requires that block's environment to hold exactly one deployment, the refused dispatch (A5.11, finding 1) |
  | `replaced` | yes | none; note: the reason | only an original block that was cancelled, stopped or not started, once; never a replacement (no chains; no rerun for wrong code) |
  | `stop` | none | `sandbox_failure`, `isolation_failure`, `auth_blocked`, `usage_limit`, `rate_limit`, `service_outage`, `launcher_refused`, `launcher_error`, `operator` | not while a STOP already holds |
  | `stop_cleared` | none | none; note: the review | only while a STOP holds and no block is open |

  **Corrected by A6 (§12):** the block causes are now `external_outage`, `usage_limit`, `rate_limit`, `sandbox_failure`, `operator_cancel`, `timeout`, `runner_loss`, `unknown_error` and `missing_record` (`service_outage` is gone); every `cancelled` entry needs the STOP logged before it, whatever its cause; `not_started` never takes `sandbox_failure`; `replaced` is accepted only for a block closed by `external_outage` (cancelled or not started), at most twice per stage, and only counts when its outage evidence verifies; a STOP for `usage_limit` or `rate_limit` is cleared only with a note `cool-down until <UTC>`, no earlier than the STOP. The `stop` causes are the block causes and `isolation_failure`, `auth_blocked`, `launcher_refused`, `launcher_error` and `operator`.

- **Appending** (`append_log`): the file is created only by `opened`; each new line is checked by parsing the whole log with it before anything is written, then written with `O_APPEND`, `O_NOFOLLOW` and `fsync`. A refused entry writes nothing. The command line prints each accepted line, so the job's public log carries it (it holds block IDs, causes and times, no secret).
- **Against a schedule** (`check_block_log_against`): the seed must be the schedule's, every block named must be the schedule's, and the `replaced` entries must be **exactly** the schedule's replacement blocks (corrected by A5.10, finding 3: before, only a subset was required). Only the gate's older copy of the log, from the approval commit, may lack a later `replaced` (`exact=False`).
- **To the resolver** (`stage1_dispatch.py block-events`, from `schedule.final_block_states`, which `analyze.py` also reads since A5.10): `completed` → `completed`; `cancelled` → `cancelled` with its cause; `stopped` → `cancelled` with cause `stop` (the resolver's "STOP cut the block"); `not_started` → `not_started` with its cause; a block with no entry → `not_started`, cause `stop`, only while a STOP holds. Refused: a block still open; a block with no entry and no STOP; replacements in the log that are not exactly the schedule's replacement blocks. Every event produced is a state and cause the resolver accepts (a test).
- **Where it lives:**
  - **the stage's log** is committed on `main` at `evaluations/phase-3.3/live/stage1-block-log.jsonl`, opened at the freeze and appended to by the owner after each dispatch, from the lines the job printed;
  - **a dispatch's log** is `$AQD_SEALED/block-log.jsonl`: the job starts it as a byte copy of `main`'s log, the block runner appends this block's lines, and it goes into the encrypted evidence. The owner's next commit of the stage's log must equal it byte for byte, so at analysis time every dispatch's log is a prefix of the final log. **Corrected by A5.11 (finding 3):** as first written, nothing enforced this at analysis time (`merge` never read a store's log; only the manual `log-check --prefix` could); now `merge` and `stage1_inputs.py --block-log` refuse a store whose own log is missing, malformed, not a prefix of the final log, or silent on its block.
- **What reads it, and when there is none:** `schedule.py next`, `task_pack.runs_finished` and `analyze.py` read `block-log.jsonl` next to the sealed schedule; `analyze.py` also takes `--block-log`. Without that file every path is exactly as before (tests run `next` on Stage 1 and Phase 3.2 schedules without a log, and `analyze.py` with and without one).

**A5.4 The H3 follow-ups** (A3 "Still open … For H4").
- **`next` skips a cancelled or stopped block attempt:** `schedule.blocks_held_back` holds back every block the log closes (cancelled, stopped, not started) and, while a STOP holds, every block the log has not started. `next` skips their runs as it skips a replaced block. A block log that is malformed, a link, or of another schedule makes `next` exit 2; `score-all.sh` and `run-all.sh` treat anything but 3 and 0 as an error, so they fail closed.
- **The scoring gate opens for a stopped block that is never replaced:** once the block is closed, `next` exits 3, so `score-all.sh` proceeds and scores the runs that finished. `task_pack.runs_finished` (the hidden-pack gate, A4.6 step 1) excuses the unstarted runs of a held-back block in the same way, so a cancelled block's finished run can still be scored for the sensitivity analysis (finding 13). It refuses a malformed block log, and now also refuses when no run of the task has finished (nothing to score); without a block log every run must have finished, as before.
- **`analyze.py` agrees with the resolver on a block-level cancellation of a block whose runs all have records** (the third case of A3.6). **Corrected by A5.10 (finding 3):** as first written, `analyze.py` still read two logs the resolver refuses (a replacement of a completed block, and a block left open), so "agrees" was overstated; it now reads the same `final_block_states` and refuses them too. With a block log, every run of a block attempt the log shows cancelled or stopped is set aside, status `invalid`, problem `block attempt cancelled: <cause> (block log)`, and a recorded run in a block the log shows not started is refused (exit 3), as the resolver refuses it. A test covers a paired and a calibration block, each cancelled by `usage_limit`, cancelled by `operator_cancel`, and stopped: the counted runs are the resolver's counted attempts, and the calibration feedback's hard control successes and non-valid slots equal the stop rule's `successes` and `not_counted`. It also shows that without the log `analyze.py` still counts those runs, which is the difference this closes.
- **Still different, not closed here:** an arm mismatch from the results record (`arm_matches`) and a sandbox failure found only at analysis time (a placeholder the runner did not see, for example one recorded only in the evidence manifest). A sandbox failure the block runner sees is logged as `cancelled sandbox_failure` (A5.6), which `analyze.py` then reads. Both remain until `analyze.py` reads slots through the resolver (§6).

**A5.5 Each run ID at most once, server-side** (owner decision 5).
- **Per block:** `check_single_use.check_stage1(deployments, block)` is the probe's rule for `aqd-stage1-<block>`: GitHub creates one deployment record for each job that targets an environment, so the job's own environment must have exactly one, its own. Two or more (a replay, a re-dispatch, a retry after a failure) or none, or a listing of another shape, or a full page of 100, is refused. Each block attempt has one environment and its runs appear in no other block, so each run ID runs at most once. A replacement block has its own environment and new run IDs, so it is a first deployment too. `check_single_use.py --stage1-block B03` runs it; the probe, SMOKE and pilot names behave exactly as before (the shared code was split out without changing the order of its checks).
- **Across the stage** (`stage1_dispatch.check_dispatch`, `check-dispatch`): given the checked approval, the block log at the approval commit, the block log on `main` at dispatch, and GitHub's "List deployments" for the whole repository, it refuses:
  - a block not in the approval (an approval that binds the block to another environment leaves this job's own deployment unnamed, and is refused by the unnamed-environment rule below; A5.11);
  - a malformed block log, one of another schedule, or one on `main` that does not extend the approval commit's copy;
  - a STOP in force; a block the log already names (replay); another block open in the log (concurrent dispatch; since A5.11 through the order rule, because an open block is always the first one not yet closed);
  - a replacement block whose original the log has not `replaced` (since A5.10, through the exact-replacements rule of A5.3);
  - a block whose predecessors in the sealed order are not all closed in the log (A5.10, finding 5); the sealed order is `schedule.stage1_block_sequence`: originals in schedule order, then replacements in their originals' order (A5.11);
  - a block logged `not_started` whose environment does not hold exactly one deployment (A5.11, finding 1);
  - this environment with other than exactly one deployment;
  - a deployment to an `aqd-stage1-*` environment the approval does not name;
  - ~~a deployment to any other block's environment that the log does not show closed~~ **removed by A5.11:** with the order rule, a deployed block not yet due can only be a dispatch its own gate refused, and holding an earlier block for it would deadlock (it can be logged `not_started` only when it is due). An earlier block's deployment is covered by the order rule, an unrecorded outcome by the rule that every earlier block is closed.
- **Tests** use the documented field set of a "List deployments" entry with fake values, and malformed listings (`null`, an error object, a list of strings, a full page). As for `check_single_use.py` since the probe, they are not recorded live responses.

**A5.6 A STOP that survives the runner, and usage-limit detection.**
- **The STOP persists in the committed block log.** `$AQD_SEALED/STOP` dies with the runner. The block runner (part B) writes the stage STOP into the dispatch's block log (`stop`, with a cause), prints the line, and the owner commits it to `main`'s log. Every later dispatch reads `main`'s log in its gate and refuses while a STOP holds. Only a `stop_cleared` entry with a note (the recorded review) lifts it, which matches decision 7's "an automatic STOP holds until the case is reviewed". A dispatch whose outcome was not recorded also blocks every later dispatch (A5.5). **Corrected by A5.10 (finding 1):** as first written, a STOP could be lost: a `cancelled sandbox_failure` line was accepted without a STOP, so dropping a trailing `stop` line let the next block go. Now a `sandbox_failure` block entry needs the STOP logged before it, and the runner logs the STOP first; dropping either line leaves the block open, which holds every later block. `stopped` and `not_started stop` already needed a STOP. A usage limit, rate limit, service outage or `operator_cancel` cancels the block without a stage STOP, by design (D4). **Corrected by A6 (§12):** no longer; every cancellation now comes with a stage STOP, logged first (owner decision: "Any interruption STOPs the stage").
- **The block runner's decision after each run** (`after_run`, `stage1_dispatch.py after-run`), from `launch-run-cc.sh`'s exit codes:

  | Seen after the run | Block log | Stage STOP |
  |---|---|---|
  | exit 0 or 1, nothing below | continue | no |
  | a run the resolver classes as run-level infrastructure (`stage1_record.run_cause` itself: `provider_error`, `launcher_stopped`, `run_invalid`, `arm_mismatch`), or a session the CLI ended on an error it did not recognise (A5.12, finding 3; before, such a run continued and the block's other run was spent) | `cancelled operator_cancel`; the other run is skipped | no |
  | a non-empty placeholder (`results_record.record_run`; decision 7) | `cancelled sandbox_failure` | `sandbox_failure` |
  | the session ended on a usage limit, rate limit or service outage | `cancelled <that cause>`; the block's other run is skipped (D4) | no |
  | a STOP file the harness wrote | `stopped` | `launcher_error` |
  | exit 0 or 1 with no capture, or a missing, unreadable or malformed `run-status.json` (no boolean `valid`), or a record `results_record.py` cannot read (A5.10, finding 9) | `stopped` (corrected by A5.11, finding 2: was `cancelled operator_cancel`, which a STOP no longer allows) | `launcher_error` |
  | exit 22 (the Bash sandbox could not start) | `cancelled sandbox_failure` | `sandbox_failure` |
  | exit 21 (isolation failure) | `stopped` | `isolation_failure` |
  | exit 20 (auth or billing blocked) | `stopped` | `auth_blocked` |
  | exit 2 (refused) | `stopped` | `launcher_refused` |
  | any other exit | `stopped` | `launcher_error` |

  After the last run with "continue", the runner logs `completed`. A test checks that every decision makes a valid block log entry.

  **Corrected by A6 (§12):** every decision but "continue" now stops the stage. A usage or rate limit is `cancelled` with that cause and STOP (a resource pause); an outage-type error is `external_outage`; a run-level infrastructure cause or an unrecognised CLI error is `unknown_error` (no longer `operator_cancel`); a missing or corrupt record is `missing_record` (no longer `stopped`); each with the same STOP cause, logged first.
- **Usage-limit detection** (`classify_session`, `stage1_dispatch.py classify`) reads the run's `driver/transcript.ndjson`, as `cc_adapter` reads it:
  - a session that ended on an error (no result event that `cc_adapter.result_outcome` accepts) is `usage_limit` when the result text says "usage limit", "hit your (usage) limit" or "out of (extra) usage"; `rate_limit` when it says "rate limit", or when the provider retries after the last assistant turn end in a rate-limit error; `service_outage` for "overloaded", "service unavailable", "internal server error" or retries ending in an overload or server error (renamed `external_outage` by A6; such an error is replaceable only when its outage evidence verifies);
  - a session killed while still retrying is classified from its trailing retries;
  - a session that ended normally is never a limit, whatever its result text says: that text is the agent's own. **Corrected by A5.10 (finding 2):** as first written, a successful result whose whole text was `Claude AI usage limit reached|<epoch>` was classed `usage_limit`, so the agent or the task could cancel a block. Only CLI-authored signals now count: a result with `is_error` true, and `api_retry` events;
  - a recovered retry, and an error this does not recognise, give nothing: the run stays a run-level `provider_error`, which the resolver already makes infrastructure (`block_invalidated:provider_error`).
- **Not verified against the real CLI:** these texts and error names are assumptions, and part B must verify the exact texts and error names against the pinned CLI before they are relied on; matching what `test_cc_adapter.py` uses for `api_retry` events. A miss can only change the cause's label and whether the block's second run is skipped, never whether a run counts. **Corrected by A5.12 (finding 3):** a miss now changes only the label (`operator_cancel` instead of the limit's cause); the second run is skipped either way. Part B must check them against the pinned CLI (A5.9).
- **The mock CLI** (`dryrun/mock_claude.py`) gained two optional scenario keys, `api_retries` (provider retries before the result) and `result_text` (the result's text). Without them its output is byte for byte what it was (checked by running both versions on the same scenario, and by a test), so the probe, SMOKE and pilot rehearsals are unchanged. The classification tests run the mock itself.

**A5.7 Refused** (exit 1; messages name rules, fields, tasks and blocks, never a hash or a file's content):
- **The approval:** another SHA-256 than the one given; not JSON; other keys; a run missing, repeated, added, reordered or changed in run ID, arm, model, task, block, environment, prompt or CLI; an extra run field; another schedule SHA-256 or path, or a float count; a block's environment or run IDs changed, or a block missing; a manifest, digest-table or draw pin other than the committed ones; a malformed CLI version or hash; an extra pin; `task_delivery` missing a task, holding a task the schedule does not have, another variant, a malformed size, or pins other than the approval's; another note; empty or malformed owner fields; another canonical skill; a schedule not in `schedule.py`'s form, another valid schedule, or the schedule with a replacement appended after the approval.
- **The block schedule, the block log, the gate and the merge:** as listed in A5.2, A5.3 and A5.5.

**Tests** (as first built; A5.10 adds to them): `live/test_stage1_dispatch.py`, 49 cases with subtests; synthetic schedules from the committed draw with a throwaway seed, fake pack and CLI hashes, the real canonical skill file. The live suite now has 390 tests (341 before). They pass on Python 3.11, 3.12 and 3.13; the CI `mock` job already discovers `live/test_*.py`, so no workflow changed, and none skips.
- **What they cover:** the dispatch plan and block schedules (every block, a replacement, 15 forged cuts, the exact preflight snippet, `get` and `next`, the command line); the block log (a whole stage with every event, 18 block-rule violations, 24 malformed entries and 2 missing notes, append-only writing, another schedule, the events for the resolver, the command line); `next`, the scoring gate and the hidden-pack gate; the resolver across per-block stores, and the merge; `analyze.py` with the block log (A5.4); the approval (its shape, the launcher accepting it, 38 forged approvals and 5 forged inputs, a replacement, the command line, and `check_approval_commit.py` at the Stage 1 path); the dispatch gate and single use; usage-limit detection on the mock's own output and the block runner's decisions.
- **Existing tests:** none changed, and all pass: the live suite's 341, and the Phase 3.2 and other suites of `phase3-validation.yml`.
- **Broken on purpose:** 101 rules were broken one at a time in a scratch copy, running `live/test_stage1_dispatch.py` (98 in the code, then 3 in the mock CLI's new keys and the approval-path count).
  - **First pass:** 77 of 98 were caught. Of the 21 survivors:
    - 16 got a test: the hash chain (an edited time), the `opened` entry (the helper had renumbered nothing), a link to a valid log, a date without zero padding, the committed manifest, digest-table and draw pins changed consistently with `task_delivery`, the template flag on a filled approval, an extra task with its own drawn variant, the messages for a repeated run and a run outside the schedule, a block log at the approval that `main`'s does not extend, a log naming an unknown block, a full page of deployments, an open block without a deployment, retries that recovered before the last turn, and a store cut from a schedule version the final one does not extend;
    - 5 were implied by another rule and were **removed** rather than kept untested: the embedded schedule's own validation and the block name's shape (`make_block_schedule` refuses both), the log's final newline (dropping the last byte breaks the last JSON object), the merge's seed and design comparison (the run prefix implies it, because `validate_stage1` rebuilds the runs from them), and `analyze.py`'s own Stage 1 check of a block log (`check_block_log_against` refuses it).
  - **Then:** all 96 that still apply were caught, the 3 later ones included.

**A5.8 What part A closes, and what stays open.**
- **From A3 "Still open … For H4":**
  - the block log: **closed**, with the two remaining `analyze.py` differences of A5.4;
  - `next` skipping a cancelled or stopped block attempt, and the scoring gate for a stopped block never replaced: **closed**;
  - the dispatch mapping: **closed** (A5.2);
  - the approval listing every run ID: **closed offline** (A5.1); the job's use of it is part B.
- **From A4 "Still open … For H4":**
  - the approval listing every run ID, with `task_delivery` and `check_run_against_delivery`: **closed offline**;
  - each dispatch's sealed schedule holding only its block's runs, which the lock gate relies on: **closed** (A5.2; `runs_finished` reads it through `validate`);
  - no concurrent dispatch and no replay: **closed offline** (A5.5); the workflow's concurrency setting is part B;
  - the approval committed and pinned before dispatch, never generated by the job: **closed offline** (A5.1: the checkers, and the approval's SHA-256 checked against the owner's typed value); the job wiring is part B;
  - the binding of each environment to its block: **partly**. The approval binds each block to `aqd-stage1-<block>`, and the gate checks this environment's single use and every other one's state. That the job's `environment:` is computed from the dispatched block, and that its secrets serve only that job, is part B;
  - **open, part B:** the per-block job calling `verify`, `deliver-task` and `deliver-hidden`; creating the environments and checking them with `check_environment.py`, which does not yet accept the Stage 1 names; the security audit (neither pack secret nor the token reaches an agent process); the authenticity of the captures directory.
- **Not separable from part B, and said so:** the block runner's loop and the order of its steps (decision, log line, STOP), the dispatch inputs and confirmation, and where the deployments listing and `main`'s block log are read. Part A provides each decision as a tested function; they are only exercised together by the part-B rehearsal.

**A5.9 The plan for part B** (not built here).
1. **The workflow job** `live-stage1-block` in `phase3-cc-smoke.yml`, mode `live-stage1-block`, with inputs `block` and `approval_sha256` and the typed confirmation `RUN-STAGE1-BLOCK <block> <approval_sha256>`:
   - `environment: aqd-stage1-<block>` from the input, checked against the approval; `concurrency` one group for the whole stage, never cancelling a running block; `timeout-minutes` within the 6-hour limit (two 45-minute runs, setup and scoring);
   - `verify-environment` for the block's environment, after `check_environment.py` accepts the Stage 1 names;
   - steps in this order, the secret-free ones first: the guard (manual dispatch from `main`, attempt 1, input formats, confirmation); checkout of `AQD_TEST_SHA` with its parent; `check_approval_commit.py` from the parent with the Stage 1 path; `main`'s block log at `github.workflow_sha`; "List deployments" for the repository with `deployments: read`; `stage1_dispatch.py check-dispatch`; the commit, skill and CLI against both the workflow's pins and the approval's;
   - then: `block-schedule` into `$AQD_SEALED/schedule.json`, `main`'s block log copied to `$AQD_SEALED/block-log.jsonl`, the approval installed as `cc-run-approved.json`; `task_pack.py verify`, `deliver-task`, `setup-host.sh` with `AQD_TASK_ROOT` and `AQD_TASKS`, the egress lock and `preflight-cc.sh`; `log started`; for each run, `launch-run-cc.sh`, `after-run`, and the log lines it calls for; `completed`; `deliver-hidden --agent-users`; `score-all.sh`; `results_record.py`; the evidence packaged and encrypted (needs a Stage 1 kind in `pack_evidence.py`, H6) and checked by decryption; every block log line printed as it is written.
   - a script `run-live-stage1-block.sh rehearsal|live`, like `run-live-pilot.sh`, so the rehearsal and the live job run the same code.
2. **H4's own security audit:** that neither pack secret nor the token reaches an agent process (the job's environment, arguments, logs, subprocesses, `sudo`, the launcher's scrubbing); the authenticity of `run-status.json` and the captures, which the release gates trust; that each environment's secrets serve only its own block's job; the residual risks of `PRE-LIVE-AUDIT.md` (self-approval, an approval binds values not identity, token revocation), which multi-dispatch makes more serious; and the usage-limit texts of A5.6 against the pinned CLI (for example from its binary text, as the sandbox message was found).
3. **The full mock rehearsal of this record** (closes review finding 3), on the CI host with the mock CLI and synthetic packs: a whole stage of block dispatches through the same script, with a block cancelled by a usage limit, its replacement (new schedule, new approval, `replaced`), a timeout, a scope violation, a sandbox-failure STOP and its review, a replayed dispatch and a concurrent one refused, then `results_record.py` per block, `stage1_inputs.py`, `stage1_record.py` with the block events, `merge` and `analyze.py`, and `log-check --prefix` of every dispatch's log against the final one.
4. **The owner's set-up, scripted and printed only:** the 16 block environments (plus one per replacement), their protection rules, and their secrets (`task_pack.py secret-commands`).
5. **Added by A5.11, from GPT review round 1 of 02c8ac8:**
   - **The block schedule before the gate:** the job writes the block schedule (`block-schedule`) before `check-dispatch`, and passes it with `--block-schedule`, which is mandatory in the live job (or a separate mandatory `check_block_schedule` step), so the schedule the runs use is the approved one's cut.
   - **The rehearsal also reproduces** the three findings of A5.11: a fabricated `not_started` with no deployment, and an out-of-order one, both refused; a `completed` after a STOP refused; a dispatch store with a missing, malformed or non-prefix log refused by `merge` and `stage1_inputs.py`.
   - **The usage-limit signals** (A5.6) are verified against the pinned CLI before they are relied on.
   - **The security audit** as in item 2: secrets and the token never reach an agent process; the provenance of `run-status.json` and the captures; each environment's secrets restricted to its own block's job; `PRE-LIVE-AUDIT.md`'s residual risks reassessed.
   - **The two remaining `analyze.py` differences** (A5.4): an arm mismatch, and a sandbox failure found only at analysis time.
   - **H6:** a Stage 1 kind in `pack_evidence.py`, each dispatch's `sealed/block-log.jsonl` among the required evidence, and the bundle hashed before decryption.
   - **The owner's set-up** of the 16 environments (item 4).
   - **The final deployments listing** archived at the end of the stage, so that every `not_started` entry's deployment evidence can be re-checked at analysis time, not only by the next dispatch's gate.
6. **Added by A5.12, from GPT review round 2 of a0b9564:**
   - **The listing in full:** read "List deployments" with `per_page=100` and follow every page (the `Link` header), and verify that the listing is complete (the pages' entries add up, no page fails); detect an incomplete listing, not only a full first page, which the gate refuses today.
   - **An analysis-time verifier** over the archived final listing: every `not_started` entry in the final block log has exactly one deployment in its environment (the gate's rule of A5.11, re-applied to the whole stage), and no Stage 1 environment has a deployment the log does not account for.

**A5.10 Fixes from the independent review of 835fc62 (2026-12-01).** No Stage 1 run exists, so no outcome is known. A fresh-context breaker review of `835fc62` found five should-fix defects and four nits, each with a reproducer. Each fix has a regression test (`ReviewOf835fc62Tests`, one per finding) that fails at `835fc62`; all nine fail there (one with an error, because `check_block_schedule` does not exist there).

1. **A STOP could be lost.**
   - **The defect:** `cancelled` with cause `sandbox_failure` was accepted with no STOP in force. The runner's lines were `cancelled`, then `stop`; with the `stop` line not committed, the gate allowed the next block.
   - **The fix:** a `sandbox_failure` block entry (`cancelled` or `not_started`) needs the STOP logged before it (`schedule.STOP_REQUIRED_CAUSES`); the runner logs the STOP first. No other cause `after_run` pairs with a stage STOP is a `cancelled` entry: the rest are `stopped`, which already needed a STOP, or `cancelled operator_cancel` for a missing record (finding 9), whose STOP is `launcher_error`. **Still open there:** dropping the STOP *and* replacing the block's closing line with `cancelled operator_cancel` would pass the gate; that is a falsified log, which the analysis-time prefix check of every dispatch's own log (A5.3) catches, not the gate. **Corrected by A5.11 (finding 3):** that check was not yet enforced anywhere; `merge` and `stage1_inputs.py` now make it. **Corrected by A6 (§12):** every `cancelled` entry, whatever its cause, now needs the STOP logged before it (`STOP_REQUIRED_CAUSES` is gone), and a missing record is `cancelled missing_record`.
   - **Test:** both entries without a STOP are refused; the full log, and the log missing its last line or its last two lines, each refuse the next block.
2. **The agent's own text could cancel a block.**
   - **The defect:** a *successful* result whose text was `Claude AI usage limit reached|<digits>` was classed `usage_limit`, and `after_run` cancelled the block: the agent, or the task content, could choose which blocks count, possibly by arm.
   - **The fix:** a result counts only when the CLI marked it `is_error` true (and it is not a turn limit); `api_retry` events count as before. Agent-authored text in a successful result never does. The exact texts and error names must be verified against the pinned CLI in part B.
   - **Test:** the legacy text, "hit your limit" and an error subtype without `is_error` give nothing; the mock tests now expect the legacy text only on an error result.
3. **`analyze.py` diverged from the resolver.**
   - **The defect:** with a block log, `analyze.py` counted the replacement of a *completed* block (schedule with `Bnn-R`, log without `replaced`) and counted a block left open; `block_events` and `stage1_record` refuse both.
   - **The fix:** one function, `schedule.final_block_states`, gives both the resolver's block events and `analyze.py`'s states. It refuses a block still open, a block with no entry while no STOP holds, and replacements other than the schedule's; `check_block_log_against` now requires the log's replacements to **equal** the schedule's, not to be a subset (exit 3 in `analyze.py`).
   - **Test:** each case is refused by `analyze.py`, by `block_events` and by `check_block_log_against`, with the same reason.
4. **A dispatch refused before any run blocked the stage for good, unless the log lied.**
   - **The defect:** the gate accepted only closures that need `started`, so a deployment with no run could be closed only by logging a start that never happened.
   - **The fix:** `not_started` (for example `operator_cancel`) closes a deployed block for the gate (`CLOSED_FOR_DISPATCH`); such a block is replaceable, as any block that never started. **Corrected by A6 (§12):** a refused dispatch is an interruption and is never replaced; only a verified external outage is.
   - **Test:** the honest path in full: B01's dispatch refused; `not_started B01 operator_cancel`; B02–B16 allowed in turn; `replaced B01`, a new schedule and approval; B01-R allowed, also with the approval commit's older log that lacks `replaced`.
5. **The sealed order was not enforced.**
   - **The defect:** any unlogged block could go first, so the operator could pick the order (hard blocks first, say), against A3.1's sealed random order.
   - **The fix:** the gate refuses a block while any block before it in schedule order is not closed in the log. Replacements come after every original (A3.2) and run in their own schedule order.
   - **Tests:** the last block first is refused and the first allowed; with two replacements, the second in schedule order is refused before the first, and the first is refused while originals are open. A later block's deployment that was never logged (an out-of-order dispatch its own gate refused) also holds the earlier block until it is closed honestly. **Corrected by A5.11:** replacements now run in their originals' order, not the schedule's; and a later block's unlogged deployment no longer holds an earlier block (it deadlocked with the order rule of finding 1). The fix itself was incomplete: the log could close blocks out of order, honestly or not, which A5.11 closes.
6. **The log could end in any byte.** A5's removal of the newline check (as "implied") was wrong: replacing the last newline with another byte was accepted. The check is back.
7. **Loose timestamps.** `\d` matched Unicode digits, and `approved_utc` was checked by its shape only (`2026-99-99T99:99:99Z` passed). Both now take ASCII digits, and `approved_utc` must be a real instant (`strptime`), like the block log's times.
8. **A block schedule's embedded schedule need not be canonical.** Another key or run order gave the same content with another SHA-256 than the committed schedule's. `validate_block_schedule` and `load_stage1` now require `schedule.stage1_canonical_bytes`, and `check_block_schedule` (`check-dispatch --block-schedule`) checks a dispatch's block schedule against the approval's schedule SHA-256 and block; part B calls it.
9. **A missing run record gave "continue".** Exit 0 or 1 with no capture, or a missing, unreadable or non-object `run-status.json`, or one without a boolean `valid`, now cancels the block as `operator_cancel` and stops the stage (`launcher_error`). **Corrected by A5.11 (finding 2):** under the STOP it raises, the block now closes as `stopped`. The resolver already classes such a run `no_record` (or unreadable), infrastructure, so the block is infrastructure-invalid either way. Decision 7 still comes first: an unrecorded run with a written placeholder is a `sandbox_failure` (a test). **Corrected by A6 (§12):** the block now closes as `cancelled missing_record` (an interruption) under the STOP `missing_record`; it counts in the infrastructure rate and is never replaced.

**Tests now:** `live/test_stage1_dispatch.py` has 58 cases; the live suite has 399. Four existing cases changed, each because its finding changed the rule: the refusal message of finding 3; a dispatched block logged `not_started` is now allowed (finding 4); the replacement case closes every original first (finding 5); the legacy text is no longer a limit on a successful result (finding 2).

**Broken on purpose:**
- **The new rules:** 27 were broken one at a time (findings 1–9, including the shared states, the older log's `exact=False`, the canonical form in both places and the block-schedule binding). First pass, at `7e73d33`: 2 of 24 survived, both in `after_run`'s record check, together with two older gate rules the new ones overlapped (the open-block rule, and the separate "replacement before `replaced`" rule).
  - **Removed as implied:** the gate's separate "replacement before `replaced`" check (the exact-replacements rule refuses that log first) and `after_run`'s separate `recorded` check (a missing or unreadable `run-status.json` has no boolean `valid`).
  - **Tests added:** a later block open in the log while an earlier block is dispatched, and a later block's deployment never logged (the re-targeted "every deployed block closed" rule).
- **Then:** every one of the 112 rules that still apply (A5's and these) was caught. 17 earlier mutants no longer apply: they target code the fixes rewrote or removed, and each rule they targeted is covered by a re-targeted mutant above.

**Still open, unchanged by these fixes:** everything in A5.8 that is marked part B, and the two `analyze.py` differences of A5.4.

**A5.11 Fixes from GPT review round 1 of 02c8ac8 (2026-12-01).** No Stage 1 run exists, so no outcome is known. `02c8ac8` is `195c983` plus a `G3-GAP-CHECK.md` commit. The review found three blocking defects. Each fix has a regression test (`GptRound1Of02c8ac8Tests`) that fails at `02c8ac8`: four fail on their assertions, and the replacement-order test errors there because `schedule.stage1_block_sequence` does not exist. The store-log test fails on its `merge` assertions there, before its resolver half (which needs the new `build` parameter) is reached.

1. **A fabricated `not_started` bypassed the sealed order.**
   - **The defect:** `not_started B01 operator_cancel` was accepted with no B01 deployment ever made. The gate then treated B01 as closed, so B02 could go first, and so on for several blocks: the operator could choose which tasks ran first.
   - **The fix, at two levels:**
     - **In the log** (`check_block_log_against`, which `next`, the hidden-pack gate, `analyze.py`, the block events, the gate and the merge all apply): a block is `started`, or logged `not_started`, only when it is the first block of the sealed order not yet closed. The sealed order is `schedule.stage1_block_sequence`: the original blocks in schedule order, then the replacement blocks in their originals' order, whatever order `replace-block` was run in.
     - **At the gate:** a block logged `not_started` must have exactly one deployment in its environment, the refused dispatch it records (`check_single_use.check_stage1`). So a block that was never dispatched cannot be closed to bring a later one forward.
   - **Blocks a STOP keeps from starting:** an explicit `not_started … stop` entry is no longer accepted (**corrected by A5.12, finding 1:** no `not_started` entry of any kind is accepted while a STOP holds). Such a block is not logged at all: it keeps its place in the sealed order and runs after `stop_cleared`, and if the stage ends under the STOP the resolver reads it as `not_started`, cause `stop` (`final_block_states`), so it never counts. This was preferred to "replace them, in order": a replacement would move the block to the end of the stage, which is itself a change of order, while leaving it unlogged changes nothing.
   - **A later block's deployment no longer holds an earlier block** (A5.10's rule, reversed): with the order rule, a later block's deployment can only be a dispatch its own gate refused. Holding the earlier block until that later block is closed would deadlock, because it can be logged `not_started` only when it is due.
   - **What stays possible, and is visible:** an operator can still spend a block's environment, by dispatching it out of turn and having it refused, or by cancelling a block that runs. That block is then logged `not_started` (or `cancelled operator_cancel`) at its turn and runs last as its replacement. **Corrected by A6 (§12), the owner's decision on this residual:** such a block is never replaced (an interruption is never replaceable, and eligibility is derived from verified outage evidence), so spending a block's environment can no longer defer it: its slots are not counted, it counts in the infrastructure rate, and it STOPs the stage. This moves one block to the end, at the cost of an attempt that counts in the infrastructure rate and is recorded, never silently.
   - **Tests:** a `not_started` with no deployment, and two in a row, are refused, and two deployments are also refused; the honest path passes (and A5.10's full honest path still passes). Out-of-order `not_started`, out-of-order `started` and a skipped block are refused by the log check and by the gate. `not_started … stop` is refused, and a STOP-held block runs in its place after `stop_cleared`, before the next one. Replacements follow their originals' order in the sequence and in the dispatch plan.
2. **A STOP was passed by completing the open block.**
   - **The defect:** `opened`, `started B01`, `stop operator`, `completed B01`, `stop_cleared` was accepted, and B01 counted.
   - **The fix:** while a STOP is in force, an open block closes only as `stopped` or as `cancelled sandbox_failure`; `completed` and every other `cancelled` cause are refused.
   - **`after_run`, made consistent:** every decision that raises a stage STOP now closes the block as `stopped` or as `cancelled sandbox_failure`, and no other decision uses those. The broken-record decision of A5.10 finding 9 changes from `cancelled operator_cancel` to `stopped` (the resolver then sets the block aside as stopped, outside the infrastructure rate). **Corrected by A6.8 (§12, decision 2):** a block a STOP cut now counts in the invalid-attempt burden, classed by the STOP's cause. **Corrected by A6 (§12):** a decision that raises a STOP now closes the block as `stopped` (an unexpected launcher outcome or a STOP file) or as `cancelled` with the STOP's own cause (every A6 block cause, the broken record's being `missing_record`).
   - **Tests:** `completed`, `cancelled usage_limit` and `cancelled operator_cancel` after a STOP are refused, each with the `stop_cleared` that would follow; `stopped` and `cancelled sandbox_failure` are accepted. The test of every runner decision now checks the whole logged sequence against the schedule. **Corrected by A6 (§12):** a `cancelled` entry with any block cause is now accepted after its STOP (and refused without one); `completed` stays refused.
3. **`merge` did not verify the per-dispatch block logs.**
   - **The defect:** A5.3 said each dispatch's own `sealed/block-log.jsonl` must be a byte prefix of the final log, but `merge()` never read it.
   - **The fix:** `schedule.check_dispatch_log`: the store's own log must exist (a regular file, not a link), be a valid block log, be a byte prefix of the final log, and record the store's block as `started` (a store exists only for a dispatch that started its block; a refused dispatch leaves none). It also covers, through the final log, which is itself checked against the final schedule, its validity for the store's schedule version. **Corrected by A5.12 (finding 2):** it did not: in `stage1_inputs.py` nothing tied the store's block schedule to the final schedule or the log to the store's schedule, so a block schedule of another seed passed.
     - `merge` applies it to every store.
     - `stage1_inputs.py`, which feeds the resolver, applies it to every per-block store, takes the final log with `--block-log`, and refuses a per-block store without it (since A5.12 it also needs the final schedule, `--stage1-schedule`). It also refuses a block schedule that does not validate. Other stores, such as the probe, SMOKE and pilot, are read exactly as before.
   - **Tests:** a missing dispatch log, a malformed one, a valid one that is not a prefix (`cancelled usage_limit` there, `completed` in the final log), a prefix silent on its block, and a link to a valid copy are each refused by `merge` and by `stage1_inputs.py`; valid prefixes pass; `stage1_inputs.py` without `--block-log` is refused, from the library and from the command line.

**Tests now:** `live/test_stage1_dispatch.py` has 63 cases; the live suite has 404. The per-block store fixtures are now a shared base class (`PerBlockStoreBase`), and every store holds its own dispatch log. The tests also have their own `sealed_sequence`, pinned equal to `schedule.stage1_block_sequence`, so that they fail at `02c8ac8` on the findings rather than on a missing function. Existing cases changed only where these findings change a rule:
- logs written in the sealed order (`before`, `in_order`);
- a later unlogged deployment no longer holds an earlier block;
- replacements in their originals' order;
- the broken-record decision is `stopped`;
- an open later block is now an invalid log.

**Broken on purpose:**
- **The new rules:** 19 were broken one at a time. On the first pass, 4 survived (the dispatch log's "present", "of its schedule" and "not a link" checks, and `stage1_inputs.py`'s block-schedule validation), together with 4 older rules that the new ones overlapped: the gate's prefix, environment-binding and open-block rules, and the merge's two-stores rule.
  - **Tests added:** an approval-commit log that is valid but ahead of `main`'s; a twin store with a valid log (so it is refused as a second store); a linked store log; an invalid block schedule in `stage1_inputs.py`.
  - **Removed as implied:** the gate's own environment-binding check (an approval binding the block elsewhere leaves this job's deployment unnamed, which is refused) and its open-block check (the order rule refuses it); and the dispatch log's explicit "present" and "of its schedule" checks (`parse_block_log` refuses `None`; a prefix of the checked final log is valid for the store's schedule).
- **Then:** all 123 rules that still apply were caught. 25 earlier mutants no longer apply: their code was removed as implied, or rewritten (the gate's "every deployed block closed" rule, explicit `not_started stop`, the broken-record decision); each rewritten rule has a re-targeted mutant here.

**Still open:**
- everything A5.8 and A5.9 assign to part B;
- the two `analyze.py` differences of A5.4;
- that `not_started` evidence is checked only by the next dispatch's gate (A5.9, item 5, archives the final listing for analysis);
- the operator's power to move a block to the end at the cost of a recorded attempt (finding 1).

**A5.12 Fixes from GPT review round 2 of a0b9564 (2026-12-01).** No Stage 1 run exists, so no outcome is known. The review found one blocking defect and two should-fix defects. Each fix has a regression test (`GptRound2OfA0b9564Tests`) that fails at `a0b9564`:
- the STOP test and the `after_run` test fail there on their assertions;
- the two store tests error there, because the shared check now takes the final schedule (a new parameter). With the old signature, the different-seed store passes the store-log check there and is refused only later, by an unrelated score-directory check.

1. **Any `not_started` was accepted while a STOP held.**
   - **The defect:** only `not_started … stop` was refused. `opened`, `started B01`, `stop operator`, `stopped B01 stop`, `not_started B02 operator_cancel` was accepted. B02 then resolved as infrastructure-invalid and replaceable instead of held, and if the stage ended under the STOP, no later gate ever checked B02's deployment.
   - **The fix:** no `not_started` entry of any kind while a STOP is in force. A block the STOP holds stays unlogged; if the stage ends under the STOP it resolves as `not_started`, cause `stop`, and is not replaceable (`replaced` needs a closed block). A dispatch refused during the STOP is logged at its own place after `stop_cleared`, where the next gate checks its deployment.
   - **Tests:** `not_started` with `operator_cancel`, `sandbox_failure` and `service_outage` during a STOP are refused; a stage ending under the STOP resolves B02 as `not_started`/`stop`, and B02 cannot be logged `replaced`; the honest path (logged after `stop_cleared`) passes the gate only with B02's deployment.
2. **`stage1_inputs.py` did not bind the dispatch log to the store's own block schedule.**
   - **The defect:** `check_dispatch_log` never compared the log with the store's schedule, and `stage1_inputs.py` never compared the store's block schedule with the final schedule. A B01 block schedule from seed B, with a valid B01 dispatch log and final log of seed A, was accepted.
   - **The fix, one shared check** (`schedule.check_dispatch_log`, used by `merge` and by `stage1_inputs.py`):
     - **The block schedule against the final schedule** (`check_block_schedule_version`): it validates, and its embedded schedule's runs, in order, are a prefix of the final schedule's. So it is the final schedule or an earlier version, and its block's runs are the final ones.
     - **The store's own log against the store's own schedule** (`check_block_log_against`, exact): the seed, the blocks, the sealed order and the replacements, as the dispatch's gate checked them. Exact rather than `exact=False`, because a legitimate dispatch's log already passed the gate's exact check against this very schedule, and the runner adds no `replaced` entry.
     - **The log itself:** present, a regular file, a byte prefix of the final log, and recording the store's block as started (A5.11).
     - **`stage1_inputs.py`** now needs both the final schedule (`--stage1-schedule`, which must be a valid Stage 1 schedule) and the final log (`--block-log`) for any per-block store. Other stores are read exactly as before.
   - **Tests:** the different-seed store is refused by `stage1_inputs.py` and by `merge`. A dispatch log that records `replaced` for a block its schedule version has no replacement of is refused, and the same log with the version that holds the replacement passes. The final log without the final schedule is refused, and so are three invalid final schedules.
3. **An unrecognised CLI error let the block's second run start.**
   - **The defect:** `classify_session` gave nothing for an error result (`is_error` true) that matched no usage, rate or outage text, and `after_run` continued. The resolver later classed the run `provider_error` and invalidated the block, but the second run had been spent.
   - **The fix:** after the checks of A5.6, `after_run` calls the resolver's own `stage1_record.run_cause` on the same results entry, so the classification is shared, not duplicated. Anything it classes as run-level infrastructure cancels the block at once: `provider_error`, `launcher_stopped`, `run_invalid` and `arm_mismatch`. So does any session whose last result the CLI marked `is_error` (other than the turn limit), whatever `run-status.json` says. The block's cause is `operator_cancel` (the harness cancels the rest); the run keeps its own cause in the record (`outcome_before_block_rule`). **Corrected by A6 (§12):** the block's cause is now `unknown_error`, and the stage STOPs. A recognised limit keeps its own cause, as before.
   - **Tests:** five cases cancel, each checked end to end: logged as the runner logs it, `schedule.py next` on the block schedule hands out no second run (exit 3). The cases are an unrecognised CLI error recorded as a provider error; the same error with any `run-status.json`; a provider error; another run-level reason; and a launcher stop. A scope violation alone, a valid run, a clean success result and the turn limit (which the CLI marks `is_error`) continue.

**Tests now:** `live/test_stage1_dispatch.py` has 67 cases; the live suite has 408. Existing cases changed only where these findings change an interface: `stage1_inputs.build` takes the final schedule, and an invalid block schedule's message is now the shared check's.

**Broken on purpose:**
- **The new rules:** 15 were broken one at a time, 13 new and 2 re-targeted at the rewritten `merge` and `stage1_inputs.py` calls. On the first pass, 5 of the 13 survived.
  - **Tests added:** a clean success result never cancels; the final log without the final schedule is refused; an invalid final schedule is refused.
  - **Removed as implied:** the block's own runs check (`validate` ties them to the embedded schedule, whose runs are a prefix of the final runs) and `merge`'s early copy of the shared check.
- **Then:** all 132 rules that still apply were caught; 31 earlier mutants no longer apply, because their code was removed or rewritten.

**Not changed, as instructed:** the operator's power to move a block to the end by spending its environment (A5.11), which is with the owner as a decision.

## 12. Amendment A6 (2026-12-01): Stage 1 replacement and interruption policy (owner decisions)

**Why:** the operator residual that A5.11 recorded (an operator could spend a chosen block's environment so that it ran last, as its replacement) went to the owner as a decision. The owner's answers amend owner decision 4 (the rerun rule, `G3-GAP-CHECK.md` §6) and change how the stop rule (decision 1) treats missing slots. No Stage 1 run exists, so no outcome is known. §1–§11 are unchanged, except for notes marked "Corrected by A6" where §11's text became wrong.

**The owner's answers, verbatim (2026-12-01):**
- **Policy:** "Adopt consensus (Recommended)". Replace a block only after a provider or GitHub outage verified by two sources: the run's own error, plus a matching official status-page incident. Never replace usage or rate limits; they are a separate "resource constraint" that pauses the stage. Never replace an operator cancel, a timeout, runner loss, an unknown error or a missing record. Replacement eligibility is computed by code. Any interruption STOPs the stage, and clearing the STOP never authorises a replacement.
- **Cap:** "2 per stage (Recommended)". At most 2 replacement blocks in Stage 1, and at most one per original block.
- **Stop rule:** "Bounds (Recommended)". Missing slots are resolved by bounds: the rule is decided when the outcome is certain whatever the missing slots would have been, and undecided (the stage is inconclusive) only when the bounds straddle the threshold. The threshold itself does not change.
- **Checkpoints:** "Yes (Recommended)". Part B / H6: encrypted transcript checkpoints every 1–2 minutes during a run, with public-key encryption so that the runner never holds the decryption key.

**Contract and schemas:** `CONTRACT = "STAGE1-RECORD.md v5"`. The record's schema stays `aqd-phase-3.3-stage1-record-v2`, with new summary fields only. New: the outage evidence record `aqd-phase-3.3-outage-evidence`, schema 1 (A6.2), verified by `phase-3.2/harness/outage_evidence.py` (stdlib only, next to `schedule.py`, so that `schedule.py`, `analyze.py`, the resolver and the gate share one verifier).

**A6.1 The cause taxonomy** (one list, `schedule.BLOCK_CANCEL_CAUSES` = `stage1_record.BLOCK_INFRA_CAUSES`, classes in `stage1_record.CAUSE_CLASS`; a test pins them equal):

| Class | Causes | Replaceable? | Stage |
|---|---|---|---|
| `external_outage` | `external_outage` (was `service_outage`) | only when its outage evidence verifies (A6.2) | STOP |
| `resource_constraint` | `usage_limit`, `rate_limit` | never | STOP, a resource pause: cleared only with a note `cool-down until <UTC>`, no earlier than the STOP |
| `interruption` | `operator_cancel`, `timeout` (workflow, job or launcher), `runner_loss`, `unknown_error` (an unknown or unverified provider error), `missing_record` (missing or corrupt) | never | STOP |
| `sandbox_failure` | `sandbox_failure` | never | STOP (decision 7, unchanged) |
| cut by STOP | `stopped` (an unexpected launcher outcome: exit 20, 21, 2 or other, or a STOP file) | never | STOP (unchanged) |

**Corrected by A6.8 (decision 2):** a block cut by STOP counts in the invalid-attempt burden, classed by the STOP's cause (`launcher_infrastructure`, `operator` or `unknown`); it is still never replaced.

- **Every cancellation STOPs the stage:** a `cancelled` entry, whatever its cause, is accepted only after the `stop` entry it raised (`schedule._replay`). While a STOP holds, an open block closes only as `stopped` or `cancelled`, never `completed`. `not_started` never takes `sandbox_failure`. **Corrected by A6.7 (findings 3 and 4):** a `cancelled` entry needs the STOP with its own cause; `stopped` is accepted only under a launcher or operator STOP; a `not_started` entry is followed at once by the `stop` with its cause.
- **The runner** (`stage1_dispatch.after_run`) stops the stage on every outcome but "continue" and closes the block with the STOP's own cause:
  - a usage or rate limit → that resource constraint;
  - an outage-type error → `external_outage`;
  - a run the resolver classes as run-level infrastructure (`stage1_record.run_cause`, shared), or an unrecognised CLI error → `unknown_error`;
  - a missing or corrupt record → `missing_record`;
  - a written placeholder or exit 22 → `sandbox_failure`;
  - exits 20, 21 and 2, any other exit, and a STOP file → `stopped`, as before.

  `timeout` and `runner_loss` are causes the operator logs when a job or runner is lost and no runner decision was made.

**A6.2 Replacement eligibility is derived, never supplied.**
- **The outage evidence record**, kept with the dispatch evidence and committed beside the block log for the gate. Every key is required, nothing else:
  - `block`;
  - `run_id` (the run whose error is cited; null only for a GitHub outage before any run);
  - `run_error` {`source` cli|github, `error_type`, `http_status` or null, `request_id` or null, `utc`}: the run's own error;
  - `incident` {`provider` anthropic|github, `incident_id`, `component`, `started_utc`, `resolved_utc` or null, `raw_json`}: an official status-page incident, its JSON exactly as fetched;
  - `window` {`start_utc`, `end_utc`}: the attempt's own interval. **Corrected by A6.7 (finding 2):** exactly the block attempt's interval in the block log (`schedule.block_attempt`).
- **The verifier** (`outage_evidence.verify`, deterministic and offline) makes a block eligible only if all of these hold:
  - the block closed with `external_outage`;
  - the error is an outage-type error of its source: for the CLI, `api_error` or `overloaded_error`, with HTTP 500, 502, 503, 504 or 529 if a status is given; for GitHub, an Actions service failure. Never a rate limit (`rate_limit_error`, 429) and never a generic or unknown error;
  - the provider matches the source (cli → anthropic, github → github);
  - the raw JSON is from that provider's official status page, and is the cited incident;
  - the incident lists the cited component, which is one the run depends on (the Claude API or Claude Code; GitHub Actions);
  - the cited start and end equal the raw `started_at` and `resolved_at`;
  - the window contains the error and overlaps the incident's interval (an unresolved incident is open-ended). **Corrected by A6.7 (findings 1, 2 and 9):** the window equals the attempt's interval, the error lies inside the incident, the raw times are compared to the second, a block that never started has `run_id` null and a GitHub source, and every field is type-checked.

  Beside the verifier (`schedule.evidence_run_problem`, and the resolver), the cited run must be one of the replaced block's runs. **Corrected by A6.7 (finding 2):** its own record (the resolver, `analyze.py`) and, for a CLI source, its transcript (`merge`) must show the error.
- **Where it is enforced:**
  - the block log: `replaced` only for a block closed by `external_outage`, at most twice; **corrected by A6.8 (decision 4):** every such block gets its verdict (`replaced` or `not_replaced`), computed, never chosen, before the next dispatch;
  - `schedule.py replace-block`: now requires `--block-log` and `--outage-evidence` (`replace_block_verified`);
  - `schedule.final_block_states` (so the resolver's block events and `analyze.py`): every `replaced` entry verified (`verify_replacements`);
  - the resolver: `--outage-evidence`; every replacement must verify; **corrected by A6.7:** with `--block-log`, required for a Stage 1 schedule;
  - `analyze.py`: a Stage 1 schedule with a replacement block is refused without the block log and the evidence;
  - the gate (`check_dispatch`): every replacement in the log must verify.

  `stop_cleared` never makes anything eligible: eligibility depends only on the cause and the evidence.
- **The library's `add_block_replacement`** keeps the slot mechanics (and the cap) and is what `replace_block_verified` calls. A schedule extended through the library without evidence is still refused by every reader above.
- **Not verified:** the status pages' component names, page URLs and incident JSON shape (Atlassian Statuspage v2), and the CLI's error type names. They are pinned in `outage_evidence.py` from public knowledge; part B checks them against archived JSON and the pinned CLI before Stage 1. Building the record from a run's capture (the error, its request ID and time) is also part B's.

**A6.3 The cap:** at most 2 replacement blocks per Stage 1 schedule (`MAX_REPLACEMENTS`), one per original, never a replacement of a replacement. It is enforced by `add_block_replacement` (and so `replace-block`), `validate_stage1` (and so every block schedule and the native preflight), the log replay, and the resolver.

**A6.4 The infrastructure rate (the 10% rule):**
- **The denominator** is fixed: the original scheduled run slots, 28. More than 10% means 3 or more. **Corrected by A6.7 (finding 7):** this is a proposal pending the owner's decision, not an owner decision. The code applies the pre-registered rate (every attempt that started or was cancelled) and reports the fixed-28 rate apart. **Corrected by A6.8 (decision 1):** the owner decided "Fixed 28 (Recommended)": the fixed 28 governs, as the invalid-attempt burden, and the attempt-based rate is a diagnostic that decides nothing.
- **The numerator** counts every infrastructure-invalid run attempt, original or replacement, failed replacements included; a successful replacement never erases its original's count.
- **Resource constraints and interruptions count** (the conservative reading, consistent with D4, which counted usage limits as infrastructure). They are also reported apart, by class and arm (`infrastructure_invalid_by_class`).
- **Attempts cut by STOP, or kept from starting by it, stay outside**, as §2 and §3 rule 5 fix (see "Conflicts", below). **Corrected by A6.8 (decision 2):** attempts cut by STOP count, by class; only those a STOP kept from starting stay outside.
- New summary fields: `infrastructure_rate_denominator` and `infrastructure_invalid_by_class`. `attempts_started_or_cancelled` is still reported. **Corrected by A6.8:** the fields are `invalid_attempt_burden`, `invalid_attempt_burden_denominator` and `attempt_based_rate_diagnostic`; `infrastructure_rate_denominator` is gone.

**A6.5 The stop rule by bounds** (`stage1_record.stop_rule_bounds`): `observed_successes`, `missing_slots` (hard control slots not counted, for any reason), `min_possible` = observed and `max_possible` = observed + missing.
- **The decision** is `stop` when the minimum is at least 7, `continue` when the maximum is below 7, and `undecided` only when they straddle 7. It is never decided without the 8 slots, and nothing is imputed.
- The earlier fields (`successes`, `not_counted`, `decided`) are kept with the same values.
- `analysis-plan-phase3.3.json` pins neither the stop rule's semantics nor the 10% rule, so nothing protected changed.

**Conflicts with earlier texts, not resolved here (for the owner and the coordinator):**
1. `G3-GAP-CHECK.md` §6, decision 4 (protected), `STAGE0-SOLO.md` D4 ("the block is rerun once") and `STAGE0-PLAN.md` D4 ("at most one rerun per slot") still state the old rerun rule, as does §3 rule 2 of this record (a block that is infrastructure-invalid, cut by STOP or kept from starting by it may be replaced once). A6 follows the owner's new decision; those files and §3 were not edited. **Corrected by A6.8 (decision 3, "Amendment only"):** they stay unedited, and A6.8 names them, with their sections, as superseded for Stage 1.
2. §2 and §3 rule 5 keep blocks cut by STOP (the `stopped` launcher outcomes: auth, isolation, refused, unknown exit) outside the infrastructure rate. The conservative reading would count them. This text is pre-registered, so it was kept, and the question is left open. **Resolved by A6.8 (decision 2, "Count all, by class"):** they count.
3. §4 (v1) defined the rate over every attempt that started or was cancelled, original and replacement. `STAGE0-SOLO.md` D4 also says that "the >10% denominator (including cancelled runs)" is fixed in advance. A6.4 replaces the denominator with the fixed 28, by the coordinator's instruction. With up to 2 replacements it is stricter: 3 of 28 exceeds, where 3 of 31 did not. Whether this needs the owner's explicit word over D4 is left to the owner. **Corrected by A6.7:** until the owner decides, D4's denominator applies. **Corrected by A6.8 (decision 1):** the owner decided the fixed 28.

**Tests:** `live/test_stage1_a6.py`, 15 cases. They cover:
- the shared taxonomy;
- a STOP for every cancellation;
- the cool-down;
- every runner decision;
- the verifier, its 33 refusals and its command line;
- refusal of every ineligible closure in the log;
- eligibility in `replace-block`, the final states, the resolver and `analyze.py`;
- a cleared STOP granting nothing;
- the cap in all four places;
- the rate (2 of 28 within; exactly 3, and 4, exceeding; a failed replacement counted; classes by arm; a STOP cut outside; corrected by A6.8: a STOP cut now counts);
- the bounds for every split of 0 to 8 missing slots, and through the resolver.

They fail at `30b40ef`: the module does not import there (no `outage_evidence.py`); with that module supplied, 13 of 15 fail or error there, the two that pass being the verifier's own tests. The live suite has 423 tests.
- **Existing tests changed where A6 changes a rule:**
  - every cancellation in a log fixture gets its STOP and its clearing;
  - `service_outage` is now `external_outage`;
  - replacement fixtures use verified evidence (`a6_fixtures.py`, synthetic incidents);
  - a refused dispatch, a STOP cut and a usage limit are now refused as replacements;
  - the runner's decisions stop the stage;
  - the contract is v5.
- **Broken on purpose:** 53 A6 rules were broken one at a time, running `live/test_stage1_*.py`. 49 were caught on the first pass. Of the 4 survivors:
  - 2 were implied and are removed: the evidence's integer HTTP-status check (only the listed statuses pass) and the resolver's branch on the block state (a completed or stopped block has no outage cause);
  - 1 test was too weak: an impossible cool-down date that also sorts earlier. It now uses a later impossible date;
  - 1 is an equivalent mutant: the decision taken from the maximum instead of the minimum, which cannot differ once both agree.

  Then all 50 applicable non-equivalent rules were caught.
- **After that:**
  - the 10% limit loosened to 11% survived, because the rate test stepped from 2 to 4 attempts. An exact 3-of-28 case now catches it.
  - The earlier mutant list (163 rules, A5.10 to A5.12) was re-run against this code with `live/test_stage1_dispatch.py`. 125 rules apply and all are caught. Of the 38 that no longer apply, 31 did not apply before either. A6 rewrote the code of the other 7:
    - 4 are covered by A6 rules: replacing a completed block, the STOP before a sandbox failure, the closures under a STOP, and the broken record's cause;
    - 3 were ported to the new code and are caught: the gate's log check against the schedule, `analyze.py` reading the final states, and no explicit `not_started` STOP.
- **Totals:** in all, 57 A6 rules: 55 apply, 54 are caught and 1 is equivalent.
- **Bytecode caching off:** both lists were run again with it off, and gave the same counts. With caching on, a restore within the same second, to a file of the same size, can leave stale bytecode in place.

**A6.6 The part-B plan, updated** (adds to A5.9; text only):
1. **`completed` is logged last:** only after scoring, the results record's validation, the encrypted evidence's creation and verification, and a durable upload. Anything less ends as a cancellation with its STOP.
2. **The gate is the enforcement boundary:**
   - it runs in a job with no environment and `deployments: read` only;
   - it reconciles the previous Stage 1 run's GitHub metadata (run ID, latest attempt, job conclusions, deployment, the block log's terminal state, durable evidence) and refuses on any mismatch;
   - the `workflow_run` monitor on `main` only records interruptions, never executes artifacts, and has the least privilege;
   - the block log records the run ID, attempt, workflow SHA, job ID and deployment ID of each dispatch.
3. **`run_attempt == 1`** is checked in the gate, in the environment job's job-level `if`, and again in its first step.
4. **Concurrency:** `cancel-in-progress: false` and `queue: max`. The gate stays authoritative for order (A5.11).
5. **Blinding:** no agent stdout or stderr, transcript, code, scorer output, scores or token counts in the Actions log; only neutral heartbeat or status lines; no `tee` and no `set -x`.
6. **Checkpoints** (owner decision): encrypted, public-key checkpoints of the transcript every 1–2 minutes, the runner never holding the decryption key, and a per-run evidence inventory even when nothing survived.
7. **Deployment provenance:** each deployment tied to its approved workflow run, and an unexpected deployment refused. The final listing is read with `per_page=100`, all pages, verified complete and archived (A5.12), with the analysis-time verifier of every `not_started` entry's deployment. **Added by A6.7 (finding 5):** the gate compares the deployment's `created_at` with the time of the log's last entry.
8. **Subscription operating conditions:** no other Claude usage during Stage 1; a cool-down after a resource constraint (recorded in the clearing note); UTC timestamps throughout; token use per run, by arm.
9. **The operator's actions:**
   - **permitted:** dispatching the next block in order; logging the outcomes the job printed; recording a cool-down or a review in a `stop_cleared` note; archiving the outage evidence;
   - **prohibited:** dispatching out of order; re-running a workflow or a job; editing or dropping block log lines; replacing a block by hand; clearing a STOP without its review or cool-down; any other Claude usage during Stage 1.
10. **The adversarial rehearsal table:**
    - out-of-order dispatch;
    - cancels before and after the first response;
    - usage and rate limits;
    - a verified and an unverified outage;
    - a re-run of the whole workflow, of the failed jobs only, and of the gate alone;
    - simultaneous and pending dispatches;
    - a cancel before evidence packaging;
    - monitor failure;
    - missing calibration slots and the bounds;
    - a removed evidence artifact;
    - plus the reproductions of A5.11 and A5.12.
11. **The admin-trust residual:** the owner is the repository administrator, so no in-repo check can prevent a deliberate rewrite of the log, the evidence or the workflow. This is documented and accepted; the hashes (the log's head SHA-256, the evidence bundles, the final listing) are anchored publicly.

**A6.7 Fixes from the independent review of 977bf6e (2026-12-01)**

An independent breaker reviewed `a0b9564..977bf6e`. The orchestrator re-ran its key reproductions, and each showed the reported behaviour. Every fix below is a new commit, and each has a regression test in `live/test_stage1_a67.py` (23 tests). Each test class fails at `977bf6e`, with one exception, noted under finding 10. Where a case must show what `977bf6e` accepted, its raw incident times are whole seconds, so only the A6.7 rule refuses it.

**Finding 1, blocking: real status-page incidents were all refused.**
- **The defect:** the cited `started_utc` and `resolved_utc` are whole-second times, and they had to equal the raw `started_at` and `resolved_at` exactly. Real Statuspage times carry milliseconds: 49 of the last 50 Anthropic incidents, and 50 of 50 GitHub incidents, have a non-zero fraction (for example `2026-11-27T10:34:01.796Z` on status.claude.com). The fixtures used `.000Z`, which hid this.
- **The fix:** the raw times are floored to the whole second (`outage_evidence._status_time`); the cited value stays a whole second.
- **The fixtures** now give the raw times non-zero milliseconds (`.796Z`, `.312Z`).
- **Test:** `F1MillisecondsTests`. Fractions of `.000`, `.5`, `.796`, `.999` all floor to the cited second, and a cited second one later is refused.

**Finding 2, blocking: the outage evidence was not bound to the block attempt.**
- **The defects:**
  - (a) the window was never compared with the block log: a block run on 2026-12-20 was accepted with a window and an incident of 2026-12-01;
  - (b) the error had to lie inside the window, not inside the incident;
  - (c) the cited run's own record was never read: the resolver accepted a replacement whose cited run was a clean, valid, fully correct run;
  - (d) a null `run_id` was accepted for a block that started;
  - (e) CLI-sourced evidence was accepted for a block that never started.
- **The fix:**
  - **The attempt:** `schedule.block_attempt(log, block)` gives the block attempt as the log records it: its state, its cause, and its interval. A block that started runs from its `started` entry to its closing entry. A block logged `not_started` runs from the entry before (the moment it became due) to its `not_started` entry.
  - **The verifier** now takes that attempt, `outage_evidence.verify(record, block, attempt)`, and adds four rules:
    - the window must equal the attempt's interval exactly;
    - the error must lie inside the incident as well as inside the window;
    - a block that never started has `run_id` null and a GitHub source;
    - a block that started names the run whose error is cited.

    The `verify` command now takes `--block-log`, not `--cause`.
  - **The cited run's own record:**
    - a CLI-sourced record cites a run recorded with the provider error that `run_status.py` writes when a session ends on one (`stage1_record.run_cause`: infrastructure, `provider_error`; in `analyze.py`, `stage1_infrastructure_cause`);
    - a GitHub record that names a run cites an infrastructure-invalid run, never a clean or valid one. A run with no record counts, since the runner may have been lost.
  - **The transcript, where it exists:** a CLI-sourced record must agree with the cited run's transcript, whose `classify_session` is `external_outage` (`stage1_dispatch.evidence_transcript_problem`). `merge` checks this on the per-block stores, and also verifies every replacement against the log; it takes `--outage-evidence`.
  - **The resolver** takes `--block-log`. It is required for a Stage 1 schedule, and a named log that is missing is refused. A schedule with a replacement block is never resolved without the log. The `--blocks` events must be exactly the log's (`stage1_dispatch.block_events`), and every replacement is verified against the log (`schedule.final_block_states`).
- **Which caller enforces which binding:**

  | Caller | The attempt in the log (window, state, source, run named) | The cited run is the block's | The cited run's own record | Its transcript |
  |---|---|---|---|---|
  | `schedule.py replace-block` (`replace_block_verified`) | yes | yes | no | no |
  | the gate (`check_dispatch`, `verify_replacements`) | yes | yes | no | no |
  | `block-events`, `final_block_states` | yes | yes | no | no |
  | `merge` | yes | yes | no | yes (a CLI source) |
  | the resolver, with `--block-log` | yes | yes | yes (results record) | no |
  | `analyze.py` | yes | yes | yes (`run-status.json`) | no |
  | `outage_evidence.py verify` | yes | no | no | no |

- **What stays for part B:**
  - building the record from a run's capture (the error type, HTTP status, request ID and time, from the transcript and the CLI's own error);
  - archiving the incident JSON as fetched;
  - calling `evidence_transcript_problem` when the record is built, before `replace-block`;
  - checking the pinned names (status-page components, URLs, the JSON shape, the CLI's error types) against archived pages and the pinned CLI (A6.2, "Not verified").
- **Test:** `F2BindingTests` (a to e: each of the reviewer's cases, plus a window one minute off at either end) and `F2TranscriptTests` (a clean end, a rate limit, a timeout and a missing transcript are refused at `merge`; so is a replacement without evidence).

**Finding 3, blocking: a closing entry under a STOP was not tied to the STOP's cause.**
- **The defect:**
  - `stop operator`, then `cancelled B01 usage_limit`, then `stop_cleared "reviewed"` was accepted, so the cool-down was bypassed;
  - `stop usage_limit`, then `cancelled B01 external_outage` was accepted, so a limit was relabelled as replaceable;
  - three paired usage-limit blocks logged `stopped` under the same STOPs gave 0 of 28 and the limit not exceeded, where `cancelled` gave 6 of 28, exceeded. So the 10% rule could be evaded.
- **The fix:**
  - a `cancelled` entry needs the STOP in force to have its own cause (the STOP logged after the block started);
  - `stopped` is accepted only under a launcher or operator STOP (`schedule.LAUNCHER_STOP_CAUSES`: `isolation_failure`, `auth_blocked`, `launcher_refused`, `launcher_error`, `operator`), never under an A6 block cause.
  - `after_run` already matched this: every decision cancels with its STOP's own cause, or stops under a launcher cause. The test of every runner decision checks this.
- **Test:** `F3StopCauseTests`; and `test_f2_under_a_stop_an_open_block_closes_only_as_stopped` (in `test_stage1_dispatch.py`), which asserted that the mismatch was allowed, now checks every STOP cause against every closing.

**Finding 4, should-fix: a `not_started` entry never stopped the stage.**
- **The defect:** `not_started B01 <cause>`, then `started B02`, was accepted with no STOP, for every A6 cause.
- **The fix:**
  - the next entry after a `not_started` entry must be the `stop` with the same cause, which is consistent with A5.12 (no `not_started` while a STOP holds);
  - a log that ends right after the `not_started` entry leaves the block unresolved: the gate refuses the next dispatch until the STOP line is there, `final_block_states` refuses to read the stage, and `next` holds every unstarted block.
- **Test:** `F4NotStartedStopTests`.

**Finding 5, should-fix: the cool-down was not enforced, and log times could go back.**
- **The fix:**
  - the entries' times never go back;
  - a resource STOP's cool-down ends strictly after the STOP's time;
  - its `stop_cleared` entry is logged no earlier than the cool-down's end. With times that never go back, no block starts inside the cool-down either.
- **Part B note (adds to A5.9 and A6.6):** the gate compares the deployment's `created_at` with the time of the log's last entry, and refuses a deployment created before it (for example, during a cool-down).
- **Test:** `F5TimeTests` (a backdated STOP, a cool-down ending at the STOP, a clearing inside the cool-down, a time that goes back).

**Finding 6, should-fix: an api_retry `timeout` was classed as an external outage.** It is now `unknown_error`, an interruption that is never replaced (`stage1_dispatch.UNKNOWN_ERRORS`). `outage_evidence.OUTAGE_ERROR_TYPES` never listed it. **Test:** `F6TimeoutTests`.

**Finding 7, should-fix: the fixed denominator of 28 is not an owner decision.** **Corrected by A6.8 (decision 1):** the owner has since decided "Fixed 28 (Recommended)"; the fixed 28 governs, as the invalid-attempt burden, and the attempt-based rate is a diagnostic.
- **Corrected:** it came from GPT's brainstorm and the coordinator's instruction, not from an owner answer, and A6.4 presented it as settled. **A6.4's fixed denominator of 28 is a proposal, pending the owner's decision.**
- **What the code applies:** the pre-registered rate (§4 v1; `STAGE0-SOLO.md` D4): infrastructure-invalid attempts over every attempt that started or was cancelled, originals and replacements. `infrastructure_limit_exceeded` and `infrastructure_rate_denominator` use it.
- **The proposal is reported apart:** `infrastructure_rate_fixed_denominator_pending_owner_decision` gives `status`, `denominator` (28), `infrastructure_invalid_rate` and `infrastructure_limit_exceeded`, and is never applied. The `stage1_record.py` docstring no longer lists it among the owner decisions.
- **The cap and the rate together:**
  - one paired-block outage already makes 2 invalid attempts;
  - two verified paired-block outages with clean replacements exceed the limit under either denominator (4 of 32 pre-registered; 4 of 28 fixed);
  - a paired and a calibration outage give 3 of 31 (within) or 3 of 28 (exceeded), so the two rules can disagree.

  So the cap of 2 can be used without invalidating the stage only for single-run calibration blocks, or for one paired block.
- **Test:** `F7RateTests`.

**Finding 8, nit: a sandbox failure cut by STOP was reported as `run_level`.** `infrastructure_invalid_by_class` now takes a sandbox failure first: the attempt's own flag, then the block rule's trigger for its sibling. In a block cancelled for another cause, the run with the sandbox failure is classed by it. **Test:** `F8ClassTests`.

**Finding 9, nit: a malformed field could crash the verifier.**
- **The defect:** an unhashable `source` raised `TypeError`, and the command exited 1 with a traceback. A float `schema_version` (1.0) and a float `http_status` (529.0) were accepted.
- **The fix:**
  - every field the verifier uses is type-checked before use; a boolean, a float or a list is never an integer or a string;
  - the page URL and the incident ID must be text;
  - the raw JSON, and the evidence file read by the command, may not repeat a key (`object_pairs_hook`): a repeated key is refused, never read the last-wins way;
  - the command keeps its contract: 0 eligible, 1 not, 2 unreadable.
- **Test:** `F9TypeTests`.

**Finding 10, nit: weak tests.**
- **New tests:** an error before the window's start (but inside the incident), raw times without a time zone, and the `classify` command's help. Its help, and the module's, now name the A6 causes, not "service outage".
- **Exception to "fails at 977bf6e":** the time-zone refusal and the error-before-window refusal were already enforced at `977bf6e`, only untested. Their tests cannot show a defect there. The first does pass at `977bf6e`; the second fails there only through the verifier's changed signature.
- **Test:** `F10WeakTestTests`.

**The suggested hardening:**
- **Implemented:**
  - duplicate keys are refused (finding 9);
  - a transcript with a malformed line classifies as `unknown_error` and counts as a CLI error, never as a clean end or an outage (`classify_session`, `terminal_cli_error`; a killed session's truncated last line is still dropped, not counted; `AlsoTests`);
  - the `--blocks` events are bound to the log in the resolver (finding 2).
- **Which callers read the block states from the log itself:** `block-events` (which writes `--blocks`), `final_block_states` (and so `analyze.py`), the gate, `merge`, and the resolver with `--block-log`, which refuses `--blocks` events that differ from the log's. The resolver alone still accepts `--blocks` without a log, and only for a schedule that is not a Stage 1 schedule (the synthetic test schedules).

**Test changes elsewhere, where a rule changed:**
- log fixtures give each entry its own increasing time, follow every `not_started` with its STOP, and clear a resource STOP at its cool-down's end;
- evidence fixtures are bound to their attempt (`a6_fixtures.for_attempt`);
- every cited run has the provider error in its record and an outage in its transcript;
- the resolver tests that used a synthetic replacement now use a real Stage 1 schedule with its log (`test_stage1_record.Stage1RecordTests.replaced_stage`);
- `test_f2_under_a_stop_an_open_block_closes_only_as_stopped` checks finding 3 in full.

The live suite has 446 tests.

**Removed as implied by the broken-on-purpose pass:** these checks never decided anything that a later check did not also decide:
- the attempt-state check (only a `cancelled` or `not_started` entry takes `external_outage`);
- the string checks on the block parameter, the error type, the provider and the component (each one's membership test refuses a non-string);
- the `== state` condition in `block_attempt` (a block closes once).

**Broken on purpose (`PYTHONDONTWRITEBYTECODE=1`, the whole live suite):** 63 rules in all. The first pass broke 58, one at a time, and caught 39. Of the 19 survivors:
- 6 were implied and are removed (listed above);
- 13 got a test: a not_started block's evidence, both ways; a window off at its start, and at its end; a page URL and an incident ID that are not text; a repeated key in the evidence file; a GitHub record citing a clean run, in the resolver and in `analyze.py`; a not_started attempt's start; the two denominators disagreeing; a named block log that is missing; a sandbox failure in a block cancelled for another cause.

Then all 51 applicable rules were caught, and so were the 5 rules added after: the attempt-cause check in its new form, and `merge`'s four checks. That makes 56 of 56.

**Not done, or open:**
- the earlier mutant lists were only partly re-run: the scratchpad directory that held them was deleted during this round, and only part could be recovered from the session (the A6 list (57 rules) and 126 of the 163 earlier rules were recovered, and A6.8 re-runs them);
- `CONTRACT` stays "STAGE1-RECORD.md v5", since A6 has not been merged and no record exists;
- the residual of A6.6 item 11 (the administrator can rewrite the log) is unchanged.

**A6.8 Owner decisions of 2026-12-01 (evening): the 10% rule, STOP-cut blocks, superseded texts, automatic replacement**

**How they were decided:** the owner had GPT and Grok review a brief, then answered four questions through the question tool. The answers are verbatim below. No Stage 1 run exists, so no outcome is known.

**Decision 1, the denominator: "Fixed 28 (Recommended)".**
- **What it changes:** it reverses A6.7's interim choice (finding 7). Until the owner decided, the pre-registered rate applied; now the fixed denominator of 28 original run slots governs `infrastructure_limit_exceeded`. §12 A6.4 is now cited as this owner decision.
- **The governing figure is the invalid-attempt burden**, never called a rate or a probability:
  - **numerator:** every infrastructure-invalid attempt, original or replacement, cancelled included, and every run of a block a STOP cut while it ran (decision 2). A successful replacement never removes its original's count;
  - **denominator:** fixed, the 28 original scheduled run slots;
  - **limit:** more than 10%, so 3 or more exceeds;
  - it can exceed 100% in principle (every slot and two replacements failing gives 32 of 28).
- **Interim and final:** an interim burden below the limit does not guarantee that the final one passes. The numerator only grows and the denominator is fixed, so only crossing the limit is irreversible.
- **The attempt-based rate of §4 v1 is kept as a diagnostic that decides nothing:** `attempt_based_rate_diagnostic` = {`decides_nothing`: true, `invalid_attempts`, `attempts_started_or_cancelled`, `rate`}. It counts invalid attempts over every attempt that started or was cancelled, originals and replacements, with STOP-cut runs outside, as v1 had them.
- **New fields** (`stage1_record.summarize`): `invalid_attempt_burden`, `invalid_attempt_burden_denominator` (28) and `infrastructure_invalid_attempts` (the burden's numerator, also by arm). The fields `infrastructure_invalid_rate`, `infrastructure_rate_denominator` and A6.7's `infrastructure_rate_fixed_denominator_pending_owner_decision` are gone.
- **Docstrings:** the `stage1_record.py` docstring cites the fixed 28 as this owner decision.

**Decision 2, STOP-cut blocks: "Count all, by class (Recommended)".**
- **What it amends:** §2 and §3 rule 5. Every block a STOP cut while it ran (`stopped`) counts in the burden's numerator: every run of that block attempt, exactly as a cancelled block counts.
- **The class**, by the cause of the STOP that cut it:
  - `launcher_infrastructure`: `isolation_failure`, `auth_blocked`, `launcher_refused`, and `launcher_error` (an unexpected exit, or a STOP file);
  - `operator`: `operator`;
  - `unknown`: any cause not recognised, which still counts and is never dropped.
- **Reason:** an operator cancel already counts under A6, so an operator STOP must count too, or it becomes a way around the rule.
- **Blocks a STOP kept from starting** (never started, `not_run`) stay outside, since no attempt exists. They remain missing slots for the stop rule by bounds.
- **STOP-cut blocks are still never replaced:** no verdict is ever due for them (decision 4).
- **Code:**
  - the block log records which STOP cut each block (`stop_cut`);
  - the block events carry it as `stop_cause`, from one shared function, `schedule.block_events_from_log`, which both `block-events` and the resolver's `--block-log` read;
  - each STOP-cut attempt carries its `stop_cause`;
  - `infrastructure_invalid_by_class` and the by-arm `infrastructure_invalid_attempts` count the same attempts as the burden.

**Decision 3, superseded texts: "Amendment only (Recommended)".**

These texts stay byte-for-byte unedited. Wherever they conflict with A6 (as amended by A6.7 and A6.8), they are superseded for Stage 1:
- `STAGE0-SOLO.md` §1, row D4: "the **block** is rerun once" (A6 and decision 4), and "the >10% denominator (including cancelled runs)" (decision 1);
- `STAGE0-PLAN.md` §2, row D4: "at most one rerun per slot";
- `G3-GAP-CHECK.md` §6, decision 4 (owner decision 4 of 2026-11-30): "The rerun rule of `STAGE1-RECORD.md` is ratified as written";
- this record's §3 rule 2 (the replacement of a block that is infrastructure-invalid, cut by STOP or kept from starting);
- under decision 2: this record's §2 (the `stopped` row, "outside the infrastructure rate") and §3 rule 5 (cut and kept-from-starting blocks "kept out of the infrastructure rate"; a block kept from starting still is);
- under decision 1: this record's §4 (v1), the infrastructure-invalid rate, which is now only the diagnostic.

`FREEZE-RECORD.md` is not edited; the orchestrator tracks "the freeze record lists every amendment" as a pre-freeze item.

**Decision 4, who replaces: "Automatic (Recommended)". Nobody chooses whether an eligible block is replaced.**
- **The verdict:** every block closed by `external_outage` (`cancelled` or `not_started`) gets a replacement verdict in the block log before the next dispatch. The verdict is either:
  - `replaced <block>`: its evidence verifies and the stage has fewer than 2 replacements;
  - or the new entry `not_replaced <block>`, whose cause is a reason code: `not_eligible` (the evidence record fails the verifier, or there is none) or `cap_reached` (the evidence verifies, and the stage has its 2).
- **The entry's shape:** the shape of every log line. `event` is `not_replaced`, `block` is the block, `cause` is the reason code, and `note` is optional.
- **"No matching incident"** is represented by the absence of an outage evidence record for the block. Absence only ever gives `not_eligible`, never `replaced`.
- **The log replay** (`schedule._replay`) enforces the structure:
  - no `started` or `not_started` entry while a verdict is due;
  - a verdict only for the block whose verdict is due, and only once;
  - `cap_reached` only once the stage has its 2;
  - `replaced` only under the cap;
  - a replacement block is never `replaced`.

  At most one block's verdict is due at a time, so the verdicts follow the blocks' closing order: an earlier eligible block cannot be skipped in favour of a later one.
- **The verdict is recomputed** from the evidence and the log (`schedule.check_replacement_verdicts`, with `eligibility_problem`), in the log's order. A log whose verdict disagrees is refused, either way: an eligible block under the cap logged as not replaced, or an ineligible block logged as replaced, or the wrong reason code.
- **Where it is enforced:**
  - the gate (`check_dispatch`): a due verdict refuses the next dispatch; the verdicts are recomputed with the committed evidence;
  - `final_block_states` (and so `block-events`, the resolver's `--block-log`, `analyze.py`): a due verdict means the stage is not finished; the verdicts are recomputed;
  - `merge`: the verdicts are recomputed.

  The resolver now reads the log and its verdicts before it resolves any block.
- **After a `replaced` verdict:** `replace-block` extends the schedule and the owner approves it before the next dispatch, since the gate requires the log's replacements to equal the approved schedule's. Every later dispatch is cut from the extended schedule.
- **Unchanged:** the placement and order of replacement blocks (after every original block, in their originals' order).
- **A limit, stated:** withholding an eligible block's evidence can only give `not_replaced`, never a replacement. Part B closes this by making the evidence automatic and archived.
- **Part B plan (text only; adds to A6.6):**
  - the evidence record is built automatically from every outage-closed block's capture, together with an automatic status-page fetch whose raw JSON is archived, matched or not;
  - the verdict is computed and logged by the same automation;
  - the operator never assembles evidence, or logs a verdict, by hand;
  - an analysis-time check confirms that the archive holds a fetch for every outage-closed block.

**Tests:** `live/test_stage1_a68.py`, 13 tests:
- the burden (3 of 28 exceeds where the attempt-based rate does not; the diagnostic never decides; the burden can exceed 1; the docstring cites the decisions);
- STOP-cut blocks (each launcher cause and `operator` by class and arm; an unrecognised cause as `unknown`; blocks a STOP kept from starting stay outside and stay missing; a STOP-cut block never gets a verdict);
- the verdicts (due before the next dispatch, for a cancelled and a not-started block; only the due block, once; `cap_reached`; every reader recomputes the verdict, both ways; a replacement block is never replaced).

Every test fails at `d0c8dc0` (the A6.7 head). `d0c8dc0` also refused the structural cases of `not_replaced`, as an unknown event; for those, the test that fails there is their positive control, a verdict followed by the next dispatch. The live suite has 458 tests.

**Existing tests changed where a rule changed:**
- every log fixture logs each outage-closed block's verdict right after its STOP;
- the per-block store fixture cuts every dispatch after the replaced block from the extended schedule;
- the rate tests use the burden;
- the STOP-cut tests count the cut block (as `unknown` where no STOP cause is given);
- A6.7's rate tests (`F7RateTests`) now check the owner's decision.

**Broken on purpose (`PYTHONDONTWRITEBYTECODE=1`, the whole live suite):** 26 A6.8 rules: the verdict's structure, its recomputation, the STOP-cut record and class, and the burden. 25 were caught. The survivor, the reason codes a `not_replaced` entry accepts, got a test and is now caught: 26 of 26.

**Earlier mutant lists, re-run:** the scratchpad directory that held the mutant lists was deleted during this round. The A6 list (57 rules) and 126 of the 163 earlier rules were recovered from the session and re-run against this head.
- **The A6 list:**
  - 26 caught; 1 equivalent (the bounds decision read from the maximum);
  - 30 no longer apply, because A6.7 and A6.8 rewrote their code. 15 of those were ported to the new code: 13 were caught at once, and 2 after a new test (an evidence record of another kind; an impossible cool-down end, cleared at a later date). The other 15 are covered by rules of the A6.7 and A6.8 lists, or were removed earlier as implied.
- **The earlier list,** run with `test_stage1_dispatch.py` as before: 94 caught, and 30 no longer apply (their code was removed or rewritten in earlier rounds). 2 survived that file alone:
  - the `replaced` note rule. Its test's line came right after a `not_started` entry, so A6.7's STOP rule refused it first. The test now reaches the note rule;
  - a replacement replaced, which `test_stage1_a68.py` catches.

  With the whole live suite, both are caught.
- **Not re-run:** the 37 earlier rules that could not be recovered (the A5.11 and A5.12 additions).

**"Corrected by A6.8" notes** are added in §12 where A6 or A6.7 said otherwise.

**A6.9 Fixes from the reviews of 6932857, and the owner's decision on status-page provenance (2026-12-02)**

**How they were found:** an independent breaker reviewed `6932857` (findings B1 to B8) and GPT reviewed the same head (findings G2 to G8). The orchestrator reproduced every B item. Each fix below is its own commit, with a regression test in `live/test_stage1_a69.py` (44 tests in 23 classes). Every test class fails or errors at `6932857`; where it errors, the fixtures or functions it uses do not exist there (for example the cited-run claim, the dispatch record or the deployment listing). No Stage 1 run exists, so no outcome is known. The orchestrator's check of `ad9883c` (this amendment's first version) found one more disagreement between readers, fixed under B3 (b) below.

**The owner's decision on G2, verbatim (2026-12-01).** Question: "How should the evidence prove the incident really came from the official status page?" Answer: "Signed fetch + public re-check (Recommended)". The option read: "Part B's gated job downloads the incident itself, saves the exact response, and GitHub signs an attestation tying the file to that job run. The signed copy decides. Anyone can also re-download the incident by its ID from the official page later; any difference is reported in the record." The question also said: "Whichever you choose, the code will refuse evidence without this proof until part B exists, so no block can be replaced before then."

**Contract and schemas:** `CONTRACT = "STAGE1-RECORD.md v6"` (G8: A6.8 removed `infrastructure_invalid_rate` and `infrastructure_rate_denominator` and renamed the rate as the burden). The record's schema stays `aqd-phase-3.3-stage1-record-v2`. The outage evidence record is schema 2, with three new keys: `cited_run`, `dispatch` and `provenance`. The resolver's attempts (from `stage1_inputs.py`) gain `capture` and `runner_decision`. A native `run-status.json` gains `session_started_utc` and `session_ended_utc` (the Phase 3.2 record is unchanged, byte for byte).

**B1 / G4, blocking: one eligibility computation everywhere.**
- **The defect:** the gate, `replace-block`, `final_block_states` and `merge` decided eligibility without the cited run's record; the resolver and `analyze.py` also required the record to show the provider error; only `merge` read the transcript. A run the 2700 s timeout killed while the CLI was still retrying overloads deadlocked the stage: `classify_session` said `external_outage`, the record said `run_invalid`, the gate demanded `replaced` and the resolver refused it (breaker r1). CLI evidence citing a clean run was accepted by `replace-block`. `analyze.py` could accept a replacement whose transcript was missing or clean (G4).
- **The session's end:** `classify_session` (moved to `outage_evidence.py`, so `analyze.py` can use it; `stage1_dispatch` keeps the names) gives `timeout` for a session with no result event that was still retrying: a timeout is never replaced. Any usage-limit or rate-limit retry after the last turn makes the session a resource constraint, whatever came last. `after_run` gives `external_outage` only when the run's own record shows the provider error (`stage1_record.run_cause`), else `unknown_error`. So the runner, the record and the eligibility check classify one run the same way.
- **The claim:** an evidence record carries what it claims about its cited run, `cited_run`, exactly as `outage_evidence.capture_facts` computes it from the run's capture: the SHA-256 of its `run-status.json` and its transcript, its recorded cause (`recorded_cause`, the function `analyze.stage1_infrastructure_cause` now shares), how its session ended (`classify_session`) and its session's own start and end (written on the runner). The verifier, which every reader calls through `schedule.eligibility_problem`, decides from the claim. For a CLI source the claim must show the provider error, a session that ended on an outage-type error, both digests, and the error inside the run's own session times.
- **Where the capture is read, the claim must equal it, or the stage is refused** (`outage_evidence.claim_problem`): `merge` (the per-block stores), `analyze.py` (the captures), and the resolver (the `capture` facts `stage1_inputs.py` now records for every attempt, which must also agree with the run's results entry). The gate and `replace-block` cannot see the capture, so a false claim can pass them; it can only make the stage refuse at analysis, never change which blocks are replaced.
- **Tests:** `B1SessionEndTests`; `B1OneEligibilityTests` (the honest timeout case resolves the same way in the gate, `final_block_states`, the resolver and `analyze.py`; clean-run evidence; `analyze.py` and the transcript); `ClaimRuleTests` (each rule of the claim; the capture facts; the resolver without them); `ClaimMergeTests`.

**B2 / G3, blocking: GitHub-sourced evidence bound to a GitHub-caused failure, and to times the operator does not write.**
- **A cited run with no record** is a runner loss, never eligible (the claim's `recorded_cause` `no_record`).
- **A block that started:** no field the harness records today shows a GitHub-caused failure of a run (`run-status.json`, `export-checks.json`, `driver-result.json` and the transcript describe the session and the launcher, and a run GitHub cut leaves no record at all). So GitHub-sourced evidence for a block that started is refused until part B defines the field (`outage_evidence.GITHUB_RUN_FAILURE_FIELD`, `github_failure`; part-B requirement below).
- **A block that never started** needs its dispatch's own GitHub record, `dispatch`: `environment` (`aqd-stage1-<block>`), `deployment_id`, `workflow_run_id`, `run_attempt` (1), `created_utc` (the deployment's `created_at`), `completed_utc`, `failure_type` and `failure_utc`. The cited error is that failure, inside `[created_utc, completed_utc]`, and the dispatch was created after the block became due. Every reader of the final log compares the deployment it names with the archived listing (B5): its ID and `created_at`, GitHub's own time.
- **The window:** the error must lie inside the run's own session times (a started block) or the dispatch's own times (a block that never started), as well as inside the log's interval and the incident. In breaker r3, a runner loss logged two days late is refused as a runner loss, and a never-started block logged two days late is refused without a dispatch record, and with the true one (the error is not its failure).
- **Tests:** `B2GitHubBindingTests`; `DispatchRecordRuleTests`; `B5DeploymentListingTests` (the dispatch record against the listing).

**B3 (a), should-fix: a missing evidence record is a refusal.** `check_replacement_verdicts` refuses a block closed by `external_outage` that has no evidence record ("evidence missing"); only a record that fails verification gives `not_eligible`. "No matching incident" is now a record whose `incident` (and `provenance`) is null. Breaker r2 (a), withholding B01's record to move the cap to B02 and B03, is refused by every reader. **Test:** `B3aEvidenceMissingTests`.

**B3 (b), should-fix: the closing entry is recomputed from the captures.**
- **The defect:** a block whose run ended on an outage could be logged `stop operator` + `stopped`, so no verdict was ever due (breaker r2 b).
- **The fix:** `stage1_dispatch.closing_problem`, applied by `merge`, `stage1_inputs.py` (each per-block store) and `analyze.py` (which loads it from the Phase 3.3 tools, and refuses a Stage 1 analysis if it cannot). It recomputes each closed block's runner decision from its runs' captures, in run order, with `after_run`'s own function for an exit of 0 or 1 (`run_decision`, now separate):
  - a session the capture shows ended on an outage (with the provider error in its record), a usage limit or a rate limit decides exactly: the block is `cancelled` with that cause, never `stopped` or `completed`; and no other closing takes such a cause;
  - every run captured and continuing: `completed`, or an interruption logged after the runs (`cancelled` with an interruption cause, or `stopped`);
  - otherwise (no capture, a launcher stop, an interruption, a sandbox failure): never `completed`;
  - no run has a capture after the run at which the runner closed the block.
- **Two runner changes make the decision a function of the capture:** a session's own outage or limit now decides before a STOP file (before, a STOP file gave `stopped`), and `run_decision` reads `export-checks.json`'s `sandbox_failures` (the launcher exits 22 on exactly this, so the recomputed decision is the one `after_run` gave on that exit).
- **Tests:** `B3bClosingTests`, `B3bMergeTests`, `ClosingRuleTests`.
- **Every Stage 1 store (the review of `ad9883c`, the shape of G4):** the recompute ran only in `merge`, `analyze.py` and the per-block branch of `stage1_inputs.py`. A whole-stage store (`merge`'s output, or one built by hand) was read "exactly as before", and `stage1_record.py` never recomputed a closing, so on the same store and log `stage1_inputs.py` and `stage1_record.py` accepted what `analyze.py` refused: breaker r1's older log and r2 (b)'s relabel each gave a Stage 1 record (exit 0) at `ad9883c`.
  - **The fix:** `stage1_inputs.py` records, for every attempt of every store, the runner decision recomputed from the run's capture (`runner_decision`: `stage1_dispatch.capture_decision`), and the resolver applies the one rule to them (`stage1_record.closing_rule`, moved there from `stage1_dispatch`, whose `closing_problem` now applies it to capture directories). A run with no attempt reads as a run without a capture, as `analyze.py` reads a missing capture directory; an attempt without a well-formed decision is refused. The Stage 1 record is never written without this check.
  - **The audit:** every other check `merge` or `analyze.py` applies reaches the Stage 1 record for every kind of store: the verdict recompute, a verdict still due, a block still open and the listing (through `final_block_states`, with which the resolver reads the log); the claim against the capture (the `capture` facts `stage1_inputs.py` records for every attempt, refused when absent); a recorded run in a block that never started; and the one evidence reader. The one further gap of the same shape was the resolver's library call without the log (B4 below).
  - **Test:** `WholeStageClosingTests` (both cases, in-process and on the two command lines; the runner's own closings still resolve; attempts without the decision; a withheld capture, refused by the record as by `analyze.py`).

**B4, should-fix: `analyze.py` refuses a Stage 1 schedule without its block log** (as `stage1_record.py` does). Breaker r4: without the log, B07 (cancelled for a usage limit) gave "COMPLETE: 28 valid", exit 0; now exit 3. After the review of `ad9883c`, the resolver's library call refuses a Stage 1 schedule without its log too (its command line already did): every check of the log needs it. **Tests:** `B4AnalyzeNeedsTheLogTests`; `WholeStageClosingTests` (the library call).

**B5, should-fix: the archived deployment listing is a required Stage 1 input.** `schedule.check_deployments`, run by `final_block_states` (so `block-events`, the resolver, `analyze.py` and `merge`, which now reads the stage through `final_block_states`), refuses: a listing that is missing; an `aqd-stage1-*` deployment of a block the log never started or logged `not_started`; a block of the log whose environment does not hold exactly one deployment; and a `not_started` block whose dispatch record names another deployment. The listing has the shape `check_dispatch` takes; the command lines take `--deployments` (`block-events`, `merge`, `stage1_record.py`, `analyze.py`). Breaker r5: the log without B16 (burden 1 of 28 instead of 3) is refused. A6.6 item 7 planned only the converse check; both directions now run. **Tests:** `B5DeploymentListingTests`, `ListingMergeTests`.

**B6, nit: one reader for outage evidence.** `outage_evidence.load`/`loads` reads every evidence file (`verify`, `replace-block`, the gate, `block-events`, `merge`, the resolver, `analyze.py`) and every raw incident JSON. It refuses a repeated key, an integer of more than 32 digits, NaN or Infinity, and nesting too deep, as `EvidenceUnreadable` (the command's exit 2), never as a parser error or a traceback (breaker r6). **Tests:** `B6OneEvidenceReaderTests`; the 32-digit limit in `DispatchRecordRuleTests`.

**B7, nit: a test gap.** `B7StopCutClassTests`: a block cut by one STOP (cleared) keeps that STOP's class when the stage ends under another. It catches the breaker's mutant (`stop_cut_from_final_stop`), which survived all 458 tests at `6932857`. As a test of existing behaviour it shows no defect at `6932857`; it errors there only on the listing argument.

**B8, nit: stale text.** The `schedule.py` docstring no longer says `replace-block` leaves eligibility to the resolver; the `analyze.py` docstring and comment and the `stage1_record.py` docstring no longer say a block cut by STOP, or "infrastructure-invalid or stopped", may be replaced. **Test:** `B8StaleTextTests`.

**G5: `merge` refuses a log whose replacement verdict is still due.** Since B5 it reads the stage through `final_block_states`, which refuses it too. **Test:** `G5MergeVerdictDueTests`.

**G6: a STOP-cut block with a sandbox failure keeps its STOP's class.** Both runs count under the class of the STOP that cut it; the sandbox failure stays a separate diagnostic (the attempt's `sandbox_failure`, the summary's `sandbox_failures`, decision 7's STOP). **Test:** `G6StopCutSandboxTests`.

**G8: the contract is v6.** **Test:** `G8ContractTests`.

**The breaker's note, confirmed and fixed:** an invalid run with both the scope reason and a provider error (or a launcher stop) was unattributed (`scope_violation_with_other_reasons`), so it neither cancelled its block nor counted in the burden. A provider error or a launcher stop is now infrastructure whatever reason sits beside it, in `stage1_record.run_cause`, `analyze.stage1_infrastructure_cause` and `outage_evidence.recorded_cause`. Any other mix with the scope reason stays unattributed. **Test:** `ScopeWithProviderErrorTests`.

**G2, blocking (owner decision above): the incident JSON needs a signed fetch.**
- **The defect:** the verifier treated an operator-supplied JSON string as an official status-page response; `page.url` was a string inside it. GPT's fabricated incident, with a matching run error and window, was accepted.
- **The fix:** the record needs `provenance` {`request_url`, `fetched_utc`, `response_sha256`, `attestation` {`bundle_sha256`, `workflow_run_id`, `workflow_path`, `workflow_commit`}}. `page.url` is no longer read. Checked offline:
  - the request URL is `https://<host>/api/v2/incidents/<incident_id>.json`, the host on the provider's explicit allow-list (`outage_evidence.STATUS_HOSTS`: status.anthropic.com and status.claude.com; www.githubstatus.com), naming the cited incident, with no port, user, query or fragment;
  - `response_sha256` is the SHA-256 of the raw JSON the record carries;
  - the fetch time is no earlier than the block attempt's close and no later than its verdict entry (`schedule.block_attempt` now gives `verdict_utc`);
  - the attestation names a SHA-256 bundle digest, a positive workflow run ID, a `.github/workflows/*.yml` path and a 40-hex commit.
- **The attestation fails closed.** Part A cannot verify a GitHub artifact attestation offline. `outage_evidence.attestation_problem` is where part B's verification plugs in; until then every attestation is unverified, so every evidence record is not eligible. A block closed by an external outage still gets its computed verdict, and it is `not_replaced not_eligible`, with the reason "the incident's attestation is unverified", in the gate, `final_block_states`, `merge`, the resolver and `analyze.py`. **No block can be replaced before part B.**
- **The test-only hook:** `outage_evidence._ATTESTATION_VERIFIER`, `None` in the module. Only `live/a6_fixtures.py` sets it, on import, to a verifier that accepts exactly one synthetic bundle digest (`a6_fixtures.ATTESTATION_BUNDLE`), so the eligibility and cap tests keep their meaning; any other bundle stays unverified there too. It cannot be reached outside the tests: no production module imports `a6_fixtures`, none but `outage_evidence.py` names the hook, `outage_evidence.py` reads no environment variable, no command takes a flag for it, and every command runs in its own process, without the fixtures. `G2ProvenanceTests.test_the_hook_is_unreachable_outside_the_tests` pins all of this, and runs `schedule.py replace-block` on a record the hook accepts in-process: the command refuses it, "attestation is unverified".
- **Tests:** `G2ProvenanceTests` (GPT's fabricated incident; no provenance; a digest mismatch; a wrong host; a path naming another incident; each other offline check; an otherwise perfect record with an unverified attestation, not eligible with that reason everywhere; the hook), `G2MergeTests`.
- **The format stays open:** a further provenance field (the public re-check's report, say) is a new key in `provenance` and a schema bump.

**Corrections of earlier text (the text itself is unchanged):**
- A6.1, "an outage-type error → `external_outage`" (line 1254): only when the run's own record shows the provider error; a session killed while still retrying is `timeout` (B1).
- A6.2, "the raw JSON is from that provider's official status page" (line 1273): corrected by G2; the provenance decides, never `page.url`.
- A6.2, line 1282, and A6.7, line 1411, cite `verify_replacements`: the function is `schedule.check_replacement_verdicts` (since A6.8) (B8).
- A6.6 item 7 (line 1356): the analysis-time listing check now runs both ways (B5).
- A6.7, finding 2, line 1403: "A run with no record counts, since the runner may have been lost" is corrected: a cited run with no record is a runner loss, never eligible, and GitHub-sourced evidence for a block that started is refused until part B (B2). Line 1404: `evidence_transcript_problem` is gone; the claim check (B1) replaces it in `merge`, `analyze.py` and the resolver.
- A6.7, the table "Which caller enforces which binding" (lines 1406 to 1416) is superseded: every caller applies the one eligibility check, from the claim; the claim is compared with the capture in `merge`, `analyze.py` and the resolver (through `stage1_inputs.py`); `outage_evidence.py verify` sees only the record.
- A6.7, finding 6 (line 1451): a session killed while retrying is now `timeout`, also an interruption.
- A6.7, finding 8 (line 1465): a sandbox failure in a STOP-cut block is now classed by the STOP (G6); in a block cancelled for another cause it is still classed first.
- A6.7, line 1510: `CONTRACT` is now "STAGE1-RECORD.md v6" (G8).
- A6.8, decision 4, line 1561: "No matching incident is represented by the absence of an outage evidence record" is corrected: absence is refused ("evidence missing"); no matching incident is a record whose incident is null (B3a).
- A6.8, line 1569: "an earlier eligible block cannot be skipped in favour of a later one" held only while every record was given; with B3a it holds because a missing record is refused.
- A6.8, line 1579: "withholding an eligible block's evidence can only give `not_replaced`" is corrected: withholding is refused (B3a). In part A every verdict is `not_eligible` (G2).

**Design choices the owner's decisions do not settle (for review):**
1. **`timeout` for a killed session.** A session with no result event that was still retrying is `timeout` (an interruption), read from the transcript alone; without trailing retries it stays a valid timeout outcome.
2. **Resource over outage.** Any resource-constraint retry or text makes the session a resource constraint, whatever came last.
3. **`after_run`'s order.** A session's own outage or limit now decides before a STOP file, and `run_decision` reads `sandbox_failures`, so the decision is a function of the capture.
4. **The run's own times.** The session's start and end are added to the native `run-status.json` by `run_status.py` (the launcher's epochs), and the error must lie inside them. A record made before A6.9 has none, so its run is not eligible.
5. **The closing rule's flexibility.** Only the causes a capture proves (an outage with its provider record, a usage limit, a rate limit) are matched exactly; an interruption or a STOP cut may be logged after runs that continued (A6.6 item 1: `completed` is logged last). A `completed` block needs every run captured and continuing.
6. **`analyze.py` loads the Phase 3.3 function** that recomputes the closing (`stage1_dispatch.closing_problem`) for a Stage 1 schedule, and refuses if it cannot.
7. **The listing is required everywhere `final_block_states` runs**, including the library call, not only on the command lines.
8. **The dispatch record's shape** (`dispatch`) and the binding of its `created_utc` and ID to the listing; its `completed_utc` is not compared with anything yet (part B).
9. **Refusal or `not_eligible`.** Following the orchestrator: a missing record is refused; any record that is present and fails (its shape, its provenance or its facts) is `not_eligible`; a claim that differs from the capture, and an unreadable evidence file, are refused. A record corrupted on purpose therefore gives `not_eligible`; in part A every record is `not_eligible` anyway (G2), and part B's automatic, attested evidence closes this.
10. **An integer of more than 32 digits** in the evidence is unreadable; Python's own limit (4,300 digits) is far beyond any field.
11. **A run with no attempt** reads, in the resolver's closing check, as a run without a capture, as `analyze.py` reads a missing capture directory. `merge` refuses a block dispatched without a store, but nothing refuses a capture withheld inside a store (see "Not done").

**Part-B requirements recorded here (they add to A5.9, A6.6 and A6.8):**
1. **The signed fetch (G2):** the gated job fetches each incident from the official per-incident API URL, archives the exact bytes, and creates the GitHub artifact attestation; the attestation is verified against the frozen workflow path and commit, in `outage_evidence.attestation_problem`.
2. **The public re-check (G2):** a tool re-downloads each incident by its ID from the official page later, and reports any difference in the record, without deciding.
3. **Status-page host changes (G2)** (status.anthropic.com becoming status.claude.com) are made by an explicit edit of `STATUS_HOSTS`, never inferred.
4. **The GitHub failure of a started run (B2):** the field `github_failure` ({`step`, `error_type`, `utc`}) in the cited run's `run-status.json`, written when a GitHub Actions service call fails during the run, with the dispatch record showing the same failure, and its check in the verifier; until then GitHub-sourced evidence for a block that started is refused.
5. **The dispatch record (B2):** produced from the GitHub API for every dispatch (workflow run ID, attempt, deployment ID, GitHub's times, the failure annotation), archived with the evidence and attested like the incident; its `completed_utc` and failure are then checked against that archive.
6. **The evidence record's claim (B1)** is built by the job from the cited run's capture (`capture_facts`), with the run error (type, HTTP status, request ID, time) taken from the CLI's own error, never typed.
7. **The deployment listing (B5):** every page, verified complete and archived, passed to every Stage 1 reader (`--deployments`).
8. **The runner** writes each block's closing entry from `after_run`'s printed decision (B3b), and never a STOP file during a run whose session it has not classified.
9. **The captures (after the review of `ad9883c`):** every reader of a decrypted store checks it against its dispatch's archived, encrypted bundle, so that no capture can be withheld from it.

**Not done, or open:**
- A record corrupted on purpose, as opposed to withheld, still gives `not_eligible` (design choice 9).
- The owner, as repository administrator, can still rewrite the log, the evidence or the workflow (A6.6 item 11).
- A capture withheld from a decrypted store reads as a run that never started, in `analyze.py` and the Stage 1 record alike, so a block the log closes `stopped`, or cancelled with an interruption cause, is accepted although its capture would show an outage. Nothing checks a store's captures against its encrypted bundle yet (part-B requirement 9). In part A every verdict is `not_eligible` anyway (G2).

**Tests:** `live/test_stage1_a69.py`, 44 tests in 23 classes, named by finding above. All 44 fail or error at `6932857` (checked by running the file against a copy of that commit): 12 fail there on their own assertions (B1's session end, B6, the scope note, G2's fabricated incident and the hook, `merge` without the listing, B8, G8, the resolver's library call without the log), and 32 error because the inputs they build (the claim, the dispatch record, the provenance, the deployment listing, the runner decision) or the functions they call do not exist there. B7's test shows no defect at `6932857`: it is the test the breaker's mutant needed. At `ad9883c`, four of `WholeStageClosingTests`' five tests fail or error (the fifth checks that the runner's own closings still resolve), and so do the r1 case of `B1OneEligibilityTests` and the end-to-end block-rule test, which now expect the Stage 1 record to refuse. The live suite has 502 tests (458 at `6932857`); it passes with no skipped test.

**Existing tests changed where a rule changed:**
- the evidence fixtures (`a6_fixtures.py`) are schema 2: the claim, a dispatch record for a block that never started, and a provenance with the fixtures' synthetic attestation; `outage_capture` writes a cited run's capture (its provider record, its session times, its transcript) and builds the claim from it; `with_capture_facts` gives hand-built attempts the facts a matching capture gives; `listing` gives the deployment listing a log implies; `no_incident` is the record of a block no incident matched;
- every reader of a final log is given the listing (B5);
- a cited run is its block's first run, and the block's later runs never started; a log that cancels a block for a usage limit has the run that hit it (B3b);
- every block closed by an external outage has its record (B3a);
- the command-line tests with a replacement expect "attestation is unverified" (G2) and run the same command in-process for the positive path;
- after the review of `ad9883c`: hand-built attempts read with a final log carry runner decisions that agree with it (`a6_fixtures.with_runner_decisions`), and there too a cited run is its block's first run (A6's eligibility test, A6.7's F3 and F7, A6.8's burden test, the record tests' replaced stage); B1's r1 test and the end-to-end block-rule test expect the Stage 1 record to refuse the closing, as `analyze.py` does; a Stage 1 schedule resolved without its log is refused with the library's message;
- A6.7's tests: F2 (c, d, e and the merge transcript test) follow B1 and B2, F8 follows G6, F9's command line expects exit 1 for the good record (G2); two A1 tests follow G6 (a STOP-cut block with a sandbox failure is `stopped`, caused `stop`); the runner test records the provider error for a session that ends on one (B1); `AnalyzeAgreesTests` and the end-to-end block-rule test follow B4 and B3b (a log that completes a block its runner would have closed is refused where the captures are read); the contract test expects v6.

**Broken on purpose (`PYTHONDONTWRITEBYTECODE=1`, the whole live suite, each rule broken alone in a copy of the worktree):** 78 rules: the one reader (9), the session end and the runner's agreement (4), G6 and the scope note (3), G5 and B4 (2), the claim and its checks (15), the GitHub binding and the dispatch record (9), B3a (1), the provenance and the attestation (11), the closing recompute (10), the listing (6), B7's mutant (1), the contract (1) and the closing for every store (6).
- **The first pass** broke the 71 A6.9 rules and caught 57. The 14 survivors were rules a test reached only through another rule: the 32-digit limit (Python's own limit refused the test's 5,000 digits first); the claim's session end, digests, session times, error inside the session and shape, the resolver without capture facts, `merge`'s claim check and the capture's session end (the closing recompute refused first); the dispatch created before the block was due and a dispatch record on a started block; the order rule and the launcher's own stops in the closing recompute; and `merge` without the listing. Each got a test (`ClaimRuleTests`, `ClaimMergeTests`, `DispatchRecordRuleTests`, `ClosingRuleTests`, `ListingMergeTests`), and all 14 are caught.
- **B7:** the breaker's mutant (the STOP-cut class read from the STOP in force at the end of the log) is caught by `B7StopCutClassTests`.
- **After the review of `ad9883c`:** six rules (the resolver's closing check; the decision `stage1_inputs.py` records; a missing decision tolerated; a malformed one accepted; a run with no attempt read as continuing; the library call without the log), each caught. The closing rule's four mutants now break it where it moved, in `stage1_record.py`.
- **Implied today, kept on purpose:** `merge`'s explicit G5 check (since B5, `merge` reads the stage through `final_block_states`, which also refuses a due verdict) and the no-record rule (a CLI claim also needs the provider error, and GitHub evidence for a started block is refused). Their tests catch the mutants by the refusal's reason; the first is G5's own fix, the second the owner's rule ("never replace ... runner loss"), which must hold when part B lifts the GitHub refusal.
- **The final re-run** of all 78 rules against the finished tests: 78 caught, each by a failing test.
- The mutation script and its lists stay in the builder's scratch directory, as the brief asks; they are not committed to the repository.

**The breaker's reproductions, re-run** (copies adapted in the builder's scratch directory: the new inputs passed, the evidence sealed, in r4 the run that hit the usage limit given its transcript, and in r5 and r7 hand-built attempts given runner decisions that agree with the log; the originals are unchanged):
- **r1:** the killed session classifies as `timeout`; `after_run` cancels with `timeout`; that log resolves in `final_block_states`, the resolver and `analyze.py`. A log that still says `external_outage` with the honest claim gives `not_eligible`, and `analyze.py` and the Stage 1 record refuse its closing (at `ad9883c` the record accepted it). Clean-run evidence: the honest claim is refused by `replace-block`; a false claim passes `replace-block` in-process (the test-only hook is set there) but the command line refuses it (attestation unverified), and every reader that sees the capture refuses the stage.
- **r2:** (a) withholding B01's record is refused ("evidence missing") by every reader; (b) the outage relabelled as an operator STOP cut is refused by `analyze.py` and by the Stage 1 record, in-process and on the two command lines (at `ad9883c` both command lines exited 0; the copy now asks that reader too).
- **r3:** the runner loss is refused as a runner loss everywhere; the never-started block is refused without a dispatch record, with the true one (day 1), and, with a record forged into the incident, by the listing check (the deployment's ID and `created_at`).
- **r4:** with the log, "INCOMPLETE: 26 valid, 2 invalid"; without it, exit 3.
- **r5:** the honest log resolves (3 of 28, exceeded); the log without B16 is refused by `final_block_states` and the resolver.
- **r6:** `replace-block` refuses the repeated key, exit 1; nothing is appended.
- **r7:** the class comes from the STOP that cut the block (`launcher_infrastructure` for B01, `operator` for B16).

**A6.10 Fixes from GPT's review of a0915fc (round 4), and the owner's decision on limits in a session (2026-12-02)**

**How they were found:** GPT reviewed `a0915fc` (round 4: "Verdict: changes", findings 1.1 to 1.6, four blocking); the orchestrator confirmed 1.4 in the code. Each fix below is its own commit, with a regression test in `live/test_stage1_a610.py` (19 tests in 7 classes). 17 of them fail or error at `a0915fc` (checked by running the file against a copy of that commit); the other 2 are positive controls (an outage without a limit stays an outage; an operator STOP after a run that continued stands). No Stage 1 run exists, so no outcome is known.

**The owner's decision on 1.6, verbatim (2026-12-02).** The question was whether a usage or rate limit that the session recovered from, followed later by a provider outage, makes the session a resource constraint. Answer: "Any limit in the session (Recommended)". The option read: "A usage or rate limit anywhere in the session makes it a resource constraint, never replaced. This is the more conservative reading: fewer replacements, and it matches the record's text. The code is changed to match."

**Contract and schemas:** the outage evidence record is schema 3: its `cited_run` claim gains `terminal_error` (1.5). The resolver's attempts (from `stage1_inputs.py`) gain `capture_record` (1.4). `CONTRACT` stays "STAGE1-RECORD.md v6" and the record's schema stays `aqd-phase-3.3-stage1-record-v2`: the record's output is unchanged (design choice 7).

**1.6 (the owner's decision): any limit in the session.** `classify_session` reads every `api_retry` of a session that ended on an error or was killed, not only those after its last turn: a usage-limit or rate-limit retry anywhere in it makes it a resource constraint, never replaced. A session that ended cleanly stays clean. **Test:** `AnyLimitInTheSessionTests` (GPT's test gap 6: assistant, `api_retry` `rate_limit`, assistant, `api_retry` `overloaded`, an error result: `rate_limit`). The dispatch tests' check that only trailing retries count now expects the limit.

**1.1, blocking: unreadable evidence refuses everywhere.**
- **The defect:** `EvidenceUnreadable` is an `EvidenceError`, and `schedule.eligibility_problem` returned it as an ordinary reason, so `not_replaced not_eligible` was accepted for an embedded incident with a repeated key. Once part B verifies attestations, corrupting the evidence could have suppressed a replacement and kept the allowance for a later block.
- **The fix:** `outage_evidence.verify` reads the raw incident first (`check_readable`), before any other check, so an unreadable incident is never hidden behind another reason. `eligibility_problem` lets `EvidenceUnreadable` through; `check_replacement_verdicts` turns it into a refusal (`BlockLogError`, "unreadable ... never a not_eligible verdict"), and so do `replace-block` and the one reader's messages ("is unreadable"). The gate, `final_block_states`, `block-events`, `merge`, the resolver and `analyze.py` all read it through these. Readability covers: a repeated key, malformed JSON, an integer of more than 32 digits, NaN or Infinity, nesting too deep, in the evidence file or in `incident.raw_json`.
- **The audit (the same pattern elsewhere):** one more case, `outage_evidence.eligible`, which turned `EvidenceUnreadable` into `False`; it now raises. No other reader turns an error into an ordinary negative or eligible result: the deployment listing's unreadable `created_at` refuses; an unreadable `run-status.json` or transcript is classed the same way by every reader (`capture_facts`, `run_decision`), so readers cannot disagree on it; a block-log line with a repeated key fails its canonical form and is refused.
- **Tests:** `UnreadableEvidenceRefusesTests` (GPT's test gap 1: the calibration block logged `not_started` with `not_replaced not_eligible`; each kind of unreadable incident, refused by `eligibility_problem`, `check_replacement_verdicts`, `final_block_states`, `block-events`, `replace-block`, the gate, `merge`, the resolver and `analyze.py`; each kind, in the evidence file and in the embedded incident, refused by the six command lines, which write nothing; an unreadable incident beside a rule the verifier checks earlier, still refused as unreadable).

**1.2, blocking: one deployment-history validator.** `schedule.check_deployment_history`, used by the gate (`check_dispatch`) in progress and by every final reader (`check_deployments`, from `final_block_states`) in final mode.
- **Both modes:** the listing's shape; every `aqd-stage1-*` deployment to a block of the schedule; single use for every block the log has attempted (started, closed or `not_started`); every `not_started` block's outage dispatch record bound to its listed deployment (ID and `created_at`).
- **Only the current and later blocks differ:** in progress, the block being dispatched holds exactly its own deployment, and a later block's environment may hold one the gate refused; final, no deployment to a block outside the log.
- **Tests:** `DeploymentHistoryTests` (GPT's test gaps 2 and 3: a duplicate deployment of an earlier completed block, and an earlier dispatch record whose ID or `created_at` is not the listing's, each refuse the next dispatch; the two modes). Two existing gate tests gave a `not_started` block a listed deployment that was not its dispatch record's; they now use the listing the log implies.

**1.3, blocking: no relabelling of a cause the capture establishes.**
- **The defect:** the closing rule matched only an outage or a limit exactly, and `capture_decision` reduced every launcher stop to `"launcher"`, so a capture-proven timeout or a launcher failure could be logged `stop operator` + `stopped` and move its runs into the operator class of the burden.
- **The fix:** `stage1_record.closing_rule` matches every runner decision a capture establishes exactly: an outage with its provider record, a usage or rate limit, a sandbox failure, a timeout, an unknown error, and the launcher stops whose step tells the exit code (`capture_decision`: step `token-leak` is an isolation failure, exit 21; step `auth-check` with `api_checks exit N`, N not 0 or 99, is a blocked auth check, exit 20). The launcher records its step but not its exit code, so for any other launcher stop (`stage1_record.LAUNCHER_UNKNOWN`) only the runner's closings for the exits that leave such a capture are accepted: `cancelled unknown_error` (exit 1, the launcher's `die`), or `stopped` under `launcher_refused` (exit 2) or `launcher_error` (any other); never an operator STOP. Flexibility stays only where the capture cannot tell: a missing or unreadable record (a runner killed mid-run leaves the same), a run without a capture, and runs that all continued (an interruption logged after them).
- **Tests:** `ExactClosingTests` (GPT's test gap 4: a capture-proven timeout and a launcher failure, each logged as an operator STOP, refused by `merge`, `analyze.py` and the Stage 1 record; the runner's own closings accepted; the exact launcher causes; a missing record).

**1.4, blocking (the most serious): a results entry never contradicts its capture.**
- **The defect:** `stage1_inputs.py` compared an entry with its capture only when the entry said `recorded: true`. Changing an honest entry to `recorded: false` made the resolver class a genuine recorded run `no_record` and set its whole block aside, while `analyze.py`, reading the capture, could count it.
- **The fix:** `stage1_inputs.py` rebuilds every entry, of every store kind, with `results_record.record_run` (the code that writes it, with the store's evidence-manifest findings as `results_record.build` reads them) and refuses any difference, before resolution. `stop_file` must be what the store holds. The rebuilt entry goes into the attempt as `capture_record`; the resolver, reading a Stage 1 log, refuses an attempt without it or whose `results` differ from it, as it refuses an attempt without a runner decision.
- **Tests:** `ResultsEntryIsItsCaptureTests` and `PerBlockResultsEntryTests` (GPT's test gap 5: an honest completed block with one entry changed to `"recorded": false`, refused before resolution, in-process and on the command line, on a whole-stage and a per-block store; ten other fields flipped, and two more the older check against `run-status.json` refuses; `stop_file`; the resolver's own check).

**1.5: the run error is the actual terminal error.**
- **The defect:** the claim had the run's digests, its session end and its session times, but not its actual error, so a run error at any time inside the session and the incident was accepted (GPT's example: session 10:00 to 10:16, incident resolved 10:05, the actual overload at 10:15, evidence claiming 10:04).
- **The fix:** `capture_facts` gives `terminal_error`, the session's actual terminal error (`outage_evidence.terminal_error`: the last `api_retry` after the last turn, else an error result): its type, HTTP status, request ID and time, each read from the event's own field (`TERMINAL_ERROR_FIELDS`: `error_type`, `error_status`, `request_id`, `timestamp`). For a CLI source the run's error must equal it (type, status, request ID and time). A capture that does not establish the type, the status and the time makes the outage not eligible. The transcripts the harness knows carry none of these fields, so no CLI-sourced outage is eligible until part B adds them (part-B requirement 1 below).
- **Tests:** `TerminalErrorTests` (GPT's example: not eligible, and a claim forged to 10:04 is not the capture; a capture without the time, the status or the type; each field differing; the last retry; the claim's shape).

**Optional (GPT's preference), not done: explicit injection of the test-only attestation hook.** `a6_fixtures.py` still sets `outage_evidence._ATTESTATION_VERIFIER` on import. Every Stage 1 test module imports it, and dozens of test classes in seven files, several of them each other's bases, rely on it for their eligible paths. Moving it into an explicit context manager or base class would touch all of them, and a class that missed it would fail closed ("attestation is unverified") where many tests match refusals by pattern, which could hide a weakened test. Production is unchanged either way: the hook is unreachable from every command line, as `G2ProvenanceTests` pins, and GPT found it sound. It is left for a separate, test-only change.

**Corrections of earlier text (the text itself is unchanged):**
- A6.2, `run_error` (line 1266): "`http_status` or null" stays the record's shape, but a CLI-sourced error is eligible only when its HTTP status is the capture's (1.5); A6's test that a null status is eligible now expects not eligible.
- A6.9, the session's end (line 1625): "Any usage-limit or rate-limit retry after the last turn" is corrected: any such retry anywhere in a session that ended on an error or was killed (1.6).
- A6.9, the claim (line 1626): the claim also carries the session's terminal error, and for a CLI source the run's error must be it (1.5); the outage evidence record is schema 3, not 2 (line 1621).
- A6.9, B2 (line 1633) and B5 (line 1655): the dispatch record is compared with the listing by the gate too, and the gate checks single use for every block the log has attempted (1.2).
- A6.9, B3 (b) (lines 1642 to 1644): every cause a capture establishes is matched exactly, not only an outage or a limit, and a launcher stop is never an operator STOP (1.3).
- A6.9, B6 (line 1657): an unreadable raw incident is refused by every reader, not only by the command that reads the file (1.1).
- A6.9, design choice 2 (line 1699): decided by the owner (1.6), as above.
- A6.9, design choice 5 (line 1702): rejected by GPT and replaced by 1.3's rule.
- A6.9, design choice 9 (line 1706), and "Not done" (line 1722): an unreadable record, embedded incident included, is refused (1.1). A record whose shape or fields fail while readable still gives `not_eligible`.

**Design choices the owner's decisions do not settle (for review):**
1. **A clean end stays clean (1.6).** "Anywhere in the session" applies to sessions that ended on an error or were killed; a session that recovered from a limit and finished is never a resource constraint, so a recovered limit never closes a completed block.
2. **The whole entry (1.4).** `stage1_inputs.py` compares the whole results entry with `record_run`'s rebuild, not a list of decision-bearing fields; `stop_file` too. The resolver requires `capture_record` only when it reads a Stage 1 log, as it does `runner_decision`.
3. **The launcher's exit code (1.3).** Read from the capture where the step tells it (token-leak, auth-check); otherwise any of the runner's three closings for such a capture. A timeout logged without a capture is still accepted (a job timeout leaves none); only an outage, a limit and a sandbox failure need a capture that shows them.
4. **A missing record stays flexible (1.3).** The capture cannot tell why its record is missing, so any interruption is accepted, never `completed` and never a cause only a capture shows.
5. **The terminal error (1.5).** The last `api_retry` after the last turn, else an error result; the field names are assumptions part B verifies. Type, HTTP status and time are required; the request ID must be equal, and may be null on both sides.
6. **Unreadable first (1.1).** `verify` checks readability before anything else, so an unreadable incident refuses even when another rule would also fail; a `raw_json` that is not a string stays a shape failure (`not_eligible`).
7. **`CONTRACT` stays v6.** The record's output shape is unchanged; the input checks are recorded here. A bump to v7 is a one-line change if review prefers it.

**Part-B requirements recorded here (they add to A6.9's):**
1. **The terminal error (1.5):** the transcript's terminal error event gives its provider error type, HTTP status, request ID and time in the fields `outage_evidence.TERMINAL_ERROR_FIELDS` names (`error_type`, `error_status`, `request_id`, `timestamp`), checked against the pinned CLI; if the CLI does not write them, the driver records them, above all the time each event arrived. Until then no CLI-sourced outage is eligible.
2. **The launcher's exit code (1.3):** the launcher records its exit code in the capture (`run-status.json`), so the closing of every launcher stop can be matched exactly, not only token-leak and auth-check.
3. **The evidence job (1.5, adding to A6.9's 6):** the claim's `terminal_error` comes from the capture, as `capture_facts` computes it.

**Tests:** `live/test_stage1_a610.py`, 19 tests in 7 classes, named by finding above. Existing tests changed where a rule changed: the dispatch tests' trailing-retry test (1.6); A6's and A6.7's tests that read an unreadable raw incident as not eligible (1.1); three gate tests (1.2); the A6.9 test that expected `"launcher"` for a token-leak capture (1.3); the fixtures, which now give claims a terminal error equal to their run error, write outage captures whose terminal retry is timestamped at the cited error, and give hand-built attempts a `capture_record` (1.4, 1.5); A6's test of a null HTTP status (1.5). The live suite has 521 tests (502 at `a0915fc`); it passes with no skipped test.

**Broken on purpose (`PYTHONDONTWRITEBYTECODE=1`, the whole live suite, each rule broken alone in a copy of the worktree):** 103 rules, A6.9's 78 and 25 for A6.10: 1.6 (1), 1.1 (4), 1.4 (6), 1.3 (5), 1.2 (3), 1.5 (5) and the schema (1). Eight of A6.9's rules were moved to the code that now holds them (the one reader's recursion message, the session's limits, the closing rule, the decision `stage1_inputs.py` records, the stray deployment). While the rules were written, four had no test that reached them alone (the blocked auth check, a missing record's flexibility, the last retry, the claim's `terminal_error` shape); each got one before the run.
- **The pass:** 102 of the 103 caught, the 78 of A6.9 among them. The survivor was the order of 1.1 (the raw incident read before any other rule): the verifier still read it later, and no test had an unreadable incident beside a rule checked earlier. It got that test (`test_unreadable_is_refused_whatever_else_the_record_fails`), and is caught. A test can only add refusals, so the other 102 stay caught.
- The mutation script and its lists stay in the builder's scratch directory; they are not committed to the repository.

**A6.11 Fixes from the independent review of e0d6b6b (breaker 5), and the owner's decision on timeouts (2026-12-02)**

**How they were found:** an independent breaker reviewed `a0915fc..e0d6b6b` and found eight problems (F1 blocking) and four notes it had not proven; the orchestrator reproduced all eight at `e0d6b6b`. Each fix below is its own commit, with a regression test in `live/test_stage1_a611.py` (19 tests in 11 classes). 17 of them fail or error at `e0d6b6b` (checked by running the file against a copy of that commit). The other 2 pass there: a positive control (a session that ended on an error still counts a limit anywhere in it) and F8's test of the readability order, which `e0d6b6b` already kept and which catches the breaker's mutant of it. No Stage 1 run exists, so no outcome is known.

**The owner's decision, verbatim (2026-12-02).** The question: "Should an earlier, recovered usage or rate limit also turn a timed-out run (normally a scored failure) into a resource constraint (not scored, counts toward the 10% burden, stage pauses)?" Answer: "No, timeouts stay scored (Recommended)". The option read: "The limit rule covers sessions that end on an error, as you decided. A run killed by the timeout is still scored as an outcome, unless it was killed while still retrying, which stays an interruption as before. This keeps the pre-registered meaning of a timeout."

**Contract and schemas:** the resolver's attempts carry `runner_decisions`, the list of the block runner's possible decisions for the run (null for a run without a capture), in place of A6.9's single `runner_decision` (F2). For a Stage 1 schedule, `stage1_record.py` takes `--dispatch RESULTS STORE` (once per dispatch) and `--scores`, and refuses `--attempts` (F3). The outage evidence record stays schema 3. `CONTRACT` stays "STAGE1-RECORD.md v6" and the record's schema stays `aqd-phase-3.3-stage1-record-v2`: the record's output is unchanged.

**The owner's decision: timeouts stay scored (the breaker's m11).** `classify_session` reads every `api_retry` of a session only when the session ended on an error result. A session the timeout killed (no result event) keeps A6.9's rule. If it was still retrying at the kill, it is an interruption (`timeout`), or a resource constraint when those last retries are limits. Otherwise it is a scored timeout, even after an earlier limit it recovered from. The breaker's m11 mutant is now the intended behaviour. **Test:** `TimeoutsStayScoredTests` (m11's case: a killed session with an earlier recovered limit and no trailing retry is a scored timeout; still retrying, `timeout`; trailing limits, that limit; a session that ended on an error still counts a limit anywhere in it). A6.10's test of a killed session now expects `timeout`.

**F1, blocking: type-strict comparisons.**
- **The defect:** `stage1_inputs.py` (`rebuilt != res`) and the resolver (`_check_capture_records`) compared with Python's `==`, where `1 == True` and `0 == False`, while `stage1_record.run_cause` reads `recorded is not True`. An honest entry changed to `"recorded": 1`, `"arm_matches": 1` or a control's `"loaded": 0` passed both, its block was set aside as infrastructure (burden +2), and `analyze.py` counted the run.
- **The fix:** `outage_evidence.same` is type-strict equality: the canonical JSON of both sides, with sorted keys; values that are not JSON are never the same. It is used wherever a value rebuilt from a source, or recorded, is compared with one supplied: the rebuilt results entry and `stop_file` (`stage1_inputs.py`), `capture_record` (the resolver), the claim against the capture (`claim_problem`), the run's error against the terminal error, the window against the block attempt, and the dispatch record's deployment ID against the listing.
- **The audit:** every other comparison of a supplied value in the readers was read. Each compares with a value already checked as a string (a string never equals a non-string: blocks, environments, kinds, times read by `_utc`), reads a boolean with `is True` or `is False`, checks `type(x) is int` first (`_int`), or is followed by the type-strict rebuild of the whole entry (`check_against_store`'s comparison with `run-status.json`). The timeout is F7's.
- **Tests:** `TypeStrictTests` (the breaker's three edits, refused by `stage1_inputs.py` and by the resolver's own check; the claim, the deployment ID, and pairs such as 1 and True, 0 and False, 529 and 529.0).

**F2: the closings the runner writes are the ones accepted.**
- **The defect:** A6.10's closing rule used a hand-written table, and it refused logs the runner writes. (a) Exit 0 or 1 with a STOP file present, and a run-level infrastructure run or a killed session: `after_run` gives `stopped` under a `launcher_error` STOP, but the recompute ignored the STOP file and gave `cancelled unknown_error` or `cancelled timeout` (a regression from `a0915fc`). (b) Exit 1 from the launcher's `die` after the session (step `stop`), with the session ending on a rate limit: `after_run` gives `cancelled rate_limit`, but the table allowed only `cancelled unknown_error` or a launcher STOP.
- **The fix:** the closings a capture allows are `after_run`'s own decisions over the inputs the capture records (`stage1_dispatch.capture_decisions`). These are the launcher exits that leave such a capture (`possible_exits`), and the store's STOP file: both with and without it when the store holds one, since the STOP may have been written after the run.
  - A run that reached its end exits 0 or 1.
  - A launcher stop at the token scan exits 21; at a subscription auth check that ran and failed, 20; at any other step 1, 2 or any other code.
  - A missing or unreadable `run-status.json` leaves 0, 1 or any other code.
  `LAUNCHER_UNKNOWN` and `LAUNCHER_CLOSINGS` are gone. `stage1_inputs.py` records the list for each attempt (`runner_decisions`), and `merge`, `analyze.py` and the resolver apply the one rule (`stage1_record.closing_rule`), each with the store's STOP file. `merge` writes a `sealed/STOP` into the merged store when any per-block store held one, and `analyze.py` reads that file.
- **Tests:** `RunnerClosingMatrixTests`. The matrix covers each launcher exit (0, 1, 20, 21, 22, any other), with and without a STOP file, and seven run outcomes (clean, killed, a limit, an outage, a sandbox failure, a missing record, a record cut short). The log `after_run` writes is accepted by `merge`, `analyze.py` and the Stage 1 record; an operator STOP in place of a cause the capture proves is refused by all three. A second test shows `analyze.py` reading the STOP file `merge` carries into the merged store; without it, the merged store would allow only `cancelled timeout`.

**F3: the Stage 1 record is built from its stores.**
- **The defect:** the resolver trusted `attempts.json`. Editing a run's `results` and `capture_record` alike (the unrecorded form) gave `stage1_record.py` exit 0, with the block infrastructure-invalid and burden 2, while `analyze.py` counted the run. `runner_decision` and `capture` had the same exposure.
- **The fix:** for a Stage 1 schedule, `stage1_record.py` builds the attempts itself from the stores (`stage1_inputs.build`, with every check of A6.9 and A6.10), and refuses an attempts file.
- **Tests:** `AttemptsFromTheStoresTests` (the breaker's edit: `--attempts` refused, writing nothing; the stores without `--scores` refused; with them, the block resolves and no attempt is infrastructure-invalid).

**F4: a contradiction is a refusal, never a verdict.**
- **The defect:** any readable edit of a field nothing checked still gave `not_eligible`, so the operator could choose "not replaced" against owner decision 5. With the test-only attestation hook, an eligible record of a block a GitHub outage kept from starting, with `dispatch.run_attempt` 2, `workflow_run_id` 0 or an earlier `completed_utc`, made `not_replaced not_eligible` accepted. The same held for a CLI record whose `run_error` differs from its claim.
- **The fix:** `outage_evidence.EvidenceRefused` (a subclass of `EvidenceError`, and the parent of `EvidenceUnreadable`) is a record that is malformed, or contradicts itself or a source it is bound to. Every reader refuses it, exactly as A6.10 refuses an unreadable record: `eligibility_problem` lets it through, and `check_replacement_verdicts` and `replace-block` refuse ("refused, never a not_eligible verdict"). `verify` runs every consistency check before it raises the first reason a record is not eligible. So a contradiction is refused even beside a fact that does not qualify, and only a record with no contradiction is `not_eligible`. A record citing a run that is not the block's is refused (its claim would otherwise be compared with no capture). `verify`'s command line exits 2 on a refusal, and 1 (NOT ELIGIBLE) only for a consistent record.
- **Refused (each is a malformed record, or a contradiction with the record itself or a bound source):**
  - **The record's shape:**
    - not an object, or keys other than the record's;
    - another kind or schema;
    - another block's record;
    - the `run_error`, `incident` (when not null), `window`, `cited_run`, `dispatch`, `provenance` or attestation keys;
    - an unknown source;
    - an error type that is not a non-blank string, or an HTTP status that is not null or an integer;
    - a request ID that is not null or a non-blank string;
    - a time that is not `YYYY-MM-DDTHH:MM:SSZ` or not a real instant;
    - the claim's digests, causes, times or `terminal_error` of the wrong form;
    - an unreadable raw incident or status-page time.
  - **The block log:**
    - a run named for a block that never started, or none for one that started;
    - a dispatch record for a block that started;
    - a window that is not the block's attempt;
    - an error outside that attempt.
  - **The schedule:** a cited run that is not one of the block's runs.
  - **The cited run's claim** (itself bound to the capture by `claim_problem` wherever the capture is read; a difference there is refused, as before):
    - a claim for a record that names no run;
    - for a CLI source, an error outside the run's own session, or not its actual terminal error (type, HTTP status, request ID and time).
  - **The dispatch's GitHub record:**
    - missing or malformed for a block that never started;
    - another environment;
    - an ID that is not a positive integer;
    - a run attempt other than 1;
    - a failure that is not the cited error;
    - an error outside the dispatch's own interval;
    - created before the block was due;
    - not the listing's deployment (ID and `created_at`), as before.
  - **The raw incident:**
    - an unknown provider;
    - a component that is not a non-blank string;
    - a `raw_json` that is not text, or that is not the cited incident;
    - a component it does not list;
    - a start or end that is not its own.
  - **The fetch:**
    - no provenance for a cited incident, or a provenance for a null one;
    - a request URL that is not the official per-incident API URL on an allowed host;
    - fetched before the attempt closed or after the verdict;
    - a digest that is not the raw JSON's;
    - an attestation reference of the wrong form.
  - **The attestation:** verification that ran and failed (part B: any reason `attestation_problem` gives other than `UNVERIFIED_ATTESTATION`).
- **`not_eligible` (a consistent record whose facts do not qualify), and why each is consistent with owner decision 5, "nobody chooses whether an eligible block is replaced":**
  - **The log closes the block with another cause, or the block is a replacement.** `verify` decides this from the block log and the schedule before it reads the record, so the record cannot choose it. The closing is bound to the captures (the closing rule), and the schedule is sealed.
  - **A null incident (no matching incident).** It needs a null provenance too, and every other field must still agree with its sources. In part A every record is not eligible anyway. In part B the evidence job writes every record, a null incident included, and the attestation covers the whole record (part-B requirement 1), so a record edited to a null incident fails verification and is refused.
  - **The error is not an outage-type error.** The error must equal the claim's terminal error (CLI: bound to the capture) or the dispatch record's failure (GitHub: archived and attested in part B). Changing it alone is a contradiction, refused; changing it everywhere means changing the capture, which `claim_problem` refuses, or the attested archive.
  - **The incident is outside the error, of the other provider, or of a component the run does not depend on.** Each field must be the raw JSON's, whose digest the fetch records and the attestation covers. A changed field without a changed raw JSON is refused here; a changed raw JSON fails the attestation (part B).
  - **The cited run has no record, its record shows another cause, its transcript another end, its claim no digest or no session times, or its capture does not establish the terminal error.** The claim must equal the run's capture wherever the capture is read: `merge`, `analyze.py` and the resolver refuse any difference. The run must be the block's.
  - **A GitHub source for a block that started.** No field the harness records shows such a failure yet (A6.9, B2). It is not eligible whatever the record says, so the record cannot choose it.
  - **No verifier exists (part A).** `attestation_problem`'s contract has two cases. `UNVERIFIED_ATTESTATION` means no verifier exists: in part A, every record is not eligible. Any other reason is a verification that ran and failed: in part B, refused. In part A every verdict is therefore `not_eligible`, and nobody chooses it.
- **Tests:** `RefusedNeverAVerdictTests`.
  - The breaker's three `dispatch` edits are refused by `verify`, `final_block_states` and `verify`'s command line (exit 2). The honest record gives `replaced` with the hook, and exit 1 on the command line, where no verifier exists.
  - A CLI record whose `run_error` (request ID, type, HTTP status or time) is not its claim's is refused by `final_block_states`, the resolver, `analyze.py` and the gate.
  - A consistent record whose error is not an outage, and a null incident, stay `not_eligible`; with a retried dispatch, or with a fetch of no incident, they are refused.
  - A record citing another block's run is refused by every reader.
  - With no verifier, a record is not eligible; with a verifier that fails, it is refused; with one that passes, it is eligible.

**F5: a `run-status.json` cut short is no record.** A runner killed while writing it leaves a file that is not JSON. `after_run` cancels the block with `missing_record`, and the resolver and `merge` read the run as no record, but `analyze.py` refused it as malformed JSON. `analyze.py` now reads a Stage 1 `run-status.json` that cannot be read as a JSON object as no record (`_stage1_has_record`), in its three places. **Test:** `TruncatedRecordTests` (the runner's log for a record cut short is accepted by `analyze.py`, the Stage 1 record and `merge`; `analyze.py` counts no run of the block, and the resolver sets it aside as infrastructure-invalid).

**F6: no exception escapes.** Three exceptions escaped every handler as tracebacks:
- a lone surrogate in the raw incident (`"\ud800"`), which raised `UnicodeEncodeError` when hashed;
- a status-page time with no UTC instant (`9999-12-31T23:59:59-01:00`), which raised `OverflowError`;
- the same time as a deployment's `created_at`.

`verify` exited 1, its NOT ELIGIBLE code. Now the one reader (`loads`) refuses text not encodable as UTF-8, and an out-of-range time is `EvidenceUnreadable`, which the deployment check already catches. Every command refuses with its own code, never a traceback: `verify` 2, `replace-block` 1, `block-events` 1, `merge` 1, `stage1_record.py` 2, `analyze.py` 3. **Test:** `EscapingExceptionsTests` (each input on each command line, as a table; the listing's `created_at` in `final_block_states`, the gate and `analyze.py`).

**F7: one `run-record.json` check.** `analyze.py` compared the timeout with `!= 2700`, so 2700.0 passed, and checked the run's identity. The Stage 1 record required the integer and never checked identity. Both now apply `run_status.scheduled_run_record_problem`: the record is an object, its `run_id`, `task`, `group` and `model` are the schedule's (type-strict), and its `timeout_seconds` is exactly the integer 2700 (`run_status.pre_registered_timeout`, which `stage1_record.check_timeout` uses too). `analyze.py` applies it to every recorded Stage 1 run that has the file, valid or not, as the Stage 1 record does. **Test:** `OneRunRecordCheckTests` (2700.0, `true`, another model and another task: refused by both; another model in the record of an invalid run the timeout killed: refused by both).

**F8: two untested rules.** m11 is the owner's decision above (`TimeoutsStayScoredTests`). For m14, `ReadabilityFirstTests` gives an unreadable raw incident beside a wrong kind, schema, block or key set: each is `EvidenceUnreadable`, so reading the incident after those checks is caught.

**The breaker's notes:**
- **(a) Letter case.** GitHub environment names are case-insensitive, so `AQD-Stage1-B03` is `aqd-stage1-B03`'s environment. `check_deployment_history` and the gate's filter now match the prefix and the block name in any letter case. A deployment in another case counts for that block (a second one breaks single use) and is never a stranger's. **Test:** `EnvironmentCaseTests`.
- **(b) A non-object evidence file.** `analyze.py` refused it, while the other readers read it as no evidence. Every reader of the {block: record} file now reads it with `outage_evidence.load_by_block`, which refuses it as unreadable. **Test:** `NonObjectEvidenceTests` (`[]`, `1`, `"x"`, `null` on `block-events`, `merge`, `stage1_record.py` and `analyze.py`).
- **(c) A dispatch the gate refuses.** If such a dispatch left a deployment in a later block's environment during a STOP, a stage ending under that STOP would be refused in final mode (no deployment to a block outside the log). That is a refusal, so nothing is chosen, but part B must not create one (part-B requirement 2).
- **The fourth note** (A6.10's 1.6 also covered killed sessions) is the owner's decision above.

**Corrections of earlier text (the text itself is unchanged):**
- A6.9, the contract (line 1621): the resolver's attempts carry `runner_decisions` (a list), not `runner_decision` (F2).
- A6.9, design choice 9 (line 1706), and "Not done" (line 1722), with A6.10's correction of them (line 1801): a readable record that is malformed or contradicts itself or a bound source is refused, not `not_eligible` (F4). Only a consistent record is `not_eligible`.
- A6.10, 1.6 (line 1762): "reads every `api_retry` of a session that ended on an error or was killed" is corrected. A killed session keeps A6.9's rules; only one that ended on an error is read whole (the owner's decision).
- A6.10, 1.1's audit (line 1767): "an unreadable `run-status.json` ... is classed the same way by every reader ..., so readers cannot disagree on it" was wrong. `analyze.py` refused a `run-status.json` cut short, which the resolver and `merge` read as no record. Now all three read it as no record (F5).
- A6.10, 1.3 (line 1777): the description of exit 1 was wrong. On exit 0 or 1 the runner decides from the capture (`run_decision`), not "`cancelled unknown_error` (exit 1, the launcher's `die`)". The checks run in this order: a sandbox failure, then a missing record; then the session's own limit or outage; then a STOP file present, which gives `stopped` under `launcher_error`; then any other ending the session establishes. `unknown_error` comes only for run-level infrastructure with nothing more specific. `LAUNCHER_UNKNOWN` and the "three closings" table are replaced by `after_run` over the launcher exits and the STOP file (F2).
- A6.10, 1.4 (line 1782): the resolver's own check of `capture_record` stays for the library call. The command line no longer reads attempts for a Stage 1 schedule: it builds them from the stores (F3).
- A6.10, design choice 3 (line 1806): "any of the runner's three closings" is now `after_run`'s decisions for exits 1, 2 and any other code, where exit 1 gives the capture's own decision. A timeout logged without a capture is still accepted.
- A6.10, design choice 6 (line 1809): a `raw_json` that is not a string is refused, not a shape failure that gives `not_eligible` (F4).
- A6.10, part-B requirement 2 (line 1814): once the launcher records its exit code, `possible_exits` is that code alone.

**Design choices the owner's decisions do not settle (for review):**
1. **The launcher's exit paths (F2).** `possible_exits` encodes `launch-run-cc.sh`'s exit codes for the captures they leave. Part B records the code, and the set becomes that one code.
2. **Both STOP states (F2).** A store with a STOP file allows the decisions with and without it, since the capture does not record whether the STOP existed when the run ended. The STOP is per store; `merge` carries it into the merged store, and `analyze.py` reads the store's own `sealed/STOP`.
3. **A missing record stays flexible** (A6.10, design choice 4): any interruption, never `completed` and never a cause only a capture shows.
4. **The command line builds the attempts (F3).** The library function `resolve()` still takes attempts in-process (the tests, and callers that built them with `stage1_inputs.build`); no command line hands it a file.
5. **Contradiction before fact (F4).** Every consistency check runs before any reason a record is not eligible. Two facts come first because the record is not read for them: the log's cause and a replacement block.
6. **A GitHub error and the session (F4).** Only a CLI-sourced error is checked against its run's session and terminal error. A GitHub error for a block that started is not eligible anyway, and an honest one may fall outside the session.
7. **An unknown provider is refused; the other known provider is not eligible (F4).** The record names it consistently, but it is not the error's.
8. **Letter case (note a).** Any case of the prefix and block name is the same environment, so a stray deployment is never ignored.
9. **A non-object evidence file is refused (note b)** by every reader, never read as no evidence.

**Part-B requirements recorded here (they add to A6.9's and A6.10's):**
1. **The whole record is attested (F4).** The evidence job writes every outage evidence record, one with a null incident included, and the attestation covers the whole record, not only `raw_json`. A field changed after signing fails verification, which `attestation_problem` reports as a failure (refused), never as unverified.
2. **A refused dispatch creates no deployment (note c).** A dispatch the gate refuses never creates a deployment for the block's environment: the gate job has no environment, and the block's job, which has it, depends on the gate job.
3. **The launcher's exit code** (A6.10's requirement 2) also narrows `possible_exits` to the recorded code (F2).

**Not done, or open:**
- In part A a consistent record that no local source contradicts can still be written by hand, a null incident for example. In part A every record is not eligible anyway (no verifier exists); part-B requirement 1 closes it.
- A missing or unreadable record still allows any interruption (design choice 3).
- The owner, as repository administrator, can still rewrite the log, the evidence or the workflow (A6.6 item 11).

**Tests:** `live/test_stage1_a611.py`, 19 tests in 11 classes, named by finding above. Existing tests changed where a rule changed:
- A6.10's killed-session test (the owner's decision);
- the record fixtures' `run-record.json`, which now carries the identity fields (F7);
- the closing tests of A6.9 and A6.10 and the schedule tests, which now use `runner_decisions` and `capture_decisions`, with A6.10's messages (F2);
- the command-line tests of the Stage 1 record, which pass `--dispatch` and `--scores` and check that `--attempts` is refused (F3);
- A6's evidence test, A6.7's tests and an A6.9 listing test (F4). Three A6.7 cases are now refused rather than not eligible: the late start, the error before its session and the raw time without a zone. `verify`'s command line exits 2 for a malformed record. A6's not-outage cases use consistent records, and the same edit of `run_error` alone is refused.

The live suite has 540 tests (521 at `e0d6b6b`); it passes with no skipped test.

**Broken on purpose (`PYTHONDONTWRITEBYTECODE=1`, the whole live suite, each rule broken alone in a copy of the worktree):** 147 rules, A6.10's 103 and 44 for A6.11.
- **A6.10's 103:** 29 of them were moved to the code that now holds them: the evidence file's readers, the claim's and the GitHub binding's checks (which now collect reasons rather than raise them), the closing rule and the decisions `stage1_inputs.py` records, the deployment-ID check, the refusal handlers, the entry and STOP-file checks, and the terminal error.
- **A6.11's 44:** the owner's decision (1), F1 (7), F6 (3), F5 (1), F7 (4), F8's m14 (1), notes a and b (4), F2 (9), F3 (1) and F4 (13).
- **The pass:** 141 of the 147 caught, all 103 of A6.10 among them. Six survived.
  - **Two had no test that reached them alone:** `analyze.py`'s `run-record.json` check of an invalid recorded run (F7), and `merge` carrying the STOP file into the merged store (F2). Each got a test (`test_an_invalid_recorded_runs_record_is_checked_too`, `test_analyze_reads_the_merged_stores_stop_file`), and both are caught on a re-run.
  - **Four are equivalent: no input tells them apart from the code.**
    - `stop_file` compared by `!=`: `stage1_inputs.py` refuses a `stop_file` that is not a boolean first.
    - The terminal error compared by `!=`: both sides' types are checked first.
    - A finished run's exits read as 0 alone: `after_run` gives exits 0 and 1 the same decision.
    - A missing record's exits read as 1 alone: the other exit's `stopped` under `launcher_error` is an interruption, which a missing record already allows.
    `same()` stays at the first two as a second guard.
  - Tests can only add refusals, so the 141 stay caught.
- **A first start of the pass** showed that F4 had made `verify`'s separate handler for an unreadable record redundant: its parent class's handler gave the same exit. The two were merged into one handler before the pass was run again.
- The mutation script and its lists stay in the builder's scratch directory; they are not committed to the repository.

**The breaker's reproductions, re-run.** Copies in the builder's scratch directory, pointed at this worktree; the originals are unchanged. They were adapted only where a fix changed the call: F2's puts the STOP file in the per-block stores, which `merge` now reads, and F4's and F6's report a refusal instead of failing on it.
- **F1** (`repro_f1`): the three edits are refused by `stage1_inputs.py`.
- **F2** (`repro_f2`): cases (a), (a') and (b) are accepted by `analyze.py`, the Stage 1 record and `merge`.
- **F3** (`repro_f4`): `stage1_record.py` exits 2 ("never from an attempts file") and writes nothing.
- **F4** (`repro_f5`): the honest record logged `not_replaced not_eligible` is refused (the computed verdict is `replaced`), and each of the three `dispatch` edits is refused ("refused, never a not_eligible verdict").
- **F5** (`repro_f6`): `after_run` cancels the block with `missing_record`; `analyze.py`, the Stage 1 record and `merge` accept the log.
- **F6** (`repro_f3`):
  - the lone surrogate and the out-of-range start are refused by each command with its own code (`verify` 2, `replace-block` 1, `block-events` 1, `merge` 1, `stage1_record.py` 2, `analyze.py` 3), with no traceback;
  - the out-of-range `created_at` is refused by `final_block_states` and `analyze.py`, and is among the gate's reasons.
- **F7** (`repro_f7`): 2700.0 and another model are each refused by both readers.
- **F8:** m11 is the intended behaviour (the owner's decision), and the pass breaks its reverse; m14 is caught.

**A6.12 Fixes from GPT's review of 654f144 (round 5), 2026-12-02**

**How they were found:** GPT reviewed `654f144` (round 5, "Verdict: changes"). It reported one blocking finding (1), one non-blocking finding (2), and a condition on one of the implementer's choices. The orchestrator confirmed finding 1 in the code. GPT judged the choices by the numbers the round-5 prompt gave them, which map to this record as follows:
- GPT's choice 4 is A6.10's design choice 4;
- 7, 8 and 9 are A6.11's design choices 1, 2 and 4.

Each fix below has its regression tests in `live/test_stage1_a612.py` (9 tests in 6 classes); all 9 fail or error at `654f144`. Seven error there because the decision record and its writer do not exist (GPT's case can only be refused through the runner's own record); the other two fail on their own assertions. No Stage 1 run exists, so no outcome is known.

**Contract and schemas:**
- Each run's capture holds the block runner's decision record, `runner-decision.json`: `kind` (`aqd-phase-3.3-runner-decision`), `schema_version` 1, `run_id`, `exit_code`, `stop_file_present` and `decision` (finding 1).
- The resolver's attempts carry `runner_options` in place of A6.11's `runner_decisions`: `{"recorded", "decisions"}`, or null for a run without a capture.
- The Stage 1 record gains `attempts_source` (choice 9). A stopped attempt whose cause no run establishes reports `stop_cause` "unknown" (finding 2).
- `CONTRACT` is now "STAGE1-RECORD.md v7", for the added field. The schema stays `aqd-phase-3.3-stage1-record-v2`, as A6.8's v6 kept it.

**Finding 1 (blocking): a STOP written after a run never changes its block's closing.**
- **The defect:** A6.11 read a store's STOP file as one the runner might have seen. `capture_decisions` gave `after_run`'s decisions both with and without it, so a STOP written after two clean runs made a STOP cut acceptable: both runs out of the counts, and the burden up by two (GPT's reproduction).
- **The record:** `stage1_dispatch.record_decision` writes `after_run`'s decision into the run's capture, with the launcher's exit code and whether the STOP file existed when the runner decided.
  - `after-run`, the command the workflow runs after each launcher exit, calls it.
  - A run is decided once: an existing record is refused.
  - A launcher that refused before creating the capture leaves no record: there is nothing to bind one to.
  - `after_run` itself stays a pure function, so a reader recomputes it without writing anything.
- **The check:** `stage1_dispatch.recorded_decision`, which `merge`, `analyze.py` and `stage1_inputs.py` (and through it the resolver) apply alike. A record is refused unless:
  - it is read by the one reader (`outage_evidence.loads`: no repeated key, valid UTF-8);
  - it has exactly its keys and kind, and names its run;
  - its exit is an integer from 0 to 255 that the launcher leaves with this capture (`possible_exits`; a code the launcher does not name counts as "any other");
  - its STOP flag is a boolean, and when it is true, the store holds a STOP file;
  - its decision is, type-strictly, `after_run`'s decision for that exit, that capture and that flag.
- **The closing** (`stage1_record.closing_check`):
  - A run with a record allows its recorded decision alone. The evaluation with and without the STOP file is gone.
  - When every run of a block was recorded as continuing, only `completed` is accepted. A STOP cut after them is refused: "the runner recorded `continue` for every run of the block ... a STOP written after the runner decided never changes a closing".
  - `possible_exits` gives exit 22 alone for a capture with sandbox failures, since the launcher exits 22 on exactly that, and a record's exit is now checked against it.
- **A capture without a record** (the job was lost before the runner decided) is ambiguous. It allows:
  - the closings `after_run` gives on the exits that leave the capture, without a STOP file, which establish their cause;
  - or an interruption, when the capture cannot tell why the block stopped (its decisions include continuing or a missing record), with its STOP classed unknown (finding 2).

  Everything else is refused, a STOP-file-based closing included. A capture that proves a timeout, a limit, an outage or a sandbox failure allows only that closing.
- **Tests:**
  - `LateStopTests`, GPT's regression. A paired block's two runs finish cleanly and are recorded as continuing; then the STOP file is written and the results record's `stop_file` is true. The `completed` log is still accepted, the block resolves, and the burden stays 0. A STOP cut after the two runs, under `launcher_error` or `operator`, is refused by `analyze.py`, the Stage 1 record and `merge`, in-process and on the three command lines, which write nothing.
  - `HonestStopTests`: a STOP present when the runner decided still stops the block, accepted, and its class established as `launcher_infrastructure`.
  - `DecisionRecordCheckTests`: nine records that contradict their capture or are unreadable, each refused by all three readers. An exit 0 record for a sandbox failure is refused. The writer records once, writes nothing without a capture, and the `after-run` command writes the record.
  - `MissingDecisionRecordTests`: a capture without a record that proves a timeout allows only `cancelled timeout`; a clean capture allows a STOP cut, classed unknown.
  - A6.11's `RunnerClosingMatrixTests` now gives every case the runner's record. It covers 49 cases the launcher can leave, the launcher's own STOP on exits 20, 21 and 22 included. Every relabelling is refused: an operator's STOP, or the runner's decision with the other STOP state (GPT's case among them).

**The launcher's exit code** (A6.10's part-B requirement 2, which A6.11's requirement 3 repeats):
- **Met in part A, for every run with a capture:** the record gives the exit the runner saw, and the closing is matched to it exactly, not to the set of exits the launcher step allows.
- **Not met:**
  - the record is written by the runner from the launcher's exit status, not by the launcher into `run-status.json`;
  - it is not authenticated until part B attests the capture bundle (part-B requirement 1 below);
  - a run the launcher refused before creating its capture has no record, so its closing is read as a run without a capture (an interruption, classed unknown);
  - a capture without a record still falls back on `possible_exits`.

**Finding 2: an unestablished cause is classed unknown.**
- **The defect:** with no capture, any interruption was accepted, and the STOP cause the log names decided the burden class. Changing `operator` to `launcher_error` moved a STOP cut from `operator` to `launcher_infrastructure`.
- **The fix:** `closing_check` also says whether the closing's cause is established: by the runner's record, or by a capture without one whose decision, without a STOP file, is exactly that closing.
  - **Stopped blocks:** a STOP cut accepted without that (no capture, or a capture that cannot tell) is classed unknown, whatever the log names. The resolver reports its attempts' `stop_cause` as "unknown", so `summarize` counts them under `unknown`.
  - **Cancelled blocks:** nothing needs to change. Every cause such a closing can name without a capture is in the class `interruption` (`CAUSE_CLASS`), so the log cannot choose among classes there.
  - **`analyze.py`** reports no class.
  - **A consequence:** no runner decision names an operator, so an operator's STOP cut is classed unknown in part A. `STOP_CUT_CLASS` keeps the operator class for evidence that may establish one (part B).
- **Tests:** `UnknownClassTests`, GPT's case. Block A has no capture and is stopped under `operator`, then under `launcher_error` and `isolation_failure`: each is classed unknown in the attempts and the summary, in-process and on the command line. `MissingDecisionRecordTests` covers the other way in.

**Choice 9: `resolve()` is not authoritative.**
- Its docstring says so, and its output is marked `"attempts_source": "in_process"`.
- `stage1_record.py`'s command line marks its own output `"stores"` (a Stage 1 schedule, built from its stores) or `"attempts_file"` (any other schedule).
- `stage1_record.official_stage1_record` accepts only `"stores"`, under this contract and schema. Nothing in the repository reads a Stage 1 record yet; every reader that will (the analysis, the report) checks it (part-B requirement 3 below).
- **Test:** `OfficialRecordTests`.

**Existing tests changed where a rule changed:**
- the fixtures give hand-built attempts `runner_options`: a recorded decision for each run the runner decided, and none for a block an operator's STOP cut;
- A6.8's class test and A6.9's B7 test now expect `unknown` for an operator's STOP cut. G6's test uses a `launcher_error` STOP, so that it still tests a class the runner establishes;
- the tests that read `runner_decisions` read `runner_options`. A6.9's test of malformed attempts covers the new shape: a list, an empty list, an integer for the boolean, two recorded decisions, an extra key;
- the contract tests expect v7;
- A6.11's matrix and merged-store tests carry the runner's records. Without its STOP file, the merged store now refuses the record that says the runner saw one.

**Corrections of earlier text (the text itself is unchanged):**
- A6.11, the contract (line 1829) and F2 (line 1845): the attempts carry `runner_options`, not `runner_decisions`; `CONTRACT` is v7, not v6.
- A6.11, F2's fix (line 1841): "the store's STOP file: both with and without it when the store holds one, since the STOP may have been written after the run" is withdrawn (finding 1). Only the runner's record says whether it saw a STOP file. `merge` still writes `sealed/STOP` into the merged store (line 1845), now only so that `analyze.py` can check a record that says the runner saw one.
- A6.11, F2's tests (line 1846): every case now carries the runner's record, and every relabelling is refused, not only an operator's STOP over a proven cause.
- A6.11, design choice 1 (line 1945; GPT's choice 7): `possible_exits` now checks a record's exit, gives 22 alone for a sandbox failure, and decides the closing only for a capture without a record.
- A6.11, design choice 2 (line 1946; GPT's choice 8): withdrawn. GPT: "The absence of timing information is a reason to refuse an ambiguous classification, not a reason to accept whichever classification is convenient."
- A6.11, design choice 3 (line 1947) and A6.10, design choice 4 (line 1807; GPT's choice 4):
  - with the runner's record, a missing `run-status.json` allows exactly the recorded closing;
  - without one, any interruption is still accepted, but classed unknown unless the capture establishes it (finding 2).
- A6.11, design choice 4 (line 1948; GPT's choice 9): `resolve()` is now explicitly not authoritative, and only the command line's record is official (choice 9 above).
- A6.11, part-B requirement 3 (line 1958): partly met in part A, as stated above.
- A6.11, "Not done" (line 1962): a missing record now allows an interruption classed unknown, and only when the runner's record is missing too.

**Design choices the owner's decisions do not settle (for review):**
1. **The writer is a separate function.** `after_run` stays pure: the readers recompute it, and a reader must never write into a store. `record_decision` and the `after-run` command write the record.
2. **No record without a capture.** A launcher that refused before creating its capture leaves nothing to bind a record to. Such a run is read as one without a capture.
3. **An unrecorded capture's fallback.** `after_run` over the exits that leave it, never with a STOP file. An interruption it cannot explain is accepted, classed unknown, as the orchestrator directed. GPT judged accepting such interruptions reasonable, and accepting their attribution not.
4. **An earlier run's record changes nothing.** A run that continued reads the same with or without a record, and a block closed at a run with a later capture is refused. So a missing record is only ever consequential for the last captured run.
5. **The class is forced only for STOP cuts.** A cancelled interruption's possible causes all share the class `interruption`.
6. **`attempts_source` and `CONTRACT` v7.** An added top-level field; the schema name is kept, as A6.8 kept it for v6.

**Part-B requirements recorded here (they add to A6.9's, A6.10's and A6.11's):**
1. **The runner's decision record is in the attested capture bundle.** The workflow calls `stage1_dispatch.py after-run` with the store's STOP file after every launcher exit. The record (`runner-decision.json`) is archived and attested with the capture, so it cannot be added, edited or removed afterwards.
2. **The launcher's exit code from the launcher.** The launcher also records its exit code in the capture itself (A6.10's requirement 2), so a record and the launcher's own value can be compared. A run the launcher refused before creating its capture gets an authenticated record of its exit too.
3. **Only official Stage 1 records are read.** Every reader of a Stage 1 record (the analysis, the report) refuses one that `official_stage1_record` does not accept.

**Not done, or open:**
- In part A the decision records are not authenticated. Removing the last run's record turns GPT's case into an interruption classed unknown, still accepted; part-B requirement 1 closes this. Editing a record is refused only when it contradicts its capture or the store.
- An operator's STOP cut is classed unknown until evidence establishes it.

**Tests:** `live/test_stage1_a612.py`, 9 tests in 6 classes, named by finding above. The live suite has 549 tests (540 at `654f144`); it passes with no skipped test.

**Broken on purpose (`PYTHONDONTWRITEBYTECODE=1`, the whole live suite, each rule broken alone in a copy of the worktree):** 165 rules, A6.11's 146 and 19 for A6.12.
- **A6.11's 146:** its 147 less one, `a611_stop_file_ignored`, retired because it broke the reading of the STOP file both ways, the rule A6.12 removes. 17 of the 146 were moved to the code that now holds them: the closing rule, the runner options `stage1_inputs.py` records and the resolver reads, `possible_exits`, the inputs' STOP file, and the contract.
- **A6.12's 19:** finding 1 (13: the record read, ignored or read leniently, each of its checks, the writer, the `after-run` command, the sandbox's exit 22, a closing after recorded runs, a recorded run read as untold), finding 2 (3) and choice 9 (3).
- **The pass:** 162 of the 165 caught. Three survived.
  - **Two are A6.11's equivalent mutants**, for the reasons A6.11 gives: `stop_file` compared by `!=` (a `stop_file` that is not a boolean is refused first), and the terminal error compared by `!=` (both sides' types are checked first).
  - **The third broke a branch that was unreachable**, `a612_last_unrecorded_established`. In `closing_check`, once every run is read, an interruption after a last run without a record was accepted, its cause not established. To get there, the last run must have continued, so it has a capture. And an interruption after such a run is already accepted, its cause not established, when the rule reaches that run: a capture without a record whose decisions continue cannot tell why the block stopped. The branch was removed (`f6dd295`) and the mutant retired. The docstring now says where the rule acts.
- **The re-run against the new code:** the 12 rules that touch the closing rule, each caught:
  - A6.9's four (an inexact match, a cause only a capture shows, a `completed` block with a run without a capture, a capture after the closing run);
  - A6.10's three (any `stopped` closing, an operator's STOP, a missing record read exactly);
  - A6.11's missing record allowing any closing;
  - A6.12's three: a closing after recorded runs (now an interruption accepted where the log should complete the block), a recorded run read as untold, an untold closing read as established;
  - the resolver's closing check.

  The other 152 ran against code that differs only by the unreachable branch, so their results stand. The live suite has 549 tests and passes with no skipped test.
- The mutation script and its lists stay in the builder's scratch directory; they are not committed to the repository.
