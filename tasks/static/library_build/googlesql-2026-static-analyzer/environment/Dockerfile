# The working machine: Python 3, Go and Rust (standard libraries only) and a C and C++ toolchain;
# the brief's contract files in /app; GoogleSQL 2026.12.1's reference documentation in /app/docs;
# the analysts' example catalogs, scripts and sessions with their results in /app/examples; and an
# empty /app/analyzer for the analyzer. No SQL parser or analyzer library is installed; Python's
# sqlite3 module and the SQLite shared library that Debian's Python packages bring are removed. The image
# is checked for all of these when it is built.
ARG BASE_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

# Root runs programs by name from its PATH after the work ends, so no directory on that PATH,
# nothing in one and none of their parents may be writable by another user: the Rust image leaves
# /usr/local/cargo and /usr/local/rustup writable by everyone, and they are closed here and checked.
# The user `dev` builds with its own CARGO_HOME.
FROM ${BASE_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 golang-go g++ procps \
    && rm -rf /var/lib/apt/lists/*
ENV CARGO_HOME=/home/dev/.cargo CARGO_NET_OFFLINE=true GOPROXY=off GOFLAGS=-mod=mod \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN set -eu; \
    rm -rf /usr/lib/python3*/sqlite3 /usr/lib/python3*/lib-dynload/_sqlite3*; \
    find / -xdev \( -path /proc -o -path /sys \) -prune -o -name 'libsqlite3.so*' -exec rm -f {} +; \
    if python3 -c 'import sqlite3' 2>/dev/null; then echo "a SQL library is still importable" >&2; exit 1; fi; \
    hits=$(find / -xdev \( -path /proc -o -path /sys \) -prune -o \
           \( -iname '*sqlglot*' -o -iname '*sqlparse*' -o -iname '*sqlfluff*' -o -iname '*zetasql*' \
              -o -iname '*googlesql*' -o -iname '*sqlparser*' -o -name 'libsqlite3.so*' -o -name '_sqlite3*' \) \
           -print); \
    if [ -n "$hits" ]; then echo "SQL parser files in the image: $hits" >&2; exit 1; fi; \
    useradd --create-home --shell /bin/bash dev; \
    mkdir -p /home/dev/.cargo /app/analyzer/bin; \
    chown -R dev:dev /home/dev /app/analyzer; \
    chmod -R go-w /usr/local/cargo /usr/local/rustup
COPY brief/ /app/
COPY docs/ /app/docs/
COPY examples/ /app/examples/
COPY pack/ /usr/local/lib/analyzer-pack/
RUN set -eu; \
    chown -R root:root /app/docs /app/examples /app/INTERFACE.md /app/CATALOG.md /app/MESSAGES.md /app/FEATURES.md \
        /usr/local/lib/analyzer-pack; \
    chmod -R a+rX,go-w /app/docs /app/examples; \
    chmod 0644 /app/INTERFACE.md /app/CATALOG.md /app/MESSAGES.md /app/FEATURES.md; \
    chmod 0700 /usr/local/lib/analyzer-pack /usr/local/lib/analyzer-pack/pack-analyzer; \
    mkdir -p -m 0700 /var/lib/analyzer-pack /var/lib/analyzer-pack/out; \
    bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done); \
    if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app
