FROM python:3.12-slim-trixie@sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217 AS packed-runtime
ARG PACKED_OFFLINE_WHEELS=0
COPY install_wheels.py wheel-sources.json /tmp/packed-deps/
RUN --mount=type=cache,id=packedlm-cp312-linux-amd64-v1,sharing=locked,target=/var/cache/packedlm python3 /tmp/packed-deps/install_wheels.py --cache /var/cache/packedlm --offline "$PACKED_OFFLINE_WHEELS"

FROM packed-runtime AS agent
WORKDIR /app
COPY packedlm/ /usr/local/lib/python3.12/site-packages/packedlm/
COPY workshop.py RECOVERY.md /app/
COPY submission/ /app/submission/
COPY collect.py /usr/local/lib/packed-collect.py
RUN useradd --create-home --shell /bin/sh operator && chown -R operator:operator /app/submission && install -d -m 0700 /var/lib/packed-handover
ENV PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
