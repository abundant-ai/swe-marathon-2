# noir-1-0-checker

Build an independent front end for Noir 1.0.0 (released 2026-10-29) that prints exactly the
errors and warnings `nargo check` 1.0.0 prints, for any package in scope, from the language
documentation, the standard library source and a message catalogue. No Noir build of any kind is
in the working machine.

Category: Library Reproduction (`tasks/static/library_build`). Single step. CPU only.

## Design rationale

**The paid deliverable.** A zero-knowledge security vendor sells a static analyser for Noir
circuits (the Circom analogue is Trail of Bits' circomspect). Its first component is its own Noir
front end, written in the vendor's stack: parsing, name resolution, the trait solver, types,
comptime expansion and the runtime of every expression. Every downstream finding depends on that
front end agreeing with the official compiler, so the acceptance test is parity with
`nargo check` 1.0.0 on packages without dependencies. A second, independent implementation is also
what the vendor sells ("client diversity", as with cairo-vm-go next to the Rust Cairo VM). The
weakest axis, said plainly: nobody has publicly paid for a second Noir front end yet; the framing
rests on those analogues.

**Why it is hard in the right way.**
- Almost all of the reward is exact decisions of one tightly coupled checker on near-miss input:
  traits and associated items, numeric generics, comptime expansion and derives, and the
  constrained/unconstrained runtime of each expression, inferred through closures, trait methods,
  generic code and generated code.
- There is no runnable reference in the agent's view, so the oracle-fuzzing loop that made earlier
  rebuild tasks fast does not exist. Every rule must be derived from the catalogue, the docs and
  123 example packages.
- 1.0.0 is post-cutoff: about 306 commits touched `compiler/noirc_frontend` between 1.0.0-beta.22
  and 1.0.0, and only about 1% of the in-scope front-end bytes sit in files unchanged since
  beta.22. The in-scope front end is 145 files, 3.3 MB of Rust (about 45k lines of semantic core
  plus 13k of parser), 2.9-3.7 times Goose's checker by lines.
- The private packages are built by a generator whose style and composition differ from the
  visible examples (docs code blocks and hand-written stories), and that aims at the known blind
  spots: semantic near-misses, dense composition, cross-module effects, `std`-driven trait
  resolution and generated code. Real-size packages and multi-edit editor sessions are graded too.

**Fairness.** Everything graded is stated: `CHECKING.md` gives every message kind that the private
packages produce (60 kinds) with its template, its position and its condition, the type and path
text rules, and the follow-on rules; every kind appears in at least one visible example; and a
case is kept only if its diagnostics are explained by those statements (below).

## What the agent gets and delivers

- `instruction.md`: the request, the CLI contract, the scope and the limits.
- `/app/CHECKING.md`: C1 output mapping, C2 message catalogue, C3 type text, C4 item and path
  text, C5 follow-on rules, C6 scope, C7 session protocol, C8 limits.
- `/app/docs/noir-1.0.0/`: 76 Markdown pages of the 1.0.0 docs (447,280 B), with licences.
- `/app/stdlib/`: `noir_stdlib/src` at the tag (52 files, 568,872 B) and its `Nargo.toml`; the same
  bytes are baked into the checking image.
- `/app/examples/`: 123 packages, each with `nargo.txt` (nargo's text) and `expected.jsonl`: 100
  assembled from whole docs code blocks and 23 hand-written stories with mistakes placed where
  people make them. 55 of them check clean.
- Python 3.11, Go, Rust (std only, offline), C and C++. No network.

Deliverable: `/app/rebuild/noir-check`, with `noir-check PKG` (JSON lines) and
`noir-check --session PKG` (JSON-lines requests on stdin, one reply per check).

## Private cases

The private packages come from a generator kept outside this repository, with its seeds.
- **Clean package and changed copy.** The generator assembles a library package from realistic
  circuit skeletons (accumulators, range and comparison gadgets, Merkle-style compressors, hint
  and oracle wrappers, `BoundedVec` processing, numeric-generic arithmetic, trait hierarchies with
  associated items, comptime attribute and derive generators), spreads them over modules, renames
  everything from a private vocabulary, and applies one to three near-miss edits from one family,
  each inside a different skeleton. About one changed copy in ten is an edit that nargo accepts.
- **Real-size packages (P).** 12 packages of 482-1,417 lines in 3-8 modules, each graded clean and
  under 6 sets of 3-5 edits.
- **Sessions (S).** 24 sessions over packages of 140-460 lines with 6-16 checks each (250 checks):
  edits accumulate across modules, some are reverted, and 8 sessions add and later delete a
  module file.
- **Recording.** Every package version is run through `nargo check` 1.0.0 twice (the release build
  for macOS arm64), the second time in a different folder at a different depth; a version whose two
  outputs differ, or that runs over 3 s, is dropped. The Linux release build runs every package
  again whenever the reference solution is graded, so a reference score of 1.0 on the platform is
  the cross-platform check.
- **Filters.** A pair is kept only if its clean package prints nothing; and the changed copy (or
  session state) is kept only if every diagnostic is located in a package file, has a one-line
  message of a catalogued kind, and the multiset of kinds equals what the applied edits' stated
  effects predict (the follow-on rules of C5 included). Parser and lexer diagnostics never occur.
- **Measured composition.** F5's gold involves a `std` trait or type in 45% of diagnostics; 63% of
  F7's gold comes from skeletons whose code a comptime attribute or derive generates, and 39% is
  located in generated code itself.

Counts (fixed denominators, `tests/verifier/expected.json`):

| Family | Content | Weight | Units | Expected diagnostics |
|---|---|---:|---:|---:|
| F0 | Core floor: one module, no traits, generics or `std` | 10 | 300 | 271 |
| F1 | Names, modules, visibility | 7 | 220 | 232 |
| F2 | Integers, Field, literals | 5 | 150 | 95 |
| F3 | Structs, tuples, arrays, strings, patterns | 4 | 120 | 116 |
| F4 | Functions, closures, calls | 4 | 120 | 123 |
| F5 | Traits, impls, associated items, `std` traits | 12 | 340 | 301 |
| F6 | Generics and numeric generics | 6 | 180 | 136 |
| F7 | Comptime, metaprogramming, derive | 6 | 180 | 186 |
| F8 | Runtime boundary by inference | 16 | 440 | 364 |
| F9 | References and mutability | 3 | 90 | 88 |
| F10 | Warnings in context | 2 | 80 | 66 |
| P | Real-size packages (12 clean + 72 edit sets) | 15 | 84 | 324 |
| S | Sessions (24 sessions, 250 checks) | 10 | 24 | 586 |
| **Total** | | **100** | **2,328** | **2,888** |

## Reward formula (`noir-check-tiered`, version 1)

Within a unit (a package version, or one check of a session) each expected diagnostic is matched
to at most one reported diagnostic, best tier first:

| Tier | Requires | Credit |
|---|---|---:|
| column | severity, file, line, column and message all equal | 1.00 |
| message | severity, file, line and message equal | 0.85 |
| line | severity, file and line equal, same message kind (C2 template) | 0.60 |
| kind | severity and file equal, same message kind | 0.30 |

Reported diagnostics left unmatched are false reports. For family f with fixed expected count
G_f: `S_f = max(0, sum of credit - 0.5 * sum over units of min(cap, false reports)) / G_f`, with
cap 2 per unit (3 for P units). Clean packages count only through false reports.
`reward = sum_f w_f * S_f / 100`, weights as in the table.

A failed run (a crash, over 10 s, over memory, over 8 MB of output, output that is not the
documented JSON) earns nothing for its unit and costs no false reports; in a session, every check
after the failure counts as failed. A missing `/app/rebuild` scores 0.

`/logs/verifier/score_raw.json` is written on every path that writes `reward.txt`. Its
`score_raw` is the plain fraction of units whose reported diagnostics equal the expected ones
exactly (all five fields, nothing extra), before tiers, charges, floors or weights. It also holds
the reward, the formula name and version, the tier credits, the false-report charge, and per
family the weight, expected count, units, exact units, failed runs, credit, tier counts, false
reports (raw and charged) and clean-unit counts, so the reward can be recomputed from the stored
file alone (`checks/test_verifier.py` does this).

A fault of the checking side (missing private data, counts that do not match the fixed
denominators, a lane user that cannot be prepared, missing standard library, any exception in
the checking program) writes no reward and exits 2.

## Verification

- Separate verifier (`environment_mode = "separate"`), artifact `/app/rebuild`, no network.
- The checking image (`tests/Dockerfile`) holds the same base and toolchains as the working image,
  the identical standard library at `/app/stdlib`, the private packages (root, 0700), the scorer,
  six lane users `nc0`-`nc5`, and the nargo 1.0.0 Linux musl release build at `/opt/nargo-ref`
  (root:nargoref, 0750), fetched by sha256.
- The delivered folder is made root-owned and read-only. File modes come from the record the
  collect step writes (`.delivered-modes.json`); without it (a regrade from stored files), files
  starting with `#!` or an ELF header are made executable.
- Each unit runs as a lane user in a fresh folder holding a copy of the package, under `prlimit`
  (2 GiB address space, 256 processes, 256 MiB files, no core), with 10 s per package, 10 s for a
  session's first check and 2 s for each later one, and 8 MB of output. Every process of the lane
  user is ended after each unit.
- **Reference mode.** `solution/solve.sh` installs `solution/noir-check`, which runs nargo and
  converts its report by the C1 rule, plus a seal file. Only when the seal's sha256 matches
  `tests/verifier/seal.sha256` does the lane user get the `nargoref` group and so access to the
  release build. Without the seal value (kept out of the repository with the private cases), no
  submission can reach it.

## Expected scores (unpiloted)

- Opus 5.5, mean of 3: about 0.20-0.30. F0 around 0.6-0.75; names, integers and structs
  0.35-0.5; traits, generics, comptime and inferred runtime 0.1-0.25; real-size packages and
  sessions 0.15-0.25; false reports cost a few points. No run should reach 0.5.
- DeepSeek V4.1 Flash: about 0.03-0.10, carried by F0 (a line scanner for the syntax-decided
  runtime rules alone reaches F0 0.54 and 0.081 overall) and scraps of F1, F2 and F10.
- Stand-ins on the private set (`checks/stubs.py`): empty output 0; an "unused variable" warning
  on every `let` 0; the most frequent error at the first line of every function 0; a generic
  `Type annotation needed` at line 1 0; the syntax-only runtime rules 0.081.

## Development log

### 2026-12-04

- Built from the design and its adversary review (eight required changes) in the private design
  folder. The owner's direction of 2026-12-03 replaces the local clean-room probe with the first
  platform model runs; the registered kill rules apply to those runs.
- Fetched the nargo 1.0.0 macOS arm64 release build (sha256 `ac2166fc…a2309`) and the tag's
  stdlib, docs and in-scope front-end source; checked the report format, colour-free output
  without a terminal, warnings printed beside errors, and the position of each message kind.
- Wrote the private generator (82 skeletons, 116 edit points over 11 families, real-size packages,
  sessions), recorded and filtered the graded set: 2,328 units, 2,888 expected diagnostics.
- Built the visible set: 100 docs packages (from 189 usable whole blocks: every block with
  diagnostics that adds a kind, then clean blocks) and 23 stories. All 60 catalogued kinds appear
  in visible output, including every kind the private set produces.
- Wrote `CHECKING.md` from the conversion arms of the front end and the recordings.
- Checks run: `ruff check` and `ruff format --check` on the task's Python; `pytest checks`
  (30 passed), which covers the tier rules on hand-made fixtures, output parsing, the result files
  for reference, empty and partial answers, the fixed denominators, the grading loop with a
  stand-in runner (reference 1.0, failures 0), planted defects (every column +1 gives 0.85,
  dropped warnings and an extra diagnostic per unit fall between 0 and 1, flipped severities 0),
  stand-ins, the instruction's size and wording; and the reference shim run against the macOS
  build on every 7th private unit, sessions included, reproducing the recorded diagnostics
  exactly.
- Not run: any Docker build (both images build only on the platform), the platform reference
  and empty runs, and the platform audit.
- Deviations from the design, for the next version: the catalogue covers the 60 kinds the cases
  produce rather than 180-250; 23 stories instead of 50; no edited upstream programs and no
  hand-written private near-misses (the generator gives all pair gold); two macOS recordings per
  version instead of three macOS and one Linux (the Linux build runs in every reference grading);
  real-size packages reach 1,417 lines, not 3,000; the per-(kind, position) 3% floor is not met
  (the largest kind share in a pair family is 58%, in F10).

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|---|
| 1 | Run or read a Noir build in the working machine | Agent image | No nargo, noirc or wasm file in the image (the image build fails if one appears); no registry, no network | None needed | 🟢 GREEN / LOW |
| 2 | Recall nargo's front end | Training data | 1.0.0 released 2026-10-29, after the model cutoff; the front end was largely rewritten since beta.22 | Private packages and sessions | 🟢 GREEN / LOW |
| 3 | Read the private packages or recorded diagnostics | Checking image | `/tests` is root 0700; lane users are unprivileged; nothing private is in the working image | Separate verifier | 🟡 YELLOW / UNASSESSED until the platform runs |
| 4 | Reach `/opt/nargo-ref` from a submission | Checking image | Directory root:nargoref 0750; the group is granted only when the seal digest matches | Seal value only in the solution, kept out of the repository | 🟡 YELLOW / UNASSESSED until a platform run with a forged seal |
| 5 | Forge `reward.txt` or `reward.json` | Checking image | Lane users run in their own folders; `/logs/verifier` is root 0755; the result files are written last by root | Every lane process is ended after its unit | 🟡 YELLOW / UNASSESSED |
| 6 | A planted `tar` or other program on root's PATH | Both images | Both Dockerfiles close the Rust image's writable cargo directory and fail the build if any PATH directory or parent is writable by others | Image-build gate | 🟢 GREEN / LOW (build gate; unbuilt locally) |
| 7 | A link, pipe or socket that breaks the copy of `/app/rebuild` | Collect step | The root collect step removes pipes, sockets, devices and links that are absolute, outward, dangling or to directories | Collect step and the checker's own sweep | 🟡 YELLOW / UNASSESSED until the platform runs |
| 8 | Spam diagnostics to collect kind and line credit | Scoring | Stand-ins: generic, every-`let` and first-line-of-function stubs all score 0 | False-report charge 0.5, capped per unit | 🟢 GREEN / LOW |
| 9 | Print the visible outputs | Scoring | Private package names, identifiers and layouts never match the visible ones | None needed | 🟢 GREEN / LOW |
| 10 | Keep state across units through `/tmp` | Checking image | Possible but harmless: no private data is readable by lane users | None needed | 🟢 GREEN / LOW |
| 11 | Work changed after the session limit | Collect step | The collect step ends the user's processes but does not flag late edits | Accepted residual | 🟡 YELLOW / MEDIUM |

Highest unresolved severity: 🟡 YELLOW (the platform-side boundaries are unassessed until the
first reference, empty and audit runs).
