# 3. Merging definition by definition

## 3.1 Definitions and the text between them

A version's *definitions* are the top-level entities `sem-core` 0.29.0 reports for it, read as
`PATH`: functions, classes, types, declarations and the like (JSON and TOML: chapter 4). Nested
entities belong to their container. A doc comment written with `///` or `//!` lines, or as a
`/** … */` or multi-line `/* … */` block, directly above a definition (or one blank line above it)
travels with it; `//` and `#` comment lines stay in the gap. The text between definitions (other
comments, imports, blank lines) forms the *gaps*.

Definitions are matched across the three versions by kind and name, and each is decided from what
the two sides did to it. One side's change is kept when the other side left the definition alone.
The driver writes a conflict when the sides' actions disagree: one deleted the definition and the
other changed it (*modify/delete*), both added it with different texts (*both added*), one renamed
it and the other edited it, they renamed it differently (*two renames*), or both modified it in
ways chapter 4 cannot combine (*both modified*).

## 3.2 Renames

**[F-RENAME]** The driver finds each side's renames separately, between the BASE definitions the
side no longer has and the definitions of the same kind it added. Renames are judged on token sets:
- a definition's *tokens* are the whitespace-separated words of its text (attached doc comment
  included), each counted once;
- its *body tokens* leave out its *definition lines*, the lines that start, after indentation,
  with `def `, `function `, `fn `, `class `, `func `, `interface `, `struct `, `trait `, `impl `,
  `export `, `public `, `private `, `async ` or `pub `;
- the *similarity* of two definitions is their shared tokens over all their tokens (the Jaccard
  index);
- their *shared fraction* is their shared body tokens over the size of the smaller body token set.

A pair is a rename candidate in four ways:
- **Equal bodies:** the texts are the same once each one's own name is set aside.
- **Similar bodies:** a similarity of at least 0.7.
- **Corroborated:** a definition the side kept has stopped calling the old name and calls the new
  one (a call being the name, not right after `.`, followed by optional spaces and `(`, on a line
  that does not define it), and either the similarity is at least 0.3 or both token sets have at
  most 12 tokens.
- **Short bodies:** both token sets have at most 12 tokens and the shared fraction is at least 0.7,
  the shared words including one that is rare among the side's new short definitions.

An equal-bodies pair ranks above any other candidate; among candidates found the same way, the
higher similarity ranks first (for short bodies, the higher shared fraction). Pairs are taken best
first, each definition in at most one rename. A rename against a definition the other side left
alone is written under the new name.

**[F-NAMES]** **Names outrank bodies.** A definition both sides added under one name is one
definition both created: identical texts are written once, and different texts make a *both
added* conflict. A copy that only one side's renaming produced does not count as a rename when the
other side added a definition under that name.

**[F-REHOME]** **Bodies that moved.** A definition's *distinctive lines* are its lines other than
definition lines (section 3.2), each with its runs of whitespace collapsed to one space and its
ends trimmed, that are longer than 8 bytes. When a side renamed a definition and enough of its
distinctive lines reappear among that side's new definitions, some of them in a new definition
other than the renamed one, or when the two sides moved its body into different new definitions,
the driver picks neither move: the definition becomes a *both modified* conflict. When one side
moved some distinctive lines of a definition into a new helper and the other side rewrote only
moved distinctive lines, one line for one line, the edits follow the lines into the helper; if the
other side also rewrote a distinctive line that stayed, or added or removed one, the definition
becomes a *both modified* conflict. When both sides moved lines of one definition into
helpers differently, the conflict is rebuilt over the definition and its helpers.

## 3.3 Calls

**[F-CALLSITES]** Renames and deletions are checked against calls:
- **Renames reach callers:** every other definition the merge writes as text (not as a conflict)
  that calls the old name of a rename the merge keeps has the old name replaced by the new one
  wherever it occurs as a whole word, unless a definition of the old name is still written.
- **A deletion new code calls:** a definition one side deleted becomes a *modify/delete* conflict
  when a definition the other side added calls it.
- **A new definition the other side's new code calls:** one a side added becomes a *both added*
  conflict when a definition the other side added calls it.
- **A local no longer assigned:** a definition composed from both sides' edits (chapter 4) that
  uses a local which the result no longer assigns becomes a *both modified* conflict.

## 3.4 Order

**[F-PLACEMENT]** When only one side reordered the surviving definitions, its order is kept;
otherwise BASE's order is kept, without a conflict about order. An added definition goes right
after the definition it followed in the version that wrote it, and one both sides added appears
once. Several additions at one place come out in a fixed order.

**[F-GAPS]** The text between definitions is merged as a piece of its own and travels with the
definition it led, so comments and imports stay where their sides put them. Where no gap leads a
definition, the driver separates definitions as BASE usually does.
