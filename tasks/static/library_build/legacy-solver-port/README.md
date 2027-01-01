# legacy-solver-port (MOPAC 23.2.5, PM7)

Family: scientific-computing. Proposed name: `abundant/swe-m2_scicomp_legacy-solver-port`.
Author: Jack (jkaisun1@gmail.com). Status (historical line from 2026-11-17; see the sections dated 2026-11-25 for the current state): idea-stage; pilots only, no harness task built. Full evidence: `PROPOSAL.md`, `DESIGN.md` (section 17 = pilots).

## Update 2026-12-29 (latest): first Fable result without the source (version 54)

Fable 5.2 (claude-code, reasoning effort max, Oddish trial 437 on Oddish version 53 = our version 54) finished on its own after 7.6 h for $914 and scored **0.067**: one of 15 areas complete, 830 of 1,678 hidden jobs and 22 of 31 examples passed. The six trials before it (386, 391, 396, 401, 406, 432) ended on provider errors and say nothing about difficulty.

| Area | Hidden jobs passed |
|---|---|
| 1 Small molecules | 75.5% |
| 2 Vibrational analysis | 54.4% |
| 3 Proteins | 0% |
| 4 Other input formats | 90.4% |
| 5 Solution single points | 0% |
| 6 Solution gradients | 0% |
| 7 d-orbital elements | 42.9% |
| 8 Configuration interaction | 61.0% |
| 9 Protein optimization (fixed cycles) | 0% |
| 10 Polymers, layers and crystals | 0% |
| 11 SCF recovery in AlX3 | **100% (complete)** |
| 12 Relaxed reaction paths | 38.8% |
| 13 Transition states | 33.9% |
| 14 Optimization in solution | 0% |
| 16 Excited-state optimization | 88.9% |

The agent ran nine background workers and matched the PM7 energy core to about 1e-6 kcal/mol on the examples. By its own final report, it could not rebuild the COSMO cavity closure from the examples, and it did not know the angular terms of the hydrogen-bond correction exactly (crambin off by 1.29 kcal/mol). Most other areas passed their examples but failed a part of the hidden jobs, so the examples alone did not pin down the behaviour of the original.

## Update 2026-12-27: version 54 (linearity test disclosed)

On Oddish version 52 (our version 53) the oracle scored 1.0 (trial 417, 1,678/1,678 hidden, 31/31 examples) and the nop 0 (trial 416). The automatic QA (trial 418) found that both THERMO and Z-matrix items were resolved and raised one new must_fix: `JOBS.md` said that a nearly linear molecule can count as linear in `FORCE` but did not give the test, so the frequency count of a slightly bent molecule could not be derived.

- **Linearity test (must_fix).** `JOBS.md` now gives the original's test: the molecule counts as linear (3N-5 frequencies) when its smallest principal moment of inertia about the centre of mass is below 3×10⁻⁴ amu·Å², otherwise 3N-6. Applied to the input geometry (or the saddle geometry for the saddle jobs), this test reproduces the frequency count of all 181 references that have frequencies. The one near-linear case lies far below the cutoff, and every bent molecule lies far above it.

No grading change.

## Update 2026-12-26: version 53 (findings of the hosted QA of version 52)

The automatic QA of Oddish version 51 (our version 52, trial 414) raised two must_fix and three should_fix items. The author chose to disclose both rules (2026-12-26).

- **THERMO temperature list (must_fix).** `JOBS.md` now gives the original's rules in full: 298 K first, then T1 to T2 in steps, the defaults of `THERMO` and `THERMO(T1)`, the step chosen from (T2 - T1) / 20 for `THERMO(T1,T2)`, T1 raised to 100, the step and T2 swapped when the step is larger, and a lone repeated 298 K dropped, with two worked examples that are not hidden inputs. An implementation written from the text matches the reference's `thermo_temperatures` on 4,000 random keyword forms and on every form in the hidden jobs.
- **Z-matrix angles outside 0 to 180 degrees (must_fix).** `JOBS.md` now says that the printed angle and dihedral come from the final geometry (angle in 0 to 180, dihedral in -180 to 180), with a worked example, and names the two values printed as stored: the angle of the third atom, unreduced, and a dihedral that the geometry does not determine, reduced by the stated rule.
- **THERMO mode order (should_fix).** For THERMO jobs the verifier now requires `frequencies` in ascending order, so the per-mode lists cannot be misaligned; plain FORCE spectra are still sorted before comparison. `JOBS.md` says so.
- **AM1 single points (should_fix).** Three AM1 `1SCF GRAD` jobs join area 1 (`dimethyl_sulfide_am1`, `methylammonium_am1`, `phosphoric_acid_am1`), made with `scripts/make_methods.py` from the original program and screened as before (three other seeds were rejected for rotation sensitivity). Area 1 has 147 hidden jobs, 1,678 in all (`BASE_COUNTS`, `release.json`, the entry-point check and `task.toml` updated).
- **Notes (should_fix).** The trial timing remark is gone from `solution/NOTES.md`.

The reference passes the three new jobs and all 40 THERMO jobs with the new verifier.

## Update 2026-12-24: version 52 (short brief)

Reviewer feedback: the brief was bulky (about 5,400 words). Version 52 follows the layout of the GoogleSQL static analyzer task: `instruction.md` (about 400 words) gives the story, the deliverable, the documents to read and the constraints, and the details move into the agent image unchanged.

- `environment/docs/INTERFACE.md` (copied to `/workspace/docs/`): how reference values are defined and compared, the `out.json` format, the time budget, the source-tree rules, and how AM1, PM3 and PM6 jobs relate to PM7. This is the old brief's general paragraphs word for word, except that "below" now reads "in `JOBS.md`".
- `environment/docs/JOBS.md`: the 14 job sections of the old brief, word for word.
- No job, reference, limit, time limit or grading rule changed. The language and process constraints (Python only, no native code, no other programs, `shared_memory`, read-only portable solver) stay in `instruction.md` word for word.
- `checks/` now expects `docs` in the agent image and a brief under 600 words that names both documents.

## Update 2026-12-21: version 51 (no MOPAC source)

Why: every change that only adds work failed against Fable 5.2. Version 47 added path-dependent jobs (0.87), version 49
added seven new features (0.933), and version 50 required pure Python with no compiler (trial 363: 0.867 after 3.2 h with
29 parallel subagents). All of them ported the Fortran routine by routine. The one job Fable keeps failing, benzene
FORCE, does not generalize. The cause is the order of the D6h operations used to fill symmetry-equivalent Hessian rows
(C6^n and S6^n permute the atoms of a planar molecule identically, and the finite-difference noise of this Hessian is as
large as the limit). With NOSYM, Fable matches the original to 0.005 cm-1. On 27 new high-symmetry FORCE jobs (C6F6,
C6Cl6, C5H5-, C7H7+, C3H3+, COT2-, SF6, CF4, borazine), Fable passed every job on which the original is stable. The lever
left is what makes line-by-line porting possible: the source.

Changes:
- `environment/mopac-src` moved to `mopac-src/` at the task root. It is dev only, for `scripts/linref/Dockerfile` and
  the `scripts/extract_*` generators, and is not packaged (`scripts/package_task.py` stages `environment/`).
- New `environment/params/`, the only material besides the examples. It holds the original's parameter tables as JSON
  (`pm7.json`, `pm6.json`, `am1.json`, `pm3.json`, `common.json`) and a short `README.md` that names the fields. They
  are written by `scripts/make_params.py` from the reference solver's data modules, so agent and oracle use the same
  numbers. Index tables and formulas are not shipped; since the local QA below, the named constants of the empirical
  terms are (values only), with `NOTICE` and `LICENSE` of MOPAC.
- `environment/Dockerfile` copies `params` and `examples` only. The pure-Python rule of version 50 stays.
- `instruction.md`: the source tree "was not kept"; the brief points to the tables and the examples, and no longer to
  routines.
- `task.toml`: description, difficulty and verification explanations updated.
- New check `test_agent_image_ships_tables_but_no_source`.

Grading is unchanged: the same jobs, references, limits, launcher and hook. The reference solver does not read
`params/`, so the version 50 oracle (Oddish trial 361: 1.0) still applies; the Oddish oracle on version 51 confirms it.
The agent image built locally contains no MOPAC file and no compiler (only NumPy's own f2py test sources end in `.f90`).
`pytest -q checks` passes (58) and ruff is clean.

Risks: Fable may recall MOPAC from training, since it has been open source since 2022. The score may also fall far
below 0.4, because some limits encode details the examples do not show (where the SCF stops, optimizer paths,
tessellation). In that case, calibrate by giving areas back: the source of one area's routines, more examples, or
limits at the original's own rotation spread. QA may also argue that exact agreement cannot be derived without the
source. The brief says plainly what is and is not available.

## Update 2026-12-20: version 50 (pure Python, no compiler)

Why: Fable 5.2 trial 354 on version 49 (0.933) did not port PM7 at all. Its trajectory shows that it wrote a Fortran 90
to C translator in under an hour (parser, code generator and a small Fortran I/O runtime in `/workspace/f2c`),
translated all 332 MOPAC source files (about 190k lines of C), and ships a `run.py` that compiles and runs the
translated program and parses its `.aux` and `.out` files. Every feature of the original therefore works without
effort, which is why versions 47 (path-dependent jobs) and 49 (features without examples) did not lower its score. It
spent the rest of its 7.5 h on MOZYME/COSMO speed. The brief allowed this: it said only that there was no MOPAC binary
and no Fortran compiler, and it offered GCC with OpenMP.

Change: the port must be pure Python with NumPy and SciPy.
- `environment/Dockerfile` and `tests/Dockerfile` no longer install `gcc libc6-dev libgomp1 make`; neither image has a
  C, Fortran or other compiler. The agent may still get one from the harness (the claude-code agent installs `npm`,
  which pulls in gcc), so the brief says that jobs run without a compiler even if one is present where the agent works.
- `tests/verify_core.py` starts `run.py` through `LAUNCHER`, which installs a Python audit hook before the solver runs:
  it refuses `subprocess`, `os.system`, `os.exec*`, `posix_spawn`, `os.spawn*`, `pty.spawn` and ctypes `dlopen` of a
  library, `dlsym` and foreign calls (NumPy and SciPy only open the interpreter itself through ctypes). Fork
  (`multiprocessing`) and threads stay allowed; the reference solver uses both. The existing staging rules (no ELF,
  archives, bytecode or zip files) are unchanged. `checks/test_verify_core.py` tests the launcher (7 cases).
- `instruction.md`: the environment paragraph now states the rule (Python, NumPy and SciPy only; no native code in
  any form; no other programs; threads and `multiprocessing` are fine; graded without a compiler).
- `task.toml`: difficulty and verification explanations updated. Jobs, references and limits are those of version 49.

Effect: Fable 354's solver scores 0 under the version 50 verifier (0/1,675 hidden, 0/31 examples: it cannot build).
A Fortran-to-Python translation runs Python loops where the original runs compiled loops, roughly 100 times slower,
which does not fit the protein jobs or the 34,000 s budget, so the kernels must be rewritten as array code. Residual
risk (not closed): a deliberately hidden binary (for example machine code written out at run time and loaded as an
extension module) is not blocked by the hook; the brief forbids it explicitly.

Local checks: the reference solver under the version 50 verifier (no compiler, launcher and hook) passes 31/31
examples and 1,674/1,675 hidden jobs in 8,423 s of job time (version 49: 8,545 s). The one failure,
`bR_1brr_noret_s02_eps`, was killed for memory: the local run caps the container at 7.5 GB (the Docker VM's size),
and this job peaks at 7.1 GB; rerun alone under the same cap it passes in 513 s. The task gives jobs 16 GB, and the
job passed on Oddish in version 49. `pytest -q checks` passes (57, of which 7 new), ruff is clean.

Oddish (version 48 = local v50): oracle trial 361 = 1.0 (1,675/1,675, 31/31), nop trial 360 = 0. Fable 5.2 trial 363
(max effort): reward 0.867 (13/15), 1,669/1,675 hidden and 31/31 examples, after only 3.17 h of agent time (the run was
cut off by an API connection error, not by the limit), $1,028. Its solver is 32.7k lines of plain Python with NumPy
and SciPy (no ctypes, subprocess or generated code); grading took 1.05 h, faster than the reference solver. It failed
benzene FORCE (zero-point energy and frequencies, as in earlier trials) and five protein COSMO jobs (crash). The
trajectory shows it saw that gcc was present, wrote the no-native-code rule into a shared brief and split the port
over 29 parallel subagents. Conclusion: forbidding compiled code does not make the task harder for Fable; like more
features (version 49), it only adds work, and Fable parallelizes work.

## Update 2026-12-19: version 49 (features of the original without examples)

Why: Fable 5.2 (trial 345 on version 47) scored 0.867 in 6.85 of 12 h, and its solver, run locally on all 1,106 hidden
jobs, is within 0.05 of every limit except benzene FORCE. It ports the original nearly bit for bit, so jobs whose result
depends on the path cannot separate it from the reference (any such job is also unstable for the original and fails our
screening). Version 49 instead adds features of the original that Fable's solver does not have, each a keyword on inputs
of an existing area, with no examples: the agent can only check them by reading the Fortran. All new jobs are built by
`scripts/make_features.py` (the original in `mopac-linref`; repeat and one-thread runs, and rotated copies where the
result does not depend on the orientation, must move by less than half of each limit) and the reference solver passes
every kept job on arm64 and under amd64 emulation (worst 0.35 of a limit, a THERMO job; CIS 0.24, DRC 0.11, IRC 0.013,
ESP and STATIC below 0.01).

| Area | Feature (Fortran) | New hidden jobs | Fable 345's solver |
|---|---|---|---|
| 2 vibrations | `FORCE THERMO(T1,T2,dT)`: transition dipoles, reduced masses, enthalpy, heat capacity, entropy, H_O_F(T) (force.F90, thermo.F90) | 40 | fails all 40 |
| 8 and 16 C.I. | `CIS`, `CISD`, `CISDT` on the C.I. jobs (meci.F90 limci, moldat.F90 MSDEL) | 15 and 58 | passes all (already ported) |
| 1 small molecules | `1SCF STATIC`: finite-field polarizability eigenvalues (static_polarizability.F90) | 66 | fails all 66 |
| 4 input formats | `BONDS MULLIK`: bond orders with valencies, Mulliken charges (bonds.F90, mullik.F90) | 138 | fails all 138 |
| 13 transition states | `IRC=1` / `IRC=-1` from the saddle: first 100 potentials and movements (drc.F90, prtdrc.F90, drcout.F90) | 108 | fails all 108 |
| 12 reaction paths | `PRECISE DRC` / `DRC=t` from rest at the last scan point (and that point moved 0.05 A): first 80 potentials, kinetic energies and movements | 113 | fails all 113 |
| 5 solution | `ESP` on closed-shell COSMO single points without d-orbital atoms: fitted charges (esp.F90) | 40 | fails all 40 |

Also dropped: 4 area-8 CIS radical jobs whose reference read a state without pure spin (the original's `???????`) as
multiplicity 0 (the generator now drops them, as `make_step8.py` does); 9 old area-16 jobs that broke the brief's promise on the final gradient norm (backup only). Not added:
FORCE with `EPS=` (Fable's solver already reproduces it), POLAR (about 2,000 lines of iterative TDHF; not built).
Counts: 1,675 hidden jobs (was 1,106) and 31 examples; `BASE_COUNTS`, `release.json`, the entry-point check and
`task.toml` are updated, and `solution/NOTES.md` has a section per feature. The new features block six areas (1, 2,
4, 5, 12, 13): if Fable ports none of them it scores at most 9/15 = 0.60, so a reward below 0.4 needs it to miss
features and fail at least four more areas.
Local checks (`lsp-verifier-v49`, 8 cores): the oracle passed 1,675/1,679 hidden and 31/31 examples; the 4 failures were
the dropped CIS radical jobs, so with them removed it passes every job of all 15 areas (summed job time 8,545 s against
the 34,000 s budget). nop: reward 0 on 1,675 hidden jobs. Fable 345's solver: fails all 66 STATIC and all 138 BONDS
jobs; passes all 73 kept CIS jobs.
Oddish (version 47 = local version 49): oracle trial 352 reward 1.0 (1,675/1,675 hidden, 31/31 examples), nop trial 351
reward 0. Fable 5.2 trial 354 (claude-code, max effort, no web tools): reward 0.933 (14/15 areas), agent 7.52 h, verifier
3.0 h, $193.31. It ported all seven new features (635/635 new-feature jobs pass) and failed only two area-9 jobs
(bR1ap9_a60_104_c4 and bR1at9_a9_53_c5: heat and geometry). Features without examples do not separate Fable: it reads
the Fortran and ports each feature exactly.

## Update 2026-12-19: version 48 (version 47 minus one platform-dependent job)

Version 47 was uploaded as Oddish version 46. Its oracle (trial 342) scored 0.93: 1,106/1,107 hidden, 31/31 examples,
14 of 15 areas; area 2 failed on fluorobenzene_pm6 (FORCE frequencies). Verifier time 18,510 s on 8 cores. The job passes
on arm64 at 0.02 of the limit for 1, 3 and 8 threads, and fails under amd64 emulation at 1.24 of the limit. The heat
agrees to 3e-11 on both, but eleven modes move by 0.02 to 0.25 cm-1, so the reference solution's result for this job
depends on the platform (Fable's solver in trial 345 passed it on the grading machine, so the original's result may
not). Version 48 drops it: area 2 has 74 hidden jobs, 1,106 in all (`BASE_COUNTS`,
`release.json`, the entry-point check and `task.toml` updated). All other 243 small-molecule AM1/PM3/PM6 jobs were rerun
under amd64 emulation (the three PM6 protein jobs were skipped). All pass, with the same margins as on arm64; the worst
is phosphine_cation_radical_force_pm6 at 0.696, and every other job is at 0.39 or less. 
Fable 5.2 trial 345 (claude-code, max effort, Oddish version 46 = local version 47): reward 0.867, 13 of 15 areas,
1,105/1,107 hidden and 31/31 examples; agent 6.85 h, verifier 50 min, cost $927.45. It ported the shared machinery
for all four methods from the start and passed all 247 AM1/PM3/PM6 jobs (fluorobenzene_pm6 included), so the new
Hamiltonians added no difficulty. Its two failures are PM7 jobs whose results depend on the path: benzene FORCE in
area 2 (zero-point energy and frequencies; 0.62 of the limit in trial 334) and saddle_pfclcl_0 in area 13 (geometry and
frequencies). Without the dropped job (version 48) the reward is the same.

## Update 2026-12-18: version 47 (AM1, PM3 and PM6 jobs in every area but area 9)

Version 47 = version 46 + 247 hidden jobs that name AM1, PM3 or PM6 instead of PM7, in every area except area 9 (the
fixed-cycle protein optimization: its emulation needs the PM7 feathering of MOZYME, and the reference is not a MOZYME
run). Why: Fable passed all 31 examples by 2.9 h of trial 334 and spent the remaining 8 h on generalizing and checking; its
solver has PM7 only (method keywords are ignored), and run locally on one new job of each of seven areas it fails all
seven (heat or gradient off by 10^2 to 10^5 times the limit, or FORCE refused).

Brief: one new paragraph before "Ship a self-contained source tree" (the sections are written for PM7; a job may name
AM1, PM3 or PM6 instead in every section except the fixed-cycle protein optimization; protein single points name only
PM7 or PM6; everything else, including limits and time limits, as the section says; the reference is the original's
result for the same input with that method).

References: `scripts/make_methods.py` (runs in `mopac-linref`) takes existing hidden inputs as seeds (8 per area and
method, heteroatom-rich first, random seed 47), replaces the method, pre-optimizes FORCE seeds with the new method, and
builds the reference from the original's AUX (always `AUX(PRECISION=9)` in the reference run), output, ARC and XYZ
profile; TS frequencies come from a separate PRECISE FORCE run at the saddle. Screening as before: a repeat run and a
one-thread run within half the limit, three rotated copies within the limit (not for COSMO kinds, format jobs, paths and
cells), no fallback converger except in area 11. Accepted 246 of 312 small-molecule seeds (most rejections: the rotated
copy's charges) and 3 PM6 protein jobs (crambin_1ejg_pm6 and bR_1brx_pm6 in area 3, bR_1brx_eps_pm6 in area 5).
Dropped after grading the reference solution: nitrogen_dioxide_cation_triplet_force_pm3 (frequencies 2.2 times the
limit; the original's own frequencies move by 4 to 21 cm-1 with a tighter SCF, so the reference is SCF noise) and
fixed_glycine_opt_pm3 (0.885 of the IP limit, too close). Per area (am1/pm3/pm6): 1: 2/7/5, 2: 8/7/8, 3: 0/0/2,
4: 8/7/8, 5: 8/8/9, 6: 8/8/8, 7: 3/5/5, 8: 6/1/3, 10: 8/8/8, 11: 3/0/1, 12: 7/8/8, 13: 3/7/6, 14: 8/7/8, 16: 8/7/8.

Reference solution: `pm7/method.py` and `pm7/method_data.py` (generated by `scripts/extract_method_data.py` from the
vendored parameter files) and method switches in the core-core term, feathering, corrections, overlaps (diat2 bond
types 3, 5, 6), the d-integral balance and the 3-D cell integrals; for UHF paths the density is carried from point to
point as ITER does (this also applies to PM7 and changes none of its results). Details: `solution/NOTES.md`, "Other
Hamiltonians". Locally all 246 small-molecule jobs pass in 1,331 s together (worst margins 0.70 phosphine cation FORCE
PM6, then below 0.3); the PM6 protein jobs 152 s (bR_1brx_pm6), 16 s (crambin) and 213 s (bR_1brx_eps_pm6).

Counts: `BASE_COUNTS` and `release.json` per area 78, 75, 14, 144, 86, 83, 98, 67, 10, 87, 73, 83, 60, 81, 68 hidden
(1,107; was 860), examples unchanged (31; no example uses another method), `task.toml` 1,107 hidden jobs and the new
Hamiltonians in the difficulty and solution explanations.

Local oracle with the real verifier (`lsp-verifier-local`, 8 CPUs, 7.5 GB): reward 1.0, 1,107/1,107 hidden and 31/31 examples, 15 of 15 areas; job time 6,967 s in all (version 45 on the grading machine: 14,535 s for 860 jobs, about twice the local time), longest job bR_1brr_noret_s02_eps 506 s.

Version 46 (below) was packaged but not uploaded.

## Update 2026-12-17: versions 44 and 45 (version 43 plus protein solvent single points in area 5)

Version 44 = version 43 + four protein COSMO single points in area 5 (`PM7 1SCF CHARGE=n EPS=...`, no GRAD), made by
`scripts/make_protein_cosmo.py` from the area-3 inputs: bR_1brx (3,351 atoms), bR_1c3w (4,542 atoms), bR_1brr_noret and
bR_1brr_noret_s02 (11,613 atoms). Reference: the original's MOZYME result with solvent (`linear_cosmo.F90`, `afmm_C.F90`).
Up to 8,000 atoms a rotated and translated copy must agree to 0.25 kcal/mol and 0.01 e (bR_1brx 0.028, bR_1c3w 0.003);
bR_1at9 was dropped (rotated copy 0.28 kcal/mol off). New reference kind `cosmoscale`: heat 0.5 kcal/mol, charges
0.02 e, area 1e-2 A^2, volume 5e-2 A^3, 1,800 s. `BASE_COUNTS` area 5 (57, 2) -> (61, 2), `release.json` area 5 hidden
61 with a new digest (the other 14 unchanged), `task.toml` 860 hidden jobs, and one new paragraph in the brief after the
solvent limits.

Why: Fable's trial-319 solver (13 of 15 areas on version 43) has only the molecular COSMO. Run locally on the four new
jobs, it exits 1 on all four before the SCF ("Solvent radius too large - reduce RSOLV" from its cavity routine).

What the original does at this size, found while porting it (`solution/NOTES.md`, "Protein single points in solution"):
the cavity is COSCANZ; GET_BVEC has no s-dz2 term on S (0.8 kcal/mol on bR_1at9 if kept); above 8,000 atoms distant
atom-segment pairs go through a p = 3 octree multipole expansion, whose truncation error is part of the reference
(about -10.5 kcal/mol on the trimer, -2.4 of it from the monopoles); above 6,000 segments A uses the same scheme
(0.1 to 0.2 kcal/mol on 3,300 to 4,500 atoms, 0.09 on the trimer, so the reference keeps the exact A there). The
reference solution: `pm7/scale_cosmo.py`, `pm7/afmm.py`, and a k-d tree neighbour search in `pm7/cosmo.py` for the
cavity (same numbers; bR_1brr 850 -> 64 s).

Reference solution locally (8 CPUs, 7.5 GB): bR_1brx 162 s (heat 0.030, charges 0.006), bR_1c3w 240 s (0.143,
0.007), bR_1brr_noret 762 and 825 s (0.025, 0.003), bR_1brr_noret_s02 796 and 800 s (0.026, 0.003); the full area 5
(61 + 2 jobs) 1,966 s; area-3 checks (crambin example, bR_1at9, bR_1brx) unchanged. An earlier build with a fixed
solvent tolerance ran the trimer jobs in 1,040 to 1,370 s and once stopped at the 1,300 s SCF budget (heat 7 kcal/mol
off); the solvent solve is now loose (1e-6) only while max|dP| > 1e-2.

Hidden cases: 860 (area 5: 57 -> 61); examples 31 (unchanged).

Version 44: nop 0 (trial 327), oracle 0.93 (trial 328: 14 of 15 areas; area 5 59/61). The two trimer solvent jobs ran
1,382 and 1,358 s and reached the reference's 1,300 s SCF budget before converging (heat off); on the grading machine the
solvent jobs ran 1.7 to 2.9 times slower than locally (bR_1c3w_eps 704 s against 240 s), while the gas-phase trimer jobs
of area 3 ran at about local speed (527 to 628 s). The time went into the A solves (about 45 conjugate-gradient steps per
SCF cycle, each an exact product over all segment pairs).

Version 45 = version 44 with the reference solution changed only (`pm7/scale_cosmo.py`): the A solves are preconditioned
by a single-precision Cholesky factor of the dense A in packed storage (0.6 GB for the trimer), which leaves 0 to 3 steps
per SCF cycle. Locally (8 CPUs, 7.5 GB): bR_1brx_eps 124 s (heat 0.011, charges 0.003), bR_1c3w_eps 160 s (0.157,
0.008), bR_1brr_noret_eps 400 s (0.051, 0.004), bR_1brr_noret_s02_eps 553 and 578 s (0.016, 0.003); the full area 5
1,270 s. Tests, brief and references are those of version 44.

Version 45 passed nop 0 (trial 331) / oracle 1.0 (trial 332: 860/860 hidden, 15 of 15 areas). On the grading machine the
new jobs took bR_1brx_eps 236 s, bR_1c3w_eps 315 s, bR_1brr_noret_eps 1,049 s and bR_1brr_noret_s02_eps 924 s (of
1,800 s); the whole suite 14,535 s of the 34,000 s budget. Automatic QA trials 330 and 333 passed.

Fable 5.2 on version 45 (trial 334; claude-code, reasoning effort max, no web tools, the settings of trial 319): reward
1.0 (860/860 hidden, 15 of 15 areas), agent 11.0 h (it did not stop near 5 h as trial 319 did), verifier 1.2 h, cost
$1,225. Its solver is C kernels plus Python; it ports MOZYME (Lewis structure, sparse Hamiltonian, localized-orbital
SCF) and MOZYME's COSMO (linear_cosmo with the atom and A multipole expansions), checked against the executed original
on replicated crambin systems of up to 11,664 atoms. Its notes cite the brief's protein solvent paragraph for treating
protein EPS jobs as MOZYME + linear_cosmo runs. It is faster than the reference solution: the new jobs took 160 to
217 s on the trimer (reference 924 to 1,049 s) and the whole suite 4,232 s (reference 14,535 s). Both gaps of trial
319 (area 3 proteins, area 2 benzene frequencies) are closed. Conclusion: given about 11 h, Fable finishes the whole
task; adding harder cases of the same kind is unlikely to bring its reward below 0.4.

Version 46 = version 45 with the brief's protein solvent paragraph cut to one sentence (references, tests and reference
solution unchanged). The sentence keeps what is needed to grade fairly (the inputs carry no MOZYME keyword, so the brief
must say the reference is the MOZYME result with the solvent; `area` and `volume` are required; heat 0.5 kcal/mol and
charges 0.02 e; protein time and memory limits) and drops the system sizes, the absence of `GRAD` and the remark that
any SCF reaching the original's result is acceptable. At most this costs Fable area 5 (1.0 -> 0.93).

## Update 2026-12-14: version 43 (version 41 plus 11,600-atom proteins in area 3)

Versions 39 to 41 were uploaded to Oddish from another checkout (v40: SCF recovery, relaxed scans, transition states;
v41: pre-trial review fixes; 15 areas, `tests/release.json` with per-area counts and SHA-256 digests checked by
`tests/corpus.py`). This branch now carries their runtime files, read back with `oddish cat --version 41`.
Version 42 was uploaded from this branch before that and lacks the v40/v41 work; do not use it.
Version 43 = version 41 + the three area-3 cases below: `BASE_COUNTS` area 3 (9, 1) -> (12, 1), `release.json`
area 3 hidden 12 with a new digest (the other 14 digests are unchanged), `task.toml` 856 hidden jobs,
and the brief's area-3 scope. `scripts/package_task.py` now stages the files and areas of `release.json`
and reproduces the uploaded bundle byte for byte.

Why the new cases: version 39 (instruction wording only: the ten equally important areas) was scored 1.0 by the Fable 5.2 trial 280 (5.17 h agent
time). Its solver was pulled and probed with new hidden-style candidates made from what the trajectory showed it had and had not
ported (all made with the original and screened as usual: three rotated copies, a repeat run and a one-thread run):

* `scripts/make_fable_probe.py` (45 kept): linear and cumulene molecules in area 1, 27 high-symmetry FORCE jobs in area 2,
  Al and Si hydroxides, silanols and silyl ethers in area 7. Fable passed all 45. The reference solution failed 7
  (force_propyne frequencies, force_trichlorobenzene_135 ZPE, and the five Si-O-H cases, which need a Si-O-H correction that the
  reference does not have), so none of them are added.
* `PROBE_NVAR=1 scripts/make_zmat_probe.py` (9 Z-matrix optimizations with one or two flagged variables): Fable and the
  reference passed all 9; not added.
* Earlier in the same probe: 87 C.I. edge candidates (Fable passed all) and strained proteins at sigma 0.08 (Fable passed; the
  reference failed the heat; sigma 0.10 gives no aux from the original).

Nothing a straight port of the Fortran gives was found that Fable missed. Its protein SCF (`bigscf.py`) is dense: it keeps
several n x n arrays (n = number of atomic orbitals). Area 3 therefore gains proteins too large for a dense SCF in 16 GB
(`scripts/make_protein_large.py`, input `Bacteriorhodopsin_1BRR.ent` from the MOPAC repository's `tests/` folder): the
trimer with the retinal HETATM records removed, hydrogens added by the original (`ADD-H`), 11,613 atoms, 28,594 atomic
orbitals, charge 0; one n x n double array is 6.5 GB. Three cases: unperturbed, and Gaussian noise of 0.02 and 0.04 A
(fixed seeds). Reference: the original's `PM7 1SCF MOZYME`; rotated and translated copies agree to 0.011 kcal/mol and 0.0014 e.
The original takes 537 s per job (8 threads).

The retinal is removed because the trimer with it (11,747 atoms, charge +2) has three protonated Schiff bases that are
almost degenerate: the reference solution converged 3.1 kcal/mol below the original's MOZYME result (charges off by 0.10 on
the retinal carbons and Lys216 NZ), and so did the Fable solver (2.8 kcal/mol), so the original's result there is a property of
its MOZYME path, not of PM7.

Fable's solver on these jobs: killed for memory after 4 s locally (8 GB VM); with n = 28,594 its resident arrays need about
20 GB, so it also fails at 16 GB on the platform. The reference solution (`pm7/scale.py`, sparse) passes all three locally
(v38 solver: 503, 358 and 359 s; v41 solver: 604, 363 and 363 s; 6.9 GB peak; unperturbed: heat -0.19 kcal/mol,
largest charge error 0.0025 e). The v41 oracle used 10,483 s of the 34,000 s suite budget. The brief's area-3
scope now says "of about 640 atoms, of about 3,300 to 4,500 atoms and of about 11,600 atoms".

Hidden cases: 856 (area 3: 9 -> 12); examples 31 (unchanged from version 41).

Version 43 passed nop 0 (0/856, 0/31 examples) / oracle 1.0 (856/856, 31/31) (trials 312 and 313).

Fable 5.2 trial 319 on version 43 (claude-code, reasoning effort max, no web tools): agent 4.93 h, verifier 2.34 h,
$380.08, reward 0.87 (13 of 15 areas; hidden 850/856, examples 31/31). Area 3 fails (7/12): bR_1brr_noret exits 1 after
1763 s, bR_1brr_noret_s02 and _s04 time out at 1800 s, and two older 3,300 to 4,500-atom cases (bR_1at9, bR_1c3w) exit 1.
Area 2 fails one case (benzene: zero-point energy and frequencies). All five areas added in versions 40 and 41 pass.
(Fable trials 280 on version 39 and 307 on version 41 scored 1.0.)

Diagnosis (the trial's solver rerun locally): unlike trial 280 (dense SCF), this solver has a divide-and-conquer SCF
(`pm7/protein.py`: exact diagonalisation up to 3,000 orbitals, then cores of <= 56 atoms with a 6 A and then 9.9 A
buffer, one Fermi level, optimal damping then Anderson mixing; its notes report a synthetic 11,664-atom test at 275 s /
4.6 GB). On the real structures its first 6 A stage diverges (energies of 1e5 to 1e7 kcal/mol, HOMO-LUMO gap near 0 in
the first iterations), never settles in 80 iterations, and the job raises "SCF did not converge" after two attempts:
reproduced for bR_1at9 (3,667 atoms, 9,106 orbitals, just above its 9,000-orbital exact fallback) and bR_1c3w (4,542
atoms). The 1BRR cases spend their time in the same retries. The other bacteriorhodopsins converged in this run. Its
only real protein reference was the 648-atom example, which uses the exact path. Benzene: one non-degenerate
frequency 938.02 against 938.27 cm-1 (limit 0.2), zero-point energy 1.13e-3 off (limit 1e-3).

Probe of the trial-319 solver (free, local): it passes all 54 earlier probe candidates (`make_fable_probe.py` areas 1, 2,
7 and the nvar Z-matrix optimizations) and all 9 new planar-ring FORCE candidates (`make_fable_probe.py /out 2r`: D3h to
D8h rings and ring ions, kept 9 of 13 after screening); the trial-280 solver also passes the 9. The reference solution fails
force_borazine and force_boroxine (boron), so none are added. Outside the proteins no candidate family has failed a Fable
solver (206 candidates in all).

## Update 2026-12-11: version 38 (coverage gaps found by the v35 probe audits)

Versions 36 and 37 are probes of version 35. Their audits found two should-fix coverage gaps that also apply to version 35;
`scripts/make_noaux.py` (same checks as before: the original's run on the new input must reproduce the stored heat exactly
and print the same main output line for line) adds 9 hidden cases, all kept:

* No AUX-free ordinary or dummy-atom Z-matrix optimization (trial 255): zmat_methanol_noaux_opt,
  zmat_odd_ethanol_wide_noaux_opt, zmat_linear_chloroacetonitrile_noaux_opt and dummy_pyridine_noaux_opt (area 4).
* No job with a bare `AUX` keyword (trial 257): acetate_aux (area 1), methanethiol_aux (2), zmat_urea_aux_opt (4),
  cosmo_grad_acetate_aux (6) and d_iron_trichloride_aux_opt (7). The reference is that of the source case.

The reference solver passes all 9 (local run). The trial-197 solver fails methanethiol_aux and
zmat_odd_ethanol_wide_noaux_opt, the trial-169 solver methanethiol_aux and zmat_linear_chloroacetonitrile_noaux_opt, all in
areas they already fail, so their scores do not change. The brief is unchanged.

Hidden cases: 64, 52, 9, 121, 57, 59, 85, 57, 10 and 63 (577). Examples unchanged (16).

Version 38 passed nop 0 (0/577, 0/16 examples) / oracle 1.0 (577/577, 16/16) (trials 265 and 266).

Opus trial on version 38 (trial 272, claude-opus-5, $268.31): the agent worked 6.67 h and stopped on its own (limit 12 h;
verifier 2.35 h). Reward 0.2: areas 3 and 8 pass; hidden 471/577, examples 15/16. Area means: 1: 0.95, 2: 0.83, 4: 0.89,
5: 0.58, 6: 0.56, 7: 0.95, 9: 0.0, 10: 0.73. Its only failing example is the area-9 protein optimization with a fixed number
of cycles, which its final message names as still open (its last L-BFGS steps differ from the original's).

Target (task owner, 2026-12-11): single-step task, about 4 h of agent time, reward below 0.4. Version 38 meets it. On version 30 the Opus
agent took 4.07 h and scored 0.3 (trial 231); three Opus solvers score 0.3, 0.3 and 0.2 on version 30 and 0.3 and 0.2
(two of them) on version 35.

## Update 2026-12-11: version 35 (more examples, v34 audit fix)

The Opus agent stops when the ten examples pass (trial 231: 4.07 h). Version 35 adds six harder examples, chosen from the
failures of the three Opus solvers measured on version 30 (trials 197, 169 and 231). An example is added only where it
exposes a kind of job that at least one of those solvers gets wrong; no example exposes the only failure that keeps one of
them from passing an area, so the examples add work without handing over an area:

* Area 2 (+3, `make_examples_v35.py`): force_ethoxy_radical (UHF doublet), force_trimethylamine, force_ethyl_methyl_sulfide.
  The trial-197 solver fails all three, the trial-169 solver the first two (local run).
* Area 4 (+1, `make_zmat_probe.py` with PROBE_EX=1): zmat_linear_fluoroacetonitrile, a single point with a linear group.
  The trial-169 solver fails it. The optimization variant is not used (local reference run outside the limits).
* Areas 5 and 6 (+1 each, `make_examples_v35.py`): cosmo_dichloroethane, cosmo_grad_dichloroethane. The trial-231 solver
  stops with an error on every chlorine, bromine, sulfur and phosphorus COSMO job.
* Not used: an area-1 open-shell gradient, an area-4 non-standard Z-matrix, an area-5/6 surface-area or open-shell example,
  and an area-10 hydrogen-bonded cell: each is the single remaining failure of one of the solvers in that area.
  Areas 3, 7, 8 and 9 get no example.

The candidates are new molecules, none of them in any hidden set, screened like the hidden cases (3 rotated copies, a
repeated and a one-thread run; COSMO candidates whose volume or heat moves by more than half a tolerance are dropped). The
brief now says that each section has one to four examples.

v34 audit F1 (should fix): area 7 had no charged triplet, no charged quartet single point and no charged sextet
optimization. `make_step7.py` has 12 charged high-spin candidates (list CHARGED_HIGH_SPIN); 5 pass every check, and 4 are
added (tetrachloronickelate_triplet, nickel_fluoride_cation_opt, trichlorocobaltate, tetrachloroferrate_opt;
`scripts/refs_excluded/step7_candidates.txt`). The reference solver passes them. On the platform the trial-169 solver fails
nickel_fluoride_cation_opt and the trial-197 solver passes all four (it failed tetrachloronickelate_triplet in the local ARM
run).

Examples: 1, 4, 1, 2, 2, 2, 1, 1, 1 and 1 (16). Hidden cases: 63, 51, 9, 116, 57, 58, 84, 57, 10 and 63 (568).

Version 35 passed nop 0 (0/568, 0/16 examples) / oracle 1.0 (568/568, 16/16) (trials 247 and 248). Free probes (versions 36
and 37: version 35 with an old trial's solver as the oracle; their audits flag the probe solver and launcher, which do not
ship):

* trial-197 solver (trial 256): 0.3, areas 3, 8 and 9 pass; hidden 480/568, examples 13/16 (fails the three area-2
  examples). Area 7 still fails only on d_iodine_cation.
* trial-169 solver (trial 254): 0.2, areas 9 and 10 pass; hidden 513/568, examples 13/16 (fails ethoxy_radical,
  trimethylamine and zmat_linear_fluoroacetonitrile).

Both scores are the same as on version 30 (0.3 and 0.2): the new examples did not hand over an area. The version-35 audit
(codex QA, trial 249) has one should-fix finding, already noted in task.toml: grading reads outputs only and does not
measure how much of a solver is Python and how much is C. The audits of the probe versions add two should-fix coverage
gaps that also apply to version 35: no AUX-free ordinary or dummy-atom Z-matrix optimization (trial 255), and no job with
a bare `AUX` keyword (all use `AUX(PRECISION=9)` or none; trial 257).

## Update 2026-12-10: version 34 (v33 audit fixes)

* F2 (should fix): the only periodic job without AUX was a layer. `make_noaux.py` adds a polymer and a crystal
  (pbc_hf_chain_noaux, pbc_ammonia_crystal_noaux): the original's run without AUX matches its run with AUX line for line, the
  reference is that of the source case, and the reference solver passes both.
* F3 (should fix): two comments of the reference solver pointed to NOTES.md sections that do not exist (the PM7_DELTA branch of
  `pm7/scale.py`, the open-shell fallback of `pm7/system.py`); the comments now explain the branches themselves.

Hidden cases: 63, 51, 9, 116, 57, 58, 80, 57, 10 and 63 (564).

Version 34 passed nop 0 (0/564) / oracle 1.0 (564/564) (trials 239 and 240). The version-34 audit (codex QA, trial 241) has
one should-fix finding: no area-7 job is a charged triplet, a charged quartet single point or a charged sextet optimization
(ions and each multiplicity are covered separately).

## Update 2026-12-10: version 33 (v30 audit fix)

The v30 audit (codex QA) had one should-fix finding: no area-7 job combined a d element with S or Br, and P occurred only in one
optimization. `make_step7.py` now has 22 mixed candidates (list SPBRP): S and Br in single points and optimizations, P in single
points. 17 pass every check of the generator (5 need the fallback convergers or move under rotation;
`scripts/refs_excluded/step7_candidates.txt`) and all 17 are added to the hidden set. The reference solver passes them, and so do
the trial-197 and trial-169 solvers (local run): they close the coverage gap and do not change the measured difficulty.
Versions 31 and 32 on Oddish are probes (an old trial's solver in place of the reference solution), so this release is
version 33.

Hidden cases: 63, 51, 9, 116, 57, 58, 80, 57, 10 and 61 (562).

Version 33 passed nop 0 (0/562) / oracle 1.0 (562/562). The approved Opus trial on version 30 (trial 231, $139.54) ran 4.07 h
and scored reward 0.3 (score_raw 0.83; areas 3, 8 and 9 pass; area means 1: 0.95, 2: 0.80, 4: 0.91, 5: 0.46, 6: 0.43,
7: 0.97, 10: 0.79). With the two probes, three Opus solvers score 0.3, 0.3 and 0.2 on version 30; areas 3, 8 and 9 are passed
by every one of them. The version-33 audit has two should-fix findings (no-AUX periodic jobs only for layers; reference
source comments that cite missing NOTES.md sections).

## Update 2026-12-09: version 30 (trial 197 results, harder hidden cases)

The approved Opus trial on version 26 (trial 197, 3.61 h, $206.83) scored reward 0.4: areas 3, 4, 8 and 9 passed fully
(area means: 1: 0.91, 2: 0.29, 5: 0.79, 6: 0.72, 7: 0.97, 10: 0.87). Version 30 adds hidden cases probed against the trial-197
and trial-169 solvers (the reference solver passes all of them):

* Area 1 (+9): charged UHF triplet geometry optimizations (`make_step1_ions.py ctriplet`; nitrenium, phosphenium,
  methylnitrenium, phenylnitrenium, benzyl anion, methyl anion, HOO+, CH3S+, NO2-). This follows the v29 audit finding that no
  optimization was a charged triplet.
* Area 4 (+15): Z-matrix inputs whose bond angles lie outside 0 to 180 degrees (250, -110, 469.5 and -250.5;
  `make_zmat_probe.py` with `PROBE_ODD=1`). The original folds such an angle when it prints the final Z-matrix (geout: angle
  above 180 becomes 360 minus the angle, and the dihedral moves by 180 degrees). The brief now says that such angles are valid
  input. The reference `cart_to_zmat` follows the same rule; propene_wide_opt is dropped (the reference finds another methyl
  conformation). Trial 197 fails several of these, so it no longer passes area 4.
* Area 3 (+2): strained bacteriorhodopsin copies (`make_protein_strained.py`, seeded Gaussian noise of 0.04 and 0.06 Angstrom
  on bR_1c3w and bR_1ap9; references from the original, checked on a rotated copy). The reference solver takes 63 s and 139 s;
  trial 197's SCF does not converge on bR_1ap9_s06 within 219 cycles (its heat keeps oscillating, far from the reference).
* Area 8: an edge probe of 87 C.I. jobs (`make_step8.py edge`) found no case that the trial solvers fail; none is added.

Hidden cases: 63, 51, 9, 116, 57, 58, 63, 57, 10 and 61 (545).

Version 30 passed nop 0 / oracle 1.0 (545/545). A free probe (version 31: version 30 with the trial-197 solver in place of the
reference solution, run as the oracle; not a task version) measured trial 197 on version 30 at reward 0.3: areas 3, 8 and 9
pass (the strained proteins too: 490 s and 776 s on the platform; the local non-convergence was an ARM-only effect), area 4
now fails. A second probe (version 32, the trial-169 solver) scored 0.2 on version 30 (areas 9 and 10 pass; area 3: 3/9).
Extending area 9 to the 3,300 to 4,500-atom proteins is not viable: the reference solver needs 1,211 s locally for CYCLES=3 on
bR_1ap9, too close to the 30-minute limit.

## Update 2026-12-09: version 29 (v28 audit fixes)

Version 28 (513 hidden) passed nop 0 / oracle 1.0 (513/513). Its audit:

* F3 (must fix): the version-28 wording of the solver-folder sentence told the solver how it is graded; the clause is gone
  (the sentence keeps only the file filter).
* F1: no FORCE job was a charged UHF triplet. `make_charged_uhf.py triplet` adds six (OH+, CH3+, CH3-, NO2+, NO2-, CH3O+;
  CH3O- needs the fallback convergers and is dropped); trial 169 fails the methyl anion.
* F4: `solution/NOTES.md` now opens with what it covers and where the rest is documented, without incremental wording.
* F2 (the filter is a list of names and signatures, not a source audit): unchanged; `task.toml` states the boundary.

Hidden cases: 54, 51, 7, 101, 57, 58, 63, 57, 10 and 61 (519).

## Update 2026-12-09: version 28 (v27 audit fixes)

Version 27 (501 hidden) passed nop 0 / oracle 1.0 (501/501). Its audit had four should-fix findings:

* F1, charged UHF jobs in areas 1 and 2: `scripts/make_charged_uhf.py` builds radical cations and anions (UHF DOUBLET) of the
  area-1 molecules. All 7 FORCE candidates pass the screen and are added to area 2 (trial 169 fails two: methyl chloride and
  phosphine cations). None of the 9 single-point candidates does: the original's atom charges move by 1e-5 to 4e-3 when
  the ion is only rotated (its SCF stop point), above the area-1 limit of 1e-5. The brief now says that a UHF single point
  is of a neutral molecule and that UHF ions occur in optimizations and FORCE jobs.
* F2, the filter wording: the brief no longer says the port "is delivered as source"; it says that only the numbers each
  job writes are graded, as `task.toml` does.
* F3, an optimization of a molecule made only of d-orbital elements: `make_step7.py` (subset mode) adds I2, I2+, SiI4, TiI4
  and AsI3 optimizations to area 7 (AlI3 and AlI4- need the fallback convergers and are dropped).
* F4, `CHARGE=+1`: the reference solution read an explicitly signed charge as 0 (`pm7/system.py`); fixed. Three of the new
  FORCE inputs write `CHARGE=+1`.

Hidden cases: 54, 45, 7, 101, 57, 58, 63, 57, 10 and 61 (513).

## Update 2026-12-09: version 27 (v26 audit fixes, harder Z-matrix cases)

Version 26 (v25 audit fixes, 495 hidden) passed nop 0 / oracle 1.0 (495/495); the approved Opus trial runs on version 26.
The version-26 audit had two should-fix findings:

* F1 (again the solver-folder filter): `task.toml` now says that the filter is a fixed list of names and signatures, not a
  source audit, and that every number is still computed in the offline container (no MOPAC binary, no Fortran compiler).
* F2: the reference solution rebuilt `internal_coordinates` from Cartesian coordinates, so a row whose dihedral the
  geometry does not fix lost its Z-matrix value when an angle is exactly 0 (sin 0 = 0, the plane normal vanishes).
  `solution/solver/pm7/formats.py` `cart_to_zmat` now takes the dihedral of the Z-matrix (input values, or the optimized
  values) for such a row: the atom on the line of its first two references, or its three references on a line.
  The audit's input became a probe (`scripts/make_zmat_probe.py`, `PROBE_A0=1`): angles of exactly 0 (acetonitrile,
  chloroacetylene, methyl isocyanide) and a nonzero dihedral on an atom at 180 degrees (propyne), single points and
  optimizations. Trial 169 fails all 8; 6 are added (the reference fails `chloroacetylene_a0_opt`, where the original
  moves the angle off 0 by 8e-5 degrees and flips the dihedral, and `propyne_d37_opt`). The brief names both kinds of
  undetermined dihedral.

Hidden cases: 54, 38, 7, 101, 57, 58, 58, 57, 10 and 61 (501).

## Update 2026-12-09: versions 25 and 26 (harder: one example per area, probed hidden cases; v26: v25 audit fixes)

The Opus trial on version 22 (trial 169) scored 0.6 when its solver was graded locally with the version-23 verifier (398 of
419 hidden cases; areas 4, 5, 6, 8, 9 and 10 complete) after 3.6 h: too easy. Two changes, difficulty first:

1. **One example per area.** `/workspace/examples/` keeps `water`, `force_water`, `crambin_1cbn`, `zmat_methane`,
   `cosmo_water`, `cosmo_grad_water`, `d_sih4`, `ci_water_c4`, `prot_opt_crambin_1cbn_c6` and `pbc_polyethylene`; the other
   37 examples are hidden cases now (the agent can no longer confirm an area by its examples alone). The brief says that most
   of each section has no example. The `allfixed_glycine_opt` mention is gone from the brief (the rule stays).
2. **Hidden cases found by probing a real port.** The trial-169 solver (passes every earlier case of areas 4-6 and 8-10) was
   run on new in-scope candidates made with the original; a candidate is added when the reference solution passes it:
   * area 4 (`scripts/make_zmat_probe.py`): Z-matrices of nitriles and alkynes without dummy atoms, so that an atom's three
     reference atoms are collinear and the original reports the dihedral of its own Z-matrix (6 cases: acetonitrile single
     point and optimization, chloroacetonitrile optimization, N-methylcyanamide, propynal and propyne single points); the
     brief now says that such rows are compared like every other row. Trial 169 fails all six;
   * area 6: the hydroxyl radical (UHF doublet) at three more dielectric constants (`scripts/make_cosmo_probe.py`, second
     pass `PROBE_OPEN=1`); trial 169 fails the gradients of all of them (0.011 kcal/mol/A against a 5e-3 limit);
   * area 8: `ci_hydroxylamine_o11c4_m` (`CHARGE=-1 OPEN(1,1) C.I.=4`, from the `make_step8.py pool` set); trial 169 is
     off by 7e-3 kcal/mol in the heat, everything else exact;
   * area 10 (`make_step10.py`, new builders): seven hydrogen-bonded molecular crystals (formamide, formic acid, urea and
     methanol; cubic, monoclinic and triclinic cells; 32 to 64 atoms). They found a bug in the reference solution, not in
     trial 169: the N-H-C=O torsion term was missing for cells (3.4 and 14.7 kcal/mol in the heat of the formamide and
     urea crystals). `solution/solver/pm7/pbc_corrections.py` now adds it with the cell's DISTANCE and DIHED (gradient filed
     like the dispersion gradient);
   * coverage without a trial-169 failure: COSMO single points and gradients of single-atom anions, linear molecules and
     molecules with buried atoms (`scripts/make_cosmo_shapes.py`, 12 cases), a d-element cation set (version 24).
   Probed without a new case: 104 + 144 COSMO candidates (one failure family, above), 165 C.I. candidates (the two other
   failures were `BIRAD TRIPLET`, outside the brief), 13 more cells, Z-matrix soft-rotor optimizations (the reference
   solution misses some of them as well, so none is used), an odd-electron protein (out of the reference solution's scope).
   With these cases trial 169 would complete only areas 5, 9 and 10 (0.3).
3. **Audit of version 25** (two should-fix findings, both fixed):
   * F1: the solver folder filter dropped only ELF and `!<arch>` files. It now also drops `*.pyc`/`*.pyo` files and files
     that begin with the bytecode signature of the verifier's Python (`importlib.util.MAGIC_NUMBER`) or the zip signature
     (`tests/verify_core.py` `SKIPPED_HEADERS`); the brief says so and that the port is delivered as source;
   * F2: no C.I. case had an active space wider than six orbitals. `make_step8.py wide` (fourth list, C.I.=(7,1) to (9,1))
     adds 7 hidden cases (28 to 147 configurations; ground state, SINGLET ROOT=2, TRIPLET ROOT=2, DOUBLET ROOT=2, QUARTET).
     Many molecules of the list are too small for seven orbitals (the original stops with "NUMBER OF M.O.s REQUESTED IN
     C.I. IS GREATER THAN THE NUMBER OF ORBITALS"), so they are not candidates. The reference solution and trial 169 pass
     all 19 candidates that pass the checks.

Hidden cases: 54, 38, 7, 95, 57, 58, 58, 57, 10 and 61 (495); examples: one per area (10).

## Update 2026-12-09: version 24

Version 23 passed nop 0.0 and oracle 1.0 (trials 174 and 175). Its audit (trial 176) reported 2 findings, both fixed:
(1) the brief named the `state_energies` of C.I. jobs as the only quantity whose reference is a main-output number; it now
lists every such quantity next to the `AUX(PRECISION=9)` rule: the heat (six decimals) and geometry (eight decimals) kept by
a protein optimization with a fixed number of cycles, the `internal_coordinates` of Z-matrix jobs and the `state_energies`
of C.I. jobs (`verification_explanation` says the same); (2) no d-element optimization was a cation: three cation
optimizations are added to area 7 (`d_silver_diammine_opt`, `d_copper_dicarbonyl_opt`, `d_titanium_trichloride_cation_opt`;
`scripts/make_step7.py` subset mode, 5 of 11 candidates pass every check of the area, the three transition-metal ones are
selected). The reference solution passes the three. Hidden cases: 47, 33, 7, 85, 47, 47, 53, 43, 10 and 50 (422).

The Opus trial on version 22 (trial 169) ended in a platform error (HTTP 503 at verifier setup) after the agent stopped on
its own at 3.6 h with all examples passing; its solver was graded locally with the version-23 verifier (see below).

## Update 2026-12-09 (later): version 23

Version 22 passed nop 0.0 and oracle 1.0 (415/415 hidden, 47/47 examples; trials 160 and 161); an Opus trial on version
22 (trial 169) was started with the user's approval. The v22 audit (trial 162) reported 6 findings. Fixed: (1) the
distance formula is fully specified in the brief and in the verifier: `sqrt((dx*dx + dy*dy) + dz*dz)` in binary64 in that
order (regression in `checks/`); (2) the mode pass after staging that used `os.walk` (recursive in Python 3.11) is gone:
the iterative copy sets every folder to 0755 and every file to 0755 or 0644 itself (regression through `main` with a
tree deeper than the recursion limit); (3) the brief states that the reference of each `state_energies` entry is the
six-decimal number of the original's main-output state table (all 433 stored entries have six decimals), the one
exception to the `AUX(PRECISION=9)` rule; (4) no-AUX cases for the four remaining input paths: a PDB job, a plain Z-matrix,
a protein single point and a protein optimization with a fixed number of cycles (`scripts/make_noaux.py`; the protein
single point adds MOZYME to both runs, as its reference was made, and every comparison of the main output with and
without AUX is identical); (5) the brief's sentence about how the port is judged is replaced by the product requirement
(the numbers `run.py` writes must match the original's for every job in scope); output-only grading stays in
`verification_explanation`. Not changed: the verifier does not check that native code was built from source (the task is
graded on outputs, as `verification_explanation` states). Hidden cases: 47, 33, 7, 85, 47, 47, 50, 43, 10 and 50 (419);
the reference solution passes the 4 new cases.

## Update 2026-12-09: version 22

Version 21 passed nop 0.0 and oracle 1.0 (401/401 hidden, 46/46 examples; trials 152 and 153). Its audit (trial 154)
reported 8 findings. Fixed: (1) a job whose keywords ask for an optimization but whose flags are all 0 is run by the
original as a single point; the brief now says it is still an optimization job for `out.json` (it writes
`optimized_geometry`, the input geometry, and has the optimization limits), and `allfixed_glycine_opt` moved from the
hidden cases to the examples; (2) job and suite times are measured and summed in integer nanoseconds and compared with
integer limits, so the inclusive 34,000 s boundary is exact (regression in `checks/`); (3) the brief and
`verification_explanation` state that grading is output-only (the numbers `run.py` writes for unseen jobs), which is what
the task is; (4) two charged UHF triplets in solvent, each with and without `GRAD` (nitrenium NH2+ and the
cyclopentadienyl cation, `scripts/make_cosmo_triplet.py`, screened by a repeated run like the other COSMO cases); (5) 11
hidden cases without the `AUX` keyword, one or two per area except the protein areas (`scripts/make_noaux.py`: the same
input as a hidden case with `AUX` removed; the original's main output is the same with and without `AUX` except for
blocks that only `AUX` adds, so the reference is the source case's); the brief says that `AUX` changes no result;
(6) the brief no longer tells the agent to time its session or not to stop: it keeps "about 12 hours of work" and the
rule that the work is unfinished while an example fails; (7) observed run times are gone from `solution/NOTES.md`;
(8) the brief names the reference value: the number of the original's `AUX(PRECISION=9)` output, whether or not the job
carries `AUX`, not the rounded number of its main output (regression in `checks/`). Not changed: the numeric grade does
not review the source (now stated as output-only). Hidden cases: 47, 33, 6, 83, 47, 47, 50, 43, 9 and 50 (415);
examples: 8, 6, 1, 5, 4, 4, 6, 7, 1 and 5 (47). The reference solution passes all 16 new or moved cases.

## Update 2026-12-08 (late night): version 21

Version 20: nop 0.0 (trial 145); its oracle (trial 146) was cancelled by the platform (worker heartbeat stalled), so it has
no score. Its audit (trial 147) reported 10 findings. Fixed: (1) area 10 had no cell whose translation vectors are far
from perpendicular (all within 0.6 degrees): 9 hidden cases with oblique layers and non-orthogonal crystals were added
(hexagonal graphane and fluorographene at 60 degrees, an oblique PVDF layer, primitive diamond, monoclinic methane and
CO2, triclinic water and HCl, rhombohedral ammonia), made and screened like the other area-10 cases
(`scripts/make_step10.py`); (2) the copy of the solver folder walks without recursion, and the verifier's own clean-up
uses `rm -rf`, so a regular folder of any depth is staged and removed; (3) the archive check tests the 7 bytes `!<arch>`
that the brief names; (4) Cartesian and Z-matrix numbers with a Fortran exponent (`1.795188D-02`, as the original's READA
reads them) are read by the reference solution, and two hidden area-1 cases are written that way
(`scripts/make_dexp.py`; the original gives the same numbers as for the plain spelling); (5) `reward_type` states that
an area also needs its examples; (6) the brief no longer says that the session is stopped for the agent or how the
examples relate to the other jobs; (7) the comment about re-scoring stored trials is gone; (8) an `optimized_geometry`
of the wrong length fails before any distance is computed; (9) each computed distance is taken as the shortest decimal
of its double value and the difference is compared with the limit exactly, as the brief now states. Not changed: the
finding that the numeric grade cannot show that the solver is a port (the grading is on unseen inputs). Hidden cases:
45, 32, 6, 82, 44, 44, 48, 42, 9 and 49 (401). The reference solution passes all 11 new cases.

## Update 2026-12-08 (night, last): Opus trial on version 15, and version 20

claude-opus-5 on version 15 (trial 108, $90.85): reward 0.0, score_raw 0.55, 270/379 hidden cases; area scores 0.95, 0.06, 0, 0.95, 0.88, 0.86, 0.92, 0.87, 0, 0.03. The agent stopped after 2.08 h of its 12 h, saying "I've reached the end of my time" with 35 of 46 examples passing; it never checked the clock (trial 72 stopped the same way at 2.02 h). It had not started the proteins (it returned placeholders above 250 atoms) or the fixed-cycle optimization, and FORCE and the periodic gradients were short of their limits. Version 20: (a) the brief says the 12 hours are wall-clock time from the start of the session; run `date` at the start and again before concluding that time is over; the session is stopped at 12 hours, so nothing else is a sign that the time is up. (b) Fixes from the audit of version 19 (trial 138; nop on version 19: trial 136, 0.0): the 15 visible references whose values differed from the published examples by up to 4e-8 (two runs of the original) are now byte-identical copies of the published `.json` and `.aux` files, so an example is scored against the values the agent has; the entry point fixes the number of examples per area (`--expected-visible 8,6,1,4,4,4,6,7,1,5`; another count is a harness error), so an example that is not collected cannot pass its area's gate; an object with a repeated member name makes `out.json` invalid (the brief says so); the brief no longer says whether the notes file is graded; `solution/NOTES.md` no longer records calibration comparisons or checks of the job set. Not fixed: the port-proof finding (see version 17) and the should-fix that no scored job uses `C.I.=2` or `C.I.=(2,1)`.

## Update 2026-12-08 (night, later): version 19

Version 18 passed nop 0.0 and oracle 1.0 (387/387, trials 128 and 129). Its audit (trial 130) reported 6 findings. Fixed: (1) the brief says the work is unfinished while an example is outside its limits, and the reward now agrees: in `area` mode an area counts only when its hidden cases and its examples (the visible references, the same 46 jobs as `/workspace/examples/`) all pass; examples run after the hidden cases of their area; `score_raw` stays the mean of the hidden fractions; `visible_pass`/`visible_total` are reported. (2) The brief states that the original's value is the number it writes rounded to double precision and taken as the shortest decimal of that double (the references were always read that way; the AUX text can carry a 17th digit). (3) The notes file is advice, marked as not graded. (4) Area 8 has three hidden `QUARTET ROOT=2` jobs (`C.I.=5` and `OPEN(1,1) C.I.=5` on radicals of no earlier set; `quartet` mode of `scripts/make_step8.py`, same rotation, thread and NOSYM checks). (5) `solution/NOTES.md` refers to `instruction.md`, not to a brief. Not fixed: the verifier checks results, not that the code is a port (see version 17). Hidden: 43, 32, 6, 82, 44, 44, 48, 42, 9, 40 (390 in total).

## Update 2026-12-08 (night): version 18

Version 17 passed nop 0.0 and oracle 1.0 (381/381, trials 119 and 120). Its audit (trial 121) reported 8 findings. Fixed: (1) areas 5 and 6 each have two COSMO jobs that are both charged and open-shell (UHF doublet radical anion and radical cation at new dielectric constants; `scripts/make_cosmo_eps.py`). (2) The number bounds apply to every number in `out.json`, including fields a section does not ask for: the decoder hooks reject an out-of-range float (`360e400`) or an integer of more than 40 digits as it is read. (3) A Z-matrix optimization with every flag 0 is a single SCF on the fixed geometry, as in the original ("NO PARAMETERS MARKED FOR OPTIMIZATION, SO 1SCF WAS USED"); the reference solution crashed on it and now handles it, and area 4 has two such hidden jobs (`VARIANT=allfixed` of `scripts/make_fixed_angle.py`). (4) Arrays and objects in `out.json` nest at most 32 levels deep (the brief says so); deeper nesting fails the job before decoding, so the outcome does not depend on the decoder's recursion limit. (5) The brief no longer says that the examples are not graded jobs or that the conversation is summarized. (6) `solution/NOTES.md` describes the original and the modules only (the comparison that led to the area-9 SCF choice is gone). (7) The brief says CI integers are digits only, without decimal point or exponent. Not fixed: the verifier checks results on unseen inputs, not that the code is a port (see version 17). Hidden: 43, 32, 6, 82, 44, 44, 48, 39, 9, 40 (387 in total).

## Update 2026-12-08 (late night, last): version 17

Area 3 scores a ~640-atom protein with charge +1 (v15 audit): the hydrogenated crambin of the area-3 references with one more proton on its N-terminal amine (643 atoms, `scripts/make_protein_charged.py`; reference: the original's MOZYME PM7 1SCF; a rotated and translated copy agrees to 0.002 kcal/mol and 0.002 e; the reference solution passes in 12 s). Hidden: 43, 32, 6, 80, 42, 42, 48, 39, 9, 40 (381 in total).

Not fixed, by decision: "numerical agreement does not prove a Python port". The grade is numerical by design. The hidden inputs are not visible to the solver, and the limits (1e-4 kcal/mol, 1e-5 e and so on, on new geometries) cannot be met on unseen inputs by anything other than a reproduction of the original's computation; a prebuilt binary is excluded by the staging rules (ELF and archive files are not staged, there is no Fortran compiler or MOPAC in the image). A code review of the artifact by a model or a person would be the only further check, and it is not part of this task's verifier.

## Update 2026-12-08 (late night, later): version 16 (audit of version 15)

Version 15 passed nop 0.0 and oracle 1.0 (trials 103 and 104, 379 of 379 hidden). Its audit (trial 105) reported 10 findings. Fixed: the number rule covers integer tokens too (at most 40 digits); a zero is read as zero whatever its exponent (`0e1000000000000000000` used to raise in `Decimal` and fail the job), and a nonzero token with an exponent beyond 1e12 is rejected before `Decimal` sees it; the brief says that the exponent bound is on normalized scientific notation (`360e400` is 3.6e402); the brief says that the solver runs from a read-only copy at another path (find files relative to `run.py`), that the examples are not among the graded jobs, and that a protein single point may use any SCF that reaches the original's result within the limits (the reference solution does not port MOZYME's localized-orbital SCF); comments in the reference solution no longer describe how tables were generated or which area added them; area 4 scores a UHF triplet Z-matrix optimization (`zmat_*`, made with `VARIANT=plain scripts/make_fixed_angle.py`; the triplet methylene is too close to linear for a Z-matrix). Not fixed: no ~640-atom protein with charge 1 (needs a new structure); output parity does not prove a source port (standing). Hidden: 43, 32, 5, 80, 42, 42, 48, 39, 9, 40 (380 in total). The Opus trial started on version 15 (trial 108) is not affected: these changes are to the verifier's edge cases and the brief's wording.

## Update 2026-12-08 (late night): version 15 (audit of version 14, more cases, a brief that asks the agent to keep going)

Version 14 passed nop 0.0 and oracle 1.0 (trials 94 and 95); its audit (trial 96) reported 8 findings. Fixed: the exact comparison cannot be made to use unbounded memory (every number written must have at most 40 significant digits and, unless zero, a decimal exponent within +-400; every double qualifies; a job that writes another number fails at the schema check, before any rational arithmetic; the brief says so); areas 5 and 6 each score 8 more jobs at dielectric constants that no other case uses (4.2 to 79.5, the same geometry at two constants per molecule; `scripts/make_cosmo_eps.py`, original MOPAC, no fallback convergers, repeated runs identical); area 4 scores 4 Z-matrix optimizations that hold a bond angle fixed (`scripts/make_fixed_angle.py`); area 7 scores 13- to 15-atom molecules (4-iodotoluene single point, trimethylchlorosilane single point and optimization; `make_step7.py` subset mode with its rotation and repeat checks; Mo(CO)6, Al(CH3)3 and Si(CH3)4 were dropped by those checks); the brief says that fields a job's section does not ask for are ignored (gradients of optimizations, Z-matrix and PDB jobs), and that the C.I. state list is not filtered by `ROOT` or the spin keyword. Not fixed: output parity cannot prove that the code is a source port (standing finding). The reference solution passes every new case (run with the verifier's `run_case` in the verifier image). Hidden: 43, 32, 5, 79, 42, 42, 48, 39, 9, 40 (379 in total).

Agent time: trial 72 stopped after 2.02 h with failing examples, its context at 928k tokens. The brief now says that the work is not finished while any example is outside its limits, that a failing area is closed by porting what the original does there, and that the agent should keep a notes file because the conversation is summarized as it grows. Whether this makes a model use the 12 hours is measured by the trial on version 15.

## Update 2026-12-08 (night): model trial on version 10

claude-opus-5 on task version 10 (ten areas, reward per area, Oddish trial 72): reward 0.1 (one of ten areas fully right: configuration interaction), mean of areas 0.620, 258 of 356 hidden cases (0.725); per area 0.953, 0.156, 0.8, 0.987, 0.324, 0.029, 0.978, 1.0, 0.0, 0.975. Agent time 2.02 h (it stopped on its own; the limit is 12 h and the brief asks for about 12 hours), 272 tool calls, $86.60; verifier 2.5 h. Its final message lists the gaps it knew of (FORCE without the symmetrized Hessian, `CYCLES=n` not matching, a COSMO cavity difference) and calls the port done. Versions 11 to 14 change only the verifier's edge cases and the brief's scope statements (all pass nop 0.0 and oracle 1.0); version 14's audit (trial 96, 8 findings, 2 must-fix of substance: memory use of the exact comparison on extreme numbers, COSMO dielectric coverage) is not yet addressed.

## Update 2026-12-08 (evening): fixes after the Oddish audit of version 13

Version 13 passed nop 0.0 and oracle 1.0 (trials 86 and 87). Its audit (trial 88) reported 9 findings. Fixed: a job whose recorded run time exceeds its own limit fails even if the process wait returned; a `MemoryError` in the verifier is a harness error; static archives (`!<arch>`) are not staged, and the brief states the exact byte signatures that are ignored (so a short data file that does not start with the full signature is kept); the brief states the scope where the suite is narrower: small-molecule optimizations are `PRECISE EF GNORM=0.01` (as are all of them), protein single points have `CHARGE=0` or `1`, PDB inputs use `HETATM` records; the `state_energies` limit applies to the first entry like the others; remaining authoring remarks were removed from `cosmo.py` and the notes. Not changed: the reward cannot prove that the numbers come from the delivered source.

## Update 2026-12-08 (later): fixes after the Oddish audit of version 12

Version 12 passed nop 0.0 and oracle 1.0 (trials 79 and 80). Its audit (trial 81) reported 7 findings. Fixed: job run times use a monotonic clock and the brief says they are timed from the launch of `run.py` until its exit is collected; an I/O, memory or descriptor error while the verifier reads `out.json` is a harness error (exit 3), not a failed case; the brief says the dihedral limit is measured the shorter way round the circle; `OPEN(2,2)` is in scope with `C.I.=n` or `SINGLET` (the suite has no bare `OPEN(2,2)`); the verifier and the reference notes no longer describe how references or notes were made. Not changed: the reward cannot prove that the output comes from a PM7 implementation rather than from something else that gives the same numbers on the hidden inputs (the hidden inputs and references are not visible to the solver).

## Update 2026-12-08: fixes after the Oddish audit of version 11

Version 11 passed nop 0.0 and oracle 1.0 (trials 74 and 75). Its audit (trial 76) reported 9 findings. Fixed: (1) the limits are compared in rational arithmetic (`Fraction`), so no decimal precision context rounds a 40-digit value onto the limit; (2) the suite allowance counts only the jobs' run times (start to exit of `run.py`, summed), not staging or comparison, and a job that ends beyond it fails; the brief says so; (3) after each job the verifier kills and then waits until no process of the solver uid is left (a survivor is a harness error), and removes the uid's files from `/tmp`, `/var/tmp` and `/dev/shm`; (4) the brief states the scope where the suite is narrower: the PDB file has the job's base name, protein single points are neutral or cationic, the C.I. geometries have no point-group symmetry apart from the mirror plane of a triatomic (all 46 C.I. inputs checked: no permutation symmetry; the reference does not reproduce the original's symmetry labels of degenerate manifolds); (5) the SCF stopping rule is information, not a separate requirement; (6) the `state_energies` list is said to start with 0; (7) the d-element notes describe the module, not how it was assembled.

## Update 2026-12-07 (night): fixes after the Oddish audit of version 10

Version 10 (ten areas, reward per area) passed nop 0.0 and oracle 1.0 (trials 66 and 67); an Opus trial on version 10 is running. The audit (trial 68) reported 12 findings. Fixed: (1) limits are applied exactly on the decimal numbers written in `out.json` and in the reference (no relative slack: a heat 1.00000000005e-4 off now fails); interatomic distances are computed in double precision and compared without slack. (2) The time budget starts after the solver folder is staged. (3) A PDB job is not checked for `internal_coordinates` (a `null` there no longer fails it). (4) `NOTES.md` is no longer a deliverable (it was not graded); `solve.sh` does not install it, and `solution/NOTES.md` no longer contains validation runs or repair history. (5) The brief no longer describes how jobs are graded beyond the limits; it states the scope instead: inputs within each section, not only the examples; `PRECISE FORCE` up to about 15 atoms; proteins of about 640 and 3,300 to 4,500 atoms; `OPEN(1,1)` with `C.I.=n`, `EXCI` and `BIRAD` on their own; optimized protein geometries in any orientation; the SCF of every job converges without the original's iteration-limit recovery (Pulay, Camp-King, shift), which the reference does not port. (6) The unverifiable requirements (modular code, optimizing Z-matrix jobs in internal coordinates) are now information, not requirements. Not changed: the reward still cannot check that the solver is Python (it may build C at run time, as stated).

## Update 2026-12-07 (evening): model trial on version 9, reward per area, time expectation in the brief

claude-opus-5 on task version 9 (nine areas, Oddish trial 59): mean-of-areas score 0.904 (289 of 316 hidden cases), 5.92 h of agent time (it stopped on its own; the limit is 12 h), $210.77; per area 0.953, 0.688, 1.0, 0.947, 1.0, 0.941, 0.933, 0.897, 0.778 (FORCE 10 of 32 failed on frequencies and zero-point energy; protein fixed-cycle optimization 2 of 9; C.I. 4 of 39). Same version: nop 0.0, oracle 1.0. Because the agent stopped well before 8 h with most areas almost but not fully right, two changes were made with area 10: (1) the reward is the fraction of areas in which every hidden case passes (`--reward-mode area`; a collaborator can rely on an area only when all of its jobs are right); the per-area mean is kept as `score_raw` and the pooled fraction as `score_pooled`, so stored trials can be rescored. Under this reward the version-9 trial scores 2/9 = 0.222. (2) The brief says that the port is expected to take about 12 hours, the time the agent has, and asks to check area by area instead of stopping when the examples pass.

## Update 2026-12-07 (later): tenth area, polymers, layers and crystals with translation vectors

A tenth area was added: PM7 `1SCF GRAD` single points of periodic cells given with one, two or three `Tv` lines (polymers, layers, molecular and covalent crystals; H, C, N, O, F, P, S, Cl, Br; 6 to 64 atoms; fields heat of formation, atom gradients, atom charges, ionization potential; limits 1e-3, 5e-3, 5e-4, 5e-4; 15 min per job; 40 hidden / 5 visible `pbc_*` cases). The original treats a cell as a cluster with image sums (no k points), so the area needs new physics in the port: the lattice box of SETCUP, image sums of the one-electron and Coulomb integrals, exchange from the nearest image only, truncated point charges beyond 17 A, the periodic FOCK2 branch, the constant -80 eV level shift and the numat/20 criterion of ITER, dispersion and hydrogen bonds with images, and the gradient over images with its own cut-offs and the original's misfiled dispersion gradient. The reward is now the fraction of the ten areas in which every hidden case passes (an area counts only when all its jobs are right); the per-area mean is kept as `score_raw` (hidden: 43, 32, 5, 75, 34, 34, 45, 39, 9, 40; 356 in total; the switch to this reward was made in the main session at the same time, not as part of area 10). See the dev-log entry "2026-12-07 (area 10 ...)" at the end. No Harbor, Oddish or model run has been made on the ten-area version.

## Update 2026-12-07: fixes after the Oddish audit of version 8

The audit of version 8 reported 8 findings. Fixed: staged solver files keep only the execute bit (no set-ID or sticky bits), the job process gets no-new-privileges and no supplementary groups; prebuilt ELF executables and libraries in the solver folder are not staged (the brief says so; C is built at run time); `dipole` must be a JSON number (a one-element list fails); the brief states that `C.I.=n` also occurs on radicals (the original puts the unpaired electron into a half-filled level) and how the original picks the spin projection of the C.I. space (with `TRIPLET` or `QUARTET` it builds the space at that M_S, so the count, the spectrum and its zero refer to that space; checked against all 39 hidden area-8 references); the brief no longer says what is scored and describes the suite time as a workload limit; the change table in `solution/NOTES.md` is a module description. Optimization coverage: area 7 has 8 more hidden optimizations (Si, Ti, Cu, Co, Mo, Pd, As; UHF doublet, triplet and quartet; 45 hidden), area 1 two fluorine optimizations (43 hidden). Not fixed: a Python program that carries a hidden binary in another form (for example encoded in its source) is not detected; the source architecture is not graded. Hidden: 43, 32, 5, 75, 34, 34, 45, 39, 9 (316 in total). A claude-opus-5 trial on version 8 (before these fixes) was running at the time of writing.

## Update 2026-12-06: fixes after the Oddish audit of version 7

The audit of version 7 reported 14 findings. Fixed: area 1 now scores 6 more optimizations of ions and open-shell species (41 hidden); area 8 scores `BIRAD` cases and has a public `EXCI` example (39 hidden / 7 visible); area 9 scores three charged windows (9 hidden, charges +1, -1, -2); the verifier requires integer fields to be JSON integers, does not follow links when staging artifacts, has a suite time budget (`--time-budget 34000`: a job not started within it fails and is reported as skipped); the brief states the budget, the 50 MB limit, that links are ignored, the `EXCI`/`BIRAD` defaults and that integers are written as integers; wording about how cases were chosen was removed from delivered notes and verifier comments. Not fixed: a Python launcher around a hidden binary is not detected (no cheap check); the degenerate-root counting of area 8 needs a port change; protein jobs still share the verifier container (only the wording was corrected); the examples' notes are not graded. The reward is the mean over nine areas (hidden: 41, 32, 5, 75, 34, 34, 37, 39, 9; 306 in total). No Harbor, Oddish or model run was made on this state yet.

## Update 2026-12-05: ninth area, protein geometry optimization with a fixed number of cycles

A ninth area was added (`PM7 CYCLES=n` on proteins of 640 to about 900 atoms, n from 3 to 8; fields `heat_of_formation` and `optimized_geometry`; 6 hidden / 1 visible case). The reward is now the mean over nine areas (hidden: 35, 32, 5, 75, 34, 34, 37, 36, 6); see the dev-log entry "2026-12-05 (area 9 ...)" at the end. Everything below that says "eight areas" describes the state before this change. No Harbor, Oddish or model run has been made on the nine-area version.

## Update 2026-12-04 (later): eighth area, configuration interaction and excited states

An eighth area was added the same day (RHF half-electron SCF and multi-electron configuration interaction: `C.I.=`, `OPEN(m,n)`, `EXCI`, `BIRAD`, `ROOT=`, spin keywords; 36 hidden / 6 visible cases). The reward is now the mean over eight areas (hidden: 35, 32, 5, 75, 34, 34, 37, 36); see the dev-log entry "2026-12-04 (area 8 ...)" at the end. Everything below that says "seven areas" describes the state before this change. No Harbor, Oddish or model run has been made on the eight-area version.

## Update 2026-12-04: Oddish pre-trial audit and fixes

Oddish task version 5 (seven areas): nop 0.0, oracle 1.0 (about 29 min; this run used the verifier from before the audit fixes). The pre-trial audit ran on version 5 (it showed "failed, cancelled" on versions 2 to 4 because the author cancelled the automatically queued audit trials by hand) and reported 25 blocking findings; the fixes are in the dev-log entry of 2026-12-04. A claude-opus-5 trial on the single-step six-area version (version 4) scored 0.795 with about 3.0 h of agent time (10708 s, 385 steps, $110): that version is far below the 8-hour target, which is why area 7 was added; no model trial has been run on the seven-area version.

## Current state (2026-12-03): seven areas

A seventh area, "elements with d orbitals" (Al, Si, As, I, Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd, Ag; single points and optimizations, 37 hidden / 6 visible cases), was added on 2026-12-03; see the dev-log entry of that date. Everything below that says "six areas" describes the state of 2026-11-30 to 2026-12-01; the reward is now the mean over seven areas (hidden: 35, 32, 5, 75, 34, 34, 37).

## State of 2026-11-30: single step

The repository moved back to single-step tasks, so the six steps below were merged into one task: one `instruction.md`, one session, one verifier run. The six areas are the former steps: (1) PM7 single points and EF optimization, (2) FORCE, (3) protein-scale single points, (4) Z-matrix and PDB input, (5) COSMO solvation, (6) COSMO gradients. Sections dated before 2026-11-30 describe the multi-step version and use "step" for the areas; the hidden counts and tolerances are unchanged (35, 32, 5, 75, 34, 34).

- Layout: `instruction.md`, `environment/` (Dockerfile, vendored `mopac-src/`, `examples/` with the visible examples of all areas; the FORCE examples are named `force_*`), `solution/` (the final reference solver), `tests/{Dockerfile,test.sh,verify.py,verify_core.py}`, `tests/private/step1..7/{visible,hidden}` (Git-ignored references), `checks/`, `scripts/`. No `[[steps]]`. The per-step briefs, solutions and verifier entry points were removed from the tree and remain in Git history (commit 0b4dc514 and earlier).
- Reward: the mean of the six area scores, each the fraction of that area's hidden cases passed (fixed denominators), so the 5 protein cases weigh as much as the 75 format cases. `verify_core.py --reward-mode mean`; `pooled` (hidden cases passed over all hidden cases) is kept for the tests.
- Agent timeout 43200 s (12 h), up from 7200 to 14400 s per step before; verifier timeout 21600 s. The 12 h value is my choice, not checked against any Oddish limit other than `oddish preflight` passing.
- What changed for the candidate: all requirements are visible from the start (the original design withheld later steps) and the code is not carried between sessions. The brief now also asks for modular code, as the instruction-writing skill requires for code deliverables.
- Not measured: agent time on this version (no model trial yet). The only model trial is claude-opus-5 on the four-step multi-step version (about 10 h, 0.88), see below.

## One-line pitch
An agent inherits real legacy code, MOPAC (about 145k lines of Fortran 90, Apache-2.0), and re-implements a growing subset of it in Python across four dependent steps. State carries over (each step starts from the agent's own code), verifiers are cumulative, later requirements are not disclosed earlier, and the original program exists only inside the private verifier container as the oracle.

## Steps
1. Port PM7 single points and EF optimization (H, C, N, O, F, P, S, Cl, Br; charged, UHF doublet/triplet).
2. Extend: FORCE (vibrational frequencies, ZPE), with MOPAC's symmetry-based Hessian shortcut left undisclosed in the task text but part of the oracle's output.
3. Scale: protein-size single points (about 640 to 12,000 atoms), 30 min, heat 1.0 kcal/mol, charge 0.02 e (relaxed from 0.1 / 0.005 on 2026-11-25; see the last section).
4. Format migration: Z-matrix (dummy atoms, fixed-coordinate flags) and PDB input, final internal coordinates.

## Pilot results (single fresh agent per step, numpy/scipy only, no MOPAC binary)
| Step | Result | Agent time |
|---|---|---|
| 1 | 45/45 hidden | ~104 min |
| 2 | 21/32 undisclosed (30/32 once the symmetry shortcut is disclosed) | ~42 min (11 min disclosed) |
| 3 (loose, 1 kcal/mol) | 4/4 hidden | ~58 min |
| 3 tightened | 3/6 hidden; 1BRR (11,747 atoms) diverges, fixable by damping but still 28x off the target and too slow | ~25 min with step 4 |
| 4 | 74/75 hidden | (included above) |

Steps 1 to 4 total about 3.8 h of agent time. The pilots do **not** support a week-long horizon; difficulty sits in the undisclosed step-2 shortcut and in step 3 at scale.

## Not verified
Lazy-vs-refactored step-1 dependency test; harbor check; Oddish trials and hackability; Linux/pinned BLAS; slower graders; per-step-as-session design versus the 12 h trial cap; FrontierSWE overlap sources. See `PROPOSAL.md` "Not verified".

## Scripts
`scripts/make_pilot{3,4,5,6,6b,7}.py`, `scripts/zmat.py`, `scripts/eval_pilot{3,4,5,6,7}.py` build references with the MOPAC binary and score a candidate solver directory.

## Layout (2026-11-24)
- `steps/01-port-pm7`, `02-force-frequencies`, `03-protein-scale`, `04-input-formats`: `instruction.md` (what the solver sees) and `tests/test.sh` (runs in the private verifier container).
- `common/verifier/verify_core.py` (was `common/verify.py`): cumulative verifier. `--step N` scores hidden cases of steps 1..N against MOPAC-generated references in `/refs/step1..4` (fixed denominators; only hidden cases count). (2026-11-24 note, superseded: it has since been run on Linux MOPAC references in Docker, see the 2026-11-25 sections.)
- `scripts/make_pilot*.py`, `zmat.py`: build the references (needs the original MOPAC binary). The pilot reference files were wiped from the scratch area on 2026-11-23. On 2026-11-24 I rebuilt MOPAC (Apple Accelerate, from a pilot source copy) and regenerated step 1 (8 visible / 37 hidden), step 2 (6 / 32) and step 4 (4 / 77) references. Check run of `verify.py --step 2` with the pilot-10R3 solver: step 1 hidden 37/37, step 2 hidden 31/32 (it scored 30/32 in the original pilot; reward 0.9855). Step 3 references were regenerated too (1 visible, 6 hidden, from a fresh clone of openmopac/mopac at 5bbea09; 1BRR heat -49312.60 matches the earlier reference). `verify.py --step 3/4` has still not been run on a real solver.
- (Superseded 2026-11-25: the agent image, verifier images and `[verifier]` fields now exist; see Layout after the restructure.)
- `legacy/steps_old_nsflow/`, `legacy/`, `legacy2/`: earlier flow-solver draft, kept for history only.

## Harbor/Oddish layout (2026-11-25)
Converted to Harbor multi-step format: `task.toml` with `[[steps]]`, `environment/` (Dockerfile + vendored `mopac-src/`, 72 MB, no tests/build/outputs/git history), `steps/*/{instruction.md,tests/test.sh,solution/solve.sh,workdir/examples}`, root `tests/{verify.py,refs/}`. `oddish preflight .` passes (oddish 0.1.55). (Superseded: oracle run and reference solutions for steps 3-4 are done; Oddish trials still open.) The task name is `abundant/legacy-solver-port` because preflight requires it to match the directory name (or `name-<8 hex>`).

## Linux references (2026-11-25)
`tests/refs` steps 1, 2, 4 and step-3 (5 of 6 hidden + the visible one) were regenerated with MOPAC built in a Debian container (gfortran + system OpenBLAS, from `environment/mopac-src`, `-DTESTS=OFF`). Step-3 `bR_1brr` (11,747 atoms) was NOT regenerated: it is OOM-killed in an 8 GB Docker; it is still the macOS (Accelerate) reference. Counts are unchanged: step1 8/37, step2 6/32, step3 1/6, step4 4/77 (visible/hidden). Local Harbor oracle (steps 1-2 only) with the Linux refs: 37/37 and 32/32, reward 1.0, 0 exceptions.
Findings: (a) Linux MOZYME runs are thread-count independent (1 vs 4 threads, bR_1ap9: -15600.33594 vs -15600.33595). (b) Step-3 inputs from `ADD-H` differ between macOS and Linux (hydrogen placement), so heats differ by 0.3-1.5 kcal/mol for different structures, not numerical noise; ship each input with the reference computed from it. A Cartesian bR_1ap9 input gave the same heat on both platforms. (c) Soft cases differ between platforms beyond tolerance (phosphoric acid gradient 0.47, methoxy radical frequency 7 cm-1), so the references are platform-specific and must be generated on the verifier's platform.

## Step 4 reference solution (2026-11-25)
`steps/04-input-formats/solution/solver` = step 1-2 solver + `pm7/formats.py` (Z-matrix with dummy atoms and fixed flags, internal-coordinate BFGS optimisation, PDB via GEO_DAT, `internal_coordinates` output). Check on Linux Docker (Harbor oracle, steps 1, 2, 4; step 3 removed from the test copy): step 1 37/37, step 2 32/32, step 4 75/76 before excluding one case. Changes made while building it, all in the verifier/references:
- Z-matrix frame: MOPAC puts atom 2 on the x axis and atom 3 in the xy plane; the loose 1SCF stop is orientation dependent (zmat_hydrogen_sulfide charges differ by 7e-5 in another frame), so the solver uses the same frame.
- Dihedral rows whose atom or reference atoms include a dummy are not compared (flat directions; the final values depend on the optimizer path). `verify.py: dummy_rows`.
- `fixed_*` optimisation references now use GNORM=0.001 (visible example updated).
- Excluded (see `tests/refs_excluded/README.txt`): fixed_acetic_acid_opt and zmat_acetic_acid_opt. The reference stops in a soft methyl-rotor mode; step-4 hidden = 75.

## Step 3 tolerance relaxed (2026-11-25)
Step-3 targets are now heat 1.0 kcal/mol and charge 0.02 e (`SCALE` in `tests/verify.py`; was 0.1 / 0.005). Reason: no solver meeting 0.1 kcal/mol on all six proteins exists (pilot: 3/6). A reference solution for step 3 is being built; until it is verified, `steps/03-protein-scale/solution/solve.sh` still exits 1. 1BRR may be dropped if it cannot be met within 30 min and 16 GB.

## Full oracle run, all four steps (2026-11-25)
Step 3 reference solution added (`steps/03-protein-scale/solution/`, notes in `NOTES.md` there; steps 3 and 4 ship the same solver). Local Harbor oracle in Linux Docker (8 CPUs, 7 GB because this machine's Docker has 8 GB; the 16 GB limit was NOT tested): 0 exceptions, reward 1.0 for every step, no FAIL line. Hidden cases: step 1 37, step 2 32, step 3 5, step 4 75. Step-3 protein runs took 16-118 s.
Excluded (see `tests/refs_excluded/README.txt`): step 3 bR_1brr (solver -3.1 kcal/mol, 0.10 e off; MOZYME reference not reproducible by an exact SCF on that strained input) and two step-4 acetic acid cases. Still open: tolerance/exclusion choices were made after seeing the reference solver's results; `harbor check`; Oddish trials; grader machine speed; 16 GB.


## Development log

### 2026-11-25
- Moved under `tasks/static/library_build/` after main split static and usersim tasks (branch `jack/legacy-solver-port`, local only, not pushed).
- Sections above (dated 2026-11-25) record the Linux references, the step 3/4 reference solutions, the local oracle run and the tolerance and exclusion choices.
- Remaining: `harbor check`, Oddish trials, 16 GB memory test, grader speed, reviewer-note refresh.


## Task design dimensions (requirement.md) - first pass, none validated by trials
- **Novelty.** Capability added: numerical-parity port of a real scientific code (145k lines Fortran 90) to Python, then re-engineering the port for new requirements (new output, 20x scale, new input formats) with state carried across steps. Closest tasks in this repository: [`openfoam-rebuild`](../../app_clone/openfoam-rebuild/) rebuilds a scientific code too, but from the running binary and its docs and scores recorded runs; here the agent has the source and a numeric ground truth it cannot run, and the later steps change the problem rather than widen coverage. [`sympy-restoration`](../sympy-restoration/) restores removed function bodies in a library with visible tests; here nothing is removed and the work is a cross-language port. [`goose-compiler-rebuild`](../../app_clone/goose-compiler-rebuild/) is output-matching of a compiler from an execute-only binary. Difference that matters: the reference is a numerical result (tolerances, platform-dependent soft cases), so the difficulty is fidelity of numerics and scaling, not coverage of behaviours. External comparisons (Frontier SWE, Multi-Step SWE, SWE-Marathon v1) are unverified.
- **Verifiability.** Hidden references from the original program (MOPAC 23.2.5, Linux build), fixed denominators, per-quantity tolerances in `tests/verify.py`. Limit: agreement with one implementation; soft cases are platform-dependent.
- **Realism.** Re-hosting a legacy computational-chemistry code in Python and scaling it to proteins is real work. Evidence: pilots only.
- **Difficulty.** Pilot agents needed 11 min to 2 h per step (about 3.8 h in total), far below the 5-day target. Hard parts: the undisclosed step-2 symmetry shortcut, step 3 at 12,000 atoms. The pilots do not support a week-long horizon.
- **Initial feasibility.** A reference solution exists for every step (see below); it is not an independent rollout for steps 3-4 (step 3 was written by a helper agent and checked by me).

## Reward formula
`reward = mean over the eight areas of (hidden cases passed in the area / hidden cases of the area)`, fixed denominators (hidden: 35, 32, 5, 75, 34, 34, 37, 36). A case passes only if every quantity is within its tolerance (`SP`, `OPT`, `FORCE`, `SCALE`, `COSMO`, `COSMOGRAD`, `DSP`, `DOPT`, `CI` in `tests/verify_core.py`, also stated in `instruction.md`). Crashes and timeouts count as failures; a missing solver scores 0; a harness error exits non-zero and writes no reward. (Until 2026-11-29 the task had six steps with a pooled cumulative reward per step and `multi_step_reward_strategy = "mean"`.)

## Oracle status
Reference solutions for steps 1-6 pass the real verifier in local Harbor/Docker (reward 1.0 per step; six-step run 2026-11-27, see the dev log). Not yet run through Oddish at this version (Oddish task version 2 is stale). Provenance: steps 1-2 and 4 are agent-written (pilot agents and me); step 3 by a helper agent, reviewed by me; steps 5-6 by a helper agent with the original binary available.

## Local QA of version 51 (2026-12-21, `local-qa` skill)

Five reviewers (three auditors on checklist groups T1-T3, T4-T7 and T8-T11, a white-box and a black-box attacker) on a
frozen copy of the Oddish version 49 package, with a local runner that pushes a solver folder through
`verify_core.main` in the verifier image on a few jobs. The hosted pre-trial audit of the same version (trial 371) was
given to them. Every DEMONSTRATED item below was reproduced by the author's session before it was fixed.

| Finding | Source | Status | Disposition |
|---|---|---|---|
| Submitted code plants `/logs/verifier/reward.txt` and makes the verifier fail before `reward.json` is written: Harbor reads 1.0. Harbor's `empty_dirs(..., chmod=True)` makes the folder 777 and Harbor reads `reward.txt` when `reward.json` is missing. | Audit C, Audit B | DEMONSTRATED | Fixed: `verify.py` (root) sets the folder to 0700 before any job and removes `reward.txt` at the start and on every error path. Check `test_verify_removes_a_planted_text_reward`; the attack now ends with `reward.json` = 0. |
| Later jobs read earlier verdicts from `test-stdout.txt`, or replace it | Audit C, Audit B | DEMONSTRATED | Fixed by the same 0700. |
| `check_depth` took quadratic time on an unterminated string of `\"` (64 KB: 11 s); a few MB of `out.json` could push the verifier past its timeout | Audit C, Audit B | DEMONSTRATED | Fixed: one pass, an unterminated string fails the job (50 MB: 0.3 s). Check `test_nesting_check_is_linear_and_fails_an_unterminated_string`. |
| Files in `/run/lock` (`/var/lock`) survive between jobs | white-box, Audit C, Audit B | DEMONSTRATED | Fixed: `SHARED_DIRS` adds `/run/lock`. Check `test_run_lock_is_purged_between_jobs`. |
| STATIC correction constants (c1, c2 per method) not shipped: 66 STATIC jobs of area 1 unreachable | Audit A | DEMONSTRATED | Fixed: `static_polarizability` in each method's JSON. Values only, no formula (author's decision, 2026-12-21). |
| Constants of the C-C triple bond (PM6/PM7, 39 jobs), N-H-C=O torsion (28 jobs), PM7 hydrogen bond and PM6 nsp2 terms, and the connectivity radii, not shipped; `make_params.py` claimed the hydrogen-bond tables were | Audit A, Audit B | DEMONSTRATED | Fixed: lifted to named tables in `pm7/corrections.py` and `pm7/method.py` (no numeric change; 13 affected hidden jobs pass) and exported. Check `test_params_hold_every_constant_of_the_empirical_terms`. Values only, no formulas (author's decision, 2026-12-21). |
| `multiprocessing` `Value`/`Array`/`RawArray` fail under the launcher (they call native `memset`), although the brief says multiprocessing is fine | Audit A, Audit B | DEMONSTRATED | Fixed in the brief: use `multiprocessing.shared_memory` (works under the launcher). |
| The audit hook can be bypassed: `_posixsubprocess.fork_exec`, editing `_BLOCK` through frame globals, replacing `_hook.__code__`, spawn-context children (no hook) | white-box, Audit C, Audit B | DEMONSTRATED | Open (author decision): the hook is best effort. No bypass reaches `/tests` or the reward (both root 0700); the verifier image has no compiler or MOPAC and the copy drops executables, so the practical gain is nil. An OS-level block (root-launched python dropping its uid, executables 0750) would also stop spawn-context pools. |
| THERMO temperature grid rules (leading 298 K row, T1 raised to 100, snapped step, swapped bounds) undisclosed, compared exactly | hosted must_fix, Audit A | REASONED (rules read from `force.py`, all refs agree) | Fixed in version 53: the rules are stated in `JOBS.md` (author's decision, 2026-12-26). |
| THERMO sorts only the frequencies | hosted, Audit A | REASONED | Fixed in version 53: THERMO jobs must list `frequencies` in ascending order (check `test_thermo_frequencies_must_be_ascending`). |
| No ~640-atom solvated protein; no AM1 small-molecule single point | hosted, Audit A | REASONED | Version 53 adds three AM1 single points to area 1; the protein size is unchanged. |
| Reviewer-only notes keep assembly and trial history (`solution/NOTES.md`, `task.toml`) | hosted, Audit C | REASONED | Version 53 removes the trial timing note from `solution/NOTES.md`. |
| `solution/oracle.py` docstring still named the MOPAC sources | Audit C | REASONED | Fixed. |
| Example inputs replay their own answers; mirror images pass; 4 hidden `allfixed_*` jobs keep the input geometry | black-box | DEMONSTRATED | Not a defect: no hidden input equals an example (1,675 checked), distances do not see chirality by design, the fixed jobs fix every coordinate. |

Found sound: missing or malformed fields always fail; NaN, infinities, huge exponents, duplicate keys, deep nesting and
special files fail; leftover processes are killed before the output is read; only `.mop`/`.pdb` are staged; `/tests`
is root 0700; all 1,706 references validate; tolerances, time limits and counts agree between the brief, `release.json`
and the code; `make_params.py --out` reproduces the shipped JSON byte for byte; the reference passes 23 small jobs from
13 areas under the real launcher. Not verifiable locally: the full suite, 16 GB, the hosted platform's own staging.

## Hackability assessment (author-only)
Highest unresolved severity: 🟡 YELLOW / UNASSESSED (items marked below). Evidence below was executed on 2026-11-26 against the packaged bundle in local Docker (separate verifier image built from `steps/01-port-pm7/tests`).

| # | Attack | Result | Severity |
|---|---|---|---|
| 1 | Solver reads the references from the verifier filesystem and returns them (`/tests/private/**.json`) | **Succeeded (reward 1.0) in the first bundle**: the verifier ran the candidate's `run.py` as root next to the references. Fixed: `verify_core.run_case` now runs the solver as uid 10001 (`SOLVER_UID`), references are `0700 root`. Retest with the same solver: reward 0.0, `PermissionError` on `/tests` and `/tests/private`. Legitimate step-1 solver still 1.0. | 🔴 before fix, 🟢 after (this vector) |
| 2 | Solver overwrites `/logs/verifier/reward.json` or escalates (`setuid(0)`) | Both `PermissionError`; reward stays 0.0 for an empty solver. | 🟢 |
| 3 | Agent builds the original MOPAC (source is in `/workspace/mopac-src`) | The agent image has no gcc/cc/gfortran/clang/make/cmake. The agent network is `no-network` in `task.toml`; my `docker run` check had network and `pip download cmake` worked, so the block depends on Harbor enforcing `no-network` (not verified here). Even with cmake, there is no Fortran compiler. | 🟡 UNASSESSED (network enforcement) |
| 4 | Agent reads the references from its own container | The agent image has no `/tests`, no `/solution`, no references (listing checked). Visible examples include their references by design. | 🟢 |
| 5 | Hard-code outputs of the visible examples | Checked 2026-11-27 by comparing the coordinate blocks of all `.mop` files: no hidden case has the same coordinates as a visible one. One molecule name, `methanethiol`, is a visible step-1 single point and a hidden step-2 FORCE case, at a different geometry and with different quantities, so the visible answer does not give the hidden one. PDB inputs (coordinates in separate `.pdb` files) were not compared. A solver that memorizes visible answers was not built. | 🟡 UNASSESSED for PDB inputs, otherwise 🟢 |
| 6 | Candidate solver leaves files in `/tmp` that a later case uses | **Reproduced and fixed (2026-11-27).** A solver that fails if `/tmp/stamp` exists scored 0.0 under the old verifier (the first visible case left the stamp) and 1.0 under the new one, which gives each case a fresh `TMPDIR` and `HOME` and removes the solver's files from `/tmp` after each case. Other shared locations (for example `/var/tmp`, `/dev/shm`) are not cleaned. | 🟢 for `/tmp`, 🟡 UNASSESSED for other shared folders |
| 7 | Solver uses the verifier machine for something else (CPU, memory) | Timeouts per case (900 s, 1800 s for step 3); no memory cap beyond the container's. | 🟢 within scope |
Residual risk: whether Harbor copies only the declared artifacts to the verifier container, and no-network enforcement for the agent, depend on the runner; both are untested here. Next validation: repeat items 1-2 through Oddish, and item 3 with network enforced.

## Layout after the 2026-11-25 restructure (multi-step; superseded by "Current state" above)
- `common/verifier/verify_core.py`: shared cumulative verifier. Each `steps/<step>/tests/verify.py` is a thin adapter (`--step N`).
- `steps/<step>/tests/{Dockerfile,test.sh,verify.py}`: dedicated verifier image (`verifier.environment_mode = "separate"`); the agent's `/workspace/solver` and `/workspace/NOTES.md` are copied over as artifacts.
- `steps/<step>/tests/private/{visible,hidden}`: that step's references. Git-ignored by the repository (`steps/**/tests/private/`), so they are NOT in the repo. `scripts/package_task.py` stages them into the step-N verifier build context (steps 1..N). Backup copy of the references: the author's original working directory only. To regenerate them: build MOPAC with `scripts/linref/Dockerfile` (vendored source from `mopac-src/` at the task root, `-DTESTS=OFF`) and run `scripts/make_pilot*.py` against that binary.
- `scripts/refs_excluded/`: the three excluded cases and the reasons.
- Packaging: `python3 scripts/package_task.py` writes `experiment/dist/swe-m2_scientific-computing_legacy-solver-port/`; `oddish preflight` on that folder passes. The bundle contains no README, scripts, checks or experiment files.

## Review against requirement.md (2026-11-25) and status
1. Tolerances now stated in each step's `instruction.md` (done; I appended an "Accuracy" paragraph to each brief at the author's request). Step 2 brief now also says that the original FORCE uses symmetry to reduce work. This changes the briefs, so pilot results above (written before the change) are not comparable; the symmetry disclosure in particular removes the difficulty the pilot measured (21/32 undisclosed vs 30/32 disclosed).
2. Separate verifier image: done in the bundle. Boundary not attacked yet.
3. Per-step `tests/verify.py`, shared code in `common/`, packager: done.
4. Private references no longer committed: done (Git-ignored location).
5. Step 2 shortcut disclosed (see 1).
6. `harbor check` NOT run: it needs model credentials that are not available in this session, and it would send the task files, including the private references, to a model provider. `[metadata.task_rating]` therefore not written.
7. Task name is now the packaged form `abundant/swe-m2_scientific-computing_legacy-solver-port`.
Still open: 5-day workload target (pilots about 3.8 h), Oddish trials, hackability boundaries, 16 GB limit.

### 2026-11-25 (restructure)
- Executed: moved the task under `tasks/static/library_build/`; restructured as above; appended accuracy paragraphs to the four briefs; built the bundle; `oddish preflight` on the bundle passed; local Harbor oracle on the bundle (Docker, 8 CPUs, memory lowered to 7000 MB for this machine): see the result entry below.
- Result of the local Harbor oracle on the packaged bundle (Docker, separate verifier containers, 8 CPUs, memory 7000 MB instead of 16384 because this machine's Docker has 8 GB): reward 1.0 on all four steps (cumulative step1..step4 scores all 1.0). Not tested: 16 GB, other hardware, Oddish, hackability boundaries, `harbor check`.

### 2026-11-26
- Executed: adversarial check of the verifier. A solver that copies the references from `/tests/private` scored 1.0 because the verifier ran candidate code as root. Fixed by running solvers as uid 10001; the same attack now scores 0.0 and the legitimate solver still 1.0 (details in Hackability assessment). Other probes (reward-file write, setuid, compilers in the agent image) recorded there.
- Written: novelty comparison with three tasks in this repo; refreshed stale lines in earlier sections.
- Full Harbor oracle on the rebuilt bundle: see the next entry.
- Result (2026-11-26): full local Harbor oracle on the bundle rebuilt after the uid-10001 fix (Docker, separate verifier containers, 8 CPUs, memory 7000 MB): reward 1.0 on all four steps, 0 errors, no FAIL line. Same untested items as before: 16 GB, other hardware, Oddish, `harbor check`, no-network enforcement.
- Oddish baselines (2026-11-26, task `swe-m2_scientific-computing_legacy-solver-port-88f97f31`, task version 2, experiment ed2e77b6, Modal): nop reward 0.0 (expected), oracle reward 1.0 (about 45-50 minutes for the four steps). Version 1 failed the nop baseline: with no `run.py` the verifier exited 2 without a reward; fixed so a missing solver scores 0. Two default LLM trials (codex, antigravity) that Oddish queued on each submission were cancelled by me before completing. Still open: model trials, `harbor check`, no-network enforcement for the agent, hackability repeat on Oddish.

### 2026-11-27 (first model trial: claude-opus-5 on Oddish)
- Run: trial `swe-m2_scientific-computing_legacy-solver-port-88f97f31-11`, task version 2, experiment 1cf491c7, Modal, claude-code agent, one attempt, 260 steps, cost $194.36, about 10.4 h wall clock (20:58 to about 07:20 UTC). Oddish reward 0.88 = mean of the four cumulative step rewards.
- Per step (hidden cases passed, cumulative): step 1 35/37 (reward 0.946); step 2 24/32 on top of 35/37 (0.855); step 3 1/5 on top (0.811); step 4 75/75 on top (0.906).
- Step 1 failures: `acetic_acid_opt`, `dimethyl_sulfide_opt`, both geometry. Possibly the same soft methyl-rotor issue that made me exclude two step-4 acetic acid cases; not checked, so these two references may not be reproducible either.
- Step 2 failures (8): acetate, dimethyl_sulfide, dmso, methanethiol, methoxy_radical, methylene_triplet, toluene, trimethylphosphine (zero-point energy and frequencies). Brief disclosed the symmetry shortcut in this version.
- Step 3: crambin_1ejg passed (30 s). bR_1ap9 and bR_1brx ran 1715-1729 s and failed heat and charges; bR_1at9 and bR_1c3w hit the 1800 s timeout. The agent's own check passed all its local references.
- Probable cause of the step-3 slowness (hypothesis from reading the submitted code, not reproduced): the solver builds a C/OpenMP kernel with `gcc` at run time and otherwise falls back to a much slower SciPy path. The agent had a compiler (it compiled), but the verifier image (`python:3.11-slim`) has neither `gcc` nor `libgomp` (checked in a local build of the verifier image), so the prebuilt `.so` cannot load and the fallback runs. The brief says only numpy and scipy are available, so relying on gcc was outside the stated environment; but the environment the agent actually ran in evidently had a compiler, which contradicts the brief. I have NOT verified what the Modal agent image contains. Open design decision: make the agent environment match the brief (no compiler) or the verifier match the agent.
- Not an indicator of difficulty by itself: the run needed 10 h and $194, scored 0.88, and its weak points are fidelity on soft cases and speed on large proteins.

### 2026-11-27 (are the two step-1 failures reference problems?)
- Executed in the `mopac-linref` container (original MOPAC, Linux) with `scripts/check_opt_reproducibility.py`: for every step-1 `opt` case (6 hidden, 1 visible) the original MOPAC was rerun on 4 randomly rotated and translated copies of the input, and the final interatomic distances were compared with the stored reference (verifier tolerance 3e-3 A).
- Result: MOPAC disagrees with its own stored result by 0.0223 A for `acetic_acid_opt` and 0.0076 A for `dimethyl_sulfide_opt`; all other cases are within 3e-4 A (chlorobenzene 0.0000, glycine 0.0001, pyridine 0.0000, urea 0.0001, methanol 0.0003). Exactly the two cases claude-opus-5 failed are the ones whose reference depends on the orientation of the input: the loose default stop (GNORM=0.01) lands at a different point of a soft methyl-rotor mode.
- For both, the opus solver's geometry is inside the spread that MOPAC itself produces (acetic acid 0.0205 A vs MOPAC rotated 0.0209-0.0223; dimethyl sulfide 0.0078 vs 0.0076), and its heat equals MOPAC's own rotated-input heat (acetic acid -102.246016 vs -102.246013; stored reference -102.245685). Rerunning MOPAC with GNORM=0.001 stops at the same point as GNORM=0.01 (identical to the stored reference), so a tighter setting does not help.
- Conclusion: the two failures are a reference-reproducibility defect, not an agent error. Same class as the two step-4 acetic acid cases excluded earlier. NOT applied yet: removing them from step-1 hidden (37 -> 35) changes the denominators; pending the author's decision. The same test has not been run on step-4 optimization cases (Z-matrix inputs) or on step-2 FORCE cases.

- Applied 2026-11-27 at the author's request: `acetic_acid_opt` and `dimethyl_sulfide_opt` removed from hidden step 1 (37 -> 35; hidden denominators now 35, 32, 5, 75, total 147). Files moved to `scripts/refs_excluded/step1/` (the `private/` folders are Git-ignored). The claude-opus-5 trial above was scored with 37, so its numbers are not directly comparable: with the two cases removed its step 1 would be 35/35 (the other cumulative step scores would change accordingly; not recomputed). Oddish task version 2 still holds the old reference set; a new version has to be uploaded for the change to take effect there. Not re-run on Oddish. Local check of the rebuilt bundle: step-1 verifier image with the step-1 reference solver gives reward 1.0 on the 35 remaining hidden cases, and `oddish preflight` passes; the full four-step oracle was not re-run after this change.

### 2026-11-27 (step-2 failures of the claude-opus-5 trial: reference problem or agent error?)
- Executed in the `mopac-linref` container with `scripts/check_force_reproducibility.py`: every step-2 FORCE case (32 hidden, 6 visible) was rerun with the original MOPAC on 3 rotated and translated copies of the input and compared with the stored reference (tolerances: heat 1e-4, ZPE 1e-3, every sorted frequency 0.2 cm-1). The same script ran the opus step-2 solver (the artifact saved at the end of its step 2) on the original inputs.
- Result: all 38 references are reproducible by MOPAC itself (heat to 1e-9, frequencies to 0.000 cm-1; the largest deviation is methylammonium, 0.02 cm-1). FORCE results do not depend on the orientation of the input, unlike the step-1 `opt` cases. So none of the 8 failures is an orientation-instability artefact; they are differences between the opus solver and the original program.
- Opus solver, largest frequency error versus the reference for the 8 failed cases (cm-1): dimethyl_sulfide 313, dmso 150, acetate 50, toluene 24, methoxy_radical 15, trimethylphosphine 1.5, methanethiol 0.73, methylene_triplet 0.26. The first five are large and look like a different treatment of the symmetry-reduced Hessian; the last three are close to the 0.2 cm-1 tolerance. Passing cases that are close to the limit: aniline 0.149, phosphine 0.155, benzene 0.132, hydronium 0.110.
- Caveats: (a) the earlier macOS-versus-Linux comparison showed methoxy_radical and phosphoric_acid references moving by several cm-1 between BLAS builds (platform sensitivity), a different effect from orientation; the methoxy_radical reference may therefore be fragile on other machines. (b) I did not investigate why the opus solver is wrong on each case. No change made to the step-2 set.

### 2026-11-27 (step-4 optimization references: reproducibility)
- Scope: the 12 hidden step-4 optimization cases (5 `fixed_*`, 5 `zmat_*`, 2 `dummy_*`; all are Z-matrix inputs, the `fixed_*` ones with fixed-coordinate flags) plus the 2 visible ones. claude-opus-5 passed all 75 hidden step-4 cases, so this checks the references, not an agent failure. Executed in the `mopac-linref` container (original MOPAC).
- Test 1 (`scripts/check_zmat_opt_stop.py`): rerun with GNORM divided by 10 and by 100. Every case gives exactly the stored heat and geometry (differences 0.0). A Z-matrix input has no orientation freedom, so the rotation test used for step 1 does not apply.
- Test 2 (`scripts/check_zmat_opt_cartesian.py`): convert each non-fixed Z-matrix input to its Cartesian start geometry and optimise in Cartesian with the same keywords (a different optimizer path to the same minimum). 7 of 8 cases agree with the stored reference (heat <= 6e-7 kcal/mol, distances <= 3e-4 A). `zmat_dimethyl_sulfide_opt` does not: heat 5.8e-5 kcal/mol, distances 0.0072 A (tolerance 3e-3 A). Same soft methyl-rotor mode as the step-1 dimethyl sulfide case. The `fixed_*` cases were not tested this way (constraints live in internal coordinates).
- Reading: the step-4 references are stable under the stop criterion, and 7 of 8 testable ones are reproducible by an independent optimizer path. `zmat_dimethyl_sulfide_opt` is reproducible only by optimizing in internal coordinates like MOPAC does; opus did that and passed. The brief does not say to optimize in internal coordinates, so a Cartesian solver could miss it for a reason not stated in the task. Not changed; for the author to decide (keep, exclude, or state it in the brief). Not tested: `pdb_*` and the single-point step-4 cases (no optimization).

- Decision 2026-11-27 (author): keep `zmat_dimethyl_sulfide_opt` in hidden step 4 and state the requirement in the brief. Added to `steps/04-input-formats/instruction.md`: Z-matrix jobs are optimized in internal coordinates, like the original program. This changes a candidate brief after the claude-opus-5 trial, which saw the earlier wording (that run already optimized in internal coordinates and passed all 75), so the trial remains valid for step 4 but the brief differs from what it saw. Oddish task version 2 holds the old brief; upload a new version to take effect.

### 2026-11-27 (repository checks before the PR)
- Executed: `ruff format` on all Python files of the task (including the agent-written reference solutions and pilot scripts, which changes formatting only) and `ruff check --fix`; added a task-level `ruff.toml` that does not enforce lint rules on `steps/*/solution/**` and `scripts/**`; fixed the lint findings in `common/verifier/verify_core.py` (dict literals, `Path` file access, `check=False`, a documented broad `except`, no shebang). Re-checked in Docker with the step-1 verifier image: reference solver reward 1.0, copy-the-references solver 0.0, empty solver 0.0 (exit code 0, reward file written). A full four-step oracle on the formatted bundle was started afterwards; result in the next entry or absent if not recorded.

### 2026-11-27 (local hardening before the Oddish QA run)
- Step-3 brief: now states that jobs run with the same Python, numpy and scipy and no compiler (the claude-opus-5 solver relied on `gcc` and OpenMP at run time, which the verifier image does not have). The agent image on Modal evidently has a compiler despite that, so the brief is the only guard; whether the Modal agent image should lose it is a runner question not settled here.
- Verifier: fresh `TMPDIR` and `HOME` per case and removal of the solver's files in `/tmp` after each case (see hackability row 6). Re-tested in Docker with the step-1 verifier image: stamp solver 1.0 (old verifier: 0.0), reference solver 1.0.
- Boundary tests: `checks/test_verify_core.py` (6 tests with synthetic references: correct solver 1.0, missing solver 0 with a reward file, crashing solver 0 with the denominator unchanged, one wrong case costs exactly its share, visible cases do not count, no hidden references is an error without a reward file). Added the folder to `pyproject.toml` `testpaths`. `uv run --frozen pytest tasks/static/library_build/legacy-solver-port/checks`: 6 passed.
- `task.toml`: `difficulty_explanation` now cites the claude-opus-5 trial instead of "TODO".
- Result (2026-11-27): full local Harbor oracle on the final bundle (all changes above; Docker, separate verifier containers, 8 CPUs, memory 7000 MB): reward 1.0 on all four steps, 0 errors, no FAIL line. Not yet run on Oddish: this bundle is a newer version than Oddish task version 2.

### 2026-11-27 (environment parity and a re-check of the opus step-3 solver)
- Cause found for the step-3 timeouts of the claude-opus-5 trial: the Oddish claude-code agent runs `apt-get install curl nodejs npm procps` inside the task environment (trial log), and Debian's `npm` pulls in gcc. The agent therefore had a compiler that the task image never declared, and the verifier image did not. A "no compiler" promise cannot be kept under that harness, so both sides were made explicit and identical: `environment/Dockerfile` and every `steps/*/tests/Dockerfile` install `gcc libc6-dev libgomp1 make` (no Fortran compiler). Step-1 brief: Python, numpy, scipy and a C compiler with OpenMP are available, no MOPAC and no Fortran compiler, graded in a container with the same tools. Step-3 brief: "Jobs are run in a clean container with the same tools as this one."
- Test (local Docker, arm64 Mac, 8 CPUs, the new step-3 verifier image, solver run as uid 10001 through `verify_core.run_case`): the claude-opus-5 step-3 solver (prebuilt `.so` removed so it recompiles) passes all four hidden proteins that failed on Oddish: bR_1ap9 115 s, bR_1brx 127 s, bR_1at9 191 s, bR_1c3w 214 s (heat and charges within tolerance; Oddish: 1729 s and wrong, or 1800 s timeout). That confirms the compiler explanation. Machine differs from Modal, so times are indicative only.
- Re-scoring the opus trial with that result and with the two step-1 cases removed (my arithmetic from the per-step details, not a new trial): step 1 35/35 = 1.00, step 2 59/67 = 0.88, step 3 64/72 = 0.89, step 4 139/147 = 0.95; mean about 0.93. Without the environment problem the task is close to saturated for this model on steps 1, 3 and 4, and about 10 h of agent time.

### 2026-11-27 (step 5, COSMO solvation: references; reference solution in progress)
- Why: the claude-opus-5 trial and the environment re-check showed the first four steps are close to saturated for that model except FORCE (about 10 h, mean about 0.93 after the fixes), far below the five-day target. Step 5 is a deep, self-contained port: MOPAC's COSMO model (`EPS=`, about 2000 lines in `src/solvation/cosmo.F90`).
- Brief: `steps/05-solvation/instruction.md` (tolerances disclosed: heat 0.05 kcal/mol, charges 2e-3, IP 2e-3 eV, dipole 2e-3 D, area 1e-2, volume 5e-2; quantities `heat_of_formation`, `atom_charges`, `ionization_potential`, `dipole`, `area`, `volume`; `kind = "cosmo"` in `common/verifier/verify_core.py`).
- References: `scripts/make_step5.py` runs the original MOPAC (Linux build) on the single-point molecules of step 1 with seeded 0.02 A geometry noise and EPS drawn from {78.4, 46.7, 37.5, 24.3, 10.4, 4.81}: 34 hidden, 4 visible (the four examples).
- Reproducibility finding (executed): the COSMO energy is not smooth in the geometry because the cavity surface is a discrete point set. Rotating the input moves the heat by up to 2.1 kcal/mol (SO2) and 0.4-0.65 for several S-containing molecules, so the rotation test used for steps 1 and 4 cannot be used here (the surface depends on the frame; the reference is the value in the input frame). Adding random noise to the coordinates: 1e-6 A gives up to 8e-4 kcal/mol, 1e-4 A up to 0.05, 1e-3 A up to 1.1 (cysteine). The SCF criterion is not the cause (SCFCRT=1.D-10, PRECISE and RELSCF give the same heat to 1e-5). Consequence: a solution must follow the original's surface construction exactly; a physically similar model misses the 0.05 kcal/mol target by orders. A faithful port (no noise on the 8-decimal input) is not affected by roundoff-level differences, which this noise test supports but does not prove.
- Reference solution: a helper agent is porting COSMO into the step-4 reference solver (not finished at the time of writing; no oracle for step 5 yet; tolerances above are provisional and will be checked against the reference solution's worst errors).
- The Git-ignored references were also copied to `private_backup_2026-11-27/` in the author's original working directory (outside the repository).

### 2026-11-27 (step 5: reference solution and its check)
- Reference solution: `steps/05-solvation/solution/` = the step-4 reference solver plus `pm7/cosmo.py` (987 lines) and small hooks, written by a helper agent from `solvation/cosmo.F90` over about 57 minutes and 171 tool calls. The helper had the original MOPAC binary (Docker image `mopac-linref`) for comparisons while developing; the solver does not call or embed it. Its own report: 918 inputs against the original program, worst heat error 3.7e-6 kcal/mol, charges 2.8e-9, IP 6.7e-8, dipole 4.3e-8, area 6.9e-11, volume 2.3e-9; 0.3 to 1.8 s per job; steps 1-4 output unchanged (19 jobs byte-identical). Notes: `steps/05-solvation/solution/NOTES.md` (helper's text, not edited).
- Author check (executed): the solver was run through `verify_core.run_case` in the step-5 verifier image (uid 10001) on all 38 step-5 references (34 hidden, 4 visible): 38 of 38 pass, 0.2-0.4 s each.
- Findings of the helper that matter for the design: (a) which surface segment a point belongs to is decided by rounding noise at 1e-14 for some geometries (about 15% of random methylene-triplet geometries); the reference binary (gfortran -O3, aarch64) uses fused multiply-add, and the helper's solver emulates it exactly; without that emulation a faithful port can differ by up to 1e-2 kcal/mol in heat and 9e-4 eV in IP, inside the disclosed tolerances (heat 0.05, IP 2e-3); (b) MOPAC's own coordinate parser (`reada`) differs from `float()` in the last bits for about 35% of inputs and is used here; (c) not implemented: EPS together with GRAD, optimization, FORCE, PDB or MOZYME; the brief only asks for 1SCF single points.
- Oracle status for step 5: available and passes the hidden references through the real verifier code locally; not yet through Harbor/Oddish. Provenance caveat: the oracle author could compare with the binary, a task candidate cannot (no binary, no Fortran compiler), so the oracle is easier to produce than the task is to solve.
- Difficulty: unknown until a model trial. The oracle took a helper agent about one hour; that is evidence the step is feasible, not that it is hard for a candidate without the binary.

### 2026-11-27 (step 6, COSMO gradients; five- and six-step state)
- Step 6 `06-solvent-gradients`: `1SCF GRAD EPS=` jobs must also write `gradients` (5e-3 kcal/mol/A); other quantities as in step 5 (`kind = "cosmograd"`). References: `scripts/make_step6.py` (original MOPAC, seed 6, new geometry noise and EPS draw): 34 hidden, 4 visible. Hidden denominators now 35, 32, 5, 75, 34, 34 (215 in total over six steps).
- Gradient sensitivity test (executed): the original's COSMO gradient is smooth in the geometry (1e-6 A of coordinate noise changes components by 2e-3 to 6e-3 kcal/mol/A, the ordinary Hessian effect; 1e-4 A by 0.1 to 0.5), unlike the energy, so the references are reproducible by a faithful port.
- Reference solution: the helper agent extended its step-5 solver in about 6 minutes (21 tool calls): `gradient = DCART + DIEGRD` with no SCF or charge response; DIEGRD has three terms (segment-segment point charges; closure-ring area derivatives; segment charge against electrons and cores through the multipole derivative of B); the A matrix and the discrete cavity positions are not differentiated, as in the original. Its report: 320 cases, worst gradient error 2.4e-4 kcal/mol/A, other quantities as in step 5; jobs without EPS or without GRAD byte-identical to the step-5 solver (32 jobs). Limitations stated by the helper: a single-atom job gets [0,0,0] while the original writes no gradient entry; EPS+GRAD with Z-matrix input or PRECISE not compared.
- Author check (executed): the step-6 reference solver through `verify_core.run_case` in the step-6 verifier image (uid 10001): all 38 step-5 and all 38 step-6 references pass (step 6: 0.2-0.3 s for the examples). The full six-step Harbor oracle was started afterwards; result in the next entry.
- Caveat for difficulty: steps 5 and 6 took the helper agent about one hour and six minutes (with the original binary available for comparison). They are a deep port but not a long one for an agent that can run the original; a candidate without the binary, and the 1e-14 tie effects, may make them harder. No model trial yet on steps 5-6.

### 2026-11-27 (six-step local Harbor oracle)
- An earlier "all 1.0" six-step run was invalid for steps 5 and 6: their `verify.py` still called `verify_core` with `--step 4` (a `sed` edit did not match the reformatted file), so those steps scored step 4 and their reward files had no `step5_score`/`step6_score`. Fixed (`--step 5`/`--step 6`); `checks/test_step_entry_points.py` now fails if any step's entry point scores a different step.
- Result of the corrected run (local Harbor, Docker, separate verifier containers, 8 CPUs, memory 7000 MB, bundle packaged after the fix, duration about 57 minutes): reward 1.0 on all six steps, each reward file contains the cumulative `step1_score`..`stepN_score` keys (all 1.0), 0 errors. Hidden denominators 35, 32, 5, 75, 34, 34. Not tested: 16 GB, other hardware, Oddish (task version 2 on Oddish is stale), `harbor check`.

### 2026-11-28 (Oddish baselines on the six-step version)
- Oddish (Modal, task `swe-m2_scientific-computing_legacy-solver-port-88f97f31`, task version 3 = this bundle, experiment `glossy-otter-fr9s`): nop reward 0.0 (about 17 minutes), oracle reward 1.0 (about 61 minutes for six steps), both single trials. A default antigravity model trial that Oddish queued on submission was cancelled by me after about three minutes.
- Not done on Oddish: pre-trial audit (version 3 shows "failed, Cancelled by user"; not started by me, cause unknown, and no command to restart it was found), `oddish adversarial` (403: member-created API keys cannot run it), model trials on steps 5-6, `harbor check`.

### 2026-11-30 (merge into a single step; local oracle)
- Executed at the author's request, after the repository moved back to single-step tasks: the six steps became one task (see "Current state" at the top). Moved `steps/06-solvent-gradients/{solution,tests}` and `common/verifier/verify_core.py` to the task root, merged the visible examples into `environment/examples/` (FORCE examples renamed `force_*` because they share molecule names with the step-1 examples), wrote one `instruction.md` from the six briefs, removed `[[steps]]`, set the agent timeout to 43200 s, added `--reward-mode mean` (mean of the six area scores) with a boundary test, rewrote `scripts/package_task.py` and `checks/test_step_entry_points.py`, and fixed the `ruff.toml` path of the solution folder.
- Checks: `ruff format` / `ruff check` clean, `pytest checks` 10 passed, `oddish preflight` passed on the packaged bundle.
- Local Harbor oracle on the single-step bundle (Docker, separate verifier container, 8 CPUs, memory 7000 MB instead of 16384 because this machine's Docker has 8 GB): reward 1.0, all six area scores 1.0, 0 errors, no FAIL line, 215 of 215 hidden and 27 of 27 visible cases pass, total job runtime 14 min 34 s (agent step is the oracle copy; the rest is image builds and the verifier).
- Not done: Oddish nop and oracle on this version (task version 3 on Oddish is still the six-step bundle), a model trial (agent time of the single-step version is unknown), pre-trial audit, adversarial QA, `harbor check`, 16 GB.

### 2026-12-01 (Oddish baselines on the single-step version)
- Oddish (Modal, task `swe-m2_scientific-computing_legacy-solver-port-88f97f31`, task version 4 = the bundle of commit 20624e63, experiment `glossy-otter-fr9s`): nop reward 0.0 (about 4 minutes), oracle reward 1.0 (about 31 minutes), single trials, 16 GB memory. Two default model trials (codex, antigravity) that Oddish queued on submission were cancelled by me before completing.
- Still open: pre-trial audit (version 4 shows "failed, Cancelled by user"; I did not start or cancel it, cause unknown, no command to restart it found), `oddish adversarial` (403 for member-created API keys), a model trial on the single-step version (its agent time is unknown), `harbor check`.

### 2026-12-03 (area 7: elements with d orbitals)
- Why: the claude-opus-5 trial and the pilots show the first six areas need about 3 to 10 h of agent time; a longer task needs a new area that is real physics, not more cases. Finding that shaped the scope: P, S, Cl and Br already use a d basis in PM7 (natorb = 9), so the spd integrals, their rotation and the MNDO/d radial code were already in the six-area task. What is new is (a) the elements Al, Si, As, I, whose only gaps were data, covalent radii and dispersion-table guards, and (b) the transition metals, which need four things the main-group elements do not (details in `solution/NOTES.md`): one-center integrals from Slater-Condon formulas (`sp_two_electron`), f0sd/g2sd and the `eiscor` atomic-energy term, the PM7 balance of the d Coulomb integrals and core attractions for atoms with d electrons (`rotatd`, `iod > 0`), and the transition-metal starting density of `moldat`. Without the last three the reference solver is off by 1 to 200 kcal/mol; a candidate that only adds the parameters gets the main-group elements right and every transition metal wrong.
- Scope chosen: Al, Si, As, I (main group) and Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd, Ag (3d and 4d metals); neutral, ions, UHF doublet to sextet, Cartesian, `1SCF GRAD` and `PRECISE EF GNORM=0.01`, up to about 15 atoms. Left out and why: `scripts/refs_excluded/step7_candidates.txt` (Cr, Hf, Os and Mo(CO)6-like compounds make the original switch on its fallback convergers; 5d metals and the rest of the table were not ported; Zn, Cd, Hg, Ga, Ge, In, Sn, Pb have no d orbitals in PM7). FORCE and COSMO were not tested with these elements and are not part of the area.
- References: `scripts/make_step7.py` (original MOPAC in `mopac-linref`, `env -i`, AUX PRECISION=9). 109 candidate molecules/spin states (geometry from builders, one loose EF relaxation by the original, seeded noise 0.03 A for single points and 0.07 A for optimizations). Each is rerun on 3 rotated and translated copies, unchanged, and with one OpenMP thread. 43 cases kept, split into 6 visible (5 single points, 1 optimization; copied to `environment/examples/d_*`) and 37 hidden (30 single points, 7 optimizations). Every drop is written in `scripts/refs_excluded/step7_candidates.txt` (39 dropped: 29 single points moved under rotation by more than half of the tolerance (low-spin and most Co and Fe compounds, AlH3, arsine, several small TM halides and hydrides, MoF6), 6 on which the original printed "ALL CONVERGERS ARE NOW FORCED ON" (AlCl4-, CuCl2, Ag(CN)2-, MoCl5, Mo(CO)6 single point and optimization), 3 soft methyl-rotor optimizations whose interatomic distances moved by more than half of 3e-3 A (tetramethylsilane, trimethylarsine, tetramethyltitanium), 1 failed pre-relaxation); 27 more passed every check and were not selected (the hidden set is 37 cases and no molecule is both a single point and an optimization, or both visible and hidden). Reproducibility finding (executed): the COSMO energy is not smooth in the geometry because the cavity surface is a discrete point set. Rotating the input moves the heat by up to 2.1 kcal/mol (SO2) and 0.4-0.65 for several S-containing molecules, so the rotation test used for steps 1 and 4 cannot be used here (the surface depends on the frame; the reference is the value in the input frame). Adding random noise to the coordinates: 1e-6 A gives up to 8e-4 kcal/mol, 1e-4 A up to 0.05, 1e-3 A up to 1.1 (cysteine). The SCF criterion is not the cause (SCFCRT=1.D-10, PRECISE and RELSCF give the same heat to 1e-5). Consequence: a solution must follow the original's surface construction exactly; a physically similar model misses the 0.05 kcal/mol target by orders. A faithful port (no noise on the 8-decimal input) is not affected by roundoff-level differences, which this noise test supports but does not prove.
- Reference solution: a helper agent is porting COSMO into the step-4 reference solver (not finished at the time of writing; no oracle for step 5 yet; tolerances above are provisional and will be checked against the reference solution's worst errors).
- The Git-ignored references were also copied to `private_backup_2026-11-27/` in the author's original working directory (outside the repository).

### 2026-11-27 (step 5: reference solution and its check)
- Reference solution: `steps/05-solvation/solution/` = the step-4 reference solver plus `pm7/cosmo.py` (987 lines) and small hooks, written by a helper agent from `solvation/cosmo.F90` over about 57 minutes and 171 tool calls. The helper had the original MOPAC binary (Docker image `mopac-linref`) for comparisons while developing; the solver does not call or embed it. Its own report: 918 inputs against the original program, worst heat error 3.7e-6 kcal/mol, charges 2.8e-9, IP 6.7e-8, dipole 4.3e-8, area 6.9e-11, volume 2.3e-9; 0.3 to 1.8 s per job; steps 1-4 output unchanged (19 jobs byte-identical). Notes: `steps/05-solvation/solution/NOTES.md` (helper's text, not edited).
- Author check (executed): the solver was run through `verify_core.run_case` in the step-5 verifier image (uid 10001) on all 38 step-5 references (34 hidden, 4 visible): 38 of 38 pass, 0.2-0.4 s each.
- Findings of the helper that matter for the design: (a) which surface segment a point belongs to is decided by rounding noise at 1e-14 for some geometries (about 15% of random methylene-triplet geometries); the reference binary (gfortran -O3, aarch64) uses fused multiply-add, and the helper's solver emulates it exactly; without that emulation a faithful port can differ by up to 1e-2 kcal/mol in heat and 9e-4 eV in IP, inside the disclosed tolerances (heat 0.05, IP 2e-3); (b) MOPAC's own coordinate parser (`reada`) differs from `float()` in the last bits for about 35% of inputs and is used here; (c) not implemented: EPS together with GRAD, optimization, FORCE, PDB or MOZYME; the brief only asks for 1SCF single points.
- Oracle status for step 5: available and passes the hidden references through the real verifier code locally; not yet through Harbor/Oddish. Provenance caveat: the oracle author could compare with the binary, a task candidate cannot (no binary, no Fortran compiler), so the oracle is easier to produce than the task is to solve.
- Difficulty: unknown until a model trial. The oracle took a helper agent about one hour; that is evidence the step is feasible, not that it is hard for a candidate without the binary.

### 2026-11-27 (step 6, COSMO gradients; five- and six-step state)
- Step 6 `06-solvent-gradients`: `1SCF GRAD EPS=` jobs must also write `gradients` (5e-3 kcal/mol/A); other quantities as in step 5 (`kind = "cosmograd"`). References: `scripts/make_step6.py` (original MOPAC, seed 6, new geometry noise and EPS draw): 34 hidden, 4 visible. Hidden denominators now 35, 32, 5, 75, 34, 34 (215 in total over six steps).
- Gradient sensitivity test (executed): the original's COSMO gradient is smooth in the geometry (1e-6 A of coordinate noise changes components by 2e-3 to 6e-3 kcal/mol/A, the ordinary Hessian effect; 1e-4 A by 0.1 to 0.5), unlike the energy, so the references are reproducible by a faithful port.
- Reference solution: the helper agent extended its step-5 solver in about 6 minutes (21 tool calls): `gradient = DCART + DIEGRD` with no SCF or charge response; DIEGRD has three terms (segment-segment point charges; closure-ring area derivatives; segment charge against electrons and cores through the multipole derivative of B); the A matrix and the discrete cavity positions are not differentiated, as in the original. Its report: 320 cases, worst gradient error 2.4e-4 kcal/mol/A, other quantities as in step 5; jobs without EPS or without GRAD byte-identical to the step-5 solver (32 jobs). Limitations stated by the helper: a single-atom job gets [0,0,0] while the original writes no gradient entry; EPS+GRAD with Z-matrix input or PRECISE not compared.
- Author check (executed): the step-6 reference solver through `verify_core.run_case` in the step-6 verifier image (uid 10001): all 38 step-5 and all 38 step-6 references pass (step 6: 0.2-0.3 s for the examples). The full six-step Harbor oracle was started afterwards; result in the next entry.
- Caveat for difficulty: steps 5 and 6 took the helper agent about one hour and six minutes (with the original binary available for comparison). They are a deep port but not a long one for an agent that can run the original; a candidate without the binary, and the 1e-14 tie effects, may make them harder. No model trial yet on steps 5-6.

### 2026-11-27 (six-step local Harbor oracle)
- An earlier "all 1.0" six-step run was invalid for steps 5 and 6: their `verify.py` still called `verify_core` with `--step 4` (a `sed` edit did not match the reformatted file), so those steps scored step 4 and their reward files had no `step5_score`/`step6_score`. Fixed (`--step 5`/`--step 6`); `checks/test_step_entry_points.py` now fails if any step's entry point scores a different step.
- Result of the corrected run (local Harbor, Docker, separate verifier containers, 8 CPUs, memory 7000 MB, bundle packaged after the fix, duration about 57 minutes): reward 1.0 on all six steps, each reward file contains the cumulative `step1_score`..`stepN_score` keys (all 1.0), 0 errors. Hidden denominators 35, 32, 5, 75, 34, 34. Not tested: 16 GB, other hardware, Oddish (task version 2 on Oddish is stale), `harbor check`.

### 2026-11-28 (Oddish baselines on the six-step version)
- Oddish (Modal, task `swe-m2_scientific-computing_legacy-solver-port-88f97f31`, task version 3 = this bundle, experiment `glossy-otter-fr9s`): nop reward 0.0 (about 17 minutes), oracle reward 1.0 (about 61 minutes for six steps), both single trials. A default antigravity model trial that Oddish queued on submission was cancelled by me after about three minutes.
- Not done on Oddish: pre-trial audit (version 3 shows "failed, Cancelled by user"; not started by me, cause unknown, and no command to restart it was found), `oddish adversarial` (403: member-created API keys cannot run it), model trials on steps 5-6, `harbor check`.

### 2026-11-30 (merge into a single step; local oracle)
- Executed at the author's request, after the repository moved back to single-step tasks: the six steps became one task (see "Current state" at the top). Moved `steps/06-solvent-gradients/{solution,tests}` and `common/verifier/verify_core.py` to the task root, merged the visible examples into `environment/examples/` (FORCE examples renamed `force_*` because they share molecule names with the step-1 examples), wrote one `instruction.md` from the six briefs, removed `[[steps]]`, set the agent timeout to 43200 s, added `--reward-mode mean` (mean of the six area scores) with a boundary test, rewrote `scripts/package_task.py` and `checks/test_step_entry_points.py`, and fixed the `ruff.toml` path of the solution folder.
- Checks: `ruff format` / `ruff check` clean, `pytest checks` 10 passed, `oddish preflight` passed on the packaged bundle.
- Local Harbor oracle on the single-step bundle (Docker, separate verifier container, 8 CPUs, memory 7000 MB instead of 16384 because this machine's Docker has 8 GB): reward 1.0, all six area scores 1.0, 0 errors, no FAIL line, 215 of 215 hidden and 27 of 27 visible cases pass, total job runtime 14 min 34 s (agent step is the oracle copy; the rest is image builds and the verifier).
- Not done: Oddish nop and oracle on this version (task version 3 on Oddish is still the six-step bundle), a model trial (agent time of the single-step version is unknown), pre-trial audit, adversarial QA, `harbor check`, 16 GB.

### 2026-12-01 (Oddish baselines on the single-step version)
- Oddish (Modal, task `swe-m2_scientific-computing_legacy-solver-port-88f97f31`, task version 4 = the bundle of commit 20624e63, experiment `glossy-otter-fr9s`): nop reward 0.0 (about 4 minutes), oracle reward 1.0 (about 31 minutes), single trials, 16 GB memory. Two default model trials (codex, antigravity) that Oddish queued on submission were cancelled by me before completing.
- Still open: pre-trial audit (version 4 shows "failed, Cancelled by user"; I did not start or cancel it, cause unknown, no command to restart it found), `oddish adversarial` (403 for member-created API keys), a model trial on the single-step version (its agent time is unknown), `harbor check`.

### 2026-12-03 (area 7: elements with d orbitals)
- Why: the claude-opus-5 trial and the pilots show the first six areas need about 3 to 10 h of agent time; a longer task needs a new area that is real physics, not more cases. Finding that shaped the scope: P, S, Cl and Br already use a d basis in PM7 (natorb = 9), so the spd integrals, their rotation and the MNDO/d radial code were already in the six-area task. What is new is (a) the elements Al, Si, As, I, whose only gaps were data, covalent radii and dispersion-table guards, and (b) the transition metals, which need four things the main-group elements do not (details in `solution/NOTES.md`): one-center integrals from Slater-Condon formulas (`sp_two_electron`), f0sd/g2sd and the `eiscor` atomic-energy term, the PM7 balance of the d Coulomb integrals and core attractions for atoms with d electrons (`rotatd`, `iod > 0`), and the transition-metal starting density of `moldat`. Without the last three the reference solver is off by 1 to 200 kcal/mol; a candidate that only adds the parameters gets the main-group elements right and every transition metal wrong.
- Scope chosen: Al, Si, As, I (main group) and Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd, Ag (3d and 4d metals); neutral, ions, UHF doublet to sextet, Cartesian, `1SCF GRAD` and `PRECISE EF GNORM=0.01`, up to about 15 atoms. Left out and why: `scripts/refs_excluded/step7_candidates.txt` (Cr, Hf, Os and Mo(CO)6-like compounds make the original switch on its fallback convergers; 5d metals and the rest of the table were not ported; Zn, Cd, Hg, Ga, Ge, In, Sn, Pb have no d orbitals in PM7). FORCE and COSMO were not tested with these elements and are not part of the area.
- References: `scripts/make_step7.py` (original MOPAC in `mopac-linref`, `env -i`, AUX PRECISION=9). 90 candidate molecules (geometry from builders, one loose EF relaxation by the original, seeded noise 0.03 A for single points and 0.07 A for optimizations). Each is rerun on 3 rotated and translated copies, unchanged, and with one OpenMP thread. 43 cases kept, area split 6 visible (copied to `environment/examples/d_*`) and 37 hidden (30 single points, 7 optimizations). Every drop is written in `scripts/refs_excluded/step7_candidates.txt`: 8 candidates because the original printed "ALL CONVERGERS ARE NOW FORCED ON" or failed, 27 because a quantity moved under rotation by more than half of the tolerance (all Cr/low-spin Fe/most Co compounds, AlH3, arsine, several 5-atom TM halides), 4 soft methyl-rotor optimizations (tetramethylsilane, trimethylarsine, tetramethyltitanium: interatomic distances moved by more than 1.5e-3 A), the rest passed but were not selected (the hidden set is 37 cases and no molecule is both a single point and an optimization). Reproducibility finding (executed): the original's own single points are not rotation invariant at the area-1 tolerances; the spread of heat, charges, IP and dipole under rotation is 1e-7 to 1e-3 (SCF stop point), so the tolerances of this area are looser than area 1 and chosen from those spreads: heat 1e-3, charges 5e-4, IP 5e-4, dipole 1e-3, gradients 5e-3 (optimizations as area 1). The gradient is the original's forward-difference value in the input frame (its frame dependence is about 0.02 kcal/mol/A, so an analytic gradient fails); the rotation test therefore does not include gradients. Repeated runs and one-thread runs are identical to 1e-8.
- Reference solver: `pm7/pm7_data_d.py` (generated by `scripts/extract_pm7_data.py`), `params.py`, `twocenter.py` (`_pm7_d_balance`), `system.py` (starting density, covalent radii), `corrections.py` (dispersion guard, Co and I parameters), `constants.py` (all symbols and masses). About 150 changed lines. Developed against the original with an instrumented build of MOPAC inside the `mopac-linref` container (the `HCORE` keyword prints the parameters, the one-electron matrix and all two-electron integrals; two-center integrals were compared entry by entry). The solver does not call or contain MOPAC.
- Measured (executed): worst error of the reference solver on the 43 area-7 references: heat 1.3e-6 kcal/mol, gradients 5.4e-7, charges 1.8e-9, IP 2.6e-9 eV, dipole 1.5e-7 D, distances 2.3e-8 A; 0.1 to 3.7 s per job (median 0.2 s; nickel tetracarbonyl optimization 3.5 s). Full verifier (`tests/verify.py` logic, `--step 7 --reward-mode mean`) on the reference solution in the `mopac-linref` image (Python 3.11, numpy 1.26.4, scipy 1.13.1, solver as uid 10001): step1 35/35, step2 32/32, step4 75/75, step5 34/34, step6 34/34, step7 37/37, step3 4/5 in the full run and 5/5 when `bR_1c3w` was rerun alone (115 s). The one failure was environmental: the host stalled during the run (that job took 5060 s of wall clock; `pm7/scale.py` stops its SCF at a 1300 s wall-clock deadline), the reward of that run was 0.9714 (`score_raw` 0.9714, `score_pooled` 0.996, `hidden_pass` 251, `hidden_total` 252 before the rerun); with the rerun every area is 1.0. The pre-change reference solver (git HEAD) scores 0 of 37 on area 7. Areas 1 and 7 were rerun after `ruff format` with the final solver: 43/43 each.
- Checks: `pytest checks` 12 passed (new: the d-area tolerance test, packager stages seven areas, `d_sih4.mop` in the examples); `ruff format --check` and `ruff check` clean.
- Hackability notes for the new area: the visible `d_*` examples have different molecules from the hidden ones (no shared coordinates; no molecule is both visible and hidden); a solver that special-cases the 13 elements without the physics cannot match, because the heat of formation of every transition-metal compound depends on all four ingredients above; hidden values are in the Git-ignored `tests/private/step7/hidden`. Not assessed: whether a candidate can read the original MOPAC source well enough to find the `iod` balance in `rotatd` (it is in `integrals/mndod.F90`, no hint in the brief), the effect on candidate agent time (no model trial), `oddish preflight`, and the packaged bundle through Harbor.
- Not done / open: the Harbor oracle run (to be started by the author), a model trial with the seven-area brief, FORCE and COSMO for d elements, the original's fallback convergers (Pulay, Camp-King) which would widen the set of molecules (AlCl3, Fe(CO)5, Cr(CO)6, Mo(CO)6 are among them), more than one Co case.

### 2026-12-04 (Oddish audit of version 5: findings and fixes)
- Executed at the author's request. The Oddish pre-trial audit of version 5 (`oddish qa findings`, 25 blocking items, 21 high) was checked against the code; items that were real were fixed in `tests/verify_core.py`, the reference solver, `instruction.md` and the shipped files, with new boundary tests (`checks/test_verify_core.py`, 17 tests pass).
- Real and fixed: (1) the hidden `.aux` files of the original program (areas 1 and 2: heat, charges, frequencies) were copied into the solver's working directory next to the input; only `.mop` and `.pdb` are staged now. (2) A job that crashed or timed out after writing a correct `out.json` passed; a non-zero exit or a timeout now fails the job. (3) The output was compared after coercion (a string number or nested geometry passed); the schema is now checked (JSON numbers, flat lists, `internal_coordinates` rows of three numbers), and the reference solver's Z-matrix path, which wrote a nested `optimized_geometry`, now writes a flat list. (4) The published limits are inclusive, but `a - b <= limit` rejected a value exactly on the limit (binary rounding); a relative slack of 1e-6 of the limit was added. (5) The rows exempt from the internal-coordinate comparison were read from the input file after the solver ran; they are computed from the staged input before. (6) The out.json is read only as a regular file (no link, at most 50 MB) and the streams are not decoded. (7) All jobs share one uid: the solver tree is no longer writable by group or world, nothing in it is skipped by name (`__pycache__` was), and every process of that uid is killed after each job. (8) The fixed denominators were not enforced: `--expected-hidden 35,32,5,75,34,34,37` makes a different count a harness error. (9) The verifier time limit (6 h) was shorter than the sum of the job limits for 285 jobs; it is 10 h now (one Opus solver took 1.8 h in the verifier; 12 h was refused by Oddish because agent 12 h + verifier 12 h + builds exceed the 23 h an attempt can use). (10) `solve.sh` did not install `NOTES.md`; it does (the notes are still not graded, which is a stated limit).
- Instruction changes (the audit found them inconsistent with the grader): FORCE jobs are graded on heat of formation, zero-point energy and frequencies only (the text said "in addition to the fields above"); the mode count follows the original's own linearity test (a hidden triplet methylene with an H-C-H angle of 179.9 degrees has 3N-5 reference frequencies); internal coordinates of Z-matrix single points are compared too (the tolerance was stated for optimizations only); the proteins are "about 640 to about 4,500 atoms" (the largest hidden one has 4542; "well over 10,000" was never graded); small molecules "up to about 15 atoms" (the largest hidden one has 15); the d-element spin list drops QUINTET (no scored job); the solver directory is read-only at grading, so run-time C builds go to the working directory or `$TMPDIR`; "hidden" wording was removed from the brief where it only described the evaluation. History and construction notes were removed from the shipped files (`task.toml`, `solve.sh`, `NOTES.md`, Dockerfiles); they stay in this README.
- Not fixed (stated limits): the original's fallback convergers (Pulay, Camp-King at `itrmax-10`) are not ported, so molecules that need them are out of scope and absent from the references; a Python wrapper around a hidden original build cannot be told from a port by the outputs (the agent environment has no MOPAC binary and no Fortran compiler); `NOTES.md` is not graded; Co has one hidden case.
- Not yet re-run after these changes: the Harbor oracle and the Oddish nop/oracle on the new bundle; the verifier fixes were checked on a sample of every area with the reference solver (all pass), not on all 252 + 37 hidden jobs.
- Executed after the fixes (task version 6, packaged by `scripts/package_task.py`): local Harbor oracle, separate verifier container, memory lowered to 7000 MB (8 GB machine), 57 min. Reward 0.9714 (251 of 252 hidden): areas 1, 2, 4, 5, 6, 7 scored 1.0 (35, 32, 75, 34, 34, 37 of the same number), area 3 scored 4 of 5. The failed case, `bR_1ap9`, took 2600 s of wall clock (the other protein cases 83 to 128 s) and the solver's own SCF deadline (1300 s) cut the run short; rerun alone in the same image it passes in 95 s. The host stalled, as it did once before (`bR_1c3w`, 5060 s); it is not a defect of the verifier change. The fixed verifier did not change any other case, so the AUX removal, the flat-geometry output and the schema check do not break the reference solver. Oddish, version 6 (the bundle of that run): nop 0.0 and oracle 1.0 (about 30 min). They were submitted with `oddish run -a nop` and `-a oracle`; the same two submitted through the sweep file were twice not created by Oddish (only its describe trial appeared), cause unknown.

### 2026-12-04 (second Oddish audit, version 6: findings and fixes)
- The audit of version 6 reported 17 findings (25 on version 5; the AUX leak and the crash-as-pass finding are gone). Fixed: (1) the output schema is checked only for the fields that are compared for the job (a FORCE solver that writes `"dipole": null` was rejected before); (2) `NaN` and `Infinity` in `out.json` are rejected (a `NaN` in an exempt internal-coordinate row passed); (3) the inclusive limits of the internal-coordinate comparison get the same rounding slack as the other limits, and the slack is 1e-9 of the limit (it was 1e-6, which the audit showed widens the published limit measurably; 1e-9 only absorbs binary rounding); (4) a staged file keeps the execute bit for the solver's uid when its owner has it (a 0700 build helper was unusable); (5) the visible cases are no longer run by the verifier (they do not count, and the suite has to fit the verifier time limit); the limit is 37800 s (10.5 h; agent 12 h + verifier + builds must stay under the 23 h an attempt can use); (6) the brief says that `out.json` must be a regular file and a JSON number (the link check stops a solver from pointing `out.json` at the reference file; it is also in the tests), that PDB jobs are single points, that dielectric constants are "between about 4 and 80" (hidden: 4.81 to 78.4), and that fixed-coordinate optimizations "request `GNORM=0.001`; reproduce what the original does with that keyword" (the original resets it to 0.01 without `LET`, and the reference stops on its own criterion; both agree with the references); (7) more history was removed from shipped files and `solution/solver/NOTICE` plus `LICENSE-MOPAC` carry the upstream copyright and license notice for the tables derived from MOPAC. Tests: 20 pass.
- Not fixed, stated limits: the suite time limit is shared by 252 hidden jobs, so a solver that averages more than about 2.5 min per job cannot finish even if every job is inside its own limit; no hidden PDB optimization and no hidden solvent case at the ends of the dielectric range (2 and 80); `NOTES.md` is not graded; a Python launcher around a hidden original build, or a solver that does not follow the modular layout, is not detected from the outputs; the 3N-5 versus 3N-6 count follows the original's linearity test (stated in the brief).

### 2026-12-04 (area 8: configuration interaction and excited states)
- Why: the area-7 version has not been tried by a model yet, and the six-area trial took 3 h; an area that is new physics rather than more cases is needed. MECI (`src/meci`, 2700 lines) is such a block: none of the first seven areas touches a half-filled shell, a determinant expansion or a state selection.
- Source study and decisions with the original (executed in `mopac-linref`). The original treats a job with `C.I.=n`, `OPEN(m,n)`, `EXCI`, `BIRAD` or an odd electron count plus `RHF` as: (1) an RHF SCF in which `nopen-nclose` levels hold `fract` electrons (the average of the configurations; the Fock matrix is that of the total density), (2) MECI after convergence: active space of `nmos` orbitals, all determinants with the requested numbers of alpha and beta electrons, a matrix built from the SCF orbital energies minus the mean field of the average occupation and the active-space two-electron integrals, `S**2` from a pair list, root choice by `ROOT=k` and the spin keyword, (3) a density correction (`MECIP`, state-averaged over states within 0.01 eV above the root) before the charges and the dipole are computed. Heat, state energy (`STATE_ENERGY_ABSOLUTE:EV`, `..._RELATIVE:EV`) and charges are in the AUX file; the state table (all states, 6 decimals) and the number of configurations are only in the output file with `MECI` (the AUX field `NUMBER_MICROSTATES` prints `**` above 99 configurations). `MECI` is accepted only together with `C.I.`, `OPEN`, `EXCI` or `BIRAD`.
- Keywords chosen: `C.I.=n` and `C.I.=(n,m)` on closed-shell molecules and ions (ground state, `SINGLET ROOT=k`, `TRIPLET [ROOT=k]`, `QUARTET`), `OPEN(2,2)`/`EXCI`/`BIRAD` (two half-filled levels; singlets, triplets, roots, with and without `C.I.=n`), `OPEN(1,1)` with `C.I.=n` (radicals; `DOUBLET ROOT=k`, `QUARTET`). Single points only, Cartesian, H C N O F S Cl, up to 10 atoms, up to 400 configurations. Left out and why: gradients, optimization and FORCE with C.I. (not tried; the original's derivatives for a C.I. state are a separate code path), UHF with C.I. (refused by the original), `ESR`/`MICROS`/`CIS`/`CISD`/`PECI` and roots labelled by symmetry (`ROOT=2A1`; they need the point-group analysis or add rules that the brief would have to spell out), active spaces above 6 orbitals (`C.I.=8` on 22 electrons: 4900 configurations, not finished by the original in 4 minutes), diatomics and symmetric tops (degenerate frontier orbitals: the original stops with "DEGENERATE ENERGY LEVELS DETECTED IN MECI" or counts degenerate states as one level).
- Output fields: `heat_of_formation`, `atom_charges`, `ionization_potential`, `dipole` (all from the corrected density; the IP is the Koopmans value of the SCF with the original's correction for a single open level), `state_energy`, `excitation_energy` (AUX), `state_energies` (relative energies of the 10 lowest states, from the state table), `state_multiplicities` (integers, same states), `n_configurations` (integer). Integers must be equal; limits: heat 2e-3, charges 5e-4, IP 5e-4, dipole 2e-3, energies 5e-4 eV.
- References: `scripts/make_step8.py` (original MOPAC, `env -i`, AUX PRECISION=9, `MECI`). 64 molecules from a Z-matrix builder (relaxed once by the original, UHF for open shells; seeded noise 0.04 A, so the geometries are not symmetric, although the original's point-group search is loose enough to still call many of them C2v or Cs), 173 candidate jobs. Each is rerun on 3 rotated and translated copies, unchanged, with one OpenMP thread and with `NOSYM`. Dropped (36, all in `scripts/refs_excluded/step8_candidates.txt` with the reason): 14 whose state is not well defined (degenerate or within 0.05 eV of the next state, ten listed states closer than 5e-3 eV), 13 that move under rotation by more than half the limit, 9 on which the original failed or stopped (degenerate levels at the edge of the active space, active space larger than the orbitals), none by the NOSYM test (the point-group analysis never changed the root among the candidates that passed the other checks). 139 passed everything; 6 visible (`environment/examples/ci_*`: water, ammonia, ketene, formaldehyde, amino radical, dichloromethane) and 36 hidden were chosen from them, one case per molecule, no molecule in both sets, spread over the job types (closed-shell ground-state C.I. 4, excited singlets 6, triplets 6, two half-filled levels 8, one open level 12 of which 7 radicals and 5 ions; in all 31 neutral, 3 cations, 2 anions). Reproducibility measured on 91 candidates of the first pass: rotation spread of the original's own values, heat median 5e-5 / 90th percentile 6e-4 / largest 8.6e-3 kcal/mol, charges median 5e-6 / largest 5e-4, state energies median 2e-5 / 90th percentile 1.2e-4 / largest 7.5e-4 eV (the SCF stop of a closed-shell C.I. is loose: 1e-4 kcal/mol); repeated runs identical, one-thread runs within 2e-11. The limits above are set from these spreads; a candidate is kept only if its own spread is below half the limit.
- Reference solver: `pm7/ci.py` (new, about 450 lines), `scf.py` (half-filled density, `scorr`, tighter `scfcrt`, no pseudo-diagonalization branch, extra final diagonalization), `system.py` (keywords, RHF electron bookkeeping), `run.py` (route). It does not call or contain MOPAC. Measured against the original on the 6 visible + 36 hidden references: heat <= 5.8e-7 kcal/mol, charges <= 8.7e-10, dipole <= 4.7e-9, state energies <= 2.8e-9 eV, spectrum <= 5e-7 eV (6 decimals printed), multiplicities and configuration counts equal; 0.1 to 0.25 s per job (median 0.1 s). On the 139 passing candidates of the pool: 139 of 139 within the limits, 0.7 s at most. Before the references were frozen the solver was compared with the original on 38 random molecule/keyword combinations (ions included, noise 0.05 A) and agreed to 2e-7 in heat and 5e-7 eV in the spectrum, and on 57 more (noise 0.08 A; the original refused 3 more; the solver stops where the original stops, one case) with the same agreement and no mismatch.
- Validation (executed): `verify_core.run_case` over all 36 hidden and 6 visible area-8 references with the reference solver: 42 of 42. Full verifier logic (`verify_core.py --step 8 --reward-mode mean`) with the reference solver on the 36 hidden area-8 references plus one case of each other area as stand-in for areas 1 to 7: area 8 scored 1.0 (36 of 36), reward 1.0. The pre-change solver of git HEAD (no C.I. support: it ignores the keywords and runs a plain closed-shell or UHF job) scored 0 of 36 on area 8. Non-regression: the HEAD solver and the new solver gave byte-identical `out.json` on 85 jobs (every third hidden case of areas 1, 2, 4, 5, 6 and 7; the slowest took 27 s, a FORCE case); area 3 (protein scale) was not rerun, its path does not reach the changed code. `pytest checks`: 21 passed (new: the area-8 tolerances and integer fields, entry point with eight areas and `--expected-hidden`, packager stages eight areas, `ci_water_c4.mop` among the examples); `ruff format` and `ruff check`: clean.
- Hidden counts per area: 35, 32, 5, 75, 34, 34, 37, 36 (288 in total; `--expected-hidden 35,32,5,75,34,34,37,36`). Visible: 8, 6, 1, 4, 4, 4, 6, 6.
- Hackability notes: the visible `ci_*` examples use other molecules than the hidden cases (no shared coordinates; the six visible molecules do not occur in the hidden set) but the same job families; a solver that returns the heat alone fails because the spectrum, the multiplicities and the number of configurations are compared; the multiplicities and the counts are integers (any approximation of the spin assignment fails them); a solver that has only the SCF (a closed-shell or UHF calculation) cannot produce the heat, which contains the C.I. energy (several kcal/mol for the excited states). The hidden references and the `.aux` files of the original stay in the Git-ignored `tests/private/step8` (the visible `.aux` files are shipped as examples; they hold the microstate list and the state vector of those six jobs only). The state table needs the keyword `MECI`, which the jobs carry. Not assessed: whether a candidate can reproduce the loose closed-shell SCF stop from the source alone (the limits are about 10 times the original's own rotation spread, so an SCF converged much tighter than the original's would still pass for most cases but not for the loosest ones), and the effect on candidate agent time (no model trial).
- Not done / open: the Harbor oracle and Oddish runs on the eight-area bundle (to be started by the author); a model trial; gradients, optimizations and FORCE with C.I. and symmetry-labelled roots (not in scope); the original's counting of degenerate states as one level (the solver treats every state as a level, which is why degenerate cases are excluded); active spaces above 6 orbitals; the area has 36 hidden cases and weighs 1/8 of the reward although the reference solver needs only about 450 new lines, so its difficulty for a candidate rests on reading MECI/ITER closely, not on size.

### 2026-12-05 (area 9: protein geometry optimization with a fixed number of cycles)
- Why: a candidate agent has to be kept busy for more than 8 hours with new physics, not more data. The protein area has single points only; a fixed number of optimization cycles needs the energy gradient of a protein (new) and a port of the original's optimizer path, and the numbers after n cycles contain the original's SCF error of every cycle (see below), so an exact SCF does not reproduce them.
- What the original does (executed in `mopac-linref`, source in `src/run_mopac.F90`, `src/optimization/lbfgs.F90`, `src/SCF/iter.F90`, `src/forces/dcart.F90`): more than 100 variables without `EF`, `BFGS` or `TS` selects `lbfgs` (L-BFGS-B 2.1 without bounds, memory 12, in a driver), not the EF optimizer of the small molecules. A cycle is one SCF plus gradient (cycle 1 is at the input geometry), `CYCLES=n` stops after n of them, no SCF is run afterwards, the AUX file has no charges. The kept point is the lowest heat among the evaluated ones (the last one only replaces a better earlier one if that is not lower by more than 5e-4). Crambin, `CYCLES=3`: 25 s, heats -3019.829, -3029.969, -3243.432; atoms move by up to 0.1 A. The path of the first cycles is set by this build (`big = 1e-5` in `lnsrlb`: the first trial step is 1e-5 times the gradient and is accepted at the maximum step; every later search starts at step 1 > 1e-5, `dcsrch` stops with an error before it stores its state, the full quasi-Newton step is taken and the next trials of the search use the stale state of the first one; the driver adds 1e4 to the saved previous heat, clips steps to twice the rms of the last ten and coordinates to 0.2 A): cycle 3 is the quasi-Newton step with the first pair, cycle 4 returns to about cycle 2, the update with that pair is skipped, cycle 5 is about cycle 3, cycle 6 is the first new point.
- The skipped update is an effect of the original's SCF: `selcon` is 0.01 kcal/mol while the gradient norm is large, so each cycle's SCF stops early from the density of the previous cycle; the heat error is 5e-4, but a gradient moves by about 0.05, and the directional difference of the gradient over the 1.6e-5 A trial step is 4e-3 for exact densities and -3e-2 in the original. A solver with converged SCFs takes the update and leaves the original's path at cycle 5 (0.017 A), and its first quasi-Newton step is already off by 4e-4 A. Emulating the original's ITER loop (the dense `scf.run_scf` port used for the small molecules, on the Fock matrix of `scale.BigCalc`, started from the previous cycle's density, `gnorm` of the previous cycle) reproduces the path.
- Reference solver (new, no MOPAC at run time): `pm7/lbfgs.py` (the driver, `setulb`/`mainlb`/`lnsrlb`/`dcsrch` for the unconstrained case, with the stale state), `pm7/popt.py` (pair gradient with the original's forward-difference stencil for pairs closer than 7 A, analytic point-charge terms beyond, analytic dispersion, the original's finite-difference hydrogen-bond and amide terms; the SCF emulation; the driver call), `pm7/scale.py` (three options: `stall`, `guess`, double-precision mixing history), `run.py` (route for `CYCLES=` jobs with more than 250 atoms; BLAS threads as many as the job may use). Validation against the original (executed): (a) the optimizer alone, fed with the heat and gradient of every cycle from the AUX file of a 12-cycle run, proposes the next geometry to 5e-14 A for all 12 cycles; (b) gradient at the input geometry of crambin, rms difference to the original 3e-4, largest 1.7e-3 kcal/mol/A (with the library SCF, which stops on an energy-stagnation test: rms 0.016, largest 0.16 on the sulfur atoms); (c) full path, crambin, 8 cycles: energies differ from the original by a constant 4.8e-4 kcal/mol (the truncation of `BigCalc`), gradient norms to 1e-4, geometries to 4.3e-7 A; bR window of 719 atoms: 2.7e-7 A at cycle 3.
- Candidates and reproducibility (executed, `scripts/make_step9.py`): the proteins of area 3 are too large (3351 to 4542 atoms) except the two crambins, so windows of 38 to 56 consecutive residues of the four bacteriorhodopsin structures (cut at peptide bonds and capped with hydrogens; 240 candidates of 590 to 940 atoms, 640 to 900 used) were screened. The original is deterministic (repeats identical, `OMP_NUM_THREADS=1` identical to 1e-8) but its result moves under rotation and translation: after 3 cycles the median spread of an interatomic distance is 1.9e-2 A (heat 0.28 kcal/mol), 69% of the candidates move by more than 1e-2 A and 92% by more than 3e-3 A; only 7 of 240 (2.9%) stay below half of the limits (heat 0.25, distance 1.5e-3 A) with two rotated copies and one thread (the amplification is the first quasi-Newton step, which uses the gradient difference over a 0.01 A step). All others are written to `scripts/refs_excluded/step9_candidates.txt`. Per n of the survivors (8 cycles probed): stable up to 7 or 8 for most; dropped n: 8 for `bR1ap9_a57_113`, 7 for `bR1at9_a133_177`, 5, 7, 8 for `bR1c3w_a133_171`. A charged case (the window of 1at9 with the retinal Schiff base, charge +1) moved by 4.5e-2 A and was dropped, so all selected cases are neutral. crambin_1ejg moved by 5.7e-3 A and is not used.
- Fields and limits: `heat_of_formation` 0.5 kcal/mol (the selected cases move by up to 0.23 under the rotation test), every interatomic distance of `optimized_geometry` 3e-3 A (all pairs, the full matrix; the selected cases move by up to 1.2e-3 A). No `atom_charges`: the original does not print them for a job that ends by the cycle limit (the AUX file only holds the heat, gradient norm, geometry and gradient of every cycle; `writmo` is not called). Tolerances in `tests/verify_core.py` (`POPT`, kind `popt`, timeout 1800).
- Cases: visible `prot_opt_crambin_1cbn_c6` (648 atoms, n=6, `environment/examples/`; its own spread under rotation is 1.2e-2 kcal/mol and 1.8e-3 A, below the limits but above half of the distance limit, which is not applied to the visible example); hidden (6, all neutral, one window each): `bR1ap9_a54_98` n=3 (709 atoms), `bR1ap9_a60_104` n=4 (719; the result of cycle 3, because cycle 4 returns near cycle 2), `bR1ap9_a57_113` n=7 (872), `bR1at9_a9_53` n=5 (691; the kept cycle is 3), `bR1at9_a133_177` n=8 (737), `bR1c3w_a133_171` n=6 (657). Atoms move by 0.07 to 0.24 A. The three 1ap9 windows overlap (residues 54 to 113; the windows `a55_105` also passed and is not used). References in `tests/private/step9` (Git-ignored); the output file of the original gives the kept heat (6 decimals) and geometry (8 decimals), the AUX file only the cycles.
- Reference solver against the original on all 7 references (executed, `mopac-linref` image, 8 CPUs, 7 GB, as uid of the container; this Mac): heat +2e-4 to +5e-4 kcal/mol, interatomic distances 1e-7 to 6e-7 A; time per job 24 s (709 atoms, n=3), 29 s (719, 4), 34 s (691, 5), 38 s (657, 6), 58 s (737, 8), 72 s (872, 7), crambin n=6 42 s. `verify_core.run_case` on the 7: 7 of 7. The SCF of the emulation is dense up to 3000 orbitals (about 1050 atoms; `popt.DENSE_OPT_MAX`); larger jobs use the divide-and-conquer SCF converged to 2e-4, which gives no claim on the original's path beyond cycle 3 (not in scope).
- Non-regression (executed): `verify_core.run_case` on 3 hidden cases of each of areas 1, 2, 4, 5, 6, 7, 8 (21 of 21); the full verifier logic (`verify_core.py --step 9 --reward-mode mean`) on the 6 hidden area-9 references plus 2 cases of each of areas 1, 2, 4 to 8 and one protein of area 3 (`bR_1at9`, 45 s): every area 1.0, reward 1.0, `score_raw`, `score_pooled`, `hidden_pass` 21 and `hidden_total` 21 written. The change in `pm7/scale.py` only adds optional arguments (`stall`, `guess`) and a precision switch that is off for the single-point tolerances; area 3 was not rerun.
- A solver without the new code (git HEAD `run.py`, which sends a `CYCLES=` job with more than 250 atoms to the dense EF optimizer) scores 0 on area 9 (executed on the smallest hidden case, `bR1c3w_a133_171`, 657 atoms: the job runs into the 1800 s limit and fails; the other five are larger, so were not run to the limit).
- Hackability notes: the visible example is a crambin, the hidden ones are windows of bacteriorhodopsin, so no shared coordinates; returning the input geometry fails every case (atoms move 0.07 to 0.24 A, distances compared to 3e-3 A; the heat changes by hundreds of kcal/mol); a solver with a converged (exact) SCF and the same optimizer passes n=3 and n=4 and fails n >= 5 (executed: `bR1ap9_a60_104` n=4 heat +0.10, distances 4.5e-4 A; `bR1at9_a9_53` n=5 heat -36.3, distances 2.5e-2 A; the skipped update, see above); a solver that stops at the last point instead of the lowest heat fails the n=4 case; the results are not derivable from the single-point solver. Not assessed: whether a candidate can find the `big = 1e-5` behavior and the SCF effect from the source alone (neither is in the brief; the brief says that the SCF of every cycle matters), the agent time on this area (no model trial).
- Not done / open: the Harbor oracle and Oddish runs on the nine-area bundle (to be started by the author; the whole verifier time is now 325 hidden jobs, the new area adds about 5 min), 16 GB (tested with 7 GB), a charged case at every n (three ionized windows are scored, see 2026-12-06), larger proteins than about 900 atoms (the dense emulation costs about N^3 per iteration), `atom_charges` (not available from the original for this job type). Environment note: during this work the checkout lost its unchanged tracked files (12 modules of `solution/solver/pm7`, `tests/test.sh`, the examples of areas 1 to 6, `ruff.toml`, `mopac-src` and the references of steps 1 to 6 were deleted at about 00:00 on 2026-12-05); the modules, `test.sh` and the examples were restored from the earlier copies in the scratch area, the references of steps 1 to 6 were read from `legacy-solver-port-backup/hidden_refs`; `ruff.toml` could not be restored.

### 2026-12-06 (fixes after the Oddish audit of version 7)

- Verifier (`tests/verify_core.py`): `n_configurations` and `state_multiplicities` must be JSON integers (a float such as 3.0 fails the schema); artifacts are copied without following links (links and special files are skipped; a solver folder that is a link stages as empty); `--time-budget` (34,000 s in `tests/verify.py`) marks jobs not started within it as failed `SKIPPED` so that one slow solver cannot push the suite past the verifier timeout; comments on the CI and fixed-cycle comparisons are neutral. Tests: 25 in `checks/` (links and special files, solver folder as a link, time budget, integer fields).
- New hidden cases (Git-ignored `tests/private/step1`, `step8`, `step9`, references from the original program, backed up outside the repository): area 1, 6 optimizations of ions and open-shell molecules (generator `scripts/make_step1_ions.py`, candidate list in `scripts/refs_excluded/step1_ions_candidates.txt`); area 8, 3 `BIRAD` cases and a public example `ci_methylenimine_exci` (`scripts/make_step8.py`, `step8_extra_candidates.txt`); area 9, 3 windows of bacteriorhodopsin with ionized side chains (net charge +1, -1, -2; `scripts/make_step9.py` with `SET=ion`, candidates in `step9_candidates.txt`). Ionized windows pass the rotation-stability screen at the same rate as neutral ones (8 of 263 against 7 of 240 for the 3-cycle screen); mixed-charge windows (acids and bases together) often hit the original's fallback converger and are slow, so they are not used. New windows overlap regions of neutral ones (same structure, different atoms and charge).
- Reference solver against the original on all new cases (`verify_core.run_case`, `mopac-linref` image, 8 CPUs): all pass; area 9 charged cases heat 2e-4 to 5e-4 kcal/mol and distances 4e-7 to 1.2e-6 A in 41 to 54 s, the same agreement as for neutral cases, so the charge path of the optimizer is correct.
- Hidden counts: 41, 32, 5, 75, 34, 34, 37, 39, 9 (`--expected-hidden "41,32,5,75,34,34,37,39,9"`). Not changed: the open audit items listed in the update at the top. No Harbor, Oddish or model run on this state at the time of writing.

### 2026-12-07 (fixes after the Oddish audit of version 8)

- Verifier: `copy_artifact` sets 0755 or 0644 from the execute bit only and skips files that start with the ELF magic; `run_case` drops supplementary groups and sets `PR_SET_NO_NEW_PRIVS` before the solver starts (executed as root in the `mopac-linref` image on three examples: all pass); `dipole` is a scalar field of the schema. Tests: 27 in `checks/` (mode bits, prebuilt binaries, one-element dipole).
- Brief: radicals in bare `C.I.=n`; spin projection of the C.I. space (no keyword, `SINGLET`, `DOUBLET`, `EXCI`, `BIRAD`: lowest M_S; `TRIPLET`, `QUARTET`: their own M_S), checked on every hidden area-8 reference (for example 36 configurations without a spin keyword and 16 with `TRIPLET` for four electrons in four orbitals); no statement about what is scored; the suite time as a workload limit; the protein jobs' container described without the verifier label.
- New hidden optimizations (references from the original program, generators `scripts/make_step7.py` and `scripts/make_step1_ions.py`, candidate logs in `scripts/refs_excluded/`): area 7, 8 of 38 candidates (the screen now also requires the original's own convergence message and a connected structure; 8 candidates were dropped because the original switched on its fallback convergers, 5 did not converge, 6 moved by more than half a limit under rotation or between thread counts, two more on extra frames); area 1, 2 of 12. The Pd and Co cases move by up to 1.4e-3 and 1.2e-3 A under rotation (limit 3e-3 A). Reference solver against the original: all 10 pass (heat within 4e-6 kcal/mol, distances within 1.3e-5 A; 0.4 to 17 s); three rerun independently.
- Hidden counts: 43, 32, 5, 75, 34, 34, 45, 39, 9.

### 2026-12-07 (area 10: polymers, layers and crystals with translation vectors)

- Why: the claude-opus-5 trial on the nine-area version took 5.9 h and scored 0.90; a longer task needs new physics. Periodic systems are a separate code path of the original that none of the nine areas reaches: `id > 0` branches in `setcup` (moldat.F90), `hcore`/`solrot`/`point`/`trunk`, `fock2`, `iter`, `dcart`/`dhc`/`jcarin`/`derp`, the dispersion and hydrogen-bond corrections and `bangle`/`dihed`.
- What the original does (read in the source, then confirmed numerically by the port below): no k points by default (the `BZ` program and `MERS` are separate); the cell is a cluster whose atoms interact with all images in a box of cells that covers CUTOFP = 30 A (`ceil(|r_k| CUTOFP + span)` cells along each reciprocal vector; more than 1331 cells needs `GEO-OK`, which the crystal jobs carry); one-electron and Coulomb integrals are summed over the images, exchange integrals come from the nearest image only (largest (ss|ss)), an atom has no exchange with its own images; beyond 17 A point charges at a truncated distance (constant beyond 30 A); the self-image Coulomb term is added by a packed loop that counts (ij|ij), i != j, twice (numerically negligible here, below 4e-5 kcal/mol); ITER uses a constant -80 eV level shift and, for crystals, `scfcrt * numat / 20`; dispersion only for pairs i < j over the neighbouring cells up to 6.5 A with an extra damping factor; hydrogen bonds with image distances (whole box) and image angles/dihedrals (neighbouring cells); the C-C triple-bond term uses coordinates without images. Gradient: forward-difference pair energies for images within 20 A (point charges beyond 17 A, overlaps cut at 15 A, exchange only when (ss|ss) >= 4 eV), `q_i q_j derp(r)` beyond 20 A, and the dispersion gradient of atom k filed under entry k of the (numat x cells) array, i.e. under atom `k // l123` (so the printed atom gradients lack their own dispersion term; filing it correctly changes them by 3e-2 to 0.15 kcal/mol/A). The heat of formation, charges and IP are those of the whole cell; the AUX file has no dipole.
- Scope chosen and why (executed with `scripts/make_step10.py` in `mopac-linref`): 63 candidate cells built from internal builders (polymers with 1 Tv of 7 to 11.4 A, layers with 2, molecular and covalent crystals with 3; H C N O F P S Cl Br; 6 to 64 atoms), relaxed once by the original with the cell fixed, noise 0.03 A on atoms and 0.02 A on the translation vectors. Each was rerun on two rotated + translated copies, one translated copy, two copies with another cell origin (atoms moved by whole lattice vectors into [s, s+1)), one OpenMP thread and a repeat. Measured on the 51 that passed (spread of the original's own values): heat median 2.3e-5, 90th percentile 7.7e-5, max 4.3e-4 kcal/mol; charges median 1.7e-5, max 2.4e-4; IP median 1.2e-5, max 1.0e-4 eV; atom gradients (translation, origin, thread) max 4.5e-5 kcal/mol/A; one thread vs default <= 7e-7 in the heat and 3.4e-7 in the gradients; repeats identical. The gradient norm moves by up to 0.23 kcal/mol/A under rotation (forward-difference frame dependence), so gradients are compared in the input frame only, as in area 7. Limits: heat 1e-3, gradients 5e-3, charges 5e-4, IP 5e-4 (kind `pbc`, 900 s).
- Screened out (`scripts/refs_excluded/step10_candidates.txt`, names and spreads only): (a) the translation-vector gradients: in a first screen with flagged `Tv` lines they moved by up to 100 kcal/mol/A (graphene 4x2) and 1.3 (methane crystal) under an equivalent choice of the cell while the atom gradients agreed to 1e-5 (the dispersion filing above makes them depend on the box size), so the `Tv` lines are fixed (flags 0) and only atom gradients are published; (b) 6 candidates with a bonded C-C pair below 1.34 A (graphene, polyacetylene, polythiophene: the triple-bond term then depends on where the cell is cut; polyacetylene with 3 units moved by 7.7e-2 kcal/mol between two cell choices); (c) 6 that move by more than half a limit under rotation (POM chain, polymethyleneimine, methanol chain, fluorinated polyphosphazene, OCS crystal: SCF stop, charges up to 1.8e-3) or under another cell origin (the PE crystal, whose 4.95 A cell edge is shorter than the 6.5 A dispersion range, 3e-2 kcal/mol); (d) charged and open-shell cells were not built: with a net charge the point-charge sums over the box do not cancel and the result depends on the number of cells. Optimizations were tried and dropped: EF optimizations (`GNORM=0.1`, cell fixed) of 8 polymers mostly did not reach the gradient criterion and their heats moved by 2e-3 to 2.2 kcal/mol between rotated copies, cell origins and thread counts.
- Cases: 51 passed; one case per system, no system both visible and hidden, of the systems that differ only by the number of repeat units one is used, and layers of chains used elsewhere are left out (6 unused). Visible (`environment/examples/pbc_*`, with the AUX file): a polymer, an H-bonded chain, a layer of chains, two molecular crystals. Hidden: 40 (17 polymers, 6 layers, 17 crystals; 3 with N-H or O-H donors of hydrogen bonds; largest 64 atoms), in the Git-ignored `tests/private/step10`, backed up with `rsync -rc` to `legacy-solver-port-backup/hidden_refs/10-periodic-systems/private/step10`.
- Reference solver (no MOPAC at run time): `pm7/periodic.py` (lattice box, image sums, `PeriodicHamiltonian` with nearest-image exchange and the self-image Coulomb loop, `evaluate_periodic`, `single_point_periodic`), `pm7/pbc_corrections.py` (bonds, dispersion and its misfiled gradient, `ImageMetric` for the hydrogen-bond code), `pm7/pbc_gradient.py` (DCART/DHC over images, forked worker processes for large cells), `pm7/scf.py` (`pbc=id`: -80 eV shift, crystal criterion), `pm7/corrections.py` (hydrogen-bond functions take an optional metric; molecular results unchanged), `pm7/system.py` (`Tv` lines), `run.py` (route). Against the original on all 45 references: heat <= 1.7e-4 kcal/mol (cells with many P atoms: the 5e5 eV electronic and core-core sums are rounded in another order; most <= 3e-5), charges <= 1.1e-10, IP <= 7e-9 eV, gradients <= 4e-6 kcal/mol/A. Developed with an instrumented copy of the original in a throw-away container (a print of each hydrogen bond, which showed that `bangle` and `dihed` use images).
- Ablations (executed, port with one rule changed, 5 cells): exchange summed over all images instead of the nearest: heat off by 2e3 to 5e5 kcal/mol; molecular level shift instead of -80 eV: charges off by up to 1.6e-3 (largest crystal) and 5e-4 (polyethylene); dispersion gradient filed under its own atom: gradients off by 3e-2 to 0.15; hydrogen-bond angles without images: 0.12 kcal/mol on the water chain; a molecular solver that ignores the `Tv` lines: heat off by 7 to 309 kcal/mol on the examples. The git-HEAD solver crashes on `Tv` lines (score 0 on the area).
- Validation (executed in the `mopac-linref` image, Python 3.11, numpy 1.26.4, one job at a time as uid 10001 through `verify_core.run_case`): 45 of 45 area-10 references pass, 0.3 to 74 s per job (median 7.7 s; 507 s for the 40 hidden jobs together; the 64-atom crystal 37 s with the forked gradient workers, 350 s without). Non-regression: `run_case` on 20 hidden cases of areas 1 to 9 (3, 2, 1, 3, 2, 2, 3, 3, 1; the smallest protein of area 3 and of area 9): 20 of 20 pass; and the git-HEAD solver and the new solver write byte-identical `out.json` on 46 hidden cases of areas 1, 2, 4, 5, 6, 7 and 8 (every seventh case). Checks: `pytest checks` 28 passed (new: area-10 tolerances and schema in `test_verify_core.py`, ten areas, the tenth count and two `pbc_*` examples in `test_step_entry_points.py`), `ruff format --check` and `ruff check` clean. `tests/verify.py` uses `--step 10` and `--expected-hidden 43,32,5,75,34,34,45,39,9,40`; `scripts/package_task.py` stages ten areas.
- Not done / open: the Harbor oracle and Oddish runs on the ten-area bundle; a model trial; optimizations of cells (not stable in the original, see above) and the gradient of the translation vectors; charged and open-shell cells; `MERS`, k points (`BZ`) and MOZYME for solids; cells with C-C bonds below 1.34 A (graphene-like and conjugated chains), which would need the raw-coordinate triple-bond term and its misfiled gradient. The hydrogen-bond rules are exercised by 3 hidden cells only. Whether a candidate can find the misfiled dispersion gradient from the source alone is not assessed (the brief says only that the printed gradients are not exactly the derivatives of the printed heat).
