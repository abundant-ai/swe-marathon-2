# SQL reward witness databases

**Category:** AI Research (reward soundness for RL post-training). **Oddish task:**
`swe-m2_ai-research_sql-reward-witness-dbs`. **Status:** v1 built, not uploaded; the generic-baseline reading below says to calibrate before upload.

## The task

A text-to-SQL model is trained with an execution-match reward: each sampled query runs on one fixture database per
schema and is paid when its result matches the reference query's. Such a reward pays for wrong queries that happen to
match on the fixture (Zhong, Yu and Klein, EMNLP 2020, showed single-database execution match accepts wrong queries;
XData, VLDB Journal 2015, and VeriEQL, OOPSLA 2024, are the research lineage for killing data and bounded
equivalence). The agent writes `/app/witness/witness.py`: given a schema (with PRIMARY KEY, UNIQUE, NOT NULL,
CHECK, FOREIGN KEY, COLLATE NOCASE and cross-row `--@assert` rules), a reference query and the fixture, it writes at
most three databases of at most eight rows per table, within 5 s of CPU on one core, on which every query that
differs from the reference on some valid database gives a different result. The three-by-eight bound is stated as
the customer's training-step cost.

What makes it hard is the tail of near-miss wrong queries that a realistic fixture and random databases cannot
expose: a NULL inside a NOT IN subquery, an empty group, peers in a RANGE frame, a nullable foreign key left NULL,
case variants on a NOCASE column, a tie exactly at a LIMIT (legal only while the reference stays order-independent),
LAG/LEAD defaults, ON versus WHERE on outer joins, and so on. They must all be packed into three tiny databases that
satisfy every constraint and assertion, and one survivor left alive fails the whole reference.

## Layout

| Path | Content |
| --- | --- |
| `instruction.md` | The request: inputs, output format, the SQL subset, semantics, matching rule, validity, limits |
| `environment/` | Python 3.12.15 (digest-pinned) with DuckDB 1.5.6 (PyPI wheel, SHA-256 pinned); `docs/duckdb-sql/` (DuckDB 1.5 SQL reference, duckdb-web commit `65c0d359`, MIT); `sample/` (12 schemas over 4 domains with fixtures and 120 references); `tools/check.py`; the collection step `collect/collect.py` |
| `solution/` | `witness/` (the reference program: a 5 s search, plus a lookup of `answers.json` when present) and `solve.sh`, which runs the case builder from the private key, stores the reference databases in `answers.json` and installs the program |
| `tests/` | The separate checking image: `Dockerfile` (stage `cases` builds the graded references and pools from the private key), `grader/` (generators, rules, search, case builder, runner, scorer), `test.sh` |
| `tests/private/seed.key` | The private key (not committed; bundled at upload; backed up outside the repository). `scripts/package.py` also places it, with a copy of `tests/grader/`, in the bundle's `solution/build/` |
| `checks/` | Development checks: hand-built grader cases (`test_grader.py`, 34 cases), the word and size scan (`words.py`) |
| `scripts/` | `package.py` (the upload bundle), `local_dev.py` (small local builds and scoring without the image) |

## How the graded cases are made

Everything is drawn from HMAC-SHA256(key, label) seeds with fixed work counts, so one key gives the same cases on any
machine (`tests/grader/casegen.py`; checked: two builds with the same key give identical pools and databases).

1. **Schemas:** 10 schemas, two for each of five domains (ledger, shipments, payroll, clinics, rentals), disjoint
   from the sample's four domains (library, restaurant, school, sports). 4-7 tables, PK on every table, UNIQUE,
   CHECK ranges, enumerations and column-order checks, nullable and non-nullable foreign keys, COLLATE NOCASE codes,
   0-3 assertions. Fixtures hold 6-12 rows per table.
2. **References:** 64 candidates for each of 10 families from that family's templates, nested to depth 2 or 3 at
   times (60/30/10). Kept when they run on the fixture, return rows, give the same result under six private load
   orders and are new to their schema.
3. **Pools:** for each reference,
   - single edits (up to 800) and double edits (up to 300) of the reference that run and match it on the fixture;
   - of those, the ones that also match it on 40 random valid databases (the design audit's L2, at twice its 20);
   - of those, the ones exposed by the reference databases: at most three valid databases from a long search
     (`search.py` with 5x the work of the 5 s program and 150 refinement rounds) aimed at exactly these queries.
     Every member has a verified counterexample and the whole pool is exposed by three databases at once;
   - one member per behaviour (results on the reference databases and 24 fixture perturbations), capped at 40.
   A reference needs at least one member; at most 30 per family are kept, in seeded order.
4. **Sound rewrites** of each reference (sides swapped, BETWEEN spelled out, COUNT(col) on a NOT NULL column as
   COUNT(*), DISTINCT on a primary-key projection, ...) ride along; one that differs from the reference on a valid
   database written by a submission is counted in `metrics.json` as a defect of the pool construction and never
   affects the reward.

The sample comes from a separate key, covers 10 families with skewed shares (largest 25, smallest 4), and leaves out
five of the graded families (F04, F07, F11, F16, F22). No file shows a wrong query or a family name.

**Build cost** (measured locally on 30 candidate references with a development key): 8.9 s of CPU per candidate on
an Apple M-series core, so about 1.6 CPU-hours for the 640 candidates (about 2.4 on a typical x86 server core): about
18 minutes on the checking image's 8 cores, and about 36 minutes for `solve.sh` on the working machine's 4.

## Reward

Per reference q: the program must exit 0 and write 1-3 valid JSON databases, each valid for the reference under six
private load orders (else v_q = 0); a seeded 10% run twice and must write identical bytes. A pool member is exposed
when its result differs from the reference's under every load order on some database. k_q = exposed / pool size,
p_q = 1 when every member is exposed.

P = sum_f w_f mean p_q, K = sum_f w_f mean k_q, **reward = 0.9 P + 0.1 K** (ADVERSARY item 1: K alone cannot reach
0.1).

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

Weights are fixed now; a family with no selected reference is dropped and the rest renormalised pro rata.

## Limits enforced at grading

Each run: `python3 witness.py ...` as one of the users `witness0..15` (one per grading worker), new session, pinned
to one core (`taskset`), `prlimit` CPU 6 s per process, the uid's CPU summed from `/proc` every 50 ms and capped at
5 s, wall 10 s, RSS 2 GB, NPROC 256, new working folder, HOME and TMPDIR, PYTHONHASHSEED=0, everything of that uid
killed when the program exits. The program folder is copied to a root-owned read-only place first. `/tmp`,
`/var/tmp`, `/dev/shm` and `/run/lock` are closed to those users.

## Hackability

| Route | Defence | Residual |
| --- | --- | --- |
| Read pools, generators or the key | Only in the separate checking image (`/tests` root 0700) and the uploaded bundle; nothing under `environment/`; the agent image never holds them | None known |
| A private marker in the submission | `static_check` refuses the program if it contains the key-derived marker | — |
| Forge the reward | Separate container; the program runs unprivileged; `/logs/verifier` root-owned; reward written only by `score.py`; no writable folder on root's PATH in either image (build-time gate) | None known |
| SQL injection through the output | Values are bound with casts, never spliced; DuckDB with external access and extension autoload off | None known |
| Ship another engine | Pure Python only: ELF, Mach-O and PE magic, `.so`/`.pyd`, links and special files refused; 200 MB, 10,000 files | Low: the program may embed large pure-Python data |
| Links or FIFOs that break the copy out | Root collection step stops the working user, removes special entries and records a manifest; any removed entry makes the program invalid; a listed file that did not arrive intact writes no reward (a lost run, not 0) | — |
| CPU beyond 5 s via threads or child processes | One core per run, `/proc` sum over the uid, NPROC 256, everything of the uid killed at exit | Low: a child that lives less than 50 ms between polls is not seen, bounded by the one core |
| State carried between references | New folders per run, shared temporary folders closed, program folder read-only | None known |
| Overfit the sample | Hidden domains, names and seeds are disjoint; five graded families are absent from the sample | — |
| Fuzz an answer key | There is none: pools are private and never shown; DuckDB lets the agent label its own mutants, which is the work itself, and L2 removes every member a random fuzzer exposes | Medium: DuckDB's `json_serialize_sql` gives a free parser for the references (see open risks) |

Highest unresolved severity: medium (the AST dump in DuckDB).

## Calibration so far (development key, not the graded set)

A local build on 3 candidates per family (30 candidates, 15 selected, pools of 1-11) scored, through the shipped
judging code:

| Program | Reward | P | K | References complete |
| --- | --- | --- | --- | --- |
| Reference (`solve.sh` output) | 1.000 | 1.000 | 1.000 | 15 / 15 |
| Empty program | 0.000 | 0 | 0 | 0 |
| Fixture copied as the only database | 0.000 | 0 | 0 | 0 (most fixtures exceed 8 rows or break foreign keys when cut) |
| The 5 s search in `solution/witness/search.py` alone | 0.227 | 0.205 | 0.423 | 4 |
| A generic baseline: generic edits, about 600 constraint-repaired random databases, greedy choice of three, 5 s | 0.677 | 0.664 | 0.786 | 11 |

The generic baseline reads above the registered step-0 line (0.40): with these edit families, random databases at
the scale a 5 s program can try expose nearly everything the long search does (a filter at 440 random databases left
a pool on 2 of 24 references), so what remains hard is packing every counterexample into three databases of eight
rows. The levers registered for "too easy" are L1 (two databases of six rows), L7 (2 s), and pool sources outside
these edit families (catalogue B, source R). They are not applied in v1; the graded-set reading decides.

## Dev log

- **2026-12-03, v1 built.** Ported from the probe kit (code freeze `9e042bc2`): schema and reference generators,
  the edit operators, the database generator and the search. Changes against the kit:
  - the audit's single change: L2 (40 random valid databases, stricter than the audit's 20) and z3 withheld (the
    kit's search never used it);
  - pools certified by a long targeted search over the surviving edits instead of the 5 s program, so the pool is
    not bounded by the reference program's own method (adversary item 4's intent); the reference solution writes
    those databases for the graded references and runs the 5 s search for anything else;
  - the search's CPU guards removed and its work counts fixed, so its output is identical on every machine;
  - DuckDB's per-call pandas lookup cached (`sys.modules["pandas"] = None`): the 5 s search went from 2.3-2.9 s to
    1.2-2.1 s per reference with identical output; second-order edits cache each base's operator list (identical
    output, about 15% less CPU);
  - the kit's 60 s per-reference counterexample search (filter 3) dropped: the long search's databases are the
    counterexamples;
  - Linux runner: per-worker users, one core, `/proc` CPU and RSS accounting, process sweep by uid;
  - the brief's SQL subset narrowed to what the references, the sample and the edits actually use (no string or
    date functions, no ROW_NUMBER/RANK, no `*` or `%`).
- Not in v1: source R (real model wrong queries, >= 40% of each pool; needs 46.8 GB of weights on a GPU), catalogue
  B (needs a blind second author), the 13 families beyond the 10 graded ones, and the registered step 0 and probe
  sessions.
