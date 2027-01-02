# Agent image for blender-rebuild:
#   - Execute-only setgid-hardened gold Blender 4.3.2 (/opt/gold/blender, 2711 root:goldexec)
#     with bundled scripts unreadable to dev (0640/0750 root:goldexec) and embedded Python hardened
#     (PR_SET_DUMPABLE=0, irreversible setregid after WM_init, audit hook blocking ctypes/dis/marshal/
#     gc/settrace/source inspection, dlopen interposition blocking user C extensions)
#   - Official Blender 4.3 offline HTML User Manual (/app/docs/manual) and Python API Reference
#     (/app/docs/python_api)
#   - Readable static non-code assets (/app/resources/datafiles: fonts, OCIO LUTs, studio lights, icons)
#   - Allowed system libraries (X11, Mesa/OpenGL, FFmpeg, OIIO, OCIO, OpenEXR, image/audio/font/math
#     codecs, Python 3.13 + NumPy, Eigen, FFTW3, GMP, TBB, jemalloc, Boost, compression) — NO Embree,
#     OpenSubdiv, OpenVDB, Bullet, Assimp, CGAL, Draco, or other forbidden 3D libraries
#   - C/C++/Python/Rust toolchains, Xvfb, xdotool, xclip, ImageMagick, and /app/timer.sh

# ---------------------------------------------------------------- gold build (not in final image)
# Keep this stage identical to tests/Dockerfile up to the split marker.
FROM debian:trixie AS gold
ARG JOBS=8
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential cmake ninja-build pkgconf gettext curl ca-certificates xz-utils patch unzip \
      libalut-dev libavcodec-dev libavdevice-dev libavformat-dev libavfilter-dev libswscale-dev \
      libblosc-dev libboost-dev libboost-filesystem-dev libboost-iostreams-dev libboost-locale-dev \
      libboost-regex-dev libboost-system-dev libboost-thread-dev libepoxy-dev \
      libfftw3-dev libfontconfig-dev libfreetype-dev libglew-dev libgmp-dev libgsm1-dev libjack-dev \
      libjemalloc-dev libjpeg-dev liblzma-dev liblzo2-dev libopenal-dev libopencolorio-dev \
      libopenexr-dev libopenimageio-dev libopenjp2-7-dev \
      libpng-dev libpotrace-dev libpugixml-dev libsdl2-dev libshaderc-dev libsndfile-dev \
      libtbb-dev libtiff-dev libvorbis-dev libwebp-dev libxi-dev libxrandr-dev libxxf86vm-dev \
      libx11-dev libxfixes-dev libxrender-dev libxkbcommon-dev zlib1g-dev libzstd-dev libeigen3-dev \
      libgl-dev libglu1-mesa-dev \
      python3 python3-dev python3-numpy python3-requests \
    && rm -rf /var/lib/apt/lists/*
RUN printf '%s\n' '#!/bin/sh' \
      'm=$(cat /sys/fs/cgroup/memory.max 2>/dev/null || echo max)' \
      'case "$m" in' \
      '  ""|*[!0-9]*) j=$(awk "/^MemAvailable:/{print int(\$2/2621440)}" /proc/meminfo 2>/dev/null || echo 1) ;;' \
      '  *) j=$(( m / 2684354560 )) ;;' \
      'esac' \
      'case "$j" in ""|*[!0-9]*) j=1 ;; esac' \
      'n=$(nproc 2>/dev/null || echo 1)' \
      '[ "$j" -lt 1 ] && j=1; [ "$j" -gt "$n" ] && j=$n; echo "$j"' \
      > /usr/local/bin/build-jobs && chmod +x /usr/local/bin/build-jobs
WORKDIR /dl
COPY gold/ /build/gold/
# Blender 4.3.2 upstream release tarball and Pixar OpenSubdiv 3.6.0 (built statically into gold
# so the final images contain no OpenSubdiv library or headers). Both sha256-pinned.
RUN curl -fsSL -o blender-4.3.2.tar.xz https://download.blender.org/source/blender-4.3.2.tar.xz \
 # provenance-okay
 && curl -fsSL -o OpenSubdiv-v3_6_0.tar.gz https://github.com/PixarAnimationStudios/OpenSubdiv/archive/v3_6_0.tar.gz \
 && printf '%s\n' \
      'c8d6ad4e32751431e0fafaf4f3184b70622297ab0b0c6e5a9fa134f72bd696d8  blender-4.3.2.tar.xz' \
      'bebfd61ab6657a4f4ff27845fb66a167d00395783bfbd253254d87447ed1d879  OpenSubdiv-v3_6_0.tar.gz' \
      > SHA256SUMS && sha256sum -c SHA256SUMS \
 && mkdir -p /src \
 && tar xf blender-4.3.2.tar.xz -C /src && mv /src/blender-4.3.2 /src/blender \
 && tar xzf OpenSubdiv-v3_6_0.tar.gz -C /src && mv /src/OpenSubdiv-3_6_0 /src/opensubdiv \
 && rm -f blender-4.3.2.tar.xz OpenSubdiv-v3_6_0.tar.gz \
 && patch -d /src/blender -p1 < /build/gold/patches/0005-fix_FTBFS_ffmpeg7.patch \
 && patch -d /src/blender -p1 < /build/gold/patches/0006-fix_FTBFS_py313.patch \
 && python3 /build/gold/apply_hardening.py /src/blender /build/gold/hardened.cc
# Static OpenSubdiv 3.6.0 (libosdCPU.a + libosdGPU.a only; no shared libraries)
RUN cmake -S /src/opensubdiv -B /b/osd -G Ninja -DCMAKE_BUILD_TYPE=Release \
      -DBUILD_SHARED_LIBS=OFF -DNO_LIB=OFF \
      -DNO_EXAMPLES=ON -DNO_TUTORIALS=ON -DNO_REGRESSION=ON -DNO_DOC=ON -DNO_OMP=ON \
      -DNO_TBB=ON -DNO_CUDA=ON -DNO_OPENCL=ON -DNO_CLEW=ON -DNO_OPENGL=OFF -DNO_METAL=ON \
      -DNO_DX=ON -DNO_TESTS=ON -DNO_GLTESTS=ON -DNO_GLEW=ON -DNO_GLFW=ON -DNO_GLFW_X11=ON \
      -DNO_PTEX=ON -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_INSTALL_PREFIX=/opt/deps-osd \
      > /opt/osd-cmake.log 2>&1 || { tail -60 /opt/osd-cmake.log; exit 1; } \
 && cmake --build /b/osd -j"$(build-jobs)" >/dev/null \
 && cmake --install /b/osd >/dev/null \
 && rm -rf /b/osd /opt/deps-osd/lib/*.so* /opt/deps-osd/lib64/*.so* \
 && ls -la /opt/deps-osd/lib/
# Gold Blender 4.3.2 Release (portable, Cycles CPU BVH2, static OpenSubdiv, no Embree/OpenVDB/GPU)
RUN cmake -S /src/blender -B /b/rel -G Ninja -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX=/opt/blender \
      -DWITH_INSTALL_PORTABLE=ON -DWITH_PYTHON_INSTALL=OFF -DPYTHON_VERSION=3.13 \
      -DWITH_CYCLES=ON -DWITH_CYCLES_EMBREE=OFF \
      -DWITH_CYCLES_DEVICE_CUDA=OFF -DWITH_CYCLES_DEVICE_OPTIX=OFF \
      -DWITH_CYCLES_DEVICE_HIP=OFF -DWITH_CYCLES_DEVICE_ONEAPI=OFF \
      -DWITH_CYCLES_OSL=OFF -DWITH_OPENIMAGEDENOISE=OFF \
      -DWITH_ALEMBIC=OFF -DWITH_USD=OFF -DWITH_XR_OPENXR=OFF -DWITH_INPUT_NDOF=OFF \
      -DWITH_GHOST_WAYLAND=OFF -DWITH_VULKAN_BACKEND=OFF \
      -DWITH_CODEC_FFMPEG=ON -DWITH_CODEC_SNDFILE=ON -DWITH_FFTW3=ON \
      -DWITH_IMAGE_OPENJPEG=ON -DWITH_MOD_OCEANSIM=ON -DWITH_OPENCOLORIO=ON \
      -DWITH_OPENSUBDIV=ON -DOPENSUBDIV_ROOT_DIR=/opt/deps-osd \
      -DWITH_OPENVDB=OFF -DWITH_DOC_MANPAGE=OFF -DWITH_GTESTS=OFF \
      > /opt/blender-cmake.log 2>&1 || { tail -80 /opt/blender-cmake.log; exit 1; } \
 && cmake --build /b/rel -j"$(build-jobs)" > /opt/blender-build.log 2>&1 || { tail -120 /opt/blender-build.log; exit 1; } \
 && cmake --install /b/rel >/dev/null \
 && rm -rf /b/rel /opt/deps-osd \
 && /opt/blender/blender --version

# --- split: agent-only docs download ---
# Official Blender 4.3 offline HTML User Manual and Python API Reference (both sha256-pinned).
RUN mkdir -p /docs/manual /docs/python_api \
 && curl -fsSL -o /tmp/manual.zip https://docs.blender.org/manual/en/4.3/blender_manual_html.zip \
 && curl -fsSL -o /tmp/pyapi.zip https://docs.blender.org/api/4.3/blender_python_reference_4_3.zip \
 && printf '%s\n' \
      '5d623c225817c134d27d7653b12dbbe7662145af743fc31ac28b5e3678164975  /tmp/manual.zip' \
      '8f3dcaa07413e1666b87eee243ae56a2e5a52d3a2c448e0627bfc4cf5aaf2a66  /tmp/pyapi.zip' \
      > /tmp/DOCS_SHA256 && sha256sum -c /tmp/DOCS_SHA256 \
 && unzip -q /tmp/manual.zip -d /tmp/m_ext \
 && if [ -f /tmp/m_ext/index.html ]; then mv /tmp/m_ext/* /docs/manual/; else mv /tmp/m_ext/*/* /docs/manual/; fi \
 && unzip -q /tmp/pyapi.zip -d /tmp/p_ext \
 && if [ -f /tmp/p_ext/index.html ]; then mv /tmp/p_ext/* /docs/python_api/; else mv /tmp/p_ext/*/* /docs/python_api/; fi \
 && rm -rf /tmp/manual.zip /tmp/pyapi.zip /tmp/DOCS_SHA256 /tmp/m_ext /tmp/p_ext \
 && test -s /docs/manual/index.html && test -s /docs/python_api/index.html

# ---------------------------------------------------------------- agent image
FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential g++ cmake ninja-build make pkgconf gettext git ca-certificates patch \
      python3 python3-venv python3-dev python3-numpy python3-requests rustc cargo \
      libalut-dev libavcodec-dev libavdevice-dev libavformat-dev libavfilter-dev libswscale-dev \
      libblosc-dev libboost-dev libboost-filesystem-dev libboost-iostreams-dev libboost-locale-dev \
      libboost-regex-dev libboost-system-dev libboost-thread-dev libepoxy-dev \
      libfftw3-dev libfontconfig-dev libfreetype-dev libglew-dev libgmp-dev libgsm1-dev libjack-dev \
      libjemalloc-dev libjpeg-dev liblzma-dev liblzo2-dev libopenal-dev libopencolorio-dev \
      libopenexr-dev libopenimageio-dev libopenjp2-7-dev \
      libpng-dev libpotrace-dev libpugixml-dev libsdl2-dev libshaderc-dev libsndfile-dev \
      libtbb-dev libtiff-dev libvorbis-dev libwebp-dev libxi-dev libxrandr-dev libxxf86vm-dev \
      libx11-dev libxfixes-dev libxrender-dev libxkbcommon-dev zlib1g-dev libzstd-dev libeigen3-dev \
      libgl-dev libglu1-mesa-dev libgl1-mesa-dri libglx-mesa0 libegl-mesa0 \
      xvfb xauth xdotool xclip x11-utils imagemagick mesa-utils \
      perl bzip2 xz-utils file less vim-tiny procps \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd -f goldexec && useradd --uid 10001 -m -s /bin/bash dev
COPY --from=gold /opt/blender/ /opt/gold/
COPY --from=gold /docs/ /app/docs/
COPY timer.sh /app/timer.sh
# Copy static non-code datafiles (fonts, OCIO LUTs, studio lights, icons) for candidates,
# then lock down /opt/gold: execute-only setgid binary (2711) and group-only scripts (0640/0750).
RUN mkdir -p /app/resources /app/rebuild \
 && cp -a /opt/gold/4.3/datafiles /app/resources/datafiles \
 && find /app/resources/datafiles -name '*.py' -delete \
 && chown -R root:goldexec /opt/gold \
 && chmod 755 /opt/gold /opt/gold/4.3 \
 && chmod 2711 /opt/gold/blender \
 && find /opt/gold/4.3/scripts -type d -exec chmod 750 {} + \
 && find /opt/gold/4.3/scripts -type f -exec chmod 640 {} + \
 && [ ! -d /opt/gold/4.3/extensions ] || { find /opt/gold/4.3/extensions -type d -exec chmod 750 {} + && find /opt/gold/4.3/extensions -type f -exec chmod 640 {} + ; } \
 && chmod -R a+rX /opt/gold/4.3/datafiles /app/docs /app/resources /app/timer.sh \
 && chown dev:dev /app/rebuild \
 && ln -s /opt/gold/blender /usr/local/bin/blender \
 && ! ldd /opt/gold/blender | grep -q "not found" \
 && ! readelf -d /opt/gold/blender | grep NEEDED | grep -qiE "embree|osdCPU|osdGPU|openvdb|bullet|assimp" \
 && su -s /bin/bash dev -c 'cd /tmp && blender --version && blender -b --factory-startup -noaudio --python-exit-code 1 --python-expr "import bpy, bl_pkg, bl_pkg.bl_extension_utils; assert bl_pkg.repos_to_notify() == []; bpy.ops.wm.read_factory_settings(use_empty=True); bpy.ops.mesh.primitive_cube_add(); bpy.ops.export_scene.gltf(filepath=\"/tmp/smoke.glb\", export_format=\"GLB\"); print(bpy.app.version_string)" && rm -f /tmp/smoke.glb && ! head -c 4 /opt/gold/blender 2>/dev/null && ! head -c 4 /opt/gold/4.3/scripts/startup/bl_ui/__init__.py 2>/dev/null'
ENV OMP_NUM_THREADS=1 LP_NUM_THREADS=1
USER dev
WORKDIR /app
