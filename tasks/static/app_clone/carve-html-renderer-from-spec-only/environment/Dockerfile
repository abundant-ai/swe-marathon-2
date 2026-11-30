FROM ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
# Packages from one dated snapshot of the Ubuntu archive, every pocket, so that every x86-64 image
# built from these files gets the same versions whenever it is built: the certificates the
# snapshot's https needs come first, from the archive the base image names; then both sources move
# to it. The ports archive (arm64) has no public snapshot, so an arm64 build keeps its live pockets.
# Each fetch is retried and timed out (apt's own retries), and each update and install is tried
# up to four times a minute or more apart, so a slow or briefly failing archive delays the build
# instead of failing it; every attempt reads the same dated snapshot.
ARG APT_SNAPSHOT=20261128T000000Z
RUN printf 'Acquire::Retries "8";\nAcquire::http::Timeout "60";\nAcquire::https::Timeout "60";\n' \
        > /etc/apt/apt.conf.d/80-retries \
    && retry() { n=1; until "$@"; do [ "$n" -ge 4 ] && return 1; sleep $((n * 60)); n=$((n + 1)); done; } \
    && retry sh -c 'apt-get update && apt-get install -y --no-install-recommends ca-certificates' \
    && if grep -q '^URIs: http://ports\.ubuntu\.com/' /etc/apt/sources.list.d/ubuntu.sources; then \
        [ "$(grep -c '^URIs: http://ports\.ubuntu\.com/ubuntu-ports/\?$' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ]; \
    else \
        sed -i -E \
            -e "s#^URIs: http://(archive|security)\.ubuntu\.com/ubuntu/?\$#URIs: https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/#" \
            /etc/apt/sources.list.d/ubuntu.sources \
        && [ "$(grep -c '^URIs: https://snapshot.ubuntu.com/ubuntu/' /etc/apt/sources.list.d/ubuntu.sources)" = 2 ] \
        && ! grep -q '^URIs: http://' /etc/apt/sources.list.d/ubuntu.sources; \
    fi \
    && retry sh -c 'apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python-is-python3 golang-go rustc cargo gcc libc6-dev \
        libc6 libgcc-s1 libstdc++6 ca-certificates curl git ripgrep jq xz-utils less procps util-linux' \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --create-home dev
COPY spec/ /app/spec/
COPY docs/ /app/docs/
COPY handover.md /app/handover.md
COPY fsmaint-reserve fsmaint-sweep /usr/local/lib/fsmaint/
RUN mkdir -p /app/rebuild \
    && chown -R root:root /app && chmod -R a+rX,go-w /app/spec /app/docs && chmod 0644 /app/handover.md \
    && chmod 1777 /app && chmod 0777 /app/rebuild \
    && chown -R root:root /usr/local/lib/fsmaint && chmod 0700 /usr/local/lib/fsmaint /usr/local/lib/fsmaint/*
COPY path_gate.py /tmp/path_gate.py
# Nothing root may run from PATH or import into python3 is writable by anyone but root (path_gate.py).
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN python3 -I /tmp/path_gate.py && rm -f /tmp/path_gate.py
WORKDIR /app
