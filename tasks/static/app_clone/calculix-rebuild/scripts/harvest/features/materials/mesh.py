"""Small structured hexahedral meshes for the materials cases.

box(nx, ny, nz, lx, ly, lz, etype) returns the *NODE/*ELEMENT/*NSET text for a block
[0,lx]x[0,ly]x[0,lz] meshed with C3D8 / C3D8R / C3D8I / C3D20 / C3D20R elements.
Node sets: NALL, X0, XL, Y0, YL, Z0, ZL, plus single-node sets N000 (origin corner) and
NL00 (x=lx, y=0, z=0) and NLLL (far corner). Element set EALL, plus E1 (first element).
"""


def _fmt(v):
    return f"{v:.6g}"


def box(nx, ny, nz, lx, ly, lz, etype="C3D8"):
    quad = etype.startswith("C3D20")
    r = 2 if quad else 1
    gx, gy, gz = nx * r, ny * r, nz * r
    nid = {}
    coords = []

    def keep(i, j, k):
        if not quad:
            return True
        odd = (i % 2) + (j % 2) + (k % 2)
        return odd <= 1

    n = 0
    for k in range(gz + 1):
        for j in range(gy + 1):
            for i in range(gx + 1):
                if keep(i, j, k):
                    n += 1
                    nid[(i, j, k)] = n
                    coords.append((n, lx * i / gx, ly * j / gy, lz * k / gz))
    out = ["*NODE, NSET=NALL"]
    for c in coords:
        out.append(f"{c[0]},{_fmt(c[1])},{_fmt(c[2])},{_fmt(c[3])}")
    out.append(f"*ELEMENT, TYPE={etype}, ELSET=EALL")
    e = 0
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                e += 1
                I, J, K = i * r, j * r, k * r
                c = [(I, J, K), (I + r, J, K), (I + r, J + r, K), (I, J + r, K),
                     (I, J, K + r), (I + r, J, K + r), (I + r, J + r, K + r), (I, J + r, K + r)]
                nodes = [nid[p] for p in c]
                if quad:
                    m = [(I + 1, J, K), (I + 2, J + 1, K), (I + 1, J + 2, K), (I, J + 1, K),
                         (I + 1, J, K + 2), (I + 2, J + 1, K + 2), (I + 1, J + 2, K + 2), (I, J + 1, K + 2),
                         (I, J, K + 1), (I + 2, J, K + 1), (I + 2, J + 2, K + 1), (I, J + 2, K + 1)]
                    nodes += [nid[p] for p in m]
                lines = [str(e)] + [str(x) for x in nodes]
                # max 16 entries per line; continuation lines end with a comma
                txt = ",".join(lines[:16])
                if len(lines) > 16:
                    txt += ",\n" + ",".join(lines[16:])
                out.append(txt)

    def nset(name, pred):
        ids = [nid[p] for p in sorted(nid, key=lambda q: nid[q]) if pred(*p)]
        out.append(f"*NSET, NSET={name}")
        for a in range(0, len(ids), 10):
            out.append(",".join(str(x) for x in ids[a:a + 10]) + ",")

    nset("X0", lambda i, j, k: i == 0)
    nset("XL", lambda i, j, k: i == gx)
    nset("Y0", lambda i, j, k: j == 0)
    nset("YL", lambda i, j, k: j == gy)
    nset("Z0", lambda i, j, k: k == 0)
    nset("ZL", lambda i, j, k: k == gz)
    nset("N000", lambda i, j, k: (i, j, k) == (0, 0, 0))
    nset("NL00", lambda i, j, k: (i, j, k) == (gx, 0, 0))
    nset("NLLL", lambda i, j, k: (i, j, k) == (gx, gy, gz))
    out.append("*ELSET, ELSET=E1\n1,")
    return "\n".join(out) + "\n", coords, e
