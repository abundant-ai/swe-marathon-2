# Dedicated verifier image for solidcraft-rebuild (SolidCraft 0.77.0).
# Builds stock unmodified full-scope SolidCraft into root-only /opt/gold, stages private
# upstream test corpora and generated cases into root-only /data, caches Cargo crates for
# the reference oracle build under root-only /opt/gold-cargo, installs cua-verifier[logfire]
# (cua-v0.1.3) and the locked XFCE/Xephyr desktop stack, and provides identical build toolchains.

FROM rust:1.100.1-slim-trixie AS gold
ARG JOBS=8
ARG SOLIDCRAFT_COMMIT=9f5429a56d39794717010ffa9141cbd9dfb0bf26
ARG WHEEL_SHA256=e9c5db1a999a5c505b475b51da240e2b609e633512e00f6adaae62b1ad362c99
ARG FEATURES=raytrace-cpu,bundled-render-library,profile,mesh-convert,cadir,solidcore

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    RUSTUP_TOOLCHAIN=1.100.1 CARGO_INCREMENTAL=0 CARGO_HOME=/opt/gold-cargo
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

WORKDIR /src/solidcraft
RUN cargo fetch --locked \
 && RUSTFLAGS="-C link-arg=-fuse-ld=lld" \
    cargo build --offline --locked --profile ci -j "${JOBS}" \
      --config 'profile.ci.package."*".opt-level=1' \
      -p solidcraft --no-default-features --features "${FEATURES}" \
 && mkdir -p /out/gold/bin /out/assets/tests /out/assets/examples /out/assets/docs /out/assets/native_cad /out/pylib \
 && cp target/ci/solidcraft /out/gold/bin/solidcraft \
 && strip /out/gold/bin/solidcraft \
 && printf '#!/bin/sh\nhere=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\nexec "$here/solidcraft" --cli "$@"\n' > /out/gold/bin/solidcraft-cli \
 && chmod 0755 /out/gold/bin/solidcraft /out/gold/bin/solidcraft-cli \
 && cp -a tests/oracle tests/kernel-cases tests/step-conformance tests/step-regressions \
          tests/loft tests/action_matrix /out/assets/tests/ \
 && cp -a examples/. /out/assets/examples/ \
 && cp -a docs/plugin-examples /out/assets/docs/ \
 && cp -a crates/io/src/native_cad/fixtures/block.3dm \
          crates/io/src/native_cad/fixtures/block.FCStd \
          crates/io/src/native_cad/fixtures/bracket.FCStd \
          /out/assets/native_cad/ \
 && mkdir -p /tmp/mk-plugin/src /out/assets/plugins/hello-box/tests \
 && printf '[package]\nname="mk-plugin"\nversion="0.1.0"\nedition="2021"\n[dependencies]\nwat="1.263.0"\n' > /tmp/mk-plugin/Cargo.toml \
 && printf '%s\n' \
    'use std::fs;' \
    'fn main() {' \
    '  let s = fs::read_to_string("/src/solidcraft/crates/craft-plugin-wasm/src/fixture.wat").unwrap()' \
    '    .replace("__PACKAGE__", "craft:plugin").replace("__VERSION__", "0.2.0")' \
    '    .replace("\"app.write\"", "\"solid.box\"")' \
    '    .replacen("      call $box\n      call $box\n", "      call $box\n", 1);' \
    '  let wasm = wat::parse_str(&s).unwrap();' \
    '  fs::write("/out/assets/plugins/hello-box/hello-box.wasm", wasm).unwrap();' \
    '}' > /tmp/mk-plugin/src/main.rs \
 && cargo run --manifest-path /tmp/mk-plugin/Cargo.toml --quiet \
 && rm -rf /tmp/mk-plugin \
 && printf '{"id":"hello-box","name":"Hello Box","version":"0.1.0","description":"Creates a 2x3x4 box via solid.box.","capabilities":["commands@0.2"],"runtime":{"module":"hello-box.wasm","commands":["solid.box"],"entries":[{"name":"make","effect":"edit","input_schema":{"type":"object","properties":{}}}],"limits":{"fuel":1000000000,"memory_mib":32,"deadline_ms":5000}}}\n' \
      > /out/assets/plugins/hello-box/plugin.json \
 && printf '{"entry":"make","params":{},"expect":{"model":{"body_count":1,"total":{"volume_mm3":24}}}}\n' \
      > /out/assets/plugins/hello-box/tests/box.json \
 && HOME=/tmp/plug-smoke XDG_DATA_HOME=/tmp/plug-smoke/share /out/gold/bin/solidcraft-cli plugin check /out/assets/plugins/hello-box --json >/dev/null \
 && HOME=/tmp/plug-smoke XDG_DATA_HOME=/tmp/plug-smoke/share /out/gold/bin/solidcraft-cli plugin test /out/assets/plugins/hello-box --json --require-cases >/dev/null \
 && mkdir -p /tmp/plug-smoke/share/solidcraft/plugins/hello-box \
 && cp -a /out/assets/plugins/hello-box/. /tmp/plug-smoke/share/solidcraft/plugins/hello-box/ \
 && HOME=/tmp/plug-smoke XDG_DATA_HOME=/tmp/plug-smoke/share /out/gold/bin/solidcraft-cli plugin precompile hello-box >/dev/null \
 && rm -rf /tmp/plug-smoke \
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
      python3 python3-dev python3-venv python3-pip python3-gi gir1.2-atspi-2.0 at-spi2-core \
      golang \
      libssl-dev libxkbcommon-dev libxkbcommon-x11-dev libwayland-dev libx11-dev libxcursor-dev \
      libxi-dev libxrandr-dev libfontconfig1-dev libasound2-dev libdbus-1-dev libgtk-3-dev \
      libeigen3-dev libfreetype-dev libharfbuzz-dev libpng-dev zlib1g-dev libzstd-dev \
      libgl1 libegl1 libgl1-mesa-dri mesa-vulkan-drivers libvulkan1 libxkbcommon-x11-0 \
      xvfb xserver-xephyr xauth xfce4 xfce4-terminal xterm openbox dbus-x11 fonts-dejavu-core \
      wmctrl xdotool xclip x11-utils x11-xserver-utils xrestop zenity poppler-utils \
      imagemagick procps binutils iptables iproute2 util-linux jq \
    && rm -rf /var/lib/apt/lists/*

# Shared repository CUA verifier runtime (pinned release)
RUN python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --no-cache-dir \
    "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.3/cua_verifier-0.1.3-py3-none-any.whl"

RUN groupadd -r goldcmp \
 && useradd -M -u 10001 -s /bin/bash sub \
 && useradd -M -u 10002 -G goldcmp -s /bin/bash inspector \
 && useradd -M -u 10003 -s /bin/bash sub2 \
 && useradd -M -u 10004 -s /bin/bash sub3 \
 && useradd -M -u 10005 -s /bin/bash sub4

# Unmodified Python SDK for live SDK compatibility checks
COPY --from=gold /out/pylib /opt/pylib
RUN chmod -R a+rX /opt/pylib

# Root-only reference Cargo cache & private test data; /opt/gold executable only by root + inspector (goldcmp)
COPY --from=gold /out/gold /opt/gold
COPY --from=gold /opt/gold-cargo /opt/gold-cargo
COPY --from=gold /out/assets /data/assets
COPY data/cases /data/cases
RUN chown -R root:goldcmp /opt/gold \
 && chmod -R u+rwX,g+rX,g-w,o-rwx /opt/gold \
 && chown -R root:root /data /opt/gold-cargo \
 && chmod -R go-rwx /data /opt/gold-cargo

COPY test.sh verify.py /tests/
COPY verifier /tests/verifier
COPY cua /tests/cua
RUN chown -R root:root /tests && chmod -R go-rwx /tests \
 && chmod 0700 /tests/test.sh /tests/cua/cua_stage.sh /tests/cua/inspect.py /tests/cua/make_projects.py \
 && mkdir -p /tmp/smoke-cargo && chown 10001:10001 /tmp/smoke-cargo \
 && setpriv --reuid=10001 --regid=10001 --clear-groups env -i \
      PATH=/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin \
      HOME=/tmp/smoke-cargo TMPDIR=/tmp/smoke-cargo \
      RUSTUP_HOME=/usr/local/rustup RUSTUP_TOOLCHAIN=1.100.1 \
      sh -c 'cargo --version && rustc --version' \
 && rm -rf /tmp/smoke-cargo \
 && Xvfb :78 -screen 0 1280x800x24 +extension GLX +render -nolisten tcp >/tmp/xvfb78.log 2>&1 & \
    XPID=$!; sleep 1; \
    mkdir -p /tmp/gui-smoke-home; \
    DISPLAY=:78 HOME=/tmp/gui-smoke-home XDG_CONFIG_HOME=/tmp/gui-smoke-home/.config \
      XDG_DATA_HOME=/tmp/gui-smoke-home/.local/share XDG_CACHE_HOME=/tmp/gui-smoke-home/.cache \
      LP_NUM_THREADS=1 /opt/gold/bin/solidcraft --sample --new-instance >/tmp/gui78.out 2>/tmp/gui78.err & \
    GPID=$!; WID=""; \
    for i in $(seq 1 30); do \
      WID=$(DISPLAY=:78 xdotool search --onlyvisible --name "SolidCraft" 2>/dev/null | head -n 1 || true); \
      [ -n "$WID" ] && break; \
      kill -0 "$GPID" 2>/dev/null || break; \
      sleep 0.5; \
    done; \
    if [ -z "$WID" ]; then cat /tmp/gui78.out /tmp/gui78.err >&2; kill "$GPID" "$XPID" 2>/dev/null || true; exit 1; fi; \
    kill "$GPID" "$XPID" 2>/dev/null || true; wait "$GPID" 2>/dev/null || true; \
    rm -rf /tmp/gui-smoke-home /tmp/xvfb78.log /tmp/gui78.out /tmp/gui78.err
