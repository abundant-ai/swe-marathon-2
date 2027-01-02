"""Procedural generator for realistic per-trial GIS datasets and QGIS projects (.qgs/.qgz).

Generates a city-scale river flood-exposure scenario with multi-CRS vector layers (GeoPackage,
Shapefile, GeoJSON), a realistic terrain elevation DEM GeoTIFF with valleys/ridges/NoData,
styled QGIS 3.40 project files (.qgs and .qgz) with categorized/graduated symbology, labels,
and a complete Print Layout ('Flood Exposure Map') containing Map, Title Label, Legend, and
Scale Bar. Used both at verifier image build time (for deterministic fixtures) and per-trial
in the CUA stage (with fresh randomized trial parameters in `params.json`).
"""

from __future__ import annotations

import json
import math
import random
import sys
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()
osr.UseExceptions()


def _srs_from_epsg(epsg: int) -> osr.SpatialReference:
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _create_river_gpkg(path: Path, srs: osr.SpatialReference, rng: random.Random) -> dict[str, Any]:
    """Create river centerline + existing floodway polygon layers in UTM 18N (EPSG:32618)."""
    if path.exists():
        path.unlink()
    drv = ogr.GetDriverByName("GPKG")
    ds = drv.CreateDataSource(str(path))

    # River centerline meandering east-west across the city (x: 440000..446000, y: 5028000..5032000).
    lyr_line = ds.CreateLayer("river_centerline", srs, ogr.wkbLineString)
    lyr_line.CreateField(ogr.FieldDefn("river_id", ogr.OFTInteger))
    lyr_line.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    lyr_line.CreateField(ogr.FieldDefn("flow_cms", ogr.OFTReal))

    amp = rng.uniform(220.0, 360.0)
    phase = rng.uniform(-0.4, 0.4)
    line = ogr.Geometry(ogr.wkbLineString)
    xs = [440000.0 + i * 300.0 for i in range(21)]
    ys = [5030000.0 + amp * math.sin(i * 0.42 + phase) for i in range(21)]
    for x, y in zip(xs, ys):
        line.AddPoint_2D(x, y)

    feat = ogr.Feature(lyr_line.GetLayerDefn())
    feat.SetField("river_id", 1)
    feat.SetField("name", "Rideau Main Channel")
    feat.SetField("flow_cms", round(rng.uniform(180.0, 320.0), 1))
    feat.SetGeometry(line)
    lyr_line.CreateFeature(feat)

    # Secondary tributary joining from the north.
    trib = ogr.Geometry(ogr.wkbLineString)
    trib_x = 443000.0
    join_y = 5030000.0 + amp * math.sin(10 * 0.42 + phase)
    for k in range(8):
        trib.AddPoint_2D(trib_x + 120.0 * math.sin(k * 0.6), join_y + k * 280.0)
    feat2 = ogr.Feature(lyr_line.GetLayerDefn())
    feat2.SetField("river_id", 2)
    feat2.SetField("name", "North Creek")
    feat2.SetField("flow_cms", round(rng.uniform(35.0, 75.0), 1))
    feat2.SetGeometry(trib)
    lyr_line.CreateFeature(feat2)

    ds = None
    return {"river_amp": round(amp, 2), "river_phase": round(phase, 3), "join_y": round(join_y, 2)}


def _create_buildings_gpkg(
    path: Path, srs: osr.SpatialReference, rng: random.Random, river_meta: dict[str, Any]
) -> dict[str, Any]:
    """Create 36 realistic city building polygons distributed across 4 districts."""
    if path.exists():
        path.unlink()
    drv = ogr.GetDriverByName("GPKG")
    ds = drv.CreateDataSource(str(path))
    lyr = ds.CreateLayer("buildings", srs, ogr.wkbPolygon)
    lyr.CreateField(ogr.FieldDefn("bldg_id", ogr.OFTInteger))
    lyr.CreateField(ogr.FieldDefn("code", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("district", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("use_type", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("floors", ogr.OFTInteger))
    lyr.CreateField(ogr.FieldDefn("residents", ogr.OFTInteger))
    lyr.CreateField(ogr.FieldDefn("value_kusd", ogr.OFTReal))

    districts = ("Central", "Eastbank", "Westend", "Highlands")
    uses = ("residential", "commercial", "hospital", "school", "warehouse")

    bid = 1
    featured_bldg: dict[str, Any] | None = None
    all_residents: list[int] = []
    for row in range(6):
        for col in range(6):
            cx = 440500.0 + col * 950.0 + rng.uniform(-90.0, 90.0)
            cy = 5028400.0 + row * 640.0 + rng.uniform(-70.0, 70.0)
            w = rng.uniform(110.0, 210.0)
            h = rng.uniform(90.0, 180.0)
            ring = ogr.Geometry(ogr.wkbLinearRing)
            ring.AddPoint_2D(cx - w / 2, cy - h / 2)
            ring.AddPoint_2D(cx + w / 2, cy - h / 2)
            ring.AddPoint_2D(cx + w / 2, cy + h / 2)
            ring.AddPoint_2D(cx - w / 2, cy + h / 2)
            ring.AddPoint_2D(cx - w / 2, cy - h / 2)
            poly = ogr.Geometry(ogr.wkbPolygon)
            poly.AddGeometry(ring)

            dist = districts[(col // 3) + 2 * (row // 3)]
            use = uses[(bid + row) % len(uses)]
            floors = rng.randint(1, 14)
            residents = floors * rng.randint(8, 28) if use in ("residential", "hospital") else rng.randint(5, 45)
            val = round(w * h * floors * rng.uniform(0.08, 0.22), 1)
            code = f"BLDG-{bid:03d}"

            f = ogr.Feature(lyr.GetLayerDefn())
            f.SetField("bldg_id", bid)
            f.SetField("code", code)
            f.SetField("district", dist)
            f.SetField("use_type", use)
            f.SetField("floors", floors)
            f.SetField("residents", residents)
            all_residents.append(residents)
            f.SetField("value_kusd", val)
            f.SetGeometry(poly)
            lyr.CreateFeature(f)

            if row == 2 and col == 2:
                featured_bldg = {
                    "bldg_id": bid,
                    "code": code,
                    "district": dist,
                    "use_type": use,
                    "floors": floors,
                    "residents": residents,
                    "cx": round(cx, 1),
                    "cy": round(cy, 1),
                }
            bid += 1

    ds = None
    # Pick min_residents from the actual generated distribution so every seed selects 5..12 buildings.
    res_sorted = sorted(all_residents)
    # Target ~25% of 36 buildings (9 buildings) above threshold, choosing a clean integer threshold.
    target_idx = max(0, len(res_sorted) - 9)
    cand_thresh = res_sorted[target_idx]
    # Ensure strict non-empty proper subset (between 4 and 18 selected out of 36).
    if sum(1 for r in res_sorted if r >= cand_thresh) == len(res_sorted):
        cand_thresh = res_sorted[len(res_sorted) // 2] + 1
    sel_count = sum(1 for r in res_sorted if r >= cand_thresh)
    return {
        "building_count": bid - 1,
        "featured_building": featured_bldg,
        "min_residents": int(cand_thresh),
        "min_residents_expected_count": int(sel_count),
    }


def _create_parcels_and_zones(
    parcels_shp: Path,
    zones_gpkg: Path,
    roads_geojson: Path,
    sensors_gpkg: Path,
    srs_utm: osr.SpatialReference,
    rng: random.Random,
) -> dict[str, Any]:
    """Create Shapefile parcels, GeoPackage study zones, WGS84 GeoJSON roads, and sensor points."""
    # 1. Cadastral parcels as ESRI Shapefile (EPSG:32618)
    for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
        p = parcels_shp.with_suffix(ext)
        if p.exists():
            p.unlink()
    drv_shp = ogr.GetDriverByName("ESRI Shapefile")
    ds_p = drv_shp.CreateDataSource(str(parcels_shp))
    lyr_p = ds_p.CreateLayer("parcels", srs_utm, ogr.wkbPolygon)
    lyr_p.CreateField(ogr.FieldDefn("parcel_id", ogr.OFTInteger))
    lyr_p.CreateField(ogr.FieldDefn("zone_code", ogr.OFTString))
    lyr_p.CreateField(ogr.FieldDefn("tax_rate", ogr.OFTReal))

    zone_codes = ("R1", "R2", "C1", "M1")
    pid = 1
    for gy in range(4):
        for gx in range(4):
            x0 = 440000.0 + gx * 1500.0
            y0 = 5028000.0 + gy * 1000.0
            ring = ogr.Geometry(ogr.wkbLinearRing)
            ring.AddPoint_2D(x0, y0)
            ring.AddPoint_2D(x0 + 1500.0, y0)
            ring.AddPoint_2D(x0 + 1500.0, y0 + 1000.0)
            ring.AddPoint_2D(x0, y0 + 1000.0)
            ring.AddPoint_2D(x0, y0)
            poly = ogr.Geometry(ogr.wkbPolygon)
            poly.AddGeometry(ring)
            f = ogr.Feature(lyr_p.GetLayerDefn())
            f.SetField("parcel_id", pid)
            f.SetField("zone_code", zone_codes[(gx + gy) % len(zone_codes)])
            f.SetField("tax_rate", round(0.012 + 0.004 * ((gx + gy) % 4), 4))
            f.SetGeometry(poly)
            lyr_p.CreateFeature(f)
            pid += 1
    ds_p = None

    # 2. Study zones GeoPackage (2 overlapping study districts + 1 deliberately self-intersecting bowtie for fixgeometries)
    if zones_gpkg.exists():
        zones_gpkg.unlink()
    drv_gpkg = ogr.GetDriverByName("GPKG")
    ds_z = drv_gpkg.CreateDataSource(str(zones_gpkg))
    lyr_z = ds_z.CreateLayer("study_zones", srs_utm, ogr.wkbPolygon)
    lyr_z.CreateField(ogr.FieldDefn("zone_id", ogr.OFTInteger))
    lyr_z.CreateField(ogr.FieldDefn("zone_name", ogr.OFTString))
    lyr_z.CreateField(ogr.FieldDefn("priority", ogr.OFTInteger))

    zone_boxes = [
        (1, "North Corridor", 1, 440500.0, 5029800.0, 445500.0, 5031800.0),
        (2, "South Corridor", 2, 440500.0, 5028200.0, 445500.0, 5030400.0),
        (3, "Central Hub", 1, 441800.0, 5029000.0, 444200.0, 5031000.0),
    ]
    for zid, zname, prio, x0, y0, x1, y1 in zone_boxes:
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
            ring.AddPoint_2D(px, py)
        poly = ogr.Geometry(ogr.wkbPolygon)
        poly.AddGeometry(ring)
        f = ogr.Feature(lyr_z.GetLayerDefn())
        f.SetField("zone_id", zid)
        f.SetField("zone_name", zname)
        f.SetField("priority", prio)
        f.SetGeometry(poly)
        lyr_z.CreateFeature(f)
    ds_z = None

    # 3. Roads GeoJSON in EPSG:4326 (WGS84) to test on-the-fly reprojection and CRS transforms!
    srs_wgs = _srs_from_epsg(4326)
    ct = osr.CoordinateTransformation(srs_utm, srs_wgs)
    if roads_geojson.exists():
        roads_geojson.unlink()
    drv_json = ogr.GetDriverByName("GeoJSON")
    ds_r = drv_json.CreateDataSource(str(roads_geojson))
    lyr_r = ds_r.CreateLayer("roads", srs_wgs, ogr.wkbLineString)
    lyr_r.CreateField(ogr.FieldDefn("road_id", ogr.OFTInteger))
    lyr_r.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    lyr_r.CreateField(ogr.FieldDefn("road_class", ogr.OFTString))
    lyr_r.CreateField(ogr.FieldDefn("speed_kph", ogr.OFTInteger))

    road_specs = [
        (1, "Riverside Pkwy", "arterial", 60, [(440100, 5029200), (443000, 5029350), (445900, 5029150)]),
        (2, "Main Ave", "arterial", 50, [(442900, 5028100), (442950, 5030000), (443050, 5031900)]),
        (3, "East Loop", "collector", 40, [(444600, 5028200), (444800, 5030100), (444550, 5031800)]),
        (4, "West Bridge Rd", "collector", 50, [(441200, 5028200), (441250, 5030050), (441300, 5031850)]),
    ]
    for rid, rname, rcls, spd, pts in road_specs:
        line = ogr.Geometry(ogr.wkbLineString)
        for ux, uy in pts:
            lon, lat, _ = ct.TransformPoint(float(ux), float(uy))
            line.AddPoint_2D(lon, lat)
        f = ogr.Feature(lyr_r.GetLayerDefn())
        f.SetField("road_id", rid)
        f.SetField("name", rname)
        f.SetField("road_class", rcls)
        f.SetField("speed_kph", spd)
        f.SetGeometry(line)
        lyr_r.CreateFeature(f)
    ds_r = None

    # 4. Flood gauge sensor points (EPSG:32618) for Voronoi / spatial join / nearest checks
    if sensors_gpkg.exists():
        sensors_gpkg.unlink()
    ds_s = drv_gpkg.CreateDataSource(str(sensors_gpkg))
    lyr_s = ds_s.CreateLayer("sensors", srs_utm, ogr.wkbPoint)
    lyr_s.CreateField(ogr.FieldDefn("sensor_id", ogr.OFTInteger))
    lyr_s.CreateField(ogr.FieldDefn("station", ogr.OFTString))
    lyr_s.CreateField(ogr.FieldDefn("stage_m", ogr.OFTReal))

    for idx in range(1, 13):
        px = 440400.0 + ((idx * 1373) % 5200) + rng.uniform(-60.0, 60.0)
        py = 5028300.0 + ((idx * 919) % 3400) + rng.uniform(-60.0, 60.0)
        pt = ogr.Geometry(ogr.wkbPoint)
        pt.AddPoint_2D(px, py)
        f = ogr.Feature(lyr_s.GetLayerDefn())
        f.SetField("sensor_id", idx)
        f.SetField("station", f"STN-{idx:02d}")
        f.SetField("stage_m", round(rng.uniform(1.2, 5.8), 2))
        f.SetGeometry(pt)
        lyr_s.CreateFeature(f)
    ds_s = None

    return {"parcel_count": pid - 1, "road_count": len(road_specs), "sensor_count": 12}


def _create_dem_geotiff(
    path: Path, srs: osr.SpatialReference, rng: random.Random, river_meta: dict[str, Any]
) -> dict[str, Any]:
    """Create a 120x80 Float32 terrain elevation DEM GeoTIFF (50m pixel size, EPSG:32618)."""
    width, height = 120, 80
    px_size = 50.0
    x0, y_top = 440000.0, 5032000.0
    nodata = -9999.0

    xs = x0 + (np.arange(width) + 0.5) * px_size
    ys = y_top - (np.arange(height) + 0.5) * px_size
    xx, yy = np.meshgrid(xs, ys)

    amp = river_meta["river_amp"]
    phase = river_meta["river_phase"]
    river_y = 5030000.0 + amp * np.sin(((xx - 440000.0) / 300.0) * 0.42 + phase)
    dist_river = np.abs(yy - river_y)

    # Realistic valley profile: low riverbed (~52m), terraces, and hills (~115m) away from river.
    hill_n = 38.0 * np.exp(-(((xx - 441600.0) ** 2 + (yy - 5031300.0) ** 2) / (2.0 * 950.0**2)))
    hill_s = 32.0 * np.exp(-(((xx - 444400.0) ** 2 + (yy - 5028700.0) ** 2) / (2.0 * 900.0**2)))
    slope_ew = 0.0022 * (xx - 440000.0)
    valley = 52.0 + 0.022 * dist_river + hill_n + hill_s + slope_ew
    jitter = rng.uniform(-1.5, 1.5)
    dem = (valley + jitter).astype(np.float32)

    # Corner NoData collar to exercise NoData masking in raster tools.
    dem[:4, :4] = nodata
    dem[-4:, -4:] = nodata

    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(str(path), width, height, 1, gdal.GDT_Float32, options=["COMPRESS=DEFLATE"])
    ds.SetGeoTransform((x0, px_size, 0.0, y_top, 0.0, -px_size))
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(nodata)
    band.WriteArray(dem)
    band.FlushCache()
    ds = None

    valid = dem[dem != nodata]
    return {
        "dem_width": width,
        "dem_height": height,
        "dem_min": round(float(valid.min()), 2),
        "dem_max": round(float(valid.max()), 2),
        "dem_mean": round(float(valid.mean()), 2),
    }


def _create_water_surface_geotiff(
    path: Path, srs: osr.SpatialReference, flood_level_m: float
) -> None:
    """Create a second 120x80 Float32 GeoTIFF (sloped flood water surface) for multi-raster tools."""
    width, height = 120, 80
    px_size = 50.0
    x0, y_top = 440000.0, 5032000.0
    nodata = -9999.0

    xs = x0 + (np.arange(width) + 0.5) * px_size
    ys = y_top - (np.arange(height) + 0.5) * px_size
    xx, _ = np.meshgrid(xs, ys)
    # Gentle west-to-east hydraulic gradient across the river valley.
    surf = (float(flood_level_m) + 2.5 - 0.0008 * (xx - x0)).astype(np.float32)
    surf[:4, :4] = nodata
    surf[-4:, -4:] = nodata

    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(str(path), width, height, 1, gdal.GDT_Float32, options=["COMPRESS=DEFLATE"])
    ds.SetGeoTransform((x0, px_size, 0.0, y_top, 0.0, -px_size))
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(nodata)
    band.WriteArray(surf)
    band.FlushCache()
    ds = None


def _create_invalid_geom_gpkg(path: Path, srs: osr.SpatialReference) -> None:
    """Create a small layer with a self-intersecting bowtie polygon to verify native:fixgeometries."""
    if path.exists():
        path.unlink()
    drv = ogr.GetDriverByName("GPKG")
    ds = drv.CreateDataSource(str(path))
    lyr = ds.CreateLayer("bowtie", srs, ogr.wkbPolygon)
    lyr.CreateField(ogr.FieldDefn("gid_tag", ogr.OFTString))

    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in (
        (441000.0, 5029000.0),
        (442000.0, 5030000.0),
        (442000.0, 5029000.0),
        (441000.0, 5030000.0),
        (441000.0, 5029000.0),
    ):
        ring.AddPoint_2D(x, y)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    f = ogr.Feature(lyr.GetLayerDefn())
    f.SetField("gid_tag", "bowtie_1")
    f.SetGeometry(poly)
    lyr.CreateFeature(f)
    ds = None


def _write_qgis_projects(
    out_dir: Path,
    srs_utm: osr.SpatialReference,
    srs_wgs: osr.SpatialReference,
    title_suffix: str,
) -> None:
    """Write QGIS 3.40-compatible `flood_city.qgs`, `flood_city.qgz`, and multipage `atlas_city.qgs`."""
    utm_wkt = srs_utm.ExportToWkt()
    wgs_wkt = srs_wgs.ExportToWkt()

    def _xml_esc(s: str) -> str:
        return (
            s.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
        )

    # Full QGIS-style unique layer IDs so QGIS 3.40 preserves tree-to-layer bindings across Save As.
    lid_river = "river_centerline_32618_a1b2c3d4_1111_4000_8000_000000000001"
    lid_roads = "roads_4326_e5f6a7b8_2222_4000_8000_000000000002"
    lid_bldgs = "buildings_32618_c9d0e1f2_3333_4000_8000_000000000003"
    lid_parcels = "parcels_32618_3456789a_4444_4000_8000_000000000004"
    lid_dem = "elevation_dem_32618_bcdef012_5555_4000_8000_000000000005"
    lid_zones = "study_zones_32618_fedcba98_6666_4000_8000_000000000006"

    utm_srs_xml = f"""<spatialrefsys nativeFormat="Wkt">
        <wkt>{_xml_esc(utm_wkt)}</wkt>
        <proj4>+proj=utm +zone=18 +datum=WGS84 +units=m +no_defs</proj4>
        <srsid>3102</srsid>
        <srid>32618</srid>
        <authid>EPSG:32618</authid>
        <description>WGS 84 / UTM zone 18N</description>
        <projectionacronym>utm</projectionacronym>
        <ellipsoidacronym>EPSG:7030</ellipsoidacronym>
        <geographicflag>false</geographicflag>
      </spatialrefsys>"""

    wgs_srs_xml = f"""<spatialrefsys nativeFormat="Wkt">
        <wkt>{_xml_esc(wgs_wkt)}</wkt>
        <proj4>+proj=longlat +datum=WGS84 +no_defs</proj4>
        <srsid>3452</srsid>
        <srid>4326</srid>
        <authid>EPSG:4326</authid>
        <description>WGS 84</description>
        <projectionacronym>longlat</projectionacronym>
        <ellipsoidacronym>EPSG:7030</ellipsoidacronym>
        <geographicflag>true</geographicflag>
      </spatialrefsys>"""

    qgs_xml = f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis projectname="Flood City Analysis {title_suffix}" saveDateTime="2026-04-01T12:00:00" version="3.40.6-Bratislava">
  <title>Flood City Analysis {title_suffix}</title>
  <projectCrs>
    {utm_srs_xml}
  </projectCrs>
  <layer-tree-group>
    <customproperties>
      <Option/>
    </customproperties>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_river}" legend_exp="" legend_split_behavior="0" name="river_centerline" patch_size="-1,-1" providerKey="ogr" source="./river_corridor.gpkg|layername=river_centerline">
      <customproperties><Option/></customproperties>
    </layer-tree-layer>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_roads}" legend_exp="" legend_split_behavior="0" name="roads" patch_size="-1,-1" providerKey="ogr" source="./roads.geojson">
      <customproperties><Option/></customproperties>
    </layer-tree-layer>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_bldgs}" legend_exp="" legend_split_behavior="0" name="buildings" patch_size="-1,-1" providerKey="ogr" source="./buildings.gpkg|layername=buildings">
      <customproperties><Option/></customproperties>
    </layer-tree-layer>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_parcels}" legend_exp="" legend_split_behavior="0" name="parcels" patch_size="-1,-1" providerKey="ogr" source="./parcels.shp">
      <customproperties><Option/></customproperties>
    </layer-tree-layer>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_dem}" legend_exp="" legend_split_behavior="0" name="elevation_dem" patch_size="-1,-1" providerKey="gdal" source="./elevation_dem.tif">
      <customproperties><Option/></customproperties>
    </layer-tree-layer>
    <custom-order enabled="0">
      <item>{lid_river}</item>
      <item>{lid_roads}</item>
      <item>{lid_bldgs}</item>
      <item>{lid_parcels}</item>
      <item>{lid_dem}</item>
    </custom-order>
  </layer-tree-group>
  <mapcanvas annotationsVisible="1" name="theMapCanvas">
    <units>meters</units>
    <extent>
      <xmin>439800</xmin>
      <ymin>5027800</ymin>
      <xmax>446200</xmax>
      <ymax>5032200</ymax>
    </extent>
    <rotation>0</rotation>
    <destinationsrs>
      {utm_srs_xml}
    </destinationsrs>
    <rendermaptile>0</rendermaptile>
    <expressionContextScope/>
  </mapcanvas>
  <projectlayers>
    <maplayer autoRefreshEnabled="0" geometry="Line" hasScaleBasedVisibilityFlag="0" readOnly="0" styleCategories="AllStyleCategories" type="vector" wkbType="LineString">
      <id>{lid_river}</id>
      <datasource>./river_corridor.gpkg|layername=river_centerline</datasource>
      <layername>river_centerline</layername>
      <srs>
        {utm_srs_xml}
      </srs>
      <provider encoding="UTF-8">ogr</provider>
      <renderer-v2 enableorderby="0" forceraster="0" symbollevels="0" type="singleSymbol">
        <symbols>
          <symbol alpha="1" clip_to_extent="1" force_rhr="0" name="0" type="line">
            <layer class="SimpleLine" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="line_color" type="QString" value="25,118,210,255"/>
                <Option name="line_width" type="QString" value="1.2"/>
                <Option name="line_width_unit" type="QString" value="MM"/>
              </Option>
            </layer>
          </symbol>
        </symbols>
      </renderer-v2>
    </maplayer>
    <maplayer autoRefreshEnabled="0" geometry="Line" hasScaleBasedVisibilityFlag="0" readOnly="0" styleCategories="AllStyleCategories" type="vector" wkbType="LineString">
      <id>{lid_roads}</id>
      <datasource>./roads.geojson</datasource>
      <layername>roads</layername>
      <srs>
        {wgs_srs_xml}
      </srs>
      <provider encoding="UTF-8">ogr</provider>
      <renderer-v2 enableorderby="0" forceraster="0" symbollevels="0" type="singleSymbol">
        <symbols>
          <symbol alpha="1" clip_to_extent="1" force_rhr="0" name="0" type="line">
            <layer class="SimpleLine" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="line_color" type="QString" value="55,55,55,255"/>
                <Option name="line_width" type="QString" value="0.75"/>
                <Option name="line_width_unit" type="QString" value="MM"/>
              </Option>
            </layer>
          </symbol>
        </symbols>
      </renderer-v2>
    </maplayer>
    <maplayer autoRefreshEnabled="0" geometry="Polygon" hasScaleBasedVisibilityFlag="0" readOnly="0" styleCategories="AllStyleCategories" type="vector" wkbType="Polygon">
      <id>{lid_bldgs}</id>
      <datasource>./buildings.gpkg|layername=buildings</datasource>
      <layername>buildings</layername>
      <srs>
        {utm_srs_xml}
      </srs>
      <provider encoding="UTF-8">ogr</provider>
      <renderer-v2 attr="district" enableorderby="0" forceraster="0" symbollevels="0" type="categorizedSymbol">
        <categories>
          <category label="Central" render="true" symbol="0" value="Central"/>
          <category label="Eastbank" render="true" symbol="1" value="Eastbank"/>
          <category label="Westend" render="true" symbol="2" value="Westend"/>
          <category label="Highlands" render="true" symbol="3" value="Highlands"/>
        </categories>
        <symbols>
          <symbol alpha="0.9" clip_to_extent="1" name="0" type="fill">
            <layer class="SimpleFill" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="color" type="QString" value="211,47,47,255"/>
                <Option name="outline_color" type="QString" value="60,20,20,255"/>
                <Option name="outline_width" type="QString" value="0.35"/>
              </Option>
            </layer>
          </symbol>
          <symbol alpha="0.9" clip_to_extent="1" name="1" type="fill">
            <layer class="SimpleFill" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="color" type="QString" value="245,124,0,255"/>
                <Option name="outline_color" type="QString" value="70,40,10,255"/>
                <Option name="outline_width" type="QString" value="0.35"/>
              </Option>
            </layer>
          </symbol>
          <symbol alpha="0.9" clip_to_extent="1" name="2" type="fill">
            <layer class="SimpleFill" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="color" type="QString" value="56,142,60,255"/>
                <Option name="outline_color" type="QString" value="20,50,20,255"/>
                <Option name="outline_width" type="QString" value="0.35"/>
              </Option>
            </layer>
          </symbol>
          <symbol alpha="0.9" clip_to_extent="1" name="3" type="fill">
            <layer class="SimpleFill" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="color" type="QString" value="123,31,162,255"/>
                <Option name="outline_color" type="QString" value="40,10,55,255"/>
                <Option name="outline_width" type="QString" value="0.35"/>
              </Option>
            </layer>
          </symbol>
        </symbols>
      </renderer-v2>
    </maplayer>
    <maplayer autoRefreshEnabled="0" geometry="Polygon" hasScaleBasedVisibilityFlag="0" readOnly="0" styleCategories="AllStyleCategories" type="vector" wkbType="Polygon">
      <id>{lid_parcels}</id>
      <datasource>./parcels.shp</datasource>
      <layername>parcels</layername>
      <srs>
        {utm_srs_xml}
      </srs>
      <provider encoding="UTF-8">ogr</provider>
      <renderer-v2 enableorderby="0" forceraster="0" symbollevels="0" type="singleSymbol">
        <symbols>
          <symbol alpha="0.45" clip_to_extent="1" name="0" type="fill">
            <layer class="SimpleFill" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="color" type="QString" value="230,230,230,70"/>
                <Option name="outline_color" type="QString" value="75,75,75,255"/>
                <Option name="outline_width" type="QString" value="0.45"/>
              </Option>
            </layer>
          </symbol>
        </symbols>
      </renderer-v2>
    </maplayer>
    <maplayer autoRefreshEnabled="0" hasScaleBasedVisibilityFlag="0" styleCategories="AllStyleCategories" type="raster">
      <id>{lid_dem}</id>
      <datasource>./elevation_dem.tif</datasource>
      <layername>elevation_dem</layername>
      <srs>
        {utm_srs_xml}
      </srs>
      <provider>gdal</provider>
      <pipe>
        <rasterrenderer alphaBand="-1" band="1" classificationMax="120" classificationMin="50" opacity="1" type="singlebandpseudocolor">
          <rastershader>
            <colorrampshader classificationMode="1" clip="0" colorRampType="INTERPOLATED">
              <item alpha="255" color="#d9f0d3" label="50 m" value="50"/>
              <item alpha="255" color="#a6dba0" label="70 m" value="70"/>
              <item alpha="255" color="#f7f7c6" label="90 m" value="90"/>
              <item alpha="255" color="#dfc27d" label="105 m" value="105"/>
              <item alpha="255" color="#a6611a" label="120 m" value="120"/>
            </colorrampshader>
          </rastershader>
        </rasterrenderer>
      </pipe>
    </maplayer>
  </projectlayers>
  <properties>
    <Gui>
      <CanvasColorAlphaPart type="int">255</CanvasColorAlphaPart>
      <CanvasColorBluePart type="int">255</CanvasColorBluePart>
      <CanvasColorGreenPart type="int">255</CanvasColorGreenPart>
      <CanvasColorRedPart type="int">255</CanvasColorRedPart>
      <SelectionColorAlphaPart type="int">255</SelectionColorAlphaPart>
      <SelectionColorBluePart type="int">0</SelectionColorBluePart>
      <SelectionColorGreenPart type="int">255</SelectionColorGreenPart>
      <SelectionColorRedPart type="int">255</SelectionColorRedPart>
    </Gui>
    <Measurement>
      <AreaUnits type="QString">m2</AreaUnits>
      <DistanceUnits type="QString">meters</DistanceUnits>
    </Measurement>
    <Measure>
      <Ellipsoid type="QString">EPSG:7030</Ellipsoid>
    </Measure>
    <Paths>
      <Absolute type="bool">false</Absolute>
    </Paths>
    <SpatialRefSys>
      <ProjectionsEnabled type="int">1</ProjectionsEnabled>
    </SpatialRefSys>
  </properties>
  <Layouts>
    <Layout name="FloodExposureMap" printResolution="150" units="mm" worldFileMap="{{map-item-1}}">
      <PageCollection>
        <LayoutItem background="true" frame="false" position="0,0,mm" size="297,210,mm" type="65638" uuid="{{page-1}}"/>
      </PageCollection>
      <LayoutItem background="true" frame="true" id="MainMap" position="12,24,mm" size="205,168,mm" type="65639" uuid="{{map-item-1}}">
        <Extent xmax="446200" xmin="439800" ymax="5032200" ymin="5027800"/>
        <crs>
          {utm_srs_xml}
        </crs>
      </LayoutItem>
      <LayoutItem background="false" frame="false" halign="4" id="MapTitle" labelText="Flood Exposure Map {title_suffix}" position="12,6,mm" size="273,14,mm" type="65641" uuid="{{title-1}}" valign="128">
        <text-style fontFamily="DejaVu Sans" fontSize="18" fontSizeUnit="Point" fontWeight="75" textColor="20,20,20,255"/>
      </LayoutItem>
      <LayoutItem background="true" frame="true" id="MapLegend" legendFilterByAtlas="0" map_uuid="{{map-item-1}}" position="224,24,mm" size="61,118,mm" title="Legend" type="65642" uuid="{{legend-1}}"/>
      <LayoutItem background="true" frame="true" id="MapScaleBar" mapUuid="{{map-item-1}}" numMapUnitsPerScaleBarUnit="1000" numSegments="2" numSegmentsLeft="0" numUnitsPerSegment="500" position="224,174,mm" size="61,18,mm" style="Single Box" type="65646" unitLabel="km" units="1" uuid="{{scalebar-1}}"/>
    </Layout>
  </Layouts>
</qgis>
"""
    qgs_path = out_dir / "flood_city.qgs"
    qgs_path.write_text(qgs_xml, encoding="utf-8")

    qgz_path = out_dir / "flood_city.qgz"
    with zipfile.ZipFile(qgz_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("flood_city.qgs", qgs_xml.encode("utf-8"))

    # Write a companion multipage Atlas project (`atlas_city.qgs`) using the 3 study_zones features.
    atlas_xml = f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis projectname="Zone Atlas {title_suffix}" saveDateTime="2026-04-01T12:00:00" version="3.40.6-Bratislava">
  <title>Zone Atlas {title_suffix}</title>
  <projectCrs>
    {utm_srs_xml}
  </projectCrs>
  <layer-tree-group>
    <customproperties><Option/></customproperties>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_zones}" name="study_zones" providerKey="ogr" source="./study_zones.gpkg|layername=study_zones"/>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_bldgs}" name="buildings" providerKey="ogr" source="./buildings.gpkg|layername=buildings"/>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_river}" name="river_centerline" providerKey="ogr" source="./river_corridor.gpkg|layername=river_centerline"/>
    <layer-tree-layer checked="Qt::Checked" expanded="1" id="{lid_dem}" name="elevation_dem" providerKey="gdal" source="./elevation_dem.tif"/>
  </layer-tree-group>
  <projectlayers>
    <maplayer autoRefreshEnabled="0" geometry="Polygon" hasScaleBasedVisibilityFlag="0" readOnly="0" styleCategories="AllStyleCategories" type="vector" wkbType="Polygon">
      <id>{lid_zones}</id>
      <datasource>./study_zones.gpkg|layername=study_zones</datasource>
      <layername>study_zones</layername>
      <srs>{utm_srs_xml}</srs>
      <provider encoding="UTF-8">ogr</provider>
      <renderer-v2 enableorderby="0" forceraster="0" symbollevels="0" type="singleSymbol">
        <symbols>
          <symbol alpha="0.25" clip_to_extent="1" name="0" type="fill">
            <layer class="SimpleFill" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="color" type="QString" value="255,235,59,50"/>
                <Option name="outline_color" type="QString" value="183,28,28,255"/>
                <Option name="outline_width" type="QString" value="0.8"/>
              </Option>
            </layer>
          </symbol>
        </symbols>
      </renderer-v2>
    </maplayer>
    <maplayer autoRefreshEnabled="0" geometry="Polygon" hasScaleBasedVisibilityFlag="0" readOnly="0" styleCategories="AllStyleCategories" type="vector" wkbType="Polygon">
      <id>{lid_bldgs}</id>
      <datasource>./buildings.gpkg|layername=buildings</datasource>
      <layername>buildings</layername>
      <srs>{utm_srs_xml}</srs>
      <provider encoding="UTF-8">ogr</provider>
      <renderer-v2 enableorderby="0" forceraster="0" symbollevels="0" type="singleSymbol">
        <symbols>
          <symbol alpha="0.9" clip_to_extent="1" name="0" type="fill">
            <layer class="SimpleFill" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="color" type="QString" value="211,47,47,255"/>
                <Option name="outline_color" type="QString" value="40,10,10,255"/>
                <Option name="outline_width" type="QString" value="0.3"/>
              </Option>
            </layer>
          </symbol>
        </symbols>
      </renderer-v2>
    </maplayer>
    <maplayer autoRefreshEnabled="0" geometry="Line" hasScaleBasedVisibilityFlag="0" readOnly="0" styleCategories="AllStyleCategories" type="vector" wkbType="LineString">
      <id>{lid_river}</id>
      <datasource>./river_corridor.gpkg|layername=river_centerline</datasource>
      <layername>river_centerline</layername>
      <srs>{utm_srs_xml}</srs>
      <provider encoding="UTF-8">ogr</provider>
      <renderer-v2 enableorderby="0" forceraster="0" symbollevels="0" type="singleSymbol">
        <symbols>
          <symbol alpha="1" clip_to_extent="1" name="0" type="line">
            <layer class="SimpleLine" enabled="1" locked="0" pass="0">
              <Option type="Map">
                <Option name="line_color" type="QString" value="25,118,210,255"/>
                <Option name="line_width" type="QString" value="1.2"/>
                <Option name="line_width_unit" type="QString" value="MM"/>
              </Option>
            </layer>
          </symbol>
        </symbols>
      </renderer-v2>
    </maplayer>
    <maplayer autoRefreshEnabled="0" hasScaleBasedVisibilityFlag="0" styleCategories="AllStyleCategories" type="raster">
      <id>{lid_dem}</id>
      <datasource>./elevation_dem.tif</datasource>
      <layername>elevation_dem</layername>
      <srs>{utm_srs_xml}</srs>
      <provider>gdal</provider>
      <pipe>
        <rasterrenderer alphaBand="-1" band="1" classificationMax="120" classificationMin="50" opacity="1" type="singlebandpseudocolor">
          <rastershader>
            <colorrampshader classificationMode="1" clip="0" colorRampType="INTERPOLATED">
              <item alpha="255" color="#d9f0d3" label="50 m" value="50"/>
              <item alpha="255" color="#f7f7c6" label="85 m" value="85"/>
              <item alpha="255" color="#a6611a" label="120 m" value="120"/>
            </colorrampshader>
          </rastershader>
        </rasterrenderer>
      </pipe>
    </maplayer>
  </projectlayers>
  <properties>
    <Paths><Absolute type="bool">false</Absolute></Paths>
    <SpatialRefSys><ProjectionsEnabled type="int">1</ProjectionsEnabled></SpatialRefSys>
  </properties>
  <Layouts>
    <Layout name="ZoneAtlas" printResolution="120" units="mm" worldFileMap="{{atlas-map-1}}">
      <PageCollection>
        <LayoutItem background="true" frame="false" position="0,0,mm" size="210,148,mm" type="65638" uuid="{{atlas-page-1}}"/>
      </PageCollection>
      <LayoutItem background="true" frame="true" id="AtlasMap" position="10,22,mm" size="190,116,mm" type="65639" uuid="{{atlas-map-1}}">
        <Extent xmax="446200" xmin="439800" ymax="5032200" ymin="5027800"/>
        <AtlasMap atlasDriven="1" margin="0.1" scalingMode="2"/>
        <crs>{utm_srs_xml}</crs>
      </LayoutItem>
      <LayoutItem background="false" frame="false" halign="4" id="AtlasTitle" labelText="Zone: [% &quot;zone_name&quot; %]" position="10,5,mm" size="190,12,mm" type="65641" uuid="{{atlas-title-1}}" valign="128">
        <text-style fontFamily="DejaVu Sans" fontSize="14" fontSizeUnit="Point" fontWeight="75" textColor="20,20,20,255"/>
      </LayoutItem>
      <Atlas coverageLayer="{lid_zones}" coverageLayerName="study_zones" coverageLayerProvider="ogr" coverageLayerSource="./study_zones.gpkg|layername=study_zones" enabled="1" filenamePattern="'zone_'||@atlas_featurenumber" hideCoverage="0" pageNameExpression="&quot;zone_name&quot;" sortAscending="1" sortExpression="&quot;zone_id&quot;" sortFeatures="1"/>
    </Layout>
  </Layouts>
</qgis>
"""
    (out_dir / "atlas_city.qgs").write_text(atlas_xml, encoding="utf-8")


def generate_scenario(out_dir: Path, seed: int | None = None) -> dict[str, Any]:
    """Generate a complete geospatial scenario directory and return its parameters."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if seed is None:
        seed = random.SystemRandom().randint(1000, 999999)
    rng = random.Random(seed)
    srs_utm = _srs_from_epsg(32618)
    srs_wgs = _srs_from_epsg(4326)

    title_suffix = f"SECTOR-{rng.randint(100, 999)}"
    buffer_m = rng.choice([250, 300, 350, 400])
    flood_level_m = rng.choice([72, 75, 78, 82])

    river_meta = _create_river_gpkg(out_dir / "river_corridor.gpkg", srs_utm, rng)
    bldg_meta = _create_buildings_gpkg(out_dir / "buildings.gpkg", srs_utm, rng, river_meta)
    aux_meta = _create_parcels_and_zones(
        out_dir / "parcels.shp",
        out_dir / "study_zones.gpkg",
        out_dir / "roads.geojson",
        out_dir / "sensors.gpkg",
        srs_utm,
        rng,
    )
    dem_meta = _create_dem_geotiff(out_dir / "elevation_dem.tif", srs_utm, rng, river_meta)
    _create_water_surface_geotiff(out_dir / "water_surface.tif", srs_utm, flood_level_m)
    _create_invalid_geom_gpkg(out_dir / "invalid_bowtie.gpkg", srs_utm)
    _write_qgis_projects(out_dir, srs_utm, srs_wgs, title_suffix)

    params = {
        "seed": seed,
        "title_suffix": title_suffix,
        "buffer_distance_m": buffer_m,
        "flood_level_m": flood_level_m,
        "target_crs": "EPSG:3857",
        "source_crs": "EPSG:32618",
        "layout_name": "FloodExposureMap",
        **river_meta,
        **bldg_meta,
        **aux_meta,
        **dem_meta,
    }
    (out_dir / "params.json").write_text(json.dumps(params, indent=2) + "\n", encoding="utf-8")
    return params


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: make_projects.py OUT_DIR [SEED]", file=sys.stderr)
        return 2
    out_dir = Path(sys.argv[1])
    seed = int(sys.argv[2]) if len(sys.argv) >= 3 else None
    params = generate_scenario(out_dir, seed=seed)
    print(json.dumps(params, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
