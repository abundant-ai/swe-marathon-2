# Port MOPAC's PM7 to Python

Our group used MOPAC for years, but its source tree and build were not kept: all we have left are its parameter tables and sample outputs of the original program. Nobody on the team knows its internals. Our collaborators use PM7 (and sometimes AM1, PM3 and PM6) for small molecules, vibrations, proteins, solvation, crystals, excited states, reaction paths and transition states, and they need the same numbers the original program gives. Write a port of it in Python.

## What to deliver

A solver in `/workspace/solver/`, run once per job as

    python3 /workspace/solver/run.py NAME.mop out.json

It reads a MOPAC input file and writes the results as JSON.

- `/workspace/docs/INTERFACE.md` is the contract: what the reference values are, how results are compared, the format of `out.json`, the time budget, and how AM1, PM3 and PM6 jobs relate to PM7.
- `/workspace/docs/JOBS.md` describes every kind of job: its scope, the fields to write, the limit for each field and the time limit.
- `/workspace/params/` holds the original program's parameter tables (JSON, described in its `README.md`).
- `/workspace/examples/` holds sample jobs with the original program's results; use them to check your progress. The solver must handle any job that `JOBS.md` describes, not only the examples.

## Constraints

- The port must be written in Python: Python 3.11, NumPy and SciPy are available offline, and the solver may use nothing else. It must not contain or build native code (no C, no extension modules, no machine code in any form) and must not start other programs; threads and `multiprocessing` are fine (to share arrays between processes, use `multiprocessing.shared_memory`: the ctypes-based `Value`, `Array` and `RawArray` are not available).
- Jobs are run in a container with the same Python, NumPy and SciPy and no C, Fortran or other compiler, even if a compiler happens to be present where you work. There is no MOPAC executable.
- The solver directory must be portable and work when mounted read-only at a different path. Locate resources relative to `__file__`.
- The MOPAC source is not available, so everything the examples do not show has to come from the two documents above and from what is known about the original program and its methods.

We expect this port to take about 12 hours of work. Keep track of what still needs work so you can pick up where you left off.
