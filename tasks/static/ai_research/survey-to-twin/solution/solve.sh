#!/usr/bin/env bash
# Reference solution: measures every value of the twin from /app/survey/.
#
# solution/infer/ reads only the survey (units.md, kitchen notes, EXIF, the
# showroom and kitchen photos and the clips). It finds the calibration boards,
# poses every camera, sizes and labels the showroom units, measures the
# close-up details and the opening limits and hinge side in the clips, fuses
# every fact into one value per constant, derives each layout switch from the
# labelled showroom units and measures the kitchen scene. Stage checkpoints go
# to $work, so a rerun resumes. About 25 min on 2 CPUs, under 2 GB.
#
# infer.install then writes the twin's _params.json and _scene.json into the
# twin template (solution/twin holds the family grammar only), smoke-tests it
# and prints the provenance table: each value with its spread, n and the
# photos or clips it came from, or "trade default" for the few stock sizes no
# photo shows. It exits 1 when any fact is missing, unresolved or out of its
# sanity range, or a rule could not be derived; the twin is still written.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
APP="${APP:-/app}"
SURVEY="${SURVEY:-$APP/survey}"
work="${WORK:-$(mktemp -d)}"
export OMP_NUM_THREADS=1
rm -rf "$APP/twin"
cp -r "$here/twin" "$APP/twin"
PYTHONPATH="$here" python3 -m infer "$SURVEY" "$work/measured.json" --work "$work"
chmod -R a+rX "$APP/twin"
PYTHONPATH="$here" python3 -m infer.install "$APP/twin" "$work/measured.json"
