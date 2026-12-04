# Separate verifier container: same PyTorch/CUDA runtime as the agent image,
# plus the grading script and private evaluation fixtures readable by root only.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates procps \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "numpy==1.26.4" "scipy==1.14.1"

RUN mkdir -p /app /tests /logs/verifier

COPY test.sh verify.py manifest.json /tests/
COPY private/ /tests/private/

RUN chown -R root:root /tests \
 && chmod -R go-rwx /tests \
 && chmod 0700 /tests/test.sh \
 && chmod 0755 /app

WORKDIR /app
ENV PATH="/opt/conda/bin:${PATH}"
ENV PYTHONPATH="/app:/tests:${PYTHONPATH:-}"
ENV OMP_NUM_THREADS=4
