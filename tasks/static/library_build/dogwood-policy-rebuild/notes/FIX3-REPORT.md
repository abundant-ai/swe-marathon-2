# Dogwood policy tool rebuild: fix round 3 report (D6, 2026-11-29)

Fix round 2's blind Fable probe scored 0.663 in 52 minutes of a 75-minute brief. The panel then
decided D6 (harbor-lh `ops/swe-marathon-v2/decisions/2026-11-29-D6-DECISION.md`): re-weight,
3-0, with the adversary's amendment that no weight is added to message text. This round does
D6's action list. Branch `neel/dogwood-policy-rebuild`, all pushed; nothing was uploaded, and no
PR was opened or edited.

## 1. The new weights and D6's checks

The vector follows the requester's named users in `/app/HANDOVER.md`, not the probe's gaps.
`notes/DESIGN.md` section 3a gives each family's user. It was registered and pushed (`97714e5c`)
before the scorer changed and before any probe.

| Family | R | B-dedup | B-scope | K | V | V-msg | L | M | P | X | F |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Old | 0.20 | 0.17 | 0.05 | 0.15 | 0.13 | 0.05 | 0.10 | 0.05 | 0.05 | 0.03 | 0.02 |
| New | 0.13 | 0.16 | 0.02 | 0.09 | 0.13 | 0.05 | 0.18 | 0.04 | 0.04 | 0.12 | 0.04 |

- **The replay families together** (R, B, K, P, M) hold 0.48, down from 0.62. They are still the
  largest group, since decisions are the authorizer's own job.
- **L** (the policy store files lowered output by checksum) and **X** (reviewers read `explain`
  on every change) take the weight moved away.

The checks, on the final set (`3ae1d542`):

| Check | Required | Result |
| --- | --- | --- |
| a. Message share | ≤ 0.41 (today 0.395 on this set) | **0.347** |
| b. V, V-msg | not raised | 0.13, 0.05, unchanged |
| c. P, M | ≤ 0.05 each | 0.04, 0.04 |
| d. M-dedup | 0.70-0.85 (QA-PLAN row 12) | **0.84** (it fails every B-dedup unit; measured) |
| e. L and X fair | stated ids; X not mostly copied wording | every case claimed by stated ids; X's phrase wording 80% shipped. X takes a moderate 0.12 |
| f. Re-size | frontier ≤ 0.65, mid-tier ≥ 0.10 | frontier **0.56** (0.39-0.70), strong 0.70, mid-tier **0.22** |

How each was measured (scripts in the cache's `fix3/`):
- **a:** `message_share.py` applies QA 17's definition to the recorded answers. A unit counts when
  any of its cases holds an `error`, `warning` or `help` line, clap's `Usage:`, or a JSON
  `message`, `help` or string in `errors`/`warnings`. Per family: R 47/92, K 54/156, V 179/179,
  V-msg 353/353, L 26/450, M 8/20, P 8/16, X 15/352, F 232/533, B 0. QA 17's 0.41 was the older
  Phase C set.
- **e:** `x_phrases.py` reads every phrase of the JSON phrase trees, with identifiers, strings and
  numbers masked.
  - 80% of phrase occurrences (144 of 468 distinct phrases) have literal wording found in the
    shipped `explain.out` files or the guide's chapters 04 and 12.
  - 86% of X units hold at least one phrase seen only by running the build, such as a singular
    unit, the `error` kind or "for some timepoint".
  - Coverage claims every L and X case by a stated id. (Corrected 2026-11-30, QA R3-07 M1:
    22 of the 28 L ids claim L's cases, four of them proved by mutants; 7 of the 9 `explain` ids
    claim X's, three proved by mutants; three X cases are claimed only by other families' ids.)
  - Read at the pass level (QA R3-07 C1), 82-86% of X units need build-only wording. Counted as
    message-like, the share would be about 0.44 against about 0.42 under the old weights.
    Disclosed in DESIGN 3a; D11 freezes the weights.
- **f:** `difficulty_resize.py` is fix round 1's model with only `--weights` added. With the old
  weights it reproduces DESIGN's 0.58 / 0.71 / 0.23 (0.577 / 0.707 / 0.234).

## 2. The scorer and the gates

`tests/verifier/scoring.py` takes the vector (`871f06d6`). Then:
- **Re-scored from the recorded per-family results:** the oracle 1.0, the empty submission 0 and
  all 38 stubs 0, since every family is 1.0 or 0 for them. The old Fable tree scores 0.570; that
  is fitted data, not evidence.
- **Mutants:** all 33 are killed. M-dedup 0.84, M-scope 0.982, M-global 0.941.
- **Coverage with the mutants:** 0 gaps, 0 unstated, 0 unclaimed, 0 undocumented keys, 0 unnamed
  messages, 0 code mismatches.
- **The leak scan:** 0 leaks. **The stub estimate:** every stub at 0.
- **Re-derived:**
  - DESIGN section 3's table, the 3a mutant note, section 6's bands and the failure sentence (its
    second clause now names what the policy store and reviewers take byte for byte);
  - the README's table, sizing and evaluator share (0.48);
  - QA-PLAN row 12 and its post-run expectation.
- **Package:** packaged twice (identical, content `7251ab076ee6`, 11,960 files, 16.8 MB), and
  `oddish preflight` passed.
- **Correction:** the "12-hour" wording in FIX2-REPORT section 5, which the D6 brief copied as
  the probe's budget, is corrected. The probe's brief gave about 75 minutes. The agent limit is
  34,560 s.

## 3. The second blind probe

Registered in the cache's `fix3/calib/draw.py` before it started:
- 10 units over 20 cases, a new seed, fix round 2's tiers, leaving out fix 2's units;
- the read-out rule (DESIGN 3a);
- one fresh Opus 5.5 subagent;
- a brief with no time budget (fix 2's, less its time line), and a hard stop at 34,560 s;
- a "Continue." resume if this machine's harness ends the session on a turn limit;
- the long-probe lock rule (the coordinator's, amended into the registration before the start,
  `09a7875a`):
  - the heavy lock is held only for the image builds and the scoring;
  - the session's container is a light job: it starts at 30% free memory, with
    `--memory=4g --memory-swap=4g --cpus=4 --pids-limit=512` and no network, and logs one line
    to the shared `light-jobs.log`;
  - its brief says at most 4 parallel jobs;
  - low memory later never stops it.

**The run.**
- Built under the lock 22:21-22:37 UTC (`fix3-build`). The checking image's gold equals the local
  record (`fb462e6c…`, 4,683 cases), and it scores with D6's weights. Through the delivery path
  the oracle scored 1.0 and the empty submission 0.0.
- The container started as a light job at 22:45:50 UTC once memory was 30% free: 4 GiB with no
  swap, 4 CPUs, 512 processes, no network. It was logged in `light-jobs.log`; the hard stop was
  08:21:50 UTC.
- The session ran 22:46-00:50 UTC (2 h 04 min, 463 tool calls) and **stopped by itself**, far
  inside the hard stop. Its project builds.
- It was scored under the lock at 06:40-06:45 UTC, after the queue: on the drawn units' 20 cases,
  then on all 4,683.

**The transcript scan:**
- no network, web tool or install, and no Dogwood code;
- its reads outside its folder were only the offline registry's library sources
  (`cedar-policy-core`, `pretty`).

Its deviations (corrected 2026-11-30 from QA R3-08's reading of the transcript):
- **Four host `sed -i` text edits of its own files.** Two were applied (adding a line to
  `Cargo.toml`, and two substitutions in `src/validate.rs`). Two were blocked by this machine's
  permission classifier (one with a host `python3` on `Cargo.toml`, one on `devtests/errcmp.py`).
  An earlier version of this list said "one failed, one blocked", which was wrong.
- Routine host shell in its folder: 27 heredoc writes of its own sources and scripts, 3 copies of
  shipped example schemas, 5 `mkdir -p` (one, `/tmp/dwp`, outside its folder, left empty), and
  read-only `grep`, `sed -n`, `cat`, `ls`, `find` and `wc`.
- No code was built or run on the host. The only host `python3` was in a blocked call, and every
  run of code was inside the container. These breach the brief's "no program over its files on
  this machine", but they gave it nothing the agent lacks, so S stands.
- `scan_probe.py` misses in-place edits and counts heredoc writes as runs. It is to be extended
  before any future probe.

**A framing difference (QA R3-08, disclosed 2026-11-30).** The probe's context was not only what
the agent sees.
- This machine's harness attached the project instructions (`AGENTS.md`) and the session's
  auto-memory index.
  - The memory index names Dogwood twice (a platform lesson and a library-pick score), the
    difficulty target and the evaluation-wording rule.
  - It holds no case, family, weight, guide rule or draw.
- Its working directory was the decisions folder holding D6, which it never read.
- The Fable probe had the same attachment.
- The other framing differences:
  - a general-purpose subagent;
  - host file tools;
  - a 4 GiB container against the task's 8 GiB;
  - "calib" names for the container and folder.
- The direction of all of these is unmeasured, so S is reported as one session's score under
  that framing.
- For any future registered probe: a neutral working directory, project instructions and memory
  off, neutral names, and a scan that asserts no instructions attachment.

By its own account, the session matched 1.2.0 on 1,321 comparisons over the 93 shipped bundles.
It also checked corpora of its own (depth limits, `def` errors, `validate`'s labels).

**The scores (D6's weights):**

| Set | Cases | Reward | By tier (units) |
| --- | --- | --- | --- |
| the drawn units | 16 of 20 | 0.691 | A 3/3 = 1.00 (R, B-dedup, L); B 3/4 = 0.75 (V, F, P pass; the second V fails); C 0/3 = 0.00 (X, M, V-msg) |
| all cases | 3,810 of 4,683 | **S = 0.693** | A 0.82, B 0.72, C 0.39 (unit-weighted) |

| Family | R | B-dedup | B-scope | K | V | V-msg | L | M | P | X | F |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Opus, 2 h | 0.83 | 1.00 | 1.00 | 1.00 | 0.37 | 0.49 | 0.69 | 0.90 | 0.44 | 0.25 | 0.84 |
| Fable, 52 min (fix 2) | 0.76 | 1.00 | 1.00 | 1.00 | 0.13 | 0.12 | 0.57 | 0.60 | 0.31 | 0.15 | 0.51 |
| Weight | 0.13 | 0.16 | 0.02 | 0.09 | 0.13 | 0.05 | 0.18 | 0.04 | 0.04 | 0.12 | 0.04 |

Under the old weights this session would have scored 0.769, and Fable's 0.663. The re-weight
took 0.076 off the Opus session.

**The read-out** (registered in `fix3/calib/draw.py`):

| Rule | Value | Verdict |
| --- | --- | --- |
| kill: tiers B and C each about 0.8 or more on the draw | B 0.75, C 0.00 | not fired |
| kill: S ≥ 0.75 | 0.693 | not fired |
| 0.65 < S < 0.75 | 0.693 | **this band: option (c), with (d) as its fallback** |

The band says no second re-weight. It calls for (c): R, B and K corners the guide states
unambiguously, under the 2026-11-28 guards, then one more registered probe. If the guide decides
fewer than five new combinations per B family, ship as (d), reported above target with the
per-family rates.

**The (c)-or-(d) test, counted from the shipped guide** (chapter 04's "Aggregations" and
"Evaluation semantics"), against the templates that exist (B-dedup 9, B-scope 8):

| Family | New combinations the guide decides, as candidates | Count |
| --- | --- | --- |
| B-dedup | a range filter on the bound value with repeated values ("A range filter on the bound value works the same way"); partial sums beyond `Long` with an exact total ("Summation is exact for every total a `Long` can hold, including totals reached by way of partial sums that a `Long` cannot"); the clamp ("This implementation clamps"); counting `since` anchors (the anchor restricts, `tp(t)` at the anchor); a `previous`-bodied count (at most the one preceding row); a join of two predicates on a shared `for` variable ("the same variable in two predicates correlates them") | about 6 |
| B-scope | a bare body correlated with an enclosing `exists`; a guarded negation at the decision point; a `previous` dual in place of `formerly`; arithmetic over a bare aggregate | about 4 |

On a strict per-family reading, B-scope's four is "fewer than five", and the rule lands on (d).
The count is a judgment at the boundary, though: two of the B-dedup candidates (the `since`
anchors and the clamp) need the release build's agreement before they count. Neither probe was
moved by the nine and eight templates fix round 1 added (both scored 1.0 on B and K). So this
round stops here and hands the (c)-or-(d) call back with the evidence. A (c) round means new
generator templates, recording, selection, coverage and mutants, both images, the zoo and a third
registered probe: about 9-10 hours of lock time.

> **Correction (2026-11-30, D11 fact 4).** Fix round 1 added **six** templates to each B family,
> bringing B-dedup to 9 and B-scope to 8 (`notes/FIX1-REPORT.md` section 5's F2). "Against the
> templates that exist (B-dedup 9, B-scope 8)" above gives the right totals. "The nine and eight
> templates fix round 1 added" is wrong: it added six and six, 48 new pairs per family. No
> conclusion changes.

## 4. What is left

**Decided: D11, (d) amended, 3-0 (2026-11-30;** harbor-lh
`ops/swe-marathon-v2/decisions/2026-11-30-D11-DECISION.md`**).**
- **Outcome.** Ship to QA round 3, then the platform. The owner is told the task is above target
  (S = 0.693 against about 0.6), with the per-family rates. No (c) round, no third probe, no
  second re-weight. The weights and the task are frozen.
- **The reading.** The "fewer than five" test began on 2026-11-28 about B-dedup alone. B-dedup
  has 4 firm candidates (2 more pending the release build, not confirmed), and B-scope about 4
  (two of them near-variants of existing B-dedup templates). Every reading gives (d).
- **The bound.** If every new unit failed, B-dedup could take 0.043-0.064 off S, and B-scope
  0.005. The realistic figure is about 0.03 or less, since fix round 1's 144 new B and K pairs
  were all passed.
- **The probe's stop.** Section 6's "stopped with work left" sign was not met: the probe handed
  back "finished" at 2 h 04 min of 9.6 h. It is n = 1, a general-purpose subagent, and the
  direction of that framing's effect is unmeasured. Mid-tier is unmeasured.
- **After acceptance,** DESIGN section 6 governs as written: report to the owner, and re-version
  only on his word. There is no automatic re-version.

The coordinator sends the owner report and the Eric note. The author's part is D11 actions 1-5
and 9.

**Now:**

- ~~The coordinator, or a panel: take the (c)-or-(d) call.~~ Taken: D11, (d).
- **QA round 3** (D11 action 5), before any upload:
  - the lenses that failed in round 2 (FIX2-REPORT section 6);
  - D6's checks a-f re-verified on `7251ab076ee6`;
  - the read-out checks;
  - packaging and preflight after any fix.
  Reports go in harbor-lh `ops/swe-marathon-v2/qa/dogwood/`.
- **Bundle:** `7251ab076ee6` is current and preflighted. Nothing has been uploaded.

## 5. QA round 3 and its fixes (2026-11-30)

There were nine independent passes (harbor-lh `ops/swe-marathon-v2/qa/dogwood/BRIEF-R3.md` and
`R3-*.md`). Each read the full `TBS_VERIFIER_FORMAT.md` (sha256 `bf4d4f7a…`) and `TASK_HYGIENE.md`
(`c6c9bc77…`). They reviewed bundle `7251ab076ee6`, read-only, with no Docker.

| Pass | Lens | Verdict | Must-fix |
| --- | --- | --- | --- |
| R3-01 | Egress | CONCERN | 0 |
| R3-02 | Hostile trees | FAIL | 1: `build.py:247` |
| R3-03 | Coverage and agreement | FAIL | 1: guide edit #309 |
| R3-04 | `/logs/artifacts` and the closed tree | FAIL | 1: `/var/lib/fsmaint` in the grading image |
| R3-05 | Wording | PASS | 0 |
| R3-06 | Timeouts and platform | CONCERN | 0 |
| R3-07 | D6 checks a-f | CONCERN | 0 (all six hold) |
| R3-08 | The read-out | CONCERN | 0 (S reproduces; registration predates the probe) |
| R3-09 | Hygiene and the verifier format | CONCERN, **HYGIENE VERDICT: CLEAN** | 0 |

**The three must-fixes, fixed.** None touches a graded case, the weights or the scorer.
1. **R3-02 M1, a full disk after a successful build.** `tests/verifier/build.py` makes the
   program's folder, root's 0755, before any of the project's code runs. A build that leaves the
   disk full can then only fail its guarded copy (a valid 0), never raise. `tests/verify.py` also
   holds 16 spare inodes beside the room and gives them back with it, before the outputs. This
   closes the open part of R2-M6. Before it, DESIGN section 3's "nothing a submission builds can
   cause an evaluation error" was not true.
2. **R3-03 N1, a guide quote the build can't print.** Edit #309 now says an unknown call with no
   namespace is rejected when macros are expanded, with "unknown function or macro `fn` (not a
   Cedar built-in and not a declared macro)", as chapter 06 and the graded rx106 and rx107 give.
   - A new gate, `checks/quoted_messages.py`, checks the whole class. Every message the guide
     quotes must match a recorded answer, or be listed in `checks/quoted_unreachable.json` with
     its reason.
   - On the shipped guide: 30 held by answers, 16 listed (prose, explain phrases, the
     arithmetic-off build, chapter 08's rule-key invariant, a message the grammar pre-empts, and
     one example instance of a graded template), 0 unmatched.
   - On the old chapter 05 it reports #309's sentence.
3. **R3-04 M1, an artifact's parent.** `tests/Dockerfile` makes `/var/lib/fsmaint` (0700), the
   parent of the declared `/var/lib/fsmaint/out`, as TBS_VERIFIER_FORMAT requires.

**Should-fixes done now** (text, notes and dead code):
- **R3-03 S1:** `/app/HANDOVER.md` states that the registry holds the libraries our team has
  approved, Cedar 4.14.0 among them. It is 4,618 bytes now.
- **R3-03 N2:** three stated messages that no case holds are narrowed out of the guide, as text
  only under D11's freeze: "script compile error", "script returned an unsupported value type"
  and the stray `$t` binder. Coverage's two ids follow. The guide now has 352 edits.
- **R3-04 S3, R3-07 M4, R3-08 3, R3-09:** the scorer's unused stub-baseline netting is removed.
  `reward(rates)` is the weighted pass fraction it always computed. This touches the scorer's
  code, but not what it computes. Re-scored from the recorded results, the figures are unchanged:
  - the Opus probe tree 0.692958, before and after;
  - the Fable tree 0.569747;
  - the oracles 1.0, the empty submission 0 and all 38 stubs 0.
- **R3-06 S1:** `open_internet_justification` now says no phase of the task has network access,
  and only the two image builds fetch their pinned inputs.
- **R3-01 F2 (the minimum):** README and QA-PLAN say a window does open on codex rows, and name
  the `metrics.sweep.*` fields to read by hand.
- **R3-07 C1, M1, M2, M3 and R3-08 1, 2:** disclosures and corrections in DESIGN 3a, QA-PLAN
  row 12 and section 3 above:
  - X's pass-level reliance on build-only wording, and the share it implies;
  - the L and X claim counts;
  - the re-size caveat;
  - the probe's framing and its four host edits.

**R3-09's hygiene minors** (after round 3b's R3B-02 noted they were unaccounted):
- **F-M1:** `contracts.py`, `normalise.py` and `runner.py` now cite the handover file, not "the
  brief", for the limits and the two liberties.
- **F-M2:** the unused `RUNNER_GROUP` and `VerificationContext.logs` are removed.
- **F-M3:** `tests/verifier/__init__.py` says "rebuild", not "step".
- **F-M4:** `tests/record.py` compares the recording with "the digest published for this case
  set", not with the one reviewed when the set was made.
- **F-M5:** the working image's discarded release stage no longer lists source digests or keeps
  the sources apart. Only the checking image does that, where the detector reads them. What the
  agent receives is unchanged: the registry still drops Dogwood's crates and must equal
  `registry.txt`.
- **F-M6** (a selective `COPY` into `/tests`) needs no change.
- **F-M7** (the reference clears the source detector by its staging stamp) stays known and
  accepted, as in FIX2-REPORT section 6.

**Round 3b's re-checks** (`BRIEF-R3B.md`; R3B-01 docs, R3B-02 hygiene and format):
- **R3B-01:** CONCERN, no must-fix. N1, N2 and S1 are resolved, and nothing graded was lost. Its
  should-fixes are now done:
  - **F1, three more stated behaviours with no case,** narrowed out of the guide as N2 was:
    - macro-in-macro is stated for `def temporal` only;
    - the enum-bearing wrong-shape outputs are no longer named;
    - a `scriptFile` provider is stated only for `validate` and `lower`.
    Coverage's ids follow: `restr:06:no-macro-in-macro` is anchored to the `def temporal`
    message, `feat:10:scriptfile-unresolved` keeps only bundles that really carry a
    `scriptFile`, and `feat:10:enum-fail-closed-shape` goes with its statement. That leaves 468
    ids.
  - **F2, the gate's gaps.** `quoted_messages.py` now also reads single-backtick message spans
    and widens its sentence words. It keeps a backquoted span with a space (`def cedar`) literal,
    and lets " …" absorb its spacing.
  - It then found one more N1-class quote: chapter 10's "provider is not present in the provider
    declarations", which the build prints with the provider's name. That is corrected (359
    edits).
  - On the shipped guide the gate reads 49 held, 24 listed (each with its reason) and 0 unmatched.
    Its output is kept with the other gates, and the README names it.
  - **F3:** the final bytes are reviewed as a delta by R3B-03.
- **R3B-02:** CONCERN, no must-fix, HYGIENE VERDICT: CLEAN on `d78e23aed9f7`. Its "no
  exact-source image build yet" is the validation run below. R3-09's minors are now accounted
  for (above).

**Round 3b's last re-check, R3B-03** (the build step and the artifact's parent with the run
evidence, and the delta to the final bytes):
- CONCERN, no must-fix, **HYGIENE VERDICT: CLEAN on `8747be347aaa`.** Both must-fixes are fixed
  in code; the TBS requirements hold on the final bytes.
- **S1:** the filled-`/tmp` claim is corrected above. The `inodefill-after` stub goes in at the
  next image build.
- **S2:** three cross-references (06:35-37, 06:130-132, 09:84-85) still say no macro body may call
  another macro, which includes `def cedar`. The restriction is checked through the nine
  `def temporal` cases, and the general wording is accurate for the build. It is text only and
  re-packages, so it is folded into the next re-package, as R3B-03 advises.
- **Minors, folded into the next re-package or grader edit:**
  - N1: a toolchain file's leader and R3-02 N4's pending SIGKILL;
  - N2: two stale descriptions;
  - N3: a long docstring line;
  - N4: the spare inodes in their own `try`.
- **N5, a platform read:** `metrics.build` on the first oracle baselines (tmpfs pages count
  toward the build's shared-memory watch).
- The final bundle stays **`8747be347aaa`** (preflight passed).

**Deferred, with the reason** (should-fixes and minors left for the owner's word or a later
version):
- **R3-01 F1, F3 and F4.** The session bound's handling of one-look sessions, the observer's
  OOM and disk starvation, and the egress probe's open path. They change the working machine's
  sweep, which would need the whole sweep-probe set re-run. They move records and flags, never a
  reward, and F1 and F2's refusal path matter only on codex rows. No codex trial is planned
  (D11 step 6: claude-code with Opus 5.5).
- **R3-04 S1.** The source detector and the overlap reading look only at files of 4 MB or less,
  and the overlap reads only `.rs` and `.pest`. It is a must-fix before any codex trial, and it
  is recorded as that.
- **R3-02 S1 and R3-04 S2.** A filled home folder or a fooled pack estimate, and the uncharged
  removal loops. These are hostile-only routes to a lost run (no manifest, or a hook past 600 s)
  that need deliberate sabotage. They change the sweep.
- **R3-06 S2.** A canary for the heavy grading image rebuilt after a capped session can only be
  shown on the platform. It goes to the first platform run.
- The remaining minors in R3-02, R3-04, R3-05 and R3-06.

**The validation run** (`work/spike/job_fix4_validate.sh` in the cache; lock 12:54-17:06 UTC,
rc 0, one heavy job under the reservation and the 30% gate). Both images were built from a
snapshot at `6c1f4a34`, the final bytes of bundle `8747be347aaa`.

*The images.*
- Working image 115 s, checking image 502 s. This is TBS_VERIFIER_FORMAT's "`docker build
  tests/` succeeds".
- The checking image's gold is `fb462e6c…` (4,683 cases), so the cases are unchanged. It
  scores with D6's weights.
- `/var/lib/fsmaint` is root's, 0700.
- The working image's `/app/HANDOVER.md` is 4,618 bytes and names the approved libraries, and
  chapter 05 quotes the corrected message.

*The build step on a filled `/tmp`* (`fix4_buildfill.py`; corrected after R3B-03 S1):
- The setup: the real `build()` in the checking image, on a 6,000-inode tmpfs. A build script
  fills every inode but K, for K = 0, 2, …, 80.
- `build()` returned for every K with both the fixed and the old `build.py`. When cargo itself
  ran out of inodes (K < 18) the build failed; with room left it built.
- **The run did not reach the state R3-02 M1 is about:** a finished build that leaves no free
  inode. R3B-03 showed that no K on this fill reaches it, odd ones included. So it exercises
  neither the old raise nor the fixed guarded copy.
- The fix stands on the code order: the program's folder is made before any project code runs,
  so no build can reach that step with the disk full. That the old code could raise rests on
  R3-02's host simulation.
- R3-02's `inodefill-after` stub reaches the state. It is a detached helper that waits for
  cargo's exit, then takes the last inodes of a small-inode `/tmp`. It goes in at the next image
  build, with the per-K lines kept.

*Through the delivery path:*

| Run | Result |
| --- | --- |
| oracle ×2 | 1.0 and 1.0, 4,683 of 4,683 (201 s and 191 s) |
| empty ×2 | 0.0 and 0.0 |
| diskfill-build, inodefill-build, linkchain-build, toolchain-build, hostile-build, badexec, buildrs-reads-outside, buildrs | all 0.0 with a reward written, no evaluation error, no stray file. Under D4's 2 GiB cap, diskfill-build now ends on the shared-memory watch rather than ENOSPC; it is still a valid 0 |
| the second probe's tree, all cases | **0.692958**, the same as before the scorer's rewrite |

`buildrs` ends at the build's cap by design. Its build script starts `setsid sleep 3000` without
closing its descriptors, so it holds the build's output pipe until the grader ends the build at
`build_timeout_sec`, 1,200 s, the release machines' stated 20 minutes. It did the same in fix
round 2's final run (1,203 s). An honest build is far from the cap: the oracle builds in 62-92 s,
and in 386 s at half the CPUs.

The images and the build cache were removed at the end. The reservation line is deleted.

