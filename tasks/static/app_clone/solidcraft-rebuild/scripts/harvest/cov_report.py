#!/usr/bin/env python3
"""Summarize llvm-cov export JSON per crate and print top uncovered crates/files."""
import argparse
import json
from pathlib import Path


def crate_of(filename: str) -> str | None:
    prefix = "/src/solidcraft/"
    if not filename.startswith(prefix):
        return None
    rel = filename[len(prefix) :].split("/")
    if rel[0] == "crates" and len(rel) >= 2:
        return f"crates/{rel[1]}"
    if rel[0] == "solidcore" and len(rel) >= 3 and rel[1] == "crates":
        return f"solidcore/{rel[2]}"
    if rel[0] == "apps" and len(rel) >= 2:
        return f"apps/{rel[1]}"
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cov_json", type=Path)
    ap.add_argument("--gaps", action="store_true")
    args = ap.parse_args()

    obj = json.loads(args.cov_json.read_text(encoding="utf-8"))
    data = obj["data"][0]
    by_crate: dict[str, list[int]] = {}
    file_gaps: list[tuple[int, int, int, str]] = []

    for fe in data["files"]:
        crate = crate_of(fe["filename"])
        if crate is None:
            continue
        ls = fe["summary"]["lines"]
        fs = fe["summary"]["functions"]
        rec = by_crate.setdefault(crate, [0, 0, 0, 0])
        rec[0] += ls["covered"]
        rec[1] += ls["count"]
        rec[2] += fs["covered"]
        rec[3] += fs["count"]
        uncov = ls["count"] - ls["covered"]
        if uncov > 0:
            file_gaps.append((uncov, ls["covered"], ls["count"], fe["filename"][len("/src/solidcraft/") :]))

    tot_lc = sum(v[0] for v in by_crate.values())
    tot_lt = sum(v[1] for v in by_crate.values())
    tot_fc = sum(v[2] for v in by_crate.values())
    tot_ft = sum(v[3] for v in by_crate.values())

    print(f"{'Crate':36s} {'Lines Cov / Tot':>20s} {'Line%':>7s} {'Func%':>7s}")
    for crate, (lc, lt, fc, ft) in sorted(by_crate.items(), key=lambda kv: -kv[1][1])[:45]:
        lp = 100.0 * lc / lt if lt else 0.0
        fp = 100.0 * fc / ft if ft else 0.0
        print(f"{crate:36s} {lc:9,d} / {lt:<8,d} {lp:6.1f}% {fp:6.1f}%")
    print("-" * 74)
    lp_all = 100.0 * tot_lc / tot_lt if tot_lt else 0.0
    fp_all = 100.0 * tot_fc / tot_ft if tot_ft else 0.0
    print(f"{'TOTAL (first-party src)':36s} {tot_lc:9,d} / {tot_lt:<8,d} {lp_all:6.1f}% {fp_all:6.1f}%")

    if args.gaps:
        print("\nTop 25 uncovered files (by uncovered executable lines):")
        for uncov, cov, tot, rel in sorted(file_gaps, reverse=True)[:25]:
            print(f"  {uncov:7,d} uncov ({cov:6,d}/{tot:<6,d})  {rel}")


if __name__ == "__main__":
    main()
