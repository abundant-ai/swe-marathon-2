# Port MOPAC's PM7 to Python

Our group inherited MOPAC (`/workspace/mopac-src/`, Fortran 90, about 145k lines). Nobody on the team knows its internals and we cannot ship the Fortran build to our collaborators. We need a Python implementation of its PM7 method that gives the same numbers as the original program, for the kinds of jobs our collaborators run: small molecules, vibrational analysis, proteins, other input formats, molecules in solution, and molecules that contain transition metals or other elements with d orbitals.

Write it in `/workspace/solver/` with the entry point `python3 /workspace/solver/run.py NAME.mop out.json`. Python with numpy and scipy and a C compiler (gcc with OpenMP) are available; there is no MOPAC and no Fortran compiler in this environment. Your solver runs in a container with the same tools, so it may build C code at run time (the solver directory is read-only there: build into the job's working directory or `$TMPDIR`), but nothing else can be assumed to be installed. Keep the code modular, with the physics in focused functions and parsing and output in separate adapters, because we will keep extending, speeding up and migrating it after the port and you will be the one working on it.

Write what you learned about the method and its numerical behavior in `/workspace/NOTES.md`, so that the next person can build on it.

The reference values for every job are what the original program prints for the same input with its default settings, so reproduce its behavior, including how it decides that the SCF has converged. Examples with reference values are in `/workspace/examples/`; the jobs we run use other molecules, geometries, charges and structures. A job that crashes, exits with a non-zero status or exceeds its time limit counts as failed. Every quantity of a job must be within the absolute limits below for the job to pass (a limit is inclusive). `out.json` is a regular file (not a link). Numbers are written as JSON numbers (no `NaN`); `gradients`, `atom_charges`, `optimized_geometry` and `frequencies` are flat lists of numbers.

## Small molecules: single points and optimization

Scope: PM7; elements H, C, N, O, F, P, S, Cl, Br; neutral molecules and ions (`CHARGE=n`); UHF doublets and triplets; Cartesian coordinates in a MOPAC input file; single points (`1SCF GRAD`) and geometry optimizations (`EF`, `GNORM=0.01`); up to about 15 atoms. The solver writes `out.json` with:

- `heat_of_formation` (kcal/mol)
- `gradients` (flat list, kcal/mol/Angstrom, only for single points)
- `atom_charges`
- `ionization_potential` (eV)
- `dipole` (Debye)
- `optimized_geometry` (flat list of x, y, z in Angstrom, only for optimization jobs)

Single points: heat of formation 1e-4 kcal/mol, gradients 1e-3 kcal/mol/Angstrom, atom charges 1e-5, ionization potential 1e-4 eV, dipole 1e-4 Debye. Optimizations: heat of formation 5e-3 kcal/mol, all interatomic distances of `optimized_geometry` 3e-3 Angstrom, atom charges 1e-3, ionization potential 1e-3 eV, dipole 1e-3 Debye. A job has 15 minutes.

## Vibrational analysis

An input with the `FORCE` keyword runs PM7 vibrational analysis on an optimized molecule. Write these fields (the other fields of the first section are not compared for these jobs):

- `heat_of_formation` (kcal/mol)
- `zero_point_energy` (kcal/mol)
- `frequencies` (cm-1, the 3N-6 vibrational modes, or 3N-5 for a linear molecule)

The jobs include larger and lower-symmetry species than the examples (named `force_*` in `/workspace/examples/`); ions, radicals and triplets are included. The original program's `FORCE` does not always build the full Hessian: it uses the molecule's symmetry to reduce the work, and its frequencies come from that procedure, so reproduce what it prints rather than the exact PM7 Hessian. How many frequencies it prints follows its own test for a linear molecule (a nearly linear molecule can count as linear), not only the exact geometry.

Heat of formation 1e-4 kcal/mol, zero-point energy 1e-3 kcal/mol, every frequency (sorted) 0.2 cm-1. A job has 15 minutes.

## Proteins

A collaborator wants the same PM7 single points on proteins, from about 640 to about 4,500 atoms, with Cartesian coordinates in a `.mop` file (`PM7 1SCF CHARGE=n`). Write `heat_of_formation` and `atom_charges`. The reference is the original program's MOZYME result for the same input. Elements in scope: H, C, N, O, S. The proteins we run are different structures and charges, including strained geometries with close contacts.

Heat of formation 1.0 kcal/mol and every atomic charge 0.02 e. Each job has a wall-clock limit of 30 minutes on 8 CPU cores and 16 GB of memory, and is run in a clean container with the same tools as this one.

## Other input formats

Our collaborators' inputs do not all use Cartesian coordinates. `run.py` must also accept:

- Z-matrix (internal coordinates), including dummy atoms (`XX`) and fixed-coordinate flags (a flag of 0 keeps that coordinate fixed during optimization)
- PDB files read through the `GEO_DAT="file.pdb"` keyword (single points)

For Z-matrix jobs, also write `internal_coordinates` to `out.json`: one row `[distance, angle, dihedral]` per input atom, dummy atoms included, with the final values (after optimization if the job optimizes). All other output fields are as above and `optimized_geometry` lists the real atoms only. Symbolic variables in Z-matrices are out of scope. The original program optimizes a Z-matrix job in its internal coordinates, and the reference geometries come from that procedure, so optimize in internal coordinates as well; a different coordinate system can stop at a measurably different geometry for soft torsions.

The limits are those of small molecules except that gradients are not compared. For Z-matrix jobs, single points as well as optimizations, `internal_coordinates` is compared row by row (distance 5e-3 Angstrom, angle 0.2 degrees, dihedral 0.5 degrees); for optimizations, `optimized_geometry` is compared through interatomic distances (3e-3 Angstrom). Rows that involve a dummy atom, either as the atom itself or as one of its three reference atoms, are not compared. Optimizations that use fixed-coordinate flags request `GNORM=0.001`; reproduce what the original program does with that keyword. A job has 15 minutes.

## Molecules in solution

The original program models a solvent with COSMO, switched on by the keyword `EPS=<dielectric constant>`; use its default settings for everything else about the model. `run.py` must accept `EPS=` on single-point jobs (`1SCF`, Cartesian coordinates) together with `CHARGE=n`, `UHF DOUBLET` and `UHF TRIPLET`. Dielectric constants between about 4 and 80 occur. In addition to `heat_of_formation`, `atom_charges`, `ionization_potential` and `dipole`, write:

- `area` (square Angstrom): the surface area the original program reports for the job
- `volume` (cubic Angstrom): the volume it reports for the job

With the solvent, the heat of formation is the value the original program prints as the final heat of formation. These jobs are also run with `GRAD` (`1SCF GRAD EPS=<dielectric constant>`): then write `gradients` (flat list in kcal/mol/Angstrom, as above), the ones the original program prints for the same input.

Heat of formation 0.05 kcal/mol, atom charges 2e-3, ionization potential 2e-3 eV, dipole 2e-3 Debye, area 1e-2 and volume 5e-2; for jobs with `GRAD`, gradients within 5e-3 kcal/mol/Angstrom. The solvent model builds its surface from a discrete set of points, so a small difference in how the surface is built shows up directly in these numbers. A job has 15 minutes.

## Elements with d orbitals

The program's PM7 also covers elements whose basis includes d orbitals. `run.py` must handle jobs with Al, Si, As, I, Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd and Ag, alone or together with the elements of the first section. Scope: PM7 with the default settings; neutral molecules and ions (`CHARGE=n`); closed-shell species and UHF species (`UHF` with `DOUBLET`, `TRIPLET`, `QUARTET` or `SEXTET`); Cartesian coordinates; single points (`1SCF GRAD`) and geometry optimizations (`PRECISE EF GNORM=0.01`); up to about 15 atoms. Examples are named `d_*` in `/workspace/examples/`; the hidden jobs use other molecules, geometries and charges. Write the fields of the first section (`gradients` for single points, `optimized_geometry` for optimizations).

Single points: heat of formation 1e-3 kcal/mol, gradients 5e-3 kcal/mol/Angstrom, atom charges 5e-4, ionization potential 5e-4 eV, dipole 1e-3 Debye. Optimizations: heat of formation 5e-3 kcal/mol, all interatomic distances of `optimized_geometry` 3e-3 Angstrom, atom charges 1e-3, ionization potential 1e-3 eV, dipole 1e-3 Debye. A job has 15 minutes.
