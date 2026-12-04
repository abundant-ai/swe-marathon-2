# The separate image that signs off the delivered AI module: the sandbox (seat-host, built from
# runner/host against the wasmtime 51.0.0 C API), the judge (built from runner/judge with the
# game engine and runner), the five house AIs (built for wasm32-wasip1 from private/house), the
# sign-off maps and blunder-book positions, and the signing program. While it is built, house
# level 1 plays itself on a sign-off map as the run user, so a sandbox, a judge, a user or a
# permission that cannot run stops the build.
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
COPY runner/unpack.py /fetch/unpack.py
RUN python3 -I /fetch/unpack.py "/fetch/c-api-${TARGETARCH}.tar.xz" /opt/wasmtime \
    && python3 -I /fetch/unpack.py /fetch/rust-std-wasm32-wasip1.tar.xz /opt/rust-std

FROM ${RUST_IMAGE} AS build
COPY --from=fetch /opt/wasmtime /opt/wasmtime
COPY --from=fetch /opt/rust-std/rust-std-wasm32-wasip1/lib/rustlib/wasm32-wasip1 /tmp/wasip1
COPY runner/engine/ /build/engine/
COPY runner/arena/ /build/arena/
COPY runner/judge/ /build/judge/
COPY runner/host/ /build/host/
COPY private/house/ /build/
RUN set -eu; \
    cp -R /tmp/wasip1 "$(rustc --print sysroot)/lib/rustlib/wasm32-wasip1"; \
    mkdir -p /opt/out/house; \
    cc -O2 -std=c11 -Wall -I/opt/wasmtime/include /build/host/seat_host.c /opt/wasmtime/lib/libwasmtime.a \
       -lpthread -ldl -lm -o /opt/out/seat-host; \
    cd /build/judge; CARGO_HOME=/tmp/cargo-home cargo build --release --offline --locked; \
    cp target/release/judge /opt/out/judge; \
    for l in 1 2 3 4 5; do \
      cd /build/l$l; \
      CARGO_HOME=/tmp/cargo-home cargo build --release --offline --locked --target wasm32-wasip1; \
      cp target/wasm32-wasip1/release/house_l$l.wasm /opt/out/house/l$l.wasm; \
    done

# The checking machine. Root runs programs by name from its PATH while the check works and after
# it, so no directory on that PATH, nothing in one and none of their parents may be writable by
# another user; the last step checks that, and that nothing else on the disk outside the shared
# temporary directories is writable by every user. Python and Perl run for root only. Modules
# run as the user vfrun, which can read neither the house AIs' sources nor the maps, positions
# and values, only the copies of one game's modules and map that the signing program puts in a
# fresh work directory.
FROM ${PY_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN groupadd --system vfrun \
    && useradd --system --gid vfrun --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin vfrun
COPY --from=build /opt/out/seat-host /opt/out/judge /usr/local/lib/veinfront/
COPY --from=build /opt/out/house/ /tests/private/house/
COPY test.sh verify.py /tests/
COPY private/maps/ /tests/private/maps/
COPY private/book/ /tests/private/book/
COPY private/gold.json /tests/private/gold.json
RUN mkdir -p /app /logs/verifier \
    && mkdir -p -m 0700 /var/lib/veinfront \
    && mkdir -p -m 0755 /srv/veinfront-signoff \
    && chown -R root:root /tests /usr/local/lib/veinfront /srv/veinfront-signoff /var/lib/veinfront \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && chmod 0755 /usr/local/lib/veinfront /usr/local/lib/veinfront/seat-host /usr/local/lib/veinfront/judge \
    && map=$(ls /tests/private/maps/*.map | head -n 1) \
    && python3 -I -B -c 'import json, os, pwd, shutil, subprocess, sys, tempfile; \
pw = pwd.getpwnam("vfrun"); \
work = tempfile.mkdtemp(prefix="smoke-", dir="/srv/veinfront-signoff"); os.chmod(work, 0o755); \
[shutil.copyfile(s, os.path.join(work, d)) for s, d in ((sys.argv[1], "map.map"), ("/tests/private/house/l1.wasm", "a.wasm"))]; \
[os.chmod(os.path.join(work, d), 0o444) for d in ("map.map", "a.wasm")]; \
r = subprocess.run(["/usr/local/lib/veinfront/judge", "play", "--map", work + "/map.map", "--seat0", work + "/a.wasm", \
    "--seat1", work + "/a.wasm", "--seed", "1", "--host", "/usr/local/lib/veinfront/seat-host"], cwd=work, \
    env={"PATH": "/usr/bin:/bin"}, user=pw.pw_uid, group=pw.pw_gid, extra_groups=[], capture_output=True, timeout=600); \
shutil.rmtree(work); \
res = json.loads(r.stdout.decode().strip().splitlines()[-1]); \
print("smoke as vfrun:", res); \
ok = r.returncode == 0 and all(s["trapped"] == 0 and s["out_of_fuel"] == 0 and not s["not_loaded"] for s in res["seats"]); \
sys.exit(0 if ok else 1)' "$map" \
    && test -z "$(ls -A /srv/veinfront-signoff)" \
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
