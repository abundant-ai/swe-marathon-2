# control group (ccx): element types, step control, output, model-change keywords

`gen.py` (with `meshlib.py`, a structured-mesh writer) generates every deck into `decks/` and
writes `cases.jsonl`. Run `python3 gen.py`, then `./cov.sh` (records the cases and merges coverage),
`./quick.sh <ids>` for a quick single run on the gold, and `python3 cmp.py cov_merged_summary.json`
for the per-file gain.

## Cases: 78 (64 exit 0, 14 deliberate errors; 4 dropped)

All 78 were stable over two runs in the final recording. The one exception is noted under
"Problems" below.

- **Element types:** C3D10T; C3D6/C3D15 wedges; CPS3/4/4R/6/8/8R; CPE3/4/4R/6/8/8R (thermal);
  CAX3/4/4R and CAX6/8/8R (pressure, CENTRIF); M3D3/4/4R/6/8/8R with *MEMBRANE SECTION;
  S3/S4/S4R/S6/S8/S8R; composite S8R/S6 (COMPOSITE, ply orientations, OFFSET, OUTPUT=3D layers);
  S8R with OFFSET + *NODAL THICKNESS + *NORMAL; EDNOR1..4 on quad and triangular shells.
- **Beams:** B21 frame; B31/B31R/B32/B32R with RECT and CIRC sections, OFFSET1/2 and
  ORIENTATION, and SECTION FORCES output; B32R PIPE/BOX through *BEAM SECTION and the obsolete
  *BEAM GENERAL SECTION (one U-profile with t2=0); U1 user beam with a GENERAL section.
- **User and discrete elements:** US45 user shell (static with temperature, then frequency, SMID/SPOS/SNEG);
  SPRING1 + MASS frequency; SPRINGA nonlinear and temperature-dependent; SPRING2 with dofs and
  orientation; DASHPOTA + SPRINGA + MASS implicit dynamics; GAPUNI closing and reopening.
- **Sets defined with GENERATE:** two cases put every set reference in a reader on the generated-set branch:
  beam *NODAL THICKNESS / *SPRING / *MASS / *GAP, and *SOLID SECTION / *CHANGE SOLID SECTION /
  *MODEL CHANGE / *TRANSFORM.
- **Step control:** *AMPLITUDE TIME=TOTAL TIME, SHIFTX/SHIFTY, TIME DELAY, USER (uamplitude
  QUADRATIC); *TIME POINTS GENERATE and TIME=TOTAL TIME; *CONTROLS TIME INCREMENTATION, FIELD,
  RESET, CONTACT, LINE SEARCH, NETWORK, CFD (plus MATERIAL RAMPING and bad values as errors);
  *STEP AMPLITUDE=STEP/RAMP, PERTURBATION (frequency, buckle), INC, INCF, SHOCK SMOOTHING,
  THERMAL NETWORK; *STATIC DIRECT, TIME RESET, TOTAL TIME AT START, SOLVER=ITERATIVE
  SCALING/CHOLESKY, and PARDISO (not linked: error).
- **Restart:** WRITE FREQUENCY=1 then READ STEP=2; WRITE FREQUENCY=2 OVERLAY then READ (last).
  These are two-job cases that copy `.rout` to `.rin`.
- **Submodel:** two-job cases where the global model runs first. Covered: TYPE=NODE with GLOBAL ELSET and two global steps;
  TYPE=SURFACE with *DSLOAD,SUBMODEL; *TEMPERATURE,SUBMODEL from a heat-transfer global; and
  globals written as binary float and binary double frd.
- **Mesh and model changes:** *CHANGE SOLID SECTION; *MODEL CHANGE REMOVE, ADD=STRAIN FREE,
  ADD=WITH STRAIN, MECHSTRAINTORESIDUAL; *REFINE MESH (E criterion with ELSET on C3D10, ENER on
  C3D4, SMOOTHING ONLY); *CRACK PROPAGATION (embedded square S3 crack, uncracked block run first).
- **Output:** *NODE PRINT/*EL PRINT with TOTALS=YES/ONLY, GLOBAL=YES/NO, FREQUENCY, TIME POINTS;
  whole-element variables EVOL, EMAS, ELSE, ELKE; S, E, ME, PEEQ, ENER, COORD, HFL, NT, RFL, U,
  V, A, RF; *NODE FILE/*EL FILE (THE, ZZS, ERR, NOE, HER, OUTPUT=2D/3D, CONTACT ELEMENTS, LAST
  ITERATIONS); *OUTPUT, *NODE OUTPUT, *ELEMENT OUTPUT (binary, DOUBLE) for plane, shell, beam,
  wedge, tet and axisymmetric meshes; *SECTION PRINT SOF/SOM/SOAREA; *CONTACT FILE/OUTPUT.
- **Loads:** *DLOAD P1..P6, P (shells/membranes), P2 on beams, BX/BY/BZ, GRAV, CENTRIF, NEWTON
  (with *PHYSICAL CONSTANTS), EDNOR; OP=NEW/MOD on *CLOAD/*BOUNDARY/*DLOAD with amplitudes;
  *TEMPERATURE with amplitude and OP=NEW; *DISTRIBUTION + *ORIENTATION; *TRANSFORM R and C;
  *SURFACE TYPE=NODE slave in a *TIE; *INCLUDE (quoted and unquoted, model and step data); *HEADING.
- **Errors (14), plus one warning-only case:** linear beam with CIRC; malformed and reversed GENERATE
  ranges; *NGEN/*NFILL/*ELGEN, which are not ccx keywords (warnings only, rc 0); missing *INCLUDE
  file; unnamed *AMPLITUDE/*TIME POINTS and an undefined amplitude; *MODEL CHANGE ADD+REMOVE;
  bad *CHANGE SOLID SECTION; out-of-range *CONTROLS; *RESTART,READ without a .rin; *SUBMODEL
  with a missing global frd (rc 16); bad set references in *MASS/*SPRING/*GAP/*NODAL
  THICKNESS/*NORMAL/*TRANSFORM/*DISTRIBUTION; NEWTON without a gravity constant; *STEP INC
  exceeded.

Dropped:
- M3D8R membrane inflated under NLGEOM pressure. The gold segfaults without prestress, and
  fails with too many cutbacks when prestressed first.
- US45 with INTEGRATION POINTS=4. The gold aborts with `free(): invalid pointer`, because
  the element needs 12 points (4 in-plane x 3 through the thickness). The kept case uses 12.
- A crack LENGTH=INTERSECTION twin. Its output was identical to the CUMULATIVE case.

## Coverage (lines, ccx). Base, then base + this group

Merged total: 80502 -> 82207 of 126737 (63.5 % -> 64.9 %, +1705 lines).

| file | base | merged |
|---|---|---|
| us4_sub.f | 0/266 | 251/266 |
| e_c3d_us45.f / resultsmech_us45.f | 0/84, 0/185 | 72/84, 175/185 |
| extrapolate.f | 129/395 | 306/395 |
| controlss.f | 72/245 | 210/245 |
| frd.c | 849/1268 | 958/1268 |
| e_c3d.f | 802/1097 | 839/1097 |
| dloads.f | 152/313 | 192/313 |
| beamsections.f / beamgeneralsections.f | 116/195, 125/272 | 149/195, 153/272 |
| submodels.f / getglobalresults.c | 91/224, 260/326 | 113/224, 284/326 |
| changesolidsections.f | 31/91 | 53/91 |
| springs.f / masss.f / gaps.f | 78/176, 33/64, 40/72 | 99/176, 44/64, 46/72 |
| amplitudes.f / timepointss.f / outputs.f | 46/73, 41/84, 12/38 | 53/73, 45/84, 18/38 |
| modelchanges.f | 72/113 | 80/113 |
| allocation.f | 1309/1594 | 1323/1594 |
| readfrd.c | 349/957 | 358/957 |
| crackpropagation.c, refinemesh.c, restarts.f | 333/451, 315/345, 21/33 | unchanged |

## Not covered, and why

- **dgmres1.f, dgmresmain.c:** unreachable. They are called only from
  predgmres_struct_mt.c, which nothing calls. The reachable GMRES path (dgmres.f) was already
  covered by the base.
- **dqag.f:** used only by the Moehring network element (fluid networks, another group).
- **bdfill.c:** mortar contact (contact group).
- **readfrd.c:** only +9 lines. The two binary-global submodel cases run, but readfrd's
  `fread` branches stay unhit. I did not find out why.
- **Crack propagation and refine mesh:** the new decks exercise other geometry and criteria,
  but the base already covered the same lines.
- **frd.c month names:** depend on the run date.
- **What is left in the keyword readers** is mostly `ier=1` error branches for "increase *_"
  allocation limits and option combinations that need inputs we do not have.

## Problem for the shared harness

`normalize.py` does not mask ccx's echo of frd header records while reading a global or
uncracked frd. ccx prints them as `record:    1UTIME ...`, with four spaces after the colon;
the DROP regex expects five. This affects the submodel, crack and refine cases, whose stdout
then differs whenever two runs straddle a second boundary. Earlier recordings flagged
`f_ctl_submodel_node_displacements`, `f_ctl_submodel_surface_stresses`,
`f_ctl_crack_propagation_embedded_square` and `f_ctl_refine_mesh_*` for this reason. The fix is
to make the regex `(record: *)?    1U(DATE|TIME|COMPILETIME)` (I did not edit the shared script).
