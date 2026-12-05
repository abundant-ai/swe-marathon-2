# Harvest round 3: targeted feature cases (brief for each feature group)

We are building a benchmark task in which an agent reimplements Gmsh 4.15.2 (CLI, `.geo`
language, both geometry kernels, meshers, formats, post-processing, the C/Python API and the
FLTK GUI) from scratch. Its rebuild is graded by running cases against it and against the real
("gold") Gmsh and comparing outputs. Rounds 1 and 2 generated 3,570 generic cases
(`scripts/harvest/gen_cases.py`); line coverage of the gold is now 52.8 % of `src/`. This round
adds hand-written cases that reach the features those sweeps miss. Each group owns one area.

## Your job

Write cases for your group in `scripts/harvest/features/<group>/`, one folder per case:

    features/<group>/<case_id>/cmd     one bash command line, run inside the case folder
    features/<group>/<case_id>/kind    "cli", "py" or "gui" (gui gets an X display, 1600x1000)
    features/<group>/<case_id>/...     every input file the case needs (self-contained)

In `cmd`, `$GMSH` is the gmsh executable and `python3` finds the gold `gmsh.py` on PYTHONPATH.
Typical: `$GMSH case.geo -3 -nopopup -o out.msh`, or `python3 case.py`. Every file the case
writes is kept and compared, together with its stdout/stderr and exit code, so make each case
write the outputs that show the feature's behaviour (meshes, unrolled geometry, views, printed
values). For GUI cases, `scripts/harvest/gui_session.py` drives a session from a steps.json file
(read its docstring; copy it into the case folder; see the `guix` cases in gen_cases.py).

Aim for 80-200 cases that each reach code the earlier rounds did not, judged from
`features/<group>/COVERAGE.txt` (uncovered lines per file after round 2) and the Gmsh sources in
`/private/tmp/claude-501/-Users-adnan-research-swe-marathon-2/637523ee-f7ca-4d7c-9557-1ab3a740f04b/scratchpad/dl/gmsh-4.15.2-source`
(read-only; also has the manual in doc/texinfo, tutorials/, examples/, benchmarks/). Read the
uncovered files to find which user-visible features, options, commands, formats or API functions
lead there, and write cases for those. Look at `gen_cases.py` first so you do not duplicate what
it already generates. Error paths count too (bad arguments, invalid geometry, unsupported
combinations) as long as Gmsh reports them rather than crashing.

## Rules for a good case

- Uses only Gmsh's normal interfaces: command line, `.geo` files, input data files, the Python
  API, the GUI. Nothing that needs network, PETSc/SLEPc or external solvers.
- Runs in under 30 s on the gold (prefer under 5 s), one thread; inputs under 1 MB per case.
  Generate data inputs (meshes, STL, views) with small scripts or by hand rather than copying big
  files. Copying a small tutorial/example file into the case is fine.
- Deterministic: run it twice and check outputs match (see below). Drop or change cases whose
  outputs differ between runs, apart from wall/CPU times, dates and memory figures in logs.
- Must not crash the gold (exit 134/139, "Caught signal") or hang. Known traps: `gmsh.clear()` or
  any later step after recombining or quad-optimising a 3D mesh (abort); partitioning a refined
  and recombined mesh (segfault); writing PDF/EPS after splitting the GUI window; the
  `UntangleMeshGeometry` optimiser (heap corruption); 2D algorithm 9 (packing of
  parallelograms) aborts. Exit code 1 with an error message is fine.
- Case ids: lowercase letters, digits, `_` and `-` only.

## Testing on the gold

The gold is in a local Docker image (arm64, same build as the real environment):

    G=$PWD/tasks/static/app_clone/gmsh-rebuild/scripts   # run from the repository root
    O=<your scratch dir>   # given in your task; outputs go there, never into the repo
    docker run --rm --security-opt seccomp=unconfined -v $G:/s:ro -v $O:/o gmsh-gold-arm64:probe bash -c '
      for r in A B; do GMSH_WRAP="setarch aarch64 -R" bash /s/harvest/run_cases.sh /s/harvest/features /o/$r /opt/gmsh 4 120 <group> > /o/run$r.log 2>&1; done
      python3 /s/feasibility/compare_runs.py /o/A /o/B > /o/compare.txt 2>&1'

`/o/A/<group>__<case>/{log,rc,files/}` hold each case's output; `compare.txt` lists cases that are
not identical between the two runs. You can also run single commands interactively in the image
(`docker run --rm -it ... bash`, gold at `/opt/gmsh/bin/gmsh`, its Python API with
`PYTHONPATH=/opt/gmsh/lib`, sources at /src/gmsh). Use at most 4 parallel jobs. The local disk
is nearly full: keep scratch output small and delete it when you finish; do not create Docker
images or volumes, and do not delete existing ones.

## Report

When done, reply with: number of cases, the features they cover (short list), cases you dropped
and why, gold crashes or nondeterminism you found, and anything uncovered in your area that you
believe cannot be reached through Gmsh's interfaces.
