#!/usr/bin/env bash
set -euo pipefail
solution_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
install -d /app/pubg
cp -R "${solution_dir}/project/." /app/pubg/
chmod +x /app/pubg/build.sh /app/pubg/play.sh
runner=()
if [ "$(id -u)" = 0 ]; then
    chown -R agent:"$(id -gn agent)" /app/pubg
    runner=(runuser -u agent --)
fi
if [[ "${RIDGE_INSPECT_BLUEPRINT:-0}" == 1 ]]; then
    graph_check=$(mktemp /var/tmp/ridge-graph-check.XXXXXXXX.py)
    install -m 0444 "${solution_dir}/inspect_blueprint.py" "$graph_check"
    "${runner[@]}" python3 "$graph_check" /app/pubg/blueprint-export.json || echo "Blueprint export check incomplete" >&2
    rm -f "$graph_check"
fi
"${runner[@]}" /app/pubg/build.sh
if [[ "${RIDGE_EXPORT_LINUX:-0}" == 1 ]]; then
    "${runner[@]}" tar -czf /app/pubg/build/Dinner-at-the-Ridge-Linux.tar.gz \
        --exclude='*.debug' --exclude='*.sym' -C /app/pubg/build Linux
fi
"${runner[@]}" python3 /app/pubg/Tools/capture_routes.py
