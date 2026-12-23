# gsqla: the contract

## 1. Invocation

    /app/analyzer/bin/gsqla --catalog CATALOG.sql INPUT.sql

- Both arguments are paths to existing files. `gsqla` reads them and writes its results to standard output, one JSON
  object per line. Standard error is not read. The exit status is not read.
- Results are written in input order, one per statement of `INPUT.sql`. Nothing is written for the catalog's own
  statements.
- `gsqla` runs as an unprivileged user, with the input's folder (read only) as its working directory, `HOME` and
  `TMPDIR` set to an empty private folder that is its only writable place, and no network. A run may use at most 20
  seconds and 2 GB of memory, print at most 8 MB, write at most 256 MB to any one file, and have at most 512
  processes and threads at a time. A run is over when its first process has exited and no process it started is
  left; a run that is not over within 20 seconds, or that goes over a limit, gives no results for its file.
- A `/app/analyzer` folder that contains the name of a table or function of a catalog other than the two example
  catalogs is refused as a whole: the analyzer has to work from the language and the catalog it is given.

## 2. Language configuration

The analyzer to agree with is GoogleSQL 2026.12.1 configured as follows:

- **Product mode `external`.** The type set is the one in `docs/googlesql-2026.12.1/data-types.md`: `INT64`,
  `FLOAT64`, `NUMERIC`, `BIGNUMERIC`, `BOOL`, `STRING`, `BYTES`, `DATE`, `DATETIME`, `TIMESTAMP`, `TIME`, `JSON`,
  `INTERVAL`, `GEOGRAPHY`, `ARRAY<T>`, `STRUCT<...>`, `MAP<K, V>` and `RANGE<T>`. There are no protocol buffer,
  enum, 32-bit integer, unsigned integer or 32-bit float types.
- **Language features.** Every language feature the reference documentation describes is enabled, plus the
  extensions in `/app/FEATURES.md`, so no construct is rejected for being switched off. Every reserved keyword in
  `lexical.md` is reserved.
- **What inputs use.** Statements are queries and the `CREATE` statements of section 5. Queries, in standard and in
  pipe syntax, use:
  - in `FROM`: tables, table-valued functions of the catalog and the session (with a `TABLE name` argument where the
    function takes a table), subqueries, `UNNEST` with or without `WITH OFFSET`, comma and `CROSS` joins, `INNER`,
    `LEFT`, `RIGHT` and `FULL` joins (with or without `OUTER`) on `ON` or `USING`, `TABLESAMPLE SYSTEM` and
    `TABLESAMPLE RESERVOIR`, `PIVOT` and `UNPIVOT`;
  - `WITH` and `WITH RECURSIVE`; scalar, `ARRAY`, `EXISTS` and `IN` subqueries; quantified comparisons (`= ANY`,
    `<> ALL`, `LIKE ANY`, ...) over a list, a subquery or `UNNEST(...)`;
  - `WHERE`; `GROUP BY` with expressions, ordinals, `ROLLUP`, `CUBE` and `GROUPING SETS`, and `GROUPING(...)`;
    `HAVING`; `QUALIFY`; `WINDOW`; window functions with `PARTITION BY`, `ORDER BY` and `ROWS` or `RANGE` frames;
    `ORDER BY`; `LIMIT ... OFFSET`; `SELECT DISTINCT`, `SELECT AS STRUCT`, `SELECT AS VALUE` and `* EXCEPT (...)`;
  - set operations `UNION`, `INTERSECT` and `EXCEPT` with `ALL` or `DISTINCT`, matched by position, by
    `CORRESPONDING` or `BY NAME`;
  - the pipe operators `WHERE`, `SELECT`, `EXTEND`, `SET`, `DROP`, `RENAME`, `AS`, `AGGREGATE ... GROUP BY` (and
    `GROUP AND ORDER BY`), `JOIN`, `ORDER BY`, `LIMIT`, `DISTINCT`, `UNION`/`INTERSECT`/`EXCEPT`, `PIVOT`,
    `UNPIVOT`, `CALL` and `TABLESAMPLE`;
  - in expressions: literals of every type above, including `NUMERIC`, `JSON`, `RANGE<T>` and braced
    `NEW MAP<K, V>{...}` literals; the operators of `operators.md` (arithmetic, comparison, `BETWEEN`, `IN`, `LIKE`,
    `IS [NOT] DISTINCT FROM`, `IS [NOT] TRUE`/`FALSE`, bitwise, `||`, field access, array and map subscripts, JSON
    field and subscript access); `CASE` in both forms; `CAST`, `SAFE_CAST`, `::`, `?::` and `CAST ... FORMAT`;
    `STRUCT` and array construction; lambdas;
  - calls, with or without the `SAFE.` prefix, of the built-in functions documented in these pages of
    `docs/googlesql-2026.12.1/`: `aggregate_functions.md`, `approximate_aggregate_functions.md`,
    `statistical_aggregate_functions.md`, `numbering_functions.md`, `navigation_functions.md`,
    `array_functions.md`, `bit_functions.md`, `conditional_expressions.md`, `conversion_functions.md`,
    `date_functions.md`, `datetime_functions.md`, `time_functions.md`, `timestamp_functions.md`,
    `interval_functions.md`, `json_functions.md`, `map_functions.md`, `mathematical_functions.md`,
    `net_functions.md`, `hash_functions.md`, `geography_functions.md`, `range-functions.md` and
    `string_functions.md`; the functions of `/app/FEATURES.md`; and the catalog's and the session's own functions.
- **Out of scope, and never used by inputs:** protocol buffers, graph queries, DML, scripting (`DECLARE`, `IF`,
  `LOOP`, ...), anonymization and differential privacy, `MATCH_RECOGNIZE`, models, hints, query parameters, collation,
  `FOR SYSTEM_TIME AS OF`, the functions of the documentation pages not listed above (sketches, HLL, encryption and
  security, debugging, time series, protocol buffers), `CREATE VIEW` and every other statement not listed in
  section 5, `OR REPLACE` and `IF NOT EXISTS`.

## 3. Statements

- A statement ends at a `;` that is not inside a string, a quoted identifier, a comment or brackets. Every statement
  of an input ends with `;`. Comments (`--`, `#`, `/* */`) and blank lines may appear anywhere.
- A statement's **start** is the position of its first token (comments before it are not part of it). Results are
  matched to statements by start, so a missing, duplicated or unreadable result line affects only its own statement.
  A line whose `start` matches no statement is ignored, and of two lines with the same start only the first counts.
- Every input statement is syntactically valid. The analysis can still reject it (an unknown name, a type mismatch,
  an aggregation error, and so on); that is an `error` result.

## 4. Positions

- Lines and columns are 1-based and count from the start of `INPUT.sql`, not of the catalog.
- A line ends at `\n`, `\r` or `\r\n`.
- A column counts characters. A tab moves to the next column of the form 8k + 1 (columns 1, 9, 17, ...). Inputs are
  ASCII.
- `start` is written `"LINE:COLUMN"`; error positions are written as the numbers `line` and `column`.

## 5. Results

Every result line is a JSON object with `start` and `status`.

**A valid statement** (`"status": "ok"`) also carries `kind` and its content:

| Statement | `kind` | Content |
|---|---|---|
| A query (`SELECT ...`, `WITH ...`, `FROM ... \|> ...`, a parenthesised query, a set operation) | `query` | `columns`: the output columns in order; `value_table`: `true` for `SELECT AS STRUCT` and `SELECT AS VALUE` results, else `false` |
| `CREATE [TEMP] TABLE name (column definitions)` and `CREATE [TEMP] TABLE name AS query` | `create_table` | `columns`: the new table's columns in order |
| `CREATE [TEMP] [AGGREGATE] FUNCTION` | `create_function` | `returns`: the resolved return type; `null` when any argument is `ANY TYPE` |
| `CREATE [TEMP] TABLE FUNCTION` | `create_table_function` | `columns`: the output columns; `null` when any argument is `ANY TYPE` or `ANY TABLE` |

`columns` is a list of `{"name": ..., "type": ...}`. A column with no name (an expression without an alias that the
analyzer does not name, or the single column of a value table) has the empty name `""`. Names keep the case in which
the analyzer reports them.

```
{"start":"12:1","status":"ok","kind":"query","columns":[{"name":"store","type":"STRING"},{"name":"","type":"FLOAT64"}],"value_table":false}
{"start":"19:1","status":"ok","kind":"create_function","returns":"STRUCT<total NUMERIC, n INT64>"}
```

**An invalid statement** (`"status": "error"`) also carries `line`, `column` and `message`: the position and text of
the first error the analyzer reports for that statement.

```
{"start":"25:3","status":"error","line":27,"column":14,"message":"Column order_ts in SELECT * EXCEPT list does not exist"}
```

- An `error` result counts only together with the results of related statements. The inputs often hold a statement
  with a mistake and, in another file or another notebook, the same statement without it; an error reported for the
  faulty one counts only when the corrected one is reported `ok`. Reporting errors that are not there therefore
  costs both.
- `message` is the first line of the analyzer's error text, without a location suffix. A trailing
  `; Did you mean NAME?` is not compared, so it may be given or left out. `MESSAGES.md` lists every form, which parts
  are compared word for word, and where each error is positioned.
- A `CREATE` of a name that already exists in the session or the catalog is an error positioned at the statement's
  start (see `MESSAGES.md`).

## 6. Type spelling

Types are written as in `data-types.md`, with these exact separators: `ARRAY<INT64>`, `STRUCT<city STRING, zip
STRING>` (a field without a name is just its type: `STRUCT<INT64, STRING>`), `MAP<STRING, INT64>`, `RANGE<DATE>`,
nested as deep as needed (`ARRAY<STRUCT<sku STRING, tags ARRAY<STRING>>>`). One space follows each comma and separates
a field name from its type; there are no other spaces. Parameterised types (`STRING(10)`, `NUMERIC(10, 2)`) are never
used.

## 7. Sessions

- The catalog's statements run first, then the input's statements, in order.
- A successful `CREATE` adds its object for every later statement of the same input. A failed one adds nothing.
- Tables, table functions and functions (aggregate or not) are three separate name spaces. Within each, `TEMP`
  objects and catalog objects share the names: creating a name that is already taken in its name space fails.
- A function whose argument is `ANY TYPE` (a templated function) is checked at each call, against that call's
  argument types: a call whose arguments the body cannot take is an error at the call (see `MESSAGES.md`, form
  `invalid-function`).
- Nothing is kept between invocations.
