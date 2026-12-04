# Error messages

Every error an input statement can produce has one of the forms below. `message` in a result line is the first line of
the analyzer's error text (see `INTERFACE.md` section 5). In each form:

- `{name}` is a name as the statement spells it: a column, alias, table, field, window or function name, with the
  path the statement wrote when it qualified it (`o.region`). A name that is a keyword is printed in backquotes
  (`` `row` ``).
- `{function}` is a built-in function or operator name in upper case, whatever case the statement used. A function
  that is an alias prints its canonical name (`STDDEV` prints as `STDDEV_SAMP`); prefixed functions keep their prefix
  (`NET.IP_IN_NET`).
- `{type}` is a type spelled as in `INTERFACE.md` section 6, unless the form says otherwise.
- `{n}` is a decimal number and `{text}` the text of a literal without its quotes.
- Everything else is fixed text. All slots are compared word for word except a part marked **free**, which may be
  any text, and a trailing `; Did you mean NAME?`, which is never compared.

**Positions.** An error points at the first character of the smallest construct the message is about: the name for a
name error, the function name for a call, the left operand for a binary operator, the literal for a literal error.
Each form below states its position; the forms marked **exception** point somewhere else than that rule suggests.

## Names and scopes

### `unrecognized-name`
`Unrecognized name: {name}`. The name is not visible where it is used. Position: the name.

### `name-not-inside`
`Name {name} not found inside {name}`. The first slot is the name after the dot, the second the range variable or
table before it (`l.membr_id` gives `Name membr_id not found inside l`). Position (**exception**): the name after the
dot, not the qualifier.

### `ambiguous-column`
`Column name {name} is ambiguous`. An unqualified name that two visible tables both have. Position: the name.

### `table-not-found`
`Table not found: {name}`. Position: the table name.

### `tvf-signature`
`No matching signature for {name}`. A table-valued function called with arguments of the wrong types or number; the
slot is the function's name as written. Position: the function name.

### `duplicate-alias`
`Duplicate alias {name} found`. Two range variables in one `FROM` clause share a name (an `UNNEST` alias and its
`WITH OFFSET` alias included). Position: the second alias.

### `using-not-found-left`
`Column {name} in USING clause not found on left side of join`. Position: the name inside `USING (...)`.

### `except-column-missing`
`Column {name} in SELECT * EXCEPT list does not exist`. Position: the name in the list.

### `pipe-rename-missing`
`Column name in pipe RENAME not found in input table: {name}`. Position: the name after `RENAME`.

### `window-alias`
`Unrecognized window alias {name}`. Position: the window name after `OVER`.

### `table-exists`
`Table already exists: {name}`. A `CREATE` whose name is taken (`INTERFACE.md` section 7). Position
(**exception**): the start of the statement.

### `function-exists`
`Function already exists`. As `table-exists`, for functions. Position (**exception**): the start of the statement.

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

### `map-value-coercion`
`MAP value type {type} does not coerce to {type}`. A braced map literal (`NEW MAP<K, V>{...}`) with a value that does
not coerce to V. Position: that value.

### `invalid-cast`
`Invalid cast from {type} to {type}`. A `CAST`, `SAFE_CAST`, `::` or `?::` between types with no cast. Position
(**exception**): the expression being cast, not the `CAST` keyword or the operator.

### `literal-cast`
`Could not cast literal "{text}" to type {type}`. A string literal that cannot be read as the type it is compared
with or coerced to. Position: the literal.

### `arrays-of-arrays`
`Arrays of arrays are not supported`. A table column declared as an array of arrays (`FEATURES.md` section 4).
Position: the column's type.

## Functions and operators

### `no-matching-function`
`No matching signature for function {function}`. No signature of the function accepts the arguments. For a function
of the catalog or the session, the slot is `Lazy_resolution_function:` followed by its name for SQL functions with
typed arguments, and `External_function:` followed by its name for `LANGUAGE js` functions. Position: the function
name.

### `no-matching-aggregate`
`No matching signature for aggregate function {function}`. As `no-matching-function`, for aggregate functions.
Position: the function name.

### `no-matching-operator`
`No matching signature for operator {function}`. An arithmetic or other operator with no matching signature (the
form without argument types). Position: the left operand.

### `no-matching-operator-types`
`No matching signature for operator {function} for argument types: {type}, {type}`. A comparison whose operands have
no common type. Position: the left operand.

### `no-matching-in`
`No matching signature for operator {function} for argument types {type} and {{type}, ...}`. `IN` and quantified
comparisons (`= ANY`, `<> ALL`, ...) whose list has an element of another type; the operator slot is `IN`, `= ANY`,
`<> ALL` and so on, and the braces list the list's element types. Position (**exception**): the operator (`IN`, or the
comparison operator of a quantified comparison), not the left operand.

### `case-no-supertype`
`No matching signature for operator CASE; all THEN/ELSE arguments must be coercible to a common type but found: {details}`.
The part after `found: ` is **free**. Position: `CASE`.

### `invalid-function`
`Invalid function {name}`. A call of a templated function (an `ANY TYPE` argument) whose body cannot be analyzed for
that call's argument types. Position: the function name of the call.

### `extract-part`
`EXTRACT from {type} does not support the {date_part} date part`. Position: `EXTRACT`.

### `date-part-found`
`A valid date part name is required but found {date_part}`. Position: the date part argument.

### `date-part-required`
`A valid date part name is required`. Position: the date part argument.

## Aggregation, grouping and windows

### `select-not-grouped`
`SELECT list expression references column {name} which is neither grouped nor aggregated` for an unqualified
column, and `SELECT list expression references {name} which is neither grouped nor aggregated` for a qualified one
(the name with its qualifier, `o.region`). Position: the column reference.

### `having-not-grouped`
As `select-not-grouped` with `HAVING clause expression` in place of `SELECT list expression`, in both variants.
Position: the column reference.

### `order-by-not-grouped`
As `select-not-grouped` with `ORDER BY clause expression` in place of `SELECT list expression`, in both variants.
Position: the column reference.

### `order-by-after-distinct`
`ORDER BY clause expression references column {name} which is not visible after SELECT DISTINCT`, and the variant
with a qualified name and no `column` word. Position: the column reference.

### `aggregate-in-where`
`Aggregate function {function} not allowed in WHERE clause`. `COUNT(*)` prints as `COUNT(*)`. Position: the function
name.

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

### `order-by-type`
`ORDER BY does not support expressions of type {type}`. Position: the ordering expression.

### `limit-type`
`LIMIT ... OFFSET ... expects {type}, got {type}`. Position: the value after `LIMIT` or `OFFSET`.

## Queries

### `scalar-subquery-columns`
`Scalar subquery cannot have more than one column unless using SELECT AS STRUCT to build STRUCT values`. Position:
the opening parenthesis of the subquery.

### `array-subquery-columns`
`ARRAY subquery cannot have more than one column unless using SELECT AS STRUCT to build STRUCT values`. Position:
`ARRAY`.

### `set-operation-columns`
`Queries in {set_operation} have mismatched column count; query {n} has {n} column(s), query {n} has {n} column(s)`,
where `{set_operation}` is `UNION ALL`, `UNION DISTINCT`, `INTERSECT DISTINCT` or `EXCEPT DISTINCT`, and the word is
`column` for one and `columns` otherwise. Position: the start of the first query whose count differs from the first
query's.

### `set-operation-types`
`Column {n} in {set_operation} has incompatible types: {type}, {type}`. Position: the start of the query that
introduces the incompatible type.
