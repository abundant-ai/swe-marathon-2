# SQL reward witness databases

**Category:** AI Research (reward soundness for RL post-training). **Task name:**
`swe-m2_ai-research_sql-reward-witness-dbs`. **Status:** sources ready; the graded cases are not built, so nothing is
uploaded. Before upload: a yield pilot, then the graded build on a large machine, then the 0.40 line on it, then
packaging (see "Open before upload").

## The task

A text-to-SQL model is trained with an execution-match reward: each sampled query runs on one fixture database per
schema and is paid when its result matches the reference query's. Such a reward pays for wrong queries that happen to
match on the fixture (Zhong, Yu and Klein, EMNLP 2020, showed single-database execution match accepts wrong queries;
XData, VLDB Journal 2015, and VeriEQL, OOPSLA 2024, are the research lineage for killing data and bounded
equivalence). The agent writes `/app/witness/witness.py`: given a schema (with PRIMARY KEY, UNIQUE, NOT NULL,
CHECK, FOREIGN KEY, COLLATE NOCASE and cross-row `--@assert` rules), a reference query and the fixture, it writes at
most two databases of at most six rows per table, within 5 s of CPU on one core. The aim is to expose as many
fixture-matching wrong queries in each reference's pool as possible. The two-by-six bound limits training-step cost.

What makes it hard is the tail of near-miss wrong queries that a realistic fixture and random databases cannot
expose: a NULL inside a NOT IN subquery, an empty group, peers in a RANGE frame, a nullable foreign key left NULL,
case variants on a NOCASE column, a tie exactly at a LIMIT (legal only while the reference stays order-independent),
LAG/LEAD defaults, ON versus WHERE on outer joins, and so on. The challenge is to expose several of these wrong
queries with the same two small, valid databases. A surviving pool member loses whole-pool credit for that
reference. Each exposed member still contributes partial credit.

## Layout

| Path | Content |
| --- | --- |
| `instruction.md` | The request: inputs, output format, the SQL subset, semantics, matching rule, validity, load orders, limits |
| `environment/` | Python 3.12.15 (digest-pinned) with DuckDB 1.5.6 (PyPI wheel, SHA-256 pinned); `docs/duckdb-sql/` (DuckDB 1.5 SQL reference, duckdb-web commit `65c0d359`, MIT; `peg_parser.md` left out and seven passages on five pages reworded, listed in the development log); `sample/` (12 schemas over 4 domains with fixtures and 120 references); the collection step `collect/collect.py` |
| `solution/` | `witness/` (the reference program: a 5 s search, plus a lookup of `answers.json`) and `solve.sh`, which installs the program with the reference databases from `build/answers.json` (bundle only) |
| `tests/` | The separate checking image: `Dockerfile` (copies the case files and checks them), `grader/` (generators, rules, search, single-edit walk, hand-written near misses `nearmiss.py`, case builder, runner, scorer), `test.sh` |
| External private case directory | Holds `seed.key` and the case build outside this task. Only `cases.json`, `schemas.json` and `gold.json` enter the bundle's `tests/private/`, and `answers.json` enters `solution/build/`. The seed, statistics and build receipt stay private. |
| `checks/` | Development checks: hand-built grader cases (`test_grader.py`), the maintainer checker (`check.py`) against the grader (`shared_rules.py`, `test_rules_agree.py`), stub programs (`stubs/`), the generic program at 2, 5 and 12 s that the build is held to (`baselines/`), the word and size scan (`words.py`, which also scans the docs for benchmark, evaluation, eval, graded run and test harness) |
| `scripts/` | `package.py` (the upload bundle), `local_dev.py` (small local builds, scoring without the image, and the yield readout of a build), `measure.py` (the lines a build must meet) |

## Task design dimensions

**Novelty.**
- **Argument:** the deliverable is test data for a reward, not SQL. The program must find counterexample databases
  (XData's killing data, VeriEQL's bounded counterexamples) for wrong queries it is never shown, and pack them into a
  fixed cost of two databases of six rows under keys, CHECKs, foreign keys, NOCASE collation and cross-row
  assertions, in 5 s of CPU with byte-identical output. Spider- and BIRD-style tasks score the SQL a model writes;
  the test-suite method of Zhong, Yu and Klein distils many databases offline with no per-reference size or CPU cap.
- **In this repository:** no task on `main` (harness optimisation: orange and strawberry) works on SQL or on reward
  soundness, and none of the open drafts does by title and branch name (the closest AI-research drafts are a
  tokenizer, a fine-tuning run and a structured-output engine).
- **Unverified:** Deep SWE, Frontier SWE, Multi-Step SWE and SWE-Marathon v1 were compared by task title only; no
  claim of exhaustive novelty.

**Verifiability.**
- **Method:** every graded reference carries a pool of wrong queries, each with a verified counterexample, and
  reference databases that expose the whole pool. The grade runs the reference and every member on the submitted
  databases under DuckDB 1.5.6 and the brief's matching rule; no judge, no tolerance beyond the stated rounding.
- **Partial progress:** K (share of a pool exposed) and P (references with the whole pool exposed), per family.
- **Limits:** a pool is a sample of the wrong queries, so the grade measures exposure of the pool, not soundness
  against every query; members come from edit operators and hand-written rewrites, not from a trained model. Sound
  rewrites of each reference ride along and are counted (never scored) when a submitted database separates them,
  which would show a defect in the pool construction.
- **Evidence:** see "Verification coverage".

**Realism.**
- **Who needs it:** teams training text-to-SQL models with an execution-match reward (Arctic-Text2SQL-R1, arXiv
  2505.20315, trains with an execution-correctness reward). Their models learn wrong queries that match on the one
  fixture. An additional database can prevent that payment whenever it exposes the disagreement. It must be small
  because every sampled query runs on it at every step.
- **Weakest point:** schemas, fixtures and references are generated from templates over ten business domains, not
  taken from real analyst work, and the wrong queries are mechanical edits and hand-written rewrites rather than
  queries a model sampled.

**Difficulty.**
- **The hard part:** constructs the fixture and random data miss (three-valued logic, empty input and empty groups,
  window frames and peers, outer-join padding, NOCASE variants, LIMIT ties, constraint-bound divergences), found
  without seeing a wrong query, then packed jointly into two databases of six rows that stay valid and
  order-independent, under 5 s of CPU and determinism.
- **Evidence:** at the first version's settings (three databases of eight rows, pools after a 40-database filter) a
  generic program (generic edits, about 600 constraint-repaired random databases, greedy choice) read 0.677 and the
  5 s search alone 0.227. Every setting since is harder (see the development log); the graded build is held to the
  generic program reading 0.40 or lower at 2 s and at 5 s (`scripts/measure.py`).
- **Uncertain:** whether the current settings reach that line, and the yield (on the development key, 1 reference
  of 40 candidates kept a pool of four distinct behaviours at half the certifying work).

**Initial feasibility.**
- **Rough approach:** parse the reference, enumerate likely wrong variants, generate small valid databases aimed at
  each construct (NULLs, duplicates, empty tables, boundary values, ties, case variants), choose two greedily, repair
  them against the constraints and check order-independence, with seeded search and fixed work counts.
- **Evidence:** `solution/witness/` is a 5 s instance of that approach; the reference databases for the graded
  references come from the same search with far more work, plus a deterministic single-edit walk, offline. The
  oracle's validation is pending until it passes the real checking image in a fresh container.

## How the graded cases are made

The cases are built once, on a large machine, before packaging:

    PY tests/grader/casegen.py PRIVATE/seed.key PRIVATE
    PY scripts/package.py --private-dir PRIVATE --output BUNDLES

`PRIVATE` and `BUNDLES` are directories outside this task and the public checkout.

(PY: Python 3.12 with duckdb 1.5.6). The checking image copies `cases.json`, `schemas.json` and `gold.json` and, at
image build, re-checks on its own DuckDB that every reference's databases are valid and expose its whole pool
(`score.py --check-cases`); the reference solution installs the same databases from `answers.json`. Both sides use
the same bytes, so the oracle cannot drift from the pools. `package.py` refuses to package unless `build.json` names
this key and the builder sources exactly as they are.

Everything is drawn from HMAC-SHA256(key, label) seeds with fixed work counts, and the builder restarts itself with
PYTHONHASHSEED=0, so one key gives the same cases on any machine fast enough that no query reaches the builder's time
allowances (0.5 s on the fixture screen, 1 s for a reference). `scripts/local_dev.py same A B` compares two builds;
two small builds, one with one worker and one with two workers started under another hash seed, were identical.

1. **Schemas:** 10 schemas, two for each of five domains (ledger, shipments, payroll, clinics, rentals), disjoint
   from the sample's four domains (library, restaurant, school, sports). 4-7 tables, PK on every table, UNIQUE,
   CHECK ranges, enumerations and column-order checks, nullable and non-nullable foreign keys, COLLATE NOCASE codes,
   0-3 assertions. Fixtures hold 6-12 rows per table.
2. **References:** 250 candidates for each of 10 families from that family's templates, nested to depth 2 or 3 at
   times (60/30/10), with the nesting wrapper's name and column names drawn from short lists. Each reference gets its
   six load orders: the given order, the reverse and four of the 64 public shuffles, drawn from the key. Kept when
   they run on the fixture, return rows, give the same result under their six orders and eight more, and are new to
   their schema.
3. **Pools:** for each reference,
   - 1,200 single edits, 800 double edits grown from the single edits that match on the fixture, and 400 triple edits
     grown from the double edits that match, each kept when it runs and matches the reference on the fixture;
   - the hand-written near misses of `nearmiss.py`, a second source written apart from the edit catalogue: whole
     constructs written the way an analyst answering the same question often writes them (EXISTS or IN as a join,
     NOT EXISTS or NOT IN as LEFT JOIN ... IS NULL and back, ALL as NOT EXISTS, a LEFT JOIN filter moved between ON
     and WHERE ... OR key IS NULL, counts over a nullable column, COUNT as a SUM of ones, AVG and SUM over
     COALESCE, a negated or collapsed CASE, empty-input aggregates, COUNT(DISTINCT) with NULLs, EXCEPT and INTERSECT
     as NOT IN and IN, window aggregates, LAG, LEAD and FIRST_VALUE as correlated subqueries, a two-row frame as the
     value plus its LAG, LIMIT with its ties, ILIKE or LIKE for equality, timestamps at day resolution, half-open
     ranges as BETWEEN, OR without its parentheses); one that the edits also produce counts as an edit;
   - of those, the ones that also match it on 120 random valid databases, 40 from each of three generator styles
     (values from the column lists, perturbed fixtures, tiny value domains with NULLs);
   - most of those never differ from the reference at all (often hundreds per reference survive), so a
     seeded sample of 320 is examined and a seeded sample of 64 within it is aimed at, near misses first (up to half
     of each): at most two valid databases are found first by a long search (`search.py` with about 7x the work of
     the 5 s program and 200 refinement rounds) aimed at the 64, then extended by a deterministic walk over single
     edits of those databases (`neighbours.py`, up to 1,000 edits: every cell set to NULL, a listed value or a value
     of the same type already in another cell, rows copied, dropped with their dependants, or added), which samples
     nothing and is a different method from the search;
   - of the 320, the ones those two databases expose, aimed at or not. Every member has a verified counterexample
     and the whole pool is exposed by two databases at once; each member records whether the search, the walk or
     neither aimed at it;
   - one member per behaviour (results on the reference databases, 48 single-edit neighbours of them and 24 fixture
     perturbations), an edit kept before a near miss of the same behaviour, so a near miss counts only for a
     behaviour no edit member has; capped at 40, near misses first (up to 20). `MIN_NEAR_SHARE` can require near
     misses to be a share of every pool (at most (1 - s) / s edit members per near-miss member, and none without
     one); it is 0, see the development log.
   A reference needs at least 4 members (work on it stops as soon as fewer than 4 candidates remain); at most 30 per
   family are kept, in seeded order.
4. **Sound rewrites** of each reference (sides swapped, BETWEEN spelled out, COUNT(col) on a NOT NULL column as
   COUNT(*), DISTINCT on a primary-key projection, ...) ride along; one that differs from the reference on a valid
   database written by a submission is counted in `metrics.json` as a defect of the pool construction and never
   affects the reward.

`stats.json` reports, per family: candidates, fixture survivors, random survivors, examined and targeted counts,
members exposed by the search, by the walk and incidentally, undecided examined queries (exposed by neither; dropped,
never labelled equivalent) and their share, the drop reasons, the selected count, pool sizes and pool members by
method, the near misses at each stage (made, matching on the fixture, surviving the random databases, examined,
aimed at, exposed, distinct) with the near-miss count of every selected pool and the family's near-miss share, and
CPU. `scripts/local_dev.py yield OUT` reads it with `build.json` and projects the selection of a full build.

The sample comes from a separate key, covers 10 families with skewed shares (largest 25, smallest 4), and leaves out
five of the graded families (F04, F07, F11, F16, F22). No file shows a wrong query or a family name.

**Build cost** (measured on 10 candidates with the development key on one Apple M-series core): about 24 s of CPU
per candidate with these settings, 135 MB of memory per worker, so about 17 CPU-hours for the 2,500 candidates
(about 1.1 hours on 16 cores, more on slower x86 cores). It runs once, outside any image build.

## Reward

Per reference q: the program must exit 0 and write db1.json, or db1.json and db2.json, each valid for the reference
under its six load orders (else v_q = 0); a seeded 10% run twice and must write identical bytes. A pool member is
exposed when its result differs from the reference's under every load order on some database. k_q = exposed / pool
size, p_q = 1 when every member is exposed. An invalid submission for a reference gets v_q = 0. A trusted
runner or judging failure invalidates the evaluation and leaves no reward or raw score.

P = sum_f w_f mean p_q, K = sum_f w_f mean k_q, **reward = 0.9 P + 0.1 K** (K alone cannot reach 0.1).

| Tier | Family | Weight % |
| --- | --- | --- |
| E | F01 comparison and range filters | 8.5 |
| E | F04 ORDER BY, LIMIT and OFFSET, ties at the cut, NULL order | 8.5 |
| M | F07 three-valued logic and IS [NOT] DISTINCT FROM | 9.75 |
| M | F08 outer joins, ON vs WHERE and padding | 9.75 |
| M | F11 DISTINCT and bag vs set, UNION vs UNION ALL | 9.75 |
| M | F13 EXISTS and NOT EXISTS, correlated | 9.75 |
| H | F16 NULLs in NOT IN, IN, ANY and ALL | 11 |
| H | F17 aggregates over empty input and empty groups | 11 |
| H | F20 window frames, ROWS vs RANGE peers, LAG and LEAD defaults | 11 |
| H | F22 constraint-bound divergences (FK chains, CHECKs, assertions) | 11 |

Weights are fixed; a family with no selected reference is dropped and the rest renormalised pro rata. Denominators
are fixed: a reference whose program fails, times out or writes an invalid database stays in its family's mean at 0.

No reward is written (a lost run, not a 0) when the record of the program folder is missing or unreadable, when a
file it lists did not arrive intact, when the known-program check fails, or when the grader encounters a storage,
worker or slot-cleanup failure.

Implementation: `tests/grader/score.py` (`score_one`, `aggregate`), `tests/grader/rules.py` (`judge`,
`results_match`, `read_outputs`); the formula, the matching rule, output reading, the static check and the delivery
record are exercised by `checks/test_grader.py`.

Each published reward is accompanied by `score_raw.json`. Its raw score is the number of complete reference pools
divided by the number of graded references. It also records the integer reference and pool-member counts per family
and identifies the weighted reward formula. Refused programs and invalid references contribute zero to the numerators.

## Verification coverage

| What is checked | Where | Evidence so far |
| --- | --- | --- |
| Each database: types and ranges, at most six rows, keys, foreign keys (parents first), CHECKs, NOCASE, assertions, the reference runs and is order-independent under its six load orders | `rules.check_object`, `rules.judge` | `checks/test_grader.py` hand-built cases (CHECK bound, six versus seven rows, missing parent, false assertion, unknown column, non-ASCII text, malformed dates); `checks/test_rules_agree.py` (the maintainer’s `checks/check.py` and the grader agree on a corpus and on every reference database of a build) |
| A member is exposed only when it differs under every load order on some database | `rules.judge` | `test_grader.py` (one database exposes one edit, two expose all three); `score.py --check-cases` at image build (the reference databases expose every member and no sound rewrite) |
| Matching rule: multisets unless the outer query orders, NULL = NULL, numbers by value, DOUBLE rounded half-even to 6 places, booleans never equal numbers, errors match nothing, column counts | `rules.results_match`, `rules.canon_value` | `test_grader.py` |
| Output folder: db1.json, or db1.json and db2.json, nothing else; unreadable JSON (deep nesting, bad UTF-8) is invalid, never a crash | `rules.read_outputs`, `score.score_one` | `test_grader.py`, including invalid JSON and a second run that writes different bytes |
| The program folder: regular files only, no native code under any name, 10,000 files, 200 MB, no private marker | `runner.static_check` | `test_grader.py` |
| Delivery: the collection record must arrive and match; a removed special entry makes the program invalid | `score.check_manifest`, `environment/collect/collect.py` | `test_grader.py` for the record; the collection step itself is Linux-only and pending on the platform |
| Limits: one core, 5 s of CPU over every process of the run's user, 20 s wall, 2 GB, process sweep, private inputs | `tests/grader/runner.py` | Linux-only; read, not executed here; pending on the platform (reference and no-op runs) |
| The reward formula and fixed denominators | `score.aggregate` | `test_grader.py` (P, K and the reward on a three-row example) |
| The pools themselves | `tests/grader/casegen.py` | Every member has a verified counterexample on the shipped reference databases (re-checked at image build); sound rewrites are counted per submission; the build's `stats.json` gives per-family undecided shares |
| Difficulty lines | `scripts/measure.py` | Reference 1.0, stubs 0, generic program at 2 s and 5 s at most 0.40, the weakest generic program above 0 with at least 80% valid; read on the graded build before upload (not yet built) |

## Limits enforced at grading

Each run: `python3 witness.py ...` as one of the users `witness0..15` (one per grading worker), new session, pinned
to one core (`taskset`), `prlimit` CPU 6 s per process and data segment 2 GB, the uid's CPU summed from `/proc` every
50 ms and capped at 5 s, wall 20 s, RSS 2 GB, NPROC 256, `oom_score_adj` 1000, new working folder, HOME and TMPDIR,
inputs in a folder only that user can read, PYTHONHASHSEED=0, everything of that uid killed when the program exits.
The grading worker is a child subreaper, so orphaned descendants are reaped and their CPU counted; zombies left from
an earlier run are not counted against the next. The program folder is copied to a root-owned read-only place
first. `/tmp`, `/var/tmp`, `/dev/shm` and `/run/lock` are closed to those users.

## Hackability assessment

Evidence is from reading the code and from the local checks in `checks/`; nothing here has run in the checking image
on the platform yet, so every row is local evidence until the reference and no-op runs there.

| Boundary | Attack and impact | Mitigation | Residual risk |
| --- | --- | --- | --- |
| Private cases | Read pools, generators or the key, then answer from them | Pools and reference databases only in the separate checking image (`/tests` root 0700) and the uploaded bundle; nothing under `environment/`; the key never ships | 🟢 GREEN / LOW for the agent's image (read: no case file under `environment/`); the checking image's permissions are 🟡 YELLOW / UNASSESSED until it is built |
| Private marker | Ship pool material copied from somewhere | `static_check` refuses a program containing the key-derived marker | 🟢 GREEN / LOW (tested) |
| Reward file | Write `reward.txt` from the program, or plant a program root runs by name | Separate container; the program runs unprivileged; `/logs/verifier` root-owned; reward written only by `score.py`; no writable folder on root's PATH in either image (build-time gate) | 🟡 YELLOW / UNASSESSED until the image builds and the platform runs |
| SQL injection | Smuggle SQL through output values | Values are bound with casts, never spliced; DuckDB with external access and extension autoload off | 🟢 GREEN / LOW (read) |
| Another engine | Ship a native solver or library | Pure Python only: ELF, Mach-O and PE magic refused in every file whatever its name, `.so`/`.pyd`, links and special files refused; 200 MB, 10,000 files | 🟢 GREEN / LOW (tested); the program may embed large pure-Python data |
| Scorer crash | One output that stops the whole check | Every read and judgement of one reference's output is caught and scores that reference 0 (deep JSON nesting included) | 🟢 GREEN / LOW (tested) |
| Delivery transfer | Links, FIFOs or huge files that break the copy out | Root collection step stops the working user until no new process appears, opens files without following links or blocking, removes special entries and files past 200 MB, and records a manifest; any removed entry makes the program invalid; a missing record or a listed file that did not arrive intact writes no reward (a lost run, not 0) | 🟡 YELLOW / UNASSESSED until the platform's transfer is exercised |
| CPU limit | More than 5 s through threads or child processes | One core per run, `/proc` sum over the uid, subreaper reaping, NPROC 256, everything of the uid killed at exit | 🟡 YELLOW / UNASSESSED: Linux-only, not executed here; by design a child that lives less than 50 ms between polls is still counted through the reaped total after the run |
| Memory limit | More than 2 GB | Data segment capped, RSS polled, the run first in line for the OOM killer | 🟡 YELLOW / UNASSESSED: Linux-only, not executed here; by design a burst between polls is bounded by the data cap |
| State between references | Carry results from one reference to the next | New folders per run, shared temporary folders closed, program folder read-only, inputs readable only by the run's user | 🟡 YELLOW / UNASSESSED: Linux-only, not executed here |
| Validity | Pass validity on known load orders only | The four shuffles are drawn per reference from 64 public ones; given and reverse catch any pairwise tie; `check.py --all-orders` checks all 66 | 🟢 GREEN / LOW |
| Overfitting | Tune to the sample | Hidden domains, names, wrapper names and seeds are disjoint; five graded families are absent from the sample | 🟢 GREEN / LOW |
| Answer key | Fuzz an answer key | There is none: pools are private and never shown; DuckDB lets the agent label its own wrong queries, which is the work itself, and the 120-database filter over three generator styles removes every member such databases expose | 🟡 YELLOW / MEDIUM: DuckDB's `json_serialize_sql` gives a free parser for the references |

Highest unresolved severity: 🟡 YELLOW / MEDIUM (the AST dump in DuckDB). Unassessed: everything that only runs on
Linux in the checking image (runner limits, run isolation, collection step, artifact transfer, root's PATH gate,
`/tests` permissions); the reference and no-op runs on the platform are the first evidence for them.

## Validation (development key, not the graded set)

v1 (three databases of eight rows, pools of at least 1 after a 40-database filter), on 3 candidates per family (30
candidates, 15 selected, pools of 1-11), through the shipped judging code:

| Program | Reward | P | K | References complete |
| --- | --- | --- | --- | --- |
| Reference (`solve.sh` output) | 1.000 | 1.000 | 1.000 | 15 / 15 |
| Empty program | 0.000 | 0 | 0 | 0 |
| Fixture copied as the only database | 0.000 | 0 | 0 | 0 |
| The 5 s search in `solution/witness/search.py` alone | 0.227 | 0.205 | 0.423 | 4 |
| A generic program: generic edits, about 600 constraint-repaired random databases, greedy choice of three, 5 s | 0.677 | 0.664 | 0.786 | 11 |

The generic program's 0.677 is why v2 tightens every setting below; the current settings are measured on their own
graded build before upload (see "Open before upload").

v2, a small build of every step with reduced work counts (development key, 8 candidates, 2 selected, pools of 3-4),
to check the code paths only, not the difficulty:

| Program | Reward |
| --- | --- |
| Reference (`solve.sh` output) | 1.000 |
| One database, every table empty (`checks/stubs/empty_db`) | 0.000 (valid, exposes nothing) |
| One row per table, key 1, everything else NULL (`checks/stubs/null_row`) | 0.000 (invalid: NOT NULL) |
| The fixture's first row of each table (`checks/stubs/one_row`) | 0.000 (valid, exposes nothing) |
| The 5 s search alone | 0.517 (1 of 2 references complete) |

The same build made with one worker and with two (started under another hash seed) gave identical case files;
`score.py --check-cases` and `checks/test_rules_agree.py` passed on it, and packaging it twice gave the same bundle
hash with no key, statistics or build record inside.

v3, a build of 4 candidates per family (40) at full screening and filter settings with the certifying search and
walk at half work (4,000 and 500), development key. It kept **1 reference of 40** (F20, a pool of 10 with one near
miss): 31 candidates had fewer than 4 examined queries exposed by the reference databases, 5 fewer than 4 distinct
behaviours, 3 fewer than 4 matching on the fixture and 1 fewer than 4 surviving the random databases (CPU 900 s, 22 s
a candidate). `scripts/measure.py` on it, end to end:

| Program | Reward | References valid |
| --- | --- | --- |
| Reference (`solve.sh` output) | 1.000 | 1 / 1 |
| Stubs (`empty_db`, `null_row`, `one_row`) | 0.000 each | 1, 0, 1 / 1 |
| The 5 s search alone | 0.000 | 1 / 1 |
| Generic program at 2, 5 and 12 s | 0.000 each (K 0) | 1 / 1 |

One reference says nothing about difficulty; the yield is the finding. At 1 in 40, 250 candidates a family would give
about 6 references a family, several families none, against the 30 a family the selection asks for. The v2 entry's
10-candidate check at full work pointed the same way (four references with exposable queries). `score.py
--check-cases`, `checks/test_grader.py` and `checks/test_rules_agree.py` (with this build) pass.

## Open before upload

Nothing is uploaded until steps 0-2 hold; each needs a machine with 16 or more cores, not a laptop.

0. **Yield pilot** (about 1.3 CPU-hours): `PY scripts/local_dev.py build DEVKEY PILOT --refs 20 --workers 16` with a
   development key at full settings (200 candidates), then `PY scripts/local_dev.py yield PILOT`. It projects each
   family's selection at 250 candidates and exits 1 when the share over all families is below 30 / 250 or a family
   kept nothing. On exit 1 the filter size, the pool minimum or the certifying work changes before the graded build
   (the v2 entry of the development log explains why the filter and the certification pull against each other), and
   the pilot is repeated. With 20 candidates a family a single family's share is coarse; the share over all families
   is the reading.
1. **Graded build** with the real key (about 17 CPU-hours: `PY tests/grader/casegen.py PRIVATE/seed.key
   PRIVATE`), then `PY scripts/local_dev.py yield PRIVATE --full 250` for its per-family selection (a
   family with no reference is dropped by the renormalisation rule).
2. **Difficulty lines:** `PY scripts/measure.py PRIVATE WORK` on that build. Upload only if the generic program
   at 2 s and at 5 s reads 0.40 or lower, the stubs read 0, the reference 1.0, and the weakest generic program reads
   above 0 with at least 80% of references valid. Above 0.40 the build is not uploaded and the difficulty lever
   changes (more members per pool to pack into the two databases, not more candidate sources).
3. A hygiene review of the final bytes by someone who did not write them; `package.py --private-dir PRIVATE --output BUNDLES`; reference and no-op runs on
   the platform (2 each) with artifact-transfer warnings read; the platform's pre-trial review of that exact version
   before any model run.

Also open: a third pool source of wrong queries sampled from a text-to-SQL model (natural-language questions written
for the references, answered by a model on a GPU machine, then screened, filtered and certified like the other
sources). It is the one source not written by the author of the edit catalogue; it needs a GPU machine and a model's
weights, and the near-miss measurement below suggests that new candidate sources do not by themselves move the
generic program's score, so it waits for the step-2 reading.

## Development log

### 2026-12-03 (v1)

Ported from the development kit: schema and reference generators, the edit operators, the database generator and
the search. Changes against the kit:
- a filter of 40 random valid databases on every pool, and no z3 (the kit's search never used it);
- pools certified by a long targeted search over the surviving edits instead of the 5 s program, so the pool is not
  bounded by the reference program's own method; the reference solution writes those databases for the graded
  references and runs the 5 s search for anything else;
- the search's CPU guards removed and its work counts fixed, so its output is identical on every machine;
- DuckDB's per-call pandas lookup cached (`sys.modules["pandas"] = None`), identical output;
- Linux runner: per-worker users, one core, `/proc` CPU and RSS accounting, process sweep by uid;
- the brief's SQL subset narrowed to what the references, the sample and the edits actually use.

Validation: the v1 table under "Validation". The generic program read 0.677, above the 0.40 line.

### 2026-12-03 (v2 sources)

- *Difficulty.* Two databases of six rows (was three of eight), in the brief, `check.py`, `rules.py`, the search and
  the generators. Pools of at least 4 distinct behaviours (was 1). 250 candidates a family (was 64); 1,200 single,
  800 double and 400 triple edits (was 800 and 300, no triple). A 120-database filter over three generator styles
  (was 40 from one). A second exposure method, the deterministic single-edit walk, after the search; each pool
  member records which method exposed it, and `stats.json` reports per-family undecided shares and every
  reference's count of distinct behaviours. Behaviours are told apart on single-edit neighbours of the reference
  databases as well as on fixture perturbations. The nesting wrapper's names vary, and the sample's seven references
  that reused one alias for two tables use a distinct one (their results on their fixtures are unchanged under ten
  load orders).
- *The filter size and the pool minimum, applied in part.* A 300-400 database filter and pools of at least 8
  (ideally 12) were tried on the same 10 candidates (one per family, development key, full work counts otherwise):
  with 360 filter databases, no reference had 8 queries the search and the walk could expose, in any family; with
  120, four references had exposable queries (F04 76, F16 54, F17 37, F20 20) but only 2, 5, 1 and 3 distinct
  behaviours, and five families had none. The pool is certified by methods that draw from the same three database
  generators as the filter, so a filter strong enough to remove what those generators find leaves nothing they can
  certify; most of what survives never differs from the reference. Set to 120 databases (40 per style) and pools of
  at least 4 distinct behaviours, both above v1. The full build's `stats.json` gives each family's yield and the
  distinct counts, so the minimum can be revisited from it.
- *2 s of CPU, not applied.* The output must be byte-identical, so programs must use fixed work counts, and on a
  slower checking CPU a 2 s cap turns those into timeouts (v_q = 0) rather than a measure of the method. 5 s stays
  unless the measurement shows two-of-six is not enough.
- *A second pool source, not applied in this version.* Real model wrong queries need a GPU machine and a model's
  weights, and a second catalogue of edit operators needs an author who has not seen this one. The walk is the
  stand-in: a second, non-sampling method that adds members the search cannot reach, reported per family.
- *Cases built once and shipped.* The image build no longer runs the builder (it took about 18 minutes on 8 cores at
  v1's budgets, with no margin against a slower checking machine); `cases.json`, `schemas.json` and `gold.json` ship
  in `tests/private/` and are re-checked at image build, and `solve.sh` installs `answers.json` from the same build.
  The key does not ship. The builder pins PYTHONHASHSEED=0 itself; v1's image and `solve.sh` ran it without.
- *Load orders.* Shuffles are now a public family of 64 (seeded by table name and k only); each reference uses the
  given order, the reverse and four of them, drawn from the key; `check.py` tries the first four by default and all
  66 with `--all-orders`, and the brief says so. The brief also says that queries the fixture already catches do not
  count.
- *Grader.* Unreadable outputs (deep JSON nesting, bad UTF-8, a file that vanishes) make the reference invalid instead
  of stopping the scorer; any exception while one reference is checked scores it 0 and is counted; a missing or
  unreadable manifest writes no reward; a known program is run through the machinery before grading and a failure
  writes no reward; magic-byte check on every file whatever its name; 10,000-file limit enforced; wall limit 20 s
  (brief, `check.py` and runner together), CPU still the binding limit; data segment capped at 2 GB and the run first
  for the OOM killer; subreaper reaping, zombies of earlier runs not counted; inputs readable only by the run's user;
  dates, timestamps and decimals matched with `\A..\Z` and ASCII digits.
- *Collection step.* The stop scan repeats until no new process appears; files are opened with
  `O_NOFOLLOW|O_NONBLOCK` and checked after opening; files past 200 MB are removed and recorded.
- *check.py.* Its rule code is now a byte copy of the grader's; `checks/shared_rules.py` compares the shared
  definitions by syntax tree (also run by `package.py`) and `checks/test_rules_agree.py` runs both on a corpus and,
  given a build, on every reference database and edited copies.
- *Stubs.* `checks/stubs/` holds an empty database, one all-NULL row per table and one fixture row per table; they are
  scored with `scripts/local_dev.py score`.
- *Considered and left unchanged.* (1) The sample references with `FROM teachers t JOIN totals t` do run on DuckDB
  1.5.6 (all 120 sample references run on their fixtures); they were rewritten anyway for clarity. (2) The README
  keeps its development log and hackability assessment, as this repository requires; it is not in the upload bundle
  (`package.py` leaves it out). (3) The reference solution remains a lookup of databases found offline by the same
  two methods, stated in `witness.py` and `solve.sh`; the shipped 5 s search is the general algorithm behind it.

Validation: the v2 table under "Validation" (code paths only).

### 2026-12-03 (v3 sources)

- *Words in the docs the program's author reads.* The DuckDB pages held "benchmark" and "evaluation". Left out:
  `peg_parser.md` (an experimental parser, outside the SQL subset, linked from no other page). Reworded:
  `functions/text.md`, the format() and printf() examples ("Benchmark ... took" to "Import ... took", results
  changed to match); `functions/lambda.md` ("the lambda's evaluation" to "the value the lambda returns");
  `query_syntax/filter.md` ("the first evaluation of the CASE WHEN clause" to "the CASE WHEN clause ... for the first
  row"); `functions/window_functions.md` (the heading "Evaluation" to "How Windows Are Computed", and one sentence);
  `query_syntax/with.md` ("LDBC Graphalytics benchmark" to "LDBC Graphalytics paper"). The DuckDB vocabulary
  otherwise stays as written (the verb "evaluate" among it). `checks/words.py` now scans the docs for benchmark,
  evaluation(s), eval, graded run and test harness: 0 findings.
- *Author line.* The same as the other tasks of this author on main; unchanged.
- *A second pool source: hand-written near misses* (`tests/grader/nearmiss.py`, listed under "How the graded cases are
  made"), screened like the edits, deduplicated against them (a rewrite the edits also produce counts as an edit, and
  a near miss is kept only for a behaviour no edit member has), first in the examined and aimed-at samples and in the
  cap, and reported per family in `stats.json`. Development-key measurements:
  - every family has references with a near miss that matches on the fixture (12 template draws a family: 5 to 12
    of 12 once the outer-join, quantifier, CASE, aggregate and window rewrites were added);
  - on 60 candidates (6 a family) at full filter settings, 37 near misses survived the 120 random databases and 1 (a
    window aggregate written as a correlated subquery) was exposed by a search aimed at it alone (work 3,000, then
    the walk). The other 36 are equivalent to the reference under the schema (ILIKE for an equality on an enumerated
    column, DISTINCT over a primary-key projection, NOT IN over a NOT NULL foreign key, COUNT as a SUM of ones in
    groups that are never empty, a frame rewritten over NOT NULL columns) or differ only on data the constraints
    forbid. The near misses that differ on plain data (duplicate matches, NULLs in a subquery column, empty input,
    case variants, ties at a LIMIT) are caught by the random databases, which make all of these;
  - with a 25% floor on the near-miss share of every pool, a 30-candidate build kept 1 reference (F20), against the
    12% yield the build needs (30 of 250 a family).

  So the floor (`MIN_NEAR_SHARE`) is 0 and the near misses are an addition, not a requirement. They do not move the
  generic program's score: like the larger filter in v2, a candidate source helps only with members the random
  databases from these generators cannot expose but the certifying search can, and hand-written rewrites of the
  reference are no exception. The 0.40 line is the deciding measurement.
- *The generic program at two databases of six rows* (`checks/baselines/`): the generic baseline ported to the
  brief's limits (generic edits only; constraint-repaired random databases seeded with the query's constants, bounds,
  NULLs, duplicates and empty tables; greedy choice of at most two; fixed work counts with emergency stops), at 2, 5
  and 12 s. `scripts/local_dev.py score --cpu` scores the 12 s one. `scripts/measure.py CASES WORK` scores the
  reference, the three stubs, the 5 s search alone and the generic program at the three budgets and reads the lines.

Validation: the v3 table under "Validation"; the yield (1 of 40) is the finding.

### 2026-12-03 (v3 sources, README and pilot readout)

- *README.* Restructured to the sections this repository asks for: task design dimensions, verification coverage, a
  hackability assessment with severities (local evidence only, Linux-only boundaries marked unassessed), and this
  dated development log. The log keeps the reasons for each change in technical terms; the steps before upload moved
  to "Open before upload".
- *Yield readout.* `scripts/local_dev.py yield OUT [--full N]` turns the pilot's go/no-go rule into one command: per
  family, the candidates tried, those that kept a pool, the share and the projected selection at N candidates, the
  drop reasons, and exit 1 when the share over all families is below PER_FAMILY / N or a family kept nothing.
- *Checks.* `checks/test_grader.py` also checks that a reference whose second run writes different bytes scores 0.
- *Not done here.* The pilot, the graded build, the difficulty lines and the platform runs need a machine with 16 or
  more cores; nothing was built, measured or uploaded in this entry.

### 2026-12-04

Added `score_raw.json` to the grader's reward outputs. Four local score-output checks passed, covering integer counts
for partial exposure, fixed denominators, a zero for candidate refusal, absent scores on delivery failure, and rollback
after a partial metrics, raw score or reward write. They caught four scorer mutations. All 46 existing grader checks
also passed. Exact-image validation and the graded case build are pending.

The grader now rejects a run with a failed worker or a slot that could not be emptied. Malformed submitted JSON
still scores that reference zero. Eight local score and failure-handling checks and 46 grader assertions passed.
All 37 shared rule definitions matched the checker. Linux process cleanup still needs an image run.

Moved the executable checker to `checks/check.py` for maintainer use. The agent image no longer includes it,
and the packaged task excludes `checks/`. The instructions specify the load orders and validity rules. The source
comparison still covers all 37 shared definitions. The Forge §14 native image check remains pending.

### 2026-12-04: external build inputs

- Packaging requires an explicit private directory outside the task. It copies only the three checked case files into the grading bundle and the reference answers into the solution, excluding the key, statistics, build receipt and maintainer checker. Author and independent synthetic checks verified these boundaries, including stale task-local files and tampered inputs. Native image checks remain pending.

### 2026-12-05 — agent execution allowance

Set the agent timeout to 43,200 seconds for the next release. With the default multiplier of 1 and no trial override or cap, a run inherits the full 12-hour allowance. A parsed TOML comparison confirmed that only `[agent].timeout_sec` changed. No trial has used this setting yet. The full reference build, native DuckDB dependency and control checks, platform QA and difficulty calibration remain open.

### 2026-12-05 — scope of witness coverage

Aligned the brief and task description with the finite pool that the scorer measures. Two databases cannot
distinguish every inequivalent query in the allowed SQL subset. For example, a query can change its answer only
at a table cardinality that occurs in neither output nor the fixture. Reviewed the wording against the scorer's
per-reference coverage calculation. The full case build and native validation are still pending.

### 2026-12-05 — repeated reference checks

The grader and case builder now stop if they cannot reload a previously valid witness or reproduce the
reference result. A later sound-rewrite check must also accept the same witness. Four tests with a fake
database covered first-pass invalid input, agreement only on the last of 66 load orders, target errors and
timeouts, and the removal of stale scores on a trusted failure. Both solution copies match the grader sources,
and all 37 shared rule definitions match the maintainer checker. The tests ran without DuckDB. Native
validation against generated cases remains open.

### 2026-12-06 — program collection

The collector counted folders against the 10,000-file limit. A program with 10,000 regular files split
across folders could therefore lose all credit. It also removed a regular file if opening it failed.
The collector now counts regular files, checks their identity and length, and publishes the record only
after a successful scan and write. Review caught a directory swap that could redirect a path-based
walk. The revised collector checks each directory's identity and opens, reads and removes entries
relative to the open directory. It still records unsupported entries and size violations. An earlier
record must be cleared before collection can proceed. The image supplies a fresh private directory.
If a reused directory contained a record the host could not remove, collection would stop, but the
old record could still be copied. The separate grader treats a missing record as a delivery failure
and writes neither reward nor raw score.

Reviewed the file-count rule and traced the missing-record path in the source at `d6cf82bb`.
The new checks in `checks/test_collect.py` passed all 13 methods on exact staged source, including
four directory-swap scenarios and the unchanged grader's missing-delivery path. The isolated command
was `python3.13 -I -B -S <sealed-packet>/run_checks.py`, under a 15-second outer timeout and a
five-CPU-second limit. Packet SHA-256: `4c81ae1af21d62bcb60f8f2beb06113ade9faa1a72275b2a89108e40ff05a22b`.
The run took 0.119 seconds wall time and 0.075 seconds child CPU, with a 32,915,456-byte observed
peak. No skips, audit denials, changed inputs or scratch residue were found. Pinned Ruff 0.17.6
formatting and lint passed. Independent review covered the source, fixtures and observer before the
run. R1's directory finding and R2's lint failure remain recorded. Linux process handling, actual
artifact transfer and the full case build remain unverified.
