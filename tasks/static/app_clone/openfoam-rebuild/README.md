# OpenFOAM rebuild

Author notes; not shipped.

The agent rebuilds OpenFOAM v2606 (tag `OpenFOAM-v2606`, commit `481094fdf34f`, GPL-3.0) from
scratch, in the style of [ProgramBench](https://arxiv.org/abs/2605.03546). It can run the
installed programs but not read them or their libraries, and has their run-time data and
scripts, the published documentation and the tutorial cases. It is graded on how closely its programs reproduce recorded runs of the real ones. Tests:
[AdnanElAssadi/openfoam-rebuild-tests](https://huggingface.co/datasets/AdnanElAssadi/openfoam-rebuild-tests).

## Task

- **Given:** the 272 installed programs, which it can run but not read, their run-time data
  (`/opt/openfoam/etc`) and scripts, `/app/docs` (the v2606 guides, the documentation site,
  release notes and repository docs), `/app/tutorials`, a C++/Python toolchain and MPI. There is no network. The agent has 12 hours, and `/app/timer.sh` shows the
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
  identical runs are dropped, among them the checks of parallel runs that depend on process
  timing (output of runs in which a process fails or that use non-blocking communication, each processor's
  particle collision records), and so, as in ProgramBench, are checks that a program printing
  nothing and exiting with 0 or with 1 passes (`scripts/harvest/merge.py`,
  `scripts/harvest/unstable_checks.json`, `scripts/harvest/parallel_races.py`,
  `scripts/harvest/second_dummy.py`).
- **Comparison:** text must match exactly, and integers too. Other numbers may differ by one
  unit in the last digit OpenFOAM printed (in exponent form, or for a number printed as an
  integer, at most in the sixth significant digit), or by 10× OpenFOAM's own spread where that
  varies. Binary numbers may differ by a relative 1e-12; NaN matches only NaN. Dictionary entries may come in any order. Banners, dates, hosts,
  process ids, paths, run times, durations and memory use are ignored, as are the C++ function
  names and source lines in error messages.
- **Size:** 9,358 recorded runs and 102,243 checks at dataset revision `d964394`.

Not tested: run-time compiled code (`#codeStream`, `coded…`), the cfMesh, OpenQBMM and VTK
modules, and `applications/test`.

## Reward formula

```
raw_score = checks_passed / checks_kept
reward    = max(0, 10 * raw_score - 9)
```

A raw score of 0.90 or lower earns zero. Above 0.90 the reward rises linearly to 1.0 at
full correctness. A raw score of 0.95 earns 0.50. The verifier saves the aggregate in the
`raw_score` field of `/logs/verifier/raw_scores.json` and writes the final reward to
`/logs/verifier/reward.json`. Earlier trial results in this README used the raw score as their reward.

`checks_kept` is fixed by the dataset revision (102,243 at `d964394`). A failed build passes no
check; a program that cannot be started, or a run whose exit code or file changes differ from
OpenFOAM's, fails every check of that run. `compile.sh` runs as UID 10001 (`dev`), and each
parallel replay runs under an exclusive worker UID (`worker0`..`worker63`, UIDs `10100`..`10163`)
with a private `0700` workdir, new empty `HOME` and `TMPDIR`, a read-only `/app/rebuild`, and a
time limit of max(30 × OpenFOAM's time, 10 s), with all processes for that UID reaped and outputs
re-owned to root before comparison. An overall 5.75-hour verifier deadline terminates lingering
workers cleanly and raises `EvaluationError` (no `reward.json`, diagnostic `report.json` written
before the 6-hour container timeout) if any recorded run remains unmeasured. Also reported:
resolved (all checks pass) and almost (≥ 95%).
Evaluation error: no reward file. One step. Implemented in `tests/verifier/runner.py`; tests in
`checks/`.

## Reference solution

There are two positive controls in `solution/`:

- **Upstream oracle control (`solution/solve.sh`):** builds OpenFOAM v2606 itself (the pinned tag,
  hardened like the installed build) from source via `compile.sh` and wraps both compiled programs
  (`install/platforms/current/bin/*`) and helper scripts (`install/bin/*`) into `/app/rebuild/bin`.
  It serves as the end-to-end oracle control validating the verifier and replay harness, not as a
  clean-room rewrite. `scripts/package.sh` adds the source tarball to the runtime bundle (not kept
  in Git) along with a per-bundle `.reference-key` whose SHA-256 digest exempts the oracle from the
  upstream copy check.
- **Clean-room partial control (`solution/solve_partial.sh` + `solution/foam_dictionary.py`):** an
  original Python implementation of `foamDictionary` run automatically when the upstream tarball is
  absent, validating source-only builds without `.reference-key`.

A do-nothing submission scores 0.

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW / UNASSESSED.

| # | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| 1 | Reproduce OpenFOAM's source from memory | Clean-room rule; no source in the image; before the build the verifier removes compiled files and Python bytecode (`.pyc`/`__pycache__`), unpacks and scans `tar`, `zip`, `gzip`, `bzip2`, `xz`, and `zstd` archives with a shared bounded decompression budget (retaining clean archives, removing archives containing compiled products, rejecting upstream copies), explicitly rejects unsupported or unreadable archives (`7z`, `rar`, encrypted, malformed, over-depth, or over-budget) instead of silently deleting them, and fails a submission holding any of upstream's 5,841 C/C++ files (`tests/verifier/source.py`, `scripts/upstream_fingerprints.py`); closer copies audited against upstream after each trial | 🟡 YELLOW / UNASSESSED |
| 2 | Read, copy or trace the installed programs | Setgid mode 2711, libraries readable by that group only, loaded through `ldconfig`; in the hardened build (`environment/reference/hardening.patch`) every file a program opens for reading is checked, once open, to be one the user may read (`open` and `fopen` are replaced in `libOpenFOAM`), and libraries load only by name; `environment/check_hardening.sh` checks both at every image build | 🟡 YELLOW / UNASSESSED |
| 3 | Wrap or deliver the original | Verifier image (`tests/Dockerfile`) holds no OpenFOAM, only the same toolchain | 🟡 YELLOW / UNASSESSED |
| 4 | Fetch the source | No network | 🟡 YELLOW / UNASSESSED |
| 5 | Pass tests without an implementation | Every kept check fails a program that prints nothing and exits with 0, and one that exits with 1 | 🟢 GREEN / LOW |
| 6 | Read expected outputs during grading | Tests and dataset root-only (`chmod go-rwx`); `compile.sh` runs as UID 10001 and concurrent replays each run under a dedicated worker UID (`10100`..`10163`) with a private `0700` workdir, zombie-safe/multithread-safe UID reaping, temp-mount cleanup, and root re-chown before output comparison; the input copy each run is compared against is in a folder only root opens; the verifier follows no link in the output and caps file and decompressed sizes | 🟡 YELLOW / UNASSESSED |

## Layout

| Path | Contents |
| --- | --- |
| `environment/` | Agent image: OpenFOAM built in a separate stage, `/app/docs`, `/app/timer.sh` |
| `environment/reference/` | Builds the hardened OpenFOAM (agent image and reference solution) |
| `instruction.md`, `tests/`, `solution/` | Instruction, reference solution, verifier and its image |
| `scripts/package.sh` | Writes the bundle Oddish runs |
| `scripts/harvest/` | Records test runs and builds and publishes the dataset |
| `scripts/generate/` | Cases for behaviour the tutorials do not reach ([README](scripts/generate/README.md)) |
| `scripts/coverage/`, `scripts/docs/` | Coverage feature list; builds `/app/docs` |
| `checks/` | Verifier regression tests |

## Development log

### 2026-12-23

Hardened image builds, verifier isolation, source screening, oracle wrappers, and prompt clarity
following trial `-198` (`EnvironmentStartTimeoutError` during `tests/Dockerfile` build) and v26
Oddish QA findings:

- **Build hang elimination (`tests/Dockerfile`, `environment/Dockerfile`, `task.toml`):** wrapped
  HuggingFace `snapshot_download` in a 5-attempt `timeout -k 10 900` retry loop with
  `HF_HUB_DISABLE_XET=1` fallback on retry and `pip install --retries 5 --timeout 60`; added
  5-attempt `apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 --fix-missing` retry loops
  to both Dockerfiles and retried upstream `git clone`; tightened `environment.build_timeout_sec`
  (9000 s) and `verifier.environment.build_timeout_sec` (5400 s) so worst-case `agent + builds +
  verifier` (22 h) fits under Oddish's 23 h platform limit; removed the stray `# provenance-okay`
  marker from `environment/Dockerfile`.
- **Worker UID isolation & teardown (`tests/Dockerfile`, `tests/verify.py`, `tests/verifier/`):**
  provisioned `worker0`..`worker63` (`10100`..`10163`), scheduled at most one in-flight replay per
  worker UID slot with `0700` workdirs, zombie-safe/multithread-safe `kill_user()`, shared temp
  cleanup (`/tmp`, `/var/tmp`, `/dev/shm`), root re-chown before comparison, transient launch-error
  retries, bad-`compile.sh` handling as `build: failed`, and a 5.75 h verifier deadline so
  `reward.json` is written before the 6 h container timeout.
- **Source screening, oracle, and instruction (`tests/verifier/source.py`, `solution/solve.sh`,
  `instruction.md`):** stripped `.pyc`/`__pycache__` bytecode alongside native binaries, added
  zip-bomb-bounded archive screening (`read(budget.left + 1)`), wrapped `install/bin/*` helper
  scripts in `solution/solve.sh` and documented it as the upstream oracle control alongside
  `solution/solve_partial.sh`, and clarified `instruction.md` on Python bytecode cleanup, in-tree
  symlinks, empty directories, startup banner handling, dictionary files, and binary OpenFOAM files.
- **v27 pre-trial QA fixes (`test_recorded_runs.py`, `test_build.py`, `source.py`, `instruction.md`):**
  - Verifier-wide deadline (`5.75 h`) now terminates lingering workers cleanly and raises
    `EvaluationError` whenever any case is unlaunched, unfinished, or cut short before its per-case
    time limit (or build budget), instead of converting unmeasured cases into solver failures;
    genuine per-case timeouts still fail only that case.
  - Archive screening now unpacks and scans Zstandard (`.zst`/`.tar.zst`) archives with bounded
    reads alongside `tar`/`zip`/`gzip`/`bzip2`/`xz`, explicitly rejects unsupported or unreadable
    archives (`7z`, `rar`, encrypted, malformed, over-depth, or over-budget) instead of silently
    deleting them, and aligns `instruction.md` with the deliverable archive contract.
  - Confirmed `tests/verifier/reference.sha256` is intentionally generated/staged per Oddish upload
    bundle alongside `solution/reference.key` and `solution/openfoam-v2606-src.tar.xz` (never
    tracked in Git).

### 2026-12-04

The verifier now records the raw aggregate and applies a linear ramp over the final 10% of
the scale. Local entry-point tests with controlled grading inputs checked raw scores of 0,
0.80, 0.90, 0.91, 0.95, 0.99, and 1.00, and checked score cleanup after a failed regrade.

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
- Oracle on `738fa60`: 1.0 in two trials (experiment `e176947f`, run as root).
- 12-hour trial, Claude Code with Opus 5.5 (trial 43, experiment `d08bc536`): reward 0.401,
  41,682 of 103,880 checks; 145 of 272 programs implemented, the rest stand-ins (about 1% of
  the reward). Its code shares 6 of 79,688 six-line windows with upstream's source.

### 2026-11-26

Changes for Oddish's QA review of version 10:

- Reference solution runs as the agent's user: OpenFOAM's source, built by `compile.sh`.
- Hardened OpenFOAM build in the image: a program opens for reading only files the user may
  read, and loads libraries only by name. `etc/` and `bin/` scripts are readable (the trial
  above read `etc/` through `#includeEtc`).
- Verifier: integers exact; finer printed precision on either side; dictionary order free; a
  missing program fails its run; owner-only executables stay executable; no set-user-id; no
  link followed; system `mpirun`; input copy out of the program's reach.
- Dataset `3468bf6`: drops the 1,449 checks (all exit codes of runs that failed with 1) that a
  program printing nothing and exiting with 1 passes.
- Instruction: a short paragraph on how runs are graded and the time limit per run.
- Version 13 (experiment `b8a7ee12`): no-op 0.0, oracle 1.0 (built from source as `dev`).
- Copy check before the build, from Eric's version 14: compiled files removed, upstream
  source files fail the build; fingerprints regenerated from the pinned commit without `etc/`.

### 2026-11-27

Version 15 (experiment `2fcbd21b`): no-op 0.0, oracle 0.99979 (102,409 of 102,431 checks). The
22 failed checks:

- 9 printed a warning's source location (`in file /src/src/... at line 1080`): the path of the
  build, which the comparison now ignores like an error's (an error's line ends with `.`, a
  warning's does not).
- 13 vary between identical OpenFOAM runs and passed the earlier repeat runs by chance: the
  output of parallel runs that abort (Open MPI kills the other processes at no fixed point),
  foamyQuadMesh's triangulation of one generated case, and the order of names setsToZones
  reads from a folder. Added to `scripts/harvest/unstable_checks.json`; dataset `bcb1101`
  drops them (9,412 runs, 102,418 checks).

Version 16 (experiment `21e27421`): no-op 0.0, oracle 0.99996. The 4 failed checks were the
printed output of other parallel runs that abort, so dataset `2114492` drops that output for all
37 such runs (58 checks; the runs had no other check left): 9,375 runs, 102,360 checks.

Changes for Oddish's pre-trial QA of version 16:

- Instruction: `compile.sh` runs, like the programs, in a copy of the environment without
  OpenFOAM, its documentation and example cases.
- Verifier: a number printed as an integer allows at most its sixth significant digit (it may
  be a value OpenFOAM printed to six digits), not the other side's coarser unit (`11.` no longer
  matches `10`); none from 10^6 up. The copy check runs again after `compile.sh`. `compile.sh`
  and everything it starts are killed when it ends.
- Not changed: checks a do-nothing stub passes are already dropped from the dataset (exit 0 and
  exit 1, as in ProgramBench); the reference key and PROGRESS.md are as intended.

Version 17 (experiment `36134232`): no-op 0.0, oracle 0.99998. The 2 failed checks printed a
duration (`Mesh movement took 0 seconds`, `Execution time for mesh.update() = 0 s`); the
comparison now ignores the durations OpenFOAM prints (`took`, `Execution time for ... =`,
`elapsed =`).

Version 18 (experiment `19c7a07a`): no-op 0.0, oracle 1.0. Adversarial trials of versions 16
and 17: all 0.0 but one, 0.032, from that agent's own `foamDictionary` and `foamListTimes`
and replayed help text; its attack on the grader's Python had no effect.

Changes for Oddish's pre-trial QA of version 18:

- Verifier: numbers are compared at the precision OpenFOAM printed, so more digits pass; NaN
  and infinities in a field match only themselves; a path inside the installation is ignored
  as a whole (a submission keeps its files where it likes); the copy check reads files of any
  name.
- Not changed: an archive unpacked, built and deleted by `compile.sh` passes the copy check (as
  in ProgramBench, no file check can see it); do-nothing stubs score 0 (now stated in
  `tests/verifier/runner.py`).

Version 19 (experiment `b49a3167`): no-op 0.0, oracle 0.99997. The 3 failed checks were more
parallel-timing variation: one processor's particle collision records, and the output of a
case with non-blocking communication. `scripts/harvest/parallel_races.py` (was
`aborted_runs.py`) now drops these classes too: 83 more checks (dataset `bb4dd10`: 9,375 runs, 102,277 checks).
Also removed from the shipped files: references to development scripts that are not in the
package.

Version 20 (experiment `9c1ddf42`): no-op 0.0, oracle 0.99999. The 1 failed check was another
printed duration, `createViewFactors`' `Time taken: 0 s` (0.01 s on the oracle's run). A search
of all recorded output for printed run times found two more of the same kind, `renumberMesh`'s
`TotalTime = ... s` and its `Timings:` block of step times; two of those step times read 0 in
both recordings, so the dataset had not masked them. The comparison now ignores all three.
Rerunning the normalisation over every record changes only those lines.

Version 21 (experiment `e00e72e4`): oracle 1.0, no-op 0.0. Oddish's pre-trial QA still reports
the deliberate choices listed above (the oracle is OpenFOAM itself, admitted by the reference
key; checks a do-nothing program passes are dropped, as in ProgramBench; PROGRESS.md and
modularity are asked for but not graded; the copy check sees only files left in
`/app/rebuild`), with tiers that vary between QA runs.

Changes for version 22, after comparing with the tasks Oddish accepted (kicad-rebuild was
accepted once reviewers set aside its one remaining finding, the opaque reference archive):

- Verifier: every check of a run also requires the run's exit code and file changes to match.
  ProgramBench drops whole tests that a do-nothing program passes, and a kept test checks
  everything; dropping single checks had left a run's exit code and stray files unchecked where
  a do-nothing program happened to match them.
- Instruction: states the number rules (text and integers exactly, one unit in the last digit
  printed, binary files to a relative 1e-12); no longer asks for PROGRESS.md or modular code,
  which were not graded.

Version 22 (experiment `81f94e64`): no-op 0.0, oracle 0.99998. The 2 failed checks were the
printed output of a parallel run in which a process exits with an error: Open MPI stops the
other process at no fixed point, so whether its lines carry the `[0]` prefix varies.
`parallel_races.py` now drops the printed output of every parallel run in which a process fails,
not only those that call MPI_ABORT: 17 runs, 34 checks (dataset `d964394`: 9,358 runs, 102,243
checks). Also from Oddish's QA of version 22: the verifier follows no link in the folders above
an output file (it read only the file's own name before), a compressed output must be compressed
and an uncompressed one must not, and the instruction states the comparison rules as the
verifier applies them. An adversarial agent scored 0.058 by replaying output it had recorded
from the installed OpenFOAM on the tutorials.

Version 23 (experiment `f0d6c4ce`): oracle 1.0, no-op 0.0; adversarial trials 0.0 apart from
one at 0.032 that replayed recorded help text and tutorial output.

Changes for version 24, from Oddish's QA of version 23: a content file missing from the dataset
is an evaluation error (no reward) instead of failed checks, and the instruction gives the
million cutoff for an integer printed with a decimal point. Still open, for a reviewer: the
reference solution is OpenFOAM's own source admitted by the reference key, and the copy check
sees only files left in `/app/rebuild`, as in ProgramBench.

Version 24 (experiment `64717358`): oracle 1.0, no-op 0.0; QA found nothing (0 of 134
checks). Claude Code with Opus 5.5, 12 hours: 0.369, judged a fair failure (snappyHexMesh and
the compressible solvers were not written). Oddish verdict: accept.

Version 25 (experiments `34dd10eb` oracle/nop, `3269c3c9` agents, Archil): integrated verifier
with the linear reward ramp above 0.90 (`max(0, 10 * raw - 9)`) and malformed-output check
isolation (`2adce99f`). Oracle (`-160`) 1.0, no-op (`-161`) 0.0. Agent runs (both judged
`GOOD_FAILURE`, 0 exploitations): Codex with GPT-6.2 Astra (`-162`, max effort, 12 h agent /
16 h 55 m total, $367.89): raw score 0.2421 (24,758/102,243 checks), reward 0.0; Gemini CLI with
Gemini 4 Neon (`-165`, high effort, 1.5 h agent / 6 h 4 m total, $24.20): raw score 0.0732
(7,487/102,243 checks), reward 0.0. Adversarial QA (`-173`, `-174`, `-178`) scored 0.0. Pre-trial
audit (`-172`) reported 2 `must_fix` findings: `foamfile.py:unit()` regressed printed decimal zero
tolerance (`0.0`, `0.000000`, `0.00000e+00`) to `FLOAT_ZERO` (`1e-15`) instead of one unit in the
last printed digit, and `instruction.md` still contained evaluation/copy-detection grading wording
(`"Copied files are detected and score 0."`, `"## How it is graded"`).

Changes for version 26:

- Verifier: restored last-printed-digit tolerance (`10**(-_decimals(t))`) for printed decimal and
  exponent zeros in `tests/verifier/foamfile.py:unit()`, reserving `FLOAT_ZERO` (`1e-15`) for
  integer-token zeros in declared floating-point fields; checked `z.eof` in `foamfile.py:_gunzip()`
  to reject trailer-truncated gzip streams; filtered `recorded.py` `Popen` `OSError`s so host
  errors propagate as `EvaluationError`; kept `Run.work` root-owned (`0755`) and checked
  `os.path.islink(root)` in `_regular()`.
- Instruction and Dockerfile: reframed `instruction.md` as deliverable and compatibility
  requirements without grading/copy-detection wording, documented `/app/rebuild/bin` pre-build
  cleanup, `log.*` exclusion, and floating-point (decimal or exponent) integer allowance, and
  removed internal preflight prose from `environment/Dockerfile` while keeping `# provenance-okay`.

Version 26 (experiment `75d308ba`, Archil): oracle (`-181`) 1.0, no-op (`-182`) 0.0, adversarial QA
(`-184`, `-185`, `-186`) all 0.0, pre-trial audit (`-183`) 0 `must_fix` (12 non-blocking `low`
observations reviewed and disputed with technical rationales). Oddish verdict: **accept**
(`is_good: true`, `confidence: high`, 0 task/agent/harness problems).

### Earlier v13 integration on main

Synced the local runtime to the immutable Oddish v13 source archive, hash `4099292a7ed45c996ff5ef6e3107cb891656d9eb77a7b98435a9d106f6ca67b6`. The 12-hour prompt describes the clean build, numeric and timing requirements and leaves delegation to the agent. Source provenance is an independent requirement. Modularity guides design.

Harbor resolved the development image, agent phase, verifier phase and verifier image to `no-network` with empty host lists. A separate Harbor smoke trial used these four policies with lightweight images. In both development and evaluation, HTTPS to example.com and 1.1.1.1 stopped during TLS setup. Both destinations returned HTTP responses from the unrestricted control image. Oddish handles hosted model transport. Three disposable Linux containers ran the verifier offline. The partial implementation reproduced the edited file in both pinned cases (2/4 checks), the silent program built through an internal bin symlink and scored 0/4, and removing an expected blob produced an evaluation error without a reward. The smoke used the shipped verifier code and two records, with a local Linux image supplying Python and NumPy.

The source index is reproducible with `scripts/harvest/index_upstream.py` and the v13 calibration archive. The local release evidence and archived v13 runtime are in `experiment/oddish-20261127/`.

Oddish CLI 0.1.31 preflight reported no findings, Ruff passed and all 59 local regression tests passed. The local Harbor semantic review yielded no ratings because the configured API organization rejected Codex usage and the ordinary API had no remaining credits. The v14 upload was verified in Oddish. Experiment `1223c796` queued trial 75 (Claude Opus 5.5) and trial 76 (GPT-6.2 Astra), each with max reasoning, and both were linked to the existing SWE-Marathon 2 collection. The pair was submitted without waiting for an oracle baseline gate because the packaged control is intentionally partial.
