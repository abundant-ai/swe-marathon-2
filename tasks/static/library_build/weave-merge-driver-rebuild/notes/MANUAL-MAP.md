# Manual map: features, refusals and precise-spec rules (D9 action 3, third pass)

This file maps the user manual in `environment/docs/` to the 23 instruction-level features
(`notes/COVERAGE.md`), to the F8 refusal categories, and to every rule of the precise specification
(moved unchanged to `notes/spec-precise/`), so a reviewer can audit the cut. The constant decisions
are in `notes/HIDDEN-CONSTANTS.md`.

The manual's files are:
- `01-using-the-driver.md`
- `02-whole-file-answers.md`
- `03-definitions.md`
- `04-combining-edits.md`
- `05-clean-or-not.md`
- `06-out-of-scope.md`

`HANDOVER.md` and `NOTICE.md` are byte-identical to before.

**Passes.**
- The second pass applied D9's cut list strictly. Each feature gives what it is and its guarantee,
  the external output it reproduces (git's diff3, git's plain merge inside containers, `diffy`
  0.5.2), the F8 categories by name, and the kept constants with their measures.
- The third pass applied the independent review (harbor-lh
  `ops/swe-marathon-v2/qa/weave/07-d9-manual-review.md`):
  - six false statements behind kept cases, eleven loose ones and the optional fixes;
  - the missing git plain-merge fact;
  - three constants moved to stated under plain distance (BOX-4's 8 lines, the 8-byte
    distinctive-line cutoff, SAME-10's 0.4).

**Orders.** The manual states no complete order of answers or ways, but it does state three true
partial orders:
- diffy's line merge and the whitespace rule come before the other ways for one definition
  (SAME-1);
- the statement merge comes last;
- identical sides win over markers.

The route order beyond that, the rest of SAME-1 and IMP-2's order are cut; chapter 4 says the
installed build shows which way answers.

## The 23 features

Each anchor is a bold label at the start of the feature's paragraph, used once in the manual.

| Feature | Anchor | File, section | User-visible guarantee given |
| --- | --- | --- | --- |
| FT-CLI | **[F-CLI]** | 01 §1.1 | the call, the flags (the `-p` value counts as a path), exit statuses 0/1/2, nothing written on 2, the hint's exact text and placement |
| FT-BINARY | **[F-BINARY]** | 01 §1.3 | a NUL in the first 8,192 bytes, or non-UTF-8 input: status 2, nothing written |
| FT-MARKERS | **[F-MARKERS]** | 01 §1.3 | an input carrying both marker strings is written back unchanged but for the hint, with status 1, unless the sides are the same |
| FT-ENCODING | **[F-ENCODING]** | 01 §1.4 | BOM and CRLF kept only when all three have them, in definition-by-definition merges; other answers keep their own endings |
| FT-ENDING | **[F-ENDING]** | 01 §1.4 | a final newline; trailing text kept; led text rolls forward to the next written definition |
| FT-BOXES | **[F-BOXES]** | 01 §1.5 | the box format, the smallest scope, empty sections, the frame (member exception), joining at 6 lines or fewer, narrowing at 8+ lines by diffy |
| FT-SUPERSET | **[F-SUPERSET]** | 02 | a holder of both edits is the answer, except where that hides a disagreement (four kinds named) |
| FT-NODEFS | **[F-NODEFS]** | 02 | three kinds of file answered by git first (10+ equal names stated); the statement union's conditions |
| FT-RENAME | **[F-RENAME]** | 03 §3.2 | four rename tests with their measures and kept constants; ranking |
| FT-NAMES | **[F-NAMES]** | 03 §3.2 | both-added definitions once if identical, else a both-added conflict; names outrank bodies |
| FT-REHOME | **[F-REHOME]** | 03 §3.2 | distinctive lines (8-byte cutoff); moved twice; the edit follows extracted lines; a rebuilt conflict |
| FT-CALLSITES | **[F-CALLSITES]** | 03 §3.3 | rename repair's exact reach; three call conflicts |
| FT-PLACEMENT | **[F-PLACEMENT]** | 03 §3.4 | one side's reorder is kept, else BASE's order; additions after what they followed |
| FT-GAPS | **[F-GAPS]** | 03 §3.4 | gaps travel with the definition they led; BASE's usual separation |
| FT-SAMEDEF | **[F-SAMEDEF]** | 04 §4.1 | diffy's clean line merge; whitespace-only edits give way outside Python; otherwise a box |
| FT-DECORATORS | **[F-DECORATORS]** | 04 §4.1 | decorators merged as a set; no choice when ours added one theirs did not |
| FT-CONTAINER | **[F-CONTAINER]** | 04 §4.2, 01 §1.6 | member-by-member outcomes; diffy, then git's plain merge, per member |
| FT-ELEMENTS | **[F-ELEMENTS]** | 04 §4.3 | which collections unite, and where both sides' insertions at one place do |
| FT-FOLD | **[F-FOLD]** | 04 §4.4 | the 0.4 pairing similarity; statement-scoped boxes; independent declarations; never clean |
| FT-IMPORTS | **[F-IMPORTS]** | 04 §4.5 | the gap answers named; the import block (more than half import lines, `use ` included); imports kept for new uses |
| FT-DATA | **[F-DATA]** | 04 §4.6 | JSON and TOML definitions, commas, loading (JSON with comments), `toml` 0.8.23, `serde_json` 1.0, value carried, key union |
| FT-GATE | **[F-GATE]** | 05 §5.1, §5.2 | every refusal category (below); the whole-file box framed and narrowed |
| FT-SETTLE | **[F-SETTLE]** | 05 §5.3 | the settling rules named; never modify/delete or two renames; the rename-aware refusal |

## F8 refusal categories

| Category | Precise rule | Where the manual names it | Kept refusal recipes |
| --- | --- | --- | --- |
| a line starting with a marker | GATE-MARK | 05 §5.1 "carry markers" | none |
| a line both sides kept is lost | GATE-LINES-1 | 05 §5.1 "lose a line" | none |
| a line repeated beyond both edits | GATE-LINES-2 | 05 §5.1 "repeat a line" | none |
| a block both sides inserted, restated | GATE-LINES-3 | 05 §5.1 "repeat a block both sides inserted" (whole changes, 3 lines, significance stated) | `r_gate_dup_line` (no kept cases) |
| line checks under kept renames | GATE-LINES-4 | 05 §5.1 "Renames the merge keeps are taken into account" | none |
| data that no longer loads | GATE-DATA-1 | 05 §5.1 "no longer load" | none |
| a repeated JSON key | GATE-DATA-2 | 05 §5.1 "repeat a JSON key" | `r_data_dup_key` (80) |
| a syntax error | GATE-PARSE | 05 §5.1 "fail to parse" | none |
| a repeated key or case label | GATE-KEYS | 05 §5.1 "repeat a key or case label" | `r_gate_dup_case` (120), `r_gate_dup_key` (120) |
| a repeated name | GATE-BIND | 05 §5.1 "repeat a name" | `r_gate_dup_name` (80), `r_gate_dup_import` (40) |
| a dangling name | GATE-DANGLING | 05 §5.1 "leave a name dangling" | `r_gate_dangling` (120) |
| a revived import | GATE-REVIVED | 05 §5.1 "revive an unused import" | none |
| a shifted `iota` constant | GATE-IOTA | 05 §5.1 "shift an iota constant" | `r_gate_iota` (40) |
| the key backstop | GATE-12 | 05 §5.1, last paragraph | (the KEYS recipes) |
| what is written instead | GATE-3, GATE-4, GATE-5, GATE-6 | 05 §5.2 | all 600 refusals |
| a superset side refused | ROUTE-8 | 02 [F-SUPERSET] "where it would hide a real disagreement" | superset near misses (F1) |
| a settled text refused | RULE-NEVER | 05 §5.3, last sentence (deleted or renamed); 05 §5.3 "checked like any result" | `r_rule_never` near miss (F9) |

The accept-dual recipes (`r_gate_dual_*`, `r_data_dual_keys`) are the clean counterparts. They rest
on the same named categories, plus the element union (04 §4.3) and the import union (04 §4.5).

## Every precise-spec rule

There are three statuses:
- **stated:** the manual states the behaviour exactly enough to compute it, including any constant
  kept under HIDDEN-CONSTANTS.md;
- **named only:** the manual names the behaviour and its guarantee, but not its exact conditions,
  constants, orders or layout;
- **left to probing:** the manual does not describe it; the installed build shows it.

| Rule | Status | Where, or what is cut |
| --- | --- | --- |
| CLI-1 | stated | 01 §1.1 |
| CLI-2 | stated | 01 §1.1 |
| CLI-3 | stated | 01 §1.1 |
| CLI-4 | stated | 01 §1.1 |
| CLI-5 | named only | 01 §1.1 "paths first, then flags in any order" and "the `-p` value counts as one"; the full positional reading is cut |
| CLI-6 | stated | 01 §1.1 status 2 |
| CLI-7 | stated | 01 §1.3 (8,192) |
| CLI-8 | stated | 01 §1.2 |
| CLI-9 | stated | 05 intro (checked before clean) |
| CLI-10 | stated | 01 §1.1 |
| ROUTE-1 | stated | 02 list; 01 [F-MARKERS] (identical sides win over markers); other precedence is left to probing |
| ROUTE-2 | named only | 01 §1.3: detection by both strings; written back unchanged apart from the hint; which input is cut |
| ROUTE-3 | stated | 02 list; precedence is left to probing |
| ROUTE-4 | named only | 02 [F-SUPERSET] |
| ROUTE-5 | left to probing | an unused number, no behaviour |
| ROUTE-6 | named only | 02 [F-NODEFS]: the three kinds named and the 10-name limit stated; the type tests and their order are cut |
| ROUTE-7 | named only | "contains every change ... as diffy's line diffs show them"; the holding rules, the move test and the CRLF rule are cut |
| ROUTE-8 | named only | four refusal kinds named, without their tests |
| ROUTE-9 | stated | 01 §1.6 |
| ROUTE-10 | stated | 02 [F-NODEFS] |
| ENT-1 | stated | 03 §3.1 |
| ENT-2 | named only | "nested entities belong to their container" |
| ENT-3 | named only | "by kind and name"; the receiver and the ordinal are cut |
| ENT-4 | named only | 03 §3.1 |
| ENT-5 | stated | 03 §3.1: `///`, `//!`, `/** */`, multi-line `/* */`, one blank line; `//` and `#` stay in the gap |
| ENT-6 | named only | "once each one's own name is set aside" |
| ENT-7 | named only | the gaps |
| ENT-8 | stated | 02 (10 or more) |
| MATCH-1 | named only | 03 §3.1 |
| MATCH-2 | stated | 03 §3.2 equal bodies; the pairing order inside a group is cut |
| MATCH-3 | stated | 03 §3.2 (0.7) |
| MATCH-4 | stated | 03 §3.2 (0.3, 12, calls as the tag defines them); the new-name-not-in-BASE condition is cut |
| MATCH-5 | stated | 03 §3.2 (12, 0.7); the rare-word limit is named only; the new-name condition is cut |
| MATCH-6 | named only | equal first, the higher measure within one way, greedy (stated); the cross-rule order and the tie-breaks are cut |
| MATCH-7 | named only | 03 [F-NAMES] |
| MATCH-8 | named only | 03 [F-REHOME]: distinctive lines (stated, 8 bytes) and "enough of" them; 0.6 is cut |
| MATCH-9 | stated | 03 §3.2: tokens (doc comment included), body tokens, the keyword list |
| MATCH-10 | stated | 03 [F-NAMES] |
| CELL-1 | named only | 03 §3.1 |
| CELL-2 | left to probing | |
| CELL-3 | stated | "one side's change is kept when the other side left the definition alone" |
| CELL-4 | left to probing | |
| CELL-5 | named only | both modified |
| CELL-6 | named only | covered by "one side's change is kept" |
| CELL-7 | stated | 03 [F-NAMES] identical once |
| CELL-8 | stated | both added |
| CELL-9 | named only | covered by "one side's change is kept" |
| CELL-10 | stated | modify/delete |
| CELL-11 | stated | 03 §3.2 last sentence |
| CELL-12 | stated | a rename against an edit is a conflict |
| CELL-13 | stated | two renames |
| CELL-14 | left to probing | |
| CELL-15 | left to probing | |
| CELL-16 | named only | "renames the merge keeps" |
| CELL-17 | named only | the kinds are named; their uses are cut (except settling: 05 §5.3) |
| CELL-18 | left to probing | |
| SAME-1 | named only | 04 §4.1: diffy's line merge and the whitespace rule come before the other ways, and the fold last; the rest of the order is cut |
| SAME-2 | stated | 04 §4.1; 01 §1.6 |
| SAME-3 | named only | whitespace-only edits give way outside Python; the test is cut |
| SAME-4 | named only | 04 intro |
| SAME-5 | named only | 04 [F-CONTAINER] |
| SAME-6 | left to probing | |
| SAME-7 | named only | one side's member reorder kept |
| SAME-8 | named only | member outcomes; diffy, then git's plain merge, stated in 01 §1.6 |
| SAME-9 | named only | 04 [F-FOLD] |
| SAME-10 | stated | 04 [F-FOLD]: the 0.4 threshold and the similarity (identifier-run and character-pair Jaccard, statements as trimmed non-blank lines); the order-preserving best pairing is cut |
| SAME-11 | named only | boxes, independent declarations (neither mentions the other's names), never clean |
| ELEM-1 | named only | languages and collections; the no-union conditions are cut |
| ELEM-2 | named only | "the result still parses" |
| ELEM-3 | named only | "edits to different elements" |
| ELEM-4 | named only | the collections in user terms |
| ELEM-5 | left to probing | |
| ELEM-6 | left to probing | |
| ELEM-7 | left to probing | |
| ELEM-8 | named only | "the two sides' changes stay apart" |
| ELEM-9 | stated | 04 [F-ELEMENTS]: where both sides' insertions at one place unite |
| ELEM-10 | named only | "in a fixed order" |
| ELEM-11 | named only | "no key, case or name ends up twice"; the switch guards are cut |
| ELEM-12 | left to probing | |
| ELEM-13 | named only | 04 intro |
| ELEM-14 | named only | 02 [F-NODEFS]: the count, kind, order and change conditions are stated; parsing is not |
| IMP-1 | named only | 03 [F-GAPS] |
| IMP-2 | named only | the answers are named; their order is cut |
| IMP-3 | stated | 04 §4.5 (more than half; import lines including `use `) |
| IMP-4 | left to probing | |
| IMP-5 | named only | "keeps the block's grouping" |
| IMP-6 | left to probing | |
| IMP-7 | left to probing | |
| IMP-8 | named only | imports kept for new uses |
| DEC-1 | named only | 04 [F-DECORATORS]: no choice when ours added one theirs did not |
| BIND-1 | stated | 03 [F-CALLSITES]: only definitions written as text, whole-word replacement, nothing while the old name is still defined |
| BIND-2 | named only | |
| BIND-3 | named only | |
| BIND-4 | named only | |
| BIND-5 | named only | 03 [F-REHOME]: moved twice, including a new definition other than the renamed one |
| BIND-6 | named only | 03 [F-REHOME]: the edit follows the line (the distinctive-line cutoff is stated) |
| BIND-7 | named only | 03 [F-REHOME]: the rebuilt conflict |
| PLACE-1 | named only | "reordered"; the definition is cut |
| PLACE-2 | stated | 03 [F-PLACEMENT] |
| PLACE-3 | stated | 03 [F-PLACEMENT] |
| PLACE-4 | left to probing | |
| PLACE-5 | named only | "right after the definition it followed" |
| PLACE-6 | named only | "a fixed order" |
| PLACE-7 | left to probing | |
| LAY-1 | named only | 01 [F-ENDING]: led text rolls forward to the next written definition; 03 [F-GAPS] |
| LAY-2 | named only | 01 [F-ENDING] |
| LAY-3 | left to probing | |
| LAY-4 | named only | "as BASE usually does" |
| LAY-5 | stated | 01 [F-ENCODING]: definition-by-definition merges; one side's file and git's answers keep their own endings |
| LAY-6 | stated | 01 [F-ENDING] |
| LAY-7 | named only | "the driver writes the commas a merged object needs" |
| GATE-1 | stated | 05 intro: identical and unchanged sides unchecked; a holder gets only the data checks |
| GATE-2 | left to probing | |
| GATE-3 | named only | 05 §5.2 |
| GATE-4 | named only | 05 §5.2 |
| GATE-5 | stated | 05 §5.2: shared lines outside, narrowing as for any box |
| GATE-6 | named only | 05 §5.3 first sentence |
| GATE-MARK | stated | 05 §5.1 |
| GATE-LINES-1 | named only | |
| GATE-LINES-2 | named only | |
| GATE-LINES-3 | stated | 05 §5.1: whole changes (diffy zero-context hunks), 3 significant lines, significance defined |
| GATE-LINES-4 | named only | |
| GATE-DATA-1 | named only | |
| GATE-DATA-2 | named only | |
| GATE-PARSE | stated | 05 §5.1 |
| GATE-KEYS | named only | 05 §5.1 "more often than either side does"; the comparison rules are cut |
| GATE-BIND | named only | 05 §5.1: imports, top-level definitions, class members, Go `package`; skipped kinds and signatures are cut |
| GATE-DANGLING | named only | |
| GATE-REVIVED | named only | |
| GATE-IOTA | named only | |
| GATE-12 | stated | 05 §5.1 last paragraph, with 05 §5.2 |
| RULE-ENTRY | named only | never modify/delete or two renames |
| RULE-NEVER | named only | 05 §5.3: a declaration deleted or renamed by one side, changed by the other beyond layout |
| RULE-LAYOUT | named only | 05 §5.3: spacing, line breaks and blank lines, also inside comments; never string or comment text, or Python indentation |
| RULE-D4 | named only | layout-only differences |
| RULE-D6 | named only | layout-only differences |
| RULE-D1X | named only | layout-only differences |
| RULE-DATA | named only | JSON and TOML data |
| RULE-REGIONS | named only | git's diff3 regions |
| RULE-D1 | named only | a side that carries the other |
| RULE-D3 | named only | import sets |
| RULE-DATA-UNION | named only | key union |
| RULE-D3C | named only | set-like containers |
| RULE-D6R | named only | layout-only differences |
| RULE-ANSWER | left to probing | |
| BOX-1 | stated | 01 §1.5 |
| BOX-2 | left to probing | box line endings |
| BOX-3 | stated | 01 §1.5, with the class-member exception |
| BOX-4 | stated | 01 §1.5: 8 lines over three sections after the frame cut, narrowed by diffy's diff3 merge; which kinds narrow and the 31-copy rule are cut |
| BOX-5 | stated | 01 §1.5 (6; files merged definition by definition) |
| BOX-6 | stated | 01 §1.6 |
| BOX-7 | stated | 01 §1.1 |
| DATA-1 | named only | 04 [F-DATA] |
| DATA-2 | named only | 04 [F-DATA] "reads as JSON with comments allowed"; the exact loader is cut |
| DATA-3 | stated | 04 [F-DATA] (`serde_json` 1.0, `toml` 0.8.23) |
| DATA-4 | named only | "the merge of the three versions' data" |
| DATA-5 | named only | value carried |
| DATA-6 | named only | key union |
| OUT-1 | stated | 06 |
| OUT-2 | stated | 06 |
| OUT-3 | stated | 06 |
| OUT-4 | stated | 06 |
| OUT-5 | stated | 06 |
| OUT-6 | stated | 06 |
| OUT-7 | stated | 06 |
| OUT-8 | stated | 06 |
| OUT-9 | stated | 06 |
