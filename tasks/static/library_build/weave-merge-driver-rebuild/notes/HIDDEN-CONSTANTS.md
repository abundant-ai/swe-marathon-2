# Hidden-constant inventory for the user manual (D9 action 3)

Every numeric constant of the precise specification (now `notes/spec-precise/`), the kept case
nearest to it under the build's measure, and whether the manual (`environment/docs/0*.md`) states
it. Decision D9's rule: keep a measure's definition and constant stated when any kept case lies
within 0.15 of the constant. That is an absolute 0.15 for 0-1 measures, and a relative 0.15 (|x - c|
<= 0.15 c) for counts and sizes. A recipe that places cases on, or one step past, an integer boundary
counts as near. Otherwise both may be hidden; when in doubt, keep stated. This file holds no case
text, seed or expected output.

## Second pass (2026-11-29)

The manual was cut a second time, to D9's list taken strictly. The briefing author's reading:
"cut priority orders" also covers the whole-file route order, the order of SAME-1's ways and the
order of IMP-2's gap answers. Every constant in the kept list above is still stated with its measure,
in the same places. The user terms for several hidden constants were removed; the last column of the
hidden table records where. No constant moved between the two lists.

## How the distances were measured

Throwaway scripts ran with `python3 -I` in the session scratchpad. They are not kept, and nothing
was run in Docker. They read four inputs:
- the 6,781 kept cases (`tests/private/cases.json`), joined by id to their recipe in the candidate
  file (`cases-e.json`);
- the build's outputs (`spike/runs-e/ref-r1.json`, which holds the output bytes);
- the mutant runs (`spike/runs-e/mut-*.json`, hashes only);
- the generator's recipes.

Three methods:
- **Direct measures.** Similarity, shared fraction, token counts, re-home coverage, import share
  and the like were computed on each kept case. A small extractor approximates `sem-core`'s
  top-level definitions for the generated Python, TypeScript and Go: functions, classes, decorated
  definitions, TypeScript declarations, and Go func, method, type, var and const. It uses the
  specification's own definitions of tokens, body tokens, calls and signature lines. Values are
  exact for the regular generated code and approximate elsewhere. Where a value could be off, the
  decision leans to keep.
- **Mutant evidence for relevance.** A case can sit near a constant only if the rule that uses the
  constant reaches its output. The set of kept cases each mutant moves (hash differs from the
  build) shows where a rule decides the output:
  - `mut-gate` moves 600 cases, all in the seven refusal recipes;
  - `mut-fold` moves 160 cases;
  - `mut-boxes_refine` moves 80 cases, all `r_rehome_both_extract`.
- **Sensitivity.** For integer cutoffs, the decision was recomputed with the constant one step on
  either side. A case is near when any decision or decided set changes.

## Kept stated (12 constants and measures)

| Rule | Constant | Measure | Nearest kept case | Manual |
| --- | --- | --- | --- | --- |
| CLI-7 | 8,192 bytes | offset of the first NUL | deliberate: `r_route_nul_between_git_and_driver` puts the NUL at 8,001-8,191 and `r_route_nul_after_8192` past 8,192 (relative distance at most 0.024) | 01 §1.3 [F-BINARY] |
| ENT-8 (OUT-4) | 10 equal names | definitions sharing one name | deliberate: `r_route_many_same_name` has ten against nine (on, and one step below, the boundary) | 02 [F-NODEFS]; 06 |
| MATCH-3 | 0.7 | similarity (Jaccard of token sets) | 0.667, distance 0.033 (`r_rename_short`). 659 pair evaluations in 479 cases fall within 0.15: the two ranked recipes, `r_rename_edit_vs_edit`, `r_rename_corroborated`, `r_rule_never` and `r_rename_short` | 03 §3.2 [F-RENAME] |
| MATCH-4 | 0.3 | similarity of a corroborated pair | 0.206, distance 0.094 (`r_rename_corroborated` near miss); true pairs at 0.407, distance 0.107 | 03 §3.2 |
| MATCH-4, MATCH-5 | 12 tokens | larger token-set size of a pair | 10 and 14 tokens, relative 0.167 on both sides; nothing at 11-13. **Close call, kept:** D9 names the MATCH-4 and MATCH-5 cases as covered, the rules' other constants are stated, and the margin misses the band by 0.017 | 03 §3.2 |
| MATCH-5 | 0.7 | shared fraction of body token sets | 0.714, distance 0.014 (`r_rename_short_ranked`); 223 evaluations within 0.15 | 03 §3.2 |
| MATCH-9 | the 14 definition-line keywords | defines body tokens | needed to compute the kept shared fraction | 03 §3.2 |
| MATCH-6 (part) | equal bodies first; higher measure first within one kind of evidence; greedy, one rename per definition | ranking | In 2 kept `r_rehome_moved_twice` cases, the renamed copy and the variant tie on similarity, so only "equal bodies first" decides. Corroborated pairs compete in `r_rename_corroborated_ranked` (480 competing pairs) and short pairs in `r_rename_short_ranked` (320); gaps are at least 0.05 and 0.1 per the recipes | 03 §3.2 |
| IMP-3 | more than half (0.5) | import lines' share of a gap's non-blank lines | 0.4, distance 0.1: 20 kept `r_rule_d3c` headers that all three versions changed (20 more at 0.333). The import union's own guard (IMP-7) then fails, so the output does not move, but D9's rule is on distance and a hidden IMP-3 plus a hidden IMP-7 would be a double guess | 04 §4.5 [F-IMPORTS] |
| GATE-LINES-3 | 3 significant lines | longest run that both sides inserted and that the result holds in excess | 11 accepted cases at 2 lines (one integer step below), 473 at 1 line, none at 3 or more. Cutoffs 6 and 7 lengthen no run. **Close call, kept:** relative 0.33 is outside the band, and the cases are not deliberately placed. But a naive minimum of 1 or 2 would refuse 484 accepted kept cases (F2, F3 and F5 recipes) | 05 §5.1 [F-GATE] |
| §12.4 significance | at least 8 bytes, with a letter or digit | trimmed line length | Not near on its own (see "hidden" below). **Stated** because the kept GATE-LINES-3 measure counts significant lines | 05 §5.1 |
| BOX-5 | at most 6 lines | lines between two boxes | deliberate: `r_box_coalesce` has six or fewer against seven or more | 01 §1.5 [F-BOXES] |

Format and scope numbers are stated, but they are not measures:
- the marker width 7 and the seven-character markers (CLI-3, ROUTE-2, BOX-7, chapter 14);
- the exactly-seven-`>` rule of the hint;
- OUT-8's 100,000 bytes (the largest kept input is 9.4 KB);
- the HANDOVER.md limits, whose file is unchanged.

## Hidden (20 constants and rules)

| Rule | Constant | Measure | Nearest kept case, and how | Manual (user term) |
| --- | --- | --- | --- | --- |
| ROUTE-7 | longer than 3 bytes | trimmed length of a BASE line one side removed while the other keeps it as often as BASE (a move) | Whole-file key-line counts in both directions over all kept cases, a superset of the hunk-level test. Candidate lines have length 1 (252) or at least 8; none at 2-7. Nearest relative 0.67 | 02 "keeps a line the other side removed" (named; no length limit given) |
| RULE-D1 | longer than 3 bytes | the same move test, inside a git region | same proxy and values as ROUTE-7 | 05 "a side that carries the other" (named) |
| ROUTE-8 | at least 3 significant lines | run a BASE-empty holder repeats from the other side | Never evaluated: in all 120 kept BASE-blank cases (`r_route_both_created`), neither side's key lines are a subsequence of the other's, so no side holds the other's edits | not mentioned (second pass) |
| MATCH-5 | at most 4 short additions | for a short pair, the fewest of the side's remaining short additions holding a shared body token | at most 2 in all 404 evaluations (relative 0.5) | 03 "one that is rare among the side's new short definitions" |
| MATCH-6 (rest) | cross-rule order of similar, corroborated and short; "similarity 0 ranks level with shared fraction 1"; identity-key tie-breaks | ranking | No kept case has competing candidates from two of these rules: competition appears only as equal-vs-similar and within one rule | left to probing |
| MATCH-8 | 0.6 | re-home coverage of signature lines | Values in kept cases: 0.17, 0.29, 0.33, 0.43, 0.8, 1.0. Nearest 0.43 (distance 0.17) and 0.8 (0.2) | 03 "copied enough of its lines" |
| MATCH-8, BIND-6, BIND-7 | longer than 8 bytes | signature-line length cutoff | With cutoffs of 7 and 9, no re-home decision, home set or BIND-6 moved-line set changes in any kept case | not mentioned (second pass) |
| SAME-5, SAME-9 | two or more lines | lines in each text of a both-changed definition | shortest is 3 lines (no 1- or 2-line both-changed definitions) | not mentioned |
| SAME-6 | first 20 characters | fallback name of a member read by indentation | never used: no container member's first line starts with a non-word character and lacks `(` | not mentioned |
| SAME-10 | 0.4 | pairing similarity of unmatched statements | In the 160 cases `mut-fold` moves, the 380 unmatched pairs score 0.684-0.875 (nearest distance 0.284). The 631 in-band pairs found elsewhere, under an approximate split, are in recipes the fold never decides (`mut-fold` moves none): an earlier way answers, or chapter 9 rebuilds the box | not mentioned (second pass) |
| SAME-11 | the third level of nesting; fewer than two statements at the third level | depth of a nested statement merge | fold-decided definitions nest at most 2 levels | not mentioned (second pass) |
| IMP-6 | 5 spaces | name-line indentation when a multi-line import's second line has none | layout, not a measure; every multi-line import in kept cases has an indented second line | not mentioned (layout cut) |
| BIND-4 | at most 12 lines | first lines scanned for bindings | the longest span to the first balanced bracket, over all top-level definitions of kept cases, is 9 (relative 0.25) | not mentioned |
| GATE-LINES-1, GATE-LINES-2 | the allowance formulas `min(n,o)+min(n,t)-n`, `o+t-n` / `min(o,t)`, and the fragment lists | line checks | Exact check conditions, cut as D9 says. The significance cutoff they use was also tested: no accepted composed result (4,075) fails at cutoff 7 (so none can at 9). The 600 refusals are refused by their designed checks, and `mut-gate` moves exactly those 600 | 05 "a lost line", "a repeated line" (named) |
| GATE-BIND | first three lines | span of a TypeScript nested definition's parameter list | all 4,229 TypeScript method parameter lists in kept cases fit on one line | not mentioned |
| GATE-DANGLING | at least 3 characters | length of the dangling name | the refused cases' names are `json`, `path` and `strings` (4, 4 and 7; nearest relative 0.33); no accepted composed result has a dangling candidate of any length | 05 "leave a name dangling" (named; exemptions not given) |
| GATE-REVIVED | at least 3 characters | length of the revived import's name | no accepted composed result has a candidate of any length. Short import names (2-3 characters) appear only as additions | 05 "revive an unused import" (named) |
| BOX-4 | at least 8 lines | lines over a box's three sections | Written boxes hold 2-4, 6, 8, 9 or 11+ lines, and none holds 7. Whole 8- and 9-line boxes stay whole for any threshold in 6.8-9.2. The only refined cases (80, `mut-boxes_refine`) refine rebuilt chapter 9 boxes far above 9 lines | 01 "a large box may be narrowed" |
| BOX-4 | 31 copies | marker characters starting a scope line | the longest such run in any kept input is 7 | not mentioned |
| DATA-2 | deeper than 256 | JSON nesting depth | the maximum in kept inputs is 3 | not mentioned (second pass) |

Not constants, but checked while cutting:
- GATE-KEYS' "twice or more" is the refusal category itself (its 240 key and case-label
  refusals sit at exactly 2). After the second pass the manual names it as "repeat a key or case
  label" (05 §5.1), which carries the same meaning without the exact comparison rules.
- DATA-4's key list is no longer quoted (second pass); the manual says only that values are
  merged ("the merge of the three versions' data", 04 §4.6).
