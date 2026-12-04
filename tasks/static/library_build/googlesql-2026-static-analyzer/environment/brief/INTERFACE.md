# gsqla: the contract

## 1. Invocation

    /app/analyzer/bin/gsqla --catalog CATALOG.sql INPUT.sql

- Both arguments are paths to existing files. `gsqla` reads them and writes its results to standard output, one JSON
  object per line. Standard error is not read. The exit status is not read.
- Results are written in input order, one per statement of `INPUT.sql`. Nothing is written for the catalog's own
  statements.
- `gsqla` runs with the input's folder as its working directory, `HOME` and `TMPDIR` set to an empty private folder,
  no network, at most 20 seconds and 2 GB of memory, and at most 8 MB of output.

## 2. Language configuration

The analyzer to agree with is GoogleSQL 2026.12.1 configured as follows:

- **Product mode `external`.** The type set is the one in `docs/googlesql-2026.12.1/data-types.md`: `INT64`,
  `FLOAT64`, `NUMERIC`, `BIGNUMERIC`, `BOOL`, `STRING`, `BYTES`, `DATE`, `DATETIME`, `TIMESTAMP`, `TIME`, `JSON`,
  `INTERVAL`, `GEOGRAPHY`, `ARRAY<T>`, `STRUCT<...>`, `MAP<K, V>` and `RANGE<T>`. There are no protocol buffer,
  enum, 32-bit integer, unsigned integer or 32-bit float types.
- **Language features.** Every feature the reference documentation describes, plus the extensions in
  `/app/FEATURES.md`. Every reserved keyword in `lexical.md` is reserved.
- **Out of scope, and never used by inputs:** protocol buffers, graph queries, DML, scripting (`DECLARE`, `IF`,
  `LOOP`, ...), anonymization and differential privacy, `MATCH_RECOGNIZE`, models, hints, query parameters, collation,
  `CREATE VIEW` and every other statement not listed in section 5, `OR REPLACE` and `IF NOT EXISTS`.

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
