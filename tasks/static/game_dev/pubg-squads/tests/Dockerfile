FROM 022499036267.dkr.ecr.us-east-1.amazonaws.com/unreal-engine/base/linux@sha256:d654ad8859754d9c51b74ea0ea915316881dff64e617eb47fbaac34539746a8d
USER root
ENV DEBIAN_FRONTEND=noninteractive UE_ROOT=/opt/unreal NVIDIA_DRIVER_CAPABILITIES=graphics,display,compute,utility
RUN apt-get update && apt-get install -y --no-install-recommends xvfb xdotool xauth x11-utils libprimus-vk1 mesa-vulkan-drivers vulkan-tools tesseract-ocr-eng tesseract-ocr ffmpeg pulseaudio-utils \
    pulseaudio iproute2 util-linux uidmap lxc-utils procps ca-certificates bubblewrap python3-venv && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/uv-installer && /opt/uv-installer/bin/pip install --no-cache-dir uv==0.13.7 && \
    ln -s /opt/uv-installer/bin/uv /usr/local/bin/uv && uv python install 3.13 --install-dir /opt/pubg-python && \
    UV_PYTHON_INSTALL_DIR=/opt/pubg-python uv venv --python 3.13 /opt/pubg-verifier && \
    uv pip install --python /opt/pubg-verifier/bin/python 'pydantic-ai-slim[openai]==2.68.0' 'logfire==4.41.0' 'Pillow==12.0.0'
RUN id pubgbuild >/dev/null 2>&1 || useradd --create-home --shell /bin/bash pubgbuild
RUN id pubgplay >/dev/null 2>&1 || useradd --create-home --shell /bin/bash pubgplay
RUN printf 'root:%s:1\n' "$(id -u pubgplay)" >> /etc/subuid && \
    printf 'root:%s:1\n' "$(id -g pubgplay)" >> /etc/subgid
RUN install -d -m 0700 /tests /logs/verifier && install -d -m 0755 /app && \
    for path in Epic Engine/Intermediate Engine/Programs/UnrealBuildTool Engine/Programs/AutomationTool/Saved Engine/Saved Engine/DerivedDataCache; do \
        install -d "/opt/unreal/$path" || exit 1; \
    done
COPY rubric.json test.sh verify.py room_worker.py /tests/
COPY verifier/ /tests/verifier/
COPY observer/ /tests/observer/
RUN chmod 0700 /tests /tests/test.sh
WORKDIR /tests
