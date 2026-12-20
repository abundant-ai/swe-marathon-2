FROM python:3.11-slim
# Same tools as the grading container (tests/Dockerfile): Python, numpy and scipy; no C or Fortran compiler.
RUN pip install --no-cache-dir numpy==1.26.4 scipy==1.13.1
WORKDIR /workspace
# MOPAC 23.2.5 source (openmopac/mopac, Apache-2.0, commit 5bbea09). No MOPAC binary and no Fortran compiler in this image.
COPY mopac-src /workspace/mopac-src
RUN mkdir -p /workspace/solver
# Example inputs with reference outputs (named after the area they belong to; FORCE examples are force_*, d-element examples d_*, configuration-interaction examples ci_*).
COPY examples /workspace/examples
