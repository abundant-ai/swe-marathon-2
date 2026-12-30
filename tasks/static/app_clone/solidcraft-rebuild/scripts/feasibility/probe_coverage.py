#!/usr/bin/env python3
"""Measure real black-box LLVM source-based coverage of solidcraft-cli across all CAD domains.

Intended to run inside a 32 GiB RAM container (e.g. Oddish harvest job) against an instrumented
solidcraft-cli binary compiled with `-C instrument-coverage`.
"""
import concurrent.futures
import glob
import json
import os
import subprocess
import time
from pathlib import Path

CLI = os.environ.get("SOLIDCRAFT_CLI", "/target/ci/solidcraft-cli")
SRC = os.environ.get("SOLIDCRAFT_SRC", "/src")
PROF_DIR = os.environ.get("PROF_DIR", "/tmp/profraw")
OUT_DIR = os.environ.get("OUT_DIR", "/out")
MAX_WORKERS = int(os.environ.get("COV_WORKERS", "8"))


def find_llvm_tool(name: str) -> str:
    for root, _, files in os.walk("/usr/local/rustup"):
        if name in files:
            return os.path.join(root, name)
    raise FileNotFoundError(name)


def run_cli(args, stdin_data=None, env_extra=None, timeout=60, tag="misc"):
    env = os.environ.copy()
    env["HOME"] = "/tmp/cov-home"
    env["LLVM_PROFILE_FILE"] = os.path.join(PROF_DIR, f"{tag}-%p-%m.profraw")
    if env_extra:
        env.update(env_extra)
    try:
        p = subprocess.run([CLI, *args], input=stdin_data, capture_output=True, env=env, timeout=timeout, check=False)
        return p.returncode, len(p.stdout), p.stderr.decode(errors="replace")[:160]
    except subprocess.TimeoutExpired:
        return -1, 0, "TIMEOUT"


def main():
    os.makedirs(PROF_DIR, exist_ok=True)
    os.makedirs("/tmp/cov-home", exist_ok=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    t_start = time.monotonic()

    stats = {}

    t0 = time.monotonic()
    misc_cmds = [
        ["--version"],
        ["--help"],
        ["commands"],
        ["commands", "--schemas"],
        ["commands", "--id", "sketch.create"],
        ["commands", "sheet"],
        ["skill"],
        ["skill", "solidcraft-modeling"],
        ["gpu", "--policy", "auto"],
        ["gpu", "--policy", "cpu"],
        ["licences"],
        ["crashes", "list", "--json"],
        ["icon", "--out", "/tmp/cov_icon.png", "--size", "64"],
        ["icon", "--out", "/tmp/cov_icon.ico"],
    ]
    ok = sum(1 for c in misc_cmds if run_cli(c, tag="cli")[0] == 0)
    stats["1_cli_utils"] = (ok, len(misc_cmds), round(time.monotonic() - t0, 2))
    print(f"[1] CLI utils: {ok}/{len(misc_cmds)} ({stats['1_cli_utils'][2]}s)", flush=True)

    t0 = time.monotonic()
    oracle_dirs = sorted(d for d in glob.glob(f"{SRC}/tests/oracle/*") if os.path.isdir(d))
    rc, _, _ = run_cli(["oracle", *oracle_dirs, "--json"], timeout=300, tag="oracle")
    stats["2_oracle_91"] = (len(oracle_dirs) if rc == 0 else -rc, len(oracle_dirs), round(time.monotonic() - t0, 2))
    print(f"[2] Oracle ({len(oracle_dirs)} dirs): rc={rc} ({stats['2_oracle_91'][2]}s)", flush=True)

    t0 = time.monotonic()
    kc_dirs = sorted(os.path.dirname(p) for p in glob.glob(f"{SRC}/tests/kernel-cases/**/expected.json", recursive=True))
    chunks = [kc_dirs[i : i + 40] for i in range(0, len(kc_dirs), 40)]

    def run_kc_chunk(idx_chunk):
        idx, chunk = idx_chunk
        rc_c, _, _ = run_cli(["kernel-cases", *chunk, "--json"], timeout=300, tag=f"kc{idx}")
        return rc_c

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        kc_rcs = list(ex.map(run_kc_chunk, enumerate(chunks)))
    stats["3_kernel_cases"] = (len(kc_dirs), len(chunks), round(time.monotonic() - t0, 2))
    print(f"[3] Kernel-cases ({len(kc_dirs)} cases in {len(chunks)} chunks): zero-rc chunks={sum(1 for r in kc_rcs if r == 0)}/{len(chunks)} ({stats['3_kernel_cases'][2]}s)", flush=True)

    t0 = time.monotonic()
    step_files = sorted(
        glob.glob(f"{SRC}/tests/step-conformance/*.step")
        + glob.glob(f"{SRC}/tests/step-regressions/*.step")
        + glob.glob(f"{SRC}/examples/regressions/*.step")
    )

    def run_step(idx_f):
        idx, fp = idx_f
        rc_s, _, _ = run_cli(["eval", fp], timeout=45, tag=f"step{idx % 8}")
        return rc_s == 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        step_ok = sum(ex.map(run_step, enumerate(step_files)))
    stats["4_step_corpus"] = (step_ok, len(step_files), round(time.monotonic() - t0, 2))
    print(f"[4] STEP corpus: {step_ok}/{len(step_files)} ({stats['4_step_corpus'][2]}s)", flush=True)

    t0 = time.monotonic()
    ex_files = sorted(
        glob.glob(f"{SRC}/examples/*.json")
        + glob.glob(f"{SRC}/examples/acceptance/*.json")
        + glob.glob(f"{SRC}/examples/regressions/*.json")
        + glob.glob(f"{SRC}/examples/clean-up/*.json")
        + glob.glob(f"{SRC}/examples/studio/*.json")
        + glob.glob(f"{SRC}/tests/loft/*.json")
    )

    def run_ex(idx_f):
        idx, fp = idx_f
        rc_e, _, _ = run_cli(["run", fp, "--quiet", "--allow-errors"], timeout=60, tag=f"ex{idx % 8}")
        return rc_e == 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        ex_ok = sum(ex.map(run_ex, enumerate(ex_files)))
    stats["5_examples"] = (ex_ok, len(ex_files), round(time.monotonic() - t0, 2))
    print(f"[5] Examples: {ex_ok}/{len(ex_files)} ({stats['5_examples'][2]}s)", flush=True)

    t0 = time.monotonic()
    fmt_cmds = [
        [
            "run", f"{SRC}/examples/bracket.json", "--save", "/tmp/cov_b.sc",
            "--out", "/tmp/cov_b.step", "--out", "/tmp/cov_b.iges", "--out", "/tmp/cov_b.stl",
            "--out", "/tmp/cov_b.obj", "--out", "/tmp/cov_b.3mf", "--out", "/tmp/cov_b.glb",
            "--out", "/tmp/cov_b.usda", "--out", "/tmp/cov_b.usdz", "--out", "/tmp/cov_b.urdf",
            "--results", "--timings", "--param-check", "strict",
        ],
        ["run", "/tmp/cov_b.sc", "--out", "/tmp/cov_b_fine.stl", "--quality", "fine", "--flat-faces", "compact"],
        ["run", "/tmp/cov_b.sc", "--out", "/tmp/cov_b_dist.usdz", "--purpose", "distribution"],
        ["eval", "/tmp/cov_b.sc", "--json-out", "/tmp/cov_eval.json"],
        ["check", "/tmp/cov_b.sc", "--json-out", "/tmp/cov_check.json"],
        ["script", "/tmp/cov_b.sc", "--out", "/tmp/cov_roundtrip.json"],
        ["textconv", "/tmp/cov_b.sc"],
        ["export-snapshot", "/tmp/cov_b.sc", "--out", "/tmp/cov_snap.json"],
        ["thumbnail", "/tmp/cov_b.sc", "--out", "/tmp/cov_thumb.png"],
        ["snapshot", "/tmp/cov_b.sc", "--out", "/tmp/cov_shot_cpu.png", "--section", "z=5"],
        ["render", f"{SRC}/examples/render-studio.json", "--out", "/tmp/cov_render_studio.png", "--width", "240", "--height", "180"],
        ["render", f"{SRC}/examples/render-opaque-studio.json", "--out", "/tmp/cov_render_opaque.png", "--width", "240", "--height", "180"],
        ["render", f"{SRC}/examples/render-path-studio.json", "--out", "/tmp/cov_render_path.png", "--width", "160", "--height", "120"],
        *[["eval", scf] for scf in sorted(glob.glob(f"{SRC}/tests/action_matrix/designs/*.sc"))],
    ]
    fmt_ok = sum(1 for c in fmt_cmds if run_cli(c, env_extra={"SOLIDCRAFT_GPU": "cpu"}, timeout=90, tag="fmt")[0] == 0)

    drawing_script = json.dumps([
        {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 20}},
        {"command": "drawing.create", "params": {}},
        {"command": "drawing.view.base", "params": {"sheet": "Sheet 1", "view": "top", "scale": "1:1", "position_mm": [100, 140]}},
        {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "/tmp/cov_dwg.pdf", "format": "pdf"}},
        {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "/tmp/cov_dwg.svg", "format": "svg"}},
        {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "/tmp/cov_dwg.dxf", "format": "dxf"}},
        {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": "/tmp/cov_dwg.png", "format": "png"}},
    ]).encode()
    rc_dwg, _, err_dwg = run_cli(["run", "-", "--results"], stdin_data=drawing_script, env_extra={"SOLIDCRAFT_GPU": "cpu"}, tag="dwg")
    print(f"    drawing export script rc={rc_dwg} {err_dwg[:80]}", flush=True)
    stats["6_formats_render_dwg"] = (fmt_ok, len(fmt_cmds), round(time.monotonic() - t0, 2))
    print(f"[6] Formats/Render/Drawing: {fmt_ok}/{len(fmt_cmds)} ({stats['6_formats_render_dwg'][2]}s)", flush=True)

    t0 = time.monotonic()
    mcp_msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "cov", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "find_commands", "arguments": {"query": "extrude"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "skill_reference", "arguments": {"skill": "solidcraft-modeling"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "call_command", "arguments": {"command": "solid.box", "params": {"length": 50, "width": 30, "height": 15}}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "run_script", "arguments": {"source": "const b = measure({}); b"}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "inspect_design", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "measure", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "body_topology", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "screenshot", "arguments": {}}},
    ]
    mcp_in = ("\n".join(json.dumps(m) for m in mcp_msgs) + "\n").encode()
    rc_mcp, n_mcp, _ = run_cli(["mcp", "--headless"], stdin_data=mcp_in, env_extra={"SOLIDCRAFT_GPU": "cpu"}, tag="mcp")
    stats["7_mcp"] = (rc_mcp, n_mcp, round(time.monotonic() - t0, 2))
    print(f"[7] MCP headless: rc={rc_mcp} bytes={n_mcp} ({stats['7_mcp'][2]}s)", flush=True)

    t0 = time.monotonic()
    plugin_dirs = sorted(d for d in glob.glob(f"{SRC}/docs/plugin-examples/*") if os.path.isdir(d))
    plug_ok = sum(1 for d in plugin_dirs if run_cli(["plugin", "check", d, "--json"], tag="plug")[0] == 0)
    for nc in (["run", "/nonexistent.json"], ["run", "-", "--param-check", "strict"], ["eval", "/etc/hosts"], ["--bogus-flag"]):
        run_cli(nc, stdin_data=b"not valid json", tag="neg")
    stats["8_plugins_neg"] = (plug_ok, len(plugin_dirs), round(time.monotonic() - t0, 2))
    print(f"[8] Plugins ({plug_ok}/{len(plugin_dirs)}) + negative checks ({stats['8_plugins_neg'][2]}s)", flush=True)

    print("\n=== MERGING LLVM COVERAGE PROFILES ===", flush=True)
    llvm_profdata = find_llvm_tool("llvm-profdata")
    llvm_cov = find_llvm_tool("llvm-cov")
    profraws = glob.glob(os.path.join(PROF_DIR, "*.profraw"))
    print(f"profraw files: {len(profraws)}", flush=True)
    profdata = os.path.join(PROF_DIR, "merged.profdata")
    subprocess.run([llvm_profdata, "merge", "-sparse", "-o", profdata, *profraws], check=True)

    cmd = [
        llvm_cov, "export", "--summary-only",
        f"--instr-profile={profdata}",
        "--ignore-filename-regex=(^/cargo|^/rustc|/vendor/|/tests/|/benches/|/goldens/)",
        CLI,
    ]
    cov_json = json.loads(subprocess.check_output(cmd))
    Path(os.path.join(OUT_DIR, "coverage_summary.json")).write_text(json.dumps(cov_json), encoding="utf-8")

    data = cov_json["data"][0]
    totals = data["totals"]
    print("\n=== OVERALL FIRST-PARTY CLI COVERAGE (solidcraft-cli, excl. vendor/tests) ===")
    for metric in ("lines", "functions", "regions"):
        m = totals[metric]
        print(f"  {metric:10s}: {m['covered']:9,d} / {m['count']:9,d} ({m['percent']:6.2f}%)")

    by_crate = {}
    for fe in data["files"]:
        fn = fe["filename"]
        if not fn.startswith("/src/"):
            continue
        rel = fn[len("/src/"):].split("/")
        if rel[0] == "crates" and len(rel) >= 2:
            crate = f"crates/{rel[1]}"
        elif rel[0] == "solidcore" and len(rel) >= 3 and rel[1] == "crates":
            crate = f"solidcore/{rel[2]}"
        elif rel[0] == "apps" and len(rel) >= 2:
            crate = f"apps/{rel[1]}"
        else:
            crate = rel[0]
        rec = by_crate.setdefault(crate, [0, 0, 0, 0])
        ls = fe["summary"]["lines"]
        fs = fe["summary"]["functions"]
        rec[0] += ls["covered"]
        rec[1] += ls["count"]
        rec[2] += fs["covered"]
        rec[3] += fs["count"]

    print("\n=== PER-CRATE COVERAGE (sorted by total executable lines, top 35) ===")
    print(f"{'Crate':36s} {'Lines Cov/Tot':>20s} {'Line%':>7s} {'Func%':>7s}")
    tot_lc = sum(v[0] for v in by_crate.values())
    tot_lt = sum(v[1] for v in by_crate.values())
    tot_fc = sum(v[2] for v in by_crate.values())
    tot_ft = sum(v[3] for v in by_crate.values())
    for crate, (lc, lt, fc, ft) in sorted(by_crate.items(), key=lambda kv: -kv[1][1])[:35]:
        lp = 100.0 * lc / lt if lt else 0.0
        fp = 100.0 * fc / ft if ft else 0.0
        print(f"{crate:36s} {lc:9,d} / {lt:<8,d} {lp:6.1f}% {fp:6.1f}%")
    print("-" * 74)
    print(f"{'TOTAL (/src crates+solidcore+apps)':36s} {tot_lc:9,d} / {tot_lt:<8,d} {100.0 * tot_lc / tot_lt:6.1f}% {100.0 * tot_fc / tot_ft:6.1f}%")
    print(f"\nTotal probe wall time: {time.monotonic() - t_start:.1f}s")


if __name__ == "__main__":
    main()
