# How the private stream set, its expected output and the example streams were made. This is not one
# of the task's images: it runs once, and its output becomes files of the task. From the task folder:
#
#   docker buildx build -f tests/record/Dockerfile --output type=local,dest=OUT .
#
# OUT then holds private/ (streams/, gold.json, meta.json: tests/private/ of the task) and examples/
# (environment/workspace/examples/ of the task). The build fails, and writes nothing, when record.py's
# gates fail. --build-arg SAMPLE=N makes only the first N planned streams of each family and rung,
# gates nothing and prints the agreement tables; its OUT is for reading, not for the task.
#
# Inputs: tests/record/private/ (plan.json, content.c, hdr/), solution/upstream/ (the reference
# solution's tree), and AVM v1.0.0, AVM main and dav2d fetched at pinned commits, every file checked
# against its SHA-256 in tests/record/sources/.
ARG RUST_IMAGE=rust:1.100.0-slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

FROM ${RUST_IMAGE} AS tools
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends git ca-certificates \
       cmake make g++ clang perl python3 meson ninja-build \
    && rm -rf /var/lib/apt/lists/*
COPY tests/record/sources/ /src/sources/

# AVM v1.0.0, the AV2 reference software, from github.com/AOMediaCodec/avm at tag v1.0.0 (commit
# 966a7d7c).
FROM tools AS avm
RUN sh /src/sources/fetch_pinned.sh https://github.com/AOMediaCodec/avm.git \
       966a7d7cd6fcf60360caf5dc413b2aeeb65e144d /src/sources/avm-v1.0.0.sha256 /opt/avm

# enc: the encoder. g: the decoder exactly as the reference solution builds it (gcc, plain C, -O2).
# g0: gcc, -O0, no threads. gc: clang, -O2. The output of g, g0 and gc must agree on every stream.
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

FROM avm AS gc
RUN CC=clang CXX=clang++ cmake -S /opt/avm -B /b -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release \
       -DCMAKE_C_FLAGS_RELEASE=-O2 -DCMAKE_CXX_FLAGS_RELEASE=-O2 -DAVM_TARGET_CPU=generic \
       -DCONFIG_AV2_ENCODER=0 -DENABLE_TESTS=0 -DENABLE_DOCS=0 -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=0 \
       -DCONFIG_WEBM_IO=0 -DCONFIG_TENSORFLOW_LITE=0 -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 \
       > /dev/null \
    && make -C /b -j"$(nproc)" avmdec > /dev/null \
    && mkdir -p /out && cp /b/avmdec /out/avmdec

# acct: the inspect tool, which reports the symbols each decoding function reads (tool coverage, for
# the record only); a failed build only removes that report.
FROM avm AS acct
RUN mkdir -p /out \
    && if cmake -S /opt/avm -B /b -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_FLAGS_RELEASE=-O2 \
          -DCMAKE_CXX_FLAGS_RELEASE=-O2 -DAVM_TARGET_CPU=generic -DCONFIG_AV2_ENCODER=0 -DCONFIG_ACCOUNTING=1 \
          -DCONFIG_INSPECTION=1 -DENABLE_TESTS=0 -DENABLE_DOCS=0 -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=1 \
          -DCONFIG_WEBM_IO=0 -DCONFIG_TENSORFLOW_LITE=0 -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 \
          > /dev/null 2>&1 \
       && make -C /b -j"$(nproc)" inspect > /dev/null 2>&1; then cp /b/inspect /out/inspect; \
       else touch /out/UNAVAILABLE; fi

# m: AVM's main branch at commit 20ae314b (2026-12-03), a later state of the same decoder. A failed
# fetch or build leaves it out; record.py then needs d.
FROM tools AS m
RUN mkdir -p /out \
    && if sh /src/sources/fetch_pinned.sh https://github.com/AOMediaCodec/avm.git \
          20ae314bdde91106d0ed11272875d711557dfddb /src/sources/avm-main.sha256 /opt/avm-main \
       && cmake -S /opt/avm-main -B /b -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release \
          -DCMAKE_C_FLAGS_RELEASE=-O2 -DCMAKE_CXX_FLAGS_RELEASE=-O2 -DAVM_TARGET_CPU=generic \
          -DCONFIG_AV2_ENCODER=0 -DENABLE_TESTS=0 -DENABLE_DOCS=0 -DENABLE_TOOLS=0 -DENABLE_EXAMPLES=0 \
          -DCONFIG_WEBM_IO=0 -DCONFIG_TENSORFLOW_LITE=0 -DCONFIG_DIP_EXT_PRUNING=0 -DCONFIG_ML_PART_SPLIT=0 \
          > /dev/null 2>&1 \
       && make -C /b -j"$(nproc)" avmdec > /dev/null 2>&1; then cp /b/avmdec /out/avmdec; \
       else touch /out/UNAVAILABLE; fi

# d: dav2d, an independent AV2 decoder written by VideoLAN, at commit d81bc0b6 (2026-12-02), from
# code.videolan.org/videolan/dav2d, plain C. A failed fetch or build leaves it out; record.py then
# needs m.
FROM tools AS d
RUN mkdir -p /out \
    && if sh /src/sources/fetch_pinned.sh https://code.videolan.org/videolan/dav2d.git \
          d81bc0b6e6e6957abcc6e2d5a221ef9d8a8cb4e8 /src/sources/dav2d.sha256 /opt/dav2d \
       && meson setup /b /opt/dav2d --buildtype=release -Denable_asm=false -Denable_tests=false \
          -Denable_tools=true -Denable_examples=false -Denable_docs=false -Dxxhash_muxer=disabled \
          > /dev/null 2>&1 \
       && ninja -C /b > /dev/null 2>&1; then cp /b/tools/dav2d /out/dav2d; \
       else touch /out/UNAVAILABLE; fi

# The reference solution, built as the checking machine builds a submission: the same base image and
# packages, `bash build.sh` from the tree's own folder, on 4 cores; the time it took is kept.
FROM ${RUST_IMAGE} AS oracle
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends python3 clang g++ make cmake perl \
    && rm -rf /var/lib/apt/lists/*
COPY solution/upstream/ /oracle/decoder/
RUN cd /oracle/decoder \
    && start=$(date +%s.%N) \
    && taskset -c 0-3 bash build.sh \
    && end=$(date +%s.%N) \
    && test -x bin/av2dec \
    && python3 -c "import json, sys; json.dump({'seconds': round(float(sys.argv[2]) - float(sys.argv[1]), 1), \
         'cores': 4}, open('/oracle/oracle-build.json', 'w'))" "$start" "$end"

FROM tools AS record
ARG SAMPLE=0
ARG BUDGET=21600
COPY --from=enc /out/ /opt/bin/enc/
COPY --from=g /out/ /opt/bin/g/
COPY --from=g0 /out/ /opt/bin/g0/
COPY --from=gc /out/ /opt/bin/gc/
COPY --from=m /out/ /opt/bin/m/
COPY --from=d /out/ /opt/bin/d/
COPY --from=acct /out/ /opt/bin/acct/
COPY --from=oracle /oracle/ /oracle/
COPY tests/record/private/ /record/private/
COPY tests/record/record.py tests/record/examples.py tests/record/patterns.c /record/
RUN cc -O2 -o /record/private/content /record/private/content.c -lm \
    && mkdir -p /opt/bin/patterns && cc -O2 -o /opt/bin/patterns/patterns /record/patterns.c -lm \
    && python3 -I -B /record/record.py /record/private /opt/bin /oracle/decoder /record/out \
       --sample "$SAMPLE" --budget "$BUDGET"

FROM scratch AS out
COPY --from=record /record/out/ /
