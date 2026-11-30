"""Planar camera pose from target corners (numpy and scipy only).

Camera model: pinhole, fx = fy, principal point (cx, cy), no distortion
(exif.json says the photos are already undistorted). Pixel coordinates are
continuous with pixel centres at +0.5, the same as chequer.py. The camera
frame is x right, y down, z forward.

A pose maps board coordinates to camera coordinates: Xc = R @ Xb + t.

Public API:

    pnp(uv, XY, K, H=None, f_scale=0.5) -> dict | None
        {"R": (3,3), "t": (3,), "rms": px, "kept": n, "inl": bool mask (N,)}
        Homography start, then least_squares with a Huber loss (f_scale px),
        then a 3-sigma cull and a final fit on the kept corners.
        None when fewer than MIN_CORNERS remain or rms > MAX_RMS.
    project(R, t, X, K) -> (N, 2)
    Tm(R, t) -> (4, 4);  inv(T) -> (4, 4)
    rotvec(R) -> (3,);  rotm(v) -> (3, 3)
    cam_centre(R, t) -> (3,)    camera centre in board coordinates
    pose_json(p) / pose_from_json(d)    JSON round trip of a pose dict
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

MIN_CORNERS = 30
MAX_RMS = 0.6  # px; a FULL detection in the dev runs sits near 0.1


def rotvec(R) -> np.ndarray:
    return Rotation.from_matrix(np.asarray(R, float)).as_rotvec()


def rotm(v) -> np.ndarray:
    return Rotation.from_rotvec(np.asarray(v, float)).as_matrix()


def Tm(R, t) -> np.ndarray:
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = t
    return T


def inv(T) -> np.ndarray:
    R, t = T[:3, :3], T[:3, 3]
    return Tm(R.T, -R.T @ t)


def cam_centre(R, t) -> np.ndarray:
    return -np.asarray(R).T @ np.asarray(t)


def _K(K):
    if np.ndim(K) == 2:
        K = np.asarray(K)
        return float(K[0, 0]), float(K[0, 2]), float(K[1, 2])
    fx, cx, cy = K
    return float(fx), float(cx), float(cy)


def project(R, t, X, K) -> np.ndarray:
    fx, cx, cy = _K(K)
    Xc = np.asarray(X, float) @ np.asarray(R).T + np.asarray(t)
    return np.c_[cx + fx * Xc[:, 0] / Xc[:, 2], cy + fx * Xc[:, 1] / Xc[:, 2]]


def _from_h(H, fx, cx, cy):
    K = np.array([[fx, 0, cx], [0, fx, cy], [0, 0, 1.0]])
    Hn = np.linalg.inv(K) @ H
    lam = 1 / np.linalg.norm(Hn[:, 0])
    if Hn[2, 2] * lam < 0:
        lam = -lam
    r1, r2, t = Hn[:, 0] * lam, Hn[:, 1] * lam, Hn[:, 2] * lam
    U, _, Vt = np.linalg.svd(np.c_[r1, r2, np.cross(r1, r2)])
    R = U @ Vt
    if np.linalg.det(R) < 0:
        R = U @ np.diag([1, 1, -1]) @ Vt
    return R, t


def pnp(uv, XY, K, H=None, f_scale=0.5, min_corners=MIN_CORNERS, max_rms=MAX_RMS):
    uv = np.asarray(uv, float)
    XY = np.asarray(XY, float)
    if len(uv) < max(6, min_corners):
        return None
    fx, cx, cy = _K(K)
    XYZ = np.c_[XY[:, :2], np.zeros(len(XY))] if XY.shape[1] == 2 else XY
    if H is None:
        from .chequer import homography

        H = homography(XYZ[:, :2], uv)
    R0, t0 = _from_h(np.asarray(H, float), fx, cx, cy)

    def res(p, X, u):
        Xc = X @ rotm(p[:3]).T + p[3:]
        return np.r_[
            cx + fx * Xc[:, 0] / Xc[:, 2] - u[:, 0],
            cy + fx * Xc[:, 1] / Xc[:, 2] - u[:, 1],
        ]

    p0 = np.r_[rotvec(R0), t0]
    sol = least_squares(
        res, p0, args=(XYZ, uv), loss="huber", f_scale=f_scale, x_scale="jac"
    )
    r = res(sol.x, XYZ, uv).reshape(2, -1)
    e = np.hypot(r[0], r[1])
    keep = e < max(3 * 1.4826 * np.median(e), 0.3)
    if keep.sum() < max(6, min_corners):
        return None
    sol = least_squares(
        res,
        sol.x,
        args=(XYZ[keep], uv[keep]),
        loss="huber",
        f_scale=f_scale,
        x_scale="jac",
    )
    rr = res(sol.x, XYZ[keep], uv[keep])
    rms = float(np.sqrt(np.mean(rr**2)))  # per coordinate, as in the dev gates
    if rms > max_rms:
        return None
    return {
        "R": rotm(sol.x[:3]),
        "t": sol.x[3:].copy(),
        "rms": rms,
        "kept": int(keep.sum()),
        "inl": keep,
    }


def pose_json(p) -> dict:
    return {
        "rvec": [float(v) for v in rotvec(p["R"])],
        "t": [float(v) for v in p["t"]],
        "rms": float(p["rms"]),
        "kept": int(p["kept"]),
    }


def pose_from_json(d) -> dict:
    return {
        "R": rotm(d["rvec"]),
        "t": np.asarray(d["t"], float),
        "rms": d.get("rms"),
        "kept": d.get("kept"),
    }
