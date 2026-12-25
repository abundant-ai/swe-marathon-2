# Parameter tables of the original program

Numbers only, as the original program holds them (energies in eV, lengths in Angstrom unless named otherwise). Keys
are atomic numbers; pair keys are `Z1-Z2`.

- `pm7.json`, `pm6.json`, `am1.json`, `pm3.json`: per method.
  - `elements`: one-centre parameters in the usual NDDO names. `uss`/`upp`/`udd` are the one-electron energies,
    `betas`/`betap`/`betad` the resonance parameters, `zs`/`zp`/`zd` the orbital exponents, and `zsn`/`zpn`/`zdn` the
    exponents of the one-centre d integrals. `gss`, `gsp`, `gpp`, `gp2`, `hsp`, `f0sd` and `g2sd` are the one-centre
    two-electron integrals, `alp` the core-core exponent, `poc` the core charge radius where it is set, and `polvo`
    the polarizability term. `gaussian_k`, `gaussian_l` and `gaussian_m` are the up to four Gaussian core-core terms
    (multiplier, exponent, centre).
  - `alpb`, `xfac`: the diatomic core-core parameters.
  - `v_par`: the method's additional parameters, by index.
  - `polvol`: per-element polarizability volumes.
  - `static_polarizability`: the constants `c1` and `c2` of the empirical correction the original applies to the
    polarizability volume of `STATIC` jobs (with `polvol`).
  - `nhco_torsion_kcal_mol`: the constant of the molecular-mechanics N-H-C=O torsion term.
  - `c_triple_bond` (PM6, PM7): the correction for C-C triple bonds: inner and outer C-C distances `rmin` and `rmax`,
    shape parameters `param1` and `param2`, and its size in kcal/mol.
  - `nsp2` (PM6): the size (kcal/mol) and steepness (per radian) of the correction for nitrogen with three neighbours.
  - `hydrogen_bond` (PM7): the scale factors of the hydrogen-bond term per acceptor type (atomic units), its distance
    cut-offs, and the steepness of the damping at each cut-off.
- `common.json`: atomic heats of formation (kcal/mol), atomic masses, principal quantum numbers and valence electrons
  per shell, the per-element tables and constants of the PM7 dispersion term, covalent radii, the radii of the
  original's bonding test (`connectivity_radius`, Angstrom), and the van der Waals radii of the COSMO model.

These tables are taken from MOPAC 23.2.5 (Apache License 2.0; see `NOTICE` and `LICENSE`).
