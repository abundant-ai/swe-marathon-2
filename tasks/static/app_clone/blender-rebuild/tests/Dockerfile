# Verifier image for blender-rebuild:
#   - Same allowed system libraries & toolchains as the agent image so /app/rebuild/compile.sh
#     builds identically without network
#   - Identical gold Blender 4.3.2 in /opt/gold (root:helper, invisible to uid 10001 submission)
#   - Pre-built case bundle (/data/cases), sparse blender-test-data v4.3.2 (/data/testdata),
#     and upstream tests/python (/data/upstream_src), all root-only (0700)
#   - XFCE4 desktop, Xephyr, xrestop, wmctrl and cua-verifier (cua-v0.1.4) for the GUI rubric stage

# ---------------------------------------------------------------- gold build (not in final image)
# Keep this stage identical to environment/Dockerfile up to the split marker.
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

# --- split: verifier-only test data and case bundle ---
RUN apt-get update && apt-get install -y --no-install-recommends git git-lfs \
    && rm -rf /var/lib/apt/lists/* \
    && git lfs install --skip-repo \
    && mkdir -p /data/upstream_src/tests
# provenance-okay
RUN git clone --depth 1 --branch v4.3.2 --filter=blob:none --no-checkout \
         https://projects.blender.org/blender/blender-test-data.git /data/testdata \
    && cd /data/testdata \
    && git sparse-checkout set --cone \
         modeling modifier_stack animation constraints physics node_group \
         libraries_and_linking grease_pencil compositor sequence_editing \
         imbuf_io io_tests render/bsdf render/shader render/light render/camera \
         render/mesh render/hair render/volume render/integrator render/bake \
         render/motion_blur render/world \
    && git checkout v4.3.2 \
    && git lfs pull \
    && rm -rf /data/testdata/.git \
    && cp -a /src/blender/tests/python /data/upstream_src/tests/python
COPY verifier/harvest/ /h/
RUN python3 /h/gen_cases.py /src/blender /data/testdata /data/cases \
 && /opt/blender/blender -b --factory-startup -noaudio --threads 1 --python-exit-code 1 --python-expr \
      "import bpy; bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete(); bpy.ops.mesh.primitive_torus_add(major_segments=24, minor_segments=12, location=(1.5, -2.0, 0.75)); o=bpy.context.active_object; o.name='RefCompressedTorus'; o['ref_tag']='zstd_fixture'; o['ref_code']=7331; im=bpy.data.images.new('RefPackedTex', width=16, height=16); im.pixels=[c for y in range(16) for x in range(16) for c in (x/15.0, (15-y)/15.0, ((x+y)%16)/15.0, 1.0)]; im.pack(); im.use_fake_user=True; bpy.ops.wm.save_as_mainfile(filepath='/data/cases/blend_io/read_reference_compressed/ref_compressed.blend', compress=True)" \
 && python3 -c "h=open('/data/cases/blend_io/read_reference_compressed/ref_compressed.blend','rb').read(4); assert h==b'\x28\xb5\x2f\xfd', f'expected zstd magic, got {h!r}'" \
 && /opt/blender/blender -b --factory-startup -noaudio --threads 1 --python-exit-code 1 --python-expr \
      "import bpy; bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete(); bpy.ops.mesh.primitive_cone_add(vertices=12, radius1=1.0, radius2=0.2, depth=1.8, location=(1.0, -0.5, 0.75), rotation=(0.2, -0.3, 0.4)); o=bpy.context.active_object; o.name='RefAsymCone'; o.data.vertices[0].co.x+=0.35; m1=bpy.data.materials.new('MatRed'); m1.use_nodes=True; m1.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value=(0.8, 0.25, 0.15, 1.0); m2=bpy.data.materials.new('MatBlue'); m2.use_nodes=True; m2.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value=(0.15, 0.35, 0.85, 1.0); o.data.materials.append(m1); o.data.materials.append(m2); [setattr(p,'material_index',i%2) for i,p in enumerate(o.data.polygons)]; bpy.ops.export_scene.fbx(filepath='/data/cases/io_3d/read_reference_fbx/ref_model.fbx'); bpy.ops.wm.stl_export(filepath='/data/cases/io_3d/read_reference_stl_binary/ref_model.stl', ascii_format=False); bpy.ops.wm.stl_export(filepath='/data/cases/io_3d/read_reference_stl_ascii/ref_model.stl', ascii_format=True); bpy.ops.wm.ply_export(filepath='/data/cases/io_3d/read_reference_ply_binary/ref_model.ply', ascii_format=False); bpy.ops.wm.ply_export(filepath='/data/cases/io_3d/read_reference_ply_ascii/ref_model.ply', ascii_format=True); bpy.ops.export_scene.gltf(filepath='/data/cases/io_3d/read_reference_gltf_glb/ref_model.glb', export_format='GLB'); bpy.ops.export_scene.gltf(filepath='/data/cases/io_3d/read_reference_gltf_separate/ref_model.gltf', export_format='GLTF_SEPARATE')" \
 && /opt/blender/blender -b --factory-startup -noaudio --threads 1 --python-exit-code 1 --python-expr \
      "import bpy; c=bpy.data.objects['Cube']; c.location=(0.0,0.0,0.0); d=c.driver_add('location',0).driver; d.type='SCRIPTED'; d.expression=chr(95)*2+'import'+chr(95)*2+'('+chr(39)+'math'+chr(39)+').sin(1.0) + 2.5'; bpy.ops.wm.save_as_mainfile(filepath='/data/cases/mutate/autoexec_default_blocked/autoexec_test.blend')" \
 && cp /data/cases/mutate/autoexec_default_blocked/autoexec_test.blend /data/cases/mutate/autoexec_explicit_disable/autoexec_test.blend \
 && cp /data/cases/mutate/autoexec_default_blocked/autoexec_test.blend /data/cases/mutate/autoexec_explicit_enable/autoexec_test.blend \
 && /opt/blender/blender -b --factory-startup -noaudio --threads 1 --python-exit-code 1 --python-expr \
      "import bpy, os; w=h=32; im=bpy.data.images.new('RefImg',width=w,height=h,alpha=True,float_buffer=True); im.pixels=[c for y in range(h) for x in range(w) for c in (0.15+0.75*(x/(w-1)), 0.1+0.8*(y/(h-1)), 0.8 if ((x//4+2*(y//4))%3==0) else 0.15, 0.25+0.70*(x/(w-1))*(1.0-0.5*(y/(h-1))))]; sc=bpy.context.scene; d='/data/cases/io_media/read_reference_images'; [ (setattr(sc.render.image_settings,'file_format',fmt), setattr(sc.render.image_settings,'color_mode','RGBA' if fmt in ('PNG','TIFF','WEBP','OPEN_EXR') else 'RGB'), im.save_render(filepath=os.path.join(d,fn),scene=sc)) for fmt,fn in (('PNG','ref_img.png'),('JPEG','ref_img.jpg'),('TIFF','ref_img.tif'),('WEBP','ref_img.webp'),('OPEN_EXR','ref_img.exr'),('HDR','ref_img.hdr')) ]" \
 && rm -rf /h

# ---------------------------------------------------------------- verifier image
FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential g++ cmake ninja-build make pkgconf gettext git ca-certificates patch \
      python3 python3-venv python3-dev python3-numpy python3-requests python3-openimageio python3-zstandard rustc cargo \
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
      xvfb xauth xdotool xclip x11-utils imagemagick mesa-utils ffmpeg \
      perl bzip2 xz-utils file less vim-tiny procps binutils util-linux iptables \
      xterm xserver-xephyr xrestop x11-xserver-utils xfce4 xfce4-terminal x11vnc scrot \
      dbus-x11 wmctrl curl webp \
    && rm -rf /var/lib/apt/lists/*
# Unprivileged submission user (10001) and isolated inspection helper user (10002), plus cua-verifier.
RUN useradd --uid 10001 --create-home --shell /bin/bash dev \
 && useradd --uid 10002 --create-home --shell /bin/bash helper \
 && mkdir -p /app/rebuild \
 && python3 -m venv /opt/cua-venv && /opt/cua-venv/bin/pip install --no-cache-dir \
      "cua-verifier[logfire] @ https://github.com/abundant-ai/swe-marathon-2/releases/download/cua-v0.1.4/cua_verifier-0.1.4-py3-none-any.whl" \
      "pydantic-ai-slim[anthropic,openai,google]==2.79.0" "anthropic==2.17.0" \
 && /opt/cua-venv/bin/cua-verify run --help > /dev/null
COPY --from=gold /opt/blender/ /opt/gold/
COPY --from=gold /data/ /data/
COPY test.sh verify.py /tests/
COPY verifier/ /tests/verifier/
COPY cua/ /tests/cua/
# Submission (uid 10001) cannot enter /tests, /data, or /opt/gold. Helper (uid 10002) can execute
# /opt/gold/blender (via group helper) only when compare.py cross-opens .blend files with -Y.
RUN rm -rf /tests/verifier/harvest \
 && chown -R root:root /tests /data \
 && chmod -R go-rwx /tests /data \
 && chmod 700 /tests/test.sh \
 && chown -R root:helper /opt/gold \
 && chmod -R g+rX,o-rwx /opt/gold \
 && ! ldd /opt/gold/blender | grep -q "not found" \
 && ls /data/cases | head -30 && du -sh /data/cases /data/testdata
ENV OMP_NUM_THREADS=1 LP_NUM_THREADS=1
WORKDIR /app
