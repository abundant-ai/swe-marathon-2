"""Write tests/truth.json from common/ (author-only).

Usage: python scripts/make_truth.py [--check]

truth.json holds the hidden F vectors with their expected signatures, the A
vectors with their signatures and joint truth, the kitchen ground truth with
each item's signature and per-parameter tolerance, the 30 showroom units as
rule probes, and the ledger of maker facts. Every F vector and kitchen item of
a family with moving fronts also stores its joint truth and depth, as the A
vectors do. No photo or clip shows the inside of a stacked tall unit or an
upper door of one opening, so for those units the shelf levels and the upper
doors' hinge limits are stored as None and not graded. With --check the
script exits 1 when the file on disk differs.

Before writing, the script refuses graded vectors or maker values that would
make the task unfair or stale:

* every continuous ledger constant sits at least three tolerances from both
  its v1 value and the textbook value;
* every rule switch moved 15 to 40 mm from v1 and sits 24 mm or more from the
  textbook;
* no graded vector falls inside a showroom bracket, and each bracket has a
  graded vector 8 to 15 mm outside it on each side;
* a graded bookcase height sits 30 mm or more from a shelf-count step.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))
sys.path.insert(0, str(ROOT / "scripts"))

import audit_visibility
import maker
import scenes
import signatures
import textbook

OUT = ROOT / "tests" / "truth.json"
SHELF_MARGIN = 0.03  # least distance of a graded bookcase height from a count step
PROBE = (0.008, 0.015)  # a bracket's graded neighbours lie this far outside it
SWITCH_FROM_V1 = (0.015, 0.040)
SWITCH_FROM_TEXTBOOK = 0.024

# the v1 maker, which a model may have memorised from the earlier release
V1 = {
    "T": 0.022,
    "DOOR_T": 0.018,
    "PLINTH": 0.084,
    "PLINTH_SET": 0.094,
    "BAR_LEN": 0.208,
    "BAR_TOP_OFFSET": 0.045,
    "WALL_BAR_BOTTOM": 0.03,
    "BAR_FIXED_Z": 1.05,
    "FLAP_BAR_OFFSET": 0.035,
    "BAR_EDGE": 0.035,
    "DRAWER_FRONT": 0.13,
    "RUNNER_EXT": 0.62,
    "BASE_DOOR_DEG": 95.0,
    "WALL_DOOR_DEG": 165.0,
    "TALL_DOOR_DEG": 128.0,
    "FLAP_DEG": 90.0,
    "TALL_UPPER": 0.70,
    "SHELF_PITCH": 0.268,
    "UPSTAND_H": 0.076,
    "SEAM_FRAC": 0.585,
    "TOP_T": 0.043,
    "LEG": 0.062,
    "LEG_INSET": 0.071,
    "PEDESTAL_COL": 0.118,
    "STRETCHER_Z": 0.137,
    "SEAT_D": 0.447,
    "SLAT_W": 0.041,
    "BASE_TWO_DOORS": 0.66,
    "BASE_DRAWER": 0.84,
    "WALL_FLAP_BELOW": 0.46,
    "WALL_TWO_DOORS": 0.52,
    "TALL_STACK_ABOVE": 2.23,
    "TALL_TWO_ACROSS": 0.74,
    "UPSTAND_FROM": 0.645,
    "SEAM_FROM": 2.85,
    "TABLE_LEGS_FROM": 0.95,
    "TABLE_STRETCHERS_FROM": 1.42,
    "CHAIR_FOUR_SLATS_FROM": 0.515,
    "CHAIR_STRETCHER_FROM": 0.465,
    "BOOKCASE_DIVIDER_FROM": 1.04,
}

# each constant's grading tolerance in its own unit (metres, degrees, fraction)
CONST_TOL = {
    "T": 0.002,
    "DOOR_T": 0.003,
    "PLINTH": 0.004,
    "PLINTH_SET": 0.006,
    "BAR_LEN": 0.006,
    "BAR_TOP_OFFSET": 0.008,
    "WALL_BAR_BOTTOM": 0.008,
    "BAR_FIXED_Z": 0.008,
    "FLAP_BAR_OFFSET": 0.008,
    "BAR_EDGE": 0.006,
    "DRAWER_FRONT": 0.005,
    "TALL_UPPER": 0.005,
    "BASE_DOOR_DEG": 2.5,
    "WALL_DOOR_DEG": 2.5,
    "TALL_DOOR_DEG": 2.5,
    "FLAP_DEG": 2.5,
    "RUNNER_EXT": 0.02,
    "UPSTAND_H": 0.004,
    "SEAM_FRAC": 0.010 / 2.8,
    "TOP_T": 0.003,
    "LEG": 0.004,
    "LEG_INSET": 0.006,
    "PEDESTAL_COL": 0.004,
    "STRETCHER_Z": 0.006,
    "SEAT_D": 0.006,
    "SLAT_W": 0.004,
    "SHELF_PITCH": 0.005,
}


def _graded():
    out = [("F", v) for v in scenes.HIDDEN_F] + [("A", v) for v in scenes.HIDDEN_A]
    return out + [("S", it) for it in scenes.kitchen_items()]


def guard_values() -> list[str]:
    """Maker values too close to v1 or to the textbook."""
    out = []
    m, tb = maker.MAKER, textbook.Textbook
    for name in signatures.CONSTANTS:
        tol = CONST_TOL[name]
        v = float(getattr(m, name))
        for label, ref in (("v1", V1[name]), ("textbook", float(getattr(tb, name)))):
            if abs(v - ref) < 3 * tol - 1e-9:
                out.append(f"{name}={v} is within 3 tolerances of {label} {ref}")
    for _, _, _, attr, _ in scenes.RULES:
        v = float(getattr(m, attr))
        d1 = abs(v - V1[attr])
        if not SWITCH_FROM_V1[0] - 1e-9 <= d1 <= SWITCH_FROM_V1[1] + 1e-9:
            out.append(f"{attr}={v} moved {d1 * 1000:.0f} mm from v1")
        dt = abs(v - float(getattr(tb, attr)))
        if dt < SWITCH_FROM_TEXTBOOK - 1e-9:
            out.append(f"{attr}={v} is {dt * 1000:.0f} mm from the textbook")
    if m.SINGLE_HINGE == tb.SINGLE_HINGE:
        out.append("SINGLE_HINGE equals the textbook side")
    return out


def sanity() -> list[str]:
    """Problems with the graded vectors; an empty list when they are sound."""
    out = []
    m = maker.MAKER
    base = 2 * m.T + m.PLINTH
    graded = _graded()
    for block, v in graded:
        if v["family"] != "shelf_bookcase":
            continue
        h = v["params"]["height"]
        k = round((h - base) / m.SHELF_PITCH)
        gap = abs(h - (base + k * m.SHELF_PITCH))
        if gap < SHELF_MARGIN:
            out.append(f"{block} bookcase height {h} is {gap:.3f} m from a count step")
    br = scenes.brackets()
    for fam, rule, param, _, _ in scenes.RULES:
        lo, hi, _ = br[f"{fam}.{rule}"]
        below = above = False
        for block, v in graded:
            if v["family"] != fam:
                continue
            if scenes.rule_outcome(fam, rule, v["params"]) is None:
                continue
            x = v["params"][param]
            if lo < x < hi:
                out.append(f"{block} {fam} {param}={x} inside the {rule} bracket")
            below |= PROBE[0] - 1e-9 <= lo - x <= PROBE[1] + 1e-9
            above |= PROBE[0] - 1e-9 <= x - hi <= PROBE[1] + 1e-9
        if not below:
            out.append(f"{fam}.{rule}: no graded vector 8-15 mm below {lo}")
        if not above:
            out.append(f"{fam}.{rule}: no graded vector 8-15 mm above {hi}")
    return out


def _depth(v):
    return float(v["params"].get("depth", 1.0))


def _stacked(v: dict) -> bool:
    """Whether `v` is a tall cabinet with a second row of doors above the split."""
    p = v["params"]
    if v["family"] != "tall_cabinet":
        return False
    return bool(maker.MAKER.tall_rules(p["width"], p["height"])[1])


def _signature(v: dict, parts) -> dict:
    """The build's signature, without the shelf levels of a stacked tall unit."""
    sig = signatures.signature(v["family"], parts)
    if _stacked(v):
        sig["shelf_levels"] = None
    return sig


def _joint_truth(v: dict, parts, joints) -> list[dict]:
    """The build's joint truth, without the hinge limit of a stacked tall
    unit's upper doors (the fronts above the split)."""
    out = signatures.joint_truth(parts, joints)
    if _stacked(v):
        split = v["params"]["height"] - maker.MAKER.TALL_UPPER
        for j in out:
            if j["front_centre"][2] > split:
                j["upper"] = None
    return out


def _with_joints(row: dict, v: dict, parts, joints) -> dict:
    """`row` plus `depth` and `joints` when the unit has moving fronts."""
    if joints:
        row["depth"] = _depth(v)
        row["joints"] = _joint_truth(v, parts, joints)
    return row


def truth() -> dict:
    problems = guard_values() + sanity()
    if problems:
        raise SystemExit("unsound maker or graded vectors:\n  " + "\n  ".join(problems))
    f_block = []
    for i, v in enumerate(scenes.HIDDEN_F):
        parts, joints = maker.build(v["family"], v["params"])
        row = {
            "id": f"F{i + 1:02d}",
            "family": v["family"],
            "params": v["params"],
            "signature": _signature(v, parts),
        }
        f_block.append(_with_joints(row, v, parts, joints))
    a_block = []
    for i, v in enumerate(scenes.HIDDEN_A):
        parts, joints = maker.build(v["family"], v["params"])
        a_block.append(
            {
                "id": f"A{i + 1:02d}",
                "family": v["family"],
                "params": v["params"],
                "depth": _depth(v),
                "signature": _signature(v, parts),
                "joints": _joint_truth(v, parts, joints),
            }
        )
    probes = []
    for u in scenes.UNITS:
        parts, _ = maker.build(u["family"], u["params"])
        probes.append(
            {
                "code": u["code"],
                "family": u["family"],
                "params": u["params"],
                "signature": _signature(u, parts),
            }
        )
    tol_p = audit_visibility.kitchen_tol_p()
    items = []
    for it in scenes.kitchen_items():
        parts, joints = maker.build(it["family"], it["params"])
        tp = tol_p[it["id"]]
        if any(v is None for v in tp.values()):
            raise SystemExit(f"kitchen {it['id']}: a dimension no photo measures")
        row = {
            "id": it["id"],
            "class": it["class"],
            "family": it["family"],
            "params": it["params"],
            "pose": it["pose"],
            "tol_p": tp,
            "signature": _signature(it, parts),
        }
        items.append(_with_joints(row, it, parts, joints))
    out = {
        "families": {k: list(v) for k, v in maker.FAMILIES.items()},
        "F": f_block,
        "A": a_block,
        "S": {"items": items},
        "probes": probes,
        "ledger": list(signatures.LEDGER),
        "tolerances": signatures.TOL,
    }
    out["prior_floor"] = prior_floor(out)
    return out


def prior_floor(t: dict) -> dict:
    """Block scores of the two baseline twins on this truth: the verifier's p.

    sync_common.write_priors() builds the baselines from common/ in a scratch
    directory; they hold the maker's builders and never ship with the grader.
    The scores are stored exactly (JSON round-trips them), so checks/ can
    compare a fresh grading of the baselines with ==.
    """
    sys.path.insert(0, str(ROOT / "tests"))
    import verify
    from sync_common import PRIORS, write_priors

    work = Path(tempfile.mkdtemp(prefix="s2t-floor-"))
    try:
        write_priors(work / "priors")
        (work / "grade").mkdir()
        res = [
            verify.grade(
                verify.Twin(
                    n.split("_")[0], work / "priors" / n, work / "grade", drop=False
                ),
                t,
            )
            for n in PRIORS
        ]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {b: max(r["q"][b] for r in res) for b in verify.WEIGHTS}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    text = json.dumps(truth(), indent=1, sort_keys=True) + "\n"
    if args.check:
        same = OUT.exists() and OUT.read_text() == text
        print("truth.json current" if same else "truth.json stale")
        return 0 if same else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text)
    print(f"wrote {OUT} ({len(text)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
