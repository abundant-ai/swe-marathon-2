# The official KiCad 10.0.8 image (Debian 13, amd64), pinned by digest, with KiCad made
# execute-only and a toolchain for the rebuild added, including the headers of OpenCASCADE 7.8,
# whose libraries KiCad's 3D output uses. Build context: this folder.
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
    && fc-match 'Liberation Mono' | grep -q 'Nimbus Mono PS'
# KiCad's executables are execute-only (mode 0711, root:root) without relying on setgid so they
# run reliably even under NoNewPrivs / nosuid sandboxes; its compiled shared libraries and .kiface
# plug-ins stay world-readable (0644/0755) so the dynamic loader can load them as user dev.
# Removed: the Python scripting module and plugins (KiCad code in readable form), the Python demo,
# the sudo membership of the image's user, and the template projects (only the default project,
# library tables and drawing sheets stay).
RUN (gpasswd -d kicad sudo || true) \
    && useradd --uid 10001 --create-home --shell /bin/bash dev \
    && rm -f /usr/lib/python3/dist-packages/pcbnew.py /usr/lib/python3/dist-packages/_pcbnew.so \
    && rm -rf /usr/share/kicad/plugins /usr/share/kicad/scripting /usr/share/kicad/demos/python_scripts_examples \
    && find /usr/share/kicad/template -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} + \
    && for f in /usr/bin/kicad /usr/bin/kicad-cli /usr/bin/eeschema /usr/bin/pcbnew /usr/bin/gerbview \
                /usr/bin/pl_editor /usr/bin/pcb_calculator /usr/bin/bitmap2component; do \
           if [ -e "$f" ]; then chown root:root "$f" && chmod 0711 "$f"; fi; done \
    && mkdir -p /app/rebuild /app/libraries \
    && cp -a /usr/share/kicad/demos /app/demos \
    && ln -s /usr/share/kicad/symbols /app/libraries/symbols \
    && ln -s /usr/share/kicad/footprints /app/libraries/footprints \
    && chown -R dev:dev /app \
    && setpriv --reuid=10001 --regid=10001 --clear-groups --no-new-privs /usr/bin/kicad-cli version
# The published KiCad 10.0 manuals and file-format reference.
COPY docs/ /app/docs/
# Samples of the other inputs kicad-cli reads: one board per importer and two projects in KiCad's
# legacy formats, from KiCad's own test data.
COPY --chown=dev:dev samples/ /app/samples/
# Time left of the agent's 12 hours: `bash /app/timer.sh`.
COPY timer.sh /app/timer.sh
WORKDIR /app
USER dev
