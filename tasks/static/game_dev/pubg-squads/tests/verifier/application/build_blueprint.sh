#!/usr/bin/env bash
set -euo pipefail

# This runs as the unprivileged build account in a disposable project copy.
project="$PWD"
uat="$UE_ROOT/Engine/Build/BatchFiles/RunUAT.sh"
area="$(mktemp -d "$project/.observed-game-XXXXXXXX")"
plugin="$project/Plugins/SquadPlayObserve"
"$uat" BuildPlugin "-Plugin=$plugin/SquadPlayObserve.uplugin" \
    "-Package=$area/plugin" -TargetPlatforms=Linux -unattended -utf8output
for part in Binaries Intermediate; do
    if [[ -d "$area/plugin/$part" ]]; then
        mkdir -p "$plugin/$part"
        cp -a "$area/plugin/$part/." "$plugin/$part/"
    fi
done
# Let UAT generate the target needed by a content-only project with a code plugin.
"$uat" BuildCookRun "-project=$project/BattleRoyale.uproject" -platform=Linux \
    -clientconfig=Development -build -cook -stage -pak -archive \
    "-archivedirectory=$area/archive" -unattended -nop4 -utf8output \
    '-ubtargs=-NoUBA -NoUBALocal'
# Preserve the submitted packaging layout and all behavior in its launcher. UAT has
# now produced the content-only project's plugin binaries and temporary target.
bash "$project/build.sh"
