#!/bin/bash
set -euo pipefail
umask 022
tests_dir="$(cd "$(dirname "$0")" && pwd)"
out=/logs/verifier
submission=/app/construction-site.blend
mkdir -p "$out"
chmod 0700 "$out"
rm -f "$out/reward.json" "$out/reward.txt"
grade() {
    /opt/verify/bin/python -I -c 'import runpy,sys; sys.path.insert(0,sys.argv[1]); del sys.argv[1]; runpy.run_path(sys.path[0]+"/verify.py",run_name="__main__")' \
        "$tests_dir" --submission "$submission" --renders "$out/renders" --references "$tests_dir/references" --out "$out"
}
if [[ ! -f "$submission" || -L "$submission" || ! -s "$submission" ]]; then
    grade
    exit 0
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
chmod 0711 "$work"
install -d -m 0755 "$work/artifact"
install -m 0444 "$submission" "$work/artifact/submission.blend"
install -d -m 0700 -o nobody -g nogroup "$work/home" "$work/render"
# Keys and provider endpoints are absent from this process. The launcher denies
# IP sockets before opening Blender. The grader alone writes score artifacts.
cd "$work"
timeout -k 15 1800 setpriv --reuid=nobody --regid=nogroup --clear-groups --no-new-privs \
    --inh-caps=-all --ambient-caps=-all --bounding-set=-all \
    env -i PATH=/usr/local/bin:/usr/bin:/bin HOME="$work/home" TMPDIR="$work/home" \
    LANG=C.UTF-8 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 \
    /usr/local/bin/blender-offline -b --factory-startup --disable-autoexec -t 6 --python-exit-code 61 \
    --python "$tests_dir/render_scene.py" -- "$work/artifact/submission.blend" "$work/render" \
    > "$out/render.log" 2>&1
timeout -k 15 900 setpriv --reuid=nobody --regid=nogroup --clear-groups --no-new-privs \
        --inh-caps=-all --ambient-caps=-all --bounding-set=-all \
        env -i PATH=/usr/local/bin:/usr/bin:/bin HOME="$work/home" TMPDIR="$work/home" \
        LANG=C.UTF-8 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 \
        /usr/local/bin/blender-offline -b --factory-startup --disable-autoexec -t 6 --python-exit-code 61 \
        --python "$tests_dir/crossing_render.py" -- "$work/artifact/submission.blend" "$work/render" \
        > "$out/crossing-render.log" 2>&1
# Copy only the known render products; the unprivileged process cannot write
# the diagnostics directory. No symlinks, devices, oversized files or extra paths.
mkdir -p "$out/renders"
/opt/verify/bin/python -I "$tests_dir/stage_renders.py" "$work/render" "$out/renders"
grade
