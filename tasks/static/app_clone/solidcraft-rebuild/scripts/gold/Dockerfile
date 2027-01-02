# Build SolidCraft v0.77.0 gold (and optional llvm-cov instrumented build) on Debian Trixie.
# Used by scripts/harvest/make_harvest.sh for Oddish amd64 determinism + coverage harvests.
FROM rust:1.100.1-slim-trixie

ARG PROFILE=OFF
ARG JOBS=8
ARG SOLIDCRAFT_COMMIT=9f5429a56d39794717010ffa9141cbd9dfb0bf26
ARG WHEEL_SHA256=e9c5db1a999a5c505b475b51da240e2b609e633512e00f6adaae62b1ad362c99
ARG FEATURES=raytrace-cpu,bundled-render-library,profile,mesh-convert,cadir,solidcore

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    RUSTUP_TOOLCHAIN=1.100.1 \
    CARGO_INCREMENTAL=0 \
    LLVM_PROFILE_FILE=/dev/null
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential clang lld pkg-config git ca-certificates curl time \
      libssl-dev libxkbcommon-dev libxkbcommon-x11-dev libwayland-dev libx11-dev libxcursor-dev \
      libxi-dev libxrandr-dev libfontconfig1-dev libasound2-dev libdbus-1-dev libgtk-3-dev \
      libgl1 libegl1 libgl1-mesa-dri mesa-vulkan-drivers libvulkan1 libxkbcommon-x11-0 \
      xvfb openbox xdotool xclip x11-utils imagemagick fonts-dejavu-core \
      dbus-x11 at-spi2-core python3 python3-gi gir1.2-atspi-2.0 poppler-utils \
      procps file binutils jq \
    && rm -rf /var/lib/apt/lists/* \
    && rustup component add llvm-tools-preview \
    && groupadd -r goldexec && useradd -m -u 1000 -s /bin/bash dev

# Shallow clone pinned v0.77.0 tag and verify exact commit SHA
# provenance-okay
RUN git clone --depth 1 --branch v0.77.0 https://github.com/tangency-labs/solidcraft.git /src/solidcraft \
 && test "$(git -C /src/solidcraft rev-parse HEAD)" = "${SOLIDCRAFT_COMMIT}" \
 && rm -rf /src/solidcraft/.git

# Download official Python SDK wheel (pure python, drives CLI via SOLIDCRAFT_CLI)
RUN mkdir -p /opt/pylib \
 && curl -fsSL "https://github.com/tangency-labs/solidcraft/releases/download/v0.77.0/solidcraft-0.77.0-py3-none-any.whl" \
      -o /tmp/solidcraft.whl \
 && echo "${WHEEL_SHA256}  /tmp/solidcraft.whl" | sha256sum -c - \
 && python3 -m zipfile -e /tmp/solidcraft.whl /opt/pylib \
 && rm -f /tmp/solidcraft.whl

COPY hardened.c apply_hardening.py /tmp/gold-harden/
RUN cc -O2 -fPIC -c /tmp/gold-harden/hardened.c -o /tmp/gold-harden/hardened.o \
 && ar rcs /tmp/gold-harden/libhardened.a /tmp/gold-harden/hardened.o

WORKDIR /src/solidcraft

# Fetch all workspace crates once + compile hello-box WASM plugin test fixture
RUN cargo fetch --locked \
 && mkdir -p /tmp/mk-plugin/src /src/solidcraft/plugins/hello-box/tests \
 && printf '[package]\nname="mk-plugin"\nversion="0.1.0"\nedition="2021"\n[dependencies]\nwat="1.263.0"\n' > /tmp/mk-plugin/Cargo.toml \
 && printf '%s\n' \
    'use std::fs;' \
    'fn main() {' \
    '  let s = fs::read_to_string("/src/solidcraft/crates/craft-plugin-wasm/src/fixture.wat").unwrap()' \
    '    .replace("__PACKAGE__", "craft:plugin").replace("__VERSION__", "0.2.0")' \
    '    .replace("\"app.write\"", "\"solid.box\"")' \
    '    .replacen("      call $box\n      call $box\n", "      call $box\n", 1);' \
    '  let wasm = wat::parse_str(&s).unwrap();' \
    '  fs::write("/src/solidcraft/plugins/hello-box/hello-box.wasm", wasm).unwrap();' \
    '}' > /tmp/mk-plugin/src/main.rs \
 && cargo run --manifest-path /tmp/mk-plugin/Cargo.toml --quiet \
 && rm -rf /tmp/mk-plugin \
 && printf '{"id":"hello-box","name":"Hello Box","version":"0.1.0","description":"Creates a 2x3x4 box via solid.box.","capabilities":["commands@0.2"],"runtime":{"module":"hello-box.wasm","commands":["solid.box"],"entries":[{"name":"make","effect":"edit","input_schema":{"type":"object","properties":{}}}],"limits":{"fuel":1000000000,"memory_mib":32,"deadline_ms":5000}}}\n' \
      > /src/solidcraft/plugins/hello-box/plugin.json \
 && printf '{"entry":"make","params":{},"expect":{"model":{"body_count":1,"total":{"volume_mm3":24}}}}\n' \
      > /src/solidcraft/plugins/hello-box/tests/box.json

# Build stock full-scope desktop+CLI binary (no usage-stats telemetry) using lld + no LTO
RUN mkdir -p /opt/solidcraft /out \
 && t0=$(date +%s) \
 && RUSTFLAGS="-C link-arg=-fuse-ld=lld" \
    cargo build --offline --locked --profile ci -j "${JOBS}" \
      --config 'profile.ci.package."*".opt-level=1' \
      -p solidcraft --no-default-features --features "${FEATURES}" \
 && cp target/ci/solidcraft /opt/solidcraft/solidcraft \
 && strip /opt/solidcraft/solidcraft \
 && printf '#!/bin/sh\nexec /opt/solidcraft/solidcraft --cli "$@"\n' > /opt/solidcraft/solidcraft-cli \
 && chmod 0755 /opt/solidcraft/solidcraft /opt/solidcraft/solidcraft-cli \
 && echo "stock_ci_build_sec=$(( $(date +%s) - t0 ))" | tee /opt/solidcraft-build-time.txt \
 && ls -lh /opt/solidcraft/solidcraft

# Incrementally relink hardened agent-gold copy (reuses target/ci deps!) and smoke-test lockdown
RUN cp -a /src/solidcraft/apps/solidcraft-cli/src/textconv.rs /tmp/textconv.rs.orig \
 && cp -a /src/solidcraft/apps/solidcraft/build.rs /tmp/build.rs.orig \
 && python3 /tmp/gold-harden/apply_hardening.py /src/solidcraft /tmp/gold-harden/libhardened.a \
 && t0=$(date +%s) \
 && RUSTFLAGS="-C link-arg=-fuse-ld=lld" \
    cargo build --offline --locked --profile ci -j "${JOBS}" \
      --config 'profile.ci.package."*".opt-level=1' \
      -p solidcraft --no-default-features --features "${FEATURES}" \
 && mkdir -p /opt/gold-hardened \
 && cp target/ci/solidcraft /opt/gold-hardened/solidcraft \
 && strip /opt/gold-hardened/solidcraft \
 && chown root:goldexec /opt/gold-hardened/solidcraft \
 && chmod 2711 /opt/gold-hardened/solidcraft \
 && echo "hardened_relink_sec=$(( $(date +%s) - t0 ))" | tee -a /opt/solidcraft-build-time.txt \
 && mv /tmp/textconv.rs.orig /src/solidcraft/apps/solidcraft-cli/src/textconv.rs \
 && mv /tmp/build.rs.orig /src/solidcraft/apps/solidcraft/build.rs \
 && rm -rf target/ci

# Build-time lockdown verification as unprivileged dev user against 2711 hardened gold
RUN echo '[{"command":"solid.box","params":{"length":10,"width":10,"height":10}}]' > /opt/gold-hardened/canary.json \
 && chown root:goldexec /opt/gold-hardened/canary.json && chmod 0640 /opt/gold-hardened/canary.json \
 && su dev -s /bin/bash -c 'set -euo pipefail; \
    export HOME=/tmp/hdev; mkdir -p "$HOME"; \
    /opt/gold-hardened/solidcraft --cli --version | grep -q "0\.77\.0"; \
    ! head -c 8 /opt/gold-hardened/solidcraft >/dev/null 2>&1; \
    ! /opt/gold-hardened/solidcraft --cli run /opt/gold-hardened/canary.json >/dev/null 2>&1; \
    ! /opt/gold-hardened/solidcraft --cli textconv /proc/self/maps >/dev/null 2>&1; \
    echo "HARDENED_LOCKDOWN_PASS=1" > /tmp/hdev_ok; \
    rm -rf /tmp/hdev' \
 && rm -f /opt/gold-hardened/canary.json /tmp/hdev_ok

# Optional: build llvm-cov instrumented solidcraft binary (covers both CLI and GUI!)
RUN if [ "${PROFILE}" = "ON" ]; then \
      t0=$(date +%s); \
      RUSTFLAGS="-C instrument-coverage -C link-arg=-fuse-ld=lld" \
      cargo build --offline --locked --profile ci -j 6 \
        --config 'profile.ci.package."*".opt-level=1' \
        --config 'profile.ci.opt-level=0' \
        -p solidcraft --no-default-features --features "${FEATURES}"; \
      mkdir -p /opt/solidcraft-cov; \
      cp target/ci/solidcraft /opt/solidcraft-cov/solidcraft; \
      printf '#!/bin/sh\nexec /opt/solidcraft-cov/solidcraft --cli "$@"\n' > /opt/solidcraft-cov/solidcraft-cli; \
      chmod 0755 /opt/solidcraft-cov/solidcraft /opt/solidcraft-cov/solidcraft-cli; \
      echo "cov_build_sec=$(( $(date +%s) - t0 ))" | tee -a /opt/solidcraft-build-time.txt; \
      ls -lh /opt/solidcraft-cov/solidcraft; \
      rm -rf target/ci; \
    fi
