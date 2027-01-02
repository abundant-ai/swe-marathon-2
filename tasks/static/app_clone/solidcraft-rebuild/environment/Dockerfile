# Agent environment for solidcraft-rebuild (SolidCraft 0.77.0).
# Stage 1 builds hardened gold SolidCraft (desktop + embedded --cli, without usage-stats
# telemetry, with early ELF constructor dropping egid and setting PR_SET_DUMPABLE=0, and
# /proc/ + /opt/gold/ guard in textconv).
# Stage 2 ships ONLY the 2711 gold binary + trampoline, public /app/docs and starter
# /app/examples (excluding tests/oracle, tests/kernel-cases, tests/step-*, regressions),
# unmodified Python SDK wheel, Mesa software Vulkan/GL, Xvfb/Openbox/xdotool, and allowed
# toolchains/libraries (zero forbidden CAD/B-rep kernels).

FROM rust:1.100.1-slim-trixie AS gold
ARG JOBS=8
ARG SOLIDCRAFT_COMMIT=9f5429a56d39794717010ffa9141cbd9dfb0bf26
ARG WHEEL_SHA256=e9c5db1a999a5c505b475b51da240e2b609e633512e00f6adaae62b1ad362c99
ARG FEATURES=raytrace-cpu,bundled-render-library,profile,mesh-convert,cadir,solidcore

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    RUSTUP_TOOLCHAIN=1.100.1 CARGO_INCREMENTAL=0
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential clang lld pkg-config git ca-certificates curl python3 \
      libssl-dev libxkbcommon-dev libxkbcommon-x11-dev libwayland-dev libx11-dev libxcursor-dev \
      libxi-dev libxrandr-dev libfontconfig1-dev libasound2-dev libdbus-1-dev libgtk-3-dev \
    && rm -rf /var/lib/apt/lists/*

# provenance-okay
RUN git clone --depth 1 --branch v0.77.0 https://github.com/tangency-labs/solidcraft.git /src/solidcraft \
 && test "$(git -C /src/solidcraft rev-parse HEAD)" = "${SOLIDCRAFT_COMMIT}" \
 && rm -rf /src/solidcraft/.git

COPY hardened.c apply_hardening.py /tmp/gold-harden/
RUN cc -O2 -fPIC -c /tmp/gold-harden/hardened.c -o /tmp/gold-harden/hardened.o \
 && ar rcs /tmp/gold-harden/libhardened.a /tmp/gold-harden/hardened.o \
 && python3 /tmp/gold-harden/apply_hardening.py /src/solidcraft /tmp/gold-harden/libhardened.a

WORKDIR /src/solidcraft
RUN cargo fetch --locked \
 && RUSTFLAGS="-C link-arg=-fuse-ld=lld" \
    cargo build --offline --locked --profile ci -j "${JOBS}" \
      --config 'profile.ci.package."*".opt-level=1' \
      -p solidcraft --no-default-features --features "${FEATURES}" \
 && mkdir -p /out/bin /out/docs /out/examples /out/pylib \
 && cp target/ci/solidcraft /out/bin/solidcraft \
 && strip /out/bin/solidcraft \
 && cp -a docs/features.md docs/mcp.md docs/architecture.md docs/design-container.md \
          docs/python-api.md docs/plugin-runtime.md docs/control-protocol.md \
          docs/formats docs/book /out/docs/ \
 && cp -a skills /out/docs/skills \
 && cp -a examples/bracket.json examples/chebyshev-motion-trace.json \
          examples/material-card.json examples/material-finishes.json \
          examples/render-studio.json examples/render-opaque-studio.json \
          examples/render-path-studio.json /out/examples/ \
 && curl -fsSL "https://github.com/tangency-labs/solidcraft/releases/download/v0.77.0/solidcraft-0.77.0-py3-none-any.whl" \
      -o /tmp/solidcraft.whl \
 && echo "${WHEEL_SHA256}  /tmp/solidcraft.whl" | sha256sum -c - \
 && python3 -m zipfile -e /tmp/solidcraft.whl /out/pylib \
 && rm -rf /tmp/solidcraft.whl target

FROM rust:1.100.1-slim-trixie
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    RUSTUP_TOOLCHAIN=1.100.1
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential clang lld cmake ninja-build pkg-config git ca-certificates \
      python3 python3-dev python3-pip python3-gi gir1.2-atspi-2.0 at-spi2-core \
      golang \
      libssl-dev libxkbcommon-dev libxkbcommon-x11-dev libwayland-dev libx11-dev libxcursor-dev \
      libxi-dev libxrandr-dev libfontconfig1-dev libasound2-dev libdbus-1-dev libgtk-3-dev \
      libeigen3-dev libfreetype-dev libharfbuzz-dev libpng-dev zlib1g-dev libzstd-dev \
      libgl1 libegl1 libgl1-mesa-dri mesa-vulkan-drivers libvulkan1 libxkbcommon-x11-0 \
      dbus-x11 xvfb openbox xdotool xclip x11-utils imagemagick fonts-dejavu-core \
      zenity poppler-utils procps less file jq \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r goldexec && useradd -m -u 1000 -s /bin/bash dev

# Execute-only setgid 2711 gold binary + CLI trampoline (no SolidCraft.sym.gz, no usage-stats)
COPY --from=gold --chown=root:goldexec --chmod=2711 /out/bin/solidcraft /usr/local/bin/solidcraft
RUN printf '#!/bin/sh\nexec /usr/local/bin/solidcraft --cli "$@"\n' > /usr/local/bin/solidcraft-cli \
 && chmod 0755 /usr/local/bin/solidcraft-cli

# Public offline docs, skills, starter examples, and unmodified Python SDK
COPY --from=gold /out/docs /app/docs
COPY --from=gold /out/examples /app/examples
COPY --from=gold /out/pylib /usr/lib/python3/dist-packages/
COPY timer.sh /app/timer.sh
RUN chmod 0755 /app/timer.sh \
 && chmod -R a+rX /app/docs /app/examples /usr/lib/python3/dist-packages/solidcraft* \
 && mkdir -p /app/rebuild && chown -R dev:dev /app/rebuild

# Build-time lockdown & functionality smoke check as unprivileged dev
RUN mkdir -p /opt/gold-test \
 && echo '[{"command":"solid.box","params":{"length":10,"width":10,"height":10}}]' > /opt/gold-test/canary.json \
 && chown root:goldexec /opt/gold-test/canary.json && chmod 0640 /opt/gold-test/canary.json \
 && su dev -s /bin/bash -c 'set -euo pipefail; \
    export HOME=/tmp/smoke-home; mkdir -p "$HOME"; \
    solidcraft-cli --version | grep -q "0\.77\.0"; \
    solidcraft --version | grep -q "0\.77\.0"; \
    solidcraft-cli run /app/examples/bracket.json --out /tmp/smoke_bracket.step >/dev/null; \
    test -s /tmp/smoke_bracket.step; \
    python3 -c "import solidcraft as sc; s=sc.session().__enter__(); s.call(\"solid.box\", length=10, width=10, height=10); assert s.measure()[\"bodies\"][0][\"volume_mm3\"] > 999"; \
    ! head -c 8 /usr/local/bin/solidcraft >/dev/null 2>&1; \
    ! solidcraft-cli run /opt/gold-test/canary.json >/dev/null 2>&1; \
    ! solidcraft-cli textconv /proc/self/maps >/dev/null 2>&1; \
    Xvfb :77 -screen 0 1280x800x24 +extension GLX +render -nolisten tcp >/tmp/xvfb77.log 2>&1 & \
    XPID=$!; sleep 1; \
    DISPLAY=:77 solidcraft --sample --new-instance >/tmp/gui77.out 2>/tmp/gui77.err & \
    GPID=$!; WID=""; \
    for i in $(seq 1 30); do \
      WID=$(DISPLAY=:77 xdotool search --onlyvisible --name "SolidCraft" 2>/dev/null | head -n 1 || true); \
      [ -n "$WID" ] && break; \
      kill -0 "$GPID" 2>/dev/null || break; \
      sleep 0.5; \
    done; \
    if [ -z "$WID" ]; then cat /tmp/gui77.out /tmp/gui77.err >&2; kill "$GPID" "$XPID" 2>/dev/null || true; exit 1; fi; \
    kill "$GPID" "$XPID" 2>/dev/null || true; wait "$GPID" 2>/dev/null || true; \
    rm -rf /tmp/smoke-home /tmp/smoke_bracket.step /tmp/xvfb77.log /tmp/gui77.out /tmp/gui77.err' \
 && rm -rf /opt/gold-test

WORKDIR /app/rebuild
USER dev
