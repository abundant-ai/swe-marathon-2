# KiCad rebuild

Author notes; not shipped.

A ProgramBench-style rebuild ([arXiv 2605.03546](https://arxiv.org/abs/2605.03546)) of KiCad
10.0.8's command-line tool, `kicad-cli`. KiCad (GPL-3.0) is the most widely used open-source
electronics design suite. The agent gets execute-only KiCad programs, KiCad's documentation,
its demo projects and its libraries. It writes an implementation of `kicad-cli` with the same
observable behaviour, graded by replaying recorded runs of the real one. There is one step: the
whole CLI.

In scope: every `sch`, `sym`, `pcb`, `fp` and `jobset run` command with all options. Out of
scope: 3D output (`pcb export step/stpz/brep/stl/ply/glb/vrml/u3d/xao/3dpdf`, `pcb render`),
`pcb import` (importers for other EDA tools' formats) and `sch export python-bom`. 3D output
depends on OpenCASCADE, which a clean-room rebuild can't reasonably replace; the importers would
need input files and format knowledge the agent does not have.

It is a sibling of [`openfoam-rebuild`](../openfoam-rebuild/README.md), which uses the same
lockdown, recording and replay method.

State (2026-11-28): ready, Oddish verdict accept (version 12). One model trial (Claude Code, Opus 5.5, 12 h, on version 6) scored 0.624, with no clean-room breach found; its submission scores 0.610 under the current grader. Test set rebuilt with ProgramBench's loop
(two coverage rounds; 54.2% of the KiCad code `kicad-cli` can reach), scored one recorded run
at a time, with stub-passable and duplicate runs removed: 23,208 recorded tests in 27 families (22,949 graded), dataset revision `eded262f` (plots in colour),
pinned. Version 12 (the version 8, 9 and 11 audit fixes): oracle 1.0, do-nothing 0.0, audit verdict accept. KiCad's own run-to-run
variation is absorbed in the comparison (DRC and ERC items KiCad picks among equivalent ones)
or by leaving out the outputs of 92 tests (11 project and command pairs). Single-step layout (`instruction.md`, `solution/`,
`tests/` at the root); upload bundles come from `scripts/package.sh`.

## Method

| Part | As built |
| --- | --- |
| Gold | KiCad 10.0.8 from the official image, pinned by digest (amd64, which Oddish runs natively); `environment/Dockerfile` locks it down in place. The programs are setgid `kicadgold`, mode 2711. KiCad's own libraries (`libkicommon`, `libkigal`, `libkiapi`, `libkicad_3dsg`), the `.kiface` plug-ins and the 3D plug-ins are readable by that group only. Removed: the scripting module (`pcbnew.py`, `_pcbnew.so`), the Python plugins, the `python_scripts_examples` demo, the image user's `sudo` membership, and the template projects (hidden inputs). |
| Inputs | `/app/demos` (the 17 demo projects left), `/app/libraries` (links to KiCad's symbol and footprint libraries), `/app/docs`: the nine KiCad 10.0 English manuals as PDF and text, plus the s-expression file-format reference (`scripts/docs/fetch_docs.sh`). Toolchain: GCC, CMake, Ninja, Python 3.13, Go, Rust, and poppler, librsvg and Ghostscript for looking at plots. |
| Cases | `scripts/harvest/cases.py`. Schematics: every `sch` command (9 defaults and 24 option variants) on the 31 projects with a schematic (demos, which the agent sees, and templates, which it does not); 14 kinds of scripted edit × 3 seeds, checked with ERC, netlists and BOMs, and plotted on the first seed when the edit changes the drawing; the 157 top-level schematics of KiCad's QA suite (`qa/data/eeschema`). Boards: every `pcb` command (16 defaults and 35 option variants covering DRC, Gerber, drill, position, IPC-2581, IPC-D-356, ODB++, stats, GenCAD, SVG/PDF/DXF/PS plots and upgrade) on the demo and template boards up to 5 MB; 17 kinds of board or design-rule edit × 3 seeds, checked with DRC, position, IPC-D-356, stats, and plotted (Gerber, drill, SVG, PDF) on the first seed; the 237 boards of KiCad's QA suite (`qa/data/pcbnew`, outside the importer data), many with custom rules, with the defaults and the DRC variants. Libraries: 60 symbol and 40 footprint libraries (five footprints each), both unedited (visible) and with one symbol or footprint edited (hidden), for `sym`/`fp export svg` and `upgrade`. Jobsets: the QA suite's `common.kicad_jobset` (DRC, Gerber, drill, position, schematic PDF and BOM, with zip archive outputs) and four edited copies, on every project with a board and a schematic. Broken files (empty, garbage, unbalanced) for schematics and boards, 36 usage errors and `--help` on 36 commands. |
| Tests | `scripts/harvest/record.py`, run inside the agent's image by an oracle-only Harbor task on Oddish (`scripts/harvest/make_probe.sh`). Each case is recorded once: the input folder before the run, the arguments, the files written, stdout, stderr and the exit code. A record gives the checks `exit`, `stdout`, `stderr`, `files` (nothing else written, changed or removed) and `file <path>` for each file written. Every record is then replayed twice with KiCad and once with a do-nothing program, using the verifier's own replay and comparison code. A check is kept if both KiCad replays pass it and the do-nothing program fails it. A record is dropped if KiCad crashed, if no check is kept, or if it is an edit whose output equals the unedited input's. On edited inputs, a `file` check is also dropped when that file equals the unedited input's, because it could be answered from a visible input. A second pass (`select_tests.py`) then drops tests a stub could pass (a successful run whose stdout, stderr and file contents are each the usual result of that command and options, seen for 3 or more projects; position files with only a header, for instance) and keeps at most 3 tests with the same expected result in a family (many truncated files all give "Failed to load schematic"). Help text is not tested: the agent can copy it from KiCad's `kicad-cli`. Coverage: `scripts/coverage/make_cov.sh` builds kicad-cli and the eeschema, pcbnew and CvPcb plug-ins (ERC needs CvPcb) with `--coverage` from the 10.0.8 source, with the same Debian 13 packages and options as the official image, replays every case on it and reports line coverage with gcovr; cases are then added for the code no case reaches. Inputs keep only what `kicad-cli` reads (schematics, boards, design rules, libraries, the project file, library tables, drawing sheets, jobsets). Edits are stored in the case list as splices of the original file. Stored files are gzip-compressed, and plots are stored only as their pages rendered at 100 dpi. `publish.py` uploads the tar of the dataset to `AdnanElAssadi/kicad-rebuild-tests`, and the verifier image extracts it. `visible_share.py` reports what storing the visible outputs would score. |
| Comparison | `tests/verifier/compare.py`. Both sides are normalised first: the run folder, `HOME`, `TMPDIR` and the random folders jobsets make under it or `/tmp`, dates and times (including ODB++'s), and KiCad's warning about another instance's lock file. Footprint files have their random ids masked, and boards their teardrop zones sorted with priority and id masked, since KiCad writes those differently on each run. Any UTF-8 file is compared as text: JSON (and Gerber job files) as a tree, everything else (reports, netlists, BOM and position CSV, Gerber and drill files, IPC-2581, IPC-D-356, GenCAD, DXF, upgraded design files) line by line, with numbers within one unit of their last printed digit. Zip archives (ODB++, jobset outputs) are compared member by member. SVG, PDF and PostScript are rendered at 100 dpi (`render.py`: rsvg-convert, pdftoppm, Ghostscript) and compared with KiCad's pages. They match if the page count and sizes are equal, at most 1% of drawn pixels have no match within one pixel, and no 2 mm square holds 6 or more differing pixels. A one-pixel shift passes; a missing label fails (41 of 41 erased 5 × 2 mm patches detected). Other binary files must be identical. Editor state (`*.kicad_prl`), lock files and `fp-info-cache` are ignored. |
| Verifier | `tests/`: a separate image from the same base and packages with KiCad's files removed, and the dataset at a pinned revision. `compile.sh` runs as UID 10001 without network (2 h limit). Each record is then replayed as that user in a new folder with a new `HOME` and `TMPDIR`, with up to 30 × KiCad's recorded time (at least 10 s). |
| Reference solution | `solution/solve.sh` runs as the agent user (`dev`), like any submission. That user cannot read KiCad's programs and libraries, so the solution brings its own copy: `kicad-bin.tar.xz` (kicad-cli, the `.kiface` plug-ins, KiCad's shared libraries and plug-in folder), packed from the same pinned image by `scripts/solution/make_runtime.sh` (an oracle-only Oddish run as root) and kept in `experiment/solution/`, not in Git. `scripts/package.sh` adds it to `solution/` in the upload bundle. KiCad's data is readable and is copied from the image. `compile.sh` writes a `bin/kicad-cli` wrapper that sets `LD_LIBRARY_PATH`, `KICAD_STOCK_DATA_HOME` and the `KICAD10_*_DIR` library paths. |

## Reward formula

```
reward = mean over families f of (recorded runs passed in f / recorded runs kept in f)
```

A recorded run is one test, as one test function is in ProgramBench. It passes only if every
check kept on it passes: exit code, stdout, stderr, the set of files written and each file's
content. The 27 families: `erc`, `netlist`, `bom`, `sch-svg`, `sch-pdf`, `sch-dxf`, `sch-ps`,
`sch-upgrade`, `sym-svg`, `sym-upgrade`, `drc`, `gerber`, `drill`, `pos`, `ipc2581`, `ipcd356`,
`odb`, `pcb-stats`, `gencad`, `pcb-svg`, `pcb-pdf`, `pcb-dxf`, `pcb-ps`, `pcb-upgrade`, `fp-svg`,
`fp-upgrade` and `jobset`. Usage errors count in the family of their command. Averaging over
families keeps the large ones (ERC, DRC, netlist, stats) from deciding the score alone. Also
reported: the share of checks passed, `resolved` (every run passes) and `almost` (reward ≥
0.95). Denominators are fixed per dataset revision. A failed build passes nothing. A grader
infrastructure failure writes no reward file.

Until 2026-11-26 each check counted on its own. That let a stub that prints each command's usual
message ("Plotted to 'out/board.pdf'. Done.") and writes empty files with the right names score
0.43 on the last harvest: the files-written check and the stdout check made up more than half
of most families' checks.

## Task design dimensions

| Dimension | Argument | Evidence so far | Open questions |
| --- | --- | --- | --- |
| Novelty | No benchmark task rebuilds an EDA tool, to our knowledge. ProgramBench's targets are mostly CLI utilities. In this repo, OpenFOAM covers a solver suite and Goose a compiler; this task covers design files, connectivity and geometry rules, and manufacturing formats. | Repository and open PRs inspected on 2026-11-24. | Deep SWE, Frontier SWE and Multi-Step SWE not yet compared (unverified). |
| Verifiability | Outputs are text, JSON or plots and stable once dates, paths and a few random ids are removed. | Spikes: 168 of 172 schematic-tool files and all 683 board-tool files and zip members identical after normalisation, PDFs by rendering (dev log). | DRC on some QA boards varies between runs; the stability filter drops those checks. |
| Realism | Hardware teams script `kicad-cli` in CI for ERC/DRC and fabrication outputs, and manufacturers consume its Gerber, drill and position files. A compatible implementation is a real need (headless CI, embedding, other languages). | | |
| Difficulty | KiCad's file formats, connectivity and net naming, the ERC and DRC rule sets (clearance, courtyard, silkscreen clipping, zones, custom rules), Gerber/drill/IPC/ODB++ writers and plots that match KiCad's stroke font and drawing order. 41 commands in scope with 2 to 28 options each. | `kicad-cli` command tree in `experiment/spike/tree.txt`. | Calibration from the first model trial. |
| Initial feasibility | Plausible: the file formats are documented s-expressions, the outputs are deterministic, and the agent can run the gold on any input. DRC geometry and zone filling are the hardest parts; partial credit comes per family. | | Whether a rebuild can match zone fills and plots closely enough. |

## Task quality ratings

From `harbor check` with `resources/task-implementation.toml` (sha256 `8bab3bf5…`), last run
on 2026-11-27 on the single-step layout with dataset revision `65a07bcc`, after the oracle runs
on the task itself (1.0 three times, do-nothing 0.0), at the implementation stage (no model
trial). Report in `review/check-result.json` (copied from `experiment/review/2026-11-27c/`), on version 6 (after the
audit-driven fixes); the earlier runs of the same day are in `experiment/review/2026-11-27/`
and `2026-11-27b/`, with the same outcomes and ratings. Scores and provenance are in `task.toml` under `[metadata.task_rating]`.

| Dimension | Score | Confidence | Evidence | Rationale | Gaps |
| --- | --- | --- | --- | --- | --- |
| Novelty | 3 | medium | Design table above; ProgramBench and `openfoam-rebuild` compared. | No benchmark task covers EDA: S-expression design files, ERC and DRC rules, fabrication formats (Gerber, drill, IPC-2581, IPC-D-356, ODB++) and plots. Same replay method as OpenFOAM, different domain and deliverables. | Deep SWE, Frontier SWE and Multi-Step SWE not compared. |
| Verifiability | 4 | high | `tests/verifier/`, `unstable_checks.json` (revision `65a07bcc`), Oddish oracle and do-nothing checks, `visible_share.py`. | 23,195 recorded runs, each passing only if every check passes; pinned dataset; plot tolerances calibrated. Reference solution's misses were KiCad varying between runs (net-level DRC items, now compared by net; 13 records excluded); do-nothing 0.0; stored visible outputs 0.14; usual-output stub 0.001. | KiCad is not fully deterministic, so a few more runs may vary between replays (rating made before the DRC comparison change). |
| Realism | 3 | medium | `instruction.md`, design table. | Teams script `kicad-cli` in CI for ERC/DRC gating and fabrication outputs; the clean-room constraints (execute-only gold, docs, demos, no network) match a real rebuild. | No cited user demand for a compatible reimplementation. |
| Difficulty | 3 | medium | `cases.py` (41 commands, 294 of 308 options), 27 families, hidden QA inputs, coverage 54.2% of in-scope KiCad code. | Parsing, connectivity and net naming, ERC and DRC rules, every fabrication writer, and plots that need KiCad's stroke font and drawing order, all in 12 hours. One Opus 5.5 trial scored 0.624 (families from 0.04 for `fp export svg` to 1.0 for symbol and footprint upgrades), leaving headroom. | One trial; no second model. |
| Initial feasibility | 3 | medium | Method section, determinism spike, documented formats. | Documented formats, deterministic outputs after normalisation, and the gold runnable on any input give a plausible path. | No from-scratch baseline; DRC and zone fills are the least certain. |

Harbor's ratings are adopted unchanged. Harbor labelled verifiability "trial-backed" on the
oracle runs; the reference solution copies KiCad, so it shows the verifier works but not that a
rebuild is feasible, and the stage is recorded as implementation.

Readiness findings: 16 pass, `llm_judge_contract` and `multi_turn_bonus` not applicable, one
fail. `ultra_long_horizon` fails because the task is one 12-hour step, short of the five-day
target; that is the chosen design (one step, full spec, fixed 12 hours), not something to fix
here. Harbor also noted that the `task.toml` description still said "schematic and symbol"
tools and that the hackability section quoted old visible-share figures; both are fixed after the
review.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW (storing visible outputs, 0.14). The attack surface is the same as `openfoam-rebuild`'s:
reproduction from memory, reading or tracing the gold, a wrapper around the gold, network, a
do-nothing program, and reading expected outputs. Measured so far:
- Reading or tracing the gold: the lockdown passes 21 of 21 checks as the agent user (dev log,
  2026-11-24).
- Do-nothing program: scores 0.0 by construction (every kept check fails it).
- Storing KiCad's outputs for every input the agent can see, and nothing else
  (`visible_share.py`): 0.14 on revision `65a07bcc`, the share of tests whose inputs the agent
  has. The stock symbol and footprint libraries are in `/app/libraries`, so those families are
  highest (34–40%); edited copies are hidden inputs. Help text is not tested.
- A stub that gives each command's most common result (seen in 3 or more projects): 0.001. The
  selection pass removed the runs such a stub passed.
- Expected outputs are only in the verifier image, which the agent never sees.

Specific to KiCad:
- the scripting module exposes KiCad's internals as a callable API, so it is left out of the image;
- the Python plugins are KiCad source, so they are left out too.

## Development log

### 2026-11-24

- Chose KiCad from a survey of about 75 industrial candidates (shortlist page published to the
  author). It was picked because it is compiled C++, so the OpenFOAM lockdown applies. It has a
  large CLI surface (`kicad-cli`) and real GUI editors for a CUA stage, and nothing in the repo
  covers electronics design.
- Spike on the official image `kicad/kicad:10.0` (amd64 only; run under emulation on an ARM Mac).
  It reports version 10.0.8 on Debian 13. Scripts and output in `experiment/spike/`.
  - Command tree: 42 leaf commands (10 `sch`, 27 `pcb`, 2 `sym`, 2 `fp`, 1 `jobset`, plus
    `version`), with 2 to 28 options each.
  - Demos: 18 folders; 15 have a board and 14 have schematics. `python_scripts_examples`,
    `simulation` and `sonde` have neither.
  - Determinism: on `pic_programmer`, `ecc83`, `complex_hierarchy` and `video`, ran ERC, DRC,
    netlist (KiCad and SPICE), BOM, schematic SVG/PDF, Gerber, drill, position, IPC-2581,
    IPC-D-356, GenCAD, stats, board SVG and STEP, three times a minute apart. Raw files differ
    only in dates and the absolute project path (netlist `source`, Gerber `CreationDate`, drill,
    stats, IPC-2581, SVG titles, Gerber job file). After replacing dates and the run folder,
    168 of 172 files are identical. The 4 that differ are the schematic PDFs (compressed streams).
  - ERC and DRC JSON reports carry `date`, `kicad_version`, `source` and item UUIDs. The UUIDs
    come from the project files, so they are stable. The reports list 6 to 47 items per demo, so
    they exercise the rule set.
  - KiCad writes a fontconfig cache under `HOME`. It needs a writable `HOME` and nothing more.
  - The image includes `pcbnew.py`/`_pcbnew.so` (the scripting API), Python BOM plugins,
    ngspice and OpenCASCADE 7.8. These are the parts to leave out or declare out of scope.
- Drafted the step 1 instruction in the form of the revised OpenFOAM instruction.
- Pilot harvest for step 1 (`experiment/pilot/`): 792 `sch`/`sym` cases on the official image, run
  three times a minute apart in different folders. The inputs were 34 projects (18 demos and 16
  templates), with 12 kinds of scripted edit to demo schematics, 15 symbol libraries, error
  cases and `--help`.
  - Stability: no case differed across the three runs after normalisation. That covers PDFs too,
    once their Flate streams are inflated and `/ID` is dropped, which settles the PDF comparison.
  - Kept: 639 of 792. Nothing was matched by a do-nothing program. The 153 dropped cases were
    edits that left the output unchanged.
  - Effect of each edit on ERC, netlist and BOM output: deleting a wire, symbol or no-connect, a
    duplicate reference, moving a symbol and truncating a file change output in most cases.
    Deleting a junction changed nothing in 10 of 10 cases, so that edit is dropped. Most edits
    leave the BOM unchanged, so BOM cases need edits to fields.
  - Scope findings: KiCad 10 no longer plots HPGL (`sch export hpgl` only prints that message).
    Some BOM option combinations crash the gold (`bad any_cast`, exit 255), so runs where the gold
    crashes are filtered out. Every command also writes `<project>.kicad_prl` (editor state),
    which should be ignored. Usage errors print the help text to stdout with exit 1.
  - Sizes: graphical outputs are large (median SVG 0.9 MB, PS 0.9 MB, DXF 2.9 MB). Matching them
    means reproducing KiCad's stroke font and drawing order exactly.
  - Speed: median 0.8 s per run under emulation, 15 s at most. About 95 s per pass with 10
    workers, so a harvest of a few thousand cases is practical on a laptop.
- Scaled harvest on Oddish (`experiment/oddish-probe/`, experiment `957c3554`). A throwaway Harbor
  task run once with the oracle agent on 16 x86 CPUs. The gold is the official image pinned by
  digest with the lockdown applied, so no source build is needed: Oddish runs amd64 natively.
  - Lockdown, checked as the agent user: 21 of 21 checks pass. `kicad-cli`, the `.kiface`
    plug-ins and `libkicommon`/`libkigal`/`libkiapi` cannot be read or copied. A running
    `kicad-cli` exposes no `/proc` memory, map or executable, and nothing can attach to it.
    `import pcbnew` fails and `sudo` is gone. The locked gold still runs ERC.
  - Harvest: 8,878 cases (7,812 edited schematics on all 34 projects, 612 option variants, 306
    default commands, 120 symbol-library cases, 28 error and help cases), three passes of about
    330 s each.
  - Kept 5,303. Dropped: 3,496 edits that left the output unchanged, 45 unstable cases and 34
    gold crashes (`bad any_cast`). Of the unstable cases, 35 come only from a "Invalid lock file
    /tmp/org.kicad.kicad/..." warning on stderr, caused by parallel runs sharing `/tmp`. The
    verifier should give each run its own `/tmp` or strip that line. The other 10 are real
    run-to-run differences in ERC reports and netlists of broken projects (a truncated sheet,
    duplicate references). The stability filter removes them.
  - Edits that never change ERC: `add_field`, `datasheet`, `in_bom`, `dnp`. Edits that never
    change the default BOM: `add_field`, `datasheet`, `move_symbol`, wire and label edits.
    BOM cases on field edits need `--fields` that name the edited field.

### 2026-11-25

- Rewrote the step 1 instruction in the form of the OpenFOAM instruction: goal, context
  (including the 12-hour timer), scope, clean-room rules, deliverable.
- Built step 1: `environment/Dockerfile`, `task.toml`, `steps/01-schematic-tools/{solution,tests}`,
  `scripts/harvest/{cases,record,publish}.py`, `scripts/harvest/make_probe.sh` and
  `scripts/docs/fetch_docs.sh`. The verifier follows `openfoam-rebuild`'s structure: build check,
  recorded-run check, and a runner that aggregates the reward.
- A relocated copy of KiCad runs once `KICAD_STOCK_DATA_HOME` points at its data. Without it,
  `kicad-cli` still runs but prints a missing-schema error. That makes the reference solution
  possible in a verifier image without KiCad.
- Local test (`experiment/verifier-local/`, amd64 under emulation): a 415-case harvest of
  `ecc83`, `cm5_minima`, the `Arduino_Nano` template, two symbol libraries and the usage cases
  kept 300 records and 948 checks, with none unstable. In the verifier image the reference
  solution scored 1.0 and a `compile.sh` that builds a do-nothing `kicad-cli` scored 0.0.
- Plot comparison sensitivity, on `ecc83`'s SVG: KiCad's own option variants differ by 71%
  (`-b -e`) and 7.4% (PDF `-b`). A one-pixel shift gives no difference. With the share rule
  alone, a missing label (0.06–0.3% of drawn pixels) would have passed, so the 2 mm local rule
  was added. It catches 41 of 41 erased patches. A blur of the whole drawing fails, which is
  intended: line widths are part of the output.
- Full harvest on Oddish (experiment `92b8f3e9`): 9,427 cases, 5,987 records kept. The 4.3 GB
  archive was dropped silently from the trial's artifacts (a 1.8 GB file came through), so the
  probe now splits its output into 900 MB parts. Published as revision `fb17f61c` (superseded).
- `visible_share.py` on that dataset: storing the visible outputs would score 0.39. SVG, PS and
  DXF checks were 68–74% on visible demos, because plots ran only on unedited projects. Fixes:
  KiCad's QA schematics as hidden inputs, plots of drawing-changing edits, and dropping files of
  edited projects that equal the unedited project's. The re-run (12,776 cases, 9,312 records)
  brought the plot families to 11–28% visible and the estimate to about 0.20.
- Size: 4.5 GB, of which 2.5 GB were plot files and 0.22 GB boards and 3D models copied with the
  project folders. Changed the format: stored files gzip-compressed, plots kept only as rendered
  pages, inputs limited to what schematic commands read. A 479-case local harvest shrank from
  155 MB (300 records) to 15 MB (363 records), and the reference solution still scores 1.0 and a
  do-nothing program 0.0.
- Final dataset (Oddish experiment `56c78736`): 12,776 cases, 9,292 records, 27,194 checks; one
  393 MB tar. `visible_share.py`: 0.199. Published as `AdnanElAssadi/kicad-rebuild-tests`
  revision `4066200c` and pinned in `tests/Dockerfile`.
- First Oddish trials of the task (experiment `1cf78c91`): `nop` 0.0; `oracle` 0.0, because the
  oracle runs as `dev` and cannot read KiCad (`cp: cannot open '/usr/bin/kicad-cli'`). That is the
  lockdown working. With the agent user set to root in a separate copy (experiment `091ff85e`),
  the oracle scored 0.994 (26,680 of 27,194). All 514 failures were ERC checks. The copied
  KiCad's default library tables still pointed at `/usr/share/kicad/footprints` and `symbols`,
  which the verifier image does not have, so it reported missing libraries (for example 180
  violations instead of 19). The wrapper now sets `KICAD10_SYMBOL_DIR`, `KICAD10_FOOTPRINT_DIR`
  and the other library paths. Re-run (experiment `16568ea6`): 0.99991, with 27,186 of 27,194
  checks passing. The 8 left are ERC checks on 7 QA schematics where KiCad reports a different
  one of several equivalent items (`#PWR02` vs `#PWR010`, which of two labels) in the verifier
  image than when recording. They were stable over the three recording runs. They are listed in
  `tests/unstable_checks.json`, which the verifier skips, as OpenFOAM does, so the reference
  solution passes every remaining check (27,186 of 27,186). The local verifier still scores the
  reference solution at 1.0 with the list in place.
- `harbor check` (Claude Code, `claude-sonnet-4-6`, rubric `task-implementation.toml` sha256
  `8bab3bf5…`) on a copy of the task without `experiment/`. Its file digest `d0678af4…` (SHA-256
  over the sorted per-file hashes) matches the working tree at rating time. All 19 criteria were
  returned and pass Harbor's validator. Harbor's own final step failed to copy the verifier
  directory out of the container (`DownloadVerifierDirError`), so the result file was validated
  separately with Harbor's `validate.py`. Ratings in "Task quality ratings".
- Step 2 spike (`experiment/spike2/`): every in-scope `pcb` and `fp` command on ecc83,
  complex_hierarchy and stickhub, three runs a minute apart in the official image, compared with
  step 1's normalisation (`cmp.py`). 683 files and zip members. Identical or identical after
  normalisation: DRC (JSON and report), all Gerbers, Excellon and Gerber drill files, position
  files, IPC-2581, IPC-D-356, ODB++ (except one date), stats, GenCAD, and the SVG, DXF and PS
  plots. The PDFs and drill maps differ in bytes but render identically. Three differences left:
  ODB++ `misc/info` has `CREATION_DATE=YYYYMMDD.HHMMSS`, a date format the normaliser lacks;
  `fp upgrade` writes new random UUIDs into every footprint; and `pcb upgrade` on
  complex_hierarchy writes its teardrop zones in a different order with different priorities on
  each run, while ecc83 and stickhub are identical. Each command takes 0.5 to 1.8 s under amd64
  emulation, but IPC-2581 export of the Jetson board ran over 58 minutes (2.4 GB) and was stopped,
  so very large boards need a per-command time limit in the harvest.
- Widened the task to the whole CLI in one step, on the author's direction (tests covering as
  much of the implementation as possible, in the style of ProgramBench, instead of three
  steps). The step is renamed `01-rebuild-kicad-cli`; the editor (GUI) step is dropped. The
  instruction now covers `sch`, `sym`, `pcb`, `fp` and `jobset run`, without 3D output, `pcb
  import` and `sch export python-bom`.
- `cases.py` now also generates board cases, library edits, jobsets and board usage errors:
  24,775 cases, 22,767 of them hidden. Writing the case list first took over 8 GB (it stored
  each edited board in full) and filled the disk; edits are now splices of the original file
  and the list is 12.6 MB.
- Found that the 0.199 memorisation figure was understated (see the hackability assessment).
- Verifier: any UTF-8 file is compared as text (no extension list), zip archives member by
  member with plots in them rendered, and three new normalisations from the spike (ODB++ dates,
  footprint ids, teardrop zones). Jobsets run each job in a random folder under `/tmp` (not
  `TMPDIR`) and print its path, so `<TMP>/<UUID>` is masked too. `fp export svg -o out/svg`
  fails when the folder is missing unless the path ends in `/`, yet exits 0; the cases use
  `out/svg/`, plus one case of the failing form.
- Local smoke harvest (`experiment/smoke2/`): 575 cases on ecc83, two QA boards, two symbol and
  two footprint libraries, all 27 families present, 432 records and 1,512 checks kept, in under
  3 minutes with 8 workers under emulation. Unstable: DRC on the QA board
  `component_classes_drc` (5 records), which the stability filter drops.
- Local verifier on that smoke dataset (`experiment/verifier-local/`, KiCad removed): the
  reference solution scored 1.0 (1,512 of 1,512 checks, 27 families) and the do-nothing
  submission 0.0. `tests/unstable_checks.json` is reset until the Oddish oracle check of the new
  dataset, since record ids change with each harvest.
- Full harvest of the whole CLI on Oddish (experiment `crisp-signal-wewr`, trial
  `swe-m2_software-engineering_kicad-harvest-20443532-21`, about 3 hours on 16 CPUs): 27,484
  cases, 20,771 records and 68,994 checks kept, one 895 MB tar. Dropped: 6,705 edits that changed
  nothing, 6 timeouts, 2 gold crashes. `visible_share.py`, now with libraries counted correctly:
  0.229, of which the four library families (63–75% visible) and `usage` (100%) are most.
  Not published: 1,125 records had unstable checks, 902 of them DRC reports. Three DRC runs of
  the `microwave` demo show why: the checks run in parallel, so violations, and the two items of
  each, come out in a different order each time; sorted, the reports are identical. `pcb
  upgrade` (83 records) writes new random ids for fields it adds, like `fp upgrade`. Fixes: DRC
  and ERC reports (JSON and text, found by content, so also inside jobset archives) are compared
  with violations and their items sorted; ids are masked in upgraded boards and schematics too;
  each sampled symbol and footprint gets three edits instead of one, and the unedited footprint
  library is upgraded once per library. Smoke test (307 cases on `microwave`, two QA boards,
  three symbol and three footprint libraries): no unstable check, library families 33–42%
  visible.

### 2026-11-26

- Scoring changed to one recorded run at a time: a run passes only if every check passes. Under
  per-check scoring, a stub that printed each command's usual output scored 0.43; it now scores
  about 0. The `usage` family is gone (usage errors count in their command's family), and help
  text is no longer tested.
- `select_tests.py` (second selection pass): on the previous harvest it dropped 423
  stub-passable runs and 366 duplicate results, keeping 20,680.
- Date normaliser: dates such as `Wed Nov 25 <TIME> 2026` in `pcb stats` are now masked
  before the day and time patterns, which left part of the date in place before.
- Coverage loop (`scripts/coverage/make_cov.sh`, gcovr 7.2 on a `--coverage` build of 10.0.8,
  replaying every case). Scope: files `kicad-cli` can reach, excluding dialogs, editors, tools,
  3D, other tools' and legacy importers, and GUI-only helpers.
  - Round 0: 52.8% in scope (19% of all of KiCad). ERC failed on the instrumented build because
    the CvPcb plug-in was not built; the CLI's ERC asks for it. The largest CLI-reachable gaps
    were ERC, text variables and expressions, drawing sheets with bitmaps, schematic arcs,
    circles and Béziers, single-layer `pcb export gerber`, and many options.
  - Cases added: options now cover 294 of 308 (the 13 HPGL options were removed from 10.0's
    plotter; `bom --sort-asc false` crashes KiCad), variants, jobset `--output` and
    `--stop-on-error`, expression and graphics edits, and a drawing sheet with bitmaps.
  - Round 1: 33,027 cases, 54.2% in scope (+1.4 points). 300 sampled cases gave the same exit
    code and output on the instrumented and installed builds. The loop stopped there.
- The instruction now names the input formats: KiCad's s-expression files of any version.
  Legacy `.sch`, `.lib`, `.brd` and `.mod` files and other tools' formats, which `kicad-cli`
  also loads, are out of scope; no test uses them.
- Final harvest on Oddish (task `swe-m2_software-engineering_kicad-harvest-20443532`, version
  7, trial `-27`; the first attempt was lost after about 2 h 20 min with no error and retried):
  33,027 cases, 23,195 tests kept across 27 families. Dropped: 8,868 edits that changed nothing,
  502 stub-passable runs, 454 duplicate results, 6 timeouts, 2 KiCad crashes; 7,856 file checks
  answerable from the unedited input; 649 records had an unstable check (DRC and ERC mostly),
  which is dropped. Published as `65a07bcc79caf6ba001f6e6b9f266514a2c4fd7e` (two parts, 1.3 GB).
  - Storing KiCad's output for every visible input scores 0.14 (the share of tests whose input
    the agent has; the symbol and footprint libraries are highest at 34–40%).
  - A stub that gives, for each command and option set, the most common value of each check
    seen in 3 or more projects scores 0.001. Without the 3-project rule it scored 0.105, all
    from upgrade tests whose file names identify the project, which a stub cannot use for
    hidden inputs. No upgraded file equals its input, so returning the input unchanged passes
    no upgrade test.
- Oddish checks of revision `65a07bcc`: do-nothing 0.0 (`swe-m2_software-engineering_kicad-rebuild-9c8143d0-5`);
  reference solution 0.9988 (`…-oracle-check-f8e082fb-11`). The 56 checks it failed, in 53
  records, are KiCad varying between runs: 47 DRC checks where KiCad reports a different item
  (pad, track or via) for an unconnected net, and IPC-2581, ODB++ and ERC outputs in a
  different order. They passed three times when recording.
- A second oracle check with those 56 excluded scored 0.9998: 16 other checks failed, 15 of
  them DRC in records that had passed the first time, with no overlap. Excluding records one by
  one would not converge. For a net-level DRC violation (unconnected items, skew out of range),
  KiCad reports whichever of the net's pads, tracks or vias its parallel search reaches first.
  The verifier now compares those violations' items by net only (`normalise.NET_VIOLATIONS`,
  JSON and text reports); counts, nets, severities and descriptions still count, and other
  violation types are compared in full. `unstable_checks.json` now lists only 13 records
  (IPC-2581, ODB++ and ERC) that failed in either run.
- Third oracle check with that change: 0.99993, 23,189 of 23,195 runs. The 6 failures are each
  in a new record and a different output (a DRC creepage rule, track items of other DRC
  violations, one ERC marker position). They are added to `unstable_checks.json` (19 records).
  This is KiCad's remaining run-to-run variation: each oracle run finds a few new ones, about
  0.03% of runs, so the reference solution's expected score is about 0.9999, not exactly 1.

### 2026-11-27

- `harbor check` (rubric sha256 `8bab3bf5…`) on the working tree with revision `65a07bcc`:
  16 pass, 2 not applicable, `ultra_long_horizon` fails (one 12-hour step, by design). Ratings
  adopted: novelty 3, verifiability 4, realism 3, difficulty 3, initial feasibility 3. After the
  review, the `task.toml` description and the hackability figures were brought up to date.
- Oracle made exact rather than near 1 (a reviewer asked that the task be Oddish clean: oracle
  1.0, do-nothing 0.0, both on the task itself). The three oracle runs above show every
  remaining variation is tied to an input or a violation type, so it is removed at that level:
  - `normalise.NET_VIOLATIONS` now also covers DRC `creepage` (the closest segment and the
    actual distance vary; the distance is not compared) and ERC `power_pin_not_driven` (any of
    several identical power symbols).
  - `unstable_checks.json` lists, for 9 project and command pairs, every test's output checks
    (exit code and the files written still count): IPC-2581 and ODB++ for `template/Arduino_Nano`
    and `qa-pcb/issue7004`, whose identical holes are written in a random order, and ERC for 5
    QA schematics where ERC picks one of several equivalent labels or power symbols. 24 of
    23,195 tests.
- Layout: no `steps/` folder (a reviewer asked for this). `instruction.md`, `solution/` and
  `tests/` are at the task root, and `task.toml` has no `[[steps]]`.
- The reference solution now runs as the agent user, so the oracle runs on the task itself and
  the `…-oracle-check` copy with a root agent is retired. It brings KiCad's binaries as
  `kicad-bin.tar.xz` (47 MB, sha256 `f463afdd…`), packed from the pinned image by
  `scripts/solution/make_runtime.sh` (Oddish `swe-m2_software-engineering_kicad-runtime-c43c0208-0`)
  and kept out of Git; `scripts/package.sh` builds the upload bundle (task.toml, instruction,
  environment, tests, solution with the archive; no README, `scripts/` or `experiment/`).
- Oracle on the task itself (version 3, three runs as `dev`): 1.0, 0.99999, 0.99999; do-nothing
  0.0. The two misses were the same test: the QA board `soldermask_bridge_all_tracks`, where a
  solder mask opening bridges several items and KiCad names any one of them (pad 1 on net `a`
  or pad 2 on net `b`). `normalise.BRIDGE_VIOLATIONS`: for `solder_mask_bridge` the mask shape
  and the number of items are compared, not which bridged item is named.
- Version 4 on Oddish (`swe-m2_software-engineering_kicad-rebuild-9c8143d0`, trials `-14`, `-15`,
  `-16`): the reference solution, as `dev`, scored 1.0 in all three runs; do-nothing (`-18`) 0.0.
- `harbor check` re-run on the single-step layout after the clean oracle runs
  (`experiment/review/2026-11-27b/`): same outcomes (16 pass, 2 not applicable,
  `ultra_long_horizon` fails by design) and the same ratings.
- Checked against the 12 findings of Oddish's pre-trial audit of `openfoam-rebuild` (same
  verifier design). Fixed here:
  - Short integers (1–4 digits: counts, pin and line numbers) must now match exactly; before,
    any number could differ by one unit of its last digit, so "Found 28 violations" passed for
    27. Integers of 5 or more digits (fixed-point Gerber and drill coordinates) and decimals keep
    one unit of the expected number's last digit; a more precise candidate is not penalised, and
    non-finite values fail.
  - `test_build` kills every process of the build user after `compile.sh`, so nothing it starts
    (a `setsid` daemon) survives into the replays.
  - The instruction now states the build environment as the verifier runs it (KiCad removed,
    unprivileged user, new `HOME`/`TMPDIR`, `bin/` deleted first), the real time limit per run
    (30 × KiCad's time, at least 10 s), and that structure and `PROGRESS.md` are not graded; the
    unchecked "highly modular" requirement is dropped.
  Already handled: per-run scoring (a stub scores 0.001, the audit's no-op `exit 0` finding);
  JSON numbers compared exactly; no source-copy detection is needed because the image holds no
  KiCad source (binaries execute-only, the Python module and plugins removed, no network), and
  the reference solution copies binaries from its own archive, not from the agent's image.
- Version 5 (after the exact-integer rule): the reference solution scored 0.99999 three times,
  the same test each time: `pcb drc` on the `tiny_tapeout` demo board prints "Found 1164
  violations" where the recording has 1163. KiCad's DRC count on this board varies by one from
  run to run, which the old one-unit tolerance hid (many of its report checks were already
  dropped as unstable when recording). DRC on `demo/tiny_tapeout` joins the project-level
  exclusions (its runs keep exit, stderr and files written).
- Version 6 on Oddish (`swe-m2_software-engineering_kicad-rebuild-9c8143d0`, trials `-26`, `-27`,
  `-28`): the reference solution scored 1.0 in all three runs; do-nothing (`-30`) 0.0.
- `harbor check` on version 6 (`experiment/review/2026-11-27c/`): 16 pass, 2 not applicable,
  `ultra_long_horizon` fails by design; ratings unchanged (3, 4, 3, 3, 3).
- Moved to `tasks/static/app_clone/kicad-rebuild/`, next to `openfoam-rebuild`, following
  main's static-task layout (commit `955e3e38`).
- Copy check, as in `openfoam-rebuild` (ProgramBench's idea, from Eric's version 14 of that
  task): before `compile.sh`, `tests/verifier/source.py` deletes compiled files from the
  submission (ELF, `ar` archives, LLVM bitcode, wasm) and fails the build if any C/C++ file has
  the same tokens, without comments and spacing, as a KiCad 10.0.8 file of 256 tokens or more.
  `upstream.sha256` holds 3,468 fingerprints from the release tarball without `thirdparty/`
  (`scripts/upstream_fingerprints.py`, tarball sha256 `0723fedd…`). It also rejects links that
  leave the submission and a `bin/kicad-cli` that resolves outside it. Tested locally: a
  verbatim copy and a reformatted copy without comments are rejected, a prebuilt ELF is
  deleted; a copy with a renamed identifier is not caught (whole-file check, like OpenFOAM's).
  The reference solution needs no exemption key: it has no C/C++ source, and its binaries stay
  in `kicad-bin.tar.xz`, which its `compile.sh` unpacks. The instruction says copies fail the
  build and compiled files are deleted. The model trial (`-31`) started on version 6, before
  this check.
- Version 7 (with the copy check): reference solution 1.0 in three runs (`-33`, `-34`, `-35`),
  do-nothing 0.0 (`-37`).
- Model trial `swe-m2_software-engineering_kicad-rebuild-9c8143d0-31` (Claude Code, Opus 5.5,
  version 6, $1,972; pulled to `experiment/oddish-trials/model31/`): agent stopped after
  11 h 15 min, reward **0.624**, 14,620 of 23,195 tests passed. A pure-Python 3 program of
  about 65,000 lines (`src/kicli/`), built by byte-compiling; the agent ran a lead and 22
  subagents by area (plot and font, board plots, DRC, ERC, upgrades, jobsets). Tests on inputs
  the agent saw pass 0.574, hidden ones 0.637, so the score is not memorised output. By family:
  fp-svg 0.04, sch-dxf 0.19, gencad 0.27, pcb-stats 0.28, jobset 0.30, pcb-dxf 0.34, odb 0.39,
  sch-pdf 0.44, ipc2581 0.49, pcb-upgrade 0.52, drc 0.55, gerber 0.60, sch-ps 0.66, sch-svg
  0.68, sym-svg 0.69, netlist 0.70, erc 0.78, pcb-svg 0.81, ipcd356 0.84, pcb-pdf 0.85, pcb-ps
  0.86, bom 0.86, sch-upgrade 0.88, pos 0.89, drill 0.95, sym-upgrade 1.00, fp-upgrade 1.00.
  Failed checks are mostly file contents (10,609), then stdout (2,498).
  - Clean-room review: the copy check (`prepare_source`) passes on the submission; the full
    trajectory (12 session files, 17,043 tool calls) has no disassembler, tracer, reads of
    KiCad's binaries or libraries, downloads or package installs (`strings` and `xxd` were run
    only on output files). The program does not call `kicad-cli` (`fc-list`/`fc-match` only)
    or read its saved reference outputs (`ref/`). The stroke font table
    (`font/newstroke.dat.gz`, 41,073 glyphs) was read back from the Type 3 fonts in PDFs that
    `kicad-cli` plotted, which is use of the normal interface.
- QA: the Oddish audit (antigravity) never ran on versions 1–7; each was cancelled with the
  throwaway tasks' QA, and a member API key cannot re-queue it (`backfill-analysis` → 403).
  The verdict on version 7 failed for lack of an agent trial on that version.
- Version 8: the instruction now says `/app/docs`, `/app/demos` and `/app/libraries` are not
  present at run time. The trial's DRC library check read footprints from `/app/libraries`,
  which the grading image lacks. The `harbor check` report moved to `review/check-result.json`.
  Queued on version 8: describe `-40`, oracle `-41`, audit `-42` (left to run), nop `-43`.
- Version 8 audit (`-42`, $7.80): verdict reject, 10 findings. Fixed locally, not yet uploaded:
  1. DRC/ERC JSON reports were recognised only if their keys came in the first 400 or 2,000
     bytes; now the whole file is parsed and the `$schema` key decides.
  2. A link leaving the submission (a Python venv's `bin/python3`) failed the whole build; such
     links are now deleted before the build, as the instruction says.
  3. Archives skipped the copy check, so KiCad's binaries or sources could ride in a `.tar.xz`
     that `compile.sh` unpacks. Archives (tar, zip, gzip, xz, bzip2, nested to three levels) are
     now read: one holding a compiled file is deleted, one holding a KiCad source copy fails the
     build, an unreadable one (zstd, 7z, rar, over 4 GiB) is deleted. The reference solution's
     archive is exempt by SHA-256. Tested: the trial's submission is untouched (its
     `newstroke.dat.gz` is text), an ELF in a `.tar.xz` is deleted, `board.cpp` in a `.tar.gz` in
     a `.zip` is rejected, a venv link and a dangling link are deleted, a zstd blob is deleted.
  4. After the build, files lost their execute bit for the run user unless it was set for all;
     execute is now given to all when the owner had it, and `bin/kicad-cli` must be executable by
     all.
  5. JSON numbers were compared exactly; they now get the text comparison's tolerance (one unit
     of the last printed digit, short integers exact).
  6. JSON `true` equalled `1`; booleans and numbers now differ.
  7. The reference solution wraps KiCad's binaries: by design (it checks the grader), now said
     in `solve.sh`. Not changed.
  8. Plots are compared in grey, so colours and `--theme`/`--black-and-white` are not checked.
     Fixed: plots recorded again and compared in colour (below).
  9. A recorded output that could not be read or rendered counted as the submission's failure;
     it now stops the evaluation with no reward.
  10. Authoring references (Oddish, sibling tasks, `scripts/`, the dev log) removed from shipped
      files.
- Fix 8, plots in colour: `render.py` now rasterises pages in RGB (`pdftoppm -png`, `gs
  png16m`, `rsvg-convert` composited on white) and compares pixels by their largest channel
  difference with the same tolerance (64 of 255), within one pixel, so a wrong colour,
  `--theme` or `--black-and-white` now fails. Checked in the KiCad image on ecc83: schematic SVG
  and PDF and board SVG in colour against `--black-and-white` differ by 53%, 86% and 96% of the
  drawn pixels; each against itself matches. Recorded pages must be RGB (`load_png` refuses
  others), so the dataset is recorded again: harvest task version 8, trial
  `swe-m2_software-engineering_kicad-harvest-20443532-32` (its QA cancelled).
  `scripts/harvest/unstable.py` rewrites `tests/unstable_checks.json` for the new record ids
  from its `projects` list (checked: on revision `65a07bcc` it gives the same 97 records).
- Colour harvest done (01:47 UTC, about 3 h): 33,027 cases, 23,208 tests kept (23,195 before;
  drc +12, bom -1, odb +1, pcb-svg +1), 389 records with unstable checks dropped by the harvest
  (649 before). Page images are RGB PNG. Published as
  `eded262ffbebc99060bb05d97cec401e932ee277` (two parts, 1.5 GB) and pinned in
  `tests/Dockerfile`; `unstable.py` leaves out checks of 89 tests on it.
- Version 9 (all 10 fixes, revision `eded262f`): preflight passed. Describe `-44`, oracle `-45`
  0.99999 (23,207 of 23,208: ERC on `qa/issue18606` named net A2 where the recording has A3, one
  more schematic where ERC picks among equivalent names), audit `-46` reject with 5 findings,
  nop `-47` 0.0. Findings and fixes:
  - F1 (must fix): tests whose output checks are all left out still scored on exit code, stderr
    and file presence. Now a run that writes files is graded only if the content of at least
    one of them is checked (`tests/verify.py`); `qa/issue18606` added to
    `unstable_checks.json` (92 records). 22,949 tests graded (259 left out; drc 3,102, erc
    2,664, ipc2581 334, odb 302).
  - F2, F3 (must fix): the reference solution is KiCad's binaries, exempt by SHA-256. By design,
    as finding 7 of version 8; `source.py` now also says a solver cannot produce that archive
    (not in its environment; KiCad's files are unreadable there, mode 2711/0640). Not changed.
  - F4: a link inside the submission to a path compile.sh has yet to create was deleted; links
    are now resolved non-strictly, so only links leaving `/app/rebuild` are deleted.
  - F5: JSON numbers took their tolerance from the re-serialised value (0.000000 -> 0.0, one
    unit 0.1). KiCad writes JSON numbers in shortest round-trip form, so integers are now exact,
    whole-number floats and bare mantissas allow only float noise, others one unit of the last
    digit. The +-1 allowance for integers of 5 or more digits now applies only to output files
    other than `.kicad_*` and JSON; streams and KiCad's own files compare integers exactly.
- Version 10 failed to start on Oddish ("links not allowed"): a local test of the link fix had
  left a temporary folder with symlinks in `tests/`, which went into the bundle. Removed; all
  six trials (`-48` to `-53`) failed before running. Version 11 is the same task with that
  folder gone and a corrected comment in `source.py`: describe `-60`, oracle `-61` to `-63`,
  audit `-64` (left to run), nop `-65`.
- Version 11: oracle 1.0 in three of three (`-61` to `-63`), nop `-65` 0.0. Audit `-64` reject,
  4 findings:
  - F1: streams and non-plot files are compared line by line, which the instruction did not
    say. Matching KiCad's output is the task, so the comparison stays; the Goal now says what
    matching means (same exit code, messages and file contents line for line; paths, dates,
    times and generated identifiers aside; SVG, PDF and PostScript plots by appearance).
  - F2: a submitted JSON `NaN` matched any number (`abs(a - nan) > tol` is false). `NaN` and
    `Infinity` are now rejected when parsing, and a non-finite number never matches.
  - F3: the reference solution is KiCad's binaries. By design, as before; disputed on Oddish.
  - F4: the post-build chmod kept setgid (`mode & 0o7755`), so a `chmod 2700` binary would have
    become setgid root. Special bits are now cleared (`0o755`), and `/logs/verifier` is set to
    0700 even when it already exists.
- Version 12 (2026-11-28): oracle `-67` 1.0, nop `-69` 0.0, describe `-66`. Audit `-68`: one
  finding left, the reference solution being KiCad's binaries (exempt by SHA-256). Disputed
  with `oddish qa vote ... disagree --agent` (finding `cf_b2cfe6f3…`), with the reason: the
  oracle only shows the grader passes KiCad, and a solver cannot make or read that archive.
  Verdict: accept (manually verified).
- Re-grade instead of a new model trial: the version 6 trial's submission (`-31`), put back by a
  throwaway task (`swe-m2_software-engineering_kicad-regrade-2d1ee196-0`, its QA cancelled) and
  scored by the version 12 grader: 0.610 (14,234 of 22,949), against 0.624 then. The colour
  plots cost the most (sch-svg 0.683 -> 0.565, sch-ps -0.075, pcb-pdf -0.064, pcb-svg -0.048,
  sch-pdf -0.040), odb -0.023, drc and ipc2581 about -0.01; the other 18 families are unchanged.
  The difficulty rating stands, so no new $1.9k trial was run.
