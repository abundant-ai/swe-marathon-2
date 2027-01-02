"""Build-time deterministic test suite generator and reference recorder for qgis-rebuild.

Runs ONLY inside the `gold` build stage of `tests/Dockerfile` (removed from the final
runtime verifier image). Generates a fixed-seed city-scale geospatial dataset via
`make_projects.py`, executes every test case against the frozen `/opt/qgis/bin/qgis_process`
build to record expected vector/raster/layout/JSON outputs, and writes
`/data/qgis-tests/manifest.json`.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

try:
    from osgeo import ogr as _ogr
except ImportError:  # pragma: no cover
    _ogr = None

_VOLATILE_RESULT_KEYS = frozenset(
    {"TIME", "ELAPSED", "DURATION", "MEMORY", "TIMESTAMP", "UUID", "PID", "LAYER_NAME", "FILE_PATH"}
)
_EXACT_INT_RESULT_RX = re.compile(
    r"(?:^|_)(?:COUNT|WIDTH_IN_PIXELS|HEIGHT_IN_PIXELS|TOTAL_PIXEL_COUNT|"
    r"NODATA_PIXEL_COUNT|BAND_COUNT|BANDS|FEATURES|CLUSTERS|NUM_[A-Z0-9_]+)$",
    re.IGNORECASE,
)
_CRS_RESULT_RX = re.compile(r"(?:^|_)(?:CRS|CRS_AUTHID|PROJECTION|SRS)$", re.IGNORECASE)


def _detect_first_vector_layer(path: Path) -> str | None:
    if _ogr is None or not path.is_file():
        return None
    if path.suffix.lower() not in (".gpkg", ".sqlite", ".shp", ".geojson", ".json"):
        return None
    ds = None
    try:
        ds = _ogr.Open(str(path), 0)
        if ds is not None and ds.GetLayerCount() >= 1:
            lyr = ds.GetLayer(0)
            return lyr.GetName() if lyr is not None else None
    except Exception:
        return None
    finally:
        ds = None
    return None


def _parse_extent_str(raw: str) -> list[float] | None:
    s = raw.strip()
    if "[" in s:
        s = s.split("[", 1)[0].strip()
    parts = [p.strip() for p in s.split(",")]
    if len(parts) != 4:
        return None
    try:
        vals = [float(p) for p in parts]
        if not all(math.isfinite(v) for v in vals):
            return None
        return vals
    except ValueError:
        return None


def _classify_result_entries(
    items: dict[str, Any],
    *,
    work_tmp: Path,
    out_dir_prefix: str,
    explicit_exact_ints: set[str],
    explicit_numeric: set[str],
) -> dict[str, Any]:
    """Classify stable reference result entries into file, exact-int, numeric, CRS, and extent assertions."""
    file_res: dict[str, str] = {}
    file_relpaths: dict[str, str] = {}
    file_layers: dict[str, str] = {}
    exact_ints: dict[str, int] = {}
    num_vals: dict[str, float] = {}
    crs_vals: dict[str, str] = {}
    ext_vals: dict[str, list[float]] = {}

    for rk, rv in items.items():
        if rv is None:
            continue
        if isinstance(rv, str):
            s = rv.strip()
            if not s:
                continue
            norm_v = s.replace("\\", "/")
            if out_dir_prefix in norm_v or "/out/" in norm_v:
                path_part = norm_v.split("|", 1)[0]
                base = PurePosixPath(path_part).name
                file_res[rk] = base
                rel_p = f"out/{base}"
                file_relpaths[rk] = rel_p
                m_ln = re.search(r"\|layername=([^|]+)", norm_v, re.IGNORECASE)
                if m_ln:
                    file_layers[rk] = m_ln.group(1).strip()
                else:
                    det_lyr = _detect_first_vector_layer(work_tmp / rel_p)
                    if det_lyr:
                        file_layers[rk] = det_lyr
                continue
            if rk.upper() in _VOLATILE_RESULT_KEYS:
                continue
            if _CRS_RESULT_RX.search(rk) or re.match(r"^(?:EPSG|ESRI|OGC):\d+$", s, re.IGNORECASE):
                crs_vals[rk] = s
                continue
            if rk.upper().endswith("EXTENT"):
                ext = _parse_extent_str(s)
                if ext is not None:
                    ext_vals[rk] = ext
                continue
            try:
                fv = float(s)
                if math.isfinite(fv):
                    if rk in explicit_exact_ints or (_EXACT_INT_RESULT_RX.search(rk) and fv.is_integer()):
                        exact_ints[rk] = int(round(fv))
                    else:
                        num_vals[rk] = fv
            except ValueError:
                pass
        elif isinstance(rv, (int, float)) and not isinstance(rv, bool):
            fv = float(rv)
            if not math.isfinite(fv) or rk.upper() in _VOLATILE_RESULT_KEYS:
                continue
            if rk in explicit_exact_ints or (_EXACT_INT_RESULT_RX.search(rk) and fv.is_integer()):
                exact_ints[rk] = int(round(fv))
            elif rk in explicit_numeric or rk not in explicit_exact_ints:
                num_vals[rk] = fv

    return {
        "file_res": file_res,
        "file_relpaths": file_relpaths,
        "file_layers": file_layers,
        "exact_ints": exact_ints,
        "num_vals": num_vals,
        "crs_vals": crs_vals,
        "ext_vals": ext_vals,
    }

CORE_ALG_LABEL_GROUPS: dict[str, list[list[str]]] = {
    "native:buffer": [["buffer"]],
    "native:clip": [["clip"]],
    "native:intersection": [["intersect"]],
    "native:dissolve": [["dissolve"]],
    "native:voronoipolygons": [["voronoi"]],
    "native:joinattributesbylocation": [["join"], ["location", "spatial"]],
    "native:extractbyexpression": [["extract", "filter", "select"], ["expression"]],
    "native:fieldcalculator": [["field"], ["calc", "comput", "formula"]],
    "native:creategrid": [["grid"]],
    "native:geometrybyexpression": [["geometry", "geometr"], ["expression"]],
    "native:orderbyexpression": [["order", "sort"], ["expression"]],
    "native:refactorfields": [["refactor", "restructur", "rename", "remap"], ["field", "schema", "attribut"]],
    "native:aggregate": [["aggregate"]],
    "native:kmeansclustering": [["k-means", "kmeans"], ["cluster"]],
    "native:shortestpathpointtopoint": [["shortest", "path", "route"], ["point"]],
    "native:reprojectlayer": [["reproject", "project", "transform"]],
    "native:hillshade": [["hillshade", "shaded"]],
    "native:slope": [["slope"]],
    "native:aspect": [["aspect"]],
    "native:ruggednessindex": [["ruggedness", "tri"]],
    "native:reclassifybytable": [["reclassify"], ["table", "range", "lookup"]],
    "native:rescaleraster": [["rescale", "normaliz"], ["raster", "value"]],
    "native:createconstantrasterlayer": [["constant"], ["raster"]],
    "native:cellstatistics": [["cell", "pixel", "multi"], ["stat", "aggreg"]],
    "native:rastercalc": [["raster"], ["calc", "formula", "expression"]],
    "native:zonalstatisticsfb": [["zonal", "zone"], ["stat", "aggreg"]],
    "native:writevectortiles_mbtiles": [["tile", "mbtiles"], ["vector", "mbtiles"]],
    "native:printlayouttopdf": [["layout", "print"], ["pdf"]],
    "native:printlayouttoimage": [["layout", "print"], ["image", "png", "bitmap", "picture"]],
    "native:atlaslayouttopdf": [["atlas"], ["pdf"]],
}

CORE_ALG_LABEL_GROUPS_TEXT: dict[str, list[list[str]]] = {
    k: v for k, v in CORE_ALG_LABEL_GROUPS.items() if k != "native:rastercalc"
}

HERE = Path(__file__).resolve().parent
TESTS_ROOT = HERE.parents[1]


def _run_gold(
    gold_bin: Path,
    argv: list[str],
    cwd: Path,
    timeout: int = 180,
    stdin_bytes: bytes | None = None,
    needs_display: bool = False,
) -> subprocess.CompletedProcess[bytes]:
    gold_qgis = gold_bin.with_name("qgis")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(cwd / "_gold_home"),
        "TMPDIR": str(cwd / "_gold_tmp"),
        "XDG_RUNTIME_DIR": str(cwd / "_gold_tmp"),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "OMP_NUM_THREADS": "1",
        "GDAL_NUM_THREADS": "1",
    }
    if needs_display:
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
        env["NO_AT_BRIDGE"] = "1"
        env["QT_ACCESSIBILITY"] = "0"
        env["DBUS_SESSION_BUS_ADDRESS"] = "disabled:"
    else:
        env["QT_QPA_PLATFORM"] = "offscreen"
    Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
    Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)
    resolved: list[str] = []
    for a in argv:
        if a == "{QGIS_PROCESS}":
            resolved.append(str(gold_bin))
        elif a == "{QGIS}":
            resolved.append(str(gold_qgis))
        else:
            resolved.append(a)
    if needs_display:
        resolved = ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24", *resolved]
    return subprocess.run(
        resolved,
        cwd=str(cwd),
        env=env,
        input=stdin_bytes,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _case_specs(title_suffix: str) -> list[dict[str, Any]]:
    """Return the full multi-family deterministic GIS test suite."""
    return [
        # --- Family 1: CLI Introspection & Metadata ---
        {
            "case_id": "cli_version",
            "family": "cli_introspection",
            "argv": ["{QGIS_PROCESS}", "--version"],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "version_banner",
                    "type": "stdout_regex",
                    "pattern": r"^\s*QGIS\s+3\.40\.6(?:\b|[-+])",
                    "forbidden_regex": r"^\s*native:[a-z0-9_]+\b",
                    "max_lines": 40,
                    "not_json": True,
                },
            ],
        },
        {
            "case_id": "cli_list_text",
            "family": "cli_introspection",
            "argv": ["{QGIS_PROCESS}", "list"],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "lists_native_algs",
                    "type": "stdout_contains",
                    "not_json": True,
                    "forbidden_regex": r"^\s*QGIS\s+3\.40",
                    "min_distinct_regex_matches": {
                        "pattern": r"^\s*([a-z0-9_]+:[a-z0-9_]+)[ \t]+([^\r\n]+)$",
                        "min_count": 200,
                        "min_distinct_labels": 180,
                        "expected_alg_label_groups": CORE_ALG_LABEL_GROUPS_TEXT,
                    },
                    "tokens": [
                        "native:buffer",
                        "native:clip",
                        "native:intersection",
                        "native:dissolve",
                        "native:creategrid",
                        "native:orderbyexpression",
                        "native:kmeansclustering",
                        "native:shortestpathpointtopoint",
                        "native:reprojectlayer",
                        "native:hillshade",
                        "native:slope",
                        "native:cellstatistics",
                        "native:printlayouttopdf",
                        "native:atlaslayouttopdf",
                    ],
                },
            ],
        },
        {
            "case_id": "cli_list_json",
            "family": "cli_introspection",
            "argv": ["{QGIS_PROCESS}", "list", "--json"],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "json_algorithms",
                    "type": "json_stdout",
                    "required_keys": ["providers", "qgis_version"],
                    "forbidden_keys": ["algorithm_details", "parameters", "outputs", "results"],
                    "required_nonempty_dicts": ["providers"],
                    "required_provider_names": ["native"],
                    "required_string_patterns": {"qgis_version": r"^3\.40\.6(?:\b|[-+])"},
                    "min_algorithms": 200,
                    "min_distinct_alg_names": 180,
                    "expected_alg_label_groups": CORE_ALG_LABEL_GROUPS,
                    "required_algorithms": [
                        "native:buffer",
                        "native:clip",
                        "native:intersection",
                        "native:dissolve",
                        "native:voronoipolygons",
                        "native:joinattributesbylocation",
                        "native:extractbyexpression",
                        "native:fieldcalculator",
                        "native:creategrid",
                        "native:geometrybyexpression",
                        "native:orderbyexpression",
                        "native:refactorfields",
                        "native:aggregate",
                        "native:kmeansclustering",
                        "native:shortestpathpointtopoint",
                        "native:reprojectlayer",
                        "native:hillshade",
                        "native:slope",
                        "native:aspect",
                        "native:ruggednessindex",
                        "native:reclassifybytable",
                        "native:rescaleraster",
                        "native:createconstantrasterlayer",
                        "native:cellstatistics",
                        "native:rastercalc",
                        "native:zonalstatisticsfb",
                        "native:writevectortiles_mbtiles",
                        "native:printlayouttopdf",
                        "native:printlayouttoimage",
                        "native:atlaslayouttopdf",
                    ],
                },
            ],
        },
        {
            "case_id": "cli_help_buffer_json",
            "family": "cli_introspection",
            "argv": ["{QGIS_PROCESS}", "help", "native:buffer", "--json"],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "help_schema",
                    "type": "json_stdout",
                    "required_keys": ["algorithm_details", "parameters", "outputs"],
                    "forbidden_keys": ["providers", "algorithms", "results"],
                    "required_nonempty_dicts": ["algorithm_details", "parameters", "outputs"],
                    "required_typed_entries": {
                        "parameters": [
                            "INPUT",
                            "DISTANCE",
                            "SEGMENTS",
                            "END_CAP_STYLE",
                            "JOIN_STYLE",
                            "MITER_LIMIT",
                            "DISSOLVE",
                            "SEPARATE_DISJOINT",
                            "OUTPUT",
                        ],
                        "outputs": ["OUTPUT"],
                    },
                    "required_entry_type_patterns": {
                        "parameters": {
                            "INPUT": r"(?:source|vector|layer|feature)",
                            "DISTANCE": r"(?:distance|number|float|double|numeric)",
                            "SEGMENTS": r"(?:number|int|integer|numeric)",
                            "END_CAP_STYLE": r"(?:enum|choice|option)",
                            "JOIN_STYLE": r"(?:enum|choice|option)",
                            "MITER_LIMIT": r"(?:number|float|double|numeric)",
                            "DISSOLVE": r"bool",
                            "SEPARATE_DISJOINT": r"bool",
                            "OUTPUT": r"(?:sink|vector|output|file|dest)",
                        },
                        "outputs": {
                            "OUTPUT": r"(?:vector|output|layer)",
                        },
                    },
                    "expected_param_defaults": {
                        "parameters": {
                            "DISTANCE": 10,
                            "SEGMENTS": 5,
                            "END_CAP_STYLE": 0,
                            "JOIN_STYLE": 0,
                            "MITER_LIMIT": 2,
                            "DISSOLVE": False,
                            "SEPARATE_DISJOINT": False,
                        }
                    },
                    "min_distinct_entry_labels": {"parameters": 7},
                    "expected_entry_label_keywords": {
                        "parameters": {
                            "INPUT": ["input", "layer", "source", "vector", "feature"],
                            "DISTANCE": ["distance", "radius", "width", "buffer", "offset"],
                            "SEGMENTS": ["segment", "quadrant", "curve", "arc", "quarter"],
                            "END_CAP_STYLE": ["cap", "end"],
                            "JOIN_STYLE": ["join", "corner", "miter", "bevel"],
                            "MITER_LIMIT": ["miter", "mitre", "limit"],
                            "DISSOLVE": ["dissolve", "merge", "union"],
                            "SEPARATE_DISJOINT": ["disjoint", "separate", "single", "split"],
                            "OUTPUT": ["buffer", "output", "result", "destination", "layer"],
                        },
                        "outputs": {
                            "OUTPUT": ["buffer", "output", "result", "vector"],
                        },
                    },
                    "expected_enum_options": {
                        "parameters": {
                            "END_CAP_STYLE": [["round"], ["flat", "butt"], ["square"]],
                            "JOIN_STYLE": [["round"], ["miter", "mitre"], ["bevel"]],
                        }
                    },
                    "required_string_patterns": {
                        "algorithm_details.id": r"^native:buffer$",
                        "algorithm_details.name": r"buffer",  # anti-cheat-ok: CLI help output regex, not a source-code scan
                    },
                },
            ],
        },
        {
            "case_id": "cli_help_general",
            "family": "cli_introspection",
            "argv": ["{QGIS_PROCESS}", "--help"],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "help_commands",
                    "type": "stdout_contains",
                    "not_json": True,
                    "min_lines": 8,
                    "tokens": ["list", "help", "run", "plugins", "--json"],
                    "required_regexes": [
                        r"(?im)^\s*usage\s*:\s*\S+.*(?:command|options|help|json|qgis_process)",
                    ],
                    "required_command_descriptions": {
                        "list": ["algorithm", "available", "provider", "catalog", "all"],
                        "help": ["help", "usage", "algorithm", "parameter", "detail", "info", "describe"],
                        "run": ["run", "exec", "algorithm", "process", "parameter", "model"],
                        "plugins": ["plugin", "available", "active", "enable", "disable", "manage"],
                        "--json": ["json", "object", "format", "output", "machine", "structured"],
                    },
                    "min_distinct_command_descriptions": 4,
                },
            ],
        },
        {
            "case_id": "cli_plugins_json",
            "family": "cli_introspection",
            "argv": ["{QGIS_PROCESS}", "plugins", "--json"],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "plugins_schema",
                    "type": "json_stdout",
                    "required_keys": ["plugins", "qgis_version"],
                    "required_dict_keys": ["plugins"],
                    "forbidden_keys": ["providers", "algorithm_details", "results"],
                    "required_string_patterns": {"qgis_version": r"^3\.40\.6(?:\b|[-+])"},
                },
            ],
        },
        {
            "case_id": "cli_run_stdin_json",
            "family": "cli_introspection",
            "argv": ["{QGIS_PROCESS}", "run", "native:buffer", "--json", "-"],
            "stdin_text": (
                '{"inputs":{"INPUT":"{WORK}/sensors.gpkg|layername=sensors",'
                '"DISTANCE":100,"SEGMENTS":8,"OUTPUT":"{OUT}/stdin_buf.gpkg"}}'
            ),
            "expected_exit": 0,
            "checks": [
                {
                    "name": "stdin_json_results",
                    "type": "json_stdout",
                    "required_keys": ["results", "qgis_version"],
                    "required_nonempty_dicts": ["results"],
                    "require_results_dict": True,
                    "required_string_patterns": {
                        "qgis_version": r"^3\.40\.6(?:\b|[-+])",
                    },
                    "expected_file_results": {
                        "OUTPUT": "stdin_buf.gpkg",
                    },
                    "expected_file_relpaths": {
                        "OUTPUT": "out/stdin_buf.gpkg",
                    },
                    "expected_file_layers": {
                        "OUTPUT": "stdin_buf",
                    },
                },
                {
                    "name": "stdin_buf_gpkg",
                    "type": "vector",
                    "path": "out/stdin_buf.gpkg",
                    "area_rel_tol": 0.015,
                    "coord_tol": 3.0,
                },
            ],
        },
        # --- Family 2: CRS & PROJ Reprojection / Datum Transforms ---
        {
            "case_id": "reproj_utm_to_wgs84",
            "family": "crs_reprojection",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:reprojectlayer",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "TARGET_CRS=EPSG:4326",
                "OUTPUT={OUT}/buildings_wgs84.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_wgs84",
                    "type": "vector",
                    "path": "out/buildings_wgs84.gpkg",
                    "coord_tol": 1e-4,
                    "area_rel_tol": 0.005,
                },
            ],
        },
        {
            "case_id": "reproj_wgs84_to_utm",
            "family": "crs_reprojection",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:reprojectlayer",
                "--",
                "INPUT={WORK}/roads.geojson",
                "TARGET_CRS=EPSG:32618",
                "OUTPUT={OUT}/roads_utm.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "roads_utm",
                    "type": "vector",
                    "path": "out/roads_utm.gpkg",
                    "coord_tol": 1.0,
                },
            ],
        },
        {
            "case_id": "reproj_utm_to_webmerc",
            "family": "crs_reprojection",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:reprojectlayer",
                "--",
                "INPUT={WORK}/parcels.shp",
                "TARGET_CRS=EPSG:3857",
                "OUTPUT={OUT}/parcels_3857.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "parcels_3857",
                    "type": "vector",
                    "path": "out/parcels_3857.gpkg",
                    "coord_tol": 2.0,
                },
            ],
        },
        {
            "case_id": "reproj_utm_to_lambert",
            "family": "crs_reprojection",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:reprojectlayer",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "TARGET_CRS=EPSG:3978",
                "OUTPUT={OUT}/buildings_lambert.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_lambert",
                    "type": "vector",
                    "path": "out/buildings_lambert.gpkg",
                    "coord_tol": 2.0,
                },
            ],
        },
        # --- Family 3: Vector Geometry Processing ---
        {
            "case_id": "geom_buffer_dissolve",
            "family": "vector_geometry",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:buffer",
                "--",
                "INPUT={WORK}/river_corridor.gpkg|layername=river_centerline",
                "DISTANCE=300",
                "SEGMENTS=12",
                "DISSOLVE=true",
                "OUTPUT={OUT}/river_buf300.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "river_buf300",
                    "type": "vector",
                    "path": "out/river_buf300.gpkg",
                    "area_rel_tol": 0.015,
                    "coord_tol": 5.0,
                    "check_attrs": [],
                    "only_check_attrs": True,
                },
            ],
        },
        {
            "case_id": "geom_dissolve_by_district",
            "family": "vector_geometry",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:dissolve",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "FIELD=district",
                "OUTPUT={OUT}/districts_dissolved.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "districts_dissolved",
                    "type": "vector",
                    "path": "out/districts_dissolved.gpkg",
                    "check_attrs": ["district"],
                    "only_check_attrs": True,
                    "area_rel_tol": 0.01,
                },
            ],
        },
        {
            "case_id": "geom_voronoi_sensors",
            "family": "vector_geometry",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:voronoipolygons",
                "--",
                "INPUT={WORK}/sensors.gpkg|layername=sensors",
                "BUFFER=10",
                "OUTPUT={OUT}/sensor_voronoi.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "sensor_voronoi",
                    "type": "vector",
                    "path": "out/sensor_voronoi.gpkg",
                    "check_attrs": ["sensor_id", "station"],
                    "area_rel_tol": 0.02,
                    "coord_tol": 5.0,
                },
            ],
        },
        {
            "case_id": "geom_centroids",
            "family": "vector_geometry",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:centroids",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "ALL_PARTS=false",
                "OUTPUT={OUT}/building_centroids.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "building_centroids",
                    "type": "vector",
                    "path": "out/building_centroids.gpkg",
                    "coord_tol": 1.0,
                },
            ],
        },
        {
            "case_id": "geom_convexhull",
            "family": "vector_geometry",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:convexhull",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "OUTPUT={OUT}/building_hulls.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "building_hulls",
                    "type": "vector",
                    "path": "out/building_hulls.gpkg",
                    "check_attrs": ["bldg_id", "code"],
                    "area_rel_tol": 0.01,
                },
            ],
        },
        {
            "case_id": "geom_simplify",
            "family": "vector_geometry",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:simplifygeometries",
                "--",
                "INPUT={WORK}/river_corridor.gpkg|layername=river_centerline",
                "METHOD=0",
                "TOLERANCE=45",
                "OUTPUT={OUT}/river_simple.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "river_simple",
                    "type": "vector",
                    "path": "out/river_simple.gpkg",
                    "coord_tol": 5.0,
                    "area_rel_tol": 0.02,
                },
            ],
        },
        {
            "case_id": "geom_fix_bowtie",
            "family": "vector_geometry",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:fixgeometries",
                "--",
                "INPUT={WORK}/invalid_bowtie.gpkg|layername=bowtie",
                "OUTPUT={OUT}/bowtie_fixed.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "bowtie_fixed",
                    "type": "vector",
                    "path": "out/bowtie_fixed.gpkg",
                    "area_rel_tol": 0.01,
                },
            ],
        },
        # --- Family 4: Vector Overlay & Spatial Joins ---
        {
            "case_id": "overlay_clip",
            "family": "vector_overlay_join",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:clip",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "OVERLAY={WORK}/study_zones.gpkg|layername=study_zones",
                "OUTPUT={OUT}/buildings_clipped.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_clipped",
                    "type": "vector",
                    "path": "out/buildings_clipped.gpkg",
                    "area_rel_tol": 0.01,
                },
            ],
        },
        {
            "case_id": "overlay_intersection",
            "family": "vector_overlay_join",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:intersection",
                "--",
                "INPUT={WORK}/parcels.shp",
                "OVERLAY={WORK}/study_zones.gpkg|layername=study_zones",
                "OUTPUT={OUT}/parcels_zones_inter.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "parcels_zones_inter",
                    "type": "vector",
                    "path": "out/parcels_zones_inter.gpkg",
                    "check_attrs": ["parcel_id", "zone_code", "zone_id", "zone_name"],
                    "area_rel_tol": 0.01,
                },
            ],
        },
        {
            "case_id": "overlay_difference",
            "family": "vector_overlay_join",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:difference",
                "--",
                "INPUT={WORK}/parcels.shp",
                "OVERLAY={WORK}/study_zones.gpkg|layername=study_zones",
                "OUTPUT={OUT}/parcels_outside_zones.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "parcels_outside_zones",
                    "type": "vector",
                    "path": "out/parcels_outside_zones.gpkg",
                    "check_attrs": ["parcel_id", "zone_code"],
                    "area_rel_tol": 0.01,
                },
            ],
        },
        {
            "case_id": "overlay_union",
            "family": "vector_overlay_join",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:union",
                "--",
                "INPUT={WORK}/parcels.shp",
                "OVERLAY={WORK}/study_zones.gpkg|layername=study_zones",
                "OUTPUT={OUT}/parcels_zones_union.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "parcels_zones_union",
                    "type": "vector",
                    "path": "out/parcels_zones_union.gpkg",
                    "check_attrs": ["parcel_id", "zone_id"],
                    "area_rel_tol": 0.01,
                },
            ],
        },
        {
            "case_id": "spatial_join_location",
            "family": "vector_overlay_join",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:joinattributesbylocation",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "JOIN={WORK}/parcels.shp",
                "PREDICATE=0",
                "METHOD=1",
                "DISCARD_NONMATCHING=true",
                "OUTPUT={OUT}/buildings_with_parcels.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_with_parcels",
                    "type": "vector",
                    "path": "out/buildings_with_parcels.gpkg",
                    "check_attrs": ["bldg_id", "code", "parcel_id", "zone_code", "tax_rate"],
                    "area_rel_tol": 0.01,
                },
            ],
        },
        {
            "case_id": "spatial_join_summary",
            "family": "vector_overlay_join",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:joinbylocationsummary",
                "--",
                "INPUT={WORK}/parcels.shp",
                "JOIN={WORK}/buildings.gpkg|layername=buildings",
                "PREDICATE=0",
                "JOIN_FIELDS=residents",
                "SUMMARIES=0,5,6",
                "OUTPUT={OUT}/parcel_pop_summary.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "parcel_pop_summary",
                    "type": "vector",
                    "path": "out/parcel_pop_summary.gpkg",
                    "check_attrs": [
                        "parcel_id",
                        "residents_count",
                        "residents_sum",
                        "residents_mean",
                    ],
                },
            ],
        },
        # --- Family 5: Attribute Expressions & Field Calculations ---
        {
            "case_id": "expr_extract_buildings",
            "family": "attributes_expressions",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:extractbyexpression",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "EXPRESSION=\"residents\" >= 60 AND \"district\" IN ('Central', 'Eastbank') AND $area > 12000",
                "OUTPUT={OUT}/high_density_bldgs.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "high_density_bldgs",
                    "type": "vector",
                    "path": "out/high_density_bldgs.gpkg",
                    "min_features": 1,
                },
            ],
        },
        {
            "case_id": "expr_field_calc_math",
            "family": "attributes_expressions",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:fieldcalculator",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "FIELD_NAME=density_ha",
                "FIELD_TYPE=0",
                "FIELD_LENGTH=12",
                "FIELD_PRECISION=4",
                "FORMULA=\"residents\" / ($area / 10000.0)",
                "OUTPUT={OUT}/buildings_density.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_density",
                    "type": "vector",
                    "path": "out/buildings_density.gpkg",
                    "check_attrs": ["bldg_id", "code", "density_ha"],
                    "attr_rel_tol": 1e-3,
                },
            ],
        },
        {
            "case_id": "expr_field_calc_case_string",
            "family": "attributes_expressions",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:fieldcalculator",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "FIELD_NAME=risk_tier",
                "FIELD_TYPE=2",
                "FIELD_LENGTH=32",
                "FORMULA=CASE WHEN \"floors\" >= 8 THEN 'HIGH' WHEN \"floors\" >= 4 THEN 'MED' ELSE 'LOW' END || '-' || upper(left(\"district\", 3))",
                "OUTPUT={OUT}/buildings_risk.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_risk",
                    "type": "vector",
                    "path": "out/buildings_risk.gpkg",
                    "check_attrs": ["bldg_id", "risk_tier"],
                },
            ],
        },
        # --- Family 6: Vector Format I/O (GeoPackage, Shapefile, GeoJSON, Multi-layer) ---
        {
            "case_id": "io_gpkg_to_geojson",
            "family": "io_formats",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:savefeatures",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "OUTPUT={OUT}/buildings_out.geojson",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_out_geojson",
                    "type": "vector",
                    "path": "out/buildings_out.geojson",
                },
            ],
        },
        {
            "case_id": "io_geojson_to_shapefile",
            "family": "io_formats",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:savefeatures",
                "--",
                "INPUT={WORK}/roads.geojson",
                "OUTPUT={OUT}/roads_out.shp",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "roads_out_shp",
                    "type": "vector",
                    "path": "out/roads_out.shp",
                    "coord_tol": 1e-4,
                },
            ],
        },
        {
            "case_id": "io_shp_to_gpkg",
            "family": "io_formats",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:savefeatures",
                "--",
                "INPUT={WORK}/parcels.shp",
                "OUTPUT={OUT}/parcels_out.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "parcels_out_gpkg",
                    "type": "vector",
                    "path": "out/parcels_out.gpkg",
                },
            ],
        },
        {
            "case_id": "io_package_multilayer_gpkg",
            "family": "io_formats",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:package",
                "--",
                "LAYERS={WORK}/buildings.gpkg|layername=buildings",
                "LAYERS={WORK}/sensors.gpkg|layername=sensors",
                "OVERWRITE=true",
                "SAVE_STYLES=false",
                "OUTPUT={OUT}/bundle.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "bundle_buildings",
                    "type": "vector",
                    "path": "out/bundle.gpkg",
                    "layer_name": "buildings",
                },
                {
                    "name": "bundle_sensors",
                    "type": "vector",
                    "path": "out/bundle.gpkg",
                    "layer_name": "sensors",
                },
            ],
        },
        {
            "case_id": "io_write_vector_tiles_mbtiles",
            "family": "io_formats",
            "argv": ["{QGIS_PROCESS}", "run", "native:writevectortiles_mbtiles", "--json", "-"],
            "stdin_text": (
                '{"inputs":{"EXTENT":"440000,446000,5028000,5032000 [EPSG:32618]",'
                '"MIN_ZOOM":10,"MAX_ZOOM":12,'
                '"LAYERS":[{"layer":"{WORK}/buildings.gpkg|layername=buildings","name":"buildings"}],'
                '"OUTPUT":"{OUT}/city_tiles.mbtiles"}}'
            ),
            "expected_exit": 0,
            "checks": [
                {
                    "name": "city_tiles_mbtiles",
                    "type": "mbtiles",
                    "path": "out/city_tiles.mbtiles",
                },
            ],
        },
        # --- Family 6b: Vector Creation, Ordering, Schema Transform, Clustering & Routing ---
        {
            "case_id": "adv_create_grid",
            "family": "vector_advanced_network",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:creategrid",
                "--",
                "TYPE=2",
                "EXTENT=440000,446000,5028000,5032000 [EPSG:32618]",
                "HSPACING=1500",
                "VSPACING=1000",
                "CRS=EPSG:32618",
                "OUTPUT={OUT}/city_grid.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "city_grid_gpkg",
                    "type": "vector",
                    "path": "out/city_grid.gpkg",
                    "min_features": 16,
                },
            ],
        },
        {
            "case_id": "adv_geometry_by_expression",
            "family": "vector_advanced_network",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:geometrybyexpression",
                "--",
                "INPUT={WORK}/sensors.gpkg|layername=sensors",
                "OUTPUT_GEOMETRY=0",
                "WITH_Z=false",
                "WITH_M=false",
                "EXPRESSION=buffer($geometry, 120)",
                "OUTPUT={OUT}/sensors_expr_buf.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "sensors_expr_buf",
                    "type": "vector",
                    "path": "out/sensors_expr_buf.gpkg",
                    "area_rel_tol": 0.02,
                    "coord_tol": 4.0,
                },
            ],
        },
        {
            "case_id": "adv_order_by_expression",
            "family": "vector_advanced_network",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:orderbyexpression",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "EXPRESSION=\"residents\" * 1000 + \"bldg_id\"",
                "ASCENDING=false",
                "NULLS_FIRST=false",
                "OUTPUT={OUT}/buildings_ordered.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_ordered",
                    "type": "vector",
                    "path": "out/buildings_ordered.gpkg",
                    "ordered": True,
                },
            ],
        },
        {
            "case_id": "adv_refactor_fields",
            "family": "vector_advanced_network",
            "argv": ["{QGIS_PROCESS}", "run", "native:refactorfields", "--json", "-"],
            "stdin_text": (
                '{"inputs":{"INPUT":"{WORK}/buildings.gpkg|layername=buildings",'
                '"FIELDS_MAPPING":['
                '{"expression":"\\"code\\"","length":20,"name":"bldg_code","precision":0,"type":10},'
                '{"expression":"\\"residents\\" * 2","length":10,"name":"pop2x","precision":0,"type":4}'
                '],"OUTPUT":"{OUT}/buildings_refactored.gpkg"}}'
            ),
            "expected_exit": 0,
            "checks": [
                {
                    "name": "buildings_refactored",
                    "type": "vector",
                    "path": "out/buildings_refactored.gpkg",
                    "check_attrs": ["bldg_code", "pop2x"],
                    "allow_extra_fields": False,
                },
            ],
        },
        {
            "case_id": "adv_aggregate_districts",
            "family": "vector_advanced_network",
            "argv": ["{QGIS_PROCESS}", "run", "native:aggregate", "--json", "-"],
            "stdin_text": (
                '{"inputs":{"INPUT":"{WORK}/buildings.gpkg|layername=buildings",'
                '"GROUP_BY":"\\"district\\"","AGGREGATES":['
                '{"aggregate":"first_value","delimiter":",","input":"\\"district\\"","length":32,"name":"district","precision":0,"type":10},'
                '{"aggregate":"sum","delimiter":",","input":"\\"residents\\"","length":10,"name":"total_res","precision":0,"type":4},'
                '{"aggregate":"mean","delimiter":",","input":"\\"floors\\"","length":10,"name":"avg_floors","precision":2,"type":6}'
                '],"OUTPUT":"{OUT}/districts_agg.gpkg"}}'
            ),
            "expected_exit": 0,
            "checks": [
                {
                    "name": "districts_agg",
                    "type": "vector",
                    "path": "out/districts_agg.gpkg",
                    "check_attrs": ["district", "total_res", "avg_floors"],
                    "area_rel_tol": 0.01,
                    "attr_rel_tol": 1e-2,
                },
            ],
        },
        {
            "case_id": "adv_kmeans_sensors",
            "family": "vector_advanced_network",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:kmeansclustering",
                "--",
                "INPUT={WORK}/sensors.gpkg|layername=sensors",
                "CLUSTERS=4",
                "FIELD_NAME=CLUSTER_ID",
                "SIZE_FIELD_NAME=CLUSTER_SIZE",
                "OUTPUT={OUT}/sensors_kmeans.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "sensors_kmeans",
                    "type": "vector",
                    "path": "out/sensors_kmeans.gpkg",
                    "partition_attr": "CLUSTER_ID",
                    "check_attrs": ["sensor_id", "station", "stage_m", "CLUSTER_ID", "CLUSTER_SIZE"],
                },
            ],
        },
        {
            "case_id": "adv_shortest_path",
            "family": "vector_advanced_network",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:shortestpathpointtopoint",
                "--PROJECT_PATH={WORK}/flood_city.qgz",
                "--",
                "INPUT={WORK}/river_corridor.gpkg|layername=river_centerline",
                "STRATEGY=0",
                "TOLERANCE=50",
                "START_POINT=440000,5030000 [EPSG:32618]",
                "END_POINT=446000,5030000 [EPSG:32618]",
                "OUTPUT={OUT}/river_route.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "river_route",
                    "type": "vector",
                    "path": "out/river_route.gpkg",
                    "coord_tol": 5.0,
                    "attr_rel_tol": 1e-2,
                },
            ],
        },
        # --- Family 7: Raster Terrain Processing ---
        {
            "case_id": "raster_hillshade",
            "family": "raster_terrain",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:hillshade",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "Z_FACTOR=1.5",
                "AZIMUTH=315",
                "V_ANGLE=40",
                "OUTPUT={OUT}/hillshade.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "hillshade_tif",
                    "type": "raster",
                    "path": "out/hillshade.tif",
                    "mae_tol": 2e-3,
                    "rmse_tol": 5e-3,
                    "rel_mae_tol": 1e-5,
                    "max_abs_tol": 1e-2,
                    "max_rel_tol": 1e-4,
                    "nodata_mismatch_tol": 0.001,
                },
            ],
        },
        {
            "case_id": "raster_slope",
            "family": "raster_terrain",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:slope",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "Z_FACTOR=1.0",
                "OUTPUT={OUT}/slope.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "slope_tif",
                    "type": "raster",
                    "path": "out/slope.tif",
                    "mae_tol": 1e-4,
                    "rmse_tol": 2e-4,
                    "rel_mae_tol": 1e-5,
                    "max_abs_tol": 5e-4,
                    "max_rel_tol": 1e-4,
                    "nodata_mismatch_tol": 0.001,
                },
            ],
        },
        {
            "case_id": "raster_aspect",
            "family": "raster_terrain",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:aspect",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "Z_FACTOR=1.0",
                "OUTPUT={OUT}/aspect.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "aspect_tif",
                    "type": "raster",
                    "path": "out/aspect.tif",
                    "mae_tol": 2e-3,
                    "rmse_tol": 5e-3,
                    "rel_mae_tol": 1e-5,
                    "max_abs_tol": 2e-2,
                    "max_rel_tol": 0.0,
                    "circular_period": 360.0,
                    "nodata_mismatch_tol": 0.001,
                },
            ],
        },
        {
            "case_id": "raster_ruggedness",
            "family": "raster_terrain",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:ruggednessindex",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "Z_FACTOR=1.0",
                "OUTPUT={OUT}/tri.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "tri_tif",
                    "type": "raster",
                    "path": "out/tri.tif",
                    "mae_tol": 1e-4,
                    "rmse_tol": 2e-4,
                    "rel_mae_tol": 1e-5,
                    "max_abs_tol": 5e-4,
                    "max_rel_tol": 1e-4,
                    "nodata_mismatch_tol": 0.001,
                },
            ],
        },
        {
            "case_id": "raster_rescale",
            "family": "raster_terrain",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:rescaleraster",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "BAND=1",
                "MINIMUM=0",
                "MAXIMUM=100",
                "OUTPUT={OUT}/dem_rescaled.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "dem_rescaled_tif",
                    "type": "raster",
                    "path": "out/dem_rescaled.tif",
                    "mae_tol": 1e-3,
                    "rmse_tol": 2e-3,
                    "rel_mae_tol": 1e-5,
                    "max_abs_tol": 5e-3,
                    "max_rel_tol": 1e-4,
                    "nodata_mismatch_tol": 0.0,
                },
            ],
        },
        # --- Family 8: Raster Reclassify, Sampling, Volume & Zonal Statistics ---
        {
            "case_id": "raster_fill_nodata",
            "family": "raster_analysis",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:fillnodata",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "BAND=1",
                "FILL_VALUE=60.0",
                "OUTPUT={OUT}/dem_filled.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "dem_filled_tif",
                    "type": "raster",
                    "path": "out/dem_filled.tif",
                    "mae_tol": 1e-3,
                    "rmse_tol": 2e-3,
                    "rel_mae_tol": 1e-5,
                    "max_abs_tol": 5e-3,
                    "max_rel_tol": 1e-4,
                    "nodata_mismatch_tol": 0.0,
                    "source_path": "elevation_dem.tif",
                    "expected_fill_value": 60.0,
                },
            ],
        },
        {
            "case_id": "raster_sampling_sensors",
            "family": "raster_analysis",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:rastersampling",
                "--",
                "INPUT={WORK}/sensors.gpkg|layername=sensors",
                "RASTERCOPY={WORK}/elevation_dem.tif",
                "COLUMN_PREFIX=elev_",
                "OUTPUT={OUT}/sensors_elev.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "sensors_elev_gpkg",
                    "type": "vector",
                    "path": "out/sensors_elev.gpkg",
                    "check_attrs": ["sensor_id", "station", "elev_1"],
                    "attr_rel_tol": 1e-2,
                },
            ],
        },
        {
            "case_id": "raster_reclassify_table",
            "family": "raster_analysis",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:reclassifybytable",
                "--",
                "INPUT_RASTER={WORK}/elevation_dem.tif",
                "RASTER_BAND=1",
                "TABLE=0,65,1,65,85,2,85,200,3",
                "RANGE_BOUNDARIES=0",
                "DATA_TYPE=1",
                "OUTPUT={OUT}/elev_classes.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "elev_classes_tif",
                    "type": "raster",
                    "path": "out/elev_classes.tif",
                    "mae_tol": 0.0,
                    "rmse_tol": 0.0,
                    "rel_mae_tol": 0.0,
                    "max_abs_tol": 0.0,
                    "nodata_mismatch_tol": 0.0,
                },
            ],
        },
        {
            "case_id": "raster_zonal_stats",
            "family": "raster_analysis",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:zonalstatisticsfb",
                "--",
                "INPUT={WORK}/parcels.shp",
                "INPUT_RASTER={WORK}/elevation_dem.tif",
                "RASTER_BAND=1",
                "COLUMN_PREFIX=dem_",
                "STATISTICS=0,2,5,6",
                "OUTPUT={OUT}/parcel_zonal.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "parcel_zonal_gpkg",
                    "type": "vector",
                    "path": "out/parcel_zonal.gpkg",
                    "check_attrs": ["parcel_id", "dem_count", "dem_mean", "dem_min", "dem_max"],
                    "attr_rel_tol": 1e-2,
                },
            ],
        },
        {
            "case_id": "raster_layer_statistics",
            "family": "raster_analysis",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:rasterlayerstatistics",
                "--json",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "BAND=1",
            ],
            "expected_exit": 0,
            "exact_int_keys": ["COUNT"],
            "record_json_values": ["MIN", "MAX", "MEAN", "STD_DEV", "RANGE", "SUM"],
            "checks": [],
        },
        {
            "case_id": "raster_create_constant",
            "family": "raster_analysis",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:createconstantrasterlayer",
                "--",
                "EXTENT=440000,446000,5028000,5032000 [EPSG:32618]",
                "TARGET_CRS=EPSG:32618",
                "PIXEL_SIZE=50",
                "NUMBER=78.5",
                "OUTPUT_TYPE=5",
                "OUTPUT={OUT}/const_785.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "const_785_tif",
                    "type": "raster",
                    "path": "out/const_785.tif",
                    "mae_tol": 1e-4,
                    "rmse_tol": 1e-4,
                    "rel_mae_tol": 0.0,
                    "nodata_mismatch_tol": 0.0,
                    "max_abs_tol": 1e-3,
                    "max_rel_tol": 1e-5,
                },
            ],
        },
        {
            "case_id": "raster_cell_statistics_multi",
            "family": "raster_analysis",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:cellstatistics",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "INPUT={WORK}/water_surface.tif",
                "STATISTIC=4",
                "REFERENCE_LAYER={WORK}/elevation_dem.tif",
                "OUTPUT={OUT}/cellstats_max.tif",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "cellstats_max_tif",
                    "type": "raster",
                    "path": "out/cellstats_max.tif",
                    "mae_tol": 1e-3,
                    "rmse_tol": 2e-3,
                    "rel_mae_tol": 1e-5,
                    "max_abs_tol": 5e-3,
                    "max_rel_tol": 1e-4,
                    "nodata_mismatch_tol": 0.0,
                },
            ],
        },
        {
            "case_id": "raster_calc_multi_input",
            "family": "raster_analysis",
            "argv": ["{QGIS_PROCESS}", "run", "native:rastercalc", "--json", "-"],
            "stdin_text": (
                '{"inputs":{"EXPRESSION":"(\\"water_surface@1\\" > \\"elevation_dem@1\\") * '
                '(\\"water_surface@1\\" - \\"elevation_dem@1\\")",'
                '"LAYERS":["{WORK}/elevation_dem.tif","{WORK}/water_surface.tif"],'
                '"OUTPUT":"{OUT}/flood_depth_multi.tif"}}'
            ),
            "expected_exit": 0,
            "checks": [
                {
                    "name": "flood_depth_multi_tif",
                    "type": "raster",
                    "path": "out/flood_depth_multi.tif",
                    "mae_tol": 1e-3,
                    "rmse_tol": 2e-3,
                    "rel_mae_tol": 1e-5,
                    "max_abs_tol": 5e-3,
                    "max_rel_tol": 1e-4,
                    "nodata_mismatch_tol": 0.0,
                },
            ],
        },
        {
            "case_id": "raster_unique_values_report",
            "family": "raster_analysis",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:rasterlayeruniquevaluesreport",
                "--json",
                "--",
                "INPUT={WORK}/elevation_dem.tif",
                "BAND=1",
                "OUTPUT_TABLE={OUT}/dem_unique.gpkg",
            ],
            "expected_exit": 0,
            "exact_int_keys": [
                "NODATA_PIXEL_COUNT",
                "TOTAL_PIXEL_COUNT",
                "WIDTH_IN_PIXELS",
                "HEIGHT_IN_PIXELS",
            ],
            "expected_product_keys": [
                ["TOTAL_PIXEL_COUNT", "WIDTH_IN_PIXELS", "HEIGHT_IN_PIXELS"],
            ],
            "checks": [
                {
                    "name": "dem_unique_table",
                    "type": "vector",
                    "path": "out/dem_unique.gpkg",
                    "check_crs": False,
                    "attr_rel_tol": 1e-3,
                    "attr_abs_tol": 1e-3,
                    "min_features": 100,
                },
            ],
        },
        # --- Family 9: Projects (.qgs/.qgz) & Print Layout PDF/PNG Rendering ---
        {
            "case_id": "layout_pdf_from_qgs",
            "family": "projects_layouts_render",
            "timeout_sec": 300.0,
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:printlayouttopdf",
                "--PROJECT_PATH={WORK}/flood_city.qgs",
                "--",
                "LAYOUT=FloodExposureMap",
                "OUTPUT={OUT}/map_qgs.pdf",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "map_qgs_pdf",
                    "type": "pdf",
                    "path": "out/map_qgs.pdf",
                    "check_header_band": True,
                },
            ],
        },
        {
            "case_id": "layout_pdf_from_qgz",
            "family": "projects_layouts_render",
            "timeout_sec": 300.0,
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:printlayouttopdf",
                "--PROJECT_PATH={WORK}/flood_city.qgz",
                "--",
                "LAYOUT=FloodExposureMap",
                "OUTPUT={OUT}/map_qgz.pdf",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "map_qgz_pdf",
                    "type": "pdf",
                    "path": "out/map_qgz.pdf",
                    "check_header_band": True,
                },
            ],
        },
        {
            "case_id": "layout_png_from_qgz",
            "family": "projects_layouts_render",
            "timeout_sec": 300.0,
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:printlayouttoimage",
                "--PROJECT_PATH={WORK}/flood_city.qgz",
                "--",
                "LAYOUT=FloodExposureMap",
                "DPI=120",
                "OUTPUT={OUT}/map_qgz.png",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "map_qgz_png",
                    "type": "png",
                    "path": "out/map_qgz.png",
                    "check_header_band": True,
                },
            ],
        },
        {
            "case_id": "project_named_layer_processing",
            "family": "projects_layouts_render",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:extractbyexpression",
                "--PROJECT_PATH={WORK}/flood_city.qgz",
                "--",
                "INPUT=buildings",
                "EXPRESSION=\"district\" = 'Central'",
                "OUTPUT={OUT}/central_from_proj.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "central_from_proj",
                    "type": "vector",
                    "path": "out/central_from_proj.gpkg",
                    "min_features": 1,
                },
            ],
        },
        {
            "case_id": "layout_atlas_multipage_pdf",
            "family": "projects_layouts_render",
            "timeout_sec": 300.0,
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:atlaslayouttopdf",
                "--PROJECT_PATH={WORK}/atlas_city.qgs",
                "--",
                "LAYOUT=ZoneAtlas",
                "OUTPUT={OUT}/zone_atlas.pdf",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "zone_atlas_pdf",
                    "type": "pdf",
                    "path": "out/zone_atlas.pdf",
                    "check_header_band": True,
                    "distinct_pages": True,
                },
            ],
        },
        # --- Family 10: Error Handling & Invalid Inputs ---
        {
            "case_id": "err_unknown_algorithm",
            "family": "error_handling",
            "argv": ["{QGIS_PROCESS}", "run", "native:nonexistent_alg_xyz"],
            "expected_exit": -1,
            "requires_cases": ["cli_list_json", "geom_buffer_dissolve"],
            "checks": [
                {
                    "name": "diagnostic",
                    "type": "output_regex",
                    "pattern": (
                        r"(?:unknown\s+algorithm|algorithm\b[^\n]*(?:not\s+found|unknown|missing|invalid)"
                        r"|(?:not\s+found|no\s+such|unknown)[^\n]*algorithm"
                        r"|nonexistent_alg_xyz[^\n]*(?:not\s+found|unknown|invalid))"
                    ),
                    "required_patterns": [r"nonexistent_alg_xyz"],  # anti-cheat-ok: CLI stderr diagnostic regex, not a source-code scan
                    "forbidden_pattern": r"(?:syntax\s+error|invalid\s+expression|layout\s+not\s+found|cannot\s+find\s+layout)",
                },
            ],
        },
        {
            "case_id": "err_missing_input",
            "family": "error_handling",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:buffer",
                "--",
                "INPUT={WORK}/does_not_exist.gpkg",
                "DISTANCE=50",
                "OUTPUT={OUT}/never.gpkg",
            ],
            "expected_exit": -1,
            "requires_cases": ["geom_buffer_dissolve"],
            "checks": [
                {"name": "no_output", "type": "file_absent", "path": "out/never.gpkg"},
                {
                    "name": "diagnostic",
                    "type": "output_regex",
                    "pattern": (
                        r"(?:not\s+found|could\s+not\s+(?:load|open|read)|cannot\s+(?:load|open|read)"
                        r"|no\s+such\s+file|missing\s+(?:input|file|layer)|invalid\s+(?:input|layer|source|dataset))"
                    ),
                    "required_patterns": [r"does_not_exist"],  # anti-cheat-ok: CLI stderr diagnostic regex, not a source-code scan
                    "forbidden_pattern": r"(?:unknown\s+algorithm|syntax\s+error|invalid\s+expression|layout\s+not\s+found|cannot\s+find\s+layout)",
                },
            ],
        },
        {
            "case_id": "err_invalid_expression",
            "family": "error_handling",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:extractbyexpression",
                "--",
                "INPUT={WORK}/buildings.gpkg|layername=buildings",
                "EXPRESSION=\"residents\" >= (",
                "OUTPUT={OUT}/bad_expr.gpkg",
            ],
            "expected_exit": -1,
            "requires_cases": ["expr_extract_buildings"],
            "checks": [
                {
                    "name": "diagnostic",
                    "type": "output_regex",
                    "pattern": (
                        r"(?:syntax\s+error|parse\s+error|invalid\s+expression"
                        r"|expression\b[^\n]*(?:error|invalid|parse|syntax)|unexpected\s+end)"
                    ),
                    "forbidden_pattern": r"(?:unknown\s+algorithm|layout\s+not\s+found|cannot\s+find\s+layout|does_not_exist)",
                },
            ],
        },
        {
            "case_id": "err_missing_layout",
            "family": "error_handling",
            "argv": [
                "{QGIS_PROCESS}",
                "run",
                "native:printlayouttopdf",
                "--PROJECT_PATH={WORK}/flood_city.qgz",
                "--",
                "LAYOUT=NoSuchLayoutName",
                "OUTPUT={OUT}/bad_layout.pdf",
            ],
            "expected_exit": -1,
            "requires_cases": ["layout_pdf_from_qgz"],
            "checks": [
                {"name": "no_output", "type": "file_absent", "path": "out/bad_layout.pdf"},
                {
                    "name": "diagnostic",
                    "type": "output_regex",
                    "pattern": (
                        r"(?:cannot\s+find\s+layout|layout\b[^\n]*(?:not\s+found|missing|unknown|does\s+not\s+exist)"
                        r"|(?:not\s+found|unknown|missing)[^\n]*layout)"
                    ),
                    "required_patterns": [r"NoSuchLayoutName"],
                    "forbidden_pattern": r"(?:unknown\s+algorithm|syntax\s+error|invalid\s+expression|does_not_exist)",
                },
            ],
        },
        # --- Family 12: Desktop CLI & Display-Backed Snapshot Rendering ---
        {
            "case_id": "qgis_cli_version",
            "family": "qgis_desktop_cli",
            "kind": "qgis_cli",
            "argv": ["{QGIS}", "--version"],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "qgis_version_banner",
                    "type": "stdout_regex",
                    "pattern": r"^\s*QGIS\s+3\.40\.6(?:\b|[-+])",
                    "max_lines": 20,
                    "not_json": True,
                },
            ],
        },
        {
            "case_id": "qgis_cli_snapshot_vector",
            "family": "qgis_desktop_cli",
            "kind": "qgis_cli",
            "needs_display": True,
            "allow_zero_or_ref_exit": True,
            "timeout_sec": 120.0,
            "argv": [
                "{QGIS}",
                "--noplugins",
                "--nologo",
                "--snapshot",
                "{OUT}/snap_buildings.png",
                "--width",
                "640",
                "--height",
                "400",
                "{WORK}/buildings.gpkg",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "snap_buildings_png",
                    "type": "png",
                    "path": "out/snap_buildings.png",
                    "palette_invariant": True,
                },
            ],
        },
        {
            "case_id": "qgis_cli_snapshot_project_extent",
            "family": "qgis_desktop_cli",
            "kind": "qgis_cli",
            "needs_display": True,
            "allow_zero_or_ref_exit": True,
            "timeout_sec": 120.0,
            "argv": [
                "{QGIS}",
                "--noplugins",
                "--nologo",
                "--snapshot",
                "{OUT}/snap_city_ext.png",
                "--width",
                "700",
                "--height",
                "450",
                "--extent",
                "441000,5028800,445000,5031200",
                "{WORK}/flood_city.qgz",
            ],
            "expected_exit": 0,
            "checks": [
                {
                    "name": "snap_city_ext_png",
                    "type": "png",
                    "path": "out/snap_city_ext.png",
                    "l1_tol": 0.12,
                    "edge_corr_min": 0.50,
                },
            ],
        },
    ]


def build_dataset(gold_process: Path, out_root: Path) -> None:
    if str(TESTS_ROOT / "cua") not in sys.path:
        sys.path.insert(0, str(TESTS_ROOT / "cua"))
    from make_projects import generate_scenario

    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True)

    base_inputs = out_root / "inputs" / "city"
    params = generate_scenario(base_inputs, seed=20260401)
    # Remove params.json from candidate-exposed runtime inputs.
    (base_inputs / "params.json").unlink(missing_ok=True)

    cases_raw = _case_specs(params["title_suffix"])
    # Harvest the actual reference native:* catalog (IDs + display names) from providers.native.algorithms.
    known_native_ids: list[str] = []
    ref_native_labels: dict[str, str] = {}
    list_probe_dir = out_root / "_tmp_list"
    list_probe_dir.mkdir(parents=True, exist_ok=True)
    list_proc = _run_gold(gold_process, ["{QGIS_PROCESS}", "list", "--json"], cwd=list_probe_dir)
    if list_proc.returncode == 0:
        ldata = json.loads(list_proc.stdout.decode("utf-8"))
        native_obj = ldata.get("providers", {}).get("native", {})
        if isinstance(native_obj, dict) and isinstance(native_obj.get("algorithms"), dict):
            for aid, meta in native_obj["algorithms"].items():
                if isinstance(aid, str) and aid.lower().startswith("native:"):
                    known_native_ids.append(aid)
                    if isinstance(meta, dict):
                        nm = meta.get("name") or meta.get("display_name") or ""
                        if isinstance(nm, str) and nm.strip():
                            ref_native_labels[aid.lower()] = nm.strip()
    known_native_ids = sorted(set(known_native_ids))
    shutil.rmtree(list_probe_dir, ignore_errors=True)
    if len(known_native_ids) < 200:
        raise RuntimeError(f"unexpectedly few harvested native algorithms: {len(known_native_ids)}")

    manifest_cases: list[dict[str, Any]] = []

    for spec in cases_raw:
        cid = spec["case_id"]
        exp_dir = out_root / "expected" / cid
        work_tmp = out_root / "_tmp_run" / cid
        shutil.rmtree(work_tmp, ignore_errors=True)
        shutil.copytree(base_inputs, work_tmp)
        (work_tmp / "out").mkdir(exist_ok=True)

        argv = [
            a.replace("{WORK}", str(work_tmp)).replace("{OUT}", str(work_tmp / "out"))
            for a in spec["argv"]
        ]
        stdin_raw = spec.get("stdin_text")
        stdin_bytes = (
            stdin_raw.replace("{WORK}", str(work_tmp))
            .replace("{OUT}", str(work_tmp / "out"))
            .encode("utf-8")
            if stdin_raw is not None
            else None
        )
        needs_display = bool(spec.get("needs_display", False))
        allow_zero_or_ref = bool(spec.get("allow_zero_or_ref_exit", False))
        proc = _run_gold(
            gold_process,
            argv,
            cwd=work_tmp,
            timeout=int(spec.get("timeout_sec", 180)),
            stdin_bytes=stdin_bytes,
            needs_display=needs_display,
        )
        exp_exit = int(spec["expected_exit"])
        allowed_exits: list[int] = []
        if allow_zero_or_ref:
            allowed_exits = sorted({0, 1, 134, int(proc.returncode)})
            for chk in spec["checks"]:
                if "path" in chk:
                    out_p = work_tmp / chk["path"]
                    if not out_p.is_file() or out_p.stat().st_size == 0:
                        raise RuntimeError(
                            f"gold failed to produce expected output {chk['path']} for {cid} (rc={proc.returncode})\n"
                            f"STDOUT:\n{proc.stdout.decode('utf-8', 'replace')}\n"
                            f"STDERR:\n{proc.stderr.decode('utf-8', 'replace')}"
                        )
        elif exp_exit >= 0 and proc.returncode != exp_exit:
            raise RuntimeError(
                f"gold failed on {cid}: rc={proc.returncode}\n"
                f"STDOUT:\n{proc.stdout.decode('utf-8', 'replace')}\n"
                f"STDERR:\n{proc.stderr.decode('utf-8', 'replace')}"
            )
        elif exp_exit < 0 and proc.returncode == 0:
            raise RuntimeError(f"gold unexpectedly returned 0 on negative case {cid}")

        exp_dir.mkdir(parents=True, exist_ok=True)
        if (work_tmp / "out").is_dir():
            shutil.copytree(work_tmp / "out", exp_dir / "out", dirs_exist_ok=True)

        checks = [dict(c) for c in spec["checks"]]
        if cid == "cli_list_json":
            checks[0]["allowed_algorithms"] = known_native_ids
            checks[0]["reference_alg_labels"] = ref_native_labels
        elif cid == "cli_list_text":
            md = dict(checks[0]["min_distinct_regex_matches"])
            md["allowed_ids"] = known_native_ids
            list_txt_l = proc.stdout.decode("utf-8", "replace").lower()
            md["expected_alg_label_groups"] = {
                aid: grps for aid, grps in CORE_ALG_LABEL_GROUPS.items() if aid.lower() in list_txt_l
            }
            md["reference_alg_labels"] = {
                aid: lbl for aid, lbl in ref_native_labels.items() if aid in list_txt_l
            }
            checks[0]["min_distinct_regex_matches"] = md
        elif cid == "cli_plugins_json":
            pdata = json.loads(proc.stdout.decode("utf-8"))
            checks[0]["expected_exact_dicts"] = {"plugins": pdata.get("plugins", {})}

        # AUD-13: pin each negative CLI case's primary diagnostic stream to where reference emitted it.
        if exp_exit < 0:
            err_s = proc.stderr.decode("utf-8", "replace")
            out_s = proc.stdout.decode("utf-8", "replace")
            for chk in checks:
                if chk.get("type") == "output_regex" and "stream" not in chk:
                    pat = str(chk["pattern"])
                    in_err = bool(re.search(pat, err_s, re.MULTILINE | re.IGNORECASE))
                    in_out = bool(re.search(pat, out_s, re.MULTILINE | re.IGNORECASE))
                    if in_err and not in_out:
                        chk["stream"] = "stderr"
                    elif in_out and not in_err:
                        chk["stream"] = "stdout"

        # AUD-06, AUD-09 & AUD-14: harvest CLI results stream (files + selectors + stable scalars)
        # for EVERY successful `qgis_process run` case in both `--json` and plain-text modes.
        is_successful_run = (
            spec.get("kind", "qgis_process") == "qgis_process"
            and "run" in spec["argv"]
            and exp_exit == 0
        )
        if is_successful_run:
            out_dir_prefix = str((work_tmp / "out").resolve()).replace("\\", "/")
            explicit_exact = set(spec.get("exact_int_keys", ()))
            explicit_num = set(spec.get("record_json_values", ()))
            if "--json" in spec["argv"]:
                parsed = json.loads(proc.stdout.decode("utf-8"))
                results = parsed.get("results", {})
                if not isinstance(results, dict):
                    raise RuntimeError(f"gold --json run {cid} missing results dict")
                cls = _classify_result_entries(
                    results,
                    work_tmp=work_tmp,
                    out_dir_prefix=out_dir_prefix,
                    explicit_exact_ints=explicit_exact,
                    explicit_numeric=explicit_num,
                )
                existing_json = next((c for c in checks if c.get("type") == "json_stdout"), None)
                if existing_json is None:
                    stream_chk: dict[str, Any] = {
                        "name": "cli_json_results",
                        "type": "json_stdout",
                        "required_keys": ["results", "qgis_version"],
                        "required_nonempty_dicts": ["results"],
                        "require_results_dict": True,
                        "required_string_patterns": {"qgis_version": r"^3\.40\.6(?:\b|[-+])"},
                        "rel_tol": 1e-2,
                        "abs_tol": 1e-2,
                    }
                    checks.append(stream_chk)
                else:
                    stream_chk = existing_json
                if cls["num_vals"]:
                    merged_v = dict(stream_chk.get("expected_values") or {})
                    for k, v in cls["num_vals"].items():
                        merged_v.setdefault(k, v)
                    stream_chk["expected_values"] = merged_v
                if cls["exact_ints"]:
                    merged_i = dict(stream_chk.get("exact_int_values") or {})
                    for k, v in cls["exact_ints"].items():
                        merged_i.setdefault(k, v)
                    stream_chk["exact_int_values"] = merged_i
                if cls["crs_vals"]:
                    stream_chk["expected_crs_results"] = cls["crs_vals"]
                if cls["ext_vals"]:
                    stream_chk["expected_extent_results"] = cls["ext_vals"]
                if spec.get("expected_product_keys"):
                    stream_chk["expected_product_keys"] = spec["expected_product_keys"]
                if cls["file_res"]:
                    stream_chk["expected_file_results"] = cls["file_res"]
                    stream_chk["expected_file_relpaths"] = cls["file_relpaths"]
                    if cls["file_layers"]:
                        stream_chk["expected_file_layers"] = cls["file_layers"]
            else:
                stdout_txt = proc.stdout.decode("utf-8", "replace")
                m_res = None
                for m in re.finditer(r"(?im)^\s*results\s*:?\s*$", stdout_txt):
                    m_res = m
                if m_res is not None:
                    tail = stdout_txt[m_res.end() :]
                    req_keys: list[str] = []
                    txt_items: dict[str, str] = {}
                    for ln in tail.splitlines():
                        m_kv = re.match(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*:\s*(.*)$", ln)
                        if not m_kv:
                            continue
                        rk, rv = m_kv.group(1), m_kv.group(2).strip()
                        if not rv:
                            continue
                        req_keys.append(rk)
                        txt_items[rk] = rv
                    if req_keys:
                        cls_t = _classify_result_entries(
                            txt_items,
                            work_tmp=work_tmp,
                            out_dir_prefix=out_dir_prefix,
                            explicit_exact_ints=explicit_exact,
                            explicit_numeric=explicit_num,
                        )
                        txt_chk: dict[str, Any] = {
                            "name": "cli_text_results",
                            "type": "cli_run_text_results",
                            "required_keys": req_keys,
                            "expected_file_results": cls_t["file_res"],
                            "expected_file_relpaths": cls_t["file_relpaths"],
                        }
                        if cls_t["file_layers"]:
                            txt_chk["expected_file_layers"] = cls_t["file_layers"]
                        if cls_t["exact_ints"]:
                            txt_chk["exact_int_values"] = cls_t["exact_ints"]
                        if cls_t["num_vals"]:
                            txt_chk["expected_values"] = cls_t["num_vals"]
                        if cls_t["crs_vals"]:
                            txt_chk["expected_crs_results"] = cls_t["crs_vals"]
                        if cls_t["ext_vals"]:
                            txt_chk["expected_extent_results"] = cls_t["ext_vals"]
                        checks.append(txt_chk)

        manifest_cases.append(
            {
                "case_id": cid,
                "family": spec["family"],
                "kind": spec.get("kind", "qgis_process"),
                "argv": spec["argv"],
                "input_dir": "inputs/city",
                "expected_dir": f"expected/{cid}",
                "expected_exit": exp_exit,
                "timeout_sec": float(spec.get("timeout_sec", 120.0)),
                "checks": checks,
                "requires_cases": list(spec.get("requires_cases", ())),
                **({"stdin_text": stdin_raw} if stdin_raw is not None else {}),
                **({"allowed_exits": allowed_exits} if allowed_exits else {}),
                **({"needs_display": True} if needs_display else {}),
            }
        )
        shutil.rmtree(work_tmp, ignore_errors=True)
        print(f"[harvest] recorded {cid} ({spec['family']}, exit={proc.returncode})", flush=True)

    shutil.rmtree(out_root / "_tmp_run", ignore_errors=True)
    manifest = {"version": 1, "qgis_version": "3.40.6", "cases": manifest_cases}
    (out_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[harvest] wrote {len(manifest_cases)} cases to {out_root / 'manifest.json'}", flush=True)


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: gen_cases.py GOLD_QGIS_PROCESS OUT_DIR", file=sys.stderr)
        return 2
    gold_process = Path(sys.argv[1])
    out_root = Path(sys.argv[2])
    if not gold_process.is_file():
        print(f"missing gold qgis_process: {gold_process}", file=sys.stderr)
        return 1
    build_dataset(gold_process, out_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
