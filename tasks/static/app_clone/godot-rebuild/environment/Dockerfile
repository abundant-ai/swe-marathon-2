# Agent environment for godot-rebuild (Godot 4.8-stable).
# Stage 1 builds the locked gold binary (OS_Unix::open_dynamic_library disabled so GDExtension
# cannot dlopen untrusted .so into the setgid 2711 binary) and exports offline --doctool docs.
# Stage 2 ships ONLY the 2711 gold binary, offline docs, sample projects, toolchains, and allowed
# system libraries (no Godot source code).
ARG VULKAN=ON

FROM debian:trixie AS gold
ARG VULKAN=ON
ARG JOBS=8
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential scons pkg-config lld python3 python3-zstandard ca-certificates curl \
      libx11-dev libxcursor-dev libxinerama-dev libxi-dev libxrandr-dev \
      libxext-dev libxrender-dev libxkbcommon-dev libgl-dev libglu1-mesa-dev \
      libfontconfig-dev libfreetype-dev \
    && rm -rf /var/lib/apt/lists/*

# Use locally staged tarball when packaged (scripts/package.sh), else fetch the pinned tag archive.
# provenance-okay
ARG GODOT_TARBALL_URL=https://github.com/godotengine/godot/archive/refs/tags/4.8-stable.tar.gz
COPY src/ /dl/
RUN cd /dl \
 && { [ -s godot-4.8-stable.tar.gz ] || curl -fsSL -o godot-4.8-stable.tar.gz "$GODOT_TARBALL_URL"; } \
 && printf '%s\n' \
  '74132e9628bb6ca0875109f10db5ac919b7e458b35d532f09e26a3194146021d  godot-4.8-stable.tar.gz' \
  > SHA256SUMS && sha256sum -c SHA256SUMS \
 && mkdir -p /src && tar xzf /dl/godot-4.8-stable.tar.gz -C /src \
 && mv /src/godot-4.8-stable /src/godot && rm -rf /dl

# Lockdown patch (agent image only): disable dynamic library loading via open_dynamic_library so
# GDExtension cannot dlopen an untrusted .so inside the setgid 2711 gold process.
RUN cd /src/godot \
 && python3 -c 'p="drivers/unix/os_unix.cpp"; s=open(p).read(); t="Error OS_Unix::open_dynamic_library(const String &p_path, void *&p_library_handle, GDExtensionData *p_data) {"; assert t in s; open(p,"w").write(s.replace(t, t+"\n\treturn ERR_UNAVAILABLE;", 1))' \
 && VK_OPTS=$([ "$VULKAN" = ON ] && echo "vulkan=yes rendering_device=yes" || echo "vulkan=no rendering_device=no") \
 && scons -j${JOBS} platform=linuxbsd target=editor \
      opengl3=yes ${VK_OPTS} x11=yes wayland=no use_sowrap=no \
      alsa=no pulseaudio=no dbus=no speechd=no udev=no accesskit=no \
      disable_xr=yes module_openxr_enabled=no module_mobile_vr_enabled=no \
      module_visionos_xr_enabled=no module_webxr_enabled=no \
      module_mono_enabled=no module_webrtc_enabled=no \
      linker=lld lto=none debug_symbols=no warnings=no optimize=speed \
 && mkdir -p /out/bin /out/docs \
 && bin=$(ls -1 bin/godot.linuxbsd.editor.* | head -1) \
 && install -m 0755 "$bin" /out/bin/godot \
 && strip /out/bin/godot \
 && /out/bin/godot --headless --doctool /out/docs --no-docbase >/dev/null 2>&1 || true

FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential clang lld cmake ninja-build scons pkg-config git ca-certificates \
      python3 python3-dev python3-pip python3-zstandard python3-numpy \
      rustc cargo golang \
      libx11-dev libxcursor-dev libxinerama-dev libxi-dev libxrandr-dev \
      libxext-dev libxrender-dev libxkbcommon-dev libgl-dev libglu1-mesa-dev libgl1-mesa-dri \
      libvulkan1 libvulkan-dev mesa-vulkan-drivers \
      libfontconfig-dev libfreetype-dev libharfbuzz-dev libicu-dev \
      libpng-dev libjpeg-dev libwebp-dev libogg-dev libvorbis-dev \
      zlib1g-dev libzstd-dev libpcre2-dev libmbedtls-dev \
      xvfb xdotool x11-utils imagemagick ffmpeg procps less file \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -r goldexec && useradd -m -u 1000 -s /bin/bash dev
COPY --from=gold --chown=root:goldexec --chmod=2711 /out/bin/godot /usr/local/bin/godot
COPY --from=gold /out/docs /app/docs
COPY timer.sh /app/timer.sh
RUN chmod 0755 /app/timer.sh && chmod -R a+rX /app/docs \
 && mkdir -p /app/rebuild /app/examples && chown -R dev:dev /app/rebuild

# Seed small public example projects for exploration
RUN mkdir -p /app/examples/hello_2d /app/examples/lit_3d \
 && printf 'config_version=5\n[application]\nconfig/name="Hello2D"\nrun/main_scene="res://main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n' > /app/examples/hello_2d/project.godot \
 && printf '[gd_scene load_steps=2 format=3]\n[ext_resource type="Script" path="res://main.gd" id="1"]\n[node name="Main" type="Node2D"]\nscript = ExtResource("1")\n[node name="Box" type="ColorRect" parent="."]\noffset_left = 40.0\noffset_top = 40.0\noffset_right = 180.0\noffset_bottom = 140.0\ncolor = Color(0.9, 0.25, 0.2, 1)\n' > /app/examples/hello_2d/main.tscn \
 && printf 'extends Node2D\nfunc _ready():\n\tprint("Hello from Godot 2D!")\n' > /app/examples/hello_2d/main.gd \
 && printf 'config_version=5\n[application]\nconfig/name="Lit3D"\nrun/main_scene="res://main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n' > /app/examples/lit_3d/project.godot \
 && printf '[gd_scene load_steps=3 format=3]\n[sub_resource type="BoxMesh" id="BoxMesh_00001"]\n[node name="Main" type="Node3D"]\n[node name="Cam" type="Camera3D" parent="."]\ntransform = Transform3D(1,0,0,0,0.9,0.4,0,-0.4,0.9,0,2,4)\n[node name="Sun" type="DirectionalLight3D" parent="."]\nshadow_enabled = true\n[node name="Box" type="MeshInstance3D" parent="."]\nmesh = SubResource("BoxMesh_00001")\n' > /app/examples/lit_3d/main.tscn \
 && chmod -R a+rX /app/examples \
 && su dev -s /bin/bash -c "/usr/local/bin/godot --headless --version"

WORKDIR /app/rebuild
USER dev
