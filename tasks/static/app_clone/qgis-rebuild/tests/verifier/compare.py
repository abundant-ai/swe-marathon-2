"""Semantic geospatial comparators for qgis-rebuild verification.

Compares vector layers (GeoPackage, Shapefile, GeoJSON), rasters (GeoTIFF), QGIS project
files (.qgs/.qgz), rendered maps (PNG/PDF), and CLI JSON/text outputs with clean-room
fairness: tolerating floating-point rounding, equivalent PROJ/WKT CRS spellings, row/key
ordering, SQLite page layout, internal draw order, and font/anti-aliasing differences while
catching blank, shifted, unprojected, topologically broken, schema-corrupt, or missing data.

All comparators handle malformed, truncated, or corrupt candidate files cleanly by returning
`(False, reason)` instead of raising unhandled exceptions.
"""

from __future__ import annotations

import json
import math
import os
import posixpath
import re
import shutil
import sqlite3
import stat
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Any

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageFilter
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageFilter = None  # type: ignore[assignment]

try:
    from osgeo import gdal, ogr, osr

    gdal.UseExceptions()
    ogr.UseExceptions()
    osr.UseExceptions()
except ImportError:  # pragma: no cover - local unit-test fallback
    gdal = None  # type: ignore[assignment]
    ogr = None  # type: ignore[assignment]
    osr = None  # type: ignore[assignment]

try:
    from pyproj import CRS as PyprojCRS
    from pyproj import Transformer
except ImportError:  # pragma: no cover
    PyprojCRS = None  # type: ignore[assignment]
    Transformer = None  # type: ignore[assignment]

try:
    from shapely import wkb as shapely_wkb
    from shapely.geometry.base import BaseGeometry
except ImportError:  # pragma: no cover
    shapely_wkb = None  # type: ignore[assignment]
    BaseGeometry = Any  # type: ignore[misc,assignment]


MAX_FILE_BYTES = 256 << 20
MAX_QGZ_UNPACKED = 64 << 20
MAX_RASTER_PIXELS = 64_000_000
MAX_RASTER_BANDS = 16
AUTO_ID_FIELDS = frozenset({"fid", "ogc_fid", "gid", "objectid"})
_EXPECTED_OGR_DRIVERS: dict[str, frozenset[str]] = {
    ".gpkg": frozenset({"GPKG"}),
    ".shp": frozenset({"ESRI Shapefile"}),
    ".geojson": frozenset({"GeoJSON"}),
    ".json": frozenset({"GeoJSON"}),
}
_EXPECTED_GDAL_DRIVERS: dict[str, frozenset[str]] = {
    ".tif": frozenset({"GTiff"}),
    ".tiff": frozenset({"GTiff"}),
}
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_UUID_RX = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_TS_RX = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
_ELAPSED_RX = re.compile(r"\b\d+(?:\.\d+)?\s*(?:seconds?|secs?|ms)\b", re.IGNORECASE)


def _check_regular_size(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str | None:
    try:
        if path.is_symlink():
            return f"output is a symlink: {path.name}"
        if not path.is_file():
            return f"missing output file: {path.name}"
        sz = path.stat().st_size
        if sz == 0:
            return f"empty output file: {path.name}"
        if sz > max_bytes:
            return f"output file too large ({sz} bytes): {path.name}"
    except OSError as exc:
        return f"cannot stat {path.name}: {exc}"
    return None


def crs_equivalent(wkt_a: str | None, wkt_b: str | None) -> tuple[bool, str]:
    """Check whether two CRS definitions (WKT/EPSG/PROJ) represent the same spatial reference."""
    a_empty = not (wkt_a and wkt_a.strip())
    b_empty = not (wkt_b and wkt_b.strip())
    if a_empty and b_empty:
        return True, "both CRS unset"
    if a_empty != b_empty:
        return False, f"CRS presence mismatch (ref={not b_empty}, sub={not a_empty})"
    assert wkt_a is not None and wkt_b is not None

    if PyprojCRS is not None:
        try:
            ca = PyprojCRS.from_user_input(wkt_a)
            cb = PyprojCRS.from_user_input(wkt_b)
            if ca == cb or ca.is_exact_same(cb):
                return True, f"CRS match ({ca.to_authority() or ca.name})"
            auth_a = ca.to_authority(min_confidence=70)
            auth_b = cb.to_authority(min_confidence=70)
            if auth_a and auth_b and auth_a == auth_b:
                return True, f"CRS authority match ({auth_a})"
            # Probe transformation between ca and cb on representative WGS84 coordinates.
            if Transformer is not None:
                t_wgs_to_b = Transformer.from_crs("EPSG:4326", cb, always_xy=True)
                t_b_to_a = Transformer.from_crs(cb, ca, always_xy=True)
                max_err = 0.0
                tol = 1e-5 if cb.is_geographic else 1e-2
                for lon, lat in ((0.0, 0.0), (10.5, 48.2), (-75.7, 45.4)):
                    xb, yb = t_wgs_to_b.transform(lon, lat)
                    if not (math.isfinite(xb) and math.isfinite(yb)):
                        continue
                    xa, ya = t_b_to_a.transform(xb, yb)
                    if not (math.isfinite(xa) and math.isfinite(ya)):
                        return False, f"CRS mismatch: non-finite transform ({ca.name} vs {cb.name})"
                    max_err = max(max_err, math.hypot(xa - xb, ya - yb))
                if max_err <= tol:
                    return True, f"CRS transform-equivalent (max_err={max_err:.3g})"
            return (
                False,
                f"CRS mismatch: sub={ca.to_authority() or ca.name!r} vs "
                f"ref={cb.to_authority() or cb.name!r}",
            )
        except Exception as exc:
            return False, f"invalid CRS definition: {exc}"

    if osr is not None:
        try:
            sa = osr.SpatialReference()
            sb = osr.SpatialReference()
            sa.SetFromUserInput(wkt_a)
            sb.SetFromUserInput(wkt_b)
            if sa.IsSame(sb):
                return True, "OSR CRS match"
            return False, f"OSR CRS mismatch: {sa.GetName()!r} vs {sb.GetName()!r}"
        except Exception as exc:
            return False, f"invalid OSR CRS: {exc}"

    return (wkt_a.strip() == wkt_b.strip()), "string CRS comparison"


def _normalize_geom_family(gtype_name: str) -> str:
    clean = gtype_name.upper().replace("3D ", "").replace("25D", "").replace("MEASURED", "").strip()
    clean = re.sub(r"\s+[ZM]+$", "", clean)
    clean = re.sub(r"\s+", "", clean)
    if clean.startswith("MULTI"):
        clean = clean[5:]
    return clean


def _find_shapefile_sidecar(path: Path, ext_lower: str) -> tuple[Path | None, str | None]:
    """Locate a single case-insensitive Shapefile sidecar (lowercase or uppercase), rejecting duplicates."""
    allowed_names = {path.stem + ext_lower.lower(), path.stem + ext_lower.upper()}
    matches: list[Path] = []
    seen_inodes: set[tuple[int, int]] = set()
    try:
        with os.scandir(path.parent) as it:
            for entry in it:
                if entry.name not in allowed_names:
                    continue
                cand = Path(entry.path)
                try:
                    st = os.lstat(cand)
                    key = (st.st_dev, st.st_ino)
                    if key in seen_inodes:
                        continue
                    seen_inodes.add(key)
                except OSError:
                    pass
                matches.append(cand)
    except OSError as exc:
        return None, f"cannot scan Shapefile directory for {path.name}: {exc}"
    if len(matches) > 1:
        return None, f"Shapefile {path.name} has ambiguous duplicate {ext_lower} sidecars"
    if not matches:
        return None, f"Shapefile {path.name} missing required {ext_lower} sidecar"
    sp = matches[0]
    try:
        if sp.is_symlink():
            return None, f"Shapefile sidecar {sp.name} is a symlink"
        if not sp.is_file() or sp.stat().st_size == 0:
            return None, f"Shapefile sidecar {sp.name} is missing or empty"
    except OSError as exc:
        return None, f"cannot stat Shapefile sidecar {sp.name}: {exc}"
    return sp, None


def _check_shapefile_sidecars(path: Path, *, require_prj: bool = False) -> str | None:
    required = (".shx", ".dbf", ".prj") if require_prj else (".shx", ".dbf")
    for ext in required:
        _, err = _find_shapefile_sidecar(path, ext)
        if err:
            return err
    return None


def _load_vector_layer(
    path: Path,
    layer_name: str | None = None,
    *,
    check_format: bool = True,
    require_prj: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    err = _check_regular_size(path)
    if err:
        return None, err
    if ogr is None or shapely_wkb is None:
        return None, "GDAL/OGR or Shapely unavailable in verifier environment"
    ext = path.suffix.lower()
    if check_format and ext == ".shp":
        sc_err = _check_shapefile_sidecars(path, require_prj=require_prj)
        if sc_err:
            return None, sc_err
    ds = None
    try:
        ds = ogr.Open(str(path), 0)
        if ds is None:
            return None, f"OGR could not open vector file {path.name}"
        drv = ds.GetDriver()
        drv_name = drv.GetName() if drv is not None else ""
        if check_format and ext in _EXPECTED_OGR_DRIVERS:
            allowed = _EXPECTED_OGR_DRIVERS[ext]
            if drv_name not in allowed:
                return (
                    None,
                    f"vector format mismatch for {path.name}: driver={drv_name!r} "
                    f"(expected {sorted(allowed)})",
                )
        if layer_name:
            layer = ds.GetLayerByName(layer_name)
        else:
            layer = ds.GetLayer(0) if ds.GetLayerCount() > 0 else None
        if layer is None:
            return None, f"missing vector layer {layer_name or 0} in {path.name}"
        srs = layer.GetSpatialRef()
        crs_wkt = srs.ExportToWkt() if srs is not None else ""
        is_geo = bool(srs.IsGeographic()) if srs is not None else False
        defn = layer.GetLayerDefn()
        fields: list[tuple[str, str]] = []
        for i in range(defn.GetFieldCount()):
            fd = defn.GetFieldDefn(i)
            fields.append((fd.GetName(), fd.GetTypeName()))
        features: list[dict[str, Any]] = []
        layer.ResetReading()
        for feat in layer:
            geom_ref = feat.GetGeometryRef()
            shp_geom = None
            if geom_ref is not None and not geom_ref.IsEmpty():
                wkb_bytes = bytes(geom_ref.ExportToIsoWkb())
                shp_geom = shapely_wkb.loads(wkb_bytes)
            attrs: dict[str, Any] = {}
            for fname, _ in fields:
                if fname.lower() in AUTO_ID_FIELDS:
                    continue
                if not feat.IsFieldSet(fname) or feat.IsFieldNull(fname):
                    attrs[fname] = None
                else:
                    attrs[fname] = feat.GetField(fname)
            features.append({"geom": shp_geom, "attrs": attrs})
        return {
            "name": layer.GetName(),
            "driver": drv_name,
            "crs_wkt": crs_wkt,
            "is_geographic": is_geo,
            "geom_type": ogr.GeometryTypeToName(layer.GetGeomType()),
            "fields": [(n, t) for n, t in fields if n.lower() not in AUTO_ID_FIELDS],
            "features": features,
        }, None
    except Exception as exc:
        return None, f"failed reading vector {path.name}: {exc}"
    finally:
        ds = None


def _value_equal(a: Any, b: Any, *, rel_tol: float = 1e-4, abs_tol: float = 1e-5) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        try:
            fa, fb = float(a), float(b)
        except OverflowError:
            return False
        if math.isnan(fa) and math.isnan(fb):
            return True
        if not (math.isfinite(fa) and math.isfinite(fb)):
            return False
        return math.isclose(fa, fb, rel_tol=rel_tol, abs_tol=abs_tol)
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        return False
    return str(a).strip() == str(b).strip()


def _geom_distance_score(
    ga: BaseGeometry | None,
    gb: BaseGeometry | None,
    *,
    coord_tol: float,
    area_rel_tol: float,
) -> tuple[bool, float, str]:
    """Compare two Shapely geometries; returns (match, mismatch_metric, detail)."""
    if ga is None and gb is None:
        return True, 0.0, "both null geom"
    if ga is None or gb is None:
        return False, float("inf"), "null vs non-null geometry"
    if ga.is_empty and gb.is_empty:
        return True, 0.0, "both empty geom"
    if ga.is_empty != gb.is_empty:
        return False, float("inf"), "empty vs non-empty geometry"
    if gb.is_valid and not ga.is_valid:
        return False, float("inf"), "candidate geometry is topologically invalid"

    # Quick bounding-box & Hausdorff metric.
    hdist = float(ga.hausdorff_distance(gb))
    # Area-based comparison for polygons / multipolygons: never let Hausdorff alone bypass area mismatch.
    if gb.area > 0 or ga.area > 0:
        if gb.area > 0 and ga.area <= 0:
            return False, float("inf"), "candidate polygon collapsed to zero area"
        union_area = max(float(gb.area), float(ga.area), 1e-12)
        try:
            sym_area = float(ga.symmetric_difference(gb).area)
        except Exception:
            sym_area = union_area
        rel_sym = sym_area / union_area
        area_diff = abs(float(ga.area) - float(gb.area)) / union_area
        ok = rel_sym <= area_rel_tol and area_diff <= area_rel_tol
        return ok, rel_sym + hdist, f"sym_diff={rel_sym:.4g} area_diff={area_diff:.4g} hdist={hdist:.4g}"

    # Length/Hausdorff comparison for lines.
    if gb.length > 0 or ga.length > 0:
        ref_len = max(float(gb.length), 1e-12)
        len_diff = abs(float(ga.length) - float(gb.length)) / ref_len
        ok = hdist <= coord_tol and len_diff <= area_rel_tol
        return ok, hdist + len_diff, f"len_diff={len_diff:.4g} hdist={hdist:.4g}"

    # Point / multipoint comparison.
    ok = hdist <= coord_tol
    return ok, hdist, f"hdist={hdist:.4g}"


def _compare_field_type(sub_type: str, ref_type: str) -> bool:
    def _cat(t: str) -> str:
        u = t.upper()
        if "INT" in u:
            return "INT"
        if "REAL" in u or "FLOAT" in u or "DOUBLE" in u or "NUM" in u:
            return "REAL"
        if "STR" in u or "CHAR" in u or "TEXT" in u:
            return "STR"
        if "BOOL" in u:
            return "BOOL"
        if "DATE" in u or "TIME" in u:
            return "DATE"
        return u

    ca, cb = _cat(sub_type), _cat(ref_type)
    if ca == cb:
        return True
    # Allow INT promoted to REAL (common across Shapefile/GeoJSON/GPKG drivers).
    return {ca, cb} == {"INT", "REAL"}


def _canonical_attr_sort_key(attrs: dict[str, Any], keys: list[str]) -> tuple[Any, ...]:
    out: list[Any] = []
    for k in keys:
        v = attrs.get(k)
        if v is None:
            out.append((0, ""))
        elif isinstance(v, bool):
            out.append((1, int(v)))
        elif isinstance(v, (int, float)):
            try:
                fv = float(v)
                if math.isfinite(fv):
                    out.append((2, round(fv, 4)))
                else:
                    out.append((3, str(fv)))
            except OverflowError:
                out.append((3, str(v)))
        else:
            out.append((4, str(v).strip()))
    return tuple(out)


def compare_vector(
    sub_path: Path,
    ref_path: Path,
    *,
    layer_name: str | None = None,
    check_attrs: tuple[str, ...] | None = None,
    only_check_attrs: bool = False,
    ignore_attrs: tuple[str, ...] = (),
    partition_attr: str | None = None,
    coord_tol: float | None = None,
    area_rel_tol: float = 0.01,
    attr_rel_tol: float = 1e-3,
    attr_abs_tol: float = 1e-4,
    check_crs: bool = True,
    allow_extra_fields: bool = True,
    min_features: int = 0,
    ordered: bool = False,
) -> tuple[bool, str]:
    """Compare candidate vector dataset against reference vector dataset semantically."""
    ref, ref_err = _load_vector_layer(ref_path, layer_name=layer_name, check_format=False)
    if ref_err or ref is None:
        return False, f"reference load error: {ref_err}"
    ref_has_crs = bool(ref["crs_wkt"].strip())
    sub, sub_err = _load_vector_layer(
        sub_path,
        layer_name=layer_name,
        check_format=True,
        require_prj=(check_crs and ref_has_crs),
    )
    if sub_err or sub is None:
        return False, f"candidate vector invalid: {sub_err}"

    if check_crs:
        crs_ok, crs_msg = crs_equivalent(sub["crs_wkt"], ref["crs_wkt"])
        if not crs_ok:
            return False, crs_msg

    # Geometry family check (skip if Unknown/GeometryCollection).
    ref_fam = _normalize_geom_family(ref["geom_type"])
    sub_fam = _normalize_geom_family(sub["geom_type"])
    if ref_fam not in ("UNKNOWN(ANY)", "NONE", "GEOMETRYCOLLECTION") and sub_fam not in (
        "UNKNOWN(ANY)",
        "GEOMETRYCOLLECTION",
    ):
        if ref_fam != sub_fam:
            return False, f"geometry type mismatch: sub={sub['geom_type']!r} vs ref={ref['geom_type']!r}"

    ref_feats = ref["features"]
    sub_feats = sub["features"]
    if len(sub_feats) < min_features:
        return False, f"too few features: got {len(sub_feats)}, expected >= {min_features}"
    if len(sub_feats) != len(ref_feats):
        return False, f"feature count mismatch: sub={len(sub_feats)} vs ref={len(ref_feats)}"

    # Separate schema preservation from value exclusions:
    # ALWAYS require all non-auto reference fields to be present with compatible types!
    ref_all_fields = {n.lower(): (n, t) for n, t in ref["fields"] if n.lower() not in AUTO_ID_FIELDS}
    sub_all_fields = {n.lower(): (n, t) for n, t in sub["fields"] if n.lower() not in AUTO_ID_FIELDS}
    required_schema_keys = list(ref_all_fields.keys())
    if check_attrs:
        for a in check_attrs:
            al = a.lower()
            if al not in required_schema_keys:
                required_schema_keys.append(al)
    if partition_attr and partition_attr.lower() not in required_schema_keys:
        required_schema_keys.append(partition_attr.lower())

    for k in required_schema_keys:
        if k not in sub_all_fields:
            return False, f"missing required attribute field {k!r} (sub fields: {sorted(sub_all_fields)})"
        if k in ref_all_fields and not _compare_field_type(sub_all_fields[k][1], ref_all_fields[k][1]):
            return (
                False,
                f"field {k!r} type mismatch: sub={sub_all_fields[k][1]!r} vs ref={ref_all_fields[k][1]!r}",
            )
    if not allow_extra_fields:
        extra = set(sub_all_fields) - set(ref_all_fields)
        if extra:
            return False, f"unexpected extra fields: {sorted(extra)}"

    ignore_l = {a.lower() for a in ignore_attrs} | AUTO_ID_FIELDS
    if partition_attr:
        ignore_l.add(partition_attr.lower())
    if only_check_attrs:
        value_keys = [a.lower() for a in (check_attrs or ()) if a.lower() not in ignore_l]
    else:
        value_keys = [k for k in required_schema_keys if k not in ignore_l]

    if not ref_feats:
        return True, "0 features matched"

    # Determine coordinate tolerance based on CRS units (degrees vs meters).
    if coord_tol is None:
        coord_tol = 1e-4 if ref["is_geographic"] else 1.0

    def _feat_matches(sf: dict[str, Any], rf: dict[str, Any]) -> tuple[bool, bool, float, str]:
        g_ok, g_score, g_msg = _geom_distance_score(
            sf["geom"], rf["geom"], coord_tol=coord_tol, area_rel_tol=area_rel_tol
        )
        if not g_ok:
            return False, False, g_score, g_msg
        sf_l = {k.lower(): v for k, v in sf["attrs"].items()}
        rf_l = {k.lower(): v for k, v in rf["attrs"].items()}
        code_tag = f"code={rf_l['code']!r}: " if "code" in rf_l and rf_l["code"] is not None else ""
        for k in value_keys:
            if not _value_equal(sf_l.get(k), rf_l.get(k), rel_tol=attr_rel_tol, abs_tol=attr_abs_tol):
                return (
                    False,
                    True,
                    g_score,
                    f"{code_tag}attribute {k!r} mismatch: sub={sf_l.get(k)!r} vs ref={rf_l.get(k)!r}",
                )
        return True, True, g_score, "ok"

    def _verify_partition(matched_pairs: list[tuple[int, int]]) -> tuple[bool, str]:
        if not partition_attr:
            return True, "ok"
        pk = partition_attr.lower()
        ref_to_sub: dict[Any, Any] = {}
        sub_to_ref: dict[Any, Any] = {}
        for r_idx, s_idx in matched_pairs:
            rv = {k.lower(): v for k, v in ref_feats[r_idx]["attrs"].items()}.get(pk)
            sv = {k.lower(): v for k, v in sub_feats[s_idx]["attrs"].items()}.get(pk)
            if sv is None:
                return False, f"partition attribute {partition_attr!r} is null on matched feature #{r_idx}"
            if rv in ref_to_sub and ref_to_sub[rv] != sv:
                return (
                    False,
                    f"partition mismatch for {partition_attr!r}: ref cluster {rv!r} split across "
                    f"{ref_to_sub[rv]!r} and {sv!r}",
                )
            if sv in sub_to_ref and sub_to_ref[sv] != rv:
                return (
                    False,
                    f"partition mismatch for {partition_attr!r}: sub cluster {sv!r} merged ref clusters "
                    f"{sub_to_ref[sv]!r} and {rv!r}",
                )
            ref_to_sub[rv] = sv
            sub_to_ref[sv] = rv
        return True, f"partition matched ({len(ref_to_sub)} clusters)"

    if ordered:
        pairs: list[tuple[int, int]] = []
        for idx, (sf, rf) in enumerate(zip(sub_feats, ref_feats)):
            ok, _, _, msg = _feat_matches(sf, rf)
            if not ok:
                return False, f"feature[{idx}] mismatch: {msg}"
            pairs.append((idx, idx))
        pok, pmsg = _verify_partition(pairs)
        if not pok:
            return False, pmsg
        return True, f"matched {len(ref_feats)} ordered features"

    # Fast O(N log N) path for large non-spatial tables (e.g. raster unique values report).
    if all(f["geom"] is None for f in ref_feats) and all(f["geom"] is None for f in sub_feats):
        ref_indexed = sorted(
            range(len(ref_feats)),
            key=lambda i: _canonical_attr_sort_key(
                {k.lower(): v for k, v in ref_feats[i]["attrs"].items()}, value_keys
            ),
        )
        sub_indexed = sorted(
            range(len(sub_feats)),
            key=lambda i: _canonical_attr_sort_key(
                {k.lower(): v for k, v in sub_feats[i]["attrs"].items()}, value_keys
            ),
        )
        pairs = []
        for r_idx, s_idx in zip(ref_indexed, sub_indexed):
            ok, _, _, msg = _feat_matches(sub_feats[s_idx], ref_feats[r_idx])
            if not ok:
                return False, f"table row mismatch (ref #{r_idx}): {msg}"
            pairs.append((r_idx, s_idx))
        pok, pmsg = _verify_partition(pairs)
        if not pok:
            return False, pmsg
        return True, f"matched {len(ref_feats)} table rows"

    # Order-independent greedy/exact matching using spatial centroid + attribute key pre-ranking.
    unmatched = list(range(len(sub_feats)))
    pairs = []
    for r_idx, rf in enumerate(ref_feats):
        rg = rf["geom"]
        rc = (rg.centroid.x, rg.centroid.y) if (rg is not None and not rg.is_empty) else None
        candidates = unmatched
        if rc is not None and len(candidates) > 200:
            candidates = sorted(
                candidates,
                key=lambda si: (
                    math.hypot(
                        sub_feats[si]["geom"].centroid.x - rc[0],
                        sub_feats[si]["geom"].centroid.y - rc[1],
                    )
                    if (sub_feats[si]["geom"] is not None and not sub_feats[si]["geom"].is_empty)
                    else float("inf")
                ),
            )[:64]
        best_si: int | None = None
        best_score = float("inf")
        best_attr_score = float("inf")
        best_attr_msg: str | None = None
        best_geom_score = float("inf")
        best_geom_msg = "no candidate feature matched"
        for si in candidates:
            ok, geom_ok, score, msg = _feat_matches(sub_feats[si], rf)
            if ok and score < best_score:
                best_si = si
                best_score = score
            elif best_si is None:
                if geom_ok and score < best_attr_score:
                    best_attr_score = score
                    best_attr_msg = msg
                elif not geom_ok and score < best_geom_score:
                    best_geom_score = score
                    best_geom_msg = msg
        if best_si is None:
            detail = best_attr_msg if best_attr_msg is not None else best_geom_msg
            return False, f"unmatched reference feature #{r_idx}: {detail}"
        unmatched.remove(best_si)
        pairs.append((r_idx, best_si))

    pok, pmsg = _verify_partition(pairs)
    if not pok:
        return False, pmsg
    return True, f"matched {len(ref_feats)} vector features (CRS+geom+attrs)"


def _open_raster_meta(
    path: Path, *, check_format: bool = True
) -> tuple[Any | None, dict[str, Any] | None, str | None]:
    """Open a GDAL raster dataset and validate driver + metadata without reading pixel arrays."""
    err = _check_regular_size(path)
    if err:
        return None, None, err
    msk_path = path.with_name(path.name + ".msk")
    if msk_path.is_symlink():
        return None, None, f"raster mask sidecar is a symlink: {msk_path.name}"
    if gdal is None:
        return None, None, "GDAL unavailable in verifier environment"
    ds = None
    try:
        ds = gdal.Open(str(path), gdal.GA_ReadOnly)
        if ds is None:
            return None, None, f"GDAL could not open raster {path.name}"
        drv = ds.GetDriver()
        drv_name = drv.ShortName if drv is not None else ""
        ext = path.suffix.lower()
        if check_format and ext in _EXPECTED_GDAL_DRIVERS:
            allowed = _EXPECTED_GDAL_DRIVERS[ext]
            if drv_name not in allowed:
                ds = None
                return (
                    None,
                    None,
                    f"raster format mismatch for {path.name}: driver={drv_name!r} "
                    f"(expected {sorted(allowed)})",
                )
        meta = {
            "driver": drv_name,
            "width": int(ds.RasterXSize),
            "height": int(ds.RasterYSize),
            "count": int(ds.RasterCount),
            "gt": tuple(float(v) for v in ds.GetGeoTransform()),
            "crs_wkt": ds.GetProjection() or "",
        }
        return ds, meta, None
    except Exception as exc:
        ds = None
        return None, None, f"failed reading raster {path.name}: {exc}"


def _band_window_valid(
    rb: Any, xoff: int, yoff: int, xsize: int, ysize: int
) -> tuple[np.ndarray, np.ndarray]:
    """Read one raster window as float64, compute raw-domain validity mask, and apply band scale/offset."""
    raw = rb.ReadAsArray(xoff, yoff, xsize, ysize)
    if raw is None:
        raise ValueError("GDAL ReadAsArray returned None")
    if np.iscomplexobj(raw):
        imag = np.imag(raw)
        if np.any(np.isfinite(imag) & (imag != 0)) or np.any(~np.isfinite(imag)):
            raise ValueError("raster band contains complex pixel values with non-zero imaginary components")
        raw = np.real(raw)
    arr = np.asarray(raw, dtype=np.float64)
    mask_band = rb.GetMaskBand()
    if mask_band is not None:
        mask_raw = mask_band.ReadAsArray(xoff, yoff, xsize, ysize)
        if mask_raw is None:
            raise ValueError("GDAL mask ReadAsArray returned None")
        valid = (np.asarray(mask_raw) > 0) & np.isfinite(arr)
    else:
        valid = np.isfinite(arr)
        nd = rb.GetNoDataValue()
        if nd is not None and not math.isnan(nd):
            valid &= raw != np.asarray(nd, dtype=raw.dtype)
    # AUD-13: apply GDAL band scale & offset AFTER raw-domain NoData/mask evaluation.
    scale_raw = rb.GetScale() if hasattr(rb, "GetScale") else None
    offset_raw = rb.GetOffset() if hasattr(rb, "GetOffset") else None
    scale = 1.0 if scale_raw is None else float(scale_raw)
    offset = 0.0 if offset_raw is None else float(offset_raw)
    if not (math.isfinite(scale) and math.isfinite(offset)):
        raise ValueError(f"raster band has non-finite scale/offset ({scale!r}, {offset!r})")
    if scale != 1.0 or offset != 0.0:
        arr = arr * scale + offset
        valid &= np.isfinite(arr)
    return arr, valid


def _load_raster(path: Path, *, check_format: bool = True) -> tuple[dict[str, Any] | None, str | None]:
    """Load raster metadata, pixel bands, and effective GDAL validity masks within memory bounds."""
    ds, meta, err = _open_raster_meta(path, check_format=check_format)
    if err or ds is None or meta is None:
        return None, err
    try:
        w, h, cnt = meta["width"], meta["height"], meta["count"]
        if cnt <= 0 or cnt > MAX_RASTER_BANDS:
            return None, f"unsupported band count {cnt} in {path.name}"
        if w <= 0 or h <= 0 or (w * h) > MAX_RASTER_PIXELS:
            return None, f"raster dimensions {w}x{h} exceed pixel cap ({MAX_RASTER_PIXELS})"
        bands = []
        valid_masks = []
        nodatas = []
        for b in range(1, cnt + 1):
            rb = ds.GetRasterBand(b)
            arr, valid = _band_window_valid(rb, 0, 0, w, h)
            bands.append(arr)
            valid_masks.append(valid)
            nodatas.append(rb.GetNoDataValue())
        return {
            **meta,
            "bands": bands,
            "valid_masks": valid_masks,
            "nodatas": nodatas,
        }, None
    except Exception as exc:
        return None, f"failed reading raster {path.name}: {exc}"
    finally:
        ds = None


def _check_geotransform_corners(
    sub_gt: tuple[float, ...],
    ref_gt: tuple[float, ...],
    width: int,
    height: int,
    gt_tol: float,
) -> tuple[bool, str]:
    """Bound origin and affine displacement across all four raster corners to a tiny pixel fraction."""
    px_w = math.hypot(ref_gt[1], ref_gt[4])
    px_h = math.hypot(ref_gt[2], ref_gt[5])
    pos_px = [p for p in (px_w, px_h) if p > 0]
    min_px = min(pos_px) if pos_px else 1.0
    # Bound corner displacement to 0.1% of a pixel (capped at 1% even if caller passes larger gt_tol),
    # completely independent of coordinate magnitude (e.g. UTM northing ~5,000,000 m).
    base_tol = max(1e-7, 1e-3 * min_px)
    disp_tol = max(base_tol, min(gt_tol, 0.01 * min_px)) if gt_tol > 0 else base_tol
    for col, row in ((0, 0), (width, 0), (0, height), (width, height)):
        rx = ref_gt[0] + col * ref_gt[1] + row * ref_gt[2]
        ry = ref_gt[3] + col * ref_gt[4] + row * ref_gt[5]
        sx = sub_gt[0] + col * sub_gt[1] + row * sub_gt[2]
        sy = sub_gt[3] + col * sub_gt[4] + row * sub_gt[5]
        if not (math.isfinite(sx) and math.isfinite(sy)):
            return False, f"non-finite candidate geotransform at corner ({col},{row})"
        err = math.hypot(sx - rx, sy - ry)
        if err > disp_tol:
            return (
                False,
                f"geotransform displacement mismatch at corner ({col},{row}): "
                f"err={err:.4g} > tol={disp_tol:.4g} (sub={sub_gt} vs ref={ref_gt})",
            )
    return True, "geotransform matched"


def compare_raster(
    sub_path: Path,
    ref_path: Path,
    *,
    gt_tol: float = 1e-4,
    mae_tol: float = 1.0,
    rmse_tol: float = 2.0,
    rel_mae_tol: float = 1e-4,
    nodata_mismatch_tol: float = 0.02,
    check_crs: bool = True,
    source_path: Path | None = None,
    expected_fill_value: float | None = None,
    max_abs_tol: float | None = None,
    max_rel_tol: float = 0.0,
    circular_period: float | None = None,
) -> tuple[bool, str]:
    """Compare candidate GeoTIFF/raster against reference raster semantically in bounded windows."""
    ref_ds = sub_ds = src_ds = None
    try:
        ref_ds, ref, ref_err = _open_raster_meta(ref_path, check_format=False)
        if ref_err or ref_ds is None or ref is None:
            return False, f"reference raster load error: {ref_err}"
        sub_ds, sub, sub_err = _open_raster_meta(sub_path, check_format=True)
        if sub_err or sub_ds is None or sub is None:
            return False, f"candidate raster invalid: {sub_err}"

        w, h, cnt = ref["width"], ref["height"], ref["count"]
        if (sub["width"], sub["height"]) != (w, h):
            return (
                False,
                f"raster dimensions mismatch: sub={sub['width']}x{sub['height']} "
                f"vs ref={w}x{h}",
            )
        if sub["count"] != cnt:
            return False, f"band count mismatch: sub={sub['count']} vs ref={cnt}"
        if cnt <= 0 or cnt > MAX_RASTER_BANDS:
            return False, f"unsupported band count: {cnt}"
        if w <= 0 or h <= 0 or (w * h) > MAX_RASTER_PIXELS:
            return False, f"raster dimensions {w}x{h} exceed pixel cap ({MAX_RASTER_PIXELS})"

        if check_crs:
            crs_ok, crs_msg = crs_equivalent(sub["crs_wkt"], ref["crs_wkt"])
            if not crs_ok:
                return False, crs_msg

        gt_ok, gt_msg = _check_geotransform_corners(sub["gt"], ref["gt"], w, h, gt_tol)
        if not gt_ok:
            return False, gt_msg

        if source_path is not None and expected_fill_value is not None:
            src_ds, src_meta, src_err = _open_raster_meta(source_path, check_format=False)
            if src_err or src_ds is None or src_meta is None:
                return False, f"source raster load error: {src_err}"
            if (src_meta["width"], src_meta["height"]) != (w, h):
                return False, "source raster dimensions do not match reference"

        # Stream comparison in bounded horizontal strips (~4 MiB per array).
        strip_rows = max(1, min(h, (4 << 20) // max(1, w * 8)))
        total_pixels = w * h
        worst_mae = 0.0
        worst_rmse = 0.0
        worst_max_err = 0.0
        total_mask_mismatches = 0

        for b_idx in range(cnt):
            rb_ref = ref_ds.GetRasterBand(b_idx + 1)
            rb_sub = sub_ds.GetRasterBand(b_idx + 1)
            rb_src = (
                src_ds.GetRasterBand(b_idx + 1)
                if (src_ds is not None and b_idx < src_ds.RasterCount)
                else None
            )

            mismatch_count = 0
            ref_valid_count = 0
            both_count = 0
            abs_diff_sum = 0.0
            sq_diff_sum = 0.0
            band_max_err = 0.0
            band_cell_exceeded = 0
            band_worst_excess = 0.0
            band_worst_ref = 0.0
            band_worst_diff = 0.0
            ref_min = float("inf")
            ref_max = float("-inf")
            ref_anchor: float | None = None
            sub_anchor: float | None = None
            ref_d1 = ref_d2 = 0.0
            sub_d1 = sub_d2 = 0.0

            hole_total = 0
            hole_unfilled = 0
            max_hole_err = 0.0
            unchanged_count = 0
            unchanged_abs_sum = 0.0
            unchanged_sq_sum = 0.0

            for yoff in range(0, h, strip_rows):
                rows = min(strip_rows, h - yoff)
                ra, r_valid = _band_window_valid(rb_ref, 0, yoff, w, rows)
                sa, s_valid = _band_window_valid(rb_sub, 0, yoff, w, rows)

                mismatch_count += int(np.count_nonzero(r_valid != s_valid))
                ref_valid_count += int(np.count_nonzero(r_valid))
                both = r_valid & s_valid

                if rb_src is not None and expected_fill_value is not None:
                    _, src_valid = _band_window_valid(rb_src, 0, yoff, w, rows)
                    holes = ~src_valid
                    h_cnt = int(np.count_nonzero(holes))
                    if h_cnt:
                        hole_total += h_cnt
                        hole_unfilled += int(np.count_nonzero(holes & ~s_valid))
                        filled_ok = holes & s_valid
                        if np.any(filled_ok):
                            herr = float(np.max(np.abs(sa[filled_ok] - expected_fill_value)))
                            if herr > max_hole_err:
                                max_hole_err = herr
                    unch = src_valid & both
                    if np.any(unch):
                        udiff = np.abs(sa[unch] - ra[unch])
                        unchanged_count += int(udiff.size)
                        unchanged_abs_sum += float(np.sum(udiff))
                        unchanged_sq_sum += float(np.sum(udiff * udiff))

                if np.any(both):
                    rv = ra[both]
                    sv = sa[both]
                    diff = np.abs(sv - rv)
                    if circular_period is not None and circular_period > 0:
                        mod_d = np.mod(diff, circular_period)
                        diff = np.minimum(mod_d, circular_period - mod_d)
                    both_count += int(rv.size)
                    abs_diff_sum += float(np.sum(diff))
                    sq_diff_sum += float(np.sum(diff * diff))
                    bmax = float(np.max(diff))
                    if bmax > band_max_err:
                        band_max_err = bmax
                    if max_abs_tol is not None:
                        cell_limit = max_abs_tol + (max_rel_tol * np.abs(rv) if max_rel_tol > 0.0 else 0.0)
                        excess = diff - cell_limit
                        bad_mask = excess > 0.0
                        if np.any(bad_mask):
                            band_cell_exceeded += int(np.count_nonzero(bad_mask))
                            worst_idx = int(np.argmax(excess))
                            w_exc = float(excess[worst_idx])
                            if w_exc > band_worst_excess:
                                band_worst_excess = w_exc
                                band_worst_diff = float(diff[worst_idx])
                                band_worst_ref = float(rv[worst_idx])
                    rmin = float(np.min(rv))
                    rmax = float(np.max(rv))
                    if rmin < ref_min:
                        ref_min = rmin
                    if rmax > ref_max:
                        ref_max = rmax
                    if ref_anchor is None:
                        ref_anchor = float(rv[0])
                        sub_anchor = float(sv[0])
                    rd = rv - ref_anchor
                    sd = sv - sub_anchor
                    ref_d1 += float(np.sum(rd))
                    ref_d2 += float(np.sum(rd * rd))
                    sub_d1 += float(np.sum(sd))
                    sub_d2 += float(np.sum(sd * sd))

            total_mask_mismatches += mismatch_count
            mismatch_frac = mismatch_count / total_pixels
            if mismatch_frac > nodata_mismatch_tol:
                return (
                    False,
                    f"band {b_idx + 1} NoData mask mismatch ({mismatch_count}/{total_pixels} = "
                    f"{mismatch_frac:.3%} > {nodata_mismatch_tol:.3%})",
                )

            if rb_src is not None and expected_fill_value is not None:
                if hole_total == 0:
                    return False, f"source raster band {b_idx + 1} had no NoData pixels to fill"
                if hole_unfilled > 0:
                    return (
                        False,
                        f"band {b_idx + 1} left {hole_unfilled}/{hole_total} original NoData pixels unfilled",
                    )
                fill_tol = max(1e-4, mae_tol)
                if max_hole_err > fill_tol:
                    return (
                        False,
                        f"band {b_idx + 1} filled NoData value error {max_hole_err:.4g} > {fill_tol:.4g} "
                        f"(expected {expected_fill_value})",
                    )
                if unchanged_count > 0:
                    u_mae = unchanged_abs_sum / unchanged_count
                    u_rmse = math.sqrt(unchanged_sq_sum / unchanged_count)
                    if u_mae > mae_tol or u_rmse > rmse_tol:
                        return (
                            False,
                            f"band {b_idx + 1} unchanged-pixel drift: MAE={u_mae:.4g}, RMSE={u_rmse:.4g}",
                        )

            if both_count == 0:
                if ref_valid_count > 0:
                    return False, f"band {b_idx + 1} has no valid overlapping pixels"
                continue

            mae = abs_diff_sum / both_count
            rmse = math.sqrt(sq_diff_sum / both_count)
            worst_mae = max(worst_mae, mae)
            worst_rmse = max(worst_rmse, rmse)
            worst_max_err = max(worst_max_err, band_max_err)

            val_range = ref_max - ref_min
            eff_mae_tol = max(mae_tol, rel_mae_tol * val_range)
            eff_rmse_tol = max(rmse_tol, rel_mae_tol * 2.0 * val_range)
            if mae > eff_mae_tol or rmse > eff_rmse_tol:
                return (
                    False,
                    f"band {b_idx + 1} pixel mismatch: MAE={mae:.4g} (tol {eff_mae_tol:.4g}), "
                    f"RMSE={rmse:.4g} (tol {eff_rmse_tol:.4g}), max_err={band_max_err:.4g}",
                )
            if max_abs_tol is not None and band_cell_exceeded > 0:
                eff_lim = max_abs_tol + (max_rel_tol * abs(band_worst_ref) if max_rel_tol > 0.0 else 0.0)
                return (
                    False,
                    f"band {b_idx + 1} per-cell error exceeded on {band_cell_exceeded}/{both_count} pixels "
                    f"(worst err={band_worst_diff:.4g} > tol {eff_lim:.4g} at ref={band_worst_ref:.4g}; "
                    f"MAE={mae:.4g}, RMSE={rmse:.4g})",
                )
            ref_var = max(0.0, (ref_d2 - (ref_d1 * ref_d1) / both_count) / both_count)
            sub_var = max(0.0, (sub_d2 - (sub_d1 * sub_d1) / both_count) / both_count)
            if val_range > 1e-3 and math.sqrt(sub_var) < 1e-6 * math.sqrt(ref_var):
                return (
                    False,
                    f"band {b_idx + 1} is constant/flat whereas reference varies (range={val_range:.4g})",
                )

        return (
            True,
            f"raster matched ({w}x{h}x{cnt}, MAE={worst_mae:.4g}, RMSE={worst_rmse:.4g}, "
            f"max_err={worst_max_err:.4g}, mask_diff={total_mask_mismatches})",
        )
    except Exception as exc:
        return False, f"candidate raster invalid: {exc}"
    finally:
        ref_ds = None
        sub_ds = None
        src_ds = None


def _read_qgs_xml(path: Path) -> tuple[ET.Element | None, str | None]:
    err = _check_regular_size(path, max_bytes=MAX_QGZ_UNPACKED)
    if err:
        return None, err
    try:
        raw: bytes
        if path.suffix.lower() == ".qgz":
            with zipfile.ZipFile(path, "r") as zf:
                qgs_members = [i for i in zf.infolist() if i.filename.lower().endswith(".qgs")]
                if not qgs_members:
                    return None, f".qgz archive {path.name} contains no .qgs project file"
                info = qgs_members[0]
                if info.file_size > MAX_QGZ_UNPACKED:
                    return None, f".qgs member inside {path.name} exceeds size limit"
                raw = zf.read(info)
        else:
            raw = path.read_bytes()
        root = ET.fromstring(raw)
        if root.tag != "qgis":
            return None, f"unexpected XML root tag {root.tag!r} (expected 'qgis')"
        return root, None
    except Exception as exc:
        return None, f"failed parsing project {path.name}: {exc}"


def _parse_qgis_color(raw: str) -> tuple[int, int, int] | None:
    s = raw.strip()
    if not s:
        return None
    if s.startswith("#") and len(s) in (7, 9):
        try:
            return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))
        except ValueError:
            return None
    parts = [p.strip() for p in s.split(",")]
    if len(parts) >= 3:
        try:
            return (int(float(parts[0])), int(float(parts[1])), int(float(parts[2])))
        except ValueError:
            return None
    return None


def _resolve_ogr_layer_name(
    file_path: Path, selector: str
) -> str | None:
    """Resolve `layername=...`, `layerid=...`, or default layer 0 against a safe regular vector file."""
    m_name = re.search(r"layername=([^|]+)", selector)
    if m_name:
        return m_name.group(1).strip()
    if ogr is None:
        return None
    try:
        if file_path.is_symlink() or not file_path.is_file():
            return None
        ds = ogr.Open(str(file_path), 0)
        if ds is None:
            return None
        try:
            m_id = re.search(r"layerid=(\d+)", selector)
            idx = int(m_id.group(1)) if m_id else 0
            if 0 <= idx < ds.GetLayerCount():
                lyr = ds.GetLayer(idx)
                return lyr.GetName() if lyr is not None else None
            return None
        finally:
            ds = None
    except Exception:
        return None


def _normalize_datasource(ds: str, workspace_root: Path | None = None) -> tuple[str, str]:
    """Normalize a QGIS datasource into `(canonical_relative_file, resolved_layer_name)`."""
    norm_file, resolved_sub, _ = _parse_datasource_full(ds, workspace_root)
    return norm_file, resolved_sub


def _parse_datasource_full(
    ds: str, workspace_root: Path | None = None
) -> tuple[str, str, dict[str, str]]:
    """Parse QGIS datasource into `(canonical_file, resolved_sublayer, extra_options)`."""
    raw = ds.strip()
    if not raw:
        return "", "", {}
    parts = raw.split("|")
    file_part = parts[0].strip().replace("\\", "/")
    opt_parts = [p.strip() for p in parts[1:] if p.strip()]
    sublayer = "|".join(opt_parts)
    for prefix in ("/cua/sub/", "/cua/ref/"):
        if file_part.startswith(prefix):
            file_part = file_part[len(prefix) :]
            break
    if workspace_root is not None:
        ws = str(workspace_root).replace("\\", "/").rstrip("/") + "/"
        if file_part.startswith(ws):
            file_part = file_part[len(ws) :]
    norm_file = posixpath.normpath(file_part)
    if norm_file == ".":
        norm_file = ""
    while norm_file.startswith("./"):
        norm_file = norm_file[2:]

    extra_opts: dict[str, str] = {}
    for seg in opt_parts:
        if "=" in seg:
            ok, ov = seg.split("=", 1)
            ok_l = ok.strip().lower()
            if ok_l not in ("layername", "layerid"):
                extra_opts[ok_l] = ov.strip()
        else:
            extra_opts[seg.lower()] = ""

    resolved_sub = ""
    m_ln = re.search(r"layername=([^|]+)", sublayer)
    if m_ln:
        resolved_sub = m_ln.group(1).strip()
    elif workspace_root is not None and norm_file and not norm_file.startswith(("..", "/")):
        cand_path = workspace_root / norm_file
        if cand_path.suffix.lower() in (".gpkg", ".sqlite", ".shp", ".geojson", ".json"):
            resolved = _resolve_ogr_layer_name(cand_path, sublayer)
            if resolved is not None:
                resolved_sub = resolved
            elif sublayer and ("layerid=" in sublayer):
                resolved_sub = sublayer
    elif sublayer and ("layerid=" in sublayer):
        resolved_sub = sublayer
    return norm_file, resolved_sub, extra_opts


def _extract_symbol_props(sym_el: ET.Element | None) -> dict[str, str]:
    props: dict[str, str] = {}
    if sym_el is None:
        return props
    # AUD-12: read symbol properties exclusively from enabled `<layer>` children.
    all_layers = sym_el.findall(".//layer")
    if all_layers:
        enabled_layers = [ly for ly in all_layers if (ly.get("enabled") or "1").strip() != "0"]
        for ly in enabled_layers:
            for opt in ly.findall("./Option/Option"):
                nm = opt.get("name")
                val = opt.get("value")
                if nm and val is not None and nm not in props:
                    props[nm] = val
            for pr in ly.findall("./prop"):
                nm = pr.get("k")
                val = pr.get("v")
                if nm and val is not None and nm not in props:
                    props[nm] = val
        return props
    return props


def _parse_qgis_rgba(s: str) -> tuple[int, int, int, int] | None:
    """Parse QGIS color string (`R,G,B[,A]` or `#RRGGBB[AA]`) into `(R, G, B, A)`."""
    s = s.strip()
    if not s:
        return None
    if s.startswith("#") and len(s) in (7, 9):
        try:
            r, g, b = int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16)
            a = int(s[7:9], 16) if len(s) == 9 else 255
            return (r, g, b, a)
        except ValueError:
            return None
    parts = [p.strip() for p in s.split(",")]
    if len(parts) >= 3:
        try:
            r, g, b = int(float(parts[0])), int(float(parts[1])), int(float(parts[2]))
            a = int(float(parts[3])) if len(parts) >= 4 else 255
            return (r, g, b, max(0, min(255, a)))
        except ValueError:
            return None
    return None


def _extract_symbol_visual(sym_el: ET.Element | None) -> dict[str, Any]:
    """Extract normalized visual properties and effective opacity exclusively from enabled layers."""
    if sym_el is None:
        return {"has_layers": False, "eff_alpha": 0.0}
    all_layers = sym_el.findall(".//layer")
    layers = [ly for ly in all_layers if (ly.get("enabled") or "1").strip() != "0"]
    if not layers:
        return {"has_layers": False, "eff_alpha": 0.0}
    props = _extract_symbol_props(sym_el)
    try:
        sym_alpha = float((sym_el.get("alpha") or "1.0").strip())
        if not math.isfinite(sym_alpha):
            sym_alpha = 1.0
    except ValueError:
        sym_alpha = 1.0
    sym_alpha = max(0.0, min(1.0, sym_alpha))
    col_rgba = _parse_qgis_rgba(props.get("line_color") or props.get("color") or "")
    out_rgba = _parse_qgis_rgba(props.get("outline_color") or "")
    fill_style = (props.get("style") or "solid").strip().lower()
    line_style = (props.get("line_style") or props.get("outline_style") or "solid").strip().lower()
    fill_a = 0.0 if fill_style in ("no", "none") else ((col_rgba[3] / 255.0) if col_rgba else 1.0)
    out_a = 0.0 if line_style in ("no", "none") else ((out_rgba[3] / 255.0) if out_rgba else 0.0)
    sym_type = (sym_el.get("type") or "").strip().lower()
    if sym_type == "line":
        vis_a = 0.0 if line_style in ("no", "none") else ((col_rgba[3] / 255.0) if col_rgba else 1.0)
    else:
        vis_a = max(fill_a, out_a) if (col_rgba or out_rgba) else 1.0
    classes = tuple(sorted((ly.get("class") or "").strip() for ly in layers if ly.get("class")))
    shape_sig = (
        classes,
        (props.get("name") or "").strip().lower(),
        fill_style,
        line_style,
    )
    return {
        "has_layers": True,
        "symbol_type": sym_type,
        "eff_alpha": round(sym_alpha * vis_a, 4),
        "rgb": col_rgba[:3] if col_rgba else None,
        "outline_rgb": out_rgba[:3] if out_rgba else None,
        "shape_sig": shape_sig,
    }


def _visuals_distinct(a: dict[str, Any], b: dict[str, Any], *, color_thresh: float = 18.0) -> bool:
    """True when two resolved symbol visuals are clearly visually distinguishable."""
    if a.get("shape_sig") != b.get("shape_sig"):
        return True
    ra, rb = a.get("rgb"), b.get("rgb")
    if ra is not None and rb is not None and _color_dist(ra, rb) >= color_thresh:
        return True
    oa, ob = a.get("outline_rgb"), b.get("outline_rgb")
    if oa is not None and ob is not None and _color_dist(oa, ob) >= color_thresh:
        return True
    if abs(float(a.get("eff_alpha", 1.0)) - float(b.get("eff_alpha", 1.0))) >= 0.25:
        return True
    return False


_UNIT_TO_MM = {
    "MM": 1.0,
    "MILLIMETER": 1.0,
    "MILLIMETERS": 1.0,
    "MILLIMETRE": 1.0,
    "MILLIMETRES": 1.0,
    "CM": 10.0,
    "CENTIMETER": 10.0,
    "CENTIMETERS": 10.0,
    "CENTIMETRE": 10.0,
    "CENTIMETRES": 10.0,
    "M": 1000.0,
    "METER": 1000.0,
    "METERS": 1000.0,
    "METRE": 1000.0,
    "METRES": 1000.0,
    "KM": 1_000_000.0,
    "IN": 25.4,
    "INCH": 25.4,
    "INCHES": 25.4,
    "PT": 0.352778,
    "POINT": 0.352778,
    "POINTS": 0.352778,
    "PC": 4.233333,
    "PICA": 4.233333,
    "PX": 0.264583,
    "PIXEL": 0.264583,
    "PIXELS": 0.264583,
}

_VALID_PROVIDERS_BY_TYPE = {
    "vector": frozenset({"ogr", "spatialite", "memory", "delimitedtext", "virtual", "gpx"}),
    "raster": frozenset({"gdal"}),
}


def _parse_layout_pair_mm(raw: str) -> tuple[float, float] | None:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) < 2:
        return None
    try:
        x, y = float(parts[0]), float(parts[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        if len(parts) >= 3 and parts[2]:
            unit = parts[2].upper()
            if unit not in _UNIT_TO_MM:
                return None
            scale = _UNIT_TO_MM[unit]
        else:
            scale = 1.0
        return x * scale, y * scale
    except ValueError:
        return None


def _inspect_local_datasource(
    workspace: Path, rel_file: str, layer_type: str, sublayer: str
) -> tuple[bool, str, str]:
    """Safely inspect a workspace-local datasource for readability and effective CRS.

    Returns `(readable, effective_crs_wkt, reason)`. Never follows symlinks or blocks on FIFOs.
    """
    if not rel_file or rel_file.startswith(("..", "/")) or ".." in PurePosixPath(rel_file).parts:
        return False, "", f"unsafe datasource path {rel_file!r}"
    target = workspace / rel_file
    # Walk path components safely without following symlinks and open leaf with O_NONBLOCK.
    cur_fd = -1
    try:
        cur_fd = os.open(str(workspace), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        parts = PurePosixPath(rel_file).parts
        if not parts:
            return False, "", "empty datasource path"
        for comp in parts[:-1]:
            nxt = os.open(comp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt
        open_flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        ffd = os.open(parts[-1], open_flags, dir_fd=cur_fd)
        try:
            st = os.fstat(ffd)
            if not stat.S_ISREG(st.st_mode):
                return False, "", f"{rel_file!r} is not a regular file"
            if st.st_size <= 0:
                return False, "", f"{rel_file!r} is empty (0 bytes)"
            if st.st_size > MAX_FILE_BYTES:
                return False, "", f"{rel_file!r} exceeds size limit ({st.st_size} bytes)"
        finally:
            os.close(ffd)
    except OSError as exc:
        return False, "", f"{rel_file!r}: {exc.strerror or exc}"
    finally:
        if cur_fd >= 0:
            os.close(cur_fd)

    if gdal is None or ogr is None:
        return True, "", "ok"

    if layer_type == "raster":
        ds = None
        try:
            ds = gdal.OpenEx(str(target), gdal.OF_RASTER | gdal.OF_READONLY)
            if ds is None:
                return False, "", f"GDAL could not open raster {rel_file!r}"
            w, h, cnt = int(ds.RasterXSize), int(ds.RasterYSize), int(ds.RasterCount)
            if cnt <= 0 or w <= 0 or h <= 0:
                return False, "", f"raster {rel_file!r} has empty dimensions/bands"
            if cnt > MAX_RASTER_BANDS or (w * h) > MAX_RASTER_PIXELS:
                return False, "", f"raster {rel_file!r} exceeds bounds ({w}x{h}x{cnt})"
            # AUD-10: read all raster bands in bounded windows to reject truncated/corrupt strips.
            tile_sz = 512
            for b in range(1, cnt + 1):
                rb = ds.GetRasterBand(b)
                if rb is None:
                    return False, "", f"raster {rel_file!r} missing band {b}"
                for y0 in range(0, h, tile_sz):
                    ys = min(tile_sz, h - y0)
                    for x0 in range(0, w, tile_sz):
                        xs = min(tile_sz, w - x0)
                        blk = rb.ReadAsArray(x0, y0, xs, ys)
                        if blk is None:
                            return False, "", f"raster {rel_file!r} band {b} unreadable at ({x0},{y0})"
            return True, (ds.GetProjection() or "").strip(), "ok"
        except Exception as exc:
            return False, "", f"GDAL failed reading raster {rel_file!r}: {exc}"
        finally:
            ds = None

    ds = None
    try:
        ds = gdal.OpenEx(str(target), gdal.OF_VECTOR | gdal.OF_READONLY)
        if ds is None:
            return False, "", f"OGR could not open vector dataset {rel_file!r}"
        if ds.GetLayerCount() <= 0:
            return False, "", f"vector dataset {rel_file!r} has 0 layers"
        lyr = None
        if sublayer:
            m_id = re.fullmatch(r"layerid=(\d+)", sublayer)
            if m_id:
                idx = int(m_id.group(1))
                if 0 <= idx < ds.GetLayerCount():
                    lyr = ds.GetLayer(idx)
            else:
                lyr = ds.GetLayerByName(sublayer)
            if lyr is None:
                avail = [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]
                return False, "", f"vector {rel_file!r} missing layer {sublayer!r} (found {avail})"
        else:
            lyr = ds.GetLayer(0)
        if lyr is None or lyr.GetLayerDefn() is None:
            return False, "", f"vector {rel_file!r} layer unreadable"
        srs = lyr.GetSpatialRef()
        crs_wkt = (srs.ExportToWkt() or "").strip() if srs is not None else ""
        return True, crs_wkt, "ok"
    except Exception as exc:
        return False, "", f"OGR failed reading vector {rel_file!r}: {exc}"
    finally:
        ds = None


def _parse_layout_size(size_raw: str) -> tuple[float, float] | None:
    return _parse_layout_pair_mm(size_raw)


def _normalize_item_bbox_mm(item: ET.Element) -> tuple[float, float, float, float] | None:
    """Return normalized top-left `(x_mm, y_mm, w_mm, h_mm)` accounting for referencePoint."""
    sz = _parse_layout_pair_mm(item.get("size") or "")
    pos_raw = (item.get("positionOnPage") or item.get("position") or "").strip()
    pos = _parse_layout_pair_mm(pos_raw)
    if sz is None or pos is None:
        return None
    w, h = sz
    if w <= 0.0 or h <= 0.0:
        return None
    px, py = pos
    try:
        ref_pt = int((item.get("referencePoint") or "0").strip())
    except ValueError:
        ref_pt = 0
    # QGIS QgsLayoutItem::ReferencePoint: 0=UL,1=UC,2=UR, 3=ML,4=M,5=MR, 6=LL,7=LC,8=LR
    col = ref_pt % 3 if 0 <= ref_pt <= 8 else 0
    row = ref_pt // 3 if 0 <= ref_pt <= 8 else 0
    x = px - (0.5 * w if col == 1 else (w if col == 2 else 0.0))
    y = py - (0.5 * h if row == 1 else (h if row == 2 else 0.0))
    return (round(x, 2), round(y, 2), round(w, 2), round(h, 2))


def _normalize_field_ref(raw: str) -> str:
    """Normalize a standalone double-quoted QGIS column reference (`"district"` -> `district`).

    Preserves single-quoted string literals (`'district'`) and compound expressions verbatim.
    """
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        # Only unwrap if inner contains no unescaped double quotes (standalone identifier).
        if '"' not in inner.replace('""', ""):
            return inner.replace('""', '"').strip().lower()
    return s.lower()


def _normalize_label_field(field: str, is_expr: bool) -> str:
    if is_expr:
        return _normalize_field_ref(field)
    return field.strip().lower()


def _extract_project_info(
    root: ET.Element, workspace_root: Path | None = None
) -> dict[str, Any]:
    proj_crs = ""
    for tag in ("wkt", "authid", "proj4"):
        el = root.find(f"./projectCrs/spatialrefsys/{tag}")
        if el is not None and el.text and el.text.strip():
            proj_crs = el.text.strip()
            break

    checked_by_id: dict[str, bool] = {}
    tree_entries: list[tuple[str, str, bool]] = []
    tree_ids_set: set[str] = set()
    for ltl in root.findall(".//layer-tree-layer"):
        lid = (ltl.get("id") or "").strip()
        nm = (ltl.get("name") or "").strip()
        chk = (ltl.get("checked") or "Qt::Checked").strip()
        vis = chk != "Qt::Unchecked"
        if lid:
            tree_entries.append((lid, nm, vis))
            tree_ids_set.add(lid)
            checked_by_id[lid] = vis

    custom_order_ids: list[str] = []
    co_el = root.find("./layer-tree-group/custom-order")
    if co_el is not None and (co_el.get("enabled") or "0").strip() == "1":
        for it in co_el.findall("item"):
            tid = (it.text or "").strip()
            if tid and tid not in custom_order_ids:
                custom_order_ids.append(tid)

    layers: dict[str, dict[str, Any]] = {}
    layers_by_id: dict[str, dict[str, Any]] = {}
    maplayers_raw: list[dict[str, Any]] = []
    maplayer_ids: set[str] = set()
    for ml in root.findall("./projectlayers/maplayer"):
        lid = (ml.findtext("id") or "").strip()
        if lid:
            maplayer_ids.add(lid)
        name = (ml.findtext("layername") or "").strip()
        ltype = (ml.get("type") or "").strip()
        provider = (ml.findtext("provider") or "").strip().lower()
        ds_raw = (ml.findtext("datasource") or "").strip()
        ds_file, ds_sub, ds_opts = _parse_datasource_full(ds_raw, workspace_root)
        subset_filter = (
            ds_opts.get("subset")
            or (ml.findtext("subsetString") or "").strip()
            or (ml.findtext("layerSubsetString") or "").strip()
        )
        lcrs = (
            ml.findtext("./srs/spatialrefsys/wkt")
            or ml.findtext("./srs/spatialrefsys/authid")
            or ml.findtext("./srs/spatialrefsys/proj4")
            or ""
        ).strip()
        r_v2 = ml.find("renderer-v2")
        r_ras = ml.find("pipe/rasterrenderer")
        renderer = (
            r_v2.get("type", "")
            if r_v2 is not None
            else (r_ras.get("type", "") if r_ras is not None else "")
        )
        try:
            layer_opacity = float((ml.findtext("layerOpacity") or "1.0").strip())
            if not math.isfinite(layer_opacity):
                layer_opacity = 1.0
        except ValueError:
            layer_opacity = 1.0
        layer_opacity = max(0.0, min(1.0, layer_opacity))
        if r_ras is not None and r_ras.get("opacity") is not None:
            try:
                ro = float(r_ras.get("opacity") or "1.0")
                if math.isfinite(ro):
                    layer_opacity *= max(0.0, min(1.0, ro))
            except ValueError:
                pass
        style: dict[str, Any] = {}
        if r_v2 is not None:
            if renderer == "singleSymbol":
                sym = r_v2.find("./symbols/symbol")
                sprops = _extract_symbol_props(sym)
                svis = _extract_symbol_visual(sym)
                style["has_symbol"] = bool(svis["has_layers"])
                style["eff_opacity"] = round(layer_opacity * float(svis["eff_alpha"]), 4)
                col_s = sprops.get("line_color") or sprops.get("color") or ""
                rgb = _parse_qgis_color(col_s)
                if rgb is not None:
                    style["rgb"] = rgb
                w_s = sprops.get("line_width") or sprops.get("outline_width") or ""
                try:
                    if w_s:
                        w_val = float(w_s)
                        unit = (sprops.get("line_width_unit") or "MM").strip().upper()
                        style["width_unit_raw"] = unit
                        if unit in ("MM", "CM", "IN", "INCH", "POINT", "PT"):
                            style["width_unit_kind"] = "physical"
                            scale = {
                                "MM": 1.0,
                                "CM": 10.0,
                                "IN": 25.4,
                                "INCH": 25.4,
                                "POINT": 0.352778,
                                "PT": 0.352778,
                            }[unit]
                            style["width_mm"] = round(w_val * scale, 4)
                        elif unit in ("PIXEL", "PX"):
                            style["width_unit_kind"] = "pixel"
                            style["width_raw"] = round(w_val, 4)
                        else:
                            style["width_unit_kind"] = "map"
                            style["width_raw"] = round(w_val, 4)
                except ValueError:
                    pass
                style["symbol_type"] = sym.get("type", "") if sym is not None else ""
            elif renderer == "categorizedSymbol":
                style["attr"] = (r_v2.get("attr") or "").strip()
                defined_syms: dict[str, dict[str, Any]] = {}
                for sym in r_v2.findall("./symbols/symbol"):
                    sname = sym.get("name")
                    if sname is not None:
                        svis = _extract_symbol_visual(sym)
                        if svis["has_layers"]:
                            svis["eff_opacity"] = round(layer_opacity * float(svis["eff_alpha"]), 4)
                            defined_syms[sname] = svis
                cats: list[str] = []
                missing_syms: list[str] = []
                cat_visuals: dict[str, dict[str, Any]] = {}
                for c in r_v2.findall("./categories/category"):
                    if (c.get("render") or "true").lower() == "false":
                        continue
                    cval = (c.get("value") or "").strip()
                    csym = c.get("symbol")
                    if cval:
                        cats.append(cval)
                        if csym is None or csym not in defined_syms:
                            missing_syms.append(f"{cval}->{csym}")
                        else:
                            cat_visuals[cval] = defined_syms[csym]
                style["categories"] = sorted(cats)
                style["symbol_count"] = len(defined_syms)
                style["missing_cat_symbols"] = missing_syms
                style["category_visuals"] = cat_visuals
        elif r_ras is not None and renderer == "singlebandpseudocolor":
            shader = r_ras.find(".//colorrampshader")
            ramp_type = (
                (shader.get("colorRampType") if shader is not None else None) or "INTERPOLATED"
            ).strip().upper()
            ramp_clip = ((shader.get("clip") if shader is not None else None) or "0").strip() == "1"
            stops: list[tuple[float, tuple[int, int, int]]] = []
            for item in r_ras.findall(".//colorrampshader/item"):
                rgb = _parse_qgis_color(item.get("color") or "")
                try:
                    v = float(item.get("value") or "")
                except ValueError:
                    continue
                if rgb is not None:
                    stops.append((v, rgb))
            stops.sort(key=lambda t: t[0])
            style["ramp_stops"] = stops
            style["ramp_type"] = ramp_type
            style["ramp_clip"] = ramp_clip
            for attr_k, dst_k in (("classificationMin", "class_min"), ("classificationMax", "class_max")):
                raw_b = r_ras.get(attr_k)
                if raw_b is not None:
                    try:
                        style[dst_k] = float(raw_b)
                    except ValueError:
                        pass
            if "class_min" not in style and stops:
                style["class_min"] = stops[0][0]
            if "class_max" not in style and stops:
                style["class_max"] = stops[-1][0]

        # Extract QGIS 3.x simple labeling configuration (fieldName lives on settings/text-style).
        labels_enabled_attr = (ml.get("labelsEnabled") or "").strip()
        lab = ml.find("labeling")
        lab_type = (lab.get("type") or "").strip().lower() if lab is not None else ""
        labels_active = lab is not None and lab_type not in ("", "none") and labels_enabled_attr != "0"
        label_field = ""
        label_is_expr = False
        label_font_pt: float | None = None
        if labels_active and lab is not None:
            sett = lab.find("settings")
            ts = sett.find("text-style") if sett is not None else None
            if ts is not None:
                label_field = (ts.get("fieldName") or "").strip()
                label_is_expr = (ts.get("isExpression") or "0").strip() == "1"
                fs_raw = (ts.get("fontSize") or "").strip()
                fu_raw = (ts.get("fontSizeUnit") or "Point").strip().upper()
                if fs_raw:
                    try:
                        fval = float(fs_raw)
                        if fu_raw == "MM":
                            fval *= 2.83465
                        elif fu_raw in ("PIXEL", "PX"):
                            fval *= 0.75
                        label_font_pt = round(fval, 2)
                    except ValueError:
                        pass
            if not label_field and sett is not None:
                label_field = (sett.get("fieldName") or sett.findtext("fieldName") or "").strip()
                if not label_is_expr:
                    label_is_expr = (sett.get("isExpression") or "0").strip() == "1"
            if lab_type == "simple" and not label_field:
                labels_active = False
        style["labels_enabled"] = labels_active
        style["label_field"] = label_field
        style["label_is_expr"] = label_is_expr
        style["label_field_norm"] = _normalize_label_field(label_field, label_is_expr)
        if label_font_pt is not None:
            style["label_font_pt"] = label_font_pt

        entry = {
            "id": lid,
            "name": name,
            "type": ltype,
            "provider": provider,
            "datasource_raw": ds_raw,
            "datasource_file": ds_file,
            "datasource_sub": ds_sub,
            "datasource_opts": ds_opts,
            "subset_filter": subset_filter,
            "crs": lcrs,
            "layer_opacity": layer_opacity,
            "renderer": renderer,
            "style": style,
            "visible": checked_by_id[lid] if lid in checked_by_id else None,
        }
        maplayers_raw.append(entry)
        if lid:
            layers_by_id[lid] = entry
        if name and name not in layers:
            layers[name] = entry

    detached_tree = [
        nm or lid for lid, nm, _ in tree_entries if lid and lid not in maplayer_ids
    ]
    unbound_maplayers = [
        e["name"] or e["id"] or "<unnamed>"
        for e in maplayers_raw
        if not e["id"] or e["id"] not in tree_ids_set
    ]

    # Effective draw order: enabled <custom-order> if present, else <layer-tree-layer> order.
    draw_order_ids: list[str] = []
    if custom_order_ids:
        for tid in custom_order_ids:
            if tid in layers_by_id and tid in tree_ids_set:
                draw_order_ids.append(tid)
    for tid, _, _ in tree_entries:
        if tid in layers_by_id and tid not in draw_order_ids:
            draw_order_ids.append(tid)
    ordered_layers = [layers_by_id[tid] for tid in draw_order_ids]

    layouts: dict[str, dict[str, Any]] = {}
    for lay in root.findall("./Layouts/Layout"):
        lname = (lay.get("name") or "").strip()
        if not lname:
            continue
        page_el = lay.find("./PageCollection/LayoutItem[@type='65638']")
        page_sz = _parse_layout_pair_mm(page_el.get("size") or "") if page_el is not None else None
        page_w, page_h = page_sz if (page_sz and page_sz[0] > 0 and page_sz[1] > 0) else (297.0, 210.0)
        maps = 0
        valid_maps = 0
        legends = 0
        scalebars = 0
        labels: list[str] = []
        invalid_items: list[str] = []
        item_boxes: dict[str, list[tuple[float, float, float, float]]] = {
            "maps": [],
            "legends": [],
            "scalebars": [],
            "labels": [],
        }
        map_extents: list[dict[str, Any]] = []
        atlas_el = lay.find("Atlas")
        layout_atlas_on = atlas_el is not None and (atlas_el.get("enabled") or "0").strip() == "1"
        for item in lay.findall("./LayoutItem"):
            itype = (item.get("type") or "").strip()
            vis_ok = (item.get("visibility") or "1").strip() != "0"
            exp_ok = (item.get("excludeFromExports") or "0").strip() != "1"
            if not (vis_ok and exp_ok):
                continue
            bbox = _normalize_item_bbox_mm(item)
            on_page = (
                bbox is not None
                and bbox[0] >= -10.0
                and bbox[1] >= -10.0
                and bbox[0] < page_w - 2.0
                and bbox[1] < page_h - 2.0
                and (bbox[0] + bbox[2]) > 2.0
                and (bbox[1] + bbox[3]) > 2.0
            )
            if itype == "65639":
                maps += 1
                ext = item.find("Extent")
                ext_ok = False
                ext_tuple: tuple[float, float, float, float] | None = None
                if ext is not None:
                    try:
                        xmin = float(ext.get("xmin") or "")
                        ymin = float(ext.get("ymin") or "")
                        xmax = float(ext.get("xmax") or "")
                        ymax = float(ext.get("ymax") or "")
                        ext_ok = (
                            all(math.isfinite(v) for v in (xmin, ymin, xmax, ymax))
                            and xmax > xmin
                            and ymax > ymin
                        )
                        if ext_ok:
                            ext_tuple = (xmin, ymin, xmax, ymax)
                    except ValueError:
                        ext_ok = False
                map_crs = ""
                for tag in ("wkt", "authid", "proj4"):
                    cel = item.find(f"./crs/spatialrefsys/{tag}")
                    if cel is not None and cel.text and cel.text.strip():
                        map_crs = cel.text.strip()
                        break
                am_el = item.find("AtlasMap")
                is_atlas_map = layout_atlas_on and am_el is not None and (am_el.get("atlasDriven") or "0").strip() == "1"
                if on_page and ext_ok and bbox is not None and ext_tuple is not None:
                    valid_maps += 1
                    item_boxes["maps"].append(bbox)
                    map_extents.append(
                        {
                            "bbox": bbox,
                            "extent": ext_tuple,
                            "crs": map_crs or proj_crs,
                            "is_atlas": is_atlas_map,
                        }
                    )
                else:
                    invalid_items.append(
                        f"map({item.get('id') or 'anon'}:bbox={bbox},on_page={on_page},ext={ext_ok})"
                    )
            elif itype == "65642":
                if on_page and bbox is not None:
                    legends += 1
                    item_boxes["legends"].append(bbox)
                else:
                    invalid_items.append(
                        f"legend({item.get('id') or 'anon'}:bbox={bbox},on_page={on_page})"
                    )
            elif itype == "65646":
                if on_page and bbox is not None:
                    scalebars += 1
                    item_boxes["scalebars"].append(bbox)
                else:
                    invalid_items.append(
                        f"scalebar({item.get('id') or 'anon'}:bbox={bbox},on_page={on_page})"
                    )
            elif itype == "65641":
                txt = (item.get("labelText") or "").strip()
                if txt:
                    if on_page and bbox is not None:
                        labels.append(txt)
                        item_boxes["labels"].append(bbox)
                    else:
                        invalid_items.append(
                            f"label({item.get('id') or 'anon'}:bbox={bbox},on_page={on_page})"
                        )
        layouts[lname] = {
            "page_size_mm": (round(page_w, 2), round(page_h, 2)),
            "maps": valid_maps,
            "raw_maps": maps,
            "legends": legends,
            "scalebars": scalebars,
            "labels": labels,
            "item_boxes": item_boxes,
            "map_extents": map_extents,
            "invalid_items": invalid_items,
        }

    return {
        "crs": proj_crs,
        "layers": layers,
        "maplayers_raw": maplayers_raw,
        "ordered_layers": ordered_layers,
        "detached_tree": detached_tree,
        "unbound_maplayers": unbound_maplayers,
        "layouts": layouts,
    }


def _color_dist(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _eval_shader_at_value(
    stops: list[tuple[float, tuple[int, int, int]]],
    val: float,
    *,
    ramp_type: str = "INTERPOLATED",
    clip: bool = False,
) -> tuple[int, int, int] | None:
    if not stops:
        return None
    if val < stops[0][0]:
        return None if clip else stops[0][1]
    if val > stops[-1][0]:
        return None if clip else stops[-1][1]
    if ramp_type == "DISCRETE":
        for sv, sc in stops:
            if val <= sv:
                return sc
        return stops[-1][1]
    if ramp_type == "EXACT":
        for sv, sc in stops:
            if abs(val - sv) <= 1e-6:
                return sc
        return None
    for i in range(len(stops) - 1):
        a_v, a_c = stops[i]
        b_v, b_c = stops[i + 1]
        if a_v <= val <= b_v:
            if b_v <= a_v:
                return a_c
            t = (val - a_v) / (b_v - a_v)
            return (
                int(round(a_c[0] + t * (b_c[0] - a_c[0]))),
                int(round(a_c[1] + t * (b_c[1] - a_c[1]))),
                int(round(a_c[2] + t * (b_c[2] - a_c[2]))),
            )
    return stops[-1][1]


def _compare_raster_ramps(
    sstyle: dict[str, Any],
    rstyle: dict[str, Any],
) -> tuple[bool, str]:
    ref_stops = rstyle.get("ramp_stops", [])
    sub_stops = sstyle.get("ramp_stops", [])
    if not ref_stops:
        return True, "ok"
    if len(sub_stops) < 2:
        return False, f"pseudocolor ramp has too few stops ({len(sub_stops)})"

    r_type = str(rstyle.get("ramp_type", "INTERPOLATED")).upper()
    s_type = str(sstyle.get("ramp_type", "INTERPOLATED")).upper()
    if s_type != r_type:
        return False, f"pseudocolor ramp interpolation mismatch: sub={s_type!r} vs ref={r_type!r}"

    r_clip = bool(rstyle.get("ramp_clip", False))
    s_clip = bool(sstyle.get("ramp_clip", False))
    if s_clip != r_clip:
        return False, f"pseudocolor ramp clip mode mismatch: sub={s_clip} vs ref={r_clip}"

    r_min = float(rstyle.get("class_min", ref_stops[0][0]))
    r_max = float(rstyle.get("class_max", ref_stops[-1][0]))
    s_min = float(sstyle.get("class_min", sub_stops[0][0]))
    s_max = float(sstyle.get("class_max", sub_stops[-1][0]))
    r_span = max(1.0, r_max - r_min)
    bound_tol = max(5.0, 0.15 * r_span)
    if abs(s_min - r_min) > bound_tol or abs(s_max - r_max) > bound_tol:
        return (
            False,
            f"pseudocolor classification bounds mismatch: sub=[{s_min:.2f},{s_max:.2f}] "
            f"vs ref=[{r_min:.2f},{r_max:.2f}]",
        )

    # Evaluate BOTH shaders at shared absolute elevation values spanning the reference range.
    dists: list[float] = []
    for f in (0.0, 0.25, 0.5, 0.75, 1.0):
        z = r_min + f * (r_max - r_min)
        rc = _eval_shader_at_value(ref_stops, z, ramp_type=r_type, clip=r_clip)
        sc = _eval_shader_at_value(sub_stops, z, ramp_type=s_type, clip=s_clip)
        if rc is None and sc is None:
            dists.append(0.0)
        elif rc is None or sc is None:
            return False, f"pseudocolor shader missing/clipped color at elevation {z:.2f}"
        else:
            dists.append(_color_dist(sc, rc))
    mean_d = sum(dists) / len(dists)
    max_d = max(dists)
    if mean_d > 55.0 or max_d > 90.0:
        return (
            False,
            f"pseudocolor ramp color mismatch at shared elevations (mean RGB dist={mean_d:.1f}, max={max_d:.1f})",
        )
    return True, "ok"


def compare_project(
    sub_path: Path,
    ref_path: Path | None = None,
    *,
    expected_crs: str | None = None,
    expected_layers: tuple[str, ...] = (),
    expected_layouts: tuple[str, ...] = (),
    expected_renderers: dict[str, str] | None = None,
    sub_workspace: Path | None = None,
    ref_workspace: Path | None = None,
    check_sources_exist: bool = False,
) -> tuple[bool, str]:
    """Validate a `.qgs` or `.qgz` QGIS project file structurally and semantically."""
    sub_root, err = _read_qgs_xml(sub_path)
    if err or sub_root is None:
        return False, f"candidate project invalid: {err}"

    sub_ws = sub_workspace or sub_path.parent
    sub_info = _extract_project_info(sub_root, workspace_root=sub_ws)
    if sub_info["detached_tree"]:
        return (
            False,
            f"candidate project has detached layer-tree entries: {sub_info['detached_tree']}",
        )
    if sub_info["unbound_maplayers"]:
        return (
            False,
            f"candidate project has unbound maplayers missing from layer tree: {sub_info['unbound_maplayers']}",
        )

    if ref_path is not None:
        ref_root, r_err = _read_qgs_xml(ref_path)
        if r_err or ref_root is None:
            return False, f"reference project load error: {r_err}"
        ref_ws = ref_workspace or ref_path.parent
        ref_info = _extract_project_info(ref_root, workspace_root=ref_ws)
        if not ref_info["crs"]:
            return False, "reference project has empty CRS"
        ok, msg = crs_equivalent(sub_info["crs"], ref_info["crs"])
        if not ok:
            return False, f"project CRS mismatch: {msg}"

        if len(sub_info["maplayers_raw"]) != len(ref_info["maplayers_raw"]):
            return (
                False,
                f"project maplayer count mismatch: sub={len(sub_info['maplayers_raw'])} "
                f"vs ref={len(ref_info['maplayers_raw'])}",
            )

        ref_ord = ref_info["ordered_layers"]
        sub_ord = sub_info["ordered_layers"]
        if len(sub_ord) != len(ref_ord):
            return (
                False,
                f"project bound layer-tree count mismatch: sub={len(sub_ord)} vs ref={len(ref_ord)}",
            )

        # Verify effective draw order and compare each bound layer entry 1-to-1 without name collapsing.
        for idx, (smeta, lmeta) in enumerate(zip(sub_ord, ref_ord)):
            lname = lmeta["name"]
            if smeta["name"] != lname:
                return (
                    False,
                    f"layer draw order mismatch at position {idx}: sub={smeta['name']!r} vs ref={lname!r} "
                    f"(sub_order={[e['name'] for e in sub_ord]} vs ref_order={[e['name'] for e in ref_ord]})",
                )
            if lmeta["type"] and smeta["type"] != lmeta["type"]:
                return (
                    False,
                    f"layer {lname!r} type mismatch: sub={smeta['type']!r} vs ref={lmeta['type']!r}",
                )
            # AUD-11: validate provider compatibility with layer type and reference provider.
            allowed_provs = _VALID_PROVIDERS_BY_TYPE.get(lmeta["type"])
            if allowed_provs is not None:
                s_prov = smeta.get("provider", "")
                r_prov = lmeta.get("provider", "")
                if s_prov and s_prov not in allowed_provs:
                    return (
                        False,
                        f"layer {lname!r} incompatible provider {s_prov!r} for {lmeta['type']} layer",
                    )
                if r_prov and s_prov != r_prov:
                    return (
                        False,
                        f"layer {lname!r} provider mismatch: sub={s_prov!r} vs ref={r_prov!r}",
                    )
            if smeta["visible"] != lmeta["visible"]:
                return (
                    False,
                    f"layer {lname!r} visibility mismatch: sub={smeta['visible']} vs ref={lmeta['visible']}",
                )
            # AUD-11: preserve effective subset filter (reject e.g. |subset=1=0 filtering away a layer).
            if smeta.get("subset_filter", "") != lmeta.get("subset_filter", ""):
                return (
                    False,
                    f"layer {lname!r} subset filter mismatch: "
                    f"sub={smeta.get('subset_filter')!r} vs ref={lmeta.get('subset_filter')!r}",
                )
            if lmeta.get("layer_opacity", 1.0) > 0.05 and smeta.get("layer_opacity", 1.0) <= 0.05:
                return (
                    False,
                    f"layer {lname!r} is transparent/invisible (layerOpacity={smeta.get('layer_opacity')})",
                )
            # AUD-07 & AUD-10: inspect local backing datasources for readability and inherited effective CRS.
            ref_ds_ok, ref_ds_crs, _ref_ds_err = False, "", ""
            sub_ds_ok, sub_ds_crs, sub_ds_err = False, "", ""
            if lmeta["datasource_file"]:
                if smeta["datasource_file"] != lmeta["datasource_file"]:
                    return (
                        False,
                        f"layer {lname!r} datasource mismatch: sub={smeta['datasource_file']!r} "
                        f"vs ref={lmeta['datasource_file']!r}",
                    )
                if lmeta["datasource_sub"] and smeta["datasource_sub"] and (
                    smeta["datasource_sub"] != lmeta["datasource_sub"]
                ):
                    return (
                        False,
                        f"layer {lname!r} sublayer mismatch: sub={smeta['datasource_sub']!r} "
                        f"vs ref={lmeta['datasource_sub']!r}",
                    )
                ref_src = ref_ws / lmeta["datasource_file"]
                sub_src = sub_ws / smeta["datasource_file"]
                need_ref_inspect = check_sources_exist or not lmeta["crs"] or not smeta["crs"]
                if need_ref_inspect and ref_src.exists():
                    ref_ds_ok, ref_ds_crs, _ref_ds_err = _inspect_local_datasource(
                        ref_ws, lmeta["datasource_file"], lmeta["type"], lmeta["datasource_sub"]
                    )
                if check_sources_exist or not smeta["crs"]:
                    if sub_src.exists() or sub_src.is_symlink():
                        sub_ds_ok, sub_ds_crs, sub_ds_err = _inspect_local_datasource(
                            sub_ws, smeta["datasource_file"], lmeta["type"], smeta["datasource_sub"]
                        )
                    else:
                        sub_ds_err = f"datasource missing on disk: {smeta['datasource_file']!r}"
                if check_sources_exist and ref_ds_ok and not sub_ds_ok:
                    return (
                        False,
                        f"layer {lname!r} backing datasource unreadable: {sub_ds_err}",
                    )

            eff_ref_crs = lmeta["crs"] or ref_ds_crs
            eff_sub_crs = smeta["crs"] or sub_ds_crs
            if eff_ref_crs:
                lc_ok, lc_msg = crs_equivalent(eff_sub_crs, eff_ref_crs)
                if not lc_ok:
                    return False, f"layer {lname!r} CRS mismatch: {lc_msg}"

            if lmeta["renderer"]:
                if smeta["renderer"] != lmeta["renderer"]:
                    return (
                        False,
                        f"layer {lname!r} renderer mismatch: sub={smeta['renderer']!r} vs ref={lmeta['renderer']!r}",
                    )
                rstyle = lmeta["style"]
                sstyle = smeta["style"]
                if lmeta["renderer"] == "singleSymbol":
                    # AUD-12: require usable visible symbol definition for ALL geometry types (line, fill, marker).
                    if rstyle.get("has_symbol") and not sstyle.get("has_symbol"):
                        return (
                            False,
                            f"layer {lname!r} singleSymbol renderer missing usable symbol definition",
                        )
                    if rstyle.get("eff_opacity", 1.0) > 0.05 and sstyle.get("eff_opacity", 1.0) <= 0.05:
                        return (
                            False,
                            f"layer {lname!r} singleSymbol renderer is effectively invisible "
                            f"(opacity={sstyle.get('eff_opacity')})",
                        )
                    if rstyle.get("symbol_type") == "line":
                        if "rgb" in rstyle:
                            if "rgb" not in sstyle:
                                return False, f"layer {lname!r} missing line color"
                            if _color_dist(sstyle["rgb"], rstyle["rgb"]) > 32.0:
                                return (
                                    False,
                                    f"layer {lname!r} line color mismatch: sub={sstyle['rgb']} vs ref={rstyle['rgb']}",
                                )
                        if "width_unit_kind" in rstyle:
                            if sstyle.get("width_unit_kind") != rstyle["width_unit_kind"]:
                                return (
                                    False,
                                    f"layer {lname!r} line width unit mismatch: "
                                    f"sub={sstyle.get('width_unit_raw')!r} ({sstyle.get('width_unit_kind')}) "
                                    f"vs ref={rstyle.get('width_unit_raw')!r} ({rstyle['width_unit_kind']})",
                                )
                            if rstyle["width_unit_kind"] == "physical":
                                if "width_mm" not in sstyle:
                                    return False, f"layer {lname!r} missing line width"
                                if abs(sstyle["width_mm"] - rstyle["width_mm"]) > 0.35:
                                    return (
                                        False,
                                        f"layer {lname!r} line width mismatch: sub={sstyle['width_mm']}mm "
                                        f"vs ref={rstyle['width_mm']}mm",
                                    )
                            else:
                                rw = float(rstyle.get("width_raw", 0.0))
                                sw = float(sstyle.get("width_raw", 0.0))
                                if abs(sw - rw) > max(0.35, 0.15 * abs(rw)):
                                    return (
                                        False,
                                        f"layer {lname!r} line width mismatch: sub={sw} vs ref={rw}",
                                    )
                elif lmeta["renderer"] == "categorizedSymbol":
                    if rstyle.get("attr") and _normalize_field_ref(sstyle.get("attr", "")) != _normalize_field_ref(
                        rstyle["attr"]
                    ):
                        return (
                            False,
                            f"layer {lname!r} categorized attribute mismatch: sub={sstyle.get('attr')!r} "
                            f"vs ref={rstyle['attr']!r}",
                        )
                    if rstyle.get("categories") and set(sstyle.get("categories", ())) != set(
                        rstyle["categories"]
                    ):
                        return (
                            False,
                            f"layer {lname!r} categories mismatch: sub={sstyle.get('categories')} "
                            f"vs ref={rstyle['categories']}",
                        )
                    if sstyle.get("missing_cat_symbols"):
                        return (
                            False,
                            f"layer {lname!r} categorized renderer has unresolved category symbols: "
                            f"{sstyle['missing_cat_symbols']}",
                        )
                    if rstyle.get("symbol_count", 0) > 0 and sstyle.get("symbol_count", 0) < len(
                        rstyle.get("categories", ())
                    ):
                        return (
                            False,
                            f"layer {lname!r} categorized renderer missing symbols "
                            f"(sub={sstyle.get('symbol_count', 0)} < {len(rstyle.get('categories', ()))})",
                        )
                    # AUD-12: verify every category is visible and distinct reference classes stay visually distinct.
                    r_cvis = rstyle.get("category_visuals") or {}
                    s_cvis = sstyle.get("category_visuals") or {}
                    cat_keys = sorted(r_cvis.keys())
                    for ck in cat_keys:
                        sv = s_cvis.get(ck)
                        if sv is None or not sv.get("has_layers"):
                            return (
                                False,
                                f"layer {lname!r} category {ck!r} has no usable symbol definition",
                            )
                        if float(r_cvis[ck].get("eff_opacity", 1.0)) > 0.05 and float(sv.get("eff_opacity", 1.0)) <= 0.05:
                            return (
                                False,
                                f"layer {lname!r} category {ck!r} symbol is effectively invisible",
                            )
                    for i in range(len(cat_keys)):
                        for j in range(i + 1, len(cat_keys)):
                            c1, c2 = cat_keys[i], cat_keys[j]
                            if _visuals_distinct(r_cvis[c1], r_cvis[c2], color_thresh=20.0):
                                if not _visuals_distinct(s_cvis[c1], s_cvis[c2], color_thresh=15.0):
                                    return (
                                        False,
                                        f"layer {lname!r} categorized renderer collapsed visually distinct "
                                        f"categories {c1!r} and {c2!r} to indistinguishable symbols",
                                    )
                elif lmeta["renderer"] == "singlebandpseudocolor":
                    ramp_ok, ramp_msg = _compare_raster_ramps(sstyle, rstyle)
                    if not ramp_ok:
                        return False, f"layer {lname!r} {ramp_msg}"
            # Labeling persistence check (uses QGIS 3.x text-style fieldName, active flag, and size).
            r_lab_on = bool(lmeta["style"].get("labels_enabled"))
            s_lab_on = bool(smeta["style"].get("labels_enabled"))
            if r_lab_on != s_lab_on:
                return (
                    False,
                    f"layer {lname!r} labeling mismatch: sub={s_lab_on} vs ref={r_lab_on}",
                )
            if r_lab_on:
                r_fld = lmeta["style"].get("label_field_norm", "")
                s_fld = smeta["style"].get("label_field_norm", "")
                if r_fld and s_fld != r_fld:
                    return (
                        False,
                        f"layer {lname!r} label field mismatch: sub={smeta['style'].get('label_field')!r} "
                        f"vs ref={lmeta['style'].get('label_field')!r}",
                    )
                r_pt = lmeta["style"].get("label_font_pt")
                s_pt = smeta["style"].get("label_font_pt")
                if r_pt is not None and s_pt is not None and r_pt > 0:
                    if abs(s_pt - r_pt) > max(1.5, 0.35 * r_pt):
                        return (
                            False,
                            f"layer {lname!r} label font size mismatch: sub={s_pt}pt vs ref={r_pt}pt",
                        )

        for lay_name, r_lay in ref_info["layouts"].items():
            if lay_name not in sub_info["layouts"]:
                return (
                    False,
                    f"missing print layout {lay_name!r} (found {sorted(sub_info['layouts'])})",
                )
            s_lay = sub_info["layouts"][lay_name]
            if s_lay.get("invalid_items"):
                return (
                    False,
                    f"layout {lay_name!r} has invalid/empty layout item(s): {s_lay['invalid_items']}",
                )
            for kind in ("maps", "legends", "scalebars"):
                if r_lay[kind] > 0 and s_lay[kind] < r_lay[kind]:
                    return (
                        False,
                        f"layout {lay_name!r} missing visible {kind} item "
                        f"(sub={s_lay[kind]} vs ref={r_lay[kind]})",
                    )
            # AUD-11: compare persisted layout page size, item placement, relative ordering, and non-overlap.
            r_pw, r_ph = r_lay.get("page_size_mm", (297.0, 210.0))
            s_pw, s_ph = s_lay.get("page_size_mm", (297.0, 210.0))
            if abs(s_pw - r_pw) > 5.0 or abs(s_ph - r_ph) > 5.0:
                return (
                    False,
                    f"layout {lay_name!r} page size mismatch: sub={s_pw}x{s_ph}mm vs ref={r_pw}x{r_ph}mm",
                )

            def _box_overlap_frac(
                a: tuple[float, float, float, float], b: tuple[float, float, float, float]
            ) -> float:
                ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
                iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
                if ix <= 0.0 or iy <= 0.0:
                    return 0.0
                min_area = min(a[2] * a[3], b[2] * b[3])
                return (ix * iy) / max(1e-6, min_area)

            matched_pairs: list[tuple[str, tuple[float, float, float, float], tuple[float, float, float, float]]] = []
            matched_map_indices: list[tuple[int, int]] = []
            for kind in ("maps", "labels", "legends", "scalebars"):
                r_boxes = r_lay.get("item_boxes", {}).get(kind, [])
                s_boxes = list(s_lay.get("item_boxes", {}).get(kind, []))
                if kind in ("maps", "labels"):
                    tol_x = max(8.0, 0.05 * r_pw)
                    tol_y = max(6.0, 0.05 * r_ph)
                else:
                    # Allow slightly wider shift/auto-resize for dynamic legends and scalebars.
                    tol_x = max(14.0, 0.08 * r_pw)
                    tol_y = max(12.0, 0.08 * r_ph)
                used_s: set[int] = set()
                for ri_idx, rb in enumerate(r_boxes):
                    rx, ry, rw_b, rh_b = rb
                    best_i: int | None = None
                    best_d = float("inf")
                    for si, sb in enumerate(s_boxes):
                        if si in used_s:
                            continue
                        dx = abs(sb[0] - rx)
                        dy = abs(sb[1] - ry)
                        if dx > tol_x or dy > tol_y:
                            continue
                        if kind == "maps" and not (
                            0.70 * rw_b <= sb[2] <= 1.35 * rw_b and 0.70 * rh_b <= sb[3] <= 1.35 * rh_b
                        ):
                            continue
                        d = math.hypot(dx, dy)
                        if d < best_d:
                            best_d = d
                            best_i = si
                    if best_i is None:
                        return (
                            False,
                            f"layout {lay_name!r} {kind} placement mismatch: ref_box={rb} vs sub_boxes={s_boxes}",
                        )
                    used_s.add(best_i)
                    matched_pairs.append((kind, rb, s_boxes[best_i]))
                    if kind == "maps":
                        matched_map_indices.append((ri_idx, best_i))

            # AUD-11: compare static map geographic extents in a common CRS.
            r_maps_meta = r_lay.get("map_extents", [])
            s_maps_meta = s_lay.get("map_extents", [])
            for ri_idx, si_idx in matched_map_indices:
                if ri_idx >= len(r_maps_meta) or si_idx >= len(s_maps_meta):
                    continue
                rm = r_maps_meta[ri_idx]
                sm = s_maps_meta[si_idx]
                if rm.get("is_atlas"):
                    continue
                r_ext = rm.get("extent")
                s_ext = sm.get("extent")
                if r_ext is None or s_ext is None:
                    return False, f"layout {lay_name!r} static map missing geographic extent"
                r_crs = rm.get("crs") or ref_info["crs"]
                s_crs = sm.get("crs") or sub_info["crs"]
                sx0, sy0, sx1, sy1 = s_ext
                rx0, ry0, rx1, ry1 = r_ext
                same_crs, _ = crs_equivalent(s_crs, r_crs)
                if not same_crs:
                    if Transformer is None or PyprojCRS is None:
                        return (
                            False,
                            f"layout {lay_name!r} map CRS mismatch and pyproj unavailable",
                        )
                    try:
                        tr = Transformer.from_crs(
                            PyprojCRS.from_user_input(s_crs),
                            PyprojCRS.from_user_input(r_crs),
                            always_xy=True,
                        )
                        pts = [
                            tr.transform(cx, cy)
                            for cx, cy in ((sx0, sy0), (sx1, sy0), (sx1, sy1), (sx0, sy1))
                        ]
                        if not all(math.isfinite(x) and math.isfinite(y) for x, y in pts):
                            raise ValueError("non-finite transformed corner")
                        sx0 = min(p[0] for p in pts)
                        sy0 = min(p[1] for p in pts)
                        sx1 = max(p[0] for p in pts)
                        sy1 = max(p[1] for p in pts)
                    except Exception as exc:
                        return (
                            False,
                            f"layout {lay_name!r} map extent CRS transform failed: {exc}",
                        )
                rw_e = max(1e-12, rx1 - rx0)
                rh_e = max(1e-12, ry1 - ry0)
                sw_e = max(1e-12, sx1 - sx0)
                sh_e = max(1e-12, sy1 - sy0)
                iw = max(0.0, min(sx1, rx1) - max(sx0, rx0))
                ih = max(0.0, min(sy1, ry1) - max(sy0, ry0))
                inter_area = iw * ih
                ref_cov = inter_area / (rw_e * rh_e)
                sub_cov = inter_area / (sw_e * sh_e)
                w_ratio = sw_e / rw_e
                h_ratio = sh_e / rh_e
                if (
                    ref_cov < 0.40
                    or sub_cov < 0.30
                    or not (0.45 <= w_ratio <= 2.25)
                    or not (0.45 <= h_ratio <= 2.25)
                ):
                    return (
                        False,
                        f"layout {lay_name!r} static map extent mismatch: "
                        f"sub=({sx0:.2f},{sy0:.2f},{sx1:.2f},{sy1:.2f}) vs "
                        f"ref=({rx0:.2f},{ry0:.2f},{rx1:.2f},{ry1:.2f}) "
                        f"(ref_cov={ref_cov:.2f}, sub_cov={sub_cov:.2f})",
                    )

            for i in range(len(matched_pairs)):
                ki, ri, si = matched_pairs[i]
                for j in range(i + 1, len(matched_pairs)):
                    kj, rj, sj = matched_pairs[j]
                    ref_ov = _box_overlap_frac(ri, rj)
                    sub_ov = _box_overlap_frac(si, sj)
                    if ref_ov < 0.05 and sub_ov > 0.15:
                        return (
                            False,
                            f"layout {lay_name!r} {ki}/{kj} overlap regression: "
                            f"sub_overlap={sub_ov:.2f} vs ref_overlap={ref_ov:.2f} "
                            f"(sub {si} vs {sj})",
                        )
                    ref_orig_d = math.hypot(ri[0] - rj[0], ri[1] - rj[1])
                    sub_orig_d = math.hypot(si[0] - sj[0], si[1] - sj[1])
                    if ref_orig_d >= 10.0 and sub_orig_d < 3.0:
                        return (
                            False,
                            f"layout {lay_name!r} {ki}/{kj} positions collapsed to common origin "
                            f"(sub_dist={sub_orig_d:.1f}mm vs ref_dist={ref_orig_d:.1f}mm)",
                        )
                    # Preserve clean vertical ordering (e.g. title above map, legend above scalebar).
                    if ri[1] + ri[3] <= rj[1] + 2.0 and (si[1] + 0.5 * si[3]) > (sj[1] + 2.0):
                        return (
                            False,
                            f"layout {lay_name!r} {ki} no longer sits above {kj} (sub {si} vs {sj})",
                        )
                    if rj[1] + rj[3] <= ri[1] + 2.0 and (sj[1] + 0.5 * sj[3]) > (si[1] + 2.0):
                        return (
                            False,
                            f"layout {lay_name!r} {kj} no longer sits above {ki} (sub {sj} vs {si})",
                        )
            sub_labels = {t.strip() for t in s_lay["labels"]}
            for req_lbl in r_lay["labels"]:
                if req_lbl.strip() not in sub_labels:
                    return (
                        False,
                        f"layout {lay_name!r} label text mismatch: missing {req_lbl!r} "
                        f"(sub labels: {sorted(sub_labels)})",
                    )

    if expected_crs:
        ok, msg = crs_equivalent(sub_info["crs"], expected_crs)
        if not ok:
            return False, f"project CRS mismatch vs {expected_crs}: {msg}"
    for lname in expected_layers:
        if lname not in sub_info["layers"]:
            return False, f"missing expected layer {lname!r} (found {sorted(sub_info['layers'])})"
    for lay in expected_layouts:
        if lay not in sub_info["layouts"]:
            return False, f"missing expected layout {lay!r} (found {sorted(sub_info['layouts'])})"
    if expected_renderers:
        for lname, rtype in expected_renderers.items():
            got = sub_info["layers"].get(lname, {}).get("renderer", "")
            if got != rtype:
                return False, f"layer {lname!r} renderer mismatch: sub={got!r} vs expected={rtype!r}"

    return True, f"project valid ({len(sub_info['maplayers_raw'])} layers, {len(sub_info['layouts'])} layouts)"


def _has_alpha(img: Image.Image) -> bool:
    return img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)


def _composite_on_bg(img: Image.Image, bg_rgb: tuple[int, int, int]) -> Image.Image:
    if _has_alpha(img):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (*bg_rgb, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return img.convert("RGB")


def _ocr_single_line(crop_rgb: Image.Image) -> str:
    """Run Tesseract OCR on a tight single-line title crop (returns '' if unavailable)."""
    tess = shutil.which("tesseract")
    if not tess:
        return ""
    w, h = crop_rgb.size
    if w < 10 or h < 6:
        return ""
    # Upscale 3x with clean white padding for high-accuracy font-independent OCR.
    gray = crop_rgb.convert("L")
    up = gray.resize((w * 3, h * 3), Image.Resampling.BICUBIC)
    padded = Image.new("L", (up.width + 48, up.height + 48), 255)
    padded.paste(up, (24, 24))
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=True) as tf:
            padded.save(tf.name, format="PNG")
            proc = subprocess.run(
                [tess, tf.name, "stdout", "--psm", "7", "-l", "eng"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                return " ".join(proc.stdout.strip().split())
    except Exception:
        return ""
    return ""


def _extract_header_crop(im: Image.Image) -> tuple[Image.Image, np.ndarray, int] | None:
    w, h = im.size
    y0, y1 = int(h * 0.015), int(h * 0.108)
    if y1 - y0 < 12 or w < 100:
        return None
    band = im.crop((0, y0, w, y1))
    arr = np.asarray(band, dtype=np.float32) / 255.0
    ink = np.min(arr, axis=2) < 0.85
    xs = np.where(ink.any(axis=0))[0]
    ys = np.where(ink.any(axis=1))[0]
    if xs.size < 16 or ys.size < 4:
        return None
    span = int(xs[-1] - xs[0] + 1)
    if span > int(w * 0.92):
        return None
    pad = 4
    box = band.crop(
        (
            max(0, int(xs[0]) - pad),
            max(0, int(ys[0]) - pad),
            min(w, int(xs[-1]) + 1 + pad),
            min(band.height, int(ys[-1]) + 1 + pad),
        )
    )
    norm = box.resize((256, 36), Image.Resampling.BILINEAR)
    g = 1.0 - (
        np.asarray(norm.filter(ImageFilter.GaussianBlur(radius=1.0)), dtype=np.float32).mean(
            axis=2
        )
        / 255.0
    )
    return box, g, span


def _compare_header_title_region(
    sub_rgb: Image.Image, ref_rgb: Image.Image
) -> tuple[bool, str]:
    """Compare layout header title visually AND via font-independent OCR token/digit verification."""
    w, h = ref_rgb.size
    if int(h * 0.108) - int(h * 0.015) < 12 or w < 100:
        return True, "header skipped (small image)"

    ref_t = _extract_header_crop(ref_rgb)
    if ref_t is None:
        return True, "no isolated header title"
    sub_t = _extract_header_crop(sub_rgb)
    if sub_t is None:
        return False, "candidate layout render missing title text in header band"
    ref_box, g_ref, s_ref = ref_t
    sub_box, g_sub, s_sub = sub_t

    span_ratio = max(s_ref, s_sub) / max(1, min(s_ref, s_sub))
    vr, vs = g_ref.ravel(), g_sub.ravel()
    nr = float(np.linalg.norm(vr - vr.mean()))
    ns = float(np.linalg.norm(vs - vs.mean()))
    corr2d = float(np.dot(vr - vr.mean(), vs - vs.mean()) / (nr * ns)) if (nr > 1e-6 and ns > 1e-6) else 0.0
    hr, hs = g_ref.mean(axis=0), g_sub.mean(axis=0)
    hnr = float(np.linalg.norm(hr - hr.mean()))
    hns = float(np.linalg.norm(hs - hs.mean()))
    corr1d = float(np.dot(hr - hr.mean(), hs - hs.mean()) / (hnr * hns)) if (hnr > 1e-6 and hns > 1e-6) else 0.0

    if span_ratio > 1.22 or corr2d < 0.65 or corr1d < 0.40:
        return (
            False,
            f"title header region mismatch (corr2d={corr2d:.3f}, horiz_corr={corr1d:.3f}, "
            f"span={s_sub}px vs {s_ref}px, ratio={span_ratio:.3f})",
        )

    # Font-independent OCR catches changed sector numbers (e.g. SECTOR-999 vs SECTOR-616) or altered words.
    ref_ocr = _ocr_single_line(ref_box)
    if ref_ocr:
        ref_toks = re.findall(r"[A-Z0-9]+", ref_ocr.upper())
        if len(ref_toks) >= 2:
            sub_ocr = _ocr_single_line(sub_box)
            sub_toks = re.findall(r"[A-Z0-9]+", sub_ocr.upper())
            ref_nums = [t for t in ref_toks if any(c.isdigit() for c in t)]
            sub_nums = [t for t in sub_toks if any(c.isdigit() for c in t)]
            if ref_nums and sub_nums != ref_nums:
                return (
                    False,
                    f"title header numeric token mismatch (sub_ocr={sub_ocr!r} vs ref_ocr={ref_ocr!r})",
                )
            ref_words = {t for t in ref_toks if len(t) >= 2 and not any(c.isdigit() for c in t)}
            sub_words = {t for t in sub_toks if len(t) >= 2 and not any(c.isdigit() for c in t)}
            if ref_words and (len(ref_words & sub_words) / len(ref_words) < 0.75 or len(sub_words - ref_words) > 1):
                return (
                    False,
                    f"title header wording mismatch (sub_ocr={sub_ocr!r} vs ref_ocr={ref_ocr!r})",
                )
    return True, f"header_ok(corr2d={corr2d:.3f},h1d={corr1d:.3f})"


def _compare_layout_sidebar_regions(
    sub_rgb: Image.Image, ref_rgb: Image.Image
) -> tuple[bool, str]:
    """Independently check rendered right-column legend and scalebar regions (palette-tolerant)."""
    w, h = ref_rgb.size
    if w < 200 or h < 150:
        return True, "sidebar skipped (small image)"

    for region_name, (x0f, y0f, x1f, y1f), min_corr in (
        ("legend sidebar", (0.735, 0.12, 0.99, 0.73), 0.28),
        ("lower-right scalebar", (0.735, 0.73, 0.99, 0.96), 0.20),
    ):
        box = (int(w * x0f), int(h * y0f), int(w * x1f), int(h * y1f))
        r_crop = ref_rgb.crop(box)
        s_crop = sub_rgb.crop(box)
        r_arr = np.asarray(r_crop, dtype=np.float32) / 255.0
        s_arr = np.asarray(s_crop, dtype=np.float32) / 255.0
        # Palette-invariant ink presence: distance from white background regardless of swatch color.
        r_ink = np.clip(1.0 - np.min(r_arr, axis=2), 0.0, 1.0)
        s_ink = np.clip(1.0 - np.min(s_arr, axis=2), 0.0, 1.0)
        r_frac = float(np.mean(r_ink > 0.08))
        if r_frac < 0.005:
            continue
        s_frac = float(np.mean(s_ink > 0.08))
        if s_frac < 0.25 * r_frac or s_frac > 4.0 * r_frac:
            return (
                False,
                f"rendered {region_name} ink coverage mismatch (sub={s_frac:.4f} vs ref={r_frac:.4f})",
            )
        r_b = np.asarray(
            Image.fromarray((r_ink * 255.0).astype(np.uint8)).filter(ImageFilter.GaussianBlur(radius=2.5)),
            dtype=np.float32,
        ).ravel()
        s_b = np.asarray(
            Image.fromarray((s_ink * 255.0).astype(np.uint8)).filter(ImageFilter.GaussianBlur(radius=2.5)),
            dtype=np.float32,
        ).ravel()
        rn = float(np.linalg.norm(r_b - r_b.mean()))
        sn = float(np.linalg.norm(s_b - s_b.mean()))
        rcorr = float(np.dot(r_b - r_b.mean(), s_b - s_b.mean()) / (rn * sn)) if (rn > 1e-6 and sn > 1e-6) else 0.0
        if rcorr < min_corr:
            return (
                False,
                f"rendered {region_name} structure mismatch (corr={rcorr:.3f} < {min_corr:.2f}, "
                f"ink sub={s_frac:.4f} vs ref={r_frac:.4f})",
            )
    return True, "sidebar_ok"


def _compare_images_palette_invariant(
    sub_rgb: Image.Image, ref_rgb: Image.Image
) -> tuple[bool, str]:
    """Compare unstyled dataset snapshots invariant to default random fill/stroke palette and auto-fit margin."""
    rw, rh = ref_rgb.size
    r_arr = np.asarray(ref_rgb, dtype=np.float32) / 255.0
    s_arr = np.asarray(sub_rgb, dtype=np.float32) / 255.0

    def _fg_mask(arr: np.ndarray) -> np.ndarray:
        border = np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]], axis=0)
        bg = np.median(border, axis=0)
        return np.max(np.abs(arr - bg[None, None, :]), axis=2) > 0.06

    r_fg = _fg_mask(r_arr)
    s_fg = _fg_mask(s_arr)
    r_frac = float(np.mean(r_fg))
    s_frac = float(np.mean(s_fg))
    if r_frac > 0.005 and s_frac < 0.002:
        return False, f"candidate snapshot appears blank (fg={s_frac:.4f} vs ref={r_frac:.4f})"

    ry, rx = np.where(r_fg)
    sy, sx = np.where(s_fg)
    if rx.size == 0 or sx.size == 0:
        return False, "candidate snapshot has no foreground features"

    rx0, rx1, ry0, ry1 = int(rx.min()), int(rx.max()), int(ry.min()), int(ry.max())
    sx0, sx1, sy0, sy1 = int(sx.min()), int(sx.max()), int(sy.min()), int(sy.max())
    r_bw, r_bh = max(1, rx1 - rx0 + 1), max(1, ry1 - ry0 + 1)
    s_bw, s_bh = max(1, sx1 - sx0 + 1), max(1, sy1 - sy0 + 1)

    # Verify foreground centering, aspect ratio, and scale (tolerating 0%-15% auto-fit padding differences).
    rcx, rcy = (rx0 + rx1) / (2.0 * rw), (ry0 + ry1) / (2.0 * rh)
    scx, scy = (sx0 + sx1) / (2.0 * rw), (sy0 + sy1) / (2.0 * rh)
    if abs(scx - rcx) > 0.12 or abs(scy - rcy) > 0.12:
        return (
            False,
            f"snapshot foreground shifted (center sub=({scx:.2f},{scy:.2f}) vs ref=({rcx:.2f},{rcy:.2f}))",
        )
    r_asp, s_asp = r_bw / r_bh, s_bw / s_bh
    if not (0.85 * r_asp <= s_asp <= 1.18 * r_asp):
        return False, f"snapshot foreground aspect ratio mismatch (sub={s_asp:.2f} vs ref={r_asp:.2f})"
    if not (0.60 * r_bw <= s_bw <= 1.50 * r_bw) or not (0.60 * r_bh <= s_bh <= 1.50 * r_bh):
        return (
            False,
            f"snapshot foreground scale mismatch (sub={s_bw}x{s_bh} vs ref={r_bw}x{r_bh})",
        )

    # Normalize tight-cropped silhouettes onto a common 256x256 grid to verify exact feature geometry/layout.
    r_crop = Image.fromarray((r_fg[ry0 : ry1 + 1, rx0 : rx1 + 1].astype(np.uint8) * 255)).resize(
        (256, 256), Image.Resampling.BILINEAR
    )
    s_crop = Image.fromarray((s_fg[sy0 : sy1 + 1, sx0 : sx1 + 1].astype(np.uint8) * 255)).resize(
        (256, 256), Image.Resampling.BILINEAR
    )
    r_bin = np.asarray(r_crop) > 64
    s_bin = np.asarray(s_crop) > 64
    r_dil = np.asarray(
        Image.fromarray((r_bin.astype(np.uint8) * 255)).filter(ImageFilter.MaxFilter(5))
    ) > 0
    s_dil = np.asarray(
        Image.fromarray((s_bin.astype(np.uint8) * 255)).filter(ImageFilter.MaxFilter(5))
    ) > 0
    inter = int(np.count_nonzero((r_bin & s_dil) | (s_bin & r_dil)))
    union = int(np.count_nonzero(r_bin | s_bin))
    iou = inter / max(1, union)

    r_blur = np.asarray(r_crop.filter(ImageFilter.GaussianBlur(radius=2.0)), dtype=np.float32).ravel()
    s_blur = np.asarray(s_crop.filter(ImageFilter.GaussianBlur(radius=2.0)), dtype=np.float32).ravel()
    rn = float(np.linalg.norm(r_blur - r_blur.mean()))
    sn = float(np.linalg.norm(s_blur - s_blur.mean()))
    corr = float(np.dot(r_blur - r_blur.mean(), s_blur - s_blur.mean()) / (rn * sn)) if (rn > 1e-6 and sn > 1e-6) else 0.0

    if iou < 0.65 or corr < 0.65:
        return (
            False,
            f"palette-invariant snapshot geometry mismatch ({rw}x{rh}, iou={iou:.3f}, corr={corr:.3f}, "
            f"fg sub={s_frac:.4f} vs ref={r_frac:.4f})",
        )
    return True, f"snapshot matched ({rw}x{rh}, iou={iou:.3f}, corr={corr:.3f})"


def _compare_images_arrays(
    sub_img: Image.Image,
    ref_img: Image.Image,
    *,
    l1_tol: float = 0.08,
    size_tol_px: int = 4,
    edge_corr_min: float = 0.55,
    check_header_band: bool = False,
    palette_invariant: bool = False,
) -> tuple[bool, str]:
    sw, sh = sub_img.size
    rw, rh = ref_img.size
    if abs(sw - rw) > size_tol_px or abs(sh - rh) > size_tol_px:
        return False, f"image dimensions mismatch: sub={sw}x{sh} vs ref={rw}x{rh}"

    ref_alpha = (
        np.asarray(ref_img.convert("RGBA").getchannel("A"), dtype=np.uint8)
        if _has_alpha(ref_img)
        else None
    )
    if _has_alpha(sub_img):
        sub_alpha = np.asarray(sub_img.convert("RGBA").getchannel("A"), dtype=np.uint8)
        ref_visible = True if ref_alpha is None else bool(ref_alpha.max() > 0)
        if ref_visible and int(sub_alpha.max()) == 0:
            return False, "candidate render is completely transparent (alpha=0)"

    # Composite onto opaque white page background so transparent/invisible pixels cannot hide.
    sub_rgb = _composite_on_bg(sub_img, (255, 255, 255))
    ref_rgb = _composite_on_bg(ref_img, (255, 255, 255))
    if (sw, sh) != (rw, rh):
        sub_rgb = sub_rgb.resize((rw, rh), Image.Resampling.BILINEAR)

    if palette_invariant:
        return _compare_images_palette_invariant(sub_rgb, ref_rgb)

    sub_arr = np.asarray(sub_rgb, dtype=np.float32) / 255.0
    ref_arr = np.asarray(ref_rgb, dtype=np.float32) / 255.0

    # Reject blank / single-color renders when reference has real cartographic content.
    ref_std = float(np.std(ref_arr))
    sub_std = float(np.std(sub_arr))
    if ref_std > 0.02 and sub_std < 0.005:
        return False, f"candidate render appears blank/uniform (std={sub_std:.4f} vs ref={ref_std:.4f})"

    # Light Gaussian blur tolerates anti-aliasing, subpixel shifts, and minor font-hinting drift.
    sub_blur = np.asarray(sub_rgb.filter(ImageFilter.GaussianBlur(radius=1.5)), dtype=np.float32) / 255.0
    ref_blur = np.asarray(ref_rgb.filter(ImageFilter.GaussianBlur(radius=1.5)), dtype=np.float32) / 255.0
    l1 = float(np.mean(np.abs(sub_blur - ref_blur)))

    # Structural gradient correlation catches missing layers or shifted extents even on mostly white maps.
    sub_gray = np.mean(sub_blur, axis=2)
    ref_gray = np.mean(ref_blur, axis=2)
    sgx = np.diff(sub_gray, axis=1)
    rgx = np.diff(ref_gray, axis=1)
    sgy = np.diff(sub_gray, axis=0)
    rgy = np.diff(ref_gray, axis=0)
    s_edge = np.hypot(sgx[:-1, :], sgy[:, :-1]).ravel()
    r_edge = np.hypot(rgx[:-1, :], rgy[:, :-1]).ravel()
    r_norm = float(np.linalg.norm(r_edge - r_edge.mean()))
    s_norm = float(np.linalg.norm(s_edge - s_edge.mean()))
    if r_norm > 1e-4:
        if s_norm < 1e-4:
            return False, "candidate render has no structural edges"
        corr = float(
            np.dot(s_edge - s_edge.mean(), r_edge - r_edge.mean()) / (s_norm * r_norm)
        )
    else:
        corr = 1.0

    if l1 > l1_tol:
        return False, f"rendered image L1 mismatch ({l1:.4f} > {l1_tol:.4f}, edge_corr={corr:.3f})"
    if corr < edge_corr_min:
        return False, f"rendered image structure mismatch (edge_corr={corr:.3f} < {edge_corr_min:.3f}, L1={l1:.4f})"

    if check_header_band:
        hok, hmsg = _compare_header_title_region(sub_rgb, ref_rgb)
        if not hok:
            return False, hmsg
        sok, smsg = _compare_layout_sidebar_regions(sub_rgb, ref_rgb)
        if not sok:
            return False, smsg

    # If the reference itself carries meaningful transparency, also check composited on black.
    if ref_alpha is not None and int(ref_alpha.min()) < 250 and int(ref_alpha.max()) > 5:
        sub_blk = _composite_on_bg(sub_img, (0, 0, 0))
        ref_blk = _composite_on_bg(ref_img, (0, 0, 0))
        if sub_blk.size != ref_blk.size:
            sub_blk = sub_blk.resize(ref_blk.size, Image.Resampling.BILINEAR)
        sb = np.asarray(sub_blk.filter(ImageFilter.GaussianBlur(radius=1.5)), dtype=np.float32) / 255.0
        rb = np.asarray(ref_blk.filter(ImageFilter.GaussianBlur(radius=1.5)), dtype=np.float32) / 255.0
        l1_blk = float(np.mean(np.abs(sb - rb)))
        if l1_blk > l1_tol:
            return False, f"rendered image transparency mismatch on dark bg (L1={l1_blk:.4f} > {l1_tol:.4f})"

    return True, f"image matched ({rw}x{rh}, L1={l1:.4f}, edge_corr={corr:.3f})"


def compare_png(
    sub_path: Path,
    ref_path: Path,
    *,
    l1_tol: float = 0.08,
    edge_corr_min: float = 0.55,
    check_header_band: bool = False,
    palette_invariant: bool = False,
) -> tuple[bool, str]:
    """Compare a candidate rendered PNG map against the reference PNG."""
    err = _check_regular_size(sub_path)
    if err:
        return False, err
    try:
        with sub_path.open("rb") as f:
            if f.read(8) != _PNG_MAGIC:
                return False, f"{sub_path.name} is not a PNG file (invalid PNG signature)"
    except OSError as exc:
        return False, f"cannot read PNG {sub_path.name}: {exc}"
    try:
        with Image.open(ref_path) as ref_im, Image.open(sub_path) as sub_im:
            if sub_im.format != "PNG":
                return False, f"image format mismatch for {sub_path.name}: {sub_im.format!r} (expected 'PNG')"
            ref_im.load()
            sub_im.load()
            return _compare_images_arrays(
                sub_im,
                ref_im,
                l1_tol=l1_tol,
                edge_corr_min=edge_corr_min,
                check_header_band=check_header_band,
                palette_invariant=palette_invariant,
            )
    except Exception as exc:
        return False, f"failed decoding PNG {sub_path.name}: {exc}"


def compare_pdf(
    sub_path: Path,
    ref_path: Path,
    *,
    l1_tol: float = 0.09,
    edge_corr_min: float = 0.50,
    required_text: tuple[str, ...] = (),
    check_header_band: bool = False,
    distinct_pages: bool = False,
) -> tuple[bool, str]:
    """Compare candidate PDF print layout against reference PDF (pages, size, title, raster)."""
    err = _check_regular_size(sub_path)
    if err:
        return False, err
    try:
        with sub_path.open("rb") as f:
            if f.read(5) != b"%PDF-":
                return False, f"{sub_path.name} does not start with %PDF-"
    except OSError as exc:
        return False, f"cannot read PDF {sub_path.name}: {exc}"

    with tempfile.TemporaryDirectory(prefix="qgis-pdf-") as td:
        td_p = Path(td)
        # Verify matching PDF page sizes via pdfinfo when available (clean-room safe).
        sizes: dict[str, tuple[float, float] | None] = {}
        for label, p in (("ref", ref_path), ("sub", sub_path)):
            try:
                inf = subprocess.run(
                    ["pdfinfo", str(p)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                if label == "sub":
                    return False, "candidate PDF pdfinfo timed out after 30s"
                raise
            except OSError as exc:
                if label == "sub" and not isinstance(exc, FileNotFoundError):
                    return False, f"candidate PDF pdfinfo failed: {exc}"
                raise
            if inf.returncode != 0:
                return False, f"pdfinfo failed on {label} PDF: {inf.stderr.strip()[:200]}"
            m = re.search(r"Page size:\s*([0-9.]+)\s*x\s*([0-9.]+)\s*pts", inf.stdout)
            if m:
                pw, ph = float(m.group(1)), float(m.group(2))
                m_rot = re.search(r"Page rot:\s*(-?\d+)", inf.stdout)
                rot = int(m_rot.group(1)) if m_rot else 0
                if abs(rot) % 180 == 90:
                    pw, ph = ph, pw
                sizes[label] = (pw, ph)
            else:
                sizes[label] = None
        if sizes["ref"] and sizes["sub"]:
            rw, rh = sizes["ref"]
            sw, sh = sizes["sub"]
            if abs(sw - rw) > 4.0 or abs(sh - rh) > 4.0:
                return False, f"PDF page size mismatch: sub={sw:.1f}x{sh:.1f}pt vs ref={rw:.1f}x{rh:.1f}pt"

        for label, p in (("ref", ref_path), ("sub", sub_path)):
            try:
                proc = subprocess.run(
                    ["pdftoppm", "-png", "-r", "120", str(p), str(td_p / label)],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                if label == "sub":
                    return False, "candidate PDF pdftoppm timed out after 60s"
                raise
            except OSError as exc:
                if label == "sub" and not isinstance(exc, FileNotFoundError):
                    return False, f"candidate PDF pdftoppm failed: {exc}"
                raise
            if proc.returncode != 0:
                return False, f"pdftoppm failed on {label} PDF: {proc.stderr.strip()[:200]}"
        ref_pages = sorted(td_p.glob("ref-*.png"))
        sub_pages = sorted(td_p.glob("sub-*.png"))
        if not ref_pages:
            return False, "reference PDF rendered 0 pages"
        if len(sub_pages) != len(ref_pages):
            return False, f"PDF page count mismatch: sub={len(sub_pages)} vs ref={len(ref_pages)}"
        details = []
        sub_arrays: list[np.ndarray] = []
        for idx, (sp, rp) in enumerate(zip(sub_pages, ref_pages), start=1):
            ok, msg = compare_png(
                sp,
                rp,
                l1_tol=l1_tol,
                edge_corr_min=edge_corr_min,
                check_header_band=check_header_band,
            )
            if not ok:
                return False, f"PDF page {idx}: {msg}"
            details.append(f"p{idx}:{msg}")
            if distinct_pages:
                with Image.open(sp) as im:
                    sub_arrays.append(np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0)

        if distinct_pages:
            if len(sub_arrays) < 2:
                return False, f"multipage PDF expected >=2 pages, got {len(sub_arrays)}"
            for i in range(len(sub_arrays)):
                for j in range(i + 1, len(sub_arrays)):
                    if sub_arrays[i].shape == sub_arrays[j].shape:
                        pl1 = float(np.mean(np.abs(sub_arrays[i] - sub_arrays[j])))
                        if pl1 < 0.005:
                            return (
                                False,
                                f"multipage PDF pages {i + 1} and {j + 1} are visually identical (L1={pl1:.4f})",
                            )

        # Optional supporting PDF text check: normalize Unicode hyphens and reject only explicit conflicting sector IDs
        # (never penalizes visually equivalent rasterized or mixed vector-path/text PDFs).
        if check_header_band and shutil.which("pdftotext"):
            def _pdf_text(p: Path) -> str:
                try:
                    tp = subprocess.run(
                        ["pdftotext", str(p), "-"],
                        capture_output=True,
                        text=True,
                        timeout=20,
                        check=False,
                    )
                    if tp.returncode != 0:
                        return ""
                    txt = re.sub(r"[\u2010-\u2015\u2212\u00ad]", "-", tp.stdout)
                    return re.sub(r"\s+", " ", txt).strip()
                except Exception:
                    return ""

            ref_txt = _pdf_text(ref_path)
            sub_txt = _pdf_text(sub_path)
            if ref_txt and sub_txt:
                ref_sectors = sorted(set(re.findall(r"SECTOR-\d+", ref_txt.upper())))
                sub_sectors = sorted(set(re.findall(r"SECTOR-\d+", sub_txt.upper())))
                if ref_sectors and sub_sectors and sub_sectors != ref_sectors:
                    return (
                        False,
                        f"PDF embedded text sector mismatch: sub={sub_sectors} vs ref={ref_sectors}",
                    )

        return True, f"PDF matched ({len(ref_pages)} page(s); {'; '.join(details)})"


def _pb_read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    n = len(buf)
    while pos < n:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 70:
            raise ValueError("varint overflow in protobuf payload")
    raise ValueError("truncated varint in protobuf payload")


def _pb_iter_fields(buf: bytes):
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _pb_read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num <= 0:
            raise ValueError(f"invalid protobuf field number {field_num}")
        if wire_type == 0:
            val, pos = _pb_read_varint(buf, pos)
            yield field_num, wire_type, val
        elif wire_type == 1:
            if pos + 8 > n:
                raise ValueError("truncated 64-bit field in protobuf")
            yield field_num, wire_type, buf[pos : pos + 8]
            pos += 8
        elif wire_type == 2:
            length, pos = _pb_read_varint(buf, pos)
            if pos + length > n:
                raise ValueError("truncated length-delimited field in protobuf")
            yield field_num, wire_type, buf[pos : pos + length]
            pos += length
        elif wire_type == 5:
            if pos + 4 > n:
                raise ValueError("truncated 32-bit field in protobuf")
            yield field_num, wire_type, buf[pos : pos + 4]
            pos += 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire_type}")


def _pb_read_packed_uint32(buf: bytes) -> list[int]:
    out: list[int] = []
    pos = 0
    n = len(buf)
    while pos < n:
        v, pos = _pb_read_varint(buf, pos)
        out.append(v)
    return out


def _zigzag_decode(v: int) -> int:
    return (v >> 1) ^ -(v & 1)


def _decode_mvt_value(raw: bytes) -> Any:
    for fnum, wtype, val in _pb_iter_fields(raw):
        if fnum == 1 and wtype == 2:
            return val.decode("utf-8", "strict")
        if fnum == 2 and wtype == 5:
            return struct.unpack("<f", val)[0]
        if fnum == 3 and wtype == 1:
            return struct.unpack("<d", val)[0]
        if fnum == 4 and wtype == 0:
            return val - (1 << 64) if val >= (1 << 63) else val
        if fnum == 5 and wtype == 0:
            return val
        if fnum == 6 and wtype == 0:
            return _zigzag_decode(val)
        if fnum == 7 and wtype == 0:
            return bool(val)
    return None


def _seg_cross(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _pt_on_seg(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> bool:
    return (
        min(a[0], b[0]) - 1e-12 <= p[0] <= max(a[0], b[0]) + 1e-12
        and min(a[1], b[1]) - 1e-12 <= p[1] <= max(a[1], b[1]) + 1e-12
    )


def _segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    if (
        max(a1[0], a2[0]) < min(b1[0], b2[0]) - 1e-12
        or max(b1[0], b2[0]) < min(a1[0], a2[0]) - 1e-12
        or max(a1[1], a2[1]) < min(b1[1], b2[1]) - 1e-12
        or max(b1[1], b2[1]) < min(a1[1], a2[1]) - 1e-12
    ):
        return False
    eps = 1e-15
    o1 = _seg_cross(a1, a2, b1)
    o2 = _seg_cross(a1, a2, b2)
    o3 = _seg_cross(b1, b2, a1)
    o4 = _seg_cross(b1, b2, a2)
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    ):
        return True
    if abs(o1) <= eps and _pt_on_seg(b1, a1, a2):
        return True
    if abs(o2) <= eps and _pt_on_seg(b2, a1, a2):
        return True
    if abs(o3) <= eps and _pt_on_seg(a1, b1, b2):
        return True
    if abs(o4) <= eps and _pt_on_seg(a2, b1, b2):
        return True
    return False


def _ring_is_simple(ring: list[tuple[float, float]]) -> bool:
    """Return True iff closed ring has distinct vertices, no 180-deg backtrack, and no self-intersections."""
    n = len(ring)
    if n < 3 or len(set(ring)) != n:
        return False
    for i in range(n):
        a = ring[i - 1]
        b = ring[i]
        c = ring[(i + 1) % n]
        dx1, dy1 = b[0] - a[0], b[1] - a[1]
        dx2, dy2 = c[0] - b[0], c[1] - b[1]
        if abs(dx1 * dy2 - dy1 * dx2) <= 1e-15 and (dx1 * dx2 + dy1 * dy2) < 0.0:
            return False
    for i in range(n):
        a1, a2 = ring[i], ring[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            b1, b2 = ring[j], ring[(j + 1) % n]
            if _segments_intersect(a1, a2, b1, b2):
                return False
    return True


def _validate_mvt_polygons_ogr(
    polygons: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]],
) -> None:
    """Validate assembled MVT polygon/multipolygon topology via OGR/GEOS without repairing."""
    if ogr is None:
        return
    if len(polygons) == 1:
        geom = ogr.Geometry(ogr.wkbPolygon)
        ext_r, hole_rs = polygons[0]
        for ring in (ext_r, *hole_rs):
            lr = ogr.Geometry(ogr.wkbLinearRing)
            for px, py in ring:
                lr.AddPoint_2D(px, py)
            lr.AddPoint_2D(ring[0][0], ring[0][1])
            geom.AddGeometry(lr)
    else:
        geom = ogr.Geometry(ogr.wkbMultiPolygon)
        for ext_r, hole_rs in polygons:
            poly = ogr.Geometry(ogr.wkbPolygon)
            for ring in (ext_r, *hole_rs):
                lr = ogr.Geometry(ogr.wkbLinearRing)
                for px, py in ring:
                    lr.AddPoint_2D(px, py)
                lr.AddPoint_2D(ring[0][0], ring[0][1])
                poly.AddGeometry(lr)
            geom.AddGeometry(poly)
    if not geom.IsValid():
        raise ValueError("MVT POLYGON failed OGR/GEOS topology validity check")


def _ring_signed_area(ring: list[tuple[float, float]]) -> float:
    """Compute signed shoelace area of a closed polygon ring."""
    n = len(ring)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return 0.5 * s


def _polyline_length(pts: list[tuple[float, float]], *, closed: bool = False) -> float:
    n = len(pts)
    if n < 2:
        return 0.0
    total = 0.0
    limit = n if closed else (n - 1)
    for i in range(limit):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def _point_to_segment_dist(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx = x2 - x1
    dy = y2 - y1
    denom = dx * dx + dy * dy
    if denom <= 1e-18:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / denom
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _directed_vertex_to_edges_hausdorff(
    parts_a: list[list[tuple[float, float]]],
    parts_b: list[list[tuple[float, float]]],
    *,
    closed: bool,
) -> float:
    """Max distance from any vertex in `parts_a` to the nearest edge in `parts_b`."""
    segs_b: list[tuple[float, float, float, float]] = []
    for pb in parts_b:
        n = len(pb)
        limit = n if closed else (n - 1)
        for i in range(limit):
            x1, y1 = pb[i]
            x2, y2 = pb[(i + 1) % n]
            segs_b.append((x1, y1, x2, y2))
    if not segs_b:
        return float("inf")
    worst = 0.0
    for pa in parts_a:
        for px, py in pa:
            best = float("inf")
            for x1, y1, x2, y2 in segs_b:
                d = _point_to_segment_dist(px, py, x1, y1, x2, y2)
                if d < best:
                    best = d
                    if best == 0.0:
                        break
            if best > worst:
                worst = best
    return worst


def _decode_mvt_geometry(
    cmds: list[int], gtype: int, extent: int
) -> dict[str, Any]:
    """Decode and strictly validate MVT v2 geometry commands by geometry type into [0..1] tile space."""
    if gtype not in (1, 2, 3):
        raise ValueError(f"unsupported MVT geometry type {gtype}")
    if not cmds:
        raise ValueError("empty MVT geometry command stream")
    ext = float(max(1, extent))
    idx = 0
    n = len(cmds)
    cx = cy = 0

    def _read_point() -> tuple[float, float]:
        nonlocal idx, cx, cy
        cx += _zigzag_decode(cmds[idx])
        cy += _zigzag_decode(cmds[idx + 1])
        idx += 2
        return (cx / ext, cy / ext)

    all_pts: list[tuple[float, float]] = []
    parts: list[list[tuple[float, float]]] = []
    net_area = 0.0
    total_len = 0.0

    if gtype == 1:  # POINT / MULTIPOINT
        pts: list[tuple[float, float]] = []
        while idx < n:
            cmd_int = cmds[idx]
            idx += 1
            cmd_id = cmd_int & 0x7
            count = cmd_int >> 3
            if cmd_id != 1 or count < 1:
                raise ValueError(f"invalid MVT POINT command id={cmd_id} count={count}")
            if idx + 2 * count > n:
                raise ValueError("truncated MVT POINT coordinates")
            for _ in range(count):
                pt = _read_point()
                pts.append(pt)
                all_pts.append(pt)
        if not pts:
            raise ValueError("MVT POINT geometry contains no vertices")
        parts = [pts]
    elif gtype == 2:  # LINESTRING / MULTILINESTRING
        cur: list[tuple[float, float]] | None = None
        while idx < n:
            cmd_int = cmds[idx]
            idx += 1
            cmd_id = cmd_int & 0x7
            count = cmd_int >> 3
            if cmd_id == 1:
                if count != 1:
                    raise ValueError(f"MVT LINESTRING MoveTo must have count=1, got {count}")
                if cur is not None:
                    if len(cur) < 2:
                        raise ValueError("MVT LINESTRING part has fewer than 2 vertices")
                    parts.append(cur)
                if idx + 2 > n:
                    raise ValueError("truncated MVT LINESTRING MoveTo")
                pt = _read_point()
                cur = [pt]
                all_pts.append(pt)
            elif cmd_id == 2:
                if cur is None or count < 1:
                    raise ValueError("MVT LINESTRING LineTo without preceding MoveTo or count<1")
                if idx + 2 * count > n:
                    raise ValueError("truncated MVT LINESTRING LineTo")
                for _ in range(count):
                    pt = _read_point()
                    cur.append(pt)
                    all_pts.append(pt)
            else:
                raise ValueError(f"invalid MVT LINESTRING command id={cmd_id}")
        if cur is not None:
            if len(cur) < 2:
                raise ValueError("MVT LINESTRING part has fewer than 2 vertices")
            parts.append(cur)
        if not parts:
            raise ValueError("MVT LINESTRING contains no parts")
        for pl in parts:
            plen = _polyline_length(pl, closed=False)
            if plen <= 0.0:
                raise ValueError("MVT LINESTRING part has zero length")
            total_len += plen
    else:  # gtype == 3: POLYGON / MULTIPOLYGON
        cur_ring: list[tuple[float, float]] | None = None
        polygons: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]] = []
        while idx < n:
            cmd_int = cmds[idx]
            idx += 1
            cmd_id = cmd_int & 0x7
            count = cmd_int >> 3
            if cmd_id == 1:
                if cur_ring is not None:
                    raise ValueError("unclosed MVT POLYGON ring before next MoveTo")
                if count != 1:
                    raise ValueError(f"MVT POLYGON MoveTo must have count=1, got {count}")
                if idx + 2 > n:
                    raise ValueError("truncated MVT POLYGON MoveTo")
                pt = _read_point()
                cur_ring = [pt]
                all_pts.append(pt)
            elif cmd_id == 2:
                if cur_ring is None or count < 1:
                    raise ValueError("MVT POLYGON LineTo without preceding MoveTo or count<1")
                if idx + 2 * count > n:
                    raise ValueError("truncated MVT POLYGON LineTo")
                for _ in range(count):
                    pt = _read_point()
                    cur_ring.append(pt)
                    all_pts.append(pt)
            elif cmd_id == 7:
                if cur_ring is None or count != 1:
                    raise ValueError("invalid MVT POLYGON ClosePath")
                # Drop trailing duplicate of start vertex if present before closing.
                if len(cur_ring) >= 2 and cur_ring[-1] == cur_ring[0]:
                    cur_ring.pop()
                if len(cur_ring) < 3:
                    raise ValueError(f"MVT POLYGON ring has fewer than 3 vertices ({len(cur_ring)})")
                if not _ring_is_simple(cur_ring):
                    raise ValueError("MVT POLYGON ring is self-intersecting or retraces vertices/edges")
                r_area = _ring_signed_area(cur_ring)
                if abs(r_area) <= 0.0:
                    raise ValueError("MVT POLYGON ring is degenerate (zero area)")
                # MVT v2 section 4.3.4.4: exterior rings have positive signed area (CW in Y-down
                # tile coords); interior holes have negative signed area and follow their exterior ring.
                if r_area > 0.0:
                    polygons.append((cur_ring, []))
                else:
                    if not polygons:
                        raise ValueError(
                            "MVT POLYGON starts with negative-winding ring (invalid exterior winding)"
                        )
                    polygons[-1][1].append(cur_ring)
                net_area += r_area
                total_len += _polyline_length(cur_ring, closed=True)
                parts.append(cur_ring)
                cur_ring = None
            else:
                raise ValueError(f"invalid MVT POLYGON command id={cmd_id}")
        if cur_ring is not None:
            raise ValueError("unclosed MVT POLYGON ring (missing ClosePath)")
        if not polygons:
            raise ValueError("MVT POLYGON contains no exterior closed rings")
        if net_area <= 0.0:
            raise ValueError("MVT POLYGON has non-positive net area")
        _validate_mvt_polygons_ogr(polygons)

    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    return {
        "bbox": (min(xs), min(ys), max(xs), max(ys)),
        "parts": parts,
        "npts": len(all_pts),
        "area": abs(net_area),
        "length": total_len,
        "extent": int(max(1, extent)),
    }


def _mvt_geom_close(sf: dict[str, Any], rf: dict[str, Any]) -> bool:
    """Compare two decoded MVT geometries with tile-quantization-scaled tolerance."""
    if sf["type"] != rf["type"]:
        return False
    q_tol = max(3.0 / max(1, sf["extent"]), 3.0 / max(1, rf["extent"]))
    sb, rb = sf["bbox"], rf["bbox"]
    if any(abs(sb[k] - rb[k]) > q_tol for k in range(4)):
        return False
    gtype = rf["type"]
    if gtype == 1:
        s_pts = sf["parts"][0]
        r_pts = rf["parts"][0]
        for rx, ry in r_pts:
            if min(math.hypot(sx - rx, sy - ry) for sx, sy in s_pts) > q_tol:
                return False
        for sx, sy in s_pts:
            if min(math.hypot(sx - rx, sy - ry) for rx, ry in r_pts) > q_tol:
                return False
        return True
    if gtype == 2:
        if abs(sf["length"] - rf["length"]) > max(0.15 * rf["length"], 4.0 * q_tol):
            return False
        h1 = _directed_vertex_to_edges_hausdorff(rf["parts"], sf["parts"], closed=False)
        if h1 > q_tol:
            return False
        h2 = _directed_vertex_to_edges_hausdorff(sf["parts"], rf["parts"], closed=False)
        return h2 <= q_tol
    # Polygon (gtype == 3): compare symmetric boundary Hausdorff + net area within quantization error.
    area_tol = max(0.25 * rf["area"], q_tol * rf["length"] + q_tol * q_tol)
    if abs(sf["area"] - rf["area"]) > area_tol:
        return False
    h1 = _directed_vertex_to_edges_hausdorff(rf["parts"], sf["parts"], closed=True)
    if h1 > q_tol:
        return False
    h2 = _directed_vertex_to_edges_hausdorff(sf["parts"], rf["parts"], closed=True)
    return h2 <= q_tol


_MAX_MBTILES_TILES = 4096
_MAX_TILE_DECOMPRESSED_BYTES = 4 << 20
_MAX_MBTILES_DECODED_BYTES = 64 << 20


def _decompress_gzip_bounded(blob: bytes, max_bytes: int) -> bytes:
    """Decompress a gzip payload with strict output-size bounds to prevent decompression bombs."""
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = bytearray()
    pos = 0
    step = 65536
    while pos < len(blob):
        chunk = dec.decompress(blob[pos : pos + step], max_bytes + 1 - len(out))
        out.extend(chunk)
        if len(out) > max_bytes or dec.unconsumed_tail:
            raise ValueError(f"MVT tile exceeds decompressed size cap ({max_bytes} bytes)")
        pos += step
    out.extend(dec.flush(max_bytes + 1 - len(out)))
    if len(out) > max_bytes:
        raise ValueError(f"MVT tile exceeds decompressed size cap ({max_bytes} bytes)")
    return bytes(out)


def _decode_mvt_tile(
    blob: bytes, *, max_tile_bytes: int = _MAX_TILE_DECOMPRESSED_BYTES
) -> tuple[dict[str, list[dict[str, Any]]], int]:
    """Decode a gzip-compressed or raw Mapbox Vector Tile (MVT v2) protobuf payload with size bounds."""
    if not blob:
        raise ValueError("empty MVT tile blob")
    if blob[:2] == b"\x1f\x8b":
        raw = _decompress_gzip_bounded(blob, max_tile_bytes)
    else:
        if len(blob) > max_tile_bytes:
            raise ValueError(f"raw MVT tile exceeds size cap ({max_tile_bytes} bytes)")
        raw = blob
    if not raw:
        raise ValueError("empty decompressed MVT tile")
    layers: dict[str, list[dict[str, Any]]] = {}
    saw_layer = False
    for fnum, wtype, lbuf in _pb_iter_fields(raw):
        if fnum != 3 or wtype != 2:
            continue
        saw_layer = True
        lname = ""
        extent = 4096
        keys: list[str] = []
        values: list[Any] = []
        raw_feats: list[bytes] = []
        for lfnum, lwtype, lval in _pb_iter_fields(lbuf):
            if lfnum == 1 and lwtype == 2:
                lname = lval.decode("utf-8", "strict")
            elif lfnum == 2 and lwtype == 2:
                raw_feats.append(lval)
            elif lfnum == 3 and lwtype == 2:
                keys.append(lval.decode("utf-8", "strict"))
            elif lfnum == 4 and lwtype == 2:
                values.append(_decode_mvt_value(lval))
            elif lfnum == 5 and lwtype == 0:
                extent = int(lval) or 4096
        if not lname:
            raise ValueError("MVT layer missing name")
        if lname in layers:
            raise ValueError(f"MVT tile contains ambiguous duplicate layer {lname!r}")
        feats: list[dict[str, Any]] = []
        for fbuf in raw_feats:
            gtype = 0
            tags: list[int] = []
            geom_cmds: list[int] = []
            for ffnum, fwtype, fval in _pb_iter_fields(fbuf):
                if ffnum == 2 and fwtype == 2:
                    tags.extend(_pb_read_packed_uint32(fval))
                elif ffnum == 2 and fwtype == 0:
                    tags.append(int(fval))
                elif ffnum == 3 and fwtype == 0:
                    gtype = int(fval)
                elif ffnum == 4 and fwtype == 2:
                    geom_cmds.extend(_pb_read_packed_uint32(fval))
                elif ffnum == 4 and fwtype == 0:
                    geom_cmds.append(int(fval))
            if len(tags) % 2 != 0:
                raise ValueError("odd tag count in MVT feature")
            attrs: dict[str, Any] = {}
            for i in range(0, len(tags), 2):
                ki, vi = tags[i], tags[i + 1]
                if ki >= len(keys) or vi >= len(values):
                    raise ValueError("MVT feature tag index out of bounds")
                attrs[keys[ki]] = values[vi]
            ginfo = _decode_mvt_geometry(geom_cmds, gtype, extent)
            feats.append(
                {
                    "type": gtype,
                    "attrs": attrs,
                    "bbox": ginfo["bbox"],
                    "parts": ginfo["parts"],
                    "npts": ginfo["npts"],
                    "area": ginfo["area"],
                    "length": ginfo["length"],
                    "extent": ginfo["extent"],
                }
            )
        layers[lname] = feats
    if not saw_layer:
        raise ValueError("MVT tile contains no valid protobuf Layer messages")
    return layers, len(raw)


def compare_mbtiles(sub_path: Path, ref_path: Path) -> tuple[bool, str]:
    """Compare candidate MBTiles vector tile archive semantically with bounded decoded memory."""
    err = _check_regular_size(sub_path)
    if err:
        return False, err

    def _inspect(p: Path) -> tuple[dict[str, Any] | None, str | None]:
        conn = None
        try:
            with p.open("rb") as f:
                if f.read(16) != b"SQLite format 3\x00":
                    return None, f"{p.name} is not a SQLite/MBTiles database"
            conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                ).fetchall()
            }
            if not {"metadata", "tiles"}.issubset(tables):
                return None, f"MBTiles missing required metadata/tiles tables (got {sorted(tables)})"
            meta: dict[str, Any] = {}
            meta_bytes = 0
            for mk, mv in conn.execute("SELECT name, value FROM metadata"):
                meta_bytes += len(str(mk)) + len(str(mv))
                if meta_bytes > (4 << 20):
                    return None, "MBTiles metadata exceeds 4 MiB budget"
                meta[mk] = mv
            decoded_tiles: dict[tuple[int, int, int], dict[str, list[dict[str, Any]]]] = {}
            total_decoded = 0
            # AUD-05: stream rows and enforce per-tile, tile-count, and cumulative decoded-memory caps.
            for z, x, y, blob in conn.execute(
                "SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles"
            ):
                if len(decoded_tiles) >= _MAX_MBTILES_TILES:
                    return None, f"MBTiles exceeds tile count cap ({_MAX_MBTILES_TILES})"
                coord = (int(z), int(x), int(y))
                if coord in decoded_tiles:
                    return None, f"MBTiles contains duplicate tile row for coordinate {coord}"
                if not isinstance(blob, (bytes, bytearray)) or not blob:
                    return None, f"MBTiles tile {coord} has empty tile_data"
                rem_budget = _MAX_MBTILES_DECODED_BYTES - total_decoded
                if rem_budget <= 0:
                    return None, f"MBTiles exceeds cumulative decoded size cap ({_MAX_MBTILES_DECODED_BYTES} bytes)"
                try:
                    tile_layers, raw_len = _decode_mvt_tile(
                        bytes(blob),
                        max_tile_bytes=min(_MAX_TILE_DECOMPRESSED_BYTES, rem_budget),
                    )
                except Exception as exc:
                    return None, f"MBTiles tile {coord} invalid MVT payload: {exc}"
                total_decoded += raw_len
                decoded_tiles[coord] = tile_layers
            zooms = sorted({z for z, _, _ in decoded_tiles})
            return {"meta": meta, "tiles": decoded_tiles, "zooms": zooms}, None
        except Exception as exc:
            return None, f"failed reading MBTiles {p.name}: {exc}"
        finally:
            if conn is not None:
                conn.close()

    ref_info, rerr = _inspect(ref_path)
    if rerr or ref_info is None:
        return False, f"reference MBTiles error: {rerr}"
    sub_info, serr = _inspect(sub_path)
    if serr or sub_info is None:
        return False, f"candidate MBTiles invalid: {serr}"
    if sub_info["zooms"] != ref_info["zooms"]:
        return False, f"MBTiles zoom levels mismatch: sub={sub_info['zooms']} vs ref={ref_info['zooms']}"
    if set(sub_info["tiles"]) != set(ref_info["tiles"]):
        return (
            False,
            f"MBTiles tile coordinates mismatch: sub={len(sub_info['tiles'])} vs ref={len(ref_info['tiles'])}",
        )
    if ref_info["meta"].get("format") and sub_info["meta"].get("format") != ref_info["meta"].get("format"):
        return (
            False,
            f"MBTiles format metadata mismatch: sub={sub_info['meta'].get('format')!r} "
            f"vs ref={ref_info['meta'].get('format')!r}",
        )
    # AUD-10: validate declared minzoom/maxzoom metadata against actual tile coverage.
    if sub_info["zooms"]:
        actual_min_z, actual_max_z = min(sub_info["zooms"]), max(sub_info["zooms"])
        for zkey, expected_z in (("minzoom", actual_min_z), ("maxzoom", actual_max_z)):
            raw_z = sub_info["meta"].get(zkey)
            if raw_z is not None and str(raw_z).strip() != "":
                try:
                    decl_z = int(str(raw_z).strip())
                except ValueError:
                    return False, f"MBTiles metadata {zkey!r} is not an integer: {raw_z!r}"
                if zkey == "minzoom" and decl_z > actual_min_z:
                    return False, f"MBTiles metadata minzoom={decl_z} excludes actual min zoom {actual_min_z}"
                if zkey == "maxzoom" and decl_z < actual_max_z:
                    return False, f"MBTiles metadata maxzoom={decl_z} excludes actual max zoom {actual_max_z}"
                if decl_z != expected_z and ref_info["meta"].get(zkey) is not None:
                    return (
                        False,
                        f"MBTiles metadata {zkey}={decl_z} does not match actual zoom coverage {expected_z}",
                    )
    # AUD-10: confirm a standard GDAL MVT vector reader can reopen and query the archive.
    if gdal is not None:
        gds = None
        try:
            gds = gdal.OpenEx(str(sub_path), gdal.OF_VECTOR | gdal.OF_READONLY)
            if gds is None:
                return False, f"GDAL could not reopen candidate MBTiles archive {sub_path.name}"
            if gds.GetLayerCount() <= 0:
                return False, f"GDAL reopened {sub_path.name} with 0 vector layers"
            total_gdal_feats = sum(
                gds.GetLayer(i).GetFeatureCount() for i in range(gds.GetLayerCount())
            )
            if total_gdal_feats <= 0:
                return False, f"GDAL reopened {sub_path.name} with 0 readable features"
        except Exception as exc:
            return False, f"GDAL failed reading candidate MBTiles archive {sub_path.name}: {exc}"
        finally:
            gds = None

    total_features = 0
    for coord, r_layers in ref_info["tiles"].items():
        s_layers = sub_info["tiles"][coord]
        if set(s_layers) != set(r_layers):
            return (
                False,
                f"MBTiles tile {coord} layer mismatch: sub={sorted(s_layers)} vs ref={sorted(r_layers)}",
            )
        for lname, r_feats in r_layers.items():
            s_feats = s_layers[lname]
            if len(s_feats) != len(r_feats):
                return (
                    False,
                    f"MBTiles tile {coord} layer {lname!r} feature count mismatch: "
                    f"sub={len(s_feats)} vs ref={len(r_feats)}",
                )
            unmatched = list(range(len(s_feats)))
            for rf in r_feats:
                r_attrs = {k.lower(): v for k, v in rf["attrs"].items() if k.lower() not in AUTO_ID_FIELDS}
                rb = rf["bbox"]
                found_i = None
                for si in unmatched:
                    sf = s_feats[si]
                    if not _mvt_geom_close(sf, rf):
                        continue
                    s_attrs = {k.lower(): v for k, v in sf["attrs"].items() if k.lower() not in AUTO_ID_FIELDS}
                    if all(_value_equal(s_attrs.get(k), v, rel_tol=1e-2, abs_tol=1e-2) for k, v in r_attrs.items()):
                        found_i = si
                        break
                if found_i is None:
                    return (
                        False,
                        f"MBTiles tile {coord} layer {lname!r} unmatched feature (bbox={rb}, attrs={r_attrs})",
                    )
                unmatched.remove(found_i)
                total_features += 1

    return (
        True,
        f"MBTiles matched ({len(ref_info['tiles'])} decoded tiles, {total_features} features across zooms {ref_info['zooms']})",
    )


def normalize_cli_text(text: str, *, work_dir: str = "") -> str:
    """Mask volatile paths, UUIDs, timestamps, and timings for clean-room CLI text comparison."""
    out = text.replace("\r\n", "\n")
    if work_dir:
        out = out.replace(work_dir, "<WORKDIR>")
    out = _UUID_RX.sub("<UUID>", out)
    out = _TS_RX.sub("<TIMESTAMP>", out)
    out = _ELAPSED_RX.sub("<TIME>", out)
    return out


def _alg_display_name(meta: Any) -> str | None:
    if not isinstance(meta, dict) or not meta:
        return None
    for key in ("name", "display_name", "title"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _is_valid_algorithm_record(alg_id: Any, meta: Any) -> bool:
    if not isinstance(alg_id, str) or ":" not in alg_id:
        return False
    prov, short = alg_id.split(":", 1)
    if not prov.strip() or not short.strip():
        return False
    return _alg_display_name(meta) is not None


def _has_usable_type_field(entry: dict[str, Any]) -> bool:
    t = entry.get("type")
    if isinstance(t, str) and t.strip():
        return True
    if isinstance(t, dict):
        for key in ("id", "name", "description"):
            v = t.get(key)
            if isinstance(v, str) and v.strip():
                return True
    for alt in ("parameter_type", "data_type"):
        v = entry.get(alt)
        if isinstance(v, str) and v.strip():
            return True
    return False


def _has_usable_label_field(entry: dict[str, Any]) -> bool:
    for key in ("description", "name", "display_name", "label"):
        v = entry.get(key)
        if isinstance(v, str):
            s = v.strip()
            if len(s) >= 3 and re.search(r"[A-Za-z]{2}", s):
                return True
    return False


def _entry_description_text(entry: dict[str, Any]) -> str:
    """Extract descriptive text (excluding raw uppercase parameter key in `name`) for parameter help checks."""
    parts: list[str] = []
    for key in ("description", "help", "display_name", "label"):
        v = entry.get(key)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
    if not parts:
        raw_def = entry.get("raw_definition")
        if isinstance(raw_def, dict):
            for key in ("description", "help"):
                v = raw_def.get(key)
                if isinstance(v, str) and v.strip():
                    parts.append(v.strip())
    return " ".join(parts).strip()


def _parse_enum_source(src: Any) -> dict[int, str] | None:
    """Parse an enum option container into `{numeric_value: label}` preserving explicit keys/values."""
    mapping: dict[int, str] = {}
    if isinstance(src, dict) and src:
        for k, val in src.items():
            if isinstance(k, bool):
                continue
            ks = str(k).strip()
            try:
                idx = int(ks)
            except ValueError:
                continue
            lbl = ""
            if isinstance(val, str):
                lbl = val.strip()
            elif isinstance(val, dict):
                raw_l = val.get("label") or val.get("name") or val.get("description") or ""
                if isinstance(raw_l, str):
                    lbl = raw_l.strip()
            if lbl:
                mapping[idx] = lbl
        return mapping
    if isinstance(src, list) and src:
        for pos, item in enumerate(src):
            if isinstance(item, str) and item.strip():
                mapping[pos] = item.strip()
            elif isinstance(item, dict):
                raw_l = item.get("label") or item.get("name") or item.get("description") or ""
                if not isinstance(raw_l, str) or not raw_l.strip():
                    continue
                idx = pos
                for vk in ("value", "id", "index", "code"):
                    if vk in item and item[vk] is not None and not isinstance(item[vk], bool):
                        try:
                            idx = int(str(item[vk]).strip())
                            break
                        except ValueError:
                            pass
                mapping[idx] = raw_l.strip()
        return mapping
    return None


def _extract_enum_option_maps(entry: dict[str, Any]) -> list[dict[int, str]]:
    """Extract all non-empty `{numeric_value: label}` maps declared by an enum parameter."""
    out: list[dict[int, str]] = []
    for key in ("available_options", "options", "choices", "values", "enum"):
        if key in entry and entry[key]:
            parsed = _parse_enum_source(entry[key])
            if parsed is not None:
                out.append(parsed)
    for sub_key in ("raw_definition", "type"):
        sub = entry.get(sub_key)
        if isinstance(sub, dict):
            for key in ("available_options", "options", "choices", "values", "enum"):
                if key in sub and sub[key]:
                    parsed = _parse_enum_source(sub[key])
                    if parsed is not None:
                        out.append(parsed)
    return out


_PLACEHOLDER_LABEL_RX = re.compile(
    r"^(?:alg(?:orithm)?|item|tool|entry|op(?:eration)?|func(?:tion)?|proc(?:ess)?|"
    r"cmd|command|stub|dummy|placeholder|todo|test|task|name|label|desc(?:ription)?|"
    r"parameter|param|value|option|unknown|none|null|native)\s*(?:[#:_\-]*\s*\d+\s*)*$",
    re.IGNORECASE,
)

_ALG_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "from",
        "with",
        "into",
        "by",
        "to",
        "of",
        "in",
        "on",
        "as",
        "at",
        "or",
        "an",
        "all",
        "per",
        "via",
        "using",
        "based",
        "only",
        "new",
        "set",
        "get",
        "add",
        "make",
        "layer",
        "layers",
        "vector",
        "feature",
        "features",
        "algorithm",
        "native",
    }
)


def _alg_tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= 2]


def _label_aligns_with_algorithm(alg_id: str, cand_label: str, ref_label: str | None) -> bool:
    """True when `cand_label` is a non-placeholder label semantically aligned with `alg_id` / `ref_label`."""
    lbl = cand_label.strip()
    if len(lbl) < 3 or not re.search(r"[A-Za-z]{2}", lbl):
        return False
    if _PLACEHOLDER_LABEL_RX.match(lbl):
        return False
    cand_toks = _alg_tokens(lbl)
    if not cand_toks:
        return False
    slug = alg_id.split(":", 1)[1].lower() if ":" in alg_id else alg_id.lower()
    slug_compact = re.sub(r"[^a-z0-9]", "", slug)

    # Check domain token overlap with harvested reference label when available.
    if ref_label:
        ref_all = _alg_tokens(ref_label)
        ref_domain = [t for t in ref_all if t not in _ALG_STOPWORDS] or ref_all
        for ct in cand_toks:
            if ct in _ALG_STOPWORDS and len(cand_toks) > 1:
                continue
            for rt in ref_domain:
                if ct == rt:
                    return True
                if len(ct) >= 4 and len(rt) >= 4 and (ct[:4] == rt[:4] or ct in rt or rt in ct):
                    return True
    # Also accept alignment against the canonical algorithm slug (allows clean-room rewordings).
    slug_parts = [p for p in re.split(r"[_-]+", slug) if len(p) >= 2]
    for ct in cand_toks:
        if ct in _ALG_STOPWORDS and len(cand_toks) > 1:
            continue
        if ct in slug_parts:
            return True
        if len(ct) >= 4 and (ct in slug_compact or ct[:4] in slug_compact):
            return True
    return False


def check_catalog_label_semantics(
    id_to_label: dict[str, str],
    *,
    expected_alg_label_keywords: dict[str, tuple[str, ...]] | None = None,
    expected_alg_label_groups: dict[str, list[list[str]]] | None = None,
    reference_alg_labels: dict[str, str] | None = None,
    min_aligned_count: int = 0,
    min_distinct_aligned_labels: int = 0,
    min_aligned_ratio: float | None = None,
) -> tuple[bool, str]:
    """Validate meaningful ID-to-label associations across an entire processing catalog."""
    norm_map = {str(k).strip().lower(): str(v).strip() for k, v in id_to_label.items()}

    if expected_alg_label_keywords:
        for aid, kws in expected_alg_label_keywords.items():
            lbl = norm_map.get(aid.lower(), "").lower()
            if not lbl:
                return False, f"missing algorithm {aid!r} with display label"
            if not any(str(kw).lower() in lbl for kw in kws):
                return (
                    False,
                    f"algorithm {aid!r} label {lbl!r} does not match expected semantics {list(kws)}",
                )

    if expected_alg_label_groups:
        for aid, groups in expected_alg_label_groups.items():
            lbl = norm_map.get(aid.lower(), "").lower()
            if not lbl:
                return False, f"missing algorithm {aid!r} with display label"
            for grp in groups:
                if not any(str(kw).lower() in lbl for kw in grp):
                    return (
                        False,
                        f"algorithm {aid!r} label {lbl!r} missing required concept from {list(grp)}",
                    )

    if reference_alg_labels or min_aligned_count > 0 or min_distinct_aligned_labels > 0:
        ref_norm = (
            {str(k).strip().lower(): str(v).strip() for k, v in reference_alg_labels.items()}
            if reference_alg_labels
            else {}
        )
        aligned_ids = 0
        aligned_labels: set[str] = set()
        mismatched_samples: list[str] = []
        for aid, lbl in norm_map.items():
            if _label_aligns_with_algorithm(aid, lbl, ref_norm.get(aid)):
                aligned_ids += 1
                aligned_labels.add(lbl.lower())
            elif len(mismatched_samples) < 5:
                mismatched_samples.append(f"{aid}={lbl!r}")
        total = len(norm_map)
        if min_aligned_count > 0 and aligned_ids < min_aligned_count:
            return (
                False,
                f"only {aligned_ids}/{total} algorithms have semantically aligned non-placeholder labels "
                f"(expected >= {min_aligned_count}; examples: {mismatched_samples})",
            )
        if min_distinct_aligned_labels > 0 and len(aligned_labels) < min_distinct_aligned_labels:
            return (
                False,
                f"only {len(aligned_labels)} distinct semantically aligned algorithm labels "
                f"(expected >= {min_distinct_aligned_labels}; examples: {mismatched_samples})",
            )
        req_ratio = min_aligned_ratio if min_aligned_ratio is not None else (0.85 if ref_norm else 0.75)
        if total >= 20 and (aligned_ids / total) < req_ratio:
            return (
                False,
                f"catalog label alignment ratio too low: {aligned_ids}/{total} ({aligned_ids / total:.2%}) "
                f"< {req_ratio:.0%} (examples: {mismatched_samples})",
            )
    return True, "ok"


def _lookup_dotted(data: dict[str, Any], dotted: str) -> tuple[bool, Any]:
    cur: Any = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _extract_type_tokens(entry: dict[str, Any]) -> str:
    parts: list[str] = []
    t = entry.get("type")
    if isinstance(t, str) and t.strip():
        parts.append(t.strip())
    elif isinstance(t, dict):
        for key in ("id", "name", "description"):
            v = t.get(key)
            if isinstance(v, str) and v.strip():
                parts.append(v.strip())
    for alt in ("parameter_type", "data_type"):
        v = entry.get(alt)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
    raw_def = entry.get("raw_definition")
    if isinstance(raw_def, dict):
        pt = raw_def.get("parameter_type")
        if isinstance(pt, str) and pt.strip():
            parts.append(pt.strip())
    return " ".join(parts)


def parse_extent_value(raw: Any) -> tuple[float, float, float, float] | None:
    """Parse QGIS Processing EXTENT string (`xmin,xmax,ymin,ymax [EPSG:...]`) into 4 floats."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if "[" in s:
        s = s.split("[", 1)[0].strip()
    parts = [p.strip() for p in s.split(",")]
    if len(parts) != 4:
        return None
    try:
        vals = tuple(float(p) for p in parts)
        if not all(math.isfinite(v) for v in vals):
            return None
        return vals  # type: ignore[return-value]
    except ValueError:
        return None


def validate_output_uri_selector(
    raw_uri: str,
    expected_basename: str,
    *,
    run_dir: Path | None = None,
    expected_rel_path: str | None = None,
    expected_layer_name: str | None = None,
) -> tuple[bool, str]:
    """Validate an output file URI basename and any explicit `|layername=` / `|layerid=` selector."""
    s = raw_uri.strip().replace("\\", "/")
    parts = [p.strip() for p in s.split("|") if p.strip()]
    if not parts:
        return False, f"empty output URI {raw_uri!r}"
    got_base = PurePosixPath(parts[0]).name
    if got_base != expected_basename:
        return False, f"path {raw_uri!r} basename {got_base!r} != expected {expected_basename!r}"
    sel_name: str | None = None
    sel_id: int | None = None
    for seg in parts[1:]:
        low = seg.lower()
        if low.startswith("layername="):
            sel_name = seg.split("=", 1)[1].strip()
        elif low.startswith("layerid="):
            raw_id = seg.split("=", 1)[1].strip()
            try:
                sel_id = int(raw_id)
            except ValueError:
                return False, f"invalid layerid selector in {raw_uri!r}"
    if sel_name is not None or sel_id is not None:
        target: Path | None = None
        if run_dir is not None:
            if expected_rel_path:
                cand = run_dir / expected_rel_path
                if cand.is_file():
                    target = cand
            if target is None:
                cand2 = run_dir / "out" / expected_basename
                if cand2.is_file():
                    target = cand2
        if target is not None and ogr is not None:
            ds = None
            try:
                ds = ogr.Open(str(target), 0)
                if ds is None:
                    return False, f"output URI {raw_uri!r} target {target.name} is unreadable by OGR"
                if sel_name is not None and ds.GetLayerByName(sel_name) is None:
                    avail = [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]
                    return (
                        False,
                        f"output URI {raw_uri!r} selects nonexistent layer {sel_name!r} (available {avail})",
                    )
                if sel_id is not None and not (0 <= sel_id < ds.GetLayerCount()):
                    return (
                        False,
                        f"output URI {raw_uri!r} selects out-of-range layerid={sel_id} (count={ds.GetLayerCount()})",
                    )
            finally:
                ds = None
        else:
            if sel_name is not None and expected_layer_name and sel_name != expected_layer_name:
                return (
                    False,
                    f"output URI {raw_uri!r} layer selector {sel_name!r} != expected {expected_layer_name!r}",
                )
            if sel_id is not None and sel_id != 0:
                return False, f"output URI {raw_uri!r} selects unexpected layerid={sel_id}"
    return True, "ok"


def compare_json_subset(
    sub_raw: bytes,
    *,
    required_keys: tuple[str, ...] = (),
    forbidden_keys: tuple[str, ...] = (),
    required_dict_keys: tuple[str, ...] = (),
    required_nonempty_dicts: tuple[str, ...] = (),
    required_dict_entries: dict[str, tuple[str, ...]] | None = None,
    required_typed_entries: dict[str, tuple[str, ...]] | None = None,
    required_entry_type_patterns: dict[str, dict[str, str]] | None = None,
    min_distinct_entry_labels: dict[str, int] | None = None,
    expected_entry_label_keywords: dict[str, dict[str, list[str]]] | None = None,
    expected_enum_options: dict[str, dict[str, list[list[str]]]] | None = None,
    expected_param_defaults: dict[str, dict[str, Any]] | None = None,
    expected_exact_dicts: dict[str, dict[str, Any]] | None = None,
    required_provider_names: tuple[str, ...] = (),
    required_string_patterns: dict[str, str] | None = None,
    expected_values: dict[str, Any] | None = None,
    exact_int_values: dict[str, int] | None = None,
    expected_crs_results: dict[str, str] | None = None,
    expected_extent_results: dict[str, tuple[float, float, float, float]] | None = None,
    expected_product_keys: tuple[tuple[str, str, str], ...] = (),
    expected_file_results: dict[str, str] | None = None,
    expected_file_relpaths: dict[str, str] | None = None,
    expected_file_layers: dict[str, str] | None = None,
    run_dir: Path | None = None,
    require_results_dict: bool = False,
    min_algorithms: int = 0,
    min_distinct_alg_names: int = 0,
    required_algorithms: tuple[str, ...] = (),
    allowed_algorithms: tuple[str, ...] = (),
    expected_alg_label_keywords: dict[str, tuple[str, ...]] | None = None,
    expected_alg_label_groups: dict[str, list[list[str]]] | None = None,
    reference_alg_labels: dict[str, str] | None = None,
    rel_tol: float = 1e-3,
    abs_tol: float = 1e-4,
) -> tuple[bool, str]:
    """Validate structured JSON stdout/file output from `qgis_process --json`."""
    try:
        data = json.loads(sub_raw.decode("utf-8"))
    except Exception as exc:
        return False, f"invalid JSON output: {exc}"
    if not isinstance(data, dict):
        return False, f"expected JSON object, got {type(data).__name__}"

    for k in forbidden_keys:
        if k in data:
            return False, f"JSON contains unexpected key {k!r} for this command"

    for k in required_keys:
        if k not in data or data[k] is None:
            return False, f"JSON missing non-null required key {k!r}"

    for k in required_dict_keys:
        if not isinstance(data.get(k), dict):
            return False, f"JSON key {k!r} must be an object (got {type(data.get(k)).__name__})"

    if expected_exact_dicts:
        for k, exp_d in expected_exact_dicts.items():
            got = data.get(k)
            if not isinstance(got, dict):
                return False, f"JSON key {k!r} must be an object"
            if set(got.keys()) != set(exp_d.keys()):
                return (
                    False,
                    f"JSON object {k!r} keys mismatch: sub={sorted(got.keys())} vs expected={sorted(exp_d.keys())}",
                )
            for ek, ev in exp_d.items():
                if got[ek] != ev:
                    return False, f"JSON {k}.{ek} mismatch: sub={got[ek]!r} vs expected={ev!r}"

    for k in required_nonempty_dicts:
        val = data.get(k)
        if not isinstance(val, dict) or not val:
            return False, f"JSON key {k!r} must be a non-empty object"

    if required_dict_entries:
        for parent, subkeys in required_dict_entries.items():
            container = data.get(parent)
            if not isinstance(container, dict):
                return False, f"JSON key {parent!r} must be an object"
            for sk in subkeys:
                entry = container.get(sk)
                if not isinstance(entry, dict) or not entry:
                    return False, f"JSON {parent}.{sk} must be a non-empty object"

    if required_typed_entries:
        for parent, subkeys in required_typed_entries.items():
            container = data.get(parent)
            if not isinstance(container, dict):
                return False, f"JSON key {parent!r} must be an object"
            for sk in subkeys:
                entry = container.get(sk)
                if not isinstance(entry, dict) or not entry:
                    return False, f"JSON {parent}.{sk} must be a non-empty object"
                if not _has_usable_label_field(entry):
                    return (
                        False,
                        f"JSON {parent}.{sk} missing usable description/name string",
                    )
                if not _has_usable_type_field(entry):
                    return False, f"JSON {parent}.{sk} missing usable type descriptor"

    if required_entry_type_patterns:
        for parent, pat_map in required_entry_type_patterns.items():
            container = data.get(parent)
            if not isinstance(container, dict):
                return False, f"JSON key {parent!r} must be an object"
            for sk, pat in pat_map.items():
                entry = container.get(sk)
                if not isinstance(entry, dict):
                    return False, f"JSON {parent}.{sk} must be an object"
                tstr = _extract_type_tokens(entry)
                if not re.search(pat, tstr, re.IGNORECASE):
                    return (
                        False,
                        f"JSON {parent}.{sk} type {tstr!r} does not match expected category /{pat}/",
                    )

    if expected_param_defaults:
        for parent, def_map in expected_param_defaults.items():
            container = data.get(parent)
            if not isinstance(container, dict):
                return False, f"JSON key {parent!r} must be an object"
            for sk, exp_def in def_map.items():
                entry = container.get(sk)
                if not isinstance(entry, dict):
                    return False, f"JSON {parent}.{sk} must be an object"
                if "default_value" not in entry and "default" not in entry:
                    return False, f"JSON {parent}.{sk} missing default_value"
                got_def = entry.get("default_value") if "default_value" in entry else entry.get("default")
                if not _value_equal(got_def, exp_def, rel_tol=1e-4, abs_tol=1e-4):
                    return (
                        False,
                        f"JSON {parent}.{sk} default mismatch: sub={got_def!r} vs expected={exp_def!r}",
                    )

    if min_distinct_entry_labels:
        for parent, need_n in min_distinct_entry_labels.items():
            container = data.get(parent)
            if not isinstance(container, dict):
                return False, f"JSON key {parent!r} must be an object"
            descs = {
                d.lower()
                for entry in container.values()
                if isinstance(entry, dict)
                and (d := _entry_description_text(entry))
                and not _PLACEHOLDER_LABEL_RX.match(d)
            }
            if len(descs) < int(need_n):
                return (
                    False,
                    f"JSON {parent} has only {len(descs)} distinct meaningful descriptions (expected >= {need_n})",
                )

    if expected_entry_label_keywords:
        for parent, kw_map in expected_entry_label_keywords.items():
            container = data.get(parent)
            if not isinstance(container, dict):
                return False, f"JSON key {parent!r} must be an object"
            for sk, kws in kw_map.items():
                entry = container.get(sk)
                if not isinstance(entry, dict):
                    return False, f"JSON {parent}.{sk} must be an object"
                dtxt = _entry_description_text(entry)
                if not dtxt or _PLACEHOLDER_LABEL_RX.match(dtxt):
                    return False, f"JSON {parent}.{sk} missing meaningful description (got {dtxt!r})"
                dl = dtxt.lower()
                if not any(str(kw).lower() in dl for kw in kws):
                    return (
                        False,
                        f"JSON {parent}.{sk} description {dtxt!r} does not identify parameter ({list(kws)})",
                    )

    if expected_enum_options:
        for parent, enum_map in expected_enum_options.items():
            container = data.get(parent)
            if not isinstance(container, dict):
                return False, f"JSON key {parent!r} must be an object"
            for sk, exp_choices in enum_map.items():
                entry = container.get(sk)
                if not isinstance(entry, dict):
                    return False, f"JSON {parent}.{sk} must be an object"
                opt_maps = _extract_enum_option_maps(entry)
                if not opt_maps:
                    return (
                        False,
                        f"JSON {parent}.{sk} missing enum option mapping (expected values 0..{len(exp_choices) - 1})",
                    )
                for opt_map in opt_maps:
                    for idx, aliases in enumerate(exp_choices):
                        if idx not in opt_map:
                            return (
                                False,
                                f"JSON {parent}.{sk} enum mapping {opt_map!r} missing value {idx} ({list(aliases)})",
                            )
                        got_lbl = opt_map[idx].lower()
                        if not any(str(a).lower() in got_lbl for a in aliases):
                            return (
                                False,
                                f"JSON {parent}.{sk} enum value {idx}={opt_map[idx]!r} does not match expected {list(aliases)}",
                            )

    if required_provider_names:
        providers = data.get("providers")
        if not isinstance(providers, dict):
            return False, "JSON missing 'providers' object"
        for pname in required_provider_names:
            pobj = providers.get(pname)
            if not isinstance(pobj, dict):
                return False, f"JSON providers.{pname} must be an object"
            has_pname = any(
                isinstance(pobj.get(k), str) and len(pobj[k].strip()) >= 2
                for k in ("name", "long_name", "display_name")
            )
            if not has_pname:
                return False, f"JSON providers.{pname} missing usable provider name"
            palgs = pobj.get("algorithms")
            if not isinstance(palgs, dict) or not palgs:
                return False, f"JSON providers.{pname}.algorithms must be a non-empty object"
            bad_recs = [
                aid for aid, meta in palgs.items() if not _is_valid_algorithm_record(aid, meta)
            ]
            if bad_recs:
                return (
                    False,
                    f"JSON providers.{pname}.algorithms contains malformed entries: {bad_recs[:5]}",
                )

    if required_string_patterns:
        for dotted, pattern in required_string_patterns.items():
            found, val = _lookup_dotted(data, dotted)
            if not found or not isinstance(val, str) or not re.search(pattern, val, re.IGNORECASE):
                return (
                    False,
                    f"JSON {dotted!r} did not match /{pattern}/ (got {val!r})",
                )

    if (
        required_algorithms
        or min_algorithms > 0
        or expected_alg_label_keywords
        or expected_alg_label_groups
        or reference_alg_labels
    ):
        allowed_set = {a.lower() for a in allowed_algorithms} if allowed_algorithms else None
        # AUD-07: scope algorithm counts to required providers (never pool unrelated/top-level entries)
        # and deduplicate by canonical lowercased algorithm ID.
        algs: dict[str, dict[str, Any]] = {}
        if required_provider_names and isinstance(data.get("providers"), dict):
            for pname in required_provider_names:
                pobj = data["providers"].get(pname)
                if isinstance(pobj, dict) and isinstance(pobj.get("algorithms"), dict):
                    for aid, meta in pobj["algorithms"].items():
                        cid = str(aid).strip().lower()
                        if (
                            cid.startswith(f"{pname.lower()}:")
                            and _is_valid_algorithm_record(aid, meta)
                            and (allowed_set is None or cid in allowed_set)
                        ):
                            algs[cid] = meta
        else:
            if isinstance(data.get("algorithms"), dict):
                for aid, meta in data["algorithms"].items():
                    cid = str(aid).strip().lower()
                    if _is_valid_algorithm_record(aid, meta) and (
                        allowed_set is None or cid in allowed_set
                    ):
                        algs[cid] = meta
            if isinstance(data.get("providers"), dict):
                for prov in data["providers"].values():
                    if isinstance(prov, dict) and isinstance(prov.get("algorithms"), dict):
                        for aid, meta in prov["algorithms"].items():
                            cid = str(aid).strip().lower()
                            if _is_valid_algorithm_record(aid, meta) and (
                                allowed_set is None or cid in allowed_set
                            ):
                                algs[cid] = meta
        if not algs:
            return False, "JSON missing valid known 'algorithms' records in required provider"
        if len(algs) < min_algorithms:
            return False, f"too few genuine canonical algorithms listed ({len(algs)} < {min_algorithms})"
        if min_distinct_alg_names > 0:
            distinct_names = {
                nm.lower()
                for meta in algs.values()
                if (nm := _alg_display_name(meta)) is not None
            }
            if len(distinct_names) < min_distinct_alg_names:
                return (
                    False,
                    f"too few distinct algorithm display names ({len(distinct_names)} < {min_distinct_alg_names})",
                )
        missing = [a for a in required_algorithms if a.lower() not in algs]
        if missing:
            return False, f"missing required valid algorithms: {missing[:10]}"
        id_to_label = {
            cid: (_alg_display_name(meta) or "") for cid, meta in algs.items()
        }
        ok_cat, msg_cat = check_catalog_label_semantics(
            id_to_label,
            expected_alg_label_keywords=expected_alg_label_keywords,
            expected_alg_label_groups=expected_alg_label_groups,
            reference_alg_labels=reference_alg_labels,
            min_aligned_count=min_algorithms,
            min_distinct_aligned_labels=min_distinct_alg_names,
        )
        if not ok_cat:
            return False, msg_cat

    if (
        require_results_dict
        or expected_values
        or exact_int_values
        or expected_crs_results
        or expected_extent_results
        or expected_file_results
        or expected_product_keys
    ):
        if require_results_dict:
            if not isinstance(data.get("results"), dict):
                return False, "JSON missing 'results' object"
            target = data["results"]
        else:
            target = data.get("results") if isinstance(data.get("results"), dict) else data
        if expected_values:
            for k, exp in expected_values.items():
                if k not in target:
                    return False, f"JSON results missing key {k!r} (got keys {sorted(target)})"
                if not _value_equal(target[k], exp, rel_tol=rel_tol, abs_tol=abs_tol):
                    return False, f"JSON key {k!r} mismatch: sub={target[k]!r} vs ref={exp!r}"
        if exact_int_values:
            for k, exp_i in exact_int_values.items():
                if k not in target:
                    return False, f"JSON results missing integer key {k!r} (got keys {sorted(target)})"
                val = target[k]
                if (
                    isinstance(val, bool)
                    or not isinstance(val, (int, float))
                    or not math.isfinite(float(val))
                    or not float(val).is_integer()
                    or int(round(float(val))) != int(exp_i)
                ):
                    return (
                        False,
                        f"JSON discrete count/dimension {k!r} mismatch: sub={val!r} vs exact={int(exp_i)}",
                    )
        if expected_crs_results:
            for k, exp_crs in expected_crs_results.items():
                if k not in target or not isinstance(target[k], str) or not target[k].strip():
                    return False, f"JSON results missing CRS key {k!r} (got {target.get(k)!r})"
                ok_c, msg_c = crs_equivalent(target[k].strip(), exp_crs)
                if not ok_c:
                    return False, f"JSON results.{k} CRS mismatch: {msg_c}"
        if expected_extent_results:
            for k, exp_ext in expected_extent_results.items():
                if k not in target:
                    return False, f"JSON results missing extent key {k!r}"
                got_ext = parse_extent_value(target[k])
                if got_ext is None:
                    return False, f"JSON results.{k} invalid extent value {target[k]!r}"
                span = max(1.0, abs(exp_ext[1] - exp_ext[0]), abs(exp_ext[3] - exp_ext[2]))
                etol = max(1e-2, 1e-3 * span)
                if any(abs(got_ext[i] - exp_ext[i]) > etol for i in range(4)):
                    return False, f"JSON results.{k} extent mismatch: sub={got_ext} vs ref={exp_ext}"
        for prod_k, a_k, b_k in expected_product_keys:
            if prod_k in target and a_k in target and b_k in target:
                try:
                    if int(round(float(target[prod_k]))) != int(round(float(target[a_k]))) * int(round(float(target[b_k]))):
                        return (
                            False,
                            f"JSON inconsistent dimensions: {prod_k}={target[prod_k]!r} != {a_k}*{b_k}",
                        )
                except (TypeError, ValueError):
                    return False, f"JSON non-numeric dimension keys ({prod_k}, {a_k}, {b_k})"
        if expected_file_results:
            for k, exp_basename in expected_file_results.items():
                if k not in target:
                    return False, f"JSON results missing output path key {k!r} (got keys {sorted(target)})"
                val = target[k]
                if not isinstance(val, str) or not val.strip():
                    return False, f"JSON results.{k} must be a non-empty output path string (got {val!r})"
                ok_u, msg_u = validate_output_uri_selector(
                    val,
                    exp_basename,
                    run_dir=run_dir,
                    expected_rel_path=(expected_file_relpaths or {}).get(k),
                    expected_layer_name=(expected_file_layers or {}).get(k),
                )
                if not ok_u:
                    return False, f"JSON results.{k} {msg_u}"

    return True, "JSON output matched"
