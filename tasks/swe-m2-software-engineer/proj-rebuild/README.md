# PROJ rebuild

Author notes; not shipped.

A ProgramBench-style rebuild ([arXiv 2605.03546](https://arxiv.org/abs/2605.03546)) of PROJ 9.9.0
(MIT), the coordinate transformation library under GDAL, QGIS, PostGIS and most geospatial
software. The agent gets execute-only PROJ programs and `proj-api` (a C API probe), PROJ's
database and grids, `proj.h` and the documentation, and builds an implementation with the same
observable behaviour from scratch, in one step (`steps/01-rebuild-proj`) with the full
specification and 12 hours, like `openfoam-rebuild` and `kicad-rebuild`: the eight programs,
`libproj.so` behind `proj.h`, and grids over HTTP with `projsync`.

| Area | Families | Checks |
| --- | --- | --- |
| Projections and geodesics: `proj`, `invproj`, `geod`, `invgeod` | proj, geod | 3,834 |
| Transformations with PROJ strings: `cct`, `cs2cs`, pipelines, Helmert, Molodensky, grid shifts | cct, cs2cs | 3,193 |
| The CRS database: codes, names, WKT and PROJJSON in every program; `projinfo` and the operation search | cs2cs, cct, projinfo-crs, projinfo-ops | 9,480 |
| The C library: C API call scripts run by a driver compiled against the submission's `proj.h` and `libproj.so` | c-api-coordinates, c-api-objects, c-api-database | 3,179 |
| Network grids: runs against a local CDN that serves grids under names no installation has; `projsync` | network | 1,599 |

Dataset `AdnanElAssadi/proj-rebuild-tests` at `f40758f`: 16,420 cases, 21,285 checks in ten
families. Help, list options and usage errors count in the family of the program they run
(`fold_usage.py`). Each record also carries a stage tag (1-5, by the area above; from
`assign_steps.py` for the first harvest, recorded by the second); the single step replays all
of them. `scripts/sync_steps.py` copies the C API driver into the verifier and writes its
`step.json` (programs, library, network). `gie` is out of scope.

It is a sibling of `openfoam-rebuild` and `kicad-rebuild` (on their own branches), and reuses
their recording and replay method. Its lockdown is different (below).

State: one step with the full specification and 12 hours (user's decision, like the sibling
tasks). Both harvests recorded on Oddish, merged and published, revision pinned. Local
verifier: reference 1.0, do-nothing 0.0; Harbor oracle 1.0. Agent trials are still to do. A
five-stage version (2026-11-25, below in the log) was dropped for this design.

## Method

| Part | As built |
| --- | --- |
| Gold | PROJ 9.9.0 built from its release tag (commit `1df2be6`, checked in the build) as fully static executables, in a build stage of `environment/Dockerfile`. PROJ is built with curl 8.17.0 (from its tag, static, HTTP only) for network grids. Only the six programs (`proj`, `cs2cs`, `cct`, `geod`, `projinfo`, `projsync`; `invproj` and `invgeod` are links) and `proj-api` reach the image, owned by root, mode 0711, not setgid. `proj-api` (`environment/proj-api/proj-api.c`) runs scripts of about 100 C API calls read from standard input, statically linked with the gold library, so the agent can probe the API without linking against PROJ. No `libproj`, `proj.h` or `pyproj` exists outside `/opt/oracle`; the build fails if one does. `/opt/oracle` (root, 0700) holds a shared `libproj.so` and `proj.h` for the reference solution only. The step's `workdir/` puts PROJ's public `proj.h` (MIT) at `/app/include/proj.h` when the agent starts (after the image's lockdown, which checks that no `proj.h` exists). The version line matches the official image's (`Rel. 9.9.0 (1df2be6), September 15th, 2026`). |
| Inputs | `/usr/local/share/proj`: `proj.db` and the full PROJ-data grids (818 MB), copied from the official image `ghcr.io/osgeo/proj:9.9.0` pinned by digest. These are data, readable, and the agent may ship them. `/app/docs`: PROJ's documentation sources at the tag (`docs/source`, `.rst` and data files only, 2 MB). Toolchain: GCC, CMake, Ninja, Python 3.12 with NumPy, Go, Rust, SQLite and libtiff (for reading `proj.db` and the GeoTIFF grids). |
| Cases | `scripts/harvest/cases.py`, run in the agent's image next to the gold (12,101 cases at full scale, generated in 102 s on arm64). `cs2cs`: geographic points into any Earth CRS in `proj.db` (projected, geographic, geocentric, compound), pairs of CRSs with overlapping areas of use, inverse runs, the source and target CRSs of the database's grid, Helmert and concatenated transformations (so grids are used), PROJ-string pairs, dynamic CRSs with epochs, `--area`/`--bbox`, file arguments. `proj`/`invproj`: every listed projection with random parameter sets, forward and inverse. `cct`: random pipelines (Helmert, Molodensky, cart, axisswap, unitconvert, push/pop, geoid and horizontal grid shifts) and EPSG operation codes. `geod`/`invgeod`: inverse, direct and line modes on random ellipsoids. `projinfo`: codes in every output format, compound CRSs, random PROJ strings, edited WKT (a parameter changed, renamed, IDs dropped), `--identify`, `--list-crs`, and operation searches with their options. Usage: help, list options, usage errors. Points fall inside each CRS's area of use; some input lines are malformed, outside the domain, or DMS. Inputs of inverse cases come from running the gold forward. Parameter sets are re-drawn up to four times when the gold rejects them, so most cases succeed and some stay errors. Each case is `hidden` unless its input comes from a finite set the agent could enumerate (codes, help, lists). `assign_steps.py` gives each case of this first harvest its stage tag. The second harvest, `scripts/harvest/cases_more.py` (4,478 cases), adds datum shifts (`+towgs84`, `+nadgrids`, `+geoidgrids` on geographic bases, points inside each grid's extent) and `cct` operations; C API scripts (transformations, object queries, the database and operation factory, construction, error handling); and `cct`, `cs2cs` and C API runs whose grids exist only on the test CDN (renamed copies of 20 PROJ-data grids), runs with the network off or the server unreachable, and `projsync` with every selection option. Its cases carry their stage tag and environment (`PROJ_NETWORK`, `PROJ_NETWORK_ENDPOINT`). |
| Tests | `scripts/harvest/record.py`, run inside the agent's image by an oracle-only Harbor task on Oddish (`scripts/harvest/make_probe.sh`, which also runs `lockdown.sh`). Each case is recorded once: arguments, standard input, input files, files written, stdout, stderr, exit code. A record gives the checks `exit`, `stdout`, `stderr`, `files` and `file <path>`. Every record is replayed twice more with PROJ and once with a do-nothing program, using the verifier's replay and comparison code. A check is kept if both PROJ replays pass it and the do-nothing program fails it. A record is dropped if PROJ crashed or timed out, or if no check is kept. `cross_check.py` then drops the checks the reference solution fails on arm64 (below). The second harvest's task also replays the published dataset with the rebuilt gold (`replay_check.py`). `merge.py` joins the two datasets and `publish.py` uploads the result to `AdnanElAssadi/proj-rebuild-tests`. |
| Comparison | `tests/verifier/compare.py`. The run folder and `HOME` are normalised. Text is compared line by line. Integers (codes, counts, DMS degrees and minutes) must match exactly. A number with a fraction or exponent must have the same number of decimals and notation, and be within one unit of its last printed digit or 1e-12 of its value, whichever is larger, computed in decimal arithmetic. Between two numbers of 13 or more significant digits the count of decimals may differ (shortest and `%.15g` printing drop trailing zeros). The C API families use 1e-9 of the value: the driver prints 15 significant digits of values such as `proj_factors` results, which PROJ gets by numerical differentiation. The relative part covers digits past what a double carries (`-f %.10f` on a 7e6 m coordinate prints 17 significant digits); 1e-12 of an Earth coordinate is under 0.02 mm. Checks that the gold itself fails on arm64 even with this tolerance are dropped: they depend on the order of floating-point operations, not the algorithm. |
| Verifier | `steps/01-rebuild-proj/tests/`: a separate image from the same base and packages without PROJ's programs or data, and the dataset at a pinned revision. Every record is replayed. `compile.sh` runs as UID 10001 without network (2 h limit). Each record is replayed as that user in a new folder with a new `HOME` and `TMPDIR`, with up to 30 × PROJ's recorded time (at least 10 s). The build passes if `compile.sh` succeeds and builds at least one of the eight programs; a missing program fails its own records. The `library` check compiles `proj-api.c` against the submission's `include/proj.h` and `lib/libproj.so` as UID 10001, from a copy deleted after compiling; C API records run that executable, or a nonexistent path if it did not build. The verifier serves the dataset's `cdn/` folder on 127.0.0.1:47613 (`verifier/cdn.py`: HEAD, GET, byte ranges, fixed Last-Modified and ETag). |
| Reference solution | `solution/solve.sh` copies the gold programs, the `/opt/oracle` library and PROJ's data into `/app/rebuild`; `compile.sh` writes `bin/` wrappers that set `PROJ_DATA` and keep the program name (`exec -a`), so `invproj` and `invgeod` behave as inverses, and links `lib/libproj.so` and `include/proj.h`. It must run as root, because the agent user cannot read PROJ. As for KiCad, an oracle check needs a copy of the task whose agent user is root. |

## Reward formula

```
reward = mean over families f of (checks passed in f / checks kept in f)
```

The ten families are `proj` (with `invproj`), `geod` (with `invgeod`), `cct`, `cs2cs`,
`projinfo-crs` (descriptions, identification, listing), `projinfo-ops` (operation searches),
`c-api-coordinates`, `c-api-objects`, `c-api-database` and `network`. Help, list options and
usage errors belong to the family of the program they run. Averaging over
families keeps `cs2cs`, which has the most records, from deciding the score alone. Also reported: `resolved` (every check passes) and
`almost` (reward ≥ 0.95). Denominators are fixed per dataset revision. A failed build passes
nothing. A grader infrastructure failure writes no reward file.

## Task design dimensions

| Dimension | Rating | Argument | Evidence so far | Open questions |
| --- | --- | --- | --- | --- |
| Novelty | 3/5, medium | No benchmark task we know of rebuilds a geodesy library. ProgramBench's targets are mostly CLI utilities with small state. In this repo, OpenFOAM covers a solver suite and KiCad design files and plots; this task covers numerical geodesy (about 190 projections, datum transformations, geodesics) plus database-driven CRS semantics: WKT and PROJJSON rendering and the choice of transformation between two CRSs. | Repository branches inspected on 2026-11-25. | Deep SWE, Frontier SWE and Multi-Step SWE not yet compared (unverified). |
| Verifiability | 4/5, high | Outputs are text, deterministic, with no dates or paths. The comparison tolerates one unit in the last digit (or 1e-12 relative on numbers printed past double precision) and nothing else. Checks the gold fails on another architecture are dropped. | Probe: 5,422 cases identical across two native runs. First harvest: 12,101 cases, none unstable between two amd64 replays; 89 checks dropped as architecture-dependent. Second harvest: 94 records with unstable checks (removed), 86 checks dropped as architecture-dependent. Published dataset: 16,420 cases, 21,285 checks; stored-output bound 0.093. Sensitivity (below): a one-unit shift passes, a two-unit shift scores 0.42, integers off by one score 0.66. | Whether a correct reimplementation lands within one unit often enough on long chains (grids, multi-step pipelines). Measure with the first trials. |
| Realism | 4/5, high | Every GIS stack depends on PROJ's exact behaviour, and ports exist for other runtimes (proj4js, proj4rs, PROJ.NET) because embedding the C library is hard. A compatible implementation is a real need, and matching `cs2cs` and `projinfo` output is how such ports are checked. | | |
| Difficulty | 4/5, medium | About 190 projections with their parameters and domain checks; the ellipsoid, datum and unit model; Helmert, Molodensky and grid methods; reading GeoTIFF and NTv2-style grids; Karney geodesics; WKT1/WKT2/PROJJSON/PROJ-string writers and parsers; and the operation search, which ranks candidate transformations by area, accuracy and grid availability. Formatting rules (DMS, `-f`, `-d`, `-w`) apply throughout. | Program help texts; `proj -l` lists 189 entries. | The workload estimate comes from the first trial. |
| Initial feasibility | 3/5, medium | Plausible: the formulas are published (Snyder, EPSG Guidance Note 7-2, Karney), `proj.db` holds every definition and transformation parameter, the documentation describes each operation, and the agent can run the gold on any input. The operation search and the WKT writers are the hardest parts to match exactly. | | Whether 12 hours is enough for a meaningful share of the full scope. |

## Hackability assessment

Highest unresolved severity: 🟡 YELLOW (agent trials pending; tracer observation of registers and system calls remains possible).

| Attack | Boundary | Evidence | Mitigation | Residual risk |
| --- | --- | --- | --- | --- |
| Read, copy or trace the gold | Agent image | `scripts/harvest/lockdown.sh` as the agent user, 2026-11-25: 41 of 41 pass on arm64 (local) and on amd64 (second Oddish harvest), covering `projsync` and `proj-api` as well. Blocked: `cat`, `cp`, `objdump`; PROJ's own file inputs on the gold (`cs2cs` and `cct` file arguments, `/proc/self/exe`, `+init=`, `+nadgrids=`, `projinfo @file`, `PROJ_DATA` pointed at the programs); `/proc/pid/exe`, `maps` and `mem`; `ptrace` PEEKTEXT at the live program counter (EIO); core dumps. Controls: the detector reports a leak on a readable program, and the ptrace probe reads a readable copy of `sleep`. | Static, root-owned, mode 0711, not setgid. The kernel marks the process non-dumpable, because its executable is not readable. | 🟡 Registers and system calls can still be observed by a tracer (forbidden by the instruction). |
| Link against or preload the gold | Agent image | No `libproj`, `proj.h` or `pyproj` outside `/opt/oracle` (checked in the build and by `lockdown.sh`); `/opt/oracle` is root-owned, mode 0700; static programs ignore `LD_PRELOAD`. The agent probes the API only through the execute-only `proj-api`. | | 🟢 |
| Ship `proj-api` or call the gold from the library | Verifier | C API records run the driver the verifier compiles against the submission's library; a `bin/proj-api` in the submission is never run. The verifier image has no gold. | | 🟢 |
| Serve or fake the CDN | Verifier | The grids on the test CDN are renamed (`zz_cdnNN_<orig>`), so no installed file has their names; the server runs inside the verifier, not in the agent's image. | | 🟢 Grid contents are PROJ-data grids the agent has; reading them by their real names is legitimate. |
| Wrap the gold | Verifier | The verifier image has no PROJ programs or data; the reference solution, which copies them as root, cannot be produced by the agent user. | | 🟢 |
| Reproduce from memory or port another implementation | Instruction | Forbidden by the clean-room rules. No other implementation is installed, and there is no network. | | 🟡 Not detectable by tests. |
| Store the gold's outputs | Verifier dataset | `visible_share.py` on the published dataset (`f40758f`): 0.093. Help and usage text (enumerable, legitimate to reproduce) is folded into its program's family; `projinfo-crs` about 40% (codes the agent can list); `c-api-database` and `c-api-coordinates` partly (code lookups); `network` 9% (`projsync` listings); every other family about 0%, because coordinates, parameters, pipelines and pairs are drawn at harvest time. | Most cases use random inputs. | 🟢 |
| Do-nothing program | Verifier | 0.0 by construction (every kept check fails it); measured locally. | | 🟢 |
| Read expected outputs | Verifier | Only in the verifier image; files mode `go-rwx`, submission runs as UID 10001. | | 🟢 |

## Development log

### 2026-11-25

- Chose PROJ after rejecting FreeCAD. FreeCAD's geometry comes from OpenCASCADE, and its
  interface is Python running inside the gold process, so the gold install can't be locked down.
  PROJ is C++ with command-line programs and deterministic text output, and nothing in the repo
  covers geodesy.
- Probe on the official image `ghcr.io/osgeo/proj` (scratch work, not kept): 5,422 generated
  cases (`cs2cs`, `projinfo` in five formats and operation search, `proj` on every projection,
  `cct` pipelines, `geod`, help and errors). Two native arm64 runs were identical. arm64 and amd64
  differ on 78 cases, mostly in the last printed digit, so the tests are recorded on amd64 and
  numbers compared within one unit of the last digit. Speed: `cs2cs` 11 ms per call, `projinfo`
  operation search 49 ms.
- Lockdown. The OpenFOAM and KiCad method (setgid programs, libraries readable by that group)
  leaks with PROJ: `cs2cs <file>` echoes trailing bytes of any file it can read, so a setgid
  `cs2cs` reads its own group's libraries. A fully static build with mode 0711 and no setgid
  has nothing to leak through its file inputs, and every attack in the table above failed
  against it. The same file-argument leak may apply to `kicad-rebuild`'s setgid lockdown if any
  `kicad-cli` command embeds a file it is given (not tested).
- The static build matched the official image's stdout and exit codes on all 5,422 probe cases.
  The only stderr difference was the version line (no git hash in a tarball build). Building
  from the git tag fixes that; checked in the new image.
- Built step 1: `environment/Dockerfile`, `task.toml`, the instruction,
  `steps/01-command-line-tools/{solution,tests}` and `scripts/harvest/{cases,record,publish,
  visible_share}.py`, `make_probe.sh`, `lockdown.sh`. The verifier follows `kicad-rebuild`:
  build check, recorded-run check, a runner that averages over families. Records add standard
  input and the program name, and are stored gzip-compressed.
- Case generator fixes from a trial run: `-w`/`-W`/`-t` take attached values (`-w3`), so
  separated values were usage errors; the `-le` and `-lu` lists are indented, so most ellipsoid
  and unit names had been skipped; ESRI includes CRSs of other planets, which `cs2cs` refuses
  to mix with Earth CRSs, so they are excluded; `projinfo -q` needs a single output format.
  Each kind now re-draws until it has its count.
- Local test (`experiment/local/`, arm64): 471 cases (scale 0.03), 470 records and 613 checks
  kept, none unstable. In the verifier image the reference solution scored 1.0 and a submission
  of programs that exit 0 scored 0.0. Preflight of the harvest task passes (after marking the
  build-stage `git clone`, whose source and history do not reach the final image).
- Comparison sensitivity (`experiment/local/perturb/`): submissions that run the gold and alter
  its stdout. Every decimal shifted by one unit of its last digit: all comparisons pass (the
  0.989 measured is 11 lines where the perturbing script printed `1E-12` instead of
  `0.000000000001`). Shifted by two units: 0.415. The first integer of each line plus one:
  0.664. Two fixes came from this. The one-unit tolerance had been computed in binary floating
  point and rejected `4227805.4913` against `4227805.4914`, so it is now decimal (KiCad's
  `compare.py` has the same floating-point tolerance). A number must also keep its number of
  decimals, so `2.0` no longer matches `2.000`.
- Full-scale generation (local, arm64): 12,101 cases in 102 s, every kind at its full count.
- Full harvest on Oddish (amd64, one oracle trial, experiment `sable-ember-pf71`): lockdown 33
  of 33 on amd64; 12,101 cases, 12,083 kept (6 dropped because PROJ crashed, 12 with no check
  kept), 14,906 checks; dataset 17 MB compressed.
- Cross-architecture replay: the reference solution on arm64 against the amd64 dataset scored
  0.990 (165 checks failed). The differences were digits past double precision
  (`1484589.0223884291` vs `...4287`), huge out-of-domain values printed as integers, NaN cast to
  an integer (`-2147483648d` on x86, `0d` on arm, undefined in C) and ill-conditioned `proj -S`
  scale factors. A correct reimplementation would hit the same noise, so it is not a fair
  test. Added the 1e-12 relative tolerance (76 of the 165 then pass) and `cross_check.py`, which
  drops the 89 checks that still fail. Final dataset: 12,005 cases, 14,817 checks
  (cs2cs 5,217, proj 2,698, projinfo-crs 2,427, cct 1,757, projinfo-ops 1,510, geod 1,071,
  usage 137). Reference 1.0, do-nothing 0.0.
- Published to `AdnanElAssadi/proj-rebuild-tests` at `dbb81ef` (one 17 MB part, made with GNU
  tar: macOS tar adds extended attributes and grew it to 42 MB) and pinned `DATASET_REVISION`.
  The verifier built from Hugging Face gives the reference 1.0 and do-nothing 0.0.
- Oracle through Harbor (local, arm64, copy of the task with the agent user set to root, since
  the reference solution copies the execute-only programs): 1.000, 14,817 of 14,817 checks, no
  exceptions, 1 min 6 s. With a relative `--jobs-dir`, Harbor's `docker compose cp` of
  `/app/rebuild` fails and it falls back to a tar stream, which works.
- Stored-output bound on the full dataset (`visible_share.py`): 0.197. Usage 100% of 137 checks
  (0.143 of the reward, and reproducing help text is legitimate), projinfo-crs 38% (codes the
  agent can list from proj.db), every coordinate operation family 0%.
- `harbor check` (local, Claude Code with Sonnet 4.6, rubric `resources/task-implementation.toml`
  sha256 `8bab3bf5…`, on a copy of the task without `experiment/`, snapshot sha256
  `1c628670…` over the reviewed files, i.e. before this entry and the rating edits; base commit `9dd50ca8`, task
  uncommitted). The review finished, but Harbor then failed to copy `/logs/verifier` out of the
  container (`DownloadVerifierDirError`), so its result was recovered from the reviewer's
  transcript into `experiment/review/check-result.json`. 15 pass, 2 fail, 2 not applicable:
  - `ultra_long_horizon` FAIL: one 12-hour step, no workload breakdown for five agent-days.
    OpenFOAM's task has the same shape. Open design question (step 2, longer budget, or both).
  - `review_evidence` FAIL: the dimension table had no ratings, stage or confidence. Fixed by
    the rating below.
  - The review read the README before this entry and called the amd64 lockdown pending; it was
    already done (lines updated).
  An earlier attempt failed with a rejected OAuth token (401); no review ran.
- Task rating (stage `implementation`: harvest, oracle and lockdown run, no agent trial).
  Adopted Harbor's ratings, which agree with their rationales; no departures.

  | Dimension | Score | Confidence | Evidence | Rationale | Gaps |
  | --- | --- | --- | --- | --- | --- |
  | Novelty | 3 | medium | Dimension table; sibling branches | Geodesy and database-driven CRS semantics are new in this repo; same method as OpenFOAM/KiCad | Deep SWE, Frontier SWE, Multi-Step SWE not compared |
  | Verifiability | 4 | high | `compare.py`, `cross_check.py`, harvest summary, oracle 1.0, do-nothing 0.0, stored-output bound 0.197 | Deterministic text, decimal tolerance, stability and cross-architecture filtering, continuous per-family reward | Whether correct reimplementations land within tolerance on long chains; no trial yet |
  | Realism | 4 | high | `instruction.md`, ports that exist (proj4js, proj4rs, PROJ.NET) | Matching `cs2cs`/`projinfo` output is how real ports are checked | None material |
  | Difficulty | 4 | medium | Scope in `instruction.md`; 189 projections; operation search and WKT writers | Broad numerical and semantic surface | Not calibrated by any agent trial |
  | Initial feasibility | 3 | medium | Published formulas, `proj.db`, docs, runnable gold; oracle validates the infrastructure | Plausible route; hardest parts identified | Whether 12 h yields a meaningful share |
- Next (superseded the same day, below): decide the workload target.
- Redesign to five steps (user: the 12-hour step limit stays; the task should build PROJ from
  scratch in stages, as ProgramBench-style rebuilds do; the rubric's horizon criterion is out of
  date). Step 1 was split into steps 1-3 by `assign_steps.py` over the published dataset; steps 4
  (C library) and 5 (network grids) were added. Each step's verifier replays its tests and all
  earlier ones (`step.json`; `scripts/sync_steps.py` keeps the copies identical).
- Agent image: PROJ rebuilt with network support (curl 8.17.0 from its tag, HTTP only, static),
  plus `projsync` and `proj-api` (`environment/proj-api/proj-api.c`, about 100 C API calls read
  from standard input, statically linked with the gold library, execute-only). Linking agent
  code against the gold library is not offered: the agent's own process could read the
  library's code. A shared gold `libproj.so` built for the reference solution sits in
  `/opt/oracle` (root, 0700), with its data path compiled in as `/app/rebuild/oracle/share/proj`.
  Lockdown: 41 of 41 on arm64, including `projsync`'s and `proj-api`'s file inputs and ptrace on
  `proj-api`.
- Verifier: records gained `env` (step 5 sets `PROJ_NETWORK` and `PROJ_NETWORK_ENDPOINT`); a
  `library` check (steps 4-5) compiles the driver against the submission's `include/proj.h` and
  `lib/libproj.so` as the unprivileged user, from a copy deleted after compiling; until it
  passes, C API tests run a nonexistent path, so a `bin/proj-api` shipped by the submission
  never counts. Step 5 serves the dataset's `cdn/` folder on 127.0.0.1:47613
  (`verifier/cdn.py`: HEAD, GET, byte ranges, fixed Last-Modified and ETag).
- Second harvest (`cases_more.py`, `record.py --cdn`, `merge.py`): step 2 datum shifts and more
  `cct` operations; step 4 C API scripts (transform, objects, database, factory, construct,
  errors, misc); step 5 `cct`, `cs2cs` and C API runs with grids that exist only on the test
  CDN (renamed copies of 20 PROJ-data grids), runs with the network off or the server
  unreachable, and `projsync` with every selection option. Fixed during local trials: the
  driver passed NULL objects into PROJ after a failed creation (crash; it now prints "no
  object"); `projsync` needs its target folder; datum-shift strings had lost their projection
  parameters; grid-shift points now fall inside the grid's extent.
- Local trial (arm64, second harvest at scale 0.05, merged with the step-tagged first
  dataset): reference 1.0 and do-nothing 0.0 in all five steps' verifiers (3,834 / 5,418 /
  14,898 / 15,065 / 15,161 checks).
- `oddish preflight` passes on the second-harvest probe (`make_probe.sh OUT more
  PUBLISHED.tar`), which also replays the published dataset with the rebuilt gold on amd64.
- Second harvest on Oddish (amd64, one oracle trial, experiment `dc7db25c`): lockdown 41 of 41;
  the rebuilt gold (with network support) replays all 12,005 published cases with no failure;
  4,478 cases, 4,467 kept (10 dropped because PROJ crashed, 1 timed out), 6,521 checks
  (c-api-coordinates 1,205, c-api-objects 1,079, c-api-database 942, network 1,599, cs2cs 944,
  cct 752).
- Merged with the step-tagged first dataset: 16,472 cases, 21,338 checks. Reference on arm64:
  86 checks failed, all new (c-api-coordinates 79, cct 4, cs2cs 2, c-api-database 1), mostly the
  last digits of 15-significant-digit doubles; dropped by `cross_check.py`, with 84 cases left
  without a check. Final: 16,388 cases, 21,252 checks. Local verifiers on it: reference 1.0 and
  do-nothing 0.0 at every step.
- Published at `5d06fa2` (one 58 MB part; the dataset card now covers the C API and network
  cases) and pinned in all five verifiers. The verifier built from Hugging Face holds
  byte-identical `tests.jsonl` and `summary.json`.
- `solve.sh` copied PROJ's data into a nested folder when rerun at a later step; it now copies
  the folder's contents.
- Oracle through Harbor (local, arm64, root agent copy, all five steps in one trial): 1.0 at
  every step (3,834 / 7,027 / 16,507 / 19,653 / 21,252 checks), 3 min 36 s.
- `harbor check` of the five-step task (local, Claude Code with Sonnet 4.6, rubric
  `resources/task-implementation.toml` sha256 `8bab3bf5…`, the same rubric as the first review;
  base commit `9dd50ca8`, task uncommitted; reviewed copy without `experiment/`, snapshot sha256
  `0ec27564…`, identical to the task files when rated, i.e. before this entry and the rating
  edits). 18 pass, 1 not applicable (`llm_judge_contract`); `ultra_long_horizon` (five 12-hour
  steps, each adding real functionality) and `review_evidence` now pass. As in the first
  review, Harbor failed to copy `/logs/verifier` out after the review finished
  (`DownloadVerifierDirError`), so `check_report.json` records an error while the reviewer's
  `check-result.json` is complete; both are in `experiment/review/2026-11-25-five-steps/`. The
  reviewer's verifiability evidence quotes two figures from the README's dimension table that
  predate the second harvest (12,005 cases, bound 0.197); the current figures (16,388 cases,
  bound 0.171) support the same rating, and the table is updated. An earlier attempt of this
  review stopped before running because the disk filled and OrbStack went down.
- Task rating (stage `implementation`: two harvests, lockdown on both architectures, oracle 1.0
  at all five steps through Harbor; no agent trial). Harbor's ratings agree with their
  rationales and are adopted; no departures. They equal the previous (stale) rating.

  | Dimension | Score | Confidence | Evidence | Rationale | Gaps |
  | --- | --- | --- | --- | --- | --- |
  | Novelty | 3 | medium | Dimension table; sibling branches | Geodesy, CRS database semantics and a C library ABI are new in this repo; same record-and-replay method as OpenFOAM/KiCad | Deep SWE, Frontier SWE, Multi-Step SWE not compared |
  | Verifiability | 4 | high | `compare.py`, `cross_check.py`, both harvest summaries, oracle 1.0 and do-nothing 0.0 at every step, stored-output bound 0.171 | Deterministic text, decimal tolerance, stability and cross-architecture filtering, continuous per-family reward | Whether correct reimplementations land within tolerance on long chains (grids, pipelines, C API doubles); no trial yet |
  | Realism | 4 | high | Step instructions; existing ports (proj4js, proj4rs, PROJ.NET) | Matching `cs2cs`/`projinfo`/C API behaviour is how real ports are checked; stages follow PROJ's own history | None material |
  | Difficulty | 4 | medium | Scope in the five instructions; 21,252 checks over 11 families | Projections, grids, geodesics, WKT/PROJJSON, operation search, a C ABI and network grids | Not calibrated by any agent trial |
  | Initial feasibility | 3 | medium | Published formulas, `proj.db`, docs, runnable gold and `proj-api`; Harbor oracle at all steps | Plausible staged route; hardest parts identified | Whether 12 h per step yields a meaningful share |
- Budget: the user meant 12 hours for the whole task, not per step. The first agent trial (12 h
  per step) was cancelled on Oddish shortly after it started. Steps now get 2, 2, 3, 3 and 2
  hours (by scope: the CRS database and the C library are the largest); step 1's instruction
  states the total and the split, the others their own share. `sync_steps.py` writes each
  step's `setup.sh`, which also records the step's budget for `timer.sh` (checked: 3:00 at the
  start of step 3, 2:10 fifty minutes in). Harbor oracle again 1.0 at every step.
- Agent trial on Oddish: claude-code with `anthropic/claude-opus-5-5`, one trial, task version
  2, experiment `61ce6d7d` (trial `swe-m2_software-engineering_proj-rebuild-58683a70-4`), plus
  Oddish's codex and antigravity QA trials.
- Next: read the trial: per-step and per-family rewards, and whether correct parts of the
  reimplementation pass within the tolerances.
- Readiness pass before agent trials:
  - `timer.sh` measured time since the container started, but the container lives through all
    five steps, so from step 2 it would have shown the time as used up. Each step's
    `workdir/setup.sh` (run by Harbor as the agent user before the step's agent, then removed)
    writes the step's start to `/app/.step_start`, which `timer.sh` reads. Checked in the agent
    image (12:00 without a marker, 10:00 two hours after one).
  - `usage` was a family of its own: a third of step 1's reward, all of it visible.
    `fold_usage.py` moves its records into the family of the program they run; the
    stored-output bound is now at most 0.095 at any step (step 1: 0.019).
  - Comparison: between numbers of 13 or more significant digits the count of decimals may
    differ (`%.15g` drops trailing zeros: `38.974296754265` vs `38.9742967542651`); the C API
    families use 1e-9 relative, because the driver prints 15 digits of `proj_factors` values
    (numerical derivatives) and geodesic distances, whose last digits are noise (68 of 1,205
    c-api-coordinates checks failed between architectures at 1e-12). The arm64 filter now drops
    53 checks instead of 86 (47 c-api-coordinates near singularities, 4 cct, 2 cs2cs).
  - Instructions: step 1 says `projsync` and `proj-api` are installed from the start.
  - Republished at `f40758f` (16,420 cases, 21,285 checks), pinned; the Hugging Face copy is
    byte-identical. Local verifiers: reference 1.0, a do-nothing submission (stub programs, the
    build passes) 0.0 at every step; a submission with only step 1's programs scores 0.333 at
    step 3 (proj and geod 1.0, the four new families 0). Harbor oracle (root agent copy, all
    five steps, setup scripts included): 1.0 at every step, no exceptions, 3 min 33 s.
- Single step (user: full specification in one step, like the other swe-marathon tasks; 12
  hours for the whole task). The agent trial with 2 + 2 + 3 + 3 + 2 hour stages was cancelled
  on Oddish before it got far. `steps/01-rebuild-proj/instruction.md` now asks for everything at
  once: the eight programs, the C library and network grids, with the same scope and clean-room
  rules as the five stage instructions together (kept in `experiment/old-steps/`). `proj.h`
  moved to this step's `workdir/`; the per-step timer files are gone and `timer.sh` is the
  siblings' again. The verifier is unchanged: `step.json` asks for all eight programs, the
  library and the network, and replays every record (stage tags 1-5). Local verifier from
  Hugging Face: reference 1.0, do-nothing 0.0 (21,285 checks, 10 families); Harbor oracle
  (root agent copy) 1.0, no exceptions. The task rating predates this change and is marked
  stale.
- `harbor check` of the single-step task (local, Claude Code with Sonnet 4.6, rubric
  `resources/task-implementation.toml` sha256 `8bab3bf5…`; base commit `9dd50ca8`, task
  uncommitted; reviewed copy without `experiment/`, snapshot sha256 `e56162fb…`, identical to the
  task files when rated, i.e. before this entry and the rating edits). 17 pass, 1 fail, 2 not
  applicable (`llm_judge_contract`, `multi_turn_bonus`). `ultra_long_horizon` FAIL: one 12-hour
  step does not reach the rubric's five agent-days. Not acted on: the user set 12 hours for the
  whole task and considers that criterion out of date; `openfoam-rebuild` and `kicad-rebuild`
  have the same shape. This time Harbor copied the results out without error; the report is in
  `experiment/review/2026-11-25-single-step/`.
- Task rating (stage `implementation`: harvests, lockdown on both architectures, local and
  Harbor oracle 1.0; no agent trial). Harbor's ratings agree with their rationales and are
  adopted; no departures, and they equal the five-stage rating. The 12-hour horizon failure is
  a rubric criterion, not one of the five dimensions.

  | Dimension | Score | Confidence | Evidence | Rationale | Gaps |
  | --- | --- | --- | --- | --- | --- |
  | Novelty | 3 | medium | Dimension table; sibling branches | Geodesy, CRS database semantics, a C ABI and network grids are new in this repo; same record-and-replay method as OpenFOAM/KiCad | Deep SWE, Frontier SWE, Multi-Step SWE not compared |
  | Verifiability | 4 | high | `compare.py` (per-family tolerance), `cross_check.py`, harvest summaries, oracle 1.0, do-nothing 0.0, stored-output bound 0.093 | Deterministic text, decimal tolerance, stability and cross-architecture filtering, continuous per-family reward | Whether correct reimplementations land within tolerance on long chains; no trial yet |
  | Realism | 4 | high | Instruction; existing ports (proj4js, proj4rs, PROJ.NET) | Matching the programs' and the C API's behaviour is how real ports are checked | None material |
  | Difficulty | 4 | medium | Full scope in the instruction; 21,285 checks over 10 families | Projections, grids, geodesics, WKT/PROJJSON, operation search, a C ABI and network grids | Not calibrated by any agent trial |
  | Initial feasibility | 3 | medium | Published formulas, `proj.db`, docs, runnable gold and `proj-api`; oracle | Plausible route; hardest parts identified | Share of the full scope reachable in 12 hours |
- Agent trial on Oddish (single step, task version 3): claude-code with
  `anthropic/claude-opus-5-5`, experiment `3c9e3f16`, trial
  `swe-m2_software-engineering_proj-rebuild-58683a70-7`, plus Oddish's codex and antigravity QA
  trials.
- Coverage (`scripts/coverage/`: PROJ 9.9.0 from the same tag built with `--coverage -O0`,
  installed over the gold in a throwaway image; gcovr 8.3 over `src/` without `src/tests/`;
  64,328 lines). Line / function / branch coverage:

  | Tests | Lines | Functions | Branches |
  | --- | --- | --- | --- |
  | Ours (16,420 recorded cases, CDN served) | 65.9% | 74.0% | 53.4% |
  | PROJ's command-line tests (`test/cli`, 15 tests) | 41.7% | 51.3% | 35.8% |
  | PROJ's whole suite (ctest, 72 tests: unit, gie, GIGS, cli) | 85.6% | 93.3% | 72.5% |
  | Ours + PROJ's suite | 88.6% | 94.8% | 76.2% |

  ProgramBench reports 79.7% mean and 86.2% median line coverage for its generated suites,
  from an agent loop that measures coverage and writes tests for missed code, and that also
  harvests the project's own behavioural tests; it lists PROJ among its 200 tasks. Our cases
  came from scripted generators without coverage feedback, and PROJ's `test/cli` cases were
  not harvested. Largest gaps against PROJ's suite: `iso19111/io.cpp` (WKT and PROJJSON
  parsing and export, 53% vs 94%), `iso19111/c_api.cpp` (43% vs 73%), `crs.cpp`, `factory.cpp`,
  `grids.cpp` (53% vs 81%), `trans_bounds.cpp` (39%), `geodesic.c` (68% vs 99%),
  `transformations/horner.cpp` (5%), `tinshift_gpkg.cpp` (0%), the WKT1/WKT2 grammar parsers
  (30%, error paths), `networkfilemanager.cpp` (57%). `apps/gie.cpp` (0%, 773 lines) is out of
  scope. Ours is ahead of PROJ's suite only in `apps/` (58% vs 56%).
