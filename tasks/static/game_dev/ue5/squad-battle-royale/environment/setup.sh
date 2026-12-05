#!/bin/sh
# Prepare the workspace before work starts: read-only inputs, a writable project
# folder, the tools on the path, and engine directories an ordinary account can build into.
set -eu
account=agent
id "$account" >/dev/null 2>&1 || useradd -m -s /bin/bash "$account"
mkdir -p /workspace/exports/project /opt/library
rm -rf /opt/library/UEGame
cp -R /workspace/inputs/assets/UEGame /opt/library/UEGame
cp /workspace/inputs/assets/tools/ue-playtest /workspace/inputs/assets/tools/ue-match /usr/local/bin/
chmod 755 /usr/local/bin/ue-playtest /usr/local/bin/ue-match
chown -R root:root /workspace/inputs /opt/library/UEGame
chmod -R a+rX,go-w /workspace/inputs /opt/library/UEGame
chmod 755 /workspace/inputs/assets/tools/ue-playtest /workspace/inputs/assets/tools/ue-match
chown -R "$account" /workspace/exports
chown "$account" /workspace
for path in Epic Engine/Intermediate Engine/Programs/UnrealBuildTool Engine/Programs/AutomationTool/Saved Engine/Saved Engine/DerivedDataCache; do
    install -d "/opt/unreal/$path"
    chown -R "$account" "/opt/unreal/$path"
done
rm -f /workspace/setup.sh /workspace/.dockerignore
