#!/usr/bin/env python3
"""Run generated harvest cases against a SolidCraft binary directory (stock or llvm-cov).

Handles `cli`, `shell`, and `gui` (Xvfb + openbox + dbus) cases, writes outputs under
`<out_root>/<family>__<case_id>/`, and records `meta.json` with exit code and timing.
"""
import argparse
import concurrent.futures
import json
import os
import shutil
import subprocess
import time
from pathlib import Path


def expand_placeholders(s: str, case_dir: Path, work_dir: Path, assets_dir: Path) -> str:
    return (
        s.replace("{CASE_DIR}", str(case_dir))
        .replace("{WORK_DIR}", str(work_dir))
        .replace("{ASSETS_DIR}", str(assets_dir))
    )


def run_one_case(
    case_json: Path,
    out_root: Path,
    bin_dir: Path,
    timeout_s: int,
    prof_dir: Path | None,
    display: str | None,
    assets_dir: Path,
) -> dict:
    spec = json.loads(case_json.read_text(encoding="utf-8"))
    case_dir = case_json.parent
    fam = spec["family"]
    cid = spec["id"]
    full_id = f"{fam}__{cid}"
    work_dir = out_root / full_id
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    home_dir = work_dir / ".home"
    home_dir.mkdir(exist_ok=True)

    # Expand placeholders inside script.json if present
    case_script = case_dir / "script.json"
    run_case_dir = case_dir
    if case_script.exists():
        raw = case_script.read_text(encoding="utf-8")
        if "{WORK_DIR}" in raw or "{CASE_DIR}" in raw or "{ASSETS_DIR}" in raw:
            run_case_dir = work_dir / ".case"
            run_case_dir.mkdir(exist_ok=True)
            (run_case_dir / "script.json").write_text(
                expand_placeholders(raw, case_dir, work_dir, assets_dir),
                encoding="utf-8",
            )

    cli_bin = bin_dir / "solidcraft-cli"
    gui_bin = bin_dir / "solidcraft"
    if not cli_bin.exists():
        cli_bin = gui_bin

    env = os.environ.copy()
    env["HOME"] = str(home_dir)
    env["XDG_CONFIG_HOME"] = str(home_dir / ".config")
    env["XDG_DATA_HOME"] = str(home_dir / ".local" / "share")
    env["XDG_CACHE_HOME"] = str(home_dir / ".cache")
    env["CLI"] = str(cli_bin)
    env["GUI_BIN"] = str(gui_bin)
    env["WORK_DIR"] = str(work_dir)
    env["CASE_DIR"] = str(run_case_dir)
    env["ASSETS_DIR"] = str(assets_dir)
    if prof_dir is not None:
        env["LLVM_PROFILE_FILE"] = str(prof_dir / f"{full_id}-%p-%m.profraw")
    else:
        env["LLVM_PROFILE_FILE"] = "/dev/null"
    if display:
        env["DISPLAY"] = display
    env.update(spec.get("env", {}))

    kind = spec["kind"]
    t0 = time.monotonic()
    timed_out = False
    rc = -1
    stdout = b""
    stderr = b""
    try:
        if kind in ("cli", "perf"):
            args = [expand_placeholders(a, run_case_dir, work_dir, assets_dir) for a in spec["args"]]
            stdin_data = spec.get("stdin")
            stdin_bytes = stdin_data.encode("utf-8") if isinstance(stdin_data, str) else None
            p = subprocess.run(
                [str(cli_bin), *args],
                input=stdin_bytes,
                capture_output=True,
                env=env,
                timeout=timeout_s,
                check=False,
            )
            rc, stdout, stderr = p.returncode, p.stdout, p.stderr
        elif kind in ("shell", "gui"):
            script = expand_placeholders(spec["script"], run_case_dir, work_dir, assets_dir)
            p = subprocess.run(
                ["bash", "-c", script],
                capture_output=True,
                env=env,
                timeout=timeout_s,
                check=False,
            )
            rc, stdout, stderr = p.returncode, p.stdout, p.stderr
        else:
            raise ValueError(f"Unknown kind: {kind}")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = 124
        stdout = exc.stdout or b""
        stderr = (exc.stderr or b"") + b"\nTIMEOUT\n"

    dt = round(time.monotonic() - t0, 3)
    (work_dir / "stdout.txt").write_bytes(stdout)
    (work_dir / "stderr.txt").write_bytes(stderr)
    meta = {
        "id": full_id,
        "family": fam,
        "kind": kind,
        "rc": rc,
        "timed_out": timed_out,
        "wall_s": dt,
        "outputs": spec.get("outputs", []),
        "expect_rc": spec.get("expect_rc"),
        "allow_nonzero": bool(spec.get("allow_nonzero", False)),
    }
    (work_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    shutil.rmtree(home_dir, ignore_errors=True)
    return meta


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases_root", type=Path)
    ap.add_argument("out_root", type=Path)
    ap.add_argument("bin_dir", type=Path)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--prof-dir", type=Path, default=None)
    ap.add_argument("--assets-dir", type=Path, default=Path("/src/solidcraft"))
    ap.add_argument("--families", nargs="*", default=None)
    args = ap.parse_args()

    args.out_root.mkdir(parents=True, exist_ok=True)
    if args.prof_dir is not None:
        args.prof_dir.mkdir(parents=True, exist_ok=True)

    case_files = sorted(args.cases_root.glob("*/*/case.json"))
    if args.families:
        want = set(args.families)
        case_files = [p for p in case_files if p.parent.parent.name in want]

    non_gui = []
    gui_cases = []
    for p in case_files:
        spec = json.loads(p.read_text(encoding="utf-8"))
        if spec["kind"] == "gui":
            gui_cases.append(p)
        else:
            non_gui.append(p)

    t0 = time.monotonic()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = [
            ex.submit(run_one_case, cf, args.out_root, args.bin_dir, args.timeout, args.prof_dir, None, args.assets_dir)
            for cf in non_gui
        ]
        for f in concurrent.futures.as_completed(futs):
            results.append(f.result())

    # Run GUI cases sequentially under a dedicated Xvfb + openbox display
    if gui_cases:
        xvfb = subprocess.Popen(
            ["Xvfb", ":99", "-screen", "0", "1280x800x24", "-ac", "+extension", "GLX", "+render", "-noreset"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(1.0)
        ob_env = {**os.environ, "DISPLAY": ":99"}
        openbox = subprocess.Popen(["openbox"], env=ob_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        try:
            for cf in gui_cases:
                results.append(run_one_case(cf, args.out_root, args.bin_dir, args.timeout, args.prof_dir, ":99", args.assets_dir))
        finally:
            openbox.terminate()
            xvfb.terminate()
            openbox.wait(timeout=5)
            xvfb.wait(timeout=5)

    results.sort(key=lambda r: r["id"])
    ok_zero = sum(1 for r in results if r["rc"] == 0)
    unexpected = [
        r for r in results
        if not r["allow_nonzero"] and r["expect_rc"] is not None and r["rc"] != r["expect_rc"]
    ]
    print(f"Ran {len(results)} cases in {time.monotonic() - t0:.1f}s (rc==0: {ok_zero}, unexpected_rc: {len(unexpected)})")
    for r in unexpected[:20]:
        err_p = args.out_root / r["id"] / "stderr.txt"
        err_tail = err_p.read_text(errors="replace").strip().splitlines()[-1:] if err_p.exists() else []
        print(f"  FAIL {r['id']}: rc={r['rc']} (want {r['expect_rc']}) {err_tail}")


if __name__ == "__main__":
    main()
