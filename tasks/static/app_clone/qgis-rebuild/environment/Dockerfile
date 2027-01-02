# Candidate environment image for qgis-rebuild:
# Uses frozen Debian Trixie QGIS 3.40.6 (`qgis=3.40.6+dfsg-1`) with Python bindings, Python
# source/plugins, and out-of-scope database/network providers stripped, binaries locked execute-only
# (`0711` root:root, works under NoNewPrivs), explicit `-dev` packages and pinned fonts (`fc-match`
# asserted at build time), offline QGIS 3.40 Desktop User Guide, and clean sample GIS datasets.
# Build context: this folder.

FROM debian@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c AS assets
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        ca-certificates curl poppler-utils python3 python3-numpy python3-gdal \
    && rm -rf /var/lib/apt/lists/*

# Official QGIS 3.40 Desktop User Guide (PDF + plain-text extraction for offline search).
RUN mkdir -p /docs \
    && curl -sSfL --retry 5 --retry-all-errors --retry-delay 5 \
        -o /docs/QGIS-3.40-DesktopUserGuide-en.pdf \
        https://docs.qgis.org/3.40/pdf/en/QGIS-3.40-DesktopUserGuide-en.pdf \
    && echo "0a673f01cfa5935c23006586b3952e6fee3650e502b453f50af1444e9e30da0c  /docs/QGIS-3.40-DesktopUserGuide-en.pdf" | sha256sum -c - \
    && pdftotext /docs/QGIS-3.40-DesktopUserGuide-en.pdf /docs/QGIS-3.40-DesktopUserGuide-en.txt

COPY make_samples.py /tmp/make_samples.py
RUN python3 /tmp/make_samples.py /samples && rm -f /tmp/make_samples.py

# ---------------------------------------------------------------- candidate image
FROM debian@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        qgis=3.40.6+dfsg-1 \
        build-essential cmake ninja-build pkg-config bison flex gettext git ca-certificates \
        python3 python3-dev python3-venv python3-numpy python3-pil python3-gdal \
        golang-go rustc cargo \
        qtbase5-dev qttools5-dev qttools5-dev-tools libqt5svg5-dev libqt5xmlpatterns5-dev \
        qtpositioning5-dev libqt5serialport5-dev qtmultimedia5-dev qtdeclarative5-dev \
        libqt5sql5-sqlite libqwt-qt5-dev libqscintilla2-qt5-dev libqca-qt5-2-dev qtkeychain-qt5-dev \
        libgdal-dev libgeos-dev libproj-dev libspatialindex-dev libspatialite-dev libsqlite3-dev \
        libexiv2-dev libexpat1-dev libgsl-dev libprotobuf-dev protobuf-compiler libzip-dev libzstd-dev \
        zlib1g-dev libfreetype-dev libfontconfig-dev libcairo2-dev libgl1-mesa-dev libgl1-mesa-dri \
        fonts-liberation2 fonts-dejavu-core fontconfig \
        xvfb xauth xdotool xclip x11-utils poppler-utils imagemagick \
        at-spi2-core dbus \
        ripgrep jq less procps file unzip xz-utils bzip2 \
    && rm -rf /var/lib/apt/lists/* \
    && fc-match 'Sans' | grep -q 'DejaVu Sans' \
    && fc-match 'Serif' | grep -q 'DejaVu Serif' \
    && fc-match 'Monospace' | grep -q 'DejaVu Sans Mono' \
    && fc-match 'Liberation Sans' | grep -q 'Liberation Sans' \
    && fc-match 'Liberation Mono' | grep -q 'Liberation Mono'

# Strip readable Python QGIS bindings/plugins and out-of-scope enterprise/network providers.
# Lock underlying QGIS ELF binaries execute-only (`0711` root:root, NoNewPrivs-safe).
RUN rm -rf /usr/share/qgis/python /usr/lib/libqgispython* /usr/lib/python3/dist-packages/qgis \
        /usr/lib/qgis/plugins/libprovider_postgres*.so \
        /usr/lib/qgis/plugins/libprovider_hana.so \
        /usr/lib/qgis/plugins/libprovider_mssql.so \
        /usr/lib/qgis/plugins/libprovider_arcgis*.so \
        /usr/lib/qgis/plugins/libauthmethod_oauth2.so \
    && printf '%s\n' '#!/bin/sh' 'exec /usr/bin/qgis_process.bin --no-python "$@"' > /usr/bin/qgis_process \
    && printf '%s\n' '#!/bin/sh' 'exec /usr/bin/qgis.bin --noplugins "$@"' > /usr/bin/qgis \
    && chown root:root /usr/bin/qgis /usr/bin/qgis.bin /usr/bin/qgis_process /usr/bin/qgis_process.bin \
    && chmod 0755 /usr/bin/qgis /usr/bin/qgis_process \
    && chmod 0711 /usr/bin/qgis.bin /usr/bin/qgis_process.bin \
    && ldconfig \
    && useradd --uid 10001 --create-home --shell /bin/bash dev \
    && mkdir -p /app/rebuild && chown -R dev:dev /app/rebuild \
    && setpriv --reuid=10001 --regid=10001 --clear-groups --no-new-privs \
         env -i PATH=/usr/bin:/bin HOME=/tmp QT_QPA_PLATFORM=offscreen \
         /usr/bin/qgis_process --version

COPY --from=assets /docs/ /app/docs/
COPY --from=assets --chown=dev:dev /samples/ /app/samples/
COPY timer.sh /app/timer.sh
RUN chmod 755 /app/timer.sh
WORKDIR /app
USER dev
