# How ty 1.0.0 behaves on our customers' projects

These notes describe the behaviour of ty 1.0.0 that decides which diagnostics our customers'
projects get and where. They were written from ty's published documentation (in
`/app/docs/ty-1.0.0/`) and from the output we recorded from the official build on projects like
the ones in `/app/examples/`. The configuration is the one in `PROJECTS.md` (P2). Where a
statement names a rule, `PROJECTS.md` (P3) says where that rule's location starts and lists
examples that show it. When these notes, the documentation and the recorded outputs disagree,
the recorded outputs are right.

The small code fragments below are illustrations written for these notes; each was checked
against ty 1.0.0 under the P2 configuration.

## S1. Declared and inferred types

- A name, attribute or parameter has a *declared* type when it is annotated (`x: int`,
  `self.items: list[str] = []`, `def f(count: int)`), and an *inferred* type from each binding.
  `docs/features/type-system.md` describes how ty keeps the two apart.
- Every binding of a name or attribute with a declared type is checked against that type. A
  value that is not assignable is `invalid-assignment`:
  - for an annotated assignment or a plain assignment to a declared name, the location is the
    assigned value (`limit: int = "high"` reports at `"high"`);
  - for an assignment to an attribute through an instance (`item.size = "big"`), the location
    is the target, `item.size`;
  - for a subscript assignment that the container rejects, and for rebinding a `Final` name,
    the location is the whole assignment statement.
- An attribute assigned in `__init__` without an annotation (`self.count = 0`) gets a declared
  type from that assignment (here `int`), so a later `item.count = "x"` is `invalid-assignment`.
- An attribute that the class never defines cannot be assigned through an instance:
  `item.extra = 1` is `missing-attribute` ("Unresolved attribute ...") at the target.
- Literal values keep literal types in messages (`Literal[3]`, `Literal["a"]`), and a literal
  is assignable wherever its base type is. `int` is accepted where `float` or `complex` is
  declared, and `bool` where `int` is declared (the numeric promotions of the typing spec).
- Where the declared type of a target guides inference (bidirectional inference), container
  displays take the declared element type: `xs: list[float] = [1, 2]` is accepted, while
  `data: dict[str, int] = {"a": 1, b"b": 2}` is `invalid-assignment` at the display.

## S2. `Unknown`, and what a diagnostic leaves behind

- `docs/reference/typing-faq.md` explains `Unknown`: ty's name for a type it cannot know, which
  behaves like `Any`. Every operation on an `Unknown` value is accepted and gives `Unknown`
  again: attribute access, calls, subscripts, arithmetic.
- **Return types are not inferred.** P2 keeps `return-type-inference = "never"`, the default
  (`docs/reference/configuration.md`), so calling a function or method without a return
  annotation gives `Unknown`. Lambdas are the exception: their result is inferred.
- **An expression that fails takes type `Unknown`.** After an unresolved name, a missing
  attribute, a call that cannot be bound, an unsupported operator, an invalid subscript and
  similar errors, the failing expression's value is `Unknown`, and everything computed from it
  is `Unknown` too. Nothing further is reported on those values, with one exception below.
  - `total = count + missing_name` reports `unresolved-reference` once; `total.anything`
    afterwards reports nothing.
- **`unsound-return` is on.** P2 enables `unsound-return` at level `error`
  (`docs/reference/rules.md`). A `return` statement in a function whose return annotation is
  fully static (no `Any` or `Unknown` anywhere in it) reports `unsound-return` at the returned
  expression when the returned value's type is not a subtype of the annotation. A returned
  value whose type is `Unknown`, or a union containing `Unknown` (`Literal[0] | Unknown`), is
  never a subtype, so:
  - returning the result of an unannotated function from a function annotated `-> int` reports
    `unsound-return`;
  - **every `return` of a value that an earlier error turned into `Unknown` reports
    `unsound-return`**, in addition to the earlier error. `return count + missing_name` in a
    function annotated `-> int` gives both `unresolved-reference` (at `missing_name`) and
    `unsound-return` (at `count + missing_name`).
  - A returned value that is wrong but known (not `Unknown`) reports `invalid-explicit-return`
    instead, never both.
  - `unsound-return` does not apply when the annotation mentions `Any` or is a bare generic
    such as `tuple` or `list` (whose arguments are implicitly `Unknown`).
- A failed import still binds the names it lists, to `Unknown`: after
  `from typng import Protocol` (`import-not-found` at `typng`), `class Floaty(Protocol)` is
  accepted. After `from collections import OrderdDict` (`missing-module-member` at
  `OrderdDict`), `OrderdDict` is `Unknown`, and a later use of the name the author meant,
  `OrderedDict`, reports `unresolved-reference`, since nothing binds it.

## S3. Narrowing

- ty narrows the declared type of a name, an attribute chain or a subscript with a literal key
  inside the branches of `if`, `elif`, `while`, conditional expressions, `match` cases,
  `assert`, comprehensions' `if` clauses, and after `return`, `raise`, `break` and `continue`
  in the other branch. The forms recognised are those of the typing spec: `isinstance` and
  `issubclass` (with a class or a tuple of classes), `is None` / `is not None`, `==` and `!=`
  against literals and enum members, `in` against a literal container, truthiness, `callable`,
  user-defined `TypeIs` and `TypeGuard` functions, `type(x) is C`, and the patterns of `match`.
- `TypeIs[T]` narrows in both branches (to `T` in the positive branch and away from `T` in the
  negative one); `TypeGuard[T]` narrows only the positive branch.
- A narrowing holds until the name is rebound, deleted or the branches join. In a nested
  function or lambda, a narrowing of an outer variable holds only if the variable is never
  reassigned after the nested function is defined.
- A walrus (`if (m := text.find(c)) >= 0:`) binds and narrows the new name.
- A diagnostic does not narrow. After `item.blink()` reports `missing-union-attribute` on an
  `item: Buoy | None`, a second `item.blink()` reports it again.
- Using an attribute that only some members of a union have is `missing-union-attribute` at
  the attribute expression; using a union where one member is not accepted (passing
  `str | None` to `len`) is `invalid-argument-type`; an operator that one member does not
  support is `unsupported-operator`.

## S4. Reachability

- ty does not report anything in code it considers unreachable (`docs/reference/rules.md`,
  `redundant-condition`). Code is unreachable after `return`, `raise`, `continue`, `break`, a
  call to a function annotated `NoReturn` or `Never`, and inside a branch whose condition is
  statically `False`.
- Conditions on `sys.version_info` (against Python 3.13) and `sys.platform` (`"linux"`) are
  decided statically, so only the matching branch is checked and only its definitions exist.
- `assert_never(x)` reports `type-assertion-failure` at the call when the narrowed type of `x`
  at that point is not `Never`, for example when an `elif` chain over an enum or a union misses
  a member.
- `redundant-condition` (level `warn`) reports a condition whose truthiness is fixed by its
  type rather than by its value, for example testing a function object (`if helper:`) or a
  coroutine that was not awaited. It is deliberately not comprehensive: a comparison such as
  `x is None` on a name whose declared type excludes `None` is not reported, and conditions that
  are literally `True`, `False`, `0` or `1`, short-circuit effects and walrus conditions are
  left alone.

## S5. Unbound names

- A name used where no binding of it can reach is `unresolved-reference` (level `error`).
- A name used where some paths bind it and some do not is `possibly-unresolved-reference`.
  P2 turns this rule on at level `warn`, so it is printed and counts like any other diagnostic.
  The usual causes: a binding only inside an `if` (without an `else` that also binds it), a
  `for` or `while` body (the loop may run zero times), a `try` body whose `except` branch does
  not bind it, or a `del` on one branch.
- Each use of such a name reports separately. A use that is itself unreachable reports nothing.
- An attribute that the class never defines, read through an instance or the class, is
  `missing-attribute` at the attribute expression.

## S6. Calls

- Arguments are bound to parameters the way Python binds them (positional-only `/`,
  keyword-only `*`, `*args`, `**kwargs`, defaults). One call can report several problems, each
  once:
  - a required parameter that receives nothing: one `missing-argument` for the whole call (at
    the call), however many parameters are missing;
  - too many positional arguments: one `too-many-positional-arguments`, at the first surplus
    argument;
  - a keyword that names no parameter: `unknown-argument` at that keyword (`name=value`); the
    parameter it was meant for then reports `missing-argument` if it is required;
  - a parameter given twice (positionally and by keyword): `parameter-already-assigned` at the
    keyword;
  - a positional-only parameter passed by keyword: `positional-only-parameter-as-kwarg` at the
    keyword;
  - an argument whose type is not assignable to its parameter: `invalid-argument-type` at the
    argument (for a keyword argument, at the whole `name=value`).
- When binding fails, the call's result is `Unknown` (S2).
- Calling a value that is not callable is `not-callable` at the call.
- **Overloads.** A call to an overloaded function is checked against each overload in order.
  If none matches, the call reports one `no-matching-overload` at the call, whatever the
  reason (arity or types). This applies to the standard library's overloaded functions and
  methods as well (`max`, `sorted`, `dict.get`, `str.join`, `range`, ...). A function whose
  `@overload` declarations number fewer than two reports `single-overload`; overloads whose
  implementation does not accept every overload's arguments report
  `inconsistent-overload-implementation` at the implementation's name.
- Constructing a class checks the arguments against its `__init__` (and `__new__`, when a
  class defines it). Constructing a class with an unimplemented abstract method is
  `abstract-class-instantiation` at the call. A `TypedDict` called as a constructor checks each
  keyword against its key: an unknown key is `unknown-typed-dict-constructor-key`, a missing
  required key is `missing-typed-dict-key` (at the class name being called), and a value of the
  wrong type is `invalid-argument-type` at that value.
- A coroutine function called without `await`, as a statement, is `unused-awaitable` (level
  `warn`). `await` applied to something that is not awaitable is `invalid-await`.

## S7. Assignability, protocols and TypedDict

- Assignability follows the typing spec. Classes are nominal; protocols are structural: a class
  satisfies a protocol when every protocol member exists on it with a compatible kind and type
  (a method for a method, a property or attribute for an attribute, a settable attribute for a
  plain mutable attribute). Passing a class that does not satisfy the protocol is
  `invalid-argument-type`.
- `isinstance` against a protocol not decorated `@runtime_checkable` is
  `isinstance-against-protocol`.
- `TypedDict` displays assigned to a declared `TypedDict` type are checked key by key: an
  unknown key reports `unknown-typed-dict-constructor-key` at that key, a missing required
  key reports `missing-typed-dict-key` at the display, and a value of the wrong type reports
  `invalid-argument-type` at the value. Reading or writing an unknown key with a literal
  subscript is `invalid-typed-dict-key` at the key; writing a `ReadOnly` key is
  `invalid-assignment`.
- `Callable[[A, B], R]` parameters are positional; a callable with keyword-only or differently
  typed parameters is not assignable to it.

## S8. Generics

- PEP 695 classes, functions and aliases, and legacy `TypeVar`/`Generic`, behave as the typing
  spec says. A type variable's bound or constraints are checked when it is solved at a call:
  an argument outside the bound is `invalid-argument-type` at the argument, with a message
  naming the bound.
- A generic class or alias used in an annotation without type arguments (`list`, `dict`,
  `Box`) is `missing-type-argument`, which P2 turns on at level `error`; it is reported at the
  bare name. Its implicit arguments are `Unknown` (S2).
- Too many type arguments is `invalid-type-arguments` at the first surplus argument
  (`list[int, str]` reports at `str`); too few arguments to a class with several type
  parameters (`dict[str]`) is `invalid-type-arguments` at the whole subscripted annotation.
  Wrong argument counts to special forms (`Callable[[int], str, int]`) are `invalid-type-form`
  at the whole subscript.
- Specialising a class that is not generic in an annotation (`Plain[int]`) is
  `invalid-type-form`.
- Type parameter defaults (PEP 696) fill in omitted trailing arguments.

## S9. Overrides and class checks

- A method that overrides a base-class method must accept every call the base method accepts
  and return a subtype of what it returns (Liskov). Otherwise:
  - `incompatible-method-override` at the overriding method's name, for narrower parameter
    types, a wider return type, an extra required parameter, or a missing parameter;
  - `lost-keyword-for-regular-parameter` at the overriding method's name, when a parameter
    that callers could pass by keyword is renamed or made positional-only.
- An attribute redeclared in a subclass with a type that is not assignable to the inherited
  one is `incompatible-attribute-override` at the attribute's name in the subclass.
- Overriding a method decorated `@final` is `override-of-final-method` at the overriding
  method's name; subclassing a class decorated `@final` is `subclass-of-final-class` at the
  base class expression in the class header.
- The `@override` decorator requires a base method of the same name
  (`invalid-explicit-override` at the method's name otherwise).
- A decorator that ty cannot resolve, or whose return type is `Unknown`, makes the decorated
  function's type unknown: with P2 this reports `dynamic-function-decorator-return` at the
  decorator (starting at its `@`), in addition to any error in the decorator expression itself.

## S10. Dataclasses, enums, NamedTuple, NewType

- A dataclass field without a default after one with a default is
  `invalid-dataclass-field-order` at the later field's name. `kw_only=True` lifts the rule.
- Assigning to a field of a `frozen=True` dataclass instance is `invalid-assignment` at the
  target (the message calls the field a read-only property).
- `__post_init__` must accept the `InitVar` fields in order, with their types; otherwise
  `invalid-dataclass-post-init` at the method's name.
- Enum members are reached as attributes of the enum class; a misspelled member is
  `missing-attribute`. The value of an `auto()` member of a plain `Enum` is an `int` literal
  (`Literal[1]` for the first member).
- A NamedTuple is a tuple: unpacking and indexing use its field types, and an index past its
  last field is `index-out-of-bounds` at the subscripted value.
- `NewType("Name", base)` makes a distinct subtype: passing the base type where the new type is
  declared is `invalid-argument-type`.

## S11. Async functions, generators and returns

- A function with a return annotation other than `None` must return a value on every path that
  can reach the end of its body. Otherwise `invalid-implicit-return` at the return annotation
  (the message says "can implicitly return" or "always implicitly returns"). A body that is
  only `pass`, `...` or a docstring reports `invalid-implicit-return-in-function-with-stub-body`
  instead.
- A bare `return` in such a function is `invalid-explicit-return` at the whole statement;
  `return value` with a wrong (known) type is `invalid-explicit-return` at the value.
- In a generator annotated `Iterator[T]`, `Iterable[T]` or `Generator[T, S, R]`, each
  `yield value` whose type is not assignable to `T` is `invalid-yield` at the value. A function
  containing `yield` whose return annotation is not an iterator or generator type is
  `invalid-generator-return-type` at the return annotation.
- `async def f() -> T` is called to produce a coroutine; `await f()` gives `T`. Using the
  coroutine itself where `T` is expected is `invalid-argument-type`, `invalid-assignment` or
  `unsupported-operator`, as for any other wrong type.

## S12. The standard library and built-in behaviour

- The standard library comes only from the stubs in `/app/typeshed/` (P4 lists the modules our
  projects import). Signatures, overloads, generic parameters and `@final` markers are read
  from them, including the `VERSIONS` file and `sys.version_info` branches inside the stubs.
- As the typing spec requires, some standard-library names mean more than their stubs say:
  `dataclass` and `field`, `Enum` and `auto`, `NamedTuple`, `TypedDict`, `NewType`, `TypeVar`,
  `ParamSpec`, `Protocol`, `runtime_checkable`, `overload`, `final`, `override`,
  `abstractmethod`, `property`, `classmethod`, `staticmethod`, `assert_never`, `cast`,
  `isinstance`, `issubclass` and `super()`.
- An import of a module that does not exist is `import-not-found` at the module name; an import
  of a name the module does not define is `missing-module-member` at that name (S2 says what
  happens to later uses).
