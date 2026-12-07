# Reference solver notes (PM7, FORCE, proteins, input formats, COSMO and its gradients, d-orbital elements, configuration interaction, protein optimization with a fixed number of cycles, periodic systems)

COSMO notes (cavity, SCF, bit-level tie emulation) and the gradient part:

| file | role |
|---|---|
| `pm7/cosmo.py` | cavity (`_surclo`, `_ansude`: ring areas and their distance derivatives, `Cavity.isude/sude` for rings with `sumphi>1e-10`), screening, and `CosmoModel.gradient(p)` (port of DIEGRD) |
| `pm7/driver.py` | `single_point_cosmo`: the solvated single point; writes `gradients` when `GRAD` is present |
| `run.py` | job dispatch; `kind` is `"cosmograd"` for EPS+GRAD jobs |

In the original the energy of a job is the same with and without `GRAD`, so the energy-only COSMO quantities do not
depend on whether the gradient is requested.

## How the original builds the gradient (compfg -> deriv -> dcart)

`gradient = DCART + DIEGRD`, there is no response of the SCF/screening charges (no CPHF):
1. **DCART** (forces/dcart.F90) is the usual MOPAC finite-difference of the *pair energies with the final density held
   fixed* (`dhc`), forward difference 1e-4 A (central with PRECISE) - the existing `gradient.cartesian_gradient`.  It sets
   `useps=.false.` first, so no COSMO operator appears in it, but the density is the *solvated* one (second SCF).
   It works on a fresh `gmetry` geometry (without the 3e-9 A cavity asymmetry); the post-SCF corrections (dispersion, H-bond ...)
   are added by `deriv` exactly as in vacuum.  For the solvated gradient `cartesian_gradient(z, job.coords, el, scf2, precise)`.
2. **DIEGRD** (solvation/cosmo.F90), added at the end of DCART with `useps` restored; `fact = -ev*a0*fpc_9`;
   segment charges `qsc = QSCNET(:,3) = q_nuc + q_el` are those of the final Fock build = final density, `qdenet(:,3)` = electron
   density `gden*P` + core charges at the s-s element, `qscat(atom) = sum qsc`, `arat(atom) = sum area of its segments`:
   * (a) segment-segment: for every pair (k,l), l<k, on *different* atoms `ff = qsc_k qsc_l fact r^-3 / fepsi`,
     `d(atom_k) -= (x_l-x_k) ff`, `d(atom_l) += (x_l-x_k) ff` - plain point charges at the segment centres, which move rigidly with their atom.
     (`fepsi` is divided out because `qsc` already contains `-fepsi`.)  The A-matrix itself (including its near-field and ring terms) is NOT differentiated.
   * (b) closure rings: for each ring `i` (`nipc` of them, only rings with `sumphi>1e-10`):
     `deab = -0.25 (qscat_a^2 sude1/arat_a + qscat_b^2 sude2/arat_b)/|x_b-x_a|`, `sude = d(area)/d(distance) * sumphi/2pi` from
     the analytic derivative in ANSUDE (`arad`, `arbd`); `d(a) -= (x_b-x_a) deab`, `d(b) += ...` (the `bsurf` term is 0).
   * (c) segment charge vs. electrons/cores of every other atom i (not the segment's own atom): multipole derivative of B:
     `ff0 = -qsc_k fact r^-3`, per packed density element j (1..10): `dx = (xx*db0_j - db_j) * (-ff0*qden_j)` with the s-p (`dd`)
     and p-p (`qq`) terms of MKBMAT differentiated; for d-orbital atoms (idel=9) the five d diagonal densities are added to the
     s-s element (`j==1`) and nothing else about d orbitals is differentiated.  `d(seg atom) += dx`, `d(atom i) -= dx`.
   The derivatives of the surface point positions with respect to the atoms (switching of grid points, segment re-assignment,
   the discrete part of the cavity) are neglected, which is why the gradient is smooth even though the energy is not.
3. `deriv` then maps the Cartesian derivative to the free coordinates (identity for XYZ input with all flags 1); output order as in step 1.

## Accuracy against the original (`mopac-linref`), `check6.py`

Test sets in `g/`: a (89: small molecules with perturbed geometries, EPS 2-80, ions, UHF doublets/triplets, 30 complexes 15-30 atoms),
b (95, a second set of the same kind), c and d (2 x 54: trimers up to 45 atoms, tight and compressed complexes), e (24: four ~80-atom clusters, ten
24-45-atom tetramers, tiny systems Cl-, Br-, HCl, N2, CO2, HCN, CS2, F2, exactly symmetric benzene); every input has `GRAD`, references
are the `GRADIENTS` and the energy-only COSMO quantities printed by the original.

| quantity | tolerance | worst error | case |
|---|---|---|---|
| gradient component (kcal/mol/A) | 5e-3 | 2.4e-4 | `q4_03` (24 atoms; the 4 examples: <= 4e-8; typical 1e-7..1e-5) |
| heat | 5e-2 | 4.7e-6 | `big8_00` |
| charges | 2e-3 | 1.1e-6 | `q4_03` |
| IP (eV) | 2e-3 | 3.5e-7 | `q4_03` |
| dipole (D) | 2e-3 | 2.6e-6 | `q4_03` |
| area / volume | 1e-2 / 5e-2 | 5e-12 / 2.3e-9 | |

The 2.4e-4 gradient error of `q4_03` comes with charge errors of 1e-6 (heat error only 6e-8), which points to a density that differs by ~1e-6 (SCF stopping
point; not investigated further) rather than to the COSMO formulas; every other case is below 2e-5.
The worst case in terms of the formulas themselves is therefore ~1e-5, 500x below the tolerance.

Runtime (Python start included): 0.3-0.6 s up to ~15 atoms, ~1.1 s for 24 atoms, 4-5.5 s for 68-89 atoms.

## Uncertainties
* Single-atom jobs: the original writes no `GRADIENTS` entry; the solver writes `[0,0,0]`.
* `GRAD` with Z-matrix input (internal-coordinate gradients), PRECISE variants beyond what `cartesian_gradient` already did, EPS with
  optimisation / FORCE / PDB / MOZYME are not implemented or tested.  EPS+GRAD+PRECISE only differs by the DCART stencil (not compared against the original).
* The gradient inherits the bit-level cavity emulation of the energy path; a different build of the original (no FMA) could change a tie in the
  surface and thereby the charges at the 1e-3 level for rare H-rich geometries; the gradient formula itself does not depend on it
  (the gradient is continuous in the cavity, see the "smooth" check of the task: 1e-6 A noise changes components by ~2e-3..6e-3).

# Area 7 - elements with d orbitals (Al, Si, As, I, Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd, Ag)

The spd machinery written for P, S, Cl and Br (overlaps, MNDO/d two-center integrals and their rotation, `inid`) already
handles the main-group elements Al, Si, As and I: only data (`pm7_data_d.py`, taken from the vendored source), covalent radii and the dispersion table entries were missing.  Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd and Ag are
transition metals (`main_group = .false.`) and need four things that the main-group elements do not:
1. `calpar`/`sp_two_electron`: gss, gsp, hsp, gpp, gp2 are not parameters but Slater-Condon integrals of zsn/zpn (`params._calpar`).
2. `inighd`: f0sd and g2sd override r016 and r244; `eiscor` adds the one-center two-electron energy of the d^n s^m ground-state
   configuration to eisol (table `EISCOR`).  Without it every heat of formation is off by tens of kcal/mol.  The additive terms
   po(1..3), dd(2..3) come from `ddpo` (not from am/ad/aq) and po(9) is `pocord` where PM7 defines one.
3. `rotatd`, PM7 branch: for an atom with d electrons (`iod > 0`) the averages of the d Coulomb integrals with s, p and d
   on the other atom, and the matching core-attraction terms, are shifted to equal <ss|ss> (`twocenter._pm7_d_balance`).
4. `moldat`: the starting density of a transition metal puts 2 electrons in s, then the d shell, the rest in p
   (`system.Electrons`); the SCF stops at an iterate that depends on this guess.
Dispersion (`PM6_DH_Disp`) has parameters only for Co and I of the d-orbital elements; for the others the atom is skipped.
Si-O has a special core-core term (already in `ccrep`).
Not ported: the fallback convergers (Pulay, Camp-King, shift 10) that the original switches on after ~190 plain iterations.
Molecules for which it prints "ALL CONVERGERS ARE NOW FORCED ON" (for example AlCl3, Fe(CO)5, Cr(CO)6, Mo(CO)6) fail here, and
the original's own result for them depends on the orientation of the input.  FORCE and COSMO are not tested
with these elements.
Accuracy against the original on the 6 visible + 37 hidden references: heat <= 1.3e-6
kcal/mol, gradients <= 5.4e-7, charges <= 1.8e-9, IP <= 2.6e-9 eV, dipole <= 1.5e-7 D, optimized interatomic distances <= 2.3e-8 A;
runtime 0.1-3.7 s per job (median 0.2 s), including the optimizations.

# Area 8 - configuration interaction and excited states (`pm7/ci.py`, `pm7/scf.py`, `pm7/system.py`)

Jobs: `1SCF` single points (Cartesian) with `C.I.=n`, `C.I.=(n,m)`, `OPEN(m,n)`, `EXCI`, `BIRAD`, `RHF` (an odd number of electrons) and the state keywords
`ROOT=k`, `SINGLET`, `DOUBLET`, `TRIPLET`, `QUARTET`, `QUINTET`; `MECI` makes the original print the state table. Specification: `src/meci/`, `src/SCF/iter.F90`,
`src/moldat.F90`, `src/output/writmo.F90` (the density correction and the ionization potential).

1. **Electrons** (`system.Electrons`, port of the RHF branch of `moldat`). `nclose` doubly occupied levels, then `nopen - nclose` levels with `fract` electrons each
   (`nopen` counts the closed levels as well). `OPEN(m,n)`: m electrons in n levels, `fract = m/n`; `EXCI`/`BIRAD`: `OPEN(2,2)`; an odd number of electrons with
   RHF: `OPEN(1,1)`; a bare `C.I.=n` leaves `nopen = nclose`. A C.I. keyword or half-filled levels make the original call MECI after the SCF; UHF with C.I. is refused.
2. **SCF** (`scf.run_scf`, flags `el.halfe` and `el.has_ci`). The density is `2 C_closed C_closed' + fract C_open C_open'` (`DENSIT`); the Fock matrix is built from the total
   density as for a closed shell, so the half-filled orbitals see the average of the configurations that the C.I. will mix. Differences from the closed-shell loop of ITER:
   `scfcrt` is 100 times tighter when `nopen /= nclose` (1e-6), the test energy `selcon` is not enlarged by the gradient norm for a C.I. or half-electron job (`gs` is false), the
   pseudo-diagonalization branch of the level shift is not used with half-filled levels, the energy used in the convergence test contains `scorr = shift (nopen-nclose) 0.25 fract (2-fract)`,
   the "limscf" fast exit is off, and the Fock matrix is diagonalized once more after convergence (its orbitals and eigenvalues feed MECI). The loose closed-shell criterion (1e-4 for `C.I.=n`)
   makes the orbitals, and with them the excitation energies, depend on where the SCF stops, so the loop has to be the original's, not just its fixed point.
3. **Active space** (`ci.active_space`). `nmos` orbitals starting at orbital `j = nclose - (nmos-1)/2` (integer division; `C.I.=(n,m)`: `j = nclose - m + 1`); `occa(i)` is 1 for a doubly
   occupied, `fract/2` for a half-filled and 0 for an empty orbital; `nelec` orbitals lie below it. MECI stops when the orbital energies at either edge of the space are within 0.02 eV
   (degenerate levels would be split arbitrarily).
4. **Integrals**. `xy(i,j,k,l) = <ij|kl>` over the active orbitals, from the one- and two-center NDDO integrals (`Hamiltonian.coulomb` applied to the density `c_i c_j'`).
5. **C.I. matrix**. All determinants with the given number of alpha and beta electrons (`msdel`; 1 if the active space has an odd number of electrons). The one-electron energies are the SCF orbital
   energies minus the field of the average occupation, `eiga(i) = eps(i) - sum_j (2 <ii|jj> - <ij|ij>) occa(j)`; the matrix elements between determinants that differ by 0, 1 or 2 spin orbitals are the
   ones of `diagi`, `aababc`, `babbbc`, `aabacd`, `aabbcd`, `babbcd`, with the sign of the permutation that brings the differing orbitals together, and a reference energy `gse` (the average occupation) is subtracted.
   The diagonal gets `1e-10 i (-1)^i` to split exact degeneracies. The C.I. energy that is added to the electronic energy is the root's eigenvalue (eV).
6. **Spin**. The multiplicity of each state comes from `<S**2>` computed from `spin(j) = 4 n_doubly - (N - 2 n_alpha)**2` and from the pairs of determinants that exchange an alpha and a beta electron
   between the same two orbitals (`ispqr`, counted with a plus sign, as in the original). `ROOT=k` with a spin keyword is the k-th state of that multiplicity in energy order; without a keyword
   it is the k-th state of all.
7. **Density and output**. The state vectors of the states within 0.01 eV above the root (at most 5) are averaged and the density correction `deltap` is added to the SCF density (`MECIP`) before the atomic
   charges and the dipole are computed. The ionization potential is the Koopmans value of the SCF, plus half of `<11|11>` when there is a single open level.
8. **What the original does with symmetry and the solver does not**. The original labels the states with the irreducible representations of the point group it finds and counts the members of a degenerate
   manifold as one level; the solver treats every state as its own level. This agrees with the original whenever no states are (numerically) degenerate; for a
   symmetric top or a linear molecule the root counting differs.

Accuracy against the original on the 6 visible + 36 other references: heat <= 5.8e-7 kcal/mol, charges <= 8.7e-10, dipole <= 4.7e-9 D, state energy <= 2.8e-9 eV, spectrum <= 5e-7 eV (the original prints it
with 6 decimals), multiplicities and number of configurations equal; 0.1 to 0.25 s per job (Python start included). A check on 38 random molecule/keyword combinations (with ions) gave the same agreement.

# Area 9 - protein optimization with a fixed number of cycles (`pm7/popt.py`, `pm7/lbfgs.py`)

Jobs: `PM7 CYCLES=n CHARGE=q` on a protein (H, C, N, O, S, more than 250 atoms here), Cartesian, no `1SCF`. Fields: `heat_of_formation` and `optimized_geometry`. Specification:
`src/run_mopac.F90` (choice of optimizer), `src/optimization/lbfgs.F90`, `src/SCF/iter.F90`, `src/forces/dcart.F90`.

1. **Optimizer.** More than 100 variables and no `EF`, `BFGS` or `TS` selects `lbfgs` (not EF, which the small molecules use). It is L-BFGS-B 2.1 without bounds (memory 12) in a driver. Port: `pm7/lbfgs.py`; checked
   by feeding it the heat and gradient that the original wrote for each cycle in its AUX file (`*_UPDATED` blocks): it proposes the original's next geometry to 5e-14 A for 12 cycles.
2. **What a cycle is.** One SCF plus gradient. Cycle 1 is at the input geometry, `CYCLES=n` evaluates n points. The point that is kept is the one with the lowest heat; the last point replaces
   it only if the best is not lower by more than 5e-4 kcal/mol (so the result after 4 cycles is the point of cycle 3, because cycle 4 goes back near cycle 2). No SCF is run after the last cycle and the AUX file has no charges.
3. **Path of the first cycles (build-specific, reproduced).** `lnsrlb` has `big = 1e-5` as the largest step, so (a) the first trial is x0 - 1e-5 g (0.01 A in norm) and is accepted ("STP = STPMAX"); (b) every later
   iteration starts the line search with step 1 > 1e-5, `dcsrch` returns an error before it stores its state, the full quasi-Newton step is taken, and the following calls of `dcsrch` use the *stale* state of the first search; the next trials
   are at most 1e-5 times the direction. The driver adds 1e4 to the saved previous function value after every call, clips a step to twice the root-mean-square of the last ten step lengths (at most 2 A) and every coordinate to 0.2 A.
   Cycle 3 is the quasi-Newton step from cycle 2 (theta = y'y/s'y of the first pair), cycle 4 is near cycle 2 (trial 1e-5 along that direction), the update with that pair is *skipped* (the original's gradient difference over 1.6e-5 A has the wrong sign),
   cycle 5 is near cycle 3, cycle 6 is the first genuinely new point.
4. **The skipped update is a property of the original's SCF, not of the energy surface.** `selcon = min(100 scfcrt, 0.1, max(scfcrt gnorm^3, scfcrt))` with the gradient norm of the previous cycle is 0.01 kcal/mol at the start, so the SCF stops early and its
   density error (not the energy error: 5e-4) moves a gradient by about 0.05; the directional difference over 1.6e-5 A is 4e-3 for exact densities and -3e-2 in the original. A solver with a converged SCF takes the update and leaves the
   original's path at cycle 5 (0.017 A). The original's SCF is therefore reproduced with the ITER port of `scf.py` (dense, the same code as for the small molecules) on the Fock matrix of `scale.BigCalc` (`popt._BigHam`), starting each cycle from the density of the previous
   one, with `gnorm` of the previous cycle. With it the cycle energies agree with the original to a constant 4.8e-4 kcal/mol (the truncation of `BigCalc` at 7/9/10 A), the gradient norms to 1e-4 and the geometries to 4e-7 A over 8 cycles on crambin.
5. **Gradient.** `popt.near_pair_gradient`: the forward-difference stencil of `dcart`/`dhc` (partner atom shifted by 5e-5 A in x, y, z, atom shifted by 1e-4 A) on the pair energy with the final density fixed, for the pairs closer than 7 A.
   Beyond: analytic derivatives of the monopole Coulomb term, the point-charge exchange of the 7 A to `rk` shell and the tail of the core-core term. Corrections: analytic dispersion, the original's finite-difference hydrogen-bond and amide-torsion terms
   (which are not exact derivatives; this matters: the exact derivative differs by 0.3 kcal/mol/A on one hydrogen). Against the original at the input geometry of crambin: rms 3e-4, largest 1.7e-3 kcal/mol/A (the original's own SCF error).
   With the library SCF (stopped by `stall`) the gradient is off by 0.16 on sulfur atoms: the SCF has to be converged or emulated.
6. **Limits.** The ITER port is dense: up to `DENSE_OPT_MAX` (3000) orbitals, about 1050 atoms; above that the divide-and-conquer SCF is used (converged to 2e-4, no emulation, no claim of the original's path beyond cycle 3).

# Area 10 - polymers, layers and crystals (`pm7/periodic.py`, `pm7/pbc_corrections.py`, `pm7/pbc_gradient.py`)

Jobs: `PM7 1SCF GRAD` (crystals also `GEO-OK`) on a unit cell: Cartesian atoms followed by one, two or three `Tv` lines (translation vectors, flags 0).
Fields: `heat_of_formation`, `gradients` (atoms only), `atom_charges`, `ionization_potential`. Specification: `src/moldat.F90` (`setcup`), `src/integrals/hcore.F90`,
`src/integrals/solrot.F90` (`solrot`, `point`, `trunk`), `src/SCF/fock2.F90` (periodic branch), `src/SCF/iter.F90`, `src/forces/dcart.F90`, `dhc.F90`, `jcarin.F90`,
`src/corrections/` (dispersion, hydrogen bonds, `set_up_dentate`), `src/geometry/bangle.F90` and `dihed.F90`.

The original treats the cell as one large molecule ("cluster" or Gamma-point treatment, no k points):

1. **Lattice box** (`setcup`): CUTOFP = 30 A; the number of cells in each direction is `ceil(|r_k| CUTOFP + span of the atoms along k)` with the reciprocal vectors
   `r_k` (for a polymer or a layer the missing vectors are made orthogonal first). Every pair interacts with all images in the box.
2. **Integrals** (`hcore` + `solrot`): for every pair i > j and for every atom with its own images (i = j, `ione = 0`): resonance integrals summed over the images (overlaps
   vanish beyond 15 A); NDDO two-electron and core integrals summed over the images up to CLOWER = 17 A, point charges `ev a0 / trunk(r)` beyond
   (`trunk`: r up to 17 A, a quadratic up to CUPPER = 30 A, constant beyond); the exchange integrals of a pair are those of the image with the largest (ss|ss) (first in loop order),
   none for an atom with its own images; the core-core term of an atom with its own images is halved, the core attractions are added half to each index.
3. **Fock matrix** (`fock2`, `id > 0`): Coulomb with the image sums, exchange with the nearest image; for an atom with its own images the packed loop over ij >= kl adds
   `bb W P(kl)` to F(ij) and `aa W P(ij)` to F(kl), so the (ij|ij) integral with i != j counts twice (`PeriodicHamiltonian.coulomb`; numerically tiny for cells of 7 A and more).
4. **SCF** (`scf.run_scf(pbc=id)`): the level shift is a constant -80 eV (`F = H - 80 P_alpha + 80`) instead of the molecular formula, and with three translation vectors the criterion
   is multiplied by numat/20. Without the constant shift the SCF stops elsewhere (charges off by up to 1.6e-3 on a 64-atom crystal cell).
5. **Corrections** (`pbc_corrections.py`): bonds over the neighbouring cells; dispersion for pairs i < j only, images in the neighbouring cells, up to 6.5 A, times
   `1 - exp(-(R - 6.5)^2)`; hydrogen bonds with the molecular code, but every distance is the shortest over the lattice box (`distance`), and the angles and dihedrals
   use the nearest images in the neighbouring cells (`bangle`, `dihed` of a cell). The C-C triple-bond term uses the coordinates without images (not reached by the jobs:
   no bonded C-C pair closer than 1.34 A).
6. **Gradient** (`pbc_gradient.py`): the molecular forward-difference stencil on the pair energies for every image within 20 A, with point-charge integrals beyond 17 A,
   no overlap beyond 15 A and exchange only when (ss|ss) of that image is at least 4 eV; beyond 20 A the derivative of `q_i q_j / trunk(r)` (Mulliken charges, `derp`).
   An atom with its own images cancels in its gradient. The dispersion gradient of atom k is filed under entry k of the array of all atoms in all cells, i.e. added to atom
   `k // l123` (0-based): the printed gradient of an atom does not contain its own dispersion term (with the correct filing the gradients differ by 3e-2 to 0.15 kcal/mol/A).
   The gradient of a translation vector (printed by the original only when the vector is flagged) inherits this filing and is not computed.

Accuracy against the original on all 45 references of the area: heat <= 1.7e-4 kcal/mol (cells with many phosphorus
atoms: the core-core and electronic energies are each about 5e5 eV and their sums are rounded in a different order; most cells <= 3e-5), charges <= 1.1e-10, IP <= 7e-9 eV, gradients <= 4e-6 kcal/mol/A; 0.1 s to about 2 min per job (the slowest are
crystals of 40 to 64 atoms). Not ported: charged and open-shell cells (the point-charge sums are then not neutral and depend on the box), optimization of the atoms or
of the cell, `MERS`, k points (`BZ`), MOZYME for solids.

