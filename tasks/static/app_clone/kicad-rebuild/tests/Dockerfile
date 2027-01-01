# Verifier image: the candidate's environment without KiCad, the recorded tests and the
# verifier. Build context: this folder.

# The tests, at a fixed revision of the dataset. They come in two archives, joined here:
# dataset.tar.* and more.tar.* (the 3D, render, import, python-bom and legacy runs, record ids n...).
FROM python:3.13-slim AS tests
ARG DATASET=AdnanElAssadi/kicad-rebuild-tests
ARG DATASET_REVISION=8fb2dccb1c73050a6b3b51316f644df9e67ac446
RUN pip install --no-cache-dir --retries 5 --timeout 60 huggingface_hub==2.4.0 hf_xet==1.8.0 \
    && set -eux; \
       for attempt in 1 2 3 4 5; do \
         xet=""; [ "$attempt" -gt 1 ] && xet="HF_HUB_DISABLE_XET=1"; \
         if env $xet HF_HUB_ETAG_TIMEOUT=60 HF_HUB_DOWNLOAD_TIMEOUT=120 \
           timeout -k 10 900 python3 -c "from huggingface_hub import snapshot_download; \
snapshot_download('$DATASET', repo_type='dataset', revision='$DATASET_REVISION', local_dir='/dl')"; then \
           break; \
         fi; \
         rm -rf /dl/.cache; \
         if [ "$attempt" -eq 5 ]; then exit 1; fi; \
         sleep $((attempt * 10)); \
       done \
    && mkdir -p /data /more && cat /dl/dataset.tar.[0-9]* | tar xf - -C /data \
    && mv /data/dataset /data/kicad-tests \
    && cat /dl/more.tar.[0-9]* | tar xf - -C /more \
    && cp -Rn /more/dataset/files/. /data/kicad-tests/files/ \
    && cp -Rn /more/dataset/records/. /data/kicad-tests/records/ \
    && cat /more/dataset/tests.jsonl >> /data/kicad-tests/tests.jsonl \
    && rm -rf /dl /more

# Same base and packages as environment/Dockerfile, so compile.sh builds the same way and the
# same system libraries and fonts are present; KiCad's own files are removed.
FROM kicad/kicad@sha256:3f4a01786dfbe803a65f345c3342b765db9add913f5e9448f8356793714ddc34
USER root
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        build-essential cmake ninja-build pkg-config chrpath gettext swig \
        python3 python3-dev python3-venv python3-numpy python3-pil \
        golang-go rustc cargo zlib1g-dev libbz2-dev libfreetype-dev libfontconfig-dev \
        poppler-utils librsvg2-bin ghostscript \
        libocct-foundation-dev libocct-modeling-data-dev libocct-modeling-algorithms-dev \
        libocct-ocaf-dev libocct-data-exchange-dev libocct-visualization-dev \
        libboost-date-time-dev libboost-dev libboost-filesystem-dev libboost-iostreams-dev \
        libboost-locale-dev libboost-program-options-dev libboost-regex-dev libboost-system-dev \
        libboost-test-dev libboost-thread-dev \
        libcairo2-dev libcurl4-openssl-dev libgit2-dev libglew-dev libglm-dev libgtk-3-dev \
        libngspice0-dev libnng-dev libpoppler-glib-dev libprotoc-dev libprotobuf-dev \
        protobuf-compiler libsecret-1-dev libspnav-dev libssl-dev unixodbc-dev \
        libwxgtk3.2-dev libwxgtk-webview3.2-dev libwxgtk-media3.2-dev \
        git ripgrep jq less procps file unzip xz-utils bzip2 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && fc-match 'Liberation Mono' | grep -q 'Nimbus Mono PS' \
    && rm -rf /usr/bin/kicad /usr/bin/kicad-cli /usr/bin/eeschema /usr/bin/pcbnew /usr/bin/gerbview \
              /usr/bin/pl_editor /usr/bin/pcb_calculator /usr/bin/bitmap2component /usr/bin/_*.kiface \
              /usr/lib/x86_64-linux-gnu/libkicommon.so* /usr/lib/x86_64-linux-gnu/libkigal.so* \
              /usr/lib/x86_64-linux-gnu/libkiapi.so* /usr/lib/x86_64-linux-gnu/libkicad_3dsg.so* \
              /usr/lib/x86_64-linux-gnu/kicad /usr/share/kicad \
              /usr/lib/python3/dist-packages/pcbnew.py /usr/lib/python3/dist-packages/_pcbnew.so \
              /home/kicad/.config/kicad /root/.config/kicad \
    && ldconfig \
    && (gpasswd -d kicad sudo || true) \
    && useradd --uid 10001 --create-home dev \
    && groupadd -g 10002 render \
    && useradd -M -N -u 10002 -g 10002 -d /nonexistent -s /usr/sbin/nologin render \
    && for i in $(seq 0 63); do \
           uid=$((10100 + i)); \
           groupadd -g "$uid" "worker$i" \
           && useradd -M -N -u "$uid" -g "$uid" -d /nonexistent -s /usr/sbin/nologin "worker$i"; \
       done \
    && mkdir -p /app/rebuild
COPY --from=tests /data/ /data/
COPY test.sh verify.py unstable_checks.json /tests/
COPY verifier/ /tests/verifier/
RUN chmod -R go-rwx /tests /data && chmod 700 /tests/test.sh
WORKDIR /app
