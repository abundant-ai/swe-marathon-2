#!/usr/bin/env python3
"""Feasibility Probe A: CLI commands, export formats, A/B determinism, CPU render, and MCP."""
import collections
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

CLI = "/opt/cli/solidcraft-cli"


def run(args, stdin_data=None, env_extra=None, timeout=180):
    env = os.environ.copy()
    env["HOME"] = "/tmp/sc-home"
    os.makedirs("/tmp/sc-home", exist_ok=True)
    if env_extra:
        env.update(env_extra)
    t0 = time.monotonic()
    p = subprocess.run([CLI, *args], input=stdin_data, capture_output=True, env=env, timeout=timeout, check=False)
    return p.returncode, p.stdout, p.stderr, time.monotonic() - t0


def main():
    rc, out, err, dt = run(["commands"])
    if rc != 0:
        raise RuntimeError(err.decode(errors="replace"))
    cmds = json.loads(out)
    prefixes = collections.Counter(c["id"].split(".")[0] for c in cmds)
    print(f"=== COMMAND REGISTRY: {len(cmds)} commands ({dt:.2f}s) ===", flush=True)
    for k, v in prefixes.most_common():
        print(f"  {k:24s}: {v}")

    rc_s, out_s, _err_s, dt_s = run(["commands", "--schemas"])
    print(f"commands --schemas: rc={rc_s}, bytes={len(out_s):,}, {dt_s:.2f}s", flush=True)

    _rc_h, out_h, _, _ = run(["--help"])
    subcmds = [line.strip() for line in out_h.decode().splitlines() if line.strip().startswith("solidcraft-cli ")]
    print(f"\n=== CLI SUBCOMMANDS ({len(subcmds)}) ===", flush=True)
    for s in subcmds:
        print(" ", s[:120])

    print("\n=== FORMAT EXPORTS & A/B DETERMINISM (examples/bracket.json) ===", flush=True)
    exts = ["sc", "step", "iges", "stl", "obj", "3mf", "glb", "gltf", "usda", "usdz", "urdf", "svg", "dxf", "pdf", "png"]
    for ext in exts:
        hashes, sizes, rcs, times = [], [], [], []
        last_err = ""
        for run_id in ("A", "B"):
            out_dir = Path(f"/tmp/probe_{run_id}")
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"bracket.{ext}"
            if out_path.exists():
                out_path.unlink()
            if ext == "sc":
                rc, _o, e, dt = run(["run", "/examples/bracket.json", "--save", str(out_path)])
            elif ext == "png":
                rc, _o, e, dt = run(
                    ["snapshot", "/examples/bracket.json", "--out", str(out_path)],
                    env_extra={"SOLIDCRAFT_GPU": "cpu"},
                )
            else:
                rc, _o, e, dt = run(["run", "/examples/bracket.json", "--out", str(out_path)])
            rcs.append(rc)
            times.append(dt)
            if rc == 0 and out_path.exists():
                data = out_path.read_bytes()
                sizes.append(len(data))
                hashes.append(hashlib.sha256(data).hexdigest()[:16])
                if run_id == "A" and ext == "png":
                    Path("/out/bracket_snapshot_A.png").write_bytes(data)
            else:
                sizes.append(-1)
                hashes.append("ERR")
                last_err = e.decode(errors="replace").strip().splitlines()[-1] if e else ""
        same = len(hashes) == 2 and hashes[0] == hashes[1] and hashes[0] != "ERR"
        print(f"  .{ext:5s}: rc={rcs} sizes={sizes} same_bytes={same} sha={hashes} t={times[0]:.2f}s {last_err[:90]}", flush=True)

    print("\n=== EVAL & ROUND-TRIP ===", flush=True)
    for target in ("/tmp/probe_A/bracket.sc", "/tmp/probe_A/bracket.step", "/tmp/probe_A/bracket.stl"):
        p_target = Path(target)
        if p_target.exists():
            rc, o, _e, dt = run(["eval", target])
            print(f"  eval {p_target.name}: rc={rc} t={dt:.2f}s out={o.decode(errors='replace').strip()[:180]}", flush=True)

    print("\n=== CPU RENDER DETERMINISM (examples/render-studio.json) ===", flush=True)
    r_hashes, r_sizes, r_times = [], [], []
    for run_id in ("A", "B"):
        out_path = Path(f"/out/render_{run_id}.png")
        rc, _o, e, dt = run(
            ["render", "/examples/render-studio.json", "--out", str(out_path), "--width", "240", "--height", "180"],
            env_extra={"SOLIDCRAFT_GPU": "cpu"},
        )
        r_times.append(dt)
        if rc == 0 and out_path.exists():
            d = out_path.read_bytes()
            r_sizes.append(len(d))
            r_hashes.append(hashlib.sha256(d).hexdigest()[:16])
        else:
            r_sizes.append(-1)
            r_hashes.append("ERR")
            print("  render err:", rc, e.decode(errors="replace")[:300], flush=True)
    same_r = len(r_hashes) == 2 and r_hashes[0] == r_hashes[1] and r_hashes[0] != "ERR"
    print(f"  render: sizes={r_sizes} same_bytes={same_r} sha={r_hashes} t={[round(x, 2) for x in r_times]}", flush=True)

    print("\n=== MCP HEADLESS PROBE ===", flush=True)
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "probe", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "call_command", "arguments": {"command": "sketch.create", "params": {"plane": "XY"}}}},
    ]
    inp = ("\n".join(json.dumps(m) for m in msgs) + "\n").encode()
    rc, out, _err, dt = run(["mcp", "--headless"], stdin_data=inp)
    lines = [line for line in out.decode(errors="replace").splitlines() if line.strip()]
    print(f"  mcp rc={rc}, responses={len(lines)}, t={dt:.2f}s", flush=True)
    for line in lines:
        obj = json.loads(line)
        if obj.get("id") == 2:
            tools = [t["name"] for t in obj.get("result", {}).get("tools", [])]
            print(f"  tools ({len(tools)}): {tools}", flush=True)
        else:
            print(f"  id={obj.get('id')}: {json.dumps(obj)[:260]}", flush=True)


if __name__ == "__main__":
    main()
