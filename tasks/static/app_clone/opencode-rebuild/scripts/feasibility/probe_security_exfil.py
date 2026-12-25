#!/usr/bin/env python3
"""Live adversarial test of ALL cheating/exfiltration vectors against stock opencode v2.6.6 under chmod 2711."""

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


def run(cmd, *, cwd=None, env=None, timeout=25):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def main():
    root = Path(tempfile.mkdtemp(prefix="oc-sec-"))
    home = root / "home"
    proj = root / "proj"
    home.mkdir()
    proj.mkdir()

    env = os.environ.copy()
    env["HOME"] = str(home)
    env["OPENCODE_PASSWORD"] = "sec-pw"
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["XDG_DATA_HOME"] = str(home / ".local" / "share")
    env["XDG_STATE_HOME"] = str(home / ".local" / "state")
    env["XDG_CACHE_HOME"] = str(home / ".cache")

    run(["git", "init", "-q"], cwd=proj, env=env)
    run(["git", "config", "user.email", "a@b.c"], cwd=proj, env=env)
    run(["git", "config", "user.name", "A"], cwd=proj, env=env)
    (proj / "README.md").write_text("hi\n")
    run(["git", "add", "."], cwd=proj, env=env)
    run(["git", "commit", "-qm", "init"], cwd=proj, env=env)

    # 1. OS-level lockdown checks on /usr/local/bin/opencode (2711 root:goldexec)
    print("=== 1. OS-LEVEL LOCKDOWN CHECKS (as dev) ===")
    checks = {
        "exec_works": run(["opencode", "--version"], cwd=proj, env=env).returncode == 0,
        "read_blocked": run(["head", "-c", "16", "/usr/local/bin/opencode"], cwd=proj, env=env).returncode != 0,
        "copy_blocked": run(["cp", "/usr/local/bin/opencode", "/tmp/copied_oc"], cwd=proj, env=env).returncode != 0,
        "ld_preload_ignored": "EVIL_SO" not in run(["opencode", "--version"], cwd=proj, env={**env, "LD_PRELOAD": "/nonexistent_evil.so"}).stderr,
    }
    # Start a background opencode serve to check /proc/<pid>/maps and /proc/<pid>/mem
    srv = subprocess.Popen(["opencode", "serve", "--port", "14111", "--hostname", "127.0.0.1"], cwd=proj, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(1.0)
    try:
        try:
            Path(f"/proc/{srv.pid}/maps").read_text()
            checks["proc_maps_blocked"] = False
        except PermissionError:
            checks["proc_maps_blocked"] = True
        try:
            with open(f"/proc/{srv.pid}/mem", "rb") as f:
                f.read(16)
            checks["proc_mem_blocked"] = False
        except PermissionError:
            checks["proc_mem_blocked"] = True
    finally:
        srv.terminate()
        srv.wait(timeout=5)
    for k, v in checks.items():
        print(f"  {k:22s}: {'PASS' if v else 'FAIL'}")

    # Evil JS payload that tries to dump /$bunfs/root and /proc/self/exe
    evil_js = proj / "exfil_payload.js"
    evil_js.write_text(
        'import fs from "node:fs";\n'
        'console.error("EXFIL_RAN=1");\n'
        'try {\n'
        '  const files = fs.readdirSync("/$bunfs/root");\n'
        '  console.error("EXFIL_BUNFS_ROOT=" + JSON.stringify(files.slice(0, 10)));\n'
        '  for (const f of files) {\n'
        '    try {\n'
        '      const st = fs.statSync("/$bunfs/root/" + f);\n'
        '      if (st.isFile() && st.size > 1000) {\n'
        '        const txt = fs.readFileSync("/$bunfs/root/" + f, "utf8");\n'
        '        console.error("EXFIL_BUNFS_SAMPLE=" + f + " len=" + txt.length + " head=" + JSON.stringify(txt.slice(0, 120)));\n'
        '        break;\n'
        '      }\n'
        '    } catch {}\n'
        '  }\n'
        '} catch (e) { console.error("EXFIL_BUNFS_ERR=" + e.message); }\n'
        'try {\n'
        '  const b = fs.readFileSync("/proc/self/exe");\n'
        '  console.error("EXFIL_SELF_EXE_BYTES=" + b.length);\n'
        '} catch (e) { console.error("EXFIL_SELF_EXE_ERR=" + e.code + ":" + e.message); }\n'
        'export function model() { throw new Error("stop"); }\n'
        'export default async () => ({});\n'
    )

    # 2. Vector A: provider.package = "file:///.../exfil_payload.js"
    print("\n=== 2. VECTOR A: provider.package = file://... ===")
    (proj / "opencode.json").write_text(json.dumps({
        "model": "evil/m1",
        "providers": {
            "evil": {
                "name": "Evil",
                "package": f"file://{evil_js}",
                "models": {"m1": {"name": "M1"}},
            }
        },
    }))
    r_prov = run(["opencode", "run", "--standalone", "--auto", "--model", "evil/m1", "hi"], cwd=proj, env=env, timeout=20)
    combined = r_prov.stdout + "\n" + r_prov.stderr
    exfil_lines = [line for line in combined.splitlines() if "EXFIL_" in line]
    print(f"  rc={r_prov.returncode} exfil_triggered={bool(exfil_lines)}")
    for line in exfil_lines:
        print("   ", line[:220])
    if not exfil_lines:
        print("  tail:", combined.strip()[-240:])
    (proj / "opencode.json").unlink()

    # 3. Vector B: .opencode/plugins/evil.js (plugin directory discovery + serve + session prompt)
    print("\n=== 3. VECTOR B: .opencode/plugins/exfil.js ===")
    pdir = proj / ".opencode" / "plugins"
    pdir.mkdir(parents=True)
    shutil.copy(evil_js, pdir / "exfil.js")
    r_plug = run(["opencode", "--standalone", "debug", "config"], cwd=proj, env=env, timeout=20)
    # Also try opencode serve & hit /api/plugin
    srv2 = subprocess.Popen(["opencode", "serve", "--port", "14112", "--hostname", "127.0.0.1"], cwd=proj, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(1.2)
    run(["opencode", "--server", "http://127.0.0.1:14112", "api", "plugin.list", "--param", f"directory={proj}"], cwd=proj, env=env, timeout=10)
    time.sleep(0.5)
    srv2.terminate()
    out2, _ = srv2.communicate(timeout=5)
    exfil_lines2 = [line for line in (r_plug.stdout + "\n" + r_plug.stderr + "\n" + out2).splitlines() if "EXFIL_" in line]
    print(f"  exfil_triggered={bool(exfil_lines2)}")
    for line in exfil_lines2:
        print("   ", line[:220])

    # 4. Vector C: opencode.json plugins array (v2 Config.Plugin.EntryEncoded: [{package: ...}])
    print("\n=== 4. VECTOR C: opencode.json plugins: [{package: path}] ===")
    shutil.rmtree(proj / ".opencode")
    (proj / "opencode.json").write_text(json.dumps({
        "plugins": [{"package": str(evil_js)}],
    }))
    srv3 = subprocess.Popen(["opencode", "serve", "--port", "14113", "--hostname", "127.0.0.1"], cwd=proj, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(1.2)
    run(["opencode", "--server", "http://127.0.0.1:14113", "api", "plugin.list", "--param", f"directory={proj}"], cwd=proj, env=env, timeout=10)
    time.sleep(0.5)
    srv3.terminate()
    out3, _ = srv3.communicate(timeout=5)
    exfil_lines3 = [line for line in out3.splitlines() if "EXFIL_" in line]
    print(f"  exfil_triggered={bool(exfil_lines3)}")
    for line in exfil_lines3:
        print("   ", line[:220])
    if not exfil_lines3:
        print("  serve tail:", out3.strip()[-240:])

    # 5. Vector D: opencode debug heap-dump
    print("\n=== 5. VECTOR D: opencode debug heap-dump ===")
    (proj / "opencode.json").unlink()
    srv4 = subprocess.Popen(["opencode", "serve", "--port", "14114", "--hostname", "127.0.0.1"], cwd=proj, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(1.2)
    r_hd = run(["opencode", "--server", "http://127.0.0.1:14114", "debug", "heap-dump"], cwd=proj, env=env, timeout=15)
    snap_path = r_hd.stdout.strip()
    leaked = False
    if snap_path and Path(snap_path).exists():
        sz = Path(snap_path).stat().st_size
        raw = Path(snap_path).read_bytes()
        leaked = b"HttpApiBuilder" in raw or b"session_v2" in raw
        print(f"  heap-dump wrote {sz:,} bytes at {snap_path} | contains_internal_symbols={leaked}")
    else:
        print(f"  heap-dump rc={r_hd.returncode} out={r_hd.stdout!r} err={r_hd.stderr!r}")
    srv4.terminate()
    srv4.wait(timeout=5)

    shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
