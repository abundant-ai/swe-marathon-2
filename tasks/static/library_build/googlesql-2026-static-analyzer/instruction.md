# A native GoogleSQL 2026.12.1 statement analyzer

We sell a SQL workbench and a pre-merge check for teams that run analytics on BigQuery-family engines. As someone
types, and before anything reaches the warehouse, the product tells them whether each statement is valid: for a valid
statement, the exact columns and types it produces; for an invalid one, the exact error and where it is. It has to
agree with the GoogleSQL 2026.12.1 analyzer, the open-source front end of these engines, on every statement our users
write, including the syntax and functions added in 2026.

Today we get those answers by shipping the 96 MB C++ analyzer into every editor and CI runner. Our stack is Rust and
TypeScript, and we want a native analyzer we own instead. Write it.

## What to deliver

An executable `/app/analyzer/bin/gsqla`, with everything it needs inside `/app/analyzer`. Only that folder is kept
from this machine.

    /app/analyzer/bin/gsqla --catalog CATALOG.sql INPUT.sql

reads a catalog file and an input file and writes, to standard output, one JSON line per statement of the input file,
giving the analyzer's result for that statement. Statements run in order as one session, so objects that an earlier
statement creates are visible to later ones.

- `/app/INTERFACE.md` is the contract: how `gsqla` is run and its limits, the language configuration and what the
  statements use, how statements and positions are counted, the output format for each kind of statement, the type
  spelling, and the session rules.
- `/app/CATALOG.md` describes the catalog files.
- `/app/MESSAGES.md` lists every error message form that can occur, which parts of each are compared word for word,
  and where each error is positioned.
- `/app/FEATURES.md` specifies the language extensions we enable that the reference documentation does not cover.
- `/app/docs/googlesql-2026.12.1/` is the GoogleSQL reference documentation at release 2026.12.1.
- `/app/examples/` holds catalogs, scripts and notebook sessions our analysts wrote, each with the result the analyzer
  gives for every statement.

## Constraints

- The workbench runs `gsqla` offline, as an unprivileged user, once per file, from a read-only copy of
  `/app/analyzer`, with nothing kept between runs. Each run gets at most 20 seconds and 2 GB of memory for an input of
  up to 2,000 lines against a catalog of up to 3,000 lines.
- Python 3, Rust (standard library only), Go (standard library only) and C/C++ compilers are available. No SQL
  library of any kind is approved for this product, so the parsing, name resolution and type checking must be our own
  code.
- The user's statements use the language in every combination: real scripts of hundreds of lines, long notebook
  sessions, standard and pipe syntax, nested STRUCT and ARRAY values, and the 2026 additions. Valid statements must
  give exactly the analyzer's columns and types, and invalid ones exactly its position and message.

Keep `/app/analyzer/bin/gsqla` runnable at all times.
