"""Basis functions, orientations and keys for one element family and one group of function
spaces: python3 basis.py FAMILY GROUP MESHORDER."""
import math
import sys
import gmsh
from _h import call, start
from _m import build

fam, group, morder = sys.argv[1], sys.argv[2], int(sys.argv[3])
start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
m = gmsh.model.mesh
et = build(fam, morder)
gmsh.option.setNumber("General.Terminal", 1)
print("element type", et, m.getElementProperties(et))
tags, _ = m.getElementsByType(et)
n_el = len(tags)
e0 = int(tags[0])
if group == "lag":
    spaces = ["Lagrange", "GradLagrange", "IsoParametric", "GradIsoParametric", "None", ""] + \
             [f"Lagrange{o}" for o in range(1, 6)] + [f"GradLagrange{o}" for o in range(1, 6)]
elif group == "h1":
    spaces = [f"H1Legendre{o}" for o in range(1, 6)] + [f"GradH1Legendre{o}" for o in range(1, 6)]   # order 0 throws inside the gold
elif group == "hcurl":
    spaces = [f"HcurlLegendre{o}" for o in range(0, 5)] + [f"CurlHcurlLegendre{o}" for o in range(0, 5)]
else:
    spaces = ["Foo", "Legendre3", "H1Lagrange2", "HdivLegendre1", "lagrange"]
ip, w = m.getIntegrationPoints(et, "Gauss3")
pts = list(ip[:6]) if len(ip) >= 6 else list(ip)   # two points
for fs in spaces:
    print("=====", fs, flush=True)
    if fam == "hex" and group in ("h1", "hcurl"):
        # getNumberOfOrientations reads past its factorial table for 8-node elements in the
        # gold (garbage result); hexahedra have 8! = 40320 orientations
        nori = 40320 if "Legendre" in fs else None
    else:
        nori = call("nbOrient", m.getNumberOfOrientations, et, fs)
    if nori is None or nori <= 48:   # all orientations: hexahedra have far too many
        call("basis", m.getBasisFunctions, et, pts, fs)
    call("basisAllGauss3", m.getBasisFunctions, et, ip, fs, [0])
    if nori:
        call("basisOri0", m.getBasisFunctions, et, pts, fs, [0])
        if nori > 1:
            call("basisOri1", m.getBasisFunctions, et, pts, fs, [1])
    ori_all = None
    try:
        ori_all = m.getBasisFunctionsOrientation(et, fs)
        ok_o = len(ori_all) == n_el and all(int(v) >= 0 for v in ori_all)
        print(f"orient: {'ok' if ok_o else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"orient: ERROR {str(ex)[:200]}", flush=True)
    try:
        ori_t = m.getBasisFunctionsOrientation(et, fs, -1, 1, 2)
        ok_ot = 0 <= len(ori_t) <= n_el and all(int(v) >= 0 for v in ori_t)
        print(f"orientTask: {'ok' if ok_ot else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"orientTask: ERROR {str(ex)[:200]}", flush=True)
    try:
        ori_e = m.getBasisFunctionsOrientationForElement(e0, fs)
        ok_oe = int(ori_e) >= 0 and (ori_all is None or int(ori_e) == int(ori_all[0]))
        print(f"orientElem: {'ok' if ok_oe else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"orientElem: ERROR {str(ex)[:200]}", flush=True)
    call("orientElemBad", m.getBasisFunctionsOrientationForElement, 999999, fs)
    nb_k = call("nbKeys", m.getNumberOfKeys, et, fs)
    k = None
    try:
        k = m.getKeys(et, fs)
        ok_k = (
            len(k[0]) == len(k[1])
            and (nb_k is None or len(k[0]) == n_el * int(nb_k))
            and len(k[2]) == 3 * len(k[0])
            and all(math.isfinite(float(c)) for c in k[2])
        )
        print(f"keys: {'ok' if ok_k else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"keys: ERROR {str(ex)[:200]}", flush=True)
    try:
        knc = m.getKeys(et, fs, -1, False)
        ok_knc = len(knc[0]) == len(knc[1]) and len(knc[2]) == 0 and (k is None or len(knc[0]) == len(k[0]))
        print(f"keysNoCoord: {'ok' if ok_knc else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"keysNoCoord: ERROR {str(ex)[:200]}", flush=True)
    try:
        ke = m.getKeysForElement(e0, fs)
        ok_ke = (
            len(ke[0]) == len(ke[1])
            and (nb_k is None or len(ke[0]) == int(nb_k))
            and len(ke[2]) == 3 * len(ke[0])
            and all(math.isfinite(float(c)) for c in ke[2])
        )
        print(f"keysElem: {'ok' if ok_ke else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"keysElem: ERROR {str(ex)[:200]}", flush=True)
    try:
        kenc = m.getKeysForElement(e0, fs, False)
        ok_kenc = len(kenc[0]) == len(kenc[1]) and len(kenc[2]) == 0 and (nb_k is None or len(kenc[0]) == int(nb_k))
        print(f"keysElemNoCoord: {'ok' if ok_kenc else 'FAIL'}", flush=True)
    except Exception as ex:
        print(f"keysElemNoCoord: ERROR {str(ex)[:200]}", flush=True)
    if k is not None and len(k[0]):
        try:
            info = m.getKeysInformation(k[0], k[1], et, fs)
            ok_i = len(info) == len(k[0]) and all(int(ft) in (0, 1, 2, 3) and int(fo) >= 0 for ft, fo in info)
            print(f"keysInfo: {'ok' if ok_i else 'FAIL'}", flush=True)
        except Exception as ex:
            print(f"keysInfo: ERROR {str(ex)[:200]}", flush=True)
        call("keysInfoMismatch", m.getKeysInformation, k[0][:1], k[1][:2], et, fs)
call("basisBadType", m.getBasisFunctions, 999, pts, spaces[0])
call("orientBadType", m.getBasisFunctionsOrientation, 999, spaces[0])
call("keysBadType", m.getKeys, 999, spaces[0])
call("nbKeysBadType", m.getNumberOfKeys, 999, spaces[0])
call("nbOrientBadType", m.getNumberOfOrientations, 999, spaces[0])
gmsh.finalize()
