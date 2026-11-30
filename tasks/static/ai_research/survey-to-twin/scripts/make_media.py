"""Render the survey media into environment/resources/survey/ (author-only).

usage:
    python scripts/make_media.py [--jobs 10] [--only GROUP ...]
    python scripts/make_media.py --preview 4 --out DIR [--only GROUP ...]
    python scripts/make_media.py --check
    python scripts/make_media.py --seed-offset N --out DIR [--preview S] [--only ...]

Groups: units, clips, practice, kitchen. The practice group renders the
earlier-job bedside table into earlier_job/. Text files (units.md,
kitchen/notes.md, kitchen/plan.png, exif.json, earlier_job/*.json) are written
on every full or partial run.

Everything is deterministic. Cameras come from scenes.unit_photos and
scenes.kitchen_cams with the same seeds that scripts/audit_visibility.py uses,
so the audited views are the rendered ones; blur and noise come from seeds
derived from the output path, never from run order. A shot or clip that
was renamed after it was rendered keeps its old path as "noise_key", so a
re-render still gives the shipped bytes. A full run rewrites
scripts/media_manifest.json (sha256 per file); --check recomputes the text
files and the expected file list without rendering, compares them and the
hashes of the files on disk with that manifest, and runs the visibility audit.

--preview S renders every selected shot at 1/S size without supersampling
into --out, for checking framing; it writes no manifest.

--seed-offset N (dev only) adds N to every camera, light, blur and noise seed,
so the same scenes are shot from fresh hand-held positions. It needs --out and
never writes to environment/.
"""

from __future__ import annotations

import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse
import hashlib
import io
import itertools
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
import zlib
from dataclasses import replace
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "common"))
sys.path.insert(0, str(TASK / "scripts"))

import maker
import render
import scenes

SURVEY = TASK / "environment" / "resources" / "survey"
MANIFEST = TASK / "scripts" / "media_manifest.json"
GROUPS = ("units", "clips", "practice", "kitchen")

SS = 2  # supersampling for stills
FRAME_SS = 2  # supersampling for clip frames
JPEG_Q = 85
STILL_NOISE = 0.015
STILL_BLUR = (0.6, 1.0)  # Gaussian sigma in px, drawn per photo
FRAME_NOISE = 0.008
FRAME_BLUR = 0.6
FIRST_IMG = 3107  # phone-style photo numbering starts here
CRF = 23


def _seed(text: str) -> int:
    return (zlib.crc32(text.encode()) + scenes.SEED_OFFSET) & 0x7FFFFFFF


def _rng(*key):
    return np.random.default_rng([scenes.SEED_V2 + scenes.SEED_OFFSET, *key])


# ================================================================ shot plan


def unit_shots():
    ids = scenes.unit_ids()
    shots = []
    n = FIRST_IMG
    # shoot the units in a seeded random order, so the photo numbers do not
    # follow the size order of UNITS around each rule switch
    order = _rng(99).permutation(len(scenes.UNITS))
    for k in (int(i) for i in order):
        u = scenes.UNITS[k]
        rng = _rng(100 + k)
        photos = scenes.unit_photos(u, rng)
        light = scenes.light(rng)
        scenes.assert_targets_visible(
            [(f"{u['code']} {v}", c, t) for v, c, t in photos], scenes.showroom_scene(u)
        )
        for view, cam, target in photos:
            rel = f"units/{ids[u['code']]}/IMG_{n:04d}.jpg"
            n += 1
            shots.append(
                {
                    "rel": rel,
                    "group": "units",
                    "unit": u["code"],
                    "view": view,
                    "boxes": scenes.showroom_scene(u, None, target),
                    "cam": cam,
                    "light": light,
                    "seed": 7 + k + scenes.SEED_OFFSET,
                    "pose": False,
                }
            )
        n += 2  # a couple of discarded frames between units, as on a phone
    return shots


def practice_shots():
    rng = _rng(700)
    boxes = scenes.practice_scene()
    light = scenes.light(rng)
    return [
        {
            "rel": f"earlier_job/IMG_{2950 + i:04d}.jpg",
            "noise_key": f"practice/IMG_{2950 + i:04d}.jpg",
            "group": "practice",
            "unit": "practice",
            "view": f"practice{i}",
            "boxes": boxes,
            "cam": c,
            "light": light,
            "seed": 3 + scenes.SEED_OFFSET,
            "pose": True,
        }
        for i, c in enumerate(scenes.practice_cams(rng))
    ]


def kitchen_shots():
    rng = _rng(7)
    boxes = scenes.kitchen_scene()
    return [
        {
            "rel": f"kitchen/IMG_{4410 + 3 * i:04d}.jpg",
            "group": "kitchen",
            "unit": "kitchen",
            "view": f"k{i}",
            "boxes": boxes,
            "cam": c,
            "light": scenes.KITCHEN_LIGHT,
            "seed": 5 + scenes.SEED_OFFSET,
            "pose": False,
        }
        for i, c in enumerate(scenes.kitchen_cams(rng))
    ]


# file label of a clip whose scene id does not end in what moves; the old
# name stays the noise key so the shipped frames re-render byte for byte
CLIP_LABEL = {"base_drawer_shallow": "drawer"}
CLIP_NOISE_KEY = {"base_drawer_shallow": "clips/u_e2a214_shallow.mp4"}


def clip_specs():
    ids = scenes.unit_ids()
    out = []
    for spec in scenes.CLIPS:
        u = scenes.unit_by_code(spec["unit"])
        k = scenes.UNITS.index(u)
        rng = _rng(100 + k)
        scenes.unit_photos(u, rng)
        light = scenes.light(rng)  # same light as the unit's photos
        label = CLIP_LABEL.get(spec["id"], spec["id"].split("_")[-1])
        c = {
            "spec": spec,
            "unit": u,
            "light": light,
            "seed": 7 + k + scenes.SEED_OFFSET,
            "mp4": f"clips/{ids[u['code']]}_{label}.mp4",
        }
        if spec["id"] in CLIP_NOISE_KEY:
            c["noise_key"] = CLIP_NOISE_KEY[spec["id"]]
        out.append(c)
    return out


def clip_frames(c):
    spec, u = c["spec"], c["unit"]
    cam = scenes.clip_camera(spec)
    n = round(spec["fps"] * spec["seconds"])
    frames = []
    for i in range(n):
        t = i / spec["fps"]
        frames.append(
            {
                "i": i,
                "clip": c["mp4"],
                "noise_key": c.get("noise_key", c["mp4"]),
                "boxes": scenes.showroom_scene(
                    u, scenes.clip_state(spec, t), scenes.clip_target(spec)
                ),
                "cam": cam,
                "light": c["light"],
                "seed": c["seed"],
            }
        )
    return frames


# ================================================================ workers


def _render_still(s):
    cam = s["cam"]
    ss = s.get("ss", SS)
    w, h = cam.width, cam.height
    img, _ = render.render(
        s["boxes"],
        replace(cam, width=w * ss, height=h * ss),
        s["light"],
        seed=s["seed"],
    )
    if ss > 1:
        img = img.reshape(h, ss, w, ss, 3).mean(axis=(1, 3))
    rng = np.random.default_rng(_seed(s.get("noise_key", s["rel"])))
    im = render.finish(
        img, rng, noise=STILL_NOISE, blur=float(rng.uniform(*STILL_BLUR))
    )
    out = Path(s["out"]) / s["rel"]
    out.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=JPEG_Q, optimize=True)
    out.write_bytes(with_exif(buf.getvalue(), s))
    return s["rel"]


# Each survey was shot on one phone through the survey app, which corrects lens
# distortion, saves a 1600 x 1200 JPEG and names it IMG_####: (make, model,
# f-number, lens focal length in mm, 35 mm equivalent of the lens at 1x, app
# version). Shots framed tighter than the lens carry a digital zoom ratio.
PHONES = {
    "units": ("samsung", "SM-S911B", 1.8, 6.3, 24, "FitSurvey 4.2.1"),
    "kitchen": ("samsung", "SM-S908B", 1.8, 6.4, 23, "FitSurvey 4.2.1"),
    "practice": ("Google", "Pixel 6", 1.85, 6.81, 25, "FitSurvey 3.9.0"),
}
SURVEY_DAY = {"units": "2026-10-14", "kitchen": "2026-10-21", "practice": "2025-06-03"}
# local start of each session; UK summer time on all three days
SESSION_START = {"units": (10, 12), "kitchen": (9, 41), "practice": (15, 23)}
UTC_OFFSET = "+01:00"


def _film_clips(unit_clips, t, rng):
    """Stamp the clips filmed after a unit's photos; return the time after them."""
    import datetime as dt

    for c in unit_clips:
        t += dt.timedelta(seconds=int(rng.integers(20, 45)))
        utc = t - dt.timedelta(hours=1)
        c["when_utc"] = utc.strftime("%Y-%m-%dT%H:%M:%S.000000Z")
        t += dt.timedelta(seconds=math.ceil(c["spec"]["seconds"]))
    return t


def timetable(shots, clips):
    """Set s["when"] (local time) on every still and c["when_utc"] on every clip.

    Times follow the photo numbers through one session per survey: seconds
    between shots of one unit, a minute or few between units, and a clip
    filmed right after the photos of its unit. Seeded, so reruns agree.
    """
    import datetime as dt

    clip_after = {}
    for c in clips:
        clip_after.setdefault(c["unit"]["code"], []).append(c)
    for group, (hh, mm) in SESSION_START.items():
        rng = _rng(900 + GROUPS.index(group))
        day = dt.datetime.fromisoformat(SURVEY_DAY[group])
        t = day + dt.timedelta(hours=hh, minutes=mm, seconds=int(rng.integers(0, 60)))
        gs = sorted(
            (s for s in shots if s["group"] == group),
            key=lambda s: int(Path(s["rel"]).stem.split("_")[-1]),
        )
        gap = {"units": (9, 36), "kitchen": (25, 80), "practice": (40, 95)}[group]
        for prev, s in zip([None] + gs[:-1], gs):
            if prev is not None and group == "units" and s["unit"] != prev["unit"]:
                t = _film_clips(clip_after.get(prev["unit"], []), t, rng)
                t += dt.timedelta(seconds=int(rng.integers(70, 200)))
            elif prev is not None:
                t += dt.timedelta(seconds=int(rng.integers(*gap)))
            s["when"] = t.strftime("%Y:%m:%d %H:%M:%S")
        if group == "units":
            t = _film_clips(clip_after.get(gs[-1]["unit"], []), t, rng)
    for c in clips:
        if "when_utc" not in c:
            raise ValueError(f"no time for clip {c['mp4']}")


def exif_block(s) -> bytes:
    """The EXIF segment payload a phone would write for still `s`."""
    from fractions import Fraction

    from PIL.TiffImagePlugin import IFDRational

    cam, group = s["cam"], s["group"]
    make, model, fnum, lens_mm, native35, app = PHONES[group]
    when = s["when"]
    rng = np.random.default_rng(_seed("exif:" + s["rel"]))
    iso = int(rng.choice([160, 200, 250, 320, 400]))
    t = Fraction(1, 50 if iso <= 250 else 33)
    ex = Image.Exif()
    ex[0x010F] = make
    ex[0x0110] = model
    ex[0x0112] = 1
    ex[0x0131] = app
    ex[0x0132] = when
    ex[0x011A] = IFDRational(72, 1)
    ex[0x011B] = IFDRational(72, 1)
    ex[0x0128] = 2
    e = ex.get_ifd(0x8769)
    e[0x829A] = IFDRational(t.numerator, t.denominator)
    e[0x829D] = IFDRational(round(fnum * 100), 100)
    e[0x8822] = 2
    e[0x8827] = iso
    e[0x9000] = b"0232"
    e[0x9003] = when
    e[0x9004] = when
    e[0x9010] = UTC_OFFSET
    e[0x9011] = UTC_OFFSET
    e[0x9012] = UTC_OFFSET
    e[0x9204] = IFDRational(0, 10)
    e[0x9207] = 2
    e[0x9209] = 16
    e[0x920A] = IFDRational(round(lens_mm * 100), 100)
    e[0xA001] = 1
    e[0xA002] = int(cam.width)
    e[0xA003] = int(cam.height)
    e[0xA402] = 0
    e[0xA403] = 0
    e[0xA404] = IFDRational(round(max(cam.f35 / native35, 1.0) * 100), 100)
    e[0xA405] = round(cam.f35)
    e[0xA406] = 0
    return b"Exif\x00\x00" + ex.tobytes()


def with_exif(jpeg: bytes, s) -> bytes:
    """Insert the EXIF segment after the JFIF header. The image data is unchanged."""
    payload = exif_block(s)
    seg = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
    assert jpeg[:4] == b"\xff\xd8\xff\xe0"
    pos = 4 + int.from_bytes(jpeg[4:6], "big")
    return jpeg[:pos] + seg + jpeg[pos:]


def _render_frame(f):
    cam, ss = f["cam"], FRAME_SS
    w, h = cam.width, cam.height
    img, _ = render.render(
        f["boxes"],
        replace(cam, width=w * ss, height=h * ss),
        f["light"],
        seed=f["seed"],
    )
    if ss > 1:
        img = img.reshape(h, ss, w, ss, 3).mean(axis=(1, 3))
    rng = np.random.default_rng(_seed(f["noise_key"]) + f["i"])
    im = render.finish(img, rng, exposure=1.0, noise=FRAME_NOISE, blur=FRAME_BLUR)
    p = Path(f["dir"]) / f"{f['i']:04d}.png"
    im.save(p)
    return f["clip"], f["i"]


def ffmpeg_exe():
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def encode_clip(frames_dir: Path, out: Path, fps: int, when_utc: str):
    out.parent.mkdir(parents=True, exist_ok=True)
    raw = out.with_suffix(".raw.mp4")
    cmd = [
        ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-framerate",
        str(fps),
        "-i",
        str(frames_dir / "%04d.png"),
        "-c:v",
        "libx264",
        "-preset",
        "slow",
        "-crf",
        str(CRF),
        "-pix_fmt",
        "yuv420p",
        "-threads",
        "1",
        "-movflags",
        "+faststart",
        "-map_metadata",
        "-1",
        "-fflags",
        "+bitexact",
        "-flags:v",
        "+bitexact",
        str(raw),
    ]
    subprocess.run(cmd, check=True)
    tag_clip(raw, out, when_utc)
    raw.unlink()


def tag_clip(src: Path, out: Path, when_utc: str):
    """Copy the H.264 stream into a fresh MP4 the way the survey app saves it.

    Stream copy: the encoder's SEI notes are dropped (they do not change the
    decoded frames), the container gets the recording time and a handler name.
    """
    cmd = [
        ffmpeg_exe(),
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-map",
        "0:v",
        "-c",
        "copy",
        "-bsf:v",
        "filter_units=remove_types=6",
        "-map_metadata",
        "-1",
        "-metadata",
        f"creation_time={when_utc}",
        "-metadata:s:v:0",
        f"creation_time={when_utc}",
        "-metadata:s:v:0",
        "handler_name=VideoHandle",
        "-brand",
        "mp42",
        "-movflags",
        "+faststart",
        "-fflags",
        "+bitexact",
        str(out),
    ]
    subprocess.run(cmd, check=True)


def _font(size, bold=True):
    names = ("DejaVuSans-Bold.ttf",) if bold else ("DejaVuSans.ttf",)
    for name in names:
        p = Path("/usr/share/fonts/truetype/dejavu") / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


# ================================================================ text and plan


def units_md(shots, clips):
    ids = scenes.unit_ids()
    by_folder = {}
    for s in shots:
        by_folder.setdefault(s["rel"].split("/")[1], []).append(s)
    rows = []
    for u in sorted(scenes.UNITS, key=lambda u: ids[u["code"]]):
        n = len(by_folder.get(ids[u["code"]], []))
        rows.append(f"| `{ids[u['code']]}` | `{u['family']}` | {n} |")
    clip_rows = []
    for c in clips:
        spec = c["spec"]
        clip_rows.append(
            f"| `{c['mp4']}` | `{ids[c['unit']['code']]}` | "
            f"{spec['seconds']:g} s at {spec['fps']} fps |"
        )
    return f"""# Showroom survey

Each folder under `units/` holds the photos of one display unit in the maker's
showroom, standing against the same back wall with other display stock on
either side. The table gives the family of each unit. The sale let us
photograph the stock but not measure it.

| Folder | Family | Photos |
|---|---|---|
{chr(10).join(rows)}

## Check mat and card

For scale, the surveyor laid a printed check mat flat on the floor in front of
each unit and left it in the same place for all of that unit's wide photos. It
is thin vinyl with 12 x 9 black and white squares of 50 mm inside a red border
40 mm wide, and a blue tab on one long side at a corner. Close-ups show a
smaller card with 8 x 6 squares of 25 mm inside a 15 mm red border. It lies on
the floor or the worktop, or is taped flat to a front, a side or a back panel.

## Where the units stand

Base and tall cabinets and the bookcase stand on the floor with their backs to
the wall. Wall cabinets are hung on the wall. Worktops lie on two grey trestles
that belong to the showroom. Tables and chairs stand a short way out from the
wall. A stool or a price stand sometimes stands in front of a unit.

In each folder the first photos are wide views from both sides at different
heights, then a close-up near a corner. Cabinets with handles have a close-up
of a handle, and tall cabinets one more close-up higher up. A few folders end
with one more close-up of a detail.

## Clips

Five units were filmed from a fixed position while their fronts were opened
as far as they go, held there for a moment and closed again. A check mat is in
view in every clip, flat on the floor in front of the unit or taped flat to the
back wall near it.

| Clip | Unit folder | Length |
|---|---|---|
{chr(10).join(clip_rows)}

## Camera data

`exif.json` gives, for every photo and clip, the 35 mm equivalent focal length
the camera wrote (the `FocalLengthIn35mmFilm` tag, by the frame diagonal,
rounded to a whole millimetre) and the intrinsics the survey app recorded with
it: the focal length and principal point in pixels for the saved image size.
The survey app corrects lens distortion before saving.
"""


NOTES_MD = """# Fitter's notes: kitchen-dining room

These notes come with the photos in this folder and the plan sketch
`plan.png`.

- Every cabinet, the worktops, the dining table, the chairs and the bookcase
  are from the maker's standard ranges. Appliances, the radiator and other
  fittings are by others.
- Datum: a red cross taped on the floor, marked on the plan. X runs the way
  the arrow on the plan points, Z is up from the finished floor, and Y follows
  for a right-handed frame. The cross is the origin.
- The table and chairs are loose furniture and were photographed where the
  client left them, so some chairs are pulled out and turned.
- All doors, drawers and flaps were closed for the photos.
- The photos were taken by hand from wherever there was room to stand. Camera
  positions were not recorded; the intrinsics are in `exif.json` at the top of
  the survey.
- Five check mats like the showroom one lay flat in the room during the
  photos. The red, green and yellow ones were on the floor, the purple one on
  the wall-A worktop and the teal one on the wall-B worktop. The red one was
  set out from the cross with a tape: the corner by its blue tab is at
  X 1250 mm, Y -365 mm, and the mat lies on the +X, +Y side of that corner
  with its long sides along X. The other four were put down where there was
  room and not measured.
- Order schedule from the original job: wall A has one tall cabinet, four base
  cabinets under one worktop and four wall cabinets; wall B has three base
  cabinets under one worktop; loose are one bookcase, one dining table and
  four chairs.
- The plan is a sketch and is not to scale. Only walls A and B were measured,
  and their lengths are written on it. The corners were not measured either.
  The cross is drawn about where it is.
"""


def _wobbly(d, pts, rng, width=3, fill=(40, 40, 46), amp=1.6):
    """Pencil-like polyline: each segment drawn twice with small perpendicular wobble."""
    for _ in range(2):
        for (x0, y0), (x1, y1) in itertools.pairwise(pts):
            n = max(2, int(math.hypot(x1 - x0, y1 - y0) / 22))
            nx, ny = y1 - y0, x0 - x1
            ln = math.hypot(nx, ny) or 1.0
            nx, ny = nx / ln, ny / ln
            seq = []
            for k in range(n + 1):
                t = k / n
                o = rng.normal(0, amp) if 0 < k < n else rng.normal(0, amp / 2)
                seq.append((x0 + (x1 - x0) * t + nx * o, y0 + (y1 - y0) * t + ny * o))
            d.line(seq, fill=fill, width=width, joint="curve")


def plan_png(path: Path):
    rng = np.random.default_rng([scenes.SEED_V2, 77])
    (x0, x1), (y0, y1) = scenes.ROOM["x"], scenes.ROOM["y"]
    W, H = 1500, 1200
    # a sketch, not a measurement: square corners, the two axes at different
    # scales and the datum cross drawn away from where it is taped, so the
    # plan gives the room's shape and two wall lengths, and the photos the rest
    sx, sy = 215.0, 190.0  # px per metre
    ox, oy = 200, 140
    datum_drawn = (0.45, -0.40)

    def P(x, y):
        return (ox + (x - x0) * sx, oy + (y1 - y) * sy)

    im = Image.new("RGB", (W, H), (247, 244, 234))
    d = ImageDraw.Draw(im)
    for gx in range(0, W, 40):
        d.line([(gx, 0), (gx, H)], fill=(226, 230, 236), width=1)
    for gy in range(0, H, 40):
        d.line([(0, gy), (W, gy)], fill=(226, 230, 236), width=1)
    ink = (38, 40, 52)
    inner = [P(x0, y1), P(x1, y1), P(x1, y0), P(x0, y0), P(x0, y1)]
    _wobbly(d, inner, rng, width=4, fill=ink)
    g = 0.12
    outer = [
        P(x0 - g, y1 + g),
        P(x1 + g, y1 + g),
        P(x1 + g, y0 - g),
        P(x0 - g, y0 - g),
        P(x0 - g, y1 + g),
    ]
    _wobbly(d, outer, rng, width=3, fill=ink)
    f_big, f_mid, f_small = _font(34), _font(28), _font(22, bold=False)

    def dim(a, b, text, horizontal):
        _wobbly(d, [a, b], rng, width=2, fill=ink, amp=0.8)
        for p in (a, b):
            if horizontal:
                _wobbly(d, [(p[0], p[1] - 12), (p[0], p[1] + 12)], rng, 2, ink, 0.5)
            else:
                _wobbly(d, [(p[0] - 12, p[1]), (p[0] + 12, p[1])], rng, 2, ink, 0.5)
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        tw = d.textlength(text, font=f_mid)
        d.rectangle(
            [mx - tw / 2 - 6, my - 18, mx + tw / 2 + 6, my + 18],
            fill=(247, 244, 234),
        )
        d.text((mx - tw / 2, my - 17), text, fill=ink, font=f_mid)

    la = scenes.wall_a_length() * 1000
    lb = scenes.wall_b_length() * 1000
    dim(P(x0, y1 + 0.42), P(x1, y1 + 0.42), f"{la:.0f}", True)
    dim(P(x1 + 0.36, y1), P(x1 + 0.36, y0), f"{lb:.0f}", False)
    for label, (px, py) in (
        ("A", P((x0 + x1) / 2 + 0.9, y1 - 0.25)),
        ("B", P(x1 - 0.25, (y0 + y1) / 2 + 0.5)),
        ("C", P((x0 + x1) / 2 + 0.9, y0 + 0.25)),
        ("D", P(x0 + 0.25, (y0 + y1) / 2 + 0.5)),
    ):
        d.ellipse([px - 24, py - 24, px + 24, py + 24], outline=ink, width=3)
        tw = d.textlength(label, font=f_big)
        d.text((px - tw / 2, py - 20), label, fill=ink, font=f_big)
    red = (178, 34, 30)
    cx, cy = P(*datum_drawn)
    r = 30
    _wobbly(d, [(cx - r, cy), (cx + r, cy)], rng, 4, red, 0.6)
    _wobbly(d, [(cx, cy - r), (cx, cy + r)], rng, 4, red, 0.6)
    d.ellipse([cx - 16, cy - 16, cx + 16, cy + 16], outline=red, width=3)
    ax = cx + 190
    _wobbly(d, [(cx + 36, cy), (ax, cy)], rng, 4, red, 0.6)
    d.polygon([(ax + 22, cy), (ax - 4, cy - 13), (ax - 4, cy + 13)], fill=red)
    d.text((ax + 30, cy - 20), "X", fill=red, font=f_big)
    d.text((cx - 64, cy + 30), "DATUM", fill=red, font=f_mid)
    d.text((40, H - 92), "Kitchen-dining room, plan sketch", fill=ink, font=f_mid)
    d.text(
        (40, H - 52),
        "Not to scale. Inside wall faces in mm, walls A and B only. Z up from floor.",
        fill=ink,
        font=f_small,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, optimize=True)


def _exif(cam):
    px, py = cam.principal_point()
    return {
        "FocalLengthIn35mmFilm": round(cam.f35),
        "FocalLengthPx": round(float(cam.focal_px()), 2),
        "PrincipalPoint": [round(float(px), 2), round(float(py), 2)],
        "ImageSize": [int(cam.width), int(cam.height)],
    }


def exif_json(shots, clips):
    images = {s["rel"]: _exif(s["cam"]) for s in shots}
    for c in clips:
        images[c["mp4"]] = _exif(scenes.clip_camera(c["spec"]))
    return json.dumps(images, indent=1, sort_keys=True) + "\n"


def practice_files(shots):
    parts, joints = maker.build(
        "bedside_table", maker.PRACTICE_PARAMS, scenes.PRACTICE_MATERIALS
    )
    unit = {
        "family": "bedside_table",
        "params": maker.PRACTICE_PARAMS,
        "pose": {
            "xyz": list(scenes.PRACTICE_POSE[0]),
            "yaw": scenes.PRACTICE_POSE[1],
        },
    }
    cams = {}
    for s in shots:
        if s["group"] != "practice":
            continue
        c = s["cam"]
        j = c.to_json()
        px, py = c.principal_point()
        f, r, u = c.basis()
        # world_from_camera: columns are the camera's x (right), y (down) and
        # z (viewing) axes in the photo frame
        R = np.stack([r, -u, f], axis=1)
        cams[s["rel"].split("/")[-1]] = {
            "position_m": [round(float(x), 4) for x in c.pos],
            "rotation_world_from_camera": np.round(R, 6).tolist(),
            "focal_length_px": j["focal_length_px"],
            "principal_point_px": [round(px, 2), round(py, 2)],
            "image_size_px": j["image_size_px"],
        }
    return {
        "earlier_job/unit.json": json.dumps(unit, indent=1) + "\n",
        "earlier_job/parts.json": json.dumps(parts, indent=1) + "\n",
        "earlier_job/joints.json": json.dumps(joints, indent=1) + "\n",
        "earlier_job/cameras.json": json.dumps(cams, indent=1, sort_keys=True) + "\n",
    }


def text_files(shots, clips):
    out = {
        "units.md": units_md([s for s in shots if s["group"] == "units"], clips),
        "kitchen/notes.md": NOTES_MD,
        "exif.json": exif_json(shots, clips),
    }
    out.update(practice_files(shots))
    return out


# ================================================================ driver


def plan_all():
    shots = unit_shots() + practice_shots() + kitchen_shots()
    clips = clip_specs()
    timetable(shots, clips)
    return shots, clips


def expected_files(shots, clips):
    rels = {s["rel"] for s in shots}
    rels |= {c["mp4"] for c in clips}
    rels |= set(text_files(shots, clips))
    rels.add("kitchen/plan.png")
    return sorted(rels)


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_manifest(root: Path):
    files = {
        str(p.relative_to(root)): sha256(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }
    total = sum((root / r).stat().st_size for r in files)
    MANIFEST.write_text(
        json.dumps({"total_bytes": total, "files": files}, indent=1, sort_keys=True)
        + "\n"
    )
    return total


def check() -> int:
    import audit_visibility

    shots, clips = plan_all()
    want = expected_files(shots, clips)
    problems = []
    if not MANIFEST.exists():
        print("missing", MANIFEST)
        return 1
    man = json.loads(MANIFEST.read_text())["files"]
    if sorted(man) != want:
        problems.append(
            f"manifest file list differs from plan: "
            f"extra {sorted(set(man) - set(want))}, missing {sorted(set(want) - set(man))}"
        )
    on_disk = sorted(
        str(p.relative_to(SURVEY)) for p in SURVEY.rglob("*") if p.is_file()
    )
    if on_disk != sorted(man):
        problems.append("files on disk differ from the manifest list")
    for rel, h in man.items():
        p = SURVEY / rel
        if p.exists() and sha256(p) != h:
            problems.append(f"hash mismatch: {rel}")
    for rel, text in text_files(shots, clips).items():
        p = SURVEY / rel
        if not p.exists() or p.read_text() != text:
            problems.append(f"text file stale: {rel}")
    with tempfile.TemporaryDirectory() as td:
        plan_png(Path(td) / "plan.png")
        if (SURVEY / "kitchen/plan.png").exists() and sha256(
            Path(td) / "plan.png"
        ) != sha256(SURVEY / "kitchen/plan.png"):
            problems.append("kitchen/plan.png stale")
    if audit_visibility.main() != 0:
        problems.append("visibility audit failed")
    for p in problems:
        print(p)
    print("media check:", "ok" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument("--only", nargs="*", choices=GROUPS)
    ap.add_argument("--out", type=Path, default=SURVEY)
    ap.add_argument("--preview", type=int, default=0)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--seed-offset", type=int, default=0)
    a = ap.parse_args()
    if a.seed_offset:
        if a.check or a.out.resolve() == SURVEY.resolve():
            ap.error("--seed-offset needs --out outside environment/")
        scenes.SEED_OFFSET = a.seed_offset
    if a.check:
        return check()
    groups = set(a.only or GROUPS)
    full = not a.only and not a.preview and a.out == SURVEY
    out = a.out
    if full and out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    t_start = time.time()
    shots, clips = plan_all()
    if "clips" in groups:
        for c in clips:
            scenes.assert_clip_targets_visible(c["spec"], c["unit"])
    if "kitchen" in groups:
        scenes.assert_kitchen_boards(
            [s["cam"] for s in shots if s["group"] == "kitchen"]
        )
    todo = [dict(s, out=str(out)) for s in shots if s["group"] in groups]
    if a.preview:
        for s in todo:
            s["ss"] = 1
            s["cam"] = replace(
                s["cam"],
                width=s["cam"].width // a.preview,
                height=s["cam"].height // a.preview,
            )
    for s in todo:
        (out / s["rel"]).unlink(missing_ok=True)
    # heaviest first so the pool drains evenly
    todo.sort(key=lambda s: -s["cam"].width * s["cam"].height * len(s["boxes"]))
    with Pool(a.jobs, maxtasksperchild=8) as pool:
        for k, rel in enumerate(pool.imap_unordered(_render_still, todo, chunksize=1)):
            print(
                f"[{time.time() - t_start:6.0f}s] still {k + 1}/{len(todo)} {rel}",
                flush=True,
            )
        if "clips" in groups:
            with tempfile.TemporaryDirectory() as td:
                frames = []
                for c in clips:
                    fdir = Path(td) / c["mp4"].replace("/", "_")
                    fdir.mkdir()
                    c["dir"] = fdir
                    for f in clip_frames(c):
                        f["dir"] = str(fdir)
                        if a.preview:
                            f["cam"] = replace(
                                f["cam"],
                                width=f["cam"].width // a.preview,
                                height=f["cam"].height // a.preview,
                            )
                        frames.append(f)
                for k, _ in enumerate(
                    pool.imap_unordered(_render_frame, frames, chunksize=2)
                ):
                    if k % 50 == 0:
                        print(
                            f"[{time.time() - t_start:6.0f}s] frame {k}/{len(frames)}",
                            flush=True,
                        )
                for c in clips:
                    encode_clip(
                        c["dir"], out / c["mp4"], c["spec"]["fps"], c["when_utc"]
                    )
    for rel, text in text_files(shots, clips).items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    plan_png(out / "kitchen/plan.png")
    elapsed = time.time() - t_start
    if out == SURVEY and not a.preview:
        total = write_manifest(out)
        print(f"manifest: {MANIFEST} ({total / 1e6:.2f} MB)")
    print(f"done in {elapsed:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
