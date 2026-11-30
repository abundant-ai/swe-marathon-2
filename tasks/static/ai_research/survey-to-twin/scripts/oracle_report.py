"""Development report: how close the reference solution sits to each tolerance.

Reads the verifier's details.json (from `verify.py --local`) and truth.json,
and prints, for every scored fact, the worst error as a fraction of its
tolerance, grouped by ledger tag, by untagged signature field and by kitchen
item. Any ratio above --flag (default 0.6, SPEC section 5.5) or any failed
exact fact is flagged, and the exit status is 1 when something is flagged.

With --constants it also compares the solution's measured constants
(work/constants.json, {"NAME": {"value": v, ...}} or {"NAME": v}) with the
maker's class attributes.

This is a maintainer tool. It reads the truth and the maker, so the solution
must never import or call it.

usage:
    python3 scripts/oracle_report.py --details LOGS/details.json \
        [--truth tests/truth.json] [--constants WORK/constants.json] [--flag 0.6]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = HERE.parent
sys.path.insert(0, str(TASK / "tests"))
import signatures as sg

TOL = sg.TOL
POSE_TOL = {"xy": 0.04, "z": 0.02, "yaw": math.radians(3.0)}


def _depths(truth: dict) -> dict:
    return {v["id"]: v.get("depth", 1.0) for v in truth.get("A", [])}


def _joint_types(truth: dict) -> dict:
    out = {}
    for v in truth.get("A", []):
        for j in v.get("joints", []):
            out[(v["id"], j["name"])] = j["type"]
    return out


def _shelf_ratio(t, g):
    if not t or not g or len(t) != len(g):
        return None
    return max(
        abs(a - b) / (TOL["shelf_heights"] * (k + 1))
        for k, (a, b) in enumerate(zip(t, g))
    )


def tolerance(field: str, owner: str, truth: dict, ctx: dict):
    """Tolerance of a fact field (prefix stripped), or None when it is exact."""
    if field in POSE_TOL:
        return POSE_TOL[field]
    if field.startswith("params."):
        item = ctx["items"].get(owner)
        return None if item is None else item["tol_p"].get(field[7:])
    if field.startswith("bar_position."):
        return TOL["bar_offset"]
    if field.startswith("support_section."):
        return TOL["support_section"]
    m = re.match(r"(.+)\.(axis|origin|upper)$", field)
    if m:
        jn, nm = m.groups()
        if nm == "axis":
            return 1.0 - TOL["joint_axis_cos"]
        if nm == "origin":
            return TOL["joint_origin"]
        if ctx["jtypes"].get((owner, jn)) == "prismatic":
            return TOL["joint_upper_frac_depth"] * ctx["depths"].get(owner, 1.0)
        return TOL["joint_upper_rad"]
    return TOL.get(field)


def split(name: str):
    """(block, owner, field) of a details.json fact name."""
    parts = name.split(".")
    if parts[0] == "U" or parts[0] == "probe":
        return parts[0], parts[1], ".".join(parts[2:])
    if parts[0] == "S":
        rest = parts[2:]
        if rest and rest[0] == "build":
            rest = rest[1:]
            return "S.build", parts[1], ".".join(rest)
        return "S", parts[1], ".".join(rest)
    return parts[0], "", ".".join(parts[1:])


def analyse(details: dict, truth: dict, flag: float):
    ctx = {
        "items": {it["id"]: it for it in truth.get("S", {}).get("items", [])},
        "depths": _depths(truth),
        "jtypes": _joint_types(truth),
    }
    by_tag = defaultdict(list)  # tag -> [(ratio, fact)]
    by_field = defaultdict(list)  # (block, field) -> [(ratio, fact)]
    by_item = defaultdict(list)  # item -> [(ratio, fact)]
    exact_fail = []
    for f in details.get("facts", []):
        block, owner, field = split(f["fact"])
        if f["kind"] == "exact" or block == "probe":
            if not f["ok"]:
                exact_fail.append(f)
            continue
        if field == "shelf_heights":
            r = _shelf_ratio(f["truth"], f["got"])
        else:
            tol = tolerance(field, owner, truth, ctx)
            err = f.get("err")
            r = None if (tol is None or err is None) else err / tol
        if r is None:
            r = math.inf if not f["ok"] else 0.0
        if not f["ok"]:
            r = max(r, 1.0 + 1e-9)
        rec = (r, f["fact"])
        if f.get("tag"):
            by_tag[f["tag"]].append(rec)
        else:
            by_field[
                (
                    block.split(".")[0],
                    re.sub(r"^(door|drawer|flap)\d+_", r"\1N_", field),
                )
            ].append(rec)
        if block.startswith("S"):
            by_item[owner].append(rec)
    return by_tag, by_field, by_item, exact_fail


def _worst(recs):
    return max(recs) if recs else (0.0, "")


def _fmt(r):
    return "  inf" if math.isinf(r) else f"{r:5.2f}"


def maker_constants() -> dict:
    sys.path.insert(0, str(TASK / "common"))
    import maker

    return {
        k: getattr(maker.Maker, k)
        for k in dir(maker.Maker)
        if k.isupper() and not k.startswith("_")
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--details", required=True)
    ap.add_argument("--truth", default=str(TASK / "tests" / "truth.json"))
    ap.add_argument("--constants")
    ap.add_argument("--flag", type=float, default=0.6)
    a = ap.parse_args(argv)
    details = json.loads(Path(a.details).read_text())
    truth = json.loads(Path(a.truth).read_text())
    by_tag, by_field, by_item, exact_fail = analyse(details, truth, a.flag)
    flagged = 0

    print("== ledger (from details.json) ==")
    for row in details.get("ledger", []):
        tag = row["fact"]
        r, which = _worst(by_tag.get(tag, []))
        mark = "" if row["ok"] and r <= a.flag else "  <-- FLAG"
        flagged += bool(mark)
        print(
            f"{tag:24s} {'ok ' if row['ok'] else 'BAD'} {row['status']:9s} "
            f"n={row['n']:3d} failed={row['failed']:3d} worst/tol={_fmt(r)} {which}{mark}"
        )
    print("\n== untagged tolerance fields (worst over units and kitchen builds) ==")
    for (block, field), recs in sorted(by_field.items()):
        r, which = _worst(recs)
        mark = "  <-- FLAG" if r > a.flag else ""
        flagged += bool(mark)
        print(
            f"{block:5s} {field:28s} n={len(recs):3d} worst/tol={_fmt(r)} {which}{mark}"
        )
    print("\n== kitchen items ==")
    for item in sorted(by_item):
        r, which = _worst(by_item[item])
        mark = "  <-- FLAG" if r > a.flag else ""
        flagged += bool(mark)
        print(f"{item:16s} worst/tol={_fmt(r)} {which}{mark}")
    if exact_fail:
        print(f"\n== failed exact facts ({len(exact_fail)}) ==")
        for f in exact_fail[:80]:
            got = repr(f["got"])
            got = got if len(got) <= 120 else got[:60] + " ... " + got[-50:]
            print(f"  {f['fact']}: truth={f['truth']!r} got={got} tag={f.get('tag')}")
        flagged += len(exact_fail)
    if a.constants:
        print("\n== measured constants vs maker ==")
        got = json.loads(Path(a.constants).read_text())
        mk = maker_constants()
        for k in sorted(got):
            v = got[k].get("value") if isinstance(got[k], dict) else got[k]
            t = mk.get(k)
            src = got[k].get("source", "") if isinstance(got[k], dict) else ""
            if isinstance(t, (int, float)) and isinstance(v, (int, float)):
                print(
                    f"{k:24s} got={v:<10.5g} maker={t:<10.5g} err={abs(v - t):.5f} {src}"
                )
            else:
                print(f"{k:24s} got={v!r} maker={t!r} {src}")
    fr = details.get("fractions") or {}
    print(f"\nfractions {fr}")
    print(f"flagged {flagged}")
    return 1 if flagged else 0


if __name__ == "__main__":
    raise SystemExit(main())
