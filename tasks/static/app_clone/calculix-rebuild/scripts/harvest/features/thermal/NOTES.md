# thermal feature group (ccx, ids `f_th_*`)

70 cases. All are stable over two gold runs. 57 exit 0. 13 exit non-zero: 12 are deliberate
error cases and one is `th_cavity_vfwriteonly`, where `*VIEWFACTOR,WRITE ONLY` stops by design
with rc 201 after it writes `only.vwf`. Nothing was dropped from the final set.

Decks are generated. `python3 make_cases.py` reruns `gen.py` (network decks `net_*`) and
`gen_th.py` (solid heat-transfer decks `th_*`), then rewrites `cases.jsonl`. The two
`x_em_*.inp` decks are the upstream `induction2.inp` model with new steps.

## Covered

- **Gas network element types** (`*FLUID SECTION`). Covered:
  - orifice MS_MS (corner radius, rotation), orifice PK_MS (chamfer, d/D), and choked
    orifices in series
  - bleed tapping: curve 1, curve 2, and a user curve
  - preswirl nozzle with a user Cd curve
  - restrictors: entrance, exit (with its upstream gas-pipe reference), wall orifice
  - isothermal Fanno pipe with roughness and a form factor
  - Fanno pipe with FLEXIBLE RADIUS AND LENGTH taken from nodes
  - flexible straight labyrinth; single labyrinth with a honeycomb stator; stepped labyrinth
  - carbon seal; characteristic with a scaling factor
  - forced vortex (centrifugal); free vortex with swirl from the rotor speed, from a
    preswirl nozzle, and from a preceding forced vortex
  - absolute-to-relative and relative-to-absolute with explicit swirl
  - cross split (never covered before), plus a variant with zeta correction factors
  - reversed flow through an orifice and two labyrinths
  - `*BOUNDARY,MASS FLOW` (the pressure is solved) and
    `*INITIAL CONDITIONS,TYPE=TOTAL PRESSURE / MASS FLOW / TEMPERATURE` on network nodes
- **Liquids.** Covered:
  - with the LIQUID option: restrictors (user, enlargement, Idelchik circular bend,
    contraction, Idelchik long orifice, Miller bend, Idelchik rectangular bend), orifice,
    and forced vortex
  - pipe types: entrance, White-Colebrook (fixed length and length from coordinates),
    diaphragm, bend, Manning FLEXIBLE, White-Colebrook FLEXIBLE, and enlargement,
    contraction, entrance and diaphragm under reverse flow
  - liquid pump with a gate valve
  - `*DLOAD,GRAV` on the network elements
- **\*FILM.** Covered:
  - AMPLITUDE, TIME DELAY, FILM AMPLITUDE and FILM TIME DELAY; OP=NEW (including the INFO
    when OP=NEW is on a later card)
  - element sets, single elements and generated sets; a nonuniform user film (`FxNU`)
  - faces on shells (NEG/POS), plane stress (N/P and edges), plane strain, axisymmetric
    elements and beams (faces 1/2/3/5)
  - forced convection `FxFC` (with h) and `FxFCNU` (Gnielinski in the default film.f),
    with a gas-pipe network and a `*CFLUX` on a network node
- **\*RADIATE.** Covered: the amplitude, radiation amplitude and delay parameters, ENVNODE,
  `RxNU`, OP=NEW, plane faces, and cavity radiation `RxCR`, both open and closed (negative
  absolute sink) and with CAVITY=.
- **\*VIEWFACTOR.** Covered: WRITE, WRITE with OUTPUT=, WRITE ONLY, READ with INPUT= (a
  two-job case that copies the `.vwf` file), NO CHANGE in step 2, and the non-fatal
  "NO CHANGE in first step" error.
- **\*DFLUX / \*CFLUX.** Covered:
  - DFLUX: S faces, BF, element-face surfaces with `S`, amplitudes and delays, the
    same-step additive rule, OP=NEW
  - CFLUX: OP=NEW, ADD, USER (default cflux.f), the warning when USER is combined with
    AMPLITUDE, and generated node sets
- **Procedures.** Covered:
  - `*HEAT TRANSFER`: DELTMX, DIRECT, TIME RESET, TOTAL TIME AT START, `TIME=TOTAL TIME`
    amplitudes, SOLVER=ITERATIVE CHOLESKY and ITERATIVE SCALING, MATRIXSTORAGE, and
    FREQUENCY with STORAGE=YES followed by MODAL DYNAMIC
  - `*COUPLED TEMPERATURE-DISPLACEMENT`: transient with DELTMX and ALPHA, and STEADY STATE
  - `*UNCOUPLED TEMPERATURE-DISPLACEMENT`: DIRECT and STEADY STATE
  - `*ELECTROMAGNETICS`: DIRECT, NO HEAT TRANSFER and TOTAL TIME AT START; DELTMX and
    TIME RESET with automatic increments
- **Contact heat.** Covered: `*GAP CONDUCTANCE` tables in pressure and temperature (node
  to surface, two temperature levels), and `*GAP HEAT GENERATION` with friction in
  face-to-face penalty contact.
- **\*INITIAL CONDITIONS,TYPE=TEMPERATURE.** Covered: shell gradients and beam gradients,
  given by set and by single node.
- **\*MASS FLOW.** Covered: a small F3D8 CFD duct with an `M3` face and an element-face
  surface.
- **Error cases (12).** These are:
  - a restrictor exit whose reference element is not a gas pipe
  - three checkinputvaluesnet checks: orifice radius together with a chamfer angle, bleed
    tapping ps1/pt1 > 1, and a restrictor enlargement with A1 > A2
  - `*FILM`: used outside a step, a nonexistent amplitude, TIME DELAY without AMPLITUDE
  - `*RADIATE` without `*PHYSICAL CONSTANTS`
  - `*DFLUX` on an undefined set
  - `*CFLUX`: on DOF 12, and with two amplitudes on one node
  - `*MASS FLOW` on structural elements

## Coverage (lines, base set -> base + this group)

Merged total: 80502 -> 82079 of 126737 (63.5% -> 64.8%).

| file | before | after |
|---|---|---|
| films.f | 49/209 (23%) | 140 (67%) |
| radiates.f | 61/223 (27%) | 132 (59%) |
| viewfactors.f | 17/80 (21%) | 32 (40%) |
| dfluxs.f | 56/152 (37%) | 108 (71%) |
| cfluxs.f | 30/125 (24%) | 89 (71%) |
| massflows.f | 0/88 (0%) | 45 (51%) |
| cross_split.f | 0/156 (0%) | 145 (93%) |
| cd_bleedtapping.f | 0/47 (0%) | 31 (66%) |
| orifice.f | 200/403 (50%) | 274 (68%) |
| labyrinth.f | 206/303 (68%) | 271 (89%) |
| liquidpipe.f | 301/532 (57%) | 403 (76%) |
| vortex.f | 154/258 (60%) | 190 (74%) |
| restrictor.f | 375/533 (70%) | 399 (75%) |
| zeta_calc.f | 318/528 (60%) | 358 (68%) |
| fluidsections.f | 316/467 (68%) | 339 (73%) |
| checkinputvaluesnet.f | 91/619 (15%) | 125 (20%) |
| heattransfers.f | 118/179 (66%) | 131 (73%) |
| gapconductances.f | 33/76 (43%) | 38 (50%) |
| radflowload.c | 198/217 (91%) | 203 (94%) |
| initialconditionss.f | 220/611 (36%) | 226 (37%) |
| electromagneticss.f / electromagnetics.c | 48% / 86% | unchanged |

New lines also land in springstiff/springforc_f2f_th.f, plmix.f, the cd_*.f and pk_*.f
discharge-coefficient routines, and equationcheck.f.

## Not covered, and why

- **Moehring CENTRIFUGAL.** It times out or diverges in every topology I tried, and with
  the element reversed it returns NaN. Dropped.
- **Liquid RESTRICTOR WALL ORIFICE.** It never converges (timeout). The gas version is
  covered.
- **Reverse flow through a forced vortex.** The matrix is singular (rc 201). Dropped.
- **Gold crash.** Two `*ELECTROMAGNETICS` steps in one deck segfault in the second step on
  the induction2 model (rc 139). The same steps run alone are fine, so they are split
  into `x_em_noheat` and `x_em_deltmx`.
- **Gold differs from the manual.** I avoided these spellings, since a rebuild that
  follows the manual could not match the gold:
  - `TYPE=ORIFICE_MS_MS` / `ORIFICE_PK_MS` (the manual's spelling) silently fall back to
    Cd=1. The code tests `typename(8:12)`, so the decks use `TYPE=ORIFICE MS_MS`.
  - `*FILM` / `*RADIATE` on an element-face surface with the face number left out (`F`,
    `R`) is an input error in the gold. Only `*DFLUX` accepts `S`.
  - `RxNUy` with a non-empty `y` is rejected by radiates.f (only `RxNU` works).
  - Quoted file names in `*VIEWFACTOR` INPUT=/OUTPUT= keep a trailing quote, for example
    the gold writes `platesvf.vwf "`. The decks use unquoted names.
- **Out of the manual's scope.** The undocumented network types in fluidsections.f (ORBG,
  ORB1/ORB2, ORFS brush seals, ACCTUBE, RCV*, ...) and their checkinputvaluesnet branches.
  Most of checkinputvaluesnet.f is error checks (one exit each) or code that cannot be
  reached: the generic branch catches every LIPI* element before its own checks.
- **Non-thermal parts of initialconditionss.f** (stress, plastic strain, velocity,
  turbulence) belong to other groups.
