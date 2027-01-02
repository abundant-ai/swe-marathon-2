# Catalog files

A catalog file is GoogleSQL DDL that defines the warehouse objects an input can use. Its statements run before the
input's, in file order, and they are always valid: `gsqla` reports nothing for them.

A catalog holds these statements and no others:

- `CREATE TABLE name (column definitions);` Columns use any type of the external type set, with STRUCT and ARRAY
  values nested up to three levels, and occasionally `MAP<K, V>` and `RANGE<T>` columns.
- `CREATE FUNCTION name(arg TYPE, ...) RETURNS TYPE AS (expression);` a SQL function with typed arguments.
- `CREATE FUNCTION name(arg ANY TYPE, ...) AS (expression);` a templated SQL function: its body is checked at each
  call against that call's argument types, and the call's result type is the body's type for those arguments.
- `CREATE FUNCTION name(arg TYPE, ...) RETURNS TYPE LANGUAGE js AS r"""...""";` a function with only a signature:
  its body is not SQL and is never analyzed.
- `CREATE AGGREGATE FUNCTION name(arg TYPE) RETURNS TYPE AS (expression);` a SQL aggregate function.
- `CREATE TABLE FUNCTION name(arg TYPE, ...) RETURNS TABLE<column TYPE, ...> AS (query);` and
  `CREATE TABLE FUNCTION name(src ANY TABLE, n INT64) AS (query);` table-valued functions, called in `FROM`.
- `CREATE CONSTANT name = literal;` a named constant, usable as an expression.

Catalogs have up to 80 tables and up to 3,000 lines. Object names are lower case; table and function names end in
an underscore and six letters and digits (`orders_q7k2xa`).

The catalogs `/app/examples/lending/catalog.sql` and `/app/examples/clinic/catalog.sql` follow these rules.
