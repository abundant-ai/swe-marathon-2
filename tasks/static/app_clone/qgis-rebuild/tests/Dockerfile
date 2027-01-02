# Verifier image for qgis-rebuild:
# Stage 1 (`gold`): installs frozen QGIS 3.40.6 (`qgis=3.40.6+dfsg-1`), strips Python bindings
# and out-of-scope providers, relocates the complete runtime into `/opt/gold`, and runs
# `verifier/harvest/gen_cases.py` to record deterministic reference outputs into `/data/qgis-tests`.
# Stage 2 (runtime verifier): clean Debian Trixie WITHOUT QGIS installed in `/usr`, matching the
# exact explicit `-dev` packages and pinned fonts of `environment/Dockerfile` (`fc-match` asserted),
# adding root-only `/opt/gold`, `/data/qgis-tests`, `/opt/cmp`, `/opt/cua-venv`, isolated Xephyr +
# openbox desktop stack, and unprivileged worker UIDs 10001 & 10100..10163.
# Build context: this folder.

FROM debian@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c AS gold
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        qgis=3.40.6+dfsg-1 \
        python3 python3-numpy python3-gdal \
        xvfb xauth \
        fonts-liberation2 fonts-dejavu-core fontconfig \
    && rm -rf /var/lib/apt/lists/* \
    && fc-match 'Sans' | grep -q 'DejaVu Sans' \
    && fc-match 'Serif' | grep -q 'DejaVu Serif' \
    && fc-match 'Monospace' | grep -q 'DejaVu Sans Mono' \
    && fc-match 'Liberation Sans' | grep -q 'Liberation Sans' \
    && fc-match 'Liberation Mono' | grep -q 'Liberation Mono'

# Strip Python bindings and out-of-scope providers, then stage relocatable runtime in /opt/gold.
RUN rm -rf /usr/share/qgis/python /usr/lib/libqgispython* /usr/lib/python3/dist-packages/qgis \
        /usr/lib/qgis/plugins/libprovider_postgres*.so \
        /usr/lib/qgis/plugins/libprovider_hana.so \
        /usr/lib/qgis/plugins/libprovider_mssql.so \
        /usr/lib/qgis/plugins/libprovider_arcgis*.so \
        /usr/lib/qgis/plugins/libauthmethod_oauth2.so \
    && mkdir -p /opt/gold/bin /opt/gold/lib/qgis /opt/gold/share \
    && cp -a /usr/bin/qgis.bin /opt/gold/bin/qgis.bin \
    && cp -a /usr/bin/qgis_process.bin /opt/gold/bin/qgis_process.bin \
    && cp -a /usr/lib/libqgis_*.so* /opt/gold/lib/ \
    && cp -a /usr/lib/qgis/plugins /opt/gold/lib/qgis/plugins \
    && cp -a /usr/share/qgis /opt/gold/share/qgis \
    && printf '%s\n' '#!/bin/sh' \
        'export LD_LIBRARY_PATH="/opt/gold/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"' \
        'export QGIS_PREFIX_PATH="/opt/gold"' \
        'exec /opt/gold/bin/qgis_process.bin --no-python "$@"' > /opt/gold/bin/qgis_process \
    && printf '%s\n' '#!/bin/sh' \
        'export LD_LIBRARY_PATH="/opt/gold/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"' \
        'export QGIS_PREFIX_PATH="/opt/gold"' \
        'exec /opt/gold/bin/qgis.bin --noplugins "$@"' > /opt/gold/bin/qgis \
    && chmod 755 /opt/gold/bin/qgis /opt/gold/bin/qgis_process /opt/gold/bin/qgis.bin /opt/gold/bin/qgis_process.bin \
    && QT_QPA_PLATFORM=offscreen /opt/gold/bin/qgis_process --version

# Harvest deterministic reference outputs using the frozen /opt/gold QGIS 3.40.6 build.
COPY cua/make_projects.py /h/cua/make_projects.py
COPY verifier/harvest/gen_cases.py /h/verifier/harvest/gen_cases.py
RUN python3 /h/verifier/harvest/gen_cases.py /opt/gold/bin/qgis_process /data/qgis-tests

# ---------------------------------------------------------------- runtime verifier image
FROM debian@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
# Exact same explicit -dev packages and pinned fonts as environment/Dockerfile (without QGIS in /usr),
# plus runtime Qt5/OpenCL libraries required by root-only /opt/gold and the isolated CUA desktop stack.
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        build-essential cmake ninja-build pkg-config bison flex gettext git ca-certificates curl \
        python3 python3-dev python3-venv python3-numpy python3-pil python3-gdal \
        golang-go rustc cargo \
        qtbase5-dev qttools5-dev qttools5-dev-tools libqt5svg5-dev libqt5xmlpatterns5-dev \
        qtpositioning5-dev libqt5serialport5-dev qtmultimedia5-dev qtdeclarative5-dev \
        libqt5sql5-sqlite libqwt-qt5-dev libqscintilla2-qt5-dev libqca-qt5-2-dev qtkeychain-qt5-dev \
        libqt53dcore5 libqt53dextras5 libqt53dinput5 libqt53dlogic5 libqt53drender5 \
        libqt5quickwidgets5 libqt5multimediawidgets5 ocl-icd-libopencl1 \
        libgdal-dev libgeos-dev libproj-dev libspatialindex-dev libspatialite-dev libsqlite3-dev \
        libexiv2-dev libexpat1-dev libgsl-dev libprotobuf-dev protobuf-compiler libzip-dev libzstd-dev \
        zlib1g-dev libfreetype-dev libfontconfig-dev libcairo2-dev libgl1-mesa-dev libgl1-mesa-dri \
        fonts-liberation2 fonts-dejavu-core fontconfig \
        xvfb xauth xdotool xclip x11-utils poppler-utils imagemagick \
        tesseract-ocr tesseract-ocr-eng \
        at-spi2-core dbus dbus-x11 openbox xserver-xephyr scrot wmctrl webp \
        ripgrep jq less procps file unzip xz-utils bzip2 util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && fc-match 'Sans' | grep -q 'DejaVu Sans' \
    && fc-match 'Serif' | grep -q 'DejaVu Serif' \
    && fc-match 'Monospace' | grep -q 'DejaVu Sans Mono' \
    && fc-match 'Liberation Sans' | grep -q 'Liberation Sans' \
    && fc-match 'Liberation Mono' | grep -q 'Liberation Mono'

RUN useradd --uid 10001 --create-home --shell /bin/bash dev \
    && for i in $(seq 0 63); do \
         uid=$((10100 + i)); \
         groupadd -g "$uid" "worker$i" \
         && useradd -M -N -u "$uid" -g "$uid" -d /nonexistent -s /usr/sbin/nologin "worker$i"; \
       done \
    && mkdir -p /app/rebuild /var/lib/qgis-grade/tmp \
    && python3 -m venv --system-site-packages /opt/cmp \
    && /opt/cmp/bin/pip install --no-cache-dir --retries 5 \
        shapely==2.1.1 pyproj==3.7.1 \
    && /opt/cmp/bin/python -I -c "from osgeo import gdal, ogr, osr, gdal_array; import shapely, pyproj, numpy, PIL" \
    && python3 -m venv /opt/cua-venv \
    && /opt/cua-venv/bin/pip install --no-cache-dir --retries 5 \
        "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.4/cua_verifier-0.1.4-py3-none-any.whl" \
    && /opt/cua-venv/bin/cua-verify run --help > /dev/null

COPY --from=gold /opt/gold /opt/gold
COPY --from=gold /data/qgis-tests /data/qgis-tests
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY cua/ /tests/cua/

RUN rm -rf /tests/verifier/harvest \
    && QT_QPA_PLATFORM=offscreen /opt/gold/bin/qgis_process --version \
    && chown -R root:root /tests /data /opt/gold /opt/cmp /opt/cua-venv /var/lib/qgis-grade \
    && chmod -R go-rwx /tests /data /opt/gold /opt/cmp /opt/cua-venv /var/lib/qgis-grade \
    && chmod 700 /tests/test.sh /tests/cua/cua_stage.sh /tests/cua/show.py
WORKDIR /app
