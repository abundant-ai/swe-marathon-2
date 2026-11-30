"""Survey reading: units.md, exif.json, kitchen notes, photos and clips.

Everything here reads only the survey directory. `build_index` gathers what
the later stages need into one JSON-ready dict (checkpoint `index.json`):

    {
      "survey": str,
      "units": {folder: {"family": str, "photos": [rel, ...]}},   # photo order
      "clips": [{"rel", "folder", "family", "kind", "seconds", "fps"}],
      "kitchen": {
        "photos": [rel, ...],
        "mats": {colour: {"where": "floor" | "worktop A" | "worktop B"}},
        "datum_mat": {"colour", "tab_corner": [x, y] (m), "side": [sx, sy],
                      "long_axis": "X" | "Y"},
        "schedule": {"A": {family: n}, "B": {...}, "loose": {...}},
        "walls": ["A", "B"],
      },
      "practice": {"photos": [rel, ...]},   # the earlier_job/ photos
      "cams": {rel: {"fx", "cx", "cy", "w", "h", "f35"}},
    }
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
from PIL import Image

NUMBERS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
# schedule wording to family names (longest phrase first)
FAMILY_WORDS = (
    ("tall cabinet", "tall_cabinet"),
    ("base cabinet", "base_cabinet"),
    ("wall cabinet", "wall_cabinet"),
    ("worktop", "worktop"),
    ("bookcase", "shelf_bookcase"),
    ("table", "table"),
    ("chair", "chair"),
)
COLOURS = ("red", "green", "yellow", "purple", "teal", "blue", "orange")


def read_units_md(survey: Path):
    """(folder -> family, [clip rows]) from the two tables in units.md."""
    text = (survey / "units.md").read_text()
    family, clips = {}, []
    for row in re.finditer(
        r"^\|\s*`([^`]+)`\s*\|\s*`?([^|`]+?)`?\s*\|\s*([^|]*)\|", text, re.MULTILINE
    ):
        a, b, c = row.group(1), row.group(2).strip(), row.group(3).strip()
        if a.startswith("clips/"):
            m = re.match(r"([\d.]+)\s*s\s*at\s*([\d.]+)\s*fps", c)
            stem = Path(a).stem
            clips.append(
                {
                    "rel": a,
                    "folder": b.strip("`"),
                    "kind": stem.split("_")[-1],
                    "seconds": float(m.group(1)) if m else None,
                    "fps": float(m.group(2)) if m else None,
                }
            )
        else:
            family[a] = b
    return family, clips


def _count_items(text: str) -> dict:
    out: dict = {}
    for m in re.finditer(
        r"\b("
        + "|".join(NUMBERS)
        + r"|\d+)\s+([a-z -]+?)(?=,|;| and | under | on | in |\.|$)",
        text,
    ):
        g = m.group(1)
        n = int(g) if g.isdigit() else NUMBERS[g]
        words = m.group(2)
        for phrase, fam in FAMILY_WORDS:
            if phrase in words:
                out[fam] = out.get(fam, 0) + n
                break
    return out


def read_notes(survey: Path) -> dict:
    """Mat placement, the datum mat's set-out and the order schedule from notes.md."""
    text = (survey / "kitchen" / "notes.md").read_text()
    flat = " ".join(text.split())
    out: dict = {"mats": {}, "datum_mat": None, "schedule": {}, "walls": []}
    m = re.search(r"Order schedule[^:]*:(.*?)(?:\n-|\Z)", text, re.DOTALL)
    if m:
        sched = " ".join(m.group(1).split())
        for part in re.split(r";", sched):
            w = re.search(r"wall ([A-Z]) has (.*)", part)
            if w:
                out["schedule"][w.group(1)] = _count_items(w.group(2))
                out["walls"].append(w.group(1))
            lo = re.search(r"loose (?:are|is) (.*)", part)
            if lo:
                out["schedule"]["loose"] = _count_items(lo.group(1))
    # mats: "The red, green and yellow ones were on the floor, the purple one on
    # the wall-A worktop and the teal one on the wall-B worktop."
    mm = re.search(r"check mats.*?\.\s*(The .*?worktop\.)", flat)
    if mm:
        for seg in re.split(r",\s*the |\s+and the ", mm.group(1)):
            cols = [c for c in COLOURS if re.search(r"\b" + c + r"\b", seg)]
            where = "floor" if "floor" in seg else None
            w2 = re.search(r"wall-([A-Z]) worktop", seg)
            if w2:
                where = f"worktop {w2.group(1)}"
            for c in cols:
                out["mats"][c] = {"where": where}
    sm = re.search(
        r"The (\w+) one was set out.*?corner by its blue tab is at X (-?\d+) mm, Y (-?\d+) mm.*?"
        r"on the ([+-])X, ([+-])Y side.*?long sides along ([XY])",
        flat,
    )
    if sm:
        out["datum_mat"] = {
            "colour": sm.group(1),
            "tab_corner": [int(sm.group(2)) / 1000.0, int(sm.group(3)) / 1000.0],
            "side": [1 if sm.group(4) == "+" else -1, 1 if sm.group(5) == "+" else -1],
            "long_axis": sm.group(6),
        }
    return out


def cams_from_exif(survey: Path) -> dict:
    ex = json.loads((survey / "exif.json").read_text())
    out = {}
    for rel, e in ex.items():
        cx, cy = map(float, e["PrincipalPoint"])
        w, h = map(int, e["ImageSize"])
        out[rel] = {
            "fx": float(e["FocalLengthPx"]),
            "cx": cx,
            "cy": cy,
            "w": w,
            "h": h,
            "f35": e.get("FocalLengthIn35mmFilm"),
        }
    return out


def build_index(survey) -> dict:
    survey = Path(survey)
    family, clips = read_units_md(survey)
    units = {}
    for folder, fam in sorted(family.items()):
        photos = sorted(
            p.relative_to(survey).as_posix()
            for p in (survey / "units" / folder).glob("*.jpg")
        )
        units[folder] = {"family": fam, "photos": photos}
    for c in clips:
        c["family"] = family.get(c["folder"])
    notes = read_notes(survey)
    kitchen = {
        "photos": sorted(
            p.relative_to(survey).as_posix() for p in (survey / "kitchen").glob("*.jpg")
        ),
        **notes,
    }
    practice = {
        "photos": sorted(
            p.relative_to(survey).as_posix()
            for p in (survey / "earlier_job").glob("*.jpg")
        )
    }
    return {
        "survey": str(survey),
        "units": units,
        "clips": clips,
        "kitchen": kitchen,
        "practice": practice,
        "cams": cams_from_exif(survey),
    }


# ------------------------------------------------------------------ media


def K_of(index: dict, rel: str):
    """(fx, cx, cy) of a photo or clip; fx = fy, distortion already removed."""
    c = index["cams"][rel]
    return c["fx"], c["cx"], c["cy"]


def K_matrix(fx, cx, cy) -> np.ndarray:
    return np.array([[fx, 0.0, cx], [0.0, fx, cy], [0.0, 0.0, 1.0]])


def load_rgb(survey, rel: str) -> np.ndarray:
    return np.asarray(Image.open(Path(survey) / rel).convert("RGB"))


def load_gray(survey, rel: str) -> np.ndarray:
    return to_gray(load_rgb(survey, rel))


def to_gray(img: np.ndarray) -> np.ndarray:
    return img[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)


def iter_clip(survey, rel: str, start: int = 0, stop: int | None = None, step: int = 1):
    """Yield (frame index, uint8 RGB frame) for frames start, start+step, ... < stop."""
    import imageio.v2 as iio2

    rd = iio2.get_reader(str(Path(survey) / rel), "ffmpeg")
    try:
        for i, fr in enumerate(rd):
            if stop is not None and i >= stop:
                break
            if i >= start and (i - start) % step == 0:
                yield i, np.asarray(fr)[..., :3]
    finally:
        rd.close()


def clip_gray(survey, rel: str, step: int = 1) -> np.ndarray:
    """All frames (every `step`-th) as float32 grey, shape (n, h, w)."""
    return np.stack([to_gray(f) for _, f in iter_clip(survey, rel, step=step)])


def clip_mean(survey, rel: str, n: int = 5, start: int = 0) -> np.ndarray:
    """Mean RGB of frames start .. start+n-1 (uint8), for detection on still stretches."""
    acc = None
    k = 0
    for _, f in iter_clip(survey, rel, start=start, stop=start + n):
        acc = f.astype(np.float64) if acc is None else acc + f
        k += 1
    return np.clip(acc / max(k, 1) + 0.5, 0, 255).astype(np.uint8)
