# Language extensions enabled in our configuration

Our engines enable four GoogleSQL 2026.12.1 language features that `docs/googlesql-2026.12.1/` does not describe,
and they use one function the documentation does not list. This file specifies each as the analyzer resolves it. Error
message forms named here (`no-matching-function` and so on) are defined in `MESSAGES.md`.

The map functions (`MAP_GET`, `MAP_CONTAINS_KEY`, `MAP_KEYS_SORTED`, ...) are documented in
`docs/googlesql-2026.12.1/map_functions.md`, an excerpt of the release's combined function reference.

## 1. Lambda arguments

A lambda is written `param -> body` or `(param, ...) -> body` and is allowed only as an argument of a function whose
signature has a `FUNCTION<...>` parameter at that position. Its parameters are new names visible only in its body;
they hide outer names of the same spelling. The body is an expression; it may reference the enclosing query's
columns.

When a call is matched against a signature, a lambda argument matches a `FUNCTION<(T1, ..., Tn) -> R>` parameter only
if it has exactly n parameters; its parameter types are taken from the other arguments, and its body must resolve and
coerce to `R`. A lambda that does not fit makes the signature not match, so the call fails with
`no-matching-function` positioned at the call.

## 2. `ARRAY_REDUCE`

    ARRAY_REDUCE(array, initial, (acc, e) -> body [, ignore_nulls => BOOL])
    ARRAY_REDUCE(array, initial, (acc, e, i) -> body [, ignore_nulls => BOOL])

- `array` must be an `ARRAY<T1>`. The result type is `T2`, the type of `initial`.
- The lambda's parameters are `acc` of type `T2`, `e` of type `T1`, and, in the second form, `i` of type `INT64` (the
  element's 0-based offset). Its body must have type `T2` exactly or a type that coerces to it by the coercion rules
  for function arguments; for example `ARRAY_REDUCE([1.5], 0, (acc, e) -> acc + e)` does not match, because the body
  is `FLOAT64` and `initial` fixes `T2` as `INT64`.
- `initial` may not be an untyped `NULL`: `T2` must be known from it.
- A call that matches neither form fails with `no-matching-function` at the call.

## 3. `NULLIF` with a predicate

    NULLIF(value, v -> predicate)

Besides the documented `NULLIF(a, b)`, the second argument may be a one-parameter lambda. Its parameter has the type
of `value` and its body must be `BOOL`. The result has the type of `value`. A lambda with another parameter count, or
whose body is not `BOOL`, makes the call fail with `no-matching-function` at the call.

## 4. Arrays of arrays

An `ARRAY` may have `ARRAY` elements in expressions: array literals (`[[1, 2], [3]]`), typed literals
(`ARRAY<ARRAY<STRING>>[['a']]`), `ARRAY_AGG` of an array, `ARRAY_CONCAT` of arrays of arrays, and element access
(`m[OFFSET(1)]` is an `ARRAY<INT64>`). The element type of an array literal is the common supertype of its elements,
computed element type by element type (`[[1], [2.5]]` is `ARRAY<ARRAY<FLOAT64>>`); elements with no common
supertype fail with `array-elements-no-supertype` at the literal. Table columns still may not be arrays of arrays:
such a column definition fails with `arrays-of-arrays`.

## 5. `FUNCTION<...>` arguments of SQL functions

A SQL function (`CREATE [TEMP] FUNCTION`, not an aggregate or table function) may declare an argument of type
`FUNCTION<T -> R>` or `FUNCTION<(T1, ..., Tn) -> R>`. In the body the argument is called like a function,
`f(x)` or `g(a, b)`. A call of the SQL function passes a lambda in that position, matched as in section 1: the lambda
must have n parameters, which take the types `T1 ... Tn`, and its body must coerce to `R`; otherwise the call fails
with `no-matching-function` (whose function slot is `Lazy_resolution_function:` followed by the function's name).
`FUNCTION<...>` arguments may be combined with `ANY TYPE` arguments; such a function is templated.

## 6. `JAROWINKLER_SIMILARITY`

    JAROWINKLER_SIMILARITY(a, b [, prefix_scaling_factor => FLOAT64] [, prefix_boost_threshold => FLOAT64])

`a` and `b` are both `STRING` or both `BYTES`; the result is `FLOAT64`. Any other argument types fail with
`no-matching-function` at the call.
