FROM python:3.12-slim-trixie@sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217 AS packed-runtime
ARG PACKED_OFFLINE_WHEELS=0
COPY install_wheels.py wheel-sources.json /tmp/packed-deps/
RUN --mount=type=cache,id=packedlm-cp312-linux-amd64-v1,sharing=locked,target=/var/cache/packedlm python3 /tmp/packed-deps/install_wheels.py --cache /var/cache/packedlm --offline "$PACKED_OFFLINE_WHEELS"

FROM packed-runtime AS grader
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap util-linux && rm -rf /var/lib/apt/lists/*
COPY packedlm/ /usr/local/lib/python3.12/site-packages/packedlm/
RUN useradd --no-create-home --shell /usr/sbin/nologin converter && install -d -m 0700 /logs/verifier /tests /var/lib/packed-handover
COPY verify.py reference.py jobs.py assessment.py boundary.py bootstrap.py entry.py test.sh /tests/
COPY private/suite.json /tests/private/suite.json
RUN chmod -R go-rwx /tests && chmod 0444 /tests/bootstrap.py && chmod 0700 /tests/test.sh
WORKDIR /tests
ENV PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
