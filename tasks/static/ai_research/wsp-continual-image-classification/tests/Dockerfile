# Separate verifier container: same PyTorch/CUDA runtime as the agent image,
# with unprivileged evaluser (uid 61873) for candidate execution and root-owned
# private evaluation fixtures inaccessible to evaluser.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates procps \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "numpy==1.26.4" "scipy==1.14.1"

RUN useradd --uid 61873 --user-group --no-create-home --shell /usr/sbin/nologin evaluser

RUN mkdir -p /app/data /tests /tests/private /logs/verifier

COPY public_data/ /app/data/
COPY test.sh verify.py worker.py public_model.py public_stream_types.py manifest.json /tests/
COPY private/ /tests/private/

RUN chown -R root:root /app/data /tests /logs/verifier \
 && chmod -R a+rX,a-w /app/data \
 && chmod 0755 /app /tests \
 && chmod 0700 /logs/verifier \
 && chmod -R go-rwx /tests/private \
 && chmod 0700 /tests/test.sh /tests/verify.py \
 && chmod 0600 /tests/manifest.json \
 && chmod 0644 /tests/worker.py /tests/public_model.py /tests/public_stream_types.py

WORKDIR /app
ENV PATH="/opt/conda/bin:${PATH}"
ENV PYTHONPATH="/app:/tests:${PYTHONPATH:-}"
ENV OMP_NUM_THREADS=4
