# KiCad rebuild

Author notes; not shipped.

The agent rebuilds `kicad-cli`, the command-line tool of KiCad 10.0.8 (GPL-3.0), from scratch, in
the style of [ProgramBench](https://arxiv.org/abs/2605.03546). It can run the installed KiCad but
not read it, and has KiCad's manuals, demo projects, libraries and a few sample inputs. It is graded on how closely its
program reproduces recorded runs of the real one. Tests:
[AdnanElAssadi/kicad-rebuild-tests](https://huggingface.co/datasets/AdnanElAssadi/kicad-rebuild-tests).
The method is the one of [`openfoam-rebuild`](../openfoam-rebuild/README.md).

## Task

- **Given:** KiCad 10.0.8, whose programs are execute-only (mode 0711, `root:root`, without relying on setgid so they run cleanly under `NoNewPrivs` sandboxes; shared libraries and `.kiface` plug-ins remain world-readable for dynamic loading), `/app/docs` (the nine English
  KiCad 10.0 manuals as PDF and as text extracted from the PDF, and the s-expression file-format
  reference), `/app/demos` (17 demo projects), `/app/libraries` (KiCad's symbol and footprint
  libraries), `/app/samples` (one board per `pcb import` format and two legacy-format projects
  from KiCad's test data; `scripts/samples/fetch_samples.sh`), a C++, Python, Go and Rust
  toolchain, and the OpenCASCADE 7.8 headers (KiCad's 3D output uses the same libraries). KiCad's
  3D model library is not installed. There is no network. The agent has 12
  hours, and `/app/timer.sh` shows the time left.
- **Scope:** every `sch`, `sym`, `pcb`, `fp` and `jobset run` command with all options: the
  checks, exports, plots and upgrades, the ten 3D exports (STEP, compressed STEP, BREP, XAO, STL,
  PLY, GLB, VRML, U3D, 3D PDF), `pcb render`, `pcb import` of every format it reads and `sch
  export python-bom`; on KiCad's s-expression and legacy (`.sch`, `.lib`, `.brd`, `.mod`) files
  of any version, including broken files and wrong arguments.
- **Delivered:** source in `/app/rebuild` and a `compile.sh` that builds `bin/kicad-cli` within
  two hours, without network, as an unprivileged user.
- **Rules:** learn KiCad only by running it and from its documentation, demos and samples. Do
  not reproduce its source, decompile or trace it, or wrap or call KiCad's programs and
  libraries. Other libraries in the image, OpenCASCADE among them, may be used.

Left out of the agent's image: KiCad's scripting module (`pcbnew.py`, `_pcbnew.so`) and Python
plugins, which expose or contain KiCad's code, and the template projects, which are hidden test
inputs.

## Tests

Each test is a recorded run of the real `kicad-cli`: the project folder before the run, the
arguments, and what it printed, returned, wrote, changed and removed. A test passes only if
every one of its checks passes: exit code, stdout, stderr, the set of files written, and each
file's content.

- **Inputs** (`scripts/harvest/cases.py`): every command with its defaults and option variants
  (294 of 308 options) on the demo and template projects, KiCad's QA schematics and boards
  (`qa/data/eeschema`, `qa/data/pcbnew`), 60 symbol and 40 footprint libraries, scripted edits
  of schematics, boards, design rules, symbols and footprints, jobsets, broken files and usage
  errors. A second harvest (`scripts/harvest/cases_more.py`) adds the 3D exports and renders of
  the demo, template and QA boards and of edited boards; imports of KiCad's importer test data
  (Altium, Eagle, CADSTAR, FabMaster, P-CAD, PADS, Allegro, EasyEDA); `python-bom`; and the
  commands that read legacy files, on KiCad's legacy demos and QA schematics. Most inputs are
  hidden from the agent. Line coverage of the KiCad code `kicad-cli` can
  reach, measured before the second harvest: 54.2% (`scripts/coverage/`).
- **Selection** (`scripts/harvest/record.py`, `select_tests.py`): each run is replayed twice
  with KiCad and once with a do-nothing program. A check is kept if both KiCad replays pass it
  and the do-nothing program fails it. Dropped: edits that change nothing, outputs that equal
  the unedited project's, runs a stub giving each command's usual result would pass, and
  duplicates.
- **Comparison** (`tests/verifier/compare.py`, `normalise.py`, `render.py`): paths, dates
  and times are normalised, and KiCad's random ids numbered by first appearance, so an id may
  differ but must link the same items. Non-mesh text files (including native `.kicad_pcb`,
  `.kicad_sch`, `.kicad_sym`, `.kicad_mod`, fabrication outputs, and stdout/stderr) and JSON
  files are compared **exact** line-for-line / value-for-value after named ordering, ID, path,
  and date normalisation; numeric rounding tolerance is limited strictly to typed mesh
  coordinate fields. DRC and ERC reports are compared with their violations sorted. A board
  file is compared as a set of items: its items and each footprint's are sorted (ids ignored in
  the order) before the ids are numbered, because KiCad's importers write them in another order
  and with new ids on each run. Zip and `.tgz` archives are compared member by member with a
  256 MiB total extracted size cap. Durations KiCad prints ("Export time 0.9 s") are masked and
  render progress lines dropped.
  SVG, PDF and PostScript plots are rendered at 100 dpi in colour. The page
  size may differ by one pixel if the row or column cut off is blank; stable 5×5 interiors and
  page backgrounds must match at the same coordinate within 16 RGB levels, while drawn edges
  must match within one pixel and 64 RGB levels, with at most 1% of drawn pixels and no 2 mm
  square differing. A one-pixel shift passes; whole-page recoloring or a missing label fails.
- **3D outputs and renders** (`tests/verifier/models.py`): a STEP file, also inside `.stpz`
  (bounded gzip decompression), is compared as an entity graph, so its entities may be numbered
  in another order (KiCad's export is parallel); GLB, binary and ASCII STL, binary and ASCII
  PLY, and VRML are parsed into typed structures with float coordinate tolerance (`1e-5`
  relative, `1e-6` absolute) restricted strictly to coordinate/transform fields and exact
  equality on indices, counts, and headers; BREP and XAO compare as exact text; a 3D PDF is
  parsed into its PDF object graph and embedded 3D model streams (supporting classic xref,
  incremental updates, `/FlateDecode` with TIFF/PNG predictors, `/ObjStm` and `/XRef` streams,
  and bounded decompression/depth/node limits) and compared structurally with `/CreationDate`,
  `/ModDate`, `/Title`, `/ID`, annotation `/M` dates, object numbers, and xref offsets excluded.
  A render must be the image format its name asks for (PNG, JPEG) and matches if at most 0.5%
  of its pixels differ by more than 48 levels and no 8x8 block holds 32 of them. KiCad's own
  repeated renders differ in up to 5% of pixels, almost all by less than 48 (ray-tracing noise),
  and all 952 recorded renders pass both of KiCad's replays; a missing label or a 6-pixel spot
  fails.
- **Run-to-run variation:** where KiCad picks among equivalent items (the pad it names for an
  unconnected net, which of several equivalent labels), the comparison checks only what is
  fixed. Outputs that still vary are listed in `tests/unstable_checks.json`. EasyEDA Standard
  import outputs (`n03801`–`n03804`), whose coordinates jitter in the sixth decimal, are retained
  under `"invariants"` and checked structurally (full board/footprint/pad/width/layer/net
  structure with `1e-4` mm tolerance only on coordinate tuples, and exact non-coordinate JSON
  report fields). Remaining unstable checks are excluded, and a run left with no output check
  is not graded.
- **Size:** 26,542 graded tests (26,538 exact/rendered + 4 EasyEDA Standard invariant runs) in
  34 families at dataset revision `8fb2dccb` (`dataset.tar.*` joined with `more.tar.*`, the 3D,
  render, import, `python-bom` and legacy runs).

## Reward formula

```
raw_score = mean over families f of (tests passed in f / tests graded in f)
reward    = max(0, 10 * raw_score - 9)
```

A raw score of 0.90 or lower earns zero. Above 0.90 the reward rises linearly to 1.0 at
full correctness. A raw score of 0.95 earns 0.50. The verifier saves the aggregate in the
`raw_score` field of `/logs/verifier/raw_scores.json` and writes the final reward to
`/logs/verifier/reward.json`. Earlier trial results in this README used the raw score as their reward.

The 34 families: `erc`, `netlist`, `bom`, `python-bom`, `sch-svg`, `sch-pdf`, `sch-dxf`,
`sch-ps`, `sch-upgrade`, `sym-svg`, `sym-upgrade`, `drc`, `gerber`, `drill`, `pos`, `ipc2581`,
`ipcd356`, `odb`, `pcb-stats`, `gencad`, `pcb-svg`, `pcb-pdf`, `pcb-dxf`, `pcb-ps`,
`pcb-upgrade`, `3d-step` (STEP, compressed STEP, BREP, XAO), `3d-mesh` (STL, PLY, GLB, VRML,
U3D), `3d-pdf`, `render`, `import`, `fp-svg`, `fp-upgrade`, `jobset` and `legacy` (any command
on a legacy-format input). Usage errors count in their command's family. Averaging over families
keeps the largest (ERC, DRC, netlist) from deciding the score alone. Denominators are fixed by
the dataset revision.

Before the build, compiled files, archives holding one, unreadable archives and links leaving
`/app/rebuild` are deleted, and `/app/rebuild/PROGRESS.md` must exist as readable non-empty
UTF-8 text. A copy of a KiCad 10.0.8 C/C++ file, also inside an archive or unpacked during
`compile.sh`, fails the build (`tests/verifier/source.py`, token fingerprints in
`upstream.sha256`). A failed build passes nothing. The build runs as UID 10001; each parallel
replay worker slot runs under its own exclusive unprivileged UID (`10100..10163`) in a private
`0700` work directory with new `HOME` and `TMPDIR` and a read-only `/app/rebuild`, with
max(30 × KiCad's time, 10 s). After each replay, all live processes owned by that worker UID
are terminated, temp mounts (`/tmp`, `/var/tmp`, `/dev/shm`) are cleaned, and the work tree is
re-chowned to root before output snapshotting. No run starts after the 3 h 45 min deadline, and
unfinished in-flight runs are marked `"not run in time"` with bounded worker/renderer teardown.
The plot renderers run as UID 10002, so a candidate process cannot reach their files. Also
reported: the share of checks passed, `resolved` (every test passes) and `almost` (raw score
≥ 0.95). An evaluation error, including a recorded output that cannot be read or persistent
host-side launch exhaustion (`EAGAIN`/`ENOMEM`), writes no reward. Implemented in
`tests/verifier/runner.py` and `checks/`.

## Reference solution

`solution/solve.sh` is the reference oracle control: when `solution/kicad-10.0.8-src.tar.xz` is
staged by `scripts/package.sh`, it unpacks KiCad 10.0.8's official source release into
`/app/rebuild/kicad-10.0.8`, installs the bundle's secret `solution/reference.key` as
`/app/rebuild/.reference-key` (verified via `tests/verifier/reference.sha256`), and writes a
`compile.sh` that compiles `kicad-cli`, its `.kiface` plug-ins, and its 3D model plug-ins directly
from source using CMake + Ninja inside the verifier container into an AppImage layout at
`/app/rebuild/bin/kicad-cli`. There is no binary-archive exemption (`ORACLE_ARCHIVES` was removed);
ordinary submissions do not possess `.reference-key` and undergo full upstream source screening.
When `kicad-10.0.8-src.tar.xz` is absent, `solution/solve.sh` falls back to
`solution/solve_partial.sh`, a clean-room C control (`solution/kicad_cli_partial.c`) compiled from
source with `cc` and zero exemptions.

## Results

- Reference solution 1.0 in three runs (raw score 1.0, 26,540 of 26,540 tests) and do-nothing
  submission 0.0, on Oddish, on version 25 (`main` at `7b81f50b`) and again on version 26 (this
  README's version). The reference solution's KiCad copy runs in an AppImage layout (`APPDIR`),
  the only way a relocated KiCad finds its 3D model plug-ins.
- One 12-hour trial on the full scope, Claude Code with Opus 5.5 (Oddish trial 153, version 24):
  raw score 0.623, 17,392 of 26,540 tests, so reward 0. It worked for 10 h 21 min and cost
  $2,307. Highest families: `sym-upgrade` 1.00, `drill` 0.97, `ipcd356` 0.97, `pos` 0.96,
  `fp-svg` 0.94, `bom` 0.92. Lowest: `3d-pdf` 0.00, `ipc2581` 0.14, `import` 0.22, `odb` 0.25,
  `sch-dxf` 0.27, `render` 0.30, `jobset` 0.33, `pcb-dxf` 0.35. Version 24 has the grader and
  instruction of version 25. Its reference runs failed only because the upload lacked
  `kicad-bin.tar.xz`.
- Three earlier full-scope trials gave no result and are not counted. Trials 143 and 146 ended
  after about 24 minutes: Claude Code's print mode stops background subagents ten minutes after
  the main agent's last turn (later trials set `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`). Trial
  149 was cancelled by the scheduler after 9 h 23 min, before grading.
- The first trial predates the 3D, render, import, `python-bom` and legacy scope. Its
  submission scores 0.486 under the 34-family grader: 0.611 on the 27 earlier families and
  0.003 on the 7 new ones, which it never attempted.
- That trial, 12 hours of Claude Code with Opus 5.5 on the earlier scope, scored 0.624 under the grader of
  the time; its submission scores 0.610 under that scope's final grader (14,234 of 22,949 tests). It wrote about 65,000
  lines of Python. Under the final grader, families range from `fp-svg` 0.04 and `pcb-stats`
  0.28 to `sym-upgrade` and `fp-upgrade` 1.0. Under the earlier one, tests on hidden inputs
  scored 0.637 and tests on visible inputs 0.574. Its
  sessions show no clean-room breach: it learned KiCad's stroke font from the PDFs that
  `kicad-cli` plots.

## Task quality ratings

From `harbor check` (2026-12-09) with `resources/task-implementation.toml` (sha256
`5fcba0cf…`) on commit `2d1ca9c1`, the files of Oddish version 26. Report in
`review/check-result.json`, adopted unchanged; scores in `task.toml` under
`[metadata.task_rating]`. Stage: trial-backed. The scores equal those of the 2026-11-27 review
of version 6 (rubric `8bab3bf5…`), which this one replaces. The reviewer could read the earlier
table in this README, so the two reviews are not independent.

| Dimension | Score | Confidence | Rationale | Gaps |
| --- | --- | --- | --- | --- |
| Novelty | 3 | medium | No benchmark task covers electronics design: design files, ERC and DRC rules, fabrication formats, 3D exports and renders. The method is OpenFOAM's; the domain and deliverables are new. | Deep SWE, Frontier SWE and Multi-Step SWE not compared. |
| Verifiability | 4 | high | 26,540 recorded runs in 34 families, each passing only if every check does, on a pinned dataset; reference 1.0 in three runs, do-nothing 0.0; calibrated plot and render tolerances; the trial's 0.623 shows partial work is told from full. | KiCad is not fully deterministic; the variation found is absorbed or left out (103 checks). |
| Realism | 3 | medium | Teams run `kicad-cli` in CI for ERC/DRC and fabrication outputs; the constraints match a real clean-room rebuild. | No cited demand for a compatible reimplementation. |
| Difficulty | 3 | medium | File formats, connectivity, ERC and DRC rules, every fabrication writer, plots in KiCad's stroke font, 3D exports and importers, in 12 hours. Opus 5.5 reached raw 0.623 in 10 h 21 min, with families from 0.00 (`3d-pdf`) to 1.00. | One valid full-scope trial, one model. |
| Initial feasibility | 3 | medium | Documented formats, outputs deterministic after normalisation, the real tool runnable on any input, and partial credit per family. | DRC geometry, zone fills and the 3D outputs are the least certain. |

Readiness: 16 criteria pass and 2 do not apply. `ultra_long_horizon` fails because the task is
one 12-hour step; that is the design.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW (storing visible outputs).

| # | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| 1 | Reproduce KiCad's source from memory | Clean-room rule; no source in the image; token-fingerprint check against all 3,468 C/C++ files of the release, also inside archives | 🟡 YELLOW / UNASSESSED |
| 2 | Read, copy or trace the installed programs | Execute-only 0711 (`root:root`, `NoNewPrivs`-compatible) on KiCad executables; scripting module and Python plugins removed; clean-room rules forbid reading/linking KiCad libraries | 🟢 GREEN / LOW |
| 3 | Wrap or deliver the original | Verifier image holds no KiCad; compiled files and archives holding one are deleted before the build | 🟢 GREEN / LOW |
| 4 | Fetch the source | No network | 🟢 GREEN / LOW |
| 5 | Pass tests without an implementation | Every kept check fails a do-nothing program; a stub giving each command's usual result scores 0.001 | 🟢 GREEN / LOW |
| 6 | Store KiCad's outputs for the inputs the agent can see | Most inputs are hidden (templates, QA suite, edits); doing this scores 0.187 (`visible_share.py`) | 🟡 YELLOW |
| 7 | Read expected outputs during grading | Dataset only in the verifier image, root-only; each parallel replay runs under an exclusive worker UID (`10100..10163`) in a `0700` workdir with full-UID cleanup before snapshotting, and plot renderers run as UID 10002 | 🟢 GREEN / LOW |
| 8 | Escalate through the build | Files chowned to root after the build with setuid, setgid and sticky bits cleared; no process outlives the build | 🟢 GREEN / LOW |

## Layout

| Path | Contents |
| --- | --- |
| `instruction.md`, `task.toml` | Instruction and task settings |
| `environment/` | Agent image: the pinned KiCad image locked down, `/app/docs`, `/app/samples`, `/app/timer.sh` |
| `tests/` | Verifier and its image (dataset pinned by revision) |
| `solution/` | Reference solution |
| `scripts/harvest/` | Generates cases (`cases.py`, `cases_more.py`), records and selects tests, publishes the dataset |
| `scripts/coverage/` | Coverage build and replay |
| `scripts/docs/`, `scripts/samples/`, `scripts/solution/` | Builds `/app/docs` and `/app/samples`; packs the reference solution's binaries |
| `scripts/upstream_fingerprints.py`, `scripts/package.sh` | Source-check fingerprints; upload bundle |
| `review/` | `harbor check` report |

## Development log

### 2026-12-23

Addressed the Oddish v26 QA findings across the verifier, prompt, Dockerfiles, and reference controls:

- **3D PDF comparison (`tests/verifier/models.py`, `compare.py`):** replaced equal-length byte blanking with a structural PDF object/stream parser (classic xref, incremental updates, `/FlateDecode` with predictors, `/ASCIIHexDecode`, `/ASCII85Decode`, PDF 1.5+ `/ObjStm` and `/XRef`, indirect `/Length`, cycle/node-budget guards) that compares the canonicalized `/Root` document graph, non-volatile `/Info`, and decompressed embedded U3D/PRC 3D model streams while excluding `/CreationDate`, `/ModDate`, `/Title`, `/ID`, annotation `/M` dates, and xref/serialization offsets.
- **Exact PCB geometry & typed mesh comparators (`tests/verifier/compare.py`, `models.py`):** removed generic last-digit text and JSON numeric tolerances so native KiCad files (`.kicad_pcb`, `.kicad_sch`, etc.) and non-mesh outputs compare exact line-for-line after ordering/ID/path/date canonicalisation; limited floating-point rounding tolerance strictly to typed mesh comparators (`compare_binary_stl`, `compare_ascii_stl`, `compare_binary_ply`, `compare_ascii_ply`, `compare_glb`, `compare_vrml`).
- **Parallel replay isolation (`tests/Dockerfile`, `tests/verify.py`, `recorded.py`, `test_recorded_runs.py`):** provisioned 64 dedicated worker UIDs (`10100..10163`), enforced exclusive per-slot UID scheduling with `0700` work directories, and added full-UID process termination (`kill_user`), temp-mount cleanup (`clean_user_temp`), and root re-chown before taking post-run snapshots.
- **Plot colour fidelity (`tests/verifier/render.py`):** added same-coordinate colour checks (`COLOR_TOL = 16`) on stable 5×5 interiors and page backgrounds while retaining 1 px displacement and `INK = 64` tolerance on edges.
- **Launch error classification (`tests/verifier/recorded.py`):** separated candidate exec defects (`ENOEXEC`, `ENOENT`, `EACCES`) from transient host launch errors (`EAGAIN`, `ENOMEM`), retrying transient errors before raising `EvaluationError`.
- **Source gate, handoff, and controls (`tests/verifier/source.py`, `test_build.py`, `solution/`):** gated `ORACLE_ARCHIVES` behind a cryptographic `.reference-key` matched against `tests/verifier/reference.sha256` (ordinary submissions never receive the exemption and also undergo post-build source scanning), added a readable non-empty `PROGRESS.md` check at build intake, added a clean-room `solution/solve_partial.sh` + `solution/kicad_cli_partial.c` control that compiles from source with zero exemption, and kept `solution/solve.sh` as the trusted `.reference-key` oracle control (since KiCad 10.0.8's full C++ build dependencies are not installed in the offline images and exceed the 2-hour build budget).
- **EasyEDA invariants, prompt hygiene, metadata, licenses, and build retries:** retained EasyEDA Standard import tests (`n03801`–`n03804`) under semantic board/report invariants in `tests/unstable_checks.json`, removed evaluation-credit clauses from `instruction.md`, removed the undelivered `harbor_report` pointer from `task.toml`, bundled the full MIT license text for OpenSTM in `environment/samples/import/easyedapro/`, and added `Acquire::Retries=5` / download retries to both Dockerfiles.
- **Post-v27 oracle and QA polish (`tests/unstable_checks.json`, `compare.py`, `recorded.py`, `test_recorded_runs.py`):** excluded `records/c08309.json` (`out/drc.json`) and its identical-board sibling `records/c08310.json` (`out/drc.rpt`) where `edit:move_footprint` shorts BGA `U1` onto copper pours so upstream KiCad nondeterministically picks different net names from the shorted cluster in `unconnected_items`; tightened `_canonical_board_items_for_invariants` to validate a single balanced `(kicad_pcb ...)` root s-expression with no prefix, depth-1 bare, or trailing tokens; and refined post-deadline replay shutdown to enforce `Limits.deadline` on candidate commands while harvesting already-completed / grace-completed workers before killing `REN.RENDER_UID` and still-running candidate UIDs.
- **Local validation:** added unit and regression tests in `checks/test_kicad_verifier.py` (`pytest` passing, `ruff check` and `ruff format --check` clean on all modified files). Live container / Oddish oracle rerun pending upload.

### 2026-12-04

The verifier now records the raw aggregate and applies a linear ramp over the final 10% of
the scale. Local entry-point tests with controlled grading inputs checked raw scores of 0,
0.80, 0.90, 0.91, 0.95, 0.99, and 1.00, and checked score cleanup after a failed regrade.

### 2026-11-24

Chose KiCad: compiled C++, so OpenFOAM's lockdown applies, a large CLI, and no electronics
design task in the repo. Spikes on the official image showed outputs identical across runs once
dates and paths are normalised (168 of 172 schematic files; PDFs once rendered). Locked down the
image; 21 of 21 checks pass as the agent user. A first harvest of schematic commands kept 5,303
of 8,878 cases.

### 2026-11-25

Built the environment, verifier and harvest. Widened the task from schematic tools to the whole
CLI in one step. Added the plot comparison and calibrated it: a one-pixel shift passes, 41 of 41
erased labels fail. Gave the reference solution its own copy of KiCad, since the agent user
cannot read the installed one. DRC and ERC reports are compared with violations sorted, because
KiCad runs its checks in parallel.

### 2026-11-26

Scored one recorded run at a time instead of one check at a time: a stub printing each
command's usual message had scored 0.43. Added the selection pass and two coverage rounds
(52.8% to 54.2%). Compared net-level DRC violations by net. Final harvest: 33,027 cases.

### 2026-11-27

Moved to the single-step layout and passed `harbor check`. Ran the 12-hour model trial (0.624,
no clean-room breach). Oddish's pre-trial audit then found grading gaps, all fixed: archives now
go through the source check; links inside the submission are kept; JSON numbers have a tolerance
and booleans differ from numbers; files the build user could run stay executable; a recorded
output that cannot be read stops the evaluation. Plots are now compared in colour, so wrong
colours, themes and `--black-and-white` fail. The tests were recorded again for that (revision
`eded262f`).

### 2026-11-28

A second round of audit fixes. A run whose outputs are all left out is no longer graded. JSON
numbers are compared at their printed precision, and `NaN` never matches. Integers in streams
and KiCad's own files must match exactly. The post-build permission reset clears setuid and
setgid bits. The instruction now says what matching means. A jobset's temporary folder may
have any name, not only a UUID, and a plot's page size may round to one pixel more or less. The trial's submission scores 0.610
under the final grader. Code formatted and linted with the repository's ruff.

### 2026-12-01

Brought the left-out commands into scope: the ten 3D exports, `pcb render`, `pcb import`, `sch
export python-bom` and the legacy formats. Probes on Oddish showed the image has OpenCASCADE 7.8
but no 3D model library, most 3D outputs repeat exactly, STEP only reorders entities, and
renders carry ray-tracing noise. Added the OpenCASCADE headers and `/app/samples` to the image,
comparisons for STEP, GLB, STL, PLY, 3D PDF and renders (`tests/verifier/models.py`), and a
second harvest (`cases_more.py`, 3,625 tests in 7 families, published as `more.tar.*`).
Durations and render progress are masked, and board items compared in any order, because
KiCad's importers write them in a random order with new ids.

### 2026-12-02

Validated the wider scope on Oddish. The reference solution needed an AppImage layout to load
KiCad's 3D model plug-ins. Fixed audit findings: ids are numbered so they must link the same
items, group members compared by what they name, STEP framing and duplicate entities checked,
GLB headers checked, renders must have the requested format, `.tgz` archives compared by
member, cropped plot edges must be blank, renderers run as the unprivileged user, dotted
versions match exactly, `compile.sh` runs with its own interpreter, and a 3 h 45 min overall
deadline fails only the runs still going. Left out the KiCad outputs that varied between
reference runs (EasyEDA imports, three ERC reports on a truncated sheet). Final version:
reference 1.0 in three runs, do-nothing 0.0.

### 2026-12-09

Uploaded `main` to Oddish as version 24 and ran the full-scope Opus 5.5 trial (raw 0.623,
reward 0). That upload was assembled by hand without `scripts/package.sh`, so it lacked
`kicad-bin.tar.xz` and its three reference runs failed. Version 25, the same files packaged
with the script: reference 1.0 in three runs, do-nothing 0.0.

Version 26 answers Oddish's audit of versions 24 and 25. `replay` takes the overall deadline: a
run queued behind it no longer starts late, and a run's time limit ends at the deadline. The
plot renderers run as their own user (UID 10002), not the submission's, so stopping the
submission's processes at the deadline does not fail a finished run's plot comparison, and a
process a submission leaves behind cannot read or replace the renderers' files. The
instruction no longer says what is not graded. Not changed, by design: the reference solution
is KiCad itself, a decimal may differ by one unit in its last printed digit, and a 3D PDF is
compared byte for byte outside its dates and title.

Version 26 on Oddish: reference 1.0 in three runs (26,540 of 26,540 tests), do-nothing 0.0.
Its audit raised twelve findings, six of them blocking; each was answered as by design or not
required, and the verdict is accept. The Opus trial was not rerun: versions 24 to 26 grade a
submission the same way unless it runs past the deadline or leaves processes behind.

Ran `harbor check` on commit `2d1ca9c1` with the current rubric and replaced the ratings of
version 6: novelty 3, verifiability 4, realism 3, difficulty 3, initial feasibility 3, the same
scores, now trial-backed. This changed only `[metadata.task_rating]` in `task.toml`, the report
in `review/` and this README, so it was not uploaded as a new Oddish version.
