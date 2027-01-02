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
  ${_VERIFIER_STAGE_TREE_ID:+_VERIFIER_STAGE_TREE_ID="$_VERIFIER_STAGE_TREE_ID"} \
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
pkill -KILL -f '^Xephyr :2( |$)' 2>/dev/null || true
rm -f /tmp/.X11-unix/X2 /tmp/.X2-lock 2>/dev/null || true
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
TOOLS = {"diff", "cmp", "head", "tail", "cat", "wc", "file", "identify", "compare", "md5sum", "sha256sum", "grep", "ls", "obj", "blend", "render"}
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
            "import json, math, re, sys\n"
            "_FLT = re.compile(r'^[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?$', re.ASCII)\n"
            "_INT = re.compile(r'^[+-]?[0-9]+$', re.ASCII)\n"
            "_CORNER = re.compile(r'^[+-]?[0-9]+(?:/[+-]?[0-9]+(?:/[+-]?[0-9]+)?|//[+-]?[0-9]+)?$', re.ASCII)\n"
            "parsed = []\n"
            "for p in sys.argv[1:]:\n"
            "    v_list = []; vt_cnt = vn_cnt = f = tris = loose_lines = loose_points = invalid_coords = invalid_faces = 0\n"
            "    objs = []; cur_sec = 0; cur_obj = ''; sec_names = {0: ''}\n"
            "    faces_raw = []; lines_raw = []; points_raw = []\n"
            "    def _chk_floats(vals, nmin, nmax):\n"
            "        if not (nmin <= len(vals) <= nmax): return None\n"
            "        out = []\n"
            "        for tok in vals:\n"
            "            if not _FLT.match(tok): return None\n"
            "            x = float(tok)\n"
            "            if not math.isfinite(x): return None\n"
            "            out.append(x)\n"
            "        return tuple(out)\n"
            "    def _iter_obj_records(path):\n"
            "        raw = open(path, 'rb').read()\n"
            "        phys = [(ln[:-1] if ln.endswith(b'\\r') else ln).decode('utf-8', errors='replace') for ln in raw.split(b'\\n')]\n"
            "        buf = ''\n"
            "        for ln in phys:\n"
            "            st = ln.rstrip(' \\t\\v\\f\\r')\n"
            "            if st.endswith('\\\\'):\n"
            "                buf += st[:-1] + ' '\n"
            "            else:\n"
            "                yield buf + ln\n"
            "                buf = ''\n"
            "        if buf:\n"
            "            yield buf\n"
            "    _BAD_CTRL = re.compile(r'[\\x00-\\x08\\x0e-\\x1f\\x7f]')\n"
            "    for ln in _iter_obj_records(p):\n"
            "        if _BAD_CTRL.search(ln):\n"
            "            invalid_coords += 1\n"
            "            continue\n"
            "        s = ln.strip(' \\t\\v\\f\\r')\n"
            "        if not s or s.startswith('#'): continue\n"
            "        parts = re.split(r'[ \\t\\v\\f\\r]+', s)\n"
            "        k = parts[0]\n"
            "        if k == 'v':\n"
            "            co = _chk_floats(parts[1:], 3, 4)\n"
            "            if co is None: invalid_coords += 1\n"
            "            else: v_list.append(co[:3])\n"
            "        elif k == 'vt':\n"
            "            co = _chk_floats(parts[1:], 1, 3)\n"
            "            if co is None: invalid_coords += 1\n"
            "            else: vt_cnt += 1\n"
            "        elif k == 'vn':\n"
            "            co = _chk_floats(parts[1:], 3, 3)\n"
            "            if co is None: invalid_coords += 1\n"
            "            else: vn_cnt += 1\n"
            "        elif k == 'f':\n"
            "            faces_raw.append((cur_sec, parts[1:], len(v_list), vt_cnt, vn_cnt))\n"
            "        elif k == 'l':\n"
            "            lines_raw.append((parts[1:], len(v_list), vt_cnt))\n"
            "        elif k == 'p':\n"
            "            points_raw.append((parts[1:], len(v_list)))\n"
            "        elif k == 'o':\n"
            "            cur_sec += 1\n"
            "            cur_obj = s[1:].strip(' \\t')\n"
            "            sec_names[cur_sec] = cur_obj\n"
            "            objs.append(cur_obj)\n"
            "    def _resolve(tok, seen_count):\n"
            "        if not _INT.match(tok): return None\n"
            "        idx = int(tok)\n"
            "        if idx == 0: return None\n"
            "        if idx > 0:\n"
            "            r = idx - 1\n"
            "            return r if 0 <= r < seen_count else None\n"
            "        r = seen_count + idx\n"
            "        return r if 0 <= r < seen_count else None\n"
            "    sec_faces = {}\n"
            "    used_verts = set()\n"
            "    for sec_id, toks, v_seen, vt_seen, vn_seen in faces_raw:\n"
            "        if len(toks) < 3:\n"
            "            invalid_faces += 1; continue\n"
            "        ok_face = True; v_indices = []\n"
            "        for tok in toks:\n"
            "            if not _CORNER.match(tok): ok_face = False; break\n"
            "            segs = tok.split('/')\n"
            "            vi = _resolve(segs[0], v_seen)\n"
            "            if vi is None: ok_face = False; break\n"
            "            v_indices.append(vi)\n"
            "            if len(segs) >= 2 and segs[1]:\n"
            "                if _resolve(segs[1], vt_seen) is None: ok_face = False; break\n"
            "            if len(segs) == 3 and segs[2]:\n"
            "                if _resolve(segs[2], vn_seen) is None: ok_face = False; break\n"
            "        if not ok_face or len(set(v_indices)) < 3:\n"
            "            invalid_faces += 1\n"
            "        else:\n"
            "            f += 1; tris += len(v_indices) - 2\n"
            "            used_verts.update(v_indices)\n"
            "            sec_faces.setdefault(sec_id, []).append(tuple(v_indices))\n"
            "    for toks, v_seen, vt_seen in lines_raw:\n"
            "        if len(toks) < 2:\n"
            "            invalid_faces += 1; continue\n"
            "        ok_l = True\n"
            "        for tok in toks:\n"
            "            segs = tok.split('/')\n"
            "            if len(segs) > 2 or not segs[0] or _resolve(segs[0], v_seen) is None:\n"
            "                ok_l = False; break\n"
            "            if len(segs) == 2 and (not segs[1] or _resolve(segs[1], vt_seen) is None):\n"
            "                ok_l = False; break\n"
            "        if not ok_l: invalid_faces += 1\n"
            "        else: loose_lines += 1\n"
            "    for toks, v_seen in points_raw:\n"
            "        if len(toks) < 1 or any(_resolve(tok, v_seen) is None for tok in toks):\n"
            "            invalid_faces += 1\n"
            "        else:\n"
            "            loose_points += 1\n"
            "    sections = []\n"
            "    for sid, flist in sec_faces.items():\n"
            "        if not flist: continue\n"
            "        v_deg = {}\n"
            "        edge_cnt = {}\n"
            "        v_nbrs = {}\n"
            "        for face in flist:\n"
            "            nf = len(face)\n"
            "            for k, vi in enumerate(face):\n"
            "                v_deg[vi] = v_deg.get(vi, 0) + 1\n"
            "                vj = face[(k + 1) % nf]\n"
            "                ek = (vi, vj) if vi < vj else (vj, vi)\n"
            "                edge_cnt[ek] = edge_cnt.get(ek, 0) + 1\n"
            "                v_nbrs.setdefault(vi, set()).add(vj)\n"
            "                v_nbrs.setdefault(vj, set()).add(vi)\n"
            "        polys = []\n"
            "        for face in flist:\n"
            "            corners = tuple((tuple(round(c, 3) for c in v_list[vi]), v_deg[vi], len(v_nbrs.get(vi, ()))) for vi in face)\n"
            "            nf = len(corners)\n"
            "            polys.append(min(corners[i:] + corners[:i] for i in range(nf)))\n"
            "        sections.append((sec_names[sid], len(v_deg), sorted(edge_cnt.values()), sorted(polys)))\n"
            "    sections.sort()\n"
            "    uv_pts = [v_list[i] for i in used_verts] if used_verts else v_list\n"
            "    xs = [c[0] for c in uv_pts]; ys = [c[1] for c in uv_pts]; zs = [c[2] for c in uv_pts]\n"
            "    bbox = [round(min(xs),4), round(max(xs),4), round(min(ys),4), round(max(ys),4), round(min(zs),4), round(max(zs),4)] if xs else []\n"
            "    valid = (len(v_list) > 0 and f > 0 and invalid_coords == 0 and invalid_faces == 0)\n"
            "    parsed.append((valid, len(used_verts), sections, loose_lines, loose_points))\n"
            "    print(p, json.dumps({'valid': valid, 'invalid_coords': invalid_coords, 'invalid_faces': invalid_faces, 'loose_lines': loose_lines, 'loose_points': loose_points, 'objects': sorted(objs), 'v': len(v_list), 'used_v': len(used_verts), 'vt': vt_cnt, 'vn': vn_cnt, 'f': f, 'tris': tris, 'bbox': bbox}, sort_keys=True))\n"
            "if len(parsed) == 2:\n"
            "    (va, uva, sa, la_cnt, pa_cnt), (vb, uvb, sb, lb_cnt, pb_cnt) = parsed\n"
            "    def _polys_close(la, lb):\n"
            "        if len(la) != len(lb): return False\n"
            "        for x, y in zip(la, lb):\n"
            "            if len(x) != len(y): return False\n"
            "            for (ca, da, nba), (cb, db, nbb) in zip(x, y):\n"
            "                if da != db or nba != nbb: return False\n"
            "                if any(abs(u - w) > 2e-3 for u, w in zip(ca, cb)): return False\n"
            "        return True\n"
            "    geom_ok = va and vb and uva == uvb and la_cnt == lb_cnt and pa_cnt == pb_cnt and len(sa) == len(sb) and all(na == nb and ua == ub and ea == eb and _polys_close(pa, pb) for (na, ua, ea, pa), (nb, ub, eb, pb) in zip(sa, sb))\n"
            "    print('OBJ_GEOMETRY_MATCH:', geom_ok)\n"
        )
    subprocess.run(["chown", "-R", "10002:10002", td], check=True)
    cmd = ["setpriv", "--reuid=10002", "--regid=10002", "--clear-groups", "env", "-i",
           "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", "python3", "-I", helper_py, *args]
elif tool == "blend":
    shutil.copyfile("/tests/verifier/blend_inspect.py", os.path.join(td, "blend_inspect.py"))
    helper_py = os.path.join(td, "_blend_check.py")
    with open(helper_py, "w", encoding="utf-8") as hf:
        hf.write(
            "import json, math, os, re, subprocess, sys\n"
            "def close(a, b):\n"
            "    if isinstance(a, bool) or isinstance(b, bool): return type(a) is type(b) and a == b\n"
            "    if isinstance(a, (int, float)) and isinstance(b, (int, float)): return abs(a - b) <= max(1e-4, 1e-4 * max(abs(a), abs(b)))\n"
            "    if type(a) is not type(b): return False\n"
            "    if isinstance(a, list): return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))\n"
            "    if isinstance(a, dict): return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)\n"
            "    return a == b\n"
            "digests = []\n"
            "summaries = []\n"
            "for i, p in enumerate(sys.argv[1:]):\n"
            "    head = open(p, 'rb').read(8)\n"
            "    enc = 'plain' if head.startswith(b'BLENDER') else ('zstd' if head.startswith(b'\\x28\\xb5\\x2f\\xfd') else ('gzip' if head.startswith(b'\\x1f\\x8b') else 'unknown'))\n"
            "    out_j = f'digest_{i}.json'\n"
            "    r = subprocess.run(['/opt/gold/blender', '-b', '--factory-startup', '-noaudio', '-Y', '--threads', '1', '--python-exit-code', '1', '--python', 'blend_inspect.py', '--', p, out_j], capture_output=True, text=True, timeout=90, env={'PATH': '/usr/bin:/bin', 'HOME': os.getcwd(), 'TMPDIR': os.getcwd(), 'LC_ALL': 'C.UTF-8', 'OMP_NUM_THREADS': '1'})\n"
            "    if r.returncode != 0 or not os.path.isfile(out_j):\n"
            "        digests.append(None)\n"
            "        summaries.append((p, {'encoding': enc, 'open_ok': False, 'rc': r.returncode}))\n"
            "    else:\n"
            "        d = json.load(open(out_j, encoding='utf-8'))\n"
            "        digests.append(d)\n"
            "        brief = {}\n"
            "        for oname, oinfo in sorted(d.get('objects', {}).items()):\n"
            "            if oinfo.get('type') == 'MESH':\n"
            "                m = oinfo.get('mesh', {})\n"
            "                brief[oname] = {'loc': oinfo.get('location'), 'world_loc': oinfo.get('world_location'), 'v': m.get('verts'), 'p': m.get('polys'), 'signed_vol': m.get('signed_vol'), 'bbox': m.get('bbox')}\n"
            "            elif oinfo.get('type') == 'CAMERA':\n"
            "                brief[oname] = {'camera': oinfo.get('camera')}\n"
            "            elif oinfo.get('type') == 'LIGHT':\n"
            "                brief[oname] = {'light': oinfo.get('light')}\n"
            "        cams = {sn: sc.get('active_camera') for sn, sc in sorted(d.get('scenes', {}).items())}\n"
            "        summaries.append((p, {'encoding': enc, 'open_ok': True, 'active_cameras': cams, 'objects': brief}))\n"
            "for p, s in summaries:\n"
            "    print('SUMMARY', p, json.dumps(s, sort_keys=True))\n"
            "if len(digests) == 2:\n"
            "    digest_ok = digests[0] is not None and digests[1] is not None and close(digests[0], digests[1])\n"
            "    render_ok = True\n"
            "    render_rmse = None\n"
            "    if digest_ok:\n"
            "        ren_env = {'PATH': '/usr/bin:/bin', 'HOME': os.getcwd(), 'TMPDIR': os.getcwd(), 'LC_ALL': 'C.UTF-8', 'OMP_NUM_THREADS': '1'}\n"
            "        ren_files = []\n"
            "        for idx_r, p_r in enumerate(sys.argv[1:]):\n"
            "            out_png = os.path.abspath(f'reopen_render_{idx_r}.png')\n"
            "            rr = subprocess.run(['/opt/gold/blender', '-b', '--factory-startup', '-noaudio', '-Y', '--threads', '1', p_r, '--python-exit-code', '1', '--python-expr', f\"import bpy; sc=bpy.context.scene; sc.render.resolution_percentage=min(100, sc.render.resolution_percentage); sc.render.image_settings.file_format='PNG'; sc.render.filepath={out_png!r}; bpy.ops.render.render(write_still=True)\"], capture_output=True, text=True, timeout=60, env=ren_env)\n"
            "            if rr.returncode != 0 or not os.path.isfile(out_png):\n"
            "                render_ok = False; break\n"
            "            ren_files.append(out_png)\n"
            "        if render_ok and len(ren_files) == 2:\n"
            "            for bg in ('black', 'white'):\n"
            "                subprocess.run(['convert', ren_files[0], '+repage', '-background', bg, '-alpha', 'remove', '-alpha', 'off', f'PNG24:rr0_{bg}.png'], check=False)\n"
            "                subprocess.run(['convert', ren_files[1], '+repage', '-background', bg, '-alpha', 'remove', '-alpha', 'off', f'PNG24:rr1_{bg}.png'], check=False)\n"
            "                rc = subprocess.run(['compare', '-metric', 'RMSE', f'rr0_{bg}.png', f'rr1_{bg}.png', 'null:'], capture_output=True, text=True)\n"
            "                m = re.search(r'\\(([0-9eE.+-]+)\\)', rc.stderr or rc.stdout)\n"
            "                v = float(m.group(1)) if m else None\n"
            "                if v is None or not math.isfinite(v):\n"
            "                    render_ok = False; break\n"
            "                render_rmse = v if render_rmse is None else max(render_rmse, v)\n"
            "            if render_ok and (render_rmse is None or render_rmse > 0.03):\n"
            "                render_ok = False\n"
            "    print('REOPEN_RENDER_RMSE:', round(render_rmse, 6) if render_rmse is not None else None)\n"
            "    print('SCENE_DIGEST_MATCH:', digest_ok and render_ok)\n"
        )
    subprocess.run(["chown", "-R", "10002:10002", td], check=True)
    cmd = ["setpriv", "--reuid=10002", "--regid=10002", "--clear-groups", "env", "-i",
           "PATH=/usr/bin:/bin", "HOME=" + td, "TMPDIR=" + td, "LC_ALL=C.UTF-8",
           "python3", "-I", helper_py, *args]
elif tool == "render":
    helper_py = os.path.join(td, "_render_check.py")
    with open(helper_py, "w", encoding="utf-8") as hf:
        hf.write(
            "import json, math, re, struct, subprocess, sys, zlib\n"
            "if len(sys.argv) != 3: sys.exit('usage: inspect render SUB_PNG REF_PNG')\n"
            "a, b = sys.argv[1], sys.argv[2]\n"
            "def valid_png(p):\n"
            "    try:\n"
            "        raw = open(p, 'rb').read()\n"
            "    except OSError:\n"
            "        return False\n"
            "    if len(raw) < 33 or raw[:8] != b'\\x89PNG\\r\\n\\x1a\\n': return False\n"
            "    pos = 8; idx = 0; saw_iend = False; saw_plte = False; plte_entries = 0; saw_trns = False; saw_idat = False; idat_done = False\n"
            "    ihdr = None; idat_parts = []\n"
            "    while pos < len(raw):\n"
            "        if pos + 12 > len(raw): return False\n"
            "        clen = struct.unpack_from('>I', raw, pos)[0]\n"
            "        ctype = raw[pos + 4 : pos + 8]\n"
            "        if not all((65 <= c <= 90 or 97 <= c <= 122) for c in ctype): return False\n"
            "        end = pos + 8 + clen\n"
            "        if end + 4 > len(raw): return False\n"
            "        cdata = raw[pos + 8 : end]\n"
            "        crc = struct.unpack_from('>I', raw, end)[0]\n"
            "        if (zlib.crc32(ctype + cdata) & 0xffffffff) != crc: return False\n"
            "        is_crit = (65 <= ctype[0] <= 90)\n"
            "        if idx == 0:\n"
            "            if ctype != b'IHDR' or clen != 13: return False\n"
            "            w, h, bd, ct, comp, flt, inter = struct.unpack('>IIBBBBB', cdata)\n"
            "            allowed_bd = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}\n"
            "            if w == 0 or h == 0 or ct not in allowed_bd or bd not in allowed_bd[ct] or comp != 0 or flt != 0 or inter not in (0, 1):\n"
            "                return False\n"
            "            ihdr = (w, h, bd, ct, inter)\n"
            "        elif ctype == b'IHDR':\n"
            "            return False\n"
            "        elif ctype == b'PLTE':\n"
            "            if saw_plte or saw_trns or saw_idat or clen == 0 or clen > 768 or (clen % 3) != 0 or ihdr[3] in (0, 4): return False\n"
            "            saw_plte = True; plte_entries = clen // 3\n"
            "        elif ctype == b'tRNS':\n"
            "            if saw_trns or saw_idat or ihdr[3] in (4, 6): return False\n"
            "            if ihdr[3] == 0 and clen != 2: return False\n"
            "            if ihdr[3] == 2 and clen != 6: return False\n"
            "            if ihdr[3] == 3 and (not saw_plte or clen == 0 or clen > plte_entries): return False\n"
            "            saw_trns = True\n"
            "        elif ctype == b'IDAT':\n"
            "            if idat_done: return False\n"
            "            saw_idat = True; idat_parts.append(cdata)\n"
            "        elif ctype == b'IEND':\n"
            "            if clen != 0 or not saw_idat or (ihdr[3] == 3 and not saw_plte) or end + 4 != len(raw): return False\n"
            "            saw_iend = True; pos = end + 4; break\n"
            "        else:\n"
            "            if is_crit: return False\n"
            "            if saw_idat: idat_done = True\n"
            "        pos = end + 4; idx += 1\n"
            "    if not (saw_iend and pos == len(raw) and ihdr is not None): return False\n"
            "    w, h, bd, ct, inter = ihdr\n"
            "    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]\n"
            "    bpp_bits = ch * bd\n"
            "    if inter == 0:\n"
            "        row_bytes = (w * bpp_bits + 7) // 8\n"
            "        exp_len = h * (1 + row_bytes)\n"
            "        passes = [(h, row_bytes)]\n"
            "    else:\n"
            "        exp_len = 0; passes = []\n"
            "        for x0, y0, dx, dy in ((0,0,8,8),(4,0,8,8),(0,4,4,8),(2,0,4,4),(0,2,2,4),(1,0,2,2),(0,1,1,2)):\n"
            "            pw = (w - x0 + dx - 1) // dx if w > x0 else 0\n"
            "            ph = (h - y0 + dy - 1) // dy if h > y0 else 0\n"
            "            if pw > 0 and ph > 0:\n"
            "                rb = (pw * bpp_bits + 7) // 8\n"
            "                exp_len += ph * (1 + rb); passes.append((ph, rb))\n"
            "    try:\n"
            "        dobj = zlib.decompressobj()\n"
            "        dec = dobj.decompress(b''.join(idat_parts), exp_len + 1)\n"
            "        dec += dobj.flush()\n"
            "    except zlib.error:\n"
            "        return False\n"
            "    if not dobj.eof or dobj.unused_data or len(dec) != exp_len: return False\n"
            "    off = 0\n"
            "    for ph, rb in passes:\n"
            "        for _ in range(ph):\n"
            "            if dec[off] > 4: return False\n"
            "            off += 1 + rb\n"
            "    return True\n"
            "sub_png_ok, ref_png_ok = valid_png(a), valid_png(b)\n"
            "def ident(p):\n"
            "    r = subprocess.run(['identify', '-format', '%m %w %h\\n', p], capture_output=True, text=True)\n"
            "    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]\n"
            "    return lines[0] if (r.returncode == 0 and len(lines) == 1) else ''\n"
            "def rmse(p1, p2):\n"
            "    r = subprocess.run(['compare', '-metric', 'RMSE', p1, p2, 'null:'], capture_output=True, text=True)\n"
            "    m = re.search(r'\\(([0-9eE.+-]+)\\)', (r.stderr or r.stdout))\n"
            "    if not m: return None\n"
            "    v = float(m.group(1))\n"
            "    return v if math.isfinite(v) else None\n"
            "ia, ib = ident(a), ident(b)\n"
            "full_vals, crop_vals = [], []\n"
            "for bg in ('black', 'white'):\n"
            "    r1 = subprocess.run(['convert', a, '+repage', '-background', bg, '-alpha', 'remove', '-alpha', 'off', '-colorspace', 'sRGB', f'PNG24:na_{bg}.png'])\n"
            "    r2 = subprocess.run(['convert', b, '+repage', '-background', bg, '-alpha', 'remove', '-alpha', 'off', '-colorspace', 'sRGB', f'PNG24:nb_{bg}.png'])\n"
            "    if r1.returncode != 0 or r2.returncode != 0: full_vals.append(None); crop_vals.append(None); continue\n"
            "    full_vals.append(rmse(f'na_{bg}.png', f'nb_{bg}.png'))\n"
            "    subprocess.run(['convert', f'na_{bg}.png', '+repage', '-crop', '160x120+80+60', '+repage', f'PNG24:ca_{bg}.png'], check=False)\n"
            "    subprocess.run(['convert', f'nb_{bg}.png', '+repage', '-crop', '160x120+80+60', '+repage', f'PNG24:cb_{bg}.png'], check=False)\n"
            "    crop_vals.append(rmse(f'ca_{bg}.png', f'cb_{bg}.png'))\n"
            "full = max(full_vals) if all(v is not None for v in full_vals) else None\n"
            "crop = max(crop_vals) if all(v is not None for v in crop_vals) else None\n"
            "fg_rmse = fg_chroma = ref_chroma = sub_chroma = None\n"
            "sub_opaque = ref_opaque = None\n"
            "if ia == ib and ia.startswith('PNG 320 240'):\n"
            "    ra_op = subprocess.run(['convert', a, '+repage', '-depth', '8', 'RGBA:oa.rgba'])\n"
            "    rb_op = subprocess.run(['convert', b, '+repage', '-depth', '8', 'RGBA:ob.rgba'])\n"
            "    if ra_op.returncode == 0 and rb_op.returncode == 0:\n"
            "        oa = open('oa.rgba', 'rb').read(); ob = open('ob.rgba', 'rb').read()\n"
            "        if len(oa) == 320 * 240 * 4 and len(ob) == 320 * 240 * 4:\n"
            "            sub_opaque = (min(oa[3::4]) == 255)\n"
            "            ref_opaque = (min(ob[3::4]) == 255)\n"
            "    ra = subprocess.run(['convert', 'na_black.png', '-depth', '8', 'RGB:na.rgb'])\n"
            "    rb = subprocess.run(['convert', 'nb_black.png', '-depth', '8', 'RGB:nb.rgb'])\n"
            "    if ra.returncode == 0 and rb.returncode == 0:\n"
            "        ba = open('na.rgb', 'rb').read(); bb = open('nb.rgb', 'rb').read()\n"
            "        if len(ba) == 320 * 240 * 3 and len(bb) == 320 * 240 * 3:\n"
            "            corners = [0, 319 * 3, (239 * 320) * 3, (239 * 320 + 319) * 3]\n"
            "            bg_r = sum(bb[c] for c in corners) / 4.0\n"
            "            bg_g = sum(bb[c + 1] for c in corners) / 4.0\n"
            "            bg_b = sum(bb[c + 2] for c in corners) / 4.0\n"
            "            fg_idx = [i for i in range(0, len(bb), 3) if max(abs(bb[i] - bg_r), abs(bb[i + 1] - bg_g), abs(bb[i + 2] - bg_b)) > 12.0]\n"
            "            if not fg_idx: fg_idx = list(range(0, len(bb), 3))\n"
            "            s_rgb = s_chr = s_ref_c = s_sub_c = 0.0\n"
            "            for i in fg_idx:\n"
            "                ar, ag, ab_ = ba[i] / 255.0, ba[i + 1] / 255.0, ba[i + 2] / 255.0\n"
            "                br, bg_, bb_ = bb[i] / 255.0, bb[i + 1] / 255.0, bb[i + 2] / 255.0\n"
            "                s_rgb += (ar - br) ** 2 + (ag - bg_) ** 2 + (ab_ - bb_) ** 2\n"
            "                s_chr += ((ar - ag) - (br - bg_)) ** 2 + ((ag - ab_) - (bg_ - bb_)) ** 2 + ((ab_ - ar) - (bb_ - br)) ** 2\n"
            "                s_ref_c += (br - bg_) ** 2 + (bg_ - bb_) ** 2 + (bb_ - br) ** 2\n"
            "                s_sub_c += (ar - ag) ** 2 + (ag - ab_) ** 2 + (ab_ - ar) ** 2\n"
            "            denom = 3.0 * len(fg_idx)\n"
            "            fg_rmse = math.sqrt(s_rgb / denom)\n"
            "            fg_chroma = math.sqrt(s_chr / denom)\n"
            "            ref_chroma = math.sqrt(s_ref_c / denom)\n"
            "            sub_chroma = math.sqrt(s_sub_c / denom)\n"
            "chroma_ok = (fg_chroma is not None and fg_chroma <= 0.035 and not (ref_chroma is not None and ref_chroma >= 0.012 and sub_chroma is not None and sub_chroma < 0.004))\n"
            "opaque_ok = (sub_opaque is True) if ref_opaque is True else (sub_opaque is not None)\n"
            "ok = (\n"
            "    sub_png_ok and ref_png_ok and ia == ib and ia.startswith('PNG 320 240')\n"
            "    and opaque_ok and chroma_ok\n"
            "    and full is not None and crop is not None and fg_rmse is not None\n"
            "    and full <= 0.025 and crop <= 0.045 and fg_rmse <= 0.06\n"
            ")\n"
            "print(json.dumps({'sub': ia, 'ref': ib, 'png_valid': sub_png_ok, 'opaque': sub_opaque, 'full_rmse': round(full, 6) if full is not None else None, 'crop_rmse': round(crop, 6) if crop is not None else None, 'fg_rmse': round(fg_rmse, 6) if fg_rmse is not None else None, 'fg_chroma_rmse': round(fg_chroma, 6) if fg_chroma is not None else None, 'ok': ok}, sort_keys=True))\n"
        )
    subprocess.run(["chown", "-R", "10002:10002", td], check=True)
    cmd = ["setpriv", "--reuid=10002", "--regid=10002", "--clear-groups", "env", "-i",
           "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", "python3", "-I", helper_py, *args]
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
watchdog=""
cleanup_stage() {
  if [ -n "$watchdog" ]; then
    kill -KILL "$watchdog" 2>/dev/null || true
    wait "$watchdog" 2>/dev/null || true
  fi
  pkill -KILL -u 10001 2>/dev/null || true
  pkill -KILL -f '^/opt/gold/blender( |$)' 2>/dev/null || true
  pkill -KILL -f '^Xephyr :2( |$)' 2>/dev/null || true
  pkill -KILL -f '^Xvfb :1( |$)' 2>/dev/null || true
}
trap cleanup_stage EXIT INT TERM

(
  while sleep 2; do
    xr=$(DISPLAY=:1 xrestop -b -m 1 2>/dev/null)
    for pid in $(printf '%s\n' "$xr" | sed -n 's/.*( PID: *\([0-9]*\) ).*/\1/p'); do
      if [ "$(stat -c %u /proc/$pid 2>/dev/null)" = 10001 ]; then
        echo "$(date -u +%T) pid $pid $(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | cut -c1-200)" >> "$UX/display_violation.log"
      fi
    done
  done
) </dev/null >/dev/null 2>&1 &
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
  --timeout-s 7800 --infra-retries 5 --rate-limit-backoff-s 180 --transient-backoff-s 30 \
  --trace-name swem2.blender-rebuild.test_accuracy.jugde.cua_rubric 2>&1 | tee "$UX/cua_verify.log"
rc=${PIPESTATUS[0]}
kill $watchdog 2>/dev/null
pkill -KILL -u 10001 2>/dev/null; pkill -KILL -f '^Xephyr :2( |$)' 2>/dev/null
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
