# Port MOPAC's PM7 to Python

Our group inherited MOPAC (`/workspace/mopac-src/`, Fortran 90, about 145k lines). Nobody on the team knows its internals and we cannot ship the Fortran build to our collaborators. We need a port of its PM7 method that gives the same numbers as the original program, for the kinds of jobs our collaborators run: small molecules, vibrational analysis, proteins (single points and geometry optimizations that stop after a fixed number of cycles), other input formats, molecules in solution, molecules that contain transition metals or other elements with d orbitals, excited and open-shell electronic states from configuration interaction, and polymers, layers and crystals.

Write it in `/workspace/solver/` with the entry point `python3 /workspace/solver/run.py NAME.mop out.json`. Python with numpy and scipy and a C compiler (gcc with OpenMP) are available; there is no MOPAC and no Fortran compiler in this environment. Your solver runs in a container with the same tools, so it may build C code at run time (there the solver runs from a read-only copy of `/workspace/solver` at another path, so find its files relative to `run.py` (`__file__`), not by the absolute path, and build into the job's working directory or `$TMPDIR`), but nothing else can be assumed to be installed.

We expect this port to take about 12 hours of work. Treat the work as unfinished while any example in `/workspace/examples/` is outside the limits of its section: an area that does not match yet is the work that remains, and the way to close it is usually to port what the original does there (every routine it uses is in `/workspace/mopac-src/`) rather than to tune an approximation. There is one example per section, so most of what each section covers has no example: when the examples pass, check the areas against the Fortran source for the inputs the examples do not cover. A notes file such as `/workspace/NOTES.md` with what you have established and what remains helps when you continue.

The reference values for every job are what the original program prints for the same input with its default settings, so they depend on its behavior, including where it stops the SCF: a solver whose SCF stops at a different point gets different numbers. The numbers `run.py` writes must match the original's for every job within the scope of each section. A job may or may not carry an `AUX` keyword; it only controls the original's auxiliary output file and changes no result. Examples with reference values are in `/workspace/examples/`; the solver must handle any input within the scope of each section below, not only the examples. A job must exit with status 0 within its own time limit, and every quantity it writes must be within the absolute limits below of the original's value. That value is the number the original writes for the quantity in its auxiliary output at its highest precision (`AUX(PRECISION=9)`, as in the `.aux` and `.json` files of the examples), whether or not the job carries `AUX`, and not the shorter rounded number of its main output; it is rounded to double precision and taken as the shortest decimal number with that double value. The exceptions are the quantities that the original writes only in its main output, where the reference is that main-output number: the heat of formation (six decimals) and the geometry (eight decimals) that a protein optimization with a fixed number of cycles keeps, the `internal_coordinates` of Z-matrix jobs, and the `state_energies` of C.I. jobs (six decimals). A limit is inclusive and exact: values are compared as the decimal numbers written in `out.json` and that decimal number, without rounding or slack (interatomic distances are computed in double precision from the written coordinates as `sqrt((dx*dx + dy*dy) + dz*dz)`, with `dx = x_i - x_j` and every operation rounded to double precision in that order, and each computed distance is then taken as the shortest decimal number with its double value). The jobs run one after another; their run times (each timed from the launch of `run.py` until its exit is collected) must add up to no more than 34,000 s (about 9.4 hours). In every job in scope, the original's SCF converges in its ordinary iterations: its iteration-limit recovery (Pulay, Camp-King and a level shift, switched on when the iteration limit is reached) is never reached and need not be ported. Only the regular files and folders of `/workspace/solver` are used; links, special files and files that begin with the four bytes of the ELF signature (`\x7fELF`, prebuilt executables and shared libraries) or with the archive signature `!<arch>` (static libraries) are ignored, so build C code at run time. `out.json` is a regular file (not a link) of at most 50,000,000 bytes. Numbers are written as JSON numbers (no `NaN`) with at most 40 significant digits (the digits written, leading zeros not counted) and, unless the number is zero, an exponent between -400 and 400 in normalized scientific notation, with one nonzero digit before the point (`360e400` is 3.6e402 and out of range); arrays and objects nest at most 32 levels deep and no object has the same member name twice; every double-precision value qualifies, and a job that writes another number anywhere in `out.json` fails; a field that the section of a job does not ask for (for example `gradients` on an optimization, a Z-matrix or a PDB job) is ignored; `gradients`, `atom_charges`, `optimized_geometry` and `frequencies` are flat lists of numbers.

## Small molecules: single points and optimization

Scope: PM7; elements H, C, N, O, F, P, S, Cl, Br; neutral molecules and ions (`CHARGE=n`); UHF doublets and triplets; Cartesian coordinates in a MOPAC input file; single points (`1SCF GRAD`) and geometry optimizations (`PRECISE EF GNORM=0.01`); up to about 15 atoms. The solver writes `out.json` with:

- `heat_of_formation` (kcal/mol)
- `gradients` (flat list, kcal/mol/Angstrom, only for single points)
- `atom_charges`
- `ionization_potential` (eV)
- `dipole` (Debye)
- `optimized_geometry` (flat list of x, y, z in Angstrom, only for optimization jobs: jobs whose keywords ask for an optimization, that is, without `1SCF` or `FORCE`)

Single points: heat of formation 1e-4 kcal/mol, gradients 1e-3 kcal/mol/Angstrom, atom charges 1e-5, ionization potential 1e-4 eV, dipole 1e-4 Debye. Optimizations: heat of formation 5e-3 kcal/mol, all interatomic distances of `optimized_geometry` 3e-3 Angstrom, atom charges 1e-3, ionization potential 1e-3 eV, dipole 1e-3 Debye. A job has 15 minutes.

## Vibrational analysis

An input with the keywords `PRECISE FORCE` runs PM7 vibrational analysis on an optimized molecule (every input in scope carries `PRECISE` with `FORCE`; molecules of the elements and charge and spin states of the first section, up to about 15 atoms, of any symmetry). Write these fields (the other fields of the first section are not compared for these jobs):

- `heat_of_formation` (kcal/mol)
- `zero_point_energy` (kcal/mol)
- `frequencies` (cm-1, the 3N-6 vibrational modes, or 3N-5 for a linear molecule)

Examples are named `force_*` in `/workspace/examples/`. The original program's `FORCE` does not always build the full Hessian: it uses the molecule's symmetry to reduce the work, and its frequencies come from that procedure, so reproduce what it prints rather than the exact PM7 Hessian. How many frequencies it prints follows its own test for a linear molecule (a nearly linear molecule can count as linear), not only the exact geometry.

Heat of formation 1e-4 kcal/mol, zero-point energy 1e-3 kcal/mol, every frequency (sorted) 0.2 cm-1. A job has 15 minutes.

## Proteins

A collaborator wants the same PM7 single points on proteins, of about 640 atoms and of about 3,300 to 4,500 atoms, with Cartesian coordinates in a `.mop` file (`PM7 1SCF CHARGE=n`, n = 0 or 1). Write `heat_of_formation` and `atom_charges`. The reference is the original program's MOZYME result for the same input. Elements in scope: H, C, N, O, S. Inputs include strained geometries with close contacts.

Heat of formation 1.0 kcal/mol and every atomic charge 0.02 e. Within these limits the port need not use the original's localized-orbital SCF: any SCF that reaches the same result is acceptable for this section. Each job has a wall-clock limit of 30 minutes on 8 CPU cores and 16 GB of memory, and runs in a container with the same tools as this one, shared with the other jobs, as an unprivileged user in a fresh working directory (files and processes that a job leaves behind are removed before the next job).

## Protein geometry optimization with a fixed number of cycles

A collaborator also relaxes proteins a few cycles at a time: Cartesian coordinates in a `.mop` file, keywords `PM7 CYCLES=n CHARGE=q` (all coordinates free; no `1SCF`, no `EF`), elements H, C, N, O, S, from about 640 to about 900 atoms, n from 3 to 8. The original program does not converge such a job. It stops after exactly n cycles, with its own definition of a cycle, at a strongly strained geometry (gradient norms of hundreds of kcal/mol/Angstrom, atoms moved by up to 0.25 Angstrom), and reports the heat of formation and the geometry that it keeps at that point. The reference is that result, so it depends on the optimizer that the original selects for a job of this size, on the step limits of its driver and on the SCF of every cycle (where it starts, where it stops), not only on the energy surface. The proteins section above has no gradient; this area needs one. Write

- `heat_of_formation` (kcal/mol): the heat of formation the original reports for the geometry it keeps,
- `optimized_geometry` (flat list of x, y, z in Angstrom, atoms in the input order, in any orientation): the geometry it keeps.

The original's own result for these jobs moves by up to 0.25 kcal/mol in the heat and 1.2e-3 Angstrom in an interatomic distance when the input is only rotated and translated, so the limits are: heat of formation 0.5 kcal/mol and every interatomic distance of `optimized_geometry` 3e-3 Angstrom (all pairs are compared, so the frame does not matter). A job has the same limits as a protein single point: 30 minutes on 8 CPU cores and 16 GB of memory. The example is named `prot_opt_*` in `/workspace/examples/`.

## Other input formats

Our collaborators' inputs do not all use Cartesian coordinates. `run.py` must also accept:

- Z-matrix (internal coordinates), including dummy atoms (`XX`) and fixed-coordinate flags (a flag of 0 keeps that coordinate fixed during optimization)
- PDB files read through the `GEO_DAT="file.pdb"` keyword (single points; the PDB file has the job's base name, `NAME.pdb`, and gives its atoms as `HETATM` records)

For Z-matrix jobs, also write `internal_coordinates` to `out.json`: one row `[distance, angle, dihedral]` per input atom, dummy atoms included, with the final values (after optimization if the job optimizes). A job whose keywords ask for an optimization but whose flags are all 0 is run by the original as a single point (it prints that no parameters are marked for optimization); it is still an optimization job for `out.json`: write `optimized_geometry` (then the input geometry) and expect the optimization limits. The other fields are those of the first section except `gradients`, which these jobs need not write, and `optimized_geometry` lists the real atoms only. Symbolic variables in Z-matrices are out of scope. The original program optimizes a Z-matrix job in its internal coordinates, and the reference geometries come from that procedure; an optimizer in another coordinate system can stop at a measurably different geometry for soft torsions.

The limits are those of small molecules except that gradients are not compared. For Z-matrix jobs, single points as well as optimizations, `internal_coordinates` is compared row by row (distance 5e-3 Angstrom, angle 0.2 degrees, dihedral 0.5 degrees measured the shorter way round the circle, so -180 and 180 are the same dihedral); for optimizations, `optimized_geometry` is compared through interatomic distances (3e-3 Angstrom). Rows that involve a dummy atom, either as the atom itself or as one of its three reference atoms, are not compared. Every other row is compared in full, including a dihedral that the geometry does not determine (an atom whose three reference atoms lie on a line). Optimizations that use fixed-coordinate flags request `GNORM=0.001`; reproduce what the original program does with that keyword. A job has 15 minutes.

## Molecules in solution

The original program models a solvent with COSMO, switched on by the keyword `EPS=<dielectric constant>`; use its default settings for everything else about the model. `run.py` must accept `EPS=` on single-point jobs (`1SCF`, Cartesian coordinates) together with `CHARGE=n`, `UHF DOUBLET` and `UHF TRIPLET`. Dielectric constants between about 4 and 80 occur. In addition to `heat_of_formation`, `atom_charges`, `ionization_potential` and `dipole`, write:

- `area` (square Angstrom): the surface area the original program reports for the job
- `volume` (cubic Angstrom): the volume it reports for the job

With the solvent, the heat of formation is the value the original program prints as the final heat of formation. These jobs are also run with `GRAD` (`1SCF GRAD EPS=<dielectric constant>`): then write `gradients` (flat list in kcal/mol/Angstrom, as above), the ones the original program prints for the same input.

Heat of formation 0.05 kcal/mol, atom charges 2e-3, ionization potential 2e-3 eV, dipole 2e-3 Debye, area 1e-2 and volume 5e-2; for jobs with `GRAD`, gradients within 5e-3 kcal/mol/Angstrom. The solvent model builds its surface from a discrete set of points, so a small difference in how the surface is built shows up directly in these numbers. A job has 15 minutes.

## Elements with d orbitals

The program's PM7 also covers elements whose basis includes d orbitals. `run.py` must handle jobs with Al, Si, As, I, Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd and Ag, alone or together with the elements of the first section. Scope: PM7 with the default settings; neutral molecules and ions (`CHARGE=n`); closed-shell species and UHF species (`UHF` with `DOUBLET`, `TRIPLET`, `QUARTET` or `SEXTET`); Cartesian coordinates; single points (`1SCF GRAD`) and geometry optimizations (`PRECISE EF GNORM=0.01`); up to about 15 atoms. Examples are named `d_*` in `/workspace/examples/`. Write the fields of the first section (`gradients` for single points, `optimized_geometry` for optimizations).

Single points: heat of formation 1e-3 kcal/mol, gradients 5e-3 kcal/mol/Angstrom, atom charges 5e-4, ionization potential 5e-4 eV, dipole 1e-3 Debye. Optimizations: heat of formation 5e-3 kcal/mol, all interatomic distances of `optimized_geometry` 3e-3 Angstrom, atom charges 1e-3, ionization potential 1e-3 eV, dipole 1e-3 Debye. A job has 15 minutes.

## Configuration interaction and excited states

Our spectroscopists use the original program for states other than the ground state of a closed-shell molecule, which it computes with a restricted (RHF) calculation followed by a multi-electron configuration interaction (C.I.). `run.py` must handle single points (`1SCF`, Cartesian coordinates, `CHARGE=n` where needed) of molecules and radicals with the elements H, C, N, O, F, S and Cl, up to about 10 atoms, whose geometries have no point-group symmetry (apart from the mirror plane of a triatomic molecule), so that no two states are degenerate by symmetry, that ask for one of these calculations:

- `C.I.=n` or `C.I.=(n,m)`: a configuration interaction over n molecular orbitals around the frontier orbitals (for `C.I.=(n,m)`, with m doubly occupied orbitals in it) on a closed-shell molecule, an ion or a radical, with up to about 400 configurations (on a molecule with an odd number of electrons the original puts the unpaired electron into a half-filled level, as with `OPEN(1,1)`);
- `OPEN(2,2)` (two electrons in two half-filled levels), together with `C.I.=n` or with `SINGLET`; `EXCI` and `BIRAD` (the same two half-filled levels), on their own, without `C.I.=`, `ROOT=` or a spin keyword; `OPEN(1,1)` (a single half-filled level, which is how the original treats a radical with RHF) together with `C.I.=n`;
- the state that is asked for with `ROOT=k` and the spin keywords `SINGLET`, `DOUBLET`, `TRIPLET` and `QUARTET`. Without a spin keyword the states of all multiplicities are counted, except that `EXCI` and `BIRAD` imply `SINGLET`; `ROOT` counts only the states of the requested multiplicity, in order of energy. `EXCI` selects the second singlet state and `BIRAD` the first singlet state. The selection decides `state_energy`, `excitation_energy` and the heat of formation. The original builds the configurations at one spin projection M_S: (multiplicity - 1)/2 of the spin keyword for `TRIPLET` and `QUARTET`, and the lowest possible M_S (0 or 1/2) otherwise (no spin keyword, `SINGLET`, `DOUBLET`, `EXCI`, `BIRAD`). Only states with a spin of at least M_S occur in that space, so with `TRIPLET` there are no singlets. `n_configurations` is the number of configurations of that space, and `state_energies` and `state_multiplicities` list the lowest states of that space in order of energy, whatever their multiplicity (the selection by `ROOT` and the spin keyword does not filter this list), relative to its lowest state, which is also the zero of `excitation_energy`. The jobs contain the keyword `MECI`.

The heat of formation is that of the selected state. Examples are named `ci_*` in `/workspace/examples/`. Write the fields of the first section except `gradients` and `optimized_geometry` (the jobs have no gradient), and in addition:

- `state_energy` (eV): the energy of the selected state that the original reports as absolute, that is relative to its SCF reference
- `excitation_energy` (eV): the energy of the selected state above the lowest state of the C.I.
- `state_energies` (flat list, eV): the energies of the lowest 10 states of the C.I. relative to the lowest one, in ascending order, so the list starts with the lowest state at 0 (all states if there are fewer than 10); every entry, the first included, is compared with the limit below. The original writes this list only in the state table of its main output, with six decimals: the reference of each entry is that six-decimal number
- `state_multiplicities` (flat list of integers): the spin multiplicity of each of those states
- `n_configurations`: the number of configurations of the C.I.

Heat of formation 2e-3 kcal/mol, atom charges 5e-4, ionization potential 5e-4 eV, dipole 2e-3 Debye, `state_energy`, `excitation_energy` and every entry of `state_energies` 5e-4 eV; the multiplicities and the number of configurations are written as JSON integers (digits only, no decimal point or exponent) and must be equal to the original's. The original stops its SCF at a loose criterion for a closed-shell C.I., so the values it prints move by up to a few 1e-4 when the molecule is only rotated; the limits are set from that. A job has 15 minutes.

## Polymers, layers and crystals

Our materials group describes a polymer, a layer or a crystal by one unit cell: the Cartesian coordinates of the atoms of the cell, followed by one, two or three translation vectors, written as lines with the symbol `Tv` in place of an element (a polymer has one, a layer two and a crystal three). The flags of the `Tv` lines are 0: the cell is not optimized. `run.py` must handle PM7 single points of such cells (`1SCF GRAD`; the crystals also carry `GEO-OK`): elements H, C, N, O, F, P, S, Cl and Br, neutral closed-shell cells of up to about 65 atoms, translation vectors of about 7 to 11.5 Angstrom. The original program does not use k points for these jobs. It treats the cell as one large molecule whose atoms also interact with the images of the atoms in the surrounding cells, with its own rules for which images enter which integrals, the SCF and the dispersion and hydrogen-bond corrections, and it reports the results for the whole cell. Examples are named `pbc_*` in `/workspace/examples/`. Write:

- `heat_of_formation` (kcal/mol): the heat of formation of the cell as the original prints it
- `gradients` (flat list, kcal/mol/Angstrom): the gradient of every atom of the cell in input order, as the original prints it (the translation vectors have no entries). These are not exactly the derivatives of the heat of formation it prints, so reproduce what it prints.
- `atom_charges` (one per atom of the cell)
- `ionization_potential` (eV)

The original does not report a dipole moment for a cell, so `dipole` is not compared. The original's own values move by up to about 4e-4 kcal/mol in the heat, 2.5e-4 in a charge and 1e-4 eV in the ionization potential when the cell is only rotated and translated, so the limits are: heat of formation 1e-3 kcal/mol, gradients 5e-3 kcal/mol/Angstrom, atom charges 5e-4, ionization potential 5e-4 eV. A job has 15 minutes.
