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
- `common.json`: atomic heats of formation (kcal/mol), atomic masses, principal quantum numbers and valence electrons
  per shell, the per-element tables and constants of the PM7 dispersion term, covalent radii, and the van der Waals
  radii of the COSMO model.
