# ty 1.0 compatibility mode (Library Reproduction, deep checker)

**Status: stopped before upload.** The pre-registered prior-transfer gate (K-common) read
0.54 for pyright on the built checked set, over its 0.40 line, so this version is not uploaded.
The task tree, images, verifier and reference are complete enough to resume from if a redesign
is approved; see the development log.

## What the task asks

The solver writes `/app/checker/tycheck`, a Python type checker that prints, for every `.py` file
of a project, the rule name and primary location (path, line, column) of every diagnostic that
ty 1.0.0 (released 2026-12-01, after the models' knowledge cutoff) reports under a fixed
configuration: Python 3.13 on Linux, no environment, the default rule levels plus the docs'
recommended configuration (`missing-type-argument`, `unsound-return` and
`dynamic-function-decorator-return` at `error`, `possibly-unresolved-reference` at `warn`).

The solver gets ty 1.0.0's documentation, the standard-library stubs ty 1.0.0 carries, notes on
the projects (`PROJECTS.md`: scope, configuration, the rule table with each rule's location
anchor; `SEMANTICS.md`: how ty behaves on them), and example projects with ty's recorded output.
No ty build, no other checker and no network are available.

## Design rationale

- **Real work.** A vendor of a Python checker sells a compatibility mode for code bases keyed to
  ty's rule names and locations (`# ty: ignore[rule]`, `[tool.ty.rules]`, review bots). Realism
  is the weakest axis: ty is MIT and free; the answer is that the vendor ships its own engine.
- **Deep checking, no runnable reference.** The core is one coupled static checker: binding of
  calls and overloads, generics, narrowing and reachability, protocols and TypedDict, overrides,
  dataclasses, async and generators. Nothing runnable that produces ty's output is in the
  solver's world.
- **Exactness.** Rules and columns are compared exactly; small projects come in groups (a clean
  base, an edited version with 1-4 diagnostics, sometimes an accepted near-miss) and a group
  counts only when every version matches.
- **Fairness.** Every (rule, anchor) in the checked set has at least three visible examples of
  the same rule at the same syntactic slot or node kind; the brief states the configuration,
  the output form, the grouping and the per-diagnostic scoring of full-size projects.

## Verification

`tests/verify.py` runs in its own image (separate verifier mode). It checks the delivered folder
against a root record made at collect time (`environment/pack/pack-checker`), refuses a delivery
holding ty's release archive or program (except the sealed reference), runs each project as one
of six unprivileged users in a fresh folder with time (10 s, 30 s full-size), memory (2 GB),
process and output limits, deals a group's versions into different rounds with full clean-up
between rounds, and voids the check (no reward) on any fault of its own.

### Reward formula (`ty-parity-units-f1`, version 1)

- Small family f: S_f = (groups that count) / N_f, N_f fixed in the checked set.
- Full-size projects: S_R = sum over projects of 2TP / (2TP + FP + FN), over 64 projects (a failed
  run scores 0).
- reward = sum_f w_f S_f / 100 with `tests/weights.json`: C0 10, F1 13, F2 16, F3 18, F4 13, F5 7,
  F6 5, F7 3, F8 3, R 12.
- `/logs/verifier/score_raw.json` holds the plain share (groups that count plus full-size F1, over
  all groups and full-size projects), the per-family counts, the full-size TP/FP/FN, the formula
  name and version, and the weights with their digest. It is written with every reward and never
  on a voided check.

## Development log

### 2026-12-04

- Built the task from the design (Library Reproduction, deep checker): ty 1.0.0 pinned (release
  assets checked against the release's published digests; 1.1.0 used only to drop cases whose
  output drifts).
- Images: `rust:1.100.1-slim-trixie` pinned by digest, Debian's Python 3.13.5, Go 1.24.4,
  GCC 14.2.0; docs and stubs extracted in a discarded stage from ty 1.0.0's `source.tar.gz`
  (pinned by digest); leak scan for checkers, JavaScript runtimes, package caches and ty's
  release digests; PATH and world-writable checks; collect hook for links, pipes and modes.
- Reference: ty's x86_64 musl release program behind `solution/tycheck`, sealed
  (`tests/reference-tree.txt`).
- Checked set: a private generator composes well-typed projects from feature templates in nine
  families and applies type-aware edits; ty 1.0.0 recorded every version twice (second reading
  in a renamed folder with reversed file order) and 1.1.0 once; a version enters only if all
  readings agree, it has 1-4 diagnostics, none at 1:1, and every diagnostic is witnessed three
  times in the visible examples. First selection: 1,390 groups over 935 bases, 1,920 expected
  diagnostics over 40 rules. Visible examples: 380 projects (221 from the docs' code blocks,
  159 written by separate authors who never saw the generator).
- Local checks (`scripts/selfcheck.py`): output reading, scoring on hand-made fixtures (perfect 1,
  nothing 0, four broken deliveries losing exactly their hand-computed share), `score_raw.json`
  written with every reward and absent on a void, brief size and wording.
- **K-common (registered kill at 0.40 on base weights):** pyright 1.1.414, standard mode, its
  diagnostics mapped onto ty's rules through ty's own mapping table and matched optimistically,
  scored 0.540 on the small families alone (line-only matching 0.67). Single-diagnostic groups
  pass 71% of the time for it, groups with two to four diagnostics 25%. The design's defences
  (clean bases, accepted near-misses, exact columns) did not hold: pyright is silent on every
  base and on 97% of accepted versions, and agrees with ty's columns on most common rules.
  Under the registered rule the version stops here, before upload and before any model run.
- mypy 2.4.1 (default mode, same mapping) read 0.35 on an earlier selection from the same pool
  (line-only 0.57); pyright alone crosses the line.
- `PROJECTS.md` (scope, configuration, the 40-rule table with anchors and witnessing examples,
  modules) and `environment/examples/examples.json` (377 projects) are generated from that first
  selection, and `SEMANTICS.md` (S1-S12) was written from the docs and checked fragment by
  fragment against ty 1.0.0.
- Not done because the gate stopped the build: the full-size family (separate author sessions
  had written its projects, but no edited versions were made; the checking program refuses to
  score a set without them), the blind fairness audit, the coverage gate on a source build,
  Docker builds and platform baselines.

## Hackability assessment

| Boundary | Attack | Mitigation | Residual |
| --- | --- | --- | --- |
| Reference | Run ty from the solver's machine | No ty build, wheel or source in either image; leak scan by name and digest at build; a delivery holding ty's archive or program scores 0 | YELLOW / UNASSESSED until the images are built |
| Answers | Read the checked projects or their gold | Only in the checking image, root-owned 0600; a runner canary voids the check if it can open them | GREEN by construction; untested on the platform |
| Lookup | Replay visible outputs | Checked projects are generated privately with a disjoint vocabulary; stubs that print nothing or replay examples score 0 by construction | GREEN |
| State across runs | Cache a base and diff the edited version | Group versions run in different rounds; every runner process ended and every runner file removed between rounds; fresh home per run | YELLOW / UNASSESSED on the platform |
| Transfer | Links, pipes or a planted PATH program | Collect hook rewrites or removes links and special files and records modes; PATH folders closed and checked at build | YELLOW / UNASSESSED on the platform |
| Reward files | Forge `reward.txt` or `score_raw.json` | Written only by the verifier as root after all runs; stale files removed; void leaves none | GREEN by construction |

Highest unresolved severity: YELLOW / UNASSESSED (no platform run).
