#!/usr/bin/env bash
# Reference solution: the PM7 solver with FORCE, protein-scale SCF, Z-matrix and PDB input, COSMO and COSMO gradients. Built by agents from the MOPAC source,
# then checked by the author against the hidden references through the real verifier.
set -euo pipefail
mkdir -p /workspace/solver
cp -r /solution/solver/. /workspace/solver/
