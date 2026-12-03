# The working machine: C, C++ and Rust toolchains with no network and no crate registry, the AV2 v1.0.0
# specification in /app/spec, eight example streams with the MD5s of their decoded frames in
# /app/examples, and the starter decoder in /app/decoder.
ARG RUST_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

FROM ${RUST_IMAGE} AS fetch
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends git ca-certificates \
       cmake make g++ perl python3 \
    && rm -rf /var/lib/apt/lists/*
COPY sources/ /src/sources/

# The AV2 Bitstream & Decoding Process Specification v1.0.0, from github.com/AOMediaCodec/av2-spec at
# commit 016ffa9c (2026-05-30): the v1.0.0 folder and the licence notice, each file checked against
# its SHA-256 in sources/av2-spec.sha256.
FROM fetch AS spec
RUN sh /src/sources/fetch_pinned.sh https://github.com/AOMediaCodec/av2-spec.git \
       016ffa9cbb0d5538f92736100f82f78733581149 /src/sources/av2-spec.sha256 /opt/av2-spec \
    && mkdir -p /opt/spec \
    && cp -R /opt/av2-spec/v1.0.0/. /opt/spec/ \
    && cp /opt/av2-spec/LICENSE /opt/spec/LICENSE

# AVM v1.0.0, the AV2 reference software, from github.com/AOMediaCodec/avm at tag v1.0.0 (commit
# 966a7d7c), each file checked against its SHA-256 in sources/avm-v1.0.0.sha256, built for plain C.
# It makes and decodes the example streams; nothing of it reaches the final image.
FROM fetch AS examples
RUN sh /src/sources/fetch_pinned.sh https://github.com/AOMediaCodec/avm.git \
       966a7d7cd6fcf60360caf5dc413b2aeeb65e144d /src/sources/avm-v1.0.0.sha256 /opt/avm \
    && cmake -S /opt/avm -B /opt/avm-build -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release \
       -DCMAKE_C_FLAGS_RELEASE=-O2 -DCMAKE_CXX_FLAGS_RELEASE=-O2 -DAVM_TARGET_CPU=generic \
       -DENABLE_TESTS=0 -DENABLE_DOCS=0 -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=0 -DCONFIG_WEBM_IO=0 \
       -DCONFIG_TENSORFLOW_LITE=0 -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 > /opt/configure.log \
    && make -C /opt/avm-build -j"$(nproc)" avmenc avmdec > /opt/make.log
COPY examples-src/ /src/examples/
RUN cc -O2 -o /src/patterns /src/examples/patterns.c -lm \
    && python3 -I -B /src/examples/make_examples.py /opt/avm-build/avmenc /opt/avm-build/avmdec \
       /src/patterns /opt/examples

# The working machine. Root runs programs by name from its PATH after the work ends, so no directory
# on that PATH, nothing in one and none of their parents may be writable by another user: the Rust
# image leaves /usr/local/cargo, its bin directory and the rustup program its entries link to
# writable by everyone, and they are closed here and checked. The user `dev` builds with its own
# CARGO_HOME.
FROM ${RUST_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 clang g++ make cmake perl \
    && rm -rf /var/lib/apt/lists/*
ENV CARGO_HOME=/home/dev/.cargo CARGO_NET_OFFLINE=true LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN useradd --create-home --shell /bin/bash dev \
    && mkdir -p /home/dev/.cargo \
    && chmod go-w /usr/local/cargo /usr/local/cargo/bin /usr/local/cargo/bin/rustup \
    && rm -rf /usr/local/cargo/registry /usr/local/cargo/git
COPY --from=spec /opt/spec/ /app/spec/
COPY --from=examples /opt/examples/ /app/examples/
COPY workspace/ /app/
COPY collect/ /usr/local/lib/fsmaint/
RUN chown -R dev:dev /home/dev /app/decoder \
    && chown -R root:root /app/spec /app/examples /app/ERRATA.md /app/HEADER-FIELDS.md /usr/local/lib/fsmaint \
    && chmod -R a+rX,go-w /app/spec /app/examples \
    && chmod 0644 /app/ERRATA.md /app/HEADER-FIELDS.md \
    && chmod 0700 /usr/local/lib/fsmaint /usr/local/lib/fsmaint/* \
    && found=$(find / -xdev \( -name 'libaom*' -o -name 'libdav1d*' -o -name 'libdav2d*' -o -name 'avmenc*' \
           -o -name 'avmdec*' -o -name 'aomdec*' -o -name 'dav1d' -o -name 'dav2d' -o -name 'ffmpeg*' \
           -o -name 'libavcodec*' -o -name 'libvpx*' -o -name 'libSvtAv1*' \) -print) \
    && if [ -n "$found" ]; then echo "another codec is installed: $found" >&2; exit 1; fi \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
WORKDIR /app
