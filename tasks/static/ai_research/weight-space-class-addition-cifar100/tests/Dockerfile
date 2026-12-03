# Verifier: CPU only, no network. Runs the submitted editor through the protocol as an unprivileged user and
# tests the saved weights itself. The protocol is world-readable; the data, the reference and the grader are
# root-only.
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends procps iptables && rm -rf /var/lib/apt/lists/*
RUN pip install numpy==2.2.6 torch==2.15.0
COPY protocol.py /opt/protocol/protocol.py
COPY verify.py reference.json test.sh /tests/
COPY private /tests/private
RUN chmod -R a+rX /opt/protocol && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh && mkdir -p /logs/verifier
WORKDIR /app
