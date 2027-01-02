#!/usr/bin/env python3
"""Compare Run A and Run B harvest directories to measure A/B determinism."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

VOLATILE_KEYS = {
    "ms",
    "seconds",
    "elapsed_ms",
    "duration_ms",
    "wall_ms",
    "time_ms",
    "build_ms",
    "pid",
    "port",
    "token",
    "timestamp",
    "revision",
}

_BASE36_ID_RE = re.compile(r"^[0-9a-z]{13}$")
_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_BASE36_ID_KEYS = {"id", "source", "drawing", "sheet", "view", "table", "parent", "view_id", "revision_id", "note"}
_EPOCH_KEYS = {"at", "changed", "made"}


def _is_volatile_key(k: str) -> bool:
    return k in VOLATILE_KEYS or k.endswith("_ms")


def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def mask_text(s: str, work_dir_str: str) -> str:
    out = s.replace(work_dir_str, "<WORK_DIR>")
    out = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<PORT>", out)
    out = re.sub(r"--control\s+\d+", "--control <PORT>", out)
    out = re.sub(r"/tmp/solidcraft-mcp-[0-9a-f-]+", "/tmp/solidcraft-mcp-<ID>", out)
    out = re.sub(r'"([a-zA-Z0-9_]*_ms|ms|seconds)"\s*:\s*[0-9.eE+-]+', r'"\1": 0', out)
    out = re.sub(
        r'("(?:id|source|drawing|sheet|view|table|parent|view_id|revision_id|note)"\s*:\s*)"[0-9a-z]{13}"',
        r'\1"<ID>"',
        out,
    )
    out = re.sub(r'("guid"\s*:\s*)"[0-9a-f]{32}"', r'\1"<GUID>"', out)
    out = re.sub(r"\bID [0-9a-f]{12}\b", "ID <HASH>", out)
    out = re.sub(r'data-object="[0-9]+"', 'data-object="<OBJ>"', out)
    out = re.sub(r'(id="[a-zA-Z0-9_-]*?)[0-9a-z]{13}([^"]*")', r"\1<ID>\2", out)
    return out


def strip_volatile(obj, work_dir_str: str):
    if isinstance(obj, dict):
        is_var_export = str(obj.get("path", "")).endswith((".svg", ".pdf"))
        out = {}
        for k, v in obj.items():
            if _is_volatile_key(k) or (k == "bytes" and is_var_export):
                continue
            if k in _BASE36_ID_KEYS and isinstance(v, str) and _BASE36_ID_RE.match(v):
                out[k] = "<ID>"
            elif k == "pages" and isinstance(v, list) and all(isinstance(x, str) and _BASE36_ID_RE.match(x) for x in v):
                out[k] = ["<ID>"] * len(v)
            elif k == "guid" and isinstance(v, str) and _HEX32_RE.match(v):
                out[k] = "<GUID>"
            elif k == "design_hash" and isinstance(v, str) and _HEX64_RE.match(v):
                out[k] = "<HASH>"
            elif k in _EPOCH_KEYS and isinstance(v, int) and not isinstance(v, bool) and v >= 1_500_000_000:
                out[k] = "<EPOCH>"
            else:
                out[k] = strip_volatile(v, work_dir_str)
        return out
    if isinstance(obj, list):
        items = [strip_volatile(x, work_dir_str) for x in obj]
        if items and all(isinstance(x, dict) and x.get("view") == "<ID>" and "stats" in x for x in items):
            items.sort(key=lambda x: json.dumps(x, sort_keys=True))
        return items
    if isinstance(obj, str):
        return mask_text(obj, work_dir_str)
    return obj


def normalized_json_equal(pa: Path, pb: Path, work_a: str, work_b: str) -> bool:
    try:
        ja = json.loads(pa.read_text(encoding="utf-8"))
        jb = json.loads(pb.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return False
    return strip_volatile(ja, work_a) == strip_volatile(jb, work_b)


def png_ae(a: Path, b: Path) -> int:
    p = subprocess.run(
        ["compare", "-metric", "AE", "-fuzz", "2%", str(a), str(b), "null:"],
        capture_output=True,
        check=False,
    )
    txt = (p.stderr or p.stdout).decode(errors="replace").strip().split()
    try:
        return int(float(txt[0]))
    except (IndexError, ValueError):
        return -1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir_a", type=Path)
    ap.add_argument("dir_b", type=Path)
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()

    cases_a = sorted(p.parent.name for p in args.dir_a.glob("*/meta.json"))
    report: dict[str, dict] = {}
    stable = unstable = rc_zero = 0

    for cid in cases_a:
        wa = args.dir_a / cid
        wb = args.dir_b / cid
        ma = json.loads((wa / "meta.json").read_text(encoding="utf-8"))
        mb = json.loads((wb / "meta.json").read_text(encoding="utf-8"))
        if ma["rc"] == 0 and mb["rc"] == 0:
            rc_zero += 1
        diffs = []
        if ma["rc"] != mb["rc"]:
            diffs.append(f"rc:{ma['rc']}!={mb['rc']}")
        for rel in ma.get("outputs", []):
            pa = wa / rel
            pb = wb / rel
            if pa.exists() != pb.exists():
                diffs.append(f"missing:{rel}")
                continue
            if not pa.exists():
                continue
            if file_sha(pa) == file_sha(pb):
                continue
            if rel.endswith(".json") or rel == "stdout.txt":
                if normalized_json_equal(pa, pb, str(wa), str(wb)):
                    continue
                # Also normalize plain text paths for stdout/stderr
                ta = pa.read_text(encoding="utf-8", errors="replace").replace(str(wa), "<WORK_DIR>")
                tb = pb.read_text(encoding="utf-8", errors="replace").replace(str(wb), "<WORK_DIR>")
                if ta == tb:
                    continue
                diffs.append(f"text:{rel}({pa.stat().st_size}v{pb.stat().st_size})")
            elif rel.endswith(".png"):
                ae = png_ae(pa, pb)
                # Tolerate <= 0.1% pixel jitter on 1280x800 GUI frames (1024 px)
                if ae == 0 or (ma["kind"] == "gui" and 0 <= ae <= 1024):
                    continue
                diffs.append(f"png_ae:{rel}={ae}")
            elif rel.endswith(".svg"):
                if mask_text(pa.read_text(encoding="utf-8", errors="replace"), str(wa)) == mask_text(
                    pb.read_text(encoding="utf-8", errors="replace"), str(wb)
                ):
                    continue
                diffs.append(f"svg:{rel}({pa.stat().st_size}v{pb.stat().st_size})")
            elif rel.endswith(".pdf"):
                diffs.append(f"meta_var:{rel}({pa.stat().st_size}v{pb.stat().st_size})")
            else:
                diffs.append(f"bytes:{rel}({pa.stat().st_size}v{pb.stat().st_size})")

        hard_diffs = [d for d in diffs if not d.startswith("meta_var:")]
        status = "stable" if not hard_diffs else "unstable"
        if status == "stable":
            stable += 1
        else:
            unstable += 1
        report[cid] = {
            "family": ma["family"],
            "rc": [ma["rc"], mb["rc"]],
            "status": status,
            "diffs": diffs,
            "wall_s": [ma["wall_s"], mb["wall_s"]],
        }

    summary = {
        "total": len(cases_a),
        "stable": stable,
        "unstable": unstable,
        "rc_zero_both": rc_zero,
        "stable_pct": round(100.0 * stable / len(cases_a), 2) if cases_a else 0.0,
    }
    print(
        f"Determinism A/B: {stable}/{len(cases_a)} stable ({summary['stable_pct']}%), "
        f"{unstable} unstable, {rc_zero} rc==0 both"
    )
    for cid, rec in report.items():
        if rec["status"] != "stable":
            print(f"  UNSTABLE {cid}: {rec['diffs']}")
    if args.json:
        args.json.write_text(json.dumps({"summary": summary, "cases": report}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
