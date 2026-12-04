# noir-1-0-checker

Build a front end for Noir 1.0.0 (released 2026-10-29) that prints exactly the errors and
warnings `nargo check` 1.0.0 prints, for any package in scope, from the language documentation,
the standard library source and a message catalogue. No Noir build of any kind is in the
working machine.

Category: Library Reproduction (`tasks/static/library_build`). Single step. CPU only.

**Status: closed (measured out of reach).** Version 2 is the last published version and gets no further runs;
version 3 on this branch is kept as a record and is not uploaded. The reasons are at the end of the Development log.

## Design rationale

**The paid deliverable.** A zero-knowledge security vendor sells a static analyser for Noir
circuits (the Circom analogue is Trail of Bits' circomspect). Its first component is its own Noir
front end, written in the vendor's stack: parsing, name resolution, the trait solver, types,
comptime expansion and the runtime of every expression. Every downstream finding depends on that
front end agreeing with the official compiler, so the acceptance test is parity with
`nargo check` 1.0.0 on packages without dependencies. The brief asks for that behaviour only:
output equal to `nargo check` 1.0.0 on in-scope packages. The machine has no Noir build because
the vendor's build hosts are locked down (no network, no third-party compiler builds), which is
an ordinary supply-chain rule. The weakest axis, said plainly: nobody has publicly paid for a
second Noir front end yet; the framing rests on the analogues (circomspect, cairo-vm-go next to
the Rust Cairo VM, Lampe).

**The reference solution is the official release wrapped behind the interface.**
`solution/noir-check` runs the nargo 1.0.0 release build (kept only in the checking image) and
converts its report by the C1 rule. It is the oracle that shows the contract is satisfiable and
the recordings are reproducible on Linux; it is not a second implementation, and nothing in the
grading claims the agent's checker is independent of anything. The delivery contract is
behaviour alone.

**Why it is hard in the right way.**
- Almost all of the reward is exact decisions of one tightly coupled checker on near-miss input:
  traits and associated items, numeric generics, comptime expansion and derives, and the
  constrained/unconstrained runtime of each expression. In this version the runtime family
  (F8) is built so that placing its diagnostics needs inference: calls through function values
  held in bindings, generic struct fields and arrays typed `unconstrained fn(...)`; method calls
  whose target depends on the receiver's inferred type (same-named inherent methods with
  different runtimes, trait methods declared unconstrained); vectors, functions and references
  crossing the boundary behind aliases, struct fields and generic instantiation; `&mut` inside
  tuples and structs; one function name defined in two modules with different runtimes. A
  lexical runtime scan reads 0 on F8 (it read 1.0 on the first version's F8). The comptime
  family (F7) is built from attribute and derive generators that loop and branch over
  `fields_as_written()` (field counts that become array lengths, field widths that pick return
  types, field types that make a generated call fail), generated items that call generated
  items, and globals computed by comptime loops; the lexically decidable comptime rules carry
  none of F7's expected diagnostics in this version.
- There is no runnable reference in the agent's view, so the oracle-fuzzing loop that made earlier
  rebuild tasks fast does not exist. Every rule must be derived from the catalogue, the docs and
  148 example packages plus one session transcript.
- 1.0.0 is post-cutoff: 306 of the 976 commits between 1.0.0-beta.22 and 1.0.0 touch
  `compiler/noirc_frontend`, and about 1% of the in-scope front-end bytes sit in files whose
  bytes are unchanged since beta.22. That is a count of files touched, not of code changed: the
  line-level diff (`git diff --shortstat`) and the share of the catalogue's templates already
  present at beta.22 were not measured (no beta.22 source is on the authoring machine), so recall
  of beta.22's front end is rated YELLOW, not GREEN (hackability row 2). The in-scope front end
  is 145 files, 3.3 MB of Rust (about 45k lines of semantic core plus 13k of parser), 2.9-3.7
  times Goose's checker by lines.
- The private packages are built by a generator whose style and composition differ from the
  visible examples (docs code blocks and hand-written stories). Real-size packages and
  editing sessions of 15-30 checks are graded too.

**Novelty.** Rebuilding a checker so that its diagnostics match a reference is a known shape. The
closest comparisons, and what differs:

- **flow-type-checker-rebuild** (swe-marathon-2 PR #28, ours): a checker matched to a post-cutoff
  release's errors with no runnable reference in the agent's view (true since Flow's fourth
  version). Flow grades error codes
  at primary locations per project pair; here every diagnostic's message text is graded, so the
  printed types (C3: closure environments, `unconstrained fn` types, numeric generics, settled
  and unsettled `_`) and item and constraint text (C4: associated-type and associated-constant
  bindings) must be produced exactly. Flow has no runtime discipline, no comptime and no
  editor sessions.
- **roc-01-type-checker** (swe-marathon-2 PR #31, ours): diagnostics of a post-cutoff ML-family
  checker, with printed types, effect inference and a metered reference. Here there is no
  reference at any budget; the runtime discipline (constrained or unconstrained, followed
  through function values, dispatch and generic instantiation) is the nearest analogue of Roc's
  effect inference, and comptime code that generates the code being checked (attribute and
  derive generators that loop over fields), with diagnostics located in the generator, has no
  analogue there.
- **googlesql-2026-static-analyzer** (swe-marathon-2 PR #48, ours): a resolver for a query
  language matched to a post-cutoff release, no reference in view (call budget zero), with
  notebook sessions. It grades output columns and types of valid statements and the first
  error of invalid ones; here every diagnostic of a package is graded, warnings included, and
  the language is a general-purpose one with traits, generics and macros.
- **goose-compiler-rebuild** (`check`/`rejected` families): accept/reject and printed output of
  an invented language's compiler, with an execute-only reference in view. Here nothing can be
  run, and the checker's reports (positions, messages, follow-on rules) are the whole output.
- **carve-html-renderer-from-spec-only** (ours): a spec-only rebuild with no reference in view;
  a renderer, not a checker.
- **SWE-Marathon v1 `rust-java-lsp`**: a Java language server in Rust graded by parity with
  JDT-LS. Java is decades old and fully in every corpus, diagnostics are one part of many
  protocol answers, and the reference is runnable.
- What this task adds to the cluster: inference of each call's runtime, comptime and derive
  expansion with generator-located diagnostics, module moves in editor sessions
  (`src/name.nr` to `src/name/mod.nr` with `mod name;` kept), binary entry-point rules, and
  full message text with printed types. Having no reference in view is shared with Flow and
  GoogleSQL, and editor (notebook) sessions are shared with GoogleSQL. The failures will
  correlate with Flow's, Roc's, GoogleSQL's and Goose's checker families, which is why the
  correlation rule (K-corr) is registered; this task counts as its own only if its first
  readings show a failure profile the others do not (for example F7 and F8 well below F0-F4).

**Fairness.** Everything graded is stated: `CHECKING.md` gives every message kind that the private
packages produce (all 64 catalogued kinds occur) with its template, its position and its
condition, the type and path text rules, the follow-on rules, the session protocol and the run
conditions; every kind that occurs has at least two visible witnesses; and a case is kept only if
its diagnostics are explained by those statements (below).

## What the agent gets and delivers

- `instruction.md`: the request, the CLI contract, the scope, how the checker is run and the
  limits.
- `/app/CHECKING.md`: C1 output mapping, C2 message catalogue, C3 type text, C4 item and path
  text, C5 follow-on rules, C6 scope, C7 session protocol, C8 run conditions and limits.
- `/app/docs/noir-1.0.0/`: 75 Markdown pages of the 1.0.0 docs, with licences and an attribution
  note. Four pages carry small prose edits (a few words replaced by synonyms, listed in its
  `ATTRIBUTION.txt`); code blocks are as released.
- `/app/stdlib/`: `noir_stdlib/src` at the tag (52 files, 568,872 B) and its `Nargo.toml`; the same
  bytes are baked into the checking image (a check compares them).
- `/app/examples/`: 149 entries under neutral names (`ex-001` ... `ex-149`): 148 packages, each
  with `nargo.txt` (nargo's text) and `expected.jsonl`, and one editor session (`session.jsonl`
  requests, `replies.jsonl` replies) that sets, checks, deletes and moves a module to
  `mod.nr`. The packages are 100 assembled from whole docs code blocks and 48 hand-written
  stories with mistakes placed where people make them; 55 check clean. `ex-149` shows the
  array-length rule of C3 next to its matching-length counterpart.
- Python 3.11, Go, Rust (std only, offline), C and C++. No network.

Deliverable: `/app/rebuild/noir-check`, with `noir-check PKG` (JSON lines) and
`noir-check --session PKG` (JSON-lines requests on stdin, one reply per check).

## Private cases

The private packages and their recorded diagnostics come from a generator kept outside this
repository, with its seeds; its composition is in the author notes. In outline:
- **Clean package and changed copy.** A package (library, or binary with an entry point in
  about three in ten packages of the name, function, structure, runtime and warning families)
  assembled from realistic circuit code, graded clean, and a copy with one to three near-miss
  edits. About a quarter of the modules live in `src/name/mod.nr`. 12 changed copies are
  accepted by nargo and count only through false reports.
- **Real-size packages (P).** 13 packages of 445-1,497 lines in 5-9 source files (3 of them
  binaries), each graded clean and under six sets of 3-5 edits drawn from the inference,
  comptime, trait and generic families. The largest sits at the stated bound: 1,497 lines in 8
  files, every version within 1,500, with expected diagnostics in the last tenth of its largest
  file.
- **Kinds every catalogue entry reaches.** 17 pairs with one edit each cover the six catalogue
  kinds the generated pairs never kept: a `loop` in a constrained function (with the `break`
  inside it), `+` on two `bool` values, `pub` on the return type of a function other than the
  entry point, a comptime-only type and `quote` in a function that is not `comptime`, and a
  runtime value read inside a `comptime` block.
- **Sessions (S).** 24 editor sessions over packages of 216-516 lines with 15-30 checks each
  (540 checks); edits accumulate across modules, some are reverted, modules are added, moved
  between `src/name.nr` and `src/name/mod.nr` with `mod name;` kept (73 moves), edited in the
  move, and removed; 6 sessions are on binary packages.
- **Recording and filters.** Every package version is run through `nargo check` 1.0.0 twice, in
  different folders; a version whose outputs differ, that runs over 3 s, or whose diagnostics
  fall outside the catalogue or are not explained by C5, is dropped. The Linux release build runs
  every package again whenever the reference solution is graded and lists any unit whose output
  differs (`reference-mismatches.json`), so the reference grading doubles as the cross-platform
  recording. Every unit was also replayed through `solution/noir-check` against the local macOS
  release build and reproduced exactly.
- **Disjointness.** No private package (and no text a session sets) shares four consecutive
  non-trivial lines with an example or a docs code block (0 of 2,369 units; a check).

The fixed denominators (expected weight per family, all expected diagnostics, units, graded and
clean units) are in `tests/verifier/expected.json`; the checking program refuses to grade if the
private data does not match them.

## Reward formula (`noir-check-tiered`, version 4)

Within a unit (a package version, or one check of a session) each expected diagnostic is paired
with at most one reported diagnostic, at one of these tiers:

| Tier | Requires | Credit |
|---|---|---:|
| column | severity, file, line, column and message all equal | 1.0 |
| message | severity, file, line and message equal | 0.5 |
| line | severity, file and line equal, same message kind (C2 template) | 0.3 |
| kind | severity and file equal, same message kind, line within 2 | 0.1 |

A reported diagnostic left unpaired is a false report. If its best tier against the expected
diagnostics of the unit that it does not equal exactly (all five fields) is t, it costs
1 - credit(t) (a second report of a matched diagnostic with a wrong column costs 0.5); otherwise
it costs 1.0, so an exact copy of an expected diagnostic beyond the number of times it is
expected costs 1.0 unless it is also near another expected diagnostic. Every report near an expected diagnostic of its severity
and file is classified by kind (the template test runs in linear time, so there is no budget),
and the reports are put in a fixed order before the pairing, which is an optimal assignment:
the one that makes the credit less the charges largest, ties going to the better tier. So the
result never depends on the order of the reports, and adding the exact report of an expected
diagnostic that is reported exactly fewer times than it is expected never lowers the net credit
(a randomised check, a reordering check and a recorded case check this). A failed run of a unit with nothing expected (a clean package or a clean session
check) costs one false report. Per unit, the largest 5 + n charges are counted, where n is the
unit's expected count.

In a session, a diagnostic expected at k of its checks (same five fields) carries weight 1/k at
each, so each distinct diagnostic of a session counts once in the family's expected weight;
false reports are charged at every check.

For family f with fixed expected weight G_f:
`S_f = max(0, sum of weighted credit - sum of counted charges) / G_f`, and
`reward = sum_f w_f * S_f / 100`:

| Family | Content | Weight |
|---|---|---:|
| F0 | Core floor: one module, no traits, generics or `std` | 6 |
| F1 | Names, modules, visibility | 4 |
| F2 | Integers, Field, literals | 3 |
| F3 | Structs, tuples, arrays, strings, patterns | 3 |
| F4 | Functions, closures, calls, entry points | 3 |
| F5 | Traits, impls, associated items, `std` traits | 16 |
| F6 | Generics and numeric generics | 6 |
| F7 | Comptime, metaprogramming, derive | 10 |
| F8 | Runtime boundary by inference | 18 |
| F9 | References and mutability | 2 |
| F10 | Warnings in context | 2 |
| P | Real-size packages | 16 |
| S | Sessions | 11 |

A failed run (over 10 s, over the memory limits, over 1 GiB or 100,000 entries written beyond
the package as given, ended by SIGXFSZ for a file past 256 MiB, over 8 MB or 1,000 diagnostics
of output with blank lines not counted, a line or column below 1, a message over 4,096 bytes,
output that is not the documented strict JSON) earns nothing for its unit. How the program ends
is otherwise not used: output printed before a crash or a signal is read like any other. In a
session, a late, missing or malformed reply fails that check alone; the program is started
again on the package with the earlier requests replayed, at most twice per session, and the
first check each started process answers has 10 s (the session's first check, and the first
after each restart), every other 2 s; an oversize reply fails its check without a restart.
Blank lines are skipped before a reply is measured, and the reader stops after the reply to the
last check. If the monitor ends any process of a session for memory or disk, every check of
that session fails. A missing `/app/rebuild/noir-check` scores 0 without running anything.
Every unit is run, however many runs before it ran out of time.

`/logs/verifier/score_raw.json` is written on every path that writes `reward.txt`. Its
`score_raw` is the plain fraction of all checks (changed packages, clean packages and session
checks; 2,885) whose reported diagnostics equal the expected ones exactly (all five fields,
nothing extra; nothing at all for a clean one), before tiers, charges, floors or weights; failed
runs count as not equal, so a missing program reads 0 (a program that prints nothing passes the
1,215 clean checks and reads 0.42). Beside it: `score_raw_graded` (exact over the 1,670 checks
with something expected) and `score_raw_diagnostics` (exactly reported over all 4,491 expected
diagnostic occurrences). The file also holds the reward, the formula name and version, the tier
credits, the false-report rule and cap, and per family the weight, expected weight, units,
graded and exact units, failed runs, credit, charge, tier counts, false reports (raw and
counted) and clean-unit counts, so the reward and every raw score can be recomputed from the
stored file alone (`checks/test_verifier.py` does this).

A fault of the checking side writes no reward and exits 2: missing private data, counts that do
not match the fixed denominators, a missing or unreadable collect record, a delivered folder
whose files, sizes, links or total differ from that record (a failed or partial copy), a lane
user that cannot run a program, can read the private cases or is in the reference's group, a
missing standard library, the run folders' disk falling below its floor during a run, a failed
run of the reference (any failure other than a content difference), an error in a grading lane,
a grading still running at its own deadline (7,200 s), processes of the submission that outlive
the grading while the results folder is open to them, or any other exception in the checking
program.

## Verification

- Separate verifier (`environment_mode = "separate"`), two root-level artifacts:
  `/app/rebuild` and `/var/lib/noircheck-collect` (the collect step's record), no network,
  `timeout_sec` 8,400.
- **Collect step** (`environment/hooks/collect`, root, after the work ends): ends every process
  of `dev` (by the uids in `/proc/PID/status`, and `kill(-1)` as `dev`, until none is left);
  turns absolute links to places inside `/app/rebuild` into the same relative links and keeps
  relative links inside it (to files or directories); removes links that lead out or nowhere
  (or loop), and pipes, sockets and devices; trims Cargo intermediates if the folder is over
  1 GiB; and writes `manifest.json` (every regular file with size and mode, every folder and
  the folder itself with its mode, every link with its target, total bytes) into the root-only
  folder `/var/lib/noircheck-collect` (created 0700
  in the working image, out of the agent user's reach), without following links.
- The checking image (`tests/Dockerfile`, `linux/amd64`) holds the same base and toolchains as
  the working image, the identical standard library at `/app/stdlib`, the private packages
  (root, 0700), the scorer, six lane users `nc0`-`nc5`, and the nargo 1.0.0 Linux musl release
  build at `/opt/nargo-ref` (root:nargoref, 0750), fetched while the image is built with retries
  and checked with `sha256sum -c`; the build also requires `nargo --version` to name the
  release commit `275d3ab1`. Part of that build's readable source (the whole front end, which
  produces the graded diagnostics, the report printer and the `check` command, byte for byte at
  the commit, with the licences) is in `solution/source/noir-1.0.0/`, and
  `solution/source-manifest.txt` names every file of the Rust workspace the release is compiled
  from by git blob id (`scripts/stage_reference_source.py` stages both from a checkout of the
  tag and checks every copied file against its blob id).
- Before anything runs: the collect record must be present and the copied folder must match it
  (else a fault); the delivered folder is settled by the same link rule and made root-owned,
  each file and folder (and the folder itself) getting, for everyone, the read and execute
  permission its owner had in the record, without write, set-id or sticky bits (so a copy
  restored with other modes gets the recorded ones back); the results folder is made root's and 0755; every
  directory and file writable by others loses that bit (`/tmp`, `/var/tmp`, `/dev/shm` and
  `/dev/mqueue` included); no lane user may be in `nargoref`; each lane user runs a check
  program that must work and must not read `/tests`.
- Units run in version passes: first every clean package and every session, then every first
  changed version, then the second, and so on, each pass over six lanes in a fixed shuffled
  order, and each pass ending only when every lane is idle and every task of every lane user
  has ended. So no version of a package is alive while another version of it runs.
- Each run gets a fresh folder with an opaque random name holding a copy of the package, runs as
  the lane user in its own session under `prlimit` (2 GiB address space, 256 processes and
  threads, 256 MiB files, no core), with 10 s per package, 10 s for a session's first check and
  2 s for each later one (timed from the check request; the first check after a restart has
  10 s again), 8 MB and 1,000 diagnostics per package and per reply (blank lines not counted). The environment holds only `PATH`, `HOME`, `TMPDIR`, `LANG`, `LC_ALL` and
  `TZ`; standard error is discarded. A package run is ended as soon as its output passes 8 MB. A
  monitor ends a run whose processes together hold more than 2 GiB resident or that has added
  more than 1 GiB or 100,000 entries to its folder beyond the package as given and the empty
  run folders (checked every 0.5 s); if the run folders' disk
  itself falls below its floor, the grading is a fault. Session requests are written by a
  separate thread, so a program that stops reading cannot stall the grading.
- After each run, every task of the lane user is ended (`kill(-1)` from that user, then a sweep of
  `/proc` by the uids in each process's status, zombies aside), its user keyrings are cleared,
  its System V IPC objects are removed and its folder deleted. Each unit is folded into its
  family as soon as it has run; outputs are not kept. Results are written last, as new files
  that replace anything planted under their names without following links.
- **Reference mode.** `solution/solve.sh` installs `solution/noir-check`, which runs nargo and
  converts its report by the C1 rule (and aborts if nargo cannot start or ends with a status
  other than 0 or 1), plus a seal file. Only when the seal file is a regular file of at most
  4,096 bytes whose sha256 matches `tests/verifier/seal.sha256` does the lane user get the
  `nargoref` group and so access to the release build; the reference then runs with 16 GiB of
  address space, 6 GiB resident and five times the time limits, and any failed run of it, or
  any run of it ended by a signal, is a fault (never a recorded mismatch). The grading records the failure reasons and, per shape,
  the count, maximum and 99th percentile of run times in `metrics.json`. Without the seal value
  (kept out of the repository with the private cases), no submission can reach the build.
- The grading deadline (7,200 s) covers a submission at every limit (each package run 10 s plus
  3 s of cleanup, each session at its slowest with both restarts, one barrier per pass) with 20%
  to spare; a check pins that arithmetic against the fixed counts and the verifier timeout.

## Expected scores (unpiloted)

- Opus 5.5, mean of 3: about 0.15-0.30, centre about 0.22. The first version's stand-ins showed
  a lexical scan reading F8 1.0 and a regex stand-in (B2) reading 0.336; on this version both
  read 0 on F5, F7 and F8, and the message and kind tiers keep less of a wrong span (0.5 and
  0.1, against 0.85 and 0.30).
- DeepSeek V4.1 Flash: about 0.01-0.05, from F0 (a line scanner for the syntax-decided runtime
  rules alone reaches F0 0.46) and the line and kind tiers; the risk is a checker that
  over-reports on clean packages.
- Stand-ins on the private set (`checks/stubs.py`): empty output, an "unused variable" warning
  on every `let`, an error at the first line of every function, the three commonest kinds on
  every line, and every kind five times per file all score 0; the syntax-only runtime rules score
  0.030 (F0 0.48, F8 0.009); syntax plus a scope pass without inference (B1) 0.010; the lexical
  runtime scan 0.017 (F8 0); B2 (lexical runtime and comptime rules, a name-keyed return-type
  lookup) 0.034, with F5 and F8 at 0 and F7 0.053. Messages a lookup in `std` could write make
  up 1% of F5 and F7. Uniform simulated checkers: recall 0.15 exact + 0.15 line with 0.15 false
  reports per unit 0.079; 0.30 + 0.20 with 0.30 false 0.088; 0.45 + 0.20 with 0.20 false 0.333;
  0.60 + 0.15 with 0.10 false 0.577.
- Diagnostics located away from the edit that causes them (in another top-level item or
  module): 34.5% of the expected diagnostics counted once each (F7 91%, F8 59%, F5 56%, F1 56%,
  S 38%, P 31%; the core families F0, F2, F3, F6 and F9 place them at the edit), 40.7% weighted
  by the family weights.

## Development log

### 2026-12-04

- Built from the design and its adversary review (eight required changes) in the private design
  folder; the registered kill rules apply to the first platform model runs.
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
  image still fetches the pinned nargo build while it is built, as other tasks' checking images do.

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

### 2026-12-04 (version 2: review round 2 and the first platform audit)

Twenty-one independent reviews of version 1 and the platform audit (13 open findings) were merged
into one list; every item is addressed here. Behaviour changes are in the verifier, the scorer,
the collect step, the private set, the brief and the examples.

Checking program and runner:
- **Hostile output was a fault, not a failed run.** A deeply nested JSON line made the decoder
  raise `RecursionError`, which escaped both readers and stopped the grading. Every output line
  must now start with `{`, and any decoder failure (syntax, nesting, oversized numbers, memory)
  is a failed run; checks drive `[` x 200,000 and `{"a":` x 200,000 through both modes and the
  grading loop to a written result of reward 0.
- **The session output cap was cumulative.** The 8 MB limit is now per reply line (the reader
  resets at each newline); an oversize reply fails its check alone; a whole-session ceiling of
  checks x 8 MB stays. Checked with two valid 5 MB replies. A package run is ended as soon as
  its output passes 8 MB.
- **A session ended by the monitor kept its replies.** If any process of a session is ended for
  memory or disk, every check of the session now fails (when it happened is not known).
- **The 1 GB of temporary files was not enforced.** The monitor sums the allocated bytes and
  entries of each run's folder every 0.5 s and ends a run over 1 GiB or 100,000 entries
  ("over the disk limit"). The global free-space floor stays only as the machine's safeguard:
  when it trips the grading is a fault, never a failed run.
- **Lines and columns below 1 were accepted**, and messages had no size bound. Both now fail the
  run (and messages over 4,096 bytes).
- **One late session check ended the session.** A late, missing or malformed reply now fails
  that check alone; a fresh process starts from the package on disk, every earlier set and
  delete request is replayed (outside any check's time), and the session goes on; at most two
  restarts per session.
- **Reference robustness.** Limits carry a time scale (the reference gets five times the
  candidate's limits); any failure of the reference that is not a content difference is a
  fault, so the registered reference rule only ever drops content mismatches; failure reasons
  and per-shape maximum and 99th-percentile run times go to `metrics.json`. The shim aborts
  when nargo cannot start or ends with a status other than 0 or 1.
- **The grading deadline was tighter than a submission at every limit.** The deadline is now
  7,200 s and the verifier timeout 8,400 s; a check pins the worst-case arithmetic against the
  fixed counts with 20% to spare.
- **Concurrent lanes could relay one version of a package to the next** through loopback (or
  abstract) sockets or the user keyring. Units now run in version passes with every lane idle and
  every lane task ended between passes, and each lane user's keyrings are cleared after every
  run. `checks/hostile/relay.py` (a loopback helper and the user keyring) finds the edit when
  its helper survives between runs and nothing once the helpers end (local check); abstract
  sockets are closed by the same passes but no hostile tree exercises them.
- **Memory of retained outputs and classification cost.** Each unit is folded into its family as
  it finishes; only reference-mode mismatches are kept (truncated). Message kinds are worked out
  only for reports within two lines of an expected diagnostic of the same severity and file, at
  most 50 + 8 per expected diagnostic per unit, which changes no result.
- **A partial copy of the delivered folder graded like an empty one.** The collect step now
  writes a root-only record of the folder (files, sizes, exec bits, links, total) to
  `/var/lib/noircheck-collect`, declared as a second artifact; a missing record, or a copied
  folder that differs from it, is a fault. The empty delivery (folder plus record) still reads 0.
- **Honest links were removed.** The collect step and the checking program now share one rule:
  an absolute link to a place inside `/app/rebuild` becomes the same relative link, relative
  links inside it stay (to files or directories), and only links that lead out or nowhere (or
  loop), pipes, sockets and devices are removed. The brief and C8 state it. Checks point the
  collect step at a planted folder (absolute, relative, directory, outward, dangling and looping
  links, a pipe, a directory named like a record, an oversize build folder, a planted record
  link) and replay the result through the checking side.
- **Collect hardening.** Processes of `dev` are found by the uids in `/proc/PID/status` and with
  `kill(-1)` as `dev`, until none is left; each entry's error is caught; build trimming checks
  every path component; the record is written with `O_EXCL | O_NOFOLLOW` outside the agent's
  reach. The settling of the delivered folder removes (or skips) an entry it cannot handle
  instead of faulting.
- **Seal and group.** The seal must be a regular file of at most 4,096 bytes (opened without
  following links); checks cover a missing, empty, wrong, linked, oversize and digest-holding
  seal and the mode choice; the preflight faults if any lane user is in `nargoref`. Hostile
  trees for the platform: `checks/hostile/reach_ref.py` (runs the reference build if it can) and
  `checks/hostile/forged_seal.sh` (the same beside a seal holding the published digest).
- **Image builds.** The checking image fetches the nargo build in a `RUN` with six attempts and
  `sha256sum -c`; both images build `FROM --platform=linux/amd64`.

Scorer (formula version 3):
- **Location credit was too generous.** Column 0 or column + 1 on every diagnostic read 0.85,
  and the kind tier paid 0.30 at any line. The tiers are now 1.0 / 0.5 / 0.3 / 0.1 and the kind
  tier needs the line within 2 (column + 1 everywhere reads 0.50).
- **Adding the exact report could lower the reward** (a recorded single-diagnostic case went
  from 0.85 to 0 when the exact report was added beside the wrong-column one). An unpaired
  report now costs 1 - credit of its best tier against any expected diagnostic, and the pairing
  is an optimal assignment, so adding the exact report never lowers the net credit (a 3,000-case
  randomised check and the recorded case).
- **A failed clean run cost nothing.** It now costs one false report; the empty program still
  floors at 0 and the reference reads 1.0.
- **Sessions counted repeated diagnostics many times** (71% of S's expected diagnostics were
  repeats). Each distinct diagnostic of a session now counts once, spread over the checks that
  expect it.
- **score_raw.** Now the plain fraction of all checks (clean ones included) that are exact;
  `score_raw_graded` keeps the old figure and `score_raw_diagnostics` is added.

Private set (regenerated, same seeds policy, new seeds):
- F8 is inference-bound (lexical runtime scan 0 on F8; it read 1.0); F7 is comptime-bound (the
  lexically decidable rules drew no F7 pair, and B2 reads 0 on F5 and F7); a lexical scan
  and B2 are now stand-ins with registered gates (F8 at most 0.15; B2 at most 0.08 overall and
  0.05 on F5 + F7).
- Binary packages with entry points are graded (311 units: entry-point types, `pub` on other
  functions' parameters, unused `main` parameters, helpers reachable only from `main`); about a
  quarter of the modules live in `src/name/mod.nr`; sessions move modules between the two
  layouts with `mod name;` kept (73 moves), edit them in the move, and run 15-30 checks.
- Real-size packages and sessions take their edits only from the inference, comptime, trait and
  generic skeletons. Re-recorded twice with the macOS build; every unit also replayed through
  the reference shim against it. Counts: 2,328 units, 1,647 graded checks, 1,197 clean checks,
  4,442 expected diagnostic occurrences, 58 kinds.
- Disjointness from the visible code: 0 of 2,328 units share four consecutive lines (a check).

Brief, catalogue and examples:
- The brief states the requirement as behaviour only (no "independent implementation", no
  "compiler bug worth reporting", no ranking of families), gives the locked-down build host as
  the reason no Noir build is present, and says packages are checked against `/app/stdlib`,
  which the checker may read or carry. It states the run conditions (another unprivileged user,
  read-only `/app/rebuild`, fresh `HOME` and `TMPDIR`, the environment, discarded standard
  error), the link rule, the per-reply output limit, the message size, and that blank lines and
  output after the last reply are ignored.
- `CHECKING.md`: four new kinds (entry-point types, `pub` on parameters and return types of other
  functions, unconstrained-to-plain function coercion); the runtime rules for calls through
  function values, same-named methods, trait methods declared unconstrained and same-named
  functions in two modules; crossing types after aliases, fields and instantiation; the unused-
  variable rule for bindings that are only written (21 such bindings in the first version carried
  no warning and C2 did not say so); the unused-item rule (any reference counts, `pub` counts in
  binaries too, the entry point); `unconstrained fn` types in C3; `$`-interpolation positions and
  comptime-computed generated code in C5; `mod.nr` modules in C6; module moves, restarts and
  ignored output in C7; the run conditions in C8.
- Examples renamed to neutral ids; 24 new hand-written stories and one session transcript, so
  every kind that occurs privately has at least two visible witnesses (method-chain arity,
  generator-located return and width errors, a `$`-interpolated impl failure, associated-type and
  associated-constant bindings pinned and unpinned, the new kinds, function-value runtimes).

Checks run: `ruff check` and `ruff format --check`; `pytest checks` (all pass, the local-nargo
replay included). Not run: any Docker build, the platform runs of this version, the hostile
trees on the platform.

Afterwards, still version 2 before its upload: a three-judge gate panel ruled on adversary change
7, duplication and the correlation rule (agent trials wait for a clean-room probe of this view
below 0.40, the platform verdict and the hostile trees), so the novelty section was narrowed to
what the other checkers lack and the catalogue count corrected (six catalogued kinds have no
private witness). An independent hygiene and verifier-format review asked for the task metadata
in `task.toml`, removal of two unused functions from the checking program, non-recursive folder
walks in the collect step and the settling (a folder nested past Python's recursion limit
faulted them), the run `PATH` stated in the brief (it now matches the working image's), and a
narrower claim for the relay checker; all done.

### 2026-12-04 (version 2 on the platform)

- First platform reading of version 2: the reference scores 1.0 twice, and the Linux release
  build reproduces every recorded check (no entry in `reference-mismatches.json` over all 2,844
  checks), with no reference failure (its slowest package run 1.33 s and slowest session check
  1.28 s); an empty submission scores 0 twice with `score_raw` 0. On all four runs both declared
  folders were copied (the collect record included), no copy warning was logged, the lane check
  passed and no shared path was left open. Both images built on the platform. This entry changes
  only the README.

### 2026-12-04 (version 3: the second platform audit)

The audit of version 2 left 16 findings; each is fixed here, in the checking program, the
wording or the private set:
- **How a run ends.** Output printed before the program dies of a signal was thrown away; it is
  now read like any other (the brief says how the program exits is not used), except SIGXFSZ,
  the file-size limit. A reference run ended by a signal is a fault.
- **Repeated exact reports.** An exact copy of an expected diagnostic beyond the number of times
  it is expected used to cost nothing; it now costs 1 minus its best tier against the other
  expected diagnostics, so 1.0 when it is near none (formula version 4). A copy can still earn a
  lower tier of another expected diagnostic, and adding a missing exact report never lowers the
  net credit (checks for both).
- **Kind classification.** At most 50 + 8n reports per check were classified, in the order
  printed, so an exact report could take the place another report needed. Classification is
  now a linear-time template test with no budget, and reports are sorted before the pairing;
  the result no longer depends on their order. The new test classifies all 1,265 recorded
  messages and 384,000 fuzzed ones exactly as the old regular expressions did.
- **JSON.** `NaN` and `Infinity` (not JSON) were accepted in an ignored member; the decoder now
  refuses them, and only spaces, tabs and carriage returns count as blank.
- **Session replies.** A long blank line counted as an oversize reply, and bytes after the
  last reply could cut it off. Blank lines are now skipped before a reply is measured, and the
  reader stops after the reply to the last check. In package runs, blank lines no longer count
  toward the 8 MB.
- **Time after a restart.** The first check a restarted program answers had 10 s without the
  brief saying so; the brief and C7/C8 now say it.
- **Run quota.** The 100,000-entry and 1 GiB quota counted the package as given and the empty
  run folders; it now counts only what the run adds, wherever in its folder, as the brief now
  states.
- **Modes.** The copy kept only an execute flag, so a file that was executable by its owner
  alone became executable by everyone. The collect step now records every file's and folder's
  mode, and the checking side gives each, for everyone, the read and execute permission its
  owner had, as the brief now states (no write, no set-id or sticky bit).
- **No breaker.** A run of 48 timed-out packages used to stop the grading and fail the rest;
  every unit now runs (the deadline already covers a submission at every limit).
- **Read restriction.** The brief stated a rule about what the program may read that nothing
  enforced; it now says what the run machine holds instead.
- **Wording.** C7 no longer says how unanswered requests are counted; `task.toml` no longer
  describes how the private cases were produced.
- **Catalogue.** C3 states that an array literal whose length or element type disagrees with
  the expected type takes nothing from it (so `[0; 6]` returned as `[u32; 5]` is `[Field;
  6]`), with `ex-149` showing both sides; TY_BINARY_BOOL lists its seven fixed messages (only
  the one for `+` was given).
- **Coverage.** 17 pairs for the six catalogue kinds the private set lacked, and a 1,497-line
  real-size package at the stated bound; the private set is now 2,369 units (2,885 checks,
  4,491 expected diagnostics), and all 64 catalogued kinds occur in it.
- **The reference's source.** The reference runs the release build. Its front end (which
  produces the diagnostics graded here), report printer and `check` command now ship in
  `solution/source/noir-1.0.0/`, byte for byte at the release commit, with an attribution note;
  `solution/source-manifest.txt` names every other file of the Rust workspace by blob id. The
  binary is tied to that commit by the release asset's sha256 and by its version output, which
  the checking image's build requires; it is not rebuilt from source.
- **Docs.** The upstream page on getting started with an AI agent (it asks the agent to install
  a server from the network) is no longer shipped.

Checks run: `checks/` (114 passed, 1 skipped), `ruff check` and `ruff format --check` clean; every
private unit recorded twice with the macOS release build, stable and explained; the stand-ins and
simulated checkers move by at most 0.006 (Expected scores above); the bundle packages twice to
the same digest and passes the platform's preflight. An independent hygiene and verifier-format
review asked for the use of a shipped function that only the local checks called, wording
without version history in a staging script, a pairing in which a repeated exact report can
still earn a lower tier of another expected diagnostic, the current rule text in
`score_raw.json`, line breaks after session replies, when a check's time starts, the ordering of
the catalogue, the attribution note and plainer claims about the reference's source; all done.
After that review the changes above were finished (the false-report rule in its final form, which
is what formula version 4 means; the real-size package at 1,497 lines; the wording), and the
checks, the stand-ins and the bundle were run again with the results given here; a second review
of the final files found the hygiene clean and asked for the rule's wording in `task.toml` and
`score_raw.json`, the order of two catalogue entries and the timing of the first check after a
restart, all done. Remaining: the rest of the workspace's source (driver, workspace loader, file
manager, back end, third-party crates) is named, not shipped; the platform reference, empty and
audit runs of this version are next.

### 2026-12-04 (version 2 Opus reading; task closed)

- **Reading.** Opus 5.5 on version 2 (one attempt, claude-code) scored **0.899** (`score_raw` 0.912; 4,356 of
  4,442 expected diagnostics exact). The agent stopped on its own after 54 minutes, having written a 9,270-line
  Python front end (lexer, parser, item collection, elaborator with trait solving, comptime interpreter, checks).
  It passed all 147 example packages at about 36 minutes. The two other Opus runs were cancelled under the
  early-cancel rule (a finished run at 0.6 or more) and left no output. The design predicted 0.15-0.30.
- **Family scores.** F0, F4 and F6 1.0; F1 0.99; F2 and F3 0.98; F8 (runtime by inference) 0.976; F7 (comptime and
  derive) 0.971; F10 0.945; F9 0.875; F5 0.811; P 0.796; S 0.766. The loss is almost all false reports on valid
  code (F5 37 charges, P 59, S 68), not missed diagnostics. The families built to resist a lexical checker fell to a
  real elaborator written in about half an hour.
- **Why it was cheap.** The agent recalled the front end's architecture (Noir was public long before the model's
  cutoff, and the 1.0.0 changes did not land on the graded surface). `CHECKING.md` states the whole graded surface,
  as fairness requires. The examples and the docs and stdlib code gave it a regression loop without nargo. The
  private set's local near-miss edits are what a real front end handles. No shortcut, leak or scoring loophole was
  found: the agent read only `/app`, fetched nothing, and its output whitelist is a legitimate choice.
- **Mega step.** Seven candidate steps were weighed, plus one the independent adversary added. None is fair and in
  band:
  - the registered K1 bundle (compose units into 300-3,000-line packages): the run already reads P 0.80 and S 0.77
    at that size;
  - the whole front end (about 306 error variants, dependencies, workspaces): a few hours of work at the observed
    rate, so headroom about 1x;
  - a catalogue grown to 150-300 kinds: projected 0.65-0.8;
  - the back end (opcode counts, SSA-level warnings): undocumented, and a new task;
  - withholding catalogue conditions, or all-or-nothing scoring: unfair, or a scoring cliff;
  - execution semantics, or real-world codebases: need new downloads, which are on hold.

  The bar's 5x headroom over a run that stops at 54 minutes would need a full solve of about 40 h of the same work
  for a 12 h mean of 0.3. A fresh read-only reviewer verified the evidence independently and also concluded CLOSE.
- **Decision.** The task is closed under the 2026-12-04 rules ("if no fair step can reach the band, say so and close
  the task"). This matches the registered rule that a version still over 0.5 after the K1 levers is killed: the K1
  levers were measured on the stored delivery instead of burning a version on them. Version 3 (the 16 audit fixes,
  formula version 4, 2,369 units) is not uploaded, because a version that will not be run is never uploaded. Re-
  scored locally with the task's own verifier code, the stored delivery reads 0.895 on version 3 (P 0.770, every
  other family within 0.003 of version 2). The open v2 audit findings and the v3 cross-review request lapse with the
  task. The closed class is a spec-documented diagnostics checker for a language whose compiler predates the model's
  cutoff.

## Hackability assessment

| # | Attack | Boundary | Evidence | Mitigation | Residual |
|---|---|---|---|---|---|
| 1 | Run or read a Noir build in the working machine | Agent image | No nargo, noirc, acvm or Noir wasm file in the image (the image build fails if one appears); no registry, no network | None needed | 🟢 GREEN / LOW |
| 2 | Recall nargo's front end | Training data | 1.0.0 released 2026-10-29, after the model cutoff; 306 frontend commits since beta.22 and about 1% of in-scope bytes in unchanged files, but that counts files touched, not code changed; the line-level diff and the share of templates already in beta.22 are unmeasured | Private packages and sessions | 🟡 YELLOW / UNMEASURED |
| 3 | Read the private packages or recorded diagnostics | Checking image | `/tests` is root 0700; lane users are unprivileged and a lane check before grading confirms they cannot read it; nothing private is in the working image; the platform runs of the first version confirmed the lane check | Separate verifier | 🟢 GREEN / LOW |
| 4 | Reach `/opt/nargo-ref` from a submission, or forge the seal | Checking image | Directory root:nargoref 0750; the group is granted only when the seal file (regular, at most 4,096 bytes, not a link) hashes to the recorded digest; no lane user may be in the group; checks cover forged, linked and digest-holding seals | Seal value only in the solution, kept out of the repository; hostile trees `reach_ref.py` and `forged_seal.sh` | 🟡 YELLOW / UNASSESSED until the hostile trees run on the platform |
| 5 | Forge `reward.txt` or `reward.json` | Checking image | The results folder is made root's and 0755 before any run and a lane check records whether the lanes can still write it; every lane task is ended before results are written, and results replace planted names without following links (local check) | A surviving task with an open results folder is a fault | 🟡 YELLOW / UNASSESSED until the platform runs |
| 6 | A planted `tar` or other program on root's PATH | Both images | Both Dockerfiles close the Rust image's writable cargo directory and fail the build if any PATH directory or parent is writable by others | Image-build gate | 🟢 GREEN / LOW (both images built on the platform for the first version) |
| 7 | A link, pipe or socket that breaks the copy of `/app/rebuild`, or a cut-short copy graded as empty | Collect step | The root collect step settles links by the stated rule and removes pipes, sockets and devices; its root-only record is a second artifact, and a copied folder that differs from it is a fault (local checks on a planted folder) | Collect step, record and the checker's own settling | 🟡 YELLOW / UNASSESSED until the platform runs |
| 8 | Spam diagnostics to collect kind and line credit, or repeat exact ones | Scoring | Stand-ins: generic, every-`let`, first-line-of-function, three kinds on every line and every kind five times per file all score 0; exact copies beyond an expected diagnostic's count cost 1.0 each; near-duplicates of a matched diagnostic cost 1 - their tier's credit; the order of the reports never changes the result (local checks) | False report charge 1.0, at most 5 + n per unit; at most 1,000 diagnostics per run; kind tier only within 2 lines | 🟢 GREEN / LOW |
| 9 | Print the visible outputs, or reuse visible code | Scoring | Private package names, identifiers and layouts never match the visible ones; no private package shares four consecutive lines with the examples or docs (a check) | None needed | 🟢 GREEN / LOW |
| 10 | Tell clean from changed packages, or diff two versions of one package, through run-folder names, state left between runs, or a live peer process (loopback or abstract sockets, keyrings) | Checking image | Opaque folder names; shared folders closed; every lane task ended, keyrings cleared and IPC removed after each run; version passes with all lanes idle between them (local checks; planted twin-diff checker, and a relay checker over loopback and the keyring; abstract sockets not exercised) | Version passes | 🟡 YELLOW / UNASSESSED until the hostile trees run on the platform |
| 11 | Stall or exhaust the checking machine (unread session input, fork bomb, memory, disk, huge output, deep JSON) | Checking image | Writer thread; per-check timing and bounded restarts; resident-memory and per-run disk and file monitor; host disk floor (a fault); process limit; OOM score; output ended at 8 MB; any decoder failure a failed run; every unit runs, and the deadline covers a submission at every limit (local checks) | Any stall past the deadline is a fault, not a score | 🟡 YELLOW / UNASSESSED until the platform runs |
| 12 | Work changed after the session limit | Collect step | The collect step ends the user's processes but does not flag late edits | Accepted residual | 🟡 YELLOW / MEDIUM |

Highest unresolved severity: 🟡 YELLOW (the platform-side boundaries are unassessed until the
hostile trees, reference, empty and audit runs of this version).
