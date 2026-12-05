#!/usr/bin/env python3
"""Cross-architecture check: rerun every case once on this machine's gold (arm64) and compare each
output with the amd64 recording (r1) using compare.py. Outputs are discarded as it goes.

    xarch_check.py <manifest.jsonl> <bundle_dir> <rec_dir> <out.jsonl> [--jobs N] [--timeout S]

<rec_dir> is the extracted amd64 recording (record.py output). One line per case:
{"id", "rc_same": bool, "files": {name: [ok, detail]}}.
"""
import argparse, json, os, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import record  # noqa: E402
from compare import compare  # noqa: E402


def check(case, a):
    ref = a.rec / case["id"] / "r1"
    if not ref.exists():
        return {"id": case["id"], "missing": True}
    rc, _, files = record.run_once(case, a, 1)
    rc_ref = int((ref / "rc").read_text())
    res = {}
    for f in sorted(p.name for p in ref.iterdir() if p.name != "rc"):
        if f not in files:
            res[f] = [False, "not written on arm64"]
            continue
        kind = "text" if (f == "stdout" and any("cgx" in s for s in case.get("steps", []))) else None
        ok, msg = compare(f, (ref / f).read_bytes(), files[f], kind)
        res[f] = [ok, msg]
    return {"id": case["id"], "rc_same": rc == rc_ref, "files": res}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", type=Path); ap.add_argument("decks", type=Path)
    ap.add_argument("rec", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--jobs", type=int, default=os.cpu_count()); ap.add_argument("--timeout", type=int, default=200)
    ap.add_argument("--ccx", default="ccx"); ap.add_argument("--cgx", default="cgx")
    ap.add_argument("--mem-gb", type=float, default=4.0)
    ap.add_argument("--workroot", type=Path, default=Path("/tmp/xarch-work"))
    a = ap.parse_args()
    cases = [json.loads(l) for l in a.manifest.read_text().splitlines() if l.strip()]
    with ThreadPoolExecutor(a.jobs) as ex, open(a.out, "w") as f:
        for r in ex.map(lambda c: check(c, a), cases):
            f.write(json.dumps(r) + "\n"); f.flush()
    rs = [json.loads(l) for l in open(a.out)]
    bad = sum(1 for r in rs for v in r.get("files", {}).values() if not v[0])
    tot = sum(len(r.get("files", {})) for r in rs)
    print(f"{len(rs)} cases, rc differs {sum(not r.get('rc_same', True) for r in rs)}, files {tot}, differ {bad}")


if __name__ == "__main__":
    main()
