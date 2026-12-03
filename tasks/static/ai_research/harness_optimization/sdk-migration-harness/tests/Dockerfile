# The rollout machine: the same Python, SDKs, model and model server as the working machine, the
# rest of the fleet with its recorded scenarios, and the code that runs and checks the PRs.
# x86-64 only, like the working machine.
ARG BASE=python:3.12-slim-trixie@sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217
FROM ${BASE}

RUN test "$(uname -m)" = x86_64 || { echo "this image is built for x86-64 only" >&2; exit 1; }
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends libgomp1 libcurl4t64 \
       ca-certificates \
    && rm -rf /var/lib/apt/lists/*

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

ADD --checksum=sha256:cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046 \
    https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/f86cb2c1fa58255f8052cc32aeede1b7482d4361/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf \
    /opt/worker/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf

COPY requirements.txt requirements-2x.txt /tmp/
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: \
        -r /tmp/requirements.txt \
    && python3 -m venv /opt/wharfline2 \
    && /opt/wharfline2/bin/pip install --no-cache-dir --no-deps --require-hashes \
        --only-binary=:all: -r /tmp/requirements-2x.txt \
    && rm /tmp/requirements.txt /tmp/requirements-2x.txt

# What the agent sees at /app while it runs (except /app/agent, which is the hand-over).
COPY app/ /app/
RUN cp -R /app/sdk/wharfline-3.0/wharfline /usr/local/lib/python3.12/site-packages/wharfline \
    && cp -R /app/sdk/wharfline-2.9/wharfline /opt/wharfline2/lib/python3.12/site-packages/wharfline \
    && python3 -c "import wharfline; assert wharfline.__version__ == '3.0.2'" \
    && /opt/wharfline2/bin/python -c "import wharfline; assert wharfline.__version__ == '2.9.4'"

COPY . /tests/
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 TZ=UTC
# The agent runs as mig1 or mig2 (group `agents`), each PR's service as svc1 or svc2. Only the
# agents' users may read the agent, the SDK sources, wharfline 2.x and the staging services; the
# services see wharfline 3.0 and nothing else of the machine's Python code.
RUN rm -rf /tests/app \
    && groupadd --system agents \
    && for user in mig1 mig2; do useradd --system --user-group --groups agents \
         --no-create-home --shell /usr/sbin/nologin "$user"; done \
    && for user in svc1 svc2; do useradd --system --user-group --no-create-home \
         --shell /usr/sbin/nologin "$user"; done \
    && mkdir -p /logs/verifier /var/lib/grade /var/lib/agent-handover /app \
    && chown -R root:root /tests /app /opt/worker \
    && chmod -R a+rX,go-w /app /opt/worker /tests/verifier /tests/starter \
    && chown -R root:agents /app/sdk /app/staging /opt/wharfline2 \
    && chmod -R o-rwx /app/sdk /app/staging /opt/wharfline2 \
    && chmod -R go-rwx /app/staging/cell \
    && chmod 0711 /tests /var/lib/grade \
    && chmod 0644 /tests/verify.py /tests/quota.json /tests/worker.lock.json \
    && chmod 0755 /tests/test.sh \
    && chmod -R go-rwx /tests/private \
    && chmod 0700 /logs/verifier \
    && test -n "$(ls /tests/private/cases/*.json)" \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /tests
