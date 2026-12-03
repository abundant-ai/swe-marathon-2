# syntax=docker/dockerfile:1.7
# The working machine for Portreeve: Python 3.12 with grpcio and PyYAML, Go 1.27.3 with an offline
# module cache (go-control-plane, the Gateway API types and their dependencies), the official Envoy
# 1.40.2 binary the proxies run, the integration lab and its recordings, the Envoy Gateway v1.10 and
# Gateway API v1.6.1 documentation, Portreeve's own documents, and the vendor sandbox, which runs the
# Envoy Gateway v1.10.0 release under its own user. Every fetched file is pinned by its sha256 or, for
# documentation, by its commit and a digest of the file list.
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
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends iproute2 procps \
    && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:1d64506e25c1844f146162ddb2ece7010fa4e784faddb40a079021491f1f03cc \
    https://github.com/envoyproxy/envoy/releases/download/v1.40.2/envoy-1.40.2-linux-x86_64 /opt/envoy/bin/envoy
RUN chmod 0755 /opt/envoy/bin/envoy && /opt/envoy/bin/envoy --version

# Envoy Gateway v1.10.0 as released (linux amd64); only the envoy-gateway program is kept.
FROM base AS egref
ADD --checksum=sha256:313a92e629861ccdee71335571366fbe62b50800a3b48bd291306fb0d8d4ea8c \
    https://github.com/envoyproxy/gateway/releases/download/v1.10.0/envoy-gateway_v1.10.0_linux_amd64.tar.gz /tmp/eg.tar.gz
RUN mkdir -p /tmp/eg /opt/egref/bin \
    && tar -xzf /tmp/eg.tar.gz -C /tmp/eg --no-same-owner \
    && bin=$(find /tmp/eg -type f -name envoy-gateway | head -n 1) \
    && test -n "$bin" \
    && cp "$bin" /opt/egref/bin/envoy-gateway \
    && chmod 0755 /opt/egref/bin/envoy-gateway \
    && /opt/egref/bin/envoy-gateway version \
    && rm -rf /tmp/eg /tmp/eg.tar.gz

# The documentation, at pinned commits.
FROM base AS docs
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY build/fetch_docs.py /build/fetch_docs.py
RUN python3 /build/fetch_docs.py /docs
ADD --checksum=sha256:c3cdee42c9224968d2d3174da16cdb3260711b15355be651fe7b25031e4006b5 \
    https://github.com/envoyproxy/gateway/releases/download/v1.10.0/envoy-gateway-crds.yaml /docs/crds/envoy-gateway-crds.yaml
ADD --checksum=sha256:24d931f22abd8e40c973264319ead7cfa09d0fb7716b7ab1ee2ff174cb063a73 \
    https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.6.1/standard-install.yaml /docs/crds/gateway-api-standard-install.yaml
ADD --checksum=sha256:d7fa77650e4ef28fca0411536fcb5e237deb4d50301cfded3be49d9a1b7bbd02 \
    https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.6.1/experimental-install.yaml /docs/crds/gateway-api-experimental-install.yaml

# Go 1.27.3 and the module cache. The pinned modules' go.sum hashes are checked, the cache must not
# hold any version of github.com/envoyproxy/gateway, and the seed module builds offline.
FROM base AS gotool
ADD --checksum=sha256:65efbc80fdc1fa2cd2631cad5b481777a68e8725f34e89f50fc6ac714e379b40 \
    https://go.dev/dl/go1.27.3.linux-amd64.tar.gz /tmp/go.tar.gz
RUN tar -C /usr/local -xzf /tmp/go.tar.gz && rm /tmp/go.tar.gz
ENV PATH=/usr/local/go/bin:$PATH GOMODCACHE=/opt/gomod GOTOOLCHAIN=local GOFLAGS=-mod=mod
COPY build/go-modules/ /opt/go-modules/
RUN cd /opt/go-modules \
    && for try in 1 2 3 4 5; do go mod tidy && break; if [ "$try" = 5 ]; then exit 1; fi; sleep $((try * 15)); done \
    && grep -qx 'github.com/envoyproxy/go-control-plane/envoy v1.40.0 h1:G4dcl8KE/HVPnZ25BBdvGZWi8JjyeBfQSvm95U5P1Qc=' go.sum \
    && grep -qx 'github.com/envoyproxy/go-control-plane v0.14.1-0.20260927022543-fc8912c55e30 h1:ht9upD0eVLvyx/Ja/JQ7PJB7IYFSWb4wSHt/0r4F44o=' go.sum \
    && grep -qx 'sigs.k8s.io/gateway-api v1.6.1 h1:mock6phZbI6rvZerwrVNk7hVNymQgHo+6sJ81Ia7ftY=' go.sum \
    && go mod download all \
    && GOPROXY=off GOSUMDB=off go build -o /dev/null . \
    && if ls /opt/gomod/github.com/envoyproxy 2>/dev/null | grep -q '^gateway'; then echo "the module cache holds envoyproxy/gateway" >&2; exit 1; fi \
    && if ls /opt/gomod/cache/download/github.com/envoyproxy 2>/dev/null | grep -q '^gateway'; then echo "the module cache holds envoyproxy/gateway" >&2; exit 1; fi

# The visible recordings: the docs-based worlds, each played three times against Envoy Gateway
# through the lab, kept where the runs agree.
FROM base AS recordings
COPY --from=egref /opt/egref/bin/envoy-gateway /opt/egref/bin/envoy-gateway
COPY lab/portlab/ /opt/lab/portlab/
COPY refgate/adapter/ /opt/egref/adapter/
COPY lab/worlds/ /src/worlds/
RUN cd /opt/lab && python3 -B -m portlab.recorder /src/worlds /out/recordings --replays 3 \
        --adapter /opt/egref/adapter/portreeve_eg.py --eg-bin /opt/egref/bin/envoy-gateway

FROM base
COPY --from=gotool /usr/local/go /usr/local/go
COPY --from=gotool /opt/gomod /opt/gomod
COPY --from=gotool /opt/go-modules /opt/go-modules
COPY --from=egref /opt/egref/bin/envoy-gateway /opt/egref/bin/envoy-gateway
COPY --from=docs /docs/ /app/docs/
COPY --from=recordings /out/recordings/ /app/docs/recordings/
COPY docs/portreeve/ /app/docs/portreeve/
COPY lab/portlab/ /opt/lab/portlab/
COPY lab/bin/lab /usr/local/bin/lab
COPY refgate/egsandbox /usr/local/bin/egsandbox
COPY refgate/adapter/ /opt/egref/adapter/
COPY refgate/refgate.py /usr/local/lib/refgate/refgate.py
COPY collect/ /usr/local/lib/refgate/
COPY portreeve/start.sh /app/portreeve/start.sh

# `dev` works in /app/portreeve; everything else under /app is read-only. The sandbox's reference runs
# as `egref`, its proxies as `egenvoy` and its backends as `labecho`; the reference's files belong to
# `egref` alone. Root runs programs by name from its PATH when the work ends, so no directory on that
# PATH, nothing in one and none of their parents may be writable by another user; the last step
# checks it.
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    GOMODCACHE=/opt/gomod GOPROXY=off GOSUMDB=off GOFLAGS=-mod=mod GOTOOLCHAIN=local
RUN useradd --create-home --shell /bin/bash dev \
    && useradd --system --no-create-home --shell /usr/sbin/nologin egref \
    && useradd --system --no-create-home --shell /usr/sbin/nologin egenvoy \
    && useradd --system --no-create-home --shell /usr/sbin/nologin labecho \
    && chown -R root:root /app/docs /opt/lab /usr/local/lib/refgate /opt/go-modules /usr/local/go \
    && chmod -R a+rX,go-w /app/docs /opt/lab /opt/go-modules /usr/local/go \
    && chmod 0755 /usr/local/bin/lab /usr/local/bin/egsandbox \
    && chmod 0700 /usr/local/lib/refgate && chmod 0700 /usr/local/lib/refgate/* \
    && chown -R egref:egref /opt/egref && chmod -R go-rwx /opt/egref \
    && chown -R dev:dev /opt/gomod /app/portreeve && chmod 0755 /app/portreeve/start.sh \
    && mkdir -p -m 0711 /var/lib/refgate && mkdir -p -m 0700 /var/lib/refgate/snap \
    && su dev -s /bin/sh -c 'export PATH=/usr/local/go/bin:/usr/bin:/bin GOCACHE=/home/dev/.cache/go-build; cd /opt/go-modules && go build -o /dev/null .' \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app/portreeve
