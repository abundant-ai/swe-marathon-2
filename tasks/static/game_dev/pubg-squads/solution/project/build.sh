#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
engine_dir="${UE_ROOT:-/opt/unreal}/Engine"
project_file="${project_dir}/BattleRoyale.uproject"
editor="${engine_dir}/Binaries/Linux/UnrealEditor-Cmd"
headless=(-unattended -nop4 -NullRHI -ddc=InstalledNoZenLocalFallback -stdout -FullStdOutLogOutput)
"${engine_dir}/Build/BatchFiles/Linux/Build.sh" BattleRoyaleEditor Linux Development \
    "-Project=${project_file}" -NoHotReload -NoUBA -NoUBALocal
"${editor}" "${project_file}" "${headless[@]}" \
    -run=pythonscript "-script=${project_dir}/Tools/create_assets.py"
"${editor}" "${project_file}" "${headless[@]}" \
    -run=cook -targetplatform=Linux -map=/Engine/Maps/Entry
if "${engine_dir}/Build/BatchFiles/RunUAT.sh" BuildCookRun -unattended -nop4 \
    "-project=${project_file}" -platform=Linux -clientconfig=Development \
    -map=/Engine/Maps/Entry -build -skipcook -stage -pak -archive "-archivedirectory=${project_dir}/build" \
    -utf8output '-ubtargs=-NoUBA -NoUBALocal'; then
    test -x "${project_dir}/build/Linux/BattleRoyale.sh"
else
    result=$?
    uat_log="${HOME}/Library/Logs/Unreal Engine/LocalBuildLogs/Log.txt"
    if [[ -r "${uat_log}" ]]; then
        tail -n 120 "${uat_log}" >&2
    fi
    exit "${result}"
fi
