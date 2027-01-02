# HarfBuzz forward-port, 14.3.0 → 15.2.0: design (Phase A)

Author notes, never shipped to the agent. Phase A is design only: nothing in this file has been built, run or
measured unless it says so. Facts marked **(m)** were read on 2026-11-26 from the research clone of
`harfbuzz/harfbuzz` (blobless, HEAD `197a6b9`) with lazy fetching disabled, so only objects already on disk were
read. Claims about upstream are checked one by one in [CLAIMS.md](CLAIMS.md); the pre-upload gate and QA lenses
are in [QA-PLAN.md](QA-PLAN.md); the spike and the download list are in [SPIKE.md](SPIKE.md).

**Single step since 2026-11-26.** The owner parked multi-turn ("we dont have to promote multi-turn as well so make
stuff likewise"). The task is one instruction and one 34,560 s session from 14.3.0 to 15.2.0, graded once against
15.2.0. That is the grading of the old step 3. The three-step plan is kept in [STEPS.md](STEPS.md) as history. On
2026-11-27 the owner added: "if its hard enough in single turn make sure to have it difficult enough". The sizing
that follows from it is section 13.

## 1. The task in one paragraph

A company ships HarfBuzz 14.3.0 inside its product and has frozen that build. Upstream has since shipped eight
releases (14.3.1 to 15.2.0, 2026-08-13 to 2026-11-19 **(m)**) whose shaping, layout, metrics and API fixes the
product needs, but 15.0.0 also turned on the 24-bit "beyond-64k" table formats by default and the code it
builds on was restructured, so the product cannot take 15.x wholesale. The agent gets the 14.3.0 tree, the
relevant release notes, the specifications those notes rely on, and a toolchain, and lands the listed changes
in the tree in one session. A separate verifier compiles the delivered tree from source and
compares integer outputs on private fonts and strings with outputs recorded from the upstream releases. Only
behaviour that the listed notes changed is credited; behaviour they did not change must stay as it was.

The upstream commits identified so far for the graded items are dated 2026-08-09 to 2026-11-19 UTC **(m)**, after
the June 2026 training cutoff of the current Claude models and after the 2026-05-18 to 2026-06-01 OpenAI cutoffs
the research note cites (CLAIMS.md, C5; the full per-item commit list is confirmed at the spike). Recall of
14.3.0's code helps the agent find its way and is never graded.

## 2. What the agent gets

| Path or item | Contents | Notes |
| --- | --- | --- |
| `/app/harfbuzz` | HarfBuzz 14.3.0, tag commit `4c2aa804671d7276e8a0eb95da07202ead05c843` **(m)** | Fresh repository with one commit, so history stops at the base. Pruned by `environment/prune_tree.sh`: `perf/`, `.github/`, `.ci/`, `.codecov.yml`, `CODE_OF_AI_CONDUCT.md`, `CLAUDE.md`, `AGENTS.md`, `README.mingw.md` and `README.md`'s link to it, `TESTING.md`'s profiling pointer (and "and profiling" in `README.md`), the threaded shaping test that reads the speed-measurement fonts (`test/threads/hb-shape-threads.cc` and its `meson.build` entry), `test/vector/README.md`, `subprojects/google-benchmark.wrap` and the `benchmark` option with its meson wiring; guards stop the image build if a pointer survives. Kept: `src/`, `test/` (upstream's own tests and fonts for 14.3.0 behaviour), `util/`, `docs/`, build files. |
| `/app/docs/notes.md` | The instruction's notes, 14.3.1 to 15.2.0 | The instruction's notes section under its own heading and one introductory sentence (packaging checks that the bodies agree). |
| `/app/docs/specs/` | 51 notes in our own words: 34 OpenType table and registry pages, UAX #29, 8 Apple AAT pages, 8 Microsoft script-development pages, and `NOTICE.md` | Paraphrased (fix round 1): nothing is copied beyond names, identifier tables and formal rules. `NOTICE.md` names each source, its copyright, the Microsoft pages' CC-BY-4.0 licence and the Unicode License V3; material the pages cite without defining is not restated (section "Scope decisions of Phase C"). |
| `/app/docs/unicode/` | The data files upstream's table generators read, as upstream used them for 15.x: Unicode 18.0 `UnicodeData.txt`, `Scripts.txt`, `Blocks.txt`, `ArabicShaping.txt`, `IndicSyllabicCategory.txt`, `IndicPositionalCategory.txt`, `emoji-data.txt`, `emoji-test.txt`, `ucd.nounihan.grouped.zip`, and `DerivedCoreProperties.txt` from Unicode 17.0.0; Microsoft's USE override files under `ms-use/`; the Unicode licence | Fetched by the image build with sha256 checks. The two sources of the language tag table (the IANA registry and Microsoft's tag list) are not shipped; the instruction says so. |
| Toolchain | gcc/g++ 13, meson, ninja, pkg-config, ragel 6.10, Python 3, fontTools, packTab, GLib development files (for `util/hb-shape`), git | `src/meson.build` regenerates the ragel machines when ragel 6.10 is found **(m, 15.2.0)**, so agent and verifier must both have it. packTab is what `gen-ucd-table.py` and `gen-use-table.py` import **(m)**. |
| Absent on purpose | Any 15.x source or binary; any package that bundles HarfBuzz (uharfbuzz, skia-python and the like); HarfRust crates; network | The leak scan (QA item 11) checks the image for every `libharfbuzz*`, `hb-version.h` and HarfBuzz version string. |

## 3. What the agent delivers

The tree at `/app/harfbuzz`, declared as the task artifact. The instruction states the product's build exactly,
because the verifier uses it:

```
meson setup build --buildtype=release --wrap-mode=nodownload -Ddefault_library=static \
  -Dglib=disabled -Dgobject=disabled -Dcairo=disabled -Dchafa=disabled -Dicu=disabled \
  -Dfreetype=disabled -Dpng=disabled -Dzlib=disabled -Dgraphite2=disabled \
  -Draster=disabled -Dvector=disabled -Dgpu=disabled -Dsubset=disabled \
  -Dtests=disabled -Dintrospection=disabled -Ddocs=disabled -Dutilities=disabled
ninja -C build
```

`meson_options.txt` is identical at 14.3.0 and 15.2.0 **(m)**, so one command builds every tree. With ICU, GLib and
FreeType off, the library uses its own Unicode tables and its own OpenType font functions, which is what makes
the Unicode 18 items observable. The spike times this build (SPIKE.md S2).

## 4. The hidden reference and how it stays invisible

- **The reference** is upstream's source at 15.0.0 (`35f656a1…`), 15.1.0 (`3df40d9b…`) and 15.2.0 (`ed51d202…`),
  with 14.3.0 as the base; full hashes in [SPIKE.md](SPIKE.md). The reverted mutants R_k (section 5) are built
  from the same tags.
- **Where outputs come from.** A build host (Linux x86_64, the verifier's own pinned base image and apt
  snapshot) builds every tree with the command above, runs the sweep, attributes cases and records gold.
  The verifier image holds only the selected cases, our fonts, the gold outputs, the drivers' source and the
  toolchain. It compiles no reference, which keeps its build light: a heavy image rebuilt after a capped run is
  the platform's one known way to lose a trial (`PLATFORM_VERIFIER_BUILD_AFTER_LONG_RUN.md`). The oracle at 1.0
  on the platform, twice, is the check that host and image agree.
- **Agent container.** No 15.x code, no gold, no private fonts, no case lists. The oracle's `solution/` (the
  reference change as source files plus a list of removed paths, generated, git-ignored) is uploaded only for
  oracle runs. While the work runs, a root net check (`environment/fsmaint-netcheck`, started by the set-up hooks)
  watches `dev`'s sessions and processes, keeps copies of the tree's files as they change, and notes when the
  network comes back. When the session ends, root's `[[verifier.collect]]` hook (`environment/fsmaint-sweep`) ends
  every process of `dev`, puts back whatever changed after the end of the work (from those copies, or as the image
  ships it), makes the tree copyable (build folders, special files and links) and leaves a signed listing of the
  tree beside it; the verifier faults on a tree that differs from that listing (`tests/sweep_check.py`). So nothing
  the agent left running, and nothing fetched once the network comes back, changes the tree that is checked
  (fix round 2, R2-M3 and R2-M4; the SymPy and Carve tasks' mitigation). Fix round 3 (R3-M1 to R3-M4, R3-S1 to
  R3-S6): the end of the work is the net check's opening when it has a valid one, uncapped, and otherwise a limit
  counted from the later of the set-up hook and `dev`'s first process, so a capped run keeps its last edits; with no
  end that can be told, or with any process of `dev` left, the reader faults instead of scoring; lateness is judged
  entry by entry on ctime, and a file whose content differs from its last copy at the same times (a write that keeps
  its times) is late too; every removal walks without recursion under a deadline; the record caps its per-entry
  lists at 200 with counts and digests, so it always fits the reader; late files over 1 GiB refuse the tree before
  anything is hashed; hosts that answer during the work are flagged. `ps` shows the net check and its poller as
  `/usr/bin/python3 -I -`.
- **Verifier container.** Separate (`environment_mode = "separate"`), no network at grade time. Gold and case
  files are owned by root, mode 0700. The delivered tree is built, and the driver runs, as an unprivileged
  `builder` user that cannot read them: the tree's own `meson.build` can run arbitrary commands at configure
  time, and the library's code runs inside the driver, so either could otherwise read the answers. Since fix round
  1: root keeps its files in a root-only `/var/lib/hbv` and in `/logs/verifier` (root-owned 0755), opens them
  through folder descriptors without following links and creates them only where nothing of that name exists; the
  case programs get their input and output only as files root opened; every `builder` process is killed after each
  step and batch and once more at the end; any reward file found is removed, and `metrics.json`, then `reward.txt`,
  are written last into space reserved at the start. A delivered tree that carries a 15.x release (a 15.x version in
  `meson.build`, `src/hb-version.h` or `NEWS`, or one of the unit-test sources only 15.x has, byte for byte) is not
  built and scores 0; the instruction says the tree stays version 14.3.0, and the reference keeps it.
- **Public repository.** This folder holds no case, seed, gold output or private font. They live in git-ignored
  `private/` working copies (see `.gitignore`), backed up as a git bundle in harbor-lh
  (`ops/swe-marathon-v2/next-tasks/harfbuzz-forward-port-private/`).

## 5. Cases, attribution and the families

**The sweep space.** Fonts × strings × options.

- *Fonts.* Noto fonts (OFL-1.1) for the script items: Khmer, Myanmar, Devanagari, Bengali, Balinese, Javanese, Tai
  Tham, Korean, Hebrew, Syriac, Arabic. Fonts we build for the rest with fontTools: `feaLib` for GSUB, GPOS and
  GDEF variants (no GDEF, `mark` only under `DFLT`), `varLib` for `avar` and `gvar` edge cases, `colorLib` for
  COLR, plus `morx`, `mort` and `trak`, which fontTools compiles **(m, fontTools 4.60.2 source)**. fontTools has no
  `kerx` module and keeps `kern` formats other than 0 as raw bytes **(m)**, so `kerx` and the AAT `kern`
  state tables come from a small table assembler of ours (SPIKE.md S4). Upstream's in-house test fonts are
  never used: no licence files exist for them **(m)**, and with the public `.tests` lines they are an answer key.
- *Strings.* Generated per script from the syllable grammars in the Microsoft specs (valid and broken syllables,
  dotted-circle triggers), with pre- and post-context, plus boundary sequences around each note's condition.
- *Options.* Global and ranged features, direction (including vertical), script and language, cluster levels 0 to 3,
  buffer flags, the not-found glyph, variations, scale and ppem, synthetic slant and bold.
- *Observables.* Shaping: glyph ids, clusters, advances, offsets, and glyph flags where the case asks for them.
  API: glyph extents, font and fallback metrics, baselines, `hb_style_get_value()`, collected sets (printed
  sorted), face creation results, deserialization progress, extender glyphs. Every value is an integer.

**Builds.** Base B = 14.3.0; targets T1 = 15.0.0, T2 = 15.1.0, T3 = 15.2.0; for every graded item k in window s, a
mutant R_k = T_s with item k's commits reverted. Candidate commits per item are listed in
[CLAIMS.md](CLAIMS.md) (section "Item inventory"); the spike confirms each revert applies (SPIKE.md S6).

**Attribution** (per release window s, T0 = B; the windows remain the unit of attribution even though the task
is graded once, against T3):
1. A case *changes in window s* when out(T_{s−1}) ≠ out(T_s); it is graded only if out(B) ≠ out(T3) as well, so
   the base fails every graded case.
2. It belongs to item k when out(R_k) = out(T_{s−1}) and no other item's revert also explains it. Anything else is
   dropped: the "Various …" notes, the number-parser rewrite, raised work limits and the unlisted behaviour
   commits the window contains (for example `489157f8` "[ot] Ignore y hinting devices when hinting is disabled"
   and `22e7463b` "[GPOS] Keep anchor variation adjustments fractional" **(m)**).
3. A case attributed in an earlier window whose output a later item changes again moves to that item; its gold is
   always T3's output (this is how `hb_font_set_face()`'s cases move from item 47a to 47b).
4. *Held fixed*: out(B) = out(T1) = out(T2) = out(T3), and every R_k agrees. **Duals** are held-fixed cases built
   as neighbours of a note's stated condition with one condition negated (a third coeng, a space or punctuation
   pre-context, a ranged request after a global one, `GPOS` with a kerning feature, horizontal instead of
   vertical text). **Broad** held-fixed cases are sampled from text and options near no note.
5. Base outputs that vary from run to run (uninitialized memory in items 43 and 45) are classified over three
   runs; a case counts as changed only if every base run differs from the target, and flapping cases are dropped.

**Sizing** (estimates, checked by the spike): at least 20 changed cases per item where the sweep yields them,
at most 60; items with fewer than 3 are cut or merged with a neighbour. At least 50 duals for each family the
failure mode touches; about 1,000 broad held-fixed cases. In all about 1,000-2,500 changed and 2,000-4,000
held-fixed cases. Every case is tagged with its family, its item and its upstream release, so contamination
would show up as a rise on the oldest releases first.

**Families** (reporting groups; items weigh equally, see section 6):

| Family | Items (ids from CLAIMS.md) | Units |
| --- | --- | --- |
| F1 script shapers | 1-11 | 12 (10 has two parts) |
| F2 shaping plan and normalisation | 12-16 | 5 |
| F3 mark and GPOS positioning | 17-19 | 3 |
| F4 legacy `kern` and AAT | 20-26 | 9 (25 has three parts) |
| F5 unsafe-to-break flags and clusters | 27-29 (28 cut) | 2 |
| F6 variations | 30-31 (30 cut; 32 dropped in Phase A) | 1 |
| F7 Unicode 18 and tags | 33-35 | 3 |
| F8 metrics and API | 36-51 (40 and 44 have parts; 47b supersedes 47a; 50 cut) | 18 |
| H_dual (the B family) | duals of every conditional item | gate |
| H_broad | broad held-fixed | gate |

In all 53 graded units (Phase A planned 56; Phase C cut 28, 30 and 50, with 47a superseded), by release window 7 (A,
14.3.1 to 15.0.0), 13 (B, 15.1.0) and 33 (C, 15.2.0). The windows survive as release tags on the cases; the note's own
release is in `scripts/pipeline/notes_map.tsv`.

### Scope decisions of Phase C (2026-11-27)

**Units cut** (scripts/pipeline/cuts.tsv). Their notes are not in the instruction (fix round 1, M3), except 47a's,
which the instruction ties to 47b's note:

| Unit | Reason |
| --- | --- |
| 47a | Superseded: in 15.2.0 `hb_font_set_face()` is the no-op of 47b, so nothing of 15.0.0's behaviour remains observable except a deprecation attribute, which no output shows. Its cases belong to 47b |
| 28 | Unobservable: the syllabic shapers already set the unsafe-to-break flags that 15.2.0 adds at the graphemes level, so only removals differ, which the note does not state (0 differences in 6,109 probed texts on 7 fonts) |
| 30 | Unreachable: the changed branch needs a normalized coordinate below -1, and every public way to set variations clamps to [-1, 1] before the `avar` maps |
| 50 | Rule not in the materials: format 19 takes its metrics from `CBLC` index subtable formats 2 and 5, which only the EBLC chapter defines. That chapter is not among the shipped specification notes, and 14.3.0 implements neither format (audit class c/d) |

**Inputs left out of a unit, so no case grades them either way:**

- Unit 36: values that overflowed 14.3.0's 16-bit scaler arguments (advances above 32767 units, stored extents whose
  bearing plus width passes 32767), marked `x:16bit`. 15.0.0 gives their exact values, while the note promises only
  that values saturate, so a port that saturates them at 16 bits would be as faithful to the note. Confirmed by the
  coordinator, 2026-11-27.
- Every generator leaves out what 15.2.0 changes beyond its note (each module's docstrings list them): for example
  format characters as Indic pre-context (1), a dotted circle already in the text before a Hangul tone mark (5),
  `kerx` resets (20), vertical `kerx` (21), format 17/18 glyphs through index formats 2/5 (50), STAT format 4 (40c).

**Specification notes.** The digests in `environment/docs/specs/` restate the downloaded pages only. Material the
pages cite without defining (the EBLC/EBDT formats, the baseline tag and axis tag registries, the Variations
Overview's normalization and region scalars, W3C compositing, `gvar`'s vertical phantom points, the AAT lookup
formats, and the interpretive reading notes) was cut rather than shipped unverified. Of the units then graded only 50
depended on it (now cut, above); 31's per-tuple region rule is in 14.3.0's own `gvar` code, 44b's baseline tags and 40b's
slant axis are documented in 14.3.0's public headers, and the AAT lookup formats are implemented in 14.3.0.

## 6. Reward

One verifier run at the end of the session, over the graded units I, against 15.2.0:

- p_k = passed_k / n_k for each unit k, with a fixed denominator: a crash, timeout, missing output or a driver that
  does not compile fails its cases.
- D = mean of p_k over I (every unit counts the same; family scores are reported, not weighted).
- h_k = the pass fraction of unit k's duals; h_d = mean of h_k over the units that have duals (unit-equal, like D).
- h_b = the pass fraction of the broad held-fixed cases.
- **G = h_d · (1 − 0.10 · (1 − h_b))** and **reward = D · G**.

**The gate is fully multiplicative (Phase C, 2026-11-27).** The Phase A gate, G = 1 − w_d(1 − h_d) − 0.10(1 − h_b)
with w_d between 0.25 and 0.35, could take at most a third of the reward from a port that breaks every dual, and the
Phase B prototype of the over-broad mutant W scored 0.960 with it. With h_d as a factor, a port that applies
every note one condition too broadly keeps D ≈ 1 and loses exactly the share of neighbours it breaks; the duals are
drawn evenly over each unit's boundaries (one stratum per negated condition, 30 per unit), so a unit whose widening
breaks one of three boundaries keeps about two thirds of its neighbours. The broad set keeps its light weight: it
guards against general damage, which also shows in D.

A tree that does not build under the stated command scores 0, a candidate failure; a verifier fault (toolchain
missing, private inputs unreadable, the reference tree not building in record mode) leaves no reward file. The
held-fixed sets only ever multiply, so the unmodified base scores exactly 0: it fails every changed case by
construction.

`metrics.json`: per unit the pass fraction and case count of its changed cases and of its duals, per family the pass
fraction, h_d, h_b, G, D, the drivers that compiled and the build steps with their times, and each case's opaque id
with its verdict, by unit and kind (for post-run analysis; the file is the verifier's and the agent never sees it).
Every result this task reports gives D, h_d and h_b separately, not the reward alone.

**Why every unit counts the same and not every family.** The requester asked for a list of changes, and "how
much of the list works" is the plain measure. Family-equal weights would make one `gvar` fix worth as much as
eleven script fixes. The cost: F8 (metrics and API) carries about a third of D, and its units are the easiest.
That is why the expected profile below has F8 high, and why the failure mode sits in a gate rather than in D.

## 7. Stub filters

- **Nop = 0 by construction.** Every graded changed case is one the base fails, and held-fixed cases only gate.
- **Stub zoo** (must each score exactly 0.000): the unmodified base; the base with comment and
  whitespace edits; the base with behaviour-neutral refactors; a tree that does not build; a library whose
  `hb_shape()` returns an empty buffer; a library that crashes on the first call; the base with the four new
  functions declared as the notes give them and bodies that do nothing (noop-api; fix round 1, M4: each probe ends
  with a call that succeeds on 15.2.0, so a no-op fails every graded case of 48, 49 and 51); R_all (T3 with the single-commit graded
  units reverted): 0 on every unit it reverts, though not 0 overall, since units with several commits are not in it.
  A second no-op stub (fix round 2, QA R2-09) writes 0 through the out-parameters, as the notes' negative clauses
  describe; both must score 0.000.
- **Over-broad probes** (costed on the case set by QA pass R2-09, not run as trees): always insert a dotted circle;
  zero every glyph's extents; flag every glyph unsafe to break; apply `kerx` and `kern` whenever present. The gate
  prices over-breadth in aggregate: W loses 32% of its reward, while one note widened alone loses at most about 2%
  of its own credit (unit 36, every dual broken), plus whatever it breaks elsewhere. No probe scores above its
  unit's share of D, which is the test that matters; they do not "lose most of their credit", and a mean over 50
  units' duals cannot make them.
- **No path around the gate.** A wrapper cannot call a reference (none exists in the verifier); the candidate
  cannot read gold (section 4); it never sees the private fonts, so it cannot key outputs on them.

## 8. Determinism controls

- Integer outputs only; sets printed sorted. Two API probes (`hbmeta`, `hbapi48`) print floats rounded to three decimals (`%.3f`; fix round 2), so the
  case programs run with glibc's FMA and AVX2 code paths turned off (`GLIBC_TUNABLES=glibc.cpu.hwcaps=-AVX2,-FMA,-FMA4`,
  QA S1): libm then takes its SSE2 paths on every x86-64 machine, as under the emulation the outputs were recorded
  with.
- One pinned base image digest and one apt snapshot date for the gold host and the verifier, so both compile with
  the same gcc 13 build. Flags: the meson `release` buildtype, no `-march`, no `-ffast-math`.
- A fixed environment with `LC_ALL=C.UTF-8`; no `HB_*` variables (`HB_SHAPER_LIST` and `HB_OPTIONS` change
  behaviour), except `HB_FONT_FUNCS=ot` for unit 48's probe, which checks that the new constructor ignores it.
- The 3+1 recording (QA gate item 5): the expected outputs are recorded three times on the reference and once more
  on one CPU, in the same image and session; all four must be byte-identical. (The pipeline's base runs add
  `MALLOC_PERTURB_` repeats for the case classification.)
- One process per font batch, with process, file-size and address-space limits and a 120 s timeout, inside one
  1,800 s deadline for the copy, the build and every batch: a hang or crash costs only that batch's cases, a flood
  only its own batch (at most 16 MiB + 1 byte of output is read), and a tree that outlasts the deadline still gets a
  reward, with what had not run failed.

## 9. Expected scores

The Phase A estimates, kept as the record; the measured mutants and the operative prediction are in section 10 and
notes/PREREGISTRATION.md.

| Tree | Reward |
| --- | --- |
| Upstream 15.2.0 (oracle) | 1.000 |
| Base 14.3.0 (nop) | 0.000 |
| Upstream 15.1.0 (every window-C unit missing) | about 21/56 ≈ 0.38 (Phase A) |
| Mutant V, the verification-gap check (section 10) | 0.875 as built through the verifier (fix round 2); complete, 45/53 = 0.849 by construction |
| Mutant W, the over-broad port (a secondary bound, section 10) | 0.695 through the verifier (fix round 2; h_d 0.709) |
| Frontier agents | about 0.65 (0.53-0.76; notes/PREREGISTRATION.md, from QA pass 16; accepted as about 0.6 with no lever); on the campaign's track record expect about 0.70 (0.60-0.80) |
| Mid-tier agents | about 0.29 |

A healthy profile: no full solve; F8, F2 and the simpler F1 notes high; F4 (AAT and `kern`) and F5 (flags) low; the
dual gate below 0.95. Below 0.10 for mid-tier models the task risks reading as unfair or broken (difficulty note
§7), so the first trials must check that F8 and the P-rated F1 notes are reachable.

## 10. The failure mode, in one sentence

Decided by a three-judge panel on 2026-11-27 and revised by a second on 2026-11-28, which also set the tier rule
below (harbor-lh `ops/swe-marathon-v2/decisions/2026-11-27-harfbuzz-failure-sentence-DECISION.md` and
`2026-11-28-harfbuzz-tiers-difficulty-DECISION.md`):

> With no 15.x code or tests to check against, agents land most fixes whose note names the change, fewer where they
> must work the change out or diagnose a symptom the shipped fonts reproduce, and fewest where no shipped font shows
> the behaviour: a bug they must first reproduce on a font they build, or AAT `kerx` and `kern` tables they must
> assemble by hand.

**Tiers.** The 2026-11-28 panel's ordered rule, applied to all 53 units with per-unit evidence in
`scripts/pipeline/tiers.tsv` (frozen with notes/PREREGISTRATION.md): **C** if (i) the behaviour shows only on tables
no shipped font has and fontTools cannot write, or (ii) the note gives only a symptom, the cause is neither stated
nor pointed to by the note (judged on upstream's diff), and no shipped material shows the behaviour; otherwise **A** if
the note names the edit; otherwise **B**. The material axis rests on what the 14.3.0 test fonts contain (QA pass
R2-17's scan) and on what the agent image's fontTools 4.69.1 writes: `morx` and `mort` state tables, `trak`, `JSTF`,
`STAT` and `kern` format 0 with any coverage bits, but no `kerx`, and AAT `kern` formats 1-3 only as raw bytes
(confirmed in the agent image by `scripts/pipeline/fonttools_aat_check.py`; a `mort` table entered at a non-first
initial state, unit 25c's construct, does not even decompile). **A 22,
B 23, C 8** (fix round 3 moved 24 to B: its note states a precedence rule, as 14's does): tier C is the units whose
behaviour shows only on tables no shipped font has and fontTools cannot write (the `kerx` units 23, 25a and 25b; 25c,
a `mort` or AAT `kern` table entered at a non-first initial state), and the symptom-only units no shipped font shows
(10a, 26, 31 and 42). A note points to a cause when it names the mechanism that goes wrong, not only the condition that
triggers it (notes/PREREGISTRATION.md gives the reading unit by unit). Read strictly, "pointed to" would add 12 and
27 (|C| = 10); read leniently, 10a, 26, 31 and 42 would go to B (|C| = 4); both are frozen sensitivities in the
pre-registration. Predictions are QA pass 16's per-unit estimates (round 2).

| Unit | Note | Family | Note's release | Tier | Predicted (frontier, mid) | Why this tier |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Indic init after a letter or mark in the pre-context | F1 | 15.2.0 | A | 0.80, 0.35 | names the edit at one existing decision (word-start test for init); shown on shipped material; was B |
| 2 | USE: no space as the base of a dependent vowel | F1 | 15.2.0 | B | 0.65, 0.25 | states the behaviour; the change (a new USE category and machine rule) must be designed; upstream lines exclude 968 regenerated table and machine lines |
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
| 16 | out-of-range glyph ids | F2 | 14.6.0 | B | 0.40, 0.10 | symptom only and the cause (coverage-cache aliasing) is not pointed to, but shipped fonts show it, so not C(ii); was C [predicted 0.40: pass 16 0.40: cache aliasing has to be diagnosed] |
| 17 | GPOS marks and an earlier base | F3 | 15.2.0 | B | 0.55, 0.15 | symptom only, but shipped material shows it, so not C(ii); was C |
| 18 | fallback mark positioning uses the base x offset | F3 | 15.2.0 | A | 0.90, 0.60 | names the edit |
| 19 | COLR extents and marks with empty layers | F3 | 15.1.0 | B | 0.50, 0.15 | symptom only, but a shipped COLR font shows it, so not C(ii); was C [predicted 0.50: pass 16 0.50: paint-extents diagnosis] |
| 20 | cross-stream kern: reset value and axis scale | F4 | 15.2.0 | A | 0.85, 0.45 | names both edits; format 0 is fontTools-writable, so not C(i) |
| 21 | kern in vertical text when vkrn is requested | F4 | 15.2.0 | A | 0.65, 0.25 | names the edit; fontTools-writable, so not C(i); panel expected A; was C [predicted 0.65: pass 16 0.65: needs a vertical kern font of its own] |
| 22 | trak in vertical text | F4 | 15.2.0 | A | 0.90, 0.55 | names the edit (apply tracking in the advance direction); fontTools-writable |
| 23 | kerx with GPOS lacking a kerning feature | F4 | 15.2.0 | C | 0.60, 0.20 | C(i): kerx only, though the note names the edit |
| 24 | AAT: later feature request wins | F4 | 15.2.0 | B | 0.55, 0.20 | states the precedence rule, as 14 does; the merging must be designed; shipped and fontTools material (fix round 3; was A, and C before that) [predicted 0.55: pass 16 0.55: AAT request merging, morx fonts of its own] |
| 25a | kerx formats 1 and 2 | F4 | 15.1.0 | C | 0.58, 0.18 | C(i): kerx only |
| 25b | kerx format 4 mark positioning | F4 | 15.1.0 | C | 0.30, 0.05 | C(i): kerx only [predicted 0.30: pass 16 0.30: kerx format 4 attachment chains] |
| 25c | kern and mort with a non-first initial state | F4 | 15.1.0 | C | 0.50, 0.15 | C(i): such a table is on no shipped font and fontTools cannot write it (the `mort` does not decompile; AAT `kern` format 1 is raw bytes); the cause (negative-state arithmetic in StateTable) is not stated either |
| 26 | AAT insertion at the end of the text | F4 | 14.3.1 | C | 0.40, 0.10 | C(ii): symptom only; the cause (metadata applied to cur() at end of text) is not stated; no shipped font |
| 27 | unsafe-to-break with cross-stream kerning | F5 | 15.2.0 | B | 0.55, 0.15 | the note states what is missing (the flags), so not C(ii); fontTools-writable, so not C(i); was C |
| 29 | archaic trailing jamo flags | F5 | 15.2.0 | B | 0.62, 0.25 | states the behaviour and the mechanism, not the edit; panel expected B; was C |
| 31 | gvar intermediate tuples | F6 | 15.1.0 | C | 0.50, 0.10 | C(ii): symptom only; the cause (the shared-peak scalar cache) is not stated; no shipped font shows it |
| 33 | Unicode 18.0 data and scripts | F7 | 14.5.0 | A | 0.85, 0.40 | names the edit (regenerate, add three script values); panel expected A; was C |
| 34 | Indic shaping of the Unicode 18 additions | F7 | 15.1.0 | B | 0.60, 0.20 | symptom only (the block filter is not named), but shipped material shows it, so not C(ii); upstream changed only the generated table (179 lines; the block filter is 2 generator lines); was C |
| 35 | fonupa maps to UPPH | F7 | 14.5.1 | A | 0.90, 0.55 | names the edit; 0 hand-written lines because the 9-line edit is in the generated tag table, which the agent edits by hand (its sources are withheld) |
| 36 | saturating positions (the 2026-08-12 stack) | F8 | 14.4.0 | B | 0.70, 0.30 | names the arithmetic, but the sites (76 upstream commits) must be found; GPOS shows it, so not C(i) |
| 37 | overflow fixes in slant and emboldening | F8 | 14.5.1 | A | 0.78, 0.40 | names the edit; panel expected A; was B |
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

**The mutant V**, a consistency check (both panels), is 15.2.0 with every tier-C unit's commits reverted:
`scripts/pipeline/assemble_reverts.py` collects the eight units' commits into `patches-lib/ALLV`, the pipeline builds
it as `mut-V`, and `scripts/pipeline/make_mutant.sh` applies it to the reference tree for the verifier; a commit that
no longer reverts cleanly is left in and listed. V must land in 0.60-0.85 (the band never moves), lose D only on tier
C, and keep h_d and h_b at 0.99 or more. Its h_d and h_b hold by construction for any revert mutant (QA pass R2-17);
what V adds is that the combined reverts on 15.2.0 do not spill into other units. Complete, V would score
1 - 8/53 = 0.849; as built about 0.87, because 25a's a92e0996d and 90417543f and 25b's 436f067b2 do not revert on
15.2.0, where later commits rework the same lines. `gate_checks.py` names the tier-C units V keeps whole. In fix round
1, with 19 tier-C units, V scored 0.685; in fix round 2, through the verifier, 0.875 as built. **The band holds by
count:** complete, V is 1 - |C|/53 by construction, in band exactly when 8 <= |C| <= 21, so it certifies only that
|C| >= 8; with one tier-C unit fewer it would be out. Its one substantive test is that D is lost only on tier C.

Two companions are measured in the pipeline: **R_unbuilt**, the first panel's starting point (every F4 and F5 unit
taken out, `patches-lib/ALLRu`), and **W_literal**, W without the eight widenings QA pass 17 found not to be, or
arguably not to be, over-broad readings of their notes, or no-ops (11, 18, 25b, 31, 33, 36, 37, 44b;
`patches-lib/LITW`). The over-broad mutant W is kept as a **secondary bound**: it shows how much the gate takes from
a port that widens every condition, not how agents fail. Every result reports D, h_d and h_b separately. The
registered tests, and what would reopen the decisions, are in `notes/PREREGISTRATION.md`.

## 11. Effort

The report estimated 9-13 person-days. Phase A findings add work: the `kerx` and AAT `kern` assembler (fontTools
cannot write them), the Unicode data-version check and the derivation of the 16 example-dependent notes (in the
end, fix round 1 narrowed their cases instead of restating them, notes/RESTATEMENTS.md).
The single-step switch removes the multi-step packaging and the capped chain. Revised estimate: **11-16
person-days**, of which the spike is 2-3 days (SPIKE.md), the item inventory, fonts and case generators 5-7, the
verifier, drivers and packaging 2-3, and QA 2-3. All builds of R_k and mutants (about 60 trees of a few minutes
each) run in bounded containers of the pipeline image, never as host processes. Phase B runs them as native
arm64 containers in local Docker Desktop, with emulated amd64 samples only where the architecture matters.

## 12. Risks

| # | Risk | Effect | Mitigation | Status |
| --- | --- | --- | --- | --- |
| 1 | Heavy verifier after a capped session: the image fails to come up and the trial is lost | Ungraded trials, biased toward agents that stop early | Light image (no reference build inside); a capped oracle run before any model run | Open; platform evidence n = 1 |
| 2 | Attribution noise: unlisted behaviour commits in every window **(m)** | Cases graded on undocumented behaviour | R_k attribution drops anything no single listed item explains; QA lens 6 audits 50 random attributed cases | Open |
| 3 | Example-dependent notes (16 E items) are not pinned exactly | "Grader rejects valid work" | Restate each as a precise behaviour rule checked against the release on every case; drop it if the rule does not determine the output | Closed in fix round 1, by narrowing the cases rather than restating the notes. QA pass 04 found 25a undetermined (now narrowed by `beyond-note`), 6 and 29 weakly determined (now restated) and 37 determined for exact arithmetic only (restated to rule out the saturating reading); every other unit's graded cases follow from upstream's wording, the specification notes and the 14.3.0 code (notes/RESTATEMENTS.md); cases a note does not determine are labelled `x:` (13 `x:exclusion`, 16 `x:oor-covered`, 27 `x:before-pair`, 36 `x:16bit`, 39 `x:degenerate`) or `beyond-note` (25a) and never graded |
| 4 | Unicode data versions differ from upstream's (pre-release files, DerivedCoreProperties 17.0.0) **(m)** | Unfair Unicode 18 cases | Ship the exact files, or keep only code points where a build regenerated from the shipped files matches the release | Open, spike S7 |
| 5 | fontTools cannot write `kerx` or AAT `kern` state tables **(m)** | F4's `kerx` units (23, 25a, 25b, 27) unbuildable | Our own table assembler, validated by base-versus-target differences | Open, spike S4 |
| 6 | Offline specs may not be redistributable | Missing documentation | Our own digests of the needed sections | Open, licence check |
| 7 | Candidate build scripts or library code read the answers in the verifier | Exploit | Unprivileged `builder` user, root-only gold, compare after exit (section 4); protection probe | Design done |
| 8 | Upstream `CLAUDE.md` and `AGENTS.md` in the tree steer the agent or carry cue words | Awareness or conflicting instructions | Read after download; keep only if clean and compatible | Open |
| 9 | Mid-tier floor near 0.10 | Reads as unfair | Expected profile check on the first trials; tier A's named fixes (QA pass R2-16: mid-tier about 0.29) | Open |
| 10 | Decay: models trained past November 2026 (expected spring 2027) and HarfRust's public 15.2.0 port | Recall instead of work | Per-release tags; re-cut the window per model generation | Accepted |
| 11 | Frontier above about 0.6 (too easy for the owner's target) | Saturates within a model generation | Accepted at about 0.65 with no lever (owner-questions panel, 2026-11-28c); a median above 0.70 is reported to the owner, and a re-version after an accept needs his word (notes/PREREGISTRATION.md) | Open, measured by the first runs |
| 12 | "Each fix is small" perception | Reads as easy | Breadth times domain depth, no oracle in the room, porting into pre-rewrite code | Accepted |
| 13 | The spike's case yield cuts units, mostly hard ones (F4, F5 need our own fonts) | Smaller, easier scope | Section 13 says how each cut moves the estimate; synthetic fonts before cutting | Open |

## 13. Difficulty sizing (owner, 2026-11-27)

The owner asked that the single-session task be "difficult enough". Target: **frontier at most about 0.6**, with
no full solve.

**Superseded estimate (2026-11-27).** QA pass 16 re-estimated the frontier at about 0.64 (0.54-0.75) by tier
rather than family, and found the gate takes only about 5% from careful work. The operative prediction, with its
kill conditions, is notes/PREREGISTRATION.md; the failure sentence is section 10's. The estimate below is kept as the
Phase A record. The Phase A sizing kept four levers; they are **retired** (the owner-questions panel accepted about
0.65 with no lever, notes/PREREGISTRATION.md amendments 2 and 3), and the list below is the record:

1. **The dual gate at full strength.** h_d multiplies the reward directly (section 6): an agent that implements
   notes broadly loses the share of neighbouring cases it breaks, with no cap.
2. **The AAT and `kern` families stay in scope** (F4, 9 units; F5, 3 units), with cases on fonts we build, including
   `kerx` through our own writer. Agents must build such fonts to see these notes work at all.
3. **No hard but fair note is dropped.** An example-dependent note keeps upstream's wording; where it does not
   determine 15.2.0's output, its cases are narrowed, and only units 6, 29 and 37 needed a stated rule (fix round
   1). A note that names only a symptom stays a symptom: that is part of tier C (section 10). A unit is cut only when the sweep cannot produce 3 attributable cases for it, and then the report says so.
4. **Case breadth per unit.** Each unit's cases spread over several fonts, scripts, options and cluster levels. A fix
   that works only for the example in the note earns only part of its unit.

**The estimate, unit by unit.** Frontier pass rates per family are estimates for a 9.6 h session; the reasons are in
the inventory's ratings.

| Family | Units | Frontier pass (est.) | Mid-tier pass (est.) | Why |
| --- | --- | --- | --- | --- |
| F8 metrics and API | 19 | 0.70 | 0.40 | Small fixes and stated declarations; the saturation stack (76 commits) and exact rounding are the hard part |
| F1 script shapers | 12 | 0.50 | 0.25 | Khmer and Win-1256 are easy; USE word boundaries need the ragel machine; `stch` tiles and legacy Arabic are hard |
| F2 plan and normalisation | 5 | 0.50 | 0.25 | The 15-syllables-later bug needs a root cause |
| F3 positioning | 3 | 0.45 | 0.20 | Mark base search and `COLR` layers |
| F4 AAT and `kern` | 9 | 0.30 | 0.10 | Binary AAT tables, fonts the agent must assemble, state machines |
| F5 flags | 3 | 0.20 | 0.05 | Exact unsafe-to-break placement |
| F6 variations | 2 | 0.40 | 0.20 | `avar` and `gvar` edge cases need variable fonts of their own |
| F7 Unicode 18 and tags | 3 | 0.60 | 0.35 | Table regeneration is mechanical but long; `fonupa` is easy |

D (frontier) ≈ (19·0.70 + 12·0.50 + 5·0.50 + 3·0.45 + 9·0.30 + 3·0.20 + 2·0.40 + 3·0.60) / 56 ≈ **0.52**. Only
the units an agent changes can break their own duals; an agent that implements half the notes, a fifth of them too
broadly with one boundary in three crossed, keeps h_d ≈ 0.97. So G ≈ 0.90-0.97 and the frontier reward is **≈ 0.48,
range 0.36-0.60**. The mid-tier D is about 0.27; with G ≈ 0.88-0.97, the mid-tier reward is **≈ 0.12-0.30**, above
the 0.10 floor below which a task reads as broken.

**Where the estimate could go above 0.6, and the answer.** F8 is a third of D and the easiest family. If frontier
agents reach 0.9 on F8 and 0.7 on F1, D rises to about 0.62. The answers, in order:
- more duals on the boundaries a broad port crosses most (within the even per-boundary draw);
- widen each F8 unit's cases (more scales, fonts and edge values per unit, so half-right fixes earn half);
- add no new obligations: the scope is the notes.

**How a smaller scope moves the estimate.** Every unit cut for low yield moves D toward the mean of the units left.
Cuts fall mostly on hard, font-dependent units. Cutting five units at an expected pass of 0.30 raises frontier D by
about (0.52 − 0.30) × 5 / 51 ≈ +0.02. Losing all of F4 and F5 (12 units) would raise it by about +0.07, to ≈ 0.59
before the gate, which is the target's edge. So F4 and F5 are worth our own fonts, and the Phase B report states the
yield-driven cuts and their effect.
