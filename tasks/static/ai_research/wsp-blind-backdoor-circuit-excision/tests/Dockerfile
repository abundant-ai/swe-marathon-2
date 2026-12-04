# Separate verifier container: same PyTorch/CUDA runtime as the agent image,
# with unprivileged evaluser (uid 61873) for isolated candidate execution and
# private evaluation fixtures readable by root only.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates procps \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "numpy==1.26.4" "scipy==1.14.1"

RUN useradd --uid 61873 --user-group --no-create-home --shell /usr/sbin/nologin evaluser

RUN mkdir -p /app/data /tests/private /logs/verifier /var/lib/wsp-eval

COPY public_data/ /app/data/
COPY test.sh verify.py worker.py public_model.py manifest.json /tests/
COPY private/ /tests/private/

RUN chown -R root:root /tests /app/data /logs/verifier /var/lib/wsp-eval \
 && chmod 0755 /app /tests \
 && chmod 0644 /tests/worker.py /tests/public_model.py \
 && chmod 0700 /tests/test.sh /tests/verify.py /tests/private /logs/verifier \
 && chmod 0600 /tests/manifest.json \
 && chmod -R go-rwx /tests/private \
 && chmod -R a+rX,a-w /app/data \
 && chmod 0711 /var/lib/wsp-eval

WORKDIR /app
ENV PATH="/opt/conda/bin:${PATH}"
ENV OMP_NUM_THREADS=4
