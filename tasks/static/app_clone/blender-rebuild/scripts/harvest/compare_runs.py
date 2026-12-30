#!/usr/bin/env python3
"""Compare two Blender harvest runs (Run A vs Run B) to measure determinism per case and family."""
from __future__ import annotations

import hashlib
import json
import re
import struct
import subprocess
import sys
from collections import defaultdict
from pathlib import Path


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def blend_headers(p: Path) -> list[tuple[bytes, int, int, int]] | None:
    data = p.read_bytes()
    if data[:4] == b"\x28\xb5\x2f\xfd":
        proc = subprocess.run(["zstd", "-dc"], input=data, capture_output=True, check=False)
        if proc.returncode == 0:
            data = proc.stdout
    if data[:7] != b"BLENDER":
        return None
    ptr_sz = 8 if data[7:8] == b"-" else 4
    endian = "<" if data[8:9] == b"v" else ">"
    fmt = f"{endian}4sI{'Q' if ptr_sz == 8 else 'I'}II"
    hsz = struct.calcsize(fmt)
    pos = 12
    out = []
    while pos + hsz <= len(data):
        code, sz, _old, sdna, cnt = struct.unpack(fmt, data[pos : pos + hsz])
        out.append((code, sz, sdna, cnt))
        pos += hsz + sz
        if code == b"ENDB":
            break
    return out


def compare_file(pa: Path, pb: Path) -> str:
    if not pa.exists() or not pb.exists():
        return "missing"
    if sha256(pa) == sha256(pb):
        return "same:bytes"
    ext = pa.suffix.lower()
    if ext in {".png", ".tga", ".bmp", ".tif", ".tiff", ".webp", ".jpg", ".jpeg", ".jp2", ".dpx", ".cin"}:
        proc = subprocess.run(
            ["compare", "-metric", "AE", str(pa), str(pb), "null:"],
            check=False,
            capture_output=True,
            text=True,
        )
        ae = (proc.stderr or proc.stdout).strip().splitlines()[0] if (proc.stderr or proc.stdout) else "err"
        if ae == "0":
            return "same:pixels(AE=0)"
        return f"diff:pixels(AE={ae})"
    if ext == ".blend":
        ha, hb = blend_headers(pa), blend_headers(pb)
        if ha is not None and ha == hb:
            return f"same:blend_headers({len(ha)})"
        return f"diff:blend(size={pa.stat().st_size}/{pb.stat().st_size})"
    if ext in {".fbx", ".mp4", ".mkv", ".webm", ".exr", ".hdr"}:
        if pa.stat().st_size == pb.stat().st_size and pa.stat().st_size > 0:
            return f"same:size({pa.stat().st_size})"
        return f"diff:size({pa.stat().st_size}/{pb.stat().st_size})"
    if ext == ".obj":
        # Ignore -0.000000 vs 0.000000 signed-zero formatting diffs
        ta = re.sub(r"-0\.(0+)(?=\s|$)", r"0.\1", pa.read_text(encoding="utf-8", errors="replace"))
        tb = re.sub(r"-0\.(0+)(?=\s|$)", r"0.\1", pb.read_text(encoding="utf-8", errors="replace"))
        if ta == tb:
            return "same:obj_norm"
    return f"diff:bytes({pa.stat().st_size}/{pb.stat().st_size})"


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(f"usage: {sys.argv[0]} <runA> <runB> [--json out.json]")
    run_a, run_b = Path(sys.argv[1]), Path(sys.argv[2])
    json_out = Path(sys.argv[4]) if len(sys.argv) >= 5 and sys.argv[3] == "--json" else None

    cases = sorted(p.name for p in run_a.iterdir() if p.is_dir())
    fam_stats: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    details = {}

    for cid in cases:
        fam = cid.split("__", 1)[0]
        da, db = run_a / cid, run_b / cid
        rca = int((da / "rc").read_text().strip()) if (da / "rc").exists() else -1
        rcb = int((db / "rc").read_text().strip()) if (db / "rc").exists() else -1
        ta = float((da / "time").read_text().strip()) if (da / "time").exists() else 0.0

        fa = {p.relative_to(da / "files").as_posix() for p in (da / "files").rglob("*") if p.is_file()} if (da / "files").exists() else set()
        fb = {p.relative_to(db / "files").as_posix() for p in (db / "files").rglob("*") if p.is_file()} if (db / "files").exists() else set()

        file_res = {}
        for rel in sorted(fa | fb):
            file_res[rel] = compare_file(da / "files" / rel, db / "files" / rel)

        bad_files = {k: v for k, v in file_res.items() if not v.startswith("same:")}
        if rca != rcb:
            status = "rc_diff"
        elif bad_files:
            status = "file_diff"
        else:
            status = "stable"

        fam_stats[fam]["total"] += 1
        fam_stats[fam][status] += 1
        if rca == 0:
            fam_stats[fam]["rc0"] += 1

        details[cid] = {
            "status": status,
            "rc": [rca, rcb],
            "time_a": ta,
            "files": file_res,
            "bad": bad_files,
        }

    print(f"Compared {len(cases)} cases (Run A vs Run B):")
    print(f"{'FAMILY':18s} {'TOTAL':>5s} {'RC=0':>5s} {'STABLE':>6s} {'RC_DIFF':>7s} {'FILE_DIFF':>9s}")
    tot = defaultdict(int)
    for fam in sorted(fam_stats):
        st = fam_stats[fam]
        for k, v in st.items():
            tot[k] += v
        print(f"{fam:18s} {st['total']:5d} {st['rc0']:5d} {st['stable']:6d} {st['rc_diff']:7d} {st['file_diff']:9d}")
    print("-" * 56)
    print(f"{'ALL':18s} {tot['total']:5d} {tot['rc0']:5d} {tot['stable']:6d} {tot['rc_diff']:7d} {tot['file_diff']:9d}")

    bad_cases = [c for c, e in details.items() if e["status"] != "stable"]
    if bad_cases:
        print(f"\nNon-stable cases ({len(bad_cases)}):")
        for c in bad_cases[:40]:
            e = details[c]
            print(f"  {c}: status={e['status']} rc={e['rc']} bad={e['bad']}")

    nonzero = [c for c, e in details.items() if e["rc"][0] != 0 and not c.startswith(("cli__bad_", "cli__missing_", "mutate__"))]
    if nonzero:
        print(f"\nUnexpected non-zero exit cases ({len(nonzero)}):")
        for c in nonzero[:40]:
            print(f"  {c}: rc={details[c]['rc']} time={details[c]['time_a']}s")

    if json_out:
        json_out.write_text(json.dumps({"summary": dict(tot), "cases": details}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
