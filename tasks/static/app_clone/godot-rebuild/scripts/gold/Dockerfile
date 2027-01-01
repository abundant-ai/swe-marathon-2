# Gold Godot 4.8-stable feasibility image (Linux X11 + OpenGL3 + Vulkan/Lavapipe + full editor).
#
# Build context must hold src/godot-4.8-stable.tar.gz (sha256-pinned).
#   VULKAN=ON    builds full stock RenderingDevice + Vulkan alongside OpenGL3
#   PROFILE=OFF  /opt/godot/bin/godot (stock release) + /opt/godot/bin/godot-locked (dlopen blocked)
#   PROFILE=ON   also /opt/godot-cov/bin/godot (use_coverage=yes, .gcno kept in /b/cov)
FROM debian:trixie
ARG PROFILE=OFF
ARG VULKAN=ON
ARG JOBS=8
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential scons pkg-config lld python3 python3-zstandard ca-certificates file \
      libx11-dev libxcursor-dev libxinerama-dev libxi-dev libxrandr-dev \
      libxext-dev libxrender-dev libxkbcommon-dev libgl-dev libglu1-mesa-dev libgl1-mesa-dri \
      libvulkan1 mesa-vulkan-drivers vulkan-tools \
      libfontconfig-dev libfreetype-dev \
      xvfb xdotool x11-utils imagemagick ffmpeg gcovr procps \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY src/godot-4.8-stable.tar.gz /dl/godot-4.8-stable.tar.gz
RUN cd /dl && printf '%s\n' \
  '74132e9628bb6ca0875109f10db5ac919b7e458b35d532f09e26a3194146021d  godot-4.8-stable.tar.gz' \
  > SHA256SUMS && sha256sum -c SHA256SUMS \
 && tar xzf /dl/godot-4.8-stable.tar.gz -C /src \
 && mv /src/godot-4.8-stable /src/godot \
 && rm -rf /dl

RUN if [ "$VULKAN" = ON ]; then \
      echo "vulkan=yes rendering_device=yes" > /opt/vk_opts.txt; \
    else \
      echo "vulkan=no rendering_device=no" > /opt/vk_opts.txt; \
    fi

ENV GODOT_BASE_OPTS="platform=linuxbsd target=editor \
  opengl3=yes x11=yes wayland=no use_sowrap=no \
  alsa=no pulseaudio=no dbus=no speechd=no udev=no accesskit=no \
  disable_xr=yes module_openxr_enabled=no module_mobile_vr_enabled=no \
  module_visionos_xr_enabled=no module_webxr_enabled=no \
  module_mono_enabled=no module_webrtc_enabled=no \
  linker=lld lto=none debug_symbols=no warnings=no"

# 1) Stock release gold build + 2) incremental agent-locked build (open_dynamic_library disabled)
RUN set -e; \
    VK_OPTS=$(cat /opt/vk_opts.txt); \
    cd /src/godot; \
    t0=$(date +%s); \
    scons -j${JOBS} ${GODOT_BASE_OPTS} ${VK_OPTS} optimize=speed; \
    t1=$(date +%s); \
    echo "RELEASE_BUILD_SECONDS=$((t1 - t0)) VULKAN=${VULKAN}" | tee /opt/build-time.txt; \
    mkdir -p /opt/godot/bin; \
    bin=$(ls -1 bin/godot.linuxbsd.editor.* | head -1); \
    install -m 0755 "$bin" /opt/godot/bin/godot; \
    strip /opt/godot/bin/godot; \
    ls -lh /opt/godot/bin/godot | tee -a /opt/build-time.txt; \
    ldd /opt/godot/bin/godot | tee /opt/godot-ldd.txt; \
    /opt/godot/bin/godot --version | tee /opt/godot-version.txt; \
    cp drivers/unix/os_unix.cpp /tmp/os_unix.cpp.orig; \
    python3 -c 'p="drivers/unix/os_unix.cpp"; s=open(p).read(); t="Error OS_Unix::open_dynamic_library(const String &p_path, void *&p_library_handle, GDExtensionData *p_data) {"; assert t in s; open(p,"w").write(s.replace(t, t+"\n\treturn ERR_UNAVAILABLE;", 1))'; \
    t2=$(date +%s); \
    scons -j${JOBS} ${GODOT_BASE_OPTS} ${VK_OPTS} optimize=speed; \
    t3=$(date +%s); \
    echo "LOCKED_INCREMENTAL_SECONDS=$((t3 - t2))" | tee -a /opt/build-time.txt; \
    install -m 0755 "$bin" /opt/godot/bin/godot-locked; \
    strip /opt/godot/bin/godot-locked; \
    mv /tmp/os_unix.cpp.orig drivers/unix/os_unix.cpp; \
    { scons -c ${GODOT_BASE_OPTS} ${VK_OPTS} optimize=speed >/dev/null 2>&1 || true; }; \
    rm -rf /src/godot/bin /src/godot/.sconsign.dblite

# 3) Optional coverage build (kept in /b/cov so .gcno/.gcda match source paths)
RUN set -e; \
    if [ "$PROFILE" = ON ]; then \
      VK_OPTS=$(cat /opt/vk_opts.txt); \
      mkdir -p /b && cp -a /src/godot /b/cov && cd /b/cov; \
      t0=$(date +%s); \
      scons -j${JOBS} ${GODOT_BASE_OPTS} ${VK_OPTS} optimize=speed use_coverage=yes; \
      t1=$(date +%s); \
      echo "COV_BUILD_SECONDS=$((t1 - t0))" | tee -a /opt/build-time.txt; \
      mkdir -p /opt/godot-cov/bin; \
      bin=$(ls -1 bin/godot.linuxbsd.editor.* | head -1); \
      install -m 0755 "$bin" /opt/godot-cov/bin/godot; \
      find /b/cov -name '*.gcda' -delete; \
    fi
