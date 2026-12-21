# Reference solver notes (PM7, FORCE, proteins, input formats, COSMO and its gradients, d-orbital elements, configuration interaction, protein optimization with a fixed number of cycles, periodic systems)

The PM7 core of areas 1 to 4 (integrals, SCF, gradient, EF optimizer, FORCE, MOZYME scale-up, Z-matrix and PDB input) is
documented in the docstrings of its modules (`pm7/overlap.py`, `pm7/twocenter.py`, `pm7/scf.py`, `pm7/gradient.py`, `pm7/optimize.py`, `pm7/force.py`, `pm7/formats.py`,
`pm7/scale.py`). These notes cover the parts whose correspondence with the original is less direct: the COSMO model and its
gradient (areas 5 and 6) and areas 7 to 10.

# Areas 5 and 6 - COSMO solvation and its gradient

Files of the COSMO model (cavity, SCF, bit-level tie emulation) and its gradient:

| file | role |
|---|---|
| `pm7/cosmo.py` | cavity (`_surclo`, `_ansude`: ring areas and their distance derivatives, `Cavity.isude/sude` for rings with `sumphi>1e-10`), screening, and `CosmoModel.gradient(p)` (port of DIEGRD) |
| `pm7/driver.py` | `single_point_cosmo`: the solvated single point; writes `gradients` when `GRAD` is present |
| `run.py` | job dispatch; `kind` is `"cosmograd"` for EPS+GRAD jobs |
| `pm7/scale_cosmo.py` | COSMO of protein single points (MOZYME + EPS): `BigCosmo` couples the solvent to the linear-scaling SCF of `pm7/scale.py` |
| `pm7/afmm.py` | port of the adaptive fast multipole method of the original's large-system COSMO (`afmm_C.F90`, p = 3) |

## Protein single points in solution (linear_cosmo.F90)

With MOZYME the original uses a separate solvent model, and the protein references follow it:
- the cavity is COSCANZ (`cosmo.build_cavity(linear=True)`): an exposed point is rejected only more than 0.001 A inside
  another sphere, the three nearest neighbours are searched among the intersecting atoms, an atom without a second
  neighbour gets the axis (-t1y, t1x, 0); `surclo` is shared with the molecular model;
- the solute potential on a segment (GET_BVEC) has no s-dz2 quadrupole term on S (the molecular model has one); on an
  11,600-atom protein that term alone moves the heat by about 1.3 kcal/mol;
- A q = phi is solved iteratively (A is never stored: 1/r far field, finite-element near pairs within disex2, the
  diagonal of the molecular model);
- above 8,000 atoms (NB1MAX/NB2MAX) the atoms are put on the original's adaptive box tree (DIVIDE_BOX: minimum edge
  sqrt(cutof2) = 9.9 A, boxes of more than 10 atoms split) and only atoms and segments of atoms in the same or a touching
  box interact through the full multipole expansion; all other pairs go through the p = 3 expansion of atomic net
  charges (potential on the segments, BZ_MULT_INT) and of segment charges (potential at the atoms, added to every
  diagonal element, FOCK_MULT_INT). The truncation error of that expansion is part of the original's result (about
  8 kcal/mol on the 11,613-atom trimer); the energy is E_gas + fcon/2 q.phi with phi from the segment side
  (`BigCosmo.energy_correction`);
- above 6,000 segments (NA1MAX/NA2MAX) A is treated the same way on a tree of the segments (minimum edge sqrt(disex2),
  boxes of more than 20 segments split): finite-element or 1/r elements for pairs in the same or touching boxes, the
  expansion for the rest. A is then not symmetric (the original still solves it by conjugate gradients, to a residual
  of 1e-6); the reference solves it by BiCGSTAB. On proteins of 3,300 to 4,500 atoms this expansion moves the heat by
  0.1 to 0.2 kcal/mol. Above 8,000 atoms the reference keeps the exact A (conjugate gradients): on the 11,613-atom
  trimer the original's segment expansion moves its heat by only 0.09 kcal/mol, and the exact A is about a third
  faster (with the expansion both trimer jobs took about 1,350 s of their 1,800 s).
- the A solves are preconditioned by a single-precision Cholesky factor of the dense A (kept in packed storage,
  0.6 GB for the 17,114 segments of the trimer); the products with A stay exact, so only the iteration count changes
  (about 45 per SCF cycle with the diagonal, 0 to 3 with the factor). This matters on the grading machines: in Oddish
  trial 328 (version 44) the trimer COSMO jobs ran 1.7 to 2.9 times slower than locally and reached the SCF time
  budget before converging.

In the original the energy of a job is the same with and without `GRAD`, so the energy-only COSMO quantities do not
depend on whether the gradient is requested.

## How the original builds the gradient (compfg -> deriv -> dcart)

`gradient = DCART + DIEGRD`, there is no response of the SCF/screening charges (no CPHF):
1. **DCART** (forces/dcart.F90) is the usual MOPAC finite-difference of the *pair energies with the final density held
   fixed* (`dhc`), forward difference 1e-4 A (central with PRECISE), implemented by `pm7/gradient.py` `cartesian_gradient`.  It sets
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
3. `deriv` then maps the Cartesian derivative to the free coordinates (identity for XYZ input with all flags 1); atoms in input order, x, y, z per atom.

## Limits of the reference
* Single-atom jobs: the original writes no `GRADIENTS` entry; the solver writes `[0,0,0]`.
* Not implemented: `GRAD` with Z-matrix input (internal-coordinate gradients), and EPS with optimisation, FORCE, PDB input or MOZYME.
  With `PRECISE`, EPS+GRAD uses the central-difference DCART stencil of `cartesian_gradient`; this combination is outside the task's scope (`instruction.md`).

# Area 7 - elements with d orbitals (Al, Si, As, I, Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd, Ag)

For the main-group elements Al, Si, As and I the spd code of P, S, Cl and Br (overlaps, MNDO/d two-center integrals and their rotation, `inid`)
applies as it is, with the parameters of `pm7_data_d.py`, their covalent radii and dispersion entries.  Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd and Ag are
transition metals (`main_group = .false.`) and need four things that the main-group elements do not:
1. `calpar`/`sp_two_electron`: gss, gsp, hsp, gpp, gp2 are not parameters but Slater-Condon integrals of zsn/zpn (`params._calpar`).
2. `inighd`: f0sd and g2sd override r016 and r244; `eiscor` adds the one-center two-electron energy of the d^n s^m ground-state
   configuration to eisol (table `EISCOR`).  The additive terms
   po(1..3), dd(2..3) come from `ddpo` (not from am/ad/aq) and po(9) is `pocord` where PM7 defines one.
3. `rotatd`, PM7 branch: for an atom with d electrons (`iod > 0`) the averages of the d Coulomb integrals with s, p and d
   on the other atom, and the matching core-attraction terms, are shifted to equal <ss|ss> (`twocenter._pm7_d_balance`).
4. `moldat`: the starting density of a transition metal puts 2 electrons in s, then the d shell, the rest in p
   (`system.Electrons`); the SCF stops at an iterate that depends on this guess.
Dispersion (`PM6_DH_Disp`) has parameters only for Co and I of the d-orbital elements; for the others the atom is skipped.
Si-O has a special core-core term (already in `ccrep`).
Not ported: the iteration-limit recovery of ITER (Pulay, Camp-King and a level shift, switched on when the plain iterations
reach their limit). Jobs whose SCF needs it are outside the scope. FORCE and COSMO are not implemented for these elements.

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


# Area 9 - protein optimization with a fixed number of cycles (`pm7/popt.py`, `pm7/lbfgs.py`)

Jobs: `PM7 CYCLES=n CHARGE=q` on a protein (H, C, N, O, S, more than 250 atoms here), Cartesian, no `1SCF`. Fields: `heat_of_formation` and `optimized_geometry`. Specification:
`src/run_mopac.F90` (choice of optimizer), `src/optimization/lbfgs.F90`, `src/SCF/iter.F90`, `src/forces/dcart.F90`.

1. **Optimizer.** More than 100 variables and no `EF`, `BFGS` or `TS` selects `lbfgs` (not EF, which the small molecules use). It is L-BFGS-B 2.1 without bounds (memory 12) in a driver. Port: `pm7/lbfgs.py`.
2. **What a cycle is.** One SCF plus gradient. Cycle 1 is at the input geometry, `CYCLES=n` evaluates n points. The point that is kept is the one with the lowest heat; the last point replaces
   it only if the best is not lower by more than 5e-4 kcal/mol (so the result after 4 cycles is the point of cycle 3, because cycle 4 goes back near cycle 2). No SCF is run after the last cycle and the AUX file has no charges.
3. **Path of the first cycles.** `lnsrlb` has `big = 1e-5` as the largest step, so (a) the first trial is x0 - 1e-5 g (0.01 A in norm) and is accepted ("STP = STPMAX"); (b) every later
   iteration starts the line search with step 1 > 1e-5, `dcsrch` returns an error before it stores its state, the full quasi-Newton step is taken, and the following calls of `dcsrch` use the *stale* state of the first search; the next trials
   are at most 1e-5 times the direction. The driver adds 1e4 to the saved previous function value after every call, clips a step to twice the root-mean-square of the last ten step lengths (at most 2 A) and every coordinate to 0.2 A.
   Cycle 3 is the quasi-Newton step from cycle 2 (theta = y'y/s'y of the first pair), cycle 4 is near cycle 2 (trial 1e-5 along that direction), the update with that pair is *skipped* (the original's gradient difference over 1.6e-5 A has the wrong sign),
   cycle 5 is near cycle 3, cycle 6 is the first genuinely new point.
4. **The skipped update follows from where the original stops its SCF.** `selcon = min(100 scfcrt, 0.1, max(scfcrt gnorm^3, scfcrt))` with the gradient norm of the previous cycle is 0.01 kcal/mol at the start, so the SCF
   stops early and its density error (not the energy error: 5e-4) moves a gradient by about 0.05, which decides the sign of the gradient difference of cycle 4. `popt._BigHam` gives the Fock matrix of `scale.BigCalc` to the dense SCF of `scf.py`,
   which starts each cycle from the density of the previous one, with `gnorm` of the previous cycle. The truncation of `BigCalc` at 7/9/10 A shifts every cycle energy by a nearly constant few 1e-4 kcal/mol.
5. **Gradient.** `popt.near_pair_gradient`: the forward-difference stencil of `dcart`/`dhc` (partner atom shifted by 5e-5 A in x, y, z, atom shifted by 1e-4 A) on the pair energy with the final density fixed, for the pairs closer than 7 A.
   Beyond: analytic derivatives of the monopole Coulomb term, the point-charge exchange of the 7 A to `rk` shell and the tail of the core-core term. Corrections: analytic dispersion, the original's finite-difference hydrogen-bond and amide-torsion terms
   (which are not exact derivatives: the exact derivative differs by 0.3 kcal/mol/A on one hydrogen). An SCF stopped at a different point moves the gradient on sulfur atoms by about 0.16 kcal/mol/A,
   so the SCF has to follow the original's.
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
   is multiplied by numat/20.
5. **Corrections** (`pbc_corrections.py`): bonds over the neighbouring cells; dispersion for pairs i < j only, images in the neighbouring cells, up to 6.5 A, times
   `1 - exp(-(R - 6.5)^2)`; hydrogen bonds with the molecular code, but every distance is the shortest over the lattice box (`distance`), and the angles and dihedrals
   use the nearest images in the neighbouring cells (`bangle`, `dihed` of a cell). The C-C triple-bond term uses the coordinates without images.
6. **Gradient** (`pbc_gradient.py`): the molecular forward-difference stencil on the pair energies for every image within 20 A, with point-charge integrals beyond 17 A,
   no overlap beyond 15 A and exchange only when (ss|ss) of that image is at least 4 eV; beyond 20 A the derivative of `q_i q_j / trunk(r)` (Mulliken charges, `derp`).
   An atom with its own images cancels in its gradient. The dispersion gradient of atom k is filed under entry k of the array of all atoms in all cells, i.e. added to atom
   `k // l123` (0-based): the printed gradient of an atom does not contain its own dispersion term.
   The gradient of a translation vector (printed by the original only when the vector is flagged) inherits this filing and is not computed.

Rounding: for cells with many phosphorus atoms the core-core and electronic energies are each about 5e5 eV, so the order of their sums changes the heat by
about 1e-4 kcal/mol. Not ported: charged and open-shell cells (the point-charge sums are then not neutral and depend on the box), optimization of the atoms or
of the cell, `MERS`, k points (`BZ`), MOZYME for solids.


# Other Hamiltonians: AM1, PM3, PM6 (`pm7/method.py`, `pm7/method_data.py`)

`run.py` reads the method keyword before anything else is imported and puts it in `PM7_METHOD`; `pm7/params.py` then
builds the element tables of that method (SWITCH, models/switch.F90).  `pm7/method_data.py` is generated by
`scripts/extract_method_data.py` from models/parameters_for_{AM1,PM3,PM6}_C.F90 and models/alpb_and_xfac_{am1,pm3}.F90.
What depends on the method in the original, and where the port follows it:

* Core-core repulsion (ccrep.F90, `twocenter.ccrep`): PM6 and PM7 use the diatomic alpb/xfac form with the C-H, N-H,
  O-H, C-C and Si-O special terms, the first Gaussian of each atom, the generic `10 exp(-2.18 r)` term for pairs without
  parameters and the 1e-8/x**12 term; only PM7 guesses missing pair parameters from the diagonal ones.  AM1 and PM3 use
  the MNDO form `1 + exp(-alp_i r) + exp(-alp_j r)` (or the diatomic form for the few pairs AM1 has parameters for, and
  AM1's Mo-H form), all four Gaussians of each atom when the pair has no diatomic parameters, and the N-H / O-H terms
  that ccrep.F90 calls "almost certainly dead code" (they are executed for MNDO-type methods).
* Feathering (l_feather): PM7, and PM6 under MOZYME.  The protein single points (MOZYME references) switch it on for PM6
  (`method.set_feather`), so the linear-scaling path is the same as for PM7; AM1/PM3 proteins are out of scope.  The
  d-integral balance of rotatd (`_pm7_d_balance`) is PM7 only.
* 3-D cells (rotate.F90 `id == 3 .and. .not. method_PM7`): NDDO_TO_POINT mixes the two-center integrals of every image
  beyond 3 A with point charges, `const = exp(-0.025 (r - 3)**2)` (`periodic.solid_pair_integrals`, also used by the
  periodic gradient).
* Corrections: dispersion and hydrogen bonds are PM7 only; the C-C triple bond term is PM6/PM7; the nitrogen sp2 term
  (nsp2_correction, every N with three bonded atoms of which at most one is H) is PM6 only.  DCART differentiates that
  term only for nitrogens with four bonded atoms (and the 2nd to 4th of them), so for the nitrogens the energy counts
  the gradient has no such term; `corrections.nsp2_gradient` does the same.  The N-H-C=O torsion constant htype is per
  method (moldat.F90).
* Overlaps: AM1 and PM3 give S, P and Cl an s,p basis, which needs diat2 bond types 3, 5 and 6 (`overlap._diat2`).
* Reaction paths (iter.F90): ITER starts every point of a path afresh, except that for UHF it keeps the density
  matrices of the previous point ("If a reaction path of some kind and it's a UHF, don't reset the density matrix after
  the first SCF").  `formats.scan_path` hands the previous point's P, PA and PB on (`ScfState.keep_density`).  For the
  PM6 triplet thioformaldehyde scans this decides the state: started afresh, the SCF at the second point lands on a
  solution 1.8 kcal/mol higher than the one the original follows from the first point.
* Checked against the executed original on every hidden PM7 input with the method replaced (areas 1, 2, 4 to 8, 10 to
  14 and 16): single points, gradients, charges, COSMO area and volume agree to about 1e-7.  What differs is where an
  optimizer or SCF path diverges on a flat surface (some COSMO optimizations, a few d-element optimizations, AM1 saddle
  searches); the generator keeps only inputs whose reference is reproducible (`scripts/make_methods.py`).

# Features without examples (v49)

These jobs add keywords whose results only the original's Fortran defines; the brief gives no examples for them.

- **THERMO after FORCE** (area 2, `pm7/force.py`): transition dipoles (FORCE's DIPT from the dipole derivatives of FMAT
  along each Cartesian mode), reduced masses (FREQCY), and THERMO's enthalpy, heat capacity, entropy and heat of
  formation at each temperature, with the rotational constants and symmetry number of the original's point group.
- **CIS, CISD, CISDT** (areas 8 and 16, `pm7/system.py`, `pm7/ci.py`): the microstates of the active space are limited to
  at most 1, 2 or 3 alpha and beta excitations, counted from the first configuration, and the lowest M_S is used
  whatever the spin keyword (moldat.F90 MSDEL = 0).
- **STATIC** (area 1, `pm7/static.py`, field terms in `pm7/hamiltonian.py`): static_polarizability.F90. The molecule is
  put in the original's principal-axis frame and centred, a cold SCF without field is followed by 36 warm-started SCFs
  in fields of +-0.002 a.u. (and their combinations), the heats and dipoles give the two tensors by the fourth-order
  formulas, and the diagonal gets the empirical correction of pol_vol; the outputs are the eigenvalues.
- **BONDS MULLIK** (area 4, `pm7/bonds.py`): bonds.F90 (Wiberg-type indices, with the UHF factor) and mullik.F90
  (overlap from the off-diagonal one-electron matrix divided by the mean beta, S^-1/2 back-transformation), from a cold
  SCF at the final geometry.
- **ESP** (area 5, `pm7/esp.py`): esp.F90 default path (four Connolly shells, STO-6G s and p expansions, Loewdin
  back-transformation, nuclear-attraction integrals with the original's Boys-function table, constrained fit).
- **IRC and DRC** (areas 13 and 12, `pm7/irc.py`): drc.F90 / prtdrc.F90 / drcout.F90. IRC starts from the normal mode of
  FORCE at the saddle (phase_lock, Cartesian, scaled to 2 kcal/mol of kinetic energy) and removes the kinetic energy once
  the geometry has moved 0.1 Angstrom; DRC starts at rest. Both follow the original's time-step control, energy
  bookkeeping (quadr, const) and stop criteria; the printed points are those of PRTDRC (IRC: the geometry two steps
  back; DRC: every 0.1 fs, interpolated by the quadratic through the last three steps).

Not reproduced (no jobs): FORCE with EPS=, POLAR.

# Pure Python (v50)

The reference solver is Python with NumPy and SciPy only: no C, no extension modules, no other programs. It runs
unchanged in the v50 images (no compiler) and under the verifier's audit hook (which refuses process launches and
native ctypes calls; NumPy and SciPy only open the interpreter itself through ctypes). Parallel work uses threads
(`scale.py`, `scale_cosmo.py`) and forked `multiprocessing` pools (`scale.py`, `pbc_gradient.py`), both allowed.

# No source (v51)

The agent image ships no MOPAC source, only `environment/params/` (JSON tables written by `scripts/make_params.py` from
this solver's `pm7/*_data*.py`, `corrections.py`, `cosmo.py` and `static.py`) and the examples. This solver is
unchanged and does not read those files.
