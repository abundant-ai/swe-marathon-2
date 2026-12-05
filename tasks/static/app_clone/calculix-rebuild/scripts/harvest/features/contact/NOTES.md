# contact group: contact, ties and constraints (ccx)

`gen.py` writes every deck (`decks/f_con_*.inp`) and `cases.jsonl`. The decks use small structured
meshes from `mesh.py`: bricks of hexahedra, wedges or tetrahedra (linear and quadratic), 2-D quads
and ring sectors. Re-running `python3 gen.py` gives the same files. `quick.sh` does a single
non-coverage check run, `cov.sh` does the record and coverage run (inside `calculix-gold:2.24-cov`),
and `covdiff.py` compares per-file coverage against the base.

## Cases: 155 (144 exit 0, 11 deliberate input errors, all stable over two runs)

| area | keywords and options covered | cases |
|---|---|---|
| node-to-surface | `*CONTACT PAIR` TYPE=NODE TO SURFACE, SMALL SLIDING, ADJUST=value and ADJUST=nset, nodal slave surface; LINEAR (K, sigma_inf, c0; defaults; K=0 warning), EXPONENTIAL, TABULAR, HARD (warning); friction stick and slip, curved punch, tets and wedges | 14 |
| surface-to-surface | linear, exponential with gap, tabular (also temperature-dependent), TIED with tension and shear, HARD on C3D20/C3D20R, `*CLEARANCE`, SMALL SLIDING warning, tilted C3D8I, sliding friction, two pairs with different interactions on one master, tet/wedge/C3D20R mixes; `*CONTACT PRINT` CF/CFN/CFS with SLAVE/MASTER | 14 |
| mortar | true hard contact (no `*SURFACE BEHAVIOR`), LINEAR, EXPONENTIAL, TIED, `*CLEARANCE`, friction (slide, stick, default stick slope), C3D20, C3D10 and C3D6 masters, symmetry-plane SPCs on slave nodes (x, y and xy), non-symmetric model, curved slave with two materials | 13 |
| 2-D contact | CPE4 NTS with friction, CPE8 and CPS4 STS, CAX8R STS tabular | 4 |
| thermal contact | `*GAP CONDUCTANCE` (constant, pressure and temperature table) in coupled steady and transient and uncoupled temperature-displacement runs, and in pure `*HEAT TRANSFER` (NTS, STS tied); `*GAP HEAT GENERATION` with the computed and the given slip velocity | 9 |
| dynamics | `*CONTACT DAMPING` (with and without TANGENT FRACTION) in implicit `*DYNAMIC` impact; TYPE=MASSLESS explicit impact | 3 |
| step changes | `*CHANGE SURFACE BEHAVIOR`, `*CHANGE FRICTION`, `*CHANGE CONTACT TYPE,TO MASSLESS`, `*MODEL CHANGE,TYPE=CONTACT PAIR` REMOVE/ADD, `*CONTACT OUTPUT` with TIME POINTS, `*CONTACT PRINT` TOTALS=YES/ONLY with CELS/CNUM, `*CONTACT FILE,CONTACT ELEMENTS` | 6 |
| `*TIE` | C3D20/C3D8 and C3D8/C3D20R non-matching, nodal slave (also from a GENERATE set), POSITION TOLERANCE, ADJUST=NO, slave out of tolerance (no-MPC warnings), tet/wedge masters and slaves, partial overlap, heat transfer, coupled thermal, frequency; two data lines (warning) | 16 |
| cyclic `*TIE` | CYCLIC SYMMETRY with `*CYCLIC SYMMETRY MODEL` (N, NPHYS, NGRAPH, CHECK=NO), static centrifugal and frequency with `*SELECT CYCLIC SYMMETRY MODES`, face and nodal surfaces, non-matching sides with POSITION TOLERANCE, C3D20R/C3D10/C3D15/C3D6 sectors | 9 |
| `*RIGID BODY` | NSET with REF/ROT NODE, default nodes, ELSET with C3D20/C3D10/C3D4/C3D6/C3D15/C3D8R, GENERATE sets, reference node inside the body, two bodies with a large rotation; warnings for no set and undefined set | 12 |
| `*COUPLING` | `*KINEMATIC` (all dofs, partial dofs, rectangular and cylindrical ORIENTATION, REF NODE as nset, NLGEOM) and `*DISTRIBUTING` (forces, moments, orientation), both on C3D20/C3D10/C3D4/C3D6/C3D15 faces; `*DISTRIBUTING COUPLING` with weights and with an nset under a prescribed displacement | 19 |
| `*MPC` | PLANE (node list and nset), STRAIGHT, BEAM (list and nset), MEANROT (prescribed rotation and torque), DIST, PLANE and STRAIGHT under a large rotation | 10 |
| `*EQUATION` | multi-term, nset as the dependent term, REMOVE and REMOVE ALL in step 2, temperature dof 11 | 5 |
| discrete | `*GAP` GAPUNI (clearance, stiffness/tension, inclined direction), `*SPRING` SPRINGA linear and nonlinear temperature-dependent, SPRING1, SPRING1 nonlinear, SPRING2 with ORIENTATION, `*DASHPOT` DASHPOTA in `*DYNAMIC` (also with GENERATE sets and temperature tables) | 10 |
| errors | no PRESSURE-OVERCLOSURE, c0=0, no TYPE, unknown interaction, undefined ADJUST set, `*KINEMATIC` without `*COUPLING`, unknown MPC type, bad equation dof, missing tie surface, tie without NAME, wrong cyclic sector count | 11 |

## Coverage (ccx, lines)

- Contact/constraint target files (regex in `covdiff.py`, 13,274 lines): 8,918 to 9,988 covered
  (67.2 % to 75.2 %). Per-file numbers are in `cov_target_files.txt`. The biggest gains were
  trafontmortar2.c 630 to 811, slavintmortar.f 290 to 384, springstiff/springforc_f2f_th.f 0 to 71/67
  (face-to-face thermal contact), rigidbodys.f 57 to 125, cyclicsymmetrymodels.f 444 to 498,
  couplings.f 335 to 382, surfacebehaviors.f 94 to 140 and frictionheating.f 76 to 113.
- Merged ccx total: 80,502 to 82,095 of 126,737 lines (63.5 % to 64.8 %).
- `cov_mine_trace.json` is this group's gcovr tracefile, which can be merged with the other groups'.

## Dropped or not covered

- Gold crashes (dropped): implicit `*DYNAMIC` with TYPE=MORTAR (segfault in increment 1);
  `*EQUATION,REMOVE` in step 1 (segfault, though equations.f has an error message for it); CAX4
  node-to-surface contact (glibc "double free or corruption" abort, both linear and exponential).
- Gold errors that are not useful cases: 2-D mortar (CPE4, CPE8, CAX4), where the slave nodes are
  dependent in the 2-D expansion MPCs (spcmpcmortar error); `*MODAL DYNAMIC` with a dashpot (the
  subspace integrator does not converge); node-to-surface implicit impact (runs out of increments
  or cuts back too often).
- Unstable on the coverage build (dropped): `*COUPLING` with an undefined SURFACE. It exits 201
  on the plain gold but 16 with differing stdout under gcov.
- Not error cases (gold accepts the input): `*CONTACT PAIR` inside a step, and `*SURFACE BEHAVIOR`
  after `*MATERIAL`. Both were dropped. `*TIE` with two data lines only warns (kept as
  `warn_tie_two_lines`).
- Not in 2.24: LINMORTAR, PGMORTAR and PGLINMORTAR are not accepted by contactpairs.f (only NODE TO
  SURFACE, SURFACE TO SURFACE, MORTAR and MASSLESS), so they are not tested. FLUID PERIODIC and
  MULTISTAGE ties are not covered: MULTISTAGE needs two coincident datum sectors, and FLUID PERIODIC
  needs CFD.
- Dead or unreachable code: modifympc.f, genmpc.f, storecontactdof.c, decascade_mortar.c and
  writempc.f have no live caller. equationcheck.f is called only from the network-fluid path.
  Most remaining lines in trafontmortar2.c are "something went wrong" stops, or branches for slave
  nodes with a single free dof other than z.
- USER variants (`*GAP CONDUCTANCE,USER`, `*GAP HEAT GENERATION,USER`, user MPCs) need compiled
  user routines, so they are not covered. Mortar penalty contact converges only in a narrow
  parameter range (LINEAR needs K of at least 1e8 here), so the mortar decks use settings that
  converge cleanly.
