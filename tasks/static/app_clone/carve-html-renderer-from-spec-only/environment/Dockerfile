FROM ubuntu:24.04@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 LC_ALL=C.UTF-8 LANG=C.UTF-8
# Packages from the Ubuntu 24.04 release itself (its updates and security pockets off), the same in
# every image built from this file and in the other image of this task, whenever either is built.
RUN sed -i -e 's/^Suites: noble noble-updates noble-backports$/Suites: noble/' \
        -e 's/^Suites: noble-security$/&\nEnabled: no/' /etc/apt/sources.list.d/ubuntu.sources \
    && grep -qx 'Suites: noble' /etc/apt/sources.list.d/ubuntu.sources \
    && grep -qx 'Enabled: no' /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python-is-python3 golang-go rustc cargo gcc libc6-dev \
        ca-certificates curl git ripgrep jq xz-utils less procps util-linux \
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
