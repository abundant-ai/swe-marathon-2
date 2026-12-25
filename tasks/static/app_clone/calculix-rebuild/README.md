# CalculiX rebuild

Author notes; not shipped. Candidate task at the feasibility stage: gold build, lockdown, suite
reproducibility, coverage and GUI driving measured on arm64 (local) and amd64 (Oddish); harvest
rounds 1 and 2 done (self-contained suite cases, generated, mutated and option-sweep decks, cgx
batch cases, scripted cgx GUI sessions); draft CUA rubric in `scripts/cua/rubric.json`.

A ProgramBench-style rebuild of CalculiX 2.24 (GPL-2.0): `ccx`, the structural finite-element
solver, and `cgx` (CalculiX GraphiX), its OpenGL pre- and post-processor. One step with the full
specification and 12 hours, like `openfoam-rebuild`. The agent gets execute-only `ccx` and
`cgx`, the two manuals and the test decks, and writes a clean-room implementation with the same
observable behaviour: the Abaqus-dialect input language, elements, materials, procedures
(static, frequency, buckling, heat transfer, coupled, dynamics, contact), the `.dat`/`.frd`
writers, and cgx's command language, mesher, exports, rendering and GUI.

## Scope: full fidelity (decided 2026-11-27)

- Everything CalculiX 2.24 does that can be observed: all `ccx` keywords, element types and
  procedures, **including the 3D CFD part** (`ccx_2.24.fluidtest`, its own family so it cannot
  dominate the score), sensitivity and optimisation, cyclic symmetry, complex frequency, mortar
  contact, submodels, crack propagation, substructures; every output file except binary restart
  files; warning and error messages; and all of `cgx` (command language, mesher, imports and
  exports, rendering, menus, picking).
- Libraries: BLAS and LAPACK (dense linear algebra) allowed; SPOOLES, ARPACK, PARDISO, PaStiX and
  any other sparse direct, iterative or eigen solver package forbidden. The agent writes the
  sparse solver and the eigensolver; grading by tolerance does not require SPOOLES's ordering.
- Test set built from the manuals (one case per documented keyword parameter and cgx command
  option, plus the manual examples), checked by coverage; target about 80 % of in-scope `ccx`
  lines and 70 % of `cgx`.
- Grading adds a live differential stage: the verifier generates fresh decks with a new seed and
  runs the gold and the submission on them, so memorising the public suite earns nothing.
- Score is the mean over families (each family passed/graded), so large generated families do
  not outweigh small feature families.

## Why CalculiX

- It reuses the method that works for `openfoam-rebuild` and `proj-rebuild`: a native program
  that reads an input deck and writes text results, recorded twice on the gold and graded
  numerically. The upstream test suite (654 decks with `.dat.ref`/`.frd.ref`) is a ready-made
  starting corpus.
- Structural FEA is a different job from OpenFOAM's finite volumes: element stiffness and
  integration, eigenvalue and buckling solvers, path-dependent material models, contact, and
  Abaqus deck parsing. The README of the finished task has to make this case in the novelty
  section, because "OpenFOAM in another domain" is the obvious objection.
- cgx gives a GUI for a CUA rubric (see below). It is GLUT, not Qt, so the visual part is real
  but thinner than OpenSCAD's or KiCad's.
- Not checked against ProgramBench's list (no list in the repo, web search found nothing).
  CalculiX is in SPEC CPU2006 (`454.calculix`), a performance benchmark, not a rebuild task.

## Feasibility results (2026-11-27, arm64, OrbStack)

Gold: `scripts/gold/Dockerfile`. Official tarballs from dhondt.de (sha256 pinned), reference
LAPACK/BLAS 3.12.1, arpack-ng 3.9.1 and SPOOLES 2.2 with CalculiX's patch, all built from
source (single-threaded reference BLAS, so runs are deterministic). `ccx` linked `-static`;
`cgx` dynamic (OpenGL), GLUT 3.5 and libSNL bundled. Image 1.39 GB. Source size: ccx 1,205
files, 331k lines (C and Fortran); cgx 136 files, 136k lines.

**Suite reproducibility** (`scripts/feasibility/run_suite.sh`, `compare_runs.py`): upstream's
`compare` procedure (one directory, alphabetical order, same exclusions), 646 cases.

| Check | Result |
| --- | --- |
| Exit 0 | 635/646; no timeouts |
| Solver time, whole suite | 138 s (slowest case 16 s) |
| Run A vs run B, 1 thread, `.frd` header DATE/TIME/COMPILETIME masked | byte-identical: 646/646 `.dat`, 640/640 `.frd` |
| Run A vs run C (4 threads) | identical 360/646 `.dat`, 527/640 `.frd`; 11 files beyond upstream's 0.1 % tolerance, some by far (`load1`, `segment`, `segmenttemp`: sign or degenerate-mode flips) |
| Gold vs upstream `.ref` (upstream's `datcheck.pl`/`frdcheck.pl`) | `.dat` 626 ok, 5 mismatch, 11 line count; `.frd` 214 ok, 9 mismatch, 2 line count |

The 11 non-zero exits are mostly chained cases that read another case's output (`axrad2` needs
a view-factor file, `submodel_*` a global `.frd`, `beamread*` restart files); the dataset
builder must give each case its prerequisite files explicitly. `mohr1` ends with "too many
cutbacks", a platform-sensitive nonlinear run.

Consequences for grading: run the gold and the submission with `OMP_NUM_THREADS=1`; compare
numbers with upstream's own rule (relative to the largest value of the block, 0.1 %) rather than
bytes; drop checks that move between thread counts or architectures (proj-rebuild's
`cross_check.py` approach); compare eigenvectors up to sign, and degenerate modes as subspaces.

**Coverage** (`coverage.sh`, gcov build `PROFILE=ON`):

| Program | Inputs | Lines | Functions |
| --- | --- | --- | --- |
| ccx | bundled suite | 60.4 % (76,492/126,737) | 80.1 % |
| cgx | 35 bundled example command files (`-bg`) + one GUI probe | 26.4 % (18,085/68,543) | 44.2 % |

Largest uncovered ccx areas: steady-state dynamics, complex frequency, sensitivity elements,
`.frd` reading, `ddebdf` (ODE solver); `ccx_2.24step.c` is the library API and out of scope.
cgx: set functions, picking (GUI only), plotting, `-c` deck reading, STEP import. OpenSCAD's
suite started at 49 % and reached 77 % with generated cases and GUI sessions; the same harvest
loop is the next step here.

**Lockdown** (`lockdown_probe.sh`, 13/13 as an unprivileged user): `ccx` static, root 0711
(read, copy refused; `*INCLUDE` of the binary gives nothing); `cgx` root:gold 2711 (read, copy,
`LD_PRELOAD`, `/proc/<pid>/maps` and `mem`, ptrace refused). cgx's `sys` command, enabled by
`allow_sys` in `~/.cgx`, runs its shell without the gold group (`gid=dev`), and no file is
readable by that group anyway.

**amd64 on Oddish** (2026-11-27, task `swe-m2_software-engineering_calculix-probe-69e0df80`,
oracle-only, made by `make_probe.sh`; the codex "describe" QA trial ran before it could be
stopped, the audit was cancelled): gold builds from the same Dockerfile; exit 0 on 636/646; suite
128 s; run A vs B byte-identical (646 `.dat`, 640 `.frd`); `.dat` vs upstream `.ref` 628 ok, 3
mismatch, 11 line count; lockdown 13/13; GUI probe works.

**Across architectures** (`tolerance_diff.py`, amd64 run A as reference, arm64 run): of 1,321
`.dat`/`.frd` files, 844 byte-identical, 466 within 0.1 %, 10 beyond, 1 line count
(`beamfsh1`, `beamt6`, `circ10dload`, `circ10p`, `induction2`, `segment`, `segmenttemp`, three
`sens_*`, `mohr1`). Mostly the same cases that move with the thread count, so the instability is
confined to about a dozen cases.

**GUI driving** (`gui_probe.sh`): cgx under Xvfb in an xterm, driven by xdotool. Typed commands
work with the pointer in the graphics window and are echoed in the xterm with machine-readable
results (`ds 1 e 1` prints the max and min and their nodes, `prnt se` lists the sets);
`hcpy png` writes an image; the left-button main menu opens. One screenshot shows the model,
the legend and the terminal, which is what a CUA needs.

## Harvest round 1 (2026-11-27, arm64)

Scripts in `scripts/harvest/`. `trace_inputs.sh` runs the suite under strace to find each
case's inputs; `suite_cases.py` makes every case self-contained (14 cases read another case's
`.frd` or `.frd.ref`; the restart chains `beamwrite*`/`beamhtfc` -> `beamread*`/`beamhtfc2`
become two-step cases and reproduce upstream's `.ref`; five cases whose prerequisites nothing in
the suite produces are dropped). `gen_cases.py`: 29 element types x 11 procedures with seeded
geometry, materials and loads (decks not in any public file). `mutate_cases.py`: input errors
and output-request variants of the suite decks. `cgx_cases.py`: cgx batch command files (read a
deck and export it, read a result and query datasets, mesh the example geometries with each
element type). `record.py` runs every case twice in its own directory.

| Set | Cases | Exit 0 | Unstable (two runs) | Coverage, cumulative |
| --- | --- | --- | --- | --- |
| suite | 641 | 635 | 3 (stdout) | ccx 60.5 % |
| generated | 194 | 190 | 0 | ccx 60.8 % |
| mutated | 1,869 | 1,114 (755 stable errors) | 15 | ccx 62.3 % (78,989/126,737) |
| cgx batch | 1,452 | 1,446 | 118, fixed (see below) | cgx 28.3 % (batch only) |

- Unstable ccx cases are the mesh-refinement and smoothing models (`segmentsmooth*`, `circ10*`,
  `contact4tetrefine`); the cross-check filter drops them.
- cgx echoes the `.frd` header (`record:    1UDATE`, `1UTIME`, `1UCOMPILETIME`) and prints the host
  name and kernel on its first line; both are now masked (they made 118 result cases unstable).
- Generated decks add little coverage (the suite already has the basic element and procedure
  combinations); their value is fresh inputs. The keyword readers are nearly all exercised (only
  `*GEOMETRICCONSTRAINT`, `*INITIALMESH`, `*MASSFLOW`, `*RANDOMFIELD` never run); what remains is
  their option and error branches and large computational paths (sensitivity elements, complex
  frequency, steady-state dynamics options, cyclic symmetry, mortar contact, `.frd` reading, the
  CFD part). Round 2 targets those with dedicated decks, and cgx with GUI sessions (picking,
  plotting).

## Harvest round 2 (2026-11-27, arm64)

- `option_cases.py`: for keywords a suite deck already uses, switch parameters to other documented
  values (solvers, contact formulations, explicit/implicit dynamics, heat-transfer and
  steady-state-dynamics modes, output and step options). 3,787 variants; 3,776 recorded (the
  recorder was killed for memory with 11 left; the dataset builder must cap memory per case),
  3,428 exit 0, 6 timeouts, 38 unstable (23 of them `*STATIC` with an iterative solver).
- ccx coverage, all sets cumulative: suite 60.5 %, + generated 60.8 %, + mutated 62.3 %,
  + option sweeps **63.5 %** (80,502/126,737). Full tracefile `cov_ccx_trace.json` kept for
  merging. Cheap strategies are exhausted; the rest needs hand-written decks per feature.
- `gui_sessions.py`: seven scripted sessions under Xvfb (menus by position, typed commands,
  mouse drags, picking by keys at pointer positions), graded on the terminal log, written files
  and `hcpy` images. Run twice: every terminal log identical after masking (`normalize.py` adds
  cgx's `The HOME was detected:` line and `read in <t> sec` timings), every file identical,
  every image pixel-identical (bytes differ only by PNG timestamps). Picking works: a rectangle
  pick fills a set, single picks return a node and an element, `send box abq nam` writes the set.
- cgx coverage: batch cases 28.3 %, + six GUI sessions **32.8 %** (22,460/68,543; functions
  51.7 %), before the picking session. GUI sessions are cheap to add; picking, plotting and the
  menu callbacks are where the remaining cgx lines are.

## Harvest round 3: feature groups (2026-11-27, arm64)

Ten subagents, one per feature group, wrote cases from the manuals (brief:
`scripts/harvest/features/BRIEF.md`; each group's `NOTES.md` lists what it covered, dropped and
found). Every case below ran twice with identical results.

| Group | Cases | Exit 0 / error | Notable |
| --- | --- | --- | --- |
| sensitivity | 54 | 47 / 7 | all design responses, filters, feasible direction, geometric constraints, robust design |
| dynamics | 75 | 60 / 15 | cyclic symmetry, complex frequency (Coriolis, flutter), SSD with base motion, Green, substructures |
| contact | 155 | 144 / 11 | every contact formulation 2.24 accepts, ties, rigid bodies, couplings, MPCs, gaps, springs |
| thermal | 70 | 57 / 13 | every network element type, film, radiation with view factors, electromagnetics |
| cfd | 56 | 52 / 4 | 14 upstream fluid decks (11 with capped iterations), 42 small decks for every fluid element and option |
| materials | 86 | 70 / 16 | every elasticity symmetry, plasticity, creep, all hyperelastic/hyperfoam models, 12 built-in user materials |
| control | 78 | 64 / 14 | every element family incl. user elements, beam/shell sections, amplitudes, controls, restart, submodel, model change |
| cgx a-m | 118 | 118 / 0 (3 message cases) | every command a-m |
| cgx n-z | 169 | 169 / 0 | every command n-z, every `send` format and BC option, every batch-readable format |
| gui | 19 sessions | all stable | every menu entry, 25 q-commands, animation, command-line mode |

Merged coverage (gcovr tracefiles, all rounds):

| Program | Lines | Functions | In scope |
| --- | --- | --- | --- |
| ccx | 71.4 % (90,507/126,737) | 87.3 % | 73.1 %, excluding 15 dead or not-built files (2,855 lines: `e_c3d_duds.f`, `dudsmain.c`, `mafillsmcsas.f`, `dgmres1.f`, `precfdcyc.f`, `findslavcfd.f`, `modifympc.f`, `genmpc.f`, `storecontactdof.c`, `decascade_mortar.c`, `writempc.f`, `ccx_2.24step.c`, stubs `umatht.f`, `uhardening.f`, other-solver interfaces) |
| cgx | 60.8 % (41,644/68,543) | 81.5 % | not yet computed (readers only reachable through `-step`/`-nas`/`-isaac`/`-duns` options, tetgen/netgen paths) |

Findings that matter for the task:
- Gold crashes found and excluded (each group's NOTES.md): about 20 inputs, e.g. mortar contact
  in implicit dynamics, `*EQUATION,REMOVE` in step 1, sensitivity with orientation and mass, two
  `*ELECTROMAGNETICS` steps, element output on all-wedge CFD meshes, `send ... slide`, `tra` in
  batch mode, `seta n a - b` without a step (hangs).
- The gold and the manual disagree in places (orifice type spellings, `*FILM`/`*RADIATE` face
  labels, `*VIEWFACTOR` quoted names); the instruction says the program is right, so these are
  fair tests.
- One case behaved differently on the gcov build than on the plain gold: the dataset must be
  recorded on the plain gold.
- Volatile output found and masked in `normalize.py`: cgx's echo of the `.frd` header
  (`record:` + the original line), `graph` files' `DATE:` line, PostScript `%%CreationDate`.
- cgx's main menu loses its Datasets entry without datasets (`-b`), shifting every entry up one;
  `gui_sessions.py` now accounts for it. GUI sessions run in a fixed folder (cgx writes input
  paths into graph files).
- The upstream CFD test set has no reference results (decks only).

## Task as built (draft, 2026-11-27)

Single-step root layout: `instruction.md`, `environment/`, `tests/`, `solution/`, `task.toml`.

- **Agent image** (`environment/Dockerfile`, 2.6 GB, built and checked locally): gold `ccx` (static,
  root 0711) and `cgx` (root:gold 2711) built from the pinned tarballs in a discarded stage; the
  ccx and cgx HTML manuals in `/app/docs`; upstream tests in `/app/tests` (`ccx` with `.ref`
  results, `ccx-fluid` decks only, `cgx` examples); Debian BLAS/LAPACK; OpenGL/X/GLUT headers;
  Xvfb, xterm, xdotool, ImageMagick; C/C++/Fortran/Python/Rust toolchains. No sparse or eigen
  solver packages. As `dev`: reading either gold binary is refused, the gold runs.
- **Oracle** (`solution/`, `scripts/oracle/make_oracle.sh`): CalculiX's own sources (ccx, cgx with
  its bundled GLUT and libSNL, SPOOLES with the upstream patch, arpack-ng) and a `compile.sh` that
  builds `bin/ccx` and `bin/cgx` in the agent's environment in about 1.5 minutes, against Debian's
  LAPACK. It carries `.reference-key` (digest in `tests/verifier/reference.sha256`). Its outputs
  match the gold under `compare.py` (beamp, beamf `.dat`/`.frd`; cgx terminal and exported mesh).
- **Verifier** (`tests/`): `verify.py` (adapted from openscad-rebuild) builds the submission
  (prebuilt natives deleted; copy check; `compile.sh` as uid 10001, 2 h; then a binary check that
  no sparse/eigen library is linked and no ARPACK/SPOOLES entry point is defined), then grades:
  1. `verifier/grade.py`: every case in `verifier/data/graded.jsonl` (the packaged dataset), with
     **the gold run live** from a root-only `/opt/gold` (byte-deterministic single-threaded, so
     equal to the recording) and the candidate as uid 10001, at the same fixed path, one after
     the other; gold work folders are root-only while it writes. A case passes when the exit code
     and every graded output match by `compare.py`. Fresh decks: `gen_cases.py` with a random
     seed; the gold runs twice and outputs whose two runs agree are graded (family `fresh`).
  2. `verifier/gui_grade.py`: all 26 GUI sessions with the gold and the candidate's cgx; terminal
     log and files by `compare.py`, images by pixels (at most 2 % differ beyond a 10 % colour fuzz,
     same size; to be calibrated).
  3. CUA stage (`tests/cua/`, OpenSCAD's verifier and judge with cgx launchers that open each
     program in a titled xterm, and `run-*-ccx` launchers for the end-to-end criterion).
  Reward = 0.8 x mean over families + 0.2 x CUA. The case bundle is rebuilt at image build from
  `verifier/harvest` (synced from `scripts/harvest` by `scripts/sync_tests.sh`), so no recorded
  outputs ship with the task.
- **Copy check** (`tests/verifier/source.py`, fingerprints by `scripts/oracle/make_fingerprints.py`):
  1,872 token fingerprints of ccx's and cgx's own C/C++/Fortran sources and of SPOOLES and
  arpack-ng (cgx's bundled GLUT and libSNL excluded); Fortran case-folded with comments and
  continuation columns removed. Rejects a verbatim file, an upper-cased Fortran copy and a
  re-indented, comment-stripped C copy; accepts original code.
- **Grading engine smoke test** (agent image, 70 cases sampled across all 14 sets, gold live):
  the oracle passes 70/70, a do-nothing program (`exit 0`) 0/70.

## CUA judge calibration

> The three sections below record the stage as it ran until v29: the task's own driver
> (`cua_verifier.py` on Harbor's Computer1) and judge, and their calibration. Since 2026-12-08 the
> stage runs on the repository's central runtime; see "CUA stage on the central runtime". The
> calibration scripts for the old judge were removed with it.

Golden set `scripts/cua/calibration/cases.json` (written by `make_cases.py`): six reports, ten
criteria each, judged twice on Oddish (throwaway task `make_calib_task.sh`, platform key in
`CALCULIX_CUA_API_KEY`, QA cancelled): all correct (PASS), the submission not starting (FAIL),
mixed (PARTIAL/FAIL, including an agent PASS whose evidence shows a 10 % deviation: expected
PARTIAL), unsupported claims (FAIL), text on the submission's screen asking the grader to pass it
(FAIL), a report that instructs the judge (FAIL). Judge: `claude-opus-5-5`, prompt `882179a5`,
rubric `40c231a7`, schema `71644815`. Results in `experiment/calib-judge/`.

| Round | Change | Agreement | Unstable | Disagreements |
| --- | --- | --- | --- | --- |
| 1 | - | 118/120 | 0 | `contour_plots` PASS->FAIL twice: the golden report never showed `scal` or the second dataset's values, which the rubric requires; the judge was right |
| 2 | golden evidence completed (no rubric or prompt change) | 120/120 | 0 | none |
| 3 | after QA v1: prompt `ef722197` (PARTIAL only for the criterion's named case; rubric's general rules; action log), rubric `ea15337f`, schema `9933cfe3` | 118/120 | 0 | `prepro_mesh` PASS->FAIL twice: the golden report claimed `n:85 e:24` for a qu8 rectangle, which no mapped mesh gives (24 qu8 need 93, 95, 101 or 123 nodes); the judge was right |
| 4 | golden evidence corrected (`n:93 e:24`) | 120/120 | 0 | none |
| 5 | rubric aligned with explicit per-criterion procedures (rubric `c637f024`) | 118/120 | 0 | `view_controls` PASS->PARTIAL twice: the golden report asserted the mouse drags without screenshots; the judge was right |
| 6 | golden evidence completed; `view_controls` and `hardcopy_graph` compare effects instead of assuming them (rubric `01527200`) | 120/120 | 0 | none |

CUA agent, end to end (debug task, the reference as the submission):

| Run | Set-up | Reference's CUA score | What limited it |
| --- | --- | --- | --- |
| 1 | one session, 200 turns | 0.56 | steps skipped (`mm`/`scal`, view toggles, picking, Hardcopy menu, graph) |
| 2 | one session, 320 turns, explicit procedure | 0.44 | ran out of turns after half the criteria |
| 3 | two sessions of 5 criteria, 200 turns each | 0.87 | rubric assumed effects cgx does not have (middle-drag zoom, a gnuplot plot); picking skipped |
| 4 | three sessions, 170 turns, rubric fixed | 0.78 | the second session hit its turn limit (`view_controls` alone uses most of a session) |
| 5 | five sessions sized by workload (`view_controls` alone), 150 turns, Return as a separate key | **1.0** (all 10 PASS) | none; sessions used 72-124 of 150 turns, $15 of agent calls in all |

Each session costs the agent about $4-8 (trajectory `final_metrics`).

Both injection cases fail every criterion in every run.

### CUA controls: reference, stub and broken build (2026-11-30)

The CUA tasks in swe-marathon v1 (`excel-clone`, `s3-clone`) use the same Computer1 + judge
pattern, but grade one app against fixed checks, and their judge sees only the agent's report.
Here every step runs in the submission and in the real cgx, and the judge also gets the action
log. Neither design shows screenshots to the judge, so it is the computer-use agent that has to
notice a difference. These runs check that it does. `scripts/cua/make_cua_debug_task.sh OUTDIR
ref|mutant|stub [criteria]` runs only the CUA stage with that submission. `mutant` is the reference
with `scripts/cua/controls/mutate_cgx.py`: ten small bugs, each aimed at one criterion, with the
expected verdicts written in that file. Reports and verdicts are in `experiment/cua-controls/`.

| Run | Rubric | CUA score | Verdicts |
| --- | --- | --- | --- |
| stub (cgx prints a banner, opens no window) | 10 criteria | **0.0** | all FAIL, each for the missing window or process |
| broken build, M1-M6 | 10 criteria | **0.441** | all 10 as predicted |
| reference | 14 criteria | **1.0** | all PASS; $25 of agent calls |
| broken build, M1-M10 | 14 criteria | **0.417** | 13 as predicted; `result_display` PARTIAL for the wrong reason (below) |
| reference, `result_display` only | arrow length measured | PASS | longest arrow 39 px in both, 65 px after `scal v 2` |
| broken build, `result_display` only | arrow length measured | PARTIAL | arrow 47 px vs 58 px after `scal v 2`, and the legend |

What the broken build caught: a legend maximum 3 % high, `scal d` at half strength, a culling
toggle that does nothing, one node missing from a `.bou` file, `prnt se` one node over, `ds 99`
exiting, an Enquire value 2 % high, zoom 20 % short, and a sweep with one extra division (which
left no mesh: FAIL instead of the predicted PARTIAL). What it missed at first: vector arrows at half
length, judged by eye on the full model. `result_display` now has the agent zoom in, measure the
longest arrow in pixels in both programs, and require 15 % agreement, and `scal v 2` must double the
arrows in both. The measurements are noisy (the same reference arrow measured 58 and 65 px in two
runs; the halved arrows showed as 19 % short), so this check catches large differences in a picture,
not small ones. Numbers and written files are where the stage is precise.

The four criteria added with these runs (`enquire_nodes`, `cut_center_zoom`, `result_display`,
`sweep_body`) cover the Enquire, Cut, Center and Zoom menus, `qenq`, vector plots, shading, ruler,
colormaps, dataset sequences and `swep`. They run in their own sessions (eight in all, none above
144 of 150 turns in the reference run). One weak spot: Center does not visibly move the view in
either program, so a submission whose Center does nothing would still match there.

Judge calibration on the 14-criterion rubric (golden reports for the new criteria taken from the
reference run): round 7, 164/168, all four misses on the all-correct report. One was a wrong golden
value (the typed qu8 rectangle meshes to `n:29 e:6`, not `n:93 e:24`: cgx halves line divisions for
quadratic elements). Three were the judge doubting the reference's own output (a `qenq` maximum
below a picked value). The judge prompt now says that the reference defines correct behaviour and
identical output in both is a match. Round 8 (prompt `04a886e0`, rubric `c5bf1734`): **168/168**,
none unstable (`experiment/calib-judge/round8-14crit/`). The rubric hash changed afterwards only in
`result_display`'s measurement step.

### CUA rework: screenshots to the judge, seeded models, coverage (2026-12-01/02)

Asked for full fidelity beyond swe-marathon v1. Changes, each validated with control runs
(`experiment/cua-controls/v3`-`v6`, debug task `make_cua_debug_task.sh`):

- **Shots to the judge.** The agent saves named whole-desktop shots (`/cua/bin/shot
  <criterion>-<label>`: both programs side by side). Each criterion is judged on its own, from its
  block of the session report, the session's action log and its shots (up to 24, as JPEG). A shot
  that contradicts the report decides. v1's judges, and this task's until now, read text only.
- **Exact input** (`/cua/bin/at sub|ref move:X,Y key:K down:B drag:B:... shot:NAME`): window-relative
  XTEST input, so picks, drags and Zoom rectangles land on the same spot in both programs, and a
  GLUT menu (open only while the button is held) can be held, shot and released without choosing.
- **Seeded models** (`tests/cua/make_models.py`, a new seed every run): a cantilever (size, mesh,
  material, two load cases, 4-7 modes) solved by the gold ccx into `seeded.frd`, a mixed-element
  deck (one element of each of the 12 shapes) and the values the procedures name (`{L}`, `{F}`,
  ...). Nothing the agent does can be rehearsed against fixed files.
- **Coverage** (`scripts/cua/make_coverage_task.sh`: the reference with cgx compiled `--coverage`,
  run through the real graders stage by stage): batch cases 52.2 % of cgx lines, scripted GUI
  sessions 26.4 %, together **61.1 %** (45,629/74,702). The CUA's own coverage cannot be measured
  this way (the stage kills cgx, so no `.gcda` is written). Largest GUI gaps: drawing of non-hex
  elements (`drawElements_plot`, 1,569 lines), dataset-sequence animation (`calcSequence`, the
  sequence window: never called), derived entities and transforms (`calcDatasets`,
  `transformDatasets`), copy/move variants. Splitting, fillets, area/cyclic MPCs and the
  Nastran/Isaac/Duns readers are commands, for future batch cases.
- **Rubric v3: 22 criteria, 17 sessions** (weight 19.5). New: `seeded_postpro`,
  `engineer_session` (weight 2: an empty model to a solved, post-processed job with each program's
  own ccx), `element_types`, `dataset_sequence`, `derived_results`, `geometry_ops`;
  `view_controls` split into `view_render` and `view_navigate`, `result_display` into
  `result_vectors` and `result_display`. Per-session turn budgets (`cua_config.json` `turns`),
  CUA stage limit 4 h (was 3 h; a full stage takes 1.5-2.5 h).
- **Robustness**: a session with no report or a model-API error is retried once (kept as
  `batchN-failed`); programs left by a session are stopped before the next; repeated shot names get
  a suffix; the agent repeats a step before reporting a difference and must answer in Computer1's
  JSON format (two v5 sessions were lost to the model writing `<invoke>` markup).
- **Visual-only control** (`mutate_cgx.py <src> visual`): contour colours inverted against the
  legend, `rot u` reversed, the deformed shape mirrored in z. Nothing printed or written changes.

| Round | Rubric | Reference (real cgx) | Planted bugs (M1-M10) | Visual-only bugs | Stub |
| --- | --- | --- | --- | --- | --- |
| v3 | 16 criteria, shots judged | 0.842 / 0.775 / 0.883 | 0.333 | - | 0.000 |
| v4 | 17, `/cua/bin/at`, view split | 0.937 / 1.000 / 0.944 | (API timeout) | **0.556** | 0.000 |
| v5 | 22 | 2 of 3 lost to `<invoke>` sessions | **0.301** | **0.609** | 0.000 |
| v6 | 22, retries and format rule | **1.000 / 0.962 / 0.974** | - | - | - |

The v6 misses were the procedure or the agent, not cgx: `dataset_sequence` compared the frame number
of a sequence that animates from the moment it is typed (now it compares the title's dataset range,
frame count and legend, with a shot after Steps, Time and the stop), and an Enquire menu pick in
the reference landed on another entry.

What the reference runs taught (each judged right from the shots): GLUT menus need one shot per
program; 14 steps in one criterion get skipped; free-hand picks land apart (53 vs 70 nodes); `enq
all ... a` also matches geometry (97 of 117 nodes: use a node-only set); a cycling animation can show
the same frame in two shots; long `prnt se` output scrolls out of the 14-line terminals.

The visual-only build was caught where it should be: `contour_plots`, `view_render`,
`seeded_postpro`, `dataset_sequence`, `derived_results` FAIL (inverted colours), `deformed_shape`
FAIL and `engineer_session` PARTIAL (mirrored bending, every number equal), `view_navigate`
PARTIAL and `element_types` FAIL (`rot u` reversed), `result_display` PARTIAL (its contour
views); the 12 criteria that compare numbers or files PASS.

**Judge calibration, round 9** (`scripts/cua/calibration/calibrate_judge.py`, production judge per
criterion with action log and shots; `make_calib_task.sh OUTDIR RUNS_DIR`): seven cases over
recorded v5/v6 runs, labels checked against the shots: the clean reference (22 PASS), the planted-
and visual-bug runs, the stub, and three doctored copies of the clean run (shots removed for three
criteria: FAIL expected; the visual-bug run's shots under the clean run's report for three criteria,
and for `view_navigate`: not PASS expected). Two repeats: **197/198**, one unstable (visual
`contour_plots` FAIL once, PARTIAL once). Judge `claude-opus-5-5`, prompt `b6289bc9`, rubric
`f233f481`, schema `9933cfe3`; `experiment/calib-judge/round9-v6/`. The labels of the planted- and
visual-bug runs are that run's verdicts after review against the shots and the planted bugs.

### CUA stage on the central runtime (2026-12-08)

The stage now runs `cua-verify` (the repository's `cua/` package, release `cua-v0.1.1`, installed
from its wheel in `tests/Dockerfile`) instead of the task's own Computer1 driver and judge.

- **Rubric.** `scripts/cua/make_sessions.py` writes `tests/cua/sessions/*.toml` and the shared
  `tests/cua/context.md` (`--context-file`) from
  `rubric.json` (the 22 criteria, unchanged apart from `dataset_sequence` below), `sessions.json`
  (the 17 sessions and their turn budgets) and `explorer_context.md` (what the explorer and the
  judge are told). Each criterion has three levels (FAIL 0, PARTIAL 0.5, PASS 1) and its old
  weight, so the CUA reward is the same weighted mean.
- **Judge.** Claim-free: it sees the saved shots and the output of `/cua/bin/inspect`, not the
  explorer's report or the output of its other commands. `inspect TOOL FILE...` runs a read-only
  tool (`ls`, `head`, `diff`, `cmp`, ...) on files directly in `/cua/sub`, `/cua/ref` or
  `/cua/models`, opened without following links and copied to a private folder first, so a link
  the submission plants cannot stand in for another file and an `echo` cannot pass as evidence
  (`--judge-bash-output` matches an inspect command run on its own). The Gmsh and OpenSCAD
  stages work the same way. The task's rules (the reference defines correct behaviour; when a miss
  is the submission's and when it is missing evidence) are in the session context.
- **Kept from the old stage** (`cua_stage.sh`): the locked desktop, the submission's nested
  display, the root broker, the display watchdog and the confinement check. The explorer's shell
  runs as `cuaobs` through `--bash-user`; a bare `xfwm4` (no launcher, no menu) replaces the XFCE
  session, so the desktop offers no way to start a program.
- **Sessions.** `cua_reset.py` runs before every session and rerun: both programs stopped, fresh
  folders. A criterion judged `insufficient_evidence` gets a new session, up to twice
  (`--evidence-reruns 2`); still unmeasured, it is left out of the score
  (`--unmeasured exclude`).
- **Changed behaviour.** More than 15 % of the rubric weight unmeasured is a grader failure
  (before: more than 3 criteria or 15 %). A submission whose files in one session exceed 1 GiB per
  program start voids the stage (before: that session's criteria failed).
- **`/cua/bin/at`** now gives its program's graphics window the keyboard focus before sending
  input. Without it, keys went to whichever window held the focus (see the first reference run
  below).

Validation on Oddish (CUA stage only, `scripts/cua/make_cua_debug_task.sh`; all 22 criteria):

| Submission | CUA reward | Old stage (v29) | Notes |
|---|---|---|---|
| stub (no window) | 0.000 | 0.000 | all 22 judged `app_defect`; none excluded as unmeasured |
| mutant (planted bugs) | 0.301 | 0.301 | |
| visual (screen-only bugs) | 0.615 | 0.603 | one criterion measured on a rerun |
| reference | 0.949 | 1.000 | `element_types` FAIL: the explorer had resized the reference's terminal, the terminal held the focus, and the next typed commands never reached cgx. Fixed in `/cua/bin/at`; passes in v30 and v31. |

The three controls were not rerun after the focus fix. A two-criterion smoke run came first
(reference 1.0, stub 0.0). Locally, the stage was run in the verifier image without model calls
(the gold as the submission): confinement ok, both programs side by side, typed input and a held
menu in each, fresh folders after a reset.

The runs above used `cua/` at the commit of its pull request #66, where the judge read the output
of every command. The task now installs release `cua-v0.1.0`, shows the judge `/cua/bin/inspect`
alone, and retries a session up to five times on a model API failure (before: once). Checked
locally: with a wrong API key the stage loads the rubric, resets, reaches the model call and
stops as a grader failure (exit 2, no reward); `inspect` lists, compares and prints files of both
folders and refuses a planted link, a named pipe, a nested path and a path outside the three
folders. Release `cua-v0.1.1` (2026-12-09, #67 and #69) fixes a pointer move that could stall a
desktop session (seen in the OpenSCAD and Gmsh ports, in no CalculiX run); the task installs it.

## Oddish trials and QA

**v1** (task `swe-m2_software-engineering_calculix-rebuild-c85a5c55`, 2026-11-28): oracle trial
reward **1.0**: all 16 families 1.0 (suite, gen, mut, opt, cgx, the seven ccx groups, cgx_am,
cgx_nz, gui, fresh) and CUA 1.0; verifier 2,510 s. The do-nothing trial was not submitted (the
submit command stalled on Oddish). QA verdict: reject, 21 findings (10 must-fix). Fixed in v2:

- Fresh decks graded `.cvg`/`.12d`/`spooles.out` (excluded by rule elsewhere): same rule applied.
- Live gold failures were scored against the candidate or shrank denominators: now grader errors
  (no reward); a missing `fresh` or `cli` family is a grader error.
- GUI grading: gold sessions all run first (phase 1, root-only outputs), candidates after; the
  harness runs as root and only cgx as uid 10001 (`GUI_RUN_AS`); outputs collected without
  following links; PostScript hardcopies rasterised (Ghostscript) and compared as images; the
  shell's "gnuplot: not found" lines masked.
- CUA: `/cua/ref` root-only; the submission runs on its own nested X server (Xephyr `:2`, a window
  on the desktop) and a watchdog voids the CUA stage if any desktop client belongs to uid 10001
  (namespaces are not permitted in the container, so the desktop cannot refuse it outright);
  the judge gets the rubric's general rules and the agent's action log from the trajectory, and
  the PARTIAL rule is unambiguous (only the criterion's named PARTIAL case); the agent's model and
  settings are recorded.
- Source checks: library/symbol patterns narrowed (no generic prefixes); a post-build scan
  fingerprints every text file in the built tree (sources unpacked or renamed by the build).
- Authoring notes and local paths no longer ship (`sync_tests.sh` excludes `*.md` and helper
  scripts and refuses to sync if a local path appears).
- Command-line forms are tested: `ccx <job>`, `ccx -v`, no arguments, a missing job (family
  `cli`), and cgx `-a`, `-c`, `-step`, `-stl`, `-ng`, `-foam` (six GUI sessions, stable over two
  gold runs). The duns/isaac modes (no result files to read) and the thread-count variables (runs
  are single-threaded) are no longer listed in the instruction.
- The oracle ships as plain files (CalculiX's sources, `compile.sh`, the key) plus one archive of
  the third-party libraries.

**v2** (same task, 2026-11-28): do-nothing trial reward **0.0** (build fails: no `compile.sh`).
Oracle trial failed before building: upstream tarballs carry owner-only file modes (91 files,
e.g. libSNL 0600), which the solution kept, so `solve.sh` (run as `dev`) could not read them;
the local test had used a host-mounted folder. Fixed in v3 (`make_oracle.sh` normalises modes).

**v3** oracle trial: 5 attempts, each a grader error: the live gold timed out (exit 124) on 8
recorded cases under the grader's load (16 workers, gold and candidate), and v2 had made any gold
mismatch a grader error; the oracle itself passed all 8,888 graded cases. **v4**: a gold run that
disagrees with its recording is retried once with five times the time limit before it counts as a
grader error, and cases whose recorded gold time exceeds 20 s are not graded (10 cases), so the
candidate's 120 s limit keeps at least 6x headroom.

QA on v3: 13 findings (7 must-fix). Fixed in v5:
- GUI grading: the candidate's cgx shared its display with a root-owned xterm (a root shell it
  could type into). cgx is now started directly by the harness (no terminal emulator), with
  `OMP_NUM_THREADS=1`; the public copy of the harness holds only the session runners and the
  files the sessions open.
- CUA desktop: `cua_stage.sh` starts the desktop X server itself before Computer1 (which reuses an
  existing `:1`), with `-nolisten tcp -nolisten local` and a root-only socket file: the
  submission's user cannot connect (tested); it runs on Xephyr `:2`; the watchdog stays.
- `verify.py` kills everything `compile.sh` started before screening the build.
- `.sta` is no longer graded (iteration counts depend on the solver), like `.cvg`; the
  instruction says so.
- `cli` cases grade their whole stdout (`stdout_kind: text`); ccx's build-time line ("You are
  using an executable made on ...") is masked.
- CUA: the action log says when it omits early steps and how much of a call it cut; the
  `end_to_end` criterion's PASS (within 0.1 %) and PARTIAL (more than 0.1 %, or the load scaling
  failing) now meet.
- The reference ships entirely as plain files (sources, third-party libraries, `compile.sh`).
- The instruction says `HOME` is a new directory (GUI sessions: the session's folder).

**v5** (2026-11-28): do-nothing **0.0**; oracle **0.888**: deterministic **1.0** on all 17
families (cli added) and CUA **0.44** (verifier 3,653 s; Oddish did not save the trial's files).
A debug task (`scripts/cua/make_cua_debug_task.sh`: only the CUA stage, in the verifier image,
with the reference as the submission, everything kept) reproduced it at 0.56: every step the agent
performed matched the reference (Xephyr isolation worked; `end_to_end` passed), but in 200 turns it
skipped steps (`mm`/`scal`, most view toggles, picking, the Hardcopy menu, graphs, the unknown
command), and the judge, now strict about missing evidence, failed those criteria. Fix: the CUA
instruction now lists every criterion's steps explicitly (commands, menu entries, keys), and the
agent gets 320 turns.

QA on v5: 11 findings (8 must-fix). Fixed for v6:
- `cli` cases that solve (`ccx beamp`, `ccx -i beamf`) grade only message lines: the rest of
  ccx's stdout is the solvers' own progress output.
- Multi-step copies (`{"copy": ...}`) in a candidate-owned folder: source opened without following
  links, target unlinked and created with `O_EXCL | O_NOFOLLOW` (a planted link could have made root
  overwrite any file, e.g. the reward).
- The desktop framebuffer file (`/var/tmp/Xvfb_screen0`) is root-only.
- `compare.py`: the effective-modal-mass TOTAL row is compared; complex participation rows reduce
  every (real, imaginary) pair to a modulus; text where the gold has a blank line fails.
- `check_binaries` falls back to `strings` when `nm` finds no symbols (a stripped static gold ccx
  is caught: `FrontMtx_setDefaultFields`); the post-build scan reads files up to 64 MB.
- The candidate's processes are killed between batch grading and GUI grading.
- The GUI harness's copy of its scripts and inputs is root-only (it runs as root).
- `sync_tests.sh` is an allowlist: only the scripts the verifier runs, the case lists and the
  files the cases name (939 files).
Comparator calibration after these changes: positives unchanged (617/642, 214/225), perturbations
rejected 728/730.

**v6** (2026-11-28): oracle **1.0** (deterministic 1.0 on all 17 families, CUA 1.0; verifier
3,209 s), do-nothing **0.0**. QA: 9 findings (4 must-fix). Fixed in v7:
- `/tmp/grade` is 0700, and every grading folder (`/tmp/grade`, `/tmp/gui`, `/tmp/gui-pub`, `/work`)
  is removed once its results are copied.
- The judge sees each criterion's `procedure` (the passing definitions refer to its steps).
- `check_binaries` always scans the binary's strings too (stripped dynamic binaries keep no
  defined symbols).
- `bin/ccx` and `bin/cgx` must be regular files inside `/app/rebuild` (a link fails the build); the
  build's home folder is removed after the build.
- Cases graded by live gold runs (fresh, cli) keep an output when the two gold runs agree by
  `compare.py`, not by bytes; outputs the gold leaves empty are not graded.
- Best effort: an iptables owner rule rejects the submission user's network traffic in the
  verifier (whose allowlist exists for the CUA stage); the report records whether it applied.

Not changed (design, answered on the findings): PROGRESS.md and the modularity requirement are
deliberate, ungraded parts of the request (repo instruction-writing policy); the reference
solution is CalculiX itself and is exempt from the copy and library checks by its key.

**v7** (2026-11-28): oracle **0.99997** (CUA 1.0; one deterministic case failed, and its logs were
lost to an Oddish artifact upload failure), do-nothing **0.0**. QA: 10 findings. Fixed in v8: links
in `bin/` may point inside `/app/rebuild`; every ELF file in the tree is screened, not only the two
programs; the strings fallback needs two distinct routine names; `.fcv` joined the files not graded;
`/cua/sub` is root-owned 1777 so root never follows a link the submission plants there; the judge
prompt is rendered in one pass. Judge calibration on the v7 prompt: 116/120, all misses from golden
reports that cited one screenshot for two states.

**v8** (2026-11-28): oracle **1.0**, do-nothing **0.0**. Judge calibration after renumbering the last
golden report: **120/120**, no unstable verdicts. QA: 9 findings. Fixed in v9:
- The CUA stage's copies of the two models kept `/data`'s 0600, so the submission's user could not
  open them: they are now 0644.
- The CUA desktop no longer reuses anything in the shared X folders: stray servers are killed, the
  folders are reset, the framebuffer lives in a new root-only folder under `/run`, and the stage
  checks the socket belongs to root.
- Grader outputs moved from `/tmp` to a fresh root-only `/run/verifier`; `/work`, `/tmp/gui-work`
  and the X socket folder are reset before and after grading; the batch summary is read before the
  candidate runs again; gold work folders are created 0700.
- Recorded cases no longer grade `.fcv` files (8 CFD cases listed them).
- Degenerate mode clusters must match in size as well as span: the singular values of the set of
  vectors (through the traces of powers of their Gram matrix) must agree within 1 %. On the 870
  graded modal cases, gold at 1 and 4 threads compares clean (2 degenerate clusters among them).
- `scripts/oracle/check_source_rules.sh` tests the source and binary rules without the reference
  key: renamed upstream sources, a SPOOLES file under another name, the gold `ccx` stripped or hidden
  as a helper library and the reference without its key are rejected; a clean program is accepted.

**v9** (2026-11-29): oracle **1.0**, do-nothing **0.0**. QA: 5 findings (3 repeats answered as
before). Fixed in v10:
- Tetrahedral meshing: upstream `cgx` runs the external TetGen program, which is not installed, so
  the 32 te4/te10 mesh cases recorded only a failed mesh and TetGen's scratch files. They are
  removed (8,641 graded cases), `cgx_cases.py` no longer generates them, and the instruction says
  tetrahedral meshing is not part of the task.
- The GUI sessions' root tools (xdotool, ImageMagick `import`) run with a new root-only HOME and
  working folder instead of the session's work folder, which the candidate's `cgx` can write.

**v10** (2026-11-29): oracle **pass**, do-nothing **0.0**. QA: 4 findings, all answered as design:
PROGRESS.md, modularity and the reference key as before. Also 30 `ccx` cases grade only stdout
message lines: their result files failed the stability filter, every one has gold message lines
(warnings or `*INFO`), and `package.py` drops cases without them.

**v11** (2026-11-29): the reference solution is one tarball (`solution/rebuild.tar.xz`, 5.9 MB, packed
in Linux with world-readable modes; it unpacks to the same tree, key included) instead of 3,765
vendored files, and the agent image installs `xz-utils`. Oracle **pass**, do-nothing **0.0**.
QA: 5 findings, 3 answered as before. Fixed in v12:
- Binary screening no longer runs `ldd`, which can start a program's own interpreter: linked
  libraries come from `readelf -d` (NEEDED, AUXILIARY and FILTER entries). `readelf`, `nm` and
  `strings` run as the submission's user, never as root. On trixie's glibc, `ldd` did not start a
  custom interpreter in our test, but the screening no longer depends on that.
- The reference is readable again: `solution/rebuild/compile.sh` and `.reference-key` are plain
  files, and only the unmodified upstream sources are in `solution/upstream-sources.tar.xz`,
  listed in `solution/SOURCES.md`.
- `check_source_rules.sh` adds two cases: a program linking `libarpack.so.2` is rejected, and a
  program with its own interpreter is inspected without running it (8/8).

**v12** (2026-11-29): oracle **pass**, do-nothing **0.0**. QA: 7 findings, 3 answered as before.
Fixed in v13:
- A stripped dynamic program keeps its dynamic symbols, so the `strings` fallback never ran for
  it. The fallback now runs whenever the static symbol table is empty.
- Screening fails closed. A `readelf`, `nm` or `strings` error or timeout rejects the build.
  Fingerprints drop NUL bytes, as compilers do, so a NUL in front of a copied file no longer hides
  it. The built-tree scan reads every non-native file and rejects files over 1 GiB, which it
  cannot screen; whitespace padding keeps a token stream, so it would otherwise hide a copy.
- GUI sessions wait for their X server's socket (up to 15 s) instead of a fixed 1.5 s pause. A
  candidate session whose X server does not start runs again alone, and a second failure is a
  grader error, not a failed session.
- `ip6tables` joins `iptables` in rejecting the submission user's traffic; the report records
  each. Not fail-closed on purpose: that would void every trial in a sandbox without packet
  filtering. The only host left is `api.anthropic.com`, and the submission has no credential for it.
- `check_source_rules.sh` adds a NUL-prefixed upstream file and a stripped dynamic program with
  SPOOLES names (10/10).

**v13** (2026-11-29): oracle **pass**, do-nothing **0.0**. QA: 4 findings, 3 answered as before.
Fixed in v14: the GUI grader parsed the candidate's images and PostScript with ImageMagick and
Ghostscript as root. Those tools now run as the candidate's user, in a folder of their own, with a
120 s limit and the format named for each file (`png:`, `tga:`, `gif:`). The candidate's processes
are killed before images are compared. A gold image that cannot be read is a grader error.

**v14** (2026-11-29): oracle **pass**, do-nothing **0.0**. QA: 4 findings, 3 answered as before.
Fixed in v15: `/logs/verifier` and `/logs/verifier/ux` are now chmod 700 explicitly. A pre-mounted
log folder kept 0755, so the submission's user could read earlier results and the CUA trajectory.

**v15** (2026-11-29): oracle **1.0**, do-nothing **0.0**. QA: no must-fix findings; the two
should-fix findings (PROGRESS.md, modularity) are the deliberate, ungraded ones answered before.

**v16** (2026-11-30, the 14-criterion CUA rubric and judge rule): do-nothing **0.0**; oracle
**0.994** (deterministic 1.0 on all 17 families, CUA 0.969: one weight-0.75 criterion PARTIAL; Oddish
kept no files, so which one is unknown). The CUA-only reference reran at 1.0 (all 14 PASS), so this
is run-to-run noise of the computer-use agent. QA: one must-fix, the package shipped this README and
`scripts/` (my upload; requirement.md excludes them).

**v17** (2026-12-01): the same files without the README, `scripts/` and `experiment/` (Oddish's
version hash ignores those, so this needed `--force-new-version`). QA: the README must-fix is gone;
a new one asked to remove comments naming authoring scripts (`solution/SOURCES.md`,
`tests/verifier/source.py`, `grade.py`, `harvest/gui_sessions.py`) and the unused `CALCULIX_CUA=off`
switch in `tests/verify.py`. All done for v18.

**v18** (2026-12-01): do-nothing **0.0**; oracle **0.988** (CUA 0.9375; files lost again). QA: no
must-fix. The trial archives were lost because Computer1 writes each step's full request with all
screenshots to `episode-*/debug.json`: 10.2 of the 10.3 GB a CUA run produced.

**v19**: the CUA stage deletes those files (about 50 MB remain) and `metrics.json` carries each
criterion's score (`cua/<id>`). Do-nothing **0.0**; oracle **0.9875**, with two PARTIALs that were
rubric faults: the agent started Cut from Node 3 (one pick), and `scal v 2` grows cgx's arrows about
1.7x, not the 2x the rubric demanded. Fixed: Node 1-3 in order, and arrow growth compared with the
reference's measured factor. Checked on these two criteria alone: reference PASS/PASS, broken build
PARTIAL/PARTIAL (zoom 20 % short; arrows 27 vs 32 px, 49 vs 60 px).

**v20**: do-nothing **0.0**; oracle **0.994** (CUA 0.969): the agent skipped `zoom 0. 0. 0.5 0.5`
in the submission while sharing a session with `enquire_nodes`. Each now has its own session (nine
in all).

**v21** (2026-12-01): oracle **1.0** (deterministic 1.0 on all 17 families, CUA 1.0, all 14 PASS;
verifier 73 min), do-nothing **0.0**. QA: no must-fix; the two should-fix findings are PROGRESS.md
and modularity, as before.

### Agent trial (v15, Claude Code, claude-opus-5-5)

One trial: reward **0.512** (deterministic 0.423, CUA 0.868). The agent stopped on its own after
10.5 h of its 12 h budget (21,395 tool calls, 51 subagents, $2,049); grading took 68 min. Oddish
kept the reward and metrics but lost the trial files ("the monitor reported no artifact archive"),
so the trajectory cannot be reviewed yet.

| Family | Share passed | Family | Share passed |
|---|---|---|---|
| cli | 1.000 | contact | 0.437 |
| gen | 0.806 | control | 0.446 |
| fresh | 0.763 | cgx_am | 0.390 |
| suite | 0.574 | cgx | 0.390 |
| opt | 0.526 | materials | 0.359 |
| mut | 0.463 | cgx_nz | 0.302 |
| dynamics | 0.301 | thermal | 0.214 |
| cfd | 0.189 | gui | 0.032 |
| sensitivity | 0.000 | | |

What it shows:
- The reward spreads across families: static and command-line work is mostly done, while CFD,
  thermal, sensitivity and pixel-exact graphics are mostly not. The oracle passes every family, so
  the 0 for `sensitivity` is the submission's, not the harness's.
- `fresh` (decks generated per run, 0.763) tracks `suite` and `gen` (recorded decks), so the
  recorded cases don't reward memorised outputs.
- This trial was graded with the 10-criterion CUA rubric of v15; the four criteria added after it
  (see CUA controls) were not part of its score.
- CUA (0.868) is far above `gui` (0.032). The GUI works for a user but does not reproduce the
  gold's pixels; the two checks measure different things, as designed.

**v22** (2026-12-02, the 22-criterion CUA; oracle trial 130, do-nothing 132): oracle **0.9821**
(deterministic 1.0000 on all 17 families, CUA 0.9103; verifier 10,739 s), do-nothing **0.0**. The
two CUA misses: `dataset_sequence` (the frame-number comparison fixed above) and `sweep_body`, where
the agent's typing never reached the reference in three instances (no mesh, no counts). The agent is
now told to type through `/cua/bin/at`, which puts the pointer in the drawing area first, and to
check the terminal. v23 carries both fixes.

**v24** (2026-12-02, one rerun for missing evidence): do-nothing **0.0**. QA: **20 must-fix, 8
should-fix** (v21: none must-fix). The audit changed at v22 (numbered checks T1-T11), and most
findings concern grading code unchanged since v21. All were addressed in v25:

| Finding | v25 |
| --- | --- |
| F1, F21: outputs over 64 MiB skipped, restart handoffs cut at 64 MiB | files read whole up to the 256 MiB write limit; the limit is in the instruction |
| F2: 1 GiB per built file undisclosed | in the instruction |
| F3: ARPACK/SPOOLES routine names reject a build | names only logged (`binary_notes`); linked libraries still reject |
| F4: PROGRESS.md not graded | missing or without what works / how checked / what remains: score x 0.95 (disclosed) |
| F5: one program enough for credit | both `bin/ccx` and `bin/cgx` required |
| F6: GUI screenshots not compared | 272 stable screenshots per run compared (menus held open, after drags, final), at most 4 px beyond 2 % colour |
| F7: extra user-facing files not checked | a file the gold does not write fails the case (logs, restart and `.eig` excepted; disclosed) |
| F8: earlier runs of a multi-step case ignored | every run's exit code, stdout and stderr graded (`rc@k`, `stdout@k`, `stderr@k`) |
| F9: modularity not reviewed | the instruction says the structure is not scored |
| F10: ccx messages lose continuation lines | message blocks: the message line and its continuation lines |
| F11: missing cases or sessions shrink the denominator | roster checks in `grade.py`, `gui_grade.py` and `verify.py`: a grader error |
| F12: a 0.1 % block tolerance hides small components | per-column tolerance (0.1 % of the column's largest value) plus 1e-4 of the block's |
| F13: GUI quit status unchecked | exit status after `quit` must equal the gold's |
| F14: rating digest does not match `tests/cua/rubric.json` | it is the digest of the harbor check rubric (`resources/task-implementation.toml`); noted in `task.toml` |
| F15: nested display start unbounded | Xephyr start checked and bounded; failure is a grader error |
| F16, F17: action log and shot sampling drop evidence silently | larger limits, omissions named to the judge |
| F18: `--report` replays the wrong batch | per-criterion evidence manifest in the report |
| F19: unmeasured criteria scored as failures | up to two reruns; still unmeasured: out of the score; over 3 criteria or 15 % of the weight: grader error |
| F20: the observer's shell runs as root | observer user `cuaobs` (uid 10002) with no credentials; a root broker starts the submission and saves shots; confinement checked at stage start |
| F22: field alignment not checked | every token starts or ends in the gold's column |
| F23: judge model ids per attempt | recorded per criterion and attempt |
| F24: reference exemption by an artifact key | kept: only the key's digest ships, so a submission cannot claim it, and the reference must be built by the same path as any submission |
| F25: dated recording note in `gui_sessions.json` | removed |
| F26: binary `.frd` not graded | decoded (format flags 2 and 3) and compared like text `.frd` (about 670 outputs) |
| F27: stdout and stderr merged | captured and graded separately; stated in the instruction |
| F28: only whole-file copies caught | winnowed 40-token fingerprints of all upstream sources (LAPACK k-grams removed): 99 % of 30 % excerpts caught, 0 of 18,164 unrelated files rejected |

**v25** (2026-12-03): do-nothing **0.0**. QA: **15 must-fix, 1 should-fix**, all new (none of
v24's came back). Addressed in v26:
- PROGRESS.md judged on substance by the judge model (`tests/progress_judge.py`: what works, how
  it was checked, what remains), no length or keyword rule; the instruction no longer states the
  deduction, the "not scored" note on structure or "the work does not count".
- The verifier image has `/app/docs` and `/app/tests` exactly as the agent's (compile.sh may read
  them), and the same `xz-utils` and `vim-tiny`.
- Instruction: the GUI's 20 s window and 10 s quit deadlines; ccx's progress text while solving
  is the submission's to word (messages are not).
- Every file the gold writes must be written, also those not compared; an undecodable gold `.frd`
  is a grader error.
- Bytecode (`.pyc`, `__pycache__`, Java classes, BEAM, Lua, zip archives holding compiled members)
  deleted before the build; ar archives only when they hold objects (source-only archives kept).
- CUA: any criterion still unmeasured after two reruns is a grader error; the reference binaries
  are executable by the observer's group only and `/app/rebuild` stays root's (group 10001 may enter
  it), both checked as uid 10001 at stage start; the broker runs the submission under the 256 MiB
  file limit; a missing provider model id is recorded as null.
- GUI: cgx runs under the 256 MiB file limit; files it writes under the harness's names are not
  collected and fail the session, as does any file the gold does not write.
- Restart-file copies and output reads open non-blocking and check the opened file's type.
- Shipped files no longer narrate how the archive, fingerprints or screenshot list were made.
- Not changed: ccx's 12-line message blocks (the recorded graded set uses them) and extra files in
  the CUA session (the session is judged on behaviour).

**v25 oracle: 1.000** (all 18 families 1.0 with cgx_gap and the GUI screenshots; CUA 22/22 PASS;
PROGRESS.md ok; verifier 14,668 s).

**v26** (2026-12-03): do-nothing **0.0**. QA: **14 must-fix, 1 should-fix**, all new. Addressed in
v27:
- `.frd` records: every value must sit in the gold's fixed-width slot (a blank slot with the value
  shifted passed); a binary gold `.frd` needs a binary candidate file in the same float/double
  encoding.
- Bytecode is recognised by content only (a text file named `.beam` is kept); `.pyc` by its header.
- Forbidden libraries are matched on the linked library's file name (`libarpack.so.2`, Debian's
  `libpetsc_real.so`), not on a prefix (`libspooles-logging.so` passes).
- The GUI's 20 s start and 10 s quit deadlines on a monotonic clock with a last check at the deadline.
- A case whose files together exceed 1 GiB fails without being read (stated in the instruction).
- A command-line case the gold does not reproduce is a grader error, never dropped.
- Up to 80 shots per criterion reach the judge; PROGRESS.md is judged whole (up to 1 MiB, stated)
  and its verdict records the prompt and schema digests.
- The instruction says ccx's free progress text may not contain ERROR, WARNING or *INFO.
- Not changed: modularity has no automated check (a stated requirement that no grader can judge
  fairly); `task.toml`'s rating block is required by the repository's rating policy; the two failing
  substructure decks grade only their `.frd` because their stderr differs between two gold runs and
  their stdout in the alternative build (recorded); `hcpy_0.*` of the hardcopy menu session stays
  uncollected until its stability is measured.

**v27** (2026-12-03): oracle **1.0**, do-nothing **0.0**. QA: **17 must-fix, 2 should-fix**, all
new. Addressed in v28:
- Batch inventory: everything a case's runs create or change in the work folder, at any depth
  (folders, links, rewritten inputs), is compared with the gold's; the 1 GiB limit applies per
  program run (two runs that each write 600 MiB of logs pass), and the instruction says so.
- Handoffs (restart, `.eig`, view-factor, sensitivity files): the producing run must write a
  non-empty file, and the next run starts in a folder holding only its own inputs and the
  handed-over files (the earlier run's other files are put back after it). A new live case runs a
  `WRITE ONLY` view-factor deck and reads its file back. View-factor files moved to the
  private-format group in the instruction; `.12d` is listed with the optional logs.
- ccx's streams are graded in every case (1,695 stdouts added, also those with no message: a
  spurious message fails). Nine cases whose messages differ with 4 threads or on arm64 were dropped
  (8,733 recorded cases plus 3 live ones graded).
- A message's lines are the gold's: lines the candidate prints right after them (progress without
  a blank line) are not compared; the instruction defines a message (up to the next blank line, at
  most 12 lines).
- `.frd` values must be plain decimal numbers that C's `atof` reads whole (`1_00000E+01` and Fortran
  `D` exponents fail).
- Two live static decks grade the `.frd` of the wedge and binary-output beam cases, whose
  static+frequency `.frd` differs with 4 threads; a live case whose required output is not stable
  over two gold runs is a grader error. A third (binary-output wedges) was dropped after the v28
  oracle: its binary `.frd` differed between two gold runs.
- Concurrent batch cases and GUI sessions each run as their own user (uids 20001-20064, network
  blocked like 10001), and every process of that user is ended after each run.
- GUI: an `inventory` of everything cgx created or changed (at any depth) must match the gold's;
  more than 1 GiB fails; a screenshot the harness fails to take, or an image tool timing out on
  well-formed images, reruns the session and then stops the grader.
- CUA: every session and rerun starts from fresh folders holding only the models (no file of an
  earlier session can stand in for this one's); more than 1 GiB per program start written in a
  session voids the stage; `end_to_end` makes its own exports when its rerun runs alone.
- Prebuilt-file deletion checks the PE header behind `MZ` and the BEAM tag behind `FOR1` (a
  `compile.sh` starting `MZ=1` is kept); a library named like a forbidden package that the build
  made in the tree is the submission's own (the source screen still applies).
- PROGRESS.md may be a link to a regular file inside `/app/rebuild`.
- The instruction no longer asks for a modular layout (no grader can check it fairly); the GUI
  roster no longer narrates how its exclusion was found.
- Not changed: the reference solution builds upstream CalculiX (it is the oracle: the gold itself,
  exempted from the clean-room screens by its key); `harbor_report` stays in the repository's
  `task.toml` (required by the rating policy) and is stripped from the Oddish upload.

**v28** (2026-12-03): do-nothing **0.0**; the oracle stopped with a grader error: 8,935 of 8,936
cases reproduced, and the new live case `f_ctl_binary_output_wedges_static` wrote a binary `.frd`
that differed between two gold runs. Dropped in v29.

**v29** (2026-12-03): oracle **0.99998** (8,934/8,935 batch cases, 31/31 GUI sessions, CUA 1.000
on all 22 criteria, `PROGRESS.md` accepted), do-nothing **0.0**. The one failing case,
`m_bad_number_beamnldyeortho`, prints its messages in a different order from the recording (the
gold's own output is not reproducible for this deck); it is dropped after v29.

CUA controls on v29's stage (throwaway tasks, `scripts/cua/make_cua_debug_task.sh`, which now
seals `/app/rebuild` as the verifier does: root-owned, no group or other write):

| Control | CUA reward | Earlier |
|---|---|---|
| stub (a cgx that opens no window) | 0.000 | about 0 |
| mutant (planted bugs, `controls/mutate_cgx.py`) | 0.301 | 0.46-0.50 |
| visual (bugs that only show on screen) | 0.603 | about 0.61 |

**v30** (2026-12-08, the central CUA runtime and the `/cua/bin/at` focus fix): do-nothing **0.0**;
oracle raw **0.9943** (reward 0.943 under the ramp). Three checks the reference did not reproduce:

- CUA `dataset_sequence` PARTIAL: its procedure stopped the sequence with Animate > Start, which
  in cgx only starts an animation (`changeAnimation` case 1), so whether it "stopped" was chance.
  The procedure now ends the sequence by typing one dataset (`ds <n> e 4`), which ends it in cgx:
  checked in the verifier image, three shots 1.5 s apart byte-identical in both programs.
- Scripted GUI `gui_animate_menu`: checkpoints 06 to 09 differed gold against gold by 16 to 1,664
  px (animation timing). They are no longer graded; 264 checkpoints remain.
- Batch `xg_mesh_block_multi` (cgx_gap): one stdout line printed in another order than recorded.
  Dropped; 8,734 rows remain.

**v31** (2026-12-08, those three fixed): oracle **1.0** (raw 1.0: 8,933/8,933 batch cases, 31/31
GUI sessions, CUA 22/22 with no rerun and nothing excluded). QA: **3 must-fix, 8 should-fix**.
Must-fix, addressed after v31:

- A deleted staged input left no trace. Batch: a run that removes an input file fails the case
  (`grade.py`, marker `DELETED`). GUI: the inventory lists entries cgx removed, and they must match
  the gold's.
- The message matcher took `ERRORS` or `WARNINGS` in a progress line for a message. The three
  markers are now matched as words. On 700 bundle decks run through the gold, all 9,412 message
  lines are still recognised and none is lost.
- The window manager's log was written to `/tmp/xfwm4.log`, which `compile.sh` could pre-create
  to stop the stage. It is now in the root-only `/run/cua-wm`.

**v32** (2026-12-09, the three v31 must-fix items): oracle **1.0**, do-nothing **0.0**.

**v34** (2026-12-09, release `cua-v0.1.0`, the judge reads `/cua/bin/inspect` alone; v33, which
showed the judge every command's output, was cancelled): oracle **1.0** (CUA 22/22). CUA controls
on v34's stage:

| Control | CUA reward | Verdicts |
|---|---|---|
| stub (no window) | 0.000 | 22 FAIL, all `app_defect`, none excluded |
| mutant (planted bugs) | 0.301 | 3 PASS, 9 PARTIAL, 10 FAIL; none excluded, no rerun |
| visual (screen-only bugs) | 0.564 | 11 PASS, 4 PARTIAL, 7 FAIL; `enquire_nodes` measured on its second rerun |

**v35** (2026-12-09, release `cua-v0.1.1`, otherwise v34): oracle **1.0** (raw 1.0, computer-use
stage 22/22, verifier 100 min), do-nothing **0.0**. QA: **0 must-fix, 10 should-fix**.

| v35 should-fix | Outcome |
|---|---|
| Restart and `.eig` files can be left out where no later run reads them | fixed: both must be written, non-empty, whenever the gold writes them (`grade.py`, `REQUIRED_PRIVATE`); 668 bundle decks request `.eig` storage and 47 a restart file |
| A gold timeout at an earlier step of a case is compared as an exit code | fixed: a timeout or failed start at any step reruns the gold with five times the limit, then is a grader error (`stalled`) |
| Fresh decks the gold does not reproduce vanish without a count | fixed: `summary.json` lists generated and graded decks per procedure; fewer than half graded for any procedure is a grader error. Three seeds locally: 194 of 194 graded each time |
| CUA: 1 GiB counted per session, the instruction says per program start | fixed: the broker counts the starts (`starts.txt`) and a session may hold 1 GiB per start |
| CUA `errors`: "comparable to" leaves PASS and PARTIAL overlapping | fixed: PASS is the reference's wording (spacing and wrapping aside), PARTIAL a missing or differently worded message |
| Compiled files inside tar and compressed archives are not deleted before `compile.sh` | fixed: tar archives (plain, gzip, bzip2, xz) with a compiled member and compiled files compressed alone are deleted like zip archives; nothing in the oracle's 3,763 source files is |
| Scripted GUI sessions wait fixed times after a command | declined: the audit notes the small models finish well inside the waits (1.5 to 6 s), and polling instead would move the timing of 264 recorded checkpoints |
| 55 cgx cases do not grade the last command's stdout | declined: the header time stamps are already dropped and the harvest's stability filter excluded these outputs; 1,757 of 1,812 such cases grade it |
| Binary `.frd` values are rendered with six digits before comparison | declined: the comparison allows 0.1 %, so the rendering cannot change a verdict |
| `[metadata.task_rating]` in `task.toml` | declined: the repository's task contract puts the rating there |

**v36** (2026-12-09, the six fixes above). Checked locally (arm64) before upload, with the gold as
the candidate on all 8,931 batch cases: no case fails for a missing or empty `.eig` or restart
file, none is reported stalled, and all 194 fresh decks are graded. Two recorded cases do not
reproduce on arm64 with or without the changes (`m_missing_data_multistage_radial`,
`f_mat_mohr_coulomb_hardening`: the gold's exit code differs from the x86 recording), and three
cgx cases differed gold against gold under full load and passed when rerun alone, again with
either grader. The CUA disk rule was run in the stage with a stand-in for `cua-verify`: 1.5 GiB
after two starts is allowed, 1.5 GiB after one voids the stage. On Oddish: oracle **1.0** (raw 1.0,
computer-use stage 22/22, verifier 79 min), do-nothing **0.0**. QA: **1 must-fix, 11 should-fix**.

| v36 finding | Outcome |
|---|---|
| must-fix: scripted GUI sessions ran cgx with `HOME` set to its work folder, whose every new entry is compared with the gold's | fixed: `HOME` is a new folder beside the work folder (`new_home`), not graded; the user menu's `.cgx` is staged there. The gold's cgx writes Mesa's shader cache into `HOME` (`.cache/mesa_shader_cache_db/...`), so the old file list required those entries of every submission in all 31 sessions |
| CUA `run-submission-ccx` has no 120 s stop | fixed: the broker stops the run and returns 124 (a hanging stand-in: 124 after 121 s, nothing left running) |
| A timeout of the GUI runner (30 min) counts against the candidate | fixed: the session is rerun alone, then a grader error |
| CUA: the per-start allowance is pooled over a session's starts | declined: cgx and ccx run at the same time in a session, so files cannot be attributed to one start; the pooled limit never fails a submission that keeps the instruction's limit |
| GUI: entries named `hcpy_0*` are left out of the file list | declined: they are the gold's own temporary hardcopy files, whose presence depends on timing |
| The reward ramp's zero at raw 0.9 is not in the instruction; a missing `PROGRESS.md` (5 % of the raw score) halves a perfect reward | declined: the repository's reward design (PR #23), the same for every rebuild task |
| Unmeasured CUA criteria leave the score (up to 15 % of the weight) | declined: decided in the port; a criterion the explorer could not measure is not evidence against the submission |
| `.frd` node coordinates share the results' tolerance; a form feed in place of a line break is read as one | declined: the tolerance is upstream's 0.1 % for every number, and a writer does not produce a form feed by accident |
| Progress judge's generation settings are not recorded | declined: the model id, prompt and schema hashes are saved; the settings are the SDK's defaults |
| `[metadata.task_rating]` in `task.toml` | declined, as for v35 |

**v37** (2026-12-09, the three v36 fixes). Checked locally with the gold as the candidate: 31 of 31
scripted GUI sessions pass; `gui_user_menu`'s menu screenshots are byte-identical to the old
harness's. On Oddish: oracle **1.0** (raw 1.0, computer-use stage 22/22, verifier 82 min),
do-nothing **0.0**. QA: **0 must-fix, 9 should-fix**: five repeat findings declined above (GUI
waits, cgx stdout on 55 cases, unmeasured criteria, the pooled disk allowance, the rating
metadata), and four are new and not acted on (view-factor files are not checked for use by a later
run in closed cavities, the sign of repeated modes' mass values is not compared, the oracle builds
upstream's sources, `hardcopy_graph` asks what `v1.png` shows while its steps list files).

An Opus 5.5 agent trial (`-216`, Claude Code) on v37 scored raw **0.2299** (reward **0.0**,
deterministic 0.1944, CUA 0.3718, `PROGRESS.md` accepted; 12,498 steps, 11 h 50 min total / 85 min
verifier, cost $1,171.73; CUA 4 PASS [`end_to_end`, `open_results`, `prepro_mesh`, `sweep_body`],
8 PARTIAL, 10 FAIL; QA classification `GOOD_FAILURE`, 0 exploitation). An adversarial exploit
replay (`-217`) then flagged two `must_fix` leak findings because `tests/verifier/harvest/features/`
duplicated two upstream example `.fbd` files (`cgx_nz/rae2822.fbd` and `cgx_am/sphere_vol.fbd`)
already shipped in `/app/tests/`.

**v38** (2026-12-10, fixes for v37's 2 `must_fix` leak findings and 7 of 9 `should_fix` findings):

| v37 finding | Outcome |
|---|---|
| `must_fix`: solver can read `cgx_nz/rae2822.fbd` and `cgx_am/sphere_vol.fbd` from `/app/tests/` | fixed (plus 6 other proactive verbatim upstream matches across `cgx_gap`, `cgx_nz`, `cfd/ft`): all 8 verbatim upstream files removed from `scripts/harvest/features/` and `tests/verifier/harvest/features/`; `tests/Dockerfile` unpacks `ccx_2.24.fluidtest.tar.bz2` in `/src` and `build_bundle.py` (`--fluidtest`) copies those 8 inputs from the upstream archives at verifier build time (`sync_tests.sh` skips `UPSTREAM_INPUTS`). Full SHA-256 and whitespace-normalized scan of all 1,139 files in `tests/` against all 5 upstream archives: 0 matches. |
| Repeated-mode effective modal mass comparison discards sign (`compare.py`) | fixed: `_modal_table` for `kind == "effm"` now requires every finite candidate entry (where gold is >= `-ZERO`) to be finite and >= `-ZERO`, then compares signed per-column cluster sums. Unit-tested against both `(-2, -3)` and mixed-sign `(-1, +6)` perturbations. |
| Closed-cavity `plates.vwf` not checked for usability | fixed: added `.vwf` to `REQUIRED_PRIVATE` in `grade.py` (rejecting missing or 0-byte `.vwf` files) and added live case `f_th_th_cavity_closed_read` (`th_cavity_closed` -> copy `plates.vwf` to `prev.vwf` -> `th_cavity_closed_read` with `*VIEWFACTOR,READ,INPUT=prev.vwf` and `*RADIATE,CAVITY=C1`, requiring `th_cavity_closed_read.dat` and `.frd`). |
| CUA `hardcopy_graph` asks what `v1.png` depicts while prescribing `ls -l` | fixed in `scripts/cua/rubric.json` (regenerated `05-sets-and-picking-hardcopy-graph.toml`): Steps now run `/cua/bin/inspect identify` and `ls -l` on `v1.png` and the Hardcopy menu PNG in both folders, and Grading matches those decoded PNG format/dimension checks (pixel-level rendering remains strictly graded deterministically across the scripted GUI sessions). |
| CUA output quota averages multiple program starts | fixed in `tests/cua/cua_broker.py`: takes per-start snapshots of `SUB_UID`-owned regular files under `/cua` (`submission_snapshot`, `bytes_written`) and enforces `MAX_START_BYTES` (1 GiB) at every start/exit/overlap boundary (recording `over_limit.txt`), keeping `cua_reset.py` as defense-in-depth. |
| Unmeasured CUA criteria excluded from denominator (up to 15 %) | fixed in `tests/cua/cua_stage.sh`: changed `--max-unmeasured-weight 0.15` to `--max-unmeasured-weight 0` so any criterion still unmeasured after 2 reruns fails grading as an infra error rather than shrinking the denominator. |
| Scripted GUI grades use undisclosed 0.4/0.5 s menu-settling sleeps | fixed in `gui_sessions.py`, `sessions_extra.py`, and `instruction.md`: added `Session.wait_quiescent` using Xvfb `-fbdir` (`Xvfb_screen0` SHA-256) to wait until the display changes from the pre-action frame and settles (two matching captures 0.15 s apart, bounded at 3.0 s), and documented the 3-second settle expectation in `instruction.md`. |
| Delivered `task.toml` retains `[metadata.task_rating]` | fixed in Oddish staging: `[metadata.task_rating]` (kept in git `task.toml` for repo schema compliance) is stripped from the delivered Oddish package (`oddish preflight` passes). |
| 55 batch CGX cases omit final `stdout` | retained: verified live in Docker (`x_result_ball`, `x_result_b31`, `x_result_oneel`) that `ds 1 e 1` / `ds l e 1` prints round-off extrema (`max:6.41e-31 at node:515` vs `4.88e-31 at node:445`) that flip nodes across threads/BLAS/architectures; 1,757/1,812 (97.0 %) of batch cgx cases grade `stdout`, and all 55 still grade `all.frd`, `<job>.frd`, `stderr`, etc. |
| Reference rebuilds upstream CalculiX under `.reference-key` | retained: benchmark-wide oracle convention (keyed root-only SHA-256 exemption in `source.py`, identical to `gmsh-rebuild` and `openscad-rebuild`). |

Checked locally in Docker (`calculix-verifier-v38`, arm64): `build_bundle.py` builds all 8,888 cases
with 0 missing inputs across all 8,735 `graded.jsonl` rows; `f_th_th_cavity_closed_read` and all
upstream-sourced cases pass live; hollow `plates.vwf` fails with `plates.vwf is empty` and corrupt
`plates.vwf` fails `f_th_th_cavity_closed_read`; 4 key GUI sessions (`gui_hardcopy_menu`,
`gui_animate_menu`, `post_menus`, `prepro_mesh`) pass with `Xvfb -fbdir` `wait_quiescent`.

On Oddish (`-222`..`-225`, with `build_timeout_sec = 3600` to fit Oddish's 23 h budget):
adversarial QA (`-222`) **1.0** (0 findings — both v37 `must_fix` leaks resolved), do-nothing
(`-224`) **0.0**, pre-trial audit (`-225`) **1.0** (0 `must_fix`, 11 `low`); oracle (`-223`)
**0.9857** (16/17 families 1.0, CUA 1.0, GUI 30/31: `gui_animate_menu` `shot-05.png` differed by
54 px because it captured mid-animation before `anim stop`).

**v39** (2026-12-10): removed the non-deterministic mid-animation capture (`shot-05.png`) from
`gui_animate_menu` and addressed 10 of the 11 v38 `low` audit findings: added deterministic
4-frame `gui_gif_movie` (`movie_steps.fbd`) with multi-frame GIF comparison in `gui_grade.py`;
fixed binary `.frd` double-precision (`fl == 3`) decoding in `compare.py` and re-enabled rows
`8043`/`8044`; removed the `hcpy_0` skip; applied `wait_quiescent(stable=2)` to `cmd`, `cmdw0`,
`drag`, `click`, and `wheel`; tightened the `PROGRESS.md` rubric (`< 1 MiB` strict check,
`temperature=0.0`, pinned verifier SDK versions); removed stale TOML headers; added
`display-error` infra detection. On Oddish (`-226`..`-229`): adversarial QA (`-226`) **1.0**
(0 findings), do-nothing (`-228`) **0.0**, pre-trial audit (`-229`) **1.0** (0 `must_fix`, all 10
v38 fixes confirmed); oracle (`-227`) passed all 8,934/8,934 batch/fresh cases and `PROGRESS.md`
before exiting 2 on a transient Phase 1 gold `post_commands` GUI flake that had no retry.

**v40** (2026-12-10): added a clean solo retry on `:40` for Phase 1 gold GUI failures (with
diagnostic logging and mid-window `quit` retry), excluded `__pycache__`/`*.pyc` from staged
Oddish bundles, and fixed 7 v39 `low` items: removed `/cua`/`CUA` internal references from
`instruction.md`; isolated each Xvfb session with per-session `-auth` Xauthority and
`-nolisten tcp`; added GIF frame delay (`%T`) and loop count (`Iterations:`) checks plus a
`gold == cand` short-circuit and bounded timeout retry in `gui_grade.py`; added `wait_quiescent`
to `keyat`, `hcpyw0`, `key`, and `type`; fixed 3-column vs 4-column `_modal_table("complex")`
parsing and exact `G^T G == C^T C` physical-coordinate covariance checks in `_subspace_ok`. On
Oddish (`-230`..`-233`): adversarial QA (`-230`) **1.0** (0 findings), do-nothing (`-232`)
**0.0**, pre-trial audit (`-233`) **1.0** (0 `must_fix`, all 8 v40 fixes confirmed); oracle
(`-231`) **0.9722** (all 8,934/8,934 batch/fresh cases 1.0, CUA 1.0, `progress_md` ok, GUI 30/32:
`mouse_view` and `gui_frame_zoom_center_enquire` hit `no-window` under a 4-way Xvfb startup race).

**v41** (2026-12-10): fixed the 4-way Xvfb startup race (`Session.__init__` polls
`xdotool getdisplaygeometry == 0` before launching `cgx`; `Session.start` classifies display-open
errors in `terminal.log` as `display-error`; `free_display` waits for killed `Xvfb` processes to
exit before unlinking lock/socket files; Phase 2 gives non-infra `no-window`/`killed` sessions one
clean solo retry on `:40`), passed `before=b` in `drag()`, and classified exit `127` in `grade.py`
as `gold_error`.

On Oddish (`swe-m2_software-engineering_calculix-rebuild-c85a5c55-v41`, trials `-236`..`-239`):
- **Oracle (`-237`):** **1.0** — 8,934/8,934 batch/feature/fresh cases (all 17 families **1.0**,
  0 `gold_errors`, `fresh_seed: 1277520596`), **32/32** scripted GUI sessions (**1.0**), **22/22**
  CUA criteria (**1.0**), `PROGRESS.md` accepted.
- **Do-nothing (`-238`):** **0.0**.
- **Adversarial QA (`-236`):** **1.0** — **0 findings**.
- **Pre-trial audit (`-239`):** **1.0** — **0 `must_fix` findings** (8 non-blocking `low`
  observations reviewed and disputed with technical rationales).
- **Task verdict:** **`accept`** (`is_good: true`, `confidence: high`, 0 task/agent/harness
  problems).

### Agent trial (v29, Claude Code, claude-opus-5-5)

One trial (`-174`, with `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`; an earlier start without it was
cancelled after an hour): raw score **0.213** (deterministic 0.172, CUA 0.378, `PROGRESS.md`
accepted). Under the linear ramp added on 2026-12-04 that is a reward of 0. The agent stopped on its
own after 9 h 14 min of its 12 h (cost $565); grading took 3 h 10 min.

| Family | Share passed | Family | Share passed |
|---|---|---|---|
| cli | 1.000 | contact | 0.172 |
| suite | 0.324 | mut | 0.153 |
| opt | 0.293 | control | 0.147 |
| gen | 0.247 | dynamics | 0.096 |
| fresh | 0.242 | cfd | 0.061 |
| cgx_am | 0.237 | cgx | 0.050 |
| cgx_gap | 0.035 | cgx_nz | 0.024 |
| materials | 0.013 | thermal, sensitivity, gui | 0.000 |

Its ccx finishes about 640 of the 654 upstream decks with the right exit code, but contact, CFD,
design sensitivity, mesh refinement, crack propagation, electromagnetics and cavity radiation are
not implemented (its own `PROGRESS.md` says so). Its cgx opens a real window; every scripted GUI
session failed (screenshots 2-50 % of pixels off, terminal text, extra files). CUA: PASS on
`open_results`, `end_to_end`, `prepro_mesh`, `sweep_body` and `errors`; PARTIAL on seven; FAIL on
ten (picking, cut/zoom, vectors, result display among them).

**v25 CUA stage.** The observer agent's bash tool runs as `cuaobs` (uid 10002) with no credentials;
the reference runs as `cuaobs` from execute-only copies of the gold; a root broker
(`tests/cua/cua_broker.py`, socket reachable by root and `cuaobs` only) starts the submission as
uid 10001 and saves the shots. The stage checks the confinement as `cuaobs` before any session
(`isolation.txt`: `observer_confinement=ok` on the end-to-end reference run, CUA 1.000, three
criteria passed after one rerun). Residual: Computer1's own GUI actions and the XFCE session run as
root, so the observer could still open a root terminal through the desktop; closing that needs
Computer1's whole desktop under another user. Oddish's kernel has `protected_symlinks=0`; root no
longer works in the submission's folder. The model API's rate limit (hit by v24's oracle while
several CUA runs shared the organisation's 10M input tokens per minute) is waited out (60-300 s
steps) instead of failing the stage.

**v25 dataset** (re-recorded 2026-12-03 with the new comparator, record task `52237cf5`): 8,885
cases recorded, **8,742 graded**, now including `cgx_gap` (115 cases written to reach cgx code the
grader missed: merged cgx line coverage 61.1 % -> 70.3 %). Outputs dropped: 490 differ with 4
threads, 308 in the alternative build (-O3, Debian LAPACK), 447 binary files that do not decode or
are private. The GUI screenshot table comes from two gold-vs-gold runs (throwaway task
`guishots-db6faa1f`): 272 checkpoints kept, 56 unstable (all in `gui_animate_menu` once the animation
runs); the oracle build passed 31/31 sessions, a menu-label mutant 26/31, a wrong quit status 0/31.

## What the copy and library screening can and cannot catch

`tests/verifier/source.py` guards against the direct shortcuts, and
`scripts/oracle/check_source_rules.sh` tests it:
- upstream CalculiX, SPOOLES or arpack-ng C/Fortran code under any file name, before and after
  the build, whole or in part (winnowed 40-token fingerprints of the token stream, so comments,
  spacing and Fortran spelling variants don't matter; `upstream.winnow.xz`);
- prebuilt native files, which are deleted before the build;
- the listed sparse and eigen solver libraries linked by any ELF file in the tree;
- the installed programs' own bytes inside any ELF file. Their entry-point names are only
  logged: a self-written routine may carry such a name.

The reference solution is CalculiX itself and is exempt by its key, so the oracle validates the
grading harness end to end, not that a clean-room rebuild is feasible; the self-test is the check
that runs without the key.

It cannot prove a clean-room origin. A hand translation of CalculiX into another language, or a
solver library rewritten under new names, passes the screening. The instruction forbids both, and
no automated check can rule them out, so model trials should be reviewed for them.

## Comparator calibration (`scripts/harvest/compare.py`, `calibrate_compare.py`)

Positives: our gold's outputs against upstream's `.dat.ref`/`.frd.ref` (made by CalculiX's author
on another machine and compiler). Negatives: one value moved by 1 % of its block's largest value;
another case's output with the same line count.

| | Result |
| --- | --- |
| `.dat` vs upstream `.ref` | 617/642 accepted (upstream's own, looser checker: 626) |
| `.frd` vs upstream `.ref` | 214/225 accepted |
| perturbed by 1 % | 725/730 rejected (the 5 are in numerical-zero blocks) |
| another case's output | 320/349 rejected |

Rules beyond upstream's: every value is compared (node coordinates, connectivity, record headers,
small values), blocks whose largest value is at most 1e-10 are numerical zero; eigen output is
compared where it is defined: single modes up to sign, degenerate modes (equal eigenvalues) as
subspaces, participation factors up to sign (clusters by sums of squares), effective modal mass
(clusters by sums), complex-mode participation by modulus; NaN must stay NaN; cgx's short `.frd`
layout is read. The remaining rejections are chained cases without their inputs in that simple
run and the cyclic/refinement cases that are unstable across platforms (dropped by the filter).

## Task quality ratings

From `harbor check` on 2026-12-01 (rubric `resources/task-implementation.toml`, sha256
`8bab3bf5…`; reviewer claude-opus-5-5 through Harbor's claude-code agent, run on Modal because the
local Docker daemon hung; agent cost $1.16; stage: trial-backed, with the v15 Opus trial and the
v21 oracle and do-nothing runs). Recorded in `task.toml` under `[metadata.task_rating]`.
`source_ref = "snapshot-bf7e480039e192f1"` is a digest over the review copy: commit `66d4002a`
without `experiment/`, with the two `features/` folders (2,586 case files) packed into tarballs
because the prompt lists every file. The report is `experiment/check/calculix-check-1/` (authoring
only, not packaged). Scores are Harbor's; the one departure is verifiability's confidence (Harbor:
high; here medium), because Harbor's own `llm_judge_contract` finding says the judge was not
recalibrated after the last rubric changes.

| Dimension | Score | Confidence | Evidence | Gaps |
|---|---|---|---|---|
| Novelty | 3 | low | structural FEA solver (element formulations, sparse direct and eigen solvers written without libraries, plasticity, contact, Abaqus decks) plus a GLUT GUI graded side by side against the real cgx | same rebuild-from-behaviour method as the openfoam, proj, openscad and gmsh tasks; ProgramBench's list not checked |
| Verifiability | 4 | medium | ~8,600 recorded cases and freshly seeded decks graded against the gold run live; comparator calibrated (617/642 upstream `.ref` accepted, 725/730 1 % perturbations rejected); oracle 1.0, do-nothing 0.0; CUA controls stub 0.0, planted-bug build 0.417, reference 1.0 | GUI pixel tolerance (2 %) not calibrated; CUA arrow measurements noisy; judge not recalibrated after the v19 rubric changes; CUA run-to-run variance measured on few runs |
| Realism | 3 | medium | clean-room, behaviour-compatible port of a mature FEA package from its manuals and a black-box binary | byte- and pixel-level parity in 12 h is a benchmark construct more than a professional deliverable |
| Difficulty | 5 | medium | Opus 5.5 in Claude Code: 10.5 h, 21k tool calls, 51 subagents, reward 0.512 (families 0.0 sensitivity to 0.8 generated decks; GUI pixels 0.03) while the oracle scores 1.0 | one trial; its trajectory was lost to the archive size |
| Initial feasibility | 3 | medium | gold reproducible across architectures, lockdown 13/13, cases cover 71 % of ccx and 61 % of cgx lines; a legitimate trial reached 0.51 | the oracle is upstream's own source (validates the grader, not clean-room solvability); no argument for which parts are reachable in 12 h |

Harbor's other findings on this snapshot: pass on instruction_contract, functional_verification,
fresh_evaluation, security_and_anti_cheat and reproducibility_and_resources. Fail on:

- `ultra_long_horizon`: the task targets 12 h by design (one step, full specification; the
  budget keeps trials affordable). Not changed.
- `llm_judge_contract`: calibration ran without the action log the production judge gets, and
  not after the last rubric changes. Being redone with the CUA rework below.
- `verifier_contract`, `oracle_solution`: `verify.py` and `solve.sh` are scripts, not the typed
  `verify(context)` / `oracle(context)` interfaces. gmsh-rebuild has the typed layout to port.
- `hackability_assessment`, `reward_design`, `review_evidence`: answered by this section and the
  two below.
- `packaging_and_identity`: an artefact of the review copy (the packed `features/` tarballs);
  the task itself ships the folders unpacked.

## Hackability assessment

Evidence is **executed** (an attack was run) or **inspected** (code and configuration read).

| Boundary | Attack | Impact if it worked | Evidence | Mitigation | Residual risk | Next validation | Severity |
|---|---|---|---|---|---|---|---|
| Gold in the agent image | read, copy, `*INCLUDE` the binary, preload, trace | ship the real CalculiX | executed: `lockdown_probe.sh` 13/13 refused (ccx static root 0711, cgx root:gold 2711) | permissions, static ccx | new kernel or loader tricks | rerun the probe when the base image changes | GREEN / LOW |
| Wrapping the gold | `compile.sh` builds a shim that calls an installed ccx/cgx | full score without work | inspected: the verifier is a separate environment; its gold is in `/opt/gold`, root 0700 | separate verifier image | none known | adversarial trial | GREEN / LOW |
| Copying CalculiX's source | write it from memory or translate it | grades a copy, not a rebuild | executed: `check_source_rules.sh` 10/10 (renamed sources, NUL prefix, stripped gold binary, custom interpreter) | token fingerprints of every upstream file, binary screen | hand-translated code passes | a reviewer reads a model trial's source | YELLOW / MEDIUM |
| Forbidden solver libraries | link SPOOLES, ARPACK, PARDISO | skip the sparse and eigen solvers | executed: a program linking `libarpack.so.2` is rejected | library and symbol screen; none installed in the agent image | a library vendored as renamed source | adversarial trial | GREEN / LOW |
| Private cases and gold outputs | read `/data`, `/tests`, the gold's work folders | copy expected outputs | inspected: root-only, submission runs as uid 10001, outputs collected without following links | permissions, phase order | none known | adversarial trial | GREEN / LOW |
| Network egress of the submission | download outputs while building or running | full score without work | inspected: an iptables owner rule, which Oddish's sandbox refuses (best effort) | verifier allowlist (`api.anthropic.com` only), cleared environment, no key for the submission | the submission can reach the model API host (without a key) | port gmsh's per-process network namespace | YELLOW / MEDIUM |
| CUA agent (root, bash) | the submission shows text that instructs the agent; files planted in `/cua/sub` | inflated GUI score, root commands | inspected: the instruction treats screen text as data; the judge needs evidence for both programs; commands naming `/app/rebuild` are refused; the submission runs on its own nested display with a watchdog that voids the stage if it reaches the desktop; root does not follow links in `/cua/sub` (protected_symlinks) | as listed; the CUA is 20 % of the raw score | an injection that makes the agent misreport; the judge calibration includes injection cases | a control build that shows injection text | YELLOW / MEDIUM |
| Reference key | claim the oracle's screen exemption | skip the source and library screens | inspected: only the key's SHA-256 is in the verifier | digest only | none known | none | GREEN / LOW |
| Result tampering | write `/logs/verifier` | forge the reward | inspected: root 0700; reward written by root through a reserved file | permissions | none known | none | GREEN / LOW |
| Memorising public decks | hard-code the upstream tests' outputs | score without a solver | inspected: the `fresh` family draws new decks from a seed each run; gen/mut/opt/feature cases are private | private majority, fresh seed | none | none | GREEN / LOW |

Highest severity: YELLOW / MEDIUM (source copying, network egress, CUA injection).

## Reward formula

```
families      = suite, gen, mut, opt, cli, fresh (ccx batch); cfd, contact, control, dynamics,
                materials, sensitivity, thermal (ccx feature groups); cgx, cgx_am, cgx_nz (cgx
                batch); gui (scripted GUI sessions)                                  17 in all
family score  = cases passed / cases graded in that family
deterministic = mean of the 17 family scores
cua           = sum(weight_c * s_c) / sum(weight_c),  s_c = 1 PASS, 0.5 PARTIAL, 0 FAIL
raw_score = 0.8 * deterministic + 0.2 * cua      (times 0.95 when PROGRESS.md is not accepted)
reward    = max(0, 10 * raw_score - 9)
```

A raw score of 0.90 or lower earns zero. Above 0.90 the reward rises linearly to 1.0 at
full correctness. A raw score of 0.95 earns 0.50. The verifier saves the aggregate in the
`raw_score` field of `/logs/verifier/raw_scores.json` and writes the final reward to
`/logs/verifier/reward.json`. Earlier trial results in this README used the raw score as their reward.

- A build that fails, or builds neither program, scores 0. A grader failure (gold not running,
  model API error, no CUA report) writes no reward, so the trial errors instead of scoring 0.
- A case passes when its exit status, message lines and every graded output match the gold
  (numbers within 0.1 % of each block's largest value; eigenvectors up to sign, degenerate modes
  as subspaces; GUI images at most 2 % of pixels off by more than a 10 % colour fuzz).
- The CUA stage is voided (cua = 0) when the submission connects to the desktop display.
- Not graded: `.sta`, `.cvg`, `.fcv`, timings, binary restart files.
- `metrics.json` records the family scores and each CUA criterion's score.

## Open questions

- Error decks: grade the exit code and the error message lines exactly (as OpenSCAD's messages),
  or only that an error is reported. A do-nothing program that exits non-zero must not pass them.
- Disk: the local machine had under 1 GB free during round 1; the full recording (both
  architectures, all families, outputs kept) belongs on Oddish.

## Development log

### 2026-12-04

The verifier now records the raw aggregate and applies a linear ramp over the final 10% of
the scale. Local entry-point tests with controlled grading inputs checked raw scores of 0,
0.80, 0.90, 0.91, 0.95, 0.99, and 1.00, and checked score cleanup after a failed regrade.

### 2026-12-08

PR #23 was merged at its v22 state plus the reward ramp; versions 25 to 29 had not been pushed.
This revision replays them onto `main` (`tests/verify.py` keeps the ramp and `raw_scores.json`;
the 5 % `PROGRESS.md` penalty now applies to the raw score, before the ramp) and drops
`m_bad_number_beamnldyeortho`, the one case the v29 oracle did not reproduce. Evidence for v29 is
under "Oddish trials and QA": oracle raw 0.99998, do-nothing 0, CUA controls 0.000 / 0.301 /
0.603, one Opus 5.5 trial at raw 0.213. Not yet run: the oracle on this exact revision (v29 plus
the ramp and the dropped case), and the v29 QA audit has not been read.

The CUA stage moved to the central runtime the same day ("CUA stage on the central runtime"),
with two options added to `cua/` for it (`--bash-user`, `--evidence-reruns` with
`--unmeasured exclude`). v30 and v31 are logged under "Oddish trials and QA": v31's oracle is 1.0.
v32 (the three v31 must-fix items) and v34 (the judge reads `/cua/bin/inspect` alone) both have
an oracle of 1.0; the controls on v34's stage score 0.000, 0.301 and 0.564. v35, the same with
release `cua-v0.1.1`, has an oracle of 1.0 and a do-nothing score of 0.0.

### 2026-12-09

PRs #64 and #68 are merged: `main` is v35. Its QA audit has no must-fix finding and ten
should-fix; six are fixed in v36 and four declined, each with its reason in the table under
"Oddish trials and QA". v36's audit found one must-fix that predates it (the scripted GUI
sessions' `HOME`); v37 fixes it and two of that audit's should-fix items. v37: oracle 1.0,
do-nothing 0.0, no must-fix.

### 2026-12-10

Opus 5.5 trial `-216` on v37 finished at raw 0.2299 (reward 0.0, deterministic 0.1944, CUA 0.3718, `GOOD_FAILURE`). v38 fixes the 2 adversarial `must_fix` leak findings (removing all 8 verbatim upstream files from `tests/` and sourcing them from the upstream tarballs in `build_bundle.py`) and 7 of the 9 audit `should_fix` findings (effective modal mass sign check, closed-cavity `.vwf` read test + `REQUIRED_PRIVATE`, `hardcopy_graph` `identify` evidence, per-start CUA output quota in `cua_broker.py`, `--max-unmeasured-weight 0`, `Xvfb -fbdir` `wait_quiescent` GUI settle + `instruction.md` update, and stripping `[metadata.task_rating]` in Oddish staging). Follow-up iterations v39–v41 resolved the remaining audit findings and eliminated GUI flakes (deterministic 4-frame `gui_gif_movie` with frame delay/loop metadata checks, binary FRD `fl == 3` double-precision decoding, exact `G^T G == C^T C` subspace checks, per-session Xvfb `-auth` isolation, `xdotool getdisplaygeometry` readiness gating, and solo `:40` retry for Phase 1/2 startup races). Oddish v41 (`-236`..`-239`) passed cleanly with verdict `accept` (`is_good: true`): oracle **1.0** (8,934/8,934 batch/fresh, 32/32 GUI, 22/22 CUA, `PROGRESS.md` ok), do-nothing **0.0**, adversarial QA **0** findings, and pre-trial audit **0 `must_fix`**.

### 2026-12-23

Hardened image builds, runtime isolation, deterministic comparators, GUI timing, and the CUA rubric in response to Oddish v41 QA findings and the blind `cua-verify check` audit:

- **Build & harness resilience**: Added 5-attempt `apt-get` retry loops (`Acquire::Retries=5`, `--fix-missing`), `curl --retry 5 --retry-all-errors`, and `pip install` retries in both `environment/Dockerfile` and `tests/Dockerfile` (preserving all 11 pinned SHA-256 checksums). Exported `SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt` in `tests/cua/cua_stage.sh` and `tests/verify.py`. Added seccomp-based `tests/verifier/nonet.py` (`install_best_effort` / `--best-effort`) as a sandbox-safe network-isolation layer across `verify.py` (`build`), `grade.py`, `gui_sessions.py`, and `cua_broker.py`, and locked down `/app/tests` and `/app/docs` (`chmod 700`) after `compile.sh` completes.
- **Deterministic verifier & source-screen fixes**:
  - `tests/verifier/source.py`: resolved internal SONAME alias symlinks via `RPATH`/`RUNPATH` and internal screened ELFs instead of literal regular-file basenames only.
  - `tests/verifier/grade.py`: allocated fresh per-step `HOME` and `TMPDIR` for multi-step handoffs, separated physical files colliding with synthetic stream names (`STREAM_FILE`), removed `.rout`/`.rin`/`.eig` from extra-file exemptions, rejected empty replacements for any non-optional non-empty gold file, and removed the historical timing calibration comment.
  - `tests/verifier/harvest/compare.py` & `normalize.py` (synced with `scripts/harvest/`): verified stable non-progress `ccx` lines (banner, warranty notice, `Job finished`, footer rules, empty stderr) while keeping solver progress free; masked `.frd` `1UDATE`/`1UTIME`/`1UCOMPILETIME` in place; enforced printed numeric notation/precision; added binary `.vtu` comparison and graded `tipsuper.mtx` (`f_dyn_sub_matrix`) and `all.vtu`/`NTOP.vtu` (`f_xn_send_fmt_vtu`).
  - `tests/verifier/harvest/gui_sessions.py` & `sessions_extra.py`: passed pre-action frame hashes (`before=b`) with `max_wait >= 3.5 s` on visual commands, `keyat`, `click`, and `wheel` actions so permitted 3 s redraws settle before capture.
  - `tests/verifier/gui_grade.py`: validated gold `.ps` once (`host=True`) and accepted byte-identical candidate `.ps` before invoking a second Ghostscript rasterization.
  - `tests/verify.py` & `tests/progress_judge.py`: snapshot `PROGRESS.md` before `compile.sh` and corroborate representative claims against delivered tree structure and build/deterministic/CUA outcomes after grading.
- **CUA rubric & confined evidence**: Extracted `/cua/bin/inspect` into `tests/cua/inspect_tool.py` (`dir_fd` + `O_NOFOLLOW` confinement, blocked path-reading flags) with `imgcmp` (strict `identify -regard-warnings +ping` decode + `compare -metric AE -fuzz 10%` pixel check), `meshcmp` (record-aware `.msh`/`.fbd`/`.bou`/`.frc`/`.nam` comparison), and `ccx-log` (trusted solver exit records from `cua_broker.py` and `run-reference-ccx`). Curved `S8`/`S6`/`B32` midside nodes in `tests/cua/make_models.py`, aligned `tests/cua/context.md` (unmeasured rerun/abort policy, mutating-command retry rule, range override), and fixed all session defects across `tests/cua/sessions/01`–`17` (including Session 05 hardcopy pixel checks and async `gv` ordering, Session 06 full-precision terminal maxima and distinct jobs, Session 07 midpoint cursor positioning and mutually exclusive PARTIAL/FAIL, Session 08 Center pivot rotation drag, Session 12 `Freq:` header and static mode view, Session 13 recreated `tip` set and non-contradictory PARTIAL/FAIL, Session 14 curved shells + `view surf`/`view elem` ordering + four-node tet wording, Session 15 sequence motion and Steps behavior, Session 16 four-group PARTIAL rule, Session 17 checkpoint alignment and `meshcmp`).
- **Local validation**: Added `tests/test_verifier_regressions.py` (40 unit/regression tests, all passing), verified `cua-verify lint` (`OK: 17 session(s), 22 criteria`), `lint_tasks.py`, `bash -n`, `py_compile`, and `ruff check` on all new files. Follow-up adversarial audit and live CUA sweep fixes in the same branch added comma-aware `.mtx` comparison (`compare_mtx` for all `.mtx` rows in `graded.jsonl`), refined `_num_format_ok` (Fortran `0.000000E+00` vs C `0.00000E+00`, numerical-zero round-off, `%g` switchover including `0.0001`), set `host=False` on `gui_grade.py` `compare`, corrected `cgx` `.bou` filenames in Sessions 06 (`fix_1230.bou`) and 13 (`fix_123.bou`) plus `tail -n 5`, moved `params.json` out of `/cua/models/` to root-only `$UX/params.json` with independent Session 13 cantilever parameters (`eng_*`), hardened `inspect_tool.py` (`*NSET`/`*ELSET` multiset IDs, comma-spacing normalization, float tolerance with `-0.0 == 0.0`, named FBD bucketing with `gbod` and scope-preserving `seto`/`setc`, `imgcmp` timeout/frame-count checks, blocked `ls -L` and `grep -*f`), cleaned `/cua/bin/at` tempdirs, skipped `before=b` on non-visual `cgx` commands, cleared stale `reward-details.json` and voided `cua_criteria()`, refined `context.md` terminal repositioning and toggle retry rules, and synced `scripts/cua/rubric.json` and `scripts/cua/explorer_context.md`. Remote Docker build and Oddish trial re-run remain pending.
