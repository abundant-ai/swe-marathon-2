# The separate image that runs a delivered /app/analyzer. It has the working machine's runtimes
# (Python 3 without its sqlite3 module and without the SQLite shared library, the C++ runtime), the
# checking program, and the private documents with the analyzer's recorded results, whose digest is
# checked here. No GoogleSQL build is in this image.
ARG BASE_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

# Root runs programs by name from its PATH while the check works and after it, so no directory on
# that PATH, nothing in one and none of their parents may be writable by another user; the Rust
# image's toolchain folders are closed here and checked. The delivered program runs as one of four
# unprivileged users that own nothing in the image, each with a group of its own (a run's folders
# are open to that group alone); the last step checks that nothing on the disk is writable by every
# user but the shared temporary folders.
FROM ${BASE_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 golang-go g++ procps \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN set -eu; \
    rm -rf /usr/lib/python3*/sqlite3 /usr/lib/python3*/lib-dynload/_sqlite3*; \
    find / -xdev \( -path /proc -o -path /sys \) -prune -o -name 'libsqlite3.so*' -exec rm -f {} +; \
    if [ -n "$(find / -xdev \( -path /proc -o -path /sys \) -prune -o \( -name 'libsqlite3.so*' -o -name '_sqlite3*' \) -print)" ]; then \
      echo "a SQL library is still installed" >&2; exit 1; fi; \
    for tool in unshare setpriv prlimit; do command -v "$tool" > /dev/null || { echo "missing $tool" >&2; exit 1; }; done; \
    prlimit --data=2147483648:2147483648 -- true; \
    for u in gq-run1 gq-run2 gq-run3 gq-run4; do \
      useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$u"; \
    done; \
    test "$(for u in gq-run1 gq-run2 gq-run3 gq-run4; do id -g "$u"; done | sort -u | grep -vx 0 | wc -l)" = 4; \
    chmod -R go-w /usr/local/cargo /usr/local/rustup; \
    bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done); \
    if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY test.sh verify.py gold.sha256 /tests/
COPY gsqlscore/ /tests/gsqlscore/
COPY private/ /tests/private/
RUN set -eu; \
    cd /tests && sha256sum -c gold.sha256; \
    mkdir -p /app/analyzer /logs/verifier; \
    mkdir -p -m 0700 /var/lib/analyzer-pack /var/lib/analyzer-pack/out; \
    chown -R root:root /tests; \
    chmod -R go-rwx /tests; \
    chmod 0700 /tests/test.sh; \
    open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print); \
    if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /
