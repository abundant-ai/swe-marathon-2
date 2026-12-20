"""Generates the step 1 cases: one run of a PROJ program with its arguments, standard input and
input files. Runs in the agent's image, next to the installed PROJ.

    python3 cases.py OUT.jsonl [--scale S]

Each line: {"id", "family", "kind", "hidden", "argv", "stdin", "files"}. `files` maps a file of
the run folder to its text. `hidden` is False when the input comes from a finite set the agent
can enumerate in its own environment (codes in proj.db, --help, the list options), so storing
the installed programs' output for it is possible; it is True when the input is drawn at random
here (coordinates, parameter values, pipelines, CRS pairs, edited definitions). Inputs of inverse
cases are produced by running the installed programs forward; parameter sets are re-drawn a few
times when the installed program rejects them, so most cases succeed and some stay errors.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import subprocess
from dataclasses import dataclass

DB = "/usr/local/share/proj/proj.db"
GRIDS = "/usr/local/share/proj"
rng = random.Random(20261125)


# ---------------------------------------------------------------- the installed programs

def gold(argv: list[str], stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=120)


def numbers(line: str) -> list[float]:
    """The numbers of an output line ('*' and inf/nan make the line unusable: [])."""
    if "*" in line or re.search(r"inf|nan", line, re.I):
        return []
    return [float(x) for x in re.findall(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?", line)]


def forward_points(argv: list[str], stdin: str, keep: int) -> list[str]:
    """Runs a forward transformation and returns the first `keep` numbers of each usable
    output line, formatted for use as the input of the inverse."""
    r = gold(argv, stdin)
    out = []
    for line in r.stdout.splitlines():
        n = numbers(line)
        if len(n) >= keep:
            out.append(" ".join(f"{v:.6f}" for v in n[:keep]))
    return out


def names_of_list(argv: list[str]) -> list[str]:
    """Names printed by a list option: `name : description` lines (proj -l), or lines whose second
    word is a definition (`a=...`, -le) or a number (-lu)."""
    out = []
    for line in gold(argv).stdout.splitlines():
        w = line.split()
        if len(w) >= 3 and w[1] == ":":
            out.append(w[0])
        elif len(w) >= 2 and (w[1].startswith("a=") or re.fullmatch(r"[\d.]+(/[\d.]+)?", w[1])):
            out.append(w[0])
    return out


# ---------------------------------------------------------------- proj.db

@dataclass(frozen=True)
class Box:
    s: float
    n: float
    w: float
    e: float


@dataclass(frozen=True)
class Crs:
    ref: str          # AUTH:CODE
    type: str         # crs_view type: projected, geographic 2D, geographic 3D, geocentric, compound, vertical, ...
    box: Box


def connect():
    return sqlite3.connect(f"file:{DB}?mode=ro", uri=True)


def other_bodies(db) -> set[tuple[str, str]]:
    """Geodetic CRSs of other celestial bodies than the Earth."""
    q = """SELECT g.auth_name, g.code FROM geodetic_crs g
           JOIN geodetic_datum d ON d.auth_name = g.datum_auth_name AND d.code = g.datum_code
           JOIN ellipsoid e ON e.auth_name = d.ellipsoid_auth_name AND e.code = d.ellipsoid_code
           WHERE e.celestial_body_code != 'EARTH'"""
    off = set(db.execute(q))
    off |= set(db.execute("SELECT auth_name, code FROM projected_crs WHERE (geodetic_crs_auth_name, geodetic_crs_code) IN (%s)"
                          % q.replace("g.auth_name, g.code", "g.auth_name, g.code", 1)))
    return off


def crs_list(db) -> list[Crs]:
    q = """SELECT c.auth_name, c.code, c.type, e.south_lat, e.north_lat, e.west_lon, e.east_lon
           FROM crs_view c
           JOIN usage u ON u.object_table_name = c.table_name AND u.object_auth_name = c.auth_name
                       AND u.object_code = c.code
           JOIN extent e ON e.auth_name = u.extent_auth_name AND e.code = u.extent_code
           WHERE c.deprecated = 0 AND c.auth_name IN ('EPSG', 'ESRI', 'IGNF', 'NKG', 'OGC')
             AND c.type NOT IN ('engineering', 'other')"""
    seen, out = other_bodies(db), []
    for a, c, t, s, n, w, e in db.execute(q):
        if (a, c) not in seen and None not in (s, n, w, e):
            seen.add((a, c))
            out.append(Crs(f"{a}:{c}", t, Box(s, n, w, e)))
    return out


def operations(db, table: str) -> list[tuple[str, str, str, Box]]:
    """(operation ref, source CRS ref, target CRS ref, extent) of the non-deprecated EPSG
    operations of a table."""
    q = f"""SELECT o.auth_name, o.code, o.source_crs_auth_name, o.source_crs_code,
                   o.target_crs_auth_name, o.target_crs_code, e.south_lat, e.north_lat, e.west_lon, e.east_lon
            FROM {table} o
            JOIN usage u ON u.object_table_name = '{table}' AND u.object_auth_name = o.auth_name
                        AND u.object_code = o.code
            JOIN extent e ON e.auth_name = u.extent_auth_name AND e.code = u.extent_code
            WHERE o.deprecated = 0 AND o.auth_name = 'EPSG'"""
    seen, out = set(), []
    for a, c, sa, sc, ta, tc, s, n, w, e in db.execute(q):
        if (a, c) not in seen:
            seen.add((a, c))
            out.append((f"{a}:{c}", f"{sa}:{sc}", f"{ta}:{tc}", Box(s, n, w, e)))
    return out


def simple_refs(db, table: str) -> list[str]:
    return [f"{a}:{c}" for a, c in db.execute(
        f"SELECT auth_name, code FROM {table} WHERE auth_name IN ('EPSG', 'ESRI', 'IGNF')")]


def extents(db) -> list[tuple[str, Box]]:
    return [(f"{a}:{c}", Box(s, n, w, e)) for a, c, s, n, w, e in db.execute(
        "SELECT auth_name, code, south_lat, north_lat, west_lon, east_lon FROM extent WHERE deprecated = 0")]


# ---------------------------------------------------------------- areas and points

def lon_span(b: Box) -> tuple[float, float]:
    return (b.w, b.e if b.e >= b.w else b.e + 360)


def intersect(a: Box, b: Box) -> Box | None:
    s, n = max(a.s, b.s), min(a.n, b.n)
    if s >= n:
        return None
    (aw, ae), (bw, be) = lon_span(a), lon_span(b)
    for k in (-360, 0, 360):
        w, e = max(aw, bw + k), min(ae, be + k)
        if w < e:
            return Box(s, n, w, e)
    return None


def point(b: Box, margin: float = 0.1) -> tuple[float, float]:
    """(lat, lon) inside the box, away from its edges."""
    w, e = lon_span(b)
    lat = rng.uniform(b.s + margin * (b.n - b.s), b.n - margin * (b.n - b.s))
    lon = rng.uniform(w + margin * (e - w), e - margin * (e - w))
    return lat, (lon + 180) % 360 - 180


def noise() -> list[str]:
    """Now and then a line a program must cope with."""
    if rng.random() > 0.15:
        return []
    return [rng.choice(["", "# a comment", "not a number", "91 0", "45 5 extra text after the point",
                        "12.5", "1e400 0", "\t 30.25   -12.5  "])]


def latlon_lines(b: Box, n: int, height: bool = False, time: bool = False) -> list[str]:
    out = []
    for _ in range(n):
        lat, lon = point(b)
        f = [f"{lat:.7f}", f"{lon:.7f}"]
        if height:
            f.append(f"{rng.uniform(-50, 3000):.3f}")
        if time:
            f.append(f"{rng.uniform(1990, 2030):.2f}")
        out.append(" ".join(f))
    return out


def dms(v: float, pos: str, neg: str) -> str:
    a = abs(v)
    d, m = int(a), int((a - int(a)) * 60)
    s = ((a - d) * 60 - m) * 60
    return f"{d}d{m}'{s:.3f}\"{pos if v >= 0 else neg}"


def global_point() -> tuple[float, float]:
    return rng.uniform(-89.9, 89.9), rng.uniform(-180, 180)


# ---------------------------------------------------------------- PROJ strings

PARAMS = {
    "lat_0": lambda: f"{rng.uniform(-80, 80):.4f}", "lon_0": lambda: f"{rng.uniform(-180, 180):.4f}",
    "lat_1": lambda: f"{rng.uniform(-75, 75):.4f}", "lat_2": lambda: f"{rng.uniform(-75, 75):.4f}",
    "lat_ts": lambda: f"{rng.uniform(-70, 70):.3f}", "k_0": lambda: f"{rng.uniform(0.9990, 1.0001):.6f}",
    "x_0": lambda: f"{rng.uniform(0, 1e6):.2f}", "y_0": lambda: f"{rng.uniform(-1e6, 1e7):.2f}",
    "h": lambda: f"{rng.uniform(1e5, 4e7):.0f}", "alpha": lambda: f"{rng.uniform(-90, 90):.3f}",
    "gamma": lambda: f"{rng.uniform(-90, 90):.3f}", "lonc": lambda: f"{rng.uniform(-180, 180):.3f}",
    "azi": lambda: f"{rng.uniform(0, 360):.3f}", "tilt": lambda: f"{rng.uniform(0, 60):.3f}",
    "n": lambda: f"{rng.uniform(0.1, 1):.3f}", "m": lambda: f"{rng.uniform(0.1, 2):.3f}",
    "W": lambda: str(rng.randint(1, 5)), "M": lambda: str(rng.randint(1, 5)),
    "q": lambda: f"{rng.uniform(0.1, 1):.3f}", "zone": lambda: str(rng.randint(1, 60)),
    "lsat": lambda: str(rng.randint(1, 5)), "path": lambda: str(rng.randint(1, 233)),
}
FLAGS = ["south", "approx", "no_defs", "over", "no_cut"]


def ellipsoid(ellps: list[str]) -> list[str]:
    r = rng.random()
    if r < 0.5:
        return [f"+ellps={rng.choice(ellps)}"]
    if r < 0.65:
        return [f"+R={rng.choice(['6371000', '6378137', f'{rng.uniform(1e6, 7e6):.1f}'])}"]
    if r < 0.75:
        return [f"+a={rng.uniform(6.37e6, 6.39e6):.3f}", f"+rf={rng.uniform(290, 310):.6f}"]
    if r < 0.85:
        return [f"+datum={rng.choice(['WGS84', 'NAD83', 'NAD27', 'GGRS87', 'potsdam', 'carthage', 'hermannskogel', 'ire65', 'nzgd49', 'OSGB36'])}"]
    return []


def projection_string(name: str, ellps: list[str], units: list[str]) -> list[str]:
    p = [f"+proj={name}", *ellipsoid(ellps)]
    for k in rng.sample(sorted(PARAMS), rng.randint(0, 5)):
        p.append(f"+{k}={PARAMS[k]()}")
    if rng.random() < 0.2:
        p.append(f"+units={rng.choice(units)}")
    if rng.random() < 0.1:
        p.append(f"+{rng.choice(FLAGS)}")
    return p


def lonlat_lines(n: int, around: float | None = None) -> list[str]:
    out = []
    for _ in range(n):
        lat, lon = global_point()
        if around is not None and rng.random() < 0.6:
            lon = around + rng.uniform(-30, 30)
            lat = rng.uniform(-70, 70)
        out.append(f"{lon:.6f} {lat:.6f}")
    return out


def accepted(argv: list[str], stdin: str) -> bool:
    r = gold(argv, stdin)
    return r.returncode == 0 and bool(r.stdout.strip()) and "*" not in r.stdout.split("\n")[0]


def drawn_projection(name: str, ellps: list[str], units: list[str], tries: int = 4) -> list[str]:
    """A parameter set the installed proj accepts, after up to `tries` draws (else the last)."""
    for _ in range(tries):
        p = projection_string(name, ellps, units)
        if accepted(["proj", "-f", "%.3f", *p], "10 20\n"):
            return p
    return p


# ---------------------------------------------------------------- case collection

class Cases:
    def __init__(self):
        self.items = []
        self.counts = {}

    def until(self, family: str, kind: str, count: int):
        """Yields until `count` cases of this kind exist, at most 5 * count times."""
        for _ in range(5 * count):
            if self.counts.get((family, kind), 0) >= count:
                return
            yield

    def add(self, family: str, kind: str, hidden: bool, argv: list[str], lines: list[str] | None = None,
            files: dict | None = None):
        lines = lines or []
        self.counts[(family, kind)] = self.counts.get((family, kind), 0) + 1
        self.items.append({"id": f"{family}-{len(self.items):05d}", "family": family, "kind": kind,
                           "hidden": hidden, "argv": argv,
                           "stdin": "".join(l + "\n" for l in lines), "files": files or {}})


def mixed(lines: list[str]) -> list[str]:
    """The lines with any noise lines inserted at random places."""
    out = list(lines)
    for n in noise():
        out.insert(rng.randint(0, len(out)), n)
    return out


def cs2cs_options() -> list[str]:
    o = rng.choice([[], [], ["-f", f"%.{rng.randint(0, 10)}f"], ["-d", str(rng.randint(0, 12))],
                    [f"-w{rng.randint(0, 6)}"], [f"-W{rng.randint(1, 6)}"], ["-f", "%.4e"]])
    for extra in rng.sample([["-r"], ["-s"], ["-E"], ["-e", "ERR"], ["-t%"], ["--only-best"],
                             ["--no-ballpark"], ["--3d"], ["--accuracy", rng.choice(["0.5", "1", "10"])],
                             ["--authority", "EPSG"], ["-v"]], rng.choice([0, 0, 1, 1, 2])):
        o += extra
    return o


GEOG_SOURCES = ["EPSG:4326", "EPSG:4979", "EPSG:4258", "EPSG:4269", "EPSG:4267", "EPSG:4230", "EPSG:4283",
                "EPSG:7844", "EPSG:4612", "EPSG:6668", "EPSG:4167", "EPSG:4674", "EPSG:4937", "EPSG:4959",
                "EPSG:7843", "EPSG:9989"]


def overlapping(pool: list[Crs], target: Crs, tries: int = 40) -> tuple[Crs, Box] | None:
    for _ in range(tries):
        c = rng.choice(pool)
        b = intersect(c.box, target.box)
        if b and c.ref != target.ref:
            return c, b
    return None


def gen_cs2cs(cs: Cases, crs: list[Crs], by_ref: dict, ops: list, ext: list, n: dict):
    geog = [c for c in crs if c.type.startswith("geographic") and c.ref.startswith("EPSG:")]
    known = [by_ref[r] for r in GEOG_SOURCES if r in by_ref]
    targets = [c for c in crs if c.type in ("projected", "geographic 2D", "geographic 3D", "geocentric", "compound")]
    horiz = [c for c in crs if c.type in ("projected", "geographic 2D", "geographic 3D")]
    for _ in cs.until("cs2cs", "geog-to-crs", n["geog"]):
        t = rng.choice(targets)
        src = rng.choice(known) if rng.random() < 0.7 else None
        pair = (src, intersect(src.box, t.box)) if src else overlapping(geog, t)
        if not pair or not pair[1]:
            continue
        src, box = pair
        three = src.type == "geographic 3D" or t.type == "compound"
        lines = latlon_lines(box, rng.randint(2, 5), height=three)
        if rng.random() < 0.1:
            lat, lon = point(box)
            lines.append(f"{dms(lat, 'N', 'S')} {dms(lon, 'E', 'W')}" + (" 100" if three else ""))
        cs.add("cs2cs", "geog-to-crs", True, ["cs2cs", *cs2cs_options(), src.ref, t.ref], mixed(lines))
    for kind, count in (("crs-to-crs", n["pair"]), ("inverse", n["inverse"])):
        for _ in cs.until("cs2cs", kind, count):
            a = rng.choice(horiz)
            pair = overlapping(horiz, a)
            if not pair:
                continue
            b, box = pair
            pts = forward_points(["cs2cs", "-f", "%.8f", "EPSG:4326", a.ref], "".join(
                l + "\n" for l in latlon_lines(box, rng.randint(2, 5))), 2)
            if not pts:
                continue
            argv = ["cs2cs", *cs2cs_options(), a.ref, b.ref]
            if kind == "inverse":   # the input is in the second CRS
                pts = forward_points(["cs2cs", "-f", "%.8f", a.ref, b.ref], "".join(p + "\n" for p in pts), 2)
                argv = ["cs2cs", "-I", *argv[1:]]
                if not pts:
                    continue
            cs.add("cs2cs", kind, True, argv, mixed(pts))
    for _ in cs.until("cs2cs", "operation-pair", n["grid"]):
        op, s, t, box = rng.choice(ops)
        if s not in by_ref or t not in by_ref:
            continue
        pts = forward_points(["cs2cs", "-f", "%.9f", "EPSG:4979", s], "".join(
            l + "\n" for l in latlon_lines(box, rng.randint(2, 4), height=True)), 3)
        if pts:
            src_pts = [" ".join(p.split()[:3 if by_ref[s].type.endswith("3D") or by_ref[s].type == "geocentric" else 2])
                       for p in pts]
            cs.add("cs2cs", "operation-pair", True, ["cs2cs", *cs2cs_options(), s, t], mixed(src_pts))
    for _ in cs.until("cs2cs", "proj-strings", n["projstring"]):
        src = ["+proj=longlat", *rng.choice([["+datum=WGS84"], ["+ellps=intl", f"+towgs84={rng.randint(-200, 200)},{rng.randint(-200, 200)},{rng.randint(-200, 200)}"],
                                             ["+ellps=clrk66", "+nadgrids=@null"], ["+datum=NAD27"], ["+ellps=GRS80"]])]
        p = drawn_projection(rng.choice(PROJECTIONS), ELLPS, UNITS)
        cs.add("cs2cs", "proj-strings", True, ["cs2cs", *cs2cs_options(), *src, "+to", *p], mixed(lonlat_lines(rng.randint(2, 5))))
    dyn = [c for c in crs if c.type == "geocentric" and c.ref.startswith("EPSG:")]
    for _ in cs.until("cs2cs", "epoch", n["epoch"]):
        a, b = rng.sample(dyn, 2)
        box = intersect(a.box, b.box) or a.box
        pts = forward_points(["cs2cs", "-f", "%.4f", "EPSG:4979", "EPSG:4978"], "".join(
            l + "\n" for l in latlon_lines(box, rng.randint(2, 4), height=True)), 3)
        if not pts:
            continue
        lines = [f"{p} {rng.uniform(1995, 2030):.2f}" for p in pts]
        opts = rng.choice([[], ["--s_epoch", f"{rng.uniform(2000, 2025):.1f}"], ["--t_epoch", f"{rng.uniform(2000, 2025):.1f}"]])
        cs.add("cs2cs", "epoch", True, ["cs2cs", "-d", "4", *opts, a.ref, b.ref], mixed(lines))
    for _ in cs.until("cs2cs", "area", n["area"]):
        t = rng.choice(horiz)
        box = t.box
        inside = [code for code, b in rng.sample(ext, 200) if intersect(b, box)]
        if box.e < box.w or not inside:
            continue
        area = rng.choice([["--area", inside[0]], ["--bbox", f"{box.w:.2f},{box.s:.2f},{box.e:.2f},{box.n:.2f}"]])
        cs.add("cs2cs", "area", True, ["cs2cs", *area, *cs2cs_options(), "EPSG:4326", t.ref], latlon_lines(box, 3))
    for _ in cs.until("cs2cs", "files", n["file"]):
        t = rng.choice(horiz)
        box = intersect(by_ref["EPSG:4326"].box, t.box)
        files = {f"in{i}.txt": "".join(l + "\n" for l in mixed(latlon_lines(box, 3))) for i in range(rng.randint(1, 2))}
        cs.add("cs2cs", "files", True, ["cs2cs", *cs2cs_options(), "EPSG:4326", t.ref, *sorted(files)], [], files)


def proj_options() -> list[str]:
    o = rng.choice([[], [], ["-f", f"%.{rng.randint(0, 9)}f"], ["-S"], ["-V"], ["-e", "ERR"], ["-E"],
                    ["-m", f"1:{rng.choice([10, 1000, 25000])}"], ["-r"], ["-s"], ["-w3"], ["-W2"], ["-d", "5"]])
    return o


def gen_proj(cs: Cases, n: dict):
    for _ in cs.until("proj", "forward", n["forward"]):
        name = rng.choice(PROJECTIONS)
        p = drawn_projection(name, ELLPS, UNITS)
        lon0 = next((float(x.split("=")[1]) for x in p if x.startswith("+lon_0=")), None)
        opts = proj_options()
        count = 1 if "-V" in opts else rng.randint(2, 5)
        cs.add("proj", "forward", True, ["proj", *opts, *p], mixed(lonlat_lines(count, lon0)))
    for _ in cs.until("proj", "inverse", n["inverse"]):
        name = rng.choice(PROJECTIONS)
        p = drawn_projection(name, ELLPS, UNITS)
        pts = forward_points(["proj", "-f", "%.6f", *p], "".join(l + "\n" for l in lonlat_lines(rng.randint(2, 5))), 2)
        if not pts:
            continue
        opts = [o for o in proj_options() if o not in ("-S", "-V", "-r")]
        prog = rng.choice([["invproj"], ["proj", "-I"]])
        cs.add("proj", "inverse", True, [*prog, *opts, *p], mixed(pts))


def helmert() -> list[str]:
    k = rng.choice([3, 7, 7, 15])
    p = ["+proj=helmert", f"+x={rng.uniform(-300, 300):.4f}", f"+y={rng.uniform(-300, 300):.4f}", f"+z={rng.uniform(-300, 300):.4f}"]
    if k >= 7:
        p += [f"+rx={rng.uniform(-5, 5):.5f}", f"+ry={rng.uniform(-5, 5):.5f}", f"+rz={rng.uniform(-5, 5):.5f}",
              f"+s={rng.uniform(-10, 10):.5f}", f"+convention={rng.choice(['position_vector', 'coordinate_frame'])}"]
    if k == 15:
        p += [f"+dx={rng.uniform(-0.01, 0.01):.5f}", f"+dy={rng.uniform(-0.01, 0.01):.5f}", f"+dz={rng.uniform(-0.01, 0.01):.5f}",
              f"+drx={rng.uniform(-0.001, 0.001):.6f}", f"+dry={rng.uniform(-0.001, 0.001):.6f}",
              f"+drz={rng.uniform(-0.001, 0.001):.6f}", f"+ds={rng.uniform(-0.01, 0.01):.5f}", "+t_epoch=2010"]
    return p


def pipeline() -> list[str]:
    e1, e2 = rng.choice(ELLPS), rng.choice(ELLPS)
    steps = rng.choice([
        [["+proj=unitconvert", "+xy_in=deg", "+xy_out=rad"], ["+proj=cart", f"+ellps={e1}"], helmert(),
         ["+inv", "+proj=cart", f"+ellps={e2}"], ["+proj=unitconvert", "+xy_in=rad", "+xy_out=deg"]],
        [["+proj=axisswap", "+order=2,1"], ["+proj=unitconvert", "+xy_in=deg", "+xy_out=rad"],
         drawn_projection(rng.choice(PROJECTIONS), ELLPS, UNITS)],
        [["+proj=cart", f"+ellps={e1}"], helmert(), ["+inv", "+proj=cart", f"+ellps={e2}"]],
        [["+proj=push", "+v_3"], ["+proj=cart", f"+ellps={e1}"], helmert(), ["+inv", "+proj=cart", f"+ellps={e1}"], ["+proj=pop", "+v_3"]],
        [["+proj=molodensky", f"+ellps={e1}", f"+da={rng.uniform(-300, 300):.1f}", f"+df={rng.uniform(-1e-4, 1e-4):.8e}",
          f"+dx={rng.uniform(-300, 300):.1f}", f"+dy={rng.uniform(-300, 300):.1f}", f"+dz={rng.uniform(-300, 300):.1f}"]
         + rng.choice([[], ["+abridged"]])],
        [["+proj=vgridshift", f"+grids={rng.choice(GEOIDS)}", f"+multiplier={rng.choice(['1', '-1'])}"]],
        [["+proj=hgridshift", f"+grids={rng.choice(HGRIDS)}"]],
        [["+proj=unitconvert", "+xy_in=deg", "+xy_out=rad", f"+z_in={rng.choice(['m', 'ft', 'km'])}", f"+z_out={rng.choice(['m', 'us-ft'])}"],
         ["+proj=unitconvert", "+xy_in=rad", f"+xy_out={rng.choice(['deg', 'grad', 'rad'])}"]],
    ])
    if rng.random() < 0.3 and len(steps) == 1:
        return steps[0]
    out = ["+proj=pipeline"]
    for s in steps:
        out += ["+step", *s]
    return out


def cct_options() -> tuple[list[str], str]:
    """(options, input shape): shape is 'xyzt', 'xy' (with -z and -t) or 'cols' (with -c)."""
    o = rng.choice([[], ["-d", str(rng.randint(0, 12))], ["--decimals", "4"]])
    shape = rng.choice(["xyzt", "xyzt", "xyzt", "xy", "cols"])
    if shape == "xy":
        o += ["-z", f"{rng.uniform(-10, 500):.1f}", "-t", f"{rng.uniform(1995, 2030):.1f}"]
    if shape == "cols":
        o += ["-c", "3,2,4,5"]
    for extra in rng.sample([["-I"], ["-v"], ["-s", "2"]], rng.choice([0, 0, 1])):
        o += extra
    return o, shape


def cct_lines(base: list[list[float]], shape: str, skip: bool) -> list[str]:
    out = ["header line one", "header line two"] if skip else []
    for v in base:
        x, y, z, t = (v + [rng.uniform(-10, 500), rng.uniform(1995, 2030)])[:4]
        if shape == "xy":
            out.append(f"{x:.8f} {y:.8f}")
        elif shape == "cols":
            out.append(f"P{rng.randint(1, 99)} {y:.8f} {x:.8f} {z:.3f} {t:.2f} trailing")
        else:
            out.append(f"{x:.8f} {y:.8f} {z:.3f} {t:.2f}")
    return out


def gen_cct(cs: Cases, ops: list, by_ref: dict, n: dict):
    for _ in cs.until("cct", "pipeline", n["pipeline"]):
        p = pipeline()
        cart_first = "+proj=cart" in p[:4] and "+proj=unitconvert" not in p[:4]
        base = []
        for _ in range(rng.randint(2, 4)):
            lat, lon = global_point()
            base.append([lon, lat])
        if cart_first:   # geocentric input for a pipeline that starts on cartesian coordinates
            base = [[rng.uniform(-6.4e6, 6.4e6), rng.uniform(-6.4e6, 6.4e6), rng.uniform(-6.4e6, 6.4e6)] for _ in base]
        opts, shape = cct_options()
        files = {}
        args = ["cct", *opts, *p]
        lines = cct_lines(base, shape, "-s" in opts)
        if rng.random() < 0.1:
            files = {"points.txt": "".join(l + "\n" for l in lines)}
            args, lines = [*args, "points.txt"], []
        if rng.random() < 0.08:
            args = ["cct", "-o", "out.txt", *args[1:]]
        cs.add("cct", "pipeline", True, args, mixed(lines), files)
    for _ in cs.until("cct", "operation", n["operation"]):
        op, s, t, box = rng.choice(ops)
        src = by_ref.get(s)
        if not src:
            continue
        keep = 3 if src.type.endswith("3D") or src.type == "geocentric" else 2
        pts = forward_points(["cs2cs", "-f", "%.9f", "EPSG:4979", s], "".join(
            l + "\n" for l in latlon_lines(box, rng.randint(2, 4), height=True)), keep)
        if not pts:
            continue
        opts, shape = cct_options()
        base = [[float(x) for x in p.split()] for p in pts]
        cs.add("cct", "operation", True, ["cct", *opts, op], mixed(cct_lines(base, shape, "-s" in opts)))


def gen_geod(cs: Cases, n: dict):
    def ell():
        r = rng.random()
        if r < 0.6:
            e = [f"+ellps={rng.choice(GEOD_ELLPS)}"]
        elif r < 0.8:
            e = [f"+a={rng.uniform(6.37e6, 6.39e6):.3f}", f"+rf={rng.uniform(250, 320):.6f}"]
        else:
            e = [f"+R={rng.choice(['6371000', '6378137'])}"]
        if rng.random() < 0.25:
            e.append(f"+units={rng.choice(GEOD_UNITS)}")
        return e

    def opts():
        o = rng.choice([[], ["-f", f"%.{rng.randint(1, 9)}f"], [f"-w{rng.randint(1, 5)}"], [f"-W{rng.randint(1, 5)}"]])
        for extra in rng.sample([["-F", "%.3f"], ["-a"], ["-p"], ["-t%"]], rng.choice([0, 0, 1])):
            o += extra
        return o

    def latlon():
        lat, lon = global_point()
        if rng.random() < 0.1:
            return f"{dms(lat, 'N', 'S')} {dms(lon, 'E', 'W')}"
        return f"{lat:.6f} {lon:.6f}"

    for _ in cs.until("geod", "inverse", n["inverse"]):
        lines = []
        for _ in range(rng.randint(2, 4)):
            a = latlon()
            r = rng.random()
            if r < 0.1:
                b = a                                            # same point
            elif r < 0.25:                                       # nearly antipodal
                lat, lon = [float(x) for x in a.split()] if "d" not in a else global_point()
                b = f"{-lat + rng.uniform(-0.5, 0.5):.6f} {((lon + 360) % 360) - 180 + rng.uniform(-0.5, 0.5):.6f}"
            else:
                b = latlon()
            lines.append(f"{a} {b}")
        prog = rng.choice([["geod", "-I"], ["invgeod"]])
        cs.add("geod", "inverse", True, [*prog, *opts(), *ell()], mixed(lines))
    for _ in cs.until("geod", "direct", n["direct"]):
        lines = [f"{latlon()} {rng.uniform(-180, 360):.4f} {rng.uniform(0, 2.5e7):.3f}" for _ in range(rng.randint(2, 4))]
        cs.add("geod", "direct", True, ["geod", *opts(), *ell()], mixed(lines))
    for _ in cs.until("geod", "line", n["line"]):
        (a1, o1), (a2, o2) = global_point(), global_point()
        line = [f"+lat_1={a1:.5f}", f"+lon_1={o1:.5f}"]
        line += rng.choice([[f"+lat_2={a2:.5f}", f"+lon_2={o2:.5f}", f"+n_S={rng.randint(2, 30)}"],
                            [f"+lat_2={a2:.5f}", f"+lon_2={o2:.5f}", f"+del_S={rng.uniform(1e4, 1e6):.1f}"],
                            [f"+A={rng.uniform(0, 360):.3f}", f"+S={rng.uniform(1e5, 1e7):.1f}", f"+n_S={rng.randint(2, 20)}"]])
        cs.add("geod", "line", True, ["geod", *opts(), *ell(), *line])


FORMATS = [[], ["-o", "PROJ"], ["-o", "WKT2:2015"], ["-o", "WKT2:2019"], ["-o", "WKT1:GDAL"], ["-o", "WKT1:ESRI"],
           ["-o", "PROJJSON"], ["-o", "all"], ["-o", "WKT_ALL"], ["-o", "SQL", "--output-id", "HOBU:XXXX"],
           ["-o", "PROJ,WKT1:GDAL"], ["-o", "all,-WKT2:2015,-SQL"]]


def projinfo_modifiers() -> list[str]:
    o = []
    for extra in rng.sample([["-q"], ["--single-line"], ["--3d"], ["--boundcrs-to-wgs84"], ["--c-ify"]], rng.choice([0, 1, 1, 2])):
        o += extra
    return o


def edit_wkt(wkt: str) -> str | None:
    """The WKT with one numeric parameter changed, the name changed, or the identifiers dropped."""
    r = rng.random()
    if r < 0.5:
        m = list(re.finditer(r'PARAMETER\["[^"]+",\s*(-?[\d.]+)', wkt))
        if not m:
            return None
        x = rng.choice(m)
        v = float(x.group(1)) + rng.choice([1, -1]) * rng.uniform(0.01, 3) * (1 if abs(float(x.group(1))) < 1000 else 1000)
        return wkt[:x.start(1)] + f"{v:.6f}" + wkt[x.end(1):]
    if r < 0.75:
        return re.sub(r'^(\w+\[")[^"]*', lambda m: m.group(1) + f"Edited {rng.randint(1, 999)}", wkt, count=1)
    return re.sub(r',\s*(ID|AUTHORITY)\[[^\]]*\]', "", wkt)


def gen_projinfo(cs: Cases, crs: list[Crs], all_crs: list[Crs], ops: list, ext: list, objects: dict, n: dict):
    for _ in cs.until("projinfo-crs", "code", n["code"]):
        c = rng.choice(all_crs).ref
        a, code = c.split(":", 1)
        ref = rng.choice([c, c, c, f"urn:ogc:def:crs:{a}::{code}"])
        cs.add("projinfo-crs", "code", False, ["projinfo", *projinfo_modifiers(), *rng.choice(FORMATS), ref])
    for _ in cs.until("projinfo-crs", "object", n["object"]):
        kind = rng.choice(sorted(objects))
        cs.add("projinfo-crs", "object", False, ["projinfo", "-k", kind, *rng.choice(FORMATS[:8]), rng.choice(objects[kind])])
    horiz = [c for c in crs if c.type in ("projected", "geographic 2D")]
    vert = [c for c in crs if c.type == "vertical"]
    for _ in cs.until("projinfo-crs", "compound", n["compound"]):
        h = rng.choice(horiz)
        v = overlapping(vert, h)
        if v:
            cs.add("projinfo-crs", "compound", True, ["projinfo", *projinfo_modifiers(), *rng.choice(FORMATS[:8]), f"{h.ref}+{v[0].ref}"])
    for _ in cs.until("projinfo-crs", "proj-string", n["projstring"]):
        p = drawn_projection(rng.choice(PROJECTIONS), ELLPS, UNITS) + ["+type=crs"]
        if rng.random() < 0.2:
            p.append(f"+towgs84={rng.randint(-200, 200)},{rng.randint(-200, 200)},{rng.randint(-200, 200)}")
        mode = rng.choice([FORMATS[rng.randint(0, 7)], ["--identify"], ["--identify", "-o", "PROJ"]])
        cs.add("projinfo-crs", "proj-string", True, ["projinfo", *projinfo_modifiers(), *mode, " ".join(p)])
    for _ in cs.until("projinfo-crs", "edited-wkt", n["edited"]):
        c = rng.choice([x for x in crs if x.type in ("projected", "geographic 2D", "geographic 3D")]).ref
        fmt = rng.choice(["WKT2:2019", "WKT1:GDAL", "WKT1:ESRI"])
        wkt = gold(["projinfo", "-q", "--single-line", "-o", fmt, c]).stdout.strip()
        e = edit_wkt(wkt) if wkt.startswith(("PROJCRS", "GEOGCRS", "PROJCS", "GEOGCS", "GEODCRS")) else None
        if e:
            mode = rng.choice([["-q", "-o", "PROJ"], ["-q", "-o", "WKT2:2019"], ["-q", "-o", "PROJJSON"], ["--identify"],
                               ["--identify", "-q", "-o", "PROJ"], ["-o", "WKT1:ESRI"]])
            cs.add("projinfo-crs", "edited-wkt", True, ["projinfo", *mode, e])
    for flt in ["", "projected", "geographic_2d", "vertical", "compound", "geocentric,allow_deprecated", "geographic_3d"]:
        cs.add("projinfo-crs", "list", False, ["projinfo", "--list-crs", *([flt] if flt else [])])
    for code, b in rng.sample(ext, 10):
        cs.add("projinfo-crs", "list", False, ["projinfo", "--list-crs", "projected", "--area", code])
    by_ref = {c.ref: c for c in crs}
    for _ in cs.until("projinfo-ops", "operations", n["ops"]):
        if rng.random() < 0.4:
            _, s, t, box = rng.choice(ops)
            if s not in by_ref or t not in by_ref:
                continue
        else:
            a = rng.choice([c for c in crs if c.type != "vertical"])
            pair = overlapping(crs, a)
            if not pair:
                continue
            s, t, box = a.ref, pair[0].ref, pair[1]
        o = rng.choice([[], ["--summary"], ["--summary"], ["-o", "PROJ"], ["-o", "PROJ", "-q"], ["-o", "WKT2:2019"]])
        for extra in rng.sample([["--spatial-test", "intersects"], ["--grid-check", rng.choice(["none", "discard_missing", "sort", "known_available"])],
                                 ["--show-superseded"], ["--hide-ballpark"], ["--crs-extent-use", rng.choice(["none", "both", "intersection", "smallest"])],
                                 ["--pivot-crs", rng.choice(["never", "always", "EPSG:4326", "if_no_direct_transformation"])],
                                 ["--area", rng.choice(ext)[0]], ["--accuracy", rng.choice(["1", "5"])],
                                 ["--allow-ellipsoidal-height-as-vertical-crs"], ["--authority", "EPSG"]], rng.choice([0, 1, 1, 2])):
            o += extra
        cs.add("projinfo-ops", "operations", True, ["projinfo", *o, "-s", s, "-t", t])


def gen_usage(cs: Cases):
    progs = ["proj", "invproj", "cs2cs", "cct", "geod", "invgeod", "projinfo"]
    for p in progs:
        for a in (["--help"], ["-h"], ["--version"], ["--bogus-option"], ["-"]):
            cs.add("usage", "help", False, [p, *a])
    for argv in (["proj", "-l"], ["proj", "-lp"], ["proj", "-lP"], ["proj", "-le"], ["proj", "-lu"], ["proj", "-lm"],
                 ["cs2cs", "-l"], ["cs2cs", "-le"], ["cs2cs", "-lu"], ["geod", "-le"], ["geod", "-lu"], ["invproj", "-l=utm"],
                 ["proj", "-l=tmerc"], ["proj", "-l=lcc"], ["cs2cs", "-lP"]):
        cs.add("usage", "list", False, argv)
    errors = [
        (["proj"], "1 2\n"), (["proj", "+proj=nonexistent"], "1 2\n"), (["proj", "+proj=utm"], "1 2\n"),
        (["proj", "+proj=lcc", "+lat_1=91"], "1 2\n"), (["proj", "-f"], ""), (["proj", "+proj=merc", "missing.txt"], ""),
        (["cs2cs", "EPSG:4326"], "1 2\n"), (["cs2cs", "EPSG:99999", "EPSG:4326"], "1 2\n"), (["cs2cs", "FOO:1", "EPSG:4326"], "1 2\n"),
        (["cs2cs", "EPSG:4326", "EPSG:32631", "missing.txt"], ""), (["cs2cs", "-d"], ""), (["cs2cs", "EPSG:4326", "EPSG:5714"], "1 2\n"),
        (["cct"], "1 2\n"), (["cct", "+proj=nonexistent"], "1 2\n"), (["cct", "+proj=utm", "+zone=32", "missing.txt"], ""),
        (["cct", "-c", "a,b"], ""), (["cct", "-d"], ""), (["geod"], "1 2 3 4\n"), (["geod", "+ellps=nonexistent", "-I"], "1 2 3 4\n"),
        (["geod", "+ellps=WGS84", "-I"], "not numbers\n"), (["projinfo"], ""), (["projinfo", "EPSG:99999"], ""),
        (["projinfo", "-s", "EPSG:4326"], ""), (["projinfo", "-o", "NOPE", "EPSG:4326"], ""), (["projinfo", "-k", "nope", "EPSG:4326"], ""),
        (["projinfo", "+proj=nonsense"], ""), (["projinfo", "-s", "EPSG:4326", "-t", "EPSG:99999"], ""),
        (["projinfo", "GEOGCS[broken"], ""), (["projinfo", "--spatial-test", "bogus", "-s", "EPSG:4326", "-t", "EPSG:4258"], ""),
    ]
    for argv, stdin in errors:
        cs.add("usage", "error", False, argv, stdin.splitlines() if stdin else [])
    for name in ["WGS 84", "NAD83 / UTM zone 17N", "ETRS89 / LAEA Europe", "Lambert 93", "OSGB36"]:
        cs.add("usage", "name-search", False, ["projinfo", "-q", "-o", "PROJ", name])


PROJECTIONS = ELLPS = UNITS = GEOD_ELLPS = GEOD_UNITS = GEOIDS = HGRIDS = None


def main():
    global PROJECTIONS, ELLPS, UNITS, GEOD_ELLPS, GEOD_UNITS, GEOIDS, HGRIDS
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--scale", type=float, default=1.0)
    a = ap.parse_args()
    PROJECTIONS = names_of_list(["proj", "-l"])
    ELLPS = names_of_list(["proj", "-le"])
    UNITS = names_of_list(["proj", "-lu"])
    GEOD_ELLPS = names_of_list(["geod", "-le"])
    GEOD_UNITS = names_of_list(["geod", "-lu"])
    import os
    grids = sorted(os.listdir(GRIDS))
    GEOIDS = [g for g in grids if g.endswith(".tif") and re.search(r"egm|geoid|GEOID|hBG|CGG|AGQG", g)] or ["us_nga_egm96_15.tif"]
    HGRIDS = [g for g in grids if g.endswith(".tif") and re.search(r"ntv2|NTv2|conus|alaska|BETA2007|ntf_r93|nzgd2kgrid|rdtrans|AT_GIS|bd72", g)] or ["ca_nrc_ntv2_0.tif"]
    db = connect()
    crs = crs_list(db)
    by_ref = {c.ref: c for c in crs}
    ops = operations(db, "grid_transformation") + operations(db, "helmert_transformation") + operations(db, "concatenated_operation")
    ext = extents(db)
    objects = {"datum": simple_refs(db, "geodetic_datum"), "ellipsoid": simple_refs(db, "ellipsoid"),
               "operation": [o[0] for o in ops] + simple_refs(db, "conversion")[:2000],
               "ensemble": [f"EPSG:{c}" for (c,) in db.execute("SELECT DISTINCT ensemble_code FROM geodetic_datum_ensemble_member WHERE ensemble_auth_name = 'EPSG'")]}
    s = a.scale
    N = lambda x: max(1, round(x * s))
    cs = Cases()
    gen_usage(cs)
    gen_cs2cs(cs, crs, by_ref, ops, ext, {"geog": N(1200), "pair": N(800), "inverse": N(500), "grid": N(500),
                                          "projstring": N(300), "epoch": N(150), "area": N(200), "file": N(100)})
    gen_proj(cs, {"forward": N(1500), "inverse": N(700)})
    gen_cct(cs, ops, by_ref, {"pipeline": N(800), "operation": N(600)})
    gen_geod(cs, {"inverse": N(500), "direct": N(400), "line": N(200)})
    gen_projinfo(cs, crs, crs, ops, ext, objects, {"code": N(600), "object": N(150), "compound": N(300),
                                                   "projstring": N(500), "edited": N(500), "ops": N(1500)})
    with open(a.out, "w") as f:
        for c in cs.items:
            f.write(json.dumps(c) + "\n")
    import collections
    print(json.dumps(collections.Counter(f"{c['family']}/{c['kind']}" for c in cs.items), indent=1))
    print(len(cs.items), "cases")


if __name__ == "__main__":
    main()
