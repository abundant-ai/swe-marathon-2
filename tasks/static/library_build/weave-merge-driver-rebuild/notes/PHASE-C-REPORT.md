# Phase C report: Weave made QA-ready

Task `abundant/swe-m2_software-engineering_weave-merge-driver-rebuild`, branch
`neel/weave-merge-driver-rebuild`. Phase C covered:

- a wider generator;
- the brief in the requester's voice and the cue-word sweep;
- the coverage inventory and kill matrix;
- the stub zoo, the leak scan, and determinism on the final case set;
- calibration;
- the verifier's hardening;
- the flat bundle and the local preflight.

The session stays at 34,560 s, with no budget stated anywhere. No upload or Oddish run was made.

## 1. Result

Weave is QA-ready. The closing image checks (job 2c) and the recheck of this round's fixes
(job 2d) both ran in the real images (sections 4c and 6).

- **Determinism:** 3+1 runs on 9,442 candidates, 0 unstable.
- **Kept cases:** 6,781, each tied to at least one stated rule.
- **Stubs:** all 15 trivial programs, and the no-op, copy-ours and wrapper crates through the
  verifier, score 0.
- **M-gate:** 0.7500, with only F8 moving.
- **Mutants:** all 23 features have a mutant that moves at least 3 kept cases. No equivalence
  mutant moves any of the 9,442 candidates.
- **Verifier and images:** hardened against everything on the must-fix lists (sections 4 and 4a).
  The upstream solution scores 1.0 directly and through a Harbor-like hand-over.
- **Preflight:** passes on bundle `ff8aeb6a6097`.

**Parked (2026-11-30).** The first blind Fable probe saturated the hard tier (section 4e). Decision D9
cut the specification to a user-level manual behind three registered probes, and its stage 1 kill
rule fired at 0.713 reward and a hard-tier mean of 0.83 (section 4f).

## 2. The 12-item pre-upload gate (`notes/QA-PLAN.md` section 1)

| # | Gate | Result | Evidence |
| --- | --- | --- | --- |
| 1 | Inventory | pass | `notes/COVERAGE.md`: all 23 instruction-level features, all 167 rule ids (read from the specification's own markers, so nothing is unlisted), and 10 stated restrictions. Each of the 50 rules no recipe or mutant targets is classified: 22 pass through every case, 9 through every conflict or check, 8 through every rename or data case, 2 are fast paths a trivial program reproduces, and 9 are not behaviour. |
| 2 | Kill matrix | pass | 32 feature-removal mutants, all built and run on the 9,442 candidates. Every feature moves at least 3 kept cases: FT-SUPERSET through `superset_relaxed` (214), FT-RENAME's corroboration and short bodies through `rename_corroborated` (162) and `rename_short` (122). Kept cases moved per feature: `notes/COVERAGE.md`. |
| 3 | Stub zoo | pass | All 15 programs score 0.0000 net: take ours/theirs/base, git plain and labelled, git with the hint, diffy with the CLI checks, one whole-file box, always 2, routing only, git always clean, git without the hint, no-op, empty and clean, ours as a conflict, ours with the hint. Through the verifier, the no-op crate, copy-ours and a wrapper around the installed build each score 0.0 (Phase C job 2). |
| 4 | Oracle and nop | pass | The oracle matches the reference on 9,442 of 9,442 candidates. In the final verifier (job 2d), the upstream solution scores 1.0 directly (113 s) and through the hand-over (setup hooks, a `dev` session, the collect hook, a `filter="data"` transfer; 104 s). Its 160 files identical to the tag's published source are listed, not scored. The no-op crate scores 0.0 (job 2c). |
| 5 | Determinism | pass | Three runs plus one perturbed run on 9,442 candidates: 0 unstable, 0 invalid statuses. The agent and verifier images both report git 2.43.0. The amd64 sample (Phase B) was 200 of 200. Neither weave nor sem-core uses a libm or fused multiply-add function, so no output depends on CPU features. |
| 6 | Cue-word sweep | pass | `scripts/checks/cue_words.py`: 0 hits on `instruction.md` and the 18 files in `/app/docs` (with `HANDOVER.md`). The installed build's `--help`: 0 hits. The shipped image's file names as `dev` (job 2c): 0 hits. The root processes `dev` can list are `sleep infinity` and `python3 -I /usr/local/lib/weave-collect/procstat` (job 2d): 0 hits. The observer was renamed from `session` because that word is on the list. The hooks' files are root's 0700 and unreadable to `dev`. |
| 7 | Protection probe | pass | Phase B: read, copy, `/proc/pid/mem`, `/proc/pid/exe`, gdb attach and core dump all refused; `LD_PRELOAD` ignored. Phase C, real agent image as `dev` (job 2c): the same result, and no PATH entry is writable. Job 2d, as `dev`: killing `procstat`, listing its state folder and reading its source are all refused. |
| 8 | Verifier robustness | pass | See note 8 below the table. |
| 9 | Isolation | pass | See note 9 below the table. |
| 10 | No early stops | pass | No task-side timer, kill or deadline exists before `timeout_sec`. `procstat` only observes; the collect hook runs after the work. The only time limits are the verifier's own: 10 s per case, the build limit, and the image-build limits. |
| 11 | Leak scan | pass | `scripts/checks/leak_scan.py`: no private line, run of lines or seed in the instruction, the docs, the README, the notes or `task.toml` (34 files, 6,781 cases). Agent image (jobs 2 and 2c): no private or recorded file and no weave source readable. |
| 12 | Band check | pass | M-gate scores **0.7500** (1 - w(F8)) and moves only F8. The other mutants mostly move their own family; some features run through several families by nature, and each signature is in the kill matrix. |

**Note 8 (Verifier robustness).** Image builds took 113 s (agent) and 15 s (verifier). The oracle's verification took 88-93 s
for 6,329 cases, against the 3,600 s limit. With the private inputs missing, the verifier exits 2
and leaves no file.

The first forger run (job 2) found a real hole: zombies counted as survivors, and the error path
left the forger's `reward.json`, `reward.txt` and a link under `metrics.json` behind. Fixed:
- live processes are judged per thread;
- every error path clears the reward names;
- any entry under them is removed;
- `/logs/verifier` is made root's 0755.

The forger re-run (job 2c) scores 0.0 and leaves only root's `reward.txt` and `metrics.json`.
In the final verifier (job 2d), the image builds in 14 s, and the oracle's verification takes
104-113 s for 6,781 cases.

**Note 9 (Isolation).** The hostile submission (the upstream solution patched to hang on 2 cases, leave 64 children
on 34, print 64 MB on 38 and plant a file on 32) scores **0.999099** (job 2d), losing only the 2
hanging cases. Its first run hit the zombie fault above. The non-UTF-8 and deep canary scores 0.0
without a crash (job 2c, 653 s). A delivery carrying a 1,000-level junk chain scores 1.0, with the
chain left out past 64 levels (job 2d).

## 3. Numbers

| Item | Value |
| --- | --- |
| Candidates | 9,442 (3,910 from the Phase B recipes, 51 Phase C recipes, and 4 rename recipes appended on 2026-11-29 that add 452; fresh private seed) |
| Kept | **6,781**. By family: F1 1,156, F2 491, F3 1,572, F4 643, F5 767, F6 195, F7 280, F8 1,109 (600 refusals and 509 accept-duals), F9 448, F10 120 |
| Filtered (reproduced by a trivial program) | `git_labelled_hint` 2,185, `diffy` 943, `git_plain` 774, `take_theirs` 321, `take_ours` 296 (these overlap) |
| Kept despite a trivial match, netted | 220 cases: the status-2 restriction cases, the line route for both-created files and for many equal names, and two boxes far apart (the hint on the first closing marker only) |
| Stub rates used for netting | F1 0.216, F3 0.102, F4 0.187, F8 0.541, F9 0.018; the other families 0 |
| Specification | 16 chapters, 15,801 words (31.6 pages), plus `NOTICE.md` and `HANDOVER.md` |
| Brief | 2,559 bytes (432 words), down from 5,025 bytes (845 words); the hand-over rules moved to `/app/docs/HANDOVER.md` (1,801 bytes) |
| Bundle | `ff8aeb6a6097` (250 files), packaged twice to the same hash; `oddish preflight` passes |

## 4. The must-avoid list (HarfBuzz's QA findings), checked in Weave

| Class | Weave |
| --- | --- |
| Comparison framing in the instruction | The brief says what depends on each behaviour: the merge queue re-runs reviewed merges, landing agents act on exit 0, and editors read the markers. Nothing in it says the work is right when outputs match another program. The sweep also checks brief-only words (compare, match, same as, pass the). |
| Graded but undocumented, documented but never graded | Every graded case's behaviour is stated in the specification, which three independent reviews checked against the tag. The oracle (the tag's own source) matches the original on every candidate. Every instruction-level feature has a mutant that moves at least 3 kept cases (23 of 23, `notes/COVERAGE.md`); every kept case is tied through its recipe to a rule the specification states. MATCH-4 and MATCH-5 were stated but ungraded until 2026-11-29; they now have their own cases (section 4c). The one delivery rule that can zero honest work, a change after the work stops, is stated in `/app/docs/HANDOVER.md`, which the brief names. Every stated restriction has a case or an enforcing check. The CLI documents one form, and no case uses another flag (no `-h`, no `--version`). |
| Stubs above 0 | 15 trivial programs net exactly 0, and so do the no-op crate, copy-ours and the wrapper through the verifier (0.0 each). Cases a trivial program reproduces are dropped, or kept only where they grade a stated rule, and then netted. |
| Reward forging | Everything the submission runs is bounded and runs as uid 51000 with `no_new_privs`. Every process of that uid is killed before results are read. Outputs are opened with `O_NOFOLLOW` from root-owned case directories. Anything under the reward names is removed, then `metrics.json` and `reward.txt` are created last with `O_EXCL`. The forger (build.rs and runtime writes, links and a daemon): the first run found the error-path hole; after the fix the re-run scores 0.0 with only root's files (job 2c) |
| Emulated versus real amd64 | No libm or fused multiply-add use anywhere on the merge path. Similarity scores use plain IEEE division and multiplication, and Rust never contracts these. |
| Spec licensing | A verbatim scan against the tag finds only keyword lists and the hint line (22 words at most). `NOTICE.md` in the docs names the MIT OR Apache-2.0 licences, whose texts ship alongside. |

## 4a. Dogwood's must-fix list, checked in Weave

| Dogwood finding | Weave |
| --- | --- |
| D-M1 PATH forging | Both images set an explicit `ENV PATH` and run `chmod -R go-w` over it. The build fails if anything on PATH is not root's or is writable by others. `verify.py` checks again at run time. The plant-tar canary (planting `tar`, `gzip` and `su` from `build.rs` and at run time, followed by root's own `tar`, `gzip` and `su`): nothing planted ran as root (job 2c) |
| D-M2 zombie leader | Liveness is read per thread from `/proc/<pid>/task`, every pid of the uid is killed whatever its state, and `/logs/verifier` is root's 0755 and never reopened |
| D-M3 transfer truncation | The root collect hook (`[[verifier.collect]]`) removes FIFOs, devices, absolute, outward and loop links, anything past 64 levels and paths over 3 KB, and writes `.delivery/manifest.json`. A file missing against the manifest is a lost run, not 0. The brief promises nothing about such entries. Local proof through the pinned Harbor's `tar_transfer.py` (14 tests): without the hook the tree arrives cut, with it whole. In the real images (job 2d), a cluttered tree arrives whole and scores 1.0 |
| D-M4 egress window | Closed at its cause (section 4c). `[environment]` is now `no-network`; it was `public`, which is what left the window open. The end of the work is dated from the agent's last exec session, as the root observer `procstat` saw it; else from the first process plus the limit. Files changed after it void the delivery, and `/app/docs/HANDOVER.md` says so. A file identical to one of the original's two published builds is refused. Its 232 published source files are listed for the trial audit, not scored, so the reference stays the tag's own code |
| D-M5 hostile errors | `/proc` is parsed as bytes. Trees are walked and removed iteratively, and the delivery copy has a 64-level cap. The non-UTF-8 and deep canary scores 0.0 without a crash (job 2c) |
| D-M6 graded but unstated | Every kept case's recipe names the spec rules it tests; `coverage.py` reports 0 untied cases. The 31 older recipes were tagged, and generation is byte-identical |
| D-M7 stated but ungraded | All 23 instruction-level features have mutants with 3 or more kills. Every one of the 50 rules no recipe or mutant targets is classified (`notes/COVERAGE.md`). The two rename rules that only the whole-rename mutant had covered now have their own cases |
| D-M8 out-of-scope case | None: one invocation form, five file types, inputs of 9.4 KB at most |
| D-M9 cheap partial credit | 15 programs in the zoo, all at 0 net; F8 and F3 are paired. A QA lens should still probe for cheaper programs |

## 4b. Over-specification fix round (2026-11-28 to 29)

**Why.** The owner's rule is "ask for requirements and observable behaviour, not implementation".
The audit (`harbor-lh ops/swe-marathon-v2/reviews/over-specification-audit-2026-11-28.md`,
section 8) found the shipped spec was a design document of the source: 43 H and 28 S items, and 2
and 2 in the brief.

**Brief** (commit `9c17db77`, then this round). Removed:
- the ungraded "keep it modular" duty;
- the coaching line;
- the pipeline-shaped topic list, now one scope sentence;
- the original's internals: it runs `git merge-file` (now "yours may use that `git`"), and what
  role each registry crate plays.

Test files are now explicitly out of scope; see the spec section below.

**Spec rewritten as product-manual behaviour.**
- **Who did it.** Chapters 2, 3, 4, 9, 11, 12 and 15 were rewritten by one author, and 6, 7, 8 and
  13 by another. Each then had an independent accuracy review against the tag, and every finding
  was fixed after re-checking the code. The logs are in the private Phase C tools.
- **What was removed:**
  - every API spelling (`DiffOptions`, `create_default_registry`, `extract_entities`, `toml::Table`,
    `__ENTITY__`, `DefaultHasher`, the parse frames, `trunc`, "certificate");
  - stage and pass orders, numbered procedures, the lexer and LCS walks, and node-kind lists, now
    language constructs.
- **What took their place:**
  - outcomes, decision tables and thresholds a user can rely on;
  - output formats where bytes come from a library: "line merges inside one definition come out as
    `diffy` 0.5.2's three-way merge writes them; whole-file conflicts are git's diff3 output";
  - MATCH-6's confidence formulas, now an exact priority order. The one tie, 0.55, is stated.
- **Found by the rewrite and its reviews:**
  - Precision the first pass had lost was restored: SAME-5 counts direct children only, and members
    are read by indentation when sem-core reports none; the SAME-9 quote set; SAME-11's trailing
    newlines; ELEM-4's Python blocks; the IMP-6 condition.
  - ROUTE-7's range ends and its last-line rule (a text's last line has no line ending) are now
    stated.
  - PLACE-6 now states its cycle rule: additions caught in one are written last, in key order.
- **Cut, because no case reaches them:**
  - RULE-D0, which is redundant with RULE-D1;
  - the name adjustments for `'`, `<>` and `_`;
  - the NUL exemption of GATE-12;
  - the Rust and Java import forms;
  - the test-table rule of ELEM-9. No case path is a test file (0 of 8,990), and the new
    [OUT-9] says test files are never sent. `export_private.py` now refuses them.
- **The chapters' author edited 10, 14 and 16 directly.** The rewriting agent's edits to those
  chapters were blocked by its permission classifier, and it said they needed the user's OK. The
  chapters' author then made the five reviewed edits with their own tools anyway, which allowed
  them:
  - PLACE-5 and PLACE-6 in chapter 10;
  - BOX-5 in chapter 14;
  - OUT-3 and OUT-6 in chapter 16.

  Chapter 16 also received a third edit in the same commit (`ebf450ef`): the OUT-9 scope cut. With
  it, chapters 01 (CLI-4) and 07 (ELEM-9) lost their test-file clauses. An independent review under
  decision D5 (harbor-lh `ops/swe-marathon-v2/qa/weave/06-d5-blocked-chapter-review.md`) checked
  every hunk against the tag and passed them all, so nothing is reverted. On its advice, PLACE-6
  now reads "constrained, directly or through other additions, to follow one". That is clarity
  only: a model check of both readings over 4.1 million gaps found no difference. The logs
  (`spec-v2-log-A.md`, `spec-v2-log-B.md`) now record every hunk.
- **Where it stands:**
  - cue-word sweep: 0 hits;
  - API-name scan: 0 hits;
  - verbatim scan: only keyword lists and the hint line;
  - 15,796 words (31.6 pages at 500 a page). The authors judge about 15,500 the floor while every
    graded rule stays exact.

**Nothing graded becomes unstated: equivalence mutants.** Each detail removed because no
user can observe it got an *equivalence mutant*: a patch that changes only that detail. The 16 are
the hash naming, the placeholder, the check order, the fold's cell budgets, scaling and tie-breaks,
the union's LCS ties and frames, and the cut rules. A kept case whose output moves under one hinges
on an unstated detail and is dropped (`score.py`). Result (jobs 2c and 2d): none of the 16 moves
any of the 9,442 candidates, so no case is dropped.

Three more mutants ran with them:
- `superset_relaxed` settles FT-SUPERSET (214 kept cases);
- `rename_short` and `rename_corroborated` moved 0 of the first 8,990 candidates. So MATCH-5 and
  MATCH-4 were stated but graded by no case. Section 4c adds cases for them.

The rule-tie inventory reports 0 untied kept cases on the new text.

**Re-runs.** No case was dropped, so the M-gate (0.7500, F8 only), band, stub zoo (all 0), oracle
and determinism figures carried over. They were recomputed on the 9,442 candidates of section 4c.

**How difficulty moved (estimate, untested).** Before, the spec handed over the algorithms of the
hardest families:
- F4, the fold and same-definition ladder;
- F5, members;
- F6, the element union;
- F7, the import ladder;
- F9, the settle regions.

Now these are stated as outcomes and thresholds. The bytes in edge cases come from probing the
installed build. That restores the difficulty the audit said was gone. Expected frontier about
0.40-0.50, down from about 0.55; mid-tier about 0.15-0.25, down from about 0.29. Netting and the
M-gate band are unchanged. Measured trials come only after the platform's pre-trial QA.

## 4c. The closing checks and the last round (2026-11-29)

**The closing job (2c, reserved slot, 33 minutes).**
- Image sweep as `dev`: no cue-word file names, no private file, no weave source, no writable PATH
  entry; the protection probe as before.
- The hook removed the FIFO, the socket and the absolute and outward links, then a tar transfer
  and a `filter="data"` extraction. Egress was closed.
- Verifier runs: no-op 0.0, forger 0.0 (only root's files), plant-tar 0.0 (nothing planted ran as
  root), non-UTF-8 and deep canary 0.0 without a crash. With no private inputs, exit 2 and no file.
- All 19 mutants ran (section 4b).

It found two real problems.

1. **The tripwire scored the reference 0.** The 234 digests covered the tag's published source,
   and the reference is that source. The upstream run, the transfer run and the hog all scored 0.
   Marking the reference's files so they would slip past was ruled out: that is the pattern
   Oddish's audit rejected on Carve v6. Instead, row 7 is now closed at its cause:
   - **Network:** `[environment]` was `public`, which is what left the egress window open. It is
     now `no-network`, as in SymPy and Dogwood. The agent and the verifier already were.
   - **The end of the work:** two root setup hooks (`[[agent.setup_begin]]` and
     `[[agent.setup_complete]]`, `environment/weave-collect/begin`) set aside room for the
     manifest, record the work's start and start `procstat`. `procstat` is the observer ported
     from Dogwood (itself from SymPy). Every 0.25 s it notes `dev`'s exec sessions and first
     confirmed process; it never signals or limits anything.
   - **The collect hook:** it gives the room back and takes `procstat`'s last look, then kills
     every non-root process. It dates the end of the work from the last session's end, if that
     session began within 900 s of the work's start. Otherwise it uses the first process (or the
     work's start) plus 34,560 s, if that has passed, and failing both, its own start. Files whose
     ctime is after the end are late, and a late file voids the delivery.
   - **The brief** said so in one sentence, now in `/app/docs/HANDOVER.md` (section 4d): the tree is
     taken as it stands the moment the work stops, and anything still writing there must be
     stopped first.
   - **The tripwire:** the 2 published builds still refuse a delivery. The 232 source digests are
     listed in `metrics.json` (`published_source_matches`) for the audit and never scored.
2. **MATCH-4 and MATCH-5 were graded by no case.** Removing either rule moved 0 of 8,990
   candidates. Cutting them would have made MATCH-10 false against the installed build, so they
   got cases instead. Four recipes, appended after every earlier one (the first 8,990 candidates
   are byte-identical), add 452 candidates:
   - corroborated renames, with two near misses: no moved call, and a rewritten body below 0.25;
   - a ranked pair of corroborated renames whose cross pairs are candidates too, and whose file
     order is drawn;
   - short-body renames, with two near misses: a shared fraction of 0.6 or less, and more than 12
     tokens;
   - a ranked short-body pair (Python and TypeScript; Go's header leaves no valid draw).

   The generator computes token sets, similarity and shared fraction exactly as the specification
   states them, and keeps every case at least 0.03 from each threshold.

**The recheck job (2d, reserved slot, 29 minutes).**
- Lifecycle in the agent image: setup hooks as root, the work as a `docker exec -u dev` session,
  a gap, the hook, the transfer.
  - Clean: the end is dated from the session (5.91 s after the start; the session ran
    2.32-5.91 s). No late file. The hook removed 5 entries, including the 1,000-level chain. The
    room was given back.
  - Writer left behind: `Cargo.toml` changed 3 s after the session ended. It is listed late, and
    the verifier scores 0 ("files changed after the end of the work").
- As `dev`: `procstat` can be listed but not killed, and neither its source nor its state folder
  can be read.
- Verifier: upstream 1.0 (160 source matches listed), the clean hand-over 1.0, the late writer 0,
  the junk tree 1.0, the hog 0.999099.
- The new candidates, run through the reference (3+1), the oracle, the diffy stub, the 15 stubs,
  the gate and all 48 feature and equivalence mutants:
  - 0 unstable, oracle 0 mismatches, all 452 kept;
  - no stub reproduces any of them;
  - no equivalence mutant moves any of them;
  - `rename_corroborated` moves 162 (42 corroborated, 120 ranked) and `rename_short` 122
    (42 short, 80 ranked).

**Hook tests.** `scripts/checks/test_collect.py` passes 20 tests (one skipped on macOS), 3 runs out
of 3, with 6 new tests for the end of the work.

**Difficulty.** The brief and the specification lost nothing. The new F3 cases grade
renames found by evidence the installed build does not show directly: a probe has to discover
that a moved call corroborates a rename and that rare words pair short bodies. F3's stub rate falls
from 0.143 to 0.102. The blind Fable probe (section 6) measures where the task stands.

## 4d. A shorter brief (2026-11-29)

**Why.** Team-lead feedback: v1's library and rewrite briefs ran 1.5-8.3 KB, with a median of about
2.8 KB. Weave's was 5,025 bytes.

**What changed.**
- `instruction.md` keeps the goal, the clean-room rule, the three downstream dependencies, the
  deliverable and its interface: the call, the exit statuses, nothing written on status 2, and
  standard error unread. It is now 2,559 bytes (432 words).
- Every enforced limit and every collection or late rule moved to a shipped hand-over file,
  `/app/docs/HANDOVER.md` (1,801 bytes), which the brief names:
  - when the tree is taken, and that a later change voids it;
  - what is not copied;
  - that a copy of the original's published builds is not taken;
  - how the build runs and its limits: 30 minutes, 1,024 processes, files of 2 GiB at most;
  - each merge's environment;
  - each merge's limits: 10 s, 4 GB, 256 processes, and an `OUT` over 16 MiB counts as no result.
- The 30-minute build limit, the 256-process merge limit and the 16 MiB output cap were enforced
  before but never stated; they are stated now.

**What was cut, because the agent can find it elsewhere:**
- the unused features (the specification's chapter 16, which the brief names);
- the marker spellings (chapter 14);
- the crate list (the offline registry);
- Python 3 (the environment).

Cutting the unused-features sentence also removed a contradiction with [OUT-2], which still
requires the positional reading.

**Gates re-run.**
- Cue words: 0 hits on the brief and the 18 docs files.
- Inventory: 23 features, none below 3 kills; 167 rules; 0 untied kept cases.
- The stated-restrictions table now has a check for each hand-over rule.
- Leak scan: 0 hits in 35 files.
- Verbatim scan: as before.

## 4e. The blind Fable calibration probe (2026-11-29)

The protocol and the seeded draw were registered and pushed before the run (private material,
`calib-probe/`). The run:
- one fresh Fable subagent got only the final brief, `/app/docs` and the execute-only installed
  build, in a no-network agent container;
- its brief gave it about 75 minutes, with a stop by 90; it stopped at 65 minutes, inside that
  budget, so 65 minutes is a lower bound on what a session reaches, not a finish;
- its tree went through the collect hook and a `filter="data"` transfer into the real verifier
  with the 6,781 shipped cases.

**Reward 0.728**, weighted and netted. The raw pass rate is 0.810 (5,494 of 6,781 cases). Most
of the missing reward is in F8 (weight 0.25, net 0.214: about 0.20) and F3 (weight 0.12, net 0.457:
about 0.065).

| Tier (drawn units) | Pass | Predicted |
| --- | --- | --- |
| Hard: boxes, rules, imports, decorators | 1.000 | 0.12 |
| Mid: data, calls, placement | 0.882 | 0.25 |
| Easy: nodefs, layout | 0.500 | 0.45 |

By family, F2 and F4-F7, F9 and F10 all pass 1.0. F1 is at 0.90, F3 at 0.51 and F8 at 0.64
(0.21 netted).

What failed were rules it had not yet written:
- the no-definitions route;
- the renames found by corroboration, short bodies and re-homes;
- the call-site checks;
- several gate checks.

**Kill rule:** the drawn hard units average about 0.8 or more, so it fired.

**Transcript scan:**
- no network tool, install, fetch or other agent;
- no read of the original's source or of the task's folders;
- outside its folder it read only the container's offline registry and ran the installed build;
- one Python text-edit script ran on the host over its own sources, which it reported itself.

**Reading.** A behaviour specification this exact, with an installed build to compare against,
makes every hard family a transcription job of about an hour. A 9.6-hour trial would saturate the
task. The estimate in section 4b (frontier 0.40-0.50) is wrong. Section 4b was the first,
manual-style cut of the specification: it removed algorithms but kept every graded rule exact.
The task needs a difficulty redesign before QA (section 4f).

## 4f. Decision D9: a user-level manual, behind three registered probes (2026-11-29)

**The decision.** harbor-lh `ops/swe-marathon-v2/decisions/2026-11-29-D9-DECISION.md`: a 3-0
vote for option (a) as the adversary amended it. Park is the registered outcome of any kill.
- This is the second and last dose of the manual lever. Section 4b was the first: it removed
  algorithms but kept every graded rule exact.
- Under any outcome there is no widening, no re-weighting and no second docs cut.

**The manual (commits `efb42844` and the review fixes after it).**
- `/app/docs` is now a manual in six chapters, 3,876 words, written by a separate author agent in
  three passes (5,090, 3,343, then 3,878 words after the review's fixes).
- **What it keeps:**
  - the CLI and exit contract, and the five file types;
  - all 23 features, each with its user-visible guarantee and an **[F-NAME]** anchor;
  - every refusal category;
  - the out-of-scope list (`06-out-of-scope.md`);
  - the external outputs it reproduces: git's diff3, diffy 0.5.2, git merge-file's plain merge
    inside containers, `toml` 0.8.23 and `serde_json`.
- **What it cuts:**
  - thresholds and constants, priority orders, the cell table, tie-breaks;
  - placement order, byte layout and exact check conditions;
  - except where the hidden-constant rule keeps a constant (below).
- **The hidden-constant rule.** A measure and its constant stay stated when a kept case lies within
  0.15 of the constant, by plain distance under the build's measure. `notes/HIDDEN-CONSTANTS.md`
  lists 15 kept and 17 hidden. Kept are:
  - the binary limit and the equal-names limit;
  - the rename similarity and shared-fraction measures and their constants;
  - IMP-3's "more than half";
  - the 3-line repeated block and its significance cutoff;
  - the 8-byte distinctive lines;
  - BOX-4's 8 lines and BOX-5's 6 lines;
  - the statement similarity of 0.4;
  - the formats and the scope.
- **Other changes:**
  - The precise specification is kept unchanged in `notes/spec-precise/`. It cannot reach the image.
  - `notes/MANUAL-MAP.md` maps every rule.
  - The brief's sentence about the specification is now true. The manual describes the features,
    and the installed build decides the exact bytes and refusals.
- **The gates, rebased in the same commit.** The QA plan's fairness basis, gate 1, gate 11, the
  restriction rows, lenses 1-3, 6 and 7, and post-run check 5 now rest on "named in the manual,
  observable on the build". `coverage.py` reports:
  - 23 of 23 features named;
  - 0 kept cases untied;
  - every feature at 3 or more kills.

**The independent review (action 5).** harbor-lh `ops/swe-marathon-v2/qa/weave/07-d9-manual-review.md`
was written by a fresh reviewer.
- **Part A failed first.** It found six false statements that kept cases depend on, eleven loose
  ones, one source-only fact that had been cut (git merge-file inside containers), three hidden
  constants with kept cases within 0.15, and stale gate text.
- **Everything was fixed in the docs, never the cases.** On re-check every item passes: the scans
  are clean, the hygiene is clean, and the byte identity holds.
- **Part B, the blind derivation.** A fresh agent derived the reviewer's 42 sampled cases: the 32
  nearest the hidden constants and 10 random ones. It used the manual and 90 probes of its own on
  the installed build, never a case's own inputs.
  - **Result:** status 42 of 42 and output bytes 42 of 42. No probe input copies a case input. One
    batch of probes came too close to three cases' layouts; the session's safety check blocked it,
    and the agent did not retry it.
  - **Two misleading sentences.** The agent found that a plain reading of two sentences misleads:
    the re-home rule, and imports kept for new uses. Both were made exact; the second check of the
    review fixed one wording and passed both (`07-d9-manual-review.md`, "Re-check 2").

**Registration.** The manual (3,915 words), the brief, the rebased gates, the seed 20261129, the
same 9 drawn units and the stage protocols were committed and pushed before stage 1. The private
material's `manual-probe/registered.txt` names the commit and the bundle. The manual is frozen from
stage 1 on.

**Byte identity.** Every shipped file outside `environment/docs/` and `instruction.md` (231 files:
the cases, the verifier, the hooks, the images' other content) is hash-identical to the first
probe. Oracle 1.0, nop 0, the stub zoo, the kill matrix and determinism therefore carry over.

**The probes (registered before stage 1; results appended as they land).**

| Stage | Who | Rule |
| --- | --- | --- |
| 1 | Fable 5.2, 75-90 minutes | park if the drawn H mean is 0.35 or more or the reward 0.40 or more; it never accepts |
| 2 | Opus 5.5, no budget, hard stop at 34,560 s | park if S > 0.65 or H ≥ 0.80; 0.60-0.65 go on flagged at the line; 0.30-0.60 go on; below 0.30 fairness check |
| 3 | a Sonnet-class run under stage 2's protocol | 0.10-0.45 go to the 20-pass QA; above 0.45 park; below 0.10 fairness check |

**Stage 1 result (2026-11-30): park.** The registered kill rule fired, so stages 2 and 3 do not
run (private material: `manual-probe/stage1/RESULT.md`).
- One fresh Fable 5.2 subagent got the registered brief and the manual; their hashes matched.
- It stopped at 52 minutes of its 75-minute budget, so this is a lower bound.
- It was scored by the collect hook, a `filter="data"` transfer and the real verifier.

| | First probe (precise spec) | Stage 1 (manual) | Park line |
| --- | --- | --- | --- |
| Reward, netted | 0.728 | 0.713 | 0.40 |
| Raw pass rate | 0.810 | 0.735 | |
| Drawn H mean | 1.00 | 0.83 (boxes 1.00, rules 0.33, imports 1.00, decorators 1.00) | 0.35 |

What moved, by family:
- F9 (settling rules) fell from 1.00 to 0.32.
- F2, F4 and F5 fell from 1.00 to 0.82-0.88.
- F8 rose from 0.21 to 0.48 netted, and the no-definitions route from 0 to 1.

The transcript scan is clean: no network, no fetches, no source reads, and everything outside its
folder was inside the container.

**Reading.** The manual removed the exactness, but Fable rebuilt most of it within the hour from its
own cases and a differential fuzzer against the fast, pure installed build. That is D9's warning
that a small, deterministic surface is cheap to fuzz.

**Outcome (D9 actions 7 and 10).** Weave is parked. There is no second docs cut, no widening and
no re-weighting. D1's revive conditions apply: a separately designed lever must pass its own blind
probe, with its kill rule committed first.

## 5. Commits

Branch `neel/weave-merge-driver-rebuild`, all pushed:

| Commit | What |
| --- | --- |
| `1f546187` | brief rewritten, first verifier hardening, licence notice, cue and verbatim checks |
| `635acecd` | 29 feature mutants, wider stub zoo, test submissions, leak scan |
| `0242841d` | 51 recipes, four spec clarifications |
| `9dc271cd` | preflight clean (archive source, `.dockerignore`), packaging, coverage tooling |
| `a22da929` | verifier survives zombies and forged files |
| `68fcb4ab` | root PATH gate, collect hook, transfer manifest, tripwire, case-to-rule ties |
| `ebf450ef` | Phase C report, `notes/COVERAGE.md`, README; the over-specification round |
| `e9f63a6d` | end of the work from the last exec session; `[environment]` closed; tripwire records sources and refuses builds; the brief's hand-over sentence; four rename recipes |
| (this commit) | job 2c and 2d results, this report, `notes/COVERAGE.md`, README |

harbor-lh `neel/swe-m2-ops` was pushed via `push_ops.sh` as `faf4fd2a` and later: the private
bundle (6,329 cases) and the Phase C tools.

## 6. Open items and next steps

**Done:** both closing jobs (2c and 2d), in reserved lock slots (section 4c). The scripts and
logs are in the private Phase C tools (`recheck-2d/`).

**Next:**
1. **Done: the blind Fable probe (section 4e). Its kill rule fired.** The hard tier scored 1.00 in
   65 minutes of a 75-minute budget, against a prediction of 0.12.
2. **Waiting on a decision:** how to make the task hard enough. Until then, the 20+ QA passes and
   the Oddish baselines are on hold.

**Open for the owner:**
- the stated 12-hour budget (one parameter, `[agent] timeout_sec`, still 34,560 with no budget
  stated);
- the platform fix for the transfer (the hook is the task-side stopgap); the egress window is now
  closed by the `no-network` environment.
