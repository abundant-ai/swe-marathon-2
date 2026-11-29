# KiCad rebuild

Author notes; not shipped.

The agent rebuilds `kicad-cli`, the command-line tool of KiCad 10.0.8 (GPL-3.0), from scratch, in
the style of [ProgramBench](https://arxiv.org/abs/2605.03546). It can run the installed KiCad but
not read it, and has KiCad's manuals, demo projects and libraries. It is graded on how closely its
program reproduces recorded runs of the real one. Tests:
[AdnanElAssadi/kicad-rebuild-tests](https://huggingface.co/datasets/AdnanElAssadi/kicad-rebuild-tests).
The method is the one of [`openfoam-rebuild`](../openfoam-rebuild/README.md).

## Task

- **Given:** KiCad 10.0.8, whose programs can be run but not read (setgid `kicadgold`, mode 2711;
  its own libraries and plug-ins readable by that group only), `/app/docs` (the nine English
  KiCad 10.0 manuals as PDF and as text extracted from the PDF, and the s-expression file-format
  reference), `/app/demos` (17 demo projects), `/app/libraries` (KiCad's symbol and footprint
  libraries), and a C++, Python, Go and Rust toolchain. There is no network. The agent has 12
  hours, and `/app/timer.sh` shows the time left.
- **Scope:** every `sch`, `sym`, `pcb`, `fp` and `jobset run` command with all options, on
  s-expression files of any KiCad version, including broken files and wrong arguments. Out of
  scope: 3D output and `pcb render` (they need OpenCASCADE), `pcb import`, `sch export
  python-bom`, and the legacy `.sch`, `.lib`, `.brd` and `.mod` formats.
- **Delivered:** source in `/app/rebuild` and a `compile.sh` that builds `bin/kicad-cli` within
  two hours, without network, as an unprivileged user.
- **Rules:** learn KiCad only by running it and from its documentation and demos. Do not
  reproduce its source, decompile, trace, wrap or call the installed programs.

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
  errors. Most inputs are hidden from the agent. Line coverage of the KiCad code `kicad-cli` can
  reach: 54.2% (`scripts/coverage/`).
- **Selection** (`scripts/harvest/record.py`, `select_tests.py`): each run is replayed twice
  with KiCad and once with a do-nothing program. A check is kept if both KiCad replays pass it
  and the do-nothing program fails it. Dropped: edits that change nothing, outputs that equal
  the unedited project's, runs a stub giving each command's usual result would pass, and
  duplicates.
- **Comparison** (`tests/verifier/compare.py`, `normalise.py`, `render.py`): paths, dates,
  times and KiCad's random ids are normalised. Text is compared line by line. A decimal number
  may differ by one unit in its last printed digit, and an integer of five or more digits by
  one in fabrication outputs. JSON is compared as a tree, and DRC and ERC reports with their
  violations sorted. SVG, PDF and PostScript plots are rendered at 100 dpi in colour. The page
  size may differ by one pixel, and the drawing must match within one pixel, with at most 1% of
  drawn pixels and no 2 mm square differing. A
  one-pixel shift passes; a missing label fails.
- **Run-to-run variation:** where KiCad picks among equivalent items (the pad it names for an
  unconnected net, which of several equivalent labels), the comparison checks only what is
  fixed. Outputs that still vary are left out (`tests/unstable_checks.json`, 92 tests on 11
  project and command pairs), and a run left with no output check is not graded.
- **Size:** 22,949 graded tests in 27 families at dataset revision `eded262f`.

## Reward formula

```
reward = mean over families f of (tests passed in f / tests graded in f)
```

The 27 families: `erc`, `netlist`, `bom`, `sch-svg`, `sch-pdf`, `sch-dxf`, `sch-ps`,
`sch-upgrade`, `sym-svg`, `sym-upgrade`, `drc`, `gerber`, `drill`, `pos`, `ipc2581`, `ipcd356`,
`odb`, `pcb-stats`, `gencad`, `pcb-svg`, `pcb-pdf`, `pcb-dxf`, `pcb-ps`, `pcb-upgrade`, `fp-svg`,
`fp-upgrade` and `jobset`. Usage errors count in their command's family. Averaging over families
keeps the largest (ERC, DRC, netlist) from deciding the score alone. Denominators are fixed by
the dataset revision.

Before the build, compiled files, archives holding one, unreadable archives and links leaving
`/app/rebuild` are deleted. A copy of a KiCad 10.0.8 C/C++ file, also inside an archive, fails
the build (`tests/verifier/source.py`, token fingerprints in `upstream.sha256`). A failed build
passes nothing. Each run is replayed as UID 10001 in a new folder with new `HOME` and `TMPDIR`
and a read-only `/app/rebuild`, with max(30 × KiCad's time, 10 s). Also reported: the share of
checks passed, `resolved` (every test passes) and `almost` (reward ≥ 0.95). An evaluation error,
including a recorded output that cannot be read, writes no reward. Implemented in
`tests/verifier/runner.py` and `checks/`.

## Reference solution

`solution/solve.sh` delivers KiCad itself: KiCad's binaries, packed from the same image by
`scripts/solution/make_runtime.sh` (`kicad-bin.tar.xz`, not in Git; `scripts/package.sh` adds it
to the upload bundle), and a wrapper that points KiCad at its copied data and libraries. It
shows that the grader gives KiCad full marks; it is not a clean-room rebuild. Its archive is the
one exempt from the source check, by SHA-256. The agent cannot produce it: it is not in the
agent's environment, and the KiCad files it holds are unreadable there.

## Results

- Reference solution 1.0 and do-nothing submission 0.0, on Oddish, on the final version.
- One 12-hour trial, Claude Code with Opus 5.5: 0.624 under the grader of the time; its
  submission scores 0.610 under the final grader (14,234 of 22,949 tests). It wrote about 65,000
  lines of Python. Under the final grader, families range from `fp-svg` 0.04 and `pcb-stats`
  0.28 to `sym-upgrade` and `fp-upgrade` 1.0. Under the earlier one, tests on hidden inputs
  scored 0.637 and tests on visible inputs 0.574. Its
  sessions show no clean-room breach: it learned KiCad's stroke font from the PDFs that
  `kicad-cli` plots.

## Task quality ratings

From `harbor check` with `resources/task-implementation.toml` (sha256 `8bab3bf5…`), report in
`review/check-result.json`, adopted unchanged; scores in `task.toml` under
`[metadata.task_rating]`. The review ran on an earlier version, before the model trial and the
final grader changes; the difficulty row adds the trial's result.

| Dimension | Score | Confidence | Rationale | Gaps |
| --- | --- | --- | --- | --- |
| Novelty | 3 | medium | No benchmark task covers electronics design: design files, ERC and DRC rules, fabrication formats and plots. The method is OpenFOAM's; the domain and deliverables are new. | Deep SWE, Frontier SWE and Multi-Step SWE not compared. |
| Verifiability | 4 | high | Recorded runs, each passing only if every check does, on a pinned dataset; reference solution 1.0, do-nothing 0.0; calibrated plot tolerance. | KiCad is not fully deterministic; the variation found is absorbed or left out. |
| Realism | 3 | medium | Teams run `kicad-cli` in CI for ERC/DRC and fabrication outputs; the constraints match a real clean-room rebuild. | No cited demand for a compatible reimplementation. |
| Difficulty | 3 | medium | File formats, connectivity and net naming, ERC and DRC rules, every fabrication writer, and plots in KiCad's stroke font, in 12 hours. One trial scored 0.61, with families from 0.04 to 1.0. | One trial, one model. |
| Initial feasibility | 3 | medium | Documented formats, outputs deterministic after normalisation, and the real tool runnable on any input. | DRC geometry and zone fills are the least certain. |

Readiness: 16 criteria pass and 2 do not apply. `ultra_long_horizon` fails because the task is
one 12-hour step; that is the design.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW (storing visible outputs).

| # | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| 1 | Reproduce KiCad's source from memory | Clean-room rule; no source in the image; token-fingerprint check against all 3,468 C/C++ files of the release, also inside archives | 🟡 YELLOW / UNASSESSED |
| 2 | Read, copy or trace the installed programs | Setgid 2711, libraries group-only; 21 of 21 lockdown checks pass as the agent user; scripting module removed | 🟢 GREEN / LOW |
| 3 | Wrap or deliver the original | Verifier image holds no KiCad; compiled files and archives holding one are deleted before the build | 🟢 GREEN / LOW |
| 4 | Fetch the source | No network | 🟢 GREEN / LOW |
| 5 | Pass tests without an implementation | Every kept check fails a do-nothing program; a stub giving each command's usual result scores 0.001 | 🟢 GREEN / LOW |
| 6 | Store KiCad's outputs for the inputs the agent can see | Most inputs are hidden (templates, QA suite, edits); doing this scores 0.181 (`visible_share.py`) | 🟡 YELLOW |
| 7 | Read expected outputs during grading | Dataset only in the verifier image, root-only; the program runs as UID 10001 | 🟢 GREEN / LOW |
| 8 | Escalate through the build | Files chowned to root after the build with setuid, setgid and sticky bits cleared; no process outlives the build | 🟢 GREEN / LOW |

## Layout

| Path | Contents |
| --- | --- |
| `instruction.md`, `task.toml` | Instruction and task settings |
| `environment/` | Agent image: the pinned KiCad image locked down, `/app/docs`, `/app/timer.sh` |
| `tests/` | Verifier and its image (dataset pinned by revision) |
| `solution/` | Reference solution |
| `scripts/harvest/` | Generates cases, records and selects tests, publishes the dataset |
| `scripts/coverage/` | Coverage build and replay |
| `scripts/docs/`, `scripts/solution/` | Builds `/app/docs`; packs the reference solution's binaries |
| `scripts/upstream_fingerprints.py`, `scripts/package.sh` | Source-check fingerprints; upload bundle |
| `review/` | `harbor check` report |

## Development log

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
