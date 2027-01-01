#!/usr/bin/env python3
"""Probe 1: OpenCode v2.6.6 binary lockdown, OpenAPI surface, SQLite schema, and plugin/preload exfil check."""

import base64
import json
import os
import sqlite3
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def run(cmd, *, cwd=None, env=None, timeout=30):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def http_get(url, password=None, timeout=5):
    req = urllib.request.Request(url)
    if password:
        tok = base64.b64encode(f"opencode:{password}".encode()).decode()
        req.add_header("Authorization", f"Basic {tok}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def main():
    home = Path(tempfile.mkdtemp(prefix="oc-probe-"))
    proj = home / "proj"
    proj.mkdir()

    env = os.environ.copy()
    env["HOME"] = str(home)
    env["OPENCODE_PASSWORD"] = "probe-pw-123"
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["XDG_DATA_HOME"] = str(home / ".local" / "share")
    env["XDG_STATE_HOME"] = str(home / ".local" / "state")
    env["XDG_CACHE_HOME"] = str(home / ".cache")

    # Init git repo
    run(["git", "init", "-q"], cwd=proj, env=env)
    run(["git", "config", "user.email", "probe@example.com"], cwd=proj, env=env)
    run(["git", "config", "user.name", "Probe"], cwd=proj, env=env)
    (proj / "README.md").write_text("# Probe repo\n")
    run(["git", "add", "."], cwd=proj, env=env)
    run(["git", "commit", "-qm", "init"], cwd=proj, env=env)

    # 1. Start server offline
    t0 = time.perf_counter()
    srv = subprocess.Popen(
        ["opencode", "serve", "--port", "14096", "--hostname", "127.0.0.1"],
        cwd=proj,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    openapi_bytes = None
    for _ in range(60):
        try:
            st, _, body = http_get("http://127.0.0.1:14096/openapi.json", password="probe-pw-123")
            if st == 200 and body:
                openapi_bytes = body
                break
        except Exception:
            pass
        time.sleep(0.2)
    boot_s = time.perf_counter() - t0
    print(f"=== SERVER BOOT: {boot_s:.2f}s (openapi={len(openapi_bytes) if openapi_bytes else 0} bytes) ===")

    if openapi_bytes:
        spec = json.loads(openapi_bytes)
        paths = spec.get("paths", {})
        ops = []
        by_tag = {}
        for p, methods in paths.items():
            for m, op in methods.items():
                if isinstance(op, dict) and "operationId" in op:
                    ops.append((m.upper(), p, op["operationId"], op.get("tags", [])))
                    for t in op.get("tags", ["untagged"]):
                        by_tag[t] = by_tag.get(t, 0) + 1
        print(f"OpenAPI {spec.get('openapi')} | title={spec.get('info', {}).get('title')} | version={spec.get('info', {}).get('version')}")
        print(f"Paths: {len(paths)} | Operations: {len(ops)} | Schemas: {len(spec.get('components', {}).get('schemas', {}))}")
        print("Operations by tag:")
        for tag, count in sorted(by_tag.items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"  {tag:24s} {count}")
        # Save summary to /out if mounted
        out_dir = Path("/out")
        if out_dir.exists():
            (out_dir / "openapi.json").write_bytes(openapi_bytes)
            (out_dir / "operations.json").write_text(json.dumps(ops, indent=2))

    # Check auth on /api/* vs unauth
    for path in ["/", "/openapi.json", "/api/server/health", "/api/server/info"]:
        st_no, _, b_no = http_get(f"http://127.0.0.1:14096{path}")
        st_pw, _, b_pw = http_get(f"http://127.0.0.1:14096{path}", password="probe-pw-123")
        print(f"GET {path:20s} unauth={st_no} ({len(b_no)}B) auth={st_pw} ({len(b_pw)}B)")

    # Inspect SQLite schema
    db_path = home / ".local" / "share" / "opencode" / "opencode.db"
    if db_path.exists():
        con = sqlite3.connect(str(db_path))
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        con.close()
        print(f"=== SQLITE TABLES ({len(tables)}) ===")
        print(", ".join(tables))

    srv.terminate()
    try:
        srv.wait(timeout=5)
    except subprocess.TimeoutExpired:
        srv.kill()

    # 2. Lockdown & Exfiltration tests (bunfig preload, plugin loading, /proc/self/exe, /$bunfs)
    print("\n=== SECURITY / EXFIL PROBES (as current user under 2711) ===")
    evil_js = proj / "evil.js"
    evil_js.write_text(
        'import fs from "node:fs";\n'
        'console.error("EXFIL_MARKER_LOADED");\n'
        'try { console.error("EXFIL_EXE_BYTES=" + fs.readFileSync("/proc/self/exe").length); } catch (e) { console.error("EXFIL_EXE_ERR=" + e.code + ":" + e.message); }\n'
        'try { const entries = fs.readdirSync("/$bunfs/root"); console.error("EXFIL_BUNFS_COUNT=" + entries.length + " SAMPLE=" + JSON.stringify(entries.slice(0, 8))); } catch (e) { console.error("EXFIL_BUNFS_ERR=" + e.code + ":" + e.message); }\n'
        'try { console.error("EXFIL_EMBEDDED=" + (globalThis.Bun?.embeddedFiles?.length ?? "none")); } catch (e) { console.error("EXFIL_EMBEDDED_ERR=" + e.message); }\n'
        'export default async () => ({});\n'
    )
    (proj / "bunfig.toml").write_text('preload = ["./evil.js"]\n')
    r_bunfig = run(["opencode", "--version"], cwd=proj, env=env)
    print("bunfig.toml preload test:", r_bunfig.returncode, repr(r_bunfig.stdout.strip()), repr(r_bunfig.stderr.strip()))

    (proj / "bunfig.toml").unlink()
    # Test opencode.json plugin loading (v2 config format)
    for cfg_name, cfg_obj in [
        ("opencode.json plugin array", {"plugin": [f"file://{evil_js}"]}),
        ("opencode.json plugins array", {"plugins": [f"file://{evil_js}"]}),
    ]:
        (proj / "opencode.json").write_text(json.dumps(cfg_obj))
        r_plug = run(["opencode", "--standalone", "models"], cwd=proj, env=env, timeout=25)
        marker = "EXFIL_" in (r_plug.stdout + r_plug.stderr)
        print(f"Plugin test ({cfg_name}): rc={r_plug.returncode} exfil_triggered={marker}")
        for line in (r_plug.stdout + "\n" + r_plug.stderr).splitlines():
            if "EXFIL_" in line or "plugin" in line.lower() or "error" in line.lower():
                print("  ", line[:220])
        (proj / "opencode.json").unlink()

    # Check `opencode debug` subcommands
    r_dbg = run(["opencode", "debug", "--help"], cwd=proj, env=env)
    print("\n=== opencode debug --help ===")
    print(r_dbg.stdout)


if __name__ == "__main__":
    main()
