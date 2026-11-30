"""Reference frames from the target detections.

Showroom: each unit folder has one mat that stays put for all of its wide
photos (units.md), so the unit's working frame is that mat's board frame (Z
up out of the floor when it lies on the floor). Every photo with a full mat
detection gets a camera pose in that frame. A close-up that sees the card and
the mat together also places the card in the mat frame.

Kitchen: the red mat is the datum. notes.md gives its tab corner in the room
frame, the quadrant it lies in and its long axis, so world <- red is known.
The other mats are chained to red through photos that show both (pitfall c:
teal links through a single photo), and a joint Huber bundle then refines
every camera and every non-red board against all full corner sets, with red
held fixed.

Detection records (checkpoint `detect.json`, written by __main__):

    {rel: [{"colour", "spec", "n", "kept", "rms", "rvec", "t",
            "uv": [[u, v], ...], "XY": [[x, y], ...]}]}

with rvec/t the camera-from-board pose of pose.pnp.

Public API:

    FULL(d) -> bool      kept >= 0.9 x inner corners of its spec and rms <= 0.6 (kitchen chaining)
    USABLE(d) -> bool    kept >= 0.6 x inner corners and rms <= 0.6 (single-board unit cameras)
    datum_world_from_board(datum) -> (4, 4)  from notes.md's set-out
    kitchen(dets, cams, datum, photos) -> dict   (checkpoint `kitchen_frames.json`)
        {"boards": {colour: {"rvec", "t", "via", "views"}},       world <- board
         "cams": {rel: {"rvec", "t", "n_obs", "rms"}},            camera <- world
         "bundle_rms": px, "spread_mm": {"a-b": mm}, "unchained": [colour],
         "tilt_deg": {colour: angle between board Z and world Z}}
    units(dets, index) -> dict                   (checkpoint `unit_frames.json`)
        {folder: {"mat_photos": [rel], "cams": {rel: {"rvec", "t", "rms", "kept"}},
                  "cards": {rel: {"rvec", "t", "rms", "kept"}},          camera <- card
                  "card_in_mat": {rel: {"rvec", "t"}},                     mat <- card
                  "no_mat": [rel]}}
    clip_frames(dets) -> {rel: {"rvec", "t", "rms", "kept", "spec"} | None}   camera <- board
    as_T(d) -> (4, 4) from {"rvec", "t"};  T_json(T) -> {"rvec", "t"}
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import least_squares

from . import chequer
from .pose import Tm, inv, rotm, rotvec

FULL_FRAC = 0.9
FULL_RMS = 0.6


USABLE_FRAC = 0.6


def FULL(d, frac=FULL_FRAC) -> bool:
    n = chequer.n_inner(chequer.SPECS[d["spec"]])
    return d.get("kept") is not None and d["kept"] >= frac * n and d["rms"] <= FULL_RMS


def USABLE(d) -> bool:
    """Good enough for a single-board camera pose (a partly hidden mat in a wide view)."""
    return FULL(d, USABLE_FRAC)


def as_T(d) -> np.ndarray:
    return Tm(rotm(d["rvec"]), np.asarray(d["t"], float))


def T_json(T) -> dict:
    return {
        "rvec": [float(v) for v in rotvec(T[:3, :3])],
        "t": [float(v) for v in T[:3, 3]],
    }


MAT_TOP = 0.001  # printed face of a floor mat above the finished floor: thin vinyl, about 1 mm (SPEC section 4)


def datum_world_from_board(datum, spec=chequer.MAT, top=MAT_TOP) -> np.ndarray:
    """world <- board of the datum mat. Its tab corner is board (-HX, -HY); the mat
    extends from it along +board X (the long side) and +board Y. `top` is the
    printed face height above the floor."""
    HX, HY = chequer.half_extent(spec)
    sx, sy = datum.get("side", [1, 1])
    e = np.eye(3)
    if datum.get("long_axis", "X") == "X":
        bx, by = sx * e[0], sy * e[1]
    else:
        bx, by = sy * e[1], sx * e[0]
    bz = np.cross(bx, by)
    if bz[2] < 0:  # a face-up mat must have Z up: the set-out names a mirrored quadrant
        by = -by
        bz = -bz
    R = np.c_[bx, by, bz]
    corner = np.array([datum["tab_corner"][0], datum["tab_corner"][1], top])
    t = corner - R @ np.array([-HX, -HY, 0.0])
    return Tm(R, t)


def _obs(d):
    uv = np.asarray(d["uv"], float)
    XY = np.asarray(d["XY"], float)
    return uv, np.c_[XY, np.zeros(len(XY))]


def _proj(M, X, K):
    fx, cx, cy = K
    Xc = X @ M[:3, :3].T + M[:3, 3]
    return np.r_[cx + fx * Xc[:, 0] / Xc[:, 2], cy + fx * Xc[:, 1] / Xc[:, 2]]


def kitchen(dets, cams, datum, photos, f_scale=0.5):
    """dets: {rel: [det]}, cams: {rel: (fx, cx, cy)}."""
    datum_col = datum["colour"]
    Mw = {datum_col: datum_world_from_board(datum)}
    via = {datum_col: "notes.md set-out"}
    full = {
        rel: {
            d["colour"]: d for d in dets.get(rel, []) if d["spec"] == "mat" and FULL(d)
        }
        for rel in photos
    }
    rel_obs = {}
    for rel in photos:
        F = full[rel]
        for a in F:
            for b in F:
                if a != b:
                    rel_obs.setdefault((a, b), []).append(inv(as_T(F[a])) @ as_T(F[b]))
    grow = True
    while grow:
        grow = False
        for (a, b), Ms in sorted(rel_obs.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            if a in Mw and b not in Mw:
                # median-ish start: the view with the smallest translation spread
                Mw[b] = Mw[a] @ Ms[0]
                via[b] = f"{a} ({len(Ms)} shared photos)"
                grow = True
    spread = {}
    for (a, b), Ms in rel_obs.items():
        if len(Ms) > 1 and a < b:
            ts = np.array([M[:3, 3] for M in Ms])
            spread[f"{a}-{b}"] = round(
                float(np.linalg.norm(ts - ts.mean(0), axis=1).max() * 1000), 2
            )
    cam_list = [rel for rel in photos if any(c in Mw for c in full[rel])]
    boards = sorted(c for c in Mw if c != datum_col)
    x0 = []
    for rel in cam_list:
        c = max(
            (c for c in full[rel] if c in Mw),
            key=lambda c: (full[rel][c]["kept"], -full[rel][c]["rms"]),
        )
        Mcw = as_T(full[rel][c]) @ inv(Mw[c])
        x0 += list(rotvec(Mcw[:3, :3])) + list(Mcw[:3, 3])
    for b in boards:
        x0 += list(rotvec(Mw[b][:3, :3])) + list(Mw[b][:3, 3])
    obs = []
    for i, rel in enumerate(cam_list):
        for c, d in full[rel].items():
            if c in Mw:
                uv, X = _obs(d)
                obs.append((i, c, uv, X, tuple(cams[rel]), rel))
    nc = len(cam_list)

    def unpack(x):
        C = [
            Tm(rotm(x[6 * i : 6 * i + 3]), x[6 * i + 3 : 6 * i + 6]) for i in range(nc)
        ]
        B = {datum_col: Mw[datum_col]}
        for j, b in enumerate(boards):
            o = 6 * nc + 6 * j
            B[b] = Tm(rotm(x[o : o + 3]), x[o + 3 : o + 6])
        return C, B

    def resid(x):
        C, B = unpack(x)
        return np.concatenate(
            [
                _proj(C[i] @ B[c], X, K) - np.r_[uv[:, 0], uv[:, 1]]
                for i, c, uv, X, K, _ in obs
            ]
        )

    out = {
        "boards": {},
        "cams": {},
        "bundle_rms": None,
        "spread_mm": spread,
        "unchained": [],
        "tilt_deg": {},
    }
    if not obs:
        out["unchained"] = sorted({c for F in full.values() for c in F})
        return out
    sol = least_squares(
        resid, np.array(x0), loss="huber", f_scale=f_scale, x_scale="jac"
    )
    C, B = unpack(sol.x)
    out["bundle_rms"] = float(np.sqrt(np.mean(sol.fun**2)))
    # per-camera rms
    k = 0
    per = {}
    for i, c, uv, X, K, rel in obs:
        n = 2 * len(uv)
        per.setdefault(rel, []).append(sol.fun[k : k + n])
        k += n
    for i, rel in enumerate(cam_list):
        r = np.concatenate(per[rel])
        out["cams"][rel] = {
            **T_json(C[i]),
            "n_obs": len(per[rel]),
            "rms": float(np.sqrt(np.mean(r**2))),
        }
    for c, M in B.items():
        out["boards"][c] = {
            **T_json(M),
            "via": via[c],
            "views": sum(1 for o in obs if o[1] == c),
        }
        out["tilt_deg"][c] = round(
            float(np.degrees(np.arccos(np.clip(M[2, 2], -1, 1)))), 3
        )
    seen = {d["colour"] for rel in photos for d in dets.get(rel, [])}
    out["unchained"] = sorted(seen - set(B))
    return out


def units(dets, index):
    """Per showroom unit: camera poses in its mat frame, and card poses."""
    out = {}
    for folder, u in index["units"].items():
        rec = {
            "mat_photos": [],
            "cams": {},
            "cards": {},
            "card_in_mat": {},
            "no_mat": [],
        }
        for rel in u["photos"]:
            ds = dets.get(rel, [])
            mats = [d for d in ds if d["spec"] == "mat" and USABLE(d)]
            cards = [d for d in ds if d["spec"] == "card" and USABLE(d)]
            m = max(mats, key=lambda d: (d["kept"], -d["rms"])) if mats else None
            c = max(cards, key=lambda d: (d["kept"], -d["rms"])) if cards else None
            if m is not None:
                rec["mat_photos"].append(rel)
                rec["cams"][rel] = {
                    "rvec": m["rvec"],
                    "t": m["t"],
                    "rms": m["rms"],
                    "kept": m["kept"],
                }
            else:
                rec["no_mat"].append(rel)
            if c is not None:
                rec["cards"][rel] = {
                    "rvec": c["rvec"],
                    "t": c["t"],
                    "rms": c["rms"],
                    "kept": c["kept"],
                }
                if m is not None:
                    rec["card_in_mat"][rel] = T_json(inv(as_T(m)) @ as_T(c))
        out[folder] = rec
    return out


def clip_frames(dets) -> dict:
    out = {}
    for rel, ds in dets.items():
        good = [d for d in ds if USABLE(d)]
        if not good:
            out[rel] = None
            continue
        d = max(good, key=lambda d: (d["kept"], -d["rms"]))
        out[rel] = {
            "rvec": d["rvec"],
            "t": d["t"],
            "rms": d["rms"],
            "kept": d["kept"],
            "spec": d["spec"],
        }
    return out
