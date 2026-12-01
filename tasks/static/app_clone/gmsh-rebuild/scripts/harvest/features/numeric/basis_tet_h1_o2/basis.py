"""Basis functions, orientations and keys for one element family and one group of function
spaces: python3 basis.py FAMILY GROUP MESHORDER."""
import sys, gmsh
from _h import call, start
from _m import build, FAMS

fam, group, morder = sys.argv[1], sys.argv[2], int(sys.argv[3])
start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
m = gmsh.model.mesh
et = build(fam, morder)
gmsh.option.setNumber("General.Terminal", 1)
print("element type", et, m.getElementProperties(et))
tags, _ = m.getElementsByType(et)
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
        r = call("basis", m.getBasisFunctions, et, pts, fs)
    call("basisAllGauss3", m.getBasisFunctions, et, ip, fs, [0])
    if nori:
        call("basisOri0", m.getBasisFunctions, et, pts, fs, [0])
        call("basisOriLast", m.getBasisFunctions, et, pts, fs, [nori - 1])
        if nori > 1:
            call("basisOriPair", m.getBasisFunctions, et, pts, fs, [nori - 1, 0])
        call("basisOriTooBig", m.getBasisFunctions, et, pts, fs, [nori])
        call("basisOriNeg", m.getBasisFunctions, et, pts, fs, [-1])
        # duplicate wanted orientations ([0, 0]) make the gold abort (double free)
    call("basisNoPts", m.getBasisFunctions, et, [], fs)
    call("orient", m.getBasisFunctionsOrientation, et, fs)
    call("orientTask", m.getBasisFunctionsOrientation, et, fs, -1, 1, 2)
    call("orientElem", m.getBasisFunctionsOrientationForElement, e0, fs)
    call("orientElemBad", m.getBasisFunctionsOrientationForElement, 999999, fs)
    call("nbKeys", m.getNumberOfKeys, et, fs)
    k = call("keys", m.getKeys, et, fs)
    call("keysNoCoord", m.getKeys, et, fs, -1, False)
    call("keysElem", m.getKeysForElement, e0, fs)
    call("keysElemNoCoord", m.getKeysForElement, e0, fs, False)
    if k is not None and len(k[0]):
        call("keysInfo", m.getKeysInformation, k[0], k[1], et, fs)
        call("keysInfoMismatch", m.getKeysInformation, k[0][:1], k[1][:2], et, fs)
call("basisBadType", m.getBasisFunctions, 999, pts, spaces[0])
call("orientBadType", m.getBasisFunctionsOrientation, 999, spaces[0])
call("keysBadType", m.getKeys, 999, spaces[0])
call("nbKeysBadType", m.getNumberOfKeys, 999, spaces[0])
call("nbOrientBadType", m.getNumberOfOrientations, 999, spaces[0])
gmsh.finalize()
