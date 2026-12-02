FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1 AS base
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 JAX_PLATFORMS=cpu JAX_ENABLE_X64=0
RUN apt-get update && apt-get install -y --no-install-recommends util-linux procps \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/requirements.txt
RUN pip install -r /opt/requirements.txt && rm /opt/requirements.txt

FROM base AS recorder
COPY private/ /private/
COPY harness/ /opt/harness/
RUN PYTHONPATH=/private/engine:/private python /private/record.py /opt/harness /recorded

FROM base
RUN useradd --uid 10003 --system --no-create-home player
COPY harness/ /opt/harness/
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY --from=recorder /recorded/ /tests/recorded/
RUN mkdir -p /app/game /logs/verifier /work \
    && chown -R root:root /tests /opt/harness && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/harness
WORKDIR /
