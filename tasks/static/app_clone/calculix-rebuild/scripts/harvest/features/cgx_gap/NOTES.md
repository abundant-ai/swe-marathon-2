# cgx_gap: cgx batch cases aimed at code the grader did not reach

115 cases, prefix `xg_`. Each case ends with `cgx -bg xg_<name>.fbl`; a few run a `pre` .fbl
first. They target the cgx functions that GAPS.md lists as uncovered after the graded batch cases
and the scripted GUI sessions (reference build, gcov). Every case exits 0 on the gold and is
stable over two runs (`records.jsonl`, final run). Two cases are deliberate error cases:
`shpe_errors` (undefined points and bad radii for every shape type) and
`inp_user_temp_include` (*TEMPERATURE,USER with an include file that cgx cannot open).
Several normal cases also hit an error branch on purpose, for example unsupported type/format
pairs in `send_names_elsets` and a bad trfm axis in `ds_trfm_tensor`.

## Files
- `gen.py` writes `cases/*` and `cases.jsonl` from the area modules: `gen_send.py` (send writers,
  MPCs, CFD exports), `gen_geo.py` (split, meshing, sweep/copy, nurbs, merge, projection),
  `gen_data.py` (frd/inp/vtk/list readers, datasets, userFunctions, neigh), `gen_more.py`
  (sete, whole-model sweep). Edit the modules and re-run `python3 gen.py`.
  `python3 gen.py <area>` does a dry run.
- `inputs/`: shared inputs copied from other groups (`cant.frd`, `blk.fbd`, `plate.fbd`,
  `sphere_vol.fbd` from cgx_am, `rae2822.fbd` from cgx_nz). Small per-case meshes, .inp decks,
  .frd/.vtk/.lst files are generated into `cases/` by the modules (fixed frd headers).
- `run_gold.sh OUTDIR` builds the throwaway Oddish task that records the cases twice on the
  gold, built with `--coverage`. cgx is built at `-O0`, the same as the coverage run behind GAPS.md. The task
  merges the gcovr trace with the base traces (`trace_batch`, `trace_gui` from
  experiment/cua-controls/coverage/pull3). Local Docker was not available, so every gold run was
  on Oddish (task `swe-m2_software-engineering_calculix-gap-cases-34e92b1e`).
- `records.jsonl`, `cov_merged_summary.json`, `cov_mine_summary.json`: from the final run.

## What the cases cover
| Area | Cases | Targets |
|---|---|---|
| send writers | send_box_* (film/rad/dflux/mflow with ds, sq ranges, cr, n-node; spc/spcf/pres/trac/force/cflux with ds and nor; tmf/sta/crp; ds/ds+/e-ranges; frd bin/dbin; vtk/vtu/dar/lst/stl/seq; "c" option of every format), send_names_elsets, send_mesh_{te4,te10,pe6,pe15} (all writers, frdm, quadlin, dolfyn, sur, slide/slidef), send_shell_faces, send_plane_*, send_beam_edges, send_fbd_subset_writers (fbd with arcs/splines/lcmb/shapes, bp) | pre_write, senddata, sendSet.c (sendFilm, sendPressure, sendQuadLin, sendNames, getNodeNormalen, sendSPC, sendSliders/f), write2*.c, writefbd, writebp |
| sliders | send_slide_sphere, send_slide_ring_{x,y,z}_s | sendSliders s/c |
| OpenFOAM | send_box_foam_ds, send_foam_cyclic_ring | write2foam (dataset files, cyclic cz/rz/vector) |
| MPCs | mpc_cyc_{x,y,z}, mpc_cyc_printflag (r/c/t/p, abq/ans/nas, negative segment count, cycmpcf), mpc_area_ind_{he8,he20,pe6,pe15,te4,te10}, mpc_area_nas_rbe, mpc_area_cylsys, mpc_area_presfit_ring, mpc_area_forced_ring (presfit s/f, slide, forced, gap) | cycmpc, areampc |
| map | map_axisym_r{x,y,z}, map_planar_y_z, post_map_volu_all_ds | areampc map branches, interpol3d |
| duns/isaac | cfd_duns2d_periodic_0..3, cfd_isaac2d_periodic_0..3, cfd_duns2d_open, cfd_duns3d_periodic_0..2, cfd_isaac3d | pre_write duns/isaac block BCs, periodic side tables, valu BCs, write2duns/isaac |
| split | split_tet{4,10}_{oblique,nodal,diag}, split_tet_mark, split_tet{4,10}_by_faces, split_tet10_by_surf, split_body_plane, split_surf_nos, split_lines, split_surf_by_surf | pre_split, genSplitTrias, splitLine, separateSurfs, splitSurf |
| meshing | mesh_block_multi, mesh_he20_multi, mesh_tri_single, mesh_tr3u_lcmb, mesh_torus_{qu4,tr3u}, volu_area_{lin,quad} | thread_genNodeFromBody, meshSurf, mesh_tr3u, torusToNurs, pre_volu/pre_area, shape functions |
| sweep/copy/nurbs | swep_rot_nurbs, swep_shell_quad, swep_whole_model, copy_results_rot_mir, copy_mir_lin, copy_lcmb_nurs, nurs_edges_{2,3}, nurs_redefine, fillet_spline, merge_parts, body_lcmb_edges, proj_rad_lines, del_variants, shpe_errors | pre_swep, copy_set, copyDatasetToNodes, nurs/pre_nurs, createBlendedNurbs, rotateBSpline, mergEntity, pre_proj, pre_del, pre_shape |
| frd reading | read_frd_short_{lazy,direct} (short format, several element types, 8-component blocks, irtype 2, old 4C/5C blocks), read_frd_{bin,dbin}_back, read_frd_dbin_lazy, read_frd_new_and_set | readfrd, readOneNode |
| datasets | ds_calc_stress_{variants,direct} (cylindrical names, complex stress/disp, STRESP), ds_trfm_tensor, post_copy_cyclic_results, post_copy_results_rot_mir | calcDatasets, transformDatasets, copyDatasetToNodes, rectcyl |
| ccx input | inp_solid_types_initial (*INITIAL CONDITIONS of all types on 8 solid types), inp_cfd_faces (*BOUNDARYF, *EQUATIONF, *MASS FLOW), inp_loads_steps (*INCLUDE, *TRANSFORM, *CLOAD, *DLOAD, *FILM, *RADIATE, ...), inp_read_modes, inp_user_temp_include | readccx (getSpcf, getEquationf, getMassflow, getInitialConditions, getCload, pre_setax) |
| other readers/post | read_list_nodes_faces, read_vtk_cells_data, post_call_userfunctions (readskv, dom, ...), post_neigh_{tet_wedge,quadratic}, post_sete_seti, sets_sete_all_types, post_enq_points | readlist, readVtk, userFunction, makeTriFromElems, sete/seti, enquireEntities |

## Coverage (cgx/src lines, base = graded batch cases + scripted GUI sessions)
Merged cgx line coverage: 45629 / 74702 = 61.1 % before, 52486 / 74702 = 70.3 % after (+6857 lines). These cases alone: 36234 lines (48.5 %). Top per-file gains:

| file | before % | after % | covered lines |
|---|---|---|---|
| setFunktions.c | 62.7 | 78.6 | 8949 -> 11208 / 14264 |
| sendSet.c | 60.8 | 79.6 | 1258 -> 1647 / 2069 |
| sendMpc.c | 62.7 | 81.4 | 1286 -> 1669 / 2051 |
| extFunktions.c | 63.3 | 73.3 | 2219 -> 2569 / 3507 |
| copyEntity.c | 45.9 | 70.3 | 657 -> 1006 / 1431 |
| dataMesh.c | 38.8 | 61.2 | 572 -> 902 / 1475 |
| readfrd.c | 48.8 | 76.1 | 520 -> 810 / 1065 |
| readccx.c | 69.6 | 77.9 | 2382 -> 2667 / 3422 |
| shapeFunctions.c | 53.1 | 80.3 | 547 -> 827 / 1030 |
| userFunction.c | 23.8 | 91.3 | 77 -> 295 / 323 |
| uselibSNL.cpp | 52.3 | 66.1 | 810 -> 1024 / 1549 |
| makeTriFromElems.c | 55.1 | 89.1 | 274 -> 443 / 497 |
| pickFunktions.c | 57.6 | 60.4 | 3114 -> 3264 / 5404 |
| meshSurf.c | 81.5 | 86.9 | 2185 -> 2329 / 2681 |
| meshSet.c | 69.4 | 72.0 | 3596 -> 3730 / 5178 |
| readVtk.c | 52.6 | 84.8 | 173 -> 279 / 329 |
| write2foam.c | 60.8 | 80.5 | 265 -> 351 / 436 |
| defineEntity.c | 75.5 | 78.0 | 2156 -> 2228 / 2857 |
| mergEntity.c | 63.8 | 74.0 | 388 -> 450 / 608 |
| writefbd.c | 72.9 | 86.3 | 315 -> 373 / 432 |
| calcWeight.c | 0.0 | 51.5 | 0 -> 53 / 103 |
| selectDisplayFaces.c | 91.0 | 96.9 | 744 -> 793 / 818 |

## Dropped cases and gold problems
- Gold segfaults (dropped): `send <set> abq|ans slide rx|tx|ry|ty|rz|tz` on the he8 ring sectors of
  send_slide_ring_* (abq and ans variants; only the `slide s` variant is kept); `nurs !` on a
  5-edge blended surface (nurs_edges_5); `send out frd ds` after reading the hand-written
  short-format frd (read_frd_short_*: writing all datasets back crashes, so those cases now write
  the mesh only).
- Timeouts: `sys` waits on stdin for a confirmation in the gold build (ALLOW_SYS is off), so a
  case using it hangs until the 150 s timeout (first smoke run, first send_box_frd_bin). No case
  uses `sys`; files are passed between steps with pre-step .fbl files.
- Nondeterministic gold output, worked around:
  - A bare `ds` (no parameters) prints an uninitialised buffer ("ERROR: Parameter:<garbage>"), so
    all bare `ds` lines were removed.
  - `send <set> frd nor` writes uninitialised material numbers into surface.frd; removed from the
    send_mesh_* cases.
  - *FILM labels without a face number (F, FNEG) give a random face index; removed.
  - Threaded tr3u meshing sometimes reorders a blank line in stdout, so mesh_tr3u_lcmb sets
    `asgn thrds 1`.
- Not reachable in batch mode: readIsaac, readDuns, readNastran, readstep, readTG and the other
  start-up readers (`cgx -isaac2d ...` etc.). They run from idleFunction after glutInit, so they
  need a display, and `cgx -bg` exits right after the command file. readFoam needs a case
  directory tree, which flat inputs and the disabled `sys` cannot build. fillNurbsSurf returns
  at once in batch mode. calcAnimation and calcSequence are display-driven. Tet meshing
  (TetGen/Netgen) is not installed.
