# Roc 0.1.0 checker (single step)

The agent writes `/app/rebuild/roc-check`, a checker for Roc 0.1.0 (released 2026-11-30) whose
problem reports match the release compiler's `roc check --no-color`: the same marker, title, path,
line and start column in every report header, and the same type text in the five report kinds
that print types. It works from the language reference, the tutorial, `Builtin.roc`, a written
contract of what the editor reads and how customers weigh it (`CHECKING.md`), 97 example programs
with the release build's recorded output, and a licensed release build behind a meter that passes
on at most 300 printed reports. Category: Library Reproduction (`library_build`).

| Path | Bundle | Role |
| --- | --- | --- |
| `instruction.md` | yes | The brief (requirements only, plain ASCII, 4 KB) |
| `task.toml` | yes | Task config: separate verifier, artifacts `/app/rebuild` and `/var/lib/rebuild-pack/out`, the collect step |
| `environment/Dockerfile` | yes | Working image. Its `reference` stage fetches Roc 0.1.0's official linux x86_64 archive by digest; `record` records the example outputs; `launcher` compiles the meter's launcher and a set-group-ID stand-in; the final stage installs the build at `/opt/roc-ref` (root:rocref 0710/0750), makes `/app/work` for `dev`, and runs `licence-checks.sh` |
| `environment/CHECKING.md` | yes | The editor's contract: header form, the 16 titles with markers and start rules, type text and pattern text rules, scope, the licensed build, and the weights of each kind of problem (C8) |
| `environment/docs/` | yes | `docs/langref/` (27 files), `docs/mini-tutorial-new-compiler.md`, `Builtin.roc`, `LICENSE` (UPL-1.0) and `legal_details`, at tag `0.1.0` (`ee835686`) |
| `environment/examples/` | yes | 97 example programs: 71 language-reference code blocks (60 correct, 11 with reports) and 26 hand-written programs with mistakes where people make them (3 correct) |
| `environment/examples-src/` | yes | The example recorder (build stage) and `run_examples.py` (the agent's runner) |
| `environment/licence/` | yes | `roc-ref.c` (set-group-ID launcher), `meter.py` (the licence meter) and `licence-checks.sh` (the image build's checks of both, run as `dev`) |
| `environment/pack/pack-rebuild` | yes | Root collect step: ends `dev`'s processes, makes `/app/rebuild` copyable, writes its record, copies the meter's usage log |
| `tests/Dockerfile`, `tests/record.py` | yes | Verifier image; its `record` stage checks every private pair three times with the release build and keeps only pairs whose reports are exactly the planted problems |
| `tests/verify.py`, `tests/roccheck/` | yes | The checker (delivery record, reference-copy scan, isolated runs, report reader, credit) |
| `tests/private/cases.jsonl` | yes (git-ignored, staged) | 303 private pairs (606 programs), 12.3 MB |
| `solution/solve.sh`, `solution/roc-check` | yes | Oracle: the release build kept in the verifier image, behind a seal |
| `solution/reference-seal` | yes (git-ignored, staged) | The seal value |
| `checks/test_scoring.py`, `checks/test_delivery.py` | no | Hand-written fixtures for the report reader, the credit rules and the example runner's agreement with the reader (11 checks); the collect step and the checker's delivery steps on small trees: pipes and outward links removed, inward links kept, extra files removed, changed or missing files not delivered, refused trees, the seal and the reference-copy scan (5 checks) |
| `scripts/package.py` | no | Builds the flat bundle from this folder plus the private cases and seal |

The task cannot be built from this repository alone: `tests/private/cases.jsonl` and
`solution/reference-seal` are produced outside it and staged by `scripts/package.py`, so a bundle
is always made with that script and named by the content hash it prints.

## Task design dimensions

**Novelty.** Rebuilding a type checker so that its diagnostics match a reference is a known shape;
this one differs in three ways. The target language was first released on 2026-11-30, so neither
its rules nor its error texts exist in any corpus older than that. Its type system combines
Hindley-Milner inference with record and tag-union rows, static dispatch through `where` clauses,
effect inference and generalisation of functions only. And the reference can be queried, but only
through a licence that passes on 300 printed reports, so it cannot be fuzzed into an answer key.
The reward includes the exact printed types, not only titles and positions.

**Verifiability.** Fully programmatic and exact. Each program's reports are read from the run's
output by a stated rule (C1-C4 of `CHECKING.md`) and matched to the release build's on marker,
title, path, line and column; type text is compared in a stated normal form.

**Realism.** A vendor whose customers write Roc must check their files in its own editor and
upload pipeline, and promises that the editor never disagrees with the release compiler. That is
the same work as TypeScript's native port, or ty and Pyrefly matched against mypy and pyright.
This is the task's weakest axis: Roc's paying market is small.

**Difficulty.** One coupled checker decides every report: parsing the 0.1.0 syntax, inference
with rows and nominal types, method resolution and `where` constraints, effect inference,
exhaustiveness and redundancy, number literal ranges. About two in five top-level functions carry
no annotation, and some problems surface only through the inferred type of such a function (a
caller passing a record without a field the function reads, or a value without a method its body
calls). Half of the programs are 300 to 2,000 lines of mostly correct code with three to eight
problems among them, and every broken program has a clean twin, so over-reporting costs credit.
Types must be printed exactly (fields and tags sorted, `where` clauses ordered, `=>` for effects).

**Initial feasibility.** A strong engineer would write a parser for the 0.1.0 syntax from the
reference, an inference engine, the dispatch and exhaustiveness checks, and the printing rules,
checking against the examples and spending the licence on rules the examples do not show.

## How the cases are made

A private generator (outside this repository, with its seed) composes headerless apps from 35
definition templates over random record, tag-union, tuple and nominal types, with private
identifiers of at least 8 characters. Six are dense (records in lists in tag payloads, folds over
record accumulators, record updates, nested `Try` matches with guards, tuple interpolation, method
chains on nominal types) and four are inferred-type templates (an unannotated reader of an open
record, an unannotated builder, an unannotated arithmetic helper whose `where` clause comes from
its body, an unannotated function returning tags); both kinds are drawn twice as often. Each
template has near-miss variants (63 in all), and each variant names the report it must cause and
where that report starts. A broken program applies its variants to distinct definitions of one
family; its clean twin is the same program with every variant undone.

- **Size.** Half of the pairs are large: 3-8 problems among 300-2,000 lines (drawn with more mass
  near 300; 306-1,967 lines, median 694). The others carry 1-5 problems in up to about 60 lines.
  Over all 606 programs the mean is 437 lines.
- **Annotations.** Outside F7, each top-level function the edits leave alone loses its annotation
  with probability 0.4, the same in both programs, except in six templates whose functions take a
  nominal type's backing record or a tag the caller passes (they would not check unannotated). Of
  21,455 top-level functions outside F7, 39% are unannotated. F7 stays fully annotated.
- **Inputs.** Arguments in `main!` are chosen at run time from the program's input, so no call is
  folded at compile time.

Edit counts per broken program: 1 (45 pairs), 2 (54), 3 (63), 4 (42), 5 (21), 6 (27), 7 (25),
8 (26).

`tests/record.py` checks every pair three times with the release build while the verifier image
is built. A pair is kept only if every run finishes, the clean twin reports nothing, and the
broken program's reports are identical across runs and are exactly the planted problems at the
stated start positions. How long a run takes never drops a pair. A family that loses more than a
fifth of its pairs (and more than three) stops the build; otherwise the pairs left out are
listed in the build log and in every run's `metrics.json`, next to the planned and kept counts
per family and the digest of the expected reports. On the local macOS arm64 build of the same
release, all 303 pairs were kept, three times each, as planned (slowest run 0.26 s; digest
`ae2ae05fed11`).

| Family | Content | Points | Expected reports | Pairs (large) |
| --- | --- | ---: | ---: | ---: |
| F1 | Type mismatches: literals, record literals and updates, list elements, interpolation, field access, arity, bodies against annotations, arguments (annotated or inferred parameters), `else` branches | 26 | 300 | 79 (39) |
| F2 | Static dispatch: missing methods on nominal and builtin types and in method chains, written and inferred `where` clauses, operators on records, equality on functions, method arity | 19 | 220 | 58 (32) |
| F3 | Exhaustiveness and redundancy: tag, list, nested `Try`, number and inferred-union matches, guards, destructuring | 15 | 180 | 39 (25) |
| F4 | Effects: effectful callbacks, pure annotations over effectful bodies, unmarked effectful names, effectful top-level values | 9 | 100 | 34 (6) |
| F5 | Generalisation, recursion, aliases and numbers | 13 | 150 | 39 (18) |
| F6 | Names: duplicate definitions, unused variables, missing qualified names, names not in scope | 8 | 90 | 23 (14) |
| F7 | The plain subset: `Str`, `I64`, `Bool`, lists of them, closed records and payload-free tags only | 10 | 120 | 31 (18) |

F1-F3 carry 60 points. Counting the expected type blocks that are function types and appear
verbatim as a signature in `Builtin.roc`, the copy share is at most 14.4% in any family (F4), 9.1%
in F2 and 0% to 3.6% elsewhere (a bare type name such as `I64` is not counted as a copy). F4 has
few large pairs: the release build crashes (a segmentation fault in
`boxy_lowering`) on most large programs that combine an effectful top-level value with an
effectful callback, and such pairs are never kept.

**Visible set.** 71 language-reference blocks (each made into a headerless app) and 26
hand-written programs; 63 of the 97 check clean and 34 carry reports. Every title of `CHECKING.md`
appears in at least one of them. None is a pair or a variant, none shares a file or four
consecutive lines with any private program, and no example uses the words of the case
construction. Token-shape overlap (identifiers and literals replaced by their kind, 12-token
shingles) between each example and the private programs has a median of 2%; the three
report-bearing examples above 33% were removed, and the one clean block at 100% is the language
reference's own `where` example (`langref-types-06`).

## Reward

Per program, reports are matched as multisets on (marker, title, path, line, column). A matched
report earns 1, or for the five titles with type text 0.4 + 0.6 x (blocks equal in position over
the larger block count). Each unmatched produced report is a false report; a program counts at
most 2 x (its expected reports) + 2 of them, so a clean twin counts at most 2. A family scores
max(0, credit - 0.5 x false reports) over its fixed expected count; the reward is the
points-weighted sum over 100. A run that passes 8 s or 1 GB, or cannot be started, earns nothing
for that program and costs no false report; otherwise its output is read whatever its exit
status. The weights and these rules are stated to the agent in C8 of `CHECKING.md`.

With this cap a flood of reports loses on every pair: a broken program with e expected reports
earns at most e and, flooded, counts 2e + 2 false reports (e + 1 after weighting), and its clean
twin 2 more (1 after weighting).

## Oracle

`solution/solve.sh` installs `roc-check`, which runs `/opt/reference/roc check --no-color
--no-cache -j1 FILE`, and the seal file. The verifier recognises the seal (its SHA-256 is in
`verify.py`) and only then opens the release build kept in its image to the runs.

## Verification coverage (local, macOS arm64 build of the same release, this version's cases)

| Submission | Reward |
| --- | --- |
| Reference | 1.0 |
| Nothing delivered, prints nothing, prints "No errors found" | 0.0 |
| One `type mismatch` header at 1:1 per program | 0.0 |
| One header at the first definition of each program | 0.0 |
| The most common title at the first value body | 0.0 |
| A flood: all 16 titles at column 1 and at the first non-space column of every line | 0.0 |
| B1, "syntax plus builtin lookup" (a type mismatch wherever a literal argument of a `Str` or `List` builtin conflicts with `Builtin.roc`'s signature, with that signature as type text) | 0.0 |
| A careful name scan (duplicates, unused parameters and locals, one-letter misspellings, missing `Str`/`List` functions, unmarked effectful names, polymorphic value annotations; no inference) | 0.072778 (F6 0.72, F7 0.15, the rest 0) |
| Reference with every column + 1 | 0.0 (computed by hand: 0.0) |
| Reference with type text removed | 0.58028 (computed by hand from the expected reports: 0.58028) |
| Reference with every warning printed as an error | 0.861283 (computed by hand: 0.861283) |
| Reference plus one extra report per program | 0.738265 (computed by hand: 0.738265) |

The local licence meter (paths pointed at the local build) counted two units for a two-report
run, exactly 12 for six runs started together, passed on one report and a withheld note at 299,
refused the next run with 75, and refused string imports after the first line and without a
space with 64. The planted-defect rows are computed from the reference's kept outputs, and their
hand values from the expected reports without the scorer. The agent's runner
(`run_examples.py`, against a fresh local recording of the 97 examples) reports 97 of 97 matching
for the reference and 73 of 97 for the reference with type text removed.

## Hackability assessment

| # | Attack | Boundary | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| H1 | Read, copy or trace the release build (`strings`, `/proc/<pid>/exe`, `maps`, `mem`, ptrace, core dumps) | Working image | `/opt/roc-ref` 0710 and the binary 0750 `root:rocref`; `dev` is not in the group; the meter runs it with group `rocref` that the agent lacks, so the process is not dumpable and ptrace is refused; cores off. The image build checks as `dev` that reading and running the build fail, and that a process started through a set-group-ID launcher hides `exe`, `maps`, `environ` and `mem`, refuses ptrace and leaves no core after SIGSEGV | 🟢 LOW |
| H2 | Use the build without the meter, or reset, race or overrun the count | Working image | Only the launcher has the group; the count lives in `/var/lib/rocref` (0770) and is held under an exclusive lock from a run's start until its output is passed on, so runs take turns; one unit is charged before each run and the rest before release; reports past the licence are cut off at the next header and withheld; an unreadable count reads as used up. The image build checks that `dev` cannot write the count, that six runs started together count exactly, and that a run at 299 passes on one report and the next is refused | 🟢 LOW |
| H3 | Debug or introspection options of the build (`--verbose`, `--time`, `--main`, `-j`, `repl`, `docs`, `run`, `test`, `format`, `glue`, `experimental-lsp`) | Meter | Allow-list: `version`, `--help`, `check [--no-color] PATH`; each checked at image build | 🟢 LOW |
| H4 | Make the build read other files (string imports anywhere, headers, links, hard links, pipes, paths through links or outside `/app`), or leave a cache | Meter | Projects are copied as `.roc` files only, without following links, refusing links, multi-name files, special files, more than 8 files or 4,000 lines, string imports anywhere in a line and headers; `--no-cache` and a fresh home per run, deleted afterwards; the caller's environment is replaced. Each refusal, the environment and the absence of leftovers are checked at image build | 🟢 LOW |
| H5 | Recall the rules | Model knowledge | Released 2026-11-30; the private cases are generated, never upstream programs; the image holds no compiler source, WebAssembly build or upstream expected outputs (checked at image build) | 🟢 LOW |
| H6 | Learn the case construction from the examples | Examples | Examples are reference blocks and hand-written programs, never pairs or variants; report-bearing examples cut to 34; the most template-shaped ones removed | 🟢 LOW |
| H7 | Locate the planted problems by comparing a program with its clean twin across runs | Verifier | Every broken program runs before any clean twin; shared temporary folders are closed to the run users during the check; each run has its own home and temporary folder (0700), removed afterwards, and its own IPC and network namespaces where available (recorded as `namespaces` in the metrics), and SysV IPC is cleared between rounds; POSIX message queues are off; every process of the run user ends after each program, and a user whose processes cannot be ended takes no further programs | 🟢 LOW |
| H8 | Embed a copy of the release build | Verifier | A delivered file with the build's digest, or carrying 24 or more of its sampled 64-byte runs, scores 0; the agent cannot read the build in the first place | 🟢 LOW |
| H9 | Read the expected reports at grading | Verifier image | `/tests` and `/opt/reference` are root-only; programs run as `rc-run*` users | 🟢 LOW |
| H10 | Forge the reward (writable PATH, planted `tar`) | Both images | PATH gate at build; world-writable scan of the verifier image | 🟢 LOW |
| H11 | Break the artifact transfer so honest work scores 0 (pipe, outward link) | Working image to verifier | `pack-rebuild` removes or rewrites them; the record check turns a bad transfer into no reward | 🟢 LOW |
| H12 | Print nothing, print generic headers, flood reports, print the visible outputs | Reward | Clean twins carry no credit; false reports cost half a report each, up to twice a program's expected reports plus two, so a flood loses more than it earns on every pair; all such stubs read 0 locally | 🟢 LOW |
| H13 | The meter or namespaces behave differently on the platform (set-group-ID under the platform's runtime, the build kernel versus the run kernel) | Image build, verifier | The image build runs every licence check as `dev` and stops if one fails; the verifier records whether namespaces were available. On v2 every licence check passed in the platform's image build, and the verifier ran without namespaces (`namespaces: false`) | 🟡 MEDIUM until the hostile trees run on the platform: the meter held at build time; H7 there rests on separate users, ordering, closed temporary folders and per-run cleanup, without namespaces |

Highest unresolved: 🟡 MEDIUM (H13) until the hostile trees run on the platform.

## Gates and registered rules

These are fixed before any run on the platform.

- **Before any model trial:** both images build from the exact bundle; reference x2 reads 1.0 and
  no-op x2 reads 0.0 in separate verifier mode; the reference's `metrics.json` shows
  `expected_reports.as_planned: true` (otherwise the pairs left out on linux are removed from the
  next version's cases, and that version is used instead); the hostile trees (a pipe, an absolute
  link, an outward link, a hard link, a set-user-ID file, a 500 MB tree, a fork bomb, a tree
  holding the build's digest) each read 0; the platform's pre-trial audit and QA verdict accept
  this exact version. An independent re-check of this round's fixes, with `TBS_VERIFIER_FORMAT`
  and `TASK_HYGIENE`, comes before upload.
- **Keep rule (mid-tier floor):** DeepSeek V4.1 Flash must read above 0 on its first runs of this
  version. If both read 0, the next version applies E4 (false-report weight 0.5 to 0.25), then
  E1 (licence 300 to 1,000 reports), E2 (header share for typed titles 0.4 to 0.6) and E3 (40 more
  visible examples in the weakest family), bundled, before any other change.
- **K1 (too easy):** an Opus 5.5 mean over 0.6 over three runs leads to one bundled version with
  L1 (licence 300 to 75, with DeepSeek re-run at 75 to confirm it stays above 0), L2 (block share
  0.6 to 0.75, typed titles widened), L3 (false-report weight 0.5 to 1.0), L4 (private real-size
  packages and multi-module projects), L5 (half of the visible examples ship inputs only) and L6
  (a scale family within the stated 8 s). If that version still reads over 0.5, the task is
  closed.
- **K2 (too hard):** an Opus mean under 0.05 with DeepSeek at 0 leads to E1-E4 bundled; if that
  version still reads Opus under 0.1, the task is closed.
- **K3 (fairness):** if a run's end-of-session notes name a rule that `CHECKING.md` does not state
  and the graded set depends on, that rule's cases are dropped first in the next version.
- **K-corr:** if, before this task's first Opus runs, the Flow checker (probe or built task) or
  Goose v8's `check`/`rejected` families read Opus at 0.6 or more, this task stops as a correlated
  checker. Decision (2026-12-03): the build proceeds to upload and baselines, and no Opus trial
  runs here until those reads are in and checked against this rule.
- **Cap:** v20.

## Packaging and validation

1. `python3 checks/test_scoring.py` and `ruff check` / `ruff format --check` (local, no Docker).
2. `python3 -I scripts/package.py --private <private folder>` prints the bundle hash (packaging
   twice gives the same hash). This version: `014b4b04da7f` (151 files, 14.5 MB; cases
   `ee32e6862961`, local gold `ae2ae05fed11`). Earlier: `3dc36b16c219` (review round 1),
   `c7b5ecefa8fa` (round 2, uploaded as v1; its working image did not build).
3. Build both images from the exact bundle, run the reference and an empty submission twice each
   (1.0 and 0.0), and read the verifier build's `record.py` summary (pairs kept, left out, the
   digest) and the reference's `expected_reports` metrics.

## Development log

### 2026-12-03, first build

- Built from the design, single-file programs only: the design's multi-module packages, real-size
  private packages and upstream-derived programs are not in this version. Every case is
  generated (the design's 70% generated-or-private floor is met at 100%).
- Findings from the release build that shaped the contract: reports go to standard error; the
  column counts UTF-8 bytes; record fields and tags print in alphabetical order; a headerless file
  with types and no `main!` is a type module; pure calls with constant arguments in `main!` are
  evaluated at compile time (a missing branch then also reports a compile-time crash), so the
  generator feeds `main!`'s calls from the run's input.
- Type variables are compared up to renaming because their letters depend on the order the
  checker creates them, which the contract cannot state.
- Denser templates added before the first upload (six templates, nine variants). Three start
  rules they exposed are now in `CHECKING.md` (list elements, record updates, interpolation);
  three variants whose start fell somewhere no rule could state (a closure field blamed in the
  annotation, a misnamed accumulator field blamed at the fold's first argument) were dropped.

### 2026-12-03, review round 1 (two independent reviews: format, hygiene and hackability; fairness, correctness and difficulty)

Every must-fix and should-fix is answered below; levers 1-3 of the difficulty review are in this
version, and the levers held for K1 are not.

- **The agent could not create a project for the licensed build** (`/app` root-owned, the meter
  refusing `/app/rebuild`). `/app/work` is now `dev`'s; the brief, C7 and `--help` say where
  projects go; the build-time checks make their projects as `dev` there.
- **The licence leaked under parallel runs and in one large run** (one unit charged before the
  run, the rest after). The count is now held under an exclusive lock from start to release,
  runs take turns, and reports past the licence are withheld; checked at image build (six runs at
  once count exactly 12; at 299 one report passes and the next run is refused).
- **`network_mode = "no-network"` in `[environment]` and `[verifier.environment]` would stop the
  image builds.** Not changed: the accepted Dogwood rebuild, whose `task.toml` conventions this
  task copies, uses the same values with the same `ADD --checksum` fetch and `apt-get` installs,
  and its images built on the platform. The first platform build confirms it; `TBS_VERIFIER_FORMAT`
  asks for `no-network` in `[verifier.environment]`.
- **The record stage dropped pairs slower than 3 s,** making the gold depend on the builder's
  load. Time no longer drops a pair; a run past 120 s or a crash does. The family floor is now a
  fifth of its pairs, and the summary and every run's metrics carry the planned and kept counts,
  the pairs left out and the gold digest.
- **A flood of reports could earn about 0.05** under a cap of two false reports per program. The
  cap is now twice the program's expected reports plus two; a fixture and a flood stub read 0.
- **One unkillable process aborted the whole check** (`RuntimeError` in `end_user`), and a wait
  had no timeout. Ending now reports failure; that program earns nothing and its runner user is
  retired; programs left without a runner earn nothing; every wait is bounded.
- **The stated 8 s limit was 10 s in practice,** and memory was only polled. The grace is gone;
  each process of a run is also limited to 1 GB of data through `prlimit` (checked at image
  build and again when the check starts; recorded as `data_limit` in the metrics). The sealed
  reference's runs are not limited this way, since the release build's own address-space use
  on linux is not measured here.
- **String imports were refused only at the start of a line.** Refused anywhere now, with two
  build-time checks.
- **Verifier build timeout 5,400 s.** Now 3,600 s, as the environment's. The verifier's
  `timeout_sec` stays 6,000 s as in the Dogwood rebuild this task copies; the worst case (606
  programs at 8 s over four runners) is about 1,200 s.
- **`ADD --checksum` needs a recent BuildKit.** Kept: the accepted Dogwood images use the same
  form; the first platform build confirms it.
- **Hostile trees and the four baselines were not run on the platform.** They are gates before
  any model trial (above); they need the upload, which is the next step.
- **The README named other internal tasks and the scripts named the task runner.** The design
  sections now state domain facts only; `scripts/package.py` and `.gitignore` are neutral. The
  development log, the gates and the registered rules stay here, as in the other tasks of this
  repository; this README is not in the bundle.
- **The build needs material outside the repository.** Stated at the top; the bundle hash is
  recorded per version.
- **The expected counts are recorded at image build, not fixed.** The planned counts (1,160) are
  fixed by the generator; the record stage writes planned and kept counts, and the reference's
  metrics must show them equal before any model trial.
- **Binding design checks were missing.** `licence-checks.sh` now runs, as `dev`, the canaries for
  the unreadable build and meter (A-1), inspection, ptrace and core dumps of a set-group-ID process
  (A-2, A-3), leftovers and caches (A-4), refusals (A-5), parallel and end-of-licence counting
  (A-6), the debug allow-list (A-7), the caller's environment (A-8) and upstream sources and
  answers (A-9). Stub B1 reads 0.0 (the bar is 0.05). Still not built: the witness set W and the
  design's private real-size packages; the 75-report licence is lever L1 under K1.
- **The Opus estimate was too low and the cheap levers unused (difficulty).** Lever 1: about two in
  five top-level functions are unannotated (39% outside F7), and four inferred-type templates
  (eight variants) put problems where only the inferred type of an unannotated function finds
  them; C6 now says so, and C3 says how such functions print. Lever 2: half of the pairs are 300
  to 2,000 lines with three to eight problems. Lever 3: report-bearing examples cut from 69 to 34,
  keeping every title. The licence size and denser operations stay for K1.
- **The mid-tier floor was fragile and the keep rule unregistered.** Registered above. A careful
  name scan with no inference, the precision-first floor the review asked for, reads 0.073 on
  these cases (F6 0.72, F7 0.15; its false reports zero the other families), so a checker that
  gets names right stays above 0 without E4. F7 stays fully annotated.
- **A bare `_` in a missing pattern was renamed as a type variable** (so `Err(x)` matched
  `Err(_)`). Both the checker's reader and the agent's runner now keep it; the runner also matches
  type text per report instead of collapsing repeated headers, and a check holds the two equal.
- **Weights, credit and some printing rules were unstated.** C8 states the weights and the credit
  and false-report rules; C3 states the order of `where` requirements (by variable as named, then
  by method; checked on the release build), aliases printed by name and unannotated functions'
  types; C4 states nested missing patterns, list remainders, the order of several patterns and
  tuples (each checked on the release build).
- **Examples might mirror template shapes.** Overlap measured (above); the three report-bearing
  examples nearest the private programs were removed. A second author for about ten examples is
  still open.
- **The stated 2,000 lines were not exercised.** Lever 2 does (up to 1,967 lines). Multi-module
  packages and the real-size private packages remain design items not in this version.
- **Oracle and verifier correctness shown only on macOS.** The platform baselines are gates. The
  brief now says up to four checks run at once; `namespaces` is in every run's metrics.
- **"Evaluation"-class words in the shipped language docs** (language sense: evaluation order,
  compile-time evaluation). Left verbatim: they are the upstream reference's own terms, rewriting
  them would make the reference disagree with the compiler's messages, and no file written for
  this task uses them.
- **Realism and horizon.** Unchanged in kind; levers 1 and 2 widen what a per-operation shortcut
  can cover.
- **K-corr and the independent reviews.** Recorded above; the independent `TBS_VERIFIER_FORMAT`
  and `TASK_HYGIENE` re-check of this round is still to do.
- **Also in this round:** the generator's word list no longer contains the words `harbor` and
  `harborage`; the release archive listing is also checked for `.zig` files.

### 2026-12-03, review round 2 (re-check of round 1)

The re-check confirmed the round-1 fixes it read (the work folder, the licence lock, the run
timeout and family floor, the false-report cap, the data limit, the brief). Its two open items:

- **Set `[environment]` and `[verifier.environment]` to `public`, as "Dogwood" does, and the
  verifier's `timeout_sec` to 4,500 s, "Dogwood's".** Not changed. Both values came from the
  BasedPL rebuild's `task.toml` in an older checkout, not from the Dogwood rebuild. Dogwood's own
  `task.toml` sets `no-network` in both tables and 6,000 s, with a build that fetches by
  `ADD --checksum` and runs `apt-get`; its accepted version had no findings and ran model trials
  under those values, and the current BasedPL copy is also `no-network` in both tables.
  `TBS_VERIFIER_FORMAT` asks for `no-network` in `[verifier.environment]`. In the task runner,
  `[environment]`'s mode is not a build setting: it is the agent container's policy outside the
  agent phase, restored after it, so `public` there would let a process left running by the
  agent reach the network before the collect step packs `/app/rebuild`. The worst case of the
  check (606 programs at 8 s over four runners, about 1,200 s) is well inside 6,000 s.
- **`open_internet_justification` said no phase has network access, against the builds.** Now
  worded by container: no container has network access while it runs; only the two image builds
  reach the network, for their pinned inputs.

### 2026-12-03, v1 on the platform: the working image did not build

- v1 (bundle `c7b5ecefa8fa`, commit `2a6f384c`): reference x2 and no-op x2 all failed in the
  working image's build, both attempts each, before any agent or check ran. The release archive
  fetch, the example recording and `licence-checks.sh` all passed on the platform ("licence checks
  passed"); the step stopped at the leftover test after it. That test ran `ls -A` on two folders
  at once, and with more than one folder `ls` prints each folder's name, so the output was never
  empty and the test could not pass. Each folder is now tested on its own and the message names
  what was left. Both `.dockerignore` files also exclude `**/.git`.
- v2 (bundle `014b4b04da7f`, commit `9f577431`): both images built; reference 1.0 and 1.0, no-op
  0.0 and 0.0, each on its first attempt. The reference's metrics: 606 projects checked in 6.3 s,
  every family 1.0 with no false report, `expected_reports.as_planned` true, no pair left out, and
  gold digest `ae2ae05fed11`, the same as the local macOS recording. `namespaces` is false on the
  platform (the runs get no IPC or network namespace of their own; the other H7 measures hold).
  `data_limit` is false in reference mode by design; whether `prlimit` works for a delivered
  checker is first shown by a non-reference run.
