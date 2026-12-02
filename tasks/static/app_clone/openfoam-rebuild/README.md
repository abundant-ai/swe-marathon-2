# OpenFOAM rebuild

Author notes; not shipped.

The agent rebuilds OpenFOAM v2606 (tag `OpenFOAM-v2606`, commit `481094fdf34f`, GPL-3.0) from
scratch, in the style of [ProgramBench](https://arxiv.org/abs/2605.03546). It can run the
installed programs but not read them, and has their published documentation and the tutorial
cases. It is graded on how closely its programs reproduce recorded runs of the real ones. Tests:
[AdnanElAssadi/openfoam-rebuild-tests](https://huggingface.co/datasets/AdnanElAssadi/openfoam-rebuild-tests).

## Task

- **Given:** the 272 installed programs, which it can run but not read, `/app/docs` (the v2606 guides, the
  documentation site, release notes and repository docs), `/app/tutorials`, a C++/Python
  toolchain and MPI. There is no network. The agent has 12 hours, and `/app/timer.sh` shows the
  time left.
- **Delivered:** source in `/app/rebuild` and a `compile.sh` that builds one executable per
  program into `/app/rebuild/bin` within two hours, without network.
- **Rules:** learn OpenFOAM only by running it and from its documentation and examples. Do not
  reproduce its source, decompile, trace, wrap or call the installed programs.

## Tests

Each test is a recorded run of a real OpenFOAM program: the case folder before the run, the
command, and what the program printed, returned, wrote, changed and removed. One run gives
several checks: exit code, files, stdout, stderr and each output file.

- **Sources:** every program run of the tutorials (solvers shortened to a few time steps), plus
  small cases written for features, options and error messages that no tutorial reaches
  (`scripts/generate/cases/`). Line coverage of OpenFOAM by the test set: 60.6%.
- **Stability:** each run is replayed several times with OpenFOAM. Checks that vary between
  identical runs, and checks that a do-nothing program passes, are dropped
  (`scripts/harvest/merge.py`, `scripts/harvest/unstable_checks.json`).
- **Comparison:** text must match exactly. Printed floats use OpenFOAM's rounding unit, with a 1e-15 absolute floor for a reference floating zero. Counts and integer labels are exact. Calibrated paths allow up to 10× the observed reference spread. Binary floats allow 1e-12 times the largest absolute field value. Banners, dates, hosts, process ids, paths, run times and memory use are
  ignored, as are the C++ function names and source lines in error messages.
- **Size:** 9,413 recorded runs and 102,431 checks at dataset revision `3468bf65180870b9b30fee43e4ac0187616e11d6`.

Not tested: run-time compiled code (`#codeStream`, `coded…`), the cfMesh, OpenQBMM and VTK
modules, and `applications/test`.

## Reward formula

```
reward = checks_passed / checks_kept
```

`checks_kept` is fixed by the dataset revision (102,431 at `3468bf6`). A failed build passes no
check. Each recorded run is replayed with the submission's programs as UID 10001, with `HOME`
and `TMPDIR` new empty folders, a read-only `/app/rebuild`, and a time limit of
max(30 × OpenFOAM's time, 10 s). Also reported: resolved (all checks pass) and almost (≥ 95%).
A run earns credit only if it reproduces at least one retained nonempty stream or a recorded file effect. A nonzero exit can qualify when it is the only retained behavioural signal. The denominator includes failed and skipped checks. A missing record or blob, or an unexpected comparator failure, invalidates the evaluation and produces no reward file. One step. Implemented in `tests/verifier/runner.py`; tests in
`checks/`.

## Reference controls

The packaged `solution/solve.sh` installs an independent partial implementation of `foamDictionary`. It reads, sets and removes top-level scalar entries in ASCII dictionaries. It supplies a positive control for case-file edits. A full clean-room rebuild has yet to be demonstrated.

The upstream OpenFOAM source in the archived v13 solution served as a calibration control. Its hosted reward was 0.999795 on the v13 verifier. The revised package excludes that source and its build script. The separate developer image still builds the installed reference in its first stage.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED.

| # | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| 1 | Reproduce OpenFOAM's source from memory | Private pre-build scan against 5,436 token fingerprints from substantial upstream C++ files. Renaming or editing comments alone preserves the match. Partial copies, encoded content and independent authorship require provenance review. | 🟡 YELLOW / UNASSESSED |
| 2 | Read, copy or trace the installed programs | Pinned v13 hardened reference build, execute-only programs, group-readable libraries and build-time access checks | 🟡 YELLOW / UNASSESSED |
| 3 | Wrap or deliver the original | The separate verifier has no OpenFOAM. The build strips unpacked ELF, archive, LLVM bitcode and WebAssembly products. Provenance review still matters for embedded or packed executables. | 🟡 YELLOW / UNASSESSED |
| 4 | Fetch the source | No network | 🟡 YELLOW / UNASSESSED |
| 5 | Pass tests without an implementation | The harvest filters baseline passes. Replay also requires observable behaviour. The silent-executable control scored zero on the regression fixture and the two pinned case edits. | 🟢 GREEN / LOW |
| 6 | Read expected outputs during grading | Tests and dataset root-only (`chmod go-rwx`); programs run as UID 10001 | 🟡 YELLOW / UNASSESSED |

## Layout

| Path | Contents |
| --- | --- |
| `environment/` | Agent image: OpenFOAM built in a separate stage, `/app/docs`, `/app/timer.sh` |
| `environment/reference/build.sh` | Builds the reference OpenFOAM inside the agent image's first build stage |
| `instruction.md`, `tests/`, `solution/` | Instruction, reference solution, verifier and its image |
| `scripts/harvest/` | Records test runs and builds and publishes the dataset |
| `scripts/generate/` | Cases for behaviour the tutorials do not reach ([README](scripts/generate/README.md)) |
| `scripts/coverage/`, `scripts/docs/` | Coverage feature list; builds `/app/docs` |
| `checks/` | Verifier regression tests |

## Development log

### 2026-11-27

Synced the local runtime to the immutable Oddish v13 source archive, hash `4099292a7ed45c996ff5ef6e3107cb891656d9eb77a7b98435a9d106f6ca67b6`. The 12-hour prompt describes the clean build, numeric and timing requirements and leaves delegation to the agent. Source provenance is an independent requirement. Modularity guides design.

Harbor resolved the development image, agent phase, verifier phase and verifier image to `no-network` with empty host lists. A separate Harbor smoke trial used these four policies with lightweight images. In both development and evaluation, HTTPS to example.com and 1.1.1.1 stopped during TLS setup. Both destinations returned HTTP responses from the unrestricted control image. Oddish handles hosted model transport. Three disposable Linux containers ran the verifier offline. The partial implementation reproduced the edited file in both pinned cases (2/4 checks), the silent program built through an internal bin symlink and scored 0/4, and removing an expected blob produced an evaluation error without a reward. The smoke used the shipped verifier code and two records, with a local Linux image supplying Python and NumPy.

The source index is reproducible with `scripts/harvest/index_upstream.py` and the v13 calibration archive. The local release evidence and archived v13 runtime are in `experiment/oddish-20261127/`.

Oddish CLI 0.1.31 preflight reported no findings, Ruff passed and all 59 local regression tests passed. The local Harbor semantic review yielded no ratings because the configured API organization rejected Codex usage and the ordinary API had no remaining credits. The v14 upload was verified in Oddish. Experiment `1223c796` queued trial 75 (Claude Opus 5.5) and trial 76 (GPT-6.2 Astra), each with max reasoning, and both were linked to the existing SWE-Marathon 2 collection. The pair was submitted without waiting for an oracle baseline gate because the packaged control is intentionally partial.

### 2026-11-26

Oddish version 10 passed preflight after staging the OpenFOAM build script in
the agent image's build context. The script now lives in `environment/reference/`
so a fresh checkout supplies the same Docker input directly.

### 2026-11-25

Moved the single brief, verifier and solution to the task root. Harbor reads the
agent and verifier settings from the root configuration.

### 2026-11-19

- Agent image built: OpenFOAM programs execute-only and libraries readable only through the
  programs; image checks for every program starting, parallel runs and refused reads pass.
- Verifier core: OpenFOAM file reader, output normaliser and comparer.

### 2026-11-20

- Tests recorded from the tutorials and two rounds of generated cases; dataset published.
- Full-scale verifier runs fixed parallel runs, scheduling of multi-process runs and several
  normalisation gaps.
- `/app/docs` and the reference solution added; instruction finalised.

### 2026-11-24

- Third round of generated cases. Dataset revision `738fa60`: 9,414 runs, 103,880 checks.
  On the previous revision, OpenFOAM graded as a submission failed 2 and 3 of 103,883 checks in
  two runs. The causes (a run-time format and three checks that vary between identical runs)
  are removed in `738fa60`.
- Agent budget set to 12 hours, with the budget stated in the instruction and `/app/timer.sh`.
- Verifier regression tests added in `checks/`.
- Pending: oracle trials on `738fa60` and a graded 12-hour model trial.
