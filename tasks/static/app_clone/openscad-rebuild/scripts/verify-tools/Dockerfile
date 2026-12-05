# Comparison tools for calibration (and later the verifier image): the gold plus
# trimesh/shapely/ezdxf/Pillow, librsvg and poppler for rasterising SVG and PDF.
FROM oscad-gold:rc1
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv librsvg2-bin poppler-utils xdotool \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/cmp && /opt/cmp/bin/pip install --no-cache-dir \
    numpy==2.2.6 trimesh==4.6.10 shapely==2.1.1 ezdxf==1.4.2 pillow==11.2.1 rtree==1.4.0 scipy==1.15.3 networkx==3.5 lxml==5.4.0 charset-normalizer==3.4.2
