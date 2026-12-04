#!/bin/sh
# Keep the public startup inventory available for collection after agent setup.
set -eu
cd /app
receipt=$(mktemp /var/log/ridge-engine-inventory.XXXXXX)
trap 'rm -f "$receipt"' EXIT
{
echo 'Top-level application entries after public setup'
find . -mindepth 1 -maxdepth 1 -printf '%f\n' | sort
echo 'Public brief and installer checksums'
sha256sum runtime/agent-setup.sh runtime/install-os.sh runtime/ubuntu/deb-sha256.txt environment/inputs/assets/brief/00_overview.md
echo 'Unreal distribution build information'
if [ -r /opt/unreal/Engine/Build/Build.version ]; then
    cat /opt/unreal/Engine/Build/Build.version
else
    echo 'No Unreal build metadata in this environment'
fi
echo 'Installed gameplay and recording tools'
dpkg-query -W ffmpeg xvfb xdotool tesseract-ocr libvulkan1
} > "$receipt"
chmod 0644 "$receipt"
mv "$receipt" /var/log/ridge-engine-inventory.txt
cat /var/log/ridge-engine-inventory.txt
