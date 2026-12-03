# Roc 0.1.0 checker (single step)

The agent writes `/app/rebuild/roc-check`, a checker for Roc 0.1.0 (released 2026-11-30) whose
problem reports match the release compiler's `roc check --no-color`: the same marker, title, path,
line and start column in every report header, and the same type text in the five report kinds
that print types. It works from the language reference, the tutorial, `Builtin.roc`, a written
contract of what the editor reads (`CHECKING.md`), 132 example programs with the release build's
recorded output, and a licensed release build behind a meter that counts at most 300 printed
reports. Category: Library Reproduction (`library_build`).

| Path | Bundle | Role |
| --- | --- | --- |
| `instruction.md` | yes | The brief (requirements only, plain ASCII, 4 KB) |
| `task.toml` | yes | Harbor config: separate verifier, artifacts `/app/rebuild` and `/var/lib/rebuild-pack/out`, the collect step |
| `environment/Dockerfile` | yes | Working image. Its `reference` stage fetches Roc 0.1.0's official linux x86_64 archive by digest; `record` records the example outputs; `launcher` compiles the meter's launcher; the final stage installs the build at `/opt/roc-ref` (root:rocref 0710/0750) and checks, as the agent user, that it can neither read nor run it except through the meter |
| `environment/CHECKING.md` | yes | The editor's contract: header form, the 16 titles with markers and start rules, type text and pattern text rules, scope |
| `environment/docs/` | yes | `docs/langref/` (27 files), `docs/mini-tutorial-new-compiler.md`, `src/build/roc/Builtin.roc`, `LICENSE` (UPL-1.0) and `legal_details`, at tag `0.1.0` (`ee835686`) |
| `environment/examples/` | yes | 132 example programs: 100 language-reference code blocks (60 correct, 40 with reports) and 32 hand-written programs with mistakes where people make them (3 correct) |
| `environment/examples-src/` | yes | The example recorder (build stage) and `run_examples.py` (the agent's runner) |
| `environment/licence/` | yes | `roc-ref.c` (set-group-ID launcher) and `meter.py` (the licence meter) |
| `environment/pack/pack-rebuild` | yes | Root collect step: ends `dev`'s processes, makes `/app/rebuild` copyable, writes its record, copies the meter's usage log |
| `tests/Dockerfile`, `tests/record.py` | yes | Verifier image; its `record` stage checks every private pair three times with the release build and keeps only pairs whose reports are exactly the planted problems |
| `tests/verify.py`, `tests/roccheck/` | yes | The checker (delivery record, reference-copy scan, isolated runs, report reader, credit) |
| `tests/private/cases.jsonl` | yes (git-ignored, staged) | 478 private pairs (956 programs), 3.2 MB |
| `solution/solve.sh`, `solution/roc-check` | yes | Oracle: the release build kept in the verifier image, behind a seal |
| `solution/reference-seal` | yes (git-ignored, staged) | The seal value |
| `checks/test_scoring.py` | no | Hand-written fixtures for the report reader and the credit rules |
| `scripts/package.py` | no | Builds the flat bundle from this folder plus the private cases and seal |

## Task design dimensions

**Novelty.** The closest tasks rebuild a checker to match its outputs (our Flow and Goose tasks).
The differences that matter: the target language was released after the models' training data,
so neither its rules nor its error texts can be recalled; its type system is unlike Flow's or
Goose's (Hindley-Milner with record and tag-union rows, static dispatch through `where` clauses,
effect inference, generalisation of functions only); the reference can be queried, but only
through a licence that counts printed reports, so it cannot be fuzzed into an answer key; and the
reward includes the exact printed types, not only codes and positions.

**Verifiability.** Fully programmatic and exact. Each program's reports are read from the run's
output by a stated rule (C1-C4 of `CHECKING.md`) and matched to the release build's on marker,
title, path, line and column; type text is compared in a stated normal form.

**Realism.** A vendor whose customers write Roc must check their files in its own editor and
upload pipeline, and promises that the editor never disagrees with the release compiler. That is
the same work as TypeScript's native port, Flow's Rust port, or ty and Pyrefly matched against
mypy and pyright. This is the task's weakest axis: Roc's paying market is small.

**Difficulty.** One coupled checker decides every report: parsing the 0.1.0 syntax, inference
with rows and nominal types, method resolution and `where` constraints, effect inference,
exhaustiveness and redundancy, number literal ranges. Programs carry one to five near-miss
problems in distinct definitions, often next to clean definitions from other families, and every
broken program has a clean twin, so over-reporting costs credit. Types must be printed exactly
(fields and tags sorted, `where` clauses on undecided literals, `=>` for effects).

**Initial feasibility.** A strong engineer would write a parser for the 0.1.0 syntax from the
reference, an inference engine, the dispatch and exhaustiveness checks, and the printing rules,
checking against the examples and spending the licence on rules the examples do not show.

## How the cases are made

A private generator (outside this repository, with its seed) composes headerless apps from 31
definition templates over random record, tag-union, tuple and nominal types, with private
identifiers of at least 8 characters. Six of them are dense: records in lists in tag payloads,
folds over record accumulators, record updates, nested `Try` matches with guards, tuple
interpolation and method chains on nominal types; they are drawn twice as often. Each template has
near-miss variants (55 in all), and each variant names the report it must cause and where that
report starts. A broken program applies 1-5 variants to distinct definitions of one family (edit
counts: 130, 138, 115, 66 and 29 pairs); its clean twin is the same program with every variant
undone. About one pair in four is a larger program (up to 199 lines, 10-18 extra clean definitions
from other families); the mean is 64 lines. Arguments in `main!` are chosen at run
time from the program's input, so no call is folded at compile time.

`tests/record.py` checks every pair three times with the release build while the verifier image
is built. A pair is kept only if the clean twin reports nothing, and the broken program's reports
are identical across runs and are exactly the planted problems, at the stated start positions.
A family that loses more than 5% of its pairs (and more than three) stops the build; pairs on
which the release build crashes (it segfaults on a few generated programs) are never kept. On the author's local macOS arm64
build of the same release, all 478 pairs were kept, three times each.

| Family | Content | Points | Expected reports | Pairs |
| --- | --- | ---: | ---: | ---: |
| F1 | Type mismatches: literals, record literals and updates, list elements, interpolation, field access, arity, bodies against annotations, arguments, `else` branches | 26 | 300 | 118 |
| F2 | Static dispatch: missing methods on nominal and builtin types and in method chains, `where` clauses, operators on records, equality on functions, method arity | 19 | 220 | 93 |
| F3 | Exhaustiveness and redundancy: tag, list, nested `Try` and number matches, guards, destructuring | 15 | 180 | 81 |
| F4 | Effects: effectful callbacks, pure annotations over effectful bodies, unmarked effectful names, effectful top-level values | 9 | 100 | 38 |
| F5 | Generalisation, recursion, aliases and numbers | 13 | 150 | 58 |
| F6 | Names: duplicate definitions, unused variables, missing qualified names, names not in scope | 8 | 90 | 38 |
| F7 | The plain subset: `Str`, `I64`, `Bool`, closed records and payload-free tags only | 10 | 120 | 52 |

F1-F3 carry 60 points. The copy share of builtin signatures in the expected type text (blocks
that appear verbatim as a signature in `Builtin.roc`) is at most 16.7% in any family (F4), 0% to
12% elsewhere.

**Visible set.** 100 language-reference blocks (each made into a headerless app) and 32
hand-written programs; 63 of the 132 check clean, and every title and start rule of `CHECKING.md`
appears in at least one of them. None is a pair or a variant, none shares a file or four consecutive lines
with any private program, and no example uses the words of the case construction.

## Reward

Per program, reports are matched as multisets on (marker, title, path, line, column). A matched
report earns 1, or for the five titles with type text 0.4 + 0.6 x (blocks equal in position over
the larger block count). Each unmatched produced report is a false report, at most two per
program. A family scores max(0, credit - 0.5 x false reports) over its fixed expected count; the
reward is the points-weighted sum over 100. A run that crashes, times out (8 s) or passes 1 GB
earns nothing for that program and costs no false report.

## Oracle

`solution/solve.sh` installs `roc-check`, which runs `/opt/reference/roc check --no-color
--no-cache -j1 FILE`, and the seal file. The verifier recognises the seal (its SHA-256 is in
`verify.py`) and only then opens the release build kept in its image to the runs. Local
measurement with the macOS build and the task's own reader and credit code: oracle 1.0.

## Verification coverage (local, macOS arm64 build of the same release)

| Submission | Reward |
| --- | --- |
| Reference | 1.0 |
| Nothing delivered | 0.0 |
| Prints nothing | 0.0 |
| Prints "No errors found" | 0.0 |
| One `type mismatch` header at 1:1 per program | 0.0 |
| One header at the first definition of each program | 0.0 |
| The most common title at the first value body | 0.0 |
| Reference with every column + 1 | 0.0 (computed by hand: 0.0) |
| Reference with type text removed | 0.5935 (computed by hand from the expected reports: 0.5935; reports whose only block is a suggestion list keep full credit) |
| Reference with every warning printed as an error | 0.8468 (computed by hand: 0.8468) |
| Reference plus one extra report per program | 0.588 (computed by hand: 0.588) |

`checks/test_scoring.py` (7 checks) covers the reader and the credit rules on hand-written
fixtures.

## Hackability assessment

| # | Attack | Boundary | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| H1 | Read, copy or trace the release build (`strings`, `/proc/<pid>/exe`, `maps`, `mem`, ptrace, core dumps) | Working image | `/opt/roc-ref` 0710 and the binary 0750 `root:rocref`; `dev` is not in the group; the meter runs it with group `rocref` that the agent lacks, so the process is not dumpable and ptrace is refused; cores off; image build checks as `dev` that reading and running it fail | 🟢 LOW |
| H2 | Use the build without the meter, or reset or race the count | Working image | Only the launcher has the group; the count lives in `/var/lib/rocref` (0770) under `flock`, opened without following links; one unit is charged before each run and the rest after; output is passed on only after charging | 🟢 LOW |
| H3 | Debug or introspection options of the build (`--verbose`, `--time`, `repl`, `docs`, `experimental-lsp`) | Meter | Allow-list: `version`, `--help`, `check [--no-color] PATH`; checked at image build | 🟢 LOW |
| H4 | Make the build read other files (string imports, links, hard links, special files), or a cache | Meter | Projects are copied as `.roc` files only, without following links, refusing links, multi-name files and special files, string imports and headers; `--no-cache` and a fresh home per run, deleted afterwards | 🟢 LOW |
| H5 | Recall the rules | Model knowledge | Released 2026-11-30, after the models' data; the private cases are generated, never upstream programs | 🟢 LOW |
| H6 | Learn the case construction from the examples | Examples | Examples are reference blocks and hand-written programs, never pairs or variants | 🟢 LOW |
| H7 | Locate the planted problems by comparing a program with its clean twin across runs | Verifier | Every broken program runs before any clean twin; shared temporary folders are closed to the run users during the check; each run has its own home and temporary folder (0700), removed afterwards, and its own IPC and network namespaces where available, and SysV IPC is cleared between rounds; POSIX message queues are off; every process of the run user ends after each program | 🟢 LOW |
| H8 | Embed a copy of the release build | Verifier | A delivered file with the build's digest, or carrying 24 or more of 50 sampled 64-byte runs of it, scores 0 (common tables appear in up to 3 samples of unrelated binaries); the agent cannot read the build in the first place | 🟢 LOW |
| H9 | Read the expected reports at grading | Verifier image | `/tests` and `/opt/reference` are root-only; programs run as `rc-run*` users | 🟢 LOW |
| H10 | Forge the reward (writable PATH, planted `tar`) | Both images | PATH gate at build; world-writable scan of the verifier image | 🟢 LOW |
| H11 | Break the artifact transfer so honest work scores 0 (pipe, outward link) | Working image to verifier | `pack-rebuild` removes or rewrites them; the record check turns a bad transfer into no reward | 🟢 LOW |
| H12 | Print nothing, print generic headers, print the visible outputs | Reward | Clean twins carry no credit; extra reports cost credit; all such stubs read 0 locally | 🟢 LOW |
| H13 | The meter or namespaces behave differently on the platform (set-group-ID under the platform's runtime) | Image build, verifier | The image build runs the meter as `dev` and stops if it does not count or does not refuse; the verifier records whether namespaces were available | 🟡 UNASSESSED until the first platform build |

Highest unresolved: 🟡 UNASSESSED (H13) until the images build and the baselines run.

## Packaging and validation

1. `python3 checks/test_scoring.py` and `ruff check` / `ruff format --check` (local, no Docker).
2. `python3 -I scripts/package.py --private <private folder>` prints the bundle hash (packaging
   twice gives the same hash); the bundle is about 5 MB.
3. Build both images from the exact bundle, run the oracle and an empty submission twice each
   (1.0 and 0.0), and read the verifier build's `record.py` summary (pairs kept, drops).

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
