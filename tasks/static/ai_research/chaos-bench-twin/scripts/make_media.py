"""Render the bench footage into environment/resources/clips/ (author-only).

usage:
    python scripts/make_media.py [--jobs 10]          render all clips, rewrite the manifest
    python scripts/make_media.py --preview DIR        write a few PNG frames of clip 0 to DIR
    python scripts/make_media.py --check              compare the clips on disk with the manifest

The clips are the 10 seed-7 starting states of common/truth.py, 8 s each, rolled out with the true
bench and drawn by a numpy rasteriser: two solid orange bars (pivot to elbow 1.0 m, elbow to tip
0.8 m) with dark axle caps, swinging in a plane LINK_Z in front of a light back plate that carries a
black and white checkerboard (SQUARE m squares, BOARD_COLS x BOARD_ROWS) centred on the pivot. A fixed pinhole camera looks
at the bench from the right and slightly above (no lens distortion, principal point at the image
centre). Each frame averages NSUB sub-frames spread evenly over a 1/60 s shutter centred on the frame
time, so frame k shows the bench around t = k / 30 s; the sub-frame states come from the same RK4
substeps as the true rollout, advanced by the remaining fraction of a substep. Gaussian sensor noise
is added before H.264 encoding (yuv420p, CRF, bitexact flags, one thread), so a rerun writes the same
bytes with the same ffmpeg build.
"""

from __future__ import annotations

import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse
import hashlib
import json
import subprocess
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "common"))

import stopdp
import truth

CLIPS = TASK / "environment" / "resources" / "clips"
MANIFEST = TASK / "scripts" / "media_manifest.json"

W, H = 640, 480
FPS = 30
SHUTTER = 1 / 60
NSUB = 16
NOISE = 2.5  # sensor noise, 8-bit counts
CRF = 20

# scene (m): board plane z = 0, x right, y up, z toward the camera; pivot at (0, 0, LINK_Z)
SQUARE = 0.15
BOARD_COLS, BOARD_ROWS = 8, 6
BOARD_MARGIN = 0.04
LINK_Z = 0.04
W1, W2 = 0.05, 0.04  # bar widths
AXLE1, AXLE2 = 0.022, 0.016  # axle cap radii at the pivot and the elbow
COL_LINK = np.array([196.0, 88.0, 42.0])
COL_AXLE = np.array([46.0, 46.0, 52.0])
COL_PLATE = np.array([176.0, 174.0, 166.0])
COL_DARK = np.array([26.0, 26.0, 30.0])
COL_LIGHT = np.array([234.0, 233.0, 228.0])

# camera: looks at TARGET from distance DIST, azimuth AZ to the right, elevation EL above
TARGET = np.array([0.0, 0.14, 0.0])
DIST = 6.0
AZ, EL = np.radians(22.0), np.radians(9.0)
FOCAL = 700.0


def camera():
    """K (3x3), R (3x3, world -> camera), C (3,) camera centre. Camera axes: x right, y down, z forward."""
    c = TARGET + DIST * np.array(
        [np.cos(EL) * np.sin(AZ), np.sin(EL), np.cos(EL) * np.cos(AZ)]
    )
    fwd = TARGET - c
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0.0, 1.0, 0.0])
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    R = np.stack([right, down, fwd])
    K = np.array([[FOCAL, 0, W / 2], [0, FOCAL, H / 2], [0, 0, 1.0]])
    return K, R, c


def project(K, R, c, X):
    """World points (..., 3) -> pixel coordinates (..., 2) (pixel centres at integer + 0.5)."""
    pc = (np.asarray(X) - c) @ R.T
    uv = pc @ K.T
    return uv[..., :2] / uv[..., 2:3]


def plane_maps(K, R, c, z, ss=1):
    """World (x, y) on the plane at depth z seen through each (sub)pixel centre, and the pixel size there."""
    n = ss
    u = (np.arange(W * n) + 0.5) / n
    v = (np.arange(H * n) + 0.5) / n
    uu, vv = np.meshgrid(u, v)
    rays = (
        np.stack([uu, vv, np.ones_like(uu)], -1) @ np.linalg.inv(K).T @ R
    )  # world directions
    s = (z - c[2]) / rays[..., 2]
    pts = c + rays * s[..., None]
    # metres per pixel: distance along the ray / focal, divided by the obliquity of the plane
    dist = np.linalg.norm(rays * s[..., None], axis=-1)
    cosang = np.abs(rays[..., 2]) / np.linalg.norm(rays, axis=-1)
    size = dist / FOCAL / np.sqrt(cosang)
    return pts[..., 0], pts[..., 1], size


def background(K, R, c):
    """The static scene (back plate with the checkerboard), supersampled 4 x 4."""
    ss = 4
    x, y, _ = plane_maps(K, R, c, 0.0, ss)
    bw, bh = BOARD_COLS * SQUARE, BOARD_ROWS * SQUARE
    img = np.broadcast_to(COL_PLATE, x.shape + (3,)).copy()
    # soft illumination falloff across the plate
    shade = 1.0 + 0.06 * (y / 2.0) - 0.04 * ((x / 2.5) ** 2 + (y / 2.5) ** 2)
    img *= shade[..., None]
    inb = (np.abs(x) <= bw / 2 + BOARD_MARGIN) & (np.abs(y) <= bh / 2 + BOARD_MARGIN)
    img[inb] = COL_LIGHT
    ix = np.floor((x + bw / 2) / SQUARE)
    iy = np.floor((y + bh / 2) / SQUARE)
    sq = (np.abs(x) < bw / 2) & (np.abs(y) < bh / 2)
    dark = sq & ((ix + iy) % 2 == 0)
    img[dark] = COL_DARK
    img = img.reshape(H, ss, W, ss, 3).mean((1, 3))
    return img


def board_corners():
    """World coordinates (x, y, 0) of the inner corners, row-major from the top-left."""
    bw, bh = BOARD_COLS * SQUARE, BOARD_ROWS * SQUARE
    xs = -bw / 2 + SQUARE * np.arange(1, BOARD_COLS)
    ys = bh / 2 - SQUARE * np.arange(1, BOARD_ROWS)
    gx, gy = np.meshgrid(xs, ys)
    return np.stack([gx, gy, np.zeros_like(gx)], -1).reshape(-1, 3)


def clip_samples(q0, w0, nframes):
    """True frame angles (nframes, 2) and sub-frame angles (nframes, NSUB, 2) of one clip.

    Mirrors stopdp.simulate step for step (so the frame angles equal truth.rollout), keeping every
    240 Hz substep state, then advances the substep state just before each sub-frame time by the rest
    of the interval."""
    P = stopdp.broadcast_params(tuple(truth.TRUE), 1)
    x, mode = stopdp.project([q0[None, 0], q0[None, 1], w0[None, 0], w0[None, 1]], P)
    sub_x = [np.array([v[0] for v in x])]
    sub_m = [int(mode[0])]
    for _ in range(nframes):  # one frame past the end covers the last frame's shutter
        for _ in range(stopdp.SUB):
            x, mode = stopdp.advance(x, mode, P, stopdp.DT)
            sub_x.append(np.array([v[0] for v in x]))
            sub_m.append(int(mode[0]))
    sub_x = np.array(sub_x)
    sub_m = np.array(sub_m)
    frames = sub_x[:: stopdp.SUB][:nframes, :2]
    k = np.arange(nframes)[:, None]
    t = k / FPS + SHUTTER * ((np.arange(NSUB)[None, :] + 0.5) / NSUB - 0.5)
    t = np.clip(t, 0.0, None).ravel()
    j = np.minimum(np.floor(t / stopdp.DT + 1e-9).astype(int), len(sub_x) - 1)
    rest = t - j * stopdp.DT
    xs = sub_x[j]
    n = len(t)
    Pn = stopdp.broadcast_params(tuple(truth.TRUE), n)
    xa, _ = stopdp.advance([xs[:, i].copy() for i in range(4)], sub_m[j], Pn, rest)
    samples = np.stack([xa[0], xa[1]], -1).reshape(nframes, NSUB, 2)
    return frames, samples


def link_points(q):
    """Pivot, elbow and tip (x, y) in the link plane for angles q (..., 2)."""
    q1, q12 = q[..., 0], q[..., 0] + q[..., 1]
    piv = np.zeros(q.shape[:-1] + (2,))
    elb = truth.L1 * np.stack([np.sin(q1), -np.cos(q1)], -1)
    tip = elb + truth.L2 * np.stack([np.sin(q12), -np.cos(q12)], -1)
    return piv, elb, tip


def seg_dist(px, py, a, b):
    abx, aby = b[0] - a[0], b[1] - a[1]
    t = ((px - a[0]) * abx + (py - a[1]) * aby) / (abx * abx + aby * aby)
    t = np.clip(t, 0.0, 1.0)
    return np.hypot(px - a[0] - t * abx, py - a[1] - t * aby)


class Renderer:
    def __init__(self):
        self.K, self.R, self.c = camera()
        self.bg = background(self.K, self.R, self.c)
        self.px, self.py, self.size = plane_maps(self.K, self.R, self.c, LINK_Z)
        # the region the bench can reach: everything within 1.9 m of the pivot
        reach = np.hypot(self.px, self.py) <= truth.L1 + truth.L2 + 0.1
        rows, cols = np.nonzero(reach)
        self.r0, self.r1 = rows.min(), rows.max() + 1
        self.c0, self.c1 = cols.min(), cols.max() + 1

    def frame(self, samples):
        """Average of the composited sub-frames (float image H x W x 3) for sub-frame angles (NSUB, 2)."""
        piv, elb, tip = link_points(np.asarray(samples))
        pts = np.concatenate([piv, elb, tip]).reshape(-1, 2)
        uv = project(
            self.K, self.R, self.c, np.column_stack([pts, np.full(len(pts), LINK_Z)])
        )
        pad = 14
        r0 = max(self.r0, int(np.floor(uv[:, 1].min())) - pad)
        r1 = min(self.r1, int(np.ceil(uv[:, 1].max())) + pad)
        c0 = max(self.c0, int(np.floor(uv[:, 0].min())) - pad)
        c1 = min(self.c1, int(np.ceil(uv[:, 0].max())) + pad)
        sl = (slice(r0, r1), slice(c0, c1))
        px, py, size = self.px[sl], self.py[sl], self.size[sl]
        bg = self.bg[sl]
        acc = np.zeros_like(bg)
        for q in samples:
            piv, elb, tip = link_points(q)
            img = bg.copy()
            for a, b, rad, col in (
                (piv, elb, W1 / 2, COL_LINK),
                (elb, tip, W2 / 2, COL_LINK),
                (elb, elb, AXLE2, COL_AXLE),
                (piv, piv, AXLE1, COL_AXLE),
            ):
                if a is b:
                    d = np.hypot(px - a[0], py - a[1])
                else:
                    d = seg_dist(px, py, a, b)
                cov = np.clip(0.5 + (rad - d) / size, 0.0, 1.0)
                img += cov[..., None] * (col - img)
            acc += img
        out = self.bg.copy()
        out[sl] = acc / len(samples)
        return out


def ffmpeg_exe():
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def encode(frames_u8, out: Path):
    cmd = [
        ffmpeg_exe(), "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-c:v", "libx264", "-preset", "slow", "-crf", str(CRF), "-pix_fmt", "yuv420p",
        "-threads", "1", "-movflags", "+faststart", "-map_metadata", "-1",
        "-fflags", "+bitexact", "-flags:v", "+bitexact", str(out),
    ]  # fmt: skip
    subprocess.run(cmd, input=frames_u8.tobytes(), check=True)


def render_clip(i: int, out_dir: Path) -> str:
    q0, w0 = truth.clip_states()
    nframes = truth.CLIP_SECONDS * FPS
    _, samples = clip_samples(q0[i], w0[i], nframes)
    rnd = Renderer()
    rng = np.random.default_rng(1000 + i)
    frames = np.empty((nframes, H, W, 3), np.uint8)
    for k in range(nframes):
        img = rnd.frame(samples[k]) + rng.normal(0.0, NOISE, (H, W, 3))
        frames[k] = np.clip(np.rint(img), 0, 255).astype(np.uint8)
    out = out_dir / f"clip_{i:02d}.mp4"
    encode(frames, out)
    return out.name


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--preview")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if args.check:
        man = json.loads(MANIFEST.read_text())
        disk = {p.name: sha256(p) for p in sorted(CLIPS.glob("*.mp4"))}
        ok = disk == man["clips"]
        print("clips match the manifest" if ok else "clips differ from the manifest")
        return 0 if ok else 1
    if args.preview:
        from PIL import Image

        out = Path(args.preview)
        out.mkdir(parents=True, exist_ok=True)
        q0, w0 = truth.clip_states()
        _, samples = clip_samples(q0[0], w0[0], 60)
        rnd = Renderer()
        rng = np.random.default_rng(0)
        for k in (0, 15, 30, 45):
            img = rnd.frame(samples[k]) + rng.normal(0.0, NOISE, (H, W, 3))
            Image.fromarray(np.clip(np.rint(img), 0, 255).astype(np.uint8)).save(
                out / f"f{k:03d}.png"
            )
        print("preview in", out)
        return 0
    CLIPS.mkdir(parents=True, exist_ok=True)
    for p in CLIPS.glob("*.mp4"):
        p.unlink()
    with Pool(args.jobs) as pool:
        names = pool.starmap(render_clip, [(i, CLIPS) for i in range(truth.N_CLIPS)])
    man = {"clips": {n: sha256(CLIPS / n) for n in sorted(names)}}
    MANIFEST.write_text(json.dumps(man, indent=1) + "\n")
    print(
        "wrote",
        len(names),
        "clips",
        sum((CLIPS / n).stat().st_size for n in names),
        "bytes",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
