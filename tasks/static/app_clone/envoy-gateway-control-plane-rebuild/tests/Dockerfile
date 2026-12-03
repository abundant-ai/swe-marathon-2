# syntax=docker/dockerfile:1.7
# The checking machine: the same Python 3.12, grpcio, PyYAML and Envoy 1.40.2 as the working machine
# (a delivered Portreeve runs here, as the user `app`), the lab, the checking program, the private
# worlds, and the reference record. The record is made while this image is built: every private world
# is played against the Envoy Gateway v1.10.0 release through the lab (record.py). The release
# program is kept under /tests, readable by root alone, and is installed only into the reference
# solution's tree, which carries the reference seal.
ARG BASE=python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2

FROM ${BASE} AS base
ADD --checksum=sha256:a1a72d19c0ab84b4b73b6c47eeaade76d84b1973a51593ff1160a73df33d03d9 \
    https://files.pythonhosted.org/packages/00/8d/74a8649d2787dae0a661855cdf09a8e2238fa741689bb368ca1b4f6d5b6f/grpcio-1.85.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl /tmp/wheels/grpcio-1.85.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl
ADD --checksum=sha256:ba1cc08a7ccde2d2ec775841541641e4548226580ab850948cbfda66a1befcdc \
    https://files.pythonhosted.org/packages/8b/9d/b3589d3877982d4f2329302ef98a8026e7f4443c765c46cfecc8858c6b4b/pyyaml-6.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl /tmp/wheels/pyyaml-6.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl
ADD --checksum=sha256:481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8 \
    https://files.pythonhosted.org/packages/49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl /tmp/wheels/typing_extensions-4.16.0-py3-none-any.whl
RUN python3 -m pip install --no-cache-dir --no-index --no-deps /tmp/wheels/*.whl \
    && rm -rf /tmp/wheels \
    && python3 -c "import grpc, yaml"
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends procps \
    && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:1d64506e25c1844f146162ddb2ece7010fa4e784faddb40a079021491f1f03cc \
    https://github.com/envoyproxy/envoy/releases/download/v1.40.2/envoy-1.40.2-linux-x86_64 /opt/envoy/bin/envoy
RUN chmod 0755 /opt/envoy/bin/envoy && /opt/envoy/bin/envoy --version
COPY lab/portlab/ /opt/lab/portlab/

# The reference record: five runs of every private world, from a fresh Envoy Gateway each time.
FROM base AS record
ADD --checksum=sha256:313a92e629861ccdee71335571366fbe62b50800a3b48bd291306fb0d8d4ea8c \
    https://github.com/envoyproxy/gateway/releases/download/v1.10.0/envoy-gateway_v1.10.0_linux_amd64.tar.gz /tmp/eg.tar.gz
RUN mkdir -p /tmp/eg /record/egref \
    && tar -xzf /tmp/eg.tar.gz -C /tmp/eg --no-same-owner \
    && bin=$(find /tmp/eg -type f -name envoy-gateway | head -n 1) \
    && test -n "$bin" \
    && cp "$bin" /record/egref/envoy-gateway && chmod 0755 /record/egref/envoy-gateway \
    && rm -rf /tmp/eg /tmp/eg.tar.gz
COPY adapter/ /record/adapter/
COPY record.py /record/record.py
COPY private/ /record/private/
RUN python3 -B /record/record.py /record/private/plan.json /record/adapter/portreeve_eg.py \
        /record/egref/envoy-gateway /record/gold.json /record/gold-meta.json

# The checking machine. Root runs programs by name from its PATH while the check works and after it,
# so no directory on that PATH, nothing in one and none of their parents may be writable by another
# user; the last step checks it.
FROM base
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
COPY test.sh verify.py score.py /tests/
COPY private/worlds/ /tests/private/worlds/
COPY --from=record /record/gold.json /record/gold-meta.json /tests/private/
COPY --from=record /record/egref/envoy-gateway /tests/reference/envoy-gateway
RUN useradd --system --no-create-home --shell /bin/sh app \
    && useradd --system --no-create-home --shell /usr/sbin/nologin envoy \
    && useradd --system --no-create-home --shell /usr/sbin/nologin labecho \
    && mkdir -p /app /var/lib/refgate/snap /logs/verifier /work /run/egsandbox \
    && chown -R root:root /tests /opt/lab && chmod -R go-rwx /tests && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /opt/lab \
    && chmod 0711 /work \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /
