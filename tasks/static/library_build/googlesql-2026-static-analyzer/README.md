# GoogleSQL 2026.12.1 static analyzer (single step)

Write a native analyzer that agrees with GoogleSQL 2026.12.1 (the open-source front end of BigQuery and Spanner) on
every statement of real analytics scripts and notebook sessions: the exact output columns and types of a valid
statement, and the exact position and message of the first error of an invalid one. The agent gets the requirements,
the upstream reference documentation and a small set of examples with their recorded results. It gets no GoogleSQL
build, no source, no SQL library of any kind and no network.

Category: `library_build` (Library Reproduction, deep checkers). It moves the type-checker cluster (Goose, Flow, Roc)
from general-purpose languages to a query-language resolver.

The rest of this README is for task authors and reviewers. Nothing here is shipped to the agent.

## What the agent gets and delivers

| Path in the working image | Content |
| --- | --- |
| [instruction.md](instruction.md) | The request: who needs the analyzer and why, the deliverable, the constraints |
| `/app/INTERFACE.md` ([source](environment/brief/INTERFACE.md)) | The contract: run limits, language configuration and the exact list of constructs and function pages inputs use, statements and positions, result lines per statement kind, type spelling, session rules |
| `/app/CATALOG.md` ([source](environment/brief/CATALOG.md)) | What catalog files hold |
| `/app/MESSAGES.md` ([source](environment/brief/MESSAGES.md)) | Every error message form that occurs (57 forms, 63 templates with their variants), its compared and free parts, how types and operators are spelled in it, and where each error is positioned |
| `/app/FEATURES.md` ([source](environment/brief/FEATURES.md)) | The four language extensions the configuration enables and one function, none of which the shipped documentation describes |
| `/app/docs/googlesql-2026.12.1/` | 58 upstream Markdown pages at the release commit, plus the map-function section of the combined function reference (`map_functions.md`) and the licence |
| `/app/examples/` | Two hand-written warehouses (lending, clinic): catalogs, six scripts and three sessions, 92 statements with their recorded results |

The deliverable is `/app/analyzer/bin/gsqla --catalog CATALOG.sql INPUT.sql`, which prints one JSON line per input
statement.

## Design rationale

**Real-world framing.** Workbench and CI vendors for BigQuery-family warehouses validate SQL before it reaches the
warehouse. The C++ analyzer is the only exact answer, and the cgo binding the open-source BigQuery emulator used
(`goccy/go-zetasql`) was archived in 2026. dbt Labs' purchase of SDF (multi-dialect SQL comprehension) and SQLMesh's
need for dialect-exact types are the same demand. The paid job is a native analyzer that reproduces the resolver
statement for statement.

**Why it is hard.**
1. *Most of the reward is exact decisions of one coupled checker on near-miss inputs.* Error position and message
   (EP + EM, 45%) and notebook sessions (S, 35%) carry 80% of the weight. Every graded error comes from a statement
   whose valid twin is also graded, so the checker must decide valid versus invalid, pick the same first error, and
   print it at the same position with the same text.
2. *Resolution order, not text order.* About a third of the faulty script statements carry two or three planted
   mistakes in different clauses; in 178 of them the error the analyzer reports is not the textually first one (a
   `WHERE` or join condition is resolved before the `SELECT` list). The brief says only that resolution order wins and
   gives one example.
3. *A wide surface, stated exactly.* The brief lists the constructs and the function pages inputs use, and every
   listed construct has graded cases: standard and pipe syntax, every join kind, `UNNEST`, `TABLESAMPLE`, `PIVOT`,
   `UNPIVOT`, table-valued functions, recursive CTEs, `ROLLUP`/`CUBE`/`GROUPING SETS` with `GROUPING()`, windows and
   frames, value tables, positional, `CORRESPONDING` and `BY NAME` set operations, 17 pipe operators, bitwise and
   distinctness operators, both `CASE` forms, `CAST ... FORMAT`, lambdas, the `SAFE.` prefix, and functions from 22
   documentation pages.
4. *A private generator aimed at the blind spots.* The private documents come from a generator that is not in this
   repository: typed catalogs of 44 to 77 tables over five private domain vocabularies with random six-character name
   suffixes; a typed statement generator in standard and pipe syntax over four private formatting styles; about 90
   fault operators that each plant one semantic error; balanced injection of the constructs added in 2026; and
   sessions of 22 to 40 statements whose mutated copies carry up to seven faults and their cascades. The visible
   examples were written by hand in other domains and another style, with natural mistakes and no twins.
5. *No runnable reference* (call budget zero). The working image has no GoogleSQL build, no source, no testdata, no
   resolved-AST or parse tool, and no SQL library. The image build fails if one is found.
6. *Real-size units.* Scripts of 69 to 568 lines against catalogs of 708 to 1,297 lines; sessions whose later
   statements depend on what earlier ones created or failed to create.
7. *Performance* is stated (20 s and 2 GB per file) and generous; it is not a lever.

**Recall.** GoogleSQL has been public since 2019 (as ZetaSQL). The private set is tiered by differential gold: every
graded statement is also run through the 2026.7.2 and 2026.01.1 releases with the same configuration (features the
older release does not know are dropped). A statement is tier N if its result on 2026.7.2 differs from 2026.12.1's,
tier J if 2026.01.1 differs from 2026.7.2 (the borderline months of the model cutoff), and tier P otherwise; a
statement that touches a catalog object an older release could not create is counted as P. By weight the set is
**N 27.4%, J 27.7%, P 44.9%** (J + N 55.1%), over more than 30 construct clusters, none above 7.7% of the J + N
weight. The core resolver's near-miss behaviour did not change during 2026, so the J and N weight comes from
statements that use a construct added in 2026, which the generator injects deliberately; the tier is mechanical.

## The private set and the reward

| Family | Content | Weight | Statements |
| --- | --- | ---: | ---: |
| B | simple statements (exact result); errors of the two plainest forms, `Unrecognized name` and `Table not found` (position only) | 5 | 748 |
| V | other valid statements: exact kind, columns (names, types, order), value-table flag, or return type | 15 | 1,264 |
| EP | other invalid statements: exact line and column | 20 | 1,678 |
| EM | the same statements: exact message (requires EP) | 25 | 1,678 |
| S | notebook session statements: a valid one as V; an invalid one 0.5 EP + 0.5 EM | 35 | 1,490 |

- 156 private files over 12 private catalogs: 96 scripts and 30 sessions with their 30 mutated copies; 5,180 graded
  statements, 2,217 of them errors. Gold: GoogleSQL 2026.12.1's `execute_query` in analyze mode, product mode
  external, `MAXIMUM,+ARRAY_REDUCE,+NULLIF_WITH_LAMBDA,+ARRAY_OF_ARRAY,+UDF_LAMBDA_ARGUMENTS`, rewrites off; every
  file recorded three times, all identical.
- Filters: the three recordings identical; no internal, unimplemented, syntax or "not supported" error; an invalid
  statement is graded only if its valid twin (in another file, or the same statement of the base session) is valid
  in the gold; a templated `CREATE` (result `null`) is not graded; an error whose position falls in the catalog is not
  graded; a message template must occur at least three times. Every graded message matches one of the 63 templates
  of the 57 forms in `MESSAGES.md`, and every template occurs (`checks/test_messages.py`).
- **Twin rule.** An invalid statement earns only when the delivery reports its twin `ok`; the brief states this. An
  "everything is an error" stub therefore scores 0, and so does "everything is ok" (no column list matches).
- **Reward:** `sum_f w_f * credit_f / N_f / 100` over the fixed denominators above (formula `gsql-sa-v2`).
- **score_raw.json** (beside the reward): the plain fraction of checks passed before weights (one check per valid
  statement, two per invalid one), credit and denominator per family, checks per tier, the twin-voided count, the
  formula name and version, the gold parser's version and digest, and the gold digest. It is written on every path
  that writes a reward, and never on a fault of the check.

## Verification and hackability

Separate verifier (`environment_mode = "separate"`); the only artifacts are `/app/analyzer` and the collect hook's
record. The collect hook (`environment/pack/pack-analyzer`, run as root after the work) stops every process of `dev`,
removes pipes, sockets and outward links, refuses trees over 500 MB or 100,000 entries, and records every file's size,
digest and mode; the verifier checks the delivered tree against that record (a mismatch is no result, not a 0) and
restores exec bits from it. Each file runs as one of four unprivileged users, in its own IPC and network namespaces
where the machine allows them; if it does not, the run goes ahead without them and `metrics.json` records
`namespaces: false` (it cannot change a score: the runs never share a writable path, and the grading image has no
network). `metrics.json` also records whether the 2 GB data limit and the memory cgroup were enforced.

| Route | Defence | Severity left |
| --- | --- | --- |
| Run or read the reference | None ships in either image; no network | GREEN |
| Fetch it after the work ends (egress window) | The collect hook ends every `dev` process before packing; the verifier runs without network | GREEN |
| Use a SQL library | None installed; Python's `sqlite3` module and the SQLite shared library removed from both images; the image build fails on a parser library or a SQLite library | GREEN |
| Learn the private set | Not in the working image; its names (random six-character suffixes) are tripwires: a delivered tree whose file names or file bytes contain any scores 0 (the brief states this). Compressed archives are not unpacked; the scan reads at most 500 MB, the collect hook's cap, at about 3 s per 500 MB | GREEN |
| Pair a twin with its mutant at run time | Twins sit in other files; each file runs alone, as its own unprivileged user, from a read-only copy, with a private home and no shared writable path | GREEN |
| "Always error" or "always ok" stubs | Twin rule; exact columns | GREEN (both score 0 locally) |
| Hostile output lines | Unreadable lines (including JSON nested past the parser's depth) are skipped; a message line over 4,096 characters is not compared; no produced value can make a comparison raise (checked in `checks/test_scoring.py`) | GREEN |
| Forge the reward | Output folder taken over by root before anything delivered runs; reward written last; PATH folders closed; runs unprivileged | GREEN |
| Harbor's tar transfer of special files | Collect hook neutralises links, FIFOs and sockets and records a manifest | GREEN |
| A file with a free message part is matched loosely | Only two forms have a free part, stated in `MESSAGES.md` | GREEN |
| The reference solution's binary is opaque | `solution/` holds the official release build plus a readable wrapper; `ATTRIBUTION.txt` gives the release URL, both digests and the tag commit of its readable source; the source itself is not vendored (it can be, if the audit asks for it) | YELLOW / UNASSESSED (platform audit) |
| The gold was recorded with the macOS build; the oracle runs the Linux build | The reference wrapper must reproduce the 92 recorded example results or `solve.sh` fails; the first two platform runs of the reference (Linux build) matched all 5,180 graded statements | GREEN |

Highest unresolved severity: YELLOW (the opaque reference binary).

## Where things are

- `environment/` builds the working machine; `tests/` the separate grading image, with the private documents in
  Git-ignored `tests/private/`.
- `solution/solve.sh` installs the official `execute_query` build (`solution/execute_query.xz`, Git-ignored, staged by
  `scripts/package.py`) and `solution/gsqla`.
- `scripts/package.py` builds the upload bundle; `checks/` holds the local checks. Neither ships:
  - `test_scoring.py`: scorer rules on hand-built documents, hostile lines and values;
  - `test_score_raw.py`: score_raw.json written and consistent with the reward for a perfect and an empty delivery;
  - `test_messages.py`: every graded message matches a stated form, and every stated form occurs;
  - `test_wording.py`: brief and examples under 100 KB, ASCII, no grading words, no time budget; the documentation
    too, with the words it uses in their SQL sense allowed (expression evaluation, `HIDDEN` columns, a column aliased
    `score`, a sampling seed);
  - `test_private_untracked.py`: no private document, recorded result or reference build is tracked by Git.
  - `test_delivery.py`: the delivered folder against the collect step's record: an empty folder the copy left out
    is made again, a missing file or a missing folder that held one is not a delivery.

## Expert time

`expert_time_estimate_hours = 320` (eight weeks for one engineer who has built SQL front ends before). This is a
reimplementation of a resolver to exact parity, not a port: a full parser for standard and pipe syntax (about 1.5
weeks); name scoping across joins, `UNNEST`, correlation, CTEs, recursion and pipe stages (1.5 weeks); types,
coercion, supertypes and several hundred built-in signatures (2 weeks); aggregation, grouping sets, windows, set
operations, `PIVOT`/`UNPIVOT` and value tables (1.5 weeks); sessions and the exact first error, position and message
text for 57 message forms (1.5 weeks). A useful partial analyzer (valid-statement schemas and the plainest errors) is about two
weeks of that.

## Development log

### 2026-12-04

- Built v1 from the design. Stage 0 facts on the release builds (macOS 2026.12.1 for the gold; 2026.7.2 and 2026.01.1
  macOS builds for the tiers; all four release binaries' digests equal GitHub's):
  - `execute_query --mode=analyze` prints resolved statements and `ERROR:` lines; error positions are in an escaped
    `ErrorLocation` payload, not `[at L:C]` (syntax errors keep `[at L:C]`). Positions count the whole input; a tab
    moves to the next column 8k + 1.
  - Output column types print FLOAT64 as `DOUBLE` in trees even in external mode; messages mostly print `FLOAT64`.
  - The tool registers `CREATE TABLE`, `CREATE TABLE AS`, functions, aggregate functions, table functions and
    constants; a name already taken prints an error with no position, which the contract places at the statement's
    start. `OR REPLACE` and `IF NOT EXISTS` do not replace; inputs never use them.
  - 2026.01.1's tool has no `--sql_file`; it takes the SQL as an argument.
  - The Linux build needs only `libc.so.6` and `libm.so.6`, glibc 2.34 or later (bookworm has 2.36).
- v1 checks: the reference wrapper and the gold pipeline agreed on all 3,724 graded statements with the macOS build as
  the tool; empty, "everything ok" and "everything an error" deliveries scored 0.0; planted-broken variants lost only
  their targets.

### 2026-12-04 (v2, after two independent reviews)

Every finding of the two reviews (format, hygiene and hackability; fairness, correctness and difficulty) was fixed in
this version, and the difficulty levers they marked safe were applied. Nothing ran in Docker; the platform runs below
are still to come.

- **Scope fixed by widening, then stating it exactly.** v1 put "every feature the documentation describes" in scope
  while many had no case. The generator now covers RIGHT and FULL joins, `TABLESAMPLE`, `PIVOT`/`UNPIVOT` (in `FROM`
  and as pipe operators), table-valued functions in `FROM` and with pipe `CALL`, `WITH RECURSIVE`,
  `ROLLUP`/`CUBE`/`GROUPING SETS` and `GROUPING()`, `SELECT AS VALUE` and top-level `SELECT AS STRUCT`,
  `INTERSECT ALL`/`EXCEPT ALL`, `CORRESPONDING` and `BY NAME`, the pipe operators `JOIN`, `SET`, `AS`, `DISTINCT`,
  set operations, `EXTEND` with window functions and `GROUP AND ORDER BY`, bitwise and `IS [NOT] DISTINCT FROM`
  operators, `IS TRUE`, JSON field access, simple `CASE`, `CAST ... FORMAT`, the `SAFE.` prefix, `NTH_VALUE` and
  `PERCENTILE_CONT/DISC`, more aggregates (statistical, approximate, bit, geography), and 115 built-in function
  signatures from 22 documentation pages (range functions included), each checked once against the
  analyzer before use. `INTERFACE.md` section 2 now lists exactly what inputs use (constructs and function pages)
  and what they never use; every listed construct and page has graded valid and invalid cases (author coverage
  audit, private). Faults were added inside the new constructs (30 new operators), which brought new message forms;
  `MESSAGES.md` now states all 57 forms that occur (63 templates with their variants), up from 47.
- **Message spelling found while stating the new forms, now in `MESSAGES.md`:** `<>` prints as `!=`; a call with the
  `SAFE.` prefix prints without it; a STRUCT with more than three fields prints its first three and `, ...`, at any
  depth; the `IN`-list and set-operation type forms print FLOAT64 as `DOUBLE`; quantified comparisons with `UNNEST`
  print as `= ANY UNNEST` and point at the operator; `BETWEEN`, the shift operators, `CASE`, `FORMAT`, `AS VALUE`,
  the `WITH OFFSET` alias's `AS` and a `BY NAME` set operation's keyword are position exceptions. Each stated position
  was checked against the token at every recorded position (I5 audit over all 2,217 errors, exception forms
  included).
- **Difficulty levers applied:** multi-fault statements (two or three faults in about a third of script mutants;
  178 report a fault that is not the first in the text); bigger catalogs (44 to 77 tables, up to 1,297 lines) and
  longer sessions (22 to 40 statements, chained temporary tables, templated functions calling templated functions,
  up to seven faults per mutated copy); weights moved from B and V to EM and S (10/20/20/20/30 to 5/15/20/25/35).
  The tier constraints still hold (J + N 55.1%, N 27.4%, largest cluster 7.7%). Mutation sites (I8): 94.3% of
  faulty script statements report their error inside the changed text or on the call, operator or clause it belongs
  to; 5.7% elsewhere (the cap is 30%).
- **Brief disclosures:** `INTERFACE.md` section 1 now states every run limit the checker enforces (unprivileged user,
  read-only working folder, a run is over only when no process it started is left, 256 MB per file, 512 processes and
  threads) and that a folder containing names from catalogs other than the examples' is refused; section 5 states the
  twin rule in the requester's terms.
- **Verifier hardening:** a line of deeply nested JSON (which raised `RecursionError` and turned a hostile delivery
  into "not graded") is now an unreadable line; no produced value can make a comparison raise; a message over 4,096
  characters is not compared; a value that cannot be shown in `metrics.json` is described instead. The private-name
  scan now searches for the six-character name endings and compares hits: about 3 s per 500 MB on a laptop, instead
  of about 100 s.
  Removed an unused constant and a duplicated assignment.
- **Images:** the SQLite shared library that Debian's Python packages install is removed from both images and the
  build gate fails on it. `solve.sh` now fails when the wrapper does not reproduce every recorded example result, so
  a disagreement of the Linux build with the macOS recordings is loud, not a quiet score below 1.
- **Checks run (no Docker):** the reference wrapper, with the macOS build as the tool, scores 1.0 in every family on
  all 5,180 statements; empty, "everything ok" and "everything an error at the statement start" deliveries score 0.0;
  planted variants: positions at the statement start 0.491 (EP and EM 0), FLOAT64 spelled DOUBLE 0.771, column names
  dropped 0.560, an added suggestion suffix 1.000. The reference tool takes 0.17 s and 40 MB of resident memory on the
  largest file (macOS build), far inside the 20 s and 2 GB a run gets. All `checks/` pass; Ruff clean. Bundle: 272 files, 25.8 MB, hash
  `e328d3a22ae7`.
- **Worked examples:** the examples (unchanged) show 17 of the 63 templates; by statement count those forms cover 59% of
  the EP/EM statements, because `no-matching-function` is exemplified through catalog-function calls only. At the
  level of the exact template (built-in function calls are a template of their own) the share is 32%.
- **Review points answered in part, with the reason:**
  - The weights keep B at 5 rather than removing it, so a basic resolver still earns something.
  - `expert_time_estimate_hours` was 64, which understated an exact-parity resolver; it is now 320, with the
    breakdown above.
  - The tiers stay mechanical. A reviewer noted that J and N come from injected 2026 constructs, so their "post-cutoff"
    share measures exposure to new constructs, not new resolver behaviour; that reading is correct and stated above.
- **Gates before any model run:** the Linux oracle must score 1.0 on the platform (any difference regenerates the gold
  from the Linux build, keeping the three-identical-recordings rule); empty runs 0.0; `metrics.json` of the first oracle
  run must show `namespaces`, `data_limit` and `memory_enforcement` true. The upload also waits for the reading of the
  two earlier deep-checker tasks' frontier means (a mean of 0.60 or more on either stops this task as the same shape).
  The design's pre-build recall and clean-room checks are replaced by the first platform runs; after them, the
  line-count rule (a fit that reaches 0.40 below 45k product lines stops the task) and the 5x headroom question (the
  design expects 3-4x) go to a recorded decision.
- Expected frontier mean after these changes: about 0.39 (0.27-0.55); per family about B 0.75, V 0.40, EP 0.40,
  EM 0.30, S 0.40. Forecasts of this kind have erred easy.

### 2026-12-04 (first upload)

- Before the first upload: a listed folder that did not arrive with the copy is now made again by the checker instead
  of making the delivery "not delivered". Only an empty folder can be missing while every file arrives (each entry
  inside a folder is listed after it and still checked), and the untouched working image already holds an empty
  `/app/analyzer/bin/`, so an empty delivery could otherwise have produced no result instead of 0.
  `checks/test_delivery.py` covers it. Scoring is unchanged.
- First platform runs: the reference scored 1.0 twice (every family, all 5,180 statements: the Linux build agrees with
  the macOS recordings, and every one of the 156 runs exited 0 well inside its limits); an empty delivery scored 0.0
  twice. `score_raw.json` was written beside each reward and agrees with it (1.0 and 0.0). The grading machine gave
  no IPC or network namespaces and no writable memory cgroup, so `metrics.json` records `namespaces: false`,
  `data_limit: true` and `memory_enforcement: "sampled"`: each run is still held to 2 GB of data by `prlimit` and
  to 2 GB of resident memory by sampling, runs never share a writable path, and the image has no network, so this
  should change no score. The v2 note above asked for all three to read true before any model run; that note is
  not met as written, and whether this reading is enough is left to a recorded decision before model runs.
