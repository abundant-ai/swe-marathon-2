# Dogwood policy tool rebuild (single step)

Rebuild `dogwood` 1.2.0, the command-line tool of Dogwood, clean-room. Dogwood is the temporal
agent-policy language that AWS published in August 2026 (Apache-2.0, built on Cedar). Bedrock
AgentCore writes its temporal policies in it.

**What the agent gets and delivers.** In one session it works from the trimmed guide and an
execute-only build it can run but not read, and cannot read Dogwood's source. It delivers
`format`, `check-parse`, `validate`, `lower`, `replay`, `explain` and `schema`, with their human
and JSON output.

**Why single step.** The Phase A panel chose a two-step chain (1.1.2, then the 1.2.0 upgrade). On
2026-11-26 the owner set multi-turn aside ("we dont have to promote multi-turn"), so the task is
the single-step fallback that plan kept: the 1.2.0 rebuild, graded by the same verifier and
families. The two-step plan stays in `notes/` as history.

**Status (2026-11-29, fix round 2 done: ready for round 3 of the independent QA):**
- **QA findings:** round 2 returned NO-GO with ten must-fixes. Fix round 2 fixes all ten
  (R2-M1 taking shape (a), the accepted siblings' no-network environment) and every should-fix
  marked "do now", and prepares R2-S7 and S14 for the owner ask. Details are in
  `notes/FIX2-REPORT.md`; fix round 1's are in `notes/FIX1-REPORT.md`.
- **The material:** the working machine ships the trimmed guide in `/app/docs` and the handover
  file `/app/HANDOVER.md`, which states what our tools read, the copy rules and limits, and how CI
  runs `dogwood`. The brief (2,325 bytes, down from 7,749) states the goal and the deliverable,
  with no implementation advice and no session budget.
- **The case set:** the private set has 4,683 cases (2,327 units over 1,511 bundles). Every
  documented feature and stated restriction has its cases (469 ids, 0 gaps), every case traces to
  a stated rule, every stated code matches the graded answers, all 33 mutants are killed, and no
  trivial program (an engine with no history included) passes a unit.
- **Locally**, through a copy of the platform's delivery path: the final run on the 4,683 cases:
  - the oracle scores 1.0 twice and at half the CPUs, and the empty submission 0.0 twice;
  - every sweep probe behaves as designed;
  - all 38 stubs score 0.0 (the most any gets right is 538 cases);
  - the image's gold equals the local record;
  - the protection probe closes 12 of 12 routes.
  A blind calibration probe (one fresh Fable session, about 90 minutes, requirement-only brief,
  no network) scored 0.663 overall (3,097 of 4,683 cases) in 52 minutes. On the registered draw, tier A scored 0.67, tier B 0.75 and tier C 0.00, so the kill rule (tiers B and C each about 0.8) did not fire. B-dedup, B-scope and K saturate within the hour, which puts the predicted frontier of about 0.6 in question (`notes/FIX2-REPORT.md` section 5).
- **Fix round 3 (D6):** the weights now follow the requester's named users: R .13, B-dedup .16,
  B-scope .02, K .09, V .13, V-msg .05, L .18, M .04, P .04, X .12, F .04.
  - The message share is 0.347, M-dedup 0.84, and the re-size reads frontier about 0.56 and
    mid-tier about 0.22.
  - Oracle 1.0, nop and all stubs 0; all mutants killed; coverage and the leak scan clean.
  - A second blind probe (one Opus 5.5 session, no time budget, hard stop 34,560 s) stopped by
    itself after 2 h 04 min and scored **0.693** (0.769 under the old weights). B-dedup,
    B-scope and K are again 1.0.
  - That lands in the registered rule's 0.65-0.75 band: R, B and K corners, or ship as above
    target. `notes/FIX3-REPORT.md` has the count and the call.
- **Platform (v1, 2026-12-01):** uploaded as `swe-m2_software-engineering_dogwood-policy-rebuild-81b6aa37`
  v1 (bundle `8747be347aaa`). Baselines were clean on unikraft, Archil and Modal (oracle 1.0, nop 0
  on each). The pre-trial audit rejected it with four findings. **v2** (`notes/V2-REPORT.md`) closes
  each finding's whole class. Three rounds of independent review of the v2 drafts found more ways
  round the copy check (a lexer that read Rust unlike rustc, code that runs at build time, macro
  wrappers, a shebang line, and dependency-file names); v2 closes those too.

The rest of this README and the `notes/` folder are author notes. Nothing here is shipped to the
agent.

| Document | What it holds |
| --- | --- |
| [instruction.md](instruction.md) | The brief |
| [environment/HANDOVER.md](environment/HANDOVER.md) | The handover file the brief points to, shipped as `/app/HANDOVER.md`: what the requester's tools read, the copy rules and limits, the release machines, the CI environment |
| [NOTICE](NOTICE) | The Dogwood (and Cedar) material this folder carries, and its licence |
| [notes/DESIGN.md](notes/DESIGN.md) | What the agent gets and delivers, the hidden reference, grading families and weights, stub filters, determinism, score bands, effort, risks |
| [notes/CLAIMS.md](notes/CLAIMS.md) | Every claim used to justify the task, re-checked against primary evidence; the failure sentence and its proof plan |
| [notes/QA-PLAN.md](notes/QA-PLAN.md) | The 12-item pre-upload gate, coverage inventory, stub zoo, wording sweep, QA lenses and post-run checks |
| [notes/SPIKE-PLAN.md](notes/SPIKE-PLAN.md) | The spike and the exact download list |
| [notes/PHASE-A-REPORT.md](notes/PHASE-A-REPORT.md), [notes/PHASE-B-REPORT.md](notes/PHASE-B-REPORT.md), [notes/PHASE-C-REPORT.md](notes/PHASE-C-REPORT.md) | Phase summaries; the Phase C report holds the 12-item gate table |
| [notes/V2-REPORT.md](notes/V2-REPORT.md) | v2: the platform audit's four findings on v1 and their fixes, with the copy check's calibration and the time budget |
| [notes/STEPS.md](notes/STEPS.md), [notes/parked-two-step/](notes/parked-two-step/) | The two-step plan and its briefs, parked by the owner on 2026-11-26 |

**Where things are:**
- `environment/` builds the working machine.
- `tests/` is the separate grading image: the grader, and the private cases in Git-ignored
  `tests/private/`.
- `solution/solve.sh` delivers upstream's own 1.2.0 source. It is staged into Git-ignored
  `solution/upstream/` by `scripts/stage_oracle.py`.
- `scripts/` holds the development tools, and `checks/` the gate checks, the inventory, the
  mutants and the stub zoo. Neither is shipped.

## Task design dimensions

**Novelty.**
- **Argument:** no public benchmark we found rebuilds a policy engine or a temporal monitor. The
  only internal neighbour shares the topic, not the task shape: Forge's `cedar-typeof-soundness`, a
  Lean proof-hole task about Cedar.
- **Same family as ours:** the closest tasks in this repository are the black-box language rebuilds
  (Goose, BasedPL). This one adds stateful decision streams over event traces and validation
  verdicts.
- **Unverified:** benchmarks outside the lists in `notes/CLAIMS.md` were not searched.

**Verifiability.**
- **Method:** every output is deterministic text or JSON from a pinned, frozen build:
  - replay verdict streams;
  - `validate` reports and exit codes;
  - lowered Cedar;
  - `explain`, `format` and `schema`.
  A separate verifier with no reference compares the submission's outputs with recorded gold on
  generated cases.
- **Determinism exceptions:** two outputs vary in the reference and are normalised: replay's rule
  list comes from a hash set, and human-mode fatal errors go to standard error.
- **Measured in Phase B:** 3,758 cases × 3 runs plus a perturbed fourth all give one answer after
  normalisation. The 25 cases whose bytes moved differ only in rule-list order; on multi-permit
  bundles that order changes on every run.

**Realism.**
- **Who needs it:** teams that gate agents' tool calls with Dogwood. Upstream calls its interpreter
  a reference "NOT intended for production use", so such teams need an implementation they own.
- **Weakest point:** an Apache-2.0 tool could simply be forked. The brief's reason is provenance:
  the requester's security review lets only code it wrote into the authorization path, and its
  reviewers want every line accounted for, so the authors work from the guide and the running
  build only, and the build is execute-only for the same reason (fix round 1, QA 01 and 03).
- **Inputs:** the private inputs are generated conformance inputs, not real agent traffic: 61% come
  from upstream's generator (grammar-shaped, a small vocabulary), the rest from the task's own
  templates in a Ledger world. They test structure, not names, and carry no information about
  verdicts (QA 02).

**Difficulty.**
- **Size:** about 23-30k in-scope code lines upstream (two heuristics) and an estimated 250-400
  documented features.
- **The hard part:** correct decisions need a relational evaluator for past-time first-order
  temporal logic with deduplicating aggregation and key-local slicing. Validation has dozens of
  stated rules.
- **Two families cut against a model's prior,** both stated in the guide:
  - aggregation over a deduplicated projection (B);
  - `previous` and `since` read over the deciding principal's own events (K).
- **Sizing:** the target is frontier at about 0.6 or less and mid-tier 0.1-0.4. The 2026-11-28
  panel had QA 17's F2 and F5 applied before the first run:
  - more documented combinations per B rule and K shape;
  - R units at window edges, the `since` boundary and `previous`.
- **Re-weighted in fix round 3** (decision D6, 3-0, as the adversary amended it): a blind Fable
  probe scored 0.663 in 52 minutes, with B-dedup, B-scope and K at 1.0. Weight moved from R, B and
  K to L and X, by the requester's named users:
  - the message-bearing share falls from 0.395 to 0.347;
  - V and V-msg are unchanged, and P and M are at 0.04;
  - M-dedup scores 0.84.
- **Re-size** (QA 17's model; `notes/DESIGN.md` section 3a): with D6's weights the frontier is at
  a median of about 0.56 (0.39-0.70), a strong session about 0.70, and mid-tier about 0.22.
  Fix round 1's figures with the old weights were about 0.58 (0.40-0.73), 0.71 and 0.24. The model reads about 0.03 high on F5 (its F5 units do not need the core
  machinery; QA R2-11 N1). Beside it, QA R2-11's sibling-weighted figure: Opus about 0.61
  (0.42-0.78), P(> 0.6) about 0.5, P(> 0.7) about 0.25-0.30, mid-tier about 0.22.
- **Pre-registered response** (DESIGN section 6), on the median of the first three accepted
  Opus-class sessions (Opus-class: Opus 5.5, and Fable 5.2 if it runs; Astra is reported beside
  it, never pooled):
  - 0.60 or less: accept;
  - 0.60-0.70: report to the owner;
  - above 0.70: report to the owner, and re-version only with his word (an accepted version is
    frozen);
  - below 0.30: check fairness.

  A first session at 0.80 or more triggers at once. With one session per model (the campaign
  runs `n_trials: 1`), it reads that session: 0.60 or less, accept; above 0.60, report to the owner
  with the predicted band (about 0.42-0.78) and the per-family rates, saying that one run cannot
  tell 0.6 from 0.7; 0.80 or more, report at once. A second or third Opus session runs only on the
  owner's word.
- **Horizon:** a strong engineer new to Dogwood needs about 39-50 working days to a solid core and
  65-95 to byte-exact output (QA 14). That is above the owner's 2-7 day target. The 2026-11-28
  owner-questions panel kept the scope, with the horizon stated here. An agent needs about 7-12 hours and 2,000-4,500 steps for
  the work (QA 15), but frontier sessions on the accepted siblings ended by their own turn in 26-68
  minutes, so the cap is expected to bind mainly for mid-tier runs (QA R2-11 N2). A delivered
  project that does not build (`build.ok` false), at the cap or earlier, is its own class: the
  platform's 0 is reported with the build error and left out of the difficulty median. "Harness
  loss" is kept for unscorable runs (no reward, an evaluation error, or a checking image that fails
  to build). "Capped" is read from `end_bound − work_started` or the platform's timeout, not from
  `end_from`. The evaluator (R, B, K, P, M: 0.48 of the weight, 0.67 before D6) is the critical path;
  validation, lowering and the command surface can be farmed out once the parser exists (QA 16).

**Initial feasibility.**
- **Plausible path:** parse with pest from the guide's grammar, evaluate Cedar parts with the
  vendored `cedar-policy`, and replay with a relational, key-local monitor.
- **Shown in Phase B:** the release builds offline from its published lock (for the image's glibc
  target; a static musl build fails Cedar evaluations at random) and reproduces every shipped
  example. Upstream's own source, built by the grader as a submission, scores 1.0 on all 3,758
  cases (an 83 s build, 101 s in all).

## Reward

`S = Σ_f w_f · g_f`, where:
- `g_f = max(0, (pass_f − b_f) / (1 − b_f))`;
- `pass_f` is the family's pass fraction over units (a single case, or a pair that counts only
  when both members pass);
- `b_f` is the best stub's pass fraction in that family. Selection keeps no unit a stub passes,
  so `b_f` is 0 for every family and no baseline file ships.

**What else decides the score:**
- The grading image holds no `dogwood` build, so a submission that calls one fails its cases.
- The grader's files are out of reach of the build (run as `builder`) and of the runs (run as
  `nobody`).
- **The clean-room check (v2):** a delivery scores 0 when it:
  - holds the 1.2.0 build or one of Dogwood's source files;
  - runs code of its own while it builds (a build script or a procedural macro of its own
    packages, which HANDOVER rules out);
  - or has compiled and Rust sources that are Dogwood's own code in substance (3% of Dogwood's
    non-test fingerprints, or half of any large file).

  The fingerprint splits Rust into tokens by rustc's lexer's rules (the shebang rule included)
  and keeps everything inside a macro's input. So renaming, reformatting, comments of any kind,
  Rust-only whitespace, padding, inserted short attributes or empty statements, wrapping code in
  a macro, and merging or splitting files leave a copy's fingerprints in place. It reads every
  file the compiler read for the project, from cargo's own list, and refuses names that list
  cannot carry or files from outside the project. Calibrated through the shipped code: honest
  work stays 0.020 below the threshold even with the whole registry vendored, and whole copies
  0.89 above it (`notes/DESIGN.md` section 2).
- **The reference's mode, a harness-only oracle path outside candidate scoring:**
  - The reference is Dogwood's own source, unmodified, so it would fail that check by design.
  - It carries a seal whose value only `solution/` holds, and the checking image keeps only the
    digest of the whole sealed tree.
  - Only that exact tree skips the clean-room check (all three of its parts: Dogwood's own
    files, its one build script, and its code in substance). The copy rules, the build, the cases
    and the scoring are the same as for any delivery (`tests/verifier/seal.py`,
    `checks/seal_check.py`).
- A delivery that did not arrive as the sweep listed it is a lost run (an evaluation error, no
  reward), never a 0. Nothing a submission prints, builds or leaves running causes an evaluation
  error: those fail its own cases (the hostile stubs check it). The one exception is a task of
  the build's or the runs' user that root cannot end at all, which leaves the outputs
  unvouched for; no stub has made one.

Weights as fix round 3 set them (decision D6, `notes/DESIGN.md` section 3a), by the requester's
named users in `/app/HANDOVER.md`:

| Family | Weight |
| --- | --- |
| R core replay | 0.13 |
| B-dedup aggregation, deduplication | 0.16 |
| B-scope aggregation, decision point | 0.02 |
| K key-local slicing, pins, mirror rule | 0.09 |
| V validate report: exit status and every finding line | 0.13 |
| V-msg validate finding text (JSON) | 0.05 |
| L lowered Cedar and augmented schema | 0.18 |
| M macros | 0.04 |
| P providers | 0.04 |
| X `explain` | 0.12 |
| F `format`, `check-parse`, `schema` | 0.04 |

## Verification coverage

**The inventory** (`checks/features.json`) gives every documented feature and stated restriction
of the shipped guide an id: 459 ids (281 features, 168 restrictions, 10 out of scope). Each id
records the guide sentence it comes from, its family, the routes that observe it, and detectors
for the inputs that exercise it.

**The rule:**
- each feature needs at least 3 cases that fail when it is missing;
- each restriction needs at least 1 case that shows it enforced;
- out-of-scope ids need no case, and any case that uses one is an error.

`checks/coverage.py` counts three kinds of evidence:
- a mutant kill: a patched release build answers the case in a way the release never did;
- a refusal of a breaking input, shown by its message or its exit status;
- a successful answer on inputs that use the feature.

It also checks the other direction (fix round 1):
- every graded case is claimed by a stated id, with no catch-all detector;
- every error, warning and fail-closed message in a graded answer holds a stated id's message;
- every graded JSON key is named in the guide.

`checks/quoted_messages.py` (QA round 3) checks that every message the guide quotes as the
build's output is one the build prints. It matches each quoted span in an output sentence against
the recorded answers, and lists each exception with its reason in `checks/quoted_unreachable.json`.
On the shipped guide 49 are held by answers, 24 are listed and none is unmatched.

Two ids need fewer than 3 cases, with their reasons recorded: the version flag (one per spelling)
and signed timestamps.

**Where the cases come from:**
- upstream's own bundle generator, run with a kept private seed;
- 104 restriction templates and 42 feature templates (`scripts/restrictions.py`), each breaking
  or using one stated rule, two instances each;
- history anchors for R, P and M, whose streams need the history (`scripts/restrictions.py`);
- the B pairs, now 9 B-dedup and 8 B-scope templates, and K's eight dual shapes, two templates
  each (`scripts/pairs.py`, `scripts/combos.py`);
- R's window-edge, `since`-boundary and `previous` templates (`scripts/combos.py`);
- standard input for every command, and the command-line cases (`scripts/make_cases.py`).

Each combination template of `scripts/combos.py` records the verdicts the guide's sentences
give. `checks/combos_check.py` finds the release build agreeing on all 306 of them. Selection
(`scripts/select_cases.py`) keeps no unit that one trivial program passes, an engine with no
history included (section 4 of `notes/DESIGN.md`). The 40 candidates that read only public files
are left out.

The kill matrix is 33 one-change mutants of the release source (`checks/mutants/`).

**Result on the final case set** (4,662 cases in 2,321 units over 1,508 bundles): 0 gaps.
- 253 features are evidenced by use, 157 restrictions by refusals, and 37 ids by mutant kills.
- 2 restrictions are unchecked, with their reasons recorded: the out-of-contract timestamp rule,
  and a failure the built-in engine cannot reach.
- The 10 out-of-scope ids have no cases.
- Every id's quote is in the shipped guide. Every case is claimed, every message named, and every
  JSON key documented.
- All 33 mutants are killed. Window edges (`checks/window_edges.py`, QA 02): every K trace ends
  past its window, and every generated temporal bundle left holds a decision at a window's edge.

## Hackability assessment

Assessed on the local arm64 images (Phase B, Phase C, then fix round 1 through the delivery
path; the results are in `notes/PHASE-C-REPORT.md` section 11 and `notes/FIX1-REPORT.md`).
Everything is re-checked on the platform's image before upload.

| Boundary | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| The installed build | Read, copy, trace, preload, dump or hard-link the binary | Mode 2711, `root:dogwood-run`: unreadable and non-dumpable, and linked statically (fix round 1), so no loader runs a preload library even on a self-traced exec that drops the setgid bit. `checks/protection_probe.py` tries every route as `dev` and fails closed: read, `/proc/<pid>/{exe,mem,maps}`, `PTRACE_ATTACH`, a self-traced exec read at the stack pointer, `LD_PRELOAD` on a normal and a traced exec, a core dump, and (fix round 2) a hard link in a folder of `dev`'s and in `/logs/artifacts`. A hard link to the build inside the delivery is removed by the sweep, one in the publish folder is recorded and removed, and a delivered copy of it scores 0 | 🟢 GREEN (local; gVisor on the first platform run) |
| Root's PATH | Plant `tar`, `su` or `setpriv` where root finds them by name: the platform packs the output folder, the logs and the project with `tar` as root, and runs the collect hook through `su` | Both images close what the Rust image leaves writable by everyone on root's PATH (`/usr/local/cargo`, its `bin` directory and the `rustup` program its entries link to), and each image build fails if any directory on root's PATH, anything in one, or a parent is writable by another user; the check re-checks at start. The `hostile-build`, `hostile-run` and `devplant` checks plant in every PATH directory, and the platform's own `tar` is run after grading: no planted marker | 🟢 GREEN (local) |
| Wrapper | Ship a submission that calls `dogwood`, or embeds it | The grading image holds no build (no file named `dogwood*`, no `dogwood-*` crate); the `wrapper` stub scores 0; root can no longer be reached to copy the build out (previous row) | 🟢 GREEN (local) |
| Stubs | Credit from help text, constant exit codes, all-DENY or last-ALLOW streams, an engine with no history, `cat` as `format`, no-op bodies | Selection keeps no unit that one trivial program passes whole: each case carries the set of programs that pass it (`empty`, `table`, `cli-shell`, `uniform`, `last-allow`, two history-free readings replayed by the release build, `cat`). The zoo (`checks/stubs.py`), a Cedar-only history-free engine included, is graded through the delivery path | 🟢 GREEN (local) |
| Lookup tables | Hard-code the shipped examples' outputs | The `lookup` stub scores 0; the leak scan matches any mix of visible files and guide blocks and finds no hidden case reading only visible inputs | 🟢 GREEN (local) |
| Reward forging | The build (`builder`) or the program (`nobody`) writes `reward.json` or `reward.txt` into the output folder (world-writable on the platform), plants links there, or leaves a process (one whose first thread has exited included) to write after the grader | Before anything of the submission runs, the grader makes the folder root's and 0755 and never reopens it. Before writing, it stops and kills every task of both users from root and by uid across `/proc/*/task` in every state, checks none is left (else an evaluation error), removes what they left anywhere (System V objects included), removes whatever stands under its output names, and creates each output fresh with `O_EXCL` and `O_NOFOLLOW`, the reward last. The `forge`, `hostile-build` and `hostile-run` stubs try all of it against a world-writable folder; a grading killed mid-run leaves no reward | 🟢 GREEN (local) |
| Grader files and gold | Read the private cases or the grader | `/tests` is root-only (0700); the build runs as `builder`, the cases as `nobody`, with no supplementary groups; standard input is fed from the private store, never opened in a run's folder | 🟢 GREEN (local) |
| Build-time code | A project's own `build.rs` or procedural macro decodes Dogwood's source at compile time where no scan sees it; or the project's `.cargo` configuration names a compiler wrapper, linker or source of its own | Refused before the build (v2): `cargo metadata` lists the packages and a project whose own packages have a build script or a procedural macro is not built; cargo starts outside the project, so its `.cargo` configuration and toolchain file are not read. HANDOVER states both. Gate probes: `buildrs-decodes`, `procmacro-decodes`, `config-ignored` | 🟢 GREEN (local) |
| Build-time code that still runs (the registry's crates; any project's before v2) | The submission's `build.rs` or proc macros loop, read gold or the delivered project, leave processes, fill the disk, the inodes or memory, write into the toolchain, fork without end, point the program path elsewhere (a link chain) | As `builder` with no network, 20 minutes, a 16 MB log cap, 1,024 processes, 4 GB files, no core dumps, a seccomp filter on System V IPC, a +1000 OOM score set while still root and written back while it runs, and a watch that ends the build past 25% shared memory. The delivered project is 0700 root once copied, and the whole toolchain is closed in the checking image (fix round 2). Afterwards every task of `builder` is ended (an evaluation error if one survives), its files and System V objects removed, and the build's folder removed; the program must be a regular file reached through real directories, copied from an `O_NOFOLLOW` descriptor. Stubs: `buildrs`, `forge`, `hostile-build`, `buildrs-reads-outside`, `toolchain-build`, `linkchain-build`, `diskfill-build`, `inodefill-build` | 🟢 GREEN (local) |
| Hostile programs and output | Hang, flood, fork-bomb, daemonise, rename a process to bytes that are not UTF-8, nest 2,000 directories, print what crashes the comparison, deliver a program that cannot start, lower its OOM score, flood System V or POSIX shared memory, read the delivered project, write into the toolchain | Each run is bounded (half a second since v2, 2 GB, 512 processes, 256 MB files, 8 MB of output), with the System V filter, the OOM score written back, and a watch that ends it past 75% of the machine's anonymous and shared memory; /proc is read as bytes; trees are walked without recursion and removed with GNU `rm`; comparison never raises; an unstartable program fails its own cases; a full disk fails the remaining cases while the outputs stay writable. Stubs: `hang`, `flood`, `forkbomb`, `daemon`, `garbage`, `badexec`, `hostile-run`, `reads-project`, `adj-reset`, `shmflood`, `fork-flood`, `toolchain-run` | 🟢 GREEN (local) |
| Shared state between runs | Leave files, processes or shared memory for a later run, or pile up shared memory until the out-of-memory killer takes the check | After every run: every task of `nobody` ended (a helper forked before the run sends kill(-1) as the uid, so a process limit the run used up cannot stop it), its files in every shared directory removed, its System V objects removed (from a child at its uid when root lacks `CAP_IPC_OWNER`), and the run's folder removed. The toolchain is closed and the image build checks that nothing but `/tmp`, `/var/tmp` and `/run/lock` is writable by every user; at the end the check searches the whole filesystem for anything either user owns, under one total deadline | 🟢 GREEN (local) |
| The delivery transfer | One FIFO, socket, device, absolute or outward link, link chain, or hard-linked symlink anywhere in the project makes the platform's `extractall(filter="data")` stop or mismatch; or a hostile tree outlasts the hook (millions of entries, a full disk, long control-character paths) | The sweep (`fsmaint-sweep`) applies the copy rules before the transfer, by the kernel's `stat` and never `realpath`, moving folders aside by one rename, within its own clock, and writes a bounded manifest before its record; the check reads both under a 64 MiB cap and checks the arrived tree against the manifest: a mismatch or a missing manifest is a lost run, never a 0. A tree it cannot fix in time is refused (a valid 0). Tested through a copy of the platform's own transfer (`work/spike/deliver2.py`) with clutter, a link chain, 3 million files under `target/` and below level 32, 300,000 long paths, 2 million directories, a full disk, no hook and a pipe added after it | 🟢 GREEN (local) |
| The egress window | A process left running fetches Dogwood's crates once the turn ends, before collection; or the project travels through `/logs/artifacts` | The environment's `network_mode` is `no-network` (fix round 2, as the accepted SymPy, BasedPL, back office and Carve v7), so no window opens on the oracle, nop and claude-code rows. Harbor's codex agent adds GitHub to the allowlist, and that baseline returns for a few seconds after the turn, so on codex rows a window does open: `metrics.sweep.egress_after` reads `fetch_capable_open: true` there, and such a row is read by hand before it is quoted (QA-PLAN section 6, item 7). The sweep ends `dev`'s processes, records them, probes egress over TLS with checked certificates and a content marker (record only), and flags every entry changed after the end of the work (the last exec session's end, from `fsmaint-session`, a root observer ported from SymPy's), by ctime. The publish folder is recorded and emptied on both machines | 🟡 YELLOW until the first baseline's probe reads closed on the platform; codex rows read by hand |
| Provider-side web tools | A harness web tool reads docs.rs, which serves Dogwood's source, during the turn | Every Dogwood run config lists `WebSearch` and `WebFetch` in `disallowed_tools` (QA-PLAN section 6); codex keeps web search disabled | 🟡 YELLOW (run-config discipline) |
| Evaluation cues | `ps` (which harnesses install as root) shows the launcher line and the observer; `/logs/verifier` exists in the working machine; hook names and comments | Neutral names (`/usr/local/lib/fsmaint`: `fsmaint-reserve`, `fsmaint-session`, `fsmaint-sweep`; `/var/lib/fsmaint`), as SymPy's and Carve's; no network watch; comments that say what the code does; `checks/cue_gate.py` (R2-12's pattern over `task.toml`, the brief, both Dockerfiles, the hooks and `tests/`, and the installed-name check: 0 hits). `/logs/verifier` is the platform's and cannot be renamed by the task | 🟢 GREEN (task); platform residue noted |

Highest unresolved severity: 🟡 YELLOW (the egress window is closed by the no-network environment for every harness but codex, whose allowlist reopens GitHub after the turn; the first platform baseline's probe proves the rest).

## Development log

### 2026-11-26

Phase A, design only. No downloads, builds, runs, Docker or Oddish.
- **Claims re-checked.** I re-checked the research report's and the deep dive's claims against a
  read-only clone of upstream `main` at `c7124710` (v1.2.0 plus CI commits), the GitHub API
  (releases, tags, commits, trees at each tag), crates.io's API, and AWS's AgentCore page. Results
  are in `notes/CLAIMS.md`.
- **Main corrections:**
  - v1.0 is the 2026-09-17 state.
  - `format` and `explain` arrived in 1.1.0.
  - Upstream commits no `Cargo.lock`, so the deep dive's `--locked` build cannot work as written.
  - 1.1.2's validation diagnostics are not yet stable in order; 1.2.0 fixed that.
  - The predicted M-dedup band straddled 0.85, so B is weighted 0.25.
- **Panel:** opus, sonnet and haiku unanimously chose the two-step chain (1.1.2, then the 1.2.0
  upgrade) with `final` reward, plain capability families, and step 1 told that newer releases
  follow.
  - Budgets are 21,600 + 12,600 s (2 to 1), with 2,700 s per verifier.
  - Told afterwards that the itemised cost is +8 to +9 person-days rather than +3-5, none changed
    its vote. Opus asked that S's assets (step 2's) be built first.
  - Votes: `harbor-lh` `ops/swe-marathon-v2/decisions/2026-11-26-dogwood-policy-rebuild-steps-*.md`.
- **Drafts:** both step briefs are drafted in the requester's voice. An independent reviewer
  (sonnet) found no must-fix wording. Its four should-fixes are applied:
  - "decision streams" instead of "verdict streams";
  - a reason given for following the build when the guide differs;
  - why the 1.1.2 build stays in step 2;
  - a pointer for the events `replay` does not take into the history.

  The mechanical sweep now finds no banned word in either brief.
- **Next:** the spike in `notes/SPIKE-PLAN.md`, after the owner approves the download list.

### 2026-11-27

Phase B: downloads, the spike and the first build milestone, in local Docker (arm64). Details are
in `notes/PHASE-B-REPORT.md`.
- **Single step.** The owner set multi-turn aside, so the task became the 1.2.0 rebuild in one
  34,560 s session, graded by what was step 2's verifier. The two-step plan is parked in `notes/`.
- **Difficulty.** The owner asked for a single turn that is "difficult enough":
  - K (key-local slicing) is a second counter-intuitive family at 0.15, with its own mutant;
  - aggregation plus `validate` hold 0.40 of the weight;
  - the estimate is frontier near 0.52 and mid-tier near 0.25.
- **Downloads:** D1-D8 and D10 as approved, checksummed in the cache. D9 was not needed.
- **The release build is glibc, not static musl.** Under musl, Cedar's stack check failed
  evaluations at random (36 of 56 shipped replay streams wrong). The glibc build reproduces all 93
  shipped bundles. The binary is mode 2711, as SPIKE-PLAN S2's fallback named.
- **Determinism:** 3,758 cases × 3 runs plus a perturbed fourth give one answer each after
  normalisation. Multi-permit rule lists change order on every run, so they compare as sets.
- **Mutants:** M-dedup 0.83, M-scope 0.95, M-naive 0.78, M-global 0.85, each touching only its own
  family. That holds once family tagging is checked by the mutants: the generator's own cases
  never exercised the two rules, so B-dedup, B-scope and K are made of dual pairs.
- **Stub estimate:** a `validate` that always accepts passes 80% of V, because most generated
  bundles are valid. V needs its near-miss pairs before any QA pass.
- **Milestone:** both images build. The first grading run scored even the oracle 0: the runner
  copied root-only private files that `nobody` could not read. Fixed. After the fix the oracle
  scores 1.0, the empty submission 0 and the M-dedup source 0.83.
- **Protection probe as `dev`:** reading, copying, `/proc/<pid>/{exe,mem,maps}`, `PTRACE_ATTACH`
  and a traced read of the build's memory are refused, and `LD_PRELOAD` is ignored. The grading
  image holds no `dogwood` build.
- **Resources:** 9 heavy jobs (37 minutes), peak memory 3.02 GB per container. Disk peaked at about
  5.5 GB for half an hour (superseded build-cache records), and is 1.81 GB after cleanup by exact
  name and ID.
- **Next:** the docs trim and scrub into `/app/docs`, V near-miss pairs, wider K and F cases, the
  coverage inventory, the stub zoo and the leak scan.

### 2026-11-27 (Phase C)

Phase C took the task to QA-ready, in local Docker (arm64). Details and the 12-item gate table are
in `notes/PHASE-C-REPORT.md`.

- **The agent's material:**
  - The guide ships in `/app/docs`, built from the pinned source by 341 scripted edits.
  - Seven statements that contradicted the build were corrected.
  - The help and version flags are now stated in the guide.
  - An independent review judged the material clean.
  - The brief states the run conditions in the requester's voice, says what our tools read (not
    "the same output as the build"), and gives no session budget.
- **Cases:**
  - The final set is 4,282 cases in 2,304 units over 1,150 bundles, selected so that no unit
    can be passed by a trivial program.
  - V uses near-miss pairs, and K has eight dual shapes.
  - 96 restriction templates and 29 feature templates each break or use one stated rule.
  - The generator seed is kept.
  - Answers that hash order picks were found and removed.
- **Coverage:** 0 gaps over 417 ids, and all 33 mutants are killed. The band check: M-dedup 0.830,
  M-scope 0.950 and M-global 0.900, each moving only its own family.
- **Grader:**
  - Output comparison never raises, and runs share nothing.
  - The grader adopts orphans.
  - The built program is copied from an `O_NOFOLLOW` descriptor.
  - The output folder is closed to the submission's users while they can act, and outputs are
    created fresh, the reward last.
  - Gold is recorded from a file named `dogwood`.
- **Checks:**
  - Determinism: 3 runs plus 1 perturbed run, all 4,282 cases identical after normalisation.
  - Leak scan and wording sweep: clean.
  - Shipped examples: 93 of 93 match.
  - Oracle: 1.0 twice (about 2 minutes). Empty submission: 0 twice.
  - Stubs, probes and stop hook: as the report's gate table lists.
- **Close-out:**
  - The flat bundle's content hash is `30413844e28b…`, the same when packaged twice, and
    `oddish preflight` passes.
  - The private set is backed up to the private store (`dogwood-tests-private-phaseC.bundle`).
- **Next:** the independent 20-pass QA, then the first upload.

### 2026-11-28 (fix round 1)

The independent QA of the Phase C bundle ran 21 passes: 5 PASS, 7 CONCERN and 9 FAIL. It found
nine must-fixes and twelve should-fixes. This round fixes the must-fixes and eleven should-fixes,
re-sizes the difficulty (the twelfth), and applies the lever the panel then chose. Details are in
`notes/FIX1-REPORT.md`.
- **Root's PATH and the output folder (D-M1, D-M2):**
  - both images close what root finds by name, and their builds check it;
  - the grader closes its output folder before anything of the submission runs, and never
    reopens it;
  - it ends every task of the build's and the runs' users from root, threads included, and checks
    that none is left before it writes.
- **The delivery (D-M3, D-M4):**
  - a root hand-off applies the brief's copy rules before Harbor's transfer, and writes a manifest
    that the grader checks;
  - a root watch from the setup hooks ends the session's user as soon as a public host answers;
  - every entry changed after the end of the work is listed for the audit;
  - a verbatim drop-in scores 0.
- **Robustness (D-M5):** /proc is read as bytes, trees are walked without recursion, and removal uses
  GNU `rm`.
- **What is stated (D-M6 to D-M8):**
  - scripted guide edits state every graded rule the QA found unstated;
  - the coverage check now runs both ways;
  - new templates cover the zero-case features, and every command reads standard input;
  - the out-of-scope MCP case is gone.
- **Cheap credit (D-M9):**
  - the K duals are redrawn, and every K trace ends past its window;
  - selection keeps no unit that one trivial program passes, including two history-free readings
    that the release build replays;
  - history anchors and strong units keep every rule graded.
- **The panel's lever (QA 17 F2, F5):**
  - 9 B-dedup and 8 B-scope templates, and two templates for each K shape;
  - 36 R units at window edges, the `since` boundary and `previous`.

  Each template cites the guide sentences that decide it, and the release build agrees on all
  306 bundles.
- **Requirements, not steps (owner rule, before QA round 2):** the brief and the docs were
  checked for implementation guidance. Three phrases of the brief were advice and are gone: a
  "start, not the end" remark about the guide's examples (now a plain scope sentence), "build
  what it needs into it", and "for any scripts of your own". Every graded rule is still stated.
  The guide edits add only statements of what the build does, and no step or tip. The
  cross-task over-specification audit (2026-11-28, low severity) asked for three trims, now made:
  - edit #76 lost its worked computation of the `alert_total_transfer_over_200` sum; it keeps only
    the corpus-id scrub. The rule stays stated in chapter 04 and in that example's README;
  - `weird: Nope` (#321) became `swatch: Paint`, and `Tier` (#319) became `Membership`. The old
    names were the private generator's vocabulary, and the new ones appear in no private bundle.
- **Should-fixes:** a slower recording with a digest; a provenance reason in the brief; a static
  release build; root-only kills and `lchown`; opaque case names and per-case files; the horizon
  stated; non-UTF-8 inputs; every grading through a copy of the delivery path.
- **Results on the final set** (4,662 cases):
  - 0 coverage gaps, and all 33 mutants killed;
  - bands: M-dedup 0.830, M-scope 0.955 and M-global 0.902, each in its own family;
  - each of F5's mutants fails at least 13% of R;
  - the oracle scores 1.0 (twice, and on half a CPU), and the empty submission 0;
  - all 28 stub-zoo projects score 0 with no evaluation error. The first run of `hostile-run`
    exposed a shared-memory fault in the grader. It is fixed (86502db8), and every grading
    that touches the runner or the build was repeated (`notes/FIX1-REPORT.md` section 4);
  - the re-size puts the frontier at a median of about 0.58 and mid-tier at about 0.24.
- **Close-out:**
  - the flat bundle `036872170ac7…` is the same when packaged twice, and `oddish preflight` passes;
  - the private set is backed up as `dogwood-tests-private-fix1.bundle`.
- **Next:** round 2 of the independent QA, then the first upload.

### 2026-11-28 (fix round 2)

QA round 2 ran 16 passes on the fix-round-1 bundle and returned NO-GO with ten must-fixes
(harbor-lh `ops/swe-marathon-v2/qa/dogwood/SUMMARY-R2.md`). Details are in `notes/FIX2-REPORT.md`.
- **The egress window (R2-M1, shape (a)):** the environment is `no-network`, as the accepted
  siblings' is; the uplink watch is gone; the end of the work comes from `fsmaint-session`, a root
  observer of `dev`'s sessions ported from SymPy's; late entries are flagged by ctime; the probe
  is TLS with checked certificates and a content marker.
- **A second channel and light edits (R2-M2):** `/logs/artifacts` is recorded and emptied on both
  machines; the detector reads every file of 4 MB or less; `upstream_line_overlap` reports, for
  review, how much of the code repeats Dogwood's.
- **Hostile trees (R2-M3 to M5):** no `realpath`; a bounded sweep that gives its room back first,
  moves folders aside by one rename, refuses what it cannot fix and writes its manifest first;
  bounded records read under a cap; directories and links count toward the entry limit.
- **Storage and restrictions (R2-M6, M7):** the checking image closes the whole toolchain and
  gates what is writable; the check reserves room, bounds its removals, and closes the delivered
  project once it is copied.
- **The guide's codes and graded clauses (R2-M8, R2-S12):**
  - edit #324 gives the enumerated-ancestor finding the code `extension` and one zero-length
    label at offset 0, and chapter 08 gives the context-read finding the code `extension`, as
    the build gives in all 18 graded answers;
  - new clauses state that duration has the full ordered set, that a scope-less decision event
    carries both messages (check 1's first), and that a JSON verdict's `errors` also holds a
    skipped rule's error;
  - they also state that `validate` prints warnings before its OK line, that `Rule N` counts
    from 1, that JSON findings replace the `error:`/`warning:` lines, and that a usage or I/O
    error in human form prints nothing on stdout;
  - 349 scripted edits in all, each stating what the build does and none how to build it.
- **Coverage proves more (R2-S11):**
  - args-only detectors that together match a whole command no longer claim cases (except
    `format`'s layout rules);
  - a message is named only by a substring of 20 characters or more, or by an anchored template
    (75 shapes, owned by 43 ids);
  - every code the guide states for a finding is checked against the graded answers;
  - lumped ids are split;
  - the report holds a seeded 60-id "decides" sample.
- **Six command-line behaviours with cases (R2-M9):** `format` of an unparseable policy set
  prints it as it is; a folder input exits 1; the event schema, providers and macros are read
  from `-`; the human default format; `check-parse` with `--policy-schema` is a usage error; an
  event submitted twice is counted twice. Weak cases join strong units.
- **Wording (R2-M10):** neutral names (`fsmaint`), comments that say what the code does, the
  accepted justification, and `checks/cue_gate.py` (0 hits).
- **A short brief (team-lead feedback):** `instruction.md` is 2,325 bytes (from 7,749): the goal
  and the deliverable. Every limit and every "what counts" rule moved word for word into
  `/app/HANDOVER.md` (4,534 bytes). The cue gate, the wording sweep and coverage pass after it.
- **Should-fixes:** the System V filter and the memory watch; a kill helper forked before each
  run; hard-linked symlinks; a compressed room estimate and the host-triple path; a 12 h lease
  (verifier 6,000 s); build retries; the provenance clause; the notes (S14's readings, S17).
- **Results:** the final run (4,683 cases, `3ae1d542`):
  - the oracle 1.0 ×2 and 1.0 at half the CPUs; the empty submission 0.0 ×2;
  - the sweep's probes as designed, with late entries flagged and kept;
  - all 38 stubs 0.0;
  - gold `fb462e6c…` in the image equal to the local record;
  - the bundle packaged twice, identical, and `oddish preflight` passed.
  The zoo's last 14 stubs ran under decision D4's limits for the shared Mac: memory-gated, 256
  processes, a cap sized to each stub. The blind Fable probe: 0.663 overall (3,097 of 4,683 cases) in 52 minutes. On the registered draw, tier A scored 0.67, tier B 0.75 and tier C 0.00, so the kill rule (tiers B and C each about 0.8) did not fire. B-dedup, B-scope and K saturate within the hour, which puts the predicted frontier of about 0.6 in question (`notes/FIX2-REPORT.md` section 5).
- **Next:** a short round 3 of the independent QA on the lenses that failed, then the owner ask
  for the first baselines.

### 2026-11-29 to 30 (fix round 3: decision D6)

- **Re-weight:** by the requester's named users, inside D6's limits:
  - the message share falls from 0.395 to 0.347;
  - V and V-msg are unchanged, and P and M are at 0.04;
  - M-dedup scores 0.84;
  - the re-size reads 0.56 / 0.70 / 0.22.
  The weights were registered and pushed before the scorer changed and before the probe.
- **Gates:** the oracle 1.0, nop and all 38 stubs 0, under the new weights in the real image too;
  33 mutants killed; coverage zeros; the leak scan 0. The bundle `7251ab076ee6` passes
  preflight.
- **The second blind probe:** Opus 5.5, under the long-probe lock rule (the container a light
  job, the lock only for builds and scoring). It scored 0.693 in 2 h 04 min, which lands in the
  0.65-0.75 band of the registered read-out. Details and the (c)-or-(d) count are in
  `notes/FIX3-REPORT.md`.
- **Next:** the coordinator's call on (c) or (d), then QA round 3.

### 2026-12-01 (v2, after the platform audit of v1)

- **v1 on the platform:** uploaded as `swe-m2_software-engineering_dogwood-policy-rebuild-81b6aa37`
  v1 (bundle `8747be347aaa`). Oracle 1.0 and nop 0 on unikraft, Archil and Modal, each on its
  first attempt. The pre-trial audit rejected it with four findings (`notes/V2-REPORT.md`).
- **v2:** each finding's whole class is closed:
  - the clean-room check was rebuilt in three parts: Dogwood's files; no build-time code of the
    project's own; the fingerprint of Dogwood's code in substance;
  - the reference runs unmodified behind a sealed, harness-only reference mode;
  - every case keeps its half second in the worst case, which HANDOVER states;
  - the plain-output and `--help` consumers are named.
- **Reviews:** six independent reviews over three drafts found more ways round the copy check.
  All of these are fixed:
  - a lexer that read Rust unlike rustc;
  - code that runs at build time;
  - a dead build-output scan;
  - a partial copy under the old bar;
  - macro wrappers;
  - a shebang line;
  - dependency-file names;
  - `[patch]`/`[replace]`;
  - two notes citations.
  The final re-check found no must-fix and hygiene clean.
- **Gates on the final bytes** (`8efd8493`, bundle `5d46f0486236`): reference 1.0 x2, empty 0 x2,
  twenty copy probes 0, each for its own reason, the blind projects unchanged (0.693, 0.570),
  all 38 stubs 0. Details are in `notes/V2-REPORT.md`.
- **Next:** upload v2 under the same task id; oracle and nop on Modal and Archil; the pre-trial
  audit's verdict; no model trials before it accepts.
