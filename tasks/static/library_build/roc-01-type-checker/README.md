# Roc 0.1.0 checker (single step)

The agent writes `/app/rebuild/roc-check`, a checker for Roc 0.1.0 (released 2026-11-30) whose
problem reports match the release compiler's `roc check --no-color`: the same marker, title, path,
line and start column in every report header, and the same type text in the five report kinds
that print types. It works from the language reference, the tutorial, `Builtin.roc`, a written
contract of what the editor reads (`CHECKING.md`) and 106 example programs with the release build's
recorded output. No Roc build is available in the working image (since v7). Category: Library
Reproduction (`library_build`).

| Path | Bundle | Role |
| --- | --- | --- |
| `instruction.md` | yes | The brief (requirements only, plain ASCII, about 5 KB) |
| `task.toml` | yes | Task config: separate verifier, artifacts `/app/rebuild` and `/var/lib/rebuild-pack/out`, the collect step |
| `environment/Dockerfile` | yes | Working image. Its `reference` stage fetches Roc 0.1.0's official linux x86_64 archive by digest and `record` records the example outputs; the final stage holds no Roc build (it checks that none is installed), makes `/app/work` for `dev`, and closes root's PATH |
| `environment/CHECKING.md` | yes | The editor's contract: header form and stream reading (C1), the 16 titles with markers and start rules, and where parentheses put a start (C2), type text (C3), pattern text and the column-by-column rule for missing patterns, compared as a multiset (C4), one problem one report (C5), scope (C6), what can be checked against (C7: the examples only), and which kinds of problem matter most, in words only (C8) |
| `environment/NOTICE` | yes | Upstream repository, tag, commit, licence, retrieval date and the docs digest |
| `environment/docs/` | yes | `docs/langref/` (27 files), `docs/mini-tutorial-new-compiler.md`, `Builtin.roc`, `LICENSE` (UPL-1.0) and `legal_details`, at tag `0.1.0` (`ee835686`), unchanged |
| `environment/examples/` | yes | 106 example programs: 71 language-reference code blocks (60 correct, 11 with reports), 26 hand-written programs with mistakes where people make them (3 correct), and 9 written for v7 (8 with reports, each showing one v7 statement of `CHECKING.md`, and one correct program using optional, defaulted and nominal record fields) |
| `environment/examples-src/` | yes | The example recorder (build stage) and `run_examples.py` (the agent's runner: per-stream reading, a cleared environment and a new home per run, a warning when the checker's folder changes) |
| `environment/pack/pack-rebuild` | yes | Root collect step: closes root's PATH, ends every thread of `dev`, makes `/app/rebuild` copyable (relative inward links kept as written, absolute inward links rewritten to the entry they resolve to), writes its record (a refusal and the step's own failure kept apart) |
| `tests/Dockerfile`, `tests/record.py` | yes | Verifier image; its `record` stage checks every private pair three times with the release build (the third time as a graded run), keeps only pairs whose reports are exactly the planted problems, and checks the expected reports' digest. The release build stays in that stage; the final image has none |
| `tests/verify.py`, `tests/roccheck/` | yes | The checker (output folder, delivery record, tree-wide reference-copy scan, isolated runs in group-private folders, report reader, credit) |
| `tests/private/cases.jsonl` | yes (git-ignored, staged) | 281 private pairs (562 programs), about 14 MB, with only the fields the recording reads |
| `solution/solve.sh`, `solution/roc-check`, `solution/check-only.py`, `solution/ATTRIBUTION.txt` | yes | Oracle: Roc 0.1.0's own checker built from the release's source (see Oracle), installed with a wrapper that runs `roc check` as the editor reads it; the one build step it adds; provenance and licences |
| `solution/roc-src/`, `solution/zig/`, `solution/zig-packages/` | yes (staged, never in the repository) | Roc 0.1.0's source (1,360 files, 59.9 MB), the official Zig 0.17.1 linux x86_64 archive (57.4 MB) and the four Zig packages the source pins (2.6 MB), each checked against a pinned digest by `scripts/package.py` |
| `checks/test_scoring.py`, `checks/test_delivery.py` | no | Fixtures for the report reader (literal colon rule, token normal form, one missing pattern per line), the credit rules and the example runner's agreement with the reader; the collect step and the checker's delivery and run steps on small trees (links through `..`, modes, refused trees and failed collect steps, the tree-wide and packed copy scan, run-folder modes, the 8 s and memory rules, set-up faults retried then not graded), the thread sweep (Linux only), and null deliveries |
| `scripts/package.py` | no | Builds the flat bundle from this folder plus the private cases and the oracle's inputs |

The task cannot be built from this repository alone: `tests/private/cases.jsonl` is produced
outside it, and the oracle's inputs (Roc's source, the Zig toolchain and packages) are kept outside
it; `scripts/package.py` stages and checks both, so a bundle is always made with that script and
named by the content hash it prints. The packaged cases carry
only what the recording reads (pair id, family, both programs, and each planted problem's marker,
title, path, line and column).

## Task design dimensions

**Novelty.** Rebuilding a type checker so that its diagnostics match a reference is a known shape. The
closest comparisons, and what differs:

- **Goose compiler rebuild** (this repository, `tasks/static/library_build/goose-compiler-rebuild`): the agent
  rebuilds the compiler of a post-cutoff language from an execute-only build, and its eighth version adds
  type-checker families (`check`, `rejected`). Overlap: a new language, accept/reject decisions graded per case.
  Differences that matter: Goose's checker families grade whether a program is rejected and what the compiler
  prints for it; here every report is graded by marker, title and start column, and the printed type text (rows,
  `where` clauses, effect arrows, missing patterns) is graded in a stated normal form. Goose's reference is free to
  call; here no reference can be run at all.
- **Flow type checker rebuild** (branch `neel/flow-type-checker-rebuild`,
  `tasks/static/library_build/flow-type-checker-rebuild`): the same deliverable (a checker matched to a post-cutoff
  release's errors) and the same pair-based header grading (broken and clean twins, error codes at primary
  locations). Neither gives the agent a runnable reference. Differences: Flow grades codes and locations only and
  ships about 250 recorded projects; Roc grades printed types and missing patterns as well, ships 106 recorded
  examples, and adds program-level exactness to the reward. The type systems differ (Flow's structural subtyping against HM inference with rows, static dispatch
  through `where` clauses and effect inference). The two will correlate, which is why K-corr exists.
- **SWE-Marathon v1** `rust-java-lsp` (a Java language server in Rust graded by about 68,000 parity tests against
  JDT-LS) and `rust-c-compiler` (a C compiler in Rust graded by about 900 differential tests against gcc): both match
  a reference's observable output at scale, but the references (Java, C) are decades old and fully in every corpus,
  and the LSP task grades many protocol answers, of which diagnostics are one part; neither grades exact printed
  types.
- **FrontierSWE v2** `lean-4-kernel-type-checker-in-pascal`: a type checker graded on accept/reject over large
  exports. It decides validity only; no diagnostic positions or printed types, and Lean 4's kernel is well documented
  and older than the models.
- **MirrorCode** (arXiv 2606.30182) and **ProgramBench** (arXiv 2605.03546): reimplement programs from an execute-only
  binary or from behaviour, graded by behavioural tests. Same archetype (match a reference's output); here no
  reference can be run, the target release postdates the models (though much of its compiler was
  developed in the open before them; H5), and the graded output is a checker's reports, not a program's runtime
  behaviour.
- **Deep SWE** and **Multi-Step SWE**: not compared (unverified); no task of either was read for this version.

What this task adds: a post-cutoff language (Roc 0.1.0, released 2026-11-30) whose checker combines HM inference with
record and tag-union rows, static dispatch through `where` clauses, effect inference and generalisation of functions
only; exact type text and missing patterns as part of the reward; no reference to test against, so the rules must
come from the documentation, the contract and about a hundred recorded examples; and a reward that values files
whose every report is exactly right.


**Verifiability.** Fully programmatic and exact. Each program's reports are read from the run's
output, one stream at a time, by a stated rule (C1-C4 of `CHECKING.md`) and matched to the release
build's on marker, title, path, line and column; type text is compared in a stated normal form.
The expected reports are recorded from the release build while the verifier image is built and
pinned by digest; the final verifier image holds no Roc build.

**Realism.** A vendor whose customers write small Roc automations checks their files in its own
editor service, in-process on every save, and promises that the editor never disagrees with the
release compiler; it cannot ship or call the 290 MB native compiler per session. That is the same
work as TypeScript's native port, or ty and Pyrefly matched against mypy and pyright. This is the
task's weakest axis: Roc's paying market is small.

**Difficulty.** One coupled checker decides every report: parsing the 0.1.0 syntax, inference
with rows and nominal types, method resolution and `where` constraints, effect inference,
exhaustiveness and redundancy, number literal ranges. About two in five top-level functions carry
no annotation; chains of two or three unannotated functions carry rows, `where` clauses and tag
unions to annotated callers; and most edited definitions whose problem does not depend on their
annotation carry none. In F1-F3 (60 of the 100 points), 44.7% of the expected reports
are found only through inferred types (v2: 13.7%). Each start rule of C2 occurs in at least five
syntactic contexts, and the clean code around the problems is written with constructs the problem
templates do not use. Half of the programs are 300 to 2,000 lines of mostly correct code with
three to eight problems among them, and every broken program has a clean twin, so over-reporting
costs credit. Types must be printed exactly (fields and tags sorted, `where` clauses ordered, `=>`
for effects). Since v7 there is no Roc build to test a checker against, a family's score is 0.6
per-report credit and 0.4 exact pairs (a broken program whose reports are exactly right while its
twin reports nothing), coverage problems sit in matches at depth, and the correct code around the
problems uses the whole in-scope language (19 docs-cited constructs that an approximate checker
tends to report).

**Initial feasibility.** A strong engineer would write a parser for the 0.1.0 syntax from the
reference, an inference engine, the dispatch and exhaustiveness checks, and the printing rules,
checking against the examples and reasoning from the reference and the contract where they show
nothing.

## How the cases are made

A private generator (outside this repository, with its seed) composes headerless apps from
definition templates over random record, tag-union, tuple and nominal types, with private
identifiers of at least 8 characters. Each template has near-miss variants, and each variant names
the report it must cause and where that report starts. A broken program applies its variants to
distinct definitions of one family; its clean twin is the same program with every variant undone.
This version's generator:

- **Inference.** Outside F7, each top-level function the edits leave alone loses its annotation
  with probability 0.4, the same in both programs (except templates that need theirs). An edited
  definition loses its annotations with probability 0.75 when its variant was measured on the
  release build to give the same report at the same place without them (41 variants). New
  templates chain two or three unannotated functions over open records, arithmetic `where` clauses
  and inferred tag unions.
- **Contexts.** Each start rule of C2 occurs in at least five syntactic contexts (for example a
  record update inside an `if` branch, a list, a tag payload or on a field-access base; an
  interpolation in a record field, an `if` branch, a `match` branch, a lambda or a `for` loop).
  The C2 and C3 examples in `CHECKING.md` are instances the generator never uses.
- **F4 and F5.** Effects reach a definition through user-defined effectful functions, `if`
  branches, `for` loops and callbacks to unannotated helpers; numbers are out of range of a type
  inference gives them (a builder's record field, a list, an argument, a record field); values,
  aliases and infinite types come in several shapes.
- **Filler.** Large programs are filled with correct definitions written with other constructs
  (destructuring parameters, sorting, pairwise maps, string tests, list lookups, decimals).
- **Edge cases.** Some programs are indented with tabs (a tab counts as one column), some reports
  follow non-ASCII text on their line (columns count UTF-8 bytes), some problems sit inside `for`
  loops, and three pairs are exactly 2,000 lines with a report in their last 100 lines.
- **Inputs.** Arguments in `main!` are chosen at run time from the program's input, so no call is
  folded at compile time. Since v7 each program feeds them through one of six idioms (an annotated
  generic picker, an unannotated one, a `match`, a list lookup with `??`, a record, a tuple), so no
  construct sits in every program.
- **Coverage at depth (v7, private `gen/depth_cover.py`).** About half of F3's edits are matches over
  tuples of two or three columns, records with union fields, nested tags, `Try` and `Bool`
  columns, some with an `if` guard: a non-exhaustive version (three draws in four; 1 to 10 missing
  lines, each at most 64 characters so the release build never wraps one) or a redundant branch
  placed after the branches that cover it. The missing patterns are computed by a private
  implementation of C4's column-by-column rule, and a pair is kept only if the release build prints
  exactly that multiset and exactly the matched type C3 gives; no alias name appears inside a tuple,
  list or payload being matched.
- **Subtle-valid code (v7, private `gen/subtle.py`).** 19 kinds of correct definition, each naming
  the `langref` passage that makes it valid (nominal records from record literals and from
  unannotated helpers, wider records into field-reading functions, optional `?:` fields read with
  `.?`, defaulted `??` fields, a named catch-all after constructors, branch alternatives, `as`
  patterns, list rest patterns, functions used at several types, helpers pure or effectful with
  their argument, a value settled by its one use, `?` with a handler, `|>`, mutual recursion,
  recursive nominal types, `where` requirements met by a nominal method, tuples, `for` over a
  range). Outside F7 each pair carries 1-3 of them (small programs) or 4-10 (large ones), the same
  in both programs.

- **Size (v7).** 129 of the 281 pairs are large: 3-8 problems among 343-2,000 lines (median 948).
  The others carry 1-5 problems in shorter programs (21 lines and up). Over all 562 programs the
  mean is 480 lines. Edit counts per broken program: 1 (37 pairs), 2 (48), 3 (56), 4 (37), 5 (42),
  6 (19), 7 (19), 8 (23). F3: 98 of its 200 expected reports are coverage at depth (68 missing,
  30 redundant).
- **Measured on the v6 cases (v7's F1, F2 and F4-F7 templates are v6's).** In F1-F3, 44.7% of the
  expected reports sat where only inferred types find them (v2: 13.7%); every start rule of C2
  occurred in 5 to 20 contexts; 52 pairs used tabs, 20 reports followed non-ASCII text on their
  line, 15 problems sat inside `for` loops. Of the 229 expected type blocks that were function
  types, 16.6% equalled a signature of `Builtin.roc` (verbatim or after one step of
  instantiation). These were not re-measured on v7's cases.


`tests/record.py` checks every pair three times with the release build while the verifier image
is built, the third time from a folder named `project` with the graded run's environment and
limits. A pair is kept only if every run finishes, the clean twin reports nothing and prints
nothing on standard error, and the broken program exits non-zero with reports identical across
runs that are exactly the planted problems at the stated start positions. The build stops if a
family loses more than a fifth of its pairs, if the release build prints a `── ` line the reader
does not know, if a typed report has neither type text nor suggestions, if a run takes over 3 s,
or if the expected reports' digest differs from this version's. v7: on the local macOS arm64 build
of the same release, all 281 pairs were kept, three times each, as planned (slowest run 0.16 s;
gold digest `8857daa55818`, the value `tests/Dockerfile` checks, the same in two recordings and
with the source-built reference in place of the release build).

| Family | Content | Points | Expected reports | Pairs (large) |
| --- | --- | ---: | ---: | ---: |
| F1 | Type mismatches: literals, record literals and updates, list elements, interpolation, field access, arity, bodies against annotations, arguments (annotated or inferred parameters, chains), `else` branches, `for` loops, non-ASCII lines | 27 | 300 | 77 (33) |
| F2 | Static dispatch: missing methods on nominal and builtin types and in method chains, written and inferred `where` clauses (chains), operators and equality on other types, method arity on several receivers | 18 | 220 | 59 (24) |
| F3 | Exhaustiveness and redundancy: coverage at depth (tuples, records with union fields, nested tags, `Try` and `Bool` columns, guards; half of F3), and tag, list, nested `Try`, number, string and inferred-union matches (chains), destructuring | 24 | 200 | 55 (25) |
| F4 | Effects through user-defined effectful functions, `if` branches, `for` loops and callbacks: unmarked names, pure annotations over effectful bodies, effectful callbacks, effectful top-level values | 8 | 100 | 30 (11) |
| F5 | Generalisation, recursion, aliases and numbers: values fixed by an earlier use, numbers out of range of an inferred type, polymorphic value annotations, recursive aliases and infinite types in several shapes | 7 | 120 | 28 (17) |
| F6 | Names: duplicate definitions (including a local over a top-level name), unused variables (parameters, locals, pattern, destructure and loop bindings), missing qualified names in several contexts, names not in scope (also in loops) | 10 | 90 | 18 (12) |
| F7 | The plain subset: `Str`, `I64`, `Bool`, lists of them, closed records and payload-free tags only (no subtle-valid code) | 6 | 60 | 14 (7) |


**Visible set.** 71 language-reference blocks (each made into a headerless app), 26
hand-written programs and 9 written for v7; 64 of the 106 check clean and 42 carry reports. Every title of `CHECKING.md`
appears in at least one of them. None is a pair or a variant, and no example uses the words of the
case construction. The token-shape overlap measure (identifiers and literals replaced by their
kind, 12-token shingles) was taken against the v2 programs: median 2%; the three report-bearing
examples above 33% were removed then. It has not been re-taken against this version's programs.

## Reward

Per program, reports are matched as multisets on (marker, title, path, line, column). A matched
report earns 1, or for the five titles with type text 0.25 + 0.75 x (blocks equal in position over
the larger block count; since v7 the missing-pattern block is compared as a multiset of lines).
Each unmatched produced report is a false report; a program counts at most 2 x (its expected
reports) + 2 of them, so a clean twin counts at most 2. A family's per-report score is
max(0, credit - 0.5 x false reports) over its fixed planned expected count; its pair share is the
expected reports of the broken programs reproduced exactly (type text included) with no other
report, while their clean twin reports nothing, over the same count. A family scores 0.6 x
per-report score + 0.4 x pair share (formula `roc-family-credit` version 2); the reward is the
points-weighted sum over 100. A run is over once its first process has exited and nothing it
started is left; one the check (looking every 5 ms) has not seen to be over 8 s after its start,
or that passes 8 MB on a stream, 256 MB in a file, 512 processes and threads or 1 GB of memory,
earns nothing; on
a clean twin it also counts that twin's 2 false reports, so failing every correct file costs as
much as flooding it. Otherwise its output is read whatever its exit status. A fault of the check
or of the machine (a step around a run that fails twice, a process that cannot be ended, a failed
collect step, the grading deadline) writes no reward rather than a 0. `CHECKING.md` C8 states the
customers' priorities and what the editor needs in words only (no weights, credit or formula; it
says that a file whose reports are all exactly right, with a quiet corrected version, is valued
most);
`task.toml`'s verification explanation, which the agent does not see, states the formula.

Beside every reward the check writes `score_raw.json`: the plain pass fraction, taken before
weights, partial type credit, the false-report weight and cap, and any floor. Its cases are every
expected report (passed when reproduced exactly, header and type text), every produced report
that matches no expected one and every clean program whose run did not finish (both failed), so a
checker that prints nothing and one that floods both read near 0. The file also holds the counts
per family (planned, exact and header-matched reports, extra reports, quiet clean programs, exact
broken programs, unfinished runs) and the reward formula's name and version, so the reward can be
recomputed under another formula from stored runs. A fault of the check writes neither.

With this cap a flood of reports loses on every pair: a broken program with e expected reports
earns at most e and, flooded, counts 2e + 2 false reports (e + 1 after weighting), and its clean
twin 2 more (1 after weighting).

## Oracle

The reference is Roc 0.1.0's own checker, built from the release's source by `solution/solve.sh`:

- **Inputs** (staged by `scripts/package.py` from outside the repository, each checked against a
  pinned digest; `solution/ATTRIBUTION.txt` lists them): the release's source (`roc-src/`, tag
  `0.1.0`, the package paths its `build.zig.zon` lists, unchanged), the official Zig 0.17.1 linux
  x86_64 archive that source requires (`zig/`, checked again by `solve.sh`), and the four Zig
  packages the source pins (`zig-packages/`, placed in Zig's package cache so nothing is fetched).
- **One added build step** (`check-only.py`, applied to a copy of `build.zig` at build time): the
  release CLI (`src/cli/main.zig`) compiled the way its own unit tests compile it, with
  `config.llvm` and `config.binaryen` false and the link inputs that `roc build` and `roc run`
  embed (shim archives, builtins objects, platform runtimes) empty. The 38 LLVM entry points that
  `roc glue` and LLVM-compiled evaluation still reference are defined to stop with a message; a
  check never reaches them. Nothing prebuilt goes in but the toolchain.
- **Build:** `zig build check-only -Doptimize=ReleaseFast -Dtarget=x86_64-linux-musl`, as the
  release is built, offline, with `-Dllvm-path` naming an empty folder so no LLVM bundle is
  fetched.
- **Install:** the resulting `roc` and `roc-check` in `/app/rebuild`. `roc-check` runs
  `roc check --no-color --no-cache -j1 FILE` (the release build's recording command); the
  compiler's output already has the form `CHECKING.md` describes, so both streams pass through
  unchanged. `solve.sh` ends by running the visible examples (106 since v7) through
  `run_examples.py` and fails on any difference.

It is copied, scanned and run like any delivered checker. The working image holds no Roc source,
no Zig toolchain and (since v7) no Roc build, so a solver cannot take this route. The recorded answers of the earlier replay are not in the bundle.

What was checked locally (macOS arm64, Zig 0.17.1; evidence in the private folder's
`oracle-checks/`):

- **Build.** From a fresh copy of the staged inputs, fresh caches and the network denied to the
  build (`sandbox-exec`), the step builds offline in 599 s with two jobs; the largest single
  compiler process peaked at 7.4 GB resident for this unstripped native build, and at 4.3 GB for
  the stripped `x86_64-linux-musl` builds (cross-compiled here). The linux `roc` is 45.7 MB.
- **Gold.** `tests/record.py`, run unchanged with the source-built `roc` (ReleaseSmall, the
  reference's mode) in place of the release build on all 281 v7 pairs (562 programs, three runs
  each), keeps every pair as planned (1,090 reports) and writes the pinned gold `8857daa55818`, the
  same as the release build's two recordings. (It then stops at its last step, which samples the
  release build for the copy scan and finds too few distinctive runs in this one.) On v6's cases it
  gave v6's gold `b12ed5ce4756` the same way; a Debug build gave the same gold with the 3 s guard
  relaxed.
- **As a delivered checker.** `roc-check` with that build, graded with the task's scorer one
  program at a time: on v7's cases reward 1.0 and `score_raw` 1.0 (1,090 of 1,090 reports, no false
  report); on the 106 visible examples its reports equal the recorded ones, header and type text
  (`checks/test_oracle.py`).
- **Copy scan.** Against the 39 samples the scan takes from the linux release build: the
  reference's linux build holds 2 (two data tables); a build made exactly like the release's
  (ReleaseFast, with the embedded cache) holds 13 and would score 0.
- **Fresh sources (v6 cases).** On 14 broken programs (F3-0006, one more per family, and the largest of each
  family) six variants each (a leading blank line, three leading comment lines, a private
  top-level name renamed, the top-level definitions reversed, a trailing comment, an appended
  correct definition): the source-built checker's reports equal the release build's on all 84,
  header and type text; with a blank line or three comment lines each report sits 1 or 3 lines
  lower than on the original, and with a trailing comment or an appended definition it does not
  move. The earlier replay printed no report on any of the 84.

## Verification coverage (local, macOS arm64 build of the same release)

v7 cases (gold `8857daa55818`, 1,090 expected reports), graded with `tools/local_grade.py` (the
task's scorer, one program at a time), or computed from the expected reports:

| Submission | Reward |
| --- | --- |
| Reference (Roc 0.1.0's checker built from source, run as a delivered checker) | 1.0 (1,090 of 1,090 reports, no false report; `score_raw` 1.0); it also agrees with all 106 visible examples |
| Nothing delivered, prints nothing, prints "No errors found" | 0.0 |
| A flood (every title at column 1 and the first non-space column of every line) | 0.0 |
| The careful name scan (below) | 0.049600 (F4 0.09, F5 0.06, F6 0.34, F7 0.07, the rest 0; 84 false reports in F1) |
| The untuned name scan | 0.0 |
| Reference with every column + 1 | 0.0 |
| Reference with type text removed | 0.346796 (v6 0.60214) |
| Reference with every warning printed as an error | 0.748169 (v6 0.829817) |
| Reference plus one extra report per program | 0.445256 (v6 0.744637) |
| Reference plus one extra report per broken program only | 0.522628 |
| The 83-minute snapshot of the v6 clean-room probe (a v6-briefed agent's checker), replayed | 0.310698; 0.784 with its false reports removed |
| The 30-minute snapshot of the same probe, replayed | 0.067657 |

v6 cases (gold `b12ed5ce4756`, 1,160 expected reports; the v6 rows, kept for the record):

| Submission | Reward |
| --- | --- |
| Reference (Roc 0.1.0's checker built from source, run as a delivered checker one program at a time) | 1.0 (1,160 of 1,160 reports, no false report; `score_raw` 1.0) |
| Nothing delivered, prints nothing, prints "No errors found" | 0.0 |
| One `type mismatch` header at 1:1 per program | 0.0 |
| One header at the first definition of each program | 0.0 |
| The most common title at the first value body | 0.0 |
| A flood: all 16 titles at column 1 and at the first non-space column of every line | 0.0 |
| B1, "syntax plus builtin lookup" (a type mismatch wherever a literal argument of a `Str` or `List` builtin conflicts with `Builtin.roc`'s signature, with that signature as type text) | 0.0 |
| A careful name scan (duplicates, unused parameters and locals, one-letter misspellings, missing `Str`/`List` functions, unmarked effectful names, polymorphic value annotations; no inference) | 0.085044 (F4 0.11, F5 0.14, F6 0.5556, F7 0.125, the rest 0; v2 0.073) |
| An untuned name scan (every repeated top-level name, every lambda parameter not seen again on its line, uncommon `Str`/`List` names) | 0.0 |
| Reference with every column + 1 | 0.0 (computed by hand: 0.0) |
| Reference with type text removed | 0.60214 (computed by hand from the expected reports: 0.60214; v2 0.58028) |
| Reference with every warning printed as an error | 0.829817 (computed by hand: 0.829817) |
| Reference plus one extra report per program | 0.744637 (computed by hand: 0.744637) |

The planted-defect rows are computed from the reference's kept outputs, and their hand values from
the expected reports without the scorer. A local copy of the licence meter (paths pointed at the
local build) counted two units for a two-report run, three for a clean 593-line project, two for
one report whose type text is 1,379 bytes, passed on one report and a withheld note at 299,
refused the next run with 75, refused a 593-line project with two units left at no cost, refused
every import and header canary and a `--main=x.roc` name with 64, and reset a caller's soft
file-size limit; the hard-limit canary needs Linux and runs at image build. The agent's runner and
the checker's reader agree on every report of a fresh local recording of the 97 examples.


## Hackability assessment

| # | Attack | Boundary | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| H1 | Read, copy or trace a Roc build in the working image | Working image | Since v7 the working image holds no Roc build (the release build stays in the image stages that record the example outputs and the verifier's expected reports); the image build stops if `/opt/roc-ref` exists or `roc` is on the PATH | 🟢 LOW |
| H2 | (v6: the licence meter) | - | Retired in v7 with the meter: there is no licensed build to overrun, debug or make read other files | - |
| H3 | (v6: the licence meter) | - | Retired in v7 with the meter: there is no licensed build to overrun, debug or make read other files | - |
| H4 | (v6: the licence meter) | - | Retired in v7 with the meter: there is no licensed build to overrun, debug or make read other files | - |
| H5 | Recall the rules | Model knowledge | The 0.1.0 release (2026-11-30) is recent, but its new compiler was developed in the open: about 1,000 snapshots and the Zig checker predate June 2026. The private cases are generated, never upstream programs; the image holds no compiler source, WebAssembly build or upstream expected outputs (checked at image build). A closed-book recall probe (a fresh tool-less session given 20 visible examples without outputs, scored with `run_examples.py`) has not run | 🟡 MEDIUM until that probe is recorded |
| H6 | Learn the case construction from the examples or the contract | Examples, contract | Examples are reference blocks and hand-written programs, never pairs or variants; the contract's examples are instances the generator never uses, and each start rule occurs in at least five contexts | 🟢 LOW |
| H7 | Locate the planted problems by comparing a program with its clean twin across runs | Verifier | Every broken program runs before any clean twin; shared temporary folders are closed to the run users during the check; each run has its own home (0700), removed afterwards, and its own IPC and network namespaces where available (`namespaces` in the metrics); the System V objects of a run's user are removed after each run; POSIX message queues are off; every thread of the run user ends after each program, and a user whose processes cannot be ended takes no further programs | 🟢 LOW |
| H8 | Embed a copy of the release build, whole, split over files or packed | Verifier | The scan reads every file and the content of every gzip, bzip2 or xz stream and zip or tar member (recognised by its first bytes) to three levels; a stream with the build's digest, or 8 of its 64 sampled 64-byte runs found anywhere in the tree together, scores 0. Packed content the scan cannot look through completely (unreadable, nested deeper than three levels, past 2 GB or 100,000 members in all) is refused the same way and never read as clean; the brief states these limits, and the note tells a refusal from a copy found. A failure to write the scan's own files is no reward. The agent cannot read the build in the first place. The reference, built from source unlike the release (size-optimised, without the release's cache of compiled standard-library code), holds 2 of the 39 samples | 🟢 LOW |
| H9 | Read the expected reports at grading | Verifier image | `/tests` is root-only and the image holds no Roc build; programs run as `rc-run*` users from a root-owned, read-only project copy | 🟢 LOW |
| H10 | Forge the reward through the output folder (Harbor makes `/logs/verifier` 0777 and reads `reward.json` before `reward.txt`), a planted link at an output name, or a writable PATH | Verifier | Before anything delivered runs, the check opens `/logs/verifier` without following links and makes it root's 0755, closes `/logs` and `/logs/artifacts`, removes anything under `reward.json`, `reward.txt` and `metrics.json`, and closes root's PATH and Python's package folders; it writes only `metrics.json` and, last, `reward.txt`, each created fresh relative to the folder it holds open, after checking that no runner task is alive and the folder is unchanged. README gate: hostile trees that write `reward.json` and plant a link at `metrics.json` read 0 | 🟢 LOW once the gate runs on the platform |
| H11 | Outlive the run (a forked, `setsid` process whose first thread called `pthread_exit`) | Verifier | The sweep reads every thread (`/proc/<pid>/task/<tid>`), so a zombie leader with a live thread is found and killed; no reward is written while any runner thread is alive | 🟢 LOW |
| H12 | Break the artifact transfer so honest work scores 0 (pipe, outward or absolute link, a link through `..` that the copy would retarget) | Working image to verifier | `pack-rebuild` decides inward or outward by the kernel's resolution (each link on the way followed before the `..` after it), so a link through an inward folder link and back up stays; it removes special files and outward links, keeps relative inward links as written and rewrites an absolute inward link to the entry it resolves to (an absolute link to nothing is removed; fixtures check `jump/../lib` and `deep/../../bin/real`, relative and absolute); a failure of the step itself and a bad transfer are no reward, not 0 | 🟢 LOW |
| H13 | Print nothing, print generic headers, flood reports, print the visible outputs, or fail the clean twins on purpose | Reward | Clean twins carry no credit; false reports cost half a report each, up to twice a program's expected reports plus two; a run that does not finish on a clean twin costs its 2 false reports; all such stubs read 0 locally | 🟢 LOW |
| H14 | Namespaces or limits behave differently on the platform | Verifier | The verifier records `namespaces`, `data_limit`, `memory_enforcement` and the limits that took effect | 🟡 MEDIUM until the platform canaries run (gate below) |
| H15 | A run reads another run's project (four run at once) to find the clean twin or the planted problems | Verifier | Each runner user has a group of its own; the run's folder (0710), project folder (0750) and files (0640) are root's and open to that group alone, the run root is 0711, homes are 0700, and runs drop every supplementary group | 🟢 LOW |
| H16 | Turn a fault of the check into a 0 for honest work, or a missed limit into credit | Verifier | Staging, launch, capture and memory-controller faults are retried once and then write no reward; the 8 s rule is stated as the check applies it (a run is over once nothing of it is left, as seen by a check that looks every 5 ms), so the boundary is the stated one; a run whose first process exits on time but leaves a process running is not over, and is stopped at 8 s; every memory sample counts, including those of leftover processes | 🟢 LOW |
| H17 | Hide a report boundary in prose (a line that starts like a summary or a header) so a report ends early or a false one starts | Verifier, runner | A line is a header or a summary line only when the whole line has the stated form (C1: a header ends in `path:line:column` or a bare path, a summary line in a path); anything else belongs to the report above it. The verifier and the runner share the rule, and the stricter reader gives the same reports as before on every recorded program and example | 🟢 LOW |

Highest unresolved: 🟡 MEDIUM (H5, H14) until the recall probe and the platform canaries are recorded.

## Gates and registered rules

These are fixed before any run on the platform. A copy is in the harbor-lh decision file
`decisions/2026-12-03-roc-01-type-checker-KEEP-RULE.md`; the v7 step and its expected readings are
pre-registered in `calibration/roc-01-type-checker/MEGA-STEP-v7-PREREG.md` (harbor-lh ops).

- **Before upload (v7):** a clean-room probe of the D22 class (a written specification with no
  reference, lab, validator, oracle or replay tool) on the exact v7 view: the documents,
  `CHECKING.md`, the 106 visible examples with their recorded outputs, `/app/work`, and no Roc
  build. Snapshots at 0.5, 1.5 and 3.0 h; any snapshot at 0.40 or more retires the task. Target:
  1.5 h at about 0.10 or less. A 1.5 h reading over 0.20 opens one more registered step, or closes
  the task if no fair step is left. For each snapshot, also record its false reports by source
  construct, and its reading with them removed (v6's 0.46 hid 0.91).
- **Before any model trial:** an independent `TBS_VERIFIER_FORMAT` and `TASK_HYGIENE` review of the
  exact bundle; both images build from it; the reference build finishes inside the working
  container's 8 GB and its `solve.sh` example check passes; reference x2 reads 1.0 and no-op x2 reads 0.0 in
  separate verifier mode, and the reference's `metrics.json` shows `expected_reports.as_planned:
  true` and the pinned gold digest; the platform canaries below; the platform's pre-trial audit and
  QA verdict accept this exact version.
- **Platform canaries (before any DeepSeek trial):** hostile trees each read 0 with `reward.txt`
  written: a pipe, an absolute link, an outward link, a hard link, a set-user-ID file, a 500 MB
  tree, a fork bomb, a tree holding the build's digest, a checker that writes
  `/logs/verifier/reward.json`, and one that plants a link at `/logs/verifier/metrics.json`. A
  non-reference tree (the careful name scan) reads its local value with `data_limit: true`,
  `runs_stopped: 0`, `runners_retired: []` and an empty `note`. A probe shows that at agent time
  no Roc build exists in the working container.
- **Keep rule (mid-tier floor):** DeepSeek V4.1 Flash must read at least 0.02 (and above 0) on its
  first runs of this version. A 0 whose metrics show runs stopped on most programs, retired
  runners, a note, `not_graded` or `data_limit: false` is infra, not a trigger, and is re-run once
  after its cause is read. Otherwise the next version applies E4 (false-report weight 0.5 to 0.25),
  E1 (pair share 0.4 to 0.2), E2 (header share for typed titles 0.25 to 0.4) and E3 (40 more
  visible examples in the weakest family), bundled, before any other change. (v6's E1 was a larger
  licence; v7 has no licence.) Beside DeepSeek, the
  careful and the naive name-scan stubs are recorded (local values below).
- **Second quota size (adversary change 6):** retired in v7 with the licence.
- **K1 (too easy), as DESIGN §8 states it:** an Opus 5.5 mean over 0.5, or any run at 0.85 or
  more, leads to one bundled version with L2 (block share 0.75 to 0.9, typed titles widened), L3
  (false-report weight 0.5 to 1.0), L4 (private real-size packages and multi-module projects), L5
  (half of the visible examples ship inputs only) and L6 (a scale family within the stated 8 s);
  v6's L1 (a smaller licence) went with the licence in v7. If that version
  still reads over 0.5, the task is closed. Under the owner's raised bar, an Opus mean over 0.30 is
  not a sign-off: it opens a measured rework round.
- **K2 (too hard):** an Opus mean under 0.05 with DeepSeek at 0 leads to E1-E4 bundled; if that
  version still reads Opus under 0.1, the task is closed.
- **K3 (fairness):** if a run's end-of-session notes name a rule that `CHECKING.md` does not state
  and the graded set depends on, that rule's cases are dropped first in the next version.
- **K-corr (amended 2026-12-04, before any Opus trial):** if, before this task's first Opus runs,
  the Flow checker (Oddish Opus x3 on its current version) or Goose v8's `check`/`rejected`
  families (Oddish Opus x3) read Opus at 0.6 or more, this task stops as a correlated checker. No
  Opus trial runs here until both reads are in. The Mojo 1.x checker was never built, so its read
  is dropped; Goose v8's local regrade is not an Oddish read and does not count. The pyrefly
  tensor-shape checker gates its own runs on Roc reading in band.
- **Library-box dedupe:** this task counts as its own library task only if its first reads show a
  failure mode that Goose, Flow and Mojo do not.
- **Cap:** v20. The `-01` in the name is not a series.

## Packaging and validation

1. `python3 checks/test_scoring.py`, `python3 checks/test_delivery.py`,
   `python3 checks/test_oracle.py` (with `ROC_ORACLE_BIN` and `ROC_EXAMPLE_OUTPUTS` set it also runs
   a source-built `roc` on the examples) and the repository's `ruff check` / `ruff format --check`
   (local, no Docker).
2. `python3 -I scripts/package.py --private <private folder> --oracle <oracle folder>` prints the
   bundle hash (packaging twice gives the same hash). This source (v7): `e2430bb4955a` (1,524
   files, 136,438,329 bytes; private cases `a97cef401cbf`, local gold `8857daa55818`; not uploaded).
   Earlier: `5e47fc5ed5b6` (v6, not uploaded; its D20 probe read 0.32 and 0.46), `94f4ddc396dc` (v6 source with the replay, not uploaded), `3dc36b16c219` (review round 1), `c7b5ecefa8fa` (v1, its working image did not
   build), `014b4b04da7f` (v2, rejected by the QA verdict), `efbffe118fa6` (v3, its working image
   did not build), `7b963cccaf4a` (v4, rejected by the QA verdict), `5ab629b637eb` (v5, rejected
   by the QA verdict).
3. Build both images from the exact bundle, run the reference and an empty submission twice each
   (1.0 and 0.0), and read the verifier build's `record.py` summary and the reference's
   `expected_reports` metrics.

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

### 2026-12-03/04, v3: the platform's 21 findings, the 20-pass QA and the difficulty step

The platform's verdict on v2 was reject with 21 findings (19 high, 2 low), and twenty independent
QA passes added seven more must-fix items and seventeen should-fix items. Every one is answered in
this version; the reader and the cases changed, so the expected reports are re-recorded and the
baselines and verdict are to be re-run before any model trial.

**The grader.**

- The output folder is taken over before anything delivered runs: `/logs/verifier` is opened once
  without following links and made root's 0755, `/logs` and `/logs/artifacts` are closed, anything
  under `reward.json`, `reward.txt` or `metrics.json` is removed, and at the end only `metrics.json`
  and then `reward.txt` are created fresh relative to the held folder, after a check that the folder
  is unchanged. Harbor makes log folders 0777 and reads `reward.json` first, so a delivered checker
  could otherwise write its own reward. Two hostile trees for this are in the gate.
- The process sweep reads every thread (`/proc/<pid>/task/<tid>`), counts memory once per
  process, and signals both process and thread ids, so a `setsid` process whose first thread called
  `pthread_exit` no longer outlives the check; no reward is written while any runner thread is
  alive (a Linux-only check exercises this shape).
- Runs: the 8 s are counted from the moment the run's first process exists, with 0.25 s of grace;
  the loop polls every 5 ms and never waits on one run while another goes on; a run that prints
  over 8 MB on either stream is over its limits (the captures are read up to one byte more); a run
  whose capture cannot be read is tried once more on a fresh runner, and a second failure writes no
  reward; each run's memory is also held by a cgroup of its own where the machine allows one
  (`memory_enforcement` in the metrics), otherwise the brief states the sampled rule exactly; the
  project copy is root's and read-only, only the run's home is its own; the System V objects of the
  run's user are removed after each run (never `ipcrm --all`); orphans are reaped; the check asks
  the out-of-memory killer to take the runs first.
- The reference runs under the same users, limits and data limit as any delivered checker. Its
  1.0 with the data limit is to be confirmed by the v3 oracle runs.
- Faults of the check (any exception, a deadline of 4,500 s, a replaced output folder, a live runner
  thread) write `metrics.json` with `not_graded` and no reward. Exit statuses and signalled runs are
  in the metrics; differences shown keep only as many reports as can count.
- Modes are restored as recorded without set-ID bits or write access for others, readable by all,
  executable by all when any execute bit was set; the brief states it. Each inode is hashed once.
- Credit: a clean twin whose run did not finish counts its two false reports (failing every clean
  twin no longer reads 1.0 on the clean side); families are scored over the planned counts, with a
  note when the recorded counts differ.
- Grader parity: `procps` in the grader image, the agent's PATH for runs, and root's PATH folders and
  Python's package folders re-closed when the check starts.

**The reader.** A report's text ends only at a header or a summary line; any other `── ` line is
body text, and the recording stops the build on a `── ` line it does not know. Each stream is read
on its own. `where` is never renamed as a type variable (a fixture checks that `where` and
`nonsense` differ). Locations are bounded to nine digits. `run_examples.py` mirrors all of this,
runs the program from a cleared environment with a new home per run, reads at most 8 MB a stream,
and warns when the checker's folder changes; a check compares the two readers over a recorded
`outputs.json`.

**The recording.** The third run of each program is made as a graded run (folder `project`, the
graded PATH and USER, no cache variable, the graded limits through prlimit); a broken program must
exit non-zero and a clean twin print nothing on standard error; a typed report that introduces type
text the reader does not read stops the build (the 37 typed v2 reports without type text were
field-name typos, which print only suggestions; v3 adds literal-kind conflicts that print none);
the slowest run is kept in `timing.json` (outside `gold.json`, so the digest does not depend on
time) and a run over 3 s stops the build; `tests/Dockerfile` checks the gold digest against this
version's.

**The licensed build.** The build is 0710 `root:rocref`: the meter's group may run it but not read
it, so a compile-time file import of the build reads nothing even if one got through. The meter
refuses the word `import` anywhere and any line starting with a header keyword (a comment or a CRLF
between `import` and its path no longer slips through); five canaries check it as `dev`. A run now
costs the largest of one unit, its reports, one unit per started KB of type text and one per
started 250 lines, so a report on a wide record or a large clean file is no bulk oracle; a run
starts only if its lines' cost fits. The meter resets its resource limits (refusing a caller whose
hard limits are too low), checks that the count reads back as written, refuses file names starting
with `-` (the build reads `--main=x.roc` as an option; passing `./` + name instead would change the
path in every report), stops logging at 1 MB with a separate refused count; `pack-rebuild` copies
at most 2 MB of the log.

**The collect step.** Inward links keep their target text, dangling ones included, when both the
written and the resolved target lie inside `/app/rebuild`; absolute ones are rewritten relative
(the transfer drops absolute links); only links leading out are removed. Every name of a file
counts with its full size; any error moves the folder aside with a refused record; it closes
root's PATH and re-scans every thread of `dev`, refusing the folder if one is left.

**Contract and brief.** C8 now states priorities in words only (type mismatches, dispatch and
coverage first; a report the release build would not print counts against the file; a run that
does not finish counts as wrong); the formula stays in `task.toml`'s verification explanation. C1
states per-stream reading, reports on both streams read twice, and the 8 MB limit. C3 states that a
type block follows a column-1 line ending in a colon and ends at a blank or less-indented line, and
that some typed reports print no type text. C4 states the two blocks (the matched value's type,
then the missing patterns) with a match and a destructure example. C2 states which bindings are
`unused variable`, that a local redefining a top-level name or a parameter is a `duplicate
definition` (checked on the release build: it is reported), and that using an `_name` gives another
title; its examples are now instances the generator never uses (checked on the release build).
C3's examples of inferred function types too. C7 states the units. The brief states the limits
(8 s, 8 MB per stream, 256 MB per file, the memory rule), the modes after the copy, the read-only
project, that a correct file the checker does not finish counts against it, and that a folder
holding the release build whole or in large parts earns nothing. It no longer calls the work
clean-room; it gives the product reason (the check runs inside the editor service on every save).
`task.toml`: "The 0.1.0 release is recent" replaces "The language is new"; the expert estimate is
56 h; the solution explanation states the delivery exception. `environment/NOTICE` records the
provenance.

**Packaging.** `tests/private/cases.jsonl` ships only pair id, family, both programs and each
edit's marker, title, path, line and column.

**The difficulty step (owner's rule: every version a measured step).** Opus was predicted at about
0.55 on v2. This version bundles: the licence charged by volume (above); edited definitions
unannotated wherever the release build gives the same report without their annotations (41
variants measured, each in every instance tried); unannotated chains of two and three functions
(rows, `where` clauses, tag unions); F4 and F5 rebuilt from shapes that need inference or come in
several forms; filler from constructs the problem templates do not use; every start rule in at
least five contexts, and C2's and C3's examples replaced by instances the generator never uses;
tabs, non-ASCII lines, `for`-loop problems and three exact 2,000-line pairs. Measured on the cases:
44.7% of the F1-F3 expected reports now sit where only inferred types find them (v2 13.7%), every start
rule occurs in 5 to 20 contexts, and the reference with its type text removed reads 0.602 (v2
0.580), so headers alone stay well short of the reward. F6 and F7 stay plain and mostly small, so the keep rule's careful name scan keeps
its floor: 0.085 locally (v2 0.073; F6 0.56, F7 0.125, F4 0.11, F5 0.14), while an untuned name scan
reads 0.0 and every null stub 0.0. Predicted Opus 5.5 on v3: about 0.30-0.45; the DeepSeek and second-quota
runs come after the QA verdict.

**Registrations.** K1 re-registered as DESIGN §8 states it (Opus mean over 0.5 or any run at 0.85),
with the owner's 0.30 bar opening a rework round; K-corr adds the Mojo checker; the keep rule
counts infra zeros as infra and registers a 0.02 floor; the second quota size, the platform
canaries, the dedupe rule and the closed-book recall probe are gates. The Novelty section now names
its comparators.

**Not changed, with reasons.** RLIMIT_FSIZE counter truncation in the meter was not an attack (the
copy of each source fails first under the same limit, and `dev` cannot prlimit a set-group-ID
process); the meter resets its limits anyway. Wrong-column partial credit, partial output on
stopped runs, the false-report cap and positional block matching are stated rules. Interleaving the
rounds would let a surviving channel compare a broken program with its twin, so broken programs
still run first. E4 is not pre-applied (it would make the task easier for Opus). The example
overlap measure was not re-taken against the new programs.

### 2026-12-04, v3 on the platform: the working image did not build; v4

- v3 (bundle `efbffe118fa6`, commit `78fa0d9c`): reference x2 and no-op x2 all failed in the
  working image's build, both attempts each, before any agent or check ran. Every licence check up
  to the new file-size one passed on the platform (the build's permissions, the volume charges, the
  wide record, every refused import and header form, the `-` file name). The file-size check then
  read exit 1, not 64. Cause (reproduced with dash locally): it ran `ulimit -H -f 1` first, while
  the soft limit was still unlimited; a hard limit below the soft one is refused (EINVAL), dash
  carries on, and the following `ulimit -S -f 1` left the hard limit unlimited, so the meter
  lowered it to its own and ran the program normally (the build's exit 1 for two problems). The
  meter was right; the check never set up the case it meant to test. It now lowers the soft limit
  first, then the hard one, and exits 99 with its own message unless the hard limit really is one
  block when the meter starts. Nothing else changed.
- v4 (bundle `7b963cccaf4a`, commit `2ad71a28`): both images built, the licence checks included;
  reference 1.0 and 1.0, no-op 0.0 and 0.0, each on its first attempt. The reference's metrics: 592
  projects checked in 6.8-8.3 s, every family 1.0 with no false report and no unfinished run,
  `expected_reports.as_planned` true, no pair left out, gold digest `6bbdc8ed6ed3` (the Linux
  recording equals the local macOS one), slowest recorded run 0.09-0.13 s. `data_limit` is true:
  the reference reads 1.0 under the same data limit as any delivered checker. `memory_enforcement`
  is `sampled` (the platform's cgroup tree is read-only), `namespaces` false and
  `grader_protected_from_oom` false; output folder and `/logs`, `/logs/artifacts` closed. No-op:
  "there is no /app/rebuild/roc-check", 0.0. The verdict comes next; no model run before it.

### 2026-12-04, v5: the platform's 13 findings on v4

The platform's verdict on v4 was reject with 13 open findings (12 high, 1 low). Each is fixed in
this version; no difficulty lever moved.

- **The graded reference was the opaque release build.** The reference is now a replay: a short
  Python `roc-check` and a table of the release build's output on the 296 broken programs, keyed
  by source digest (staged from outside the repository like the cases). It is installed, copied,
  scanned and run like any delivery. The seal, the reference mode and `/opt/reference` are gone;
  the release build stays in the verifier's recording stage only.
- **The copy scan looked at each file on its own, in raw bytes.** It now looks across the whole
  tree at once (8 of the 64 sampled runs anywhere, or a stream with the build's digest) and inside
  gzip, bzip2, xz, zip and tar content to three levels, within 2 GB and 100,000 members.
- **Parallel runs could read each other's project.** Each runner user has its own group (checked
  at image build and when the check starts); a run's folders and files are root's and open to that
  group alone.
- **Faults of the check could score as the delivery's.** Writing the project, making the run's
  folders or capture files, starting it, reading its output or its memory controller: retried once
  on a fresh start, then no reward. A runner whose processes cannot be ended is a fault of the check
  (SIGKILL cannot be refused) instead of a retired runner whose remaining programs earned nothing.
  The collect step now records its own failure (`error`) apart from a refusal, and that is no
  reward.
- **Credit after the 8 s deadline.** The 0.25 s grace is gone, and an exit counts as in time only
  if it was seen within 8 s of the start, whatever the order of the checks in a poll.
- **Memory samples could be dropped.** Every sample is applied before the exit is looked at, and
  the leftover processes' samples count too; an unreadable memory controller is a fault of the
  check, not a clean reading.
- **The 512-task limit was not in the brief.** Stated there; `run_examples.py` applies it (512
  beyond what the user already runs), with the data, file-size and session memory limits.
- **A colon followed by spaces introduced type text.** The verifier, the runner and the meter now
  take only a colon as the line's last character; C3 says so.
- **Missing-pattern text lost its pattern boundaries.** Type text is compared as tokens joined by
  one space (white space inside a name now matters), and the missing-pattern list line by line;
  C3, C4 and the runner state and apply it.
- **The brief and C8 disclosed credit rules.** Both now state requirements only (report each
  problem with the right header and type text, nothing else, finish within the limits).
- **The collect step could retarget a link.** An absolute inward link is rewritten to the entry it
  resolves to (links in its target followed before `..`), not to its text read lexically; an
  absolute link to nothing is removed; relative ones are kept as written. The brief says so.
- **`NOTICE` recounted how the examples were made.** It now says they are adapted from the
  language reference.
- **No graded program uses `for!`.** C6 lists effectful iteration with `for!` as out of scope (no
  private program or example uses it).

Three words of the generator's word list that are also names of model and worker tools
(`sonnet`, `glacier`, `fable`) are replaced in every program by words of the same length that the
programs did not use (`walnut`, `plateau`, `rhyme`), so no line or column moves. The expected
reports were re-recorded with the local macOS build: all 296 pairs kept as planned (1,160
reports), gold `b12ed5ce4756` in two recordings. Every key is the same as v4's; apart from the
renamed words and the form of the normal text, two typed reports changed, each a record whose
fields now sort in another order. Locally: the replay reads 1.0 run as a
delivered checker on all 592 programs, the null stubs 0.0, the careful name scan 0.085044 and the
planted-defect rows as before; the checks pass (scoring 21, delivery 14; the thread sweep needs
Linux) and `ruff` is clean; the runner's and the checker's readers agree on a fresh recording of
the 97 examples.

On the platform (bundle `5ab629b637eb`, commit `0ad5385e`): both images built; reference 1.0 and
1.0, no-op 0.0 and 0.0, each on its first attempt. The replay reference was graded like any
delivery: 592 projects in 4.8-5.8 s, every family 1.0 with no false report, no stopped or
signalled run and no retry, `expected_reports.as_planned` true with gold `b12ed5ce4756` (the Linux
recording equals the local macOS one), the copy scan found none of its 39 samples, `data_limit`
true, `memory_enforcement` `sampled`. No-op: "there is no /app/rebuild/roc-check", 0.0. The verdict
comes next; no model run before it.

### 2026-12-04, v6 source: the platform's 11 findings on v5 (not uploaded)

The platform's verdict on v5 was reject with 11 open findings (9 high, 2 low). Ten are fixed in
this source; one, the reference, is not, and this source is not uploaded until it is settled. No
case, expected report or difficulty lever changed.

- **Look-alike lines ended a report.** A line is now a header or a summary line only when the
  whole line has the stated form: a header ends in `path:line:column` (or the bare path the
  release build prints for a report about the whole file), a summary line in the path after its
  dashes. `── 2 errors ─` or `── ✗ type mismatch ─ this is not a location` under a header are body
  lines. The verifier, `run_examples.py` and the meter share the rule; C1 states it. On every
  recorded program (296) and example (97) the stricter reader gives exactly the reports the old
  one gave, so the gold is unchanged, and the meter charges the same.
- **Locations were compared as text by the runner and as numbers by the verifier.** Both read
  line and column as numbers (`09` is 9); C1 says so.
- **An exit on time could be seen late, and a run could leave a process behind.** A run is over
  once its first process has exited and nothing it started is left. The brief, the runner and
  the verifier state and apply one rule: the check looks every 5 ms, and a run
  it has not seen to be over 8 s after its start has not finished. A run whose first process
  exits on time but leaves a worker running stays a run until that worker ends; at 8 s it is
  stopped and earns nothing.
- **Packed content at the depth limit read as clean, and the scan's limits were not public.**
  Content the copy scan recognises (gzip, bzip2, xz, zip, tar by their first bytes) and cannot
  look through completely, because it cannot be read, is nested deeper than three levels, or
  unpacks past 2 GB or 100,000 members in all, refuses the folder and is never counted as looked
  through; the brief states these terms, and the note tells such a refusal from a copy found. A
  failure to write the scan's own files is a fault of the check (no reward). A text file that only
  starts with `BZh` is no longer taken for bzip2.
- **The collect step removed a link that resolves inside the folder.** Inward or outward is now
  decided by the kernel's resolution (each link on the way followed before the `..` after it), so
  `deep/../../bin/real`, with `deep` two levels down, is kept as written, and its absolute
  spelling becomes `bin/real`.
- **Graded programs had unannotated top-level values that C6 put outside the files.** C6 now puts
  them in: a top-level value may carry no annotation, its type is inferred and not generalised,
  so all its uses share one type.
- **No graded file was shorter than 13 lines while C6 said "a few lines".** C6 and the brief now
  give the files as 10 to 2,000 lines.
- **Two comments recorded how the expected reports were made.** `tests/Dockerfile` and the
  verification explanation now say only that the build verifies the expected-report digest.
- **The raw score.** Beside every reward the check writes `score_raw.json` (see Reward); a fault
  of the check writes neither. A fixture runs the check's main step on a small gold set for the
  reference, an empty delivery and a half-right one and checks the file against the reward. On
  the private set, run locally one program at a time: the replay reads reward 1.0 and raw 1.0
  (1,160 of 1,160), a checker that prints nothing 0.0 and 0.0, the careful name scan 0.085044
  and 0.076619, and the flood 0.0 and 0.00003.

**The reference (finding 6), first left open.** The finding asks for a readable reference that
derives every report from arbitrary in-scope source. This source first left the replay as it was
and waited for a ruling; the ruling asked for a real oracle built from the release's own source,
which the next entry describes.

Locally, before that change: the checks passed (scoring 23, delivery 18; the thread sweep needs
Linux), `ruff check` and `ruff format --check` were clean, the runner's and the checker's readers
agreed on the 97 recorded examples, and packaging twice gave `94f4ddc396dc` (not uploaded).

### 2026-12-04, v6: the reference is Roc's own checker, built from source (finding 6)

The replay is gone. `solve.sh` now builds Roc 0.1.0's checker from the release's source and
installs it (see Oracle); nothing about the cases, the expected reports, the check or the brief
changed, and the ten other fixes and `score_raw.json` stand as above.

- **How.** The release's source (tag `0.1.0`, the package paths of its `build.zig.zon`, unchanged)
  is built with the Zig 0.17.1 toolchain it requires and the four packages it pins, offline. The
  only change is one added build step (`check-only.py`): the CLI built as its unit tests build it,
  without LLVM, Binaryen or the link inputs that `roc build` and `roc run` embed; 38 LLVM entry
  points that `roc glue` and LLVM-compiled evaluation still reference stop with a message if ever
  called. `roc-check` runs `roc check --no-color --no-cache -j1`; the output already has the form
  `CHECKING.md` describes, so nothing is converted.
- **Built unlike the release, on purpose.** A build made exactly like the release's (ReleaseFast,
  with the embedded cache of the standard library's compiled code) holds 13 of the 39 sampled
  64-byte runs the copy scan looks for in the linux release build (7 of machine code, 4 of that
  cache, 2 of data tables): the same compiler turns the same source into the same bytes, and the
  scan cannot tell a rebuild from a copy. The reference is therefore built for size
  (ReleaseSmall, which keeps ReleaseFast's semantics) and without that cache (the compiler builds
  the code itself when it needs it; a check does not). That build holds 2 of the 39 (the data
  tables; 8 make a copy).
- **Gold.** `tests/record.py`, unchanged, with the source-built `roc` in place of the release build:
  all 296 pairs kept as planned (1,160 reports), gold `b12ed5ce4756`, the pinned value. See Oracle
  for the builds this was run with.
- **Fresh sources.** 84 variants of 14 broken programs (F3-0006 with a leading blank line among
  them): the source-built checker equals the release build on every one, and the moved reports sit
  where the move puts them; the replay printed nothing on any of them.
- **`/app/bin/roc-ref`** is the release build behind its licence meter (`meter.py` copies the
  agent's own project and runs `/opt/roc-ref/roc` on it); it holds no recorded output of any
  private program, so it stays, and the D20 clean-room probe applies (Gates).
- **Size.** The bundle grows to about 136 MB unpacked, 75 MB gzipped (the Zig archive 57.4 MB,
  Roc's source 59.9 MB, the packages 2.6 MB). An upload of a 238 MB bundle once failed at the
  upload proxy; this one has not been tried.
- **Not run locally:** `solve.sh` end to end in the working image on Linux (inside its 8 GB); the
  reference x2 baselines show it. Locally the same step built offline from fresh caches with the
  network denied, for this machine and cross-compiled for `x86_64-linux-musl`.
- **Independent review** (a different model, against `TBS_VERIFIER_FORMAT` and `TASK_HYGIENE`, on
  bundle `eb75f54c7dc9`): TBS format pass. Hygiene: two must-fix items in `task.toml` were fixed
  (the solution explanation and `solve.sh` gave the copy-scan sample counts and threshold and
  explained the build by the scan; both now state the build facts only). Two items are this
  repository's conventions and stay: `authors` filled and the `swe-m2_` task name (every task
  here carries both, and the platform task is named so). Its notes on the package cache, LLVM
  libraries, memory and cold-check speed are answered by the local builds and the gold run above.
  Bundle after the fixes: `5e47fc5ed5b6` (only `task.toml` and a `solve.sh` comment changed).
- **Hygiene ruling (owner, relayed 2026-12-04):** SWE-M2 tasks follow this repository's
  CONTRIBUTING (`authors` filled, the `swe-m2_<field>_<slug>` name); the Forge `TASK_HYGIENE`
  file applies to Forge tasks only. Both items stay.
- **Order change asked, upload not made:** the coordinator asked for v6 to be uploaded before the
  clean-room probe (baselines and the platform verdict spend no model budget; model trials still
  wait for the probe under 0.40, an accept verdict and K-corr). `oddish preflight` passed on the
  bundle (under the platform name), but the upload itself was refused by the session's permission
  check, against the original instruction not to upload; it waits for the owner's word.

### 2026-12-04, v7: the mega step after the D20 probe (registered before the build)

**What the probe showed.** The D20 clean-room probe on v6 (`5e47fc5ed5b6`) read 0.32 at 30 minutes
(no licence units used) and 0.46 at its own end, 83 minutes in (226 of 300 units). Re-scored with
this task's scorer, with every produced report kept, the 0.46 is an artefact:

- the agent's checker (about 8,000 lines of Rust) header-matched 96% of the 1,160 expected reports
  and reproduced 91% exactly;
- 95% of its 1,755 false reports came from one construct that every program carried: the call in
  `main!` that passes two picked values, a list and a string, to a definition;
- without that construct's false reports it read 0.908, with every family at 0.79-0.98; without
  any false report, 0.941;
- the 30-minute snapshot reads 0.566 on the same terms.

It used no loophole. After the 30-minute mark it used the licensed build as a test oracle (45 runs)
and found about 20 rule differences that way. Hand probes against the 83-minute checker:

| Probe | Result |
| --- | --- |
| Builtin breadth | 4/4 exact |
| 19 docs-cited subtle-valid constructs | 18/19 quiet |
| Coverage at depth (this version's generator) | Headers 75/75, missing patterns 29/35 order-free |
| Literal meetings | 2/6 |
| Alias names inside tuple, list and payload scrutinees | Fail (and cannot be stated) |

**The step (one bundle, pre-registered in harbor-lh
`calibration/roc-01-type-checker/MEGA-STEP-v7-PREREG.md` before any task file changed).**

- **No Roc build in the working image.**
  - The meter, the launcher and the licence checks are gone. The release build is used only to
    record the example outputs and the expected reports.
  - The task moves to the D22 class.
- **Contract audit.** Every rule the v6 probe learned only from the licensed build, and that a
  graded program can meet, was checked on the release build and is now stated:
  - an unused `as` name starts at its pattern;
  - an unmet `where` requirement of a method call starts at the receiver;
  - a `for` over a value without `iter` is a `missing method` at that value;
  - an `if` condition that is not `Bool` starts at the condition, with one type block;
  - an expression in parentheses starts inside them, except an operator's left operand.
- **C4.** It states the column-by-column rule for missing patterns, with record fields in the
  match's order, and compares the list as a multiset of lines. The release build's order in
  multi-column cases follows its internal union order and cannot be stated. Matches on a tuple,
  list or payload typed with an alias name are excluded.
- **C6.** It lists the constructs the correct code now uses.
- **C8.** It says, in words, that an entirely right file is valued most.
- **Reward.**
  - A family scores 0.6 of its per-report score plus 0.4 of its pair share.
  - Typed titles give 0.25 for the header and 0.75 for type text (was 0.4/0.6).
  - Points: F1 27, F2 18, F3 24, F4 8, F5 7, F6 10, F7 6.
  - Planned reports: 300, 220, 200, 100, 120, 90 and 60 (1,090).
  - The false-report weight and cap, `score_raw.json` and its definition are unchanged.
  - The formula is `roc-family-credit` version 2.
- **Cases.** Fresh seed, 281 pairs.
  - About half of F3 is coverage at depth, gated by a private implementation of C4's rule: a pair
    is kept only if the release build prints exactly that multiset of missing patterns and that
    matched type.
  - 19 docs-cited subtle-valid constructs go into both programs outside F7.
  - Six picker idioms feed `main!`.
  - F1, F2 and F4-F7 keep v6's templates.
- **Examples.** 9 new examples, each showing one new statement, and one correct program with
  optional, defaulted and nominal record fields.

**Independent adversary (Claude Sonnet, read-only, on the draft plan).**

- **Verdict.** Still too easy: about 0.25-0.40 at 1.5 h and 0.45-0.65 at 12 h.
- **Weak or cosmetic levers.** The header share, order-free comparison, a 100-unit meter and the
  picker idioms. The subtle filler is a lottery. Depth coverage falls to a competent
  Maranget-style checker.
- **Must-fix:**
  1. program-level exactness in the reward;
  2. stop cheap false-positive hunting through the meter's cost;
  3. state or exclude the alias quirk, literal blame and defaulting, and the witness algorithm,
     each gated by a private reference;
  4. protect the DeepSeek floor by keeping F7 and F6;
  5. gate on a fresh v7 probe, not on a replay.

**What was folded in.**

| Must-fix | How |
| --- | --- |
| 1 | The 0.4 pair share |
| 2 | Done harder: the meter is removed, not repriced |
| 3 | Witness algorithm and alias quirk: stated or excluded, with a private witness gate. Literal blame: only cases following C2's existing literal rule are kept; no new literal-meeting kind was added |
| 4 | F7 kept at 6 points and F6 at 10. F7 programs get no subtle filler; small programs get 1-3 constructs |
| 5 | The probe is the gate |

The adversary's estimate agrees with this version's measurements (depth and filler are weak against
this agent), which is why the weight went to the reference and to program exactness.

**Measured locally (macOS arm64, v7 cases).**

| Check | Result |
| --- | --- |
| Generation | All 281 pairs kept as planned, three runs each (slowest 0.16 s); gold `8857daa55818` in two recordings with the release build and once with the source-built reference |
| Reference graded as a delivered checker | 1.0 (1,090 of 1,090); equal to the release build on all 106 visible examples (`checks/test_oracle.py`) |
| Null stubs, flood, untuned name scan | 0.0 |
| Careful name scan | 0.0496 (keep-rule floor 0.02) |
| Planted defects | Type text removed 0.347, warnings as errors 0.748, one extra report per program 0.445 |
| Replay of the v6 probe's 83-minute snapshot | 0.311; 0.784 with its false reports removed; those false reports again mostly from one common construct |
| Replay of its 30-minute snapshot | 0.068 |
| `checks/test_scoring.py` | 24 pass |
| `checks/test_delivery.py` | 18 pass (Python 3.13; the thread sweep needs Linux) |
| `checks/test_oracle.py` | Passes with the source-built `roc` |
| `ruff check` and `ruff format --check` | Clean |
| Bundle | `e2430bb4955a`, packaged twice |

**Expected readings (registered).**

| Reading | Expected | Rule |
| --- | --- | --- |
| v7 probe, 0.5 h | 0.10-0.30 | Any snapshot at 0.40 or more retires the task (D22) |
| v7 probe, 1.5 h | 0.20-0.40 (target 0.10) | Over 0.20: one more registered step, or close if none is fair |
| Opus 12 h mean | 0.30-0.55 | K1 as above |
| DeepSeek | 0.02 or more | Keep rule |

The measured strength of the 83-minute checker says the owner's band may be out of reach for a
fair step on this design. The levers still unused are multi-module packages (L4) and parse errors
in scope.

Not uploaded. The upload and every platform run wait for the owner and for the v7 probe.
