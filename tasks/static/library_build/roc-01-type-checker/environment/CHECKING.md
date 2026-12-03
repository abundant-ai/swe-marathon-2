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
- Then a run of `─` characters (at least one), a space, and the location `path:line:column`. The
  run of `─` pads the line to 80 columns when it fits; its length is not read.
- The path is the file as it was named on the command line (`main.roc`, since the editor always
  runs the checker from the project's folder).
- Line and column are 1-based. The column counts bytes of the UTF-8 line, so a tab counts as one
  column and a non-ASCII character as two, three or four.
- The location is where the report starts (C2). Where it ends is not read.

After all reports, the build prints a summary line (`── 2 errors and 1 warning ─── main.roc`), which
has no marker and is not a report. On a file with no problems it prints nothing on standard error
and `No errors found in <time> for main.roc` on standard output. The editor reads report headers
from both streams; it does not read the summary line, the exit status, the prose, the source
excerpt or the carets under it, and it does not read the order of the reports.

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
  element is to blame (for example one record element missing a field): at the first element
  whose type conflicts with the elements before it.
- A record update `{ ..base, field: value }` that names a field the record's type does not have:
  at the first character of `base`.
- An interpolated expression (`${...}` inside a string) whose type is not `Str`: at the first
  character of the expression inside `${`.
- A field access on a record type that has no such field: at the `.` before the field name.
- A function whose number of parameters differs from its annotation, or an effectful function
  (`=>`) defined where its annotation says pure (`->`): at the lambda's first `|`.
- A function body whose type differs from the annotation's return type (for example a number
  where `Str` is declared): at the first character of the body expression.
- The `else` branch of an `if` whose type conflicts with the declared type (for example a tag the
  declared closed tag union does not have): at the start of that branch.
- An argument whose type conflicts with the parameter type, where no literal inside it is to blame
  (a record argument missing a field, an effectful lambda passed where a pure function is
  needed): at the first character of the argument. The parameter type may be annotated or
  inferred.
- A method call with a number of arguments the method does not take: at the first character of
  the receiver (the expression before the `.`).
- A top-level value defined as another value whose type was already fixed differently by an
  earlier use (only functions are generalised): at the first character of the value's body.

**missing method**
- A method call on a value whose type has no such method (including a method called on a type
  variable whose `where` clause does not list it): at the method name after the `.`.
- An arithmetic operator (`+`, `-`, `*`, `/`) on a type that has no method for it, such as a
  record: at the first character of the left operand.
- A call passing a value whose type lacks a method a `where` clause of the called function
  requires, whether the clause is written in its annotation or inferred from its body: at the
  first character of the called function's name.

**type does not support equality** - `==` or `!=` on a type without equality (such as a
function): at the first character of the left operand.

**non exhaustive match** - a `match` that does not cover every value of its subject's type
(`if` guards cover nothing): at the `match` keyword.

**non exhaustive destructure** - a `=` whose left side is a pattern that does not cover every
value (such as `Ok(x) = result`): at the first character of the pattern.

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

**unused variable** - a function parameter or a local constant that is never used: at its name.

**duplicate definition** - a name defined a second time in the same scope (top level or inside a
block): at the second definition's name.

**does not exist** - a qualified name (`Module.name`) whose module or type has no such item: at
the first character of the qualified name.

## C3. Type text

For the titles marked "types" in C2, the editor reads the report's type text: every block of
lines indented by four or more spaces that comes right after a line ending in a colon (with at most
one blank line between them), in the order printed, except a list of suggestions (a block whose
first line starts with `- `). For example, in

    It has the type:

        I64 => I64

    But the annotation says it should be:

        I64 -> I64

the type text is `I64 => I64` then `I64 -> I64`. The editor compares type text in a normal form,
so these never matter: line breaks and spaces, a comma right before a closing bracket, and the
names of type variables as long as the same variable has the same name everywhere in the report.
Everything else does. Types print as follows:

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
  `|a, b| a + b` is `a, a -> a where [a.plus : a, a -> a]`, and `|p| p.total.to_str()` is
  `{ total: a, .. } -> b where [a.to_str : a -> b]`.
- A type the inference could not finish (its own part) prints as `_` followed by a name, such as
  `_ret` or `_arg`; it is a type variable like any other. A bare `_` is never a type variable: it
  stands for "anything" in a missing pattern (C4).

## C4. Pattern text

For `non exhaustive match` and `non exhaustive destructure`, the type text is the type of the value
being matched followed by the missing patterns, one per line, as one block: a tag with its
payloads as `_` (`Circle(_)`, `Err(_)`), `[]` or `[_]` for list lengths, `False` for a Boolean,
and `_` where only a catch-all would do (numbers, strings).

- A missing pattern inside a covered one prints nested, as deep as the uncovered part:
  `Ring(Err(_))` when `Ring(Ok(_))` is covered, `Err(Lost)` when `Err(Gone(_))` is covered.
- A list whose longer lengths are not covered prints as the shortest uncovered length followed by
  `..`: `[_, _, ..]` when `[]` and `[x]` are covered, `[_, ..]` inside a payload when only `[]` is.
- Several missing patterns are listed with tags in alphabetical order, as in types (`Awe`,
  `Bliss(_, _)`, `Zest`), and list lengths from the shortest (`[]`, then `[_, _, ..]`).
- A tuple prints its missing parts in order with `_` for the rest: `(False, _)`.

## C5. One problem, one report

In the files the editor checks, every problem produces exactly one report, at the place C2 gives,
and no report follows from another (for example, a use of a definition whose own body has an
error produces no second report). Correct files produce no report at all.

## C6. What the files are

- A file is a headerless app: top-level definitions, type definitions and a `main!` function,
  run on the built-in platform that provides `echo!`. There are no imports, no headers and no
  other modules.
- Files are from a few lines to 2,000 lines long; a long file is mostly correct definitions, with
  its problems spread among them.
- In scope: records, tag unions (closed), tuples, lists, nominal types with methods
  (`Name := ... .{ ... }`), type aliases, static dispatch and `where` clauses, operators and
  equality, `if`, `match` with guards and list, number and nested patterns, destructuring,
  `Try`, effectful functions and `for` loops, number types and literals.
- Every top-level value (a definition that is not a function) carries an annotation unless a
  situation in C2 leaves it out. A top-level function may carry one or not; a function without one
  has its inferred type, generalised, `where` clause included, and calls to it are checked
  against that type.
- Out of scope: imports of other modules or files, packages, platforms, `expect`, `crash`, `dbg`,
  `var`, `return`, and anything whose report would come from code run at compile time.

## C7. The licensed build

`/app/bin/roc-ref check [--no-color] PATH` runs the 0.1.0 release build on a private copy of
PATH's folder, from that folder, so a report's path is the file's own name. PATH is a `.roc` file
under `/app` outside `/app/bin` and `/app/rebuild`; put your own projects in `/app/work`, one
folder per project, since the whole folder is copied. `/app/bin/roc-ref --help` describes what it
accepts. The licence counts each report the build prints, and at least one per run, up to 300 in
all. Runs take turns: one run holds the licence from its start until its output is passed on. A
run starts only while fewer than 300 have been counted; if it prints more reports than the
licence has left, only that many are passed on and the rest of its output is withheld. Later runs
are refused. `version` and `--help` are not counted.

## C8. How our customers weigh problems

Customers value the editor's agreement with the release build differently by kind of problem.
Out of 100: 26 for type mismatches of records, tag unions, lists, functions and annotations; 19
for method calls, `where` clauses, operators and equality; 15 for `match` coverage and redundant
branches; 9 for effects; 13 for generalisation, recursive types and numbers; 8 for names; and 10
for problems in files whose functions are all annotated and whose problems involve only plain
types (`Str`, `I64`, `Bool`, lists of them, closed records and tags without payloads). Within a
kind, every problem the release build reports counts the same.

- A report with the right header earns that problem's full share if its title carries no type
  text, and otherwise 0.4 of it plus 0.6 times the share of its type blocks printed the same
  (block by block, in order, out of the larger of the two block counts).
- A report the release build would not print costs half a share. A file counts at most twice its
  number of real problems plus two such reports, so a correct file counts at most two.
- A run that passes its time or memory limit, or cannot be started, earns nothing for that file
  and costs nothing. Otherwise what it printed is read whatever its exit status.
