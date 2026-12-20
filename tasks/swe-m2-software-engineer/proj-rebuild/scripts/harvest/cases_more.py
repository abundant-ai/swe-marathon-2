"""Generates the cases of the second harvest, each tagged with its step: more transformation cases
for step 2 (datum shifts in PROJ strings, more pipeline operations), C API call scripts for step 4
(run by proj-api), and network-grid runs for step 5, with the CDN folder they are served from.
Runs in the agent's image, next to the installed PROJ.

    python3 cases_more.py OUT.jsonl CDN_DIR [--scale S]

Lines are as in cases.py, plus "step" and, for network runs, "env". CDN_DIR receives copies of
some of PROJ's grids under names no installation has (so they can only come from the server) and
a files.geojson describing them for projsync.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cases as C  # noqa: E402

rng = random.Random(20261126)
C.rng = rng
ENDPOINT = "http://127.0.0.1:47613"
NET = {"PROJ_NETWORK": "ON", "PROJ_NETWORK_ENDPOINT": ENDPOINT}


class Cases(C.Cases):
    def add(self, family, kind, hidden, argv, lines=None, files=None, step=None, env=None):
        super().add(family, kind, hidden, argv, lines, files)
        self.items[-1]["id"] = f"m{self.items[-1]['id']}"
        self.items[-1]["step"] = step
        if env:
            self.items[-1]["env"] = env


# ---------------------------------------------------------------- step 2: datum shifts, operations

DATUMS = None
_BOXES: dict = {}


def grid_box(name: str):
    """(west, south, east, north) of a grid in degrees, from proj-api's grid_info."""
    if name not in _BOXES:
        info = subprocess.run(["proj-api"], input=f"grid_info\t{name}\n", capture_output=True, text=True).stdout
        ll = re.search(r"lowerleft (\S+) (\S+)", info)
        ur = re.search(r"upperright (\S+) (\S+)", info)
        b = (float(ll[1]), float(ll[2]), float(ur[1]), float(ur[2])) if ll and ur else None
        _BOXES[name] = b if b and b[2] > b[0] and b[3] > b[1] else None
    return _BOXES[name]


def grid_point(grids: list[str]):
    """A point (lon, lat) inside one of the grids found in the arguments, else anywhere."""
    for g in grids:
        b = grid_box(g.lstrip("@").split(",")[0])
        if b:
            return inside(b)
    lat, lon = C.global_point()
    return lon, lat


def grids_in(tokens: list[str]) -> list[str]:
    return [t.split("=", 1)[1] for t in tokens if re.match(r"\+(nadgrids|geoidgrids|grids)=", t)]


def datum_part(geographic: bool) -> list[str]:
    """How a PROJ string fixes its datum (grids only on a geographic base)."""
    e = rng.choice(C.ELLPS)
    if not geographic:
        return rng.choice([[f"+datum={rng.choice(DATUMS)}"],
                           [f"+ellps={e}", "+towgs84=" + ",".join(f"{rng.uniform(-400, 400):.3f}" for _ in range(3))],
                           [f"+ellps={e}"]])
    return rng.choice([
        [f"+datum={rng.choice(DATUMS)}"],
        [f"+ellps={e}", "+towgs84=" + ",".join(f"{rng.uniform(-400, 400):.3f}" for _ in range(3))],
        [f"+ellps={e}", "+towgs84=" + ",".join([f"{rng.uniform(-400, 400):.3f}" for _ in range(3)]
                                              + [f"{rng.uniform(-3, 3):.4f}" for _ in range(3)]
                                              + [f"{rng.uniform(-10, 10):.4f}"])],
        [f"+ellps={e}", f"+nadgrids={rng.choice(['', '@'])}{rng.choice(C.HGRIDS)}"],
        [f"+ellps={e}", f"+nadgrids=@{rng.choice(C.HGRIDS)},@null"],
        ["+ellps=GRS80", "+towgs84=0,0,0", f"+geoidgrids={rng.choice(C.GEOIDS)}"],
        [f"+ellps={e}", rng.choice(["+pm=paris", "+pm=ferro", f"+pm={rng.uniform(-20, 20):.4f}"])],
    ])


def crs_string() -> list[str]:
    proj = [t for t in C.drawn_projection(rng.choice(C.PROJECTIONS), C.ELLPS, C.UNITS)
            if not re.match(r"\+(ellps|R|a|b|rf|f|es|e|datum|units|to_meter)=", t)]
    base = rng.choice([["+proj=longlat"], ["+proj=latlong"], ["+proj=geocent"], ["+proj=geocent"],
                       proj + ["+units=" + rng.choice(["m", "km", "us-ft"])], proj])
    extra = rng.choice([[], [], ["+axis=neu"], ["+vunits=ft"], ["+no_defs"], ["+over"]])
    return base + datum_part(base[0] in ("+proj=longlat", "+proj=latlong")) + extra


def gen_step2(cs: Cases, n: int):
    for _ in cs.until("cs2cs", "datum-shift", n):
        src, dst = crs_string(), crs_string()
        opts = C.cs2cs_options()
        opts = [o for o in opts if o not in ("--only-best", "--no-ballpark", "--authority", "EPSG", "--accuracy", "0.5", "1", "10")]
        argv = ["cs2cs", *opts, *src, "+to", *dst] if rng.random() < 0.85 else ["cs2cs", *opts, " ".join(src), " ".join(dst)]
        lines = []
        g = grids_in(src + dst)
        for _ in range(rng.randint(2, 5)):
            lon, lat = grid_point(g) if g and rng.random() < 0.85 else C.global_point()[::-1]
            z = f" {rng.uniform(-50, 900):.2f}" if rng.random() < 0.5 else ""
            lines.append(f"{lon:.7f} {lat:.7f}{z}" if "-r" not in opts else f"{lat:.7f} {lon:.7f}{z}")
        if src[0] == "+proj=geocent":
            lines = [f"{rng.uniform(-6.4e6, 6.4e6):.3f} {rng.uniform(-6.4e6, 6.4e6):.3f} {rng.uniform(-6.4e6, 6.4e6):.3f}"
                     for _ in lines]
        if src[0] != "+proj=longlat" and src[0] != "+proj=latlong" and src[0] != "+proj=geocent":
            # projected source: run the forward first so the input is in its plane
            fwd = C.forward_points(["cs2cs", "-f", "%.6f", "+proj=longlat", "+datum=WGS84", "+to", *src],
                                   "".join(l.split(" ", 2)[0] + " " + l.split(" ", 2)[1] + "\n" for l in lines
                                           if not l.startswith("#")), 2)
            lines = fwd or lines
        cs.add("cs2cs", "datum-shift", True, argv, C.mixed(lines), step=2)
    for _ in cs.until("cct", "operations", n):
        p = more_operation()
        base = []
        g = grids_in(p)
        for _ in range(rng.randint(2, 4)):
            lon, lat = grid_point(g) if g and rng.random() < 0.85 else C.global_point()[::-1]
            base.append([lon, lat])
        if any(s in p for s in ("+proj=affine", "+proj=topocentric", "+proj=deformation", "+proj=xyzgridshift")):
            base = [[rng.uniform(-6.4e6, 6.4e6), rng.uniform(-6.4e6, 6.4e6), rng.uniform(-6.4e6, 6.4e6)] for _ in base]
        opts, shape = C.cct_options()
        args = ["cct", *opts, *p]
        cs.add("cct", "operations", True, args, C.mixed(C.cct_lines(base, shape, "-s" in opts)), step=2)


def more_operation() -> list[str]:
    e = rng.choice(C.ELLPS)
    f = lambda a, b, d=4: f"{rng.uniform(a, b):.{d}f}"
    one = rng.choice([
        ["+proj=affine", f"+xoff={f(-1e5, 1e5, 1)}", f"+yoff={f(-1e5, 1e5, 1)}", f"+s11={f(0.5, 2)}",
         f"+s12={f(-0.5, 0.5)}", f"+s21={f(-0.5, 0.5)}", f"+s22={f(0.5, 2)}"],
        ["+proj=geogoffset", f"+dlat={f(-60, 60, 2)}", f"+dlon={f(-60, 60, 2)}", f"+dh={f(-100, 100, 2)}"],
        ["+proj=vertoffset", f"+lat_0={f(-60, 60, 2)}", f"+lon_0={f(-60, 60, 2)}", f"+dh={f(-10, 10, 3)}",
         f"+slope_lat={f(-5, 5, 3)}", f"+slope_lon={f(-5, 5, 3)}", f"+ellps={e}"],
        ["+proj=topocentric", f"+ellps={e}", f"+lat_0={f(-80, 80, 3)}", f"+lon_0={f(-180, 180, 3)}", f"+h_0={f(0, 3000, 1)}"],
        ["+proj=set", f"+v_3={f(-100, 100, 2)}", rng.choice(["+v_4=2020", ""])],
        ["+proj=noop"],
        ["+proj=cart", f"+ellps={e}"],
        ["+proj=geoc", f"+ellps={e}"],
        ["+proj=unitconvert", f"+xy_in={rng.choice(['deg', 'rad', 'grad'])}", f"+xy_out={rng.choice(['deg', 'rad', 'grad'])}",
         f"+t_in={rng.choice(['decimalyear', 'gps_week', 'yyyymmdd', 'mjd'])}", f"+t_out={rng.choice(['decimalyear', 'mjd'])}"],
        ["+proj=helmert", "+x=0.1", "+y=-0.2", "+z=0.3", "+dx=0.001", "+dy=0.002", "+dz=-0.001", "+t_epoch=2010",
         "+convention=position_vector", rng.choice(["", "+exact"])],
        ["+proj=molobadekas", f"+ellps={e}", f"+x={f(-300, 300, 2)}", f"+y={f(-300, 300, 2)}", f"+z={f(-300, 300, 2)}",
         f"+rx={f(-3, 3)}", f"+ry={f(-3, 3)}", f"+rz={f(-3, 3)}", f"+s={f(-5, 5)}",
         f"+px={f(-6e6, 6e6, 1)}", f"+py={f(-6e6, 6e6, 1)}", f"+pz={f(-6e6, 6e6, 1)}", "+convention=coordinate_frame"],
        ["+proj=axisswap", f"+order={rng.choice(['2,1', '-2,1', '1,-2,3', '2,1,-3,4'])}"],
        ["+proj=hgridshift", f"+grids={rng.choice(C.HGRIDS)}", rng.choice(["", "+inv"])],
        ["+proj=vgridshift", f"+grids={rng.choice(C.GEOIDS)}", f"+multiplier={rng.choice(['1', '-1', '0.3048'])}"],
    ])
    one = [x for x in one if x]
    if rng.random() < 0.4:
        return one
    out = ["+proj=pipeline"]
    for s in [one, rng.choice([["+proj=noop"], ["+proj=axisswap", "+order=2,1"], one])]:
        out += ["+step", *([rng.choice(["+inv", "+omit_fwd", "+omit_inv"])] if rng.random() < 0.2 else []), *s]
    return out


# ---------------------------------------------------------------- step 4: C API call scripts

def script(calls: list[list]) -> str:
    return "".join("\t".join(str(x).replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")
                             for x in c) + "\n" for c in calls)


def pt(lon_lat=None, h=None) -> list[str]:
    lat, lon = C.global_point() if lon_lat is None else lon_lat
    return [f"{lon:.6f}", f"{lat:.6f}", f"{h if h is not None else rng.uniform(-50, 900):.3f}", "0"]


class Api:
    """Builds one call script while tracking object numbers."""

    def __init__(self):
        self.calls, self.n, self.lists = [], 0, 0

    def call(self, *c):
        self.calls.append(list(c))

    def obj(self, *c) -> str:
        """A call that creates an object (if it succeeds; a NULL keeps the numbering)."""
        self.calls.append(list(c))
        self.n += 1
        return f"${self.n}"


def api_transform(crs, by_ref, ops) -> list:
    a = Api()
    r = rng.random()
    if r < 0.35:
        p = a.obj("create", " ".join(C.drawn_projection(rng.choice(C.PROJECTIONS), C.ELLPS, C.UNITS)))
        a.call("pj_info", p)
        a.call("angular", p, "fwd")
        for _ in range(rng.randint(1, 3)):
            lat, lon = C.global_point()
            a.call("trans", p, "fwd", f"{lon * 0.0174532925199433:.10f}", f"{lat * 0.0174532925199433:.10f}", "0", "0")
        a.call("factors", p, *pt()[:2])
        a.call("roundtrip", p, "fwd", rng.randint(1, 100), *[f"{v * 0.0174532925199433:.10f}" for v in map(float, pt()[:2])], "0", "0")
    elif r < 0.55:
        p = a.obj("create", " ".join(C.pipeline()))
        a.call("pj_info", p)
        a.call("angular", p, rng.choice(["fwd", "inv"]))
        a.call("trans_array", p, rng.choice(["fwd", "inv"]), *sum((pt() for _ in range(rng.randint(1, 4))), []))
    elif r < 0.85:
        op, s, t, box = rng.choice(ops)
        src, dst = (s, t) if rng.random() < 0.8 else (rng.choice(C.GEOG_SOURCES), t)
        area = [f"{box.w:.4f}", f"{box.s:.4f}", f"{box.e:.4f}", f"{box.n:.4f}"] if rng.random() < 0.4 else []
        p = a.obj("crs_to_crs", src, dst, *area)
        if rng.random() < 0.5:
            p = a.obj("normalize", p)
        for _ in range(rng.randint(1, 3)):
            lat, lon = C.point(box)
            a.call("trans", p, rng.choice(["fwd", "fwd", "inv"]), f"{lat:.7f}", f"{lon:.7f}", f"{rng.uniform(0, 500):.2f}", "0")
            a.call("last_op", p)
        if rng.random() < 0.5:
            a.call("trans_bounds", p, "fwd", f"{box.s:.3f}", f"{box.w:.3f}", f"{box.n:.3f}", f"{box.e:.3f}", rng.choice([0, 5, 21]))
    else:
        g = a.obj("create", f"+proj=longlat +ellps={rng.choice(C.GEOD_ELLPS)}")
        for _ in range(rng.randint(1, 3)):
            a.call("geod", g, *pt()[:2], *pt()[:2])
            a.call("geod_direct", g, *pt()[:2], f"{rng.uniform(-180, 360):.4f}", f"{rng.uniform(0, 2e7):.2f}")
    return a.calls


def api_objects(crs, objects) -> list:
    a = Api()
    c = rng.choice(crs)
    if rng.random() < 0.7:
        o = a.obj("create", c.ref)
    else:
        auth, code = c.ref.split(":", 1)
        o = a.obj("from_database", auth, code, 3, rng.choice([0, 1]))
    a.call("describe", o)
    for _ in range(rng.randint(1, 3)):
        what = rng.choice(["wkt", "wkt", "projstr", "projjson"])
        if what == "wkt":
            a.call("wkt", o, rng.randint(0, 5), *rng.sample(["MULTILINE=NO", "INDENTATION_WIDTH=2", "OUTPUT_AXIS=YES",
                                                             "OUTPUT_AXIS=NO", "STRICT=NO", "OUTPUT_ID=NO"], rng.randint(0, 2)))
        elif what == "projstr":
            a.call("projstr", o, rng.choice([4, 5]), *rng.sample(["USE_APPROX_TMERC=YES", "MULTILINE=YES"], rng.randint(0, 1)))
        else:
            a.call("projjson", o, *rng.sample(["MULTILINE=NO", "INDENTATION_WIDTH=4", "SCHEMA=", "OUTPUT_ID=NO"], rng.randint(0, 2)))
    for what in rng.sample(["geodetic_crs", "horizontal_datum", "datum", "datum_ensemble", "datum_forced",
                            "coordinate_system", "coordoperation", "ellipsoid", "prime_meridian", "source_crs",
                            "target_crs", "bound_to_wgs84", "promote_3d", "demote_2d"], rng.randint(2, 5)):
        x = a.obj("get", what, o)
        follow = {"coordinate_system": "cs", "coordoperation": "operation", "ellipsoid": "ellipsoid_params",
                  "prime_meridian": "pm_params", "datum_ensemble": "ensemble", "datum": "frame_epoch",
                  "datum_forced": "describe", "geodetic_crs": "describe"}.get(what)
        if follow:
            a.call(follow, x)
        elif rng.random() < 0.5:
            a.call("wkt", x, rng.randint(0, 5), "MULTILINE=NO")
    a.call("crs_flags", o)
    if rng.random() < 0.4:
        a.call("identify", o, rng.choice(["EPSG", "-", "ESRI", "IGNF"]))
    if rng.random() < 0.3:
        a.call("non_deprecated", o)
    if rng.random() < 0.4:
        other = a.obj("create", rng.choice(crs).ref if rng.random() < 0.5 else c.ref)
        a.call("equiv", o, other, rng.randint(0, 2))
    if rng.random() < 0.4:
        x = a.obj(rng.choice(["alter_name", "alter_id"]), o, *(["Renamed CRS"] if rng.random() < 0.5 else ["MYAUTH", "1234"]))
        a.call("wkt", x, 2, "MULTILINE=NO")
    if rng.random() < 0.3:
        x = a.obj("alter_linear", o, rng.choice(["foot", "US survey foot", "kilometre"]),
                  rng.choice(["0.3048", "0.304800609601219", "1000"]), "-", "-")
        a.call("projstr", x, 5)
    if rng.random() < 0.3:
        w = C.gold(["projinfo", "-o", "WKT2:2019", "--single-line", "-q", c.ref]).stdout.strip()
        e = C.edit_wkt(w) if w and rng.random() < 0.6 else w
        if e:
            x = a.obj("from_wkt", e, *rng.sample(["STRICT=NO", "UNSET_IDENTIFIERS_IF_INCOMPATIBLE_DEF=NO"], rng.randint(0, 1)))
            a.call("describe", x)
            a.call("wkt_dialect", e)
    return a.calls


def api_database(objects) -> list:
    a = Api()
    for _ in range(rng.randint(1, 3)):
        r = rng.randrange(10)
        auth = rng.choice(["EPSG", "ESRI", "IGNF", "OGC", "PROJ", "NKG", "IAU_2015", "NOPE"])
        if r == 0:
            a.call("authorities")
        elif r == 1:
            a.call("codes", auth, rng.choice([1, 3, 7, 8, 9, 10, 12, 13, 14, 15, 16, 21, 22, 23]), rng.choice([0, 1]),
                   rng.choice([5, 20]))
        elif r == 2:
            lat, lon = C.global_point()
            box = [f"{lon - 2:.2f}", f"{lat - 2:.2f}", f"{lon + 2:.2f}", f"{lat + 2:.2f}"] if rng.random() < 0.6 else []
            types = rng.sample(["9", "10", "12", "13", "15", "14", "16"], rng.randint(0, 2)) if box else []
            a.call("crs_info", rng.choice([auth, "-"]), rng.choice([0, 1]), *box, *([rng.choice([0, 1])] + types if box else []))
        elif r == 3:
            a.call("units", rng.choice(["EPSG", "-", "PROJ"]), rng.choice(["linear", "angular", "scale", "time", "-"]), rng.choice([0, 1]))
        elif r == 4:
            a.call("uom", "EPSG", rng.choice(["9001", "9002", "9003", "9102", "9105", "9122", "9201", "1024", "9999", "9030"]))
        elif r == 5:
            a.call("grid_db", rng.choice(C.HGRIDS + C.GEOIDS + ["conus", "ntv1_can.dat", "nonexistent.tif", "BETA2007.gsb"]))
        elif r == 6:
            a.call("celestial", rng.choice(["ESRI", "IAU_2015", "EPSG", "-"]))
        elif r == 7:
            a.call("geoid_models", "EPSG", rng.choice(["5703", "3855", "5773", "9999", "6360", "7837"]))
        elif r == 8:
            d = rng.choice(objects["datum"]).split(":", 1)
            a.call("query_geodetic", rng.choice(["EPSG", "-"]), d[0], d[1], rng.choice(["geographic 2D", "geographic 3D", "geocentric", "-"]))
        else:
            a.call("db_metadata", rng.choice(["DATABASE.LAYOUT.VERSION.MAJOR", "EPSG.VERSION", "EPSG.DATE",
                                              "ESRI.VERSION", "IGNF.VERSION", "PROJ.VERSION", "PROJ_DATA.VERSION", "NOPE"]))
    return a.calls


def api_factory(crs, by_ref, ops) -> list:
    a = Api()
    op, s, t, box = rng.choice(ops)
    src = a.obj("create", s if rng.random() < 0.7 else rng.choice(C.GEOG_SOURCES))
    dst = a.obj("create", t)
    opts = rng.sample([f"ACCURACY={rng.choice(['0.5', '1', '5', '10'])}",
                       f"AREA={box.w:.3f},{box.s:.3f},{box.e:.3f},{box.n:.3f}",
                       f"CRS_EXTENT={rng.randint(0, 3)}", f"SPATIAL={rng.randint(0, 1)}", f"GRID={rng.randint(0, 3)}",
                       f"INTERMEDIATE={rng.randint(0, 2)}", f"BALLPARK={rng.randint(0, 1)}", f"SUPERSEDED={rng.randint(0, 1)}",
                       "AUTH=" + rng.choice(["EPSG", "any", "PROJ"])], rng.randint(0, 4))
    a.call("operations", src, dst, *opts)
    a.lists += 1
    lst = f"@{a.lists}"
    for i in range(rng.randint(1, 2)):
        o = a.obj("list_get", lst, i)
        a.call("operation", o)
        if rng.random() < 0.5:
            a.call("projstr", o, 5)
        if rng.random() < 0.3:
            a.call("concat_step", o, 0)
    lat, lon = C.point(box)
    a.call("suggested", lst, "fwd", f"{lat:.6f}", f"{lon:.6f}", "0", "0")
    if rng.random() < 0.5:
        p = a.obj("crs_to_crs_pj", src, dst, *rng.sample(["AUTHORITY=EPSG", "ACCURACY=1", "ALLOW_BALLPARK=NO",
                                                          "ONLY_BEST=YES", "FORCE_OVER=YES"], rng.randint(0, 2)))
        a.call("trans", p, "fwd", f"{lat:.6f}", f"{lon:.6f}", "0", "0")
        a.call("last_op", p)
    return a.calls


def api_construct() -> list:
    a = Api()
    e = rng.choice([("GRS 1980", "6378137", "298.257222101"), ("WGS 84", "6378137", "298.257223563"),
                    ("Clarke 1866", "6378206.4", "294.978698213898"), ("Sphere", "6371000", "0")])
    cs = a.obj("cs_ellipsoidal_2d", rng.choice([0, 1]), rng.choice(["degree", "grad", "-"]),
               rng.choice(["0.0174532925199433", "0.015707963267949", "0"]))
    a.call("cs", cs)
    g = a.obj("geographic_crs", "My geographic CRS", "My datum", e[0], e[1], e[2],
              rng.choice(["Greenwich", "Paris"]), rng.choice(["0", "2.33722917"]), "degree", "0.0174532925199433", cs)
    a.call("describe", g)
    conv = rng.choice([("conv_utm", rng.randint(1, 60), rng.randint(0, 1)),
                       ("conv_tmerc", f"{rng.uniform(-60, 60):.2f}", f"{rng.uniform(-180, 180):.2f}", f"{rng.uniform(0.99, 1):.6f}", "500000", "0"),
                       ("conv_lcc2sp", "46.5", "3", "49", "44", "700000", "6600000"),
                       ("conv_laea", f"{rng.uniform(-90, 90):.1f}", f"{rng.uniform(-180, 180):.1f}", "4321000", "3210000"),
                       ("conv_polar_stere", rng.choice(["90", "-90", "45"]), "0", "0.994", "2000000", "2000000"),
                       ("conv_merc", "0", f"{rng.uniform(-180, 180):.1f}", "1", "0", "0")])
    cv = a.obj(*conv)
    a.call("operation", cv)
    pcs = a.obj("cs_cartesian_2d", rng.randint(0, 4), rng.choice(["metre", "foot", "-"]), rng.choice(["1", "0.3048"]))
    p = a.obj("projected_crs", "My projected CRS", g, cv, pcs)
    for f in rng.sample(["wkt", "projstr", "projjson", "describe"], 2):
        a.call(*{"wkt": [f, p, rng.randint(0, 5), "MULTILINE=NO"], "projstr": [f, p, 5], "projjson": [f, p, "MULTILINE=NO"],
                 "describe": [f, p]}[f])
    if rng.random() < 0.5:
        x = a.obj("create", "+proj=longlat +ellps=GRS80")
        a.call("equiv", g, x, rng.randint(0, 2))
    if rng.random() < 0.4:
        v = a.obj("create", rng.choice(["EPSG:5703", "EPSG:3855", "EPSG:5773"]))
        c = a.obj("compound", "My compound", p, v)
        a.call("wkt", c, 2, "MULTILINE=NO")
    if rng.random() < 0.3:
        a.call("suggest_code", p, rng.choice(["EPSG", "MYAUTH"]), rng.choice([0, 1]))
    if rng.random() < 0.3:
        gc = a.obj("geocentric_crs", "My geocentric", "My datum", e[0], e[1], e[2], "Greenwich", "0", "degree",
                   "0.0174532925199433", "metre", "1")
        a.call("projstr", gc, 5)
    return a.calls


def api_errors(crs) -> list:
    a = Api()
    for _ in range(rng.randint(2, 4)):
        r = rng.randrange(8)
        if r == 0:
            a.obj("create", rng.choice(["+proj=nonexistent", "+proj=utm", "+proj=tmerc +k=0", "EPSG:99999", "foo",
                                        "+proj=lcc +lat_1=91", "+proj=pipeline +step +proj=foo", "+init=epsg:4326"]))
        elif r == 1:
            a.call("errno_string", rng.choice([0, 1024, 1025, 1026, 1027, 1028, 1029, 2048, 2049, 4096, 4097, 4098, 9999, -1]))
        elif r == 2:
            p = a.obj("create", rng.choice(["+proj=ortho +lat_0=40 +lon_0=-100", "+proj=merc", "+proj=tmerc +ellps=WGS84",
                                            "+proj=geos +h=35785831"]))
            a.call("trans", p, rng.choice(["fwd", "inv"]), *rng.choice([["3.1", "0", "0", "0"], ["0", "1.6", "0", "0"],
                                                                       ["1e10", "1e10", "0", "0"], ["nan", "0", "0", "0"]]))
        elif r == 3:
            a.call("dmstor", rng.choice(["12d30'N", "12d30'15.5\"W", "abc", "100d", "-45.5", "12d70'", "1e3d", ""]))
        elif r == 4:
            a.call("rtodms", f"{rng.uniform(-4, 4):.8f}", rng.choice(["N", "E"]), rng.choice(["S", "W"]))
        elif r == 5:
            o = a.obj("create", rng.choice(crs).ref)
            a.call("get", rng.choice(["source_crs", "target_crs", "coordoperation", "datum_ensemble"]), o)
            a.call("operation", o)
        elif r == 6:
            a.obj("from_wkt", rng.choice(["GEOGCS[broken", "PROJCRS[\"x\",BASEGEOGCRS[\"y\"]]", "nonsense",
                                          'GEOGCRS["WGS 84",DATUM["World Geodetic System 1984",ELLIPSOID["WGS 84",6378137,298.257223563]],CS[ellipsoidal,2],AXIS["latitude",north],AXIS["longitude",east],UNIT["degree",0.0174532925199433]]']))
        else:
            a.obj("crs_to_crs", rng.choice(["EPSG:4326", "EPSG:99999"]), rng.choice(["EPSG:4979", "nonsense", "EPSG:3857"]))
    return a.calls


def api_misc() -> list:
    a = Api()
    for _ in range(rng.randint(1, 3)):
        r = rng.randrange(7)
        if r == 0:
            a.call("info")
        elif r == 1:
            a.call("lists", rng.choice(["operations", "ellps", "prime_meridians"]))
        elif r == 2:
            a.call("grid_info", rng.choice(C.HGRIDS + C.GEOIDS + ["nonexistent.tif", "null", "conus"]))
        elif r == 3:
            a.call("angles", f"{rng.uniform(-400, 400):.6f}")
        elif r == 4:
            a.call("xy_dist", *[f"{rng.uniform(-1e6, 1e6):.3f}" for _ in range(6)])
        elif r == 5:
            a.call("init_rules", rng.choice([0, 1]))
            a.obj("create", rng.choice(["+init=epsg:4326", "+init=ITRF2014:ITRF2008", "+init=IGNF:LAMB93", "+init=nad27:3502"]))
        else:
            p = a.obj("create_argv", *rng.choice([["proj=utm", "zone=33", "ellps=WGS84"], ["proj=merc", "lat_ts=45"],
                                                 ["proj=pipeline", "step", "proj=axisswap", "order=2,1"], ["foo=bar"]]))
            a.call("pj_info", p)
    return a.calls


def gen_step4(cs: Cases, crs, by_ref, ops, objects, n: dict):
    makers = {"transform": lambda: api_transform(crs, by_ref, ops), "objects": lambda: api_objects(crs, objects),
              "database": lambda: api_database(objects), "factory": lambda: api_factory(crs, by_ref, ops),
              "construct": api_construct, "errors": lambda: api_errors(crs), "misc": api_misc}
    fam = {"transform": "c-api-coordinates", "misc": "c-api-coordinates", "errors": "c-api-coordinates",
           "objects": "c-api-objects", "construct": "c-api-objects", "database": "c-api-database", "factory": "c-api-database"}
    for kind, make in makers.items():
        for _ in cs.until(fam[kind], kind, n[kind]):
            calls = make()
            hidden = kind not in ("misc", "database")
            cs.add(fam[kind], kind, hidden, ["proj-api"], [l for l in script(calls).splitlines()], step=4)


# ---------------------------------------------------------------- step 5: grids from a server

def make_cdn(cdn: str) -> list[dict]:
    """Copies some grids into `cdn` under new names and writes files.geojson. Returns the entries
    (name, kind, original, box)."""
    os.makedirs(cdn, exist_ok=True)
    pool = [g for g in sorted(os.listdir(C.GRIDS)) if g.endswith(".tif") and os.path.getsize(os.path.join(C.GRIDS, g)) < 4_000_000]
    h = [g for g in pool if g in C.HGRIDS]
    v = [g for g in pool if g in C.GEOIDS]
    chosen = rng.sample(h, min(10, len(h))) + rng.sample(v, min(10, len(v)))
    entries, features = [], []
    for i, g in enumerate(chosen):
        name = f"zz_cdn{i:02d}_{g}"
        shutil.copy(os.path.join(C.GRIDS, g), os.path.join(cdn, name))
        box = grid_box(g) or (-180, -90, 180, 90)
        kind = "h" if g in h else "v"
        entries.append({"name": name, "kind": kind, "original": g, "box": box})
        w, s, e, n = box
        props = {"name": name, "source_id": f"zz_{rng.choice(['agency_a', 'agency_b', 'agency_c'])}",
                 "area_of_use": rng.choice(["Testland", "Northern Testland", "Southern Testland", "World"]),
                 "time_sensitive": rng.choice(["no", "yes"]), "file_size": os.path.getsize(os.path.join(cdn, name))}
        if rng.random() < 0.3:
            props["version_added"] = rng.choice(["1.0", "1.8", "99.0"])
        if rng.random() < 0.15:
            props["version_removed"] = rng.choice(["1.0", "99.0"])
        features.append({"type": "Feature", "properties": props,
                         "geometry": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}})
    # listed but not on the server: downloads fail
    features.append({"type": "Feature", "properties": {"name": "zz_missing_grid.tif", "source_id": "zz_agency_a",
                                                       "area_of_use": "Testland", "file_size": 1234},
                     "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}})
    with open(os.path.join(cdn, "files.geojson"), "w") as f:
        json.dump({"type": "FeatureCollection", "features": features}, f, indent=1)
    return entries


def inside(box, margin=0.15) -> tuple[float, float]:
    w, s, e, n = box
    return (rng.uniform(w + (e - w) * margin, e - (e - w) * margin), rng.uniform(s + (n - s) * margin, n - (n - s) * margin))


def gen_step5(cs: Cases, entries: list[dict], n: dict):
    h = [e for e in entries if e["kind"] == "h"]
    v = [e for e in entries if e["kind"] == "v"]
    for _ in cs.until("network", "cct", n["cct"]):
        e = rng.choice(entries)
        op = (["+proj=hgridshift", f"+grids={e['name']}"] if e["kind"] == "h" else
              ["+proj=vgridshift", f"+grids={e['name']}", f"+multiplier={rng.choice(['1', '-1'])}"])
        if rng.random() < 0.3:
            op = ["+proj=pipeline", "+step", "+proj=axisswap", "+order=2,1", "+step", *op, "+step", "+proj=axisswap", "+order=2,1"]
            pts = [inside(e["box"])[::-1] for _ in range(rng.randint(1, 4))]
        else:
            pts = [inside(e["box"]) for _ in range(rng.randint(1, 4))]
        opts, shape = C.cct_options()
        lines = C.cct_lines([[x, y, rng.uniform(0, 500)] for x, y in pts], shape, "-s" in opts)
        env = NET if rng.random() < 0.85 else rng.choice([{}, {"PROJ_NETWORK": "OFF", "PROJ_NETWORK_ENDPOINT": ENDPOINT},
                                                          {"PROJ_NETWORK": "ON", "PROJ_NETWORK_ENDPOINT": "http://127.0.0.1:47614"}])
        cs.add("network", "cct", True, ["cct", *opts, *op], C.mixed(lines), step=5, env=env)
    for _ in cs.until("network", "cs2cs", n["cs2cs"]):
        e = rng.choice(entries)
        grid = e["name"] if rng.random() < 0.9 else rng.choice(["zz_missing_grid.tif", "zz_not_listed.tif"])
        grid = ("@" if rng.random() < 0.2 else "") + grid
        if e["kind"] == "h":
            src = ["+proj=longlat", f"+ellps={rng.choice(C.ELLPS)}", f"+nadgrids={grid}"]
            dst = ["+proj=longlat", "+datum=WGS84"]
        else:
            src = ["+proj=longlat", "+ellps=GRS80", "+towgs84=0,0,0", f"+geoidgrids={grid}"]
            dst = ["+proj=longlat", "+ellps=GRS80", "+towgs84=0,0,0"]
        if rng.random() < 0.5:
            src, dst = dst, src
        opts = [o for o in C.cs2cs_options() if o not in ("--only-best", "--no-ballpark", "--authority", "EPSG", "-r")]
        lines = [f"{x:.6f} {y:.6f} {rng.uniform(0, 500):.2f}" for x, y in (inside(e["box"]) for _ in range(rng.randint(1, 4)))]
        env = NET if rng.random() < 0.85 else {"PROJ_NETWORK": "OFF"}
        cs.add("network", "cs2cs", True, ["cs2cs", *opts, *src, "+to", *dst], C.mixed(lines), step=5, env=env)
    for _ in cs.until("network", "api", n["api"]):
        e = rng.choice(entries)
        a = Api()
        if rng.random() < 0.5:
            a.call("network", rng.choice([0, 1, 1]))
            a.call("endpoint", rng.choice([ENDPOINT, ENDPOINT, "http://127.0.0.1:47614"]))
        if rng.random() < 0.3:
            a.call("grid_cache", rng.choice(["enable", "max_size", "ttl", "clear"]), rng.choice([0, 1, 300]))
        if rng.random() < 0.4:
            a.call("download_needed", rng.choice([e["name"], "zz_missing_grid.tif"]), rng.choice([0, 1]))
        if rng.random() < 0.2:
            a.call("user_dir", 0)
        a.call("grid_info", e["name"])
        p = a.obj("create", f"+proj=hgridshift +grids={e['name']}" if e["kind"] == "h"
                  else f"+proj=vgridshift +grids={e['name']} +multiplier=1")
        x, y = inside(e["box"])
        a.call("trans", p, rng.choice(["fwd", "inv"]), f"{x * 0.0174532925199433:.10f}", f"{y * 0.0174532925199433:.10f}", "100", "0")
        a.call("pj_info", p)
        cs.add("network", "api", True, ["proj-api"], script(a.calls).splitlines(), step=5,
               env=NET if rng.random() < 0.85 else {})
    sources = sorted({"zz_agency_a", "zz_agency_b", "zz_agency_c"})
    for _ in cs.until("network", "projsync", n["projsync"]):
        sel = rng.choice([["--list-files"], ["--all"], ["--source-id", rng.choice(sources + ["?", "zz_agency"])],
                          ["--file", rng.choice([e["name"] for e in entries] + ["?", "zz_cdn0", "zz_missing_grid.tif"])],
                          ["--area-of-use", rng.choice(["Testland", "Northern", "?", "Nowhere"])],
                          ["--bbox", ",".join(f"{c:.2f}" for c in rng.choice(entries)["box"])]])
        extra = rng.sample([["--dry-run"], ["--quiet"], ["--verbose"], ["--exclude-world-coverage"], ["--no-version-filtering"],
                            ["--spatial-test", rng.choice(["contains", "intersects"])]], rng.randint(0, 2))
        if "--bbox" not in sel:
            extra = [x for x in extra if x[0] != "--spatial-test"]
        argv = ["projsync", "--endpoint", rng.choice([ENDPOINT, ENDPOINT, "http://127.0.0.1:47614"]), "--target-dir", "grids",
                *sel, *sum(extra, [])]
        files = {"grids/README": "downloads\n"}
        if rng.random() < 0.1:
            argv = [a for a in argv if a not in ("--target-dir", "grids")]
        cs.add("network", "projsync", sel[0] != "--bbox", argv, [], files, step=5)
    errors = [["projsync"], ["projsync", "--help"], ["projsync", "--endpoint", ENDPOINT],
              ["projsync", "--endpoint", ENDPOINT, "--target-dir", "grids", "--bbox", "1,2,3"],
              ["projsync", "--endpoint", ENDPOINT, "--target-dir", "grids", "--spatial-test", "bogus", "--all"],
              ["projsync", "--endpoint", ENDPOINT, "--local-geojson-file", "nope.geojson", "--all", "--target-dir", "grids"],
              ["projsync", "--bogus"], ["projsync", "--endpoint", ENDPOINT, "--system-directory", "--target-dir", "x", "--all"]]
    for argv in errors:
        cs.add("network", "usage", False, argv, [], {"grids/README": "downloads\n"}, step=5)


# ---------------------------------------------------------------- main

def main():
    global DATUMS
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("cdn")
    ap.add_argument("--scale", type=float, default=1.0)
    a = ap.parse_args()
    C.PROJECTIONS = C.names_of_list(["proj", "-l"])
    C.ELLPS = C.names_of_list(["proj", "-le"])
    C.UNITS = C.names_of_list(["proj", "-lu"])
    C.GEOD_ELLPS = C.names_of_list(["geod", "-le"])
    C.GEOD_UNITS = C.names_of_list(["geod", "-lu"])
    DATUMS = [d for d in C.names_of_list(["proj", "-ld"]) if d] or ["WGS84", "NAD83", "NAD27", "GGRS87", "potsdam"]
    grids = sorted(os.listdir(C.GRIDS))
    C.GEOIDS = [g for g in grids if g.endswith(".tif") and re.search(r"egm|geoid|GEOID|hBG|CGG|AGQG", g)] or ["us_nga_egm96_15.tif"]
    C.HGRIDS = [g for g in grids if g.endswith(".tif") and re.search(r"ntv2|NTv2|conus|alaska|BETA2007|ntf_r93|nzgd2kgrid|rdtrans|AT_GIS|bd72", g)] or ["ca_nrc_ntv2_0.tif"]
    db = C.connect()
    crs = C.crs_list(db)
    by_ref = {c.ref: c for c in crs}
    ops = C.operations(db, "grid_transformation") + C.operations(db, "helmert_transformation") + C.operations(db, "concatenated_operation")
    objects = {"datum": C.simple_refs(db, "geodetic_datum")}
    N = lambda x: max(1, round(x * a.scale))
    cs = Cases()
    gen_step2(cs, N(700))
    gen_step4(cs, crs, by_ref, ops, objects, {"transform": N(500), "objects": N(500), "database": N(250), "factory": N(400),
                                              "construct": N(250), "errors": N(250), "misc": N(150)})
    entries = make_cdn(a.cdn)
    gen_step5(cs, entries, {"cct": N(250), "cs2cs": N(250), "api": N(120), "projsync": N(150)})
    with open(a.out, "w") as f:
        for c in cs.items:
            f.write(json.dumps(c) + "\n")
    print(json.dumps(collections.Counter(f"{c['step']}/{c['family']}/{c['kind']}" for c in cs.items), indent=1))
    print(len(cs.items), "cases")


if __name__ == "__main__":
    main()
