# 5. When a merge is called clean

Our landing agents land a file without review when the driver exits 0, so the driver checks every
result it composes, and every answer it settles, before calling it clean. One side's own file is
not checked; a side that holds the other's edits (chapter 2) gets only the JSON and TOML data
checks.

## 5.1 What the driver refuses to call clean

**[F-GATE]** A result is not called clean when it would:
- **carry markers:** a line starting with `<<<<<<<` or `>>>>>>>`;
- **lose a line** that both sides kept;
- **repeat a line** beyond what the two sides' edits explain;
- **repeat a block both sides inserted:** when one change of a side (a hunk of `diffy` 0.5.2's
  line diff from BASE, without context) inserts 3 or more significant lines that also appear, in
  one piece, among the significant lines a change of the other side inserts, the result may hold
  that block no more often than the side holding it most. A line is *significant* when, trimmed
  and without trailing commas, it is at least 8 bytes long and holds a letter or digit;
- **no longer load** as JSON or TOML although a side loads;
- **repeat a JSON key** in one object more often than either side does;
- **fail to parse** although both sides parse;
- **repeat a key or case label** in one switch, `match`, object, dict, map or struct literal more
  often than either side does;
- **repeat a name** (an import, a top-level definition, a member of one class, or Go's `package`
  clause) more often than either side does;
- **leave a name dangling:** use a name that an input defines or imports and the result no longer
  does;
- **revive an unused import** that one side removed;
- **shift an `iota` constant** in a Go `const` group to a value neither side gives it, as both sides
  inserting constants ahead of it would.

Renames the merge keeps are taken into account in the line checks. Every clean result that differs
from both sides is also checked for repeated keys and case labels, whatever wrote it, and a failure
there is final: one box over the whole file, as in section 5.2, status 1.

## 5.2 What is written instead

A refused result is replaced by git's merge (chapter 1). Git's clean answer is written clean if it
passes the same checks; git's conflicts are written as git writes them; and when git merges cleanly
but its answer fails a check, the driver writes one box over the whole file, holding OURS, BASE and
THEIRS, with shared lines outside it and narrowing as for any box (section 1.5).

## 5.3 Rules that settle a conflict

**[F-SETTLE]** A merge left with conflicts may still be settled into a clean one, and the settled
text is checked like any result (section 5.1). The rules settle:
- **layout-only differences:** sides that differ from each other, or one side that differs from
  BASE, only in layout (spacing, line breaks and blank lines, also inside comments; never the text
  of strings or comments, or Python indentation);
- **a side that carries the other:** a conflict region where one side's lines already hold the
  other side's change;
- **import sets:** a region of imports both sides added to;
- **set-like containers:** a Python dict, set, `__all__` or `from … import (…)` list, or a
  TypeScript object or import or export list, into which both sides inserted different entries;
- **JSON and TOML data:** value carried and key union (chapter 4).

Regions are the conflict regions of git's diff3 output. The rules never settle a *modify/delete*
or *two renames* conflict, and a settled text is refused when a declaration one side deleted or
renamed was changed by the other beyond layout.
