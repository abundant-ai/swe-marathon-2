FROM python:3.11-slim
# Same tools as the grading container (tests/Dockerfile): Python, numpy and scipy; no C or Fortran compiler.
RUN pip install --no-cache-dir numpy==1.26.4 scipy==1.13.1
WORKDIR /workspace
# The original program's parameter tables (JSON). Neither the MOPAC source nor a MOPAC binary is in this image.
COPY params /workspace/params
# The interface contract and the description of every kind of job.
COPY docs /workspace/docs
RUN mkdir -p /workspace/solver
# Example inputs with reference outputs (named after the area they belong to; FORCE examples are force_*, d-element examples d_*, configuration-interaction examples ci_*).
COPY examples /workspace/examples
