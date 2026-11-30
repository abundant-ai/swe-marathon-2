"""clips stage: opening limits, hinge side and drawer travel from the five clips.

For each clip:

1. Find the closed start and each held opening from the frame-to-frame motion.
2. Take the camera pose from the check mat (frames.json). The mat lies on the
   floor or is taped to the wall, so it gives the up direction and, for a wall
   mat, the wall normal. For a floor mat the front direction comes from the
   horizontal edges around the moving region (two perpendicular candidates).
3. For each opening, try every motion model (door hinged on either vertical
   edge, flap hinged on either horizontal edge, drawer) against the change
   mask between the held opening and the closed start, then over the swing.
   The model and front rectangle with the best overlap win.
4. Refine the front slab (and the yaw for floor mats) by edge least squares on
   the closed and held images together. A door is refined about both vertical
   edges and the hinge side is the one with the lower residual; the side is
   never assumed.
5. The limit is the median of the per-frame fits over the hold. An angle does
   not depend on the scale of the U frame; a drawer's travel does. The floor
   point of a floor mat sets the front plane at a gauge distance and the front
   yaw comes from floor edges, so the drawer front is fitted again with the
   yaw free (a rectangle that slides along its normal fixes its own yaw) and
   the hold is measured again in that frame. The run-out is the travel over
   the front's metric scale (fitted width over the unit width in units.json
   less one gap between fronts, REV from closeup.json) divided by the
   carcass depth in units.json.

Output (clips.json):

    clips: {rel: {mount, events: [...], seconds}}
    measurements: [{name, value, sigma, n, clip}]
    values: {BASE_DOOR_DEG, WALL_DOOR_DEG, TALL_DOOR_DEG, FLAP_DEG, RUNNER_EXT}
    values_resolved: {name: bool}  (False: no clip gave a usable value, or the
        drawer clips disagree by more than RUN_AGREE; constants.py then marks the
        row unresolved and install.py fails)
    single_hinge: {value, votes, agree}
    presence: {back_panel, drawer_box}
"""

from __future__ import annotations

import json
import math
import time

import numpy as np
from scipy import ndimage

from . import clips_fit as F
from . import io, pose

DEG_NAME = {
    "base_cabinet": "BASE_DOOR_DEG",
    "wall_cabinet": "WALL_DOOR_DEG",
    "tall_cabinet": "TALL_DOOR_DEG",
}
# nominal front-plane distance from the wall (gauge only, see clips_fit)
NOMINAL_DEPTH = {"wall_cabinet": 0.33, "tall_cabinet": 0.58, "base_cabinet": 0.56}
SIDE_WORDS = ("right", "left")  # index 0: hinge on the unit's -X edge
KINDS_BY_LABEL = {"door": ("door_lo", "door_hi"), "flap": ("flap_bot", "flap_top")}

LOADER = F.load_frames
USE_JOINT_GEOMETRY = True
T_PRIOR = 0.04  # door-thickness prior as a fraction of the front-plane scale
PSI_FREE = 0.4  # yaw bound (rad) of the metric drawer refit
WIDTH_REL = 0.01  # relative error of the fitted front width
RUN_AGREE = 0.02  # largest spread of the drawer run-outs that still counts as resolved


# ------------------------------------------------------------------ per clip


def _frame_candidates(sup, T_cb, K, Cs, roi, family):
    """[(label, board<-U)] for the front plane, with the gauge origin set."""
    _fx, _cx, _cy = K
    v, u = np.nonzero(roi)
    uc = np.array([[u.mean() * 4 + 2, v.mean() * 4 + 2]])
    ub = np.array([[u.mean() * 4 + 2, np.percentile(v, 95) * 4 + 2]])
    C = sup["C"]
    ez = sup["up"]
    d0 = NOMINAL_DEPTH.get(family, 0.5)
    out = []
    if sup["mount"] == "wall":
        n = sup["normal"]
        _, d = F.pixel_rays(T_cb, K, uc)
        lam = (d0 - n @ C) / (n @ d[0])
        O = C + lam * d[0]
        ex = np.cross(n, ez)
        out.append(("wall", F.frame_from(ex, ez, O, C)))
        return out, d0
    _, d = F.pixel_rays(T_cb, K, ub)
    lam = -(ez @ C) / (ez @ d[0])
    if not np.isfinite(lam) or lam <= 0:
        _, d = F.pixel_rays(T_cb, K, uc)
        lam = 2.0
    O = C + lam * d[0]
    roi_full = np.kron(
        ndimage.binary_dilation(roi, iterations=6), np.ones((4, 4), bool)
    )
    roi_full = np.pad(
        roi_full,
        ((0, Cs.shape[0] - roi_full.shape[0]), (0, Cs.shape[1] - roi_full.shape[1])),
    )
    yaws, _nseg = F.floor_yaws(Cs, T_cb, K, ez, roi_full)
    if not yaws:
        yaws = [0.0, math.pi / 2]
    for k, y in enumerate(yaws):
        ex = np.array([math.cos(y), math.sin(y), 0.0])
        if abs(ez[2]) < 0.5:
            ex = np.array([math.cos(y), 0.0, math.sin(y)])
        out.append((f"yaw{k}", F.frame_from(ex, ez, O, C)))
    return out, d0


def _frame_fn(T_cb, T_bU, C):
    def frame_of(psi):
        Tb = F.yawed(T_bU, psi)
        T_Ub = pose.inv(Tb)
        return T_cb @ Tb, T_Ub[:3, :3] @ C + T_Ub[:3, 3]

    return frame_of


def _hypotheses(fr, ev, Cf, Cs, cands, T_cb, K, scale, log, kinds=F.KINDS):
    """IoU test of every motion model on every front candidate. The closed
    front rectangle comes from the first swing frames' change, snapped to the
    strongest nearby edges of the closed image."""
    obs_h = F.moved_mask(fr[ev["hold"]].mean(0).astype(np.float32), Cf)
    s, h0 = ev["start"], ev["hold"][0]
    n = h0 - s
    swing = sorted({s + max(1, round(n * f)) for f in (0.3, 0.55, 0.8)})
    swing = [i for i in swing if s < i < h0]
    masks = [obs_h] + [F.moved_mask(fr[i].astype(np.float32), Cf) for i in swing]
    early = F.moved_mask(fr[s + max(1, round(n * 0.15))].astype(np.float32), Cf)
    out = []
    t0 = 0.02 * scale / 0.5
    for label, T_bU in cands:
        T_cU = T_cb @ T_bU
        r_early = F.rect_from_mask(early, T_cb, T_bU, K)
        r_hold = F.rect_from_mask(obs_h, T_cb, T_bU, K)
        seeds = [r for r in (r_early, r_hold) if r is not None]
        if not seeds:
            continue
        if r_hold is not None:
            # the held change covers the closed front plus the moved part:
            # also try each end of it as the closed front
            x0, x1, z0, z1 = r_hold
            for f in (0.45, 0.6):
                W, H = (x1 - x0) * f, (z1 - z0) * f
                seeds += [
                    [x0, x0 + W, z0, z1],
                    [x1 - W, x1, z0, z1],
                    [x0, x1, z0, z0 + H],
                    [x0, x1, z1 - H, z1],
                ]
            # ... or only part of it, when the moved front hides the rest of
            # the opening (a flap seen from below) or something stands in front
            W, H = x1 - x0, z1 - z0
            seeds += [
                [x0 - W, x1, z0, z1],
                [x0, x1 + W, z0, z1],
                [x0, x1, z0 - H, z1],
                [x0, x1, z0, z1 + H],
            ]
        first = {}
        for kind in kinds:
            quick = [
                F.fit_rect_iou(
                    F.Slab(*sd, t0),
                    kind,
                    T_cU,
                    K,
                    masks,
                    scale,
                    rounds=1,
                    frac=0.0,
                    n=1,
                )
                for sd in seeds
            ]
            quick.sort(key=lambda g: -F.joint_score(g[2]))
            got = [
                F.fit_rect_iou(g[0], kind, T_cU, K, masks, scale, qs=g[1])
                for g in quick[:2]
            ]
            first[kind] = max(got, key=lambda g: F.joint_score(g[2]))
        # cross-seed: every model also starts from the best other model's front
        for kind in kinds:
            best = first[kind]
            others = sorted(
                (g for k, g in first.items() if k != kind),
                key=lambda g: -F.joint_score(g[2]),
            )[:1]
            for sl_o, _, _ in others:
                g = F.fit_rect_iou(
                    sl_o, kind, T_cU, K, masks, scale, rounds=2, frac=0.1
                )
                if F.joint_score(g[2]) > F.joint_score(best[2]):
                    best = g
            sl, qs, ious = best
            snapped = F.Slab(
                *F.snap_rect(Cs, list(sl.vec()[:4]), T_cU, K, frac=0.06, n=31), sl.t
            )
            g = F.fit_rect_iou(
                snapped, kind, T_cU, K, masks, scale, rounds=1, frac=0.0, n=1, qs=qs
            )
            if F.joint_score(g[2]) >= F.joint_score(ious) - 0.01:
                sl, qs, ious = g
            out.append(
                {
                    "frame": label,
                    "kind": kind,
                    "slab": sl,
                    "q": float(qs[0]),
                    "iou_hold": float(ious[0]),
                    "iou_swing": [round(float(x), 4) for x in ious[1:]],
                    "score": F.joint_score(ious),
                    "T_bU": T_bU,
                }
            )
    out.sort(key=lambda r: -r["score"])
    for r in out[:6]:
        log(
            f"  {r['frame']:5s} {r['kind']:8s} score {r['score']:.3f} hold {r['iou_hold']:.3f} "
            f"q {r['q']:.3f}"
        )
    return out, obs_h


def _refine(fr, ev, Cs, hyp, T_cb, K, C, mount, scale):
    Hs = ndimage.gaussian_filter(fr[ev["hold"]].mean(0).astype(np.float32), 0.8)
    frame_of = _frame_fn(T_cb, hyp["T_bU"], C)
    sl, qs, psi, rms, npts = F.joint_refine(
        [(Cs, 0.0), (Hs, None)],
        hyp["slab"],
        hyp["kind"],
        frame_of,
        K,
        [hyp["q"]],
        fit_psi=False,
        half=8.0,
        iters=5,
        t_prior=T_PRIOR * scale if T_PRIOR else None,
    )
    return {
        "slab": sl,
        "q": qs[0],
        "psi": psi,
        "rms": rms,
        "npts": npts,
        "scale": scale,
        "frame_of": frame_of,
        "kind": hyp["kind"],
    }


def _hold_series(fr, ev, ref, K, step=2):
    """Per-frame motion value over the hold with the geometry fixed."""
    T, C_U = ref["frame_of"](ref["psi"])
    vals, rms = [], []
    for i in ev["hold"][::step]:
        G = ndimage.gaussian_filter(fr[i].astype(np.float32), 0.8)
        q, r = F.fit_q(G, ref["slab"], ref["kind"], T, C_U, K, ref["q"])
        vals.append(q)
        rms.append(r)
    return np.array(vals), np.array(rms)


def _front_metric(fr, ev, Cs, ref, K):
    """Drawer front refitted with the yaw free, and the hold measured again.

    In a frame parallel to the true front, widths, heights and the travel all
    carry the same gauge factor, so travel / width is metric."""
    Hs = ndimage.gaussian_filter(fr[ev["hold"]].mean(0).astype(np.float32), 0.8)
    sl, qs, psi, rms, npts = F.joint_refine(
        [(Cs, 0.0), (Hs, None)],
        ref["slab"],
        "drawer",
        ref["frame_of"],
        K,
        [ref["q"]],
        fit_psi=True,
        psi_max=PSI_FREE,
        half=6.0,
        iters=6,
        t_prior=T_PRIOR * ref["scale"] if T_PRIOR else None,
    )
    m = dict(ref, slab=sl, q=qs[0], psi=psi)
    vals, _ = _hold_series(fr, ev, m, K)
    q = float(np.median(vals))
    return {
        "width": float(sl.xb - sl.xa),
        "height": float(sl.zb - sl.za),
        "travel": q,
        "travel_sigma": float(np.median(np.abs(vals - q))) * 1.4826,
        "psi_deg": round(math.degrees(psi), 3),
        "rms_px": round(rms, 3),
        "npts": npts,
        "at_bound": bool(abs(psi) > 0.95 * PSI_FREE),
    }


def _swing_rms(fr, ev, ref, K, step=2):
    """Median edge residual of one-parameter fits along the whole swing and
    hold, warm-started frame to frame. The wrong hinge axis (or motion model)
    cannot follow the swing."""
    T, C_U = ref["frame_of"](ref["psi"])
    frames = list(range(ev["start"] + 1, ev["hold"][0], step)) + ev["hold"][::4]
    q = 0.0
    out, sup = [], []
    for i in frames:
        G = ndimage.gaussian_filter(fr[i].astype(np.float32), 0.8)
        q, r = F.fit_q(G, ref["slab"], ref["kind"], T, C_U, K, q)
        out.append(r if np.isfinite(r) else 9.0)
        sup.append(F.edge_support(G, ref["slab"], ref["kind"], q, T, C_U, K))
    if not out:
        return 9.0, 0.0
    return float(np.median(out)), float(np.mean(sup))


def _swing_joint(fr, ev, Cs, ref, K):
    """Edge residual of one front geometry fitted jointly to the closed image,
    three swing frames and the hold, one motion value per frame."""
    s, h0 = ev["start"], ev["hold"][0]
    fracs = (0.3, 0.55, 0.8)
    idx = [s + max(1, round((h0 - s) * f)) for f in fracs]
    imgs = [(Cs, 0.0)]
    imgs += [
        (ndimage.gaussian_filter(fr[i].astype(np.float32), 0.8), None) for i in idx
    ]
    imgs += [
        (ndimage.gaussian_filter(fr[ev["hold"]].mean(0).astype(np.float32), 0.8), None)
    ]
    q0 = [ref["q"] * f for f in fracs] + [ref["q"]]
    info = {}
    sl, qs, _, rms, npts = F.joint_refine(
        imgs,
        ref["slab"],
        ref["kind"],
        ref["frame_of"],
        K,
        q0,
        fit_psi=False,
        half=6.0,
        iters=3,
        info=info,
        t_prior=T_PRIOR * ref["scale"] if T_PRIOR else None,
    )
    W, H = sl.xb - sl.xa, sl.zb - sl.za
    w0 = ref["slab"].xb - ref["slab"].xa
    h0_ = ref["slab"].zb - ref["slab"].za
    if not (0.5 * w0 < W < 2 * w0 and 0.5 * h0_ < H < 2 * h0_):
        return 9.0, npts, qs, 0, None  # the fit ran away
    return rms, npts, qs, info.get("inliers", 0), sl


def _depth_from_side(Cs, ref, K, scale):
    """Carcass depth from the back edge of the camera-facing side panel."""
    T, C_U = ref["frame_of"](ref["psi"])
    sl = ref["slab"]
    if C_U[0] < sl.xa:
        xs = sl.xa
    elif C_U[0] > sl.xb:
        xs = sl.xb
    else:
        return None
    za, zb = sl.za, sl.zb
    ys = -sl.t - np.arange(0.15 * scale, 1.6 * scale, scale / 500)
    st = []
    for y in ys:
        s2 = F.edges.clip_segment(T, K, np.array([[xs, y, za], [xs, y, zb]]), Cs.shape)
        st.append(F.line_strength(Cs, s2) if s2 is not None else 0.0)
    st = np.array(st)
    if not st.size or st.max() <= 0:
        return None
    j = int(np.argmax(st))
    yb = float(ys[j])
    # sub-sample: median edge offset along the best line, mapped back to y
    s2 = F.edges.clip_segment(T, K, np.array([[xs, yb, za], [xs, yb, zb]]), Cs.shape)
    r = (
        F.edge_offsets(Cs, s2[0], s2[1], step=2.0, half=4.0, trim=3.0)
        if s2 is not None
        else None
    )
    if r is not None and np.isfinite(r[1]).sum() > 5:
        off = float(np.nanmedian(r[1]))
        zm = 0.5 * (za + zb)
        uv, _ = F.edges.project(
            T, K, np.array([[xs, yb, zm], [xs, yb - 0.01 * scale, zm]])
        )
        dpx = (uv[1] - uv[0]) @ r[2]
        if abs(dpx) > 1e-6:
            yb += off / dpx * (-0.01 * scale)
    srt = np.sort(st)[::-1]
    second = float(srt[min(len(srt) - 1, 10)])
    # peak width (in depth units) as the spread
    half_max = st[j] * 0.5
    w = np.nonzero(st >= half_max)[0]
    width = (ys[w.min()] - ys[w.max()]) if len(w) else 0.0
    return {
        "depth": float(-yb),
        "strength": float(st[j]),
        "next": second,
        "peak_width": float(width),
        "side_x": float(xs),
    }


def _pair_evidence(Cs, ref, K, hinge_lo):
    """Does a second front sit beyond the free edge (a two-door pair)?"""
    T, _ = ref["frame_of"](ref["psi"])
    sl = ref["slab"]
    W = sl.xb - sl.xa
    sgn = 1.0 if hinge_lo else -1.0
    x_free = sl.xb if hinge_lo else sl.xa
    x_hinge = sl.xa if hinge_lo else sl.xb

    def vstrength(x):
        s2 = F.edges.clip_segment(
            T, K, np.array([[x, 0, sl.za], [x, 0, sl.zb]]), Cs.shape
        )
        return F.line_strength(Cs, s2) if s2 is not None else 0.0

    def hstrength(x0, x1, z):
        s2 = F.edges.clip_segment(T, K, np.array([[x0, 0, z], [x1, 0, z]]), Cs.shape)
        return F.line_strength(Cs, s2) if s2 is not None else 0.0

    far = max(vstrength(x_free + sgn * W * f) for f in np.linspace(0.85, 1.15, 13))
    own = vstrength(x_hinge)
    top_own = hstrength(sl.xa, sl.xb, sl.zb)
    top_far = hstrength(x_free, x_free + sgn * W, sl.zb)
    bot_own = hstrength(sl.xa, sl.xb, sl.za)
    bot_far = hstrength(x_free, x_free + sgn * W, sl.za)
    score = min(
        far / max(own, 1e-6), (top_far + bot_far) / max(top_own + bot_own, 1e-6)
    )
    return {
        "far_edge": far,
        "hinge_edge": own,
        "top_far": top_far,
        "top_own": top_own,
        "bot_far": bot_far,
        "bot_own": bot_own,
        "pair_score": float(score),
        "pair": bool(score > 0.6),
    }


def _back_panel(fr, ev, Cs, ref, K):
    """Interior seen through the opening: an even, enclosed surface (a back
    panel) rather than the scene behind the unit."""
    T, _ = ref["frame_of"](ref["psi"])
    sl = ref["slab"]
    q = ref["q"]
    Hs = fr[ev["hold"]].mean(0).astype(np.float32)
    P0 = F.slab_polygon(sl, ref["kind"], 0.0, T, K)
    P1 = F.slab_polygon(sl, ref["kind"], q, T, K)
    if P0 is None:
        return None
    H4 = F.block4(Hs)
    C4 = F.block4(Cs)
    m0 = F.poly_mask(H4.shape, [P0])
    m1 = F.poly_mask(H4.shape, [P1]) if P1 is not None else np.zeros_like(m0)
    m0 = ndimage.binary_erosion(m0, iterations=3)
    m1 = ndimage.binary_dilation(m1, iterations=3)
    rev = m0 & ~m1
    if rev.sum() < 30:
        return {"visible": None, "revealed_px": int(rev.sum())}
    ring = ndimage.binary_dilation(m0, iterations=12) & ~ndimage.binary_dilation(
        m0, iterations=4
    )
    inner = H4[rev]
    outer = C4[ring]
    gy, gx = np.gradient(H4)
    tex = float(np.median(np.hypot(gx, gy)[rev]))
    med_in, med_out = float(np.median(inner)), float(np.median(outer))
    changed = float(np.mean(np.abs(H4[rev] - C4[rev]) > 9))
    return {
        "visible": bool(changed > 0.5),
        "interior_median": med_in,
        "surround_median": med_out,
        "interior_texture": tex,
        "revealed_changed": changed,
        "revealed_px": int(rev.sum()),
    }


def _drawer_box(fr, ev, Cs, ref, K):
    """Top edges of drawer-box sides between the carcass front and the
    pulled-out front (held image), against the same lines when closed."""
    T, _C_U = ref["frame_of"](ref["psi"])
    sl = ref["slab"]
    q = ref["q"]
    Hs = ndimage.gaussian_filter(fr[ev["hold"]].mean(0).astype(np.float32), 0.8)
    W = sl.xb - sl.xa
    best = (0.0, 0.0, None)
    for xs in (sl.xa + 0.06 * W, sl.xb - 0.06 * W):
        for z in np.linspace(sl.za, sl.zb, 25):
            seg = np.array([[xs, q - sl.t - 0.02 * q, z], [xs, -sl.t + 0.1 * q, z]])
            s2 = F.edges.clip_segment(T, K, seg, Hs.shape)
            if s2 is None:
                continue
            sh = F.line_strength(Hs, s2)
            sc = F.line_strength(Cs, s2)
            if sh - sc > best[0] - best[1]:
                best = (sh, sc, float(z))
    sh, sc, z = best
    return {
        "present": bool(sh > 8 and sh > 2 * sc),
        "hold_edge": sh,
        "closed_edge": sc,
        "z": z,
    }


def measure_clip(job):
    t0 = time.time()
    rel, K, fj = job["rel"], tuple(job["K"]), job["frame"]
    logs = []

    def log(m):
        logs.append(m)

    fr = LOADER(job["survey"], rel)
    tl = F.timeline(fr)
    Cf = fr[tl["closed"]].mean(0).astype(np.float32)
    Cs = ndimage.gaussian_filter(Cf, 0.8)
    T_cb = F.board_pose(fj)
    sup = F.support(T_cb)
    C = sup["C"]
    res = {
        "rel": rel,
        "family": job["family"],
        "kind_label": job["kind"],
        "mount": sup["mount"],
        "events": [],
        "n_frames": len(fr),
    }
    # the survey names each clip by what moves; a drawer clip may also open a door
    kinds = KINDS_BY_LABEL.get(job["kind"], F.KINDS)
    rois = [
        F.moved_mask(fr[ev["hold"]].mean(0).astype(np.float32), Cf)
        for ev in tl["events"]
    ]
    # one front frame per clip: the union of all held changes reaches lowest
    # on the unit, so its floor point is the best origin for a floor unit
    roi_all = np.any(rois, axis=0) if rois else None
    for e, ev in enumerate(tl["events"]):
        roi = rois[e]
        if roi.sum() < 30:
            continue
        cands, d0 = _frame_candidates(sup, T_cb, K, Cs, roi_all, job["family"])
        scale = d0
        log(f"event {e}: start {ev['start']} hold {ev['hold'][0]}-{ev['hold'][-1]}")
        hyps, _obs_h = _hypotheses(fr, ev, Cf, Cs, cands, T_cb, K, scale, log, kinds)
        if not hyps:
            continue
        top = hyps[0]
        rec = {
            "start": ev["start"],
            "hold": [ev["hold"][0], ev["hold"][-1]],
            "hypotheses": [
                {
                    "frame": h["frame"],
                    "kind": h["kind"],
                    "score": round(h["score"], 4),
                    "iou_hold": round(h["iou_hold"], 4),
                    "q": round(h["q"], 4),
                }
                for h in hyps[:10]
            ],
        }
        # every motion model of the best front frame goes through the swing
        # test: both hinge axes of a door, and a drawer against a door
        per_kind = {}
        for h in hyps:
            if h["frame"] == top["frame"]:
                per_kind.setdefault(h["kind"], h)
        tries = sorted(per_kind.values(), key=lambda h: -h["score"])[:3]
        if top["kind"] in ("door_lo", "door_hi"):
            other = "door_hi" if top["kind"] == "door_lo" else "door_lo"
            if other in per_kind and per_kind[other] not in tries:
                tries.append(per_kind[other])
        refs = []
        for h in tries:
            r = _refine(fr, ev, Cs, h, T_cb, K, C, sup["mount"], scale)
            r["iou"] = h["score"]
            r["frame"] = h["frame"]
            refs.append(r)
            log(
                f"  refine {h['frame']} {r['kind']}: rms {r['rms']:.3f} px over {r['npts']} pts, "
                f"q {r['q']:.4f}, psi {math.degrees(r['psi']):.2f}"
            )
        for r in refs:
            r["swing_rms"], r["swing_support"] = _swing_rms(fr, ev, r, K)
            jr, jn, jq, jin, jsl = _swing_joint(fr, ev, Cs, r, K)
            r["joint_rms"], r["joint_inliers"] = jr, jin
            r["joint_slab"], r["joint_q"] = jsl, float(jq[-1])
            sl = r["slab"]
            log(
                f"  swing {r['frame']} {r['kind']}: median rms {r['swing_rms']:.3f} px, "
                f"edge support {r['swing_support']:.3f}, joint rms {jr:.3f} over {jn} "
                f"inliers {jin} iou {r['iou']:.3f} "
                f"q {np.round(jq, 3).tolist()} slab {np.round(sl.vec(), 3).tolist()}"
            )
        # swing residual: edge samples of the model with no image edge near
        # them (a wrong axis sweeps the front where nothing moved) plus the
        # silhouette disagreement over the swing masks
        # the model chosen explains the most image edges (within 1 px) over
        # closed, swing and hold frames, weighted by its silhouette agreement
        for r in refs:
            r["swing_score"] = r["joint_inliers"] * r["iou"]
            r["swing_miss"] = -r["swing_score"]
        ref = min(refs, key=lambda r: r["swing_miss"])
        if USE_JOINT_GEOMETRY and ref.get("joint_slab") is not None:
            ref = dict(ref, slab=ref["joint_slab"], q=ref["joint_q"])
        is_door = ref["kind"] in ("door_lo", "door_hi")
        vals, rms = _hold_series(fr, ev, ref, K)
        q = float(np.median(vals))
        mad = float(np.median(np.abs(vals - q))) * 1.4826
        sl = ref["slab"]
        rec.update(
            {
                "frame": ref["frame"],
                "kind": ref["kind"],
                "rms_px": round(ref["rms"], 3),
                "npts": ref["npts"],
                "psi_deg": round(math.degrees(ref["psi"]), 3),
                "slab": {"xa": sl.xa, "xb": sl.xb, "za": sl.za, "zb": sl.zb, "t": sl.t},
                "hold_values": [round(float(v), 5) for v in vals],
                "hold_rms_px": [round(float(v), 3) for v in rms],
                "joint_q": ref["q"],
            }
        )
        if ref["kind"] == "drawer":
            dep = _depth_from_side(Cs, ref, K, scale)
            rec["travel"] = q
            rec["travel_sigma"] = mad
            rec["side_depth"] = dep
            rec["drawer_box"] = _drawer_box(fr, ev, Cs, ref, K)
            rec["metric"] = _front_metric(fr, ev, Cs, ref, K)
            log(f"  metric refit: {rec['metric']}")
            if dep:
                # diagnostic only: gauge travel over the gauge side depth
                rec["ratio_side"] = q / dep["depth"]
        else:
            rec["angle_deg"] = math.degrees(q)
            rec["angle_sigma_deg"] = max(math.degrees(mad), 0.05)
            rec["back_panel"] = _back_panel(fr, ev, Cf, ref, K)
        if is_door:
            by = {r["kind"]: r for r in refs if r["kind"] in ("door_lo", "door_hi")}
            rec["hinge_evidence"] = {
                k: {
                    "rms_px": round(r["rms"], 4),
                    "iou": round(r["iou"], 4),
                    "swing_support": round(r["swing_support"], 4),
                    "swing_miss": round(r["swing_miss"], 4),
                    "q_deg": round(math.degrees(r["q"]), 3),
                }
                for k, r in by.items()
            }
            lo = ref["kind"] == "door_lo"
            rec["hinge"] = SIDE_WORDS[0 if lo else 1]
            rec["pair"] = _pair_evidence(Cs, ref, K, lo)
            if len(by) == 2:
                a, b = by["door_lo"]["swing_miss"], by["door_hi"]["swing_miss"]
                rec["hinge_margin"] = round(abs(a - b), 4)
        res["events"].append(rec)
    res["seconds"] = round(time.time() - t0, 2)
    res["log"] = logs
    return res


# ------------------------------------------------------------------ aggregate


def _units_dim(units, folder, key):
    if not units:
        return None
    u = (units.get("units") or {}).get(folder) if isinstance(units, dict) else None
    if not isinstance(u, dict):
        return None
    v = u.get(key) or (u.get("dims") or {}).get(key)
    if isinstance(v, dict):
        v = v.get("value")
    return float(v) if isinstance(v, (int, float)) else None


def _rev(closeup):
    vals = sorted(
        f["value"] for f in ((closeup or {}).get("facts") or {}).get("REV", [])
    )
    return vals[len(vals) // 2] if vals else None


def _run_out(ev, width, depth, rev):
    """Metric run-out of one drawer event, or the reason there is none."""
    m = ev.get("metric")
    if not m:
        return None, "no metric refit"
    if m["at_bound"]:
        return None, f"yaw {m['psi_deg']} deg at the bound"
    if not (width and depth):
        return None, "no unit width or depth in units.json"
    s = m["width"] / (width - (rev or 0.0))
    ratio = m["travel"] / s / depth
    sigma = math.hypot(m["travel_sigma"] / s / depth, ratio * WIDTH_REL)
    return {"scale": s, "ratio": ratio, "sigma": sigma}, None


def aggregate(results, index):
    folders = {c["rel"]: c["folder"] for c in index["clips"]}
    meas = []
    votes = []
    back, boxes = [], []
    for res in results:
        rel = res["rel"]
        for ev in res["events"]:
            if "angle_deg" in ev:
                name = (
                    "FLAP_DEG"
                    if ev["kind"].startswith("flap")
                    else DEG_NAME.get(res["family"])
                )
                if name:
                    meas.append(
                        {
                            "name": name,
                            "value": ev["angle_deg"],
                            "sigma": ev["angle_sigma_deg"],
                            "n": len(ev["hold_values"]),
                            "clip": rel,
                        }
                    )
                if ev.get("back_panel") and ev["back_panel"].get("visible") is not None:
                    back.append(ev["back_panel"]["visible"])
            if ev["kind"] in ("door_lo", "door_hi"):
                votes.append(
                    {
                        "clip": rel,
                        "folder": folders.get(rel),
                        "side": ev["hinge"],
                        "pair": ev["pair"]["pair"],
                        "margin": ev.get("hinge_margin"),
                    }
                )
            if ev["kind"] == "drawer":
                if ev.get("ratio") is not None:
                    meas.append(
                        {
                            "name": "RUNNER_EXT",
                            "value": ev["ratio"],
                            "sigma": ev["ratio_sigma"],
                            "n": len(ev["hold_values"]),
                            "clip": rel,
                        }
                    )
                boxes.append(ev["drawer_box"]["present"])
    values = {}
    resolved = {}
    for name in (
        "BASE_DOOR_DEG",
        "WALL_DOOR_DEG",
        "TALL_DOOR_DEG",
        "FLAP_DEG",
        "RUNNER_EXT",
    ):
        ms = [m for m in meas if m["name"] == name]
        resolved[name] = bool(ms)
        if name == "RUNNER_EXT" and ms:
            # every drawer clip measures the same runners: a spread means a bad fit
            spread = max(m["value"] for m in ms) - min(m["value"] for m in ms)
            resolved[name] = spread <= RUN_AGREE
            for m in ms:
                m["resolvable"] = resolved[name]
        if ms:
            w = np.array([1.0 / max(m["sigma"] or 1.0, 1e-4) ** 2 for m in ms])
            v = np.array([m["value"] for m in ms])
            values[name] = float((w * v).sum() / w.sum())
    singles = [v for v in votes if not v["pair"]]
    sides = [v["side"] for v in singles]
    hinge = None
    if sides:
        hinge = max(set(sides), key=sides.count)
    single = {
        "value": hinge,
        "votes": votes,
        "n_single": len(singles),
        "agree": bool(sides) and len(set(sides)) == 1,
    }
    presence = {
        "back_panel": (sum(back) * 2 > len(back)) if back else None,
        "back_panel_votes": back,
        "drawer_box": (sum(boxes) * 2 > len(boxes)) if boxes else None,
        "drawer_box_votes": boxes,
    }
    return meas, values, single, presence, resolved


def run(ctx):
    idx = ctx.index
    frames = ctx.get("frames")["clips"]
    try:
        units = ctx.get("units")
    except KeyError:
        units = None
        ctx.log("clips: units.json missing, no drawer run-out")
    try:
        rev = _rev(ctx.get("closeup"))
    except KeyError:
        rev = None
    if rev is None:
        ctx.log(
            "clips: no REV in closeup.json, drawer front width taken as the unit width"
        )
    part = ctx.work / "clips.partial.json"
    done = {}
    if part.exists():
        done = json.loads(part.read_text())
    jobs = []
    for c in idx["clips"]:
        rel = c["rel"]
        if rel in done or rel not in frames:
            continue
        jobs.append(
            {
                "survey": str(ctx.survey),
                "rel": rel,
                "K": list(io.K_of(idx, rel)),
                "frame": frames[rel],
                "family": c.get("family"),
                "kind": c.get("kind"),
            }
        )
    # longest clips first so the two workers finish together
    jobs.sort(
        key=lambda j: -next(c["seconds"] for c in idx["clips"] if c["rel"] == j["rel"])
    )
    it = (
        ctx.pool.imap_unordered(measure_clip, jobs)
        if ctx.pool
        else map(measure_clip, jobs)
    )
    for res in it:
        done[res["rel"]] = res
        part.write_text(json.dumps(done))
        for line in res["log"]:
            ctx.log(f"clips {res['rel']}: {line}")
        ctx.log(f"clips: {res['rel']} done in {res['seconds']} s")
    results = [done[c["rel"]] for c in idx["clips"] if c["rel"] in done]
    for res in results:
        folder = next(c["folder"] for c in idx["clips"] if c["rel"] == res["rel"])
        width = _units_dim(units, folder, "width")
        depth = _units_dim(units, folder, "depth")
        for ev in res["events"]:
            if ev["kind"] != "drawer":
                continue
            ev.pop("ratio", None)
            ev["units_width"], ev["units_depth"] = width, depth
            r, why = _run_out(ev, width, depth, rev)
            if r is None:
                ctx.log(f"clips {res['rel']}: no drawer run-out ({why})")
                continue
            ev["ratio"], ev["ratio_sigma"], ev["metric_scale"] = (
                r["ratio"],
                r["sigma"],
                r["scale"],
            )
            ctx.log(
                f"clips {res['rel']}: drawer run-out {r['ratio']:.4f} "
                f"(gauge scale {r['scale']:.4f})"
            )
    meas, values, single, presence, resolved = aggregate(results, idx)
    return {
        "clips": {r["rel"]: r for r in results},
        "measurements": meas,
        "values": values,
        "values_resolved": resolved,
        "single_hinge": single,
        "presence": presence,
    }
