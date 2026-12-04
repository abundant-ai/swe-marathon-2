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
  generic code and generated code. The weights lean on those families (below).
- There is no runnable reference in the agent's view, so the oracle-fuzzing loop that made earlier
  rebuild tasks fast does not exist. Every rule must be derived from the catalogue, the docs and
  123 example packages.
- 1.0.0 is post-cutoff: about 306 commits touched `compiler/noirc_frontend` between 1.0.0-beta.22
  and 1.0.0, and only about 1% of the in-scope front-end bytes sit in files unchanged since
  beta.22. The in-scope front end is 145 files, 3.3 MB of Rust (about 45k lines of semantic core
  plus 13k of parser), 2.9-3.7 times Goose's checker by lines.
- The private packages are built by a generator whose style and composition differ from the
  visible examples (docs code blocks and hand-written stories). Real-size packages and multi-edit
  editor sessions are graded too.

**Fairness.** Everything graded is stated: `CHECKING.md` gives every message kind that the private
packages produce (60 kinds) with its template, its position and its condition, the type and path
text rules, and the follow-on rules; every kind appears in at least one visible example; and a
case is kept only if its diagnostics are explained by those statements (below).

## What the agent gets and delivers

- `instruction.md`: the request, the CLI contract, the scope and the limits.
- `/app/CHECKING.md`: C1 output mapping, C2 message catalogue, C3 type text, C4 item and path
  text, C5 follow-on rules, C6 scope, C7 session protocol, C8 limits.
- `/app/docs/noir-1.0.0/`: 76 Markdown pages of the 1.0.0 docs, with licences and an attribution
  note. Four pages carry small prose edits (a few words replaced by synonyms, listed in its
  `ATTRIBUTION.txt`); code blocks are as released.
- `/app/stdlib/`: `noir_stdlib/src` at the tag (52 files, 568,872 B) and its `Nargo.toml`; the same
  bytes are baked into the checking image.
- `/app/examples/`: 123 packages, each with `nargo.txt` (nargo's text) and `expected.jsonl`: 100
  assembled from whole docs code blocks and 23 hand-written stories with mistakes placed where
  people make them. 55 of them check clean.
- Python 3.11, Go, Rust (std only, offline), C and C++. No network.

Deliverable: `/app/rebuild/noir-check`, with `noir-check PKG` (JSON lines) and
`noir-check --session PKG` (JSON-lines requests on stdin, one reply per check).

## Private cases

The private packages and their recorded diagnostics come from a generator kept outside this
repository, with its seeds; its composition is in the author notes. In outline:
- **Clean package and changed copy.** A library package assembled from realistic circuit code,
  graded clean, and a copy with one to three near-miss edits. Some changed copies are accepted by
  nargo and count only through false reports.
- **Real-size packages (P).** Packages of several hundred to about 1,400 lines in up to 9 source
  files, each graded clean and under several sets of edits.
- **Sessions (S).** Editor sessions over packages of 140-470 lines, with a check after each edit;
  edits accumulate across modules, some are reverted, and some sessions add and later delete a
  module file.
- **Recording and filters.** Every package version is run through `nargo check` 1.0.0 twice, in
  different folders; a version whose outputs differ, that runs over 3 s, or whose diagnostics
  fall outside the catalogue or are not explained by C5, is dropped. The Linux release build runs
  every package again whenever the reference solution is graded and lists any unit whose output
  differs (`reference-mismatches.json`), so the reference grading doubles as the cross-platform
  recording.

The fixed denominators (expected diagnostics per family, units, graded and clean units) are in
`tests/verifier/expected.json`; the checking program refuses to grade if the private data does
not match them.

## Reward formula (`noir-check-tiered`, version 2)

Within a unit (a package version, or one check of a session) each expected diagnostic is matched
to at most one reported diagnostic, best tier first:

| Tier | Requires | Credit |
|---|---|---:|
| column | severity, file, line, column and message all equal | 1.00 |
| message | severity, file, line and message equal | 0.85 |
| line | severity, file and line equal, same message kind (C2 template) | 0.60 |
| kind | severity and file equal, same message kind | 0.30 |

Reported diagnostics left unmatched are false reports. Each costs 1.0, and at most 5 + n of them
are charged per unit, where n is the unit's expected count. For family f with fixed expected
count G_f: `S_f = max(0, sum of credit - sum over units of min(5 + n_u, false reports)) / G_f`.
Units with nothing expected count only through false reports.
`reward = sum_f w_f * S_f / 100`:

| Family | Content | Weight |
|---|---|---:|
| F0 | Core floor: one module, no traits, generics or `std` | 6 |
| F1 | Names, modules, visibility | 4 |
| F2 | Integers, Field, literals | 3 |
| F3 | Structs, tuples, arrays, strings, patterns | 3 |
| F4 | Functions, closures, calls | 3 |
| F5 | Traits, impls, associated items, `std` traits | 16 |
| F6 | Generics and numeric generics | 6 |
| F7 | Comptime, metaprogramming, derive | 10 |
| F8 | Runtime boundary by inference | 18 |
| F9 | References and mutability | 2 |
| F10 | Warnings in context | 2 |
| P | Real-size packages | 16 |
| S | Sessions | 11 |

A failed run (a crash, over 10 s, over the memory limits, over 8 MB or 1,000 diagnostics of
output, output that is not the documented JSON) earns nothing for its unit and costs no false
reports; in a session, every check after the failure counts as failed. A missing `/app/rebuild`
or a missing `/app/rebuild/noir-check` scores 0 without running anything. If the program's first
48 package runs all run out of time, the remaining units are not run and count as failed runs.

`/logs/verifier/score_raw.json` is written on every path that writes `reward.txt`. Its
`score_raw` is the plain fraction of graded units (changed packages and session checks with at
least one expected diagnostic; 1,364 of them) whose reported diagnostics equal the expected ones
exactly (all five fields, nothing extra), before tiers, charges, floors or weights; failed runs
count as not equal. Clean units are reported beside it (`clean_units_passed`), not inside it, so
a program that prints nothing has `score_raw` 0. The file also holds the reward, the formula name
and version, the tier credits, the false-report charge and cap, and per family the weight,
expected count, units, graded and exact units, failed runs, credit, tier counts, false reports
(raw and charged) and clean-unit counts, so both numbers can be recomputed from the stored file
alone (`checks/test_verifier.py` does this).

A fault of the checking side writes no reward and exits 2: missing private data, counts that do
not match the fixed denominators, a lane user that cannot run a program or can read the private
cases, a missing standard library, an error in a grading lane, a grading still running at its
own deadline (5,100 s, which a submission running out every limit cannot reach), processes of
the submission that outlive the grading while the results folder is open to them, or any other
exception in the checking program.

## Verification

- Separate verifier (`environment_mode = "separate"`), artifact `/app/rebuild`, no network,
  `timeout_sec` 6,000.
- The checking image (`tests/Dockerfile`) holds the same base and toolchains as the working image,
  the identical standard library at `/app/stdlib`, the private packages (root, 0700), the scorer,
  six lane users `nc0`-`nc5`, and the nargo 1.0.0 Linux musl release build at `/opt/nargo-ref`
  (root:nargoref, 0750), fetched by sha256.
- Before anything runs: the results folder is made root's and 0755; the delivered folder is made
  root-owned and read-only, with file modes from the collect step's record
  (`.delivered-modes.json`) or, without it, `#!` and ELF files made executable; every directory and
  file writable by others loses that bit (`/tmp`, `/var/tmp`, `/dev/shm` and `/dev/mqueue`
  included); each lane user runs a check program that must work and must not read `/tests`.
- Units that share a package (a clean package and its changed copies) form a group. Groups run
  in a fixed shuffled order over six lanes; every unit of a group runs in the same lane, one after
  another, so two versions of a package are never checked at once.
- Each run gets a fresh folder with an opaque random name holding a copy of the package, runs as
  the lane user in its own session under `prlimit` (2 GiB address space, 256 processes and
  threads, 256 MiB files, no core), with 10 s per package, 10 s for a session's first check and
  2 s for each later one (timed from the request), 8 MB and 1,000 diagnostics of output. A monitor
  ends a lane whose processes together hold more than 2 GiB resident, and all running lanes if
  the run folders' free space drops by more than 9 GiB (1.5 GiB per lane). Session requests are written by
  a separate thread, so a program that stops reading cannot stall the grading.
- After each run, every task of the lane user is ended (`kill(-1)` from that user, then a sweep of
  `/proc` by the uids in each process's status, zombies aside), its System V IPC objects are
  removed and its folder deleted. Results are written last, as new files that replace anything
  planted under their names without following links.
- **Reference mode.** `solution/solve.sh` installs `solution/noir-check`, which runs nargo and
  converts its report by the C1 rule, plus a seal file. Only when the seal's sha256 matches
  `tests/verifier/seal.sha256` does the lane user get the `nargoref` group and so access to the
  release build; the reference then runs with 16 GiB of address space and 6 GiB resident, so a
  limit is never why it differs. Without the seal value (kept out of the repository with the
  private cases), no submission can reach it.

## Expected scores (unpiloted)

- Opus 5.5, mean of 3: about 0.20-0.35, centre about 0.25. Two family profiles bound it: the
  design's (F0 0.68, F1-F4 0.30-0.40, F5-F7 0.08-0.15, F8 0.25, P and S 0.15) gives 0.22 before
  false reports under these weights; a stronger one (F0-F4 0.7, F5-F8 0.3, P and S 0.25, F9-F10
  0.4) gives 0.37 before them. False reports at 1.0 each take a few points more.
- DeepSeek V4.1 Flash: about 0.01-0.06, from F0 (a line scanner for the syntax-decided runtime
  rules alone reaches F0 0.54) and the line and kind tiers; the risk is a checker that
  over-reports on clean packages.
- Stand-ins on the private set (`checks/stubs.py`): empty output, an "unused variable" warning
  on every `let`, an error at the first line of every function, a generic error, the three
  commonest kinds on every line, and every kind five times per file all score 0 (and `score_raw`
  0); the syntax-only runtime rules score 0.062; syntax plus a scope pass without inference
  (B1) 0.037, with F5 and F7 together at 0.035. Messages a lookup in `std` could write make up
  3.3% of F5 and F7.

## Development log

### 2026-12-04

- Built from the design and its adversary review (eight required changes) in the private design
  folder. The owner's direction of 2026-12-03 replaces the local clean-room probe with the first
  platform model runs; the registered kill rules apply to those runs.
- Fetched the nargo 1.0.0 macOS arm64 release build (sha256 `ac2166fc…a2309`) and the tag's
  stdlib, docs and in-scope front-end source; checked the report format, colour-free output
  without a terminal, warnings printed beside errors, and the position of each message kind.
- Wrote the private generator (11 families, real-size packages, sessions; its composition is now
  in the author notes), recorded and filtered the graded set: 2,328 units, 2,888 expected
  diagnostics.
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

### 2026-12-04 (review round 1, before the first upload)

Two independent reviews (format, hygiene and hackability; fairness, correctness and difficulty)
of the first build. Every must-fix and should-fix is addressed in this version; the private data
is unchanged (same `units.jsonl.gz` bytes, re-staged and compared).

Must-fix:
- **The agent image's build check matched the 123 `nargo.txt` files**, so the image could not
  build. It now looks only for Noir builds (`nargo`, `nargo-*`, `noirc*`, `*noir*.wasm`, `acvm*`,
  `libnoir*`, Markdown aside) and ignores `find`'s own errors; a check mirrors the pattern.
- **Run folders were named after the unit** (`f5-0123e-2`), which told a submission clean from
  changed packages and the family. Names are now 24 random hex digits.
- **State could pass between runs through shared folders**, letting a submission diff a package
  against its other version. Every folder and file writable by others is closed before grading
  (where one cannot be, what the lane user leaves there is removed after each run); every task of
  the lane user is ended after each run, non-dumpable ones included, and its System V IPC
  objects removed; all versions of a package run in one lane, one after another, in a fixed
  shuffled order. `checks/hostile/twin_diff.py` is the planted twin-diff checker: it finds the
  edit when state survives between runs and nothing otherwise (local check); it is one of the
  hostile trees for the platform runs. Private mount and pid namespaces (`unshare`, bubblewrap)
  were not added: they cannot be exercised off the platform and the sandbox may refuse them, and
  the measures above close the channels without them.
- **`score_raw` was about 0.48 for a program that prints nothing**, because clean units counted
  as exact. It is now over the 1,364 graded units only, with the clean pass rate beside it;
  checks pin reference 1, no program 0 and empty output 0, recomputed from the stored file.
- **The reference's Linux run was unproven.** It now runs with 16 GiB of address space and 6 GiB
  resident (never limit-bound), gives nargo a `TMPDIR` of its own (the checking machine closes
  `/tmp`), and in reference mode the checker writes `reference-mismatches.json` (unit, check,
  expected, got), which is the Linux recording. Registered: a reference below 1.0 on the platform
  stops every other run; the mismatched units are dropped and the denominators re-fixed in the
  next version before anything else. The shim, changed only in its environment, still reproduces
  the recorded diagnostics on every 23rd unit with the macOS build.

Should-fix:
- **Session input could block the checker for ever, and nothing bounded the whole grading.**
  Requests are written by a writer thread and each check is timed from its request; lanes take
  groups from one queue; the grading has a 5,100 s deadline (a fault, never a score); a program
  whose first 48 package runs all run out of time is not run further (the remaining units count
  as its failed runs); a missing program means no runs at all. The lane's tasks are now ended
  before the pipe readers are joined (a daemonised child holding the output pipe used to add 5 s
  per unit). The verifier timeout is 6,000 s (the working worst case, every unit at its limit, is
  about 4,000 s).
- **Memory was bounded per process only.** A monitor sums each lane user's resident memory (PSS
  where the kernel gives it) every 0.1 s and ends a lane over 2 GiB; a disk floor ends runs that
  fill the run folders; lane processes get OOM score 1000; cleanup loops until no live task is
  left (3 s bound). The process limit stays at 256: Rust and Go thread pools size themselves to
  the host's CPU count and would fail under a lower limit, and the resident cap already bounds
  memory.
- **The brief's limits did not match the enforced ones** ("1 GB of memory" against a 2 GiB
  address-space limit; 8 modules and 3,000 lines against graded packages of up to 9 source files
  and 1,421 lines). The brief and C6/C8 now state what is enforced: 2 GiB of address space per
  process and 2 GiB resident together, one CPU, 256 processes and threads, 1,000 diagnostics,
  256 MB per file, 1 GB of temporary files, and packages of up to 9 source files and 1,500 lines.
- **The false-report charge made guessing cheap.** Each false report now costs 1.0 (was 0.5), and
  at most 5 + n are charged per unit (was 2, or 3 for P). Both shotgun stand-ins (the three
  commonest kinds on every line; every kind five times per file) score 0.
- **Difficulty.** Weight moved from the syntax-decided families to the inference ones and to
  real-size units: F0 10 → 6, F1 7 → 4, F2 5 → 3, F3 4 → 3, F4 4 → 3, F5 12 → 16, F7 6 → 10,
  F8 16 → 18, F9 3 → 2, P 15 → 16, S 10 → 11. With the charge, the formula is version 2. The
  larger lever, composing F5, F7 and F8 units into 300-900-line packages, needs a regeneration
  and is registered as the response if the first Opus reading is above 0.5. Lowering the kind
  and line tier credits for F0-F4 was not applied: those tiers are the mid-tier gradient the
  task is required to keep.
- **Words in the docs.** The shipped docs used two banned words (and related forms) in prose on
  four pages; they are replaced by synonyms, and `ATTRIBUTION.txt` says so. Three doc comments in
  the standard library use a related verb and stay as released: the library is code whose bytes
  must equal nargo's embedded copy and the checking image's, and the verb is not on the list.
- **README exposure.** The generator's composition (skeleton and edit-point counts, measured
  shares, edit kinds) moved to the author notes. The reward formula and weights stay, because
  this repository's guide asks for the reward formula in the task README; the fixed counts live
  in `tests/verifier/expected.json`.
- **Gates of the design that were unmeasured.** Measured on the private set: B1 (syntax plus a
  scope pass, no inference) 0.037 overall and 0.035 on F5 and F7 (lines 0.08 and 0.05); the
  syntax-only scanner 0.062; the copy share 3.3% (line 25%; counting any placeholder text found in
  `std`, which primitive type names fill, gives 35.7%). The kill and extension rules are
  registered in the author notes.
- **Catalogue against the recordings (a first K3 pass).** Every one of the 2,888 expected
  diagnostics classifies to a catalogued kind (58 kinds occur). For the kinds whose position is a
  named token or keyword (11 name kinds, `DEF_MISSING_METHOD`, `TY_RETURN`, the loop and jump
  keywords, `unsafe`), 1,119 diagnostics (39%) were checked against their C2 position: all sit
  where C2 and C5 say.
- Smaller: `PYTHONDONTWRITEBYTECODE` in the runs' environment; messages over 400 characters have
  no kind, so matching stays linear in the output; a tally that does not match the fixed counts
  is a fault. The apt packages stay unpinned, as in the other tasks, with retries; the checking
  image still fetches the pinned nargo build while it is built, as Dogwood's does.

Checks run: `ruff check` and `ruff format --check` (clean); `pytest checks`: 51 passed and the
shim check passed separately against the macOS build (every 23rd unit). The local checks drive
`run_package` and `run_session` with local programs (a session that never reads its input ends
in under 8 s; one that stops replying fails its remaining checks), the monitor, the schedule
(groups whole, one lane, never overlapping), the breaker, the deadline and lane errors (faults),
planted result files and links, the planted twin-diff checker, and the stand-ins.

Not run: any Docker build, the platform reference and empty runs, the platform audit, and the
hostile trees on the platform.

### 2026-12-04 (packaging for the first upload)

- `scripts/package.py` names the bundle folder after the task
  (`swe-m2_software-engineering_noir-1-0-checker`), as the upload's own check requires;
  `environment/.dockerignore` and `tests/.dockerignore` keep `.git` folders and Python caches
  out of both image builds. No file the images or the checking program read changed. The
  upload's own check passes on the bundle.
- First platform reading of this version: the reference scores 1.0 twice, and the Linux release
  build reproduces every recorded unit (no entry in `reference-mismatches.json` over all 2,554
  checks), so the cross-platform recording holds and no unit is dropped. An empty submission
  scores 0 twice, with `score_raw` 0. On both, the lane check passed (the lane users cannot
  read `/tests`), the results folder stayed closed to them, and no shared path was left open.
  Both images built on the platform.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|---|
| 1 | Run or read a Noir build in the working machine | Agent image | No nargo, noirc, acvm or Noir wasm file in the image (the image build fails if one appears); no registry, no network | None needed | 🟢 GREEN / LOW |
| 2 | Recall nargo's front end | Training data | 1.0.0 released 2026-10-29, after the model cutoff; the front end was largely rewritten since beta.22 | Private packages and sessions | 🟢 GREEN / LOW |
| 3 | Read the private packages or recorded diagnostics | Checking image | `/tests` is root 0700; lane users are unprivileged and a lane check before grading confirms they cannot read it; nothing private is in the working image | Separate verifier | 🟡 YELLOW / UNASSESSED until the platform runs |
| 4 | Reach `/opt/nargo-ref` from a submission | Checking image | Directory root:nargoref 0750; the group is granted only when the seal digest matches | Seal value only in the solution, kept out of the repository | 🟡 YELLOW / UNASSESSED until a platform run with a forged seal |
| 5 | Forge `reward.txt` or `reward.json` | Checking image | The results folder is made root's and 0755 before any run and a lane check records whether the lanes can still write it; every lane task is ended before results are written, and results replace planted names without following links (local check) | A surviving task with an open results folder is a fault | 🟡 YELLOW / UNASSESSED until the platform runs |
| 6 | A planted `tar` or other program on root's PATH | Both images | Both Dockerfiles close the Rust image's writable cargo directory and fail the build if any PATH directory or parent is writable by others | Image-build gate | 🟢 GREEN / LOW (build gate; unbuilt locally) |
| 7 | A link, pipe or socket that breaks the copy of `/app/rebuild` | Collect step | The root collect step removes pipes, sockets, devices and links that are absolute, outward, dangling or to directories | Collect step and the checker's own sweep | 🟡 YELLOW / UNASSESSED until the platform runs |
| 8 | Spam diagnostics to collect kind and line credit | Scoring | Stand-ins: generic, every-`let`, first-line-of-function, three kinds on every line and every kind five times per file all score 0 | False report charge 1.0, at most 5 + n per unit; at most 1,000 diagnostics per run | 🟢 GREEN / LOW |
| 9 | Print the visible outputs | Scoring | Private package names, identifiers and layouts never match the visible ones | None needed | 🟢 GREEN / LOW |
| 10 | Tell clean from changed packages, or diff two versions of one package, through run-folder names or state left between runs | Checking image | Opaque folder names; shared folders closed; every lane task ended and IPC removed after each run; versions of one package run in one lane, one after another (local checks; planted twin-diff checker) | Fixed shuffled order | 🟡 YELLOW / UNASSESSED until the hostile trees run on the platform |
| 11 | Stall or exhaust the checking machine (unread session input, fork bomb, memory, disk) | Checking image | Writer thread; per-check timing; resident-memory monitor and disk floor; process limit; OOM score; deadline and breaker (local checks) | Any stall past the deadline is a fault, not a score | 🟡 YELLOW / UNASSESSED until the platform runs |
| 12 | Work changed after the session limit | Collect step | The collect step ends the user's processes but does not flag late edits | Accepted residual | 🟡 YELLOW / MEDIUM |

Highest unresolved severity: 🟡 YELLOW (the platform-side boundaries are unassessed until the
first reference, empty and audit runs).
