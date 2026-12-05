# dynamics group (prefix `f_dyn_`, program ccx)

`gen.py` writes every deck and `cases.jsonl`. `run.sh` records the cases on
`calculix-gold:2.24-cov` and merges coverage with the base trace (set `DISCARD=--discard`
to skip saving outputs). `cmp.py` prints per-file coverage, base vs merged. There are two
base models: `beam.inc` (a C3D20R cantilever, 1 x 1.5 x 8, taken from upstream beamdy8) and
`seg.inc` (a 30° C3D20 disk segment, taken from upstream segdyn).

## Coverage of the manual
- *FREQUENCY: frequency range, free-free model, ALPHA plus a minimum time step (selective mass
  scaling), SOLVER=MATRIXSTORAGE (GLOBAL=NO with a cylindrical *TRANSFORM, GLOBAL=YES,
  CYCMPC=INACTIVE/ACTIVE on the cyclic segment), STORAGE=YES.
- *BUCKLE: default and full data line (accuracy, Lanczos vectors, iterations), a perturbation
  step after a static preload, SOLVER=MATRIXSTORAGE.
- *STEADY STATE DYNAMICS: harmonic with direct, Rayleigh and structural (*DAMPING,STRUCTURAL)
  damping; frequency amplitudes; two load cases (real/imaginary); bias and point count;
  *BASE MOTION as ACCELERATION and as DISPLACEMENT; prescribed *BOUNDARY; HARMONIC=NO with
  Fourier terms and time range; the warnings for too many damping coefficients, centrifugal
  load, a zero frequency with Rayleigh mass damping, and the iterative solver; cyclic
  (harmonic and nonharmonic, several sectors loaded).
- *MODAL DYNAMIC: DIRECT=NO/DELTMX, STEADY STATE, base motion, prescribed boundary with an
  amplitude, initial velocity read from a .eig written by a separate job (a two-job chain),
  DLOAD with an amplitude, gravity (expand warning), solver warnings, cyclic with an
  NSET-restricted .frd.
- *MODAL DAMPING (direct ranges, RAYLEIGH) and *DAMPING (ALPHA/BETA for implicit and explicit
  *DYNAMIC, STRUCTURAL).
- *DYNAMIC: implicit ALPHA with Rayleigh damping, DIRECT, EXPLICIT with mass damping, and the
  ALPHA clamping and increment warnings.
- *GREEN: plain, STORAGE=YES with an OMEGA0 load, and cyclic with ND 0.
- *SUBSTRUCTURE GENERATE / *RETAINED NODAL DOFS (node set, SORTED=NO, single DOF) /
  *SUBSTRUCTURE MATRIX OUTPUT (MATRIX and USER DEFINED), and a chain in which the generated
  .mtx is reused through *MATRIX ASSEMBLE (the tip deflection matches beam theory).
- *COMPLEX FREQUENCY: CORIOLIS after an NLGEOM centrifugal preload (perturbation), CORIOLIS
  with the CENTRIF inside the step, the STORAGE=YES warning, FLUTTER with a `_genforce` file
  and with a nodal `_force` file, and cyclic FLUTTER (with and without ELSET).
- *CYCLIC SYMMETRY MODEL: N, NPHYS (oversampling), non-integer N with CHECK=NO, NGRAPH (12,
  above N, 0), ELSET, TIE, an unknown parameter. *SELECT CYCLIC SYMMETRY MODES: ranges,
  defaults, the negative NMIN warning, an unknown parameter.

## Counts
75 cases: 60 exit 0 and 15 deliberate errors (20 %). Every case is stable on two runs. None
were dropped, and there were no gold crashes. One case, `f_dyn_md_noeig_err`, exits 0 even
though it prints an error (missing .eig): this is gold behaviour.

## Coverage (lines, base -> base+dynamics)
complexfreq.c 297->516/982, arpackcs.c 668->700/1268, steadystate.c 1062->1098/1608,
cyclicsymmetrymodels.f 444->479/704, dyna.c 754->765/980, arpackbu.c 179->185/215,
matrixstorage.c 101->308/332, matrixassembles.f 0->45/83, readforce.f 0->42/54,
forcesolve.f 0->32/47, calcmac.f 19->33/33, writeevcscomplex.f 0->12/12. Across the 32 files
`cmp.py` lists: 5437 -> 6204 of 9299. Merged ccx total: 63.5 % -> 64.4 % (81582/126737).

## Not covered, and why
- mafillsmcsas.f (0 %) is unreachable: arpackcs.c resets nasym to 0, with a warning, before
  it would call it.
- The non-Hermitian .eig paths in steadystate.c, dyna.c and complexfreq.c need a complex
  eigenvalue .eig. *COMPLEX FREQUENCY,STORAGE=YES is switched off in 2.24, so none can be
  produced.
- Most of what is left uncovered in these files is fread/fwrite failure handling for the .eig
  file and "library not linked" branches for SGI/TAUCS/PARDISO/PaStiX. One TAUCS case covers
  those branches; the rest are copies of it.
- expand.c's untouched lines need cyclic models with mixed element types (C3D10, C3D15, ES
  springs) or multiple *CYCLIC SYMMETRY MODEL cards. No small deck for these exists here.
