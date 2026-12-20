# What `nargo check` 1.0.0 reports, and how

This file describes the report of `nargo check` from the Noir 1.0.0 release for packages in
scope (C6): how its text maps to the JSON form `noir-check` prints (C1), every message its front
end prints for such packages (C2), how types, items and paths are written inside messages (C3,
C4), and when one diagnostic brings others with it (C5). C7 is the session protocol and C8 the
limits. The examples in `/app/examples` show all of it on real packages.

## C1. From nargo's report to JSON lines

nargo writes each diagnostic as a first line `SEVERITY: MESSAGE`, followed by a location header
`  ┌─ PATH:LINE:COLUMN`, a code frame and sometimes notes:

```
error: Expected type u8, found type u32
  ┌─ src/main.nr:4:17
  │
4 │     let z: u8 = y;
  │                 -
  │
```

becomes

```
{"severity": "error", "file": "src/main.nr", "line": 4, "column": 17, "message": "Expected type u8, found type u32"}
```

- `severity` is the word before the first colon: `error` or `warning`.
- `message` is the rest of that first line, after `: `, exactly as printed.
- `file`, `line` and `column` come from the first `┌─` header after that line. The path is
  relative to the package root with `/` separators. Lines and columns are 1-based; columns count
  characters (packages in scope are ASCII without tabs, so characters and bytes agree).
- Code frames, labels under the frame, secondary locations, notes, `help:` lines and the final
  `Aborting due to N previous errors` line carry nothing that is used.
- The order of lines does not matter. Two diagnostics can be identical; print each of them.
- A package that nargo accepts without warnings prints no diagnostic. Blank lines (empty, or
  only spaces, tabs and carriage returns) are ignored wherever they appear; every other line
  must be one JSON object in standard JSON (`NaN` and `Infinity` are not JSON).
- Warnings are printed whether or not there are errors.

The position nargo reports is the start of the diagnostic's primary source span. C2 names that
span for every message as the **position**: "the name" means the first character of the
identifier, "the expression" the first character of the whole expression (for a method call
`a.b(c)`, of its receiver `a`; for a chain `x.f(1).g(2)`, of `x`), "the keyword" its first
letter.

## C2. Message catalogue

Each entry gives an identifier, the severity, the message template, the position and the
condition. Placeholders are written `{name}`; C3 and C4 say how the values inside them are
written. A template line that ends with a backtick-less fragment (see TY_BINARY_BOOL) is printed
exactly that way. Entries are grouped by the compiler phase that reports them and sorted by
identifier within a phase.

### Definition collection, and the entry point

**DEF_DUPLICATE** (error)
`Duplicate definitions of {item} with name {name} found`
Position: the name in the first of the two definitions (the one earlier in the file).
When: two items of the same kind and name are defined in one module. `{item}` is `function` for
functions. Each clashing name is reported once.

**DEF_MISSING_METHOD** (error)
`Method `{name}` from trait `{trait}` is not implemented`
Position: the self type in the impl header (`impl Trait for Type` -> `Type`).
When: an `impl Trait for Type` lacks a method that the trait declares without a default body.
One diagnostic per missing method.

**DEF_OVERLAP** (error)
`Impl for type `{type}` overlaps with existing impl`
Position: the trait name in the header of the earlier of the two impls.
When: two impls of the same trait apply to the same type (for example the same `impl Trait for
Type` written twice). See also TY_MULTIPLE_IMPLS.

**ENTRY_INVALID_TYPE** (error)
`Invalid type found in the entry point to a program`
Position: the type as written, in the parameter list or after `->` of `main`.
When: the entry point (a function named `main` in the root file of the package, `src/main.nr`
or `src/lib.nr`) has a parameter or return type that is or contains a vector (`[T]`), a
reference (`&T`, `&mut T`) or a function type. One diagnostic per such type. Arrays, strings,
tuples and structs of other types are accepted. A `main` in any other module is an ordinary
function.

### Name resolution, and the rules about where code may run

**RES_COMPTIME_ONLY_TYPE** (error)
`Comptime-only type `{type}` cannot be used in non-comptime {item}`
Position: the type as written in the signature.
When: a function that is not `comptime` mentions a comptime-only type (`Quoted`,
`TypeDefinition`, `StructField` and the other `std::meta` types) in its parameter or return types.
`{item}` is `function`.

**RES_COMPTIME_VARIABLE** (error)
`Non-comptime variable `{name}` referenced in comptime code`
Position: the variable's name at the use.
When: code inside a `comptime { ... }` block (or another comptime context) reads a local variable
or parameter that belongs to the runtime function around it.

**RES_JUMP_CONSTRAINED** (error)
`{keyword} is only allowed in unconstrained functions`
Position: the keyword.
When: `break` or `continue` appears in a function that is not `unconstrained` (or in a closure
that is checked as part of one). `{keyword}` is the bare word `break` or `continue`, without
backticks.

**RES_LOOP_CONSTRAINED** (error)
``loop` is only allowed in unconstrained functions`
Position: the keyword `loop`.
When: a `loop` appears in a function that is not `unconstrained`.

**RES_LOOP_NO_BREAK** (error)
``loop` must have at least one `break` in it`
Position: the keyword `loop`.
When: a `loop` body contains no `break` that leaves that loop. It is reported whether or not the
function is unconstrained, so a constrained `loop` without `break` gets both loop messages.

**RES_MORE_PRIVATE** (error)
`Type `{type}` is more private than item `{item}``
Position: the name of the function.
When: a `pub` function's parameter or return type names a struct that is less visible than the
function (for example a struct without `pub` in a `pub fn` signature).

**RES_MULTIPLE_ITEMS** (error)
`Multiple applicable items in scope`
Position: the method-call expression.
When: a method call `x.m()` finds methods named `m` in more than one trait implemented for the
type of `x`, and nothing in scope makes one of them the only choice.

**RES_MUTABLE_GLOBAL** (error)
`Only `comptime` globals may be mutable`
Position: the global's name.
When: a `global` is declared `mut` without `comptime`.

**RES_NOT_FOUND** (error)
`cannot find `{name}` in this scope`
Position: the name.
When: a single-segment name used as a value (a variable, function or global) does not resolve in
the current scope.

**RES_NO_ASSOCIATED_ITEM** (error)
`no associated item named `{name}` found for `{type}``
Position: the last segment of the path (`Type::item` -> `item`).
When: a path `Type::item` names a function or constant that neither the type's own impls nor any
trait implemented for it provides, for example `S::default()` when `S` has no `Default` impl.

**RES_ORACLE_CONSTRAINED** (error)
`Usage of the `#[oracle]` function attribute is only valid on unconstrained functions`
Position: the `#` of the `#[oracle(...)]` attribute.
When: a function carrying `#[oracle(...)]` is not declared `unconstrained`.

**RES_PRIVATE** (error)
`{name} is private and not visible from the current module`
Position: the segment or name that is private: the item's segment in a `use` path or expression
path, the field name in a field access or struct literal, or the method name in a method call.
When: code outside the module that defines an item, field or method uses it although it is not
visible there (no `pub`, or `pub(crate)` does not apply). Each private use is reported.

**RES_PUB_PARAM** (error)
`unnecessary pub keyword on parameter for function {name}`
Position: the `pub` keyword.
When: a function other than the entry point marks a parameter `pub` (`fn f(x: pub u32)`).

**RES_PUB_RETURN** (error)
`unnecessary pub keyword on return type for function {name}`
Position: the `pub` keyword.
When: a function other than the entry point marks its return type `pub` (`fn f() -> pub u32`).

**RES_QUOTE_AT_RUNTIME** (error)
``quote` cannot be used in runtime code`
Position: the keyword `quote`.
When: a `quote { ... }` expression appears in a function that is not `comptime`.

**RES_TRAIT_BOUND** (error)
`The trait bound `{type}: {trait}` is not satisfied`
Position: the supertrait as written in the declaration of the trait that requires it
(`trait Top: Base` -> `Base`).
When: a type implements a trait whose declaration requires a supertrait, and the type does not
implement that supertrait. `{type}` is the implementing type and `{trait}` the supertrait.

**RES_UNRESOLVED_PATH** (error)
`Could not resolve '{name}' in path`
Position: the segment that does not resolve.
When: a segment of a multi-segment path (in a `use` or in an expression or type) names nothing in
the module or type before it. `{name}` is that segment.

**RES_WHILE_CONSTRAINED** (error)
``while` is only allowed in unconstrained functions`
Position: the keyword `while`.
When: a `while` loop appears in a function that is not `unconstrained`, including inside a
closure written in such a function.

### Type checking

**TY_ANNOTATION** (error)
`Type annotation needed`
Position: the expression whose type cannot be settled; for a call, the call expression.
When: after checking the whole function, a type variable that a value's type depends on is still
unknown, for example a call to `fn make<T>() -> [T; 0]` whose result type nothing fixes.

**TY_ARITY** (error)
`Function expects {expected} {parameters} but {found} {was} given`
Position: the call expression.
When: a function or method is called with a different number of arguments than its parameters
(for a method, not counting `self`). `{parameters}` is `parameter` when `{expected}` is 1 and
`parameters` otherwise; `{was}` is `was` when `{found}` is 1 and `were` otherwise.

**TY_ARRAY_ELEMENTS** (error)
`Non homogeneous array, different element types found at indices ({first},{second})`
Position: the first element of the array literal.
When: the elements of an array literal do not all have one type. `{first}` is 0 and `{second}`
the index of the first element whose type differs from element 0. There is no space after the
comma.

**TY_ASSIGN_IMMUTABLE** (error)
`Variable `{name}` must be mutable to be assigned to`
Position: the assigned name, at the start of the assignment.
When: an assignment (`x = ...`, `x += ...`) targets a `let` binding or parameter that is not
`mut`, including from inside a closure.

**TY_BINARY_BOOL** (error)
One fixed message per operator:
- `+`: `Cannot add a `bool` to a `bool` (no closing backtick)
- `-`: `Cannot subtract a `bool` from a `bool` (no closing backtick)
- `*`: `Cannot multiply a `bool` by a `bool` (no closing backtick)
- `/`: `Cannot divide a `bool` by a `bool``
- `%`: `Cannot calculate the remainder of a `bool` divided by a `bool``
- `>>`: `No implementation for `bool >> bool``
- `<<`: `No implementation for `bool << bool``

Position: the binary expression.
When: one of these operators is applied to two `bool` operands (`&`, `|`, `^` and the
comparisons are fine on `bool`).

**TY_CAST_BOOL** (error)
`Cannot cast `{type}` as `bool``
Position: the cast expression.
When: a value of a numeric type is cast `as bool`.

**TY_FIELD_BITWISE** (error)
`Bitwise operations are invalid on Field types. Try casting the operands to a sized integer type first.`
Position: the binary expression.
When: `&`, `|`, `^`, `<<` or `>>` has an operand of type `Field`.

**TY_FIELD_CMP** (error)
`Fields cannot be compared, try casting to an integer first`
Position: the comparison expression.
When: `<`, `<=`, `>` or `>=` compares two `Field` values.

**TY_FN_GENERICS** (error)
`Expected {expected} {generics} from this function, but {found} {were} provided`
Position: the call expression.
When: a turbofish (`f::<...>`) gives a function a different number of generic arguments than it
declares. `{generics}` is `generic` when `{expected}` is 1, else `generics`; `{were}` is `was`
when `{found}` is 1, else `were`.

**TY_FUNCTION_TO_CONSTRAINED** (error)
`Functions cannot be returned from an unconstrained runtime to a constrained runtime`
Position: the call expression of the unconstrained function.
When: constrained code calls an unconstrained function (inside `unsafe`) and the type the call
returns is or contains a function type. "The type the call returns" is the type after type
aliases are expanded and the function's generic parameters are replaced by the types inferred
at that call; "contains" looks through tuple elements, array elements and struct fields.

**TY_INDEX_TYPE** (error)
`Indexing arrays and vectors must be done with `u32`, not `{type}``
Position: the index expression.
When: an array or vector is indexed with an integer that is not `u32`.

**TY_INT_SIGN** (error)
`Integers must have the same signedness LHS is {lhs}, RHS is {rhs}`
Position: the binary expression.
When: an arithmetic or comparison operator has one signed and one unsigned integer operand.
`{lhs}` and `{rhs}` are `Signed` or `Unsigned`.

**TY_INT_WIDTH** (error)
`Integers must have the same bit width LHS is {lhs}, RHS is {rhs}`
Position: the binary expression.
When: an arithmetic or comparison operator has two integer operands of the same signedness but
different widths. `{lhs}` and `{rhs}` are the widths in bits.

**TY_ITEM_GENERICS** (error)
`{item} expects {expected} {generics} but {found} {were} given`
Position: the type name in the type expression.
When: a struct (or other generic item) is named with a different number of generic arguments
than it declares. `{item}` is the item's name; plurals as for TY_FN_GENERICS, with `given`.

**TY_LITERAL_RANGE** (error)
`The value `{value}` cannot fit into `{type}` which has range `{range}``
Position: the literal.
When: an integer literal whose type is fixed to a sized integer type lies outside that type's
range. `{range}` is `MIN..=MAX`, for example `0..=255` for `u8` and `-128..=127` for `i8`.

**TY_MISMATCH** (error)
`Expected type {expected}, found type {found}`
Position: the expression whose type was checked: the argument, the `let` initializer, the
condition, the element pushed, and so on.
When: an expression's type does not unify with the type its context requires, other than a
function's tail against its declared return type (TY_RETURN) and the cases with messages of their
own (integer width and sign, array literal elements, indices). `{expected}` is what the context
requires and `{found}` the expression's type.

**TY_MISSING_FIELD** (error)
`missing {fields} {names} in struct {struct}`
Position: the struct literal (its type name).
When: a struct literal omits fields. `{fields}` is `field` for one and `fields` for more.
`{names}` lists them in declaration order: `a`, `a and b`, `a, b and c`, or for four or more
the first three followed by ` and N other field` (`fields` when N is not 1).

**TY_MULTIPLE_IMPLS** (error)
`Multiple trait impls match the object type `{type}``
Position: the method-call expression.
When: a method call resolves to one trait, and that trait has more than one impl that applies to
the receiver's type (see DEF_OVERLAP).

**TY_MUTATE_IMMUTABLE** (error)
`Cannot mutate immutable variable `{name}``
Position: the variable's name inside `&mut`.
When: `&mut x` is taken of a binding or parameter `x` that is not `mut`.

**TY_MUT_CAPTURE** (error)
`Mutable variable {name} captured in lambda must be a mutable reference`
Position: the assigned name inside the closure.
When: a closure assigns to a `mut` variable of the enclosing function that it captured by value.

**TY_MUT_REF_TO_UNCONSTRAINED** (error)
`Cannot pass a mutable reference from a constrained runtime to an unconstrained runtime`
Position: the argument expression.
When: constrained code passes an argument whose type is or contains `&mut` to an unconstrained
function. As for TY_FUNCTION_TO_CONSTRAINED, the argument's type is the inferred one, and
"contains" looks through tuple elements and struct fields (`(&mut x, 1)`, or a struct value
with a `&mut` field built earlier and passed by name).

**TY_NOT_A_FUNCTION** (error)
`Expected a function, but found a(n) {type}`
Position: the call expression.
When: a value that is not of a function type is called.

**TY_NO_IMPL** (error)
`No matching impl found for `{constraint}``
Position: the expression that needs the impl: the operator expression for `==`, `<`, `+` and the
other operator traits, the path of a call through a trait or a generic function, or the
expression whose type must satisfy a where clause.
When: a trait constraint that a use requires has no impl for the concrete types involved, after
inference. This covers operators on structs without `Eq`, `Ord`, `Add` and the other `std` traits,
calls of generic functions whose bounds fail, `x.into()` without a matching `From`, and trait
calls in generated code (C5). `{constraint}` is written as in C4.

**TY_NO_MEMBER** (error)
`Type {type} has no member named {name}`
Position: the field name (in generated code, see C5).
When: a field access names a field the struct does not have.

**TY_NO_METHOD** (error)
`No method named '{name}' found for type '{type}'`
Position: the method-call expression.
When: no inherent method and no method of a trait in scope (with an impl or bound for the type)
has that name. On a generic type parameter only the traits in its bounds count.

**TY_REF_TO_CONSTRAINED** (error)
`Cannot pass a reference from an unconstrained runtime to an constrained runtime`
Position: the call expression of the unconstrained function.
When: constrained code calls an unconstrained function and the type the call returns (as for
TY_FUNCTION_TO_CONSTRAINED) is or contains a reference.

**TY_RETURN** (error)
`expected type {expected}, found type {found}`
Position: the return type as written in the signature (in generated code, see C5).
When: a function's tail expression has a type that does not unify with the declared return type.
Note the lower-case `expected`, which is what tells it apart from TY_MISMATCH.

**TY_SHARED_REF_WRITE** (error)
``{name}` is a `&` reference, so it cannot be written to`
Position: the reference's name after `*`.
When: code assigns through `*r` where `r` has type `&T` rather than `&mut T`.

**TY_TUPLE_INDEX** (error)
`Index {index} is out of bounds for this tuple {type} of length {length}`
Position: the index after the dot.
When: `t.N` names a tuple field past the end of the tuple.

**TY_TUPLE_PATTERN** (error)
`Expected a tuple with {expected} elements, found one with {found} elements`
Position: the tuple pattern's opening parenthesis.
When: a tuple pattern has a different number of elements than the tuple it destructures.
`{expected}` is the tuple's length and `{found}` the pattern's.

**TY_UNARY** (error)
`Cannot apply unary operator `{op}` to type `{type}``
Position: the unary expression (its operator).
When: unary `-` is applied to an unsigned integer.

**TY_UNCONSTRAINED_CALL** (error)
`Call to unconstrained function from constrained function is unsafe and must be in an unconstrained function or unsafe block`
Position: the call expression (for a method call, its receiver; for `f(x)` where `f` is a value,
the `f`; for `ops[i](x)`, the `ops`).
When: code that runs constrained calls an unconstrained function outside an `unsafe { }` block.
Whether code runs constrained follows the function it is written in: closures, trait method
bodies, generic functions and methods that attribute functions generate all take the runtime of
the function they are written in, not of their caller. What is called is decided by types and
names, not by spelling: a method call runs the method of the receiver's inferred type (two
types can each have a method of the same name, one unconstrained and one not; a trait method
is unconstrained when the trait declares it `unconstrained fn`); a call through a value (a
binding, a struct field read into a binding, an array element) is unconstrained when the
value's inferred type is `unconstrained fn(...) -> ...` (C3); and a plain name resolves in the
module where the call is written, so two modules can each define a function of the same name
with different runtimes.

**TY_UNCONSTRAINED_COERCE** (error)
`Converting an unconstrained fn to a non-unconstrained fn is unsafe`
Position: the expression of the unconstrained function value.
When: an unconstrained function is used as a value where the type written for it (a parameter,
a struct field, a `let` annotation) is a plain `fn(...) -> ...` type. Where nothing is written
and the type is inferred, the value keeps its `unconstrained fn` type instead (and TY_MISMATCH
or TY_UNCONSTRAINED_CALL may follow, as C3 and TY_UNCONSTRAINED_CALL describe).

**TY_UNKNOWN_OBJECT** (error)
`Object type is unknown in field access`
Position: the field name.
When: a field is accessed on a value whose type is still unknown at that point, typically because
the expression that produced it failed to resolve (C5).

**TY_UNUSED_RESULT** (warning)
`Unused expression result of type {type}`
Position: the expression statement.
When: an expression statement whose value is not `()` is discarded with `;` (for example
`a == b;`).

**TY_VECTOR_TO_CONSTRAINED** (error)
`Vectors cannot be returned from an unconstrained runtime to a constrained runtime`
Position: the call expression of the unconstrained function.
When: constrained code calls an unconstrained function and the type the call returns (as for
TY_FUNCTION_TO_CONSTRAINED: aliases expanded, generic parameters instantiated, looking through
tuple elements and struct fields) is or contains a vector (`[T]`).

### Warnings about unused and unneeded code

**WARN_NEVER_CONSTRUCTED** (warning)
`struct `{name}` is never constructed`
Position: the struct's name.
When: a struct that is not visible outside the crate is never built by a struct literal anywhere
in the package.

**WARN_UNNEEDED_MUT** (warning)
`variable does not need to be mutable`
Position: the binding's name after `mut`.
When: a `let mut` binding is never assigned, never borrowed with `&mut` and never mutated by a
method or closure.

**WARN_UNNEEDED_UNSAFE** (warning)
`Unnecessary `unsafe` block`
Position: the keyword `unsafe`.
When: an `unsafe { }` block calls no unconstrained function, or is written in a function that is
itself unconstrained.

**WARN_UNSAFE_COMMENT** (warning)
`Unsafe block must have a safety comment above it`
Position: the keyword `unsafe`.
When: an `unsafe { }` block that is needed has no `// Safety: ...` comment on the line above the
statement that contains it.

**WARN_UNUSED_ITEM** (warning)
`unused {item} {name}`
Position: the item's name (for an import, the imported name in the `use`).
When: an item that is not visible outside the crate is never referred to anywhere in the
package. `{item}` is `function`, `trait`, `global` or `import` (an unused struct gets
WARN_NEVER_CONSTRUCTED instead). Any reference counts, even one from inside another item that
is itself unused (so of two private functions where the first calls the second and nothing
calls the first, only the first is reported). A `pub` item counts as used, in binary and
library packages alike; `pub(crate)` items and items without `pub` do not. The entry point
(`main` in the root file) is never reported; a `main` in any other module is an ordinary
function.

**WARN_UNUSED_VARIABLE** (warning)
`unused variable {name}`
Position: the binding's name.
When: a `let` binding, pattern binding or function parameter is never used after it is
declared. Any use counts, including being the target of an assignment (`x = 1;`, `x += 1;`)
and being the base of an indexed or field assignment (`xs[i] = v;`, `p.x = v;`, `t.0 = v;`):
a binding that is only ever written is not reported. Names starting with `_` are never
reported.

## C3. How types are written inside messages

- Primitive types: `Field`, `bool`, `u1`, `u8`, `u16`, `u32`, `u64`, `u128`, `i8`, `i16`, `i32`,
  `i64`, and `()` for the unit type.
- An integer literal whose type nothing else fixes is written `Field` (so `[1, 2]` alone is
  `[Field; 2]`).
- A type is matched against the type expected for it as a whole. When an array literal's type
  does not agree with the expected array type, in its length or in its element type, nothing
  of the expected type passes to the literal, so its integer literals keep `Field`: `[0; 6]`
  returned from a function declared `-> [u32; 5]` gives `expected type [u32; 5], found type
  [Field; 6]`, and so does `[1, 2, 3, 4, 5, 6]`; `[1; 2]` returned as `[bool; 2]` is `[Field;
  2]`. When the lengths agree, the expected element type passes: `[300; 2]` returned as
  `[u8; 2]` is typed `[u8; 2]`, and `300` does not fit. An element whose type is already fixed
  keeps it: `[0 as u32; 6]`, or `[n; 6]` with `n: u32`, is `[u32; 6]`. (`/app/examples/ex-149`
  shows these.)
- Arrays `[T; N]` with the length as a number when it is known (`[u64; 6]`); vectors `[T]`;
  strings `str<N>`.
- Tuples `(A, B)`; a one-element tuple keeps its comma: `(A,)`.
- References `&T` and `&mut T`.
- Function types `fn(A, B) -> R`, and `unconstrained fn(A, B) -> R` for the type of an
  unconstrained function used as a value (`Expected type fn(u32) -> u32, found type
  unconstrained fn(u32) -> u32` when the two branches of an `if` give one of each). A closure
  type carries its captured environment:
  `fn[(u32,)](u32) -> u32` captures one `u32`; an environment still unknown is `fn[_](...)`.
- A struct is its name, with generic arguments in angle brackets when it has any: `Pair<u32,
  bool>`, `BoundedVec<u32, 4>`.
- A type that inference has not settled is `_` (for example `&mut _`).
- Comptime types are their names: `Quoted`, `TypeDefinition`, `StructField`.

## C4. How items, paths and constraints are written

- Names (`{name}`, `{item}`, `{trait}`, `{struct}`) are the identifiers as written in the source,
  without their module path.
- A trait constraint (`{constraint}`) is `Type: Trait`, with the trait's generic arguments in
  angle brackets (`M: From<u8>`) and associated-type bindings written `Name = Type` inside them
  (`S: Cont<Item = u16>`). An associated constant bound that is not pinned is written with `_`
  (`u8: Width<W = _>`).
- `{type}` in TY_MULTIPLE_IMPLS, RES_MORE_PRIVATE and DEF_OVERLAP is the type as in C3.

## C5. When one diagnostic brings others

- Errors and warnings are independent: a package with errors still gets every warning (unused
  bindings, unneeded `mut`, unneeded `unsafe`, unused items) that its code earns.
- A `use` whose last segment does not resolve gives RES_UNRESOLVED_PATH there, and each later use
  of that name in the module gives RES_NOT_FOUND. A name that does not resolve in an expression is
  reported once per use; the call or field access around it gets nothing more.
- A call whose callee failed to resolve gets no diagnostics for its arguments.
- A private item reached through a `use` gives RES_PRIVATE at the `use`; a private struct named in
  a `pub` signature also gives RES_MORE_PRIVATE at that function.
- A struct literal with a missing field gives only TY_MISSING_FIELD for the literal; a parameter
  that was only used for that field then also gets WARN_UNUSED_VARIABLE.
- When a value's type cannot be known because the call that produced it failed
  (RES_NO_ASSOCIATED_ITEM), field accesses on it give TY_UNKNOWN_OBJECT and nothing else.
- A closure passed where a function type is expected, whose own type does not match, gives
  TY_MISMATCH at the closure and TY_ANNOTATION at the call when the parameter's environment type
  is then left unknown.
- Passing `&x` where `&mut` is expected gives TY_MISMATCH at the argument, and if `x` was declared
  `mut` only for that borrow, WARN_UNNEEDED_MUT as well.
- Assigning through `*r` where `r` has type `&T` gives TY_MISMATCH (`Expected type &mut _, found
  type &T`) at the `*` and TY_SHARED_REF_WRITE at `r`.
- A `let` whose annotated type does not match its initializer gives TY_MISMATCH; the binding keeps
  the annotated type, so a tail that returns it may give TY_RETURN too.
- Overlapping impls give DEF_OVERLAP once; each method call that then has two impls to choose
  from gives TY_MULTIPLE_IMPLS.
- Code an attribute function generates: when an item carries `#[f]` and the comptime function `f`
  returns a `quote { ... }` whose contents become new items (for example an `impl` with new
  methods), diagnostics inside that generated code are reported at the attribute: the line of its
  `#[` and the column of `#`. Uses of the generated methods elsewhere are checked as ordinary
  code, at their own positions.
- Code a derive generates: for `#[derive(Trait)]` on a struct, where `Trait` names its generator
  with `#[derive_via(g)]`, diagnostics inside the generated impl are reported where the offending
  tokens are written inside `g`'s `quote { ... }`. A token that comes from a `$name`
  interpolation is reported at `name` (the character after the `$`).
- What generated code contains is whatever the comptime function computed: its loops over
  `fields_as_written()`, its branches on field types (`is_bool()`, `as_integer()`, ...) and the
  values it interpolates (a field count used as an array length, a field's type used as a
  return type). Generated items can call other generated items; a diagnostic in the code of an
  item's attribute function is reported at that item's attribute, whichever generated item the
  failing call names.
- An unsafe block that no longer calls anything unconstrained gives WARN_UNNEEDED_UNSAFE, whatever
  else is wrong around it.

## C6. Scope

In scope:
- packages of type `bin` or `lib` with no `[dependencies]` and no workspace, of up to 9 source
  files and 1,500 lines, in ASCII with no tabs; the root file is `src/main.nr` for `bin` and
  `src/lib.nr` for `lib`, and a module `name` declared with `mod name;` lives in `name.nr` or
  in `name/mod.nr` beside the file that declares it (never both, and never neither);
- the language as `docs/noir-1.0.0/language` and `docs/noir-1.0.0/project_structure` describe
  it, with `std` as shipped in `/app/stdlib`;
- comptime code, attributes, `derive` and `derive_via`.

Out of scope (no package that needs them is used):
- enums, contracts, `#[test]`, `#[fuzz]` and `#[export]` functions, the data bus,
  `#[foreign]`/`#[builtin]`;
- packages that do not parse, and diagnostics from the parser or lexer;
- diagnostics located in `std`, and `bug:` diagnostics;
- `Prover.toml` and the exit status.

## C7. Session protocol

`noir-check --session PACKAGE_DIR` starts from the package on disk and reads JSON-lines requests
on standard input until it closes:

- `{"set": PATH, "text": TEXT}` sets the text of the file at `PATH` (relative to the package root),
  creating it if needed. It prints nothing.
- `{"delete": PATH}` removes that file. It prints nothing.
- `{"check": true}` checks the package as it stands and prints one line
  `{"diagnostics": [ ... ]}` whose array holds the objects of C1, ending with a line break, then
  flushes standard output.

Requests come one at a time; the next request is written only after the reply to a `check` has
been read. A session may add a module file with `set` (together with a `set` of the file that
declares it) and later `delete` it again. It may also move a module from `src/name.nr` to
`src/name/mod.nr` or back, with `mod name;` left as it is: a `delete` of one and a `set` of
the other come before the next `check`, and the module's text may change in the move.

`/app/examples` holds one session among the packages: its `session.jsonl` holds the requests
and `replies.jsonl` the reply to each `check`.

Blank lines in the output are ignored, and nothing written after the reply to the last `check`
is read. A reply over the size limit (C8) is not used, and the session goes on with the same
process. A reply that is late, missing or not of the form above is not used either; the editor
then starts the program again on the package as it was on disk, writes every earlier `set` and
`delete` request to it again, and goes on with the next `check`. The editor starts the program
again at most twice in a session; after that it sends no more requests.

## C8. How the checker is run, and limits

- Each run is one process per package or per session, started as another unprivileged user,
  with the package copied into a fresh folder of its own. `/app/rebuild` is read-only to it, so
  nothing can be written next to the program. `HOME` and `TMPDIR` are fresh, empty folders for
  each run, and nothing written in one run is there in another. The environment holds only
  `PATH` (`/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`),
  `HOME`, `TMPDIR`, `LANG` and `LC_ALL` (`C.UTF-8`) and `TZ` (`UTC`). Standard error is
  discarded.
- No network. Besides the system's own programs and libraries, the machine holds `/app/rebuild`,
  `/app/stdlib` (the same library) and the package; `/app/examples`, `/app/docs` and your home
  folder are not there.
- What a run writes, under `$TMPDIR`, `$HOME` or the package folder, may take at most 1 GB and
  100,000 files, folders and links at a time, not counting the package as it was given.
- Helpers of its own are fine, up to 256 processes and threads in all.
- Memory: 2 GiB of address space per process and 2 GiB resident for all its processes together.
  Plan on one CPU.
- Time: a package, at most 10 seconds; a session, at most 10 seconds for the first check and 2
  seconds for each later check, except that the first check a restarted program answers (C7)
  also has 10 seconds. A check's time starts when the editor sends it, right after the `set`
  and `delete` requests that come before it, so it includes reading and applying them. After a
  restart, the editor first writes the earlier requests again and the ones before the check,
  waiting up to 10 seconds for the program to read them (if it does not, that check fails), and
  the check's time starts after that.
- Output under 8 MB and 1,000 diagnostics per package and per reply of a session, blank lines
  not counted; messages of at most 4,096 bytes; line and column at least 1; no file written
  past 256 MB (a program ended by SIGXFSZ has gone over that limit). How the program exits is
  not used otherwise.
- `/app/rebuild` is used as it is left. The program, run as another user, sees each file and
  folder there with the read and execute permission its owner (you) has on it and with no
  write permission. If the folder holds more than 1 GiB when the work ends, the intermediate
  output of Cargo builds in it (`target/*/deps`, `target/*/incremental`, `target/*/build`,
  `target/*/.fingerprint`) is removed first. Relative links inside it stay, an absolute link
  to a place inside it becomes the same relative link, and links that lead out of it or
  nowhere, and pipes, sockets and devices, are removed.
