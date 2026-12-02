#!/bin/sh
# Regenerate public and private photographs using isolated Blender and the same cameras as grading.
set -eu
root=$(CDPATH='' cd "$(dirname "$0")/.." && pwd)
scene=${1:?Supply the directory containing the reference construction-site.blend}
work=${2:?Supply a new absolute scratch path}
test ! -e "$work" || { echo "Reference scratch directory already exists" >&2; exit 1; }
mkdir -p "$work" "$root/tests/references" "$root/environment/references"
docker run --rm --network none -v "$root/tests:/tests:ro" -v "$scene:/app:ro" -v "$work:/out" \
    construction-blender-verifier:local blender-offline -b -t 4 --factory-startup --disable-autoexec --python-exit-code 61 \
    --python /tests/render_scene.py -- /app/construction-site.blend /out
cp "$work"/*.jpg "$root/tests/references/"
for shot in front plan digger tipper mobile_crane mixer building_crew crew_front_left crew_front_right crew_rear_left crew_rear_right digger_81 tipper_81 mobile_crane_81 mixer_81; do
    cp "$work/$shot.jpg" "$root/environment/references/$shot.jpg"
done
docker run --rm --network none -v "$root/tests:/tests:ro" -v "$scene:/app:ro" -v "$work:/out" \
    construction-blender-verifier:local blender-offline -b -t 4 --factory-startup --disable-autoexec --python-exit-code 61 \
    --python /tests/crossing_render.py -- /app/construction-site.blend /out
cp "$work"/bridge_*.jpg "$root/tests/references/"
for shot in take carry land release side reverse under joint wide lift_camera seat_camera; do
    cp "$work/bridge_$shot.jpg" "$root/environment/references/bridge_$shot.jpg"
done
