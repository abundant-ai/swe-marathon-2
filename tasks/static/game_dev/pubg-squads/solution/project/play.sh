#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
exec python3 "${project_dir}/Tools/launch_linux.py" "${project_dir}/build/Linux/BattleRoyale.sh" "$@"
