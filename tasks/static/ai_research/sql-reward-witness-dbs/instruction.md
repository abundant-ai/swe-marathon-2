# Small databases that keep our SQL reward honest

We train a model to write SQL for our analysts. During training, our reward runs each query the model writes on one
fixture database per schema and pays when its result matches the result of the reference query our analysts wrote.
That reward also pays for wrong queries that happen to give the right answer on the fixture, and the model learns
them. We want a program that, given a schema, a reference query and today's fixture, writes at most two small
databases on which a query can match the reference only if it gives the reference's answer on every valid database.

The reward runs every sampled query on each of these databases at every training step, so they have to be small. Our
training budget allows at most two databases per reference, at most six rows in any table, and at most 5 seconds of
CPU to make them.

## What you have

- `python3` is Python 3.12 with `duckdb` 1.5.6, the only package installed beyond the standard library. There is no
  network access, and nothing else can be installed.
- `/app/docs/duckdb-sql/` is the DuckDB 1.5 SQL reference.
- `/app/sample/` holds schemas from some of our other teams, each with its fixture `current.json` and reference
  queries in `queries/`. They show the inputs' format. The schemas and references your program will be used on are
  other ones.
- `/app/tools/check.py` loads databases exactly as our reward does. `python3 /app/tools/check.py run PROGRAM
  SCHEMA.sql QUERY.sql CURRENT.json` runs a program twice under the limits below and reports its CPU time, whether
  both runs wrote the same bytes, whether each database is valid and the reference's result on it.
  `python3 /app/tools/check.py compare SCHEMA.sql A.sql B.sql OUTDIR` runs any two queries on the databases in
  OUTDIR and says on which of them the two results differ. `python3 /app/tools/check.py` lists every command; add
  `--all-orders` to any of them to try every load order described below.
- `/app/witness/` is empty. Your program goes there.

## What to deliver

`/app/witness/witness.py`, run as

    python3 witness.py SCHEMA.sql QUERY.sql CURRENT.json OUTDIR

It writes `OUTDIR/db1.json` and, if it wants, `db2.json`, and nothing else. Each file is one JSON
object `{table: [row, ...]}`; a table left out is empty. Each row is a JSON object with exactly one key per column of
its table. Values:

- INTEGER as a JSON number, within +-10^9;
- DECIMAL as a string such as `"12.50"`, with no more digits after the point than the column's scale;
- VARCHAR as a string of printable ASCII, at most 32 characters;
- DATE as `"YYYY-MM-DD"` and TIMESTAMP as `"YYYY-MM-DD HH:MM:SS"`, with years from 1900 to 2100;
- BOOLEAN as `true` or `false`;
- `null` for NULL.

### The inputs

- `SCHEMA.sql` is DuckDB DDL: CREATE TABLE statements with INTEGER, DECIMAL, VARCHAR, DATE, TIMESTAMP and BOOLEAN
  columns and PRIMARY KEY, UNIQUE, NOT NULL, CHECK and FOREIGN KEY (REFERENCES) constraints, and COLLATE NOCASE on
  some text columns. Foreign keys never form a cycle and never point at their own table. Lines of the form
  `--@assert <name>: <SELECT returning one BOOLEAN>` state rules across rows that CHECK cannot express, such as each
  journal entry's lines summing to zero.
- `QUERY.sql` is one SELECT statement, the reference.
- `CURRENT.json` is today's fixture for the schema, in the same format as your output, with six to twelve rows in
  each table.

### The SQL our references and the model's queries use

Both stay inside this subset:

- inner, LEFT, RIGHT and FULL joins, and self-joins;
- WHERE, GROUP BY, HAVING and DISTINCT;
- COUNT(*), COUNT, COUNT(DISTINCT), SUM, AVG, MIN and MAX, with or without DISTINCT;
- scalar, IN, NOT IN, EXISTS, NOT EXISTS, ANY and ALL subqueries, correlated or not;
- non-recursive CTEs and derived tables, with or without a column list;
- UNION, INTERSECT and EXCEPT, each with or without ALL;
- CASE, COALESCE and NULLIF; comparisons, BETWEEN, IN lists, AND, OR, NOT, IS [NOT] NULL, IS NOT TRUE and
  IS [NOT] DISTINCT FROM;
- LIKE, NOT LIKE and ILIKE with literal patterns;
- ORDER BY with ASC, DESC and NULLS FIRST or LAST, plus LIMIT and OFFSET;
- window functions: LAG and LEAD (with or without an offset and a default), FIRST_VALUE, LAST_VALUE, and SUM, AVG,
  COUNT, MIN and MAX, over PARTITION BY and ORDER BY, with ROWS or RANGE frames;
- arithmetic (`+`, `-`, `/`, `//`) on numbers;
- literals of every column type, including `DATE '...'`, `TIMESTAMP '...'`, TRUE, FALSE and NULL; a DATE plus or
  minus a number of days, and one DATE minus another (a number of days).

### Semantics

DuckDB 1.5.6, as installed and as documented in `/app/docs/`, decides what every query means. In particular:

- `/` on two integers gives a DOUBLE and `//` is integer division; `x / 0` gives infinity, while `x // 0` gives NULL;
- NULLs sort last in both directions unless the query says otherwise;
- strings compare by binary collation, except on columns declared COLLATE NOCASE;
- every string in a database is printable ASCII.

### When two results match

- They have the same number of columns; column names are ignored.
- NULL matches NULL. Numbers match by value, so 3 matches 3.00; DOUBLE values are first rounded half-even to 6
  decimal places. Text matches byte for byte. Dates, timestamps and booleans match exactly, and a boolean never
  matches a number.
- When the reference's outermost query has ORDER BY, rows are compared in order. Otherwise they are compared as
  multisets.
- A query that raises an error, or runs longer than 2 seconds, on a database has a result there that matches
  nothing.

### A valid database

- Every value fits its column as described above, and no table has more than six rows.
- It loads under the schema with every constraint enforced (rows are inserted parents first), and every `--@assert`
  query returns TRUE.
- The reference runs on it without error and gives the same result whatever order the rows are loaded in. The
  load orders are the given order, the reverse and 64 shuffles, defined in `/app/tools/check.py`; for each
  reference our reward tries the given order, the reverse and four of the 64 shuffles, chosen per reference. By
  default `check.py` tries the given order, the reverse and the first four shuffles, and all 66 orders with
  `--all-orders`.

### The requirement

For every query in the subset above whose result differs from the reference's on some valid database, at least one of
your databases must give that query a different result from the reference's, whatever order its rows are loaded in.
A query that differs from the reference only on data that breaks the schema's constraints or assertions does not
count, because our reward never sees such data. Nor does a query whose result already differs from the reference's
on `CURRENT.json`, because the fixture catches it already. For each reference, the more of those queries your
databases expose the better, and a reference is fully protected only when all of them are exposed. Every database
written for a reference must be valid: one invalid database spoils that reference.

### Limits

- One or two databases per reference.
- At most 5 seconds of CPU and 2 GB of memory per reference, and at most 20 seconds from start to finish. The
  program runs on one CPU core; it may use threads or start other processes, and all of their CPU time counts.
- Byte-identical output for identical input. Each run starts in a new, empty working folder with new, empty HOME and
  TMPDIR folders and PYTHONHASHSEED=0, and may write only into those folders and OUTDIR; all of them are removed
  after the run, so nothing carries over from one reference to the next. `/app/witness` is read-only while it runs.
- No network.
- Pure Python, using only the standard library and `duckdb`; nothing is installed at run time.
- Only regular files and folders in `/app/witness`: no links and no compiled or native code whatever a file is
  called, at most 10,000 files and 200 MB in all.

Keep `/app/witness/witness.py` runnable at all times.
