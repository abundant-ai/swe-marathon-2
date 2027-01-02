# The working machine: Python 3.12 (standard library), Rust 1.99.1 and gcc 12, offline; the SH-40
# quick card and the 40 recorded LIMS sessions in /app; the service rig's client (`rig`) and the
# log replayer; and the rig link itself, which runs as the service account `rig` from a folder only
# that account can read. The user `dev` works in /app/emu.
ARG PY_IMAGE=python:3.12.15-slim-bookworm@sha256:6a0e06f5ba0b373d051aabd3fffb9b873f27f9a2a3a14bcbe37dee6f0e3bbc70
ARG RUST_IMAGE=rust:1.99.1-slim-bookworm@sha256:f2c004e3d2d8b547e8cf7ffbc29205385f4e71d23e53e4e383065db5e9f822cd

FROM ${RUST_IMAGE} AS rust

FROM ${PY_IMAGE}
# The C toolchain is pinned: libc6-dev to the exact libc6 of the base image (so programs built
# here run on the checking machine, which has the same base image), gcc-12, cpp-12 and binutils to
# fixed bookworm versions. When the Debian mirror no longer carries one of them, the same versions
# come from a fixed date of the Debian snapshot archive. The versions are recorded in the build
# receipt below, and the C library release is compared when the program is checked.
ARG DEBIAN_SNAPSHOT=20261203T160000Z
RUN set -e; \
    pkgs="gcc=4:12.2.0-3 gcc-12=12.2.0-14+deb12u1 cpp-12=12.2.0-14+deb12u1 binutils=2.40-2 \
          libc6-dev=$(dpkg-query -W -f='${Version}' libc6)"; \
    if ! { apt-get -o Acquire::Retries=5 update \
           && apt-get -o Acquire::Retries=5 install -y --no-install-recommends $pkgs; }; then \
        printf '%s\n' \
          "deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT} bookworm main" \
          "deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT} bookworm-updates main" \
          "deb [check-valid-until=no] https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT} bookworm-security main" \
          > /etc/apt/sources.list.d/snapshot.list; \
        apt-get -o Acquire::Retries=5 -o Acquire::Check-Valid-Until=false update; \
        apt-get -o Acquire::Retries=5 install -y --no-install-recommends $pkgs; \
        rm -f /etc/apt/sources.list.d/snapshot.list; \
    fi; \
    rm -rf /var/lib/apt/lists/*
COPY --from=rust /usr/local/rustup /usr/local/rustup
COPY --from=rust /usr/local/cargo /usr/local/cargo
ENV RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/home/dev/.cargo CARGO_NET_OFFLINE=true \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --uid 10001 --create-home --shell /bin/bash dev \
    && useradd --system --no-create-home --shell /usr/sbin/nologin rig \
    && mkdir -p /home/dev/.cargo /app/emu /app/docs /app/logs /opt/rig /usr/local/lib/rig \
       /var/lib/rig /var/lib/rig-report \
    && chown -R dev:dev /home/dev /app/emu
COPY docs/ /app/docs/
COPY logs/ /app/logs/
COPY rig/rigd.py rig/machine.py rig/theta.json rig/budget.json /opt/rig/
COPY rig/rig rig/replay-logs /usr/local/bin/
COPY rig/rig-start rig/rig-supervise rig/rig-collect /usr/local/lib/rig/
# The rig link's folder and state are readable by the service account only, and no program in the
# image keeps a set-user or set-group bit, so no other account can be entered. Root runs programs
# by name from its PATH after the work ends, so no directory on that PATH, nothing in one and none
# of their parents may be writable by another user: the Rust image leaves /usr/local/cargo and
# /usr/local/rustup writable by everyone, and both are closed here and checked in full.
RUN chown -R rig:rig /opt/rig /var/lib/rig && chmod 0700 /opt/rig /var/lib/rig \
    && chmod 0600 /opt/rig/* \
    && chown root:root /var/lib/rig-report && chmod 0700 /var/lib/rig-report \
    && chown -R root:root /app/docs /app/logs /usr/local/bin/rig /usr/local/bin/replay-logs \
       /usr/local/lib/rig \
    && chmod -R a+rX,go-w /app/docs /app/logs \
    && chmod 0755 /usr/local/bin/rig /usr/local/bin/replay-logs \
    && chmod 0700 /usr/local/lib/rig && chmod 0700 /usr/local/lib/rig/* \
    && chown -R root:root /usr/local/cargo /usr/local/rustup \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && test -z "$(find /usr/local/cargo /usr/local/rustup ! -type l \( ! -user root -o -perm -o+w \
         -o \( -perm -g+w ! -group root \) \) -print -quit)" \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           [ -d "$d" ] || continue; \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi \
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} + \
    && test -z "$(find / -xdev -type f -perm /6000 -print -quit)" \
    && test -x /usr/bin/setpriv && test -x /usr/bin/prlimit \
    && printf '{"glibc": "%s", "libc6": "%s", "libc6-dev": "%s", "gcc": "%s", "cpp": "%s", "binutils": "%s", "rustc": "%s"}\n' \
       "$(getconf GNU_LIBC_VERSION)" "$(dpkg-query -W -f='${Version}' libc6)" \
       "$(dpkg-query -W -f='${Version}' libc6-dev)" "$(dpkg-query -W -f='${Version}' gcc-12)" \
       "$(dpkg-query -W -f='${Version}' cpp-12)" "$(dpkg-query -W -f='${Version}' binutils)" \
       "$(rustc --version)" \
       > /usr/local/lib/rig/build-receipt.json \
    && chmod 0600 /usr/local/lib/rig/build-receipt.json \
    && python3 -I -c 'import json; json.load(open("/usr/local/lib/rig/build-receipt.json"))' \
    && su dev -c 'cargo --version && rustc --version && cc --version' > /dev/null
WORKDIR /app
# The work runs as `dev`; the set-up and collect hooks declare root themselves.
USER dev
