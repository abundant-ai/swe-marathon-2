# The separate image that runs the submitted plugin on the release set: the editor's plugin host
# (built from runner/host against the wasmtime 51.0.0 C API), the Sluice replay program (built
# from runner/sim), python3, the rating program and the release set with its answers. While it is
# built, the host runs a tiny module (runner/smoke.wasm) on one level and the replay program reads
# that level, so a host or replay program that cannot run stops the build.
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
COPY runner/unpack.py /fetch/unpack.py
RUN python3 -I /fetch/unpack.py "/fetch/c-api-${TARGETARCH}.tar.xz" /opt/wasmtime

FROM ${RUST_IMAGE} AS build
COPY --from=fetch /opt/wasmtime /opt/wasmtime
COPY runner/host/ /build/host/
COPY runner/sim/ /build/sim/
RUN set -eu; \
    cc -O2 -std=c11 -Wall -I/opt/wasmtime/include /build/host/sluice_host.c /opt/wasmtime/lib/libwasmtime.a \
       -lpthread -ldl -lm -o /opt/sluice-host; \
    cd /build/sim; \
    CARGO_HOME=/tmp/cargo-home cargo build --release --offline --locked; \
    cp target/release/sluice-replay /opt/sluice-replay

# The checking machine. Root runs programs by name from its PATH while the check works and after
# it, so no directory on that PATH, nothing in one and none of their parents may be writable by
# another user; the last step checks that, and that nothing else on the disk outside the shared
# temporary directories is writable by every user. Python and Perl run for root only. The plugin
# itself runs as the user sluicerun, which can read neither the release set nor its answers; while
# the image is built, the host runs a tiny known-good module (runner/smoke.wasm, kept for the
# rating's own first run) on one level as that user, from a work directory made the way the rating
# makes them, so a host, a user or a permission that cannot run stops the build.
FROM ${PY_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN groupadd --system sluicerun \
    && useradd --system --gid sluicerun --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin sluicerun
COPY --from=build /opt/sluice-host /opt/sluice-replay /usr/local/lib/sluice/
COPY runner/smoke.wasm /usr/local/lib/sluice/smoke.wasm
COPY test.sh verify.py /tests/
COPY private/ /tests/private/
RUN mkdir -p /app /logs/verifier \
    && mkdir -p -m 0700 /var/lib/sluice \
    && mkdir -p -m 0755 /srv/sluice-rating \
    && chown -R root:root /tests /usr/local/lib/sluice /srv/sluice-rating /var/lib/sluice \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && chmod 0755 /usr/local/lib/sluice /usr/local/lib/sluice/sluice-host /usr/local/lib/sluice/sluice-replay \
    && chmod 0644 /usr/local/lib/sluice/smoke.wasm \
    && { /usr/local/lib/sluice/sluice-replay >/dev/null 2>&1; test $? -eq 2; } \
    && { /usr/local/lib/sluice/sluice-host >/dev/null 2>&1; test $? -eq 2; } \
    && lvl=$(ls /tests/private/levels/*.lvl | head -n 1) \
    && python3 -I -B -c 'import os, pwd, shutil, subprocess, sys, tempfile; \
pw = pwd.getpwnam("sluicerun"); \
work = tempfile.mkdtemp(prefix="smoke-", dir="/srv/sluice-rating"); os.chmod(work, 0o755); \
mod = os.path.join(work, "smoke.wasm"); shutil.copyfile("/usr/local/lib/sluice/smoke.wasm", mod); os.chmod(mod, 0o444); \
lane = tempfile.mkdtemp(prefix="lane-", dir=work); os.chown(lane, pw.pw_uid, pw.pw_gid); os.chmod(lane, 0o700); \
out, st = os.path.join(lane, "out"), os.path.join(lane, "stats"); \
r = subprocess.run(["/usr/local/lib/sluice/sluice-host", "--out", out, "--stats", st, mod], stdin=open(sys.argv[1], "rb"), \
    cwd=lane, env={"PATH": "/usr/bin:/bin"}, user=pw.pw_uid, group=pw.pw_gid, extra_groups=[], timeout=120); \
stats, data = open(st).read(), open(out, "rb").read(); \
shutil.rmtree(work); \
ok = r.returncode == 0 and "\"status\":\"exited\"" in stats and data.splitlines()[-1:] == [b"{\"verdict\":\"unknown\"}"]; \
print("smoke as sluicerun:", stats.strip()); sys.exit(0 if ok else 1)' "$lvl" \
    && /usr/local/lib/sluice/sluice-replay "$lvl" --plans /dev/null \
    && test -z "$(ls -A /srv/sluice-rating)" \
    && chmod 0700 "$(readlink -f /usr/local/bin/python3)" \
    && { for f in /usr/bin/perl /usr/bin/perl5.*; do if [ -e "$f" ]; then chmod 0700 "$(readlink -f "$f")"; fi; done; } \
    && find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -exec chmod o-w {} + \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           [ -d "$d" ] || continue; \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /
