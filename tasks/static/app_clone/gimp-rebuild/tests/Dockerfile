# Verifier image for gimp-rebuild: identical system packages, toolchains, and pinned fonts as
# environment/Dockerfile (without GIMP/GEGL/babl on system paths), root-only gold GIMP 3.0.8 in
# /opt/gimp-gold, generated deterministic fixtures in /data/fixtures, isolated worker UIDs,
# desktop Xvfb/Xephyr/XFCE environment, and shared cua-verifier runtime.
# Build context: this folder.

# ---------------------------------------------------------------- gold build (identical to agent)
FROM debian@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c AS gold
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        build-essential git curl ca-certificates meson ninja-build pkg-config gettext perl \
        python3 python3-dev python3-gi python3-gi-cairo xsltproc \
        gobject-introspection libgirepository1.0-dev glib-networking shared-mime-info iso-codes \
        librsvg2-bin libgtk-3-dev libcairo2-dev libpango1.0-dev libharfbuzz-dev \
        libfreetype-dev libfontconfig-dev libgdk-pixbuf-2.0-dev libglib2.0-dev \
        libatk1.0-dev libjson-glib-dev liblcms2-dev libmypaint-dev mypaint-brushes \
        libexiv2-dev libgexiv2-dev libappstream-dev libarchive-dev libunwind-dev \
        libpng-dev libjpeg-dev libtiff-dev libwebp-dev zlib1g-dev libbz2-dev liblzma-dev \
        librsvg2-dev libpoppler-glib-dev poppler-data \
        libx11-dev libxmu-dev libxext-dev libxfixes-dev libxcursor-dev libxpm-dev \
        locales xz-utils \
    && sed -i '/en_US.UTF-8/s/^# //g' /etc/locale.gen && locale-gen \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /dl
COPY src/ /dl/
RUN set -eux; \
    [ -s babl-0.1.118.tar.xz ] || curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 -o babl-0.1.118.tar.xz https://download.gimp.org/babl/0.1/babl-0.1.118.tar.xz; \
    [ -s gegl-0.4.66.tar.xz ] || curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 -o gegl-0.4.66.tar.xz https://download.gimp.org/gegl/0.4/gegl-0.4.66.tar.xz; \
    [ -s gimp-3.0.8.tar.xz ] || curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 -o gimp-3.0.8.tar.xz https://download.gimp.org/gimp/v3.0/gimp-3.0.8.tar.xz; \
    printf '%s\n' \
      'c3febe923e225c2a58f952689a89bb1db956788bfecb18a7eff6fc94da9e2469  babl-0.1.118.tar.xz' \
      '92b05855e2190868949d70cea6e9a50b163a6a441242e740a6263975379f993b  gegl-0.4.66.tar.xz' \
      'feb498acc01b26827cff1ff95aa8fb82cdd6a60d7abf773cfcd19abeafca3386  gimp-3.0.8.tar.xz' \
      > SHA256SUMS; \
    sha256sum -c SHA256SUMS; \
    mkdir -p /src; \
    tar -xJf babl-0.1.118.tar.xz -C /src; \
    tar -xJf gegl-0.4.66.tar.xz -C /src; \
    tar -xJf gimp-3.0.8.tar.xz -C /src; \
    rm -f /dl/*.tar.xz /dl/SHA256SUMS

RUN set -eux; \
    export PKG_CONFIG_PATH="/opt/gimp-gold/lib/pkgconfig:/opt/gimp-gold/share/pkgconfig"; \
    export LD_LIBRARY_PATH="/opt/gimp-gold/lib"; \
    export PATH="/opt/gimp-gold/bin:$PATH"; \
    export XDG_DATA_DIRS="/opt/gimp-gold/share:/usr/local/share:/usr/share"; \
    export GI_TYPELIB_PATH="/opt/gimp-gold/lib/girepository-1.0"; \
    export LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8; \
    m=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max); \
    case "$m" in ""|*[!0-9]*) m=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo 2>/dev/null || echo 0) ;; esac; \
    case "$m" in ""|*[!0-9]*) m=0 ;; esac; \
    n=$(nproc); j=$(( m / 536870912 )); [ "$j" -lt 1 ] && j=1; [ "$j" -gt "$n" ] && j=$n; \
    meson setup /b/babl /src/babl-0.1.118 --prefix=/opt/gimp-gold --libdir=lib --buildtype=release \
        -Dwith-docs=false -Denable-gir=true -Denable-vapi=false -Dgi-docgen=disabled \
        -Drelocatable=enabled -Dwith-lcms=enabled; \
    ninja -C /b/babl -j "$j"; \
    ninja -C /b/babl install; \
    meson setup /b/gegl /src/gegl-0.4.66 --prefix=/opt/gimp-gold --libdir=lib --buildtype=release \
        -Ddocs=false -Dgtk-doc=false -Dgi-docgen=disabled -Dworkshop=false \
        -Dintrospection=true -Dvapigen=disabled -Drelocatable=enabled \
        -Dgdk-pixbuf=enabled -Dgexiv2=enabled -Dlcms=enabled -Dlibrsvg=enabled \
        -Dlibtiff=enabled -Dwebp=enabled -Dcairo=enabled -Dpango=enabled -Dpangocairo=enabled \
        -Dpoppler=enabled -Dopenmp=enabled \
        -Dgraphviz=disabled -Djasper=disabled -Dlensfun=disabled -Dlibav=disabled \
        -Dlibraw=disabled -Dlibspiro=disabled -Dlibv4l=disabled -Dlibv4l2=disabled \
        -Dlua=disabled -Dmrg=disabled -Dmaxflow=disabled -Dopenexr=disabled \
        -Dpygobject=disabled -Dsdl1=disabled -Dsdl2=disabled -Dumfpack=disabled; \
    ninja -C /b/gegl -j "$j"; \
    ninja -C /b/gegl install; \
    meson setup /b/gimp /src/gimp-3.0.8 --prefix=/opt/gimp-gold --libdir=lib --buildtype=release \
        -Denable-console-bin=true -Denable-default-bin=enabled -Drelocatable-bundle=yes \
        -Dcheck-update=no -Dgi-docgen=disabled -Dappdata-test=disabled \
        -Dheadless-tests=disabled -Dwebkit-unmaintained=false \
        -Dvala=disabled -Djavascript=disabled -Dlua=false \
        -Daa=disabled -Dalsa=disabled -Dfits=disabled -Dghostscript=disabled \
        -Dgudev=disabled -Dheif=disabled -Dilbm=disabled -Djpeg2000=disabled \
        -Djpeg-xl=disabled -Dmng=disabled -Dopenexr=disabled -Dwmf=disabled \
        -Dlinux-input=disabled -Dprint=true -Dwebp=enabled -Dcairo-pdf=enabled \
        -Dxcursor=enabled -Dxpm=enabled -Dopenmp=enabled -Dvector-icons=true; \
    ninja -C /b/gimp -j "$j"; \
    ninja -C /b/gimp install; \
    rm -rf /b /src

# ---------------------------------------------------------------- verifier image
FROM debian@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
ENV GEGL_USE_OPENCL=no OMP_NUM_THREADS=1 GEGL_THREADS=1 BABL_TOLERANCE=0.0 GDK_RENDERING=image
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
        build-essential cmake meson ninja-build pkg-config git gettext perl xsltproc \
        python3 python3-dev python3-venv python3-numpy python3-pil python3-gi python3-gi-cairo \
        rustc cargo golang-go \
        gobject-introspection libgirepository1.0-dev glib-networking shared-mime-info iso-codes \
        librsvg2-bin libgtk-3-dev libcairo2-dev libpango1.0-dev libharfbuzz-dev \
        libfreetype-dev libfontconfig-dev libgdk-pixbuf-2.0-dev libglib2.0-dev \
        libatk1.0-dev libjson-glib-dev liblcms2-dev libmypaint-dev mypaint-brushes \
        libexiv2-dev libgexiv2-dev libappstream-dev libarchive-dev libunwind-dev \
        libpng-dev libjpeg-dev libtiff-dev libwebp-dev zlib1g-dev libbz2-dev liblzma-dev \
        librsvg2-dev libpoppler-glib-dev poppler-data \
        libx11-dev libxmu-dev libxext-dev libxfixes-dev libxcursor-dev libxpm-dev \
        fonts-dejavu-core fonts-liberation2 fontconfig locales \
        xvfb xauth xdotool xclip x11-utils scrot dbus-x11 at-spi2-core \
        ripgrep jq less procps file unzip xz-utils bzip2 ca-certificates \
        binutils util-linux iptables xserver-xephyr xrestop x11-xserver-utils \
        xfce4 xfce4-terminal wmctrl curl webp \
    && sed -i '/en_US.UTF-8/s/^# //g' /etc/locale.gen && locale-gen \
    && rm -rf /var/lib/apt/lists/* \
    && fc-cache -f \
    && fc-match 'Sans' | grep -q 'DejaVuSans\.ttf' \
    && fc-match 'Serif' | grep -q 'DejaVuSerif\.ttf' \
    && fc-match 'Monospace' | grep -q 'DejaVuSansMono\.ttf' \
    && fc-match 'Liberation Sans' | grep -q 'LiberationSans-Regular\.ttf'

COPY --from=gold /opt/gimp-gold/ /opt/gimp-gold/

# Self-contained pure-CPU wrappers for root-only gold GIMP 3.0.8
RUN set -eux; \
    mv /opt/gimp-gold/bin/gimp-3.0 /opt/gimp-gold/bin/gimp-3.0.real; \
    mv /opt/gimp-gold/bin/gimp-console-3.0 /opt/gimp-gold/bin/gimp-console-3.0.real; \
    rm -f /opt/gimp-gold/bin/gimp /opt/gimp-gold/bin/gimp-console; \
    printf '%s\n' \
      '#!/bin/sh' \
      'export PATH="/opt/gimp-gold/bin${PATH:+:$PATH}"' \
      'export LD_LIBRARY_PATH="/opt/gimp-gold/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"' \
      'export GI_TYPELIB_PATH="/opt/gimp-gold/lib/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"' \
      'export XDG_DATA_DIRS="/opt/gimp-gold/share:/usr/local/share:/usr/share"' \
      'export GEGL_PATH="/opt/gimp-gold/lib/gegl-0.4"' \
      'export BABL_PATH="/opt/gimp-gold/lib/babl-0.1"' \
      'export GEGL_USE_OPENCL=no' \
      'export OMP_NUM_THREADS=1' \
      'export GEGL_THREADS=1' \
      'export BABL_TOLERANCE=0.0' \
      'export GDK_RENDERING=image' \
      'exec /opt/gimp-gold/bin/gimp-3.0.real "$@"' \
      > /opt/gimp-gold/bin/gimp; \
    printf '%s\n' \
      '#!/bin/sh' \
      'export PATH="/opt/gimp-gold/bin${PATH:+:$PATH}"' \
      'export LD_LIBRARY_PATH="/opt/gimp-gold/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"' \
      'export GI_TYPELIB_PATH="/opt/gimp-gold/lib/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"' \
      'export XDG_DATA_DIRS="/opt/gimp-gold/share:/usr/local/share:/usr/share"' \
      'export GEGL_PATH="/opt/gimp-gold/lib/gegl-0.4"' \
      'export BABL_PATH="/opt/gimp-gold/lib/babl-0.1"' \
      'export GEGL_USE_OPENCL=no' \
      'export OMP_NUM_THREADS=1' \
      'export GEGL_THREADS=1' \
      'export BABL_TOLERANCE=0.0' \
      'exec /opt/gimp-gold/bin/gimp-console-3.0.real "$@"' \
      > /opt/gimp-gold/bin/gimp-console; \
    chmod 0755 /opt/gimp-gold/bin/gimp /opt/gimp-gold/bin/gimp-console; \
    ln -sfn gimp /opt/gimp-gold/bin/gimp-3.0; \
    ln -sfn gimp-console /opt/gimp-gold/bin/gimp-console-3.0; \
    /opt/gimp-gold/bin/gimp-console --version

# Isolated users: dev (10001), inspect (10002), worker0..worker15 (10100..10115)
RUN set -eux; \
    useradd --uid 10001 --create-home --shell /bin/bash dev; \
    groupadd -g 10002 inspect; \
    useradd -M -N -u 10002 -g 10002 -d /nonexistent -s /usr/sbin/nologin inspect; \
    for i in $(seq 0 15); do \
      uid=$((10100 + i)); \
      groupadd -g "$uid" "worker$i"; \
      useradd -M -N -u "$uid" -g "$uid" -d /nonexistent -s /usr/sbin/nologin "worker$i"; \
    done; \
    mkdir -p /app/rebuild /data/fixtures; \
    python3 -m venv /opt/cmp && /opt/cmp/bin/pip install --retries 5 --no-cache-dir \
        numpy==2.2.6 pillow==11.2.1; \
    python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --retries 5 --no-cache-dir \
        "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.4/cua_verifier-0.1.4-py3-none-any.whl"; \
    /opt/cua-venv/bin/cua-verify run --help > /dev/null

COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY cua/ /tests/cua/

RUN set -eux; \
    /opt/cmp/bin/python -I /tests/verifier/fixtures_gen.py /opt/gimp-gold/bin/gimp-console /data/fixtures; \
    chmod -R go-rwx /tests /data /opt/gimp-gold /opt/cmp /opt/cua-venv; \
    chmod 0700 /tests/test.sh /tests/cua/cua_stage.sh /tests/cua/inspect_tool.py; \
    mkdir -p /cua/sub /cua/ref /cua/models /cua/inspect; \
    chmod 1777 /cua/sub; chmod 700 /cua/ref; chmod 711 /cua/inspect; \
    for f in photo_scene.png alpha_badge.png src_photo.jpg src_badge.tif src_badge.webp layered_src.xcf; do \
      cp "/data/fixtures/$f" "/cua/sub/$f"; cp "/data/fixtures/$f" "/cua/ref/$f"; \
    done; \
    for f in photo_scene.png src_photo.jpg src_badge.tif src_badge.webp; do \
      /tests/cua/inspect_tool.py imginfo "/cua/ref/$f" >/dev/null; \
      /tests/cua/inspect_tool.py imgdiff "/cua/sub/$f" "/cua/ref/$f" strict >/dev/null; \
    done; \
    ! /tests/cua/inspect_tool.py imgdiff /cua/sub/photo_scene.png /cua/ref/alpha_badge.png strict >/dev/null; \
    /tests/cua/inspect_tool.py xcfdiff /cua/sub/layered_src.xcf /cua/ref/layered_src.xcf >/dev/null; \
    test -z "$(ls -A /cua/inspect)"; \
    rm -rf /cua

WORKDIR /app
