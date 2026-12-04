# incident-x-from-scratch (customer-format layout): thin layer over the lean scratch agent image.
# Customer paths: inputs in /workspace/inputs/assets/ (brief, empty UEGame project, tools; regular files, read-only),
# deliverable /workspace/exports/project/UEGame.uproject (agent-owned, empty: the agent copies the start project there).
# Keeps the base's USER root (container keepalive), the agent user, the diag sleep shim and the UBA env.
FROM 022499036267.dkr.ecr.us-east-1.amazonaws.com/unreal-engine/games/incident-x/linux@sha256:70e4559496859a825d999aeff479e7255586e413f85a263f147c667ba077652e
RUN rm -rf /workspace/Submission /workspace/brief /opt/library/Submission /usr/local/bin/submit.sh \
 && mkdir -p /workspace/inputs /workspace/exports/project /opt/library
COPY inputs /workspace/inputs
COPY inputs/assets/UEGame /opt/library/UEGame
RUN chown -R root:root /workspace/inputs /opt/library/UEGame && chmod -R a+rX,go-w /workspace/inputs /opt/library/UEGame \
 && chmod 755 /workspace/inputs/assets/tools/ue-playtest /workspace/inputs/assets/tools/build-and-run.sh \
 && cp /workspace/inputs/assets/tools/ue-playtest /workspace/inputs/assets/tools/build-and-run.sh /usr/local/bin/ \
 && chown -R agent:agent /workspace/exports && chown agent:agent /workspace \
 && find /workspace/inputs -type l | (! grep .) && test ! -e /usr/local/bin/submit.sh
# Neutral-wording release: two leftovers of the base layers that the working user can read are cleaned here (same behaviour):
# (1) stale UnrealBuildTool action-cache records copied in with the engine tree (they name build-host paths that do not exist
#     in this image, so they can never be used); the directory tree is kept;
# (2) the two comment lines at the top of the /usr/local/bin/sleep helper (the script body is unchanged).
RUN test -d /opt/unreal/Engine/Saved/UnrealBuildTool/Cache \
 && find /opt/unreal/Engine/Saved/UnrealBuildTool/Cache -type f -name '*.bin' -delete \
 && ! grep -rqaE 'TaskObserve|/work/' /opt/unreal/Engine/Saved/UnrealBuildTool \
 && sed -n '2p' /usr/local/bin/sleep | grep -q '^# Diagnostic shim' && sed -n '4p' /usr/local/bin/sleep | grep -q '^if \[ "\$1" = "infinity" \]' \
 && sed -i '2,3c\# Resource snapshots: for `sleep infinity`, also print memory, process, GPU and disk figures to stdout every 30 s.\n# All other calls: real sleep.' /usr/local/bin/sleep \
 && sh -n /usr/local/bin/sleep && test "$(wc -l < /usr/local/bin/sleep)" = 19 && ! grep -qiE 'agent|harbor|modal|sandbox' /usr/local/bin/sleep \
 && chown root:root /usr/local/bin/sleep && chmod 755 /usr/local/bin/sleep
# UBT on UE 5.8 under gVisor: UBA process detouring (LD_PRELOAD) kills Modal GPU sandboxes after the link step; keep the UBA
# executor but disable detouring, for every user and shell (image ENV, /etc/environment, login shells).
ENV UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor=false
RUN echo 'UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor=false' >> /etc/environment  && echo 'export UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor=false' > /etc/profile.d/ubt-no-detour.sh
USER root
WORKDIR /workspace
