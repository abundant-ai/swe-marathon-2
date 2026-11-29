# gui group: cgx interactive GUI sessions

19 scripted sessions in `sessions_extra.py`. It imports `gui_sessions.Session` and leaves the
seven base sessions unchanged. Run one or all of them with
`sessions_extra.py <name|all> <out> --runs 2`, or use `run_cov.sh` inside `calculix-gold:2.24-cov`,
which runs the sessions twice, checks stability and writes coverage. `make_records.py` writes
`cases.jsonl` and `records.jsonl` from `runs/stability.json`.

Each session runs in a fixed work directory, `/tmp/gui-work/<name>`, because cgx writes the input
path into graph files. The session table lists its inputs: `plate.fbd` (a 2x2 surface plate),
`src/lines.fbd` (the plate's lines only), `src/block.frd` (a 4x4x2 C3D8 block, NLGEOM,
4 increments of DISP/STRESS/ERROR; made by gold ccx from `src/block.inp`), and `src/.cgx`
(`menu`/`subm` lines that build the User menu). Picks rely on one fixed view: after `rot -z` and
`frame`, model point (X, Y) is drawn at pixel (234+24X, 546-24Y). Menu entry positions were
measured from screenshots (see the docstring; `dev/` has the probe helpers).

## Coverage (manual sections)

- Datasets menu: step submenus, datasets, the -Entity- submenu and the -Parameter- submenu (graph).
- Viewing: every entry, including Flip shell elements, Illuminate Backface, Move-Z/Zoom with a
  middle-button drag, Vector-Plot, Add-Displacement, Shaded, Ruler, Bad Elements and all 7 colormaps.
  Also wheel zoom. Rotate/zoom/pan drags are already covered by the base session `mouse_view`.
- Animate: all Tune, Steps and Time entries, Real Displacements, Static Model/Element Edges,
  Start, frame stepping with the middle/right button in the menu area, and a Dataset Sequence
  chosen through the Datasets menu.
- Frame, Zoom (2 clicks), Center, Enquire (click on node / on empty space); Orientation +y.
- Cut: X/Y/Z plane, Vector, Node 1-3, switch plot, Uncut. Graph: Length, Datasets, Time, plus the
  "no sequence" message. Hardcopy: Tga/Ps/Gif/Png. Help: quick reference and both manuals
  (after `asgn browser true`). User menu: entries and a submenu.
- Toggle CommandLine: commands typed in the graphics window, history (Up/Down), cursor editing
  (Left/Right/BackSpace), PAGE_UP/PAGE_DOWN over sets and datasets, `view cl`.
- q-commands with their documented keys: qadd (incl. `t25` face tolerance, a/i/r modes, w, u),
  qrem, qenq (n/e/f, a/r, m+h/l/u, t to qtxt and back), qtxt (g, a+area, v/f/n, p/m/b, d), qdis
  (n, c, m plane, f face), qcnt, qcut (x/y/s/u, n+v vector), qseq (nodes, lines, digit key),
  qnod (p/m/u), qmov (n/m/u/n), qflp (e/s/a), qmsh (l+digit, b+digit, s, h/t/d/m, e, x, c,
  n+f element), qdiv/qbia (digits, space + 2 digits, a/r, i, c), qsur (1-4 edges, l + g for tr6u,
  u), qbod (a/r/s/g), qpnt (g/p/m/u, w), qlin (b/g, c, t, m, u, l+p with typed displacement, s),
  qnor (3 p + typed length), qspl, qint, qfil, qshp (p/g/h/s/c), qali, qdel (s/l, a/r/p).

## Results

- 19 cases, all `stable` in `records.jsonl`. Both runs end "ok" (cgx exits through `quit`). The
  masked terminal logs are equal, and all files are byte-identical or pixel-identical (png). Several sessions
  also check error messages: unknown-key or nothing-picked messages, "No sequence was
  defined", "could not combine the selected surfaces", qsur "less than 3 edges", "orientSurf
  failed". No session is an error-only case.
- Volatile output the grader must mask: `hcpy_1.ps` `%%CreationDate`. PNG bytes differ between
  runs (ImageMagick metadata) while the pixels are identical. Even animation sessions were
  pixel-stable, because the pointer stays outside the drawing area.
- Coverage: cgx total 22460 -> 28368 lines (32.8% -> 41.4% of 68543).
  pickFunktions.c 0 -> 2746 (53.9%), plotFunktions.c 467 -> 993 (29.5%), graph.c 20 -> 288 (37.4%),
  cgx.c 1697 -> 2794 (65.3%), extFunktions.c 1170 -> 1359 (41.4%), mergEntity.c 0 -> 214,
  dataMesh.c 318 -> 469, extGL.c 68 -> 127.

## Not covered / caveats

- Start Recording Gif-Movie: frames depend on how often the window is redrawn, so the output
  is nondeterministic. Left out.
- QUIT menu entry: left out (`quit` is typed instead, so gcov data is flushed). -Parameter- graph
  and Graph menu call gnuplot/gv, which are not installed. "sh: gnuplot: not found" lines
  appear in the log, consistently in both runs.
- The qmsh surface split (`b`) found no surface ("No surfaces selected"); splitSurf and
  combineSurfs bodies are not reached. Vector needles (drawNodes_vector) were not drawn.
- `ds` without arguments prints uninitialised memory ("Parameter: ���� not recognized"). It was
  removed from the sessions.
- Base `gui_sessions.py` issue (not changed): with `cgx -b` there is no Datasets entry, so
  every main entry moves up by one. The base sessions `prepro_mesh`/`prepro_build` therefore open
  Animate, not Viewing, which does nothing without datasets. `menu(..., ds=False)` here
  handles that.
