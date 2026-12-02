# Hidden-constant inventory for the user manual (D9 action 3)

Every numeric constant of the precise specification (now `notes/spec-precise/`), the kept case
nearest to it under the build's measure, and whether the manual (`environment/docs/0*.md`) states
it. This file holds no case text, seed or expected output.

**The rule, applied by plain distance.** Decision D9: keep a measure's definition and constant
stated when any kept case lies within 0.15 of the constant under the build's measure. That means:
- an absolute 0.15 for 0-1 measures;
- a relative 0.15 (|x - c| <= 0.15 c) for counts and sizes;
- a case on, or one step past, an integer boundary counts as near when a recipe places it there.

Otherwise both may be hidden; when in doubt, keep stated. The rule is applied by distance alone.
Whether a case's output would change is not part of the test. The relevance evidence below
(mutants, cutoff sensitivity) is recorded for information, and decides nothing.

## Revisions

- **Second pass (2026-11-29).** The manual was cut to D9's list taken strictly, reading "cut
  priority orders" as covering the route order, the ways of combining one definition and the gap
  answers. No constant moved between lists.
- **Third pass (2026-11-29), after the independent review** (harbor-lh
  `ops/swe-marathon-v2/qa/weave/07-d9-manual-review.md`, §5). The review found three hidden
  constants with kept values within 0.15 by plain distance, so they move to "kept stated":
  - BOX-4's 8 boxed lines;
  - the 8-byte signature-line (distinctive-line) cutoff;
  - SAME-10's 0.4.

  The two loose kept measures are fixed: the IMP-3 import-line list now has `use `, and the
  MATCH-4 call definition is narrowed. The GATE-LINES-3 row is re-measured on the build's own
  quantity, whole inserted changes. Its first measure (sub-runs) was not the build's.

## How the distances were measured

Throwaway scripts ran with `python3 -I` in the session scratchpad. They are not kept, and nothing
was run in Docker. They read four inputs:
- the 6,781 kept cases (`tests/private/cases.json`), joined by id to their recipe in `cases-e.json`;
- the build's outputs (`spike/runs-e/ref-r1.json`);
- the mutant runs (`spike/runs-e/mut-*.json`, hashes only);
- the generator's recipes.

A small extractor approximates `sem-core`'s top-level definitions for the generated Python,
TypeScript and Go. Measures follow the precise specification's definitions, checked against the
tag where the review found a difference. Values are exact for the regular generated code and
approximate elsewhere. Where a value could be off, the decision leans to keep. The independent
review recomputed the distances with its own extractor and agrees where both computed.

## Kept stated (15 constants and measures)

| Rule | Constant | Measure | Nearest kept value (plain distance) | Manual |
| --- | --- | --- | --- | --- |
| CLI-7 | 8,192 bytes | offset of the first NUL | Deliberate: `r_route_nul_between_git_and_driver` puts the NUL at 8,001-8,191, and `r_route_nul_after_8192` past 8,192 (relative at most 0.024) | 01 §1.3 [F-BINARY] |
| ENT-8 (OUT-4) | 10 equal names | definitions sharing one name | Deliberate: `r_route_many_same_name` has ten against nine | 02 [F-NODEFS]; 06 |
| MATCH-3 | 0.7 | similarity (Jaccard of token sets) | 0.667, distance 0.033 (`r_rename_short`). 659 evaluations lie within 0.15 | 03 §3.2 [F-RENAME] |
| MATCH-4 | 0.3 | similarity of a corroborated pair | 0.206, distance 0.094; true pairs at 0.407, distance 0.107 | 03 §3.2 (calls defined as the tag does: the name, not right after `.`, then optional spaces and `(`, off its own definition line) |
| MATCH-4, MATCH-5 | 12 tokens | larger token-set size of a pair | 10 and 14 tokens, relative 0.167, nothing at 11-13. **Close call, kept:** the rules' other constants are stated, and D9 names the MATCH-4/5 cases | 03 §3.2 |
| MATCH-5 | 0.7 | shared fraction of body token sets | 0.714, distance 0.014; 223 evaluations within 0.15 | 03 §3.2 |
| MATCH-9 | the 14 definition-line keywords | define body tokens and distinctive lines | the definition the kept fraction and cutoff depend on | 03 §3.2 |
| MATCH-6 (part) | equal bodies first; a higher measure first within one way; greedy | ranking | 2 kept ties decided only by "equal bodies first". The ranked recipes compete within one way, with gaps of at least 0.05 and 0.1 | 03 §3.2 |
| MATCH-8, BIND-6, BIND-7 | longer than 8 bytes | collapsed length of a distinctive (signature) line | **160 lines of exactly 8 bytes, distance 0** (review §5), in definitions where re-homing is evaluated (rename recipes). For information: at cutoffs 7 and 9, no decision changes | 03 [F-REHOME] |
| SAME-10 | 0.4 | pairing similarity of two statements: the larger Jaccard of identifier-run sets and of whitespace-free character-pair sets | **0.385, distance 0.015**: 631 pairs lie in 0.25-0.55 (approximate split) in class-field, decorator and extraction recipes. In the fold-decided cases the pairs are 0.684-0.875 | 04 [F-FOLD] |
| IMP-3 | more than half (0.5) | import lines' share of a gap's non-blank lines, in any version | 0.4, distance 0.1: 20 kept `r_rule_d3c` headers (20 more at 0.333). The list now has `use `, which the tag accepts; no kept input has a `use ` line | 04 §4.5 [F-IMPORTS] |
| GATE-LINES-3 | 3 significant lines | significant lines a whole change (diffy zero-context hunk) inserts, where that block lies inside a change of the other side | **3 lines in 160 kept cases (`r_route_both_created`), distance 0**; 2 lines in 448 (`r_gate_dup_case`, `r_rule_never`, `r_rule_d1`, `r_rule_d3_go_imports`) | 05 §5.1 [F-GATE] |
| §12.4 significance | at least 8 bytes, with a letter or digit | trimmed length of a line | **6,650 lines of exactly 8 bytes in 1,158 clean kept results, distance 0** (also 235 lines at 7 and 3,641 at 9) | 05 §5.1 |
| BOX-4 | at least 8 lines | lines over a box's three sections after the shared lines are moved out | **8- and 9-line boxes are written** (20 and 60 boxes; distance 0 and relative 0.125). For information: these stay whole for any threshold in 6.8-9.2 | 01 §1.5 [F-BOXES] |
| BOX-5 | at most 6 lines | lines between two boxes | Deliberate: `r_box_coalesce` has six or fewer against seven or more | 01 §1.5 |

Format and scope numbers are stated, but they are not measures:
- the marker width 7 and the seven-character markers;
- the exactly-seven-`>` rule of the hint;
- OUT-8's 100,000 bytes (the largest kept input is 9.4 KB);
- the HANDOVER.md limits, whose file is unchanged.

## Hidden (17 constants and rules)

| Rule | Constant | Measure | Nearest kept value (plain distance) | Manual (user term) |
| --- | --- | --- | --- | --- |
| ROUTE-7 | longer than 3 bytes | trimmed length of a BASE line one side removed while the other keeps it as often (a move) | Lengths 1 (252 candidates) or at least 8; none at 2-7. Nearest relative 0.67 | 02 "keeps a line the other side removed" |
| RULE-D1 | longer than 3 bytes | the same move test, inside a git region | same values as ROUTE-7 | 05 "a side that carries the other" |
| ROUTE-8 | at least 3 significant lines | run a BASE-empty holder repeats | Never evaluated: no kept BASE-blank case has a side holding the other's edits | not mentioned |
| MATCH-5 | at most 4 short additions | the fewest of the side's short additions holding a shared body token | at most 2 in 404 evaluations (relative 0.5) | 03 "rare among the side's new short definitions" |
| MATCH-6 (rest) | cross-rule order; the 0-to-1 tie; identity-key tie-breaks | ranking | no kept case has candidates of two of these ways competing | left to probing |
| MATCH-8 | 0.6 | re-home coverage of distinctive lines | 0.43 (distance 0.17) and 0.8 (0.2); also 0, 0.17, 0.29, 0.33 and 1.0 | 03 "enough of its distinctive lines" |
| SAME-5, SAME-9 | two or more lines | lines in each text of a both-changed definition | shortest 3 (not on or one step past 1-2) | not mentioned |
| SAME-6 | first 20 characters | fallback member name | never used | not mentioned |
| SAME-11 | `MAX_DEPTH` 3, the definition body counted as depth 0; fewer than two statements there | the deepest depth the statement merge can reach in any kept definition both sides changed (reviewer's count over all 2,752: levels 0-3 with the body as 1, so depths 0-2) | 2, against 3: relative 0.33, outside 0.15 (40 `r_gate_dup_case` switch and match bodies are the deepest) | not mentioned |
| IMP-6 | 5 spaces | name-line indentation without an indented second line | a layout rule, never applied: every multi-line import has an indented second line | not mentioned |
| BIND-4 | at most 12 lines | first lines scanned for bindings | longest span 9 (relative 0.25) | not mentioned |
| GATE-LINES-1, GATE-LINES-2 | allowance formulas, fragment lists | line checks | exact check conditions, not constants; cut as D9 says | 05 "lose a line", "repeat a line" |
| GATE-BIND | first three lines | span of a TypeScript nested definition's parameter list | always 1 line (4,229 methods) | not mentioned |
| GATE-DANGLING | at least 3 characters | length of a dangling candidate's name | 4, 4 and 7 (`json`, `path`, `strings`; relative 0.33); no other candidates | 05 "leave a name dangling" |
| GATE-REVIVED | at least 3 characters | length of a revived-import candidate's name | no candidates | 05 "revive an unused import" |
| BOX-4 | 31 copies | marker characters starting a scope line | longest run 7 | not mentioned |
| DATA-2 | deeper than 256 | JSON nesting depth | at most 3 | not mentioned |

Not constants, but checked while cutting:
- GATE-KEYS' "twice or more" is the refusal category itself (05 "repeat a key or case label ...
  more often than either side does").
- DATA-4's key list is not quoted; it decides no kept case (0 of 380 data cases use one of its
  keys, per the review).
