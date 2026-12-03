# The working machine: Python 3, Go, Rust and a C and C++ toolchain, Flow's documentation in
# /app/docs, the library files the 0.343.0 build carries in /app/lib, the example projects with the
# build's recorded output in /app/examples, and an empty /app/rebuild for the new implementation.
# No Flow build is kept in it.
ARG BASE_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

# The example outputs and the library files, from Flow 0.343.0's official linux64 release archive
# (checked against its published digest), recorded here and copied out as data.
FROM ${BASE_IMAGE} AS record
ARG RECORD_JOBS=3
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*
ADD --checksum=sha256:efed5e0bba8a764cc444742ad78694d1419298fc0c1cc873c3a1e92c9b9e241a \
    https://github.com/meta/flow/releases/download/v0.343.0/flow-linux64-v0.343.0.zip \
    /record/flow-linux64-v0.343.0.zip
COPY examples-src/ /record/src/
RUN python3 -I -B /record/src/unpack_release.py /record/flow-linux64-v0.343.0.zip \
        /record/reference/flow-0.343.0/flow \
    && install -m 0755 /record/src/flow-launcher /record/reference/flow \
    && useradd --system --create-home --shell /usr/sbin/nologin recorder \
    && mkdir /record/out && chown recorder /record/out
USER recorder
RUN python3 -I -B /record/src/record_examples.py /record/reference/flow /record/src/candidates.json \
        /record/out "${RECORD_JOBS}"
USER root

# Root runs programs by name from its PATH after the work ends, so no directory on that PATH,
# nothing in one and none of their parents may be writable by another user: the Rust image leaves
# /usr/local/cargo and /usr/local/rustup writable by everyone, and they are closed here and checked.
# The user `dev` builds with its own CARGO_HOME.
FROM ${BASE_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 golang-go g++ procps \
    && rm -rf /var/lib/apt/lists/*
ENV CARGO_HOME=/home/dev/.cargo CARGO_NET_OFFLINE=true GOPROXY=off \
    LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --create-home --shell /bin/bash dev \
    && mkdir -p /home/dev/.cargo /app/rebuild /app/examples \
    && chown -R dev:dev /home/dev /app/rebuild \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup
COPY docs/ /app/docs/
COPY --from=record /record/out/lib/ /app/lib/
COPY lib-licenses/ /app/lib/
COPY --from=record /record/out/examples/ /app/examples/
COPY examples/run_examples.py /app/examples/run_examples.py
COPY pack/ /usr/local/lib/rebuild-pack/
RUN chown -R root:root /app/docs /app/lib /app/examples /usr/local/lib/rebuild-pack \
    && chmod -R a+rX,go-w /app/docs /app/lib /app/examples \
    && chmod 0700 /usr/local/lib/rebuild-pack /usr/local/lib/rebuild-pack/pack-rebuild \
    && mkdir -p -m 0700 /var/lib/rebuild-pack /var/lib/rebuild-pack/out \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app
