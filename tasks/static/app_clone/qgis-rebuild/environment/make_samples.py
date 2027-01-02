"""Generate clean public sample GIS datasets in /app/samples for the candidate environment.

Uses an unrelated coastal park region (UTM Zone 10N, EPSG:32610) completely separate from
the private verifier and CUA datasets.
"""

from __future__ import annotations

import math
import sys
import zipfile
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()
osr.UseExceptions()


def _srs(epsg: int) -> osr.SpatialReference:
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def main() -> int:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/samples")
    out_dir.mkdir(parents=True, exist_ok=True)
    srs_utm = _srs(32610)
    srs_wgs = _srs(4326)

    # 1. Sample GeoPackage: park_zones
    gpkg = out_dir / "park_zones.gpkg"
    gpkg.unlink(missing_ok=True)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(gpkg))
    lyr = ds.CreateLayer("park_zones", srs_utm, ogr.wkbPolygon)
    lyr.CreateField(ogr.FieldDefn("zone_id", ogr.OFTInteger))
    lyr.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("visitors", ogr.OFTInteger))
    for i, (name, x0, y0, vis) in enumerate(
        [
            ("Cedar Grove", 500000.0, 5400000.0, 1200),
            ("Pine Ridge", 501200.0, 5400000.0, 850),
            ("Bay Meadow", 500000.0, 5401200.0, 2100),
            ("North Bluff", 501200.0, 5401200.0, 640),
        ],
        start=1,
    ):
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for x, y in ((x0, y0), (x0 + 1000, y0), (x0 + 1000, y0 + 1000), (x0, y0 + 1000), (x0, y0)):
            ring.AddPoint_2D(x, y)
        poly = ogr.Geometry(ogr.wkbPolygon)
        poly.AddGeometry(ring)
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("zone_id", i)
        f.SetField("name", name)
        f.SetField("visitors", vis)
        f.SetGeometry(poly)
        lyr.CreateFeature(f)
    ds = None

    # 2. Sample GeoJSON: trails (WGS84)
    gj = out_dir / "trails.geojson"
    gj.unlink(missing_ok=True)
    ct = osr.CoordinateTransformation(srs_utm, srs_wgs)
    ds_r = ogr.GetDriverByName("GeoJSON").CreateDataSource(str(gj))
    lyr_r = ds_r.CreateLayer("trails", srs_wgs, ogr.wkbLineString)
    lyr_r.CreateField(ogr.FieldDefn("trail_id", ogr.OFTInteger))
    lyr_r.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    line = ogr.Geometry(ogr.wkbLineString)
    for k in range(10):
        lon, lat, _ = ct.TransformPoint(500100.0 + k * 220.0, 5401100.0 + 120.0 * math.sin(k * 0.6))
        line.AddPoint_2D(lon, lat)
    f = ogr.Feature(lyr_r.GetLayerDefn())
    f.SetField("trail_id", 1)
    f.SetField("name", "Coastal Loop")
    f.SetGeometry(line)
    lyr_r.CreateFeature(f)
    ds_r = None

    # 3. Sample Shapefile: viewpoints
    shp = out_dir / "viewpoints.shp"
    for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
        shp.with_suffix(ext).unlink(missing_ok=True)
    ds_p = ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(shp))
    lyr_p = ds_p.CreateLayer("viewpoints", srs_utm, ogr.wkbPoint)
    lyr_p.CreateField(ogr.FieldDefn("pt_id", ogr.OFTInteger))
    lyr_p.CreateField(ogr.FieldDefn("label", ogr.OFTString))
    for i, (lbl, px, py) in enumerate(
        [("Lookout A", 500500.0, 5400500.0), ("Lookout B", 501700.0, 5401700.0)], start=1
    ):
        pt = ogr.Geometry(ogr.wkbPoint)
        pt.AddPoint_2D(px, py)
        f = ogr.Feature(lyr_p.GetLayerDefn())
        f.SetField("pt_id", i)
        f.SetField("label", lbl)
        f.SetGeometry(pt)
        lyr_p.CreateFeature(f)
    ds_p = None

    # 4. Sample GeoTIFF DEM
    tif = out_dir / "park_dem.tif"
    w, h = 60, 60
    xs = 500000.0 + (np.arange(w) + 0.5) * 40.0
    ys = 5402400.0 - (np.arange(h) + 0.5) * 40.0
    xx, yy = np.meshgrid(xs, ys)
    arr = (120.0 + 45.0 * np.exp(-(((xx - 501200.0) ** 2 + (yy - 5401200.0) ** 2) / (2.0 * 600.0**2)))).astype(
        np.float32
    )
    ds_t = gdal.GetDriverByName("GTiff").Create(str(tif), w, h, 1, gdal.GDT_Float32)
    ds_t.SetGeoTransform((500000.0, 40.0, 0.0, 5402400.0, 0.0, -40.0))
    ds_t.SetProjection(srs_utm.ExportToWkt())
    ds_t.GetRasterBand(1).SetNoDataValue(-9999.0)
    ds_t.GetRasterBand(1).WriteArray(arr)
    ds_t = None

    # 5. Sample .qgs and .qgz project
    wkt = (
        srs_utm.ExportToWkt()
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
    qgs = f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis projectname="Sample Park" version="3.40.6-Bratislava">
  <title>Sample Park</title>
  <projectCrs><spatialrefsys nativeFormat="Wkt"><wkt>{wkt}</wkt><authid>EPSG:32610</authid></spatialrefsys></projectCrs>
  <layer-tree-group>
    <layer-tree-layer checked="Qt::Checked" id="park_zones_1" name="park_zones" providerKey="ogr" source="./park_zones.gpkg|layername=park_zones"/>
    <layer-tree-layer checked="Qt::Checked" id="park_dem_1" name="park_dem" providerKey="gdal" source="./park_dem.tif"/>
  </layer-tree-group>
  <projectlayers>
    <maplayer geometry="Polygon" type="vector" wkbType="Polygon">
      <id>park_zones_1</id>
      <datasource>./park_zones.gpkg|layername=park_zones</datasource>
      <layername>park_zones</layername>
      <srs><spatialrefsys nativeFormat="Wkt"><wkt>{wkt}</wkt><authid>EPSG:32610</authid></spatialrefsys></srs>
      <provider encoding="UTF-8">ogr</provider>
    </maplayer>
    <maplayer type="raster">
      <id>park_dem_1</id>
      <datasource>./park_dem.tif</datasource>
      <layername>park_dem</layername>
      <srs><spatialrefsys nativeFormat="Wkt"><wkt>{wkt}</wkt><authid>EPSG:32610</authid></spatialrefsys></srs>
      <provider>gdal</provider>
    </maplayer>
  </projectlayers>
  <Layouts>
    <Layout name="ParkOverview" printResolution="150" units="mm">
      <PageCollection><LayoutItem background="true" position="0,0,mm" size="297,210,mm" type="65638" uuid="{{p1}}"/></PageCollection>
      <LayoutItem background="true" frame="true" id="Map1" position="15,20,mm" size="220,170,mm" type="65639" uuid="{{m1}}">
        <Extent xmax="502400" xmin="499800" ymax="5402400" ymin="5399800"/>
      </LayoutItem>
      <LayoutItem background="false" id="Title1" labelText="Sample Park Overview" position="15,5,mm" size="220,12,mm" type="65641" uuid="{{t1}}"/>
    </Layout>
  </Layouts>
</qgis>
"""
    (out_dir / "sample_park.qgs").write_text(qgs, encoding="utf-8")
    with zipfile.ZipFile(out_dir / "sample_park.qgz", "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("sample_park.qgs", qgs.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
