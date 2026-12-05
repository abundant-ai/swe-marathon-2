# The separate image that checks a delivered /app/rebuild. It has the working machine's toolchains
# and the same /app/lib, python3, the checking program, and the checked pairs with their expected
# results (private/gold.json, whose digest gold-sha256.txt pins). The library files come from Flow
# 0.343.0's official linux64 release archive (checked against its published digest); the release
# build itself is not kept in it.
ARG BASE_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

# The library files the release build carries, copied out the way the working image copies them
# and checked against the same digest (capture_lib.py, byte-identical in both images).
FROM ${BASE_IMAGE} AS lib
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /record \
    && curl --fail --location --silent --show-error --retry 8 --retry-all-errors --retry-delay 5 \
        --connect-timeout 30 -o /record/flow-linux64-v0.343.0.zip \
        https://github.com/meta/flow/releases/download/v0.343.0/flow-linux64-v0.343.0.zip \
    && echo "efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a  /record/flow-linux64-v0.343.0.zip" \
        | sha256sum -c -
COPY unpack_release.py capture_lib.py /record/
RUN python3 -I -B /record/unpack_release.py /record/flow-linux64-v0.343.0.zip \
        /record/build/flow \
    && useradd --system --create-home --shell /usr/sbin/nologin recorder \
    && mkdir /record/out && chown recorder /record/out
USER recorder
RUN python3 -I -B /record/capture_lib.py /record/build/flow /record/out/lib
USER root

# The checking machine. Root runs programs by name from its PATH while the check works and after
# it, so no directory on that PATH, nothing in one and none of their parents may be writable by
# another user; the Rust image's toolchain folders are closed here and checked. The delivered
# program runs as one of three unprivileged users with fixed high ids that own nothing in the
# image; the last step checks that nothing on the disk is writable by every user but the shared
# temporary folders. The system packages follow Debian 12's current versions, as in the working
# image, and toolchain-check.sh stops the build unless both images carry the same toolchains; the
# checking program needs Python 3.11 or later (it starts programs as another user), util-linux's
# ipcrm and procps.
FROM ${BASE_IMAGE}
COPY toolchain-check.sh /usr/local/lib/flowcheck/toolchain-check.sh
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 golang-go g++ procps \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    && test -x /usr/bin/ipcrm \
    && sh /usr/local/lib/flowcheck/toolchain-check.sh
ENV PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN for n in 1 2 3; do \
      useradd --uid "6100$n" --user-group --no-log-init --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin "fc-run$n"; \
    done \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY --from=lib /record/out/lib/ /app/lib/
COPY lib-licenses/ /app/lib/
COPY test.sh verify.py gold-sha256.txt /tests/
COPY flowcheck/ /tests/flowcheck/
COPY private/gold.json /tests/private/gold.json
RUN mkdir -p /app/rebuild /logs/verifier \
    && mkdir -p -m 0700 /var/lib/rebuild-pack /var/lib/rebuild-pack/out \
    && chown -R root:root /tests /app/lib \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && chmod -R a+rX,go-w /app/lib \
    && echo "$(cat /tests/gold-sha256.txt)  /tests/private/gold.json" | sha256sum -c - \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /
