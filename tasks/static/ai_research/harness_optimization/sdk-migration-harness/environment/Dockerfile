# The working machine: Python 3.12 with wharfline 3.0 installed and 2.x in /opt/wharfline2, the
# pinned model served on the CPU by llama.cpp, the staging cell, and the migration agent.
# x86-64 only: the llama.cpp build and the wheels below are pinned for linux/amd64. The base image
# is pinned by digest; Debian's own packages come from its current stable archive, so that
# security updates reach the image.
ARG BASE=python:3.12-slim-trixie@sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217
FROM ${BASE}

RUN test "$(uname -m)" = x86_64 || { echo "this image is built for x86-64 only" >&2; exit 1; }
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends libgomp1 libcurl4t64 \
       ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# llama.cpp b12556 (commit 50518b64), the release's Linux x64 CPU build. Only the AVX2/FMA CPU
# kernels are kept, so every x86 host runs the same arithmetic.
ADD --checksum=sha256:1a573b6089d29c9048eefe8497dd40cac4115400f223d33f2a71e506bf6d5b18 \
    https://github.com/ggml-org/llama.cpp/releases/download/b12556/llama-b12556-bin-ubuntu-x64.tar.gz \
    /tmp/llama.tar.gz
RUN set -eu; \
    mkdir -p /tmp/llama /opt/llama; \
    tar -xzf /tmp/llama.tar.gz -C /tmp/llama --no-same-owner; \
    server=$(find /tmp/llama -type f -name llama-server | head -n 1); \
    test -n "$server"; \
    dir=$(dirname "$server"); \
    cp "$server" /opt/llama/; \
    find "$dir" -maxdepth 1 -name 'lib*.so*' -exec cp -P {} /opt/llama/ \; ; \
    if [ -f /opt/llama/libggml-cpu-haswell.so ]; then \
      find /opt/llama -name 'libggml-cpu-*.so' ! -name 'libggml-cpu-haswell.so' -delete; \
    fi; \
    rm -rf /tmp/llama /tmp/llama.tar.gz; \
    chown -R root:root /opt/llama; chmod -R a+rX,go-w /opt/llama; \
    if LD_LIBRARY_PATH=/opt/llama ldd /opt/llama/llama-server | grep 'not found'; then exit 1; fi; \
    LD_LIBRARY_PATH=/opt/llama /opt/llama/llama-server --version

# Qwen2.5-Coder-1.5B-Instruct, Q4_K_M GGUF, at a fixed revision of the publisher's repository.
ADD --checksum=sha256:cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046 \
    https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/f86cb2c1fa58255f8052cc32aeede1b7482d4361/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf \
    /opt/worker/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf
ADD --checksum=sha256:832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e \
    https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/f86cb2c1fa58255f8052cc32aeede1b7482d4361/LICENSE \
    /opt/worker/LICENSE

# Python libraries, pinned by hash; wharfline 3.0 into the main interpreter, 2.x into its own venv.
COPY requirements.txt requirements-2x.txt /tmp/
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: \
        -r /tmp/requirements.txt \
    && python3 -m venv /opt/wharfline2 \
    && /opt/wharfline2/bin/pip install --no-cache-dir --no-deps --require-hashes \
        --only-binary=:all: -r /tmp/requirements-2x.txt \
    && rm /tmp/requirements.txt /tmp/requirements-2x.txt
COPY sdk/ /app/sdk/
RUN cp -R /app/sdk/wharfline-3.0/wharfline /usr/local/lib/python3.12/site-packages/wharfline \
    && cp -R /app/sdk/wharfline-2.9/wharfline /opt/wharfline2/lib/python3.12/site-packages/wharfline \
    && python3 -c "import wharfline; assert wharfline.__version__ == '3.0.2'" \
    && /opt/wharfline2/bin/python -c "import wharfline; assert wharfline.__version__ == '2.9.4'"

COPY staging/ /app/staging/
COPY QUOTA.md quota.json RUNTIME.md worker.lock.json /app/
COPY worker/broker.py /opt/worker/broker.py
COPY worker/worker-serve /usr/local/bin/worker-serve
COPY hooks/agent-handover /usr/local/lib/handover/agent-handover
COPY agent/ /app/agent/

# Root runs programs by name from its PATH after the work ends, so nothing on that PATH, and none
# of its directories, may be writable by another user. The working user is `dev`.
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 TZ=UTC
# The staging cell's contract checks are readable by root only; its server (started by root
# when the machine is set up) runs the patched services as the `cell` user.
RUN useradd --create-home --shell /bin/bash dev \
    && useradd --system --user-group --no-create-home --shell /usr/sbin/nologin cell \
    && ln -s /app/staging/bin/stagectl /usr/local/bin/stagectl \
    && ln -s /app/staging/bin/stagecell-serve /usr/local/bin/stagecell-serve \
    && chown -R root:root /app /opt/worker /usr/local/lib/handover \
    && chmod -R a+rX,go-w /app /opt/worker \
    && chmod 0755 /usr/local/bin/worker-serve /app/staging/bin/stagectl \
       /app/staging/bin/stagecell-serve \
    && chmod -R go-rwx /app/staging/cell \
    && mkdir -p /var/lib/stagecell && chmod 0711 /var/lib/stagecell \
    && chmod 0700 /usr/local/lib/handover /usr/local/lib/handover/agent-handover \
    && chown -R dev:dev /app/agent \
    && mkdir -p /var/lib/agent-handover && chmod 0755 /var/lib/agent-handover \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app
