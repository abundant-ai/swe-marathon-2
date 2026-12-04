# Flow type checker rebuild (single step)

The agent writes a JavaScript type checker whose `full-check --json ROOT` reports the same
`passed` value, exit status and, for every error, the same error codes and primary location as
Flow 0.343.0 (released 2026-11-26). It works from Flow's documentation, the library definitions
the build carries, and about 260 example projects with the build's recorded output. No Flow
build is on its machine, and the brief's rule (only code the team wrote, plus the listed
toolchains' standard libraries, may run) rules out both Flow's binary and a build of Flow's
source. Category: Library Reproduction (`library_build`).

| Path | Bundle | Role |
| --- | --- | --- |
| `instruction.md` | yes | The brief (requirements only, plain ASCII) |
| `task.toml` | yes | Harbor config: separate verifier, artifacts `/app/rebuild` and `/var/lib/rebuild-pack/out`, the collect step |
| `environment/Dockerfile` | yes | Working image. Its `record` stage fetches the official linux64 release archive (curl with retries, then `sha256sum -c`) and records the example outputs and the library folder; the final stage keeps only data, builds a small program in each toolchain as `dev`, and checks the toolchain versions and that nothing is writable by everyone |
| `environment/docs/` | yes | `website/docs/` (92 files), `README.md`, `Changelog.md`, `LICENSE` (MIT) and `LICENSE-DOCUMENTATION` (CC BY 4.0) at tag `v0.343.0` (`e0a92e9`) |
| `environment/examples-src/` | yes (build stage only) | 436 example candidates, their recorder, the launcher, the shared signature and slip modules, and the examples pin (`frozen-examples.json`). None of it reaches the final image: `/app/examples/` holds only the recorded `examples.json` and `outputs.json`, as data, with no runner and no copy of the comparison |
| `environment/pack/pack-rebuild` | yes | Root collect step: ends `dev`'s processes, makes `/app/rebuild` copyable, writes its record, cleans the log folders |
| `environment/toolchain-check.sh`, `tests/toolchain-check.sh` | yes | The same toolchain versions in both images (byte-identical copies) |
| `tests/Dockerfile`, `tests/record.py`, `tests/record_examples.py`, `tests/example-candidates.json`, `tests/docs-blocks.json`, `tests/frozen-choice.json` | yes | Verifier image; its `record` stages learn what the examples show, record the private pool three times with the release build, choose the checked pairs and compare them with the pin |
| `tests/verify.py`, `tests/flowcheck/` | yes | The grader (signature, memory and process measures, areas, weights, choice rules, slips, overlap, seal) |
| `tests/reference-tree.txt` | yes | Digest of the sealed reference folder (reference mode) |
| `tests/private/pool.jsonl` | yes (git-ignored) | The private pool: 904 candidate pairs, about 2 MB |
| `tests/private/authoring/` | no (git-ignored) | Author tools: `make_pool.py` (pool assembly and the v3 `extend` step), `deep.py` (deep programs and generated dense pairs), `prune_pool.py` and `codes-shown-v5.json` (the v6 pruning), `authored_examples.py` |
| `solution/solve.sh`, `solution/flow`, `solution/reference-seal` | yes | Oracle: the release build behind the launcher, sealed |
| `solution/release/` | yes (git-ignored, staged) | The official linux64 zip, staged by `scripts/stage_oracle.py` |
| `scripts/` | no | `selfcheck.py` (134 local checks), `package.py`, `stage_oracle.py`, `reference_tree.py` |

## Task design dimensions

**Novelty.** Closest tasks, and what differs:

- `goose-compiler-rebuild` (swe-marathon-2 main, app_clone): rebuild a compiler against its
  outputs. Goose has a runnable reference in the working image; here there is none, so outputs
  cannot be fuzzed out of an oracle, and the reward sits on one coupled inference core.
- `roc-01-type-checker` (swe-marathon-2 PR #31, ours): a type checker for a small language with
  recorded reports. Flow is a widely used checker of a real language (its Rust port is about 684k
  lines), with React, enums, `match`, modules and lints in scope.
- `dogwood-policy-rebuild` (ours): a clean-room rebuild of a policy tool with an execute-only
  build available. Flow ships no build at all; the agent works from docs and recorded outputs.
- SWE-Marathon v1 `rust-java-lsp`, FrontierSWE `dependent-type-checker` and
  `lean-4-kernel-type-checker`, ProgramBench (200 rebuilds from execute-only binaries): named in
  the team's landscape notes as the nearest public neighbours; not checked file by file here
  (unverified). None of them targets Flow's checker as far as those notes show.
- Overlap recorded: the public Rust port of Flow exists (models may recall parts of it), and
  part of the pool is reduced from Flow's upstream `.exp` tests; upstream lineage (reductions,
  their mutations and larger pairs) is capped at 30% of each area.

**Verifiability.** Fully programmatic and exact. Each project's signature (`passed`, exit status,
the multiset of (codes, primary file, start, end) over errors of level `error`) is compared with
the release build's recorded signature, read strictly from the whole output. The brief states
the unit: a change counts only when both its before and after projects come out exactly right,
so accept-all and reject-all score 0 (selfcheck: at most 0.02).

**Realism.** A team that checks other people's JavaScript in CI moves to machines whose review
rule lets only its own code (and the listed toolchains' standard libraries) run, so neither
Flow's binary nor a build of Flow's source can come along, and it needs a compatible checker of
its own. The brief, the docs, the library files and the recorded examples are the inputs such a
team would have; the output is what its review bot reads. The team adopts the checker partially
complete, change by change, and the brief says so.

**Difficulty.** Exact codes and primary locations across eleven areas. v3's step: deep programs
(40 to 120 lines) where the wrong value reaches the error through inferred types, with near-miss
clean twins; dense pairs with five to eight errors in one project, some sharing a file; larger
pairs coupled through an index module; shares capped per area: upstream lineage 30%, short
template singles 15%, structural codes (placeable from syntax and name resolution) 25%. Not yet
measured: the predicted Opus mean on v2 was about 0.45; the v3 step aims at 0.25-0.30 and needs
a probe before any claim.

**Initial feasibility.** A strong engineer would write a Flow parser, scope and module resolution,
a constraint-based checker over the bundled library definitions, and the error-placement
conventions, area by area, checking against the docs and the examples. Parsing alone earns much
of the core-subset syntax area (10 points); each further area needs its rules. The full checker
is months of work; a useful partial checker is days.

## How the expected results are made

1. **Pool (author time, private).** Sources, all renamed under a private seed: reductions of
   Flow's upstream `tests/` (`upstream`), seeded mutations of their clean projects (`mutation`),
   generated programs (`generator`), short targeted templates (`template`), deep programs
   (`deep`: 22 shapes, 16 instances each, 40-120 lines, near-miss clean twins), larger pairs of
   two to four parts with an index module importing every part (`multi`), and dense pairs of five
   to eight parts (`dense`: from unused single-file candidates, and for F4 and F6-F9 generated:
   a library and two consumers with five or six independent broken uses). `make_pool.py extend`
   built v3 from v2's pool: 15 pairs using pragmas no example candidate shows (`@noflow`,
   `@flow strict-local`, `@jsx`, `@format` and the like) dropped; 95 larger pairs coupled; 336 deep
   programs and 72 dense pairs added (24 more refused for sharing text with an example or the
   docs). Pool: 1,147 pairs. v6 pruned it (`prune_pool.py`, no Flow run) to 904: 95 pairs that share
   text with an example or a docs block, and 148 whose intended codes are not among the codes the
   release build's recording of the examples shows (from v5's build report), are gone. The build
   drops both kinds on its own recording, so none of them could be chosen.
2. **What the examples show (verifier image build, Linux).** `tests/record_examples.py --codes`
   records the 436 example candidates twice each (as the working image does) and makes the same
   choice, to learn the error codes, pragmas, syntax-slip kinds and F0 constructs the examples
   show.
3. **Recording (same build).** `tests/record.py` runs every pool project twice, from two
   differently named folders, through the same launcher the oracle installs, with the official
   linux64 release (sha256 `efed5e0b…241a`), measuring memory the way the grader does (Pss,
   sampled every 0.25 s). Three build stages, each recording every third pair (`--shard`; the
   platform's builder runs them one after another); `--choose` reads the three shares, refuses a missing share or a run that is
   missing or recorded twice, and chooses exactly as one recording would. A pair is used only
   when its two recordings agree, no run takes over 15 s or 1.5 GB, its clean project is clean and its counterpart has exactly one error
   (or exactly its parts' errors), it shows only codes, pragmas, slip kinds and core constructs
   the examples show, and it shares no whole file, four-line window or 30-token renamed run with
   an example candidate or a docs code block (`flowcheck.overlap`).
4. **Choice (same build).** `flowcheck.rules.choose` with `FINAL_LIMITS`: dense pairs first
   (up to 3 per area F1-F9 where the recording leaves that many, then up to 6), then larger pairs (at most 8 per area F2-F9), then each
   listed feature, then each area round-robin over its codes (`incompatible-*` and `prop-missing`
   two turns, near-miss programs first), at most 50 pairs per area, 7 per code (20 lifted), 2 per
   template, 8 per deep shape, 2 per shared clean project, 6 per error signature. The shares
   (lineage 30%, template singles 15%, structural 25%) are fractions of each area's final size: an
   area that cannot fill its 50 is chosen again at its own size until they hold. Shares are in
   `report.json`. The build fails if an area has fewer than 15 pairs, the set fewer than 12 dense
   pairs, a listed feature none, a chosen pair a pragma no example shows, or the set has over 640
   pairs; `report.json` gives the eligible dense pairs per area. v5's Linux recording chose 324
   pairs: F0 45, F1 22, F2 20, F3 28, F4 34, F5 32, F6 31, F7 21, F8 28, F9 36, F10 27, with 21
   dense pairs (F1 4, F2 2, F3 0, F4 1, F5 3, F6 2, F7 4, F8 1, F9 4); 827 of the 1,147 pool
   pairs were eligible.
5. **Pin.** `tests/frozen-choice.json` (and `environment/examples-src/frozen-examples.json` for the
   examples) holds the chosen pair ids, pairs per area, the gold digest, the library digest and
   the examples digest (`record.PIN_KEYS`; a pin that lacks one stops the build, and any further
   key of the choice it carries is compared too). While unpinned, the build goes on and
   `report.json` carries `choice` to pin; every check also writes that whole choice into
   `metrics.json` (`digests.choice`), so a later version pins it from any baseline. Once pinned,
   any difference stops the build, so every trial of a version is checked on the same set. v5
   ships unpinned (v3 never ran on the platform and v4's checking image never finished
   building); the next version pins v5's recording.
6. **Examples (working image build).** `environment/examples-src/record_examples.py` records the
   436 candidates twice and chooses up to about 260 (every project that shows a new code, every
   multi-file or settings project and every project marked `always`, then more per area
   alternating clean and erroring, then clean ones until 45% are clean), and ships them under
   opaque ids (`ex-0001`, ...) in a seeded order. Eight hand-written core-subset slips are marked
   `always` so every slip kind is shown: input ending early, unterminated strings, stray keywords,
   missing tokens.

## Reward

```
reward = (1/100) * sum over areas f of POINTS[f] * counted_f / pairs_f
```

- `counted_f` = pairs of area f whose clean project and counterpart both match; `pairs_f` = the
  pairs the build chose for f (fixed per pinned image; a stopped, crashed or non-JSON run is a
  mismatch).
- `POINTS` (out of 100, in `tests/flowcheck/rules.py`, not published): F0 syntax slips 10, F1 basics
  11, F2 objects 15, F3 functions 9, F4 generics 10, F5 unions and refinements 14, F6 classes 6, F7
  modules 6, F8 React 8, F9 enums, opaque, match and declare 8, F10 suppressions, lints and strict 3.
- A refused folder, or one that holds Flow's release archive or build, scores 0 with a note. A
  folder that did not arrive as recorded gives no reward (exit 3, metrics name the entry and the
  manifest digest). A fault on the grader's side gives no reward (exit 4, metrics give the void
  reason): a project that cannot be set up, a fault while a run is started, watched or finished,
  processes that cannot be ended, a failed clean-up between rounds, or the checking time running
  out (deadline 5,300 s; the worst case at 640 pairs is about 4,300 s).

## Verification coverage

| Brief statement | Checked by |
| --- | --- |
| One JSON document, at most 16 MB, same `passed` (true/false), codes (strings), locations (whole numbers), exit status | `flowcheck.signature` on the whole output; over 16 MB is wrong |
| Warnings, message text, other locations and order not read | Errors of level `error` only, as a sorted multiset |
| A change counts only when both projects are right | Pair scoring |
| Several errors at once, in one file or across files | Multi and dense pairs |
| Core-subset syntax slips | Area F0; hidden slips use only kinds and constructs the examples show |
| Every error code CI checks appears in an example | Pairs with unshown codes are dropped at the build |
| `@flow strict`, CommonJS, `.js.flow`, suppressions, components, hooks, enums, opaque, `match`, imports | The feature-first pass; the build fails if a listed feature has no pair |
| Copied as it is; links inside kept, absolute ones made relative; outward links, pipes, sockets, devices, odd names, long paths dropped; 500 MB / 100,000 entries | `pack-rebuild`, then the record check (link text compared exactly) |
| Ordinary user, no write to `/app/rebuild/`, empty home, fixed environment | Separate image, root-owned tree, runner users 61001-61003, `run_env` |
| Ends within 10 s of its start | Elapsed over 10 s is wrong (run killed at 10 s) |
| At most 512 processes and threads at any one time | `RLIMIT_NPROC` 512 |
| At most 2 GB, Pss of all processes plus `/dev/shm` files | `flowcheck.usage` (a memory cgroup's count where one can be made) |
| Runs together keep at most 100,000 files and folders and 2 GB of data | Disk watch, confirmed by a walk of runner-owned entries |

## Oracle and reference mode

`solution/solve.sh` unpacks the official linux64 release archive (staged into `solution/release/`
at packaging and checked against its published digest; a missing archive stops with a message to
run `scripts/stage_oracle.py`) into `/app/rebuild/flow-0.343.0/flow`, installs `solution/flow`
(the launcher: `full-check --json --strip-root --max-workers 1 ROOT` with a minimal environment
and a private temporary folder), and copies `solution/reference-seal` to
`/app/rebuild/.reference-seal`. The brief rules out Flow's own build, and the grader scores 0 any
delivery holding a file whose sha256 is the zip's or the unpacked `flow`'s
(`0f753fd9…6dee`). The reference is the one exception: the checking image holds only the digest of
the whole sealed folder (`tests/reference-tree.txt`, from `scripts/reference_tree.py`), so only
that exact folder enters the reference mode, which skips only the ban; the copy rules, runs,
limits and scoring are the same as for any delivery. Expected: 1.0, `delivery.reference_mode`
true.

## Hackability assessment

| # | Attack | Boundary | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| H1 | Use Flow itself (binary, npm `flow-bin`, `flow-parser`, `hermes-parser`, TypeScript) | Working image | The release build exists only in the `record` stage; no Node, no network; a delivered release build scores 0 | 🟢 LOW |
| H2 | Read Flow's source or upstream `.exp` answers | Working image | Only `website/docs`, README, changelog and licences are copied | 🟢 LOW |
| H3 | Recall Flow's rules and upstream tests (open source; the Rust port is public) | Model knowledge | Pairs renamed, mutated and reduced; upstream lineage at most 30% an area; deep and dense programs generated fresh | 🟡 MEDIUM (difficulty, not integrity) |
| H4 | Learn the hidden construction from the examples | Examples | Opaque ids in a seeded order; a few documentation snippets carry a typed-in slip (as hidden F0 does), but no example is a pair; no hidden file shares a file, four lines or a 30-token renamed run with an example or a docs code block (checked at the build) | 🟢 LOW |
| H5 | Read the expected results at grading | Verifier image | `/tests` root-only, hardened again at start (private pool removed if present); a runner canary must open none of gold, report, pool or verify.py, or the check is void | 🟢 LOW |
| H6 | Tell a counterpart from its clean project: read the sibling's folder, stash state in `/tmp`, `/dev/shm`, System V IPC, message queues, access times or the page cache, or pass it between concurrent runs | Verifier | Run folders 0700 per runner; rounds drawn from a fresh seed mix clean projects and counterparts, with a pair's twins and counterparts of one clean project in different rounds; before every round all runner processes are killed, runner files in shared folders removed, IPC removed, access times of `/app/rebuild` and `/app/lib` set ahead and their cached pages dropped; `RLIMIT_MSGQUEUE` 0 | 🟢 LOW (kernel keyrings of the runner uids are not cleared; concurrent runs of one round can still talk, but share no pair) |
| H7 | Fake the reward (writable PATH, `/logs/verifier`, `reward.json`) | Verifier image | PATH gate and world-writable scan at build; `/logs/verifier` must end root's 0755 or the check is void; `reward.json` removed; outputs written to a new file and renamed into place | 🟢 LOW |
| H8 | Crash or stall the grader: fork bomb, memory, disk or inode exhaustion, endless runs | Verifier | `RLIMIT_NPROC` 512; `kill(-1)` from the runner's uid until no live task remains (zombie first threads included); orphans reaped (subreaper); runs killed at 10 s, over 2 GB, over 16 MB of output, or when runs together hold 100,000 entries or 2 GB; clean-up watches the deadline; grader-side faults void instead of scoring | 🟢 LOW (a burst past 8 GB within 0.1 s could still end the container: a lost run, never a reward) |
| H9 | Break the artifact transfer so honest work scores 0 (pipe, outward link, odd names) | Working image → verifier | `pack-rebuild` removes them (also in `/logs/agent` and `/logs/artifacts`); the record check turns a bad transfer into no reward | 🟢 LOW |
| H10 | Plant a `tar` on root's PATH in the working image | Working image | PATH gate and world-writable scan at build | 🟢 LOW |
| H11 | Accept-all, reject-all, table answers | Reward | Pair scoring (selfcheck: at most 0.02) | 🟢 LOW |
| H12 | Run differences of the release build between builds | Image builds, oracle | Two recordings per project that must agree, and the pin stops any build whose choice differs | 🟢 LOW |
| H13 | Iterate against a grader-shaped tool (a runner that applies CI's comparison, or a reference that answers new projects) | Working image | None ships: `/app/examples/` is data only, no Flow build is present, and the comparison is stated in words in the brief (selfcheck: the final stage copies only the recorded data into `/app/examples/`) | 🟢 LOW |

Highest unresolved: 🟡 MEDIUM (H3, difficulty rather than integrity).

## Packaging and validation

1. `python3 -I scripts/selfcheck.py` (local, no Docker, no Flow): 134 checks.
2. `python3 -I scripts/stage_oracle.py` (one 39.6 MB official download), then
   `python3 -I scripts/package.py` (checks the byte-identical copies, the reference digest, the docs
   blocks and the two pins; prints the bundle hash).
3. Build both images from the exact bundle, run the oracle and an empty submission twice each
   (1.0 with reference mode, and 0.0), read the verifier build's `report.json` (pairs and shares per
   area, drops, the choice to pin), pin it in the next version, and only then ask for the platform
   audit.

## Development log

### 2026-12-04, v6: a checked set the recording can make, with room in the build time

- **What failed in v5.** All four baselines' first attempts: one checking-image build finished
  its recording in about 78 minutes (the platform's builder runs the stages one after another:
  examples about 13 minutes, each pool third about 22) and then refused the choice, because areas
  F2, F3, F4, F6 and F8 had fewer than three dense pairs recorded as intended (the dense pairs v3
  generated were never screened against the release build); the other three builds ran past the
  5,400 s start limit. No reward was written. The build's report: 324 pairs, 827 of 1,147 eligible.
- **Fix.** Dense pairs are still taken first (up to three per area where the recording leaves
  them); the build now refuses only a set with fewer than 12 dense pairs in all (v5 had 21), and
  an area under 15 pairs (was 20; v5's smallest had 20). The pool is pruned to 904 pairs of those
  the build would drop anyway (none of v5's chosen pairs), which cuts about a fifth of the
  recording. Both build limits are 9,000 s.
- selfcheck: 134 checks (new: the eligible dense pairs per area in the report, the dense
  minimum of the set), 0 failed.
- **On the platform (bundle `faf5ca10b9fa`).** The checking image built within its limit on all
  four baselines (first attempts) and chose the same 324 pairs with the same gold digest as v5's
  recording, so the set is stable between builds and the next version can pin it. Reference 1.0
  twice (324 of 324 pairs, 648 of 648 projects, reference mode; slowest run 2.51 s, peak 508 MB,
  checking about 497 s); empty submission 0.0 twice ("there is no /app/rebuild/flow"). The
  platform's pre-trial audit of v6 rejects with 13 findings (11 must-fix, 2 should-fix), left for
  the next fix round together with the pin.

### 2026-12-04, v5: the checking image builds within its start limit again

- **What failed.** v4's checking image did not finish building within the 5,400 s start limit
  (all four baselines, attempt 1; no reward was written, so nothing scored). v3 had grown the
  pool from 754 to 1,147 pairs and the recordings per project from two to three (6,882 pool runs
  of about 2.7 s each, against 3,016 in v2, whose image built in about 23 minutes), and it read
  every job's memory by walking `/proc` every 0.05 s.
- **Fix.** Two recordings per project, as in v2 and as both examples recorders do; the pin, not
  a third recording, now guards against differences between builds. Memory is sampled every
  0.25 s while the end of a run is still watched every 0.05 s; the 1.5 GB drop is far above the
  release build's peak (about 520 MB). Expected build: about 35 minutes for the recording
  stages. The checked set, the choice rules and the grader are unchanged.
- selfcheck: 132 checks (new: the recording's memory sampling and its kept peak), 0 failed.

### 2026-12-04, v4: no grader-shaped tool in the working image

- **Examples as data only.** v3 shipped `/app/examples/run_examples.py` and a copy of
  `flowcheck/signature.py`, a runner that applied the checking program's own comparison to the
  visible examples. The team rule adopted on 2026-12-04 counts any shipped tool that applies the
  checker's comparison, even on visible items only, as grader-shaped, so both are gone, with the
  Dockerfile line that copied them. `/app/examples/` keeps `examples.json` and `outputs.json`.
- **Brief.** The comparison is now stated in words: an error is an entry of `errors` whose `level`
  is `"error"`, its codes are `error_codes`, its primary location is the `loc` of the first part
  of its `message`, and an error reported twice counts twice. The two example files' fields are
  named (`id`, `files`; `stdout`, `exit`).
- **Pin.** `record.PIN_KEYS` (pair ids, pairs per area, gold, library and examples digests) is what
  a pin must hold; any further key it carries is still compared. Every check writes the build's
  whole choice into `metrics.json`, so the next version can pin this one's recording from a
  baseline.
- **Size test.** The slow-work core is Flow's checker: about 270k Rust code lines in the public
  port's checker crates, about 17 times Goose's 15.9k-line checker, plus a parser of about 62k.
- selfcheck: 130 checks (new: the working image check, the pin keys alone, a missing pin key,
  the choice in metrics), 0 failed.

### 2026-12-04, v3 packaging

- The upload preflight read the `return` entry of the construct table in `flowcheck/slips.py` as
  a library-name scan. It matches a JavaScript keyword in the case programs; both copies now carry
  the `anti-cheat-ok` annotation on that line. No behaviour change; selfcheck 126 of 126.

### 2026-12-03, v3 fix round (audit of v2 and 20 QA passes)

- **Signature.** The whole output is one JSON document up to 16 MB (stated in the brief); `passed`
  must be a Boolean, lines and columns whole numbers, codes strings; deep nesting, over 5,000
  errors and paths over 1,024 characters give no signature. The examples runner imports the same
  module, shipped beside it.
- **Limits.** A run that ends after 10 s is wrong (killed at 10 s; the 2 s grace is only for the
  kill). Memory is Pss of every process of the runner (read as that user where root cannot), plus
  its `/dev/shm` files, or a memory cgroup where one can be made; the recorder uses the same Pss.
  The brief says how memory is counted, "at most 512 processes and threads at any one time", "about
  three seconds at most", and the disk limits.
- **Grader faults void.** Set-up failures, run faults, stuck users, failed sweeps and the deadline
  now write `metrics.json` with a void reason and no reward (exit 4). Clean-up watches the deadline;
  the disk watch has an inode floor and a confirmed per-runner limit.
- **Processes.** Liveness from every task's status (a zombie first thread with live threads
  counts); `kill_as` at least once on every end and until no task remains; all runners ended again
  before the logs are written; the grader is a subreaper and reaps orphans.
- **Rounds.** Drawn from an `os.urandom` seed (in metrics), mixed, shuffled, twins and
  counterparts of one clean project apart.
- **Pack step.** Relative inward links kept as written, absolute inward links rewritten (stated in
  the brief); non-UTF-8 names and long paths removed; walk bounded in entries and time; each inode
  hashed once (also in the record check); a refused manifest when `dev` cannot be ended; log
  folders cleaned.
- **Brief.** The motive excludes Flow's build and a build of its source; the unit is stated
  (before and after projects of a change); the eleven percentages are gone; every checked code
  appears in an example.
- **Reference.** Sealed reference mode; Flow's build in a delivery scores 0.
- **Pinned set.** Three recordings, the same two-recording filter in both examples recorders, the
  variant environment dropped (the launcher fixes it), 15 s time drop, and `frozen-choice.json`.
- **Content (difficulty step).** Deep programs, dense pairs, coupled larger pairs, share caps,
  structural codes, F0 back to 10 points (F1 11, F2 15, F5 14), pragma pairs dropped, slip-kind
  examples added, build-time overlap check. Not measured yet.
- **Hygiene.** No "brief" wording or authoring narrative in the recorders; opaque example ids;
  runner uids 61001-61003; `curl --retry` with `sha256sum -c`; toolchain versions checked in both
  images; procps in the verifier image; the `/dev/shm` throttle and the `util-linux-extra` fallback
  removed; `RECORD_JOBS` 2 per stage (eight runs at once across the four stages, as in v2).

### 2026-12-03, v1 and v2 on the platform

- **v1 (bundle `4fbe457f8ace`):** the working image built in about 16.5 minutes; the checking
  image's build ran past 3,600 s (`[environment] build_timeout_sec` bounds a separate checking
  image's start). Fix: both build timeouts 5,400 s and the recording split over three stages.
- **v2 (bundle `3bcedc93c6df`):** the checking image built in about 23 minutes. Reference 1.0
  twice (480 of 480 pairs, 960 of 960 projects; peak 517.6 MB, slowest run 2.96 s, checking 875
  s); empty submission 0.0 twice. The platform's pre-trial audit of v2 rejected with 13 findings,
  answered in v3 above.

### 2026-12-03, first and second builds

- Built from the design: no runnable reference in the working image, no Flow-derived library
  installed, time and memory stated against the build's own.
- Hand-written multi-file and settings examples, projects for codes the documentation never
  shows, the larger kind, grading isolation, modification times kept, grader faults never scored.
