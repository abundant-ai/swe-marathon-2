# Verifier image: the candidate's environment without PROJ, the recorded tests and the verifier.
# Build context: this folder. TESTS_IMAGE can name a local image holding /data/proj-tests instead
# of the published dataset (local testing of the harvest).
ARG TESTS_IMAGE=tests

# The tests, at a fixed revision of the dataset.
FROM python:3.13-slim AS tests
ARG DATASET=AdnanElAssadi/proj-rebuild-tests
ARG DATASET_REVISION=f40758f1fde599d5723cd6744db379a396228636
RUN pip install --no-cache-dir huggingface_hub==2.4.0 hf_xet==1.8.0 \
    && python -c "from huggingface_hub import snapshot_download; \
snapshot_download('$DATASET', repo_type='dataset', revision='$DATASET_REVISION', local_dir='/dl')" \
    && mkdir -p /data && cat /dl/dataset.tar.[0-9]* | tar xf - -C /data \
    && mv /data/dataset /data/proj-tests && rm -rf /dl

FROM ${TESTS_IMAGE} AS dataset

# Same base and packages as environment/Dockerfile, so compile.sh builds the same way; PROJ's
# programs and data are not installed.
FROM ubuntu@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake ninja-build pkg-config python3 python3-dev python3-venv python3-numpy \
        golang-go rustc cargo sqlite3 libsqlite3-dev libtiff-dev zlib1g-dev \
        git ripgrep jq less procps file unzip xz-utils bzip2 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home dev \
    && mkdir -p /app/rebuild
COPY --from=dataset /data/ /data/
COPY test.sh verify.py step.json proj-api.c /tests/
COPY verifier/ /tests/verifier/
RUN chmod -R go-rwx /tests /data && chmod 700 /tests/test.sh
WORKDIR /app
