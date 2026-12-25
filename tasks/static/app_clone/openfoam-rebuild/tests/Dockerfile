# Verifier image: the candidate's tools without OpenFOAM, the recorded tests, and the verifier.
# Build context: this folder.

# The tests, at a fixed revision of the dataset.
# Fetch plain git files (records/, tests.jsonl, metadata) via a single shallow git fetch with
# GIT_LFS_SKIP_SMUDGE=1, then materialize all LFS/Xet blobs directly from Xet CAS in resumable
# batches via fetch_dataset.py (avoiding ~86k per-file /resolve/ HEAD requests that hit HF 429/504).
FROM python:3.13-slim AS tests
ARG DATASET=AdnanElAssadi/openfoam-rebuild-tests
ARG DATASET_REVISION=d964394fb9767d35db436d547de6114b425ae90e
COPY fetch_dataset.py /tmp/fetch_dataset.py
RUN for attempt in 1 2 3 4 5; do \
        if apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 update \
            && apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 install -y --fix-missing --no-install-recommends \
                git ca-certificates; then \
            break; \
        fi; \
        if [ "$attempt" -eq 5 ]; then exit 1; fi; \
        sleep $((attempt * 5)); \
    done \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --retries 5 --timeout 60 huggingface_hub==2.4.0 hf_xet==1.8.0 \
    && for attempt in 1 2 3 4 5; do \
        rm -rf /data/openfoam-tests && mkdir -p /data/openfoam-tests \
        && if (cd /data/openfoam-tests \
            && git init -q \
            && git remote add origin "https://huggingface.co/datasets/$DATASET" \
            && env GIT_LFS_SKIP_SMUDGE=1 GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=60 \
                timeout -k 10 300 git fetch --depth 1 origin "$DATASET_REVISION" \
            && env GIT_LFS_SKIP_SMUDGE=1 git checkout -q FETCH_HEAD); then \
            rm -rf /data/openfoam-tests/.git; \
            break; \
        fi; \
        if [ "$attempt" -eq 5 ]; then exit 1; fi; \
        sleep $((attempt * 10)); \
    done \
    && env DATASET="$DATASET" DATASET_REVISION="$DATASET_REVISION" DATASET_DIR=/data/openfoam-tests \
        python3 /tmp/fetch_dataset.py \
    && rm -rf /data/openfoam-tests/.cache /tmp/fetch_dataset.py

# Same packages as the candidate's environment (environment/Dockerfile), so compile.sh builds the
# same way; OpenFOAM itself is not installed.
FROM ubuntu:26.04
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN for attempt in 1 2 3 4 5; do \
        if apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 update \
            && apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 install -y --fix-missing --no-install-recommends \
                build-essential cmake python3 python-is-python3 golang-go rustc cargo \
                flex libfl-dev bison libcgal-dev zlib1g-dev libopenmpi-dev openmpi-bin libreadline-dev libncurses-dev \
                libscotch-dev libptscotch-dev libfftw3-dev libgmp-dev libmpfr-dev libmetis-dev \
                libboost-system-dev libboost-thread-dev \
                m4 perl bc gnuplot-nox unzip xz-utils bzip2 git ripgrep jq less procps ca-certificates \
                python3-numpy; then \
            break; \
        fi; \
        if [ "$attempt" -eq 5 ]; then exit 1; fi; \
        sleep $((attempt * 5)); \
    done \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf bash /bin/sh \
    && useradd -M --uid 10001 -d /nonexistent -s /usr/sbin/nologin dev \
    && for i in $(seq 0 63); do \
        uid=$((10100 + i)); \
        groupadd -g "$uid" "worker$i" \
        && useradd -M -N -u "$uid" -g "$uid" -d /nonexistent -s /usr/sbin/nologin "worker$i" || exit 1; \
    done \
    && mkdir -p /app/rebuild
COPY --from=tests /data/ /data/
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
RUN chmod -R go-rwx /tests /data && chmod 700 /tests/test.sh
WORKDIR /app
