# Flow type checker rebuild (single step)

The agent writes a JavaScript type checker whose `full-check --json ROOT` reports the same
`passed` value, exit status and, for every error, the same error codes and primary location as
Flow 0.343.0 (released 2026-11-26). It works from Flow's documentation, the library definitions
the build carries, and 212 example projects with the build's recorded output. No Flow build and
no Flow source is on its machine, and there is no network. Category: Library Reproduction
(`library_build`).

| Path | Bundle | Role |
| --- | --- | --- |
| `instruction.md` | yes | The brief (requirements only, plain ASCII) |
| `task.toml` | yes | Harbor config: separate verifier, artifacts `/app/rebuild` and `/var/lib/rebuild-pack/out`, the collect step |
| `environment/Dockerfile` | yes | Working image. Its `record` stage fetches the official linux64 release archive (curl with retries, then `sha256sum -c`), records the pinned examples and copies out the library folder; the final stage keeps only data, builds a small program in each toolchain as `dev`, and checks the toolchain versions and that nothing is writable by everyone |
| `environment/docs/` | yes | `website/docs/` (92 files), `README.md`, `Changelog.md`, `LICENSE` (MIT) and `LICENSE-DOCUMENTATION` (CC BY 4.0) at tag `v0.343.0` (`e0a92e9`) |
| `environment/examples-src/` | yes (build stage only) | 436 example candidates, their recorder, the examples pin (`frozen-examples.json`: the 212 chosen ids and the listing digest), the launcher, the shared signature, slip and library-capture modules. None of it reaches the final image: `/app/examples/` holds only the recorded `examples.json` and `outputs.json`, as data, with no runner and no copy of the comparison |
| `environment/pack/pack-rebuild` | yes | Root collect step: ends `dev`'s processes, makes `/app/rebuild` copyable, writes its record, cleans the log folders |
| `environment/toolchain-check.sh`, `tests/toolchain-check.sh` | yes | The same toolchain versions in both images (byte-identical copies) |
| `tests/Dockerfile`, `tests/unpack_release.py`, `tests/capture_lib.py` | yes | Verifier image. Its `lib` stage copies the release build's library folder out (the same program and digest as the working image); it records nothing else |
| `tests/verify.py`, `tests/flowcheck/` | yes | The grader (signature, memory and process measures, areas and points, project writing) |
| `tests/private/gold.json`, `tests/gold-sha256.txt` | yes (gold git-ignored) | The 397 checked pairs with their expected signatures, about 1.0 MB, and the digest the build and the grader check |
| `solution/solve.sh`, `solution/flow` | yes | Oracle: the release build behind the launcher |
| `solution/release/`, `solution/source/`, `solution/source-manifest.txt` | yes (the two folders git-ignored, staged) | The official linux64 zip, and the source of that build (Flow's `rust_port/` and library definitions at the tag, 1,010 files, 29 MB) to read, each file checked against its git blob digest in the manifest. Fourteen files are not the tag's: the 13 TypeScript declarations with Flow's changes (`tslib_patched/<name>.d.ts`, made by `stage_oracle.py` from the tag's `tslib/` and `tslib_patches/`), and `flowlib_contents.rs`, whose macro reads them; the manifest lists them as added and modified |
| `scripts/` | no | `selfcheck.py` (222 local checks), `package.py`, `stage_oracle.py` (stages the release and the source, and makes the 14 derived files), `overlap.py` |

## Task design dimensions

**Novelty.** Closest tasks, and what differs:

- `goose-compiler-rebuild` (swe-marathon-2 main, app_clone): rebuild a compiler against its
  outputs. Goose has a runnable reference in the working image; here there is none, so outputs
  cannot be fuzzed out of an oracle, and the reward sits on one coupled inference core.
- `roc-01-type-checker` (swe-marathon-2 PR #31, ours): a type checker for a small language with
  recorded reports. Flow is a widely used checker of a real language (its Rust code is about 684k
  lines), with React, enums, `match`, modules and lints in scope.
- `dogwood-policy-rebuild` (ours): a clean-room rebuild of a policy tool with an execute-only
  build available. Flow ships no build at all; the agent works from docs and recorded outputs.
- SWE-Marathon v1 `rust-java-lsp`, FrontierSWE `dependent-type-checker` and
  `lean-4-kernel-type-checker`, ProgramBench (200 rebuilds from execute-only binaries): named in
  the team's landscape notes as the nearest public neighbours; not checked file by file here
  (unverified). None of them targets Flow's checker as far as those notes show.
- Overlap recorded: Flow's source is public (models may recall parts of it), and part of the
  checked set is reduced from Flow's upstream `.exp` tests (capped at 30% of each area when the
  set was chosen).

**Verifiability.** Fully programmatic and exact. Each project's signature (`passed`, exit status,
the multiset of (codes, primary file, start, end) over errors of level `error`) is compared with
the release build's recorded signature, read strictly from the whole output (one JSON document,
no `NaN` or `Infinity`, no repeated key, lines and columns as JSON integers, the primary location
only from `loc`). The brief states the unit: a change counts only when both its before and after
projects come out exactly right, so accept-all and reject-all score 0 (selfcheck, on the shipped
expected results: at most 0.02).

**Realism.** A team that checks other people's JavaScript in CI replaces Flow in its review
service with a checker of its own, which it will maintain and extend; to start, the checker has
to report what Flow 0.343.0 reports. The brief, the docs, the library files and the recorded
examples are the inputs such a team would have; the output is what its review bot reads. The
team adopts the checker partially complete, change by change, and the brief says so.

**Difficulty.** Exact codes and primary locations across eleven areas. The checked set (chosen in
v3-v6, topped up in v7) holds deep programs (40 to 120 lines) where the wrong value reaches the
error through inferred types, with near-miss clean twins that Flow accepts only because the rule
under test carries the right type along the chain (at least half of every area F1-F9, 51% of
F1-F9 together); dense pairs with five to eight errors in one project (at least three in every
area F1-F9); larger pairs coupled through an index module that imports every part; and, from v7,
counterparts with 11 to 16 errors in one to five files (one in each of F1-F7 and F9) and
projects that set lints to `warn`. Per area, upstream lineage is at most 27%, short template
singles at most 14% and structural codes (placeable from syntax and name resolution alone) at
most 20%, under the caps of 30%, 15% and 25%; the selfcheck asserts every share from the private
construction records. Not yet measured: the predicted Opus mean on v2 was about 0.45 and the
step aims at 0.25-0.30; the measure is the first model runs, which wait for the platform's
pre-trial audit to accept the version. The lines that raise, lower or end the task were
registered before any model run.

**Initial feasibility.** A strong engineer would write a Flow parser, scope and module resolution,
a constraint-based checker over the bundled library definitions, and the error-placement
conventions, area by area, checking against the docs and the examples. Parsing alone earns much
of the core-subset syntax area (10 points); each further area needs its rules. The full checker
is months of work; a useful partial checker is days.

## How the expected results are made

1. **Pool (author time, private).** Sources, all renamed under a private seed: reductions of
   Flow's upstream `tests/`, seeded mutations of their clean projects, generated programs, short
   targeted templates, deep programs (22 shapes, 40-120 lines, near-miss clean twins), larger
   pairs of two to four parts with an index module, and dense pairs of five to eight parts. Each
   pair was kept only when its two recordings agreed, it took under 15 s and 1.5 GB, its clean
   project was clean and its counterpart had exactly one error (or exactly its parts' errors), it
   showed only codes, pragmas, slip kinds and core constructs the examples show, and it shared no
   whole file, four-line window or 30-token renamed run with an example candidate or a docs code
   block. v6 pruned the pool to 904 pairs. The pool and its authoring tools stay private; none of
   it is in the bundle.
2. **Choice (v5 and v6 checking-image builds).** The same 324 pairs were chosen on all five
   platform builds that finished (one in v5, four in v6), with the same expected results (gold
   digest `0337f008...`): F0 45, F1 22, F2 20, F3 28, F4 34, F5 32, F6 31, F7 21, F8 28, F9 36,
   F10 27; 21 dense pairs.
3. **Pin (v7).** The checking image no longer records or chooses anything. The expected results
   ship as data (`tests/private/gold.json`, pinned by `tests/gold-sha256.txt`; the image build and
   the grader both refuse another digest). The 324 pairs' results were reproduced from a recording
   with the macOS arm64 build of the same release (probe kit, read only): rebuilt in the v6 format,
   they have the Linux recordings' digest `0337f008...` byte for byte, so they are those
   recordings; the v7 signature reading gives the same signatures on all 648 projects. The 11 v7
   pairs were recorded twice with the same build (agreeing), checked for clean twins, codes the
   examples show and shared text, and are confirmed on Linux by the oracle's runs. Nine dense
   pairs (five to eight errors; F2 1, F3 3, F4 2, F6 1, F8 2) were written by hand and checked
   the same way, so every area F1-F9 holds at least three dense pairs (30 in all): 344 pairs.
   Then a near-miss top-up: the deep shapes had been capped at 8 pairs each, which left F1, F2,
   F4, F5, F6 and F7 under half near misses. The pool's unchosen deep pairs of those areas and 32
   fresh F4 programs (the pool's bounded-generic shape uses the legacy `<T: number>` bound, which
   this release reports as unsupported syntax, so it was rewritten with `extends`, plus a generic
   wrapper shape) were recorded with the same build, counterpart first. Of the 160 candidates,
   96 had a counterpart with exactly one error of the pair's area and a code the examples show,
   and a clean twin; 64 were refused (16 with a code no example shows, 32 with two errors, 16
   whose clean twin is not clean). Per area, the fewest eligible pairs that bring it to half were
   taken (at most 16 per shape), each recorded a second time (all agreeing), with no text shared
   with an example candidate or a docs block and no repeated counterpart signature: 42 pairs (F1
   7, F2 6, F4 21, F5 1, F6 1, F7 6). Like the other v7 additions, the Linux oracle runs confirm
   them. Result: 386 pairs, F0 45, F1 30, F2 28, F3 32, F4 58, F5 34, F6 34, F7 28, F8 30, F9
   37, F10 30. v8 adds five hand-written pairs recorded the same way (a config-only clean
   project, and `component_syntax` and `enums` each turned off): 391 pairs, F0 46, F8 32, F9 39.
   v9 adds three hand-written pairs (`renders?`, `renders*`, and four source files with an error
   across files) and three of the pool's unchosen deep near-miss pairs (one F7, two F8) by the v7
   near-miss rule, which keeps F7 and F8 at half near misses: 397 pairs, F7 30, F8 36.
4. **Examples (working image build).** `environment/examples-src/record_examples.py` records the
   212 pinned candidates (`frozen-examples.json`) twice and ships them under opaque ids
   (`ex-0001`, ...) in a seeded order; a pinned candidate with no full-check JSON, or a listing
   with another digest, stops the build. The pin is the choice three of the four v6 checking-image
   builds made (listing digest `18c10eac...`; one build made another), reproduced from a recording
   of all 436 candidates: every project that shows a new code, every multi-file or settings
   project and every project marked `always`, then more per area alternating clean and erroring,
   then clean ones until 45% are clean. Eight hand-written core-subset slips are marked `always`
   so every slip kind is shown. The chosen examples show every error code the checked set uses.
5. **Library folder (both images).** `capture_lib.py` (byte-identical in both) copies the release
   build's library folder after one run and stops the build unless its digest is `9b863325...`
   (the same on Linux and macOS builds).

## Reward

```
reward = (1/100) * sum over areas f of POINTS[f] * counted_f / pairs_f
```

- `counted_f` = pairs of area f whose clean project and counterpart both match; `pairs_f` = the
  pairs of f in the expected results (a stopped, crashed or non-JSON run is a mismatch).
- `POINTS` (out of 100, in `tests/flowcheck/rules.py`, not published): F0 syntax slips 10, F1 basics
  11, F2 objects 15, F3 functions 9, F4 generics 10, F5 unions and refinements 14, F6 classes 6, F7
  modules 6, F8 React 8, F9 enums, opaque, match and declare 8, F10 suppressions, lints and strict 3.
- **Raw score.** Every check that writes a reward also writes `/logs/verifier/score_raw.json`:
  `score_raw` = pairs that count / all pairs (before the points weight them), each area's
  `passed`, `total` and `points`, the project counts, the reward, and `reward_formula`
  (`sum(points*pairs_counted/pairs)/100`, version `flow-pairs-v1`). A check with no reward
  writes none and removes a stale one.
- **Delivery.** The pack step runs as root after the agent's session has ended: it ends every
  process of `dev` (or refuses the folder, which scores 0) and only then records the folder, so
  nothing of the submission runs between the record and the check. A refused folder scores 0. A
  folder whose record is missing or unreadable, or from which a listed entry is missing or
  arrives with another size, digest, type or link target, gives no reward (exit 3, metrics name
  the entry and the manifest digest): nothing of the submission runs after the record, so that
  is what a failed or damaged copy between the machines looks like.
- **Faults.** A fault on the grader's side gives no reward (exit 4, metrics give the void reason):
  a project that cannot be set up, a fault while a run is started, watched or finished, processes
  that cannot be ended, a failed clean-up between rounds, expected results whose digest is not the
  pinned one, a nearly full disk the runs did not fill, or the checking time running out
  (deadline 5,300 s; the worst case at 397 pairs is about 2,800 s).

## Verification coverage

| Brief statement | Checked by |
| --- | --- |
| One strict JSON document (no `NaN` or `Infinity`, no key twice), at most 16,000,000 bytes, same `passed` (true/false), codes, locations (JSON integers), exit status | `flowcheck.signature` on the whole output; over 16,000,000 bytes is wrong; no depth or integer-size limit on the parts not read (an iterative reader with the same grammar takes over past the C decoder's recursion limit; a long integer is kept as digits); a mutation table and a reader-agreement fuzz in the selfcheck |
| Every `errors` entry an object with a string `level`; every error's `error_codes` a list of strings (empty for a code-less error) | `flowcheck.signature`: any other entry, or null or missing codes on an error, gives no signature |
| Primary location is the `loc` of the first message part | Only `loc` is read; legacy `path`/`line` fields never stand in for it |
| Warnings, message text, other locations and order not read | Errors of level `error` only, as a sorted multiset; any number of warnings within 16,000,000 bytes |
| A change counts only when both projects are right | Pair scoring |
| The bot uses the checker once it gets at least three changes right whose counterpart has an error only checking types finds (codes outside the brief's list) | `rules.is_type_pair` and the gate in `score()`; `score_raw.json` keeps the raw fraction and the type-pair count (selfcheck: a syntax-and-structure-only checker scores 0, its raw score kept) |
| Several errors at once, in one file or across files | Multi and dense pairs, and counterparts with 11 to 16 errors |
| Any `[lints]` severity | Pairs whose projects set lints to `warn` (clean projects stay clean) and to `error` |
| Core-subset syntax slips | Area F0; the checked slips use only kinds and constructs the examples show |
| `@flow strict`, CommonJS, `.js.flow`, suppressions, components, hooks, enums, opaque, `match`, imports | Pairs using each listed feature (chosen feature first when the set was made) |
| Copied as it is; links inside kept, absolute ones made relative; outward links, pipes, sockets, devices, odd names, long paths dropped; 500,000,000 bytes / 100,000 entries | `pack-rebuild`, then the record check (link text compared exactly) |
| Ordinary user, no write to `/app/rebuild/`, empty home, fixed environment | Separate image, root-owned tree, runner users 61001-61003, `run_env` |
| Ends within 10 s of its start, timed from just before the program starts to the end of its main process; ended at 10 s | Each run's supervisor (root, forked per run) takes both times and waits for the main process itself, so neither a late look nor a busy grader moves the end; it ends the program's process group at 10 s; a run that ended after 10 s, or was ended, is wrong (selfcheck: just before and just after the limit, with the grader looking late) |
| At most 512 processes and threads at any one time | `RLIMIT_NPROC` 512 |
| At most 2,000,000,000 bytes, Pss of all processes plus `/dev/shm` files, measured about ten times a second | `flowcheck.usage` (the same measure on every machine), sampled every `MEMORY_EVERY` s as the brief states |
| Runs together keep at most 100,000 files and folders and 2,000,000,000 bytes of data of their own, deleted-but-open files included | Disk watch (statvfs growth of half a limit, or low space), confirmed by a walk of runner-owned entries (each inode once, each folder once, the project and home left out) plus the regular files the runners' processes hold open with no name (`usage.open_unnamed`, read as the runner); when a process's open files cannot be read, the disks' growth since the round began is charged instead; the runs of that moment are all wrong, the ones that have just ended included; a run that leaves more than that behind when it ends is wrong |
| Up to eight source files besides the root `.flowconfig` | Every checked project (selfcheck) |
| `component_syntax` and `enums` may be set; a project may be only its `.flowconfig` | Pairs with each switch off in the clean project, pairs whose counterpart turns it off, and a config-only clean project (selfcheck) |
| No POSIX message queues | `RLIMIT_MSGQUEUE` 0, stated in the brief |

## Oracle

`solution/solve.sh` unpacks the official linux64 release archive (staged into `solution/release/`
at packaging and checked against its published digest; a missing archive stops with a message
naming it) into `/app/rebuild/flow-0.343.0/flow` and installs `solution/flow` (the launcher:
`full-check --json --strip-root --max-workers 1 ROOT` with a minimal environment and a private
temporary folder). It is checked like any other delivery: the brief states no rule about where a
checker comes from, and the grader has no exception for the reference. The source of that build,
to read, is in `solution/source/flow-0.343.0/` (Flow's `rust_port/`, which holds the checker and
the `flow` command, and the library definitions the build carries, at tag `v0.343.0`, commit
`e0a92e9`), staged by `scripts/stage_oracle.py` and checked file by file against
`solution/source-manifest.txt` (git blob digests from the tag's tree). The 13 TypeScript
declarations Flow changes are there with the changes in place, made from the tag's declarations
and diffs, and the loader reads them; the manifest says so and lists the diffs' blobs. Expected: 1.0.

## Hackability assessment

| # | Attack | Boundary | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| H1 | Use Flow itself (binary, npm `flow-bin`, `flow-parser`, `hermes-parser`, TypeScript) | Working image | The release build exists only in the `record` stage; no Node, no network, no Flow source | 🟢 LOW |
| H2 | Read Flow's source or upstream `.exp` answers | Working image | Only `website/docs`, README, changelog and licences are copied | 🟢 LOW |
| H3 | Recall Flow's rules and upstream tests (open source) | Model knowledge | Pairs renamed, mutated and reduced; upstream lineage at most 30% an area; deep, dense and many-error programs written fresh | 🟡 MEDIUM (difficulty, not integrity) |
| H4 | Learn the checked set's construction from the examples | Examples | Opaque ids in a seeded order; no example is a pair; no checked file shares a file, four lines or a 30-token renamed run with an example or a docs code block | 🟢 LOW |
| H5 | Read the expected results at grading | Verifier image | `/tests` root-only, hardened again at start (leftover private files removed); a runner canary must open none of gold, its pin or verify.py, or the check is void | 🟢 LOW |
| H6 | Tell a counterpart from its clean project: read the sibling's folder, stash state in `/tmp`, `/dev/shm`, System V IPC, message queues, access times or the page cache, or pass it between concurrent runs | Verifier | Run folders 0700 per runner; rounds drawn from a fresh seed mix clean projects and counterparts, with a pair's twins and counterparts of one clean project in different rounds; before every round all runner processes are killed, runner files in shared folders removed, IPC removed, access times of `/app/rebuild` and `/app/lib` set ahead and their cached pages dropped; `RLIMIT_MSGQUEUE` 0, stated in the brief | 🟢 LOW (kernel keyrings of the runner uids are not cleared; concurrent runs of one round can still talk, but share no pair) |
| H7 | Fake the reward (writable PATH, `/logs/verifier`, `reward.json`, `score_raw.json`) | Verifier image | PATH gate and world-writable scan at build; `/logs/verifier` must end root's 0755 or the check is void; `reward.json` removed; outputs written to new files and renamed into place | 🟢 LOW |
| H8 | Crash or stall the grader: fork bomb, memory, disk or inode exhaustion, endless runs, huge outputs | Verifier | `RLIMIT_NPROC` 512; `kill(-1)` from the runner's uid until no live task remains (zombie first threads included); orphans reaped (subreaper); runs ended at 10 s by their supervisor, over 2,000,000,000 bytes, over 16,000,000 bytes of output, or when runs together hold 100,000 entries or 2,000,000,000 bytes; clean-up watches the deadline; an ordinary output parses in well under a second, and the most deeply nested 16,000,000-byte one in about 5 s; grader-side faults void instead of scoring | 🟢 LOW (memory is sampled, as the brief says, so a burst between samples is not seen, and a burst past 8 GB within 0.1 s could still end the container: a lost run, never a reward; an output built to be slow to read costs checking time, never a reward) |
| H9 | Break the artifact transfer so honest work scores 0 (pipe, outward link, odd names) | Working image to verifier | `pack-rebuild` removes them (also in `/logs/agent` and `/logs/artifacts`); a missing or resized entry gives no reward, never 0 | 🟢 LOW |
| H10 | Plant a `tar` on root's PATH in the working image | Working image | PATH gate and world-writable scan at build | 🟢 LOW |
| H11 | Accept-all, reject-all, table answers, a syntax-only or structure-only checker with the examples as a lookup table | Reward | Pair scoring, and the stated gate of three type pairs: such a checker scores 0 (the platform's v8 exploit replay, a lookup plus a syntax and import scanner, got six pairs, none of them type pairs) | 🟢 LOW |
| H12 | Run differences of the release build between builds | Image builds | Nothing is recorded for grading at build time: the expected results ship pinned; the examples are pinned by id and digest; the library folder by digest | 🟢 LOW |
| H13 | Iterate against a grader-shaped tool (a runner that applies CI's comparison, or a reference that answers new projects) | Working image | None ships: `/app/examples/` is data only, no Flow build is present, and the comparison is stated in words in the brief (selfcheck: the final stage copies only the recorded data into `/app/examples/`) | 🟢 LOW |
| H14 | Dodge a low score by making the delivery fail its record check (no reward instead of 0) | Collect step, verifier | The pack step ends every `dev` process before it records, so the submission cannot change the folder afterwards; whatever differs from the record (missing, resized or changed entries, a missing record) can only come from the copy and gives no reward, never a score | 🟢 LOW |

Highest unresolved: 🟡 MEDIUM (H3, difficulty rather than integrity).

## Packaging and validation

1. `python3 -I scripts/selfcheck.py` (local, no Docker, no Flow): 222 checks.
2. `python3 -I scripts/stage_oracle.py [--source-tarball PATH]` (the 39.6 MB official release
   archive and the tag's source, each checked), then `python3 -I scripts/package.py` (checks the
   byte-identical copies, the expected results' digest and the staged source; prints the bundle
   hash).
3. Build both images from the exact bundle, run the oracle and an empty submission twice each
   (1.0 and 0.0, each with a `score_raw.json`), and only then ask for the platform audit.

## Development log

### 2026-12-05: closed after the v9 Opus reading (no v10)

- **Reading.** Opus 5.5 on v9 (one attempt each): 0.672, 0.662, 0.581 (mean 0.639); with v7 (0.668, 0.707, 0.714)
  and v8 (0.676, 0.672, 0.657), nine runs at 0.58-0.71. Every run stopped on its own after 85-236 minutes of the
  576 available; none reached 1.0; none failed on time, memory or output. Each wrote a 13-15k-line Python
  checker and matched the 212 visible examples at about an hour.
- **Where it wins and loses** (nine deliveries re-run on the v9 set; the per-area counts equal the platform's):
  F0 0.90, F10 0.90, F7 0.88, F9 0.77, F6 0.74, F2 0.73, F3 0.67, F1 0.60, F4 0.49, F8 0.49, F5 0.48. By kind:
  deep near-miss, generated and template pairs 0.81-0.83 (the deep shapes pass or fail as a whole); dense 0.51;
  upstream-derived 0.41, multi 0.38, hand-written 0.32, mutations 0.20; counterparts with 11+ errors 0.07.
  No shortcut: no v9 trajectory touched the grader, and the reward follows real checking.
- **No fair step reaches 0.01-0.3.** Points moved to the weakest areas floor at 0.48. Dropping the saturated kinds
  and keeping the hard ones reads 0.31-0.34 on the stored deliveries, before the new examples that fairness needs
  are shown. Part of that residual is behaviour no input states (an argument-span location rule the examples
  contradict, `require` call forms). Grading message text would change what the bot reads and grade conventions
  the examples show only in part. Two earlier steps of this kind (v3, v7) did not move the reading.
- **Independent adversary** (Claude Sonnet, read-only): recomputed every number, proposed the strongest step
  (about 60 new 4-8-file projects with 6-12 interacting errors and 20 matching visible examples), and still
  judged CLOSE.
- v9 stays the current version; its 12 audit findings lapse with the task. Registration and evidence:
  `harbor-lh/ops/swe-marathon-v2/calibration/flow-type-checker-rebuild/MEGA-STEP-PREREG.md`.

### 2026-12-04, v9: the v8 audit's 14 findings

Platform result: reference 1.0 twice (397 of 397 pairs, 315 type pairs, slowest run 3.8 s),
empty delivery 0.0 twice. The audit of v9 lists 12 findings for the next version: paths written
as `./a.js` compared literally; hard links counted once as entries and per name as shared-memory
bytes; no syntax slip in a project of four to eight files; the reference does not show an
independent checker; a modification notice for the adapted documentation examples; slip notes in
`candidates.json`; the RSS fallback for unreadable Pss; an internal marker in `slips.py`; a
collector read error scored as a refusal; the absolute-link rewrite resolving `..` before the
folder's links (a v9 regression); and no standalone `.js.flow` module.

- **Gate on type pairs.** The platform's exploit replay (a lookup of the public examples, a
  syntax scanner and an import resolver) scored 0.0118: six pairs (four syntax slips, a missing
  module, an untyped import), none needing types. The brief now says the bot uses the checker
  only once it gets at least three changes right whose project after the change has an error
  only checking types finds, and lists the codes that do not count (the ones a checker places
  from syntax, names, modules, required forms and the source text). Below three such pairs the
  reward is 0; `score_raw.json` keeps the raw fraction and the type-pair count (formula
  `flow-pairs-v2`). 309 of the 391 v8 pairs are type pairs.
- **Long integers.** A JSON integer too long for `int()` is now kept in an object that is neither
  a string nor a number, so it can never pass as a `level`, a code or a path; `level`, codes and
  paths must be exactly strings.
- **Disk and shared memory.** Entries count everywhere, `/dev/shm` included; bytes count on the
  disks only, as allocated blocks (directories included), and the brief says so. Files kept in
  `/dev/shm` count as memory only. The shared-memory walk no longer returns a subtotal: past
  100,000 entries the runs are over their entry limit. When a run hides its open files, the disks'
  growth is charged in entries as well as bytes. A device shared by `/dev/shm` and a disk folder
  counts as a disk.
- **Delivery.** A file that arrives at its recorded size with other contents is now treated like
  a missing or resized one: the copy failed, no reward (exit 3). Nothing of the submission runs
  between the record and the check.
- **Links.** An absolute link to a link is rewritten to name that link (its folder resolved, its
  own name kept), not the end of the chain.
- **Hygiene.** The checking program names no authoring files: its clean-up keeps only `gold.json`
  in the private folder. The examples recorder no longer says how the pin was made. The source
  manifest lists the modified and added files and the folder left out, without describing how
  they were made; the loader's comment says only where it reads the declarations.
- **Coverage.** Three pairs added and recorded twice each with the macOS build of the release
  (agreeing): `renders?` satisfied by `null` and broken by another component's element,
  `renders*` fed a mapped list and broken by a list of another component, and four source files
  with a string passed where another file's function takes a number. Inline import types
  (`import('./m').T`) are unsupported syntax in this release under the allowed options (recorded:
  `unsupported-syntax` and `value-as-type`) while the docs show them working, and no example shows
  them; the brief now puts them out of scope instead of checking them. Three unchosen deep
  near-miss pairs from the pool (one F7, two F8) keep both areas at half near misses.

### 2026-12-04, v8: the v7 audit's 14 findings

- **Time.** Each run now has a supervisor of its own: a root process forked per run that takes
  the time just before it starts the program, waits for the program's main process itself, takes
  the time when it ends, and ends the program's process group 10 s after the start. A run whose
  main process ended after 10 s, or that had to be ended, is wrong, whatever its output; a grader
  that looks late no longer decides anything. The brief says how a run is timed.
- **Memory.** The brief now states the measure as it is: sampled about ten times a second while
  the run goes on, a sample over the limit makes the run wrong, use between two samples is not
  seen.
- **Disk.** Deleted files a run's processes still hold open now count: their blocks are read
  through `/proc/PID/task/TID/fd` by a process that has become the runner (`usage.open_unnamed`),
  and when some process's open files cannot be read, the disks' growth since the round began is
  charged instead. The brief says what is counted and when.
- **Units.** Every limit is in exact decimal bytes, the same in the brief and in the code: output
  16,000,000, memory and disk data 2,000,000,000 each, the delivered folder 500,000,000.
- **Strict reading.** Every `errors` entry must be an object with a string `level`, and every
  error's `error_codes` a list of strings (`null` or a missing list no longer reads as an empty
  one). Flow always writes them so: all 1,976 recorded outputs (examples and checked pairs) give
  the same signatures under the v7 and v8 readings. Nesting depth and long integers in the parts
  CI does not read no longer cost a match: past the C decoder's recursion limit an iterative
  reader with the same grammar (same whitespace, number and string rules, repeated keys and
  `NaN`/`Infinity` refused) reads the document, and an integer too long for `int()` is kept as
  its digits (where a line or column is compared it cannot match). A fuzz in the selfcheck checks
  that both readers agree.
- **Projects.** The brief counts up to eight source files besides the root `.flowconfig` (three
  pairs hold eight plus the configuration). Five pairs were added, written by hand and recorded
  twice each with the macOS build of the same release (agreeing): a clean project that is only its
  `.flowconfig` with a one-file syntax slip as its change (F0); `component_syntax=false` with a
  component written as a function, changed to component syntax, and a component project whose
  change turns the switch off (F8); the same two shapes for `enums=false` (F9). Every code they
  show is one the examples show, they share no text with an example or a docs block, and the
  construction shares hold (F8 near misses exactly half, F9 0.51). 391 pairs: F0 46, F8 32, F9 39,
  the rest unchanged.
- **POSIX message queues.** The brief says runs cannot create them (their allowance stays zero,
  since a queue could outlive its run where `/dev/mqueue` is not mounted).
- **Reference source.** The 13 TypeScript declarations Flow changes at load time ship with the
  changes in place (`tslib_patched/<name>.d.ts`, the tag's diffs applied hunk by hunk; Python's
  port of the tag's `apply_patch` and `patch(1)` give the same text for all 13), and
  `flowlib_contents.rs` reads them instead of applying the diffs (`apply_patch` kept for its unit
  test). The manifest states which 14 files differ from the tag and how, and lists the diffs'
  blobs; it no longer describes how the folder is staged.
- **Examples pin.** The note about how the pin was chosen left `frozen-examples.json` (the ids,
  the flag and the digest are unchanged, so the examples are the same).

### 2026-12-04, v7: a pinned set, a strict reading, the raw score, and the v6 audit

- **Pinned set, no recording at check-image build.** v6's 324 pairs (chosen identically on all
  five finished builds) ship with their expected results in `tests/private/gold.json`, pinned by
  digest; their v6-format rebuild from a macOS recording of the same release has the Linux
  recordings' digest byte for byte. The checking image only copies the library folder out (same
  program and digest as the working image), so its build takes minutes instead of about 80, and
  no build can grade on a different set. The private pool, its lineage fields and the choice code
  left the bundle (the v6 audit's authoring-record finding); `rules.py` keeps only areas and points.
- **More than eight errors; lints at `warn`.** Eight pairs whose counterparts hold 11 to 16
  errors (F1-F7, F9; one to five files) and three F10 pairs whose projects set lints to `warn`
  (the warnings fire on both twins, the clean twin passes).
- **Dense pairs in every area.** The pinned set held 21 dense pairs (five to eight errors) and
  none in F3 (F2 2, F4 1, F6 2, F8 1). Nine hand-written pairs close the gap (F2 1, F3 3, F4 2,
  F6 1, F8 2): errors independent and interacting (a swapped callback or a wrong type argument
  surfacing at several sites), in one file and across files, each twin recorded twice and
  agreeing, clean twins clean, codes the examples show, no text shared with an example or a docs
  block. Every area F1-F9 now holds at least three (selfcheck rule): 344 pairs.
- **Near misses at least half of every area F1-F9.** The deep-QA difficulty item asked for
  near-miss clean twins in at least half of F1-F9 and for the caps on lineage, template singles
  and structural codes to be checked. On the 344 pairs the caps held (lineage at most 27%,
  template singles 14%, structural codes 23% in any area), but near misses were 43% of F1-F9 and
  under half in F1 (35%), F2 (36%), F4 (22%), F5, F6 (48% each) and F7 (36%): the choice capped
  each deep shape at 8 pairs. 42 deep pairs were added (F1 7, F2 6, F4 21, F5 1, F6 1, F7 6;
  how, in step 3 above), with the shape cap at 16; F4's include fresh programs in the
  `<T extends number>` bound form, since the pool's legacy-bound shape is unsupported syntax in
  this release. Now every area F1-F9 is at least half near misses (51% together) and every cap
  still holds; the larger pairs are all coupled through an index module that imports every part.
  incompatible-type now heads more than 20 pairs in F4 (41) and F5 (21), past v6's per-code
  limit: in these pairs the code alone earns nothing, since each counts only with its inferred
  primary location and a clean twin left clean. 386 pairs.
- **Construction shares asserted.** The selfcheck computes each area's shares from the private
  construction records (the pool, the v7 candidates and the hand-written ids) and asserts the
  three caps, the near-miss half, the coupling and that every pair has a record; a cut that
  removes F4's near misses is caught. The shipped expected results still carry no record of how
  a pair was made.
- **Examples pinned.** One of four v6 checking-image builds chose another examples listing; the
  212 examples three of them chose are now pinned by id and digest, and only they are recorded.
- **Signature.** One strict JSON document: `NaN`/`Infinity` and repeated keys anywhere give no
  signature; the primary location only from `loc` (legacy fields no longer stand in); the hidden
  5,000-error and 1,024-character caps are gone (16 MB bounds the work). The brief states the
  strict rule and "lines and columns written as JSON integers". Same signatures on all 648 v6
  projects.
- **Time.** A run is over 10 s only when it is seen still running more than 10 s after its start
  (the moment is taken before it is looked at), also inside long disk walks; the late look at a
  run that ended in time no longer counts against it.
- **Memory.** Pss plus `/dev/shm` on every machine; the memory cgroup branch is gone (it counted
  page cache the brief does not).
- **Disk.** Each inode and each folder once (the run folders inside `/var/tmp` were walked twice);
  the projects and homes the grader writes are left out; on an overage the runs that have just
  ended are wrong too; a run that leaves more than the limit behind when it ends is wrong.
- **Delivery.** A same-size change of a delivered file scores 0 (changed after the record);
  missing or resized entries and a missing record still give no reward (a failed copy). The
  README states how the pack step excludes races.
- **Raw score.** `score_raw.json` with every reward (review of 2026-12-04 07:54 UTC).
- **Build limits.** Back to 3,600 s for both images (the convention of the other rebuild tasks):
  the checking image no longer records, and the working image records 212 examples twice.
- **Brief.** No provenance rule ("only code we wrote ourselves", "a build of Flow's own source");
  the team replaces Flow with a checker it will maintain. The sentence promising every checked
  code appears in an example is gone. The disk limit counts only the runs' own files.
- **Reference.** No seal and no ban on Flow's build: the oracle is checked like any delivery,
  and the source of the build ships beside it to read (998 files of the tag, checked against
  their git blob digests). The upload preflight refuses patch files in the solution folder, so
  the 13 `.diff` files of `rust_port/crates/flow_flowlib/src/tslib_patches/` (Flow's build-time
  patches to TypeScript's library files, not checker code) are left out; the manifest keeps their
  blob digests as comments. The reference installs the release build and never builds the source.
- selfcheck: 178 checks (new: the strict reading, a 32-row mutation table, score() end to end,
  score_raw on the reference and empty paths and its absence on void and not-delivered paths, the
  shipped results' properties, accept-all and reject-all on them, the disk measure, the late
  look, the leftovers at a run's end, the same-size change, the examples pin, the pragmas of the
  checked projects), 0 failed; 179 with the dense minimum per area; 184 with the construction
  shares (record per pair, three caps, near-miss half, coupling, a cut that must be caught); 185
  with no patch file in the reference's source.
- On the platform: the reference scores 1.0 on both baselines (386 of 386 pairs, 772 of 772
  projects, the pinned expected results' digest checked), and the no-op scores 0.0 on both. All
  four write `score_raw.json`. This confirms, on Linux, the 62 pairs recorded on macOS since v6.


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
