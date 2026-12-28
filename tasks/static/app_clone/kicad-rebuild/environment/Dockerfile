# The official KiCad 10.0.8 image (Debian 13, amd64), pinned by digest, with KiCad made
# execute-only and a toolchain for the rebuild added, including the headers of OpenCASCADE 7.8,
# whose libraries KiCad's 3D output uses. Build context: this folder.
FROM kicad/kicad@sha256:3f4a01786dfbe803a65f345c3342b765db9add913f5e9448f8356793714ddc34
USER root
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        build-essential cmake ninja-build pkg-config python3 python3-dev python3-venv python3-numpy \
        python3-pil golang-go rustc cargo zlib1g-dev libfreetype-dev libfontconfig-dev \
        poppler-utils librsvg2-bin ghostscript \
        libocct-foundation-dev libocct-modeling-data-dev libocct-modeling-algorithms-dev \
        libocct-ocaf-dev libocct-data-exchange-dev libocct-visualization-dev \
        git ripgrep jq less procps file unzip xz-utils bzip2 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# KiCad's programs are setgid kicadgold, mode 2711: they can be run but not read. Its own shared
# libraries and .kiface plug-ins are readable by that group only; they are in the default linker
# path, which setgid programs still use. Removed: the Python scripting module and plugins (KiCad
# code in readable form), the Python demo, the sudo membership of the image's user, and the
# template projects (only the default project, library tables and drawing sheets stay).
RUN groupadd --system kicadgold \
    && (gpasswd -d kicad sudo || true) \
    && useradd --uid 10001 --create-home --shell /bin/bash dev \
    && rm -f /usr/lib/python3/dist-packages/pcbnew.py /usr/lib/python3/dist-packages/_pcbnew.so \
    && rm -rf /usr/share/kicad/plugins /usr/share/kicad/scripting /usr/share/kicad/demos/python_scripts_examples \
    && find /usr/share/kicad/template -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} + \
    && for f in /usr/bin/kicad /usr/bin/kicad-cli /usr/bin/eeschema /usr/bin/pcbnew /usr/bin/gerbview \
                /usr/bin/pl_editor /usr/bin/pcb_calculator /usr/bin/bitmap2component; do \
           if [ -e "$f" ]; then chown root:kicadgold "$f" && chmod 2711 "$f"; fi; done \
    && for f in /usr/bin/_*.kiface /usr/lib/x86_64-linux-gnu/libkicommon.so* /usr/lib/x86_64-linux-gnu/libkigal.so* \
                /usr/lib/x86_64-linux-gnu/libkiapi.so* /usr/lib/x86_64-linux-gnu/libkicad_3dsg.so*; do \
           if [ ! -L "$f" ]; then chown root:kicadgold "$f" && chmod 0640 "$f"; fi; done \
    && chown -R root:kicadgold /usr/lib/x86_64-linux-gnu/kicad \
    && find /usr/lib/x86_64-linux-gnu/kicad -type d -exec chmod 0750 {} + \
    && find /usr/lib/x86_64-linux-gnu/kicad -type f -exec chmod 0640 {} + \
    && mkdir -p /app/rebuild /app/libraries \
    && cp -a /usr/share/kicad/demos /app/demos \
    && ln -s /usr/share/kicad/symbols /app/libraries/symbols \
    && ln -s /usr/share/kicad/footprints /app/libraries/footprints \
    && chown -R dev:dev /app
# The published KiCad 10.0 manuals and file-format reference.
COPY docs/ /app/docs/
# Samples of the other inputs kicad-cli reads: one board per importer and two projects in KiCad's
# legacy formats, from KiCad's own test data.
COPY --chown=dev:dev samples/ /app/samples/
# Time left of the agent's 12 hours: `bash /app/timer.sh`.
COPY timer.sh /app/timer.sh
WORKDIR /app
USER dev
