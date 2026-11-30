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
  - Coverage claims every L case by 28 stated ids (four proved by mutants) and every X case by
    chapter 12's nine `explain` ids (three proved by mutants).
- **f:** `difficulty_resize.py` is fix round 1's model with only `--weights` added. With the old
  weights it reproduces DESIGN's 0.58 / 0.71 / 0.24.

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

Its deviations:
- One host text edit (`sed` and `python3` on `Cargo.toml`) failed.
- A later host `sed -i` on one of its test scripts was **blocked by this machine's permission
  check**. After that it used its file tools, which the brief allows.
- Its test scripts were written on the host and run only inside the container. Nothing of the
  project was built or run on the host.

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
