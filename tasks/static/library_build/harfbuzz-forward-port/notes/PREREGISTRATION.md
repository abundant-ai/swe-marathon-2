# Pre-registration: what a frontier agent is expected to score, and what would prove it wrong

Author notes, never shipped. **Amended 2026-11-28 (fix round 2, then amendments 2 and 3 in fix round 3), each
committed before any model run; it replaces the 2026-11-27 version** (kept in the git history). Decisions: harbor-lh `ops/swe-marathon-v2/decisions/`
`2026-11-28-harfbuzz-tiers-difficulty-DECISION.md` (the tier rule, V, the difficulty lever, the horizon) and
`2026-11-28b-harfbuzz-sentence-after-tiering-DECISION.md` (the sentence and the registered tests), applying QA pass
R2-17's amendment (N2).

## The sentence

> With no 15.x code or tests to check against, agents land most fixes whose note names the change, fewer where they
> must work the change out or diagnose a symptom the shipped fonts reproduce, and fewest where no shipped font shows
> the behaviour: a bug they must first reproduce on a font they build, or AAT `kerx` and `kern` tables they must
> assemble by hand.

## Population and freeze

- **The count.** The first three trials, by creation time, on the task version that passed the platform's pre-trial
  QA, run with harbor-lh `ops/swe-marathon-v2/agents-harfbuzz-opus55-3sessions.yaml` (sha256
  `e9bdccc6edc607e80eec55d6901ee5a643e4a717dfe59f9a19c60c620669096a`): claude-code 2.1.331, model
  `global.anthropic.claude-opus-5-5`, sub-agents on, web tools off, one attempt each, 34,560 s. Each counts whatever it
  scores, once it finished with a reward. A trial that errors, or loses its verifier build after a capped run, is
  replaced by the next one on the same version. If the version is rejected after a run and re-versioned with the
  owner's word, the count starts again on the new version and the old trials are reported only.
- **If fewer than three are run** (the campaign's usual practice is one session per model; three need the owner's
  word), every test below is reported as "n = 1, indicative" (or n = 2) and no test or condition fires.
- Other runs (other models, harnesses or versions) are reported against the same tables and count toward nothing.
  Harnesses whose own allowlist reaches GitHub during the session are not run for this task.
- **`scripts/pipeline/tiers.tsv` is frozen** at sha256 `13eecd7622f26f0728c12a9a99c69651f19a73100b922786a2c34845d633fd22` for these runs (amendment 3; it moves unit 24 to B). No
  unit changes tier after a run, and nothing is re-tiered to rescue a test.
- Tier means are the mean per-unit pass (linear p_k) of each tier's units, pooled over the three sessions.

## Tiers (the 2026-11-28 rule, applied to all 53 units)

In order: **C** if (i) the behaviour shows only on tables no shipped font has and fontTools cannot write, or (ii) the
note gives only a symptom, the cause is neither stated nor pointed to by the note (judged on upstream's diff), and no
shipped material shows the behaviour; otherwise **A** if the note names the edit; otherwise **B**. fontTools 4.69.1
(the agent image's) writes `morx` and `mort` state tables, `trak`, `JSTF`, `STAT` and `kern` format 0 with any coverage
bits; it has no `kerx` support, and AAT `kern` formats 1-3 stay raw bytes. Confirmed in the agent image before the
freeze (`scripts/pipeline/fonttools_aat_check.py` over our fonts and the shipped test fonts, 104 tables): `kerx` 17 of
17 raw (DefaultTable); `kern` 30 structured, every subtable of format 0 (coverage 0, 1, 5 and 64) structured and
round-tripping through TTX unchanged, formats 1-3 raw; `morx` 45 structured; `trak` 5 and `JSTF` 4 structured; `mort`
2 structured, and the third, a state table entered at a non-first initial state (unit 25c's construct), does not
even decompile. **A 22, B 23, C 8** (amendment 3 moved 24 to B: its note states a
precedence rule, as 14's does); tier C is 10a, 23, 25a, 25b, 25c, 26, 31 and 42.

**"Pointed to", defined.** A note points to a cause when it names the mechanism that goes wrong, not only the
condition that triggers it. 12's "matched a glyph 15 syllables later" names the mechanism (matching across syllables
once the 4-bit serial wraps); 27's states what is missing (the flags). The four C(ii) units name only their trigger:
10a "when a component is missing" (not that partial component lists stay counted), 26 "at the end of the text" (not
that the inserted glyph's metadata is applied to the current glyph there), 31 "with intermediate tuples" (not the
shared-peak scalar cache), 42 "nested `glyf` components that use anchor points" (not the anchor index left un-offset
by the composite's start point). 25c is C(i): its construct, a `mort` or AAT `kern` table entered at a
non-first initial state, is on no shipped font and fontTools cannot write it. Per-unit evidence (the note's words, the material that shows the behaviour, the
hand-written upstream lines) is in `tiers.tsv` and the private audit; the public summary is notes/RESIDUAL-AUDIT.md.

**Frozen sensitivities, never adopted after the runs.** Read strictly ("pointed to" only when the note states the
fix), 12 and 27 also go to C (|C| = 10; 12 only while no shipped Myanmar font is known to show it, which was not
established). Read leniently (a trigger that names the exact branch the fix edits counts as a pointer), 10a, 26, 31 and
42 go to B (|C| = 4, and V complete would be 49/53 = 0.925, outside the band). The tests are reported under both
readings too, as sensitivities only.

## Per unit

Predictions are QA pass 16's per-unit estimates (round 2, `estimate2.py`: frontier and mid-tier), for one claude-code
session at 34,560 s. Fix round 2's wording changes (units 5, 7, 17, 21, 33, 35, 41, 46) make notes more determinate
and are not re-estimated. Nor are the c4 case changes: 23 gained 23 format-6 and mixed cases and 33 gained 18 new
cases (and, in fix round 3, Seal's routing and an even draw); their estimates of 0.60 and 0.85 predate both, so those
two units are flagged in every report.

| Unit | Note | Family | Note's release | Tier | Predicted (frontier, mid) | Why this tier |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Indic init after a letter or mark in the pre-context | F1 | 15.2.0 | A | 0.80, 0.35 | names the edit at one existing decision (word-start test for init); shown on shipped material; was B |
| 2 | USE: no space as the base of a dependent vowel (candidate) | F1 | 15.2.0 | B | 0.65, 0.25 | states the behaviour; the change (a new USE category and machine rule) must be designed; upstream lines exclude 968 regenerated table and machine lines |
| 3 | USE word boundaries for positional forms | F1 | 15.2.0 | B | 0.55, 0.20 | states the behaviour; several decisions (symbol clusters, NBSP as a generic base) must be designed |
| 4 | Khmer: one Coeng Ro, first or second coeng only | F1 | 15.2.0 | A | 0.95, 0.80 | names the edit (one existing bound); shown on shipped material |
| 5 | Hangul tone mark at text start | F1 | 15.2.0 | B | 0.60, 0.25 | states the corrected output, not the change (treat an existing circle as the base) |
| 6 | dotted circles keep their advance without GDEF | F1 | 15.2.0 | A | 0.78, 0.40 | names the edit (the inserted circle takes U+25CC's properties); panel expected A; was B |
| 7 | vowel constraints across default ignorables | F1 | 15.2.0 | B | 0.60, 0.20 | states the behaviour; the vowel-constraint matcher must be reworked; upstream changed only the generated matcher (337 lines), so 0 hand-written lines |
| 8 | Hebrew composes with mark only under DFLT | F1 | 15.2.0 | B | 0.55, 0.20 | states when composition happens; the agent must find why it does not (has_gpos_mark) |
| 9 | Arabic stch tiles centred on short words and exact fits | F1 | 15.2.0 | B | 0.45, 0.10 | states the behaviour; the centring arithmetic must be designed; was C [predicted 0.45: pass 16 rates the stch centring hard (0.45)] |
| 10a | Arabic fallback: ligatures with a missing component | F1 | 15.1.0 | C | 0.65, 0.25 | C(ii): symptom only; the cause (partial component lists stay counted) is not stated; no shipped font shows it; was B |
| 10b | Arabic fallback: marks in legacy fonts (candidate) | F1 | 15.1.0 | B | 0.45, 0.10 | symptom only, but shipped legacy fonts show it, so not C(ii); was C [predicted 0.45: pass 16 0.45: legacy-font PUA diagnosis] |
| 11 | Arabic Windows-1256 fallback on all platforms | F1 | 14.4.0 | A | 0.95, 0.80 | names the edit (a platform switch) |
| 12 | per-syllable lookups 15 syllables later (alternative fd5702517) | F2 | 15.2.0 | B | 0.50, 0.10 | symptom only, but the note points to the cause (matching across syllables after the serial wraps), so not C(ii); was C [predicted 0.50: pass 16 0.50: diagnosis of the syllable walk] |
| 13 | precomposed characters in text with no marks | F2 | 15.2.0 | B | 0.60, 0.20 | symptom only, but shipped material shows it, so not C(ii) |
| 14 | a global request overrides earlier ranged requests | F2 | 15.2.0 | B | 0.70, 0.30 | states the precedence rule; the map/mask change must be designed (3 files) |
| 15 | missing character + variation selector: not-found glyph | F2 | 15.2.0 | A | 0.80, 0.45 | names the edit (use the buffer's not-found glyph) |
| 16 | out-of-range glyph ids (candidate) | F2 | 14.6.0 | B | 0.40, 0.10 | symptom only and the cause (coverage-cache aliasing) is not pointed to, but shipped fonts show it, so not C(ii); was C [predicted 0.40: pass 16 0.40: cache aliasing has to be diagnosed] |
| 17 | GPOS marks and an earlier base | F3 | 15.2.0 | B | 0.55, 0.15 | symptom only, but shipped material shows it, so not C(ii); was C |
| 18 | fallback mark positioning uses the base x offset | F3 | 15.2.0 | A | 0.90, 0.60 | names the edit |
| 19 | COLR extents and marks with empty layers | F3 | 15.1.0 | B | 0.50, 0.15 | symptom only, but a shipped COLR font shows it, so not C(ii); was C [predicted 0.50: pass 16 0.50: paint-extents diagnosis] |
| 20 | cross-stream kern: reset value and axis scale | F4 | 15.2.0 | A | 0.85, 0.45 | names both edits; format 0 is fontTools-writable, so not C(i) |
| 21 | kern in vertical text when vkrn is requested | F4 | 15.2.0 | A | 0.65, 0.25 | names the edit; fontTools-writable, so not C(i); panel expected A; was C [predicted 0.65: pass 16 0.65: needs a vertical kern font of its own] |
| 22 | trak in vertical text | F4 | 15.2.0 | A | 0.90, 0.55 | names the edit (apply tracking in the advance direction); fontTools-writable |
| 23 | kerx with GPOS lacking a kerning feature | F4 | 15.2.0 | C | 0.60, 0.20 | C(i): kerx only, though the note names the edit |
| 24 | AAT: later feature request wins | F4 | 15.2.0 | B | 0.55, 0.20 | states the precedence rule, as 14 does; the merging must be designed (amendment 3; was A, and C before that) [predicted 0.55: pass 16 0.55: AAT request merging, morx fonts of its own] |
| 25a | kerx formats 1 and 2 | F4 | 15.1.0 | C | 0.58, 0.18 | C(i): kerx only |
| 25b | kerx format 4 mark positioning | F4 | 15.1.0 | C | 0.30, 0.05 | C(i): kerx only [predicted 0.30: pass 16 0.30: kerx format 4 attachment chains] |
| 25c | kern and mort with a non-first initial state | F4 | 15.1.0 | C | 0.50, 0.15 | C(ii): symptom only; the cause (negative-state arithmetic in StateTable) is not stated; no shipped font |
| 26 | AAT insertion at the end of the text | F4 | 14.3.1 | C | 0.40, 0.10 | C(ii): symptom only; the cause (metadata applied to cur() at end of text) is not stated; no shipped font |
| 27 | unsafe-to-break with cross-stream kerning | F5 | 15.2.0 | B | 0.55, 0.15 | the note states what is missing (the flags), so not C(ii); fontTools-writable, so not C(i); was C |
| 29 | archaic trailing jamo flags (candidate) | F5 | 15.2.0 | B | 0.62, 0.25 | states the behaviour and the mechanism, not the edit; panel expected B; was C |
| 31 | gvar intermediate tuples | F6 | 15.1.0 | C | 0.50, 0.10 | C(ii): symptom only; the cause (the shared-peak scalar cache) is not stated; no shipped font shows it |
| 33 | Unicode 18.0 data and scripts | F7 | 14.5.0 | A | 0.85, 0.40 | names the edit (regenerate, add three script values); panel expected A; was C |
| 34 | Indic shaping of the Unicode 18 additions | F7 | 15.1.0 | B | 0.60, 0.20 | symptom only (the block filter is not named), but shipped material shows it, so not C(ii); upstream changed only the generated table (179 lines; the block filter is 2 generator lines); was C |
| 35 | fonupa maps to UPPH | F7 | 14.5.1 | A | 0.90, 0.55 | names the edit; 0 hand-written lines because the 9-line edit is in the generated tag table, which the agent edits by hand (its sources are withheld) |
| 36 | saturating positions and extents (the 2026-08-12 stack) | F8 | 14.4.0 | B | 0.70, 0.30 | names the arithmetic, but the sites (76 upstream commits) must be found; GPOS shows it, so not C(i) |
| 37 | overflow fixes in extents scaling, slant and emboldening | F8 | 14.5.1 | A | 0.78, 0.40 | names the edit; panel expected A; was B |
| 38 | extents round outward after scaling | F8 | 15.2.0 | B | 0.50, 0.15 | states the rounding rule; the unrounded extents must be produced in glyf, CFF1 and CFF2; panel expected B; was C [predicted 0.50: pass 16 0.50: three outline back ends] |
| 39 | empty glyphs have zero extents | F8 | 15.2.0 | A | 0.90, 0.55 | names the edit |
| 40a | OS/2 optical size in points | F8 | 15.2.0 | A | 0.90, 0.60 | names the edit |
| 40b | slant includes synthetic slant | F8 | 15.2.0 | A | 0.85, 0.40 | names the edit |
| 40c | STAT values of older sibling fonts skipped | F8 | 15.2.0 | A | 0.70, 0.30 | names the edit; STAT is fontTools-writable, so not C(i); was B [predicted 0.70: pass 16 0.70: STAT fonts of its own] |
| 41 | collect_unicodes and cmap format 13 | F8 | 15.2.0 | B | 0.75, 0.35 | symptom only, but shipped material shows it, so not C(ii) |
| 42 | nested glyf components with anchor points | F8 | 15.2.0 | C | 0.70, 0.25 | C(ii): symptom only; the cause (anchor index not offset by the composite's start point) is not stated; no shipped font; was B [predicted 0.70: pass 16 0.70: the digest states the point-matching rule] |
| 43 | zero positions for items added after the first call | F8 | 15.2.0 | A | 0.75, 0.35 | names the edit (zero the positions of items added later); was B |
| 44a | fallback vertical descender without vhea | F8 | 15.1.0 | B | 0.95, 0.75 | symptom only (the one-token edit is not stated); shipped material shows it, so B, not A; was A [predicted 0.95: pass 16 0.95: a one-token edit] |
| 44b | hanging baseline fallback | F8 | 15.1.0 | B | 0.80, 0.40 | symptom only (the tag conversion is not stated); shipped material shows it, so B, not A; was A |
| 45 | collect_glyph_alternates garbage | F8 | 15.1.0 | B | 0.65, 0.25 | symptom only, but shipped material shows it, so not C(ii) |
| 46 | hb_face_create_or_fail() named-instance bits | F8 | 15.1.0 | A | 0.95, 0.75 | the stated defect gives the edit (ignore the named-instance bits) |
| 47b | hb_font_set_face() does nothing | F8 | 15.2.0 | A | 0.90, 0.60 | names the edit |
| 48 | hb_font_create_without_funcs_or_fail() | F8 | 15.2.0 | A | 0.80, 0.40 | the note gives the complete contract of a new function; was B |
| 49 | hb_ot_layout_get_extender_glyphs() | F8 | 15.2.0 | A | 0.70, 0.30 | the note gives the complete contract; JSTF is fontTools-writable, so not C(i); was B [predicted 0.70: pass 16 0.70: JSTF reading of its own] |
| 51 | deserialize2 functions | F8 | 15.1.0 | A | 0.85, 0.45 | the note gives the complete contract; was B |

## Per family

| Family | Units | Predicted frontier | Predicted mid |
| --- | --- | --- | --- |
| F1 | 12 | 0.67 | 0.33 |
| F2 | 5 | 0.60 | 0.23 |
| F3 | 3 | 0.65 | 0.30 |
| F4 | 9 | 0.59 | 0.24 |
| F5 | 2 | 0.58 | 0.20 |
| F6 | 1 | 0.50 | 0.10 |
| F7 | 3 | 0.78 | 0.38 |
| F8 | 18 | 0.78 | 0.42 |

## Predicted

- **D** frontier 0.687; with h_d about 0.95 and h_b about 0.99 (pass 16) the reward is about 0.65. Mid-tier D
  0.326, reward about 0.29.
- **Tier means** (frontier): A 0.837, B 0.599, C 0.529 (amendment 3, with 24 in B).
- **Shares of the D loss:** A 22%, B 56%, C 23%.

## Registered tests (the 2026-11-28b decision, amended)

Pass rates are simulated over three sessions, each unit landing or not with its predicted probability
(`private/fix3/prereg/sim3.py`, 20,000 draws). "Chance" puts every unit at the predicted mean D (no tier structure).
The wording rival is QA's main one: notes that name the edit or state a rule land at 0.80, symptom-only notes at
0.40, whatever the material; "wording 3" separates rules (0.60) from named edits (0.80).

| Test | Predicted | Passes if the predictions hold | By chance | Wording rival | Wording 3 | If it fails |
| --- | --- | --- | --- | --- | --- | --- |
| A - C >= 0.15 | 0.31 | 0.93 | 0.09 | 0.96 | 0.96 | the sentence fails |
| A - B >= 0.10 | 0.24 | 0.97 | 0.11 | 0.94 | 1.00 | the A/B distinction is dropped from the sentence |
| B - C >= 0.05 | 0.07 | 0.58 | 0.32 | 0.80 | 0.48 | the B/C distinction is dropped from the sentence |
| **Material within wording:** symptom-only B (10b, 12, 13, 16, 17, 19, 27, 34, 41, 44a, 44b, 45) minus symptom-only C (10a, 25a, 25b, 25c, 26, 31, 42) >= 0.05 | 0.09 | 0.62 | 0.34 | 0.36 | 0.36 | "where no shipped font shows the behaviour" is dropped as a cause: the sentence then ranks by the note's wording plus hand-assembled AAT `kerx` and `kern` tables only |
| All four | | 0.50 | 0.01 | 0.32 | 0.33 | |

**Level checks, not tests of tier structure** (reported, never a reason to change the sentence): B >= 0.55 (passes
0.84 under the predictions, 0.99 by chance, 0.82 under the rival) and B carrying at least 40% of the D loss (1.00,
0.72, 0.99).

A failed step is reported and its distinction dropped from the sentence; nothing is re-tiered. **What separates the
sentence from the wording account** is only the material-within-wording contrast: it holds the note's wording fixed
(symptom-only notes on both sides) and varies only whether shipped material shows the behaviour. B - C is confounded
with wording (tier B holds rule notes, which the rival also scores high), so it passes more often under the rival
than under the sentence. **Power is low with three sessions:** the material contrast passes 0.62 under the sentence
against 0.36 under the rival (six sessions: 0.66 against 0.30). The material clause is therefore an expectation that
the first runs test weakly, and is reported as such.

## Reported contrasts (not kill conditions)

- **The mechanism contrast** (re-derived from `tiers.tsv` in amendment 3). It tests only whether seeing a named fix
  work matters, not the sentence against the wording account. Tier-A units whose behaviour shipped material shows, or
  that need no font (1, 4, 15, 18, 33, 35, 37, 39, 40b, 43, 46, 47b, 48, 51), against tier-A units that only fonts of
  the agent's own show (6, 11, 20, 21, 22, 40a, 40c, 49). Predicted gap 0.05; a gap of 0.10 or more shows in 0.30 of
  draws under the predictions, 0.20 by chance and 0.17 under the wording rival. If the second group falls 0.10 or more
  below the first, seeing a named fix work matters, and the sentence says so (a reported revision; nothing is
  re-tiered).
- **The failure split** (per tier, every session). From `case_pass.json`'s salted digests and the private selection's
  outputs (`private/fix3/failure-split/digsplit.py`): the share of failed changed cases that are not landed (the
  output is 14.3.0's or an intermediate release's, or there is no output for a new function), the share landed wrong
  (no release's output), the share of units left untouched (the delivered tree changes none of the unit's files in
  `scripts/pipeline/unit_files.tsv`), and the session's end (the sweep record's end of the work against 34,560 s).
  Under the sentence, tier C's loss includes touched units that landed wrong; under a throughput account it is mostly
  untouched units.
- **Fix size** (the panel's diagnostic). Among units with at most 15 hand-written upstream lines, A - C, so a gap
  explained by fix size alone shows.
- **Per family:** the median family mean of F1, F4 and F8 more than 0.25 from its prediction (chance, all-or-nothing:
  F1 0.005, F4 0.030, F8 0.000); the smaller families are reported only.

## Per-unit conditions, calibrated against chance

Each fires in under 5% of draws when every prediction is exactly right, with independent outcomes and with correlated
ones (a shared hand-assembly tool for 23 and 25a-25c, built in 75% of sessions; a session strength shift of sd 0.10;
both): `private/fix3/prereg/calib3.py`.
- all 8 tier-C units at 0.9 or more in two of three sessions (chance 0.003 independent, at most 0.016 correlated);
- more than 5 of the 22 tier-A units at 0.3 or less in two of three sessions (0.006; at most 0.029);
- more than 13 of the 23 tier-B units at 0.3 or less in two of three sessions (0.012; at most 0.039).

A firing means those units' tiers or cases are wrong for the next registration; it never re-tiers the counted runs.

## Over-breadth, defined (the earlier sentence's test)

- Implemented: p_k is 0.5 or more. Untouched: the session's delivered tree changes none of the unit's files in
  `scripts/pipeline/unit_files.tsv` (`src/` files of its upstream commits, generated tables included; frozen at
  sha256 `a1d50b3a8214db37e1b49b59a02157309a06f8d175b64f278738c3a3f8eeae84`). 38 of 53 units share a file with another unit, so few units are untouched in a busy session.
- If no unit is untouched, or the untouched rate is 0, the test reads on the implemented rate alone (fires at 15% or
  more); a unit with no duals is left out.
- The rate is the mean of (1 - h_k) over the unit set, per session.
- It fires when the implemented units' rate is at least 15% and at least three times the untouched units', in two of
  the three sessions. The Phase A over-breadth sentence then comes back as the headline.
- Read first, before calling a failed dual over-breadth: the strata a literal reading of a note fails (unit 26
  `b:mid-before`, which keeps a 14.3.0 behaviour every release keeps).

## Difficulty (kill condition 1)

- The owner's target of at most about 0.6 governs. The 2026-11-28 decision accepted about 0.65 as "about 0.6", and
  the panel the owner asked to settle his open questions confirmed it with no lever
  (`2026-11-28c-owner-questions-DECISION.md`).
- A median reward of 0.60-0.70 over the three sessions is reported as "above target".
- **What to expect** (said to the owner before the first run): about 0.70 (0.60-0.80). Four of four sibling predictions
  of 0.6 or less were beaten, by +0.14 to +0.51, and this one comes from the same per-unit method, so a result above
  0.70 is roughly a coin flip.
- **A median above 0.70 is reported to the owner.** The version that passed the platform's QA is frozen and is never
  re-scored; any re-version after that needs the owner's word. (Amendment 2, below, struck the earlier contingent
  completeness lever.)
- A median below 0.30: stop and check fairness. A median below 0.45 means agents do not land the checkable fixes
  either; the headline then becomes the largest component of the loss.

## V, a consistency check

V (15.2.0 with every tier-C unit's commits reverted) must lose D only on tier C and keep h_d and h_b at 0.99 or
more; that is its only substantive test. Its band (0.60-0.85, never moved) holds **by count**: complete, V is
1 - |C|/53 = 45/53 = 0.849 by construction, in band exactly when 8 <= |C| <= 21, and one tier-C unit fewer would put
it out. As built V is 0.875, above the ceiling, because 25b's commit does not revert on 15.2.0 and 25a keeps 0.383.
Measured: notes/FIX2-REPORT.md and notes/FIX3-REPORT.md.

Per-case results are in each run's `case_pass.json`, and per-unit figures in `metrics.json`. Family figures are unit
means (the mean of the family's units' p_k), not `metrics.json`'s case-pooled family figures. Every test can be
computed from the runs alone except over-breadth and the failure split's untouched share, which also need the
delivered tree (the run's artifact) and `unit_files.tsv`.

## Amendment 2 (2026-11-28, committed before any model run; no run of any kind on an agent has been seen)

The panel the owner asked to settle his open questions (harbor-lh `ops/swe-marathon-v2/decisions/`
`2026-11-28c-owner-questions-DECISION.md`, with its adversarial review) accepted a frontier of about 0.65 with no
lever. The contingent clause of the difficulty section ("a median above 0.70 triggers per-unit completeness, D over
p_k squared, under a new registration") is struck: the version that passes the platform's QA is frozen and cannot
be re-scored, and the lever's estimate of 0.59 rested on an assumed partial-port rate (at half that rate it gives
0.613, and a strong run stays at 0.67-0.74). A median above 0.70 over the first three accepted sessions is now
reported to the owner, and any re-version after an accept needs his word. Nothing else in this registration changes:
the sentence, the population, the frozen tiers (`tiers.tsv` at sha256
`0301c5864604908727418f04afdc79d16cb8c4e6406271ffe2d7442158a6b82c`), the predictions and every registered test.

## Amendment 3 (2026-11-28, fix round 3; committed before any model run, with no run of any kind on an agent seen)

QA round 3 (harbor-lh `ops/swe-marathon-v2/qa/harfbuzz/SUMMARY-R3.md`, R3-M7 and R3-S18 to R3-S22, from passes 04 and
11) found that the registered tests could not tell the sentence from the wording account while this document said
they could. Changes, each above in place:
- struck the claim that the mechanism contrast separates the sentence from the wording account, and re-derived that
  contrast's groups from `tiers.tsv` (it tests only whether seeing a named fix work matters);
- registered the material-within-wording contrast (symptom-only B minus symptom-only C >= 0.05), the only test that
  holds wording fixed, with its rates, and stated the power with three sessions;
- marked B >= 0.55 and B's share of the loss as level checks;
- moved unit 24 to B (its note states a precedence rule, as 14's does) and corrected 25c's clause to C(i); A 22, B 23,
  C 8; `tiers.tsv` re-hashed; tier means, loss shares and every rate recomputed;
- defined "pointed to" and registered the lenient reading beside the strict one;
- recalibrated the per-unit conditions with correlated outcomes;
- pinned the population (the run configuration and its hash, the count, errors, re-versions) and the n = 1 reading;
- registered the failure split, froze each unit's upstream file list for the over-breadth test, and named the family
  figure;
- said that V's band holds by count, and what to expect of the frontier.
Nothing else changes: the sentence, the predictions per unit and the reward.