# Dedicated verifier image for godot-rebuild (Godot 4.8-stable).
# Builds stock unmodified gold Godot into root-only /opt/gold/bin/godot, stages private cases and
# upstream GDScript test suite into root-only /data, installs cua-verifier[logfire] (cua-v0.1.3)
# and the locked XFCE/Xephyr desktop stack, and provides identical build toolchains for compile.sh.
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

RUN cd /src/godot \
 && VK_OPTS=$([ "$VULKAN" = ON ] && echo "vulkan=yes rendering_device=yes" || echo "vulkan=no rendering_device=no") \
 && scons -j${JOBS} platform=linuxbsd target=editor \
      opengl3=yes ${VK_OPTS} x11=yes wayland=no use_sowrap=no \
      alsa=no pulseaudio=no dbus=no speechd=no udev=no accesskit=no \
      disable_xr=yes module_openxr_enabled=no module_mobile_vr_enabled=no \
      module_visionos_xr_enabled=no module_webxr_enabled=no \
      module_mono_enabled=no module_webrtc_enabled=no \
      linker=lld lto=none debug_symbols=no warnings=no optimize=speed \
 && mkdir -p /out/bin /out/gdsuite \
 && bin=$(ls -1 bin/godot.linuxbsd.editor.* | head -1) \
 && install -m 0755 "$bin" /out/bin/godot \
 && strip /out/bin/godot \
 && cp -a /src/godot/modules/gdscript/tests/scripts /out/gdsuite/scripts \
 && find /out/gdsuite/scripts -name '*.out' -delete \
 && rm -rf /out/gdsuite/scripts/completion /out/gdsuite/scripts/lsp

FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential clang lld cmake ninja-build scons pkg-config git ca-certificates \
      python3 python3-dev python3-venv python3-pip python3-zstandard python3-numpy \
      rustc cargo golang \
      libx11-dev libxcursor-dev libxinerama-dev libxi-dev libxrandr-dev \
      libxext-dev libxrender-dev libxkbcommon-dev libgl-dev libglu1-mesa-dev libgl1-mesa-dri \
      libvulkan1 libvulkan-dev mesa-vulkan-drivers \
      libfontconfig-dev libfreetype-dev libharfbuzz-dev libicu-dev \
      libpng-dev libjpeg-dev libwebp-dev libogg-dev libvorbis-dev \
      zlib1g-dev libzstd-dev libpcre2-dev libmbedtls-dev \
      xvfb xserver-xephyr xfce4 xfce4-terminal xterm openbox dbus-x11 fonts-dejavu-core wmctrl xdotool x11-utils x11-xserver-utils xrestop \
      imagemagick ffmpeg procps binutils iptables util-linux \
    && rm -rf /var/lib/apt/lists/*

# Shared repository CUA verifier runtime (pinned release)
RUN python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --no-cache-dir \
    "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.3/cua_verifier-0.1.3-py3-none-any.whl"

RUN useradd -M -u 10001 -s /bin/bash sub \
 && useradd -M -u 10002 -s /bin/bash inspector \
 && useradd -M -u 10003 -s /bin/bash sub2 \
 && useradd -M -u 10004 -s /bin/bash sub3 \
 && useradd -M -u 10005 -s /bin/bash sub4 \
 && useradd -M -u 10006 -s /bin/bash stockprobe

# Root-only gold binary (execute-only to stockprobe UID 10006 for artifact cross-checks) and private test data
COPY --from=gold /out/bin/godot /opt/gold/bin/godot
COPY --from=gold /out/gdsuite /data/gdsuite
COPY data/cases /data/cases
RUN printf 'config_version=5\n[application]\nconfig/name="GDSuite"\n' > /data/gdsuite/project.godot \
 && printf 'extends SceneTree\nfunc _init():\n\tvar args = OS.get_cmdline_user_args()\n\tif args.is_empty(): quit(2); return\n\tvar scr = load(args[0])\n\tif scr == null: print("LOAD_FAIL"); quit(1); return\n\tvar obj = scr.new()\n\tif obj == null: print("INST_FAIL"); quit(1); return\n\tif obj.has_method("test"): obj.test()\n\telse: print("NO_TEST"); quit(3); return\n\tprint("GDSUITE_OK cls=%%s m=%%d" %% [obj.get_class(), scr.get_script_method_list().size()])\n\tquit(0)\n' > /data/gdsuite/runner.gd \
 && HOME=/tmp /opt/gold/bin/godot --headless --path /data/gdsuite --import --quit >/dev/null 2>&1 || true \
 && printf '{"cases": []}\n' > /data/excluded.json \
 && chown -R root:stockprobe /opt/gold && chmod 0710 /opt/gold /opt/gold/bin /opt/gold/bin/godot \
 && chown -R root:root /data && chmod -R go-rwx /data

COPY test.sh verify.py /tests/
COPY verifier /tests/verifier
COPY cua /tests/cua
RUN chown -R root:root /tests && chmod -R go-rwx /tests \
 && chmod 0700 /tests/test.sh /tests/cua/cua_stage.sh /tests/cua/inspect.py /tests/cua/make_projects.py
