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
| `/app/INTERFACE.md` ([source](environment/brief/INTERFACE.md)) | The contract: language configuration, statements and positions, result lines per statement kind, type spelling, session rules |
| `/app/CATALOG.md` ([source](environment/brief/CATALOG.md)) | What catalog files hold |
| `/app/MESSAGES.md` ([source](environment/brief/MESSAGES.md)) | Every error message form that occurs, its compared and free parts, and where each error is positioned |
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

**Why it is hard (the §8 rules of the programme's design guide).**
1. *Most of the reward is exact decisions of one coupled checker on near-miss inputs.* Error position and message
   (EP + EM) and notebook sessions (S) carry 70% of the weight. Every graded error comes from a statement whose
   valid twin is also graded, so the checker must decide valid versus invalid, pick the same first error, and print
   it at the same position with the same text.
2. *A private generator aimed at the blind spots.* The private documents come from a generator that is not in this
   repository: typed catalogs over five private domain vocabularies with random six-character name suffixes; a typed
   statement generator in standard and pipe syntax over four private formatting styles; about 60 fault operators that each
   plant one semantic error; balanced injection of 30 constructs added in 2026; and sessions of 10 to 22 statements
   whose mutated copies carry one to three faults and their cascades. The visible examples were written by hand in
   other domains and another style, with natural mistakes and no twins.
3. *No runnable reference* (call budget zero). The working image has no GoogleSQL build, no source, no testdata, no
   resolved-AST or parse tool, and no SQL library. The image build fails if one is found.
4. *Ship none of the libraries the output comes from.* The analyzer's messages and types come from GoogleSQL itself;
   nothing of it ships.
5. *Real-size units.* Scripts of 40 to 530 lines against catalogs of 400 to 800 lines with 24 to 47 tables;
   sessions whose later statements depend on earlier ones.
6. *No debug options.* There is no reference to introspect; `resolved_ast.md` is withheld from the documentation.
7. *Performance* is stated (20 s and 2 GB per file) and generous; it is not a lever.

**Recall.** GoogleSQL has been public since 2019 (as ZetaSQL). The private set is tiered by differential gold: every
graded statement is also run through the 2026.7.2 and 2026.01.1 releases with the same configuration (features the
older release does not know are dropped). A statement is tier N if its result on 2026.7.2 differs from 2026.12.1's,
tier J if 2026.01.1 differs from 2026.7.2 (the borderline months of the model cutoff), and tier P otherwise; a
statement that touches a catalog object an older release could not create is counted as P. By weight the set is
**N 27.1%, J 28.6%, P 44.3%** (J + N 55.7%), over 29 construct clusters, none above 7.1% of the J + N weight.
Measured fact behind this choice: the core resolver's near-miss behaviour did not change during 2026 (71 of 71
sampled near-miss errors are identical across the three releases), and only 1.8% of the 2,720 SQL examples in the
documentation analyse differently across them; the J and N weight therefore comes from statements that use a
construct added in 2026, which the generator injects deliberately (cast operators, quantified comparisons, map
functions and literals, JSON_EXISTS and JSONPath, ARRAY_REDUCE, NULLIF with a predicate, arrays of arrays, lambda
arguments of SQL functions, NET, ADD_MONTHS, MONTHS_BETWEEN, NEXT_DAY, JAROWINKLER_SIMILARITY, CAST to JSON, JSON
comparison coercion). The tier is mechanical: an invalid statement whose planted error is a pre-2026 error but which
also contains a 2026 construct counts as J or N.

## The private set and the reward

| Family | Content | Weight | Statements |
| --- | --- | ---: | ---: |
| B | simple statements (exact result); errors of the two plainest forms, `Unrecognized name` and `Table not found` (position only) | 10 | 622 |
| V | other valid statements: exact kind, columns (names, types, order), value-table flag, or return type | 20 | 969 |
| EP | other invalid statements: exact line and column | 20 | 1,244 |
| EM | the same statements: exact message (requires EP) | 20 | 1,244 |
| S | notebook session statements: a valid one as V; an invalid one 0.5 EP + 0.5 EM | 30 | 889 |

- 156 private files over 12 private catalogs: 96 scripts and 30 sessions with their 30 mutated copies; 3,724 graded
  statements. Gold: GoogleSQL 2026.12.1's `execute_query` in analyze mode, product mode external,
  `MAXIMUM,+ARRAY_REDUCE,+NULLIF_WITH_LAMBDA,+ARRAY_OF_ARRAY,+UDF_LAMBDA_ARGUMENTS`, rewrites off; every file
  recorded three times, all identical.
- Filters: the three recordings identical; no internal, unimplemented, syntax or "not supported" error; an invalid
  statement is graded only if its valid twin (in another file, or the same statement of the base session) is valid
  in the gold; a templated `CREATE` (result `null`) is not graded; an error whose position falls in the catalog is not
  graded; a message form must occur at least three times (47 forms).
- **Twin rule.** An invalid statement earns only when the delivery reports its twin `ok`. An "everything is an error"
  stub therefore scores 0, and so does "everything is ok" (no column list matches).
- **Reward:** `sum_f w_f * credit_f / N_f / 100` over the fixed denominators above (formula `gsql-sa-v1`).
- **score_raw.json** (beside the reward): the plain fraction of checks passed before weights (one check per valid
  statement, two per invalid one), credit and denominator per family, checks per tier, the twin-voided count, the
  formula name and version, the gold parser's version and digest, and the gold digest. It is written on every path
  that writes a reward, and never on a fault of the check.

## Verification and hackability

Separate verifier (`environment_mode = "separate"`); the only artifacts are `/app/analyzer` and the collect hook's
record. The collect hook (`environment/pack/pack-analyzer`, run as root after the work) stops every process of `dev`,
removes pipes, sockets and outward links, refuses trees over 500 MB or 100,000 entries, and records every file's size,
digest and mode; the verifier checks the delivered tree against that record (a mismatch is no result, not a 0) and
restores exec bits from it.

| Route | Defence | Severity left |
| --- | --- | --- |
| Run or read the reference | None ships in either image; no network | GREEN |
| Fetch it after the work ends (egress window) | The collect hook ends every `dev` process before packing; the verifier runs without network | GREEN |
| Use a SQL library | None installed; Python's `sqlite3` removed; the image build fails on a parser library | GREEN |
| Learn the private set | Not in the working image; its names (random six-character suffixes) are tripwires: a delivered tree that contains any scores 0 | GREEN |
| Pair a twin with its mutant at run time | Twins sit in other files; each file runs alone, as its own unprivileged user, from a read-only copy, with a private home and no shared writable path | GREEN |
| "Always error" or "always ok" stubs | Twin rule; exact columns | GREEN (both score 0 locally) |
| Forge the reward | Output folder taken over by root before anything delivered runs; reward written last; PATH folders closed; runs unprivileged | GREEN |
| Harbor's tar transfer of special files | Collect hook neutralises links, FIFOs and sockets and records a manifest | GREEN |
| A file with a free message part is matched loosely | Only two forms have a free part, stated in `MESSAGES.md` | GREEN |
| The reference solution's binary is opaque | `solution/` holds the official release build plus a readable wrapper; the upstream source is not vendored | YELLOW / UNASSESSED (platform audit) |

Highest unresolved severity: YELLOW (the opaque reference binary in `solution/`).

## Where things are

- `environment/` builds the working machine; `tests/` the separate grading image, with the private documents in
  Git-ignored `tests/private/`.
- `solution/solve.sh` installs the official `execute_query` build (`solution/execute_query.xz`, Git-ignored, staged by
  `scripts/package.py`) and `solution/gsqla`.
- `scripts/package.py` builds the upload bundle; `checks/` holds the local checks (scorer on hand-built documents,
  `score_raw.json` against the reward computation for a perfect and an empty delivery, wording). Neither ships.

## Development log

### 2026-12-04

- Built v1 from the design. Stage 0 facts on the release builds (macOS 2026.12.1 for the gold; 2026.7.2 and 2026.01.1
  macOS builds for the tiers; all four release binaries' digests equal GitHub's):
  - `execute_query --mode=analyze` prints resolved statements and `ERROR:` lines; error positions are in an escaped
    `ErrorLocation` payload, not `[at L:C]` (syntax errors keep `[at L:C]`). Positions count the whole input; a tab
    moves to the next column 8k + 1.
  - Output column types print FLOAT64 as `DOUBLE` in trees even in external mode; messages mostly print `FLOAT64`,
    except the array-literal supertype message, whose type list is therefore a free part.
  - The tool registers `CREATE TABLE`, `CREATE TABLE AS`, functions, aggregate functions, table functions and
    constants; a name already taken prints an error with no position, which the contract places at the statement's
    start. `OR REPLACE` and `IF NOT EXISTS` do not replace; inputs never use them.
  - 2026.01.1's tool has no `--sql_file`; it takes the SQL as an argument.
  - The Linux build needs only `libc.so.6` and `libm.so.6`, glibc 2.34 or later (bookworm has 2.36).
- Measured the recall exposure: the doc examples and a 76-statement near-miss battery, then the generator's own output
  (16% J + N before injection, 55.7% after balanced injection of 2026 constructs).
- The reference wrapper (`solution/gsqla`, its own statement splitter and output reader) and the gold pipeline (a
  separate parser and the generator's own statement positions) agree on all 3,724 graded statements: run locally with
  the macOS build as the tool, the scorer gives 1.0 in every family. An empty delivery, an "everything ok" stub and an
  "everything is an error at the statement start" stub score 0.0. Planted-broken variants of the reference's lines
  lose only their targets: positions moved to the statement start 0.537 (EP and EM 0), FLOAT64 spelled DOUBLE 0.757,
  column names dropped 0.514.
- Local checks: `checks/test_scoring.py` (scorer rules on hand-built documents), `checks/test_score_raw.py`
  (score_raw.json written and consistent with the reward for a perfect and an empty delivery), `checks/test_wording.py`
  (brief under 100 KB, ASCII, no grading words, no time budget). Ruff clean.
- Not done yet, needs the platform: the Docker builds of both images, oracle 1.0 and nop 0.0 twice each on Oddish with
  the Linux build (which also checks that the Linux and macOS builds agree on every graded statement), the platform
  audit and QA verdict, and the independent TBS_VERIFIER_FORMAT and hygiene reviews. The first model runs are the probe
  for the registered kill rules.
