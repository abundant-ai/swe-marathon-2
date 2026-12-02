# Verifier: CPU only, no network. Loads each weight file into the task's network and scores it in float64.
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends procps iptables && rm -rf /var/lib/apt/lists/*
RUN pip install numpy==2.2.6 safetensors==0.5.3 \
 && pip install --extra-index-url https://download.pytorch.org/whl/cpu torch==2.15.0+cpu
COPY grade.py check_submission.py model.py spec.json /verifier/
COPY private /verifier/private
COPY test.sh /tests/test.sh
RUN chmod -R go-rwx /verifier /tests && chmod 0700 /tests/test.sh && mkdir -p /logs/verifier
WORKDIR /app
