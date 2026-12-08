# Separate verifier container: root supervisor + unprivileged evaluser (uid 61873) worker.
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates procps \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "numpy==1.26.4" "scipy==1.14.1"

RUN useradd --uid 61873 --user-group --no-create-home --shell /usr/sbin/nologin evaluser

RUN mkdir -p /app/data /tests /logs/verifier

COPY test.sh verify.py worker.py public_model.py manifest.json /tests/
COPY private/ /tests/private/
COPY public_data/ /app/data/

RUN chown -R root:root /tests /app/data /logs/verifier \
 && chmod 0755 /app /tests \
 && chmod -R a+rX,a-w /app/data \
 && chmod 0700 /logs/verifier /tests/test.sh /tests/verify.py \
 && chmod 0600 /tests/manifest.json \
 && chmod 0644 /tests/worker.py /tests/public_model.py \
 && chmod -R go-rwx /tests/private \
 && chmod 0700 /tests/private

WORKDIR /tests
ENV PATH="/opt/conda/bin:${PATH}"
ENV OMP_NUM_THREADS=4
