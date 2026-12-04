FROM 022499036267.dkr.ecr.us-east-1.amazonaws.com/unreal-engine/base/linux@sha256:d654ad8859754d9c51b74ea0ea915316881dff64e617eb47fbaac34539746a8d
USER root
ENV NVIDIA_DRIVER_CAPABILITIES=graphics,display,compute,utility
RUN apt-get update && apt-get install -y --no-install-recommends xvfb xauth xdotool x11-utils \
    libprimus-vk1 mesa-vulkan-drivers vulkan-tools pulseaudio pulseaudio-utils ffmpeg tesseract-ocr tesseract-ocr-eng python3 && rm -rf /var/lib/apt/lists/*
RUN id agent >/dev/null 2>&1 || useradd -m -s /bin/bash agent
RUN install -d -m 0755 /app && install -d -o agent -g "$(id -gn agent)" /app/pubg && \
    for path in Epic Engine/Intermediate Engine/Programs/UnrealBuildTool Engine/Programs/AutomationTool/Saved Engine/Saved Engine/DerivedDataCache; do \
        install -d "/opt/unreal/$path" && chown -R agent "/opt/unreal/$path" || exit 1; \
    done
COPY inputs/assets/brief/ /app/environment/inputs/assets/brief/
ENV UE_ROOT=/opt/unreal
WORKDIR /app
USER agent
