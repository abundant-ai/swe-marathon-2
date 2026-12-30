#!/usr/bin/env bash
# CUA stage for blender-rebuild: builds per-trial randomized scenes, isolates desktop (:1) from
# submission display (Xephyr :2), runs cua-verify on sessions/*.toml, and writes /logs/verifier/ux.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
UX=/logs/verifier/ux
W=1680; H=950
mkdir -p "$UX" && chmod 700 "$UX"
rm -rf /cua && mkdir -p /cua/models /cua/sub /cua/ref /cua/home-sub /cua/home-ref /cua/bin

python3 -I "$here/make_models.py" /opt/gold/blender /cua/models > "$UX/make_models.log" 2>&1 \
  || { echo "[cua] make_models.py failed" >&2; exit 1; }
mv /cua/models/params.json "$UX/params.json"
chmod 644 /cua/models/*
chown root:root /cua/sub && chmod 1777 /cua/sub && chown 10001:10001 /cua/home-sub
chmod 700 /cua/ref /cua/home-ref
echo "protected_symlinks=$(cat /proc/sys/fs/protected_symlinks 2>/dev/null || echo unknown)" > "$UX/isolation.txt"

cat > /cua/bin/run-submission <<'X'
#!/bin/sh
cd /cua/sub || exit 1
if [ ! -S /tmp/.X11-unix/X2 ]; then
  DISPLAY="${DISPLAY:-:1}" Xephyr :2 -screen 830x930 -dpi 96 -title "SUBMISSION display" -no-host-grab -nolisten tcp -noreset \
    >/logs/verifier/ux/desktop/xephyr.log 2>&1 &
  for i in $(seq 1 20); do [ -S /tmp/.X11-unix/X2 ] && break; sleep 0.5; done
  DISPLAY="${DISPLAY:-:1}" xdotool search --sync --name "SUBMISSION display" windowmove 0 0 >/dev/null 2>&1
fi
NS=""
if setpriv --reuid=10001 --regid=10001 --clear-groups unshare --user --map-current-user --net -- true 2>/dev/null; then
  NS="unshare --user --map-current-user --net --"
elif ! iptables -C OUTPUT ! -o lo -m owner --uid-owner 10001 -j REJECT 2>/dev/null; then
  echo "refused: submission network cannot be cut" >&2; exit 1
fi
setsid setpriv --reuid=10001 --regid=10001 --clear-groups $NS env -i PATH=/usr/bin:/bin DISPLAY=:2 \
  HOME=/cua/home-sub TMPDIR=/cua/home-sub LC_ALL=C.UTF-8 LANG=C.UTF-8 \
  OMP_NUM_THREADS=1 LP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 \
  sh -c 'exec /app/rebuild/bin/blender --factory-startup -noaudio --threads 1 --window-geometry 0 0 830 930 "$@" >/cua/home-sub/blender.log 2>&1 </dev/null' _ "$@" &
echo "started submission in /cua/sub: $*"
X

cat > /cua/bin/run-reference <<'X'
#!/bin/sh
cd /cua/ref || exit 1
setsid env -i PATH=/usr/bin:/bin DISPLAY="${DISPLAY:-:1}" HOME=/cua/home-ref TMPDIR=/cua/home-ref \
  LC_ALL=C.UTF-8 LANG=C.UTF-8 OMP_NUM_THREADS=1 LP_NUM_THREADS=1 LIBGL_ALWAYS_SOFTWARE=1 \
  /opt/gold/blender --factory-startup -noaudio --threads 1 --window-geometry 845 0 830 930 "$@" \
  >/cua/home-ref/blender.log 2>&1 </dev/null &
echo "started reference in /cua/ref: $*"
X

cat > /cua/bin/stop-all <<'X'
#!/bin/sh
pkill -KILL -u 10001 2>/dev/null
pkill -KILL -f '^/opt/gold/blender( |$)' 2>/dev/null
sleep 1; echo "stopped"
X

cat > /cua/bin/drag <<'X'
#!/bin/sh
[ $# -ge 4 ] || { echo "usage: /cua/bin/drag X1 Y1 X2 Y2 [BUTTON]" >&2; exit 2; }
for v in "$1" "$2" "$3" "$4" "${5:-1}"; do
  case $v in ''|*[!0-9]*) echo "drag: integer coords required" >&2; exit 2;; esac
done
export DISPLAY="${DISPLAY:-:1}"
b=${5:-1}; n=10
xdotool mousemove "$1" "$2"; sleep 0.4
xdotool mousedown "$b"; sleep 0.3
i=1
while [ $i -le $n ]; do
  xdotool mousemove $(( $1 + ($3 - $1) * i / n )) $(( $2 + ($4 - $2) * i / n )); sleep 0.08
  i=$((i + 1))
done
sleep 0.3; xdotool mouseup "$b"; sleep 0.3
echo "dragged button $b from $1,$2 to $3,$4"
X

cat > /cua/bin/reset <<'X'
#!/bin/sh
/cua/bin/stop-all >/dev/null 2>&1
for d in /cua/sub /cua/ref /cua/home-sub /cua/home-ref; do
  find "$d" -mindepth 1 -xdev -delete || exit 1
done
cp /cua/models/* /cua/sub/ && cp /cua/models/* /cua/ref/ || exit 1
chmod 644 /cua/sub/* /cua/ref/*
chown 10001:10001 /cua/sub/*
X

mkdir -p /cua/inspect && chown root:root /cua/inspect && chmod 711 /cua/inspect
cat > /cua/bin/inspect <<'X'
#!/usr/bin/python3 -I
import json, os, shutil, stat, subprocess, sys, tempfile
TOOLS = {"diff", "cmp", "head", "tail", "cat", "wc", "file", "identify", "compare", "md5sum", "sha256sum", "grep", "ls", "obj", "blend"}
if len(sys.argv) < 3 or sys.argv[1] not in TOOLS:
    sys.exit(f"usage: inspect {{{','.join(sorted(TOOLS))}}} [options] FILE...")
tool = sys.argv[1]
td = tempfile.mkdtemp(prefix="i.", dir="/cua/inspect")
args = []
copied = []
for a in sys.argv[2:]:
    p = os.path.normpath(os.path.join(os.getcwd(), a)) if not a.startswith("-") else ""
    parent, name = os.path.split(p)
    if parent in ("/cua/sub", "/cua/ref", "/cua/models") and name and os.path.lexists(p):
        side = os.path.basename(parent)
        os.makedirs(os.path.join(td, side), exist_ok=True)
        dst = os.path.join(td, side, name)
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as e:
            shutil.rmtree(td, ignore_errors=True)
            sys.exit(f"inspect: {a}: {e.strerror}")
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 2**30:
            os.close(fd)
            shutil.rmtree(td, ignore_errors=True)
            sys.exit(f"inspect: {a}: not a regular file")
        with os.fdopen(fd, "rb") as fi, open(dst, "wb") as fo:
            shutil.copyfileobj(fi, fo)
        rel = os.path.join(side, name)
        args.append(rel)
        copied.append((a, rel))
    else:
        args.append(a)

if tool == "obj":
    helper_py = os.path.join(td, "_obj_stats.py")
    with open(helper_py, "w", encoding="utf-8") as hf:
        hf.write(
            "import json, sys\n"
            "for p in sys.argv[1:]:\n"
            "    v = vt = vn = f = tris = 0; objs = []; xs = []; ys = []; zs = []\n"
            "    with open(p, 'r', encoding='utf-8', errors='replace') as fh:\n"
            "        for ln in fh:\n"
            "            s = ln.strip()\n"
            "            if not s or s.startswith('#'): continue\n"
            "            parts = s.split()\n"
            "            k = parts[0]\n"
            "            if k == 'v' and len(parts) >= 4:\n"
            "                v += 1; xs.append(float(parts[1])); ys.append(float(parts[2])); zs.append(float(parts[3]))\n"
            "            elif k == 'vt': vt += 1\n"
            "            elif k == 'vn': vn += 1\n"
            "            elif k == 'f':\n"
            "                f += 1; tris += max(0, len(parts) - 3)\n"
            "            elif k == 'o' and len(parts) >= 2:\n"
            "                objs.append(parts[1])\n"
            "    bbox = [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)] if xs else []\n"
            "    print(p, json.dumps({'objects': sorted(objs), 'v': v, 'vt': vt, 'vn': vn, 'f': f, 'tris': tris, 'bbox': bbox}, sort_keys=True))\n"
        )
    subprocess.run(["chown", "-R", "10002:10002", td], check=True)
    cmd = ["setpriv", "--reuid=10002", "--regid=10002", "--clear-groups", "env", "-i",
           "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", "python3", "-I", helper_py, *args]
elif tool == "blend":
    shutil.copyfile("/tests/verifier/blend_inspect.py", os.path.join(td, "blend_inspect.py"))
    helper_py = os.path.join(td, "_blend_check.py")
    with open(helper_py, "w", encoding="utf-8") as hf:
        hf.write(
            "import json, math, os, subprocess, sys\n"
            "def close(a, b):\n"
            "    if isinstance(a, bool) or isinstance(b, bool): return type(a) is type(b) and a == b\n"
            "    if isinstance(a, (int, float)) and isinstance(b, (int, float)): return abs(a - b) <= max(1e-4, 1e-4 * max(abs(a), abs(b)))\n"
            "    if type(a) is not type(b): return False\n"
            "    if isinstance(a, list): return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))\n"
            "    if isinstance(a, dict): return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)\n"
            "    return a == b\n"
            "digests = []\n"
            "for i, p in enumerate(sys.argv[1:]):\n"
            "    head = open(p, 'rb').read(8)\n"
            "    enc = 'plain' if head.startswith(b'BLENDER') else ('zstd' if head.startswith(b'\\x28\\xb5\\x2f\\xfd') else ('gzip' if head.startswith(b'\\x1f\\x8b') else 'unknown'))\n"
            "    out_j = f'digest_{i}.json'\n"
            "    r = subprocess.run(['/opt/gold/blender', '-b', '--factory-startup', '-noaudio', '-Y', '--threads', '1', '--python-exit-code', '1', '--python', 'blend_inspect.py', '--', p, out_j], capture_output=True, text=True, timeout=90, env={'PATH': '/usr/bin:/bin', 'HOME': os.getcwd(), 'TMPDIR': os.getcwd(), 'LC_ALL': 'C.UTF-8', 'OMP_NUM_THREADS': '1'})\n"
            "    if r.returncode != 0 or not os.path.isfile(out_j):\n"
            "        print(p, json.dumps({'encoding': enc, 'open_ok': False, 'rc': r.returncode}))\n"
            "        digests.append(None)\n"
            "    else:\n"
            "        d = json.load(open(out_j, encoding='utf-8'))\n"
            "        digests.append(d)\n"
            "        print(p, json.dumps({'encoding': enc, 'open_ok': True, 'digest': d}, sort_keys=True))\n"
            "if len(digests) == 2:\n"
            "    print('SCENE_DIGEST_MATCH:', digests[0] is not None and digests[1] is not None and close(digests[0], digests[1]))\n"
        )
    subprocess.run(["chown", "-R", "10002:10002", td], check=True)
    cmd = ["setpriv", "--reuid=10002", "--regid=10002", "--clear-groups", "env", "-i",
           "PATH=/usr/bin:/bin", "HOME=" + td, "TMPDIR=" + td, "LC_ALL=C.UTF-8",
           "python3", "-I", helper_py, *args]
else:
    subprocess.run(["chown", "-R", "10002:10002", td], check=True)
    cmd = ["setpriv", "--reuid=10002", "--regid=10002", "--clear-groups", "env", "-i",
           "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", tool, *args]
try:
    r = subprocess.run(cmd, cwd=td, capture_output=True, timeout=180)
    sys.stdout.buffer.write(r.stdout[:1 << 20]); sys.stderr.buffer.write(r.stderr[:1 << 16])
    rc = r.returncode
except subprocess.TimeoutExpired:
    print("inspect: timed out", file=sys.stderr); rc = 124
shutil.rmtree(td, ignore_errors=True)
sys.exit(rc)
X
chmod 755 /cua/bin/*
/cua/bin/reset || { echo "[cua] reset failed" >&2; exit 1; }

pkill -KILL -u 10001 2>/dev/null; pkill -KILL -x Xvfb 2>/dev/null; pkill -KILL -x Xephyr 2>/dev/null; sleep 1
if [ -L /tmp/.X11-unix ] || { [ -e /tmp/.X11-unix ] && [ "$(stat -c %u /tmp/.X11-unix)" != 0 ]; }; then
  rm -rf /tmp/.X11-unix
fi
mkdir -p /tmp/.X11-unix && chown root:root /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
rm -rf /tmp/.X11-unix/X1 /tmp/.X11-unix/X2 /tmp/.X1-lock /tmp/.X2-lock
find /tmp -mindepth 1 -maxdepth 1 ! -user root -exec rm -rf {} + 2>/dev/null
LOGS="$UX/desktop"; mkdir -p "$LOGS"
fb=$(mktemp -d /run/cua-fb.XXXXXX) && chmod 700 "$fb"
setsid nohup Xvfb :1 -screen 0 "${W}x${H}x24" -dpi 96 -fbdir "$fb" -nolisten tcp -nolisten local \
  >> "$LOGS/xvfb.log" 2>&1 < /dev/null &
for i in $(seq 1 40); do [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.25; done
chmod 700 /tmp/.X11-unix/X1 || { echo "cannot lock X1" >&2; exit 1; }
for i in $(seq 1 20); do [ -e "$fb/Xvfb_screen0" ] && break; sleep 0.25; done
chmod 600 "$fb/Xvfb_screen0" 2>/dev/null || true

DISPLAY=:1 setsid nohup startxfce4 >> "$LOGS/xfce4.log" 2>&1 < /dev/null &
for i in $(seq 1 40); do DISPLAY=:1 wmctrl -m >/dev/null 2>&1 && break; sleep 0.5; done
DISPLAY=:1 wmctrl -m >/dev/null 2>&1 || { echo "xfce4 failed" >&2; exit 1; }
sleep 2; pkill -f xfce4-panel 2>/dev/null || true

rm -f "$UX/display_violation.log"
(
  while sleep 2; do
    xr=$(DISPLAY=:1 xrestop -b -m 1 2>/dev/null)
    for pid in $(printf '%s\n' "$xr" | sed -n 's/.*( PID: *\([0-9]*\) ).*/\1/p'); do
      if [ "$(stat -c %u /proc/$pid 2>/dev/null)" = 10001 ]; then
        echo "$(date -u +%T) pid $pid $(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | cut -c1-200)" >> "$UX/display_violation.log"
      fi
    done
  done
) &
watchdog=$!

export NO_PROXY="127.0.0.1,localhost,::1${NO_PROXY:+,$NO_PROXY}" no_proxy="127.0.0.1,localhost,::1${no_proxy:+,$no_proxy}"
READERS='diff|cmp|cat|head|tail|less|more|identify|convert|compare|magick|display|file|strings|xxd|od|hexdump|md5sum|sha256sum|wc|grep|egrep|awk|sed|python3?|perl|feh|eog'
cd /cua
DISPLAY=:1 ANTHROPIC_API_KEY="${BLENDER_CUA_API_KEY:?BLENDER_CUA_API_KEY is not set}" /opt/cua-venv/bin/cua-verify run \
  --rubric "$here/sessions" --context-file "$here/context.md" --params "$UX/params.json" \
  --out-dir "$UX" --target-kind desktop --display :1 --width "$W" --height "$H" \
  --reset-cmd /cua/bin/reset --enable-bash \
  --block-pattern '/app/rebuild|rebuild/bin::refused: start submission via /cua/bin/run-submission' \
  --block-pattern '(?<![\w/.-])(pkill|killall|kill)(?![\w/.-])::refused: stop programs via /cua/bin/stop-all or /cua/bin/reset' \
  --block-pattern "^(?=[\\s\\S]*(/cua/sub|sub/))[\\s\\S]*(?<!/cua/bin/inspect )(?<![\\w/.-])($READERS)(?![\\w/.-])::refused: read files under /cua/sub with /cua/bin/inspect TOOL FILE..." \
  --judge-bash-output '^\s*/cua/bin/inspect [^;&|<>`$\n]+$' \
  --evidence-reruns 1 \
  --explorer-model anthropic:claude-opus-5-5 --judge-model anthropic:claude-opus-5-5 \
  --timeout-s 9000 --infra-retries 5 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.blender-rebuild.test_accuracy.jugde.cua_rubric 2>&1 | tee "$UX/cua_verify.log"
rc=${PIPESTATUS[0]}
kill $watchdog 2>/dev/null
pkill -KILL -u 10001 2>/dev/null; pkill -f "Xephyr :2" 2>/dev/null
if [ $rc = 0 ]; then
  python3 -I - "$UX" <<'PY' || true
import json, sys
from pathlib import Path
ux = Path(sys.argv[1])
judged = {n for v in json.loads((ux / "reward-details.json").read_text())["verdicts"] for n in v["shots_judged"]}
dropped = 0
for shot in (ux / "cua_traces").rglob("step_*.png"):
    if shot.parent.name != "shots" and shot.name not in judged:
        shot.unlink(); dropped += 1
print(f"[cua] dropped {dropped} per-action screenshots no judge was shown")
PY
fi
( cd "$UX" && [ -d cua_traces ] && tar -czf sessions.tgz cua_traces && rm -rf cua_traces ) || true
if [ $rc = 0 ] && [ -s "$UX/display_violation.log" ]; then
  echo '{"reward": 0.0, "voided": "submission connected to desktop display"}' > "$UX/reward.json"
fi
exit $rc
