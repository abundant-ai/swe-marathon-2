# What the editor reads from a check

This is the contract between the checker and our editor. Everything the editor reads from a run
is described here; everything else a run prints is free.

## C1. Report headers

`roc check --no-color` 0.1.0 prints one report per problem on standard error. Each report starts
with a header line:

    ── ✗ type mismatch ─────────────────────────────────────────────── main.roc:7:9

- The line starts with `──` (two U+2500 characters) and a space.
- Then the severity marker and a space: `✗` (U+2717) for an error, `●` (U+25CF) for a warning.
- Then the title in lower case, as listed in C2, and a space.
- Then a run of `─` characters (at least one), a space, and the location `path:line:column`, which
  ends the line (a report about the whole file, which no file the editor checks produces, has
  the bare path instead). The run of `─` pads the line to 80 columns when it fits; its length is
  not read.
- The path is the file as it was named on the command line (`main.roc`, since the editor always
  runs the checker from the project's folder); it has no spaces.
- Line and column are 1-based decimal numbers of one to nine digits, read as numbers (`09` reads
  as 9; the release build prints no leading zero). The column counts bytes of the UTF-8 line, so a
  tab counts as one column and a non-ASCII character as two, three or four.
- The location is where the report starts (C2). Where it ends is not read.

After all reports, the build prints a summary line (`── 2 errors and 1 warning ─── main.roc`): `──`,
a space, the counts (`<n> error` or `<n> errors`, `<n> warning` or `<n> warnings`, or one of each
joined by ` and `), a space, a run of `─`, a space and the path, which ends the line. It has no
marker and is not a report. On a file with no problems the build prints nothing on standard error
and `No errors found in <time> for main.roc` on standard output. The editor reads report headers
from both streams, each stream on its own: a report's text runs from its header to the next
header or summary line on the same stream, and a report printed on both streams is read twice. A
line is a header or a summary line only when the whole line has one of the two forms above. Any
other line, whatever it starts with (one that starts like a header but has no valid location, or
like a summary line but does not end in a path, included), is part of the report above it. It does not read the
summary line, the exit status, the prose, the source excerpt or the carets under it, and it does
not read the order of the reports. It reads at most 8 MB of each stream, so a run must print no
more than that on either one (the brief's limits).

## C2. Titles and where each report starts

These are the titles our customers' files produce, with the marker each carries. The editor reads
the header of every report; for the titles marked "types" it also reads the type text (C3, C4).

| Title | Marker | Types |
|---|---|---|
| `type mismatch` | ✗ | types |
| `missing method` | ✗ | types |
| `type does not support equality` | ✗ | types |
| `non exhaustive match` | ✗ | types |
| `non exhaustive destructure` | ✗ | types |
| `redundant pattern` | ● | |
| `effectful function name` | ● | |
| `effectful top level value` | ✗ | |
| `value is not polymorphic` | ✗ | |
| `recursive alias` | ✗ | |
| `infinite type` | ✗ | |
| `invalid number` | ✗ | |
| `name not in scope` | ✗ | |
| `unused variable` | ● | |
| `duplicate definition` | ● | |
| `does not exist` | ✗ | |

The release build has other titles (parse errors, `too many args`, `unconditional condition`,
reports from code it runs at compile time, and others; some appear in the examples). No file the editor checks
produces them, and a file that would is outside what the editor checks.

Where a report starts, by situation:

**type mismatch**
- A number, string or tag literal whose kind conflicts with the type its position requires (a
  record field, a tag payload, a list element, an `if` branch, an argument, a field of a record
  passed as an argument): at the literal. The required type may come from an annotation or be
  inferred, for example from how an unannotated function uses its parameter.
- A record literal whose fields differ from the record type it must have (a field missing, or a
  field the type does not have): at the record literal's `{`.
- A list literal whose elements' types conflict with each other, where no literal inside an
  element is to blame (for example a tuple among records): at the first element whose type
  conflicts with the elements before it.
- A record update `{ ..base, field: value }` that names a field the record's type does not have:
  at the first character of `base`.
- An interpolated expression (`${...}` inside a string) whose type is not `Str`: at the first
  character of the expression inside `${`.
- A field access on a record type that has no such field: at the `.` before the field name.
- A function whose number of parameters differs from its annotation, or an effectful function
  (`=>`) defined where its annotation says pure (`->`): at the lambda's first `|`.
- A function body whose type differs from the annotation's return type (for example a list
  where a record is declared): at the first character of the body expression.
- The `else` branch of an `if` whose type conflicts with the declared type (for example an empty
  list where `Str` is declared): at the start of that branch.
- An argument whose type conflicts with the parameter type, where no literal inside it is to blame
  (for example a tag passed where a record is needed): at the first character of the argument.
  The parameter type may be annotated or inferred.
- A method call with a number of arguments the method does not take: at the first character of
  the receiver (the expression before the `.`).
- A top-level value defined as another value whose type was already fixed differently by an
  earlier use (only functions are generalised): at the first character of the value's body.
- An `if` condition whose type is not `Bool`: at the first character of the condition.

**missing method**
- A method call on a value whose type has no such method (including a method called on a type
  variable whose `where` clause does not list it): at the method name after the `.`.
- An arithmetic operator (`+`, `-`, `*`, `/`) on a type that has no method for it, such as a
  list: at the first character of the left operand.
- A call passing a value whose type lacks a method a `where` clause of the called function
  requires, whether the clause is written in its annotation or inferred from its body: at the
  first character of the called function's name; when the function is called as a method
  (`items.sort()`), at the first character of the receiver (the expression before the `.`).
- A `for` loop over a value whose type has no `iter` method (a record, say): at the first
  character of that value.

**type does not support equality** - `==` or `!=` on a type without equality (such as a record
that holds a function): at the first character of the left operand.

**non exhaustive match** - a `match` that does not cover every value of its subject's type
(`if` guards cover nothing): at the `match` keyword.

**non exhaustive destructure** - a `=` whose left side is a pattern that does not cover every
value (such as `Circle(r) = shape` where `shape` may also be a `Square`): at the first character
of the pattern.

**redundant pattern** - a branch that can never match because earlier branches cover everything
it would match: at the first character of that branch's pattern.

**effectful function name** - a function whose body performs an effect but whose name does not
end in `!`: at the first character of the defined name.

**effectful top level value** - a top-level value (not a function) whose definition performs an
effect: at the first character of its body.

**value is not polymorphic** - a type annotation with a type variable on a value that is not a
function: at the first character of the annotation's name.

**recursive alias** - a type alias (`:`) that refers to itself: at that reference.

**infinite type** - a definition whose inferred type would contain itself: at the first character
of the defined name.

**invalid number** - a number literal outside the range of its type: at the literal.

**name not in scope** - a name used where nothing of that name is defined: at the name.

**unused variable** - a name that is bound and never used: a function parameter, a local constant,
or a name bound by a pattern (in a `match` branch, a destructuring `=` or a `for` loop): at its
name; for a name given to a whole pattern with `as` (`Ok(n) as whole`), at the first character of
that pattern. A name that starts with `_` is never reported as unused; using such a name gives a report of
another title (`underscore variable used`), which no file the editor checks produces.

**duplicate definition** - a name defined again where an earlier definition of it is in scope: a
second top-level definition, or a definition inside a block of a name already defined at top
level, as a parameter or earlier in the block: at the second definition's name.

**does not exist** - a qualified name (`Module.name`) whose module or type has no such item: at
the first character of the qualified name.

**Parentheses.** Where a rule above says a report starts at the first character of an expression
(an argument, a function body, an interpolated expression, a receiver) and that expression is
written in parentheses, the report starts at the first character inside them (inside all of them,
if there are several), not at a parenthesis. The one exception is the left operand of an operator
(`+`, `-`, `*`, `/`, `==`, `!=`): it starts at its own first character, an opening parenthesis
included.

## C3. Type text

For the titles marked "types" in C2, the editor reads the report's type text: its blocks, in the
order printed. A block starts right after a line whose last character is a colon (nothing after
it, not even a space; a carriage return before the line break is not part of the line) and that
starts in column 1 (with neither a space nor a tab before it), with at most one blank line between
them; it is the run of lines indented by four or more spaces that follows, and it ends at its
first blank line or at a line indented by fewer than four spaces. A block whose first line starts
with `- ` is a list of suggestions, not type text. Some reports of these titles print no type
text at all (a field name that is not in the record prints only suggestions, and two literals of
different kinds that nothing else gives a type print none); their type text is empty. A `type
mismatch` at an `if` condition prints one block: the condition's type. For
example, in

    It has the type:

        I64 => I64

    But the annotation says it should be:

        I64 -> I64

the type text is `I64 => I64` then `I64 -> I64`. The editor compares type text in a normal form
made of tokens (a name, a run of digits, or any other single character that is not white space),
so these never matter: line breaks and spaces between tokens, a comma right before a closing
bracket, and the names of type variables as long as the same variable has the same name everywhere
in the report. Everything else does, including white space inside a name or a number (which makes
two tokens of it) and, in a list of missing patterns (C4), which line each pattern is on. Types
print as follows:

- Builtin and nominal types by name: `Str`, `Bool`, `I64`, `U8`, `Dec`, `List(Str)`,
  `Try(I64, [ListWasEmpty])`, and a nominal type `Ledger` by its name, never by its backing type.
- Records as `{ name: Str, total: I64 }`, with the fields in alphabetical order whatever order
  they were written in. A record that may have more fields ends in `..`: `{ x: Dec, y: Dec, .. }`.
- Tag unions as `[Blue, Circle(Dec), Green]`, with the tags in alphabetical order. An open union
  ends in `..`.
- Functions as `Str, I64 -> Str`; an effectful function uses `=>`: `Str => Str`. A function type
  inside another type is wrapped in parentheses.
- A type alias (`Name : ...`) prints by its name where the value's type was written with that
  name, for example the type of a value matched on whose annotation names the alias.
- A type variable is a lower-case name. A variable whose type must have certain methods is printed
  with a `where` clause after the whole type, listing each requirement as
  `var.method : type`, for example a number literal whose type is not yet decided:
  `a where [a.from_numeral : Numeral -> Try(a, [InvalidNumeral(Str)])]`, and a string literal
  whose type is not yet decided: `b where [b.from_quote : Str -> Try(b, [BadQuotedBytes(Str)])]`.
  Inside a record, such a field prints as the variable, and the `where` clause follows the record.
  The requirements are listed by variable, in the order the variables' names first appear in the
  printed text, and one variable's requirements by method name in alphabetical order:
  `a, b -> c where [a.plus : a, a -> a, a.to_str : a -> d, b.times : b, b -> b, b.to_str : b -> e,
  e.concat : e, d -> c]`. A long clause is printed over several lines (`where [`, one requirement
  per line, `]`); the line breaks do not matter.
- An unannotated function prints as its inferred type, with the `where` clause its body implies:
  `|a, b| a.concat(b)` is `a, b -> c where [a.concat : a, b -> c]`, and `|p| p.count.is_empty()`
  is `{ count: a, .. } -> b where [a.is_empty : a -> b]`.
- A type the inference could not finish (its own part) prints as `_` followed by a name, such as
  `_ret` or `_arg`; it is a type variable like any other. A bare `_` is never a type variable: it
  stands for "anything" in a missing pattern (C4).

## C4. Pattern text

For `non exhaustive match` and `non exhaustive destructure`, the type text is two blocks, in this
order: the type of the value being matched, then the missing patterns, one per line. For example,
a `match` on a `Priority` that leaves out `Urgent` prints

    The value being matched on has type:
            Priority

    Missing patterns:
            Urgent

and `Circle(r) = shape`, where `shape` is a `[Circle(Dec), Square(Dec)]`, prints

    The value being destructured has type:
            [Circle(Dec), Square(Dec)]

    Missing patterns:
            Square(_)

so the type text is `Priority` then `Urgent`, and `[Circle(Dec), Square(Dec)]` then `Square(_)`.
Each missing pattern is on a line of its own. The editor compares the list as a multiset of lines:
which patterns are listed matters, and how many times, but not their order. Two patterns on one
line, or one pattern split over two lines, is a different list. (The release build splits a missing
pattern that does not fit its line; no file the editor checks has one.)

Which patterns are listed follows from one rule. The branches' patterns are read as rows of
columns, the value being matched as one column, and the missing patterns are found column by
column from the left:

- A branch with an `if` guard counts for nothing.
- If every row has a catch-all (`_` or a name) in the first column, that column prints as `_` in
  every missing pattern found from the other columns.
- Otherwise each constructor of the first column's type is taken in turn: each tag of a tag union,
  `True` and `False` of a `Bool`, `Ok` and `Err` of a `Try`, and the one constructor of a record or
  a tuple. The rows that can match it are kept: those that name it, and those with a catch-all
  there, whose catch-all stands for each of its payloads. Their payload columns take the place of
  the first column, and the search goes on. Each missing pattern found there is printed as that
  constructor with those payloads.
- When no row is left, every remaining column prints as `_`.
- Numbers and strings have no constructors: a column of them prints as `_`.
- A record's columns are its fields, taken in the order the match's patterns first name them, and
  a missing record prints its fields in that order (`{ size: Large, color: _ }`), not in
  alphabetical order. A record pattern with `..` names only the fields it lists.
- In a missing pattern, a `Bool` prints as `True` or `False`, without `Bool.`.
A missing pattern prints as a tag with its payloads as `_` (`Circle(_)`, `Err(_)`), `[]` or `[_]`
for list lengths, `False` for a Boolean, and `_` where only a catch-all would do (numbers,
strings).

- So a missing pattern inside a covered one prints nested, as deep as the uncovered part:
  `Ring(Err(_))` when `Ring(Ok(_))` is covered, `Err(Lost)` when `Err(Gone(_))` is covered.
- A list whose longer lengths are not covered prints as the shortest uncovered length followed by
  `..`: `[_, _, ..]` when `[]` and `[x]` are covered, `[_, ..]` inside a payload when only `[]` is.
- A tuple prints its missing parts in order with `_` for the rest: `(False, _)`.
- The value being matched prints by the rules of C3. The files the editor checks never match on a
  tuple, a list or a tag payload whose type is written with an alias name (the release build may
  then print the alias's definition instead of its name).

## C5. One problem, one report

In the files the editor checks, every problem produces exactly one report, at the place C2 gives,
and no report follows from another (for example, a use of a definition whose own body has an
error produces no second report). Correct files produce no report at all.

## C6. What the files are

- A file is a headerless app: top-level definitions, type definitions and a `main!` function,
  run on the built-in platform that provides `echo!`. There are no imports, no headers and no
  other modules.
- Files are from 10 to 2,000 lines long; a long file is mostly correct definitions, with its
  problems spread among them.
- In scope: records (with optional `?:` fields read with `.?`, and nominal records with defaulted
  `??` fields), tag unions (closed), tuples, lists, nominal types with methods
  (`Name := ... .{ ... }`, built and taken apart with `Name.{ ... }` and `Name.Tag`), recursive
  and mutually recursive definitions, type aliases, static dispatch and `where` clauses, operators
  and equality (`??`, `?` with a handler and `|>` included), `if`, `match` with guards, branch
  alternatives (`A | B`), `as` and list, number and nested patterns, destructuring, `Try`,
  effectful functions and `for` loops (over lists and ranges), number types and literals.
- A top-level value (a definition that is not a function, such as `limits = [36, 57]`) may carry
  an annotation or not. A value without one has the type inferred from its definition and its
  uses, and it is not generalised (only functions are), so all its uses share that one type. A
  top-level function may carry an annotation or not; a function without one has its inferred
  type, generalised, `where` clause included, and calls to it are checked against that type.
- Out of scope: imports of other modules or files, packages, platforms, `expect`, `crash`, `dbg`,
  `var`, `return`, effectful iteration with `for!` (and `stream` and `next!`), and anything whose
  report would come from code run at compile time.

## C7. What you can check against

No Roc build is available to you or to the checker. What the release build prints is shown by the
example programs in `/app/examples` and their recorded output (`outputs.json`), which
`run_examples.py` compares with a checker's as the editor would. Everything the editor reads is
stated in C1-C6; where this contract and the language reference leave a choice open, the files the
editor checks do not depend on it.

## C8. What matters most to our customers

Customers care most that the editor agrees with the release build on type mismatches, on method
calls (static dispatch, `where` clauses, operators and equality) and on `match` coverage. Every
other kind of problem in C2 matters too, each less: effects, generalisation, recursive types and
numbers, names, and the problems of plain files whose functions are all annotated and use only
plain types (`Str`, `I64`, `Bool`, lists of them, closed records and tags without payloads).

On every file the editor needs each problem's report with the release build's header and, for
the titles with type text, its type text printed as the release build prints it; no report the
release build would not print; and a run that finishes within its limits (C1 and the brief). What
a finished run printed is read whatever its exit status. A file whose reports are all exactly
right, header and type text, with nothing else, while its corrected version reports nothing, is
what customers value most; each right report counts on its own too.
