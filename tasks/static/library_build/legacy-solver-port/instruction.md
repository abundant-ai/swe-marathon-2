# Port MOPAC's PM7 to Python

Our group used MOPAC for years, but its source tree and build were not kept: all we have left are its parameter tables (`/workspace/params/`, JSON, described in its `README.md`) and sample outputs of the original program. Nobody on the team knows its internals. We need a port of its PM7 method that gives the same numbers as the original program.

Our collaborators use PM7 for small molecules, vibrations, protein energies and geometry optimization, and periodic single points. They also need legacy input formats, elements with d orbitals, COSMO energies and gradients, and configuration interaction. The port must handle SCF recovery, relaxed reaction paths, transition states and geometry optimization in solution and in excited states. We need the same results as MOPAC across the full range of inputs described below.

Put the port in `/workspace/solver/`. It must run as `python3 /workspace/solver/run.py NAME.mop out.json`. The port must be written in Python: Python 3.11, NumPy and SciPy are available offline, and the solver may use nothing else. It must not contain or build native code (no C, no extension modules, no machine code in any form) and must not start other programs; threads and `multiprocessing` are fine (to share arrays between processes, use `multiprocessing.shared_memory`: the ctypes-based `Value`, `Array` and `RawArray` are not available). Jobs are run in a container with the same Python, NumPy and SciPy and no C, Fortran or other compiler, even if a compiler happens to be present where you work. There is no MOPAC executable. The solver directory must be portable and work when mounted read-only at a different path. Locate resources relative to `__file__`.

We expect this port to take about 12 hours of work. There are sample calculations in `/workspace/examples/`. Use those inputs and their JSON results to check your progress. The MOPAC source is not available, so everything the examples do not show has to come from the descriptions below and from what is known about the original program and its methods. Keep track of what still needs work so you can pick up where you left off.

The reference values for every job are what the original program prints for the same input with its default settings, so they depend on its behavior, including where it stops the SCF: a solver whose SCF stops at a different point gets different numbers. The numbers `run.py` writes must match the original's for every job within the scope of each section. A job may or may not carry an `AUX` keyword; it only controls the original's auxiliary output file and changes no result. Examples with reference values are in `/workspace/examples/`; the solver must handle any input within the scope of each section below, not only the examples. A job must exit with status 0 within its own time limit, and every quantity it writes must be within the absolute limits below of the original's value. That value is the number the original writes for the quantity in its auxiliary output at its highest precision (`AUX(PRECISION=9)`, as in the example JSON values), whether or not the job carries `AUX`, and not the shorter rounded number of its main output; it is rounded to double precision and taken as the shortest decimal number with that double value. For reaction paths use the profile file described below. The other exceptions are the quantities that the original writes only in its main output, where the reference is that main-output number: the heat of formation (six decimals) and the geometry (eight decimals) that a protein optimization with a fixed number of cycles keeps, the `internal_coordinates` of Z-matrix jobs, and the `state_energies` of C.I. jobs (six decimals). A limit is inclusive and exact: values are compared as the decimal numbers written in `out.json` and that decimal number, without rounding or slack (interatomic distances are computed in double precision from the written coordinates as `sqrt((dx*dx + dy*dy) + dz*dz)`, with `dx = x_i - x_j` and every operation rounded to double precision in that order, and each computed distance is then taken as the shortest decimal number with its double value). The batch has a total runtime budget of 34,000 seconds (about 9.4 hours), summed over individual jobs from launch to exit. Only the SCF recovery jobs below reach the ordinary SCF iteration limit.

The sections below are written for PM7, but our collaborators also run AM1, PM3 and PM6. In every section except “Protein geometry optimization with a fixed number of cycles”, a job may name `AM1`, `PM3` or `PM6` on its keyword line instead of `PM7` (for example `AM1 1SCF GRAD`, `PM3 PRECISE FORCE` or `PM6 1SCF CHARGE=1 EPS=78.4`); protein single points, with or without the solvent, name only `PM7` or `PM6`. Everything else about such a job is as its section describes: the same keywords, fields, limits and time limits, and the reference is the original program's result for the same input with that method (a separate calculation that a section describes, such as the FORCE run at a saddle point, uses the job's method too). Every element of such a job has parameters for its method in the original program.

Ship a self-contained source tree of regular files and directories. Avoid links, special files, bytecode, prebuilt binaries and archives. Files ending in `.pyc` or `.pyo` or starting with ELF, static archive, ZIP or Python bytecode signatures are unavailable at runtime.

`out.json` is a regular file (not a link) of at most 50,000,000 bytes. Numbers are written as JSON numbers (no `NaN`) with at most 40 significant digits (the digits written, leading zeros not counted) and, unless the number is zero, an exponent between -400 and 400 in normalized scientific notation, with one nonzero digit before the point (`360e400` is 3.6e402 and out of range); arrays and objects nest at most 32 levels deep and no object has the same member name twice; every double-precision value qualifies, and a job that writes another number anywhere in `out.json` fails; a field that the section of a job does not ask for (for example `gradients` on an optimization, a Z-matrix or a PDB job) is ignored; `gradients`, `atom_charges`, `optimized_geometry` and `frequencies` are flat lists of numbers.

## Small molecules: single points and optimization

Scope: PM7; elements H, C, N, O, F, P, S, Cl, Br; neutral molecules and ions (`CHARGE=n`); UHF doublets and triplets (a UHF single point is of a neutral molecule; UHF ions occur in optimizations and in the vibrational analysis below); Cartesian coordinates in a MOPAC input file; single points (`1SCF GRAD`) and geometry optimizations (`PRECISE EF GNORM=0.01`); up to about 15 atoms. The solver writes `out.json` with:

- `heat_of_formation` (kcal/mol)
- `gradients` (flat list, kcal/mol/Angstrom, only for single points)
- `atom_charges`
- `ionization_potential` (eV)
- `dipole` (Debye)
- `optimized_geometry` (flat list of x, y, z in Angstrom, only for optimization jobs: jobs whose keywords ask for an optimization, that is, without `1SCF` or `FORCE`)

Single points: heat of formation 1e-4 kcal/mol, gradients 1e-3 kcal/mol/Angstrom, atom charges 1e-5, ionization potential 1e-4 eV, dipole 1e-4 Debye. Optimizations: heat of formation 5e-3 kcal/mol, all interatomic distances of `optimized_geometry` 3e-3 Angstrom, atom charges 1e-3, ionization potential 1e-3 eV, dipole 1e-3 Debye. A job has 15 minutes.

Some single points ask for the original's finite-field polarizabilities with `STATIC` (`1SCF STATIC`, without `GRAD`, on any molecule of this section, UHF ions included). For these jobs write `heat_of_formation` (that of the molecule as given, without a field) and:

- `polarizability_energy` (flat list of 3, atomic units): the eigenvalues, in ascending order, of the polarizability tensor that the original derives from heats of formation in applied electric fields (its "Polarizability Tensor from Heat of Formation")
- `polarizability_dipole` (flat list of 3, atomic units): the eigenvalues, in ascending order, of the tensor it derives from dipole moments in those fields (its "Polarizability Tensor from Dipole Moment")

Both tensors are the ones the original prints, including its empirical correction of their diagonal elements. There are no examples of these jobs. Heat of formation 1e-3 kcal/mol, every eigenvalue of `polarizability_energy` 0.02 and of `polarizability_dipole` 0.05 atomic units. A job has 15 minutes.

## Vibrational analysis

An input with the keywords `PRECISE FORCE` runs PM7 vibrational analysis on an optimized molecule (every input in scope carries `PRECISE` with `FORCE`; molecules of the elements and charge and spin states of the first section, up to about 15 atoms, of any symmetry). Write these fields (the other fields of the first section are not compared for these jobs):

- `heat_of_formation` (kcal/mol)
- `zero_point_energy` (kcal/mol)
- `frequencies` (cm-1, the 3N-6 vibrational modes, or 3N-5 for a linear molecule)

Examples are named `force_*` in `/workspace/examples/`. The original program's `FORCE` does not always build the full Hessian: it uses the molecule's symmetry to reduce the work, and its frequencies come from that procedure, so reproduce what it prints rather than the exact PM7 Hessian. How many frequencies it prints follows its own test for a linear molecule (a nearly linear molecule can count as linear), not only the exact geometry.

Heat of formation 1e-4 kcal/mol, zero-point energy 1e-3 kcal/mol, every frequency (sorted) 0.2 cm-1. A job has 15 minutes.

Some of these jobs also carry `THERMO`, alone or as `THERMO(T1)`, `THERMO(T1,T2)` or `THERMO(T1,T2,step)` (also written `THERMO=(...)`), on molecules with no degenerate and no imaginary vibrations. For them, also write the original's values (its auxiliary output names in parentheses):

- `vibrational_dipoles`: the transition dipole of every vibrational mode in electrons (`VIB._T_DIP`), in the order of `frequencies` (ascending);
- `reduced_masses`: the reduced mass of every vibrational mode in amu (`VIB._RED_MASS`), in the same order;
- `thermo_temperatures`: the temperatures in K of the original's thermochemistry table, in its order (`THERMODYNAMIC_PROPERTIES_TEMPS`);
- `enthalpy` (cal/mol), `heat_capacity` (cal/K/mol), `entropy` (cal/K/mol) and `thermo_heat_of_formation` (kcal/mol): the totals of that table at each of those temperatures (`ENTHALPY_TOT`, `HEAT_CAPACITY_TOT`, `ENTROPY_TOT`, `H_O_F(T)`).

There are no examples of these jobs. Limits: every transition dipole and reduced mass 1e-3, the temperatures exactly, every enthalpy 0.5 cal/mol, every heat capacity and entropy 2e-3 cal/K/mol, every heat of formation 1e-3 kcal/mol.

## Proteins

A collaborator wants the same PM7 single points on proteins, of about 640 atoms, of about 3,300 to 4,500 atoms and of about 11,600 atoms, with Cartesian coordinates in a `.mop` file (`PM7 1SCF CHARGE=n`, n = 0 or 1). Write `heat_of_formation` and `atom_charges`. The reference is the original program's MOZYME result for the same input. Elements in scope: H, C, N, O, S. Inputs include strained geometries with close contacts.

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

For Z-matrix jobs, also write `internal_coordinates` to `out.json`: one row `[distance, angle, dihedral]` per input atom, dummy atoms included, with the final values (after optimization if the job optimizes), as the original prints them. A bond angle in the input need not lie between 0 and 180 degrees (250 or -110 degrees are valid input). A job whose keywords ask for an optimization but whose flags are all 0 is run by the original as a single point (it prints that no parameters are marked for optimization); it is still an optimization job for `out.json`: write `optimized_geometry` (then the input geometry) and expect the optimization limits. The other fields are those of the first section except `gradients`, which these jobs need not write, and `optimized_geometry` lists the real atoms only. Symbolic variables in Z-matrices are out of scope. The original program optimizes a Z-matrix job in its internal coordinates, and the reference geometries come from that procedure; an optimizer in another coordinate system can stop at a measurably different geometry for soft torsions.

The limits are those of small molecules except that gradients are not compared. For Z-matrix jobs, single points as well as optimizations, `internal_coordinates` is compared row by row (distance 5e-3 Angstrom, angle 0.2 degrees, dihedral 0.5 degrees measured the shorter way round the circle, so -180 and 180 are the same dihedral); for optimizations, `optimized_geometry` is compared through interatomic distances (3e-3 Angstrom). Rows that involve a dummy atom, either as the atom itself or as one of its three reference atoms, are not compared. Every other row is compared in full, including a dihedral that the geometry does not determine (an atom on the line of its first two reference atoms, with an angle of 0 or 180 degrees, or an atom whose three reference atoms lie on a line). Optimizations that use fixed-coordinate flags request `GNORM=0.001`; reproduce what the original program does with that keyword. A job has 15 minutes.

Some of these jobs, single points and optimizations, add the keywords `BONDS MULLIK`. For them also write, for the final geometry:

- `bond_orders` (flat list of n(n+1)/2 numbers for n atoms, dummy atoms not counted): the lower triangle, row by row and with the diagonal (atom 1 with 1; atom 2 with 1, 2 with 2; atom 3 with 1, ...), of the bond-order matrix that the original writes to its AUX file as `BOND_ORDERS`: off the diagonal the bond index of two atoms, on the diagonal the valency of the atom
- `mulliken_charges` (flat list, one per atom in input order): the atomic charges of the original's Mulliken population analysis (its "MULLIKEN POPULATIONS AND CHARGES"), which are not the `atom_charges` above

Every entry of both lists within 1e-4. There are no examples of these jobs.

## Molecules in solution

The original program models a solvent with COSMO, switched on by the keyword `EPS=<dielectric constant>`; use its default settings for everything else about the model. `run.py` must accept `EPS=` on single-point jobs (`1SCF`, Cartesian coordinates) together with `CHARGE=n`, `UHF DOUBLET` and `UHF TRIPLET`. Dielectric constants between about 4 and 80 occur. In addition to `heat_of_formation`, `atom_charges`, `ionization_potential` and `dipole`, write:

- `area` (square Angstrom): the surface area the original program reports for the job
- `volume` (cubic Angstrom): the volume it reports for the job

With the solvent, the heat of formation is the value the original program prints as the final heat of formation. These jobs are also run with `GRAD` (`1SCF GRAD EPS=<dielectric constant>`): then write `gradients` (flat list in kcal/mol/Angstrom, as above), the ones the original program prints for the same input.

Heat of formation 0.05 kcal/mol, atom charges 2e-3, ionization potential 2e-3 eV, dipole 2e-3 Debye, area 1e-2 and volume 5e-2; for jobs with `GRAD`, gradients within 5e-3 kcal/mol/Angstrom. The solvent model builds its surface from a discrete set of points, so a small difference in how the surface is built shows up directly in these numbers. A job has 15 minutes.

Some of these single points, closed shell and with no atom that has d orbitals in the method, add the keyword `ESP`. For them also write `esp_charges` (flat list, one per atom in input order): the original's electrostatic-potential charges for the input as given, with its default settings (its "ELECTROSTATIC POTENTIAL CHARGES", AUX `ELECTROSTATIC_POTENTIAL_CHARGES`). Each within 1e-3. There are no examples of these jobs.

Protein single points as described in “Proteins” may also carry `EPS=<dielectric constant>`: the reference is then the original program's MOZYME result with the solvent, `area` and `volume` are required as well (limits as above), the heat of formation and every atomic charge have limits of 0.5 kcal/mol and 0.02 e, and the job has the time and memory limits of a protein single point.

## Elements with d orbitals

The program's PM7 also covers elements whose basis includes d orbitals. `run.py` must handle jobs with Al, Si, As, I, Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd and Ag, alone or together with the elements of the first section. Scope: PM7 with the default settings; neutral molecules and ions (`CHARGE=n`); closed-shell species and UHF species (`UHF` with `DOUBLET`, `TRIPLET`, `QUARTET` or `SEXTET`); Cartesian coordinates; single points (`1SCF GRAD`) and geometry optimizations (`PRECISE EF GNORM=0.01`); up to about 15 atoms. Examples are named `d_*` in `/workspace/examples/`. Write the fields of the first section (`gradients` for single points, `optimized_geometry` for optimizations).

Single points: heat of formation 1e-3 kcal/mol, gradients 5e-3 kcal/mol/Angstrom, atom charges 5e-4, ionization potential 5e-4 eV, dipole 1e-3 Debye. Optimizations: heat of formation 5e-3 kcal/mol, all interatomic distances of `optimized_geometry` 3e-3 Angstrom, atom charges 1e-3, ionization potential 1e-3 eV, dipole 1e-3 Debye. A job has 15 minutes.

## Configuration interaction and excited states

Our spectroscopists use the original program for states other than the ground state of a closed-shell molecule, which it computes with a restricted (RHF) calculation followed by a multi-electron configuration interaction (C.I.). `run.py` must handle single points (`1SCF`, Cartesian coordinates, `CHARGE=n` where needed) of molecules and radicals with the elements H, C, N, O, F, S and Cl, up to about 10 atoms, whose geometries have no point-group symmetry (apart from the mirror plane of a triatomic molecule), so that no two states are degenerate by symmetry, that ask for one of these calculations:

- `C.I.=n` or `C.I.=(n,m)`: a configuration interaction over n molecular orbitals around the frontier orbitals (for `C.I.=(n,m)`, with m doubly occupied orbitals in it) on a closed-shell molecule, an ion or a radical, with up to about 400 configurations (on a molecule with an odd number of electrons the original puts the unpaired electron into a half-filled level, as with `OPEN(1,1)`);
- `OPEN(2,2)` (two electrons in two half-filled levels), together with `C.I.=n` or with `SINGLET`; `EXCI` and `BIRAD` (the same two half-filled levels), on their own, without `C.I.=`, `ROOT=` or a spin keyword; `OPEN(1,1)` (a single half-filled level, which is how the original treats a radical with RHF) together with `C.I.=n`;
- the state that is asked for with `ROOT=k` and the spin keywords `SINGLET`, `DOUBLET`, `TRIPLET` and `QUARTET`. Without a spin keyword the states of all multiplicities are counted, except that `EXCI` and `BIRAD` imply `SINGLET`; `ROOT` counts only the states of the requested multiplicity, in order of energy. `EXCI` selects the second singlet state and `BIRAD` the first singlet state. The selection decides `state_energy`, `excitation_energy` and the heat of formation. The original builds the configurations at one spin projection M_S: (multiplicity - 1)/2 of the spin keyword for `TRIPLET` and `QUARTET`, and the lowest possible M_S (0 or 1/2) otherwise (no spin keyword, `SINGLET`, `DOUBLET`, `EXCI`, `BIRAD`). Only states with a spin of at least M_S occur in that space, so with `TRIPLET` there are no singlets. `n_configurations` is the number of configurations of that space, and `state_energies` and `state_multiplicities` list the lowest states of that space in order of energy, whatever their multiplicity (the selection by `ROOT` and the spin keyword does not filter this list), relative to its lowest state, which is also the zero of `excitation_energy`. The jobs contain the keyword `MECI`.
- `CIS`, `CISD` or `CISDT` added to a job with `C.I.=n` or `C.I.=(n,m)`: the space is cut to the configurations that differ from its first configuration (the lowest orbitals of the C.I. filled with the alpha electrons and with the beta electrons) by at most one, two or three electrons moved to other orbitals, counting the alpha and the beta electrons together. With any of these three keywords the original builds the space at the lowest possible M_S (0 or 1/2) whatever the spin keyword, so with `TRIPLET` the singlets are in the space too and count in `n_configurations` and `state_energies`; `ROOT` still counts only the states of the requested multiplicity. There are no examples of these jobs.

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

## SCF recovery in aluminium trihalides

We need single points on neutral, closed-shell AlX₃ molecules. The three halogens may differ and can be F, Cl, Br or I. These are nearly planar Cartesian structures near equilibrium, with bond lengths within about 8% of 1.65, 2.06, 2.24 and 2.47 Angstrom respectively, and angles near 120 degrees. The input uses `PM7 1SCF GRAD` with the default iteration limit.

Here the ordinary SCF reaches its limit. The reference values come from the original’s recovery sequence, which uses Pulay, Camp–King and a level shift. We use cases where the original recovers successfully. Write `convergence_status` as the string `"converged"` and report the final heat, gradients, charges, ionization potential and dipole using the same field names and limits as for single points in “Elements with d orbitals”. Examples start with `recover_`. Allow 15 minutes per job.

## Relaxed reaction paths

We scan one bond length, angle or dihedral in a Z-matrix while the other free coordinates relax. Inputs use `PM7 PRECISE EF GNORM=0.01 STEP=s POINT=n`. These are small molecules of 3 to 10 atoms from the first section, including ions and UHF doublets and triplets. Each row has all ten numeric and element fields, with no dummy atoms. The coordinate flagged `-1` starts at its input value. A flag of `0` holds a coordinate fixed and `1` lets it relax.

Return `path_points`, an ordered array of all n points, including the starting point. There are 6 to 9 points. The signed increment has magnitude at most 0.031 Angstrom for a bond, 3 degrees for an angle or 10 degrees for a dihedral. The original starts each new point from the preceding relaxed structure. Match the resulting profile. Each object in the array needs these fields.

- `coordinate` is the starting value plus the zero-based point index times s, in Angstrom or degrees. Keep this value unwrapped. The limit is 1e-5 in the same unit.
- `heat_of_formation` is the heat at that point, within 0.005 kcal/mol.
- `optimized_geometry` is the flat Cartesian array in atom order, with every pair distance within 0.003 Angstrom.

Use the heat and coordinates in each frame of the original's `.xyz` profile. See `scan_*` for examples. The entire path has 15 minutes.

Other jobs of this section follow the original's dynamic reaction coordinate instead: the classical trajectory of the atoms released from rest at the input geometry, a distorted structure of one of these molecules in Cartesian coordinates. Inputs use `PRECISE DRC` (total energy conserved) or `PRECISE DRC=t` (kinetic energy damped with a half-life of t femtoseconds), with `NOINTER XYZ`, the method and the same charge and spin options as above, and no other keyword that changes the trajectory. For them write `heat_of_formation` (that of the input geometry) and, for the first 80 points that the original reports for the trajectory, in its order, starting at time zero (one point every 0.1 femtosecond):

- `drc_potentials` (flat list of 80 numbers, kcal/mol): the potential energy (its AUX `POTENTIAL:KCAL/MOL`)
- `drc_kinetic` (flat list of 80 numbers, kcal/mol): the kinetic energy (its AUX `KINETIC_ENERGY:KCAL/MOL`)
- `drc_movements` (flat list of 80 numbers, Angstrom): the distance moved from the input geometry (its AUX `MOVEMENT:ANGSTROMS`)

Heat of formation, every potential and every kinetic energy 1e-3 kcal/mol, every movement 1e-4 Angstrom. There are no examples of these jobs. A job has 15 minutes.

## Transition states

We use `PM7 TS PRECISE GNORM=0.01` with all four atoms free in Cartesian coordinates. The starting geometry is near a planar inversion saddle of nitrogen or phosphorus with H, F, Cl or Br substituents, or a torsional saddle about O–O, S–S or S–O with H, F or Cl at the ends. These neutral closed-shell jobs reach a gradient norm of at most 0.01 and have one imaginary vibration.

Write `heat_of_formation` within 0.005 kcal/mol and `optimized_geometry` with every distance within 0.003 Angstrom. Also write `frequencies` for the six vibrational modes from a separate `PM7 PRECISE FORCE` calculation at the saddle, using the final AUX Cartesian coordinates to 13 decimal places. Give the imaginary mode a negative sign. Sort both spectra in ascending order for comparison. Exactly one mode must be negative and every frequency must agree within 3 cm⁻¹. This allows for the effect of small shifts in the optimized geometry. Examples start with `saddle_`. The search and frequency calculation together have 15 minutes.

Other jobs of this section start at one of these saddles, already located, and follow the original's intrinsic reaction coordinate down one side: `IRC=1` or `IRC=-1`, sometimes with `PRECISE`, with `NOINTER XYZ` and no other keyword that changes the path. For them write `heat_of_formation` (that of the saddle as given) and:

- `irc_potentials` (flat list of 100 numbers, kcal/mol): the potential energy of the first 100 points that the original reports for the path, in its order, starting at the saddle (its AUX `POTENTIAL:KCAL/MOL`, the "POTENTIAL" column of its IRC table)
- `irc_movements` (flat list of 100 numbers, Angstrom): for the same points, the distance moved from the saddle that the original reports with each (its AUX `MOVEMENT:ANGSTROMS`, the "MOVEMENT" column)

Heat of formation 1e-3 kcal/mol, every potential 1e-3 kcal/mol, every movement 1e-4 Angstrom. There are no examples of these jobs. A job has 15 minutes.

## Geometry optimization in solution

Use `PM7 PRECISE EF GNORM=0.01 EPS=...` with the same solvent settings and charge and spin options as in “Molecules in solution”. All Cartesian coordinates are free. These systems have 2 to 10 atoms and dielectric constants from 4.81 to 78.4. Molecules with more than two atoms are nonlinear. The original finishes with a gradient norm below 0.1, sometimes stopping when the heat becomes stationary before reaching the requested norm.

Write the six solvent single-point fields for the final structure, with the same limits as for a COSMO job without gradients. Also write `optimized_geometry` with every distance within 0.003 Angstrom. Use the input frame when building the solvent surface because its discrete points depend on orientation. Examples start with `relax_`. A job has 15 minutes.

## Excited-state geometry optimization

We relax neutral closed-shell molecules of 3 to 6 atoms from the C.I. section, with all Cartesian coordinates free. Inputs use `PM7 PRECISE EF GNORM=0.01 MECI` with `C.I.=3` or `C.I.=4` and either `SINGLET ROOT=2` or `TRIPLET ROOT=1`. Some inputs also have `CIS`, `CISD` or `CISDT`, as defined in the C.I. section, which then also limits the C.I. at every geometry of the optimization. The target is the minimum reached by following the requested root as the geometry changes. These are local relaxations to a nondegenerate state. The final gradient norm is at most 0.01, both in the original optimization and in a separate check using central differences of cold-start single-point heats with `SCFCRT=1.D-9` and Cartesian displacements of 0.0001 Angstrom. No pair distance changes by more than 0.45 Angstrom from the input.

Write `heat_of_formation` for the selected state within 0.005 kcal/mol and `optimized_geometry` with each distance within 0.003 Angstrom. At that geometry report `state_energy` and `excitation_energy` as defined in the C.I. section, each within 0.001 eV. Write `state_multiplicity` as the exact JSON integer for the selected state, 1 for a singlet or 3 for a triplet. Examples start with `exc_`. A job has 15 minutes.
