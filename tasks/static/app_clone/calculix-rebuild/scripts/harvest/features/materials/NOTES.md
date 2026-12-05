# materials feature group (ccx)

`gen.py` writes every deck into `decks/` and the case list into `cases.jsonl`.
`mesh.py` builds the inline hexahedral block meshes. `run_cov.sh <SHARED>` records all
cases twice on `calculix-gold:2.24-cov` and merges coverage. `quick.sh [pattern] [outdir]`
does a single plain run for debugging. `covcmp.py` and `uncov.py` compare coverage
(`KEEP_TRACE=1 ./run_cov.sh` keeps the 18 MB tracefile that `uncov.py` reads).

## Cases: 86 (70 exit 0, 16 deliberate errors, 0 unstable)

Every case is a small model and runs in under 1 s. Records are in `records.jsonl`, and
every `stable` flag is true.

- *ELASTIC: ISO with a temperature table (four points, out of order); ORTHO with a
  temperature table and a rotated rectangular orientation (output with GLOBAL=NO);
  ENGINEERING CONSTANTS with a cylindrical orientation (torsion via *RIGID BODY rot
  node); ANISO, 21 constants at two temperatures, static and *FREQUENCY; ORTHO under
  NLGEOM.
- *EXPANSION: ISO with ZERO and with a table, ORTHO, ANISO; nonuniform *TEMPERATURE
  fields.
- *DENSITY (temperature table), *DAMPING ALPHA/BETA (implicit *DYNAMIC) and STRUCTURAL
  (*STEADY STATE DYNAMICS).
- *CONDUCTIVITY ISO/ORTHO/ANISO and *SPECIFIC HEAT tables: transient and steady heat
  transfer, plus a coupled temperature-displacement case with temperature-dependent
  plasticity.
- *PLASTIC: ISOTROPIC (two temperatures, load/unload/reverse), KINEMATIC (cyclic
  amplitude), COMBINED + *CYCLIC HARDENING (temperature-dependent, NLGEOM), ORTHO
  elastic + COMBINED with orientation, finite-strain NLGEOM bending, and JOHNSON COOK +
  *RATE DEPENDENT in *DYNAMIC with Tm/T0 and a material name without the JOHNSONCOOK
  prefix.
- *CHANGE MATERIAL / *CHANGE PLASTIC: isotropic with temperatures, kinematic, and before
  a *VISCO step.
- *CREEP: NORTON with a temperature table, NORTON + *PLASTIC (time exponent), LAW=USER
  (iso, NLGEOM relaxation), ORTHO + NORTON with orientation, ORTHO + LAW=USER with
  orientation and NLGEOM, ORTHO + *PLASTIC + *CREEP at two temperatures.
- *DEFORMATION PLASTICITY at two temperatures. *MOHR COULOMB + *MOHR COULOMB HARDENING.
- *HYPERELASTIC: ARRUDA-BOYCE, MOONEY-RIVLIN (two temperatures), NEO HOOKE, OGDEN N=1/2/3,
  POLYNOMIAL N=1/2/3, REDUCED POLYNOMIAL N=1/2/3, YEOH. Each runs a stretch step and then
  a shear step, plus an Ogden N=3 cantilever. *HYPERFOAM N=1/2/3 (N=2 with two
  temperatures).
- Built-in *USER MATERIALs: ABAQUS (umat.f) with orientation, ABAQUSNL with orientation,
  CIARLET_EL (temperature table), ELASTIC_FIBER (two fibers, orientation),
  TENSION_ONLY / COMPRESSION_ONLY (three load paths), IDEAL_GAS with *PHYSICAL
  CONSTANTS, SINGLE_CRYSTAL (two temperatures, shear), SINGLE_CRYSTAL_CREEP, ANISO_CREEP
  (orientation, temperatures), UNDO_NLGEOM_LIN_EL orthotropic under large rotation,
  LIN_ISO_EL with a temperature table. *DEPVAR is used with these.
- *INITIAL CONDITIONS: TEMPERATURE (node, node set, GENERATE set, and beam gradients on
  B32R); STRESS (explicit per integration point; USER via sigini.f on every solid type:
  C3D8R/8/20/20R/6/15/4/10); PLASTIC STRAIN (with an out-of-range element warning, under
  NLGEOM plasticity, on every solid type); *INITIAL STRAIN INCREASE; SOLUTION (explicit
  ANISO_CREEP state, and USER via sdvini.f); DISPLACEMENT and VELOCITY with node sets;
  TOTAL PRESSURE and MASS FLOW (with TEMPERATURE) on a gas pipe network.
- *ORIENTATION: rectangular with an extra rotation, cylindrical, and through a
  *DISTRIBUTION (rectangular with an extra rotation, and cylindrical).
- Warnings: unrecognised parameters on 14 cards (13 material cards and *ORIENTATION); the run continues.
- Errors (16): unknown *ELASTIC type, Poisson's ratio of 0.5, *PLASTIC after ANISO,
  HARDENING=USER on ORTHO, *HYPERELASTIC NEO HOOKE N=2 and POLYNOMIAL N=4, *CREEP without
  *ELASTIC, *DENSITY before *MATERIAL, *RATE DEPENDENT without TYPE, *CYCLIC HARDENING
  without COMBINED, *USER MATERIAL without CONSTANTS, an extra rotation on a cylindrical
  orientation, initial stress on a nonexistent element, *CHANGE MATERIAL on an unknown
  name, *CHANGE PLASTIC on an elastic-only material, and *CHANGE PLASTIC with more
  temperatures than *PLASTIC.

## Coverage (lines, base -> base + materials)

All ccx: 80502 -> 81936 of 126737 (63.5 % -> 64.7 %). Target files together: 5460 ->
6565 of 9228. Selected files:

| file | before | after | total |
|---|---|---|---|
| initialconditionss.f | 220 | 370 | 611 |
| hyperelastics.f / hyperfoams.f | 54 / 25 | 94 / 45 | 130 / 76 |
| plastics.f / creeps.f | 81 / 110 | 101 / 143 | 163 / 190 |
| changeplastics.f / cyclichardenings.f | 24 / 24 | 56 / 36 | 117 / 63 |
| orientations.f | 66 | 95 | 128 |
| rubber.f | 294 | 353 | 354 |
| umat_abaqus.f | 54 | 131 | 133 |
| umat_aniso_creep.f | 250 | 368 | 383 |
| umat_ciarlet_el.f / umat_elastic_fiber.f | 0 / 0 | 83 / 118 | 88 / 126 |
| umat_tension_only.f / umat_compression_only.f | 76 / 76 | 118 / 118 | 147 / 147 |
| umat_single_crystal_creep.f | 180 | 251 | 262 |
| umat_abaqusnl.f | 308 | 359 | 372 |
| thermmodel.f | 22 | 48 | 64 |

Most of what remains uncovered in the keyword readers (elastics, expansions,
ratedependents, initialstrainincreases, densitys, specificheats, ...) is error branches,
one per message. Those were left alone to keep error cases near a fifth of the set.

## Not covered and why

- ddebdf.f / ddeabm.f are not material code. They are only called from subspace.f
  (modal dynamics) and moehring.f (a fluid element), so they belong to other groups.
- *INITIAL CONDITIONS TYPE=PRESSURE, FLUID VELOCITY and TURBULENCE need 3D CFD decks
  (fluids group).
- *PLASTIC,HARDENING=USER on an isotropic material: the shipped uhardening.f stub returns
  nothing, so there is no meaningful deterministic result. Only the error path (ORTHO)
  is tested.
- LIN_EL_COROT and VAN DER WAALS exist in the source but are not documented in the
  manual, so they were skipped. USER MATERIAL,TYPE=THERMAL was also skipped because
  umatht.f is an empty stub.
- Dropped: *HYPERFOAM,N=3 with the second line of the pair missing makes the gold
  segfault (rc 139). *INITIAL CONDITIONS placed after a step is not an error: readinput
  moves it into the model definition, so the run succeeds.
- Gold behaviour worth knowing: isotropic *CREEP,LAW=USER exits with rc 201 and no
  message when no temperature is defined (incplas.f), so the deck defines one. A
  *HEADING text line that starts with `*` is read as a keyword.
