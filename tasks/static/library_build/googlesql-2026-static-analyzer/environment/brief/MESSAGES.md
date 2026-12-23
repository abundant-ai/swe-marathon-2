# Error messages

Every error an input statement can produce has one of the forms below. `message` in a result line is the first line of
the analyzer's error text (see `INTERFACE.md` section 5). In each form:

- `{name}` is a name as the statement spells it: a column, alias, table, field, window or function name, with the
  path the statement wrote when it qualified it (`o.region`). A name that is a keyword is printed in backquotes
  (`` `row` ``).
- `{function}` is a built-in function name in upper case, whatever case the statement used. A function that is an
  alias prints its canonical name (`STDDEV` prints as `STDDEV_SAMP`); prefixed functions keep their prefix
  (`NET.IP_IN_NET`); a call written with the `SAFE.` prefix prints without it (`SAFE.SUBSTR` prints as `SUBSTR`).
- `{operator}` is the operator as the analyzer names it: `=`, `!=` (also for `<>`), `<`, `>=`, `+`, `BETWEEN`,
  `IN`, `CASE`, `IS DISTINCT FROM`, a quantified comparison such as `= ANY` or `!= ALL`, and `= ANY UNNEST` or
  `!= ALL UNNEST` when the right side is `UNNEST(...)`.
- `{type}` is a type spelled as in `INTERFACE.md` section 6, with two differences: a STRUCT with more than three
  fields is printed with its first three fields followed by `, ...` (`STRUCT<a INT64, b STRING, c BOOL, ...>`), at
  any depth; and in the forms that say so, `FLOAT64` is printed `DOUBLE`.
- `{set_operation}` is `UNION ALL`, `UNION DISTINCT`, `INTERSECT ALL`, `INTERSECT DISTINCT`, `EXCEPT ALL` or
  `EXCEPT DISTINCT`.
- `{n}` is a decimal number, `{text}` the text of a literal without its quotes, and `column{s}` is `column` after the
  number 1 and `columns` otherwise.
- `[{names}]` is a list of column names in query order, separated by a comma and a space, inside square brackets.
- Everything else is fixed text. All slots are compared word for word except a part marked **free**, which may be
  any text, and a trailing `; Did you mean NAME?`, which is never compared.

**Positions.** An error points at the first character of the smallest construct the message is about: the name for a
name error, the function name for a call, the left operand for a binary operator, the literal for a literal error.
Each form below states its position; the forms marked **exception** point somewhere else than that rule suggests. The
start of a query is its first token: its `SELECT`, or its `FROM` in pipe syntax (for a pipe set operation, the `FROM`
inside the parentheses).

**Which error.** When a statement has several problems, the analyzer reports the first one it meets while resolving
the statement. That is not always the first one in the text: for example, a query's `FROM` clause and its `WHERE`
clause are resolved before its `SELECT` list.

## Names and scopes

### `unrecognized-name`
`Unrecognized name: {name}`. The name is not visible where it is used (this includes a range variable used after
`|> AS` gave the table a new name, and a name in a `PIVOT ... FOR` or `UNPIVOT ... IN` clause). Position: the name.

### `name-not-inside`
`Name {name} not found inside {name}`. The first slot is the name after the dot, the second the range variable or
table before it (`l.membr_id` gives `Name membr_id not found inside l`). Position (**exception**): the name after the
dot, not the qualifier.

### `ambiguous-column`
`Column name {name} is ambiguous`. An unqualified name that two visible tables both have. Position: the name.

### `table-not-found`
`Table not found: {name}`. Position: the table name.

### `table-function-not-found`
`Table-valued function not found: {name}`. Position: the function name.

### `tvf-signature`
`No matching signature for {name}`. A table-valued function called with arguments of the wrong types or number, in
`FROM` or with pipe `CALL`; the slot is the function's name as written. Position: the function name.

### `duplicate-alias`
`Duplicate alias {name} found`. Two range variables in one `FROM` clause share a name (an `UNNEST` alias and its
`WITH OFFSET` alias included). Position (**exception**): the `AS` that introduces the second alias.

### `using-not-found-left`
`Column {name} in USING clause not found on left side of join`. Position: the name inside `USING (...)`.

### `except-column-missing`
`Column {name} in SELECT * EXCEPT list does not exist`. Position: the name in the list.

### `pipe-rename-missing`
`Column name in pipe RENAME not found in input table: {name}`. Position: the name after `RENAME`.

### `pipe-set-missing`
`Column name in pipe SET not found in input table: {name}`. Position: the name after `SET`.

### `window-alias`
`Unrecognized window alias {name}`. Position: the window name after `OVER`.

### `table-exists`
`Table already exists: {name}`. A `CREATE` whose name is taken (`INTERFACE.md` section 7). Position
(**exception**): the start of the statement.

## Fields and values

### `field-missing`
`Field name {name} does not exist in {type}`. The type is the STRUCT being accessed. Position (**exception**): the
field name after the dot, not the expression before it.

### `field-on-array`
`Cannot access field {name} on a value with type {type}. You may need an explicit call to FLATTEN, and the flattened argument may only contain 'dot' after the first array`.
Field access on an ARRAY value. Position: the field name after the dot.

### `unnest-not-array`
`Values referenced in UNNEST must be arrays. UNNEST contains expression of type {type}`. Position: the expression
inside `UNNEST(...)`.

### `array-elements-no-supertype`
`Array elements of types {{types}} do not have a common supertype`. The part between the braces is **free**. Position:
the `[` of the array literal.

### `invalid-cast`
`Invalid cast from {type} to {type}`. A `CAST`, `SAFE_CAST`, `::` or `?::` between types with no cast. Position
(**exception**): the expression being cast, not the `CAST` keyword or the operator.

### `format-cast`
`FORMAT is not allowed for cast from {type} to {type}`. A `CAST ... FORMAT` between types that take no format.
Position (**exception**): the `FORMAT` keyword.

### `literal-cast`
`Could not cast literal "{text}" to type {type}`. A string literal that cannot be read as the type it is compared
with or coerced to. Position: the literal; when the coercion comes from a set operation's column, the start of the
query that holds the literal.

## Functions and operators

### `no-matching-function`
`No matching signature for function {function}`. No signature of the function accepts the arguments. Functions named
like types (`BOOL`, `DATE`, `INT64`, ...) are functions here too. For a function of the catalog or the session, the
slot is `Lazy_resolution_function:` followed by its name for SQL functions with typed arguments, and
`External_function:` followed by its name for `LANGUAGE js` functions. Position: the function name.

### `no-matching-aggregate`
`No matching signature for aggregate function {function}`. As `no-matching-function`, for aggregate functions (a SQL
aggregate function of the catalog or the session prints as `Lazy_resolution_function:` followed by its name).
Position: the function name.

### `no-matching-operator`
`No matching signature for operator {operator}`, the form without argument types: arithmetic and bitwise operators,
`BETWEEN`, `IS [NOT] DISTINCT FROM`, and a `CASE value WHEN ...` whose `WHEN` values do not match the value.
Position: the left operand; **exceptions**: `BETWEEN` points at the `BETWEEN` keyword, the shift operators `<<` and
`>>` at the operator, and `CASE` at the `CASE` keyword.

### `no-matching-operator-types`
`No matching signature for operator {operator} for argument types: {type}, {type}`. A comparison whose operands have
no common type, or a quantified comparison with `UNNEST` whose element type does not fit. Position: the left
operand; **exception**: a comparison with `UNNEST` points at the operator.

### `no-matching-in`
`No matching signature for operator {operator} for argument types {type} and {{type}, ...}`. `IN` and quantified
comparisons (`= ANY`, `!= ALL`, ...) with a list that has an element of another type; the braces list the list's
distinct element types. In this form `FLOAT64` is printed `DOUBLE`. Position (**exception**): the operator (`IN`, or
the comparison operator of a quantified comparison), not the left operand.

### `case-no-supertype`
`No matching signature for operator CASE; all THEN/ELSE arguments must be coercible to a common type but found: {details}`.
The part after `found: ` is **free**. Position: `CASE`.

### `invalid-function`
`Invalid function {name}`. A call of a templated function (an `ANY TYPE` argument) whose body cannot be analyzed for
that call's argument types. Position: the function name of the call.

### `date-part-found`
`A valid date part name is required but found {date_part}`. Position: the date part argument.

### `array-is-distinct-type`
`ARRAY_IS_DISTINCT cannot be used on non-array type {type}`. Position: the function name.

## Aggregation, grouping and windows

### `select-not-grouped`
`SELECT list expression references column {name} which is neither grouped nor aggregated` for an unqualified
column, and `SELECT list expression references {name} which is neither grouped nor aggregated` for a qualified one
(the name with its qualifier, `o.region`). Position: the column reference.

### `having-not-grouped`
`HAVING clause expression references column {name} which is neither grouped nor aggregated` and
`HAVING clause expression references {name} which is neither grouped nor aggregated`, the two variants of
`select-not-grouped` for `HAVING`. Position: the column reference.

### `order-by-not-grouped`
`ORDER BY clause expression references column {name} which is neither grouped nor aggregated` and
`ORDER BY clause expression references {name} which is neither grouped nor aggregated`, the two variants of
`select-not-grouped` for `ORDER BY`. Position: the column reference.

### `order-by-after-distinct`
`ORDER BY clause expression references {name} which is not visible after SELECT DISTINCT`, for a qualified name.
Position: the column reference.

### `aggregate-in-where`
`Aggregate function {function} not allowed in WHERE clause`. `COUNT(*)` prints as `COUNT(*)`. Position: the
function name.

### `aggregate-in-pipe-extend`
`Aggregate function {function} not allowed in pipe EXTEND`. Position: the function name.

### `multi-level-aggregation`
`Multi-level aggregation requires the enclosing aggregate function to have one or more GROUP BY modifiers.` An
aggregate inside another aggregate. Position: the outer function name.

### `analytic-in-where`
`Analytic function not allowed in WHERE clause`. Position: the analytic function name.

### `analytic-without-over`
`Analytic function {function} cannot be called without an OVER clause`. Position: the function name.

### `qualify-without-analytic`
`The QUALIFY clause requires analytic function to be present`. Position: the start of the `QUALIFY` expression.

### `group-by-ordinal`
`GROUP BY is out of SELECT column number range: {n}`. Position: the ordinal.

### `group-by-type`
`Grouping by expressions of type {type} is not allowed`. The slot is the type's kind alone for parameterised types
(`MAP`, `STRUCT`). Position: the grouping expression.

### `grouping-argument`
`GROUPING must have an argument that exists within the group-by expression list.` Position: `GROUPING`.

### `order-by-type`
`ORDER BY does not support expressions of type {type}`. Position: the ordering expression.

### `limit-type`
`LIMIT ... OFFSET ... expects {type}, got {type}`. Position: the value after `LIMIT` or `OFFSET`.

## Queries

### `set-operation-columns`
`Queries in {set_operation} have mismatched column count; query {n} has {n} column{s}, query {n} has {n} column{s}`.
In pipe syntax: `Queries in {set_operation} have mismatched column count; pipe input table has {n} column{s}, pipe argument query {n} has {n} column{s}`.
Position: the start of the first query whose count differs from the first query's.

### `set-operation-types`
`Column {n} in {set_operation} has incompatible types: {type}, {type}` for positional set operations, and
`Column {name} in {set_operation} has incompatible types: {type}, {type}` for `CORRESPONDING` and `BY NAME`. In
this form `FLOAT64` is printed `DOUBLE`. Position: the start of the query that introduces the incompatible type.

### `by-name-columns`
`BY NAME requires all input queries to have identical column names, but query {n} has [{names}] and query {n} has [{names}]`.
In pipe syntax: `BY NAME requires all input queries to have identical column names, but pipe input table has [{names}] and pipe argument query {n} has [{names}]`.
Position (**exception**): the set operation keyword (`UNION`, `INTERSECT` or `EXCEPT`).

### `by-name-anonymous`
`Anonymous columns are not allowed in set operations when BY NAME is used: pipe argument query {n}, column {n}`.
Position: the start of the pipe argument query.

### `pivot-in-type`
`PIVOT IN list item must be type {type} to match the PIVOT FOR expression; found {type}`. Position: the list item.

### `pivot-not-aggregate`
`PIVOT expression must be an aggregate function call`. Position: the expression.

### `unpivot-type`
`The datatype of column does not match other datatypes in the IN clause. Expected {type}, Found {type}`. Position:
the column in the `IN` list whose type differs.

### `recursive-in-nonrecursive-term`
`Recursive reference is not allowed in non-recursive UNION term`. Position: the reference to the recursive query's
own name.

### `recursive-aggregate`
`A subquery containing a recursive reference must not use DISTINCT, GROUP BY, or any aggregate function`. Position:
the reference to the recursive query's own name.

### `recursive-coerce`
`Cannot coerce type ({type}) of column {n} in the recursive term to type ({type}) of column {n} in non-recursive term`.
Position: the start of the recursive term.

### `select-as-value-columns`
`SELECT AS VALUE query must have exactly one column`. Position (**exception**): the `AS` of `AS VALUE`.

### `tablesample-percent`
`PERCENT value must be in the range [0, 100]`. Position: the value.

### `tablesample-rows`
`ROWS expects an integer literal or parameter`. Position: the value.
