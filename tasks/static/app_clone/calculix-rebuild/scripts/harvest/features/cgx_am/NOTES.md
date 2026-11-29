# cgx_am: cgx commands a–m (batch mode)

118 cases, prefix `f_xa_`. Each case runs one step, `cgx -bg <case>.fbl`. On the gold all 118
exit 0 and are stable over two runs (`records.jsonl`). Three cases exist mainly for their error
messages (`err_ds`, `err_geo`, `help`, which prints "key:HELP ... not known" in batch mode). Many
other cases also hit error branches along the way, such as a missing set or an unknown dataset.

`gen.py` writes every `.fbl` and `cases.jsonl` from `cases_geo.py`, `cases_mesh.py`,
`cases_post.py` and `cases_ctrl.py`. Edit those files and re-run `python3 gen.py`. Helpers:
`run1.sh` runs one `.fbl` on the gold, `look.sh` records selected cases without coverage, and
`funcov.py` prints uncovered lines per function after merging with the base trace.

Inputs: `blk.fbd` (a 2x1x1 block built from pnt, line, gsur and body), `plate.fbd` (one surface),
`sphere_vol.fbd` (upstream `examples/basic`, a curved 5-surface body), and `matamp.inp` (one
brick with temperature-dependent materials and two amplitudes, read by cgx only). `cant.frd`
comes from `cant.inp` (the upstream `beamp.inp` C3D20R mesh with a 4-increment ramped NLGEOM
step and a second 2-increment step, 22 datasets). I ran the gold ccx on it once and ship the
`.frd` as an input. With a `{"job"}` step instead, the cgx stdout echoes the frd's
`record:    1UTIME ...` line. `normalize.py` does not mask that line (see problems below), so
14 cases came out unstable whenever the two runs fell in different seconds.

## Coverage
| Command (manual "Commands") | Cases |
|---|---|
| anim, capt, cntr, cmap, col, flpc, frame, gonly, max/min/mm/maxc/maxr/minc/minr (formats e/f/i, l/u), msg, minus, hcpy (png/ps/tga/gif/make/make ls/clean), cont | scale_display, display_misc |
| area (faces, with a dataset, after cut), length, aver | area_length_ds, body_*, stack_values, aver_pnts, display_misc |
| asgn (n e p l c s b se sh, alpha/beta/nadapt, thrds, mem, usr, tetgen/netgen, rbe, bg, graph, viewer, viewformat, max/maxr/maxc/minc) | asgn_names, mesh_subset_asgn, scale_display |
| bia (line, set, negative factor, mult/div), div (default, line, set, mult/div, auto with and without parameters) | bia_modes, div_modes |
| body (2 surfaces, 6 surfaces, set, `!`), gbod, gsur (3/4/5 edges, lcmb edges, `!`), lcmb (+ADD), line (straight/arc/spline, coded bias, explicit bias, `!`), lnor (points, set, sequence), fil, int, corrad, alias `!`/`%`/`?` | body_*, gsur_lcmb, line_types, lnor, fil_int, corrad, alias_names |
| call (list, hydro, abs, add) | call_user |
| comp (do, up, p, c, e, f, wildcards) | comp_modes |
| copy (scal, tra, rot p1 p2 / axis / p+axis, rad, mir in 3 forms, nor, `a`; geometry, mesh and results) | copy_transforms, copy_mesh_append, copy_results |
| csysa, mata, mats, grpa (+dyna), grps | csysa_nas, mata_grpa, grpa_dyna |
| cut (3 nodes, 3 points, set, 1 node + vector dataset) | cut_plane |
| del (p l s b v se se0 l0 mesh pic S sh) | del_entities, del_shapes_nurbs |
| dist (one set, 1 to 1, 1 to many, tra/rad to a target) | dist_sets |
| ds (select by nr/l/negative, e, + - * / with and without c, s, o, p per entity, r over ranges, g/e/f with node v/vs, eh/ah/a) | ds_* |
| elem (be2 be3 tr3 tr6 qu4 qu8 he8 he20, `!`, from a face set) | elem_types, elem_he20, elem_faces |
| elty (every listed mapped type, tr3u/tr6u with refinement factor and later specialisation, pe6f attribute, listing, lock/ulock, delete) | elty_* |
| enq (rec, cx/cz, set; modes i a h l, with a value; geometry) | enq_modes, enq_geo |
| eqal, eprop | eqal_eprop, eprop_he20 |
| exit, break, if/else if/else/endif, while/endwhile, valu (all operators, push/pop), stack | exit_save, break_file, if_while, valu_ops, stack_values |
| flip (surface, set s/b/e, auto) | flip_modes |
| graph (nr/time/descr, explicit ds+entity and range, length on node sets and lines with +/-/+c, -p, amp, mat, wildcards; asgn graph off/nr) | graph_* |
| gtol (query/auto/value), merg (p l s n e, tolerance, nolock) | gtol_merg, merg, merg_tol_nolock |
| map (volu, surf, x, nex) | map_* |
| mesh (fast, nolength, noangle, length, angle, lonly, block, subset), mids (lin, force, default, gen, rem), mshp, menu, init | mesh_*, mids_*, mshp, menu_init |
| move (tra, scal 1/3 factors ± point, rot axis/points/point+axis, mir, rad axis/point/points, interpolated rot/rad, equ, nor) | move_transforms, move_equ_nor |

Line coverage, base -> base + this group (`cov_merged_summary.json`; my own tracefile is
`cov_mine.json.gz`):

| file | before % | after % | lines |
|---|---|---|---|
| setFunktions.c | 18.2 | 39.3 | 2377 -> 5134 / 13069 |
| extFunktions.c | 35.6 | 54.3 | 1170 -> 1785 / 3285 |
| defineEntity.c | 47.0 | 61.5 | 1244 -> 1627 / 2645 |
| copyEntity.c | 24.5 | 36.9 | 322 -> 485 / 1313 |
| mergEntity.c | 0.0 | 61.2 | 0 -> 311 / 508 |
| meshSet.c | 64.5 | 68.7 | 3060 -> 3262 / 4745 |
| meshSurf.c | 76.6 | 77.2 | 1945 -> 1961 / 2540 |
| graph.c | 2.6 | 70.4 | 20 -> 543 / 771 |
| intpol3.c | 42.7 | 42.7 | 262 -> 262 / 613 |
| dataMesh.c | 23.4 | 28.4 | 318 -> 386 / 1358 |
| cgx.c | 39.7 | 44.9 | 1697 -> 1923 / 4279 |
| userFunction.c | 0.0 | 24.7 | 0 -> 75 / 304 |
| corrad.c | 0.0 | 85.2 | 0 -> 52 / 61 |
| **cgx total** | 32.8 | 42.8 | 22460 -> 29303 / 68543 |

## Not covered, and gold problems (dropped from the cases)
- **Hang:** `seta <set> n|e <a> - <b>` without the trailing step loops forever (`i+=atoi("")`
  in setFunktions.c ~18490). Every range in these cases passes an explicit step of 1.
- **Segfaults (dropped):** `fil` or `int` with a line that does not exist; `font` in `-bg`
  mode; `del sh <shape>` while a surface still references it, followed by `prnt se`.
- **Nondeterministic (avoided):** `prnt mat` and `graph <mat> mat` print an uninitialised
  temperature column when the `*ELASTIC`/`*EXPANSION` data have no temperature (`9.27e-310`
  garbage). `matamp.inp` gives every material temperature data.
- **GUI only in `-bg`:** dataset sequences and animation (`ds .. eh/ah/a`, `anim start`) print
  "ConfigureAndShowWindow_Load: not possible in -bg mode", so calcSequence and calcAnimation
  stay at 0. `hcpy` writes no image (no GL context, and no gs or pstops in the image). Only the
  messages it prints are graded. `help` is "not known" from a command file.
- No gnuplot in the image. `graph` still writes `graph_*.out`, `.out2` and `.gnu`, and prints
  "gnuplot: not found" on stderr.
- `mesh .. tet` and `elty te4/te10` need tetgen or netgen, which the image does not have, so
  they are not covered. Penta types cannot be meshed through `elty` (the manual says so), so
  they only appear as re-attributed swept elements.
- `dist .. rot` and `dist .. nor` gave nan/±1e32 on my geometry, so I kept only tra and rad.
- `prnt l ?<alias>` says "does not exist" on the gold, unlike what the manual describes. The case
  keeps this behaviour.

## For the harness owner
- `normalize.py`: DROP matches `record: ` + 4 spaces (5 spaces after the colon) before
  `1UDATE/1UTIME`, but cgx echoes `record:    1UTIME` (4 spaces after the colon), so the line is
  not masked. Every cgx case that reads a freshly
  produced `.frd` is flaky across a second boundary.
- `graph <set> time <ds> <entity>` writes `graph_<set>_<ds>_<entity>.out` with a header line
  `DATE:          27.11.2026`. That line will differ on another day, so the grader needs to mask
  `^DATE:` in these files (cases `graph_history`, `ds_history`).
