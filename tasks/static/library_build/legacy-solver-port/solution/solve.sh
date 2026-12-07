#!/usr/bin/env bash
# Reference solution: the PM7 solver with FORCE, protein-scale SCF, Z-matrix and PDB input, COSMO and COSMO gradients, d-orbital elements, configuration interaction, fixed-cycle protein optimization and periodic systems.
set -euo pipefail
mkdir -p /workspace/solver
cp -r /solution/solver/. /workspace/solver/
cp /solution/NOTES.md /workspace/NOTES.md
