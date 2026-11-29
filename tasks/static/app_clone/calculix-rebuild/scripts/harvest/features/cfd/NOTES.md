# cfd feature group (ccx 3D CFD, CBS finite element method)

Files: `gen.py` writes the small decks in `decks/` and `cases_gen.jsonl`; `prep_ft.py <fluidtest dir>`
copies the upstream fluidtest decks into `ft/` and writes `cases_ft.jsonl`; `run_cov.sh` concatenates
both into `cases.jsonl`, records twice on `calculix-gold:2.24-cov` and merges coverage; `covcmp.py`
prints per-file before/after for `targets.txt`; `try.sh` is a quick single run on the plain gold.

## Step 1: the upstream fluidtest decks

The fluidtest tarball has only the 38 `.inp` files, no `.dat.ref`/`.frd.ref`, so agreement with
upstream references could not be checked (nothing to run datcheck.pl/frdcheck.pl against). Measured on
the plain gold, one CPU, 90 s cap (6 decks with inputs over 20 MB skipped: carter_* x4, bendpipe x2):

- finish within 60 s: couettecyl (0.1 s), lid1 (18 s), lid400 (18 s), rae2822_c3d6 (18 s), backstep (34 s)
- finish but slower: backstepturb (63 s), agard01 (71 s), lambounlay (81 s)
- hit 90 s: lid5000, agard02-05, agard04_rect, naca012_visc_mach0.85(_tri), rae2822_c3d6_inviscid,
  rae2822_c3d8_inviscid, stepsuperwedge, stepsuperfine, cylair, cylfine, naca23012_visc/inviscid,
  bumptranstri, bumpsubtri, bumpsublong, bumpsuperfineshallow, ringfinecent, buoyancy
- gold errors in the upstream deck itself: backstepshal (no gravity vector for SHALLOW WATER, exit 201),
  jefferyhamelcon (C3D8 elements in a *CFD step: "no elastic constants", exit 201)
- gold crash: buoyancy (F3D6 + *EL FILE SF,HFLF, "double free or corruption" abort)

Kept 14 (`ft/`, 11 MB): couettecyl, lid400, rae2822_c3d6 unchanged; lambounlay, naca012_visc_mach0.85,
agard01, backstepturb, backstep, stepsuperwedge, cylfine, naca23012_inviscid, cylair,
bumpsuperfineshallow, ringfinecent with INCF (and FREQUENCYF) cut so each runs in about 8-16 s on the
plain gold (20-95 s on the slower coverage build). lambounlay also swaps its obsolete `*FACE PRINT`
(rejected with a warning by 2.24) for `*SECTION PRINT DRAG,FLUX`. All 14 are stable over two runs.

## Step 2: small decks (`decks/`, 42 cases)

Structured channel/cavity meshes (F3D8, F3D8R, F3D6, F3D4 via Kuhn split, mixed F3D6/F3D8), each
under 0.3 s on the plain gold. Keywords and options covered:

- `*CFD`: STEADY STATE, transient (no STEADY STATE), COMPRESSIBLE, SHALLOW WATER, TURBULENCE MODEL =
  NONE / K-EPSILON / K-OMEGA / BSL / SST (incompressible, SST and K-OMEGA also compressible), TIME RESET,
  TOTAL TIME AT START, missing data line (defaults warning), unknown parameter warning
- `*STEP` INCF and SHOCK SMOOTHING (including the documented automatic doubling after divergence,
  hit by comp_tet/comp_wedge/comp_mixed/comp_turb_*)
- materials: `*DENSITY` (constant and temperature dependent), `*FLUID CONSTANTS` (constant and tables),
  `*CONDUCTIVITY` (tables), `*SPECIFIC GAS CONSTANT`, `*PHYSICAL CONSTANTS`, `*VALUES AT INFINITY`
- `*INITIAL CONDITIONS` FLUID VELOCITY, PRESSURE, TEMPERATURE, TURBULENCE (set, node, GENERATE set)
- `*BOUNDARY` on dofs 1-3, 8, 11, with `*AMPLITUDE` (step time and TIME=TOTAL TIME), slip and no-slip
  walls, supersonic inflow; `*TRANSFORM` on inlet nodes with local dofs; `*ORIENTATION` on the section
- loads: `*DLOAD GRAV` (buoyancy, shallow water), `*DFLUX` on fluid faces, `*CFLUX` on dof 11
- SOLIDSURFACE / FREESTREAM SURFACE node sets (listed, GENERATE, freestream missing -> warning)
- output: `*NODE FILE` VF, PSF, TSF, PTF, TTF, MACH, CP, TURB, DEPF, DTF (GLOBAL=YES/NO); `*EL FILE`
  SF, SVF, HFLF; `*NODE PRINT` VF, PSF, TSF, PTF, TTF, MACH, CP, TURB, DEPF (GLOBAL=YES/NO, GENERATE
  set); `*EL PRINT` SVF, HFLF (GENERATE elset); `*SECTION PRINT` DRAG, FLUX
- errors (9 error decks + 1 warnings-only deck that exits 0): compressible without initial
  temperatures, without gas constant, negative initial pressure, temperature at absolute zero; turbulent
  run without SOLIDSURFACE/FREESTREAM sets, without a domain length; shallow water without gravity and
  with a too-low initial "pressure"; *VALUES AT INFINITY inside a step; warnings deck.

## Results

56 cases (42 generated + 14 fluidtest), 52 exit 0, 4 exit 201. 9 are error decks (5 of them print
their *ERROR and stop with exit 0, which is the gold's behaviour) plus 1 warnings deck. 0 unstable,
0 dropped from the final set (the crashing variants above were removed before recording).

Coverage of the 46 target files in `targets.txt` (lines, base -> base+cfd): 2551 -> 3335 of 4607
(55.4 % -> 72.4 %). Merged ccx total: 80502 -> 81457 of 126737 (63.5 % -> 64.3 %). Main files:
compfluidfem.c 270->293/339, frdfluidfem.f 313->532/724, initialcfdfem.f 152->211/215,
topocfdfem.f 109->221/221, printoutfacefem.f 8->122/122, printoutintfluidfem.f 22->86/255,
printoutfluidfem.f 62->87/87, calcstressheatfluxfem.f 84->97/97, cfds.f 78->104/159,
calcmach.f 0->10/10, extrapolatefem.f 28->41/127, temploadfem.f 45->53/153 (the rest is user
subroutine/submodel paths). What remains in printoutintfluidfem/frdfluidfem is mostly branches for
element types that are not fluid elements.

## Not covered / dropped (and why)

- F3D6-only meshes with any element output (SF/SVF/HFLF in *EL FILE or *EL PRINT): gold aborts with
  "double free or corruption" (also the upstream buoyancy deck). Mixed F3D6/F3D8 meshes work, so wedge
  element output is covered through `inc_mixed_outputs` / `comp_mixed_outputs`.
- `*AMPLITUDE,USER` (uamplitude) on a fluid boundary: gold segfaults. Dropped.
- Transient *CFD with more than one mechanical increment (initial increment < step period): the second
  increment re-enters initialcfdfem as compressible and stops with "specific gas constant ... close to
  zero". Transient decks therefore use one mechanical increment.
- Temperature dependent specific heat with ABSOLUTE ZERO at 0 and temperatures near 0 makes con2phys
  fail (secant cp singular); the tdep deck uses temperatures around 300.
- precfdcyc.f, findslavcfd.f: not called anywhere in 2.24 (dead code).
- frdfluidfem.f nnstep 1-5 blocks and 10/15/20-node element branches: unreachable (only nnstep=6 is
  used, fluid elements are 4/6/8 node). extrapolatefem local-orientation branch: the check reads the
  wrong filab character, so it is unreachable.
- Undocumented *CFD parameters (SOLVER=, 2D, SCHEME=, SIMPLEC) and the "library not linked" solver
  errors: left out on purpose since the manual does not describe them.
- No `*VISCOSITY` or `*TURBULENCE MODEL` keyword exists in the 2.24 manual; viscosity is the 2nd value
  of `*FLUID CONSTANTS`, the model a parameter of `*CFD`.
