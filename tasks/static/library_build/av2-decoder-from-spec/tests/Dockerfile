# The checking machine, built apart from the working machine. Its record stage makes the private
# stream set from the plan in private/ and records what AVM v1.0.0 decodes from each stream; the final
# image holds the checking program, the streams and the recorded output, and the same toolchains as
# the working machine. No AV2 encoder or decoder reaches the final image.
ARG RUST_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

FROM ${RUST_IMAGE} AS tools
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends git ca-certificates \
       cmake make g++ perl python3 meson ninja-build \
    && rm -rf /var/lib/apt/lists/*
COPY sources/ /src/sources/

# AVM v1.0.0, the AV2 reference software, from github.com/AOMediaCodec/avm at tag v1.0.0 (commit
# 966a7d7c), each file checked against its SHA-256 in sources/avm-v1.0.0.sha256.
FROM tools AS avm
RUN sh /src/sources/fetch_pinned.sh https://github.com/AOMediaCodec/avm.git \
       966a7d7cd6fcf60360caf5dc413b2aeeb65e144d /src/sources/avm-v1.0.0.sha256 /opt/avm

# enc: the encoder. g: the decoder exactly as the reference solution builds it (plain C, -O2).
# g0: the same decoder unoptimised and single-threaded. acct: the inspect tool, which reports the
# symbols each decoding function reads; a failed acct build only removes that report.
FROM avm AS enc
RUN cmake -S /opt/avm -B /b -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS_RELEASE=-O2 \
       -DCMAKE_CXX_FLAGS_RELEASE=-O2 -DAVM_TARGET_CPU=generic -DENABLE_TESTS=0 -DENABLE_DOCS=0 \
       -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=0 -DCONFIG_WEBM_IO=0 -DCONFIG_TENSORFLOW_LITE=0 \
       -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 > /dev/null \
    && make -C /b -j"$(nproc)" avmenc > /dev/null \
    && mkdir -p /out && cp /b/avmenc /out/avmenc

FROM avm AS g
RUN cmake -S /opt/avm -B /b -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS_RELEASE=-O2 \
       -DCMAKE_CXX_FLAGS_RELEASE=-O2 -DAVM_TARGET_CPU=generic -DCONFIG_AV2_ENCODER=0 -DENABLE_TESTS=0 \
       -DENABLE_DOCS=0 -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=0 -DCONFIG_WEBM_IO=0 -DCONFIG_TENSORFLOW_LITE=0 \
       -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 > /dev/null \
    && make -C /b -j"$(nproc)" avmdec > /dev/null \
    && mkdir -p /out && cp /b/avmdec /out/avmdec

FROM avm AS g0
RUN cmake -S /opt/avm -B /b -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS_RELEASE=-O0 \
       -DCMAKE_CXX_FLAGS_RELEASE=-O0 -DAVM_TARGET_CPU=generic -DCONFIG_MULTITHREAD=0 -DCONFIG_AV2_ENCODER=0 \
       -DENABLE_TESTS=0 -DENABLE_DOCS=0 -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=0 -DCONFIG_WEBM_IO=0 \
       -DCONFIG_TENSORFLOW_LITE=0 -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 > /dev/null \
    && make -C /b -j"$(nproc)" avmdec > /dev/null \
    && mkdir -p /out && cp /b/avmdec /out/avmdec

FROM avm AS acct
RUN mkdir -p /out \
    && if cmake -S /opt/avm -B /b -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS_RELEASE=-O2 \
          -DCMAKE_CXX_FLAGS_RELEASE=-O2 -DAVM_TARGET_CPU=generic -DCONFIG_AV2_ENCODER=0 -DCONFIG_ACCOUNTING=1 \
          -DCONFIG_INSPECTION=1 -DENABLE_TESTS=0 -DENABLE_DOCS=0 -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=1 \
          -DCONFIG_WEBM_IO=0 -DCONFIG_TENSORFLOW_LITE=0 -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 \
          > /dev/null 2>&1 \
       && make -C /b -j"$(nproc)" inspect > /dev/null 2>&1; then cp /b/inspect /out/inspect; \
       else touch /out/UNAVAILABLE; fi

# m: AVM's main branch at commit 20ae314b (2026-12-03), a later state of the same decoder; a failed
# build only removes it from the cross-check.
FROM tools AS m
RUN sh /src/sources/fetch_pinned.sh https://github.com/AOMediaCodec/avm.git \
       20ae314bdde91106d0ed11272875d711557dfddb /src/sources/avm-main.sha256 /opt/avm-main \
    && mkdir -p /out \
    && if cmake -S /opt/avm-main -B /b -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release \
          -DCMAKE_C_FLAGS_RELEASE=-O2 -DCMAKE_CXX_FLAGS_RELEASE=-O2 -DAVM_TARGET_CPU=generic \
          -DCONFIG_AV2_ENCODER=0 -DENABLE_TESTS=0 -DENABLE_DOCS=0 -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=0 \
          -DCONFIG_WEBM_IO=0 -DCONFIG_TENSORFLOW_LITE=0 -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 \
          > /dev/null 2>&1 \
       && make -C /b -j"$(nproc)" avmdec > /dev/null 2>&1; then cp /b/avmdec /out/avmdec; \
       else touch /out/UNAVAILABLE; fi

# d: dav2d, an independent AV2 decoder written by VideoLAN, at commit d81bc0b6 (2026-12-02), from
# code.videolan.org/videolan/dav2d, each file checked against its SHA-256 in sources/dav2d.sha256;
# plain C.
FROM tools AS d
RUN sh /src/sources/fetch_pinned.sh https://code.videolan.org/videolan/dav2d.git \
       d81bc0b6e6e6957abcc6e2d5a221ef9d8a8cb4e8 /src/sources/dav2d.sha256 /opt/dav2d \
    && meson setup /b /opt/dav2d --buildtype=release -Denable_asm=false -Denable_tests=false \
       -Denable_tools=true -Denable_examples=false -Denable_docs=false -Dxxhash_muxer=disabled > /dev/null \
    && ninja -C /b > /dev/null \
    && mkdir -p /out && cp /b/tools/dav2d /out/dav2d

# The private stream set and its recorded output (record.py).
FROM tools AS record
COPY --from=enc /out/ /opt/bin/g/
COPY --from=g /out/ /opt/bin/g/
COPY --from=g0 /out/ /opt/bin/g0/
COPY --from=m /out/ /opt/bin/m/
COPY --from=d /out/ /opt/bin/d/
COPY --from=acct /out/ /opt/bin/acct/
COPY private/ /record/private/
COPY record.py /record/record.py
RUN cc -O2 -o /record/private/content /record/private/content.c -lm \
    && python3 -I -B /record/record.py /record/private /opt/bin /record/out

# The checking machine. Root runs programs by name from its PATH while the check works and after it,
# so no directory on that PATH, nothing in one and none of their parents may be writable by another
# user: the Rust image leaves its toolchain writable by everyone, and here all of it is closed. The
# last steps check that no file on the disk outside the shared temporary folders is writable by every
# user, and that no AV2 or AV1 codec is installed.
FROM ${RUST_IMAGE}
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 clang g++ make cmake perl \
    && rm -rf /var/lib/apt/lists/*
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    PATH=/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN for u in builder run1 run2 run3 run4; do \
      useradd --system --no-create-home --shell /usr/sbin/nologin "$u"; done \
    && rm -rf /usr/local/cargo/registry /usr/local/cargo/git \
    && chmod -R go-w /usr/local/cargo /usr/local/rustup \
    && bad=$(for d in $(echo "$PATH" | tr : ' '); do \
           find -L "$d" -maxdepth 1 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
           p=$(readlink -f "$d"); while [ "$p" != / ]; do \
             find "$p" -maxdepth 0 \( ! -user root -o -perm -o+w -o \( -perm -g+w ! -group root \) \) -print; \
             p=$(dirname "$p"); done; \
         done) \
    && if [ -n "$bad" ]; then echo "writable by others on root's PATH: $bad" >&2; exit 1; fi
COPY test.sh verify.py scoring.py /tests/
COPY --from=record /record/out/ /tests/private/
RUN mkdir -p /app/decoder /var/lib/fsmaint/out /logs/verifier \
    && chown -R root:root /tests \
    && chmod -R go-rwx /tests \
    && chmod 0700 /tests/test.sh \
    && found=$(find / -xdev \( -name 'avmenc*' -o -name 'avmdec*' -o -name 'dav2d' \
           -o -name 'libavm*' -o -name 'libdav2d*' -o -name 'libaom*' -o -name 'libdav1d*' -o -name 'ffmpeg*' \
           -o -name 'libavcodec*' \) -print) \
    && if [ -n "$found" ]; then echo "a codec is installed: $found" >&2; exit 1; fi \
    && open=$(find / -xdev -perm -0002 ! -type l ! -path /tmp ! -path /var/tmp ! -path /run/lock -print) \
    && if [ -n "$open" ]; then echo "writable by every user: $open" >&2; exit 1; fi
WORKDIR /
