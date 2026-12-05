# sensitivity group (ccx)

Written by the group's subagent; its final recording step failed on a tool error and was
finished by the coordinator (2026-11-27).

## Cases

`gen.py` writes `decks/*.inp` and `cases.jsonl`: 54 cases, 47 exit 0, 7 deliberate errors
(exit 201), all stable over two runs, no NaN or Infinity in any `.dat`/`.frd`.

Covered:
- `*SENSITIVITY`: plain, NLGEOM, WRITE then READ (the READ case copies the `.sen0`/`.sen1` files
  the WRITE job produced).
- `*DESIGN VARIABLES`: TYPE=COORDINATE and TYPE=ORIENTATION; missing TYPE (error).
- Design responses: MASS, STRAIN ENERGY, ALL-DISP, X/Y/Z-DISP, MISES, PS1, PS3, MODALSTRESS,
  PEEQ, EIGENFREQUENCY (also cyclic, for C3D8, C3D10, C3D15), GREEN.
- Elements: C3D8, C3D8R, C3D8I, C3D20, C3D20R, C3D4, C3D10, C3D6, C3D15, CPS/CPE plates, S8R.
- `*FILTER`: every option combination. `*FEASIBLE DIRECTION`: both methods, LE/GE constraints,
  TARGET=MAX. `*GEOMETRIC CONSTRAINT`: all five types with `*INITIAL MESH` and a packaging
  envelope. `*ROBUST DESIGN` with `*CORRELATION LENGTH` and `*GEOMETRIC TOLERANCES` (with and
  without CONSTRAINED, and 2D).
- Loads: pressure, centrifugal, gravity, thermal.
- Errors: READ/WRITE conflict, `*OBJECTIVE` and `*FILTER` outside their steps, unknown geometric
  constraint type, undefined design response in `*CONSTRAINT`, robust-design accuracy outside
  (0,1). `f_sens_err_eig_nofreq` prints an error but exits 0 (gold behaviour, kept).

## Coverage

Merged ccx line coverage 63.5 % -> 65.3 % (82,772/126,737; +2.2k lines in 89 files). Largest
gains: normalsonsurface_se +113, resultsmech_se +100, e_c3d_se +92, constassembly 0 -> 89,
getdesiinfo2d 0 -> 87; thicknessmain, packagingmain, transitionmain, geometricconstraints,
calcfeasibledirection_gd and readsen from zero to covered.

## Dropped (in `gen.py`'s DROP)

Gold crashes (segfault): orientation sensitivity with MASS or STRAIN ENERGY responses (even on a
variant of upstream `sens_disp_orien`), C3D8R with a MISES response, SPRINGA elements in a
coordinate sensitivity (`st_c3d8_springs`), S8R composite shell sensitivity
(`pl_s8r_composite`), `cyc_c3d20r_eig_explicit`. Other: `rd_cps8` (SPOOLES failure, exit 255),
`nl_c3d8_peeq` and `st_c3d4_disp_defaultfilter` (NaN in `.frd`).

## Gold quirks (worked around)

- A PACKAGING constraint under gradient descent always gives NaN (its bound is fixed at 0); tested
  under gradient projection only.
- An explicit absolute bound of 0 in `*CONSTRAINT` gives Infinity under gradient descent instead of
  the initial value the manual describes.
- MAXGROWTH/MAXSHRINKAGE without `*INITIAL MESH` gives NaN.

## Not covered

- `e_c3d_duds.f` and `dudsmain.c` are dead code (nothing calls them): exclude from the in-scope
  denominator.
- Composite-layer and user-element branches, coupled temperature-displacement sensitivities, and
  the local-orientation branch of `extrapolate_se.f` (always called with it off).
