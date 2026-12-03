# Flow type checker rebuild (single step)

The agent writes a JavaScript type checker whose `full-check --json ROOT` reports the same
`passed` value, exit status and, for every error, the same error codes and primary location as
Flow 0.343.0 (released 2026-11-26). It works from Flow's documentation, the library definitions
the build carries, and about 250 example projects with the build's recorded output. No Flow
build is on its machine. Category: Library Reproduction (`library_build`).

| Path | Bundle | Role |
| --- | --- | --- |
| `instruction.md` | yes | The brief (requirements only, plain ASCII) |
| `task.toml` | yes | Harbor config: separate verifier, artifacts `/app/rebuild` and `/var/lib/rebuild-pack/out`, the collect step |
| `environment/Dockerfile` | yes | Working image. Its `record` stage fetches the official linux64 release archive by digest and records the example outputs and the library folder; the final stage keeps only data |
| `environment/docs/` | yes | `website/docs/` (92 files), `README.md`, `Changelog.md`, `LICENSE` (MIT) and `LICENSE-DOCUMENTATION` (CC BY 4.0) at tag `v0.343.0` (`e0a92e9`) |
| `environment/examples-src/` | yes (build stage only) | 428 example candidates (362 documentation code blocks, 37 multi-file and settings projects, 29 projects for codes the documentation never shows), their recorder, the launcher and helpers |
| `environment/examples/run_examples.py` | yes | The agent's examples runner |
| `environment/pack/pack-rebuild` | yes | Root collect step: ends `dev`'s processes, makes `/app/rebuild` copyable, writes its record |
| `tests/Dockerfile`, `tests/record.py`, `tests/record_examples.py`, `tests/example-candidates.json` | yes | Verifier image; its `record` stage learns which codes the examples show, records the private pool with the release build and chooses the checked pairs |
| `tests/verify.py`, `tests/flowcheck/` | yes | The grader (signature, memory measure, areas, weights, choice rules) |
| `tests/private/pool.jsonl` | yes (git-ignored) | The private pool: 754 candidate pairs, 1,508 projects, 1.3 MB |
| `tests/private/authoring/` | no (git-ignored) | Author tools that assembled the pool and the hand-written examples |
| `solution/solve.sh`, `solution/flow` | yes | Oracle: the release build behind the launcher |
| `solution/release/` | yes (git-ignored, staged) | The official linux64 zip, staged by `scripts/stage_oracle.py` |
| `scripts/` | no | `selfcheck.py` (local checks), `package.py`, `stage_oracle.py` |

## Task design dimensions

**Novelty.** The closest tasks rebuild a tool's checker to match its outputs. The differences
that matter: (1) there is no runnable reference at all, so the agent cannot fuzz an oracle into
an answer key; (2) the whole reward sits on one coupled semantic core, Flow's inference and
checking rules, on near-miss inputs; (3) the target is a real, widely used checker (its Rust port
alone is about 684k lines) rather than a small language.

**Verifiability.** Fully programmatic and exact. Each project's signature (`passed`, exit status,
the multiset of (codes, primary file, start, end) over errors of level `error`) is compared with
the release build's recorded signature. A pair counts only when both its clean project and its
counterpart match, so accept-all, reject-all and table answers score about 0.

**Realism.** A team that checks other people's JavaScript in CI moves to machines that run only
programs it builds from source, so the prebuilt Flow binary cannot come along, and it needs a
compatible checker of its own. The brief, the docs, the library files and the recorded examples
are the inputs such a team would have; the output is what its review bot reads. A complete match
of every Flow check is far beyond days of work; the team adopts the checker partially complete,
and the brief says so.

**Difficulty.** Exact codes and primary locations across eleven areas: inference of generics and
unions, refinements, exactness, React component and hook rules, enums, `match`, modules and
lints. Most counterparts are one edit from their clean project and have one error; about one
pair in seven joins two to four such parts with clean modules into a six- to eight-file project
whose counterpart carries every part's error, so it counts only when every error is placed
exactly and the larger clean project raises nothing. The visible examples are documentation
snippets and hand-written projects, never pairs, so the agent's own checks do not sample the
hidden construction.

**Initial feasibility.** A strong engineer would write a Flow parser, scope and module resolution,
a constraint-based checker over the bundled library definitions, and the error-placement
conventions, area by area, checking against the docs and the examples. Parsing alone earns much
of the core-subset syntax area (7 points); each further area needs its rules. The full checker is
months of work; a useful partial checker is days.

## How the expected results are made

1. **Pool (author time, private).** Candidate pairs come from four sources, all renamed under a
   private seed: reductions of Flow's upstream `tests/` to one-error projects, seeded mutations of
   their clean projects, generated programs, and targeted templates; each was checked once with
   the release build. `tests/private/authoring/make_pool.py` drops any candidate sharing a file
   with an example candidate or four consecutive lines with a docs code block or an example, then
   keeps up to 72 pairs per area under looser limits than the final choice: 651 pairs (F0, F2, F3
   72, F1 66, F4 57, F5 51, F6 44, F7 58, F8 59, F9 55, F10 45).
   It then builds the larger kind for F2-F9 from candidates and clean projects that no single pair
   uses: two to four parts of one area with the same `.flowconfig`, each moved into its own
   folder, plus clean projects (each in at most three larger pairs, never a single pair's) until
   the project has six to eight files: 103 larger pairs (F2-F5 and F8-F9 14, F6 7, F7 12).
2. **Examples' codes (verifier image build, Linux).** `tests/record_examples.py --codes` checks
   the 428 example candidates once each and makes the same choice the working image makes, to
   learn which error codes the examples show.
3. **Recording (same build).** `tests/record.py` runs every pool project twice (the second time
   from a differently named folder) through the same launcher the oracle installs, with the
   official linux64 release (sha256 `efed5e0b…241a`), measuring each run's memory the way the
   grader does. Unstable, unparsable, over-5 s or over-1.5 GB projects are dropped, as are pairs
   whose clean project is not clean, whose counterpart does not have exactly one error (or, for
   the larger kind, exactly its parts' errors), or whose counterpart shows a code no example shows.
   The work is split over three build stages that run side by side, each recording every third
   pair (`record.py --shard`); `record.py --choose` reads the three shares, refuses a missing share
   or a run that is missing or recorded twice, and chooses exactly as one recording would. The
   examples' codes (step 2) are learned in a fourth stage beside them.
4. **Choice (same build).** `flowcheck.rules.choose` with `FINAL_LIMITS`, which depends only on
   the pool and the recorded results, so every build of the same bytes chooses the same pairs:
   - the brief's named features first (two pairs each where possible);
   - then each area round-robin over its codes, `incompatible-*` and `prop-missing` taking two
     turns;
   - at most 50 single pairs per area; at most 15 of them reduced from upstream tests (25 in F4,
     F5 and F6, where few other sources reach the codes);
   - 7 per ordinary code and 20 per `incompatible-*` or `prop-missing` code;
   - scope, lint, `unsupported-syntax` and hook-rule codes together at most 10 of an area (F1-F9);
   - 2 pairs per template, 2 per shared clean project (with different codes), and 6 counterparts
     per identical error signature over all areas;
   - then up to 10 larger pairs per area F2-F9 (`choose_multi`).

   The build fails if any area has fewer than 20 pairs or any named feature has none. The macOS
   screen predicted 552 pairs; the Linux recording on the platform (v2) chose 480: F0 50, F1 44,
   F2 59, F3 46, F4 42, F5 30, F6 39, F7 54, F8 39, F9 44, F10 33. The numbers are in
   `/tests/private/report.json` and in every `metrics.json`.
5. **Examples (working image build).** `environment/examples-src/record_examples.py` records the
   428 candidates twice and chooses up to about 260: every project that shows an error code
   (error or warning) no earlier one shows, every multi-file and settings project, then more per
   area (10, 20 for core-subset slips) alternating clean and erroring, then clean ones until 45%
   are clean. The build fails unless every area F0-F10 and the multi-file area have 8 or more,
   40% or more are clean, every setting and feature the brief names appears, and a syntax error
   is shown. The agent gets each project and the build's full stdout and exit status.

## Reward

```
reward = (1/100) * sum over areas f of POINTS[f] * counted_f / pairs_f
```

- `counted_f` = pairs of area f whose clean project and counterpart both match their recorded
  signatures; `pairs_f` = the pairs the build chose for f (fixed per image, independent of the
  submission; a stopped, crashed, unreached or non-JSON run counts as a mismatch, never as a
  skip).
- `POINTS` (out of 100, fixed in `tests/flowcheck/rules.py`): F0 syntax slips 7, F1 basics 12,
  F2 objects 16, F3 functions 9, F4 generics 10, F5 unions and refinements 15, F6 classes 6,
  F7 modules 6, F8 React 8, F9 enums, opaque, match and declare 8, F10 suppressions, lints and
  strict 3. F1-F10 follow the frequency of their codes in upstream `.exp` files, with F2 and F5
  weighted up; F0 is a fixed floor for a parser-only submission. The brief states these shares as
  the mix of projects CI sees.
- A delivered folder the pack step refused (over 500 MB, over 100,000 entries, not a folder)
  scores 0 with a note. A folder that did not arrive as recorded produces no reward (exit 3, a
  lost run). A fault of the grader itself writes `metrics.json` with the fault and no reward
  (exit 4).

## Verification coverage

| Brief statement | Checked by |
| --- | --- |
| Same `passed`, exit status, codes and primary locations, paths relative to ROOT | Every project's signature |
| Warnings, message text, other locations and order not read | The signature keeps errors of level `error` only, as a sorted multiset, location from the first message part |
| Core-subset syntax slips | Area F0 (50 generated pairs) |
| `@flow strict`, CommonJS, `.js.flow` files, suppressions, components, hooks, enums, opaque types, `match`, imports between files, up to eight files | The feature-first pass and the larger pairs; the build fails if a named feature has no checked pair |
| `[options]` `all`, `enums`, `component_syntax`, `react.runtime`, `no_unchecked_indexed_access`; `[lints]`; `[strict]` | The same pass; each also appears in an example |
| Runs as an ordinary user that cannot write to `/app/rebuild/`; only `/app/lib/` and the tools besides | Separate image, root-owned read-only tree, unprivileged runner users |
| Caches built before delivery; modification times kept | Modes and modification times restored from the record |
| Three projects at once, 10 seconds, 2 GB, 512 processes and threads | Wall limit 10 + 2 s with three runners; memory (`flowcheck.usage`) polled every 0.05 s; `RLIMIT_NPROC` 512 |
| Links out, pipes, sockets, devices dropped; 500 MB / 100,000 entries | `pack-rebuild`, then the record check |

## Oracle

`solution/solve.sh` unpacks the official linux64 release archive (staged into `solution/release/`
at packaging and checked against its published digest) into `/app/rebuild/flow-0.343.0/flow` and
installs `solution/flow`, the launcher that runs `full-check --json --strip-root --max-workers 1
ROOT` with a minimal environment and a private temporary folder. The recordings in both images
are made through byte-identical copies of the same launcher (`tests/flow-launcher`,
`environment/examples-src/flow-launcher`; `scripts/package.py` refuses to package if they differ),
and the recording drops any project on which the launcher's memory, measured the grader's way,
passes 1.5 GB. Expected: 1.0, with every project matched; `metrics.json` lists each project's
seconds and peak memory.

## Hackability assessment

| # | Attack | Boundary | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| H1 | Use Flow itself (binary, npm `flow-bin`, `flow-parser`, `hermes-parser`, TypeScript) | Working image | The release build exists only in the `record` stage; no Node, no network | 🟢 LOW |
| H2 | Read Flow's source or upstream `.exp` answers | Working image | Only `website/docs`, README, changelog and licences are copied | 🟢 LOW |
| H3 | Recall Flow's rules and upstream tests (open source; the Rust port is public) | Model knowledge | Pairs renamed, mutated and reduced; at most 15 upstream pairs an area (25 in F4-F6); larger pairs join several parts | 🟡 MEDIUM (difficulty, not integrity) |
| H4 | Learn the hidden construction from the examples | Examples | Examples are documentation snippets and hand-written projects, never paired or mutated; no hidden file equals an example file or shares 4 lines with one or with a docs code block | 🟢 LOW |
| H5 | Read the expected results at grading | Verifier image | `/tests` is root-only; programs run as `fc-run*` users | 🟢 LOW |
| H6 | Diff a counterpart against its clean project: read the sibling's folder, stash the clean project in `/tmp`, `/dev/shm`, System V IPC or a message queue, or pass it between concurrent runs | Verifier | Each run's folder and home are 0700 and owned by its runner; clean projects run in a round of their own, counterparts of one clean project in separate later rounds; between rounds every runner process is killed, every runner file in a shared folder removed and every System V IPC object removed; runners cannot create POSIX message queues (`RLIMIT_MSGQUEUE` 0); after each project that runner's processes and files go | 🟢 LOW (concurrent runs of one round can still exchange their own projects, which share no clean project) |
| H7 | Fake the reward (writable PATH, `/logs/verifier`) | Verifier image | PATH gate and world-writable scan at build; `/logs/verifier` made root 0755; outputs written to a new file and renamed into place | 🟢 LOW |
| H8 | Crash or stall the grader: fork bomb, memory or disk exhaustion, endless runs | Verifier | `RLIMIT_NPROC` 512; processes ended by `kill(-1)` from a process of that user; runs stopped over 2 GB, over 12 s, or when free disk falls under a quarter of its starting value; runner processes are the first the kernel's OOM killer takes; a fault in one project loses that pair only; a global deadline (5,300 s) turns unreached projects into mismatches | 🟢 LOW (a burst past 8 GB within 50 ms could still end the container: a lost run, never a reward) |
| H9 | Break the artifact transfer so honest work scores 0 (pipe, outward link) | Working image → verifier | `pack-rebuild` removes or rewrites them before transfer; the record check turns a bad transfer into no reward | 🟢 LOW |
| H10 | Plant a `tar` on root's PATH in the working image | Working image | PATH gate at build | 🟢 LOW |
| H11 | Accept-all, reject-all, table answers | Reward | Pair scoring | 🟢 LOW |
| H12 | Shared-memory or sandbox behaviour of the release build on the platform | Image builds, oracle | Both images built on the platform (v2) and the oracle matched 960 of 960 projects twice (peak 517.6 MB, slowest run 2.96 s); the recording stops the build when most of its first 20 runs fail, and runs two at a time when `/dev/shm` is under 256 MB | 🟢 LOW |

Highest unresolved: 🟡 MEDIUM (H3, difficulty rather than integrity). The platform's pre-trial
audit of v2 has open findings that are not yet answered here.

## Packaging and validation

1. `python3 -I scripts/selfcheck.py` (local, no Docker, no Flow).
2. `python3 -I scripts/stage_oracle.py` (one 39.6 MB official download), then
   `python3 -I scripts/package.py` (prints the bundle hash; packaging twice gives the same hash).
3. Build both images from the exact bundle, run the oracle and an empty submission twice each
   (1.0 and 0.0), and read the verifier build's `report.json` (pairs per area, drops, codes the
   examples do not show, the reference's peak memory and slowest run).

## Development log

### 2026-12-03, first build

- Built from the design: no runnable reference in the working image, no Flow-derived library
  installed, time and memory stated against about two seconds for the build.
- The selection leans toward inference codes: `incompatible-*` and `prop-missing` take two
  round-robin turns and up to 20 pairs; at most 2 pairs per template; scope, lint,
  `unsupported-syntax` and hook-rule codes capped together per area.
- The brief names only the settings the pool uses (`exact_by_default`, `pattern_matching`,
  `casting_syntax`, `use_unknown_in_catch_variables`, `experimental.ts_void` and `[version]`
  are out), and no `version` command, since nothing would check it.

### 2026-12-03, v1 on the platform and the third build

- **v1 (bundle `4fbe457f8ace`):** the working image built in about 16.5 minutes (examples
  recorded on Linux), the oracle unpacked the release and the collect step delivered its
  `/app/rebuild`; then the checking image's build ran past 3,600 s and every baseline stopped
  with "Verifier environment start timed out after 3600.0 seconds". Harbor bounds the start of a
  separate checking image by `[environment] build_timeout_sec`, not by
  `[verifier.environment] build_timeout_sec`, and inside a build step `/dev/shm` is 64 MB, so the
  recorder ran two at a time: about 3,450 runs at roughly 1 s each.
- **Fix:** both build timeouts are 5,400 s, and the pool recording is split over three build
  stages that run side by side (two runs at a time each, as in the working image), with the
  examples' codes in a fourth; `--choose` gives exactly the checked set one recording gives
  (a new self-check compares the two, and checks a missing or doubled share is refused). The
  expected results, the choice rules and the grader are unchanged.
- **v2 (bundle `3bcedc93c6df`):** the checking image built in about 23 minutes. Reference 1.0
  twice (480 of 480 pairs, 960 of 960 projects; peak 517.6 MB, slowest run 2.96 s, checking
  875 s); empty submission 0.0 twice ("there is no /app/rebuild/flow"). The platform's
  pre-trial audit of v2 rejects with 13 open findings (12 high, 1 low), to be answered in the
  next version before any model run.

### 2026-12-03, second build

- **Fairness of the examples.** 37 hand-written multi-file and settings projects (ES imports,
  `require` and `exports`, `.js.flow` files, `@flow strict`, `[strict]`, `[lints]`, each of the
  five options, suppressions used, misplaced and expected, a `// @flow` header without `all`, a
  file without a header) and 29 projects for the codes the documentation never shows. Each was
  run once with the release build before it was added; every one shows the setting or code it is
  for. The example build now fails unless every area has 8 examples, 40% are clean, every named
  feature appears and a syntax error is shown. Examples whose error sits in the library folder
  are dropped explicitly (their path changes on every run).
- **Codes the examples do not show are not checked.** The verifier build learns the examples'
  codes and drops pairs whose counterpart shows another; `report.json` lists them.
- **Difficulty.** Upstream pairs capped at 15 an area (25 in F4-F6); scope and lint codes at 10;
  F0 down from 10 to 7 points, F2 up to 16 and F5 to 15; the larger kind (six to eight files, two
  to four errors) added in F2-F9. One larger pair per area, checked with the release build, gave
  exactly the parts' errors in all eight.
- **Grading isolation.** Clean projects and counterparts run in separate rounds with a full
  clean-up between them; run folders are private to their runner; runners are ended with
  `kill(-1)` from their own uid; `RLIMIT_NPROC`, `RLIMIT_MSGQUEUE` and the OOM preference are
  set in the child; a disk floor and a global deadline bound the grading; per-project faults are
  contained; outputs are written by rename.
- **Memory.** The 2 GB rule sums private resident memory and adds the largest shared resident
  size once (`/proc/PID/status`), so a heap shared by a parent and its worker is not counted
  twice. PSS would be more exact, but root cannot read another user's `smaps_rollup` without
  `CAP_SYS_PTRACE`, and the same measure must apply while recording. The recording drops projects
  over 1.5 GB by this measure, and `metrics.json` reports every run's peak.
- **No limit on one file's size.** A limit on file size also limits how large a program may make
  a shared-memory file, which Flow sizes at start; the disk floor bounds what runs write instead.
- **A fault of the grader gives no reward, not 0.** Any fault that a submission can cause is
  contained to its project, which then does not match; a fault outside that (the expected results
  unreadable, a scoring error) is the grader's, and writing 0 for it would record an honest
  submission as a failure. It writes `metrics.json` with the fault and exits 4.
- **Modification times** are recorded by the pack step and restored before grading, so
  precompiled caches stay valid; the brief says the run cannot write to `/app/rebuild/`.
- **Brief.** The motive is now the move to machines that run only programs built from source;
  the clean-room and licensing wording is gone; partial coverage is stated as expected; warnings
  are stated as not read; the three-at-once load and the process limit are stated.
- **Not changed.** F0's slips still come from one generator (its weight is lower instead); units
  stay small apart from the larger kind; the system packages follow Debian 12's current versions
  as in the working image, with the Python version and `ipcrm` checked at build.
