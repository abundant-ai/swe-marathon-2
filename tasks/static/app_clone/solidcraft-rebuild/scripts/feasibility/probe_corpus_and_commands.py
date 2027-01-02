#!/usr/bin/env python3
"""Comprehensive black-box corpus, determinism, and command-surface coverage probe.

Runs inside solidcraft-probe:v0.77.0 (--network none) against prebuilt solidcraft-cli v0.77.0.
"""
import collections
import concurrent.futures
import glob
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

CLI = "/opt/cli/solidcraft-cli"
SRC = "/src"
WORKERS = 8


def run_cli(args, stdin_data=None, env_extra=None, timeout=60):
    env = os.environ.copy()
    env["HOME"] = "/tmp/probe-home"
    os.makedirs("/tmp/probe-home", exist_ok=True)
    if env_extra:
        env.update(env_extra)
    t0 = time.monotonic()
    try:
        p = subprocess.run([CLI, *args], input=stdin_data, capture_output=True, env=env, timeout=timeout, check=False)
        return p.returncode, p.stdout, p.stderr, time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return -1, b"", b"TIMEOUT", time.monotonic() - t0


def main():
    t_all = time.monotonic()

    oracle_dirs = sorted(d for d in glob.glob(f"{SRC}/tests/oracle/*") if os.path.isdir(d))
    rc_a, out_a, _err_a, dt_a = run_cli(["oracle", *oracle_dirs, "--json"], timeout=300)
    rc_b, out_b, _err_b, dt_b = run_cli(["oracle", *oracle_dirs, "--json"], timeout=300)
    oracle_res = json.loads(out_a) if out_a.strip().startswith(b"[") else []
    oracle_pass = sum(1 for r in oracle_res if r.get("ok") or all(c.get("ok") for c in r.get("checks", [])))
    print(f"=== [1] tests/oracle ({len(oracle_dirs)} dirs) ===", flush=True)
    print(f"  rc=[{rc_a},{rc_b}] pass={oracle_pass}/{len(oracle_res)} t=[{dt_a:.2f}s,{dt_b:.2f}s] byte_identical_json={out_a == out_b}", flush=True)

    print("\n=== [2] tests/kernel-cases (all 19 areas) ===", flush=True)
    areas = sorted(d for d in glob.glob(f"{SRC}/tests/kernel-cases/*") if os.path.isdir(d))
    kc_total = kc_pass = kc_fail = 0
    t0 = time.monotonic()

    def run_area(area_dir):
        name = os.path.basename(area_dir)
        case_dirs = sorted(os.path.dirname(p) for p in glob.glob(f"{area_dir}/**/expected.json", recursive=True))
        if not case_dirs:
            return name, 0, 0, 0, 0.0
        _rc, out, _err, dt = run_cli(["kernel-cases", *case_dirs, "--json"], timeout=300)
        passed = failed = 0
        try:
            items = json.loads(out)
            for it in items:
                if it.get("status") == "pass":
                    passed += 1
                else:
                    failed += 1
        except json.JSONDecodeError:
            failed = len(case_dirs)
        return name, len(case_dirs), passed, failed, dt

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        area_results = list(ex.map(run_area, areas))
    for name, tot, p, f, dt in area_results:
        if tot == 0:
            continue
        kc_total += tot
        kc_pass += p
        kc_fail += f
        print(f"  {name:20s}: {p:4d}/{tot:<4d} pass ({f:3d} fail)  {dt:5.2f}s", flush=True)
    print(f"  TOTAL kernel-cases  : {kc_pass:4d}/{kc_total:<4d} pass ({kc_fail} fail)  wall={time.monotonic()-t0:.2f}s", flush=True)

    unit_files = sorted(glob.glob(f"{SRC}/tests/units/**/*.json", recursive=True))
    t0 = time.monotonic()

    def run_unit(fp):
        rc, _, _, _ = run_cli(["run", fp, "--quiet"], timeout=30)
        if rc != 0:
            rc, _, _, _ = run_cli(["recipe", fp], timeout=30)
        return rc == 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        u_ok = sum(ex.map(run_unit, unit_files))
    print(f"\n=== [3] tests/units: {u_ok}/{len(unit_files)} pass ({time.monotonic()-t0:.2f}s) ===", flush=True)

    step_groups = {
        "step-conformance": sorted(glob.glob(f"{SRC}/tests/step-conformance/*.step")),
        "step-regressions": sorted(glob.glob(f"{SRC}/tests/step-regressions/*.step")),
        "synthetic-step": sorted(glob.glob(f"{SRC}/tests/synthetic-step/*.step")),
        "example-steps": sorted(glob.glob(f"{SRC}/examples/regressions/*.step")),
    }
    print("\n=== [4] STEP corpus ===", flush=True)
    for gname, files in step_groups.items():
        t0 = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
            oks = list(ex.map(lambda f: run_cli(["eval", f], timeout=45)[0] == 0, files))
        print(f"  {gname:20s}: {sum(oks):3d}/{len(files):<3d} pass ({time.monotonic()-t0:.2f}s)", flush=True)

    ex_groups = {
        "top-level": sorted(glob.glob(f"{SRC}/examples/*.json")),
        "acceptance": sorted(glob.glob(f"{SRC}/examples/acceptance/*.json")),
        "regressions": sorted(glob.glob(f"{SRC}/examples/regressions/*.json")),
        "clean-up": sorted(glob.glob(f"{SRC}/examples/clean-up/*.json")),
        "studio": sorted(glob.glob(f"{SRC}/examples/studio/*.json")),
        "perf": sorted(glob.glob(f"{SRC}/examples/perf/*.json")),
        "loft": sorted(glob.glob(f"{SRC}/tests/loft/*.json")),
    }
    print("\n=== [5] Examples JSON corpus ===", flush=True)
    for gname, files in ex_groups.items():
        t0 = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
            oks = list(ex.map(lambda f: run_cli(["run", f, "--quiet"], timeout=60)[0] == 0, files))
        print(f"  {gname:20s}: {sum(oks):3d}/{len(files):<3d} pass ({time.monotonic()-t0:.2f}s)", flush=True)

    print("\n=== [6] 2D Drawings A/B determinism ===", flush=True)
    _, cmd_out, _, _ = run_cli(["commands"])
    cmds = json.loads(cmd_out)
    cmd_ids = {c["id"] for c in cmds}

    for fmt in ("pdf", "svg", "dxf", "png"):
        hashes, sizes, rcs = [], [], []
        for run_id in ("A", "B"):
            out_dir = Path(f"/tmp/det_{run_id}")
            out_dir.mkdir(parents=True, exist_ok=True)
            outp = out_dir / f"sheet.{fmt}"
            if outp.exists():
                outp.unlink()
            script = json.dumps([
                {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 20}},
                {"command": "drawing.create", "params": {}},
                {"command": "drawing.view.base", "params": {"sheet": "Sheet 1", "view": "top", "scale": "1:1", "position_mm": [100, 140]}},
                {"command": "drawing.export", "params": {"sheet": "Sheet 1", "path": str(outp), "format": fmt}},
            ]).encode()
            rc, _o, _e, _dt = run_cli(["run", "-"], stdin_data=script, env_extra={"SOLIDCRAFT_GPU": "cpu"})
            rcs.append(rc)
            if rc == 0 and outp.exists():
                b = outp.read_bytes()
                sizes.append(len(b))
                hashes.append(hashlib.sha256(b).hexdigest()[:16])
            else:
                sizes.append(-1)
                hashes.append("ERR")
        same = len(hashes) == 2 and hashes[0] == hashes[1] and hashes[0] != "ERR"
        print(f"  drawing.{fmt:3s}  : rc={rcs} sizes={sizes} same_bytes={same} sha={hashes}", flush=True)

    print("\n=== [7] COMMAND-REGISTRY COVERAGE BY UPSTREAM CORPORA ===", flush=True)
    used_cmds = collections.Counter()
    json_files = (
        glob.glob(f"{SRC}/tests/oracle/**/*.json", recursive=True)
        + glob.glob(f"{SRC}/tests/kernel-cases/**/*.json", recursive=True)
        + glob.glob(f"{SRC}/tests/units/**/*.json", recursive=True)
        + glob.glob(f"{SRC}/examples/**/*.json", recursive=True)
        + glob.glob(f"{SRC}/tests/loft/*.json")
    )
    cmd_pat = re.compile(r'"command"\s*:\s*"([a-z0-9_.]+)"')
    for jf in json_files:
        try:
            txt = Path(jf).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in cmd_pat.findall(txt):
            if m in cmd_ids:
                used_cmds[m] += 1

    by_pref_tot = collections.Counter(c["id"].split(".")[0] for c in cmds)
    by_pref_cov = collections.Counter(c.split(".")[0] for c in used_cmds)
    print(f"  Total registered commands: {len(cmd_ids)}")
    print(f"  Commands already hit in upstream JSON corpora: {len(used_cmds)} ({100.0 * len(used_cmds) / len(cmd_ids):.1f}%)")
    print("  Top namespaces (covered / total):")
    for pref, tot in by_pref_tot.most_common(25):
        cov = by_pref_cov.get(pref, 0)
        print(f"    {pref:20s}: {cov:3d} / {tot:<3d} ({100.0 * cov / tot:5.1f}%)")

    summary = {
        "total_commands": len(cmd_ids),
        "upstream_json_commands_covered": len(used_cmds),
        "oracle_total": len(oracle_dirs),
        "oracle_pass": oracle_pass,
        "oracle_deterministic": out_a == out_b,
        "kernel_cases_total": kc_total,
        "kernel_cases_pass": kc_pass,
        "kernel_cases_fail": kc_fail,
        "units_pass": u_ok,
        "units_total": len(unit_files),
        "wall_s": round(time.monotonic() - t_all, 2),
    }
    Path("/out/corpus_probe_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nDone in {time.monotonic() - t_all:.1f}s", flush=True)


if __name__ == "__main__":
    main()
