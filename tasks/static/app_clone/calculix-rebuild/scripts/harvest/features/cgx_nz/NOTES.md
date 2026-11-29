# cgx_nz: cgx batch commands n..z

`python3 gen.py` regenerates `cases/*.fbl`, the small data files and `cases.jsonl`. All cases run
`cgx -bg <case>.fbl`. 18 of them first build a result: `mk.fbl` (or `mk20.fbl`) meshes `blk.fbd`
and writes `all.msh` plus node sets, then `{"job": "blkr"}` runs `blkr.inp` (heat transfer,
thermal stress, load step) and the case reads `blkr.frd nom` onto the same mesh.

## Coverage of the manual

- Geometry: `pnt` (coords, `!`, on a line, between points, from nodes), `node` (define, 0/1
  update flag, `!`, `v`, `vs`), `nurl`/`nurs` (DEFINE with and without COMPACT, CONTROL, KNOT,
  END, `nurs ! set`), `shpe` (pln, cyl, con, tor, sph, `!`), `surf` (blend, `!`, set), `proj`
  (tra, rot, rad, nor; onto shapes, surfaces and nodes), `swep` (tra, rot p1 p2 / axis /
  point+axis, scal, rad, mir, nor, `a`; geometry, shells to volumes), `split` (line by point,
  surfaces by a plane shape).
- Sets: `seta` (all types, ranges with step, wildcards, `se`, `ld<div>`, `!` disjunct meshes and
  line loops, masked values), `setc`/`seto`/`setl` (open, close, lock, unlock), `sete`
  (min/max/strict), `seti`, `setr` (incl. line types `la`/`ll`/`ls`), `seqa` (nod, pnt, afte,
  befo, end), `seqc`, `rnam`, `zap`, `new`, `typs`.
- Values and control: `valu` (push/pop and all operators), `stack` (on/free, `prnt st [si]`),
  `read <file> stack`, `while`, `test` (v/n/e/p/l/s/b/se, file with and without a string,
  `i`), `stop` (in a nested command file), `proc ddiv`, `subm`.
- Results: `trfm` cyl/rec (single and range), `thrs` (h, l, t, o), `volu` (with and without
  density, with a dataset), `norm`, `txt` (n/v/t/e/f/l/r/s flags, offsets, descriptions, `!`).
- `prnt`: se, se wildcard, se `range`, sq, n, e, f, p, l, s, b, L, S, sh, v, col, amp, mat, par
  (all and one), usr, eq, st, st si, in, ve, capt, ulin.
- `read`: fbd (+add), inp (plain, add, nom, ext, new), frd (plain, add, ext, nom, new, setname,
  binary written by `send ... bin`), stl (ascii, binary, written by cgx), vtk (he8, he20, pe6,
  pe15, qu4, tr6), netgen `.vol` (plain, ndsb, add), NETGEN edge file `edg`, list files (`-n<col>`,
  `-e<col>` with faces), `stack`. `save` (with `.fbb` backup).
- `send`: formats abq, ans, ast, dar (+v7.1), dyn, frd, gmp, lst, nas, pat, sam, tcg, vtk, vtu,
  stl, ng, fbd (plain, c, e, f), init, skv, seq, foam (patch/wall, cyclic, with results),
  dolfyn, duns, isaac (airfoil example with block mesh and `valu` boundary data). Options: ds,
  ds+, ds<n>, ds<n>+, `e` lists, bin, dbin, comp, c, tmf, sta, crp, quadlin (he20, pe15),
  names/nam/raw (one set and all sets; dyn with `#id`), sur (+/-, frd sur, frd nor), spc (dofs,
  value, ds, nor with 1 or 3 factors, nor ds, t, p), spcf, slide (s, c), slidef, trac, pres,
  film (value, n<node>, ds, sq range), rad (value, cr, ds), dflux, mflow, cflux, force, mpc
  (rotation, v<node>, n<node>), for abq/ans/nas where supported.
- Two-set send: cycmpc (r/c/t/p around x, y, z; with and without segment count; c/u; abq, nas,
  ans; he8, he20, pe6, pe15), cycmpcf, areampc (123 c/u/f, t, p, slide, presfit f/s/s<val>; abq,
  nas, ans; independent side he8, he20, pe6, pe15, qu4, qu8, tr3, tr6), gap. `neigh` (tie, tie
  yes, con with and without stiffness, con tie, nsc, nsc tie, equ for abq/ans/nas, equ with dofs).
- Display commands that only change GUI state in `-bg` mode (`plot`/`plus`/`minus` variants,
  `rot`, `zoom`, `scal`, `view` options, `steps`, `wpos`, `wsize`, `ulin`, `rep`, `ucut`, `ori`)
  run in one case (`display_cmds`), checked through `prnt ve`, `prnt ulin` and `prnt in`.

## Counts

169 cases, all exit 0, all stable in `records.jsonl` (two runs each). Three cases exist mainly for
their error messages (`err_send`, `err_read`, `err_sets`) and `stop_nested` shows that `stop`
ends a batch run. Many other cases also contain a few deliberate error lines (missing special
sets, unsupported format/option pairs). Nothing was dropped as a whole case, but commands that
crash the gold binary were taken out (see below).

## Coverage (lines, base -> base + this group)

Merged cgx total: 32.8 % -> 47.9 % (22460 -> 32822 of 68543). This group alone: 37.3 %.

| file | before | after |
|---|---|---|
| sendSet.c | 3.5 % | 61.7 % |
| sendMpc.c | 16.6 % | 59.7 % |
| readccx.c | 69.9 % | 70.1 % |
| readfrd.c | 31.8 % | 42.0 % |
| readVtk.c | 0 % | 51.1 % |
| write2foam.c | 0 % | 64.5 % |
| writefbd.c | 34.9 % | 70.3 % |
| makeTriFromElems.c | 20.6 % | 55.5 % |
| uselibSNL.cpp | 47.2 % | 51.5 % |
| shapeFunctions.c | 40.2 % | 47.4 % |
| setFunktions.c | 18.2 % | 49.7 % |
| readNG / readStl / readEdges | 0 % | 70 / 80 / 71 % |
| write2isaac / write2duns / foamFaces | 0 % | 83 / 84 / 94 % |
| readstep, readFoam, readIsaac, readDuns, readNastran, generateTet.cpp | unchanged | (not reachable, see below) |

`mine_trace.json.gz` is this group's gcovr tracefile (gunzip before merging).

## Not covered, and why

- Gold crashes (commands removed from the cases): `send <set> abq slide rx|ry|rz|tx|ty|tz`
  aborts (`munmap_chunk(): invalid pointer`) on every set tried; `tra u|d|l|r|f` segfaults in
  `-bg` mode; `send all isaac` segfaults on a 3D block mesh (the 2D airfoil works); `thrs`
  without a loaded dataset segfaults.
- `readstep.c`, `readNastran.c`, `readIsaac.c`, `readDuns.c` are only reached through command
  line options (`cgx -step`, `-nas`, `-isaac`, `-duns`); the case format only runs `cgx -bg`.
- `readFoam.c`: `read <dir> foam` needs `<dir>/constant/polyMesh/*`, but inputs are copied flat
  into the work directory and nothing in cgx can create directories.
- `sys`: needs `ALLOW_SYS` in `$HOME/.cgx`; HOME is `/root` in the image and outside the work
  dir. Without it cgx waits for an answer on stdin.
- `generateTet.cpp` (tet meshing) calls the external `tetgen`/`ng_vol`, which the image lacks;
  meshing itself belongs to the m-group anyway.
- Old-style frd blocks (readfrd flags 4/5/7/9) and the vtk reader's other cell types would need
  hand-written legacy files that nothing documents.
- GUI-only `q*` commands and `hcpy` images are the GUI group's.

## Harness issue (not fixed here, shared script)

`normalize.py` is meant to drop the `.frd` DATE/TIME header lines that cgx echoes while reading
(`record:    1UTIME ...`). Its pattern expects `record: ` plus four spaces (five in total), but
cgx prints `record:` plus four spaces, so the echoed time is not masked. Every case that runs
ccx and then reads its `.frd` in the same case (18 here, and the same holds for other groups)
can show as unstable when the two runs straddle a clock second. One such flake appeared during
development (`thrs_groups`). The final recording was stable, but the pattern should be
`(record: {1,4})?` or similar.
