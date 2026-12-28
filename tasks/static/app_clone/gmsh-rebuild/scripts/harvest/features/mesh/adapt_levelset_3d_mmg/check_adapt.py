#!/usr/bin/env python3
"""Layout-stable invariant check for 3D level-set AdaptMesh (box [-1,1]^3, sphere r=0.6)."""
import math
import sys
from pathlib import Path


def parse_msh41(path: Path):
    lines = path.read_text().splitlines()
    nodes = {}
    tets = []
    tris = 0
    i = 0
    while i < len(lines):
        if lines[i] == "$Nodes":
            i += 1
            nb_blocks = int(lines[i].split()[0])
            i += 1
            for _ in range(nb_blocks):
                parts = lines[i].split()
                n = int(parts[3])
                i += 1
                tags = [int(lines[i + k]) for k in range(n)]
                i += n
                for k, tag in enumerate(tags):
                    x, y, z = map(float, lines[i + k].split()[:3])
                    nodes[tag] = (x, y, z)
                i += n
        elif lines[i] == "$Elements":
            i += 1
            nb_blocks = int(lines[i].split()[0])
            i += 1
            for _ in range(nb_blocks):
                parts = lines[i].split()
                etype, n = int(parts[2]), int(parts[3])
                i += 1
                for k in range(n):
                    vals = list(map(int, lines[i + k].split()))
                    if etype == 4:
                        tets.append(tuple(vals[1:5]))
                    elif etype == 2:
                        tris += 1
                i += n
        i += 1
    return nodes, tets, tris


def tet_vol(p0, p1, p2, p3):
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx, cy, cz = p3[0] - p0[0], p3[1] - p0[1], p3[2] - p0[2]
    return abs(ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6.0


def mean_edge(p):
    pairs = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))
    return sum(math.dist(p[u], p[v]) for u, v in pairs) / 6.0


def main():
    p = Path("out.msh")
    if not p.is_file():
        print("exists=False")
        sys.exit(1)
    nodes, tets, tris = parse_msh41(p)
    xs = [c[0] for c in nodes.values()]
    ys = [c[1] for c in nodes.values()]
    zs = [c[2] for c in nodes.values()]
    bbox_ok = (
        bool(nodes)
        and abs(min(xs) + 1.0) < 1e-5 and abs(max(xs) - 1.0) < 1e-5
        and abs(min(ys) + 1.0) < 1e-5 and abs(max(ys) - 1.0) < 1e-5
        and abs(min(zs) + 1.0) < 1e-5 and abs(max(zs) - 1.0) < 1e-5
    )
    vol = 0.0
    near_h, far_h = [], []
    for n0, n1, n2, n3 in tets:
        pts = (nodes[n0], nodes[n1], nodes[n2], nodes[n3])
        vol += tet_vol(*pts)
        cx = sum(q[0] for q in pts) * 0.25
        cy = sum(q[1] for q in pts) * 0.25
        cz = sum(q[2] for q in pts) * 0.25
        r = math.sqrt(cx * cx + cy * cy + cz * cz)
        h = mean_edge(pts)
        if abs(r - 0.6) < 0.12:
            near_h.append(h)
        elif abs(r - 0.6) > 0.35:
            far_h.append(h)
    vol_ok = abs(vol - 8.0) < 1e-3
    has_elements = len(tets) > 500 and tris > 100
    refined_near_levelset = (
        bool(near_h) and bool(far_h)
        and (sum(near_h) / len(near_h)) < 0.7 * (sum(far_h) / len(far_h))
    )
    print("exists=True")
    print(f"bbox_ok={bbox_ok}")
    print(f"vol_ok={vol_ok}")
    print(f"has_elements={has_elements}")
    print(f"refined_near_levelset={refined_near_levelset}")


if __name__ == "__main__":
    main()
