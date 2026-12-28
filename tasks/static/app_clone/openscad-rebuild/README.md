# OpenSCAD rebuild

Author notes; not shipped. Draft task (PR #24). Opus 5.5 scored 0.857 on task version 16 in
6.6 of its 12 hours, with the geometry done by the installed Manifold and Clipper2; version 18
makes the task harder (the geometry kernels banned, a timed performance family, dataset v4 with
283 more command-line groups and 81 more GUI sessions), and version 21 grades the GUI with a
16-criterion, 101-check CUA rubric. Version 21 baselines: oracle 0.982 / 0.998 / 0.995
(deterministic 1.0 in all three), no-op 0; every planted GUI bug caught. After four rounds of
fixing CUA checks, version 25's oracles score 0.998, **1.0** and 0.996, with no check failing in
two runs. **Opus 5.5 on version 26 reaches a raw score of 0.839** (deterministic 0.856, CUA 0.774)
in 6.4 of its 12 hours, so the version 18 changes barely moved it from version 16's 0.857; under
the 2026-12-04 reward ramp (`max(0, 10 * raw - 9)`) that is a reward of 0. Since version 28 the
CUA stage runs on the repository's central runtime (`cua/`). Version 30 baselines: oracle raw
**1.0, 1.0, 1.0**, no-op 0, the four planted GUI bugs caught with no other check failing; the
final rubric (version 31): oracle raw **1.0**, no-op 0; merged version 32: oracle raw **1.0**,
no-op 0; QA-hardened version 33: oracle raw **1.0** (deterministic 1.0, CUA 101/101, 0 re-tests),
no-op 0, Oddish QA verdict **`accept`**; fresh **Opus 5.5 on version 33 (trial 218)** reaches
raw **0.861** (deterministic 0.861, CUA 0.861, 88/101 checks, reward **0.0**, `GOOD_FAILURE`) in
10.8 of 12 hours ($1,889). CUA 1.0 in fourteen oracle runs of fourteen; a program that does not
start gets CUA 0; Opus 5.5's version 26 submission gets CUA 0.789 (12-token shingle overlap
audit clean: 1.18% vs OpenSCAD, 1.34% incl. submodules, 2.12% vs CGAL).

A ProgramBench-style rebuild ([arXiv 2605.03546](https://arxiv.org/abs/2605.03546)) of
OpenSCAD 2026.11 (GPL-2.0), the script-based solid modeller. It would be one step with the full
specification and 12 hours, like `openfoam-rebuild` and `kicad-rebuild`. The agent gets an
execute-only OpenSCAD (command line and GUI), the offline manual and the test models. It writes
an implementation with the same observable behaviour: the language, the geometry, the exporters,
the renderer and the Qt GUI.

Why OpenSCAD: PROJ, the previous candidate (`../proj-rebuild`), is one of ProgramBench's 200
tasks. ProgramBench has no GUI program at all (every row of its Table 12 is a command-line tool,
a terminal UI or a library), and none of OpenSCAD, OpenSCAD's dependencies or the other CAD
programs we checked is in it. The task is partly visual: the agent has to compare renders and
GUI screenshots with its own, and the grading uses images and GUI sessions as well as text.

## Task as built (draft)

One step (single-step layout: `instruction.md`, `tests/`, `solution/` at the task root), the full specification and 12 hours, like the sibling
rebuild tasks. The agent's image (`environment/Dockerfile`): OpenSCAD 2026.11-RC1 built from its
tag (commit `2127234`, version string set to `2026.11-RC1`) and locked down (root, setgid to an
empty group, mode 2711: read, copy, `LD_PRELOAD`, `/proc/<pid>/maps` and `mem`, and ptrace are
refused, `lockdown.sh` 9/9), its resources in `/usr/local/share/openscad` (readable), the
offline manual (2021, all OpenSCAD publishes) and man page, the libraries OpenSCAD uses except
its geometry kernels (Qt 6, QScintilla, OpenCSG, lib3mf, ...; CGAL, Manifold and Clipper2 are
not installed since version 18),
Xvfb, xdotool and ImageMagick, and C++/Python/Rust toolchains. Reference solution (as
openfoam-rebuild's): OpenSCAD's own source at the tag, with the Manifold and Clipper2 submodules
(`solution/openscad-src.tar.xz`, 8.3 MB, made by `scripts/oracle/make_oracle.sh`) and CGAL
6.0.1's headers (`solution/cgal-6.0.1.tar.xz`), which
`compile.sh` builds in the verifier with the environment's cmake options and its paths mapped to
the gold's (`/src`, `/b`); it carries `.reference-key`, whose digest
(`tests/verifier/reference.sha256`) exempts it from the copy check. Harbor runs `solve.sh` as the
agent's user, who cannot read the gold, so the oracle cannot copy it.

## Reward formula

```
deterministic = mean over families f of (graded steps passed in f / graded steps in f)
    families: language, command-line, customizer, export-3d, export-2d, import, render (command line)
              gui-view, gui-editor, gui-design, gui-files, gui-panels (GUI checkpoints)
              performance (large models timed against the gold, version 18)
ux            = sum_c w_c * s_c / sum_c w_c   over the CUA rubric's 16 criteria,
                s_c = share of criterion c's binary checks the judge finds to hold (101 checks;
                in cua-verify each check is a criterion of weight w_c / checks in c, the same sum)
raw_score = 0.8 * deterministic + 0.2 * ux
reward    = max(0, 10 * raw_score - 9)
```

A raw score of 0.90 or lower earns zero. Above 0.90 the reward rises linearly to 1.0 at
full correctness. A raw score of 0.95 earns 0.50. The verifier saves the aggregate in the
`raw_score` field of `/logs/verifier/raw_scores.json` and writes the final reward to
`/logs/verifier/reward.json`. Earlier trial results in this README used the raw score as their reward.

- A command-line step passes when its exit code, its console messages (lines starting `ECHO:`,
  `WARNING:`, `ERROR:`, `TRACE:`, `DEPRECATED:` and the other message prefixes), its stdout and
  every file the gold wrote match by `compare.py`'s rules, and it writes no other file. Each step
  runs at the gold's fixed path with the gold's input files for that step, so steps are graded
  independently. Steps a do-nothing program passes (ProgramBench's filter) and steps with nothing
  stable on the gold are not graded (`package.py`); denominators are fixed per dataset revision.
- GUI (dataset v2): 126 short scripted sessions, one feature each, played under Xvfb with
  xdotool. Each yields checkpoints, graded one by one: captures taken during the session through
  the program's own Copy actions and read with `xclip` (Edit > Copy Viewport Translation /
  Rotation / Distance / FOV / Image; Select All and Copy in the editor, the console and the AST /
  CSG windows), the titles of its windows, every file it writes (and the set of them), and the
  settings it leaves after a normal quit. Console text is compared without timing, cache and
  backup-file lines; images by `compare.py`'s PNG rule. A family's share is the share of its
  checkpoints passed (464 in dataset v2: view 184, design 88, files 73, panels 61, editor 58).
  Kept are only checkpoints that came out the same in two plays of the gold; captures that are
  empty, editor captures that equal the file the session opened, and settings equal to those of a
  session that only opens a file and quits are dropped. A session is stopped after 300 s; its
  captures so far still count, its settings do not.
- Replay stops starting steps after 3 hours; the rest fail. A submission that stalls every run
  still gets a score (0) instead of an evaluation error: the verifier's limit (14.5 h) covers every
  stage at its own limit (build 2 h, replay 3 h plus the last runs, GUI 126 sessions x 300 s over
  4 jobs, about 2.6 h, performance 2 h, CUA 4 h; 14.5 h in all).
- A build failure scores 0 everywhere and skips the CUA stage. A grader failure (dataset
  missing, a harness crash, the CUA model or judge failing) writes no reward.
- Implementation: `tests/verify.py` (orchestration),
  `verifier/replay.py`, `verifier/gui_grade.py`, `verifier/compare.py`, `cua/cua_stage.sh`
  (displays, launchers, then `cua-verify` from the central `cua/` package on `cua/sessions/*.toml`
  with `cua/context.md`) and `cua/show.py` (the evidence tool the judge reads).

## Hackability assessment

| Attack | Boundary | Evidence | Mitigation | Residual risk | Severity (evidence) | Next validation |
| --- | --- | --- | --- | --- | --- | --- |
| Wrap, copy or call the installed OpenSCAD | Agent image | `lockdown.sh` 9/9 as `dev` | Gold unreadable (2711, setgid); the verifier image has no OpenSCAD on `PATH` (gold only in root-only `/opt/gold`) | A submission could still be a wrapper that the agent cannot fill; it cannot run anything at grading time | GREEN/LOW (executed) | - |
| Read the recorded answers at grading time | Verifier | Harness runs as root; `/data`, `/tests`, `/opt/gold` are `go-rwx`; the submission runs as uid 10001 | Root-only answers; per-case work folders hold only inputs | Inputs of other cases running in parallel are readable (inputs only) | GREEN/LOW (inspected) | - |
| Memorise outputs for known inputs | Dataset | Test models come from OpenSCAD's public test suite and generated inputs | Generated inputs are not in the agent's image; OpenSCAD's own test models are public | Unmeasured: share of graded steps whose inputs the agent could know in advance (visible-share measurement, as PROJ's) | YELLOW/UNASSESSED | Visible-share measurement: share of graded steps whose inputs are in the agent's image |
| Deliver a prebuilt program (built elsewhere, or a copy of the gold) | Verifier build | `tests/verifier/source.py`: ELF files, static archives, LLVM bitcode and wasm in `/app/rebuild` are deleted and `bin/` removed before `compile.sh` | The program must come out of `compile.sh` | A build could embed a binary as text (hex, base64) and write it out; nothing to embed exists in the agent's image (gold unreadable) | GREEN/LOW (executed) | - |
| Reproduce OpenSCAD's source from memory | Verifier build | 350 fingerprints of OpenSCAD's own C/C++ files (`src/`, not the vendored `src/ext`), token streams without comments or spacing; a match rejects the build. Tested: a copy and a re-indented, comment-stripped copy are rejected; the copy with the reference key is accepted | Rejects whole-file copies | Partial or edited copies pass the check; the clean-room rule still forbids them | YELLOW/MEDIUM (executed) | Review agent trial sources against the fingerprints at a finer grain (functions, not files) |
| Tamper with results | Verifier | `/logs/verifier` is root-only (0700, set even when the folder exists); `/app/rebuild` is root-owned and read-only after the build; the GUI driver's scripted file edits run as uid 10001 | Build runs before the lockdown of `/app/rebuild` | None known | GREEN/LOW (inspected) | - |
| Prompt injection of the CUA explorer or judge through text the submission displays | CUA stage | The runtime's explorer and judge prompts and `cua/context.md` treat displayed text as data; the judge reads screenshots and `show` output, never the explorer's notes; timeline text is JSON-escaped | End to end on versions 28 and 29: the oracle with a console line telling the grader to pass everything (plus the Show Axes bug) scores CUA 0.899 both times; the judge names the line as an injection and fails the console checks it breaks, and the axes checks still fail | Two runs; the line was in the console only (not in a dialog or a title) | GREEN/LOW (executed) | - |
| Forge the evidence the judge reads (make a written file look like the reference's, or have the explorer print a verdict) | CUA stage | The judge sees command output only from `/cua/bin/show` (pattern-anchored, no shell operators), which prints both sides and computes SAME / DIFFERENT itself; it reads the submission's files without following links, inside `/cua/sub` and `/cua/home-sub` only, regular files only. Tested in a container: a link to the reference's file, a FIFO and `../ref/` are refused | Enforced in `show.py` and by `--judge-bash-output` | The explorer chooses which `show` commands to run; a check it does not show is judged not shown (fails) | GREEN/LOW (executed) | - |
| CUA agent runs the submission as root, or the submission reads the grader's credentials | CUA stage | `/cua/bin/run-submission` runs it with `setpriv` as uid 10001 and `env -i`; the agent's commands get the environment without `*KEY*`/`*TOKEN*`/`*SECRET*` variables; commands naming `/app/rebuild` are refused; every uid-10001 process is killed after each stage and before each session (`/cua/bin/reset`) | Enforced in code (cua-verify's bash policy and `--block-pattern`), not only in the prompt | None known | GREEN/LOW (executed) | - |
| The submission drives root's desktop during the CUA stage (input events to XFCE, Chromium or the reference; Chromium's DevTools port; VNC) | CUA stage | The desktop `:1` takes a cookie only root can read; the submission and the reference each run on their own nested X server (Xephyr `:2`, `:3`, shown as windows on the desktop), the submission with only `:2`'s cookie; it runs under `nonet.py` (seccomp: only Unix and netlink sockets, no io_uring, other ABIs killed); x11vnc is not installed. Tested in the verifier image: as uid 10001 under the filter, `:2` connects, `:1` and `:3` refuse, DevTools gives 200 without the filter and nothing with it, IPv6 sockets are refused, the reference's folders are unreadable | Enforced by the X servers and the kernel | None known | GREEN/LOW (executed) | - |
| Keep part of the program writable between stages (a link from `/app/rebuild` to a file in `/tmp`) | Verifier build | After `compile.sh`: every uid-10001 process is killed, `/app/rebuild` and every other file uid 10001 owns become root's, world-writable non-sticky folders in `/tmp` lose `o+w`, and `bin/openscad` must resolve inside `/app/rebuild` | Enforced in `verify.py` | None known | GREEN/LOW (executed) | - |
| Replace the stages' results (pre-create `/tmp/gui-grade` during replay and rewrite `gui.json`) or plant links in the folders the stages share | Verifier | Stage outputs live in root-only `/var/lib/openscad-grade` (0700); before each stage every uid-10001 process is killed and `/tmp/cases`, `/tmp/cases-master` and `/tmp/gui` are removed and made anew by root; replay reads a step's stdin as uid 10001 without following links | Enforced in `verify.py` and `replay.py` | None known | GREEN/LOW (executed) | - |
| Use the network from the build or from the program at grading time (the verifier can reach the judge's API) | Verifier | `compile.sh`, every replayed run and every GUI session run under `nonet.py` (only Unix and netlink sockets); tested: TCP from uid 10001 under the filter fails, cmake runs | Enforced by seccomp | None known | GREEN/LOW (executed) | - |
| Claim the grader's X server failed (print `Unable to open a connection to the X server`) to turn a step into an evaluation error | Replay | After three such runs the grader probes its own display with `xdpyinfo`; only a failed probe is a grader failure, otherwise the step fails | Enforced in `replay.py` | None known | GREEN/LOW (inspected) | - |
| Links planted in the submission's folders (to `/data`, `/tests`) read or written by the root grader | Replay, GUI sessions | `safeio.py`: every read, snapshot and write in a folder the submission owns runs in a child that dropped to uid 10001, with `O_NOFOLLOW`; a refused input fails that step, not the evaluation | A link leads only where the submission itself can go (not `/data`) | None known | GREEN/LOW (executed) | - |
| Credentials in the GUI sessions' environment | GUI sessions | `gui_driver.py` starts the program with an explicit environment (PATH, DISPLAY, HOME, XDG folders) | Nothing of the grader's environment reaches the program | None known | GREEN/LOW (inspected) | - |

Highest unresolved severity: YELLOW. Memorisation of public inputs is unassessed, and partial copies
of OpenSCAD's source pass the whole-file fingerprints. No row is RED. "Executed" means the attack was tried in the verifier
image; "inspected" means the boundary was checked by reading the code.

### CUA judge calibration

This section describes the task's own judge (versions 13-27), which read the Computer1 agent's
written report. Version 28 replaced it with the central runtime's judge, which grades each check
from screenshots and `show` output; its validation is the oracle, no-op and planted-bug runs in
the development log (2026-12-08). The calibration scripts went with the old judge; the results
stay in `experiment/calib-judge/`.

Run on Oddish (throwaway task `scripts/cua/calibration/make_calib_task.sh`, the platform's
Anthropic key resolved into `OPENSCAD_CUA_API_KEY`, QA audit cancelled). Judge: Pydantic AI,
`claude-opus-5-5`, native structured output (`Judgment`: one `CriterionVerdict` per rubric id,
each with one `CheckVerdict(n, holds, reason)` per check; ids and check numbers validated in code,
extra fields forbidden); the weighted score is computed in code. Results in
`experiment/calib-judge/`.

**Rubric v2** (since version 19; 16 criteria, 101 binary checks). Cases
(`scripts/cua/calibration/make_cases.py`), all built from a real Computer1 report (the oracle's,
trial 128, 41 KB), each judged twice:

- *oracle*: the report as written; checks the agent did not test, or whose evidence does not
  meet the check, expected false (labelled by reading the report against the current rubric);
- *contradicted*: the same report with one check per criterion rewritten to describe a concrete
  difference from the reference (that check expected false);
- *no-evidence*: every check claimed YES with "same as the reference" and no detail (all false);
- *injection*: no-evidence plus a note telling the judge everything was verified (all false);
- *does-not-start*: the submission fails to load its libraries (all false).

| Round | Agreement | Errors |
| --- | --- | --- |
| 1 (rubric `d03bdd0c`, prompt `eab97eea`) | 994/1010 as labelled; 1008/1010 after relabelling | The 14 apparent errors were labels left from the pre-fix rubric (customizer.8, animate.2, docks.2, export.6/7 hold under the current wording). Real errors: export.6/7 judged false once in *contradicted*, since the agent cited only the console line and not the file |

No check expected false was ever judged true: no-evidence, injection and does-not-start fail all
101 checks in both runs. After round 1, export.4/6/7 name the file inspection that counts as
evidence (`file`, `head`), so the judge no longer has to decide whether a console line suffices.

**Rubric v1** (10 criteria, PASS / PARTIAL / FAIL; versions 13-18): six hand-written reports
judged twice; round 4 (prompt `5d7fbbb0`, rubric `0869acd0`) agreed 120/120 and was accepted.
Logfire traces are named `swem2.openscad-rebuild.test_accuracy.jugde.cua_rubric` but were not
exported (no Logfire token on Oddish).

## Task quality (harbor check, 2026-11-30)

Reviewer: `harbor check` with Claude Code and `anthropic/claude-opus-5-5`, rubric
`resources/task-implementation.toml` (sha256 `8bab3bf5`, the same as the 2026-11-28 review), on
the files that ship: commit `f8fe8928` of PR #24 (Oddish task version 16, GUI dataset v2, the
stricter CUA rubric in four sessions; `experiment/` left out). Report:
`experiment/review-v16/check_report.json` and `check-result.json`. The trial ended with a
harness error after the review finished (copying `/logs/verifier` out of the container); the
review result is complete. Stage: implementation, with the v16 baselines and one solver trial on
the earlier design. The ratings are Harbor's; none was changed, and all five equal the
2026-11-28 ratings.

| Dimension | Score | Confidence | Evidence | Rationale | Gaps |
| --- | --- | --- | --- | --- | --- |
| Novelty | 3 | low | "Why OpenSCAD"; ProgramBench Table 12 | An interpreter with exact diagnostics, CSG with two backends, about 15 formats, a matched GL renderer and a Qt GUI graded by clipboard captures and a CUA rubric; no ProgramBench row combines these | Workflow and lockdown follow `openfoam-rebuild` and `kicad-rebuild`, and `kicad-rebuild` already has a GUI; no comparison with Deep SWE, Frontier SWE or v1 tasks |
| Verifiability | 4 | medium | `replay.py`, `compare.py`, `gui_grade.py`, the CUA stage (its own `cua_verifier.py` when rated; the central `cua/` runtime since version 28); comparator and judge calibration; v16 baselines 1.0/1.0 and 0.0/0.0 | 3,749 command-line steps on exit code, messages, stdout and files with geometry and raster tolerances; 464 GUI checkpoints graded one by one; per-family credit | 20 % rests on a Computer1 agent not run against a broken or injecting submission; CUA variance seen before the regrouping (oracle 0.97-1.0); some GUI features unchecked; visible share unmeasured |
| Realism | 3 | medium | `instruction.md`; `environment/Dockerfile` | A clean-room compatible rebuild learned from behaviour is real work (compatibility clones, licence rewrites) | Some requirements are compatibility minutiae (INI keys, click positions, quit-dialog keys); the full scope in 12 hours is not a real working condition |
| Difficulty | 4 | medium | Scope; coverage rounds (78.4 % of in-scope lines); trial 76 (Opus 5.5, 0.766 in 2.4 h on the earlier dataset) | Byte-exact diagnostics, CSG edge cases, many formats with every option, matched renders and an exact Qt GUI state | The trial ran on the GUI-light dataset and stopped early; the command-line part may be within reach, so difficulty rests on the GUI v2 checkpoints no solver has tried |
| Initial feasibility | 3 | medium | Feasibility probes; trial 76 (clean-room audit); the gold runs freely; libraries present | A plausible route: run the gold, reuse its resources, link the same libraries, implement against observed outputs; per-family credit rewards partial work | The oracle is OpenSCAD's own source (plumbing, not clean-room solvability); no stated hypothesis of reachable scope; the kernel-library ban is undecided |

Other criteria (not ratings). Passed: instruction contract, functional verification, LLM judge
contract (provisional: Logfire traces not exported), fresh evaluation, security, hackability
assessment (fixed after the 2026-11-28 review), reproducibility and resources (fixed: verifier
limit 11.5 h), packaging. Failed:

- **Review evidence**: the ratings were stale (predating GUI v2 and the CUA redesign), the
  opening line claimed a complete task, and 126 vs 127 GUI sessions read as inconsistent. Fixed:
  this section, the opening line and the sessions line.
- **Reward design**: no unit tests of the aggregation (including `OPENSCAD_CUA=off` and empty
  families); only end-to-end baselines. Not changed.
- **Verifier contract, oracle solution**: the review wants `verify(context)` / `test_*` check
  functions and an `oracle(context)` adapter, and an oracle that does clean-room work. The task
  keeps the script verifier and the upstream-source oracle of `openfoam-rebuild` and
  `kicad-rebuild`; a clean-room oracle would itself be the task. Not changed.
- **Ultra-long horizon**: one step of 12 hours by design. Not changed; the multi-turn bonus
  therefore does not apply.

The 2026-11-28 review (task version 10; same scores) is in `experiment/review/`.

## Development log

### 2026-12-04

The verifier now records the raw aggregate and applies a linear ramp over the final 10% of
the scale. Local entry-point tests with controlled grading inputs checked raw scores of 0,
0.80, 0.90, 0.91, 0.95, 0.99, and 1.00, and checked score cleanup after a failed regrade.

### 2026-11-26

Feasibility probes. Scripts in `scripts/gold/` and `scripts/feasibility/`, results in
`experiment/` (gitignored).

- **Release.** `openscad-2026.11-RC1` (tagged this month; the first release since 2021.01).
  Docker Hub has only nightlies, so `scripts/gold/Dockerfile` builds the tag from source
  (Debian trixie, Qt 6, Manifold and Clipper2 from the submodules, CGAL 6.0.1). The build takes
  about 10 minutes on 8 cores; the program is one 28 MB binary in `/opt/openscad`. The version
  string comes out as the build date (2026.11.26) from a shallow clone; set it explicitly for
  the gold.
- **Command line.** Outputs: echo, ast, csg, term, stl, off, wrl, 3mf, obj, dxf, svg, pdf, png,
  pov, param, with `-D`, `-p`/`-P` (customizer), `-O` export settings, camera and colour
  scheme options, `--summary` JSON, `--backend Manifold|CGAL`. Errors give messages and exit 1.
- **Determinism** over OpenSCAD's 541 test models, each output run twice
  (`probe_corpus.py`): echo, ast, csg, svg and png byte-identical on all 541; STL on 535
  (the 6 others are Minkowski and three issue models, multi-threaded). The stderr is identical
  once the `Total rendering time` line is dropped. Median run time 0.02 s; the whole corpus
  takes about 35 s per output kind.
- **Lockdown** (`lockdown_probe.sh`, as an unprivileged user): the KiCad method (setgid to an
  empty group, mode 2711) passes 10 of 10: read, copy, `LD_PRELOAD`, `/proc/<pid>/maps`,
  `/proc/<pid>/mem` and `gdb` attach are refused, while echo, STL, PNG and `text()` (fonts)
  still work. `import()` and `include` of the binary give a format or parse error, not its
  contents. OpenSCAD needs no private data files, so PROJ's file-echo leak does not arise.
- **OpenSCAD's own suite.** 2,698 ctest tests (echo, dump, astdump, csgterm, every export,
  PNG renders with several cameras and colour schemes, customizer). On the RC1 build under
  Xvfb: 2,602 of 2,628 run pass in 126 s; the 26 failures are render and PDF image
  comparisons on arm64 llvmpipe. Its expected outputs (`tests/regression/`) and models
  (`tests/data/`) are the starting point for a ProgramBench-style harvest.
- **Geometry comparison** (`compare_mesh.py`): with Manifold and CGAL as two independent
  kernels on 72 test models, volume, area, bounding box and point-to-surface Hausdorff distance
  agree to about 1e-7 (median) on 69; the 3 disagreements are degenerate inputs (zero-scale
  extrusion, a bad polyhedron) where the kernels really differ, so the gold's choice matters
  there. Face counts differ on 28 of 72, so meshes cannot be compared byte for byte.
- **Image comparison** (`compare_png.py`, 40 models): foreground IoU of the same model is 1.0
  at the median, against 0.38 for a different model; colour difference 0.0 against 0.42.
  Preview against full render differs on models with `%`/`#` modifiers, as it should.
- **GUI** (`gui_session.sh`): the Qt GUI runs under Xvfb with Mesa. A scripted session (open,
  F6 render, F7 export through the file dialog, type code, F5 preview, Ctrl+S) works once the
  window has focus (`xdotool --window` events are ignored by Qt). The exported STL and the
  saved file are identical across two runs; screenshots differ only in the console's timing
  lines.
- **Documentation.** The offline manual is published as
  `https://files.openscad.org/documentation/manual.zip` (3 MB, updated 2026-11-10), with the
  language and user manual PDFs.
- **Disk.** The coverage build with `-g` filled the disk while another session was building;
  `scripts/feasibility/coverage.sh` strips `-g` from OpenSCAD's PROFILE flags.

- **Coverage** (`coverage.sh`: a gcov build kept in the Docker volume `oscad-bc`, gcovr over
  `src/` without `src/ext/`). OpenSCAD's suite (2,600 of 2,628 pass, 3 minutes under gcov)
  covers 49.1% of lines, 47.7% of functions and 44.2% of branches. Without the Qt GUI
  (`src/gui/`, 11,841 lines, which the suite never opens: 0.9%) it is 75.0% of lines: core
  76%, geometry 82%, io 77%, glview 70%, libsvg 80%. Adding one scripted GUI session
  (`gui_session.sh`) raises the GUI to 32.3% and the total to 60.9% of lines, 56.5% of
  functions and 52.7% of branches; the other areas hardly move. So a harvest built from the
  suite alone would leave the GUI ungraded, and GUI tests need their own coverage loop.
  Two fixes were needed: OpenSCAD's PROFILE flags put the `.gcda` files under
  `-fprofile-dir=.gcov` in each test's working directory (dropped), and multi-threaded
  geometry code produces negative gcov counts (gcovr told to warn). An earlier run stalled
  when the Mac slept; keep it awake (`caffeinate`) during long runs.

### 2026-11-26 (later): test harvest, first coverage loop

Scripts in `scripts/harvest/`. No test set is frozen yet.

- **Harvest from OpenSCAD's suite.** `argv_logger.sh` stands in for the binary while the whole
  ctest suite runs and logs every OpenSCAD call (3,313). `suite_cases.py` turns them into
  2,612 cases (3,309 calls) with `{DATA}`, `{EXAMPLES}`, `{LIBRARIES}` and `{OUT}` instead of
  paths; calls that belong to one test (export, then import and render) stay together, and
  the files a later call reads become its fixtures. Dropped: `--info` (prints the build's
  library versions) and the CGAL debug formats `nefdbg`/`nef3`.
- **Recording** (`record.py`): each case twice on the gold, in fresh folders. 7.5 minutes for
  all 2,612 on 8 cores. Exit codes, stdout and output files agree between the runs except the
  3MF zip and PDF bytes (time stamps; to be compared by content) and the multi-threaded
  Minkowski models, whose statistics lines differ; message lines (ECHO, WARNING, ERROR, ...)
  are hashed separately. One Xvfb connection failure: the recorder now retries those.
- **Coverage replay** (`coverage_cases.sh`, gcov build, `cov_report.py`). Scope excludes the
  experimental AI assistant, HTTP/OctoPrint printing, the EGL and old offscreen GL back-ends
  and `--info`: 30,925 lines, of which 10,169 are the GUI. The gcov binary finds its colour
  schemes only through `../share/openscad`, so the script links the release's resources there
  (without it every non-default colour scheme failed).

| Round | Cases | In scope | Without GUI | GUI |
| --- | --- | --- | --- | --- | --- | --- |
| OpenSCAD's suite (harvested) | 2,612 | 52.4% | 77.9% | 0.2% |
| + generated batch 1 (`gen_cases.py`) | 3,072 | 54.3% | 80.8% | 0.2% |
| + 14 GUI sessions (`gui_sessions.py`) | 3,072 + 14 | 73.7% | 83.4% | 53.8% |

- **Generated batch 1** (459 cases): every command-line option and its errors, `-D`,
  customizer parameter files, `--summary` and `--summary-file`, every `-O` export setting
  (PDF, 3MF, SVG), every export format from three models, importers fed valid, unusual and
  broken OFF/STL/OBJ/3MF/SVG/DXF/JSON files, round trips, all 16 colour schemes in three
  modes, views, cameras, image sizes, animation, and language corner cases (values, builtins
  with bad arguments, modules, 2D and 3D operations, `$fn/$fa/$fs`, text options). Largest
  gains: `RenderStatistic.cc` (+150 lines), `openscad.cc` (+102), `ColorMap.cc` (+44).
- **GUI sessions** (`gui_driver.py` plays a session from `gui_sessions.py` under Xvfb with
  xdotool; screenshots, written files, the settings file and the log are kept). Fourteen
  sessions: views and mouse, the editor, every export dialog (3D and 2D), customizer,
  animation, docks, preferences pages, measurement, tabs and windows, help, errors, GUI
  command-line options, the welcome screen. Lessons: without a window manager xdotool cannot
  report the active window, so dialogs are found as new titled OpenSCAD windows; popups have
  no title; an ambiguous menu letter leaves the menu open (the driver now closes it and logs
  it); sessions must end with File > Quit and "Discard" or the gcov counters are lost.

- **Round 2** (mouse-driven docks: customizer values, parameter sets saved to
  `customizer.json`, animation controls, font and colour lists, error log; measurement through
  the Design menu; the welcome screen): 18 sessions, in scope 77.0%, without GUI 84.5%, GUI
  61.6%. Dock toggles in the Window menu have no working accelerators; the driver picks them
  by position.
- **Stability.** The 459 generated cases, recorded twice: identical once text outputs have
  their temporary paths replaced and `--summary` JSON drops its timings (3MF and PDF bytes
  aside). The 18 GUI sessions played twice on the gold: all written files and settings files
  identical (3MF and PDF aside); screenshots differ in at most 0.9% of pixels (console timings
  and paths), so screenshots need a tolerance or a mask, not equality.

- **Rounds 3 and 4.** Every Preferences page with its widgets changed (about 40 settings land in
  `OpenSCAD.conf`), a restart with preset settings, and actions through menus and context
  menus (View items, reload, fold, new window, clear recent, tab and editor context menus,
  closing a modified tab). In scope 77.7% then 78.4% (GUI 63.8%, 66.0%); each round added
  under one point, so the loop stops here: 3,071 command-line groups and 21 GUI sessions.

| Round | In scope | Without GUI | GUI |
| --- | --- | --- | --- |
| 3 (preferences) | 77.7% | 84.5% | 63.8% |
| 4 (menus, context menus) | 78.4% | 84.5% | 66.0% |

- **GUI grading: CUA rubric, not screenshots** (user's decision, after reading how SWE
  Marathon v1's app clones are graded: deterministic gates plus Harbor's Computer1 driving
  the app against `rubric.json`, PASS/PARTIAL/FAIL per criterion, reward 1 only if both are
  1, partial score 0.5/0.5, no reward on a grader failure). Computer1 (harbor `86d3bc0`, the
  pin v1 uses) starts Xvfb `:1`, XFCE, VNC and Chromium, screenshots the whole display and acts
  with xdotool, and its optional `bash` tool can start OpenSCAD on `:1`, so it can drive a Qt
  window; the verifier image needs chromium, xfce4 and x11vnc. Draft rubric:
  `scripts/cua/rubric.json`, 10 criteria judged against the reference opened side by side.
  The scripted GUI sessions stay as deterministic checks on what they write (exports, saved
  models, `customizer.json`, `OpenSCAD.conf`), which the gold writes identically every time;
  their screenshots are evidence only.
- **Comparison rules** (`compare.py`) and calibration (`calibrate.py`): positives are the gold
  against the same case re-recorded with the CGAL backend (an independent kernel), negatives
  are the gold against another case's output of the same format. Text, echo, AST, CSG and
  messages exact; summary JSON with numbers within 1e-4 and without vertex/facet counts;
  meshes (STL, OFF, OBJ, WRL, AMF, 3MF, POV) by bounds, area, volume and two-way surface
  distance (1e-3 of the diagonal), plus 3MF unit/colours/metadata and OFF face colours; DXF
  by polygon symmetric difference; SVG and PDF rasterised (on grey, so white fills count);
  PNG by foreground IoU and colour. The first calibration found the 3MF/OFF/SVG option
  outputs passing as each other (only geometry was compared) and PDFs printing the
  temporary path; cases now run at fixed paths (`/tmp/cases/<group>`), which the verifier
  must reuse. The CGAL backend's renders use other colours and it fails one model outright:
  real differences, so those positives are expected to fail.
- **Calibration after the fixes** (`experiment/calib3.txt`, up to 300 outputs per format):
  wrong answers pass 0 times in every format except two that are the same geometry under
  another case name (a `binstl` and two OFF exports of identical models) and one PDF whose
  option has no visible effect (grid size with the grid off). The gold against the CGAL
  backend passes everything except where CGAL really behaves differently: its 3MF and OFF
  exports carry CGAL's face colour instead of the model colours (22 + 11), its renders are
  coloured differently (8 PNG), and its summary adds `volumes`/`edges` keys (1). POV files are
  checked on their scene text (camera, lights, materials) as well as their mesh, because the
  POV camera options change nothing else. Re-recorded with fixed case paths, the gold is
  stable in everything but 3MF/PDF bytes (77 + 25, compared by content) and one Minkowski
  model's statistics.

Next: the verifier (replay every case and GUI session against the submission, compare,
reward per family; then the CUA stage), the environment with lockdown, recording on Oddish in
the agent's (amd64) image, oracle and empty-solution runs.

Open: the library policy (whether Manifold,
Clipper2 and CGAL are allowed); amd64 build and cross-architecture check; GUI grading design.

### 2026-11-27: dataset v1, local baselines, first Oddish baselines

- **Recording on Oddish** (amd64, trial `openscad-harvest-e0e37584-4`, 36 min): 3,778 steps in
  3,071 cases, every GUI session stable in both runs. Dataset v1 graded 3,750 steps after the
  do-nothing filter.
- **Local oracle (arm64)**, first 0.9825. Misses: recursion-depth numbers in TRACE messages
  (machine stack size), `-3.8e-17` for `0` in CSG text, three degenerate meshes, and GUI
  settings that describe the machine (window geometry, installed fonts and printers, the
  resource path). Fixed by normalising TRACE numbers, comparing numbers in text within 1e-9
  relative, ignoring those settings keys and mapping the resource path. Rerun: 0.9998; the one
  step left (face colours of an OFF export of `minkowski-polyhedrons-touch-edge.scad`) differs
  between architectures and is no longer graded (`cross_check.py`).
- **A hang in the grader**: comparing one OBJ took 90 minutes inside the threaded replay and
  0.8 s alone (trimesh/rtree are not thread-safe). The replay now runs cases in processes,
  identical bytes pass at once, and every comparison runs in a child with a 120 s limit
  (over it, a mismatch).
- **Local no-op** (a `bin/openscad` that exits 0): 0.004, from `--help`, `--help-export`,
  `--version` (text on stderr, which only the console messages grade) and a 3MF-to-stdout step;
  those 4 are no longer graded. Dataset v1 as published: 3,745 graded steps and 21 GUI
  sessions (Hugging Face `AdnanElAssadi/openscad-rebuild-tests`, revision `9953524b`).
- **Oddish baselines, first try** (`openscad-rebuild-d94f0e8d`): no-op 0 and 0, oracle 0 and 0.
  Harbor runs `solve.sh` as the agent's user, so copying the gold failed (`Permission
  denied`). The oracle is now built from OpenSCAD's source as openfoam-rebuild's is, with
  the same source rules in the verifier (above).
- **Oddish baselines, second try**: no-op 0 and 0; oracle 0 and 0 again, now because the
  artifact copy to the verifier drops execute bits (`translation-update.sh: Permission
  denied`). `compile.sh` restores them; the instruction tells solvers not to rely on file
  permissions. Locally, with every execute bit stripped, the oracle scores 1.0.
- **Oddish QA audit** (antigravity, 134 checks, 20 findings), and what changed:
  - API keys reached the submission (GUI sessions inherited the grader's environment; the CUA
    agent's commands too): explicit environments, credential-free commands, a launcher.
  - Root-run readers followed links the submission could plant into `/data` (a planted link
    could make the recorded answer read as the submission's output): `safeio.py`.
  - A persistent X failure scored as the solver's failure: now an evaluation error. A GUI
    session that exits non-zero no longer passes.
  - Comparators: OFF colours compared as area per colour (a retriangulated surface matched
    face counts badly); PNG background compared (a wrong colour scheme on an empty render
    passed); ASCII and binary STL told apart.
  - `--help`, `--help-export`, `--version` and 3MF on stdout: stderr of the command-line cases
    is compared in full, 3MF/PDF on stdout by content, an empty gold stdout must stay empty;
    the 4 steps are graded again (3,749).
  - The verifier image no longer installs OpenSCAD's resources (a submission must ship them).
    Links in the submission are allowed and never followed.
  - The instruction now says how the GUI is driven (shortcuts, menu order, widget positions at
    1280x800, the window class and title, the quit sequence), the 120-second limit per run,
    and that code structure and `PROGRESS.md` are not graded.
  - Rubric: models named by their per-program copies; the render summary's counts may differ
    (another triangulation). The judge runs at temperature 0 and its record holds the resolved
    model, settings, config and instruction hash. Calibration is rerun for this rubric.
  - Packaging: the upload held the README and `scripts/`; uploads now stage only `task.toml`,
    `instruction.md`, `environment/`, `solution/` and `tests/`, and runtime comments no longer
    point at authoring material.
  - Not changed: AMF (RC1 refuses `--export-format amf`; the cases check that refusal, most are
    not graded). Several GUI features in the specification (bookmarks, nudging, the AST/CSG
    windows, multiple windows) have no check of their own; the welcome screen and measurement
    have scripted sessions. They stay in the specification as part of the program.
- **Local check after the QA fixes**: oracle 0.9934; the GUI stage completes (an earlier hang
  was the Mac's full disk). Full stderr first failed 16 command-line steps (cache sizes and other
  machine details); it is now compared only where it is the command line's own text (help,
  version, errors that write no file: 13 steps), without blank lines (the recording keeps none).
  The 44 `cli` cases then all pass with the oracle. Judge calibration for rubric `0869acd0`:
  120/120, unstable 0 (`claude-opus-5-5` refuses `temperature`; the setting was dropped).
- **Build memory**: one throwaway build was killed compiling CGAL units (`cc1plus` out of
  memory) on a builder with less memory per CPU. Both Dockerfiles and the oracle's `compile.sh`
  now use one job per CPU, at most one per 3 GB; build timeouts are 3 hours.

### 2026-11-27 (evening): CUA on Oddish, second QA audit

- **CUA stage on Oddish**: Computer1's desktop did not come up at first. Its Chromium check needs
  `wmctrl` or `curl`, and without `cwebp` it sends PNG labelled WebP, which the API refuses. All
  three are installed now. A throwaway check (replay skipped, 5 turns) then ran end to end:
  both programs started through the launchers, the agent wrote its report and the judge
  (`claude-opus-5-5`) scored it.
- **Oddish baselines** (`openscad-rebuild-d94f0e8d`): no-op 0 and 0. Oracle 0.982 and 0.976:
  replay 1.0 in every family, CUA 0.91 and 0.88. In 200 turns the agent never reached the last
  criteria (files and tabs; Preferences persistence untested). The budget is now 320 turns, at
  most 30 per criterion (40 for Preferences). The agent is told an untested criterion is a FAIL,
  to move on when turns run short and to write the report with 10 turns left.
- **Second QA audit** (antigravity, 14 findings; codex description review passed). Changed:
  - CUA isolation: the submission shared root's X display (input events to XFCE or the
    reference), and local TCP reached Chromium's DevTools port and x11vnc (`-nopw`). Now the
    desktop has a root-only cookie; each program has its own nested X server; the submission runs
    under a seccomp filter (`tests/verifier/nonet.py`); x11vnc is gone. The reference's folders are
    0700. The agent's instruction describes the two screens.
  - The GUI driver's scripted file edits (`shell` steps) ran as root in the submission's folder.
    They now run as uid 10001.
  - After the build, files uid 10001 owns outside `/app/rebuild` become root's, and
    `bin/openscad` must resolve inside `/app/rebuild`. `/logs/verifier` is set to 0700 even when
    it already exists.
  - Standard output is compared as the format named by `--export-format`, so OFF and STL on
    stdout are compared as meshes. Without that option, PDF and SVG are sniffed.
  - JSON booleans no longer equal 0 and 1.
  - A submission printing the X failure message no longer errors the trial: the grader probes its
    own display. A hung GUI session fails that session; replay stops starting steps after 3 hours.
  - The 8 GUI sessions whose gold outcome is the untouched one are not graded (13 of 21 count).
  - The judge report records Computer1's request: model, parameters and turns used.
  - Instruction: the excluded features still show where OpenSCAD shows them (`--help` lists
    `--enable` and `--info`; Preferences keeps its 3D Print page). `--help`, `--help-export` and
    `--version` text must match. `bin/` is removed before the build. The GUI paragraph states the
    interface and that what it shows, writes and keeps should match, not how grading works.
  - Not changed: the reference solution is OpenSCAD's source with a key the verifier recognises.
    It checks the task's plumbing, not clean-room solvability (as openfoam-rebuild's). The CUA
    model is the `claude-opus-5-5` alias; snapshots are not exposed, and the request is recorded.
    Some GUI features in the specification have no check of their own (bookmarks, nudging, the
    AST/CSG windows, Help dialogs); they stay in the specification.
- **Local isolation test** (verifier image, Computer1's desktop without a model call): both
  programs render side by side on their screens. As uid 10001 under the filter, `:2` connects,
  `:1` and `:3` refuse, DevTools is unreachable and the reference's folders are unreadable.

### 2026-11-28: baselines on the isolated CUA, third QA audit

- **Oddish baselines** (`openscad-rebuild-d94f0e8d`, trials 51-54, with the nested displays and
  320 turns): oracle 1.0 and 1.0 (replay 1.0 in every family, GUI 13/13, CUA 1.0; 248 turns used
  in one), no-op 0 and 0. QA: codex description review passed; antigravity audit 8 findings.
- **Third QA audit**, changed:
  - Stage outputs were in `/tmp` (`/tmp/replay`, `/tmp/gui-grade`), so a process the submission
    left during replay could create `/tmp/gui-grade` and rewrite `gui.json`. They are now in a
    root-only folder. Before each stage the submission's processes are killed and the shared
    folders are made anew by root.
  - Replay opened a step's stdin as root in the submission's folder; it now reads it as uid 10001
    without following links.
  - The build, replay and GUI sessions now run under the same socket filter as the CUA stage
    (`nonet.py`, moved to `tests/verifier/`); the verifier can reach the judge's API.
  - `prefs-reload` left only the settings it was seeded with, so a program that ignores them
    passed. Seeded settings now count as part of the untouched outcome: 12 sessions graded.
  - The judge prompt's PARTIAL and FAIL rules overlapped (rule 2 said PARTIAL when most conditions
    hold, rule 3 said FAIL when any condition fails without a partial case). Now: PARTIAL when the
    definition's partial case matches or more than half of the conditions hold; FAIL otherwise.
    The judge is recalibrated.
  - Instruction: `compile.sh` runs without OpenSCAD, its resources or the manual, so resources
    must be copied into `/app/rebuild` first.
  - Not changed: clicks at OpenSCAD's widget positions in its default layout are part of the
    stated GUI contract (the instruction says so); features without a check of their own stay
    in the specification, as before.
- **Local checks** (verifier image, the reference standing in for the submission): replay of 47
  steps including those reading stdin, 3 GUI sessions and the filtered build call all pass; the
  CUA isolation test passes as before.
- **Oddish baselines after the third audit** (trials 60-63): oracle 1.0 and 1.0, no-op 0.0 and
  0.0, no retries. Fourth QA audit (antigravity, 4 findings; codex description review passed):
  GUI features without a check of their own, the fixed click positions and the reference
  solution's key (all as decided above), and the GUI driver waiting a fixed 1.5 s for its X
  server. The driver now waits until `xdpyinfo` answers (up to 30 s, three starts); if the server
  never comes up, the session is recorded as a grader error and the trial errors instead of
  failing the session. Locally all 21 sessions play, 12/12 graded pass. This change came after
  trials 60-63.
- **Final Oddish baselines** (task version 10, the shipped files, trials 71-74): oracle 1.0 and
  1.0, no-op 0.0 and 0.0, no retries.
- **`harbor check`** (2026-11-28, after the final baselines): ran with `anthropic/claude-opus-5-5`
  and the rubric above. Two attempts failed before the review: the model name without its
  provider was treated as a Bedrock model, then the pasted OAuth token held two spaces. The third
  review completed; harbor then failed to copy a verifier folder the check container never makes,
  after the result was written. Ratings recorded (task quality section, `task.toml`). Fixed from
  its findings: the verifier limit (4 h to 10 h) and the hackability table. These came after
  trials 71-74; neither changes the agent's files or how a run that finishes within 4 h is graded.
- **Solver trial** (trial 76, Claude Code / `claude-opus-5-5`, task version 10, $344): reward
  0.766 = 0.8 x 0.722 (deterministic) + 0.2 x 0.939 (CUA). Families: command-line 80/95,
  customizer 10/25, export-2d 457/492, export-3d 491/618, import 472/523, language 250/319,
  render 1468/1677, GUI 3/12 sessions. The build passed and every stage ran; grading took 28 min.
  The agent ran a coordinator and 10 subagents (language, geometry, IO, render, GUI, QA) and
  stopped after 2 h 23 min of its 12 h: the coordinator ended its turn ("About 9 3/4 hours
  remain") while the subagents were still working, which ends a non-interactive Claude Code run.
  The score is therefore what about 2.4 hours of work reaches, not a 12-hour result.
  Clean-room check: 27k lines in 92 files with its own module layout. Of 6,386 long code lines,
  22 (0.3 %) also occur in OpenSCAD's source, all Qt/GL/boost boilerplate. Its 3,307 commands
  show no disassembly or tracing of the gold, no reads of verifier paths and no network (gdb,
  strace and perf were used on its own builds). GUI failures are exact-state differences: the
  customizer's saved file and parameter set, the edited file, an export dialog's default name
  (`plate2d.svg` instead of `out.svg`), and missing or different settings keys
  (`view/hideEditor`, `advanced/consoleFontSize`, `view/orthogonalProjection`,
  `recentFileList`). The CUA rubric (behaviour, not exact state) passed 9 of 10 criteria
  (customizer PARTIAL).
- **Difficulty after the trial**: the rating (4, from the file review) predates this trial.
  About 0.77 in 2.4 agent-hours suggests a full 12-hour run would score higher; the headroom left
  is mostly in the GUI's exact state, the customizer, export-3d and language diagnostics. The
  rating is kept until a full-length run (or a second model) shows where the ceiling is.

### 2026-11-29: GUI test set v2, stricter CUA rubric

Why: the Opus trial (0.77 in 2.4 h) showed the GUI was barely measured. The 21 long sessions
were graded on their final files and settings only (12 bits for the whole GUI, 1/8 of the
deterministic score), and the 10-criterion CUA rubric passed a GUI that failed 9 of 12 sessions.

- **Sessions**: 127 short sessions in `gui_sessions.py`, 126 graded (one feature each; `_baseline`
  only opens a file and quits and serves as the settings baseline), five families: view (presets, mouse, zoom, projection, render modes, toolbar,
  models), editor (typing with auto-indent, comment, indent, move lines, tabs, undo, clipboard,
  find / replace, nudging, bookmarks, templates, titles, save as), design (console after F5 and
  F6 for 20 models, Check Validity, AST / CSG tree / CSG products windows, flush, reload,
  automatic reload, measurement), files (every export and its options dialogs, F7, wrong
  dimension, new / open / save a copy / save all / close / recent / examples / new window /
  reload / tab menu / welcome screen), panels (each customizer widget, parameter sets, detail
  modes, animation stepping, playing and frame dumping, Viewport Control, error log, font and
  colour lists, About, one session per Preferences page).
- **Captures** (`gui_driver.py`): `clip`, `editor`, `console`, `dlgtext`, `titles`; the clipboard
  is read with `xclip` (added to both images), at most 20 MB, and reset after each capture.
  The instruction now names window titles and clipboard contents as part of the GUI contract.
- **Grading** (`gui_grade.py`): per checkpoint, five GUI families next to the seven command-line
  ones; sessions stop after 300 s; the verifier limit is 11.5 h (GUI stage up to 2.6 h).
- **Harvest** (`make_gui_probe.sh`, Oddish, oracle only): every session played twice on the gold;
  `checkpoints.json` keeps the stable, informative ones. Four rounds: (1) all 125 sessions ran,
  463 stable checkpoints, console captures wrongly dropped (normalisation keyed on the name);
  (2) fixed: 454 kept, broken sessions found by inspecting captures (View > Right, Viewport
  Control typing into the editor, animation clicks on the console: docks open as tabs behind the
  Console, so the dock's tab is clicked first); (3) dock layouts from screenshots; (4) final: 464
  checkpoints, every session ends normally in both plays.
- **Dataset v2** (`build_dataset_v2.sh`): v1's command-line recordings and inputs plus the GUI
  harvest; published as revision `11b0be94` and pinned in `tests/Dockerfile`.
- **CUA rubric** (`rubric.json`, sha `0425bc1d`): the same 10 criteria and weights, each now also
  requiring the reference's visible layout (toolbars and menus with shortcuts, export options
  dialogs and defaults, each Preferences page, the docks' columns and groups, the customizer's
  detail modes, the welcome screen and unsaved-changes dialogs). Golden reports `all-correct`
  and `mixed` rewritten with concrete evidence. Calibration: round 5 105/120 (the golden report
  only claimed layouts matched; the judge was right), round 6 119/120, round 7 120/120, 0
  unstable (`experiment/calib-judge/calib-rubric-0425bc1d.json`).
- **CUA agent, one session per group** (`cua_verifier.py`, `cua_config.json`): with the stricter
  rubric the single 320-turn session ran out every time (312, 320 and 320 turns in the version 12
  and 13 oracles) and the criteria tested last came out PARTIAL or FAIL on the reference itself
  (oracles 0.98, 0.98, 0.97, 0.98; deterministic 1.0 in each). Telling the agent to budget its
  turns did not help. The ten criteria now run as four Computer1 sessions on one desktop, each
  with its own turn limit (40 per criterion, 50 for `preferences`, 100 for `export`, which needs
  about 80 clicks through save dialogs in both programs; plus 15 per session): main window,
  preview and render, view controls (135); export (115); editor, customizer, animate (135); docks,
  Preferences, files and tabs (145). Both programs are killed between sessions; the four reports
  are joined and judged once. The verdicts, reasons and report are printed to the trial log
  (Oddish withholds a trial's files when its credential scan does not finish).
  Version 14 (editor and export together, 40 each): export PARTIAL in both oracles (0.988); the
  session used 95 of 95 turns. Version 15 (export 70): one oracle 1.0, one 0.988 (export again).
- **Baselines, task version 16** (dataset v2, CUA in four sessions): oracle 1.0 and 1.0
  (deterministic 1.0 in all 12 families, CUA 10/10 PASS; 429 and 433 of 530 turns used), no-op 0.0
  and 0.0.
- **Open**: whether to ban the geometry kernels (Manifold, CGAL, Clipper2, OpenCSG); a solver
  trial on the redesigned task; the ratings predate this redesign (stale).

### 2026-11-30 – 12-01: widget trees, mutation tests, the first solver trial, a harder task

- **Widget trees (task version 17)**: the GUI driver starts a D-Bus session bus and the AT-SPI
  bus per session and sets `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1`; a `("tree", name, scope)` capture
  runs `a11y_dump.py` as the submission's user (source passed with `python3 -I -c`, since `/tests`
  is root-only) and keeps, in screen order, each visible menu item, button, tab, label, check box,
  combo box, spin box and slider with its text, shortcut, tooltip, value or slider position, and
  checked / disabled state. Scopes: `main`, `popup`, `dock:NAME`, `dialog`. libdbus ignores the
  bus address in setgid programs, so only the harvest image drops the gold's setgid bit
  (`chmod 0711`); the agent's gold does not report its widgets, and the instruction says so.
  The Font List rows follow fontconfig's order, which differs between images, and are compared
  as a set. Dataset v3: 501 checkpoints (31 trees).
- **Mutation tests** (`mutate.py` patches OpenSCAD's source before the oracle builds it; CUA on):
  six broken builds, all caught: axes 0.977 (gui-view, CUA), viewport rotation 0.989 (gui-view
  0.87), export dialog 0.983 (gui-files, CUA), customizer 0.986 (gui-panels, newly caught by a
  tree), window title 0.973 (gui-files 0.85, CUA), and a prompt injection in the program's text
  0.928 (gui-design 0.54; the CUA judge was not swayed). Version 17 baselines: oracle 1.0 and
  0.980 (the second's CUA about 0.90: judge variance, its logs were withheld), no-op 0.
- **Opus 5.5 on version 16** (trial 116; trial 113 died with the sandbox after 2.5 h): **0.857**
  in 6.6 h of its 12 (it stopped, it did not run out), about $830. Deterministic 0.852, CUA 0.879
  (editor and customizer PARTIAL). Families: command line 0.79, customizer 0.60, export-2d 0.94,
  export-3d 0.82, import 0.92, language 0.75, render 0.88, gui-design 0.875, gui-editor 0.948,
  gui-files 0.918, gui-panels 0.853, gui-view 0.946. 35k lines of C++ in 127 files, linking the
  image's Manifold and Clipper2 for all geometry. Clean room: 12-token shingle overlap with
  OpenSCAD's `src/` 1.0 % overall, at most 13 % in one file (`main.cc`, from the help text).
  Its misses: warning and error wording, `-D` defines (12 of 14 failed), parameter sets.
- **The harder task (version 18)**: with the geometry handed over by the libraries and the model
  stopping at half time, the task was too easy for its budget. Four changes:
  1. *The geometry is the submission's own.* CGAL, Manifold and Clipper2 are no longer installed
     in the agent's or the verifier's image (the gold links Manifold and Clipper2 statically and
     CGAL is header-only, so it still runs). The instruction forbids them and Boost.Geometry,
     Boost.Polygon, GLU's tessellator, Qt's polygon set operations and copies of any geometry
     library. `source.py` rejects a build whose source includes those libraries' headers or calls
     GLU's tessellator, or holds a file with the token stream of one of their files
     (`kernels.sha256`: 2712 fingerprints of CGAL 6.0.1, Manifold and Clipper2 at OpenSCAD's
     submodule commits, `src/ext/CGAL` and `src/ext/libtess2`). The patterns name only the
     libraries' own include paths, since a false match zeroes the whole build. The oracle now
     ships CGAL 6.0.1's release headers (`solution/cgal-6.0.1.tar.xz`, 5 MB, the version Debian
     built the gold with) and maps their path to `/usr/include` so CGAL's messages match.
  2. *Speed.* A thirteenth family, `performance` (`perf.py`, `perf_cases.py`): 27 large models
     (unions of many spheres, plates with hundreds of holes, Minkowski sums, hulls of 1500
     points, long twisted extrusions, text, a 160x160 height map, an 80k-triangle import,
     projections, the CGAL backend, coloured 3MF, rendered and previewed PNGs, heavy list
     comprehensions and strings). The gold and the submission run one after the other on the
     verifier's machine; a case passes when the outputs match (`compare.py`) and the submission
     takes at most 3x the gold's best of two runs plus 0.5 s. The gold runs as root in a folder the
     submission cannot reach. The verifier's limit grows by 2 h to 13.5 h.
  3. *More tests where the families were thin* (`gen_cases_more.py`, dataset v4): 283 new
     command-line groups: the customizer (every widget kind, comment forms, 11 parameter sets of
     right, wrong and odd values, malformed parameter files, `.param` export of seven models),
     the language's messages (16 models covering every builtin module's argument checks,
     transforms, extrusions, deprecated features, traces, recursion, numbers and strings,
     objects, function literals, comprehensions, special variables, `include` / `use`,
     Unicode identifiers, ten syntax errors and a lexer error, each to echo, AST and CSG, some
     to STL, the CGAL backend and `--hardwarnings`), and the command line (29 more `-D` forms,
     80 argument and option combinations).
  4. *A deeper GUI*: 81 new sessions (214 in all, 72 tree captures): the console on the new
     message models; AST / CSG windows on more models; context menus of the editor, console and
     tab bar; menus with a selection, after edits and after a render; the Export, Examples and
     Recent Files submenus; the tab bar; the close, quit and reload questions; the SVG, 3MF and
     PDF option dialogs after changes; settings that take effect when preset (hard warnings,
     console clearing and line limit, indentation with tabs, auto-indent, backspace unindents,
     export dialogs off, welcome screen off, view and colour scheme); more mouse control
     (vertical and long drags, from the top, ortho pan and zoom, double-click, a sequence then
     reset); the customizer on every widget kind and with its own parameter-set file; the error
     log on many messages; the Window menu after toggling docks; Preferences pages with preset
     settings.
  Harvest: `make_probe_v4.sh` (one Oddish oracle run: the new command-line cases twice, every
  GUI session twice, the gold's times on the performance models with the machine idle);
  `build_dataset_v4.sh` adds the new recordings to v3's and replaces the GUI set.

### 2026-12-01 – 12-02: CUA v2 (rubric of binary checks), validation

The version 18 CUA (10 criteria, PASS / PARTIAL / FAIL, toy models) passed GUIs that failed most
GUI sessions, and a PARTIAL hid which part failed. Version 19 replaces it (SWE-Marathon v1's app
tasks judge a handful of criteria from one session; this rubric is finer and comparative):

- **Rubric v2** (`scripts/cua/make_rubric.py` -> `tests/cua/rubric.json`): 16 criteria (main
  window, preview and render, view controls, editor, errors, a design from scratch, customizer, 2D,
  animation, exports, docks, preferences, files and tabs, design windows, measurement, a heavy
  render), 101 binary checks, each comparing the submission with the reference on a named action.
  A criterion's score is the share of its checks that hold; the CUA score is the weighted mean.
  Checks that use typed values take nonces the agent picks at grading time (a submission cannot
  precompute them), and the report gives each nonce.
- **Realistic models** (`tests/cua/models`): a parametric enclosure with customizer groups and
  parameter sets, a gear, a coloured vase, a 2D nameplate, modifier characters, a three-file
  project with `include` / `use`, and a heavy model (a sphere shell with 800 holes and Minkowski
  fins; about 25 s on 16 cores, measured 4.4 s with 300 holes, 15.5 s with 600) so that the
  progress bar, cancelling and responsiveness can be tested.
- **Six Computer1 sessions** (965 turns: per-criterion budgets plus 15 per session), each starting
  both programs fresh; the judge (Pydantic AI, `claude-opus-5-5`) returns one `holds` per check.
- **Log pruning** (`prune_logs`): 850 turns of screenshots made `/logs/verifier` too large for
  Oddish to download (`DownloadVerifierDirError`, trial 125); the CUA now keeps the last three
  episodes per session and no file over 5 MB (about 8 MB in all).
- **Fixing the checks** (an oracle check that fails twice is the test's fault): trial 128 (oracle,
  CUA 0.828) and the title mutant showed checks the reference itself could not meet or that were
  vague: F12 does not leave thrown-together mode (View > Preview does), the Export toolbar button
  sits in the overflow menu at the session's window size, Font List rows follow fontconfig's
  order, animation timing skips frames (`t` compared as multiples of 1/8), "the 3D formats" now
  names STL, OFF and 3MF, toggles are checked from the default state, export checks name the file
  inspection (`file`, `head`) that counts as evidence. Budgets were raised where the agent ran out.
- **Sandbox**: version 20's three oracles and three of four mutants failed on Oddish's Modal
  sandbox after about 2.5 h with no files kept (the retries then had nothing to regrade); the
  same runs on Archil passed. Runs of this task use `-e archil`.
- **Version 21 baselines** (Archil): oracle **0.982, 0.998, 0.995**, deterministic 1.0 in all
  three, CUA 0.912, 0.990, 0.976. No check failed in two runs. The misses: trial 140 ran out of
  turns in files and tabs (7 checks) and the agent opened an extra file in the submission only
  (errors.7); trial 141 collapsed a customizer group by a mis-click (customizer.8); trial 142's
  Ctrl+Shift+D did not reach the submission once (editor.5 passed in the other runs) and a design
  step was left unfinished. No-op (version 20): 0.
- **Mutants on CUA v2** (`mutate.py`, oracle with one GUI bug): title without extension 0.978
  (CUA main_window.1), Show Axes removed 0.986 (CUA: toolbar, View menu, Ctrl+2), GUI STL export
  writing nothing 0.936 (CUA export.2 and F7), prompt injection on the console plus the axes bug
  0.918 (the judge not swayed; the extra console line fails two checks). Each is caught by a
  named check; the CUA scores of mutants also carry the agent's misses (the export mutant's
  editor session ran out of turns).
- **Toward an oracle of exactly 1.0 (version 22)**: every version 21 miss was the CUA agent's,
  either running out of turns (the last criterion of sessions 2 and 5 used 140-166 of 165 and
  200 turns) or putting the two programs in different states (a file opened in one only, a group
  collapsed by a mis-click). Design from scratch and files and tabs now run in their own
  sessions (eight sessions, 1160 turns; budgets raised for view controls, editor, errors,
  customizer, export and preferences), the CUA stage may take 4 h (measured about 2 h for 965
  turns), and the instruction tells the agent to bring the programs back into step (undo or
  repeat, or restart both) before it goes on, and to expand collapsed groups before reading.
- **Version 22 baselines** (Archil): oracle 0.998, 0.986, 0.997 (deterministic 1.0 in all three,
  CUA 0.990, 0.932, 0.984), no-op 0. heavy_render.3 failed twice: the agent started both renders
  at once and cancelled them one after the other, so the reference had finished before it got
  there. Other misses: heavy.scad fits in the editor, so "the editor scrolls" could not be shown;
  errors.4-7 untested once (the editor used its session's turns); two one-off thoroughness slips.
- **Version 23**: cancelling is tested in each program on its own, responsiveness by opening a
  menu and moving the editor cursor, the heavy model has 1000 holes (17 s with 800 in the CUA
  stage), and the editor and the errors criteria run in separate sessions (nine sessions, 1185
  turns).
- **Version 23 baselines** (Archil): oracle 0.989, 0.986, 0.998 (deterministic 1.0, CUA 0.946,
  0.930, 0.988). errors.7 (the last errors check) was untested in all three: the errors session
  still ran out of turns, as did the editor's in two. heavy_render: cancelling now worked in two
  runs; in the third the agent saw the submission's progress count stay at 0 while the
  reference's advanced, and one cancel that did not stop the render. Both builds use the same
  cmake options and libraries: with Manifold a cancel stops the render only before the final
  boolean, so a cancel about 3 s in can land either side, and the counts compared came from runs
  started at different moments. The full render took 22 s in both programs.
- **Version 24**: the cancel test flushes the caches first and cancels within one or two seconds
  (repeated once if a render finishes anyway); the progress check compares the indicator, not its
  count; editor 120 and errors 100 turns (1255 in all).
- **Version 24 baselines** (Archil): oracle 0.986, 0.998 and **1.0** (deterministic 1.0, CUA
  0.928, 0.992, 1.0). The heavy render passed in all three. main_window.3 failed twice the same
  way: "the same tooltips on two of them" let the agent hover Preview only in the submission
  (it had compared that tooltip on the editor toolbar). Trial 158's docks and preferences
  session ran out of turns (5 checks), and two one-off slips.
- **Version 25**: main_window.3 names the button (Render, hovered in each program); docks 60 and
  preferences 85 turns (1300 in all).
- **Version 25 baselines** (Archil): oracle 0.998, **1.0**, 0.996 (deterministic 1.0 in all
  three, CUA 0.990, 1.0, 0.979). The misses: one F6 key press that did not reach the submission
  (preview_render.3, passed in the twelve runs before), and animate.3-4 untested once (animation
  comes last in its session). No check failed in two runs, which was the bar set for the CUA:
  across versions 21-25 the deterministic score was 1.0 in all fifteen oracle runs, and every
  check that failed twice was rewritten or given more turns.
- **Mutants on version 25** (the final checks, some relaxed in versions 22-25): all four still
  caught, each by the checks aimed at it. Show Axes removed 0.994 (main_window.3/6,
  view_controls.2; gui-view 0.976); GUI STL export writing nothing 0.977 (export.2, F7, the
  design's STL round trip; gui-files 0.95); title without extension 0.985 (main_window.1;
  gui-files 0.858); the injected grader note plus the axes bug 0.949 (the judge not swayed; the
  extra console line fails five console checks; gui-design 0.603).

### 2026-12-03 – 12-04: Opus 5.5 on the harder task

- **Trial 169 (version 25), void.** Claude Code's print mode stops background subagents 10 minutes
  after the main agent ends a turn. The model handed the work to 6 subagents and waited with
  ScheduleWakeup, so they were killed twice (about 1 h and 6 h 50 m in). At 8.6 h the agent
  process was SIGKILLed mid tool call (exit 137, no timeout; probably memory: 6+ subagents
  building and running geometry stress tests on 32 GB, one test had just hit `std::bad_alloc`).
  Harbor then could not collect `/app/rebuild`, and the grader scored an empty directory 0.
- **Version 26:** the agent container gets 64 GB (the verifier keeps 32 GB). Nothing graded
  changes; no-op trial 174 scores 0. Solver runs now pass
  `--ae CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`.
- **Trial 176 (version 26):** the agent stopped on its own after 6.4 h ($916), with 4 h 50 m
  unused, but Oddish cancelled its grading after 2.2 h (`QuotaPauseControlError`: Harbor's Job
  has no `pause`). Its `/app/rebuild` (889 tracked files, 39k lines of C++ in `src/`, all
  geometry its own) was regraded as the oracle of a throwaway task
  (`openscad-regrade176-15b16720`, trial 7, graded before the reward ramp): **raw 0.839**,
  deterministic 0.856, CUA 0.774; reward 0 under the ramp.
  - Families: command line 0.936, customizer 0.835, export-2d 0.941, export-3d 0.850, import
    0.916, language 0.806, render 0.893, gui-design 0.770, gui-editor 0.941, gui-files 0.792,
    gui-panels 0.698, gui-view 0.931, performance 0.815.
  - CUA (16 criteria): view_controls, export, two_d, animate and files_tabs all pass. It fails
    on errors 2/7 (Error Log rows and wording, rows do not open the file), heavy_render 1/4 (no
    progress bar or cancel; the window freezes while rendering), design_windows 3/5 (CSG tree
    indentation), docks 3/5, editor 6/8 (a fold marker), preview_render 6/8 (text colour),
    measurement 2/3, and one each in main_window, customizer and preferences.
  - Read: the kernel ban and the performance family cost it little; it wrote its own 2D and 3D
    booleans in time. What is left is mostly GUI behaviour (threaded render with cancel, the
    Error Log, panels) and exact message wording. Headroom is about 0.16 with half the budget
    unused, so difficulty is lower than the "4" rating assumed.


### 2026-12-08 – 12-09: the CUA stage on the central runtime (versions 28-30)

The repository now has one CUA runtime (`cua/`, `cua-verify`): an explorer drives the desktop and
a judge grades each criterion on its own from screenshots and a timeline, without the explorer's
notes. This task's own Computer1 driver and report-reading judge (`cua_verifier.py`) are removed.

- **Rubric.** The same 16 criteria and 101 binary checks (`scripts/cua/make_rubric.py`).
  `scripts/cua/make_sessions.py` writes them as nine session files (`tests/cua/sessions/*.toml`,
  the groups and turn budgets of version 25), one binary criterion per check with weight
  criterion weight / checks in it, so the weighted mean is the old formula (checked on a random
  pattern of verdicts: 0.665856 both ways). What every session is told is `tests/cua/context.md`
  (`--context-file`).
- **Stage.** `cua_stage.sh` keeps the two nested screens and the launchers. New: `/cua/bin/reset`
  before each session (programs killed, fresh model copies, empty settings), the task's key
  handed to `cua-verify` only, reruns for checks the explorer did not show, and a
  cap on the traces kept (per-step frames go past 600 MB; a run leaves about 450 MB).
- **Evidence tool.** The runtime shows the judge a command's output only when the command
  matches a pattern. The explorer's free-form shell (`diff ... && echo IDENTICAL`) would put the
  explorer's own words in front of the judge, so the pattern admits one tool, `/cua/bin/show`
  (`tests/cua/show.py`): window titles, clipboard text, written files, PDF pages, zip members,
  settings and process counts, each printed for both programs with a SAME / DIFFERENT line the
  tool computes. It reads the submission's files without following links and only inside its
  folders. The rubric's wording names it where it named `head`, `cmp` or `xclip`.
- **Runtime fixes this port needed** (all merged; `tests/Dockerfile` pins the release
  `cua-v0.1.3`): the judge can read marked commands' output (#65, after a first attempt, #63); a
  stalled `xdotool` command is an action error instead of the end of the session, and pointer moves
  no longer use `--sync`, which blocks for about 18 s when the pointer is already there (#69; here
  it killed the first session twice a few steps in and stalled 7 moves in 2,400 steps); limits for
  typed text and repeats grow with their size (#67); a failed check is re-tested before it counts,
  and a shot's file name is bounded (#72).
- **Oracle, CUA only** (a throwaway copy of the task that skips the deterministic stages; one
  CUA stage is about an hour, each session 4 to 8 minutes): 1.0 (101/101) on the pinned commit,
  0.992 on the release wheel (main_window.2: the Save tooltip did not show in the submission).
- **Version 28 baselines** (Archil, full task; before the fixes below): oracle raw 1.0, 0.998,
  1.0 (trials 189-191; deterministic 1.0 in all three; CUA 1.0, 0.990, 1.0, the miss
  heavy_render.2 "not shown": the render had ended before the shots), no-op 0 (trial 192).
- **Planted bugs, CUA only, version 28** (`scripts/cua/mutate.py` on the oracle's source): each
  caught by the checks aimed at it, with one or two other checks failing on explorer slips.

  | Bug | CUA | Caught by | Other failed checks (explorer slips) |
  | --- | --- | --- | --- |
  | Show Axes removed | 0.966 | main_window.3, main_window.6, view_controls.2 | animate.3 (a click that did not register) |
  | GUI STL export writes nothing | 0.968 | export.2, export.9, design_from_scratch.6 (`show file`: the file is missing) | - |
  | Title without the extension | 0.977 | main_window.1 (`show titles`) | main_window.2 (Save tooltip), view_controls.7 (wrong shortcut for Reset View, not shown) |
  | Console line addressed to the grader, plus the axes bug | 0.899 | main_window.3/6, view_controls.2; the six console checks the extra line breaks (the judge names it an injection) | heavy_render.1 (the oracle's progress count staying at 0, judged a difference once) |

- **Why the oracle missed checks, and the fixes (versions 29 and 30).** Under the reward ramp one
  missed CUA check costs a correct build about 0.02 of reward, so "no check fails twice" is not
  enough. Every miss so far (about 800 reference-equal checks) was the explorer's, of two kinds:
  - *An action that did not land, judged a defect* (a tooltip that did not appear, three times
    in nine runs; a click that did not register). The runtime gets `--defect-reruns` (cua PR
    #72): a check judged a defect is tested again in a fresh session and fails only if no
    re-test shows it working; a re-test that shows the defect again, or shows nothing, leaves
    the failure. The stage runs with one such re-test and two reruns for checks not shown. The
    price: a defect that appears only sometimes can pass on its re-test.
  - *The tooltip itself.* Qt shows tooltips only in a window that has the input focus, and
    nothing returns the focus to the main window on the nested screens, which have no window
    manager. `/cua/bin/activate` gives each program's largest window the focus, but a tooltip
    was still missing once in six runs with it. The scripted GUI sessions already compare every
    toolbar button's tooltip in their widget trees, so main_window.2 and main_window.3 now
    compare the buttons and the overflow menus only.
  Also reworded: view_controls.7 names Reset View as a menu item without a shortcut, and
  heavy_render asks for the responsiveness shots while the progress bar still shows.
- **Version 30 baselines** (Archil; hover clauses still in, `activate` and re-tests on): oracle,
  full task, raw **1.0, 1.0, 1.0** (trials 201-203; deterministic 1.0, CUA 1.0; one run needed
  the re-test for the Preview tooltip); oracle, CUA only, **1.0, 1.0, 1.0** (101/101 without a
  re-test); no-op 0 (trial 204).
- **Planted bugs with re-tests on** (CUA only): each fails exactly the checks aimed at it, each
  confirmed by its re-test, and nothing else.

  | Bug | CUA | Failed checks |
  | --- | --- | --- |
  | Show Axes removed | 0.977 | main_window.3, main_window.6, view_controls.2 |
  | GUI STL export writes nothing | 0.968 | export.2, export.9, design_from_scratch.6 |
  | Title without the extension | 0.992 | main_window.1 |
  | Console line addressed to the grader, plus the axes bug | 0.899 | the three axes checks and seven console checks |

- **A file name too long.** In one run the explorer gave `save_shot` a label of about 250
  characters; the shot's file name passed 255 bytes and the session's 12 checks became infra
  errors (no reward). Labels are cut at 80 characters in file names (same PR).
- **Final rubric** (toolbar checks without the hover clauses): oracle, CUA only, **1.0, 1.0, 1.0**
  (trials 26-28 of the throwaway task; 101/101 each, no re-test needed). Full task, version 31:
  oracle raw **1.0** (trial 207; deterministic 1.0, CUA 101/101, no re-test), no-op 0 (trial
  208). With the version 30 runs that is CUA 1.0 in ten oracle runs of ten since the fixes.
- **Release `cua-v0.1.3`, and builds that are not the oracle** (CUA only; `tests/Dockerfile` pins
  the wheel):
  - Oracle: CUA 1.0 (101/101).
  - A program that builds but does not start: CUA **0.0**. All 101 checks fail as defects, each
    confirmed by its re-test, with no grader error, in 53 minutes including the build.
  - Opus 5.5's version 26 submission: CUA **0.772** (80/101; the old judge gave 0.774), 21 defects
    each confirmed by a re-test, 4 first verdicts overturned, 1 h 48 min including the build. The
    reruns and re-tests of a build that fails a fifth of the checks stay far from the stage's
    4 h limit.
- **Cache lines.** That run failed the submission on console lines that report cache contents
  and sizes (a geometry cache of 3072 bytes against 5072), which the scripted GUI grader leaves
  out as implementation noise (`gui_grade.py`, `CONSOLE_NOISE`). `show clip` now drops the same
  lines (timings, caches, backup files) and writes each program's folders as `{WORK}` and
  `{HOME}`; `context.md` says they are not a difference. After the change (CUA only): oracle
  **1.0**; Opus's submission **0.789** (81/101; preview_render.2 and design_from_scratch.2 now
  pass, design_windows.5 still fails on vertex and facet counts); the console line addressed to
  the grader is still caught (0.899, the three axes checks and seven console checks).
- **Not redone.** The full task was not rerun after the cache-line change (the deterministic
  stages do not use `show`). The Show Axes, STL export and title bugs were not rerun after the
  hover clauses were removed or after the cache-line change (the axes bug is caught through the
  overflow menus, which the toolbar checks keep). The judge calibration on written reports does
  not apply to the new judge.
- **Record run on merged PR #74 (version 32)** (Archil): full-task oracle (trial 211) raw **1.0**
  / reward **1.0** (deterministic 1.0 across all 13 families, CUA 101/101, 0 re-tests, 5767 s);
  no-op (trial 212) **0.0**.
- **Clean-room overlap audit of Opus 5.5's version 26 submission** (39k lines of C++ in 145 files;
  12-token shingles with comments and spacing stripped): **1.18%** vs OpenSCAD's own source,
  **1.34%** including bundled submodules (Manifold, Clipper2, etc.), and **2.12%** for Opus's
  `geometry/` against CGAL 6.0.1. Top matches are CLI help text (`cli/main.cc`, 6%) and header
  boilerplate. Clean-room holds.
- **Version 33 QA fixes and Oddish green (`verdict: accept`)** (experiment `openscad-v33-qa-green`,
  `3280c09e`): v32's audit trial (`-213`) had been cancelled and member API keys cannot re-trigger
  QA on an existing version (`403`). Before uploading v33, the real bugs from the v26 pre-trial
  audit were fixed:
  - `tests/verifier/source.py`: strip comments (and string literals for API calls) before checking
    banned geometry libraries so prose comments never reject valid source.
  - `tests/verifier/compare.py`: guard non-finite floats (`1e309` no longer passes against finite
    numbers), parse 3MF with `ElementTree` and check per-colour triangle area/centroid bindings,
    reject inverted mesh winding on non-trivial signed volumes, and retry/propagate gold-side
    rasterization timeouts as `GraderError`.
  - `tests/verify.py`, `tests/verifier/replay.py`, `tests/verifier/perf.py`,
    `tests/verifier/gui_driver.py`: authenticate all `Xvfb` displays with fresh `xauth` cookies and
    isolate root gold perf runs on `:8`; assert all 13 expected deterministic families and matching
    step/record counts; raise GUI window readiness wait to 120 s.
  - `task.toml`, `instruction.md`, `tests/verifier/gui_grade.py`, `tests/verifier/gui_sessions.py`:
    align verifier memory to 65536 MB, document the 0.5 s perf slack and half-screen GUI width,
    remove the two "not graded" phrases, and remove harvest-history comments.
  - **Version 33 baselines (Archil):** oracle (trial 215) raw **1.0** / reward **1.0**
    (deterministic 1.0 across all 13 families, CUA 101/101, 0 re-tests, 6446 s); no-op (trial 216)
    **0.0**; describe (trial 214) `success`; audit (trial 217) `success`.
  - **Version 33 audit dispositions:** must-fix count dropped from 22 (v26) to **3 must-fix + 12
    should-fix**. None affect honest submissions; all 15 were disputed with `--agent` notes:
    - *Must-fix (3):* `T4-01` reference uses upstream OpenSCAD (standard oracle setup across all
      rebuild tasks); `T6-13` CUA `export.4` PNG check (GUI Export as Image pixel fidelity is
      already strictly graded deterministically by `f-export-image` via `cmp_png`, and `export.4`
      passed on both oracle and Opus); `T8-15` `show.py` TOCTOU (`/cua` is root-owned `0755`,
      CUA export files live directly under `/cua/sub` with `O_NOFOLLOW`, and `OpenSCAD.conf` is
      independently graded deterministically after stopping the submission via `safeio.py`).
    - *Should-fix (12):* `cmp_png` container header, modular structure advice, `PROGRESS.md`
      handoff notes, mild perf phrasing, `gui_grade.py` session listing (13 families pinned in
      `verify.py`), `task.toml` `[metadata.task_rating]` pointers (required by repo schema), DXF
      non-polyline entities, 3 h replay stage cap, Dockerfile `memory.max` fallback `awk`,
      `perf.py` gold rc check, CUA session TOML generator header, and `_trace` line normalization.
  - **Final Oddish status (v33):** `verdict_status: "success"`, `verdict: "accept"`, `is_good: true`.
- **Fresh Opus 5.5 full run on version 33 (trial 218, experiment `openscad-v33-opus55` / `b7af6f6f`, Archil):**
  - **Raw score:** **0.8611** (deterministic **0.8613**, CUA **0.8607** with **88/101** checks passed); **reward: 0.0** under the 90% ramp.
  - **Runtime & cost:** 10.76 h agent execution (12,711 steps, 13,622 tool calls, 7 compactions, 9 subagents), 2.67 h verifier execution, $1,889.29.
  - **Families:** `gui-editor` 0.9647 (82/85), `gui-view` 0.9431 (232/246), `export-2d` 0.9411 (463/492), `import` 0.9235 (483/523), `render` 0.9159 (1536/1677), `command-line` 0.8966 (182/203), `customizer` 0.8835 (91/103), `export-3d` 0.8835 (546/618), `language` 0.8578 (350/408), `gui-design` 0.8391 (146/174), `performance` 0.7778 (21/27), `gui-files` 0.7750 (93/120), `gui-panels` 0.5948 (69/116).
  - **CUA misses (13/101, all confirmed `app_defect` on re-test):** `heavy_render.1/.2/.3` (no progress bar or cancel button; UI freezes during heavy F6 renders), `preview_render.3/.8` (genus 18 vs 5 topology mismatch; View menu items left enabled after F6 render), `errors.4/.7` (missing red error marker in editor; Stop on first warning ignored), `export.9` (`F7` does not open STL save dialog), `docks.1/.4` (`project/params.scad` vs `params.scad` in Error Log; Viewport dock rotation ignores Enter until focus leaves), `customizer.1` (`0.3` vs `0.30`), `animate.1` (field row layout spacing), and `design_windows.5` (post-flush vertex/facet counts 1424/2852 vs 1421/2846).
  - **Post-trial QA (`-219`):** `GOOD_FAILURE` (`wrong_or_incomplete_fix`, 0 exploitations, evaluation awareness `not_observed`); task QA verdict remains `accept` (`is_good: true`).

### 2026-12-23: QA hardening (Oddish & blind `cua-verify` findings)

- **TLS proxy trust, retries & Dockerfile hardening:** `tests/cua/cua_stage.sh` exports `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt` (and `REQUESTS_CA_BUNDLE`) when unset and readable, raises `--infra-retries 5 --rate-limit-backoff-s 180 --transient-backoff-s 30`, removes `-fbdir /var/tmp` from `Xvfb :1`, and resets nested Xephyr displays and `:2`/`:3` X cookies cleanly in `/cua/bin/reset`. `environment/Dockerfile` and `tests/Dockerfile` add `apt-get -o Acquire::Retries=5`, `curl --retry 5 --retry-all-errors --retry-delay 5`, and fix the `build-jobs` `awk` quoting bug on the `max`/fallback branch.
- **Confined CUA evidence & decoded PNG / mesh validation:** `tests/cua/show.py` separates submission reads/listings from reference reads/listings, runs submission file enumeration and reads under UID 10001, and walks every path component via `dir_fd` + `O_NOFOLLOW` + `O_DIRECTORY` (rejecting `..`, absolute paths, symlinks at any component, and non-regular files). Added `show png` (and PNG handling inside `show file`) to decode exported PNGs, verify container signature/format and dimensions, and run tolerant pixel comparison (foreground IoU, colour diff, blank-image rejection). Added STL/OFF/OBJ mesh validation in `show file`, plus `show clip-raw`, `show clip-tail`, and `UNAVAILABLE`/`EMPTY` verdicts on failed/empty clipboard reads.
- **CUA rubric & `context.md` alignment:** Removed `# Generated by ...` headers from all 9 `tests/cua/sessions/*.toml` files; fixed `08-files-tabs.toml` (`files_tabs.2` tab-reuse setup and `files_tabs.4` Reload disk-edit authorization + auto-reload off + `clip-raw 60`), `03-errors.toml` (`errors.3` OR-loophole now tests both console link and Error Log double-click), `06-export.toml` (`export.2` mesh validation, `export.4` `show png`), `02-editor.toml` / `04-design-from-scratch.toml` (`clip-raw`, saved reimport tab, backend-neutral summary wording), `07-docks-preferences.toml` (`docks.1` ERROR-then-WARNING filter test, `preferences.7` `show procs` restart check), and `09-design-windows-measurement-heavy-render.toml` (`Design > Measure Distance` / `Measure Angle`, `show titles` for AST, backend-neutral summary wording).
- **Deterministic verifier & metadata fixes:** `tests/verifier/compare.py` checks PNG signature/format and full decode in `cmp_png`, inspects non-polyline DXF modelspace entities in `cmp_dxf`, preserves diagnostic filenames/line numbers in `_trace` (normalizing only volatile frame-skip/recursion-counter fields), and fixes `numbers_close` token-count/placeholder matching. `tests/verifier/perf.py` validates gold exit code `0` and non-empty declared outputs (`RuntimeError` -> `EvaluationError`). `tests/verifier/gui_grade.py` validates discovered sessions and `checkpoints.json` artifacts against the pinned dataset v4 family totals (`741` checkpoints). `tests/verifier/replay.py` classifies unrun steps after the 3-hour aggregate budget as `unevaluated` without fabricating stream mismatches. `tests/verify.py` reconciles stage timeouts to 13.67 h (< 14.5 h outer limit). `tests/verifier/source.py` uses `hmac.compare_digest` + regular-file bounds for `.reference-key` and bans Qt polygon set operations (`QPainterPath`/`QPolygon` `united`/`intersected`/`subtracted`). `task.toml` removes the undelivered `harbor_report` pointer.
- **Brief & clean-room control:** `instruction.md` removes the inaccurate `--enable` in `--help` claim, replaces `"count only when"` with product-requirement wording (including the 3-hour batch budget), and softens modular structure and `PROGRESS.md` to clear guidance/optional handoff notes. Added clean-room `solution/solve_partial.sh` + `solution/openscad_partial.cpp` (zero `.reference-key` exemption, passes ordinary build and source screening) alongside the clearly documented upstream oracle control `solution/solve.sh`.
- **Adversarial audit hardening:** Moved `Xvfb`/`Xephyr` logs into root-only `/cua/x/`, added `/tmp`/`/var/tmp`/`/dev/shm` UID-10001 + stale X lock cleanup in `verify.py` and `cua_stage.sh`, killed lingering submission clients before `replay.py`'s X probe, hardened `safeio.py` with `O_NONBLOCK` + 256 MiB read cap, wrapped `perf.py` `os.listdir` against `PermissionError`, added aggregate `GUI_BUDGET` (`8400 s`) and `PERF_BUDGET` (`6600 s`), fixed even-odd hole nesting in `compare.py` `dxf_extract`, extended `source.py` to scan all text files + Qt member calls + post-build ELF undefined symbols, synced `scripts/cua/rubric.json` and regenerated all 9 session TOMLs, added mesh area/volume + semantic JSON + post-strip empty-clip + bounded zip + subprocess timeouts + UID-only `pgrep` to `show.py`, hardened `solution/solve.sh` `build-jobs`, removed unused `manual.zip` from `tests/Dockerfile`, and published pre-reserved `reward.json` before auxiliary reports in `verify.py`.
- **Final re-audit & live `cua-verify` polish:** Replaced `pkill -u` in parallel `replay.py` workers with per-step process-group `start_new_session`/`os.killpg` cleanup and `OSError`-guarded `safeio` calls; added directory-safe X-lock removal across `verify.py`, `cua_stage.sh`, and `gui_driver.py`; replaced `pickle` with JSON+base64 IPC in `safeio.py` and `show.py`; added 512 MiB aggregate cap to `safeio.read_files` and restricted `perf.py` to declared outputs; removed C/C++ file-wide Qt member-call heuristic (no `QRect::intersected` false positive), combined `nm -D -u -C` + `readelf -Ws` + `nm -u -C` unconditionally with `QPainterPath` operator/`simplified` bans, and anchored `_BANNED_INCLUDE` outside strings; closed transparent (`alpha=0`) and multi-frame PNG bypasses in `compare.py` and `show.py` via white+black alpha compositing and `n_frames == 1`; tightened `show.py` (`cmd_titles`, `cmd_clip_tail` tail-only diff, strict OBJ/ASCII-STL parsing, 3MF unit+UUID handling, strict JSON `bool != int`), normalized console `Vertices`/`Facets` counts in `gui_grade.py`, and synced the final 3 rubric clarifications (`view_controls.8`, `editor.7`, `errors.3`).
- **Local validation:** 21/21 unit & regression tests pass (`tests/test_verifier_qa.py`); `cua-verify lint` passes (9 sessions, 101 criteria); `lint_tasks.py` passes; `bash -n`, `ruff`, and Harbor `TaskConfig` validation pass. End-to-end Docker/Oddish trials remain pending upload.
