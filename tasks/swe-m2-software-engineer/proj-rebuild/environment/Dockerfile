# PROJ 9.9.0 built from its release tag as static executables and made execute-only, PROJ's data
# (proj.db and the PROJ-data grids) from the official image, PROJ's documentation, and a
# toolchain for the rebuild. Build context: this folder.

# The gold: static, so there is no libproj to read, preload or link against.
FROM ubuntu@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b AS build
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake git ca-certificates sqlite3 libsqlite3-dev libtiff-dev libjpeg-dev \
        zlib1g-dev libdeflate-dev liblzma-dev libzstd-dev libwebp-dev libjbig-dev liblerc-dev \
    && rm -rf /var/lib/apt/lists/*
# libcurl for PROJ's network access (grids from a CDN, projsync): HTTP only, static.
# provenance-okay
RUN git clone --depth 1 --branch curl-8_17_0 https://github.com/curl/curl /curl \
    && test "$(git -C /curl rev-parse HEAD)" = 400fffa90f30c7a2dc762fa33009d24851bd2016 \
    && cmake -S /curl -B /curl/b -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/curl \
        -DBUILD_SHARED_LIBS=OFF -DBUILD_STATIC_LIBS=ON -DBUILD_CURL_EXE=OFF -DBUILD_TESTING=OFF \
        -DBUILD_LIBCURL_DOCS=OFF -DBUILD_MISC_DOCS=OFF -DENABLE_CURL_MANUAL=OFF -DHTTP_ONLY=ON \
        -DCURL_ENABLE_SSL=OFF -DCURL_USE_LIBPSL=OFF -DCURL_USE_LIBSSH2=OFF -DUSE_LIBIDN2=OFF \
        -DUSE_NGHTTP2=OFF -DCURL_BROTLI=OFF -DCURL_ZSTD=OFF -DCURL_ZLIB=OFF -DENABLE_ARES=OFF \
        -DCURL_DISABLE_LDAP=ON -DENABLE_THREADED_RESOLVER=ON -DCURL_USE_GSSAPI=OFF \
        -DCMAKE_POSITION_INDEPENDENT_CODE=ON \
    && cmake --build /curl/b -j"$(nproc)" && cmake --install /curl/b
# Build stage only: the final image keeps the static programs and the .rst docs, no source or history.
# provenance-okay
RUN git clone --depth 1 --branch 9.9.0 https://github.com/OSGeo/PROJ /src \
    && test "$(git -C /src rev-parse HEAD)" = 1df2be61c0e4732aa1326126113776b291ae7657
RUN L=/usr/lib/$(uname -m)-linux-gnu \
    && cmake -S /src -B /b -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local \
        -DBUILD_SHARED_LIBS=OFF -DBUILD_TESTING=OFF -DBUILD_GIE=OFF \
        -DENABLE_CURL=ON -DBUILD_PROJSYNC=ON -DCURL_INCLUDE_DIR=/opt/curl/include -DCURL_LIBRARY=/opt/curl/lib/libcurl.a \
        -DEMBED_PROJ_DATA_PATH=ON -DCMAKE_SKIP_RPATH=ON -DCMAKE_EXE_LINKER_FLAGS=-static \
        -DSQLite3_LIBRARY=$L/libsqlite3.a -DTIFF_LIBRARY_RELEASE=$L/libtiff.a \
        "-DCMAKE_CXX_STANDARD_LIBRARIES=/opt/curl/lib/libcurl.a $L/libwebp.a $L/libsharpyuv.a $L/libzstd.a $L/liblzma.a $L/libLerc.a $L/libjbig.a $L/libjpeg.a $L/libdeflate.a $L/libz.a -lstdc++ -lm -lpthread" \
    && cmake --build /b -j"$(nproc)" \
    && cmake --install /b \
    && for p in proj cs2cs cct geod projinfo projsync; do ! ldd /usr/local/bin/$p >/dev/null 2>&1; done
# For the reference solution only: PROJ as a shared library, with its data path inside the
# submission folder. Root-only in the final image.
RUN cmake -S /src -B /bs -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/app/rebuild/oracle \
        -DBUILD_SHARED_LIBS=ON -DBUILD_TESTING=OFF -DBUILD_APPS=OFF -DENABLE_CURL=ON \
        -DCURL_INCLUDE_DIR=/opt/curl/include -DCURL_LIBRARY=/opt/curl/lib/libcurl.a \
        -DEMBED_PROJ_DATA_PATH=ON \
    && cmake --build /bs -j"$(nproc)" && DESTDIR=/oracle cmake --install /bs
# proj-api: runs C API calls against the gold library (static, so the library stays unreadable).
COPY proj-api/proj-api.c /proj-api.c
RUN L=/usr/lib/$(uname -m)-linux-gnu \
    && g++ -static -O2 -x c /proj-api.c -x none -o /usr/local/bin/proj-api -I/usr/local/include \
        /usr/local/lib/libproj.a /opt/curl/lib/libcurl.a $L/libsqlite3.a $L/libtiff.a $L/libwebp.a \
        $L/libsharpyuv.a $L/libzstd.a $L/liblzma.a $L/libLerc.a $L/libjbig.a $L/libjpeg.a \
        $L/libdeflate.a $L/libz.a -lstdc++ -lm -lpthread \
    && ! ldd /usr/local/bin/proj-api >/dev/null 2>&1

FROM ghcr.io/osgeo/proj@sha256:7e1a7ff0fe67c4e715896e44c279d7bccaa3df8a1f3efbf9d09e4c1347a44e9a AS data

FROM ubuntu@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake ninja-build pkg-config python3 python3-dev python3-venv python3-numpy \
        golang-go rustc cargo sqlite3 libsqlite3-dev libtiff-dev zlib1g-dev \
        git ripgrep jq less procps file unzip xz-utils bzip2 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# The programs (and proj-api, which runs C API calls with PROJ's library) are owned by root, mode
# 0711, not setgid: they can be run but not read, and
# whatever they read on the agent's behalf (file arguments, +init= files, grids) is limited to
# what the agent can already read. invproj and invgeod are links, as in a normal install.
COPY --from=build /usr/local/bin/proj /usr/local/bin/cs2cs /usr/local/bin/cct /usr/local/bin/geod \
                  /usr/local/bin/projinfo /usr/local/bin/projsync /usr/local/bin/proj-api /usr/local/bin/
COPY --from=data /usr/share/proj/ /usr/local/share/proj/
COPY --from=build /oracle/app/rebuild/oracle/lib/ /opt/oracle/lib/
COPY --from=build /oracle/app/rebuild/oracle/include/ /opt/oracle/include/
COPY --from=build /src/docs/source/ /app/docs/
RUN ln -s proj /usr/local/bin/invproj && ln -s geod /usr/local/bin/invgeod \
    && cd /usr/local/bin && chown root:root proj cs2cs cct geod projinfo projsync proj-api \
    && chmod 0711 proj cs2cs cct geod projinfo projsync proj-api && cd / \
    && find /app/docs -type f ! \( -name '*.rst' -o -name '*.txt' -o -name '*.json' -o -name '*.csv' \) -delete \
    && find /app/docs -type d -empty -delete \
    && ! find / -xdev -path /opt/oracle -prune -o \( -name 'libproj*' -o -name 'proj.h' -o -name 'pyproj' \) -print | grep . \
    && chown -R root:root /opt/oracle && chmod 0700 /opt/oracle \
    && useradd --uid 10001 --create-home --shell /bin/bash dev \
    && mkdir -p /app/rebuild && chown -R dev:dev /app
# Time left of the agent's 12 hours: `bash /app/timer.sh`.
COPY timer.sh /app/timer.sh
WORKDIR /app
USER dev
