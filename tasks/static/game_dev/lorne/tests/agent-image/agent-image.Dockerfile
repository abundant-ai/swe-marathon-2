# Build recipe of the agent image pinned in task.toml (reference copy for review; Harbor uses the prebuilt image, nothing builds from this file).
# The FROM image is the Ubuntu 22.04 + Unreal Engine 5.8.4 installed-build base (engine at /opt/unreal, owned by user `ue`; user `agent` uid 1001).
# Build context = the files listed in image-contents.txt: inputs/ -> /workspace/inputs (brief, empty UEGame start project, tools),
# extra/usr/local/bin/sleep -> /usr/local/bin/sleep. Text files of that context are copied under files/ next to this file.
FROM 022499036267.dkr.ecr.us-east-1.amazonaws.com/unreal-engine/games/lorne/linux@sha256:58ad881692689c19f538ee150fbbc9a4f211dd30089de4f55d4ee35653116759
RUN rm -rf /workspace/Submission /workspace/brief /opt/library/Submission /workspace/inputs /opt/library/UEGame \
 && mkdir -p /workspace/inputs /workspace/exports/project /opt/library
COPY inputs /workspace/inputs
COPY inputs/assets/UEGame /opt/library/UEGame
# extra/: neutral-comment copy of the base image's /usr/local/bin/sleep keepalive diagnostic shim (same commands; installed in the layer below)
COPY extra /opt/.extra
RUN chown -R root:root /workspace/inputs /opt/library/UEGame && chmod -R a+rX,go-w /workspace/inputs /opt/library/UEGame \
 && chmod 755 /workspace/inputs/assets/tools/ue-playtest /workspace/inputs/assets/tools/build-and-smoke.sh \
 && rm -f /usr/local/bin/submit.sh && cp /workspace/inputs/assets/tools/ue-playtest /workspace/inputs/assets/tools/build-and-smoke.sh /usr/local/bin/ \
 && install -o root -g root -m 755 /opt/.extra/usr/local/bin/sleep /usr/local/bin/sleep && rm -rf /opt/.extra \
 && chown -R agent:agent /workspace/exports && chown agent:agent /workspace \
 && find /workspace/inputs -type l | (! grep .)
# UBT on UE 5.8 under gVisor: UBA process detouring (LD_PRELOAD) kills Modal GPU sandboxes after the link step; keep the UBA
# executor but disable detouring, for every user and shell (image ENV, /etc/environment, login shells).
ENV UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor=false
RUN echo 'UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor=false' >> /etc/environment  && echo 'export UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor=false' > /etc/profile.d/ubt-no-detour.sh
# stale UnrealBuildTool cache records of the engine install (build-host paths); UBT recreates what it needs
RUN find /opt/unreal/Engine/Saved/UnrealBuildTool/Cache -name '*.bin' -delete
USER root
WORKDIR /workspace
