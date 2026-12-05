# Separate verifier container: same PyTorch/CUDA runtime as the agent image.
# Public inputs live read-only under /app/data; private eval fixtures and the root
# supervisor live under /tests with root-only permissions; candidate code executes
# strictly inside an unprivileged `evaluser` (uid 61873) subprocess worker.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates procps \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "numpy==1.26.4" "scipy==1.14.1"

RUN useradd --uid 61873 --user-group --no-create-home --shell /usr/sbin/nologin evaluser \
 && mkdir -p /app /app/data /tests /tests/private /logs/verifier

COPY public_data/ /app/data/
COPY test.sh verify.py worker.py public_model.py manifest.json /tests/
COPY private/ /tests/private/

RUN chown -R root:root /app /tests /logs/verifier \
 && chmod 0755 /app /tests \
 && chmod -R a+rX,a-w /app/data \
 && chmod 0700 /tests/test.sh /tests/verify.py /tests/private /logs/verifier \
 && chmod 0600 /tests/manifest.json \
 && find /tests/private -type f -exec chmod 0600 {} + \
 && chmod 0644 /tests/worker.py /tests/public_model.py

WORKDIR /tests
ENV PATH="/opt/conda/bin:${PATH}"
ENV OMP_NUM_THREADS=4
