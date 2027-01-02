# The working machine: Rust 1.100.1 with the wasm32-wasip1 standard library, a C compiler,
# Python 3.13, the Veinfront engine, the game runner (arena) and the sandbox (seat-host), the
# rules and interface documents, the designers' maps and review examples, the two sparring AIs
# and a starting AI crate in /app/bot. Every fetched file is pinned by its sha256.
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
      | while read -r lib; do cp -L "$lib" /opt/pydeps/; done

FROM ${RUST_IMAGE}
ARG TARGETARCH=amd64
COPY --from=fetch /opt/wasmtime /opt/wasmtime
COPY --from=fetch /opt/rust-std/rust-std-wasm32-wasip1/lib/rustlib/wasm32-wasip1 /tmp/wasip1
COPY --from=fetch /usr/local/ /opt/python/
COPY --from=fetch /opt/pydeps/ /opt/python/deps/
COPY build/veinfront-collect.c /tmp/veinfront-collect.c
COPY app/ /app/
ENV CARGO_HOME=/home/dev/.cargo LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# Root runs programs by name from its PATH after the work ends (the collect step), so no directory
# on that PATH, nothing in one, none of their parents, no parent of a link's target in one, and no
# directory the loader searches may be writable by another user: the Rust image leaves
# /usr/local/cargo, its bin directory and the rustup program writable by everyone; they are closed
# here and the last step checks all of it. (The toolchain below /usr/local/rustup stays as the Rust
# image ships it, for the work's own builds: root runs nothing from it.) /var/lib/veinfront, root's
# only, receives the collect step's receipt.
RUN set -eu; \
    cp -R /tmp/wasip1 "$(rustc --print sysroot)/lib/rustlib/wasm32-wasip1"; rm -rf /tmp/wasip1; \
    for f in /opt/python/deps/*; do \
      [ -e "$f" ] || continue; \
      if ldconfig -p | grep -qF "$(basename "$f") ("; then rm -f "$f"; fi; \
    done; \
    printf '/opt/python/lib\n/opt/python/deps\n' > /etc/ld.so.conf.d/zz-python.conf; ldconfig; \
    ln -s /opt/python/bin/python3.13 /usr/local/bin/python3; \
    ln -s /opt/python/bin/python3.13 /usr/local/bin/python; \
    python3 -I -c "import json, sqlite3, ssl, zlib"; \
    mkdir -p /usr/local/lib/veinfront; \
    cc -O2 -std=c11 -Wall -I/opt/wasmtime/include /app/host/seat_host.c /opt/wasmtime/lib/libwasmtime.a \
       -lpthread -ldl -lm -o /usr/local/bin/seat-host; \
    cc -O2 -Wall /tmp/veinfront-collect.c -o /usr/local/lib/veinfront/veinfront-collect; rm -f /tmp/veinfront-collect.c; \
    cd /app/arena; CARGO_HOME=/tmp/cargo-home cargo build --release --offline --locked; \
    cp target/release/arena /usr/local/bin/arena; rm -rf target; \
    for n in a b; do \
      cd /app/sparring/$n; CARGO_HOME=/tmp/cargo-home cargo build --release --offline --locked; \
      cp target/wasm32-wasip1/release/sparring_$n.wasm /app/sparring/$n/sparring-$n.wasm; rm -rf target; \
    done; \
    rm -rf /tmp/cargo-home; \
    useradd --create-home --shell /bin/bash dev; \
    mkdir -p /home/dev/.cargo; \
    chown -R dev:dev /home/dev /app/bot; \
    chown dev:dev /app; \
    chown -R root:root /app/docs /app/engine /app/arena /app/host /app/sparring /app/maps /app/review-examples /usr/local/lib/veinfront; \
    chmod -R a+rX,go-w /app/docs /app/engine /app/arena /app/host /app/sparring /app/maps /app/review-examples; \
    chmod 0700 /usr/local/lib/veinfront /usr/local/lib/veinfront/veinfront-collect; \
    chmod go-w /usr/local/cargo /usr/local/cargo/bin /usr/local/cargo/bin/rustup; \
    mkdir -p -m 0700 /var/lib/veinfront; \
    su dev -s /bin/sh -c 'export PATH=/usr/local/cargo/bin:/usr/bin:/bin CARGO_HOME=/home/dev/.cargo \
      RUSTUP_HOME=/usr/local/rustup; cd /app/bot && ./build.sh' >/dev/null; \
    [ -f /app/bot.wasm ]; \
    map=$(ls /app/maps/*.map | head -n 1); \
    su dev -s /bin/sh -c "arena play /app/bot.wasm /app/sparring/a/sparring-a.wasm --map $map --seed 1 --json" > /tmp/smoke.json; \
    grep -q '"winner"' /tmp/smoke.json; \
    if grep -q -E '"(not_loaded|over_budget)":true|"(trapped|wall_limit)":[1-9]' /tmp/smoke.json; then \
      cat /tmp/smoke.json >&2; exit 1; \
    fi; \
    ex=$(ls /app/review-examples/*.txt | head -n 1); \
    su dev -s /bin/sh -c "arena review /app/sparring/b/sparring-b.wasm $ex" > /tmp/smoke.txt; \
    grep -q '^turn: ok' /tmp/smoke.txt; \
    rm -f /app/bot.wasm /tmp/smoke.json /tmp/smoke.txt; rm -rf /app/bot/target /home/dev/.cargo/registry; \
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
    if [ -n "$bad" ]; then echo "writable by others on root's PATH or the loader's path: $bad" >&2; exit 1; fi; \
    su dev -s /bin/sh -c 'for d in /opt/python /opt/python/bin /opt/python/lib /opt/python/deps /usr/local/cargo \
      /usr/local/cargo/bin /usr/local/bin /usr/local/lib/veinfront /var/lib/veinfront; do \
      if [ -w "$d" ] || [ -w "$(readlink -f "$d")" ]; then echo "$d is writable by the work user" >&2; exit 1; fi; \
    done'
WORKDIR /app
