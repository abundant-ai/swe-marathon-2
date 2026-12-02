# 4. Matching definitions across the three versions

Every top-level definition (chapter 3) of BASE, OURS and THEIRS ends up in exactly one match: by
identity ([MATCH-1]), as a rename ([MATCH-2] to [MATCH-7]), as a definition both sides added
([MATCH-10]), or alone. Re-homes ([MATCH-8]) are noted besides.

## 4.1 Identity

- **[MATCH-1]** Two definitions in different versions are the same definition when their identity
  keys ([ENT-3]) are equal.

## 4.2 Renames

Renames are inferred for each side on its own, between the base definitions without an identity
match on that side (the *unmatched* ones) and that side's definitions without one (its
*additions*). Those [MATCH-2] puts in no candidate pair are the *remaining* ones.

- **[MATCH-2] Equal bodies.** Within each group of unmatched base definitions and additions that
  say one same thing ([ENT-6]), the base definitions and the additions are each sorted by identity
  key and paired in order, first with first, and so on; each pair is a candidate. A pair whose
  kinds differ is dropped, and its members are not paired again with anything in that group. The
  parents may differ.
- **[MATCH-3] Similar bodies.** A remaining addition and a remaining unmatched base definition of
  the same kind and parent form a candidate pair when the Jaccard similarity of their token sets
  ([MATCH-9]) is at least **0.7** (a definition without tokens never does).
- **[MATCH-4] Corroborated renames.** Evidence comes from the definitions the side matched by
  identity. Within one of them, each name its BASE text calls and its side's text no longer calls
  (an *old* name), taken with each name its side's text calls and its BASE text did not (a *new*
  name), is a *move*. Here a text *calls* a name as [BIND-1] says, and the name must start with a
  letter or `_`. For each move, a remaining unmatched base definition named *old* and a remaining
  addition named *new* form a candidate pair when they have the same kind and parent, no BASE
  definition has the name *new*, and either the Jaccard similarity of their token sets is at least
  **0.3** or both token sets have at most **12** tokens.
- **[MATCH-5] Short bodies.** A remaining unmatched base definition and a remaining addition whose
  token sets both have at most **12** tokens form a candidate pair when they have the same kind
  and parent; no BASE definition has the addition's name; their body token sets ([MATCH-9]) share
  a token found in the body token sets of at most **4** of the side's remaining short additions;
  and the shared tokens number at least **0.7** times the size of the smaller body token set. That
  ratio is the pair's *shared fraction*.
- **[MATCH-6] Choosing among candidates.** Candidate pairs rank: equal bodies first; then similar
  bodies, higher similarity first; then corroborated renames, higher similarity first; then short
  bodies, higher shared fraction first. A corroborated rename whose token sets share nothing ranks
  level with a short body whose shared fraction is 1. A pair that several rules name ranks by the
  best of them. Pairs that rank level are ordered by the identity key of the base definition, the
  smaller first, then by that of the addition. A candidate pair is taken unless a pair ranked
  above it that is taken shares its base definition or its addition.
- **[MATCH-7] Names outrank bodies.** When both sides have an addition under one identity key, the
  two copies keep their renames only if [MATCH-6] took both as renames of the same base
  definition, or neither. Otherwise both copies are withheld, and both sides' renames are those
  inferred without the withheld additions. Which copies are withheld is judged once, on the
  renames inferred with every addition present.
- **[MATCH-8] Re-homes.** This rule uses the identity matches of each side only. A base definition
  with no identity match on a side is noted as moved into that side's definitions without an
  identity match when at least **0.6** of its signature lines appear among the signature lines of
  all those definitions taken together. Every such definition that holds one of the covered lines
  counts as a *home*; homes are listed in the side's definition order. A definition's *signature
  lines* are its lines that do not start, after indentation, with a keyword of [MATCH-9], each with
  its whitespace runs collapsed to one space and its ends trimmed, keeping those longer than 8
  bytes, as a set. A definition with no signature lines is never re-homed.

## 4.3 Tokens

- **[MATCH-9]** A token is a word separated by whitespace. A definition's *token set* holds the
  tokens of its whole text. Its *body token set* holds the tokens of its text without its
  definition lines. A definition line is a line that starts, after indentation, with one of
  `def `, `function `, `fn `, `class `, `func `, `interface `, `struct `, `trait `, `impl `,
  `export `, `public `, `private `, `async `, `pub `. In both sets, duplicates count once.

## 4.4 Both-added and the rest

- **[MATCH-10]** A definition both sides added under one identity key is one definition both sides
  created; chapter 5 decides whether the two bodies agree. Every definition still unmatched is an
  addition or a deletion on its own.
