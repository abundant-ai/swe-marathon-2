# The working machine: Rust 1.100.1 with the wasm32-wasip1 standard library, wasi-sdk 34 for C and
# C++, Python 3.13, the editor's plugin host, the single-move Sluice simulator source, the
# rules and formats, the designers' campaign and showcase levels, and a starting plugin in
# /app/audit. Every fetched file is pinned by its sha256.
ARG RUST_IMAGE=rust:1.100.1-slim-trixie@sha256:391b75c3f92c9be38199a8c5b93a4e05394f1b33e288aac99f327706f918a578
ARG PY_IMAGE=python:3.13.17-slim-trixie@sha256:d98cc29d3266e535dd9da1099688d9cb3ca4753813571e071763d17725460962

FROM ${PY_IMAGE} AS fetch
ARG TARGETARCH=amd64
ADD --checksum=sha256:515694e57d8b376f536280a7343a69b976e83d1ce6fb57bdb87c658b18b356d3 \
    https://github.com/bytecodealliance/wasmtime/releases/download/v51.0.0/wasmtime-v51.0.0-x86_64-linux-c-api.tar.xz \
    /fetch/c-api-amd64.tar.xz
ADD --checksum=sha256:d18377afebb814a356119bb1b4de6b9aac7fec3151bf3d7ba112532c58b1506c \
    https://github.com/bytecodealliance/wasmtime/releases/download/v51.0.0/wasmtime-v51.0.0-aarch64-linux-c-api.tar.xz \
    /fetch/c-api-arm64.tar.xz
ADD --checksum=sha256:e5510b89296c6a546228f5b7355226774cb25591109682249b649215e844760f \
    https://static.rust-lang.org/dist/2026-11-27/rust-std-1.100.1-wasm32-wasip1.tar.xz \
    /fetch/rust-std-wasm32-wasip1.tar.xz
ADD --checksum=sha256:09f37a478107bf30381e0d8922ac678ebe998de59e574f96830f08e520908d4a \
    https://github.com/WebAssembly/wasi-sdk/releases/download/wasi-sdk-34/wasi-sdk-34.0-x86_64-linux.deb \
    /fetch/wasi-sdk-amd64.deb
COPY build/unpack.py /fetch/unpack.py
# The shared libraries Python's own modules load, other than the C library itself, so that the
# interpreter copied into the working machine finds them.
RUN set -eu; \
    python3 -I /fetch/unpack.py "/fetch/c-api-${TARGETARCH}.tar.xz" /opt/wasmtime; \
    python3 -I /fetch/unpack.py /fetch/rust-std-wasm32-wasip1.tar.xz /opt/rust-std; \
    mkdir -p /opt/pydeps; \
    for f in /usr/local/bin/python3.13 /usr/local/lib/libpython3*.so* /usr/local/lib/python3.13/lib-dynload/*.so; do \
      ldd "$f" 2>/dev/null | awk '/=> \//{print $3}'; \
    done | sort -u | grep -v -E '/(libc|libm|libpthread|libdl|librt|libresolv|ld-linux[^/]*)\.so' \
      | while read -r lib; do cp -L "$lib" /opt/pydeps/; done; \
    if [ ! -f /fetch/wasi-sdk-${TARGETARCH}.deb ]; then : > /fetch/wasi-sdk-${TARGETARCH}.deb; fi

FROM ${RUST_IMAGE}
ARG TARGETARCH=amd64
COPY --from=fetch /opt/wasmtime /opt/wasmtime
COPY --from=fetch /opt/rust-std/rust-std-wasm32-wasip1/lib/rustlib/wasm32-wasip1 /tmp/wasip1
COPY --from=fetch /fetch/wasi-sdk-${TARGETARCH}.deb /tmp/wasi-sdk.deb
COPY --from=fetch /usr/local/ /opt/python/
COPY --from=fetch /opt/pydeps/ /opt/python/deps/
COPY build/sluice-collect.c /tmp/sluice-collect.c
COPY app/ /app/
ENV CARGO_HOME=/home/dev/.cargo LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# Root runs programs by name from its PATH after the work ends (the collect step), so no directory
# on that PATH, nothing in one, none of their parents, no parent of a link's target in one, and no
# directory the loader searches may be writable by another user: the Rust image leaves
# /usr/local/cargo, its bin directory and the rustup program writable by everyone; they are closed
# here and the last step checks all of it. (The toolchain below /usr/local/rustup stays as the Rust
# image ships it, for the work's own builds: root runs nothing from it.) /var/lib/sluice, root's
# only, receives the collect step's receipt.
RUN set -eu; \
    cp -R /tmp/wasip1 "$(rustc --print sysroot)/lib/rustlib/wasm32-wasip1"; rm -rf /tmp/wasip1; \
    if [ -s /tmp/wasi-sdk.deb ]; then dpkg -i /tmp/wasi-sdk.deb; fi; rm -f /tmp/wasi-sdk.deb; \
    for f in /opt/python/deps/*; do \
      [ -e "$f" ] || continue; \
      if ldconfig -p | grep -qF "$(basename "$f") ("; then rm -f "$f"; fi; \
    done; \
    printf '/opt/python/lib\n/opt/python/deps\n' > /etc/ld.so.conf.d/zz-python.conf; ldconfig; \
    ln -s /opt/python/bin/python3.13 /usr/local/bin/python3; \
    ln -s /opt/python/bin/python3.13 /usr/local/bin/python; \
    python3 -I -c "import json, sqlite3, ssl, zlib"; \
    mkdir -p /usr/local/lib/sluice; \
    cc -O2 -std=c11 -Wall -I/opt/wasmtime/include /app/host/sluice_host.c /opt/wasmtime/lib/libwasmtime.a \
       -lpthread -ldl -lm -o /usr/local/bin/sluice-host; \
    cc -O2 -Wall /tmp/sluice-collect.c -o /usr/local/lib/sluice/sluice-collect; rm -f /tmp/sluice-collect.c; \
    useradd --create-home --shell /bin/bash dev; \
    mkdir -p /home/dev/.cargo; \
    chown -R dev:dev /home/dev /app/audit; \
    chown dev:dev /app; \
    chown -R root:root /app/docs /app/sim /app/host /app/campaign /app/showcase /usr/local/lib/sluice; \
    chmod -R a+rX,go-w /app/docs /app/sim /app/host /app/campaign /app/showcase; \
    chmod 0700 /usr/local/lib/sluice /usr/local/lib/sluice/sluice-collect; \
    chmod go-w /usr/local/cargo /usr/local/cargo/bin /usr/local/cargo/bin/rustup; \
    mkdir -p -m 0700 /var/lib/sluice; \
    su dev -s /bin/sh -c 'export PATH=/usr/local/cargo/bin:/usr/bin:/bin CARGO_HOME=/home/dev/.cargo \
      RUSTUP_HOME=/usr/local/rustup; cd /app/audit && ./build.sh' >/dev/null; \
    [ -f /app/audit.wasm ]; \
    /usr/local/bin/sluice-host --out /tmp/smoke.out --stats /tmp/smoke.stats /app/audit.wasm < /app/campaign/ford-01.lvl; \
    grep -q '"status":"exited"' /tmp/smoke.stats; grep -q '"verdict"' /tmp/smoke.out; \
    rm -f /app/audit.wasm /tmp/smoke.out /tmp/smoke.stats; rm -rf /app/audit/target; \
    bad=$(for d in $(echo "$PATH" | tr : ' ') /opt/python/lib /opt/python/deps $(cat /etc/ld.so.conf.d/*.conf); do \
           [ -d "$d" ] || continue; \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print 2>/dev/null || true; \
           for p in "$d" $(find "$d" -maxdepth 1 -type l -exec readlink -f {} \;); do \
             p=$(readlink -f "$p" || true); \
             while [ -n "$p" ] && [ "$p" != / ] && [ "$p" != . ]; do \
               find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print 2>/dev/null || true; \
               p=$(dirname "$p"); done; \
           done; \
         done | sort -u); \
    if [ -n "$bad" ]; then echo "writable by others on root's PATH or the loader's path: $bad" >&2; exit 1; fi
WORKDIR /app
