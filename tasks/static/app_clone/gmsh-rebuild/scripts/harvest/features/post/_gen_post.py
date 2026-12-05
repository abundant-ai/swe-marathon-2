#!/usr/bin/env python3
"""Generate the hand-written `post` feature cases (harvest round 3) into this folder.

  python3 _gen_post.py            (rewrites every case folder next to this script)

Post-processing data and drawing: list views of every element type (first and second order,
scalar/vector/tensor, strings, time steps, interpolation schemes), every view file format,
mesh-based views (NodeData/ElementData/ElementNodeData, steps, partitions, MED), adaptive
visualisation, probing, plugins with non-default options, and drawing (GUI cases printing PNG
and gl2ps vector formats).
"""
import math, shutil
from pathlib import Path

SRC = Path("/private/tmp/claude-501/-Users-adnan-research-swe-marathon-2/637523ee-f7ca-4d7c-9557-1ab3a740f04b/"
           "scratchpad/dl/gmsh-4.15.2-source")   # read-only Gmsh sources (tutorial inputs are copied)

HERE = Path(__file__).resolve().parent
CASES = {}


def case(cid, cmd, text, kind="cli"):
    cid = cid.lower()   # case ids: lowercase letters, digits, "_" and "-"
    assert cid not in CASES and all(c.isdigit() or c in "abcdefghijklmnopqrstuvwxyz_-" for c in cid), cid
    CASES[cid] = (cmd, text, kind)


def geo(cid, body, kind="cli", extra=None):
    """A .geo case; cli cases are parsed and exit, gui cases must end with Exit."""
    if kind == "gui":   # messages to stdout too (the GUI console is not captured)
        body = "General.Terminal = 1;\n" + body
    text = {"case.geo": body}
    text.update(extra or {})
    cmd = "$GMSH case.geo -nopopup -parse_and_exit" if kind == "cli" else "$GMSH case.geo"
    case(cid, cmd, text, kind)


def py(cid, body, kind="py", extra=None):
    text = {"case.py": "import gmsh, sys, math\n" + body}
    text.update(extra or {})
    case(cid, "python3 case.py", text, kind)


# ---------------------------------------------------------------- list-view data
def mid(*ps):
    return tuple(sum(c) / len(ps) for c in zip(*ps))


REF = {
    "P": [(0, 0, 0)],
    "L": [(0, 0, 0), (1, 0, 0)],
    "T": [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
    "Q": [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
    "S": [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)],
    "H": [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)],
    "I": [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1)],
    "Y": [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0.5, 0.5, 1)],
}
# second-order nodes (Gmsh node ordering): edges then faces then interior
HO = {
    "L": [[(0, 1)]],
    "T": [[(0, 1)], [(1, 2)], [(2, 0)]],
    "Q": [[(0, 1)], [(1, 2)], [(2, 3)], [(3, 0)], [(0, 1, 2, 3)]],
    "S": [[(0, 1)], [(1, 2)], [(2, 0)], [(3, 0)], [(3, 2)], [(3, 1)]],
    "H": [[(0, 1)], [(0, 3)], [(0, 4)], [(1, 2)], [(1, 5)], [(2, 3)], [(2, 6)], [(3, 7)], [(4, 5)], [(4, 7)],
          [(5, 6)], [(6, 7)], [(0, 1, 2, 3)], [(0, 1, 5, 4)], [(0, 3, 7, 4)], [(1, 2, 6, 5)], [(2, 3, 7, 6)],
          [(4, 5, 6, 7)], [(0, 1, 2, 3, 4, 5, 6, 7)]],
    "I": [[(0, 1)], [(0, 2)], [(0, 3)], [(1, 2)], [(1, 4)], [(2, 5)], [(3, 4)], [(3, 5)], [(4, 5)],
          [(0, 1, 4, 3)], [(0, 2, 5, 3)], [(1, 2, 5, 4)]],
    "Y": [[(0, 1)], [(0, 3)], [(0, 4)], [(1, 2)], [(1, 4)], [(2, 3)], [(2, 4)], [(3, 4)], [(0, 1, 2, 3)]],
}
DIM = {"P": 0, "L": 1, "T": 2, "Q": 2, "S": 3, "H": 3, "I": 3, "Y": 3}


def ref_nodes(g, order=1):
    n = list(REF[g])
    if order == 2:
        for (idx,) in HO[g]:
            n.append(mid(*[REF[g][i] for i in idx]))
    return n


def fs(x, y, z, t=0):
    return math.sin(1.3 * x + 0.2 * t) + 0.5 * y * y - 0.7 * z + 0.3 * x * y + t


def fv(x, y, z, t=0):
    return (y - 0.2 * z + 0.1 * t, -x + 0.3 * t, 0.5 * z + 0.25 * x * y)


def ft(x, y, z, t=0):
    a, b, c = 1 + x, 0.3 * y + 0.1 * t, 0.5 + z * z
    d, e, f = 0.2 * x * y, 0.1 + 0.05 * z, -0.3 * x
    return (a, d, e, d, b, f, e, f, c)


def num(v):
    s = "%.6g" % v
    return "0" if s == "-0" else s


def element(kind, g, off=(0, 0, 0), order=1, steps=1, skew=0.0, scale=1.0):
    """One list element as parsed text, kind in S/V/T, g in P/L/T/Q/S/H/I/Y."""
    nodes = [(off[0] + scale * (x + skew * y), off[1] + scale * y, off[2] + scale * z)
             for x, y, z in ref_nodes(g, order)]
    coords = ",".join(num(c) for p in nodes for c in p)
    vals = []
    for t in range(steps):
        for p in nodes:
            vals += [fs(*p, t)] if kind == "S" else (list(fv(*p, t)) if kind == "V" else list(ft(*p, t)))
    tag = kind + g + ("2" if order == 2 else "")
    return f"{tag}({coords}){{{','.join(num(v) for v in vals)}}};"


def elements(kind, geoms="PLTQSHIY", order=1, steps=1, n=2, row=0.0, spacing=1.6):
    out = []
    for gi, g in enumerate(geoms):
        if order == 2 and g == "P":
            continue
        for k in range(n):
            out.append(element(kind, g, (gi * spacing, row + k * spacing, 0), order, steps, skew=0.15 * k))
    return out


def view(name, items, times=None, strings=False, extra=""):
    body = "\n".join(items)
    if times:
        body += "\nTIME{" + ",".join(num(t) for t in times) + "};"
    if strings:
        body += ('\nT2(10,15,0){"top-left text"};\nT2(-10,-15,0){"bottom-right", "second line"};'
                 '\nT2(100000,40,%d){"centered 18pt"};\nT3(1,1,1,0){"3D label"};'
                 '\nT3(2,0,0.5,%d){"3D right aligned", "step 2"};' % (18 + (7 << 16), 14 + (1 << 8) + (2 << 16)))
    body += extra
    return f'View "{name}" {{\n{body}\n}};\n'


SAVE_ALL = ('For i In {0:PostProcessing.NbViews-1}\n'
            '  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);\n'
            '  Save View[i] Sprintf("out_%g.pos", i);\nEndFor\n')

PRINT = 'Draw;\nPrint "{n}.png";\n'
PRINTV = 'Draw;\nPrint "{n}.png";\nPrint "{n}.svg";\n'


def prints(names, vector=True):
    return "".join((PRINTV if vector else PRINT).format(n=n) for n in names)


# ---------------------------------------------------------------- 1. list views: I/O
def gen_list_io():
    all24 = (elements("S", steps=2) + elements("V", steps=2, row=4) + elements("T", steps=2, row=8))
    v_all = view("all24", all24, times=[0.5, 1.5], strings=True)
    fmts = {  # name: (option string, file name)
        "parsed": ("", "o.pos"), "binary": ("PostProcessing.Binary = 1;", "o.pos"),
        "ascii": ("PostProcessing.Format = 0;", "o.pos"),
        "txt": ("", "o.txt"), "stl": ("", "o.stl"),
        "msh22": ("Mesh.MshFileVersion = 2.2;", "o.msh"), "msh41": ("Mesh.MshFileVersion = 4.1;", "o.msh"),
        "msh_nodedata": ("PostProcessing.ForceNodeData = 1;", "o.msh"),
        "msh_eledata": ("PostProcessing.ForceElementData = 1;", "o.msh"),
        "msh_nomesh": ("PostProcessing.SaveMesh = 0;", "o.msh"),
        "med": ("", "o.med"),
    }
    for k, (opt, fn) in fmts.items():
        body = v_all + opt + f'\nSave View[0] "{fn}";\n'
        if fn.endswith((".pos", ".msh", ".med")):
            body += f'Delete View[0];\nMerge "{fn}";\nPostProcessing.Binary = 0; PostProcessing.Format = 10;\n' + SAVE_ALL
        geo(f"list_all24_save_{k}", body)
    # append mode and multiple views in one file, read back
    body = (view("first", elements("S", "TQ")) + view("second", elements("V", "SH", steps=3), times=[0, 1, 2]) +
            'PostProcessing.Format = 0;\nSave View[0] "multi.pos";\nSave View[1] "multi.pos";\n'
            'PostProcessing.Binary = 1; PostProcessing.Format = 1;\nSave View[1] "bin.pos";\n'
            'Delete View[1]; Delete View[0];\nMerge "multi.pos";\nMerge "bin.pos";\n'
            'PostProcessing.Binary = 0; PostProcessing.Format = 10;\n' + SAVE_ALL)
    geo("list_multiview_ascii_binary_roundtrip", body)
    # second-order list elements in every format
    # (second-order pyramids SY2/VY2/TY2 crash the gold: left out)
    ho = (elements("S", "LTQSHI", order=2, n=1) + elements("V", "LTQSHI", order=2, n=1, row=2) +
          elements("T", "TQS", order=2, n=1, row=4))
    for k, (opt, fn) in {"parsed_error": ("", "o.pos"), "binary_error": ("PostProcessing.Binary = 1;", "o.pos"),
                         "msh": ("", "o.msh"), "msh_bin": ("Mesh.Binary = 1;", "o.msh"),
                         "msh_interp0": ("PostProcessing.SaveInterpolationMatrices = 0;", "o.msh"),
                         "msh_nodedata": ("PostProcessing.ForceNodeData = 1;", "o.msh"),
                         "msh_nomesh": ("PostProcessing.SaveMesh = 0;", "o.msh")}.items():
        body = view("order2", ho, times=[0]) + opt + f'\nSave View[0] "{fn}";\n'
        if fn.endswith((".pos", ".msh")):
            body += (f'Delete View[0];\nMerge "{fn}";\nPostProcessing.Binary = 0; Mesh.Binary = 0;\n'
                     'Printf("views %g", PostProcessing.NbViews);\n'
                     'For i In {0:PostProcessing.NbViews-1}\n  Save View[i] Sprintf("back_%g.msh", i);\nEndFor\n')
        geo(f"list_order2_save_{k}", body)
    # strings only, empty views, combine, time-step operations
    body = (view("strings", [], strings=True) +
            'Save View[0] "s.pos";\nPostProcessing.Format = 0;\nSave View[0] "s_ascii.pos";\n'
            'PostProcessing.Binary = 1;\nSave View[0] "s_bin.pos";\nDelete View[0];\n'
            'Merge "s_ascii.pos";\nMerge "s_bin.pos";\nPostProcessing.Binary = 0; PostProcessing.Format = 10;\n' + SAVE_ALL)
    geo("list_strings_only_formats", body)
    body = (view("a", elements("S", "TQSH", steps=1)) + view("a", elements("S", "TQSH", steps=1, row=3)) +
            view("b", elements("V", "LTS", steps=2)) + view("b", elements("V", "LTS", steps=2)) +
            'Combine ElementsByViewName;\nCombine TimeSteps;\n' + SAVE_ALL)
    geo("list_combine_elements_then_time", body)
    body = (view("a", elements("T", "TQSHIY", steps=1)) + view("b", elements("T", "TQSHIY", steps=1)) +
            view("c", elements("T", "TQSHIY", steps=1)) + 'Combine TimeSteps;\n' +
            'View[0].TimeStep = 2;\nPrintf("time step %g of %g", View[0].TimeStep, View[0].NbTimeStep);\n' + SAVE_ALL)
    geo("list_tensor_combine_timesteps", body)
    # TIME list, non-uniform steps, NbTimeStep reduction when elements have fewer steps
    items = [element("S", "T", (0, 0, 0), steps=3), element("S", "T", (2, 0, 0), steps=2),
             element("S", "Q", (4, 0, 0), steps=3)]
    geo("list_uneven_timesteps", view("uneven", items, times=[0, 0.1, 0.7]) + SAVE_ALL +
        'For s In {0:View[0].NbTimeStep-1}\n  View[0].TimeStep = s;\n  Printf("step %g min %g max %g", s, View[0].Min, View[0].Max);\nEndFor\n')
    # parsed-view errors
    geo("list_bad_element_type", 'View "bad" {\n  SX(0,0,0){1};\n  ST(0,0,0,1,0,0,0,1,0){1,2,3};\n};\n' + SAVE_ALL)
    geo("list_wrong_value_count", 'View "bad" {\n  ST(0,0,0,1,0,0,0,1,0){1,2};\n  SQ(0,0,0,1,0,0,1,1,0,0,1,0){1,2,3,4,5,6,7};\n};\n' + SAVE_ALL)



# ---------------------------------------------------------------- 2. interpolation schemes, adaptive views
def inv(m):
    n = len(m)
    a = [list(map(float, r)) + [1.0 if i == j else 0.0 for j in range(n)] for i, r in enumerate(m)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(a[r][c]))
        a[c], a[p] = a[p], a[c]
        pv = a[c][c]
        a[c] = [x / pv for x in a[c]]
        for r in range(n):
            if r != c and a[r][c]:
                f = a[r][c]
                a[r] = [x - f * y for x, y in zip(a[r], a[c])]
    return [r[n:] for r in a]


def mono(order, dim, kind="P"):
    """Monomial exponents: total degree <= order (P), or per-direction <= order (Q)."""
    out = []
    rng = range(order + 1)
    for k in (rng if dim == 3 else [0]):
        for j in (rng if dim >= 2 else [0]):
            for i in rng:
                if kind == "P" and i + j + k > order:
                    continue
                out.append((i, j, k))
    return sorted(out, key=lambda e: (sum(e), e[::-1]))


def mat(m):
    return "{" + ",".join("{" + ",".join(num(x) for x in r) + "}" for r in m) + "}"


# reference (parametric) node coordinates of Gmsh first-order elements
PAR = {"L": [(-1, 0, 0), (1, 0, 0)], "T": [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
       "Q": [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)],
       "S": [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)],
       "H": [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)],
       "I": [(0, 0, -1), (1, 0, -1), (0, 1, -1), (0, 0, 1), (1, 0, 1), (0, 1, 1)],
       "Y": [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0), (0, 0, 1)]}
GEO_MONO = {"L": [(0, 0, 0), (1, 0, 0)], "T": [(0, 0, 0), (1, 0, 0), (0, 1, 0)],
            "Q": [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)],
            "S": [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)],
            "H": [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1), (1, 1, 1)],
            "I": [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1)]}


def monomial_view(name, g, order, kind="S", n=2, steps=1, geo_scheme=False, mkind=None):
    """Elements whose values are coefficients of a monomial basis (identity coefficient matrix)."""
    dim = DIM[g]
    ex = mono(order, dim, mkind or ("P" if g in "TSL" else "Q"))
    nc = {"S": 1, "V": 3, "T": 9}[kind]
    items = []
    for k in range(n):
        nodes = [(k * 1.5 + x + 0.1 * k * y, y, z) for x, y, z in REF[g]]
        coords = ",".join(num(c) for p in nodes for c in p)
        vals = []
        for t in range(steps):
            for i, e in enumerate(ex):
                c = math.cos(1.7 * i + k + 0.4 * t) / (1 + sum(e))
                vals += [c * (comp + 1) * (1 - 2 * (comp % 2)) for comp in range(nc)]
        items.append(f"{kind}{g}({coords}){{{','.join(num(v) for v in vals)}}};")
    ident = [[1 if i == j else 0 for j in range(len(ex))] for i in range(len(ex))]
    sch = f"INTERPOLATION_SCHEME {mat(ident)} {mat(ex)}"
    if geo_scheme:
        G = inv([[math.prod(p ** e for p, e in zip(node, m)) for m in GEO_MONO[g]] for node in PAR[g]])
        G = [list(r) for r in zip(*G)]   # f_i = sum_j G[i][j] q_j with f_i(node_k) = delta_ik
        sch += f" {mat(G)} {mat(GEO_MONO[g])}"
    return view(name, items, extra="\n" + sch + ";")


ADAPT_OUT = ('Plugin(MathEval).View = 0;\nPlugin(MathEval).Expression0 = "v0";\n{more}Plugin(MathEval).Run;\n'
             'Printf("adapted: %g elements min %g max %g", View[1].NbTimeStep, View[1].Min, View[1].Max);\n'
             'Save View[1] "adapted_{tag}.pos";\nDelete View[1];\n')


def adapt(level, tol, tag, vec=False):
    more = 'Plugin(MathEval).Expression1 = "v1";\nPlugin(MathEval).Expression2 = "v2";\n' if vec else ""
    return (f'View[0].MaxRecursionLevel = {level};\nView[0].TargetError = {tol};\nView[0].AdaptVisualizationGrid = 1;\n'
            f'Printf("level {level} tol {tol}: min %g max %g", View[0].Min, View[0].Max);\n' +
            ADAPT_OUT.format(more=more, tag=tag))


def gen_adaptive():
    for g in "LTQSHIY":
        for order in ((2, 3) if g == "S" else (3,)):
            body = monomial_view(f"mono{order}{g}", g, order) + 'Save View[0] "scheme.msh";\n'
            for lv, tol in ((0, 1e-4), (1, -1), (3, 1e-3) if g in "LTQ" else (2, 1e-2)):
                body += adapt(lv, tol, f"l{lv}")
            geo(f"adapt_monomial_o{order}_{g}", body)
    for g in "TH":
        body = monomial_view(f"vec{g}", g, 2, kind="V", steps=2) + adapt(2, -1, "s0", vec=True)
        body += 'View[0].TimeStep = 1;\n' + ADAPT_OUT.format(more='Plugin(MathEval).Expression1 = "v1";\nPlugin(MathEval).Expression2 = "v2";\n', tag="s1")
        geo(f"adapt_vector_timestep_{g}", body)
    for g in "Q":
        geo(f"adapt_tensor_{g}", monomial_view(f"ten{g}", g, 2, kind="T") + adapt(2, 1e-3, "t") +
            'Plugin(Eigenvalues).View = 0;\nPlugin(Eigenvalues).Run;\n' + SAVE_ALL)
    for g in "LTH":   # 4-matrix form (geometry interpolation given too)
        geo(f"adapt_geo_scheme_{g}", monomial_view(f"geo{g}", g, 2, geo_scheme=True) + adapt(2, -1, "g") +
            'Save View[0] "scheme.msh";\n')
    # manual's example (first-order quad), second-order list types with built-in schemes
    q = ('View "manual quad" {\nSQ(0,0,0,1,0,0,1,1,0,0,1,0){1,2,3,4};\nINTERPOLATION_SCHEME\n'
         '{{1/4,-1/4, 1/4,-1/4},{1/4, 1/4,-1/4,-1/4},{1/4, 1/4, 1/4, 1/4},{1/4,-1/4,-1/4, 1/4}}\n'
         '{{0, 0, 0},{1, 0, 0},{0, 1, 0},{1, 1, 0}};\n};\n')
    geo("adapt_manual_quad_scheme", q + adapt(3, -1, "q") + 'Save View[0] "q.msh";\n')
    for g in "TSH":
        geo(f"adapt_order2_list_{g}", view(f"o2{g}", elements("S", g, order=2, n=2), times=[0]) + adapt(3, 1e-3, "o2"))
    geo("adapt_order2_list_vector_all", view("o2v", elements("V", "LTQSHI", order=2, n=1)) + adapt(2, -1, "v", vec=True))
    # changing the resolution of an already adapted view, then switching it off
    body = (monomial_view("res", "T", 4) + 'View[0].AdaptVisualizationGrid = 1;\n' +
            "".join(f'View[0].MaxRecursionLevel = {lv};\nView[0].TargetError = {tol};\n'
                    f'Printf("level %g tol %g: max %g", View[0].MaxRecursionLevel, View[0].TargetError, View[0].Max);\n'
                    for lv, tol in ((1, 1e-1), (4, 1e-5), (2, -1), (5, 1e-2))) +
            'View[0].AdaptVisualizationGrid = 0;\nPrintf("off: max %g", View[0].Max);\n')
    geo("adapt_change_resolution", body)
    # plugins applied to adapted data
    for plug in ["CutPlane", "Isosurface", "Gradient", "Integrate", "MinMax"]:
        body = (monomial_view("p", "S" if plug in ("CutPlane", "Isosurface", "CutGrid") else "T", 3, steps=2) +
                'View[0].MaxRecursionLevel = 2;\nView[0].TargetError = -1;\nView[0].AdaptVisualizationGrid = 1;\n'
                f'Plugin({plug}).View = 0;\n' +
                ('Plugin(Isosurface).Value = 0.2;\n' if plug == "Isosurface" else "") +
                ('Plugin(CutPlane).A = 0; Plugin(CutPlane).C = 1; Plugin(CutPlane).D = -0.3;\n' if plug == "CutPlane" else "") +
                f'Plugin({plug}).Run;\n' + SAVE_ALL)
        geo(f"adapt_plugin_{plug}", body)


# ---------------------------------------------------------------- 3. mesh-based (GModel) views: API, MSH, MED
PYLIB = '''
REF = %r
HO = %r
DIM = %r
TYPES = {1: {"P": 15, "L": 1, "T": 2, "Q": 3, "S": 4, "H": 5, "I": 6, "Y": 7},
         2: {"L": 8, "T": 9, "Q": 10, "S": 11, "H": 12, "I": 13, "Y": 14}}


def nodes_of(g, order):
    n = list(REF[g])
    if order == 2:
        for (idx,) in HO[g]:
            n.append(tuple(sum(REF[g][i][c] for i in idx) / len(idx) for c in range(3)))
    return n


def build(geoms="PLTQSHIY", order=1, copies=2, name="mixed"):
    """A discrete model with `copies` elements of each type, one entity per type."""
    gmsh.model.add(name)
    nt, et = 1, 1
    for gi, g in enumerate(geoms):
        if order == 2 and g == "P":
            continue
        ent = gmsh.model.addDiscreteEntity(DIM[g])
        ntags, coords, etags, conn = [], [], [], []
        for k in range(copies):
            for (x, y, z) in nodes_of(g, order):
                ntags.append(nt); coords += [gi * 1.6 + x + 0.15 * k * y, k * 1.6 + y, z]; conn.append(nt); nt += 1
            etags.append(et); et += 1
        gmsh.model.mesh.addNodes(DIM[g], ent, ntags, coords)
        gmsh.model.mesh.addElementsByType(ent, TYPES[order][g], etags, conn)
    return nt - 1, et - 1


def fs(x, y, z, t=0):
    return math.sin(1.3 * x + 0.2 * t) + 0.5 * y * y - 0.7 * z + 0.3 * x * y + t


def fv(x, y, z, t=0):
    return [y - 0.2 * z + 0.1 * t, -x + 0.3 * t, 0.5 * z + 0.25 * x * y]


def ft(x, y, z, t=0):
    a, b, c = 1 + x, 0.3 * y + 0.1 * t, 0.5 + z * z
    d, e, f = 0.2 * x * y, 0.1 + 0.05 * z, -0.3 * x
    return [a, d, e, d, b, f, e, f, c]


F = {1: lambda x, y, z, t: [fs(x, y, z, t)], 3: fv, 9: ft}


def node_data(nc, t):
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    return list(tags), [F[nc](xyz[3*i], xyz[3*i+1], xyz[3*i+2], t) for i in range(len(tags))]


def elem_data(nc, t):
    tags, out = [], []
    for ty in gmsh.model.mesh.getElementTypes():
        et, nt = gmsh.model.mesh.getElementsByType(ty)
        for e in et:
            _, en, _, _ = gmsh.model.mesh.getElement(e)
            c = [sum(gmsh.model.mesh.getNode(n)[0][i] for n in en) / len(en) for i in range(3)]
            tags.append(e); out.append(F[nc](*c, t))
    return tags, out


def elem_node_data(nc, t):
    tags, out = [], []
    for ty in gmsh.model.mesh.getElementTypes():
        et, nt = gmsh.model.mesh.getElementsByType(ty)
        for e in et:
            _, en, _, _ = gmsh.model.mesh.getElement(e)
            v = []
            for n in en:
                v += F[nc](*gmsh.model.mesh.getNode(n)[0], t)
            tags.append(e); out.append(v)
    return tags, out


def r(v):
    return "%%.6g" %% v if abs(v) > 1e-12 else "0"


def summary(tag):
    for s in range(int(gmsh.view.option.getNumber(tag, "NbTimeStep"))):
        try:
            dt, tags, data, time, nc = gmsh.view.getModelData(tag, s)
        except Exception as e:
            print("step", s, "error", e); continue
        print("step", s, dt, "time", r(time), "comps", nc, "n", len(tags),
              "sum", r(sum(sum(d) for d in data)), "first", [r(x) for x in (data[0] if len(data) else [])][:9])


def dump_list(tag, adaptive=False):
    types, nums, data = gmsh.view.getListData(tag, returnAdaptive=adaptive)
    for ty, n, d in zip(types, nums, data):
        print("list", ty, n, len(d), r(sum(d)), r(min(d)), r(max(d)))
''' % (REF, HO, DIM)


def apy(cid, body, kind="py", extra=None):
    py(cid, PYLIB + "\ngmsh.initialize(sys.argv)\ngmsh.option.setNumber('General.Terminal', 1)\n" + body +
       "\ngmsh.finalize()\n" + ("import os\nfor f in os.listdir('.'):   # MED (HDF5) files differ from run to run\n"
                                 "    if f.endswith('.med'):\n        os.remove(f)\n" if ".med" in body else ""), kind, extra)


def gen_model():
    for dt, nc, fn in (("NodeData", 1, "node_data"), ("NodeData", 3, "node_data"), ("ElementData", 1, "elem_data"),
                       ("ElementData", 9, "elem_data"), ("ElementNodeData", 1, "elem_node_data"),
                       ("ElementNodeData", 3, "elem_node_data")):
        for ver, binary in (((2.2, 0), (4.1, 1)) if nc != 3 else ((2.2, 1), (4.1, 0))):
            body = f"""build()
v = gmsh.view.add("{dt}{nc}")
for t in range(3):
    tags, data = {fn}({nc}, t)
    gmsh.view.addModelData(v, t, "", "{dt}", tags, data, time=0.5 * t, numComponents={nc})
summary(v)
gmsh.option.setNumber("Mesh.MshFileVersion", {ver})
gmsh.option.setNumber("Mesh.Binary", {binary})
gmsh.view.write(v, "view.msh")
gmsh.option.setNumber("PostProcessing.SaveMesh", 0)
gmsh.view.write(v, "data_only.msh")
gmsh.option.setNumber("PostProcessing.SaveMesh", 1)
gmsh.clear()
gmsh.open("view.msh")
v2 = gmsh.view.getTags()[0]
summary(v2)
gmsh.merge("data_only.msh")
print("views", gmsh.view.getTags())
gmsh.option.setNumber("Mesh.Binary", 0)
gmsh.view.write(gmsh.view.getTags()[-1], "back.pos")
gmsh.view.write(gmsh.view.getTags()[-1], "back.txt")
"""
            apy(f"model_{dt.lower()}{nc}_msh{str(ver).replace('.', '')}{'bin' if binary else ''}", body)
    # MED: node fields with 1/3/9 components (one step: writing several steps fails in the gold's MED
    # library), element-based data (error), several steps (error)
    for dt, nc, fn, ns in (("NodeData", 1, "node_data", 1), ("NodeData", 3, "node_data", 1),
                           ("NodeData", 9, "node_data", 1), ("ElementData", 1, "elem_data", 1),
                           ("NodeData", 1, "node_data", 2)):
        body = f"""build("LTQSHIY")
v = gmsh.view.add("f{dt}{nc}")
for t in range({ns}):
    tags, data = {fn}({nc}, t)
    gmsh.view.addModelData(v, t, "", "{dt}", tags, data, time=0.25 + t, numComponents={nc})
gmsh.write("mesh.med")
try:
    gmsh.view.write(v, "view.med")
except Exception as e:
    print("error:", e)
gmsh.clear()
gmsh.open("view.med" if {ns} == 1 and "{dt}" == "NodeData" else "mesh.med")
print("views", gmsh.view.getTags())
for t in gmsh.view.getTags():
    summary(t)
    gmsh.view.write(t, "back_%d.msh" % t)
gmsh.write("back_mesh.msh")
"""
        apy(f"model_med_{dt.lower()}{nc}" + ("_steps" if ns > 1 else ""), body)
    body = """build("TQS")
for name, nc in (("pressure", 1), ("velocity", 3)):
    v = gmsh.view.add(name)
    tags, data = node_data(nc, 0)
    gmsh.view.addModelData(v, 0, "", "NodeData", tags, data, time=0.5, numComponents=nc)
    gmsh.view.write(v, "two.med", append=(name == "velocity"))
gmsh.clear()
gmsh.merge("two.med")
for t in gmsh.view.getTags():
    print(t, gmsh.view.option.getString(t, "Name"))
    summary(t)
gmsh.merge("two.med")
print(gmsh.view.getTags())
"""
    apy("model_med_two_fields_append", body)
    # partitions
    body = """build("TQSH")
v = gmsh.view.add("parts")
tags, data = node_data(1, 0)
h = len(tags) // 2
for t in range(2):
    tags, data = node_data(1, t)
    gmsh.view.addModelData(v, t, "", "NodeData", tags[:h], data[:h], time=t, partition=0)
    gmsh.view.addModelData(v, t, "", "NodeData", tags[h:], data[h:], time=t, partition=1)
summary(v)
for ver in (2.2, 4.1):
    gmsh.option.setNumber("Mesh.MshFileVersion", ver)
    gmsh.view.write(v, "parts%g.msh" % ver)
gmsh.view.write(v, "parts.pos")
gmsh.clear()
gmsh.open("parts2.2.msh")
for t in gmsh.view.getTags():
    summary(t)
"""
    apy("model_nodedata_partitions", body)
    body = """build("TQ")
v = gmsh.view.add("eparts")
tags, data = elem_data(3, 0)
for i, (tg, d) in enumerate(zip(tags, data)):
    gmsh.view.addModelData(v, 0, "", "ElementData", [tg], [d], numComponents=3, partition=i % 3)
gmsh.view.write(v, "eparts.msh")
gmsh.clear()
gmsh.open("eparts.msh")
summary(gmsh.view.getTags()[0])
"""
    apy("model_elementdata_partitions", body)
    # homogeneous data, getHomogeneousModelData, view type change warning, errors
    body = """build("TQSH")
v = gmsh.view.add("hom")
tags, xyz, _ = gmsh.model.mesh.getNodes()
data = [fs(xyz[3*i], xyz[3*i+1], xyz[3*i+2]) for i in range(len(tags))]
gmsh.view.addHomogeneousModelData(v, 0, "", "NodeData", tags, data)
gmsh.view.addHomogeneousModelData(v, 1, "", "NodeData", tags, [2 * d for d in data], time=1.0)
dt, tg, d, time, nc = gmsh.view.getHomogeneousModelData(v, 1)
print(dt, len(tg), r(sum(d)), r(time), nc)
etags, edata = elem_data(1, 0)
gmsh.view.addModelData(v, 0, "", "ElementData", etags, edata)   # changes the view type
summary(v)
for args in ((v, 0, "", "Bogus", etags, edata), (v, 0, "nomodel", "NodeData", etags, edata)):
    try:
        gmsh.view.addModelData(*args)
    except Exception as e:
        print("error:", e)
try:
    gmsh.view.getListData(v)
except Exception as e:
    print("error:", e)
w = gmsh.view.add("list")
gmsh.view.addListData(w, "ST", 1, [0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 2, 3])
gmsh.view.write(v, "hom.msh")
gmsh.view.write(w, "list.msh")
"""
    apy("model_homogeneous_and_errors", body)
    body = """build("LTQ")
v = gmsh.view.add("gauss")
etags, _ = elem_data(1, 0)
gmsh.view.addModelData(v, 0, "", "GaussPointData", etags, [[1.0 + i, 2.0 + i, 3.0 - i] for i in range(len(etags))])
summary(v)
gmsh.view.write(v, "gauss.msh")
b = gmsh.view.add("beam")
lt, _ = gmsh.model.mesh.getElementsByType(1)
gmsh.view.addModelData(b, 0, "", "Beam", list(lt), [[1.0, 2.0, 3.0, 4.0, 5.0, 6.0]] * len(lt))
summary(b)
gmsh.view.write(b, "beam.msh")
"""
    apy("model_gausspoint_beam", body)
    # high-order meshes: isoparametric interpolation, adaptive visualisation of model data
    for g in "TQSHIY":
        body = f"""build("{g}", order=2, copies=2)
v = gmsh.view.add("ho{g}")
tags, data = node_data(1, 0)
gmsh.view.addModelData(v, 0, "", "NodeData", tags, data)
w = gmsh.view.add("hov{g}")
tags, data = elem_node_data(3, 0)
gmsh.view.addModelData(w, 0, "", "ElementNodeData", tags, data, numComponents=3)
for t in (v, w):
    gmsh.view.option.setNumber(t, "MaxRecursionLevel", 2)
    gmsh.view.option.setNumber(t, "TargetError", -1)
    gmsh.view.option.setNumber(t, "AdaptVisualizationGrid", 1)
    dump_list(t, adaptive=True)
    print("min/max", r(gmsh.view.option.getNumber(t, "Min")), r(gmsh.view.option.getNumber(t, "Max")))
    gmsh.view.option.setNumber(t, "MaxRecursionLevel", 1)
    dump_list(t, adaptive=True)
gmsh.view.write(v, "ho.msh")
"""
        apy(f"model_highorder_adapt_{g}", body)
    apy("model_highorder_elementdata_adapt", """build("TQS", order=2)
v = gmsh.view.add("hoe")
tags, data = elem_data(1, 0)
gmsh.view.addModelData(v, 0, "", "ElementData", tags, data)
gmsh.view.option.setNumber(v, "MaxRecursionLevel", 2)
gmsh.view.option.setNumber(v, "AdaptVisualizationGrid", 1)
dump_list(v, adaptive=True)
""")
    # list data through the API, with interpolation matrices (incl. geometric ones)
    apy("api_list_interpolation_matrices", """t = gmsh.view.add("sl2")
gmsh.view.setInterpolationMatrices(t, "Line", 3, [0, -0.5, 0.5, 0, 0.5, 0.5, 1, 0, -1], [0, 0, 0, 1, 0, 0, 2, 0, 0])
gmsh.view.addListData(t, "SL", 2, [-2, 3, -1, 9, 14, 12.5, 0, 0, 0, 1, 3.5, -1,
                                   3, 5, 5, 12.5, 11, 9, 0, 0, 0, -1, 2, 0.5])
q = gmsh.view.add("q2geo")
F = [0, 0, 0.25, 0, 0, -0.25, -0.25, 0, 0.25, 0, 0, 0.25, 0, 0, -0.25, 0.25, 0, -0.25,
     0, 0, 0.25, 0, 0, 0.25, 0.25, 0, 0.25, 0, 0, 0.25, 0, 0, 0.25, -0.25, 0, -0.25,
     0, 0, -0.5, 0.5, 0, 0.5, 0, -0.5, 0, 0, 0.5, -0.5, 0, 0.5, 0, -0.5, 0, 0,
     0, 0, -0.5, 0.5, 0, -0.5, 0, 0.5, 0, 0, 0.5, -0.5, 0, -0.5, 0, 0.5, 0, 0, 1, -1, 1, -1, 0, 0, 0, 0, 0]
Pm = [0, 0, 0, 2, 0, 0, 2, 2, 0, 0, 2, 0, 1, 0, 0, 2, 1, 0, 1, 2, 0, 0, 1, 0, 1, 1, 0]
gmsh.view.setInterpolationMatrices(q, "Quadrangle", 9, F, Pm, 9, F, Pm)
gmsh.view.addListData(q, "SQ", 1, [0, 1, 1, 0, 0.5, 1.1, 0.5, -0.1, 0.5,
                                   0, 0, 1, 1, -0.1, 0.5, 1.1, 0.5, 0.5,
                                   0, 0, 0, 0, 0, 0, 0, 0, 0,
                                   1, 1, 1, 1, 3, 3, 3, 3, -3])
try:
    gmsh.view.setInterpolationMatrices(q, "Bogus", 1, [1], [0, 0, 0])
except Exception as e:
    print("error:", e)
for tg in (t, q):
    gmsh.view.option.setNumber(tg, "MaxRecursionLevel", 3)
    gmsh.view.option.setNumber(tg, "TargetError", 1e-3)
    gmsh.view.option.setNumber(tg, "AdaptVisualizationGrid", 1)
    dump_list(tg, adaptive=True)
    dump_list(tg)
    gmsh.view.write(tg, "v%d.msh" % tg)
""")
    apy("api_list_strings", """t = gmsh.view.add("strings")
gmsh.view.addListDataString(t, [20, 30], ["Hello", "World"])
gmsh.view.addListDataString(t, [0.5, 0.5, 0.5], ["3D", "text"], ["Font", "Courier", "FontSize", "18", "Align", "Center"])
gmsh.view.addListDataString(t, [-10, -10], ["file://none.png@20x20"])
for d in (2, 3):
    print(gmsh.view.getListDataStrings(t, d))
gmsh.view.write(t, "s.pos")
gmsh.option.setNumber("PostProcessing.Binary", 1)
gmsh.view.write(t, "sb.pos")
gmsh.view.remove(t)
gmsh.merge("sb.pos")
print(gmsh.view.getListDataStrings(gmsh.view.getTags()[0], 2))
""")

# ---------------------------------------------------------------- 4. hand-written MSH data files, other readers, probing
MSH_MESH = """$MeshFormat
2.2 0 8
$EndMeshFormat
$Nodes
8
1 0 0 0
2 1 0 0
3 2 0 0
4 0 1 0
5 1 1 0
6 2 1 0
7 0 2 0
8 1 2 0
$EndNodes
$Elements
5
1 3 2 1 1 1 2 5 4
2 2 2 2 2 2 3 6
3 2 2 2 2 2 6 5
4 3 2 1 1 4 5 8 7
5 1 2 3 3 1 2
$EndElements
"""


def nodedata(name, step, time, ncomp, rows, part=None, block=False, strtags=None):
    ints = [step, ncomp, len(rows)] + ([part] if part is not None else [])
    st = strtags or [f'"{name}"']
    out = f"$NodeData\n{len(st)}\n" + "\n".join(st) + f"\n1\n{time}\n{len(ints)}\n" + "\n".join(map(str, ints)) + "\n"
    return out + "\n".join(" ".join(map(str, r)) for r in rows) + "\n$EndNodeData\n"


def gen_mshdata():
    nd = lambda t: [[i, num(fs(x, y, 0, t))] for i, (x, y) in enumerate(
        [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1), (0, 2), (1, 2)], 1)]
    # several steps, out of order, partitions, several views by name
    m = MSH_MESH
    for t in (1, 0, 2):
        m += nodedata("temp", t, 0.1 * t, 1, nd(t)[:4], part=0) + nodedata("temp", t, 0.1 * t, 1, nd(t)[4:], part=1)
    m += nodedata("vel", 0, 0, 3, [[i, 1, -i, 0.5 * i] for i in range(1, 9)])
    m += ("$ElementData\n1\n\"pressure\"\n1\n0\n3\n0\n1\n5\n1 1.5\n2 2.5\n3 3.5\n4 4.5\n5 5.5\n$EndElementData\n")
    m += ("$ElementNodeData\n1\n\"stress\"\n1\n0\n3\n0\n9\n2\n2 3 " + " ".join(["1 0 0 0 2 0 0 0 3"] * 3) +
          "\n3 3 " + " ".join(["0 1 0 1 0 0 0 0 -1"] * 3) + "\n$EndElementNodeData\n")
    geo("msh_data_steps_partitions_views", 'Merge "data.msh";\nPrintf("views %g", PostProcessing.NbViews);\n' +
        'For i In {0:PostProcessing.NbViews-1}\n  Printf("view %g steps %g min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);\n'
        '  Save View[i] Sprintf("out_%g.msh", i);\n  Save View[i] Sprintf("out_%g.pos", i);\nEndFor\n', extra={"data.msh": m})
    # merging data into an already loaded mesh, in another file
    geo("msh_data_merge_into_mesh", 'Merge "mesh.msh";\nMerge "d1.msh";\nMerge "d2.msh";\nMerge "d1.msh";\n' + SAVE_ALL,
        extra={"mesh.msh": MSH_MESH,
               "d1.msh": "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n" + nodedata("a", 0, 0, 1, nd(0)),
               "d2.msh": "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n" + nodedata("a", 1, 1, 1, nd(1)) +
                         nodedata("b", 0, 0, 1, nd(2)[:3])})
    # ElementNodeData with an interpolation scheme (quadratic field on linear elements)
    tri2 = [[1 if i == j else 0 for j in range(6)] for i in range(6)]
    quad2 = [[1 if i == j else 0 for j in range(9)] for i in range(9)]
    def mrows(mm):
        return f"{len(mm)} {len(mm[0])}\n" + "\n".join(" ".join(map(str, r)) for r in mm) + "\n"
    sch = ("$InterpolationScheme\n\"quadratic\"\n2\n3 2\n" + mrows(tri2) + mrows(mono(2, 2, "P")) +
           "4 2\n" + mrows(quad2) + mrows(mono(2, 2, "Q")) + "$EndInterpolationScheme\n")
    end = ("$ElementNodeData\n2\n\"hofield\"\n\"quadratic\"\n1\n0\n3\n0\n1\n4\n"
           "1 9 1 0.5 -0.5 0.2 0.3 -0.1 0.05 0.02 0.01\n2 6 0 1 0 -1 0.5 0.5\n3 6 1 0 1 0 -0.5 0.5\n"
           "4 9 0 0 1 1 -1 0.2 0.1 0.3 -0.2\n$EndElementNodeData\n")
    body = ('Merge "ho.msh";\nPrintf("min %g max %g", View[0].Min, View[0].Max);\n' + adapt(3, 1e-3, "a") +
            'Save View[0] "back.msh";\nView[0].AdaptVisualizationGrid = 0;\n')
    geo("msh_elementnodedata_interpolation_scheme", body, extra={"ho.msh": MSH_MESH + sch + end})
    geo("msh_interpolation_scheme_missing", 'Merge "ho.msh";\n' + SAVE_ALL,
        extra={"ho.msh": MSH_MESH + end})
    geo("msh_interpolation_scheme_wrong_matrices", 'Merge "ho.msh";\n' + SAVE_ALL,
        extra={"ho.msh": MSH_MESH + "$InterpolationScheme\n\"quadratic\"\n1\n3 3\n" + mrows(tri2) + mrows(mono(2, 2, "P")) +
               mrows(tri2) + "$EndInterpolationScheme\n" + end})
    # errors in data blocks
    geo("msh_data_unknown_node", 'Merge "bad.msh";\n' + SAVE_ALL,
        extra={"bad.msh": MSH_MESH + nodedata("x", 0, 0, 1, [[1, 1.0], [99, 2.0]])})
    geo("msh_data_unknown_element", 'Merge "bad.msh";\n' + SAVE_ALL,
        extra={"bad.msh": MSH_MESH + "$ElementData\n1\n\"e\"\n1\n0\n3\n0\n1\n2\n1 1.0\n77 2.0\n$EndElementData\n"})
    geo("msh_data_truncated", 'Merge "bad.msh";\n' + SAVE_ALL,
        extra={"bad.msh": MSH_MESH + "$NodeData\n1\n\"x\"\n1\n0\n3\n0\n1\n8\n1 1.0\n2 2.0\n"})
    # MSH 4.1 data written by the gold, read with the mesh in another file, binary data, 2 views
    geo("msh41_data_binary_roundtrip", 'Merge "mesh.msh";\n' +
        'Plugin(NewView).NumComp = 3;\nPlugin(NewView).Run;\nPlugin(NewView).NumComp = 1;\nPlugin(NewView).Type = \"ElementData\";\nPlugin(NewView).Run;\n'
        'Mesh.Binary = 1;\nPostProcessing.SaveMesh = 0;\nSave View[0] "v0.msh";\nSave View[1] "v1.msh";\n'
        'Delete View[1]; Delete View[0];\nMerge "v0.msh";\nMerge "v1.msh";\nMesh.Binary = 0;\n' + SAVE_ALL,
        extra={"mesh.msh": MSH_MESH})
    # punch file placeholder reader
    geo("pch_placeholder", 'Merge "mesh.msh";\nMerge "data.pch";\n' + SAVE_ALL,
        extra={"mesh.msh": MSH_MESH, "data.pch": "$TITLE = dummy\n"})
    # images read as views (quads or triangles)
    for ext, data in (("ppm", "P3\n4 3\n255\n" + " ".join(f"{(i * 37) % 256} {(i * 91) % 256} {(i * 53) % 256}" for i in range(12)) + "\n"),
                      ("pgm", "P2\n5 2\n9\n0 1 2 3 4\n9 8 7 6 5\n"),
                      ("pbm", "P1\n3 3\n0 1 0\n1 0 1\n0 1 0\n")):
        geo(f"image_merge_{ext}", f'Merge "img.{ext}";\n' + SAVE_ALL, extra={f"img.{ext}": data})
    geo("image_merge_png", 'Merge "img.png";\n' + SAVE_ALL, extra={"img.png": png(7, 5)})
    geo("image_merge_bmp", 'Merge "img.bmp";\n' + SAVE_ALL, extra={"img.bmp": bmp(6, 4)})


def png(w, h):
    import struct, zlib
    raw = b"".join(b"\0" + bytes(c for x in range(w) for c in ((x * 36) % 256, (y * 50) % 256, ((x * y) * 20) % 256))
                   for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def bmp(w, h):
    import struct
    row = (w * 3 + 3) // 4 * 4
    pix = bytes(c for y in range(h) for x in range(w) for c in ((x * 40) % 256, (y * 60) % 256, ((x + y) * 25) % 256))
    rows = b"".join(pix[y * w * 3:(y + 1) * w * 3] + b"\0" * (row - w * 3) for y in range(h))
    return (b"BM" + struct.pack("<IHHI", 54 + len(rows), 0, 0, 54) +
            struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(rows), 2835, 2835, 0, 0) + rows)


def gen_probe():
    # Plugin(Probe) inside every element type, list and model based, vector and tensor, several steps
    for kind in "SVT":
        body = view(f"probe{kind}", elements(kind, "LTQSHIY", steps=2, n=1))
        pts = [(gi * 1.6 + 0.3, 0.2, 0.1 if DIM[g] == 3 else 0) for gi, g in enumerate("LTQSHIY")]
        for x, y, z in pts + [(50, 50, 50)]:
            body += f'Plugin(Probe).X = {x}; Plugin(Probe).Y = {y}; Plugin(Probe).Z = {z}; Plugin(Probe).View = 0;\nPlugin(Probe).Run;\n'
        geo(f"probe_list_{kind}", body + SAVE_ALL)
    apy("probe_api_list_and_model", """build("LTQSHIY", copies=1)
lv = gmsh.view.add("list")
tags, nd = node_data(3, 0)
mv = gmsh.view.add("model")
gmsh.view.addModelData(mv, 0, "", "NodeData", tags, nd, numComponents=3)
gmsh.view.addModelData(mv, 1, "", "NodeData", tags, [[2 * c for c in d] for d in nd], numComponents=3, time=1)
gmsh.view.addListData(lv, "SS", 1, [0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 1, 2, 3, 4])
gmsh.view.addListData(lv, "SH", 1, [3, 4, 4, 3, 3, 4, 4, 3, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 1, 1,
                                    1, 2, 3, 4, 5, 6, 7, 8])
pts = [(0.3, 0.2, 0.0), (1.9, 0.2, 0.0), (3.5, 0.2, 0.0), (5.2, 0.3, 0.0), (6.6, 0.2, 0.2), (8.2, 0.3, 0.3),
       (9.8, 0.2, 0.2), (11.4, 0.4, 0.2), (0.2, 0.2, 0.2), (3.5, 0.5, 0.5), (100, 0, 0)]
for t in (mv, lv):
    for (x, y, z) in pts:
        for kw in ({}, {"step": 1}, {"gradient": True}, {"distanceMax": 2.0}, {"dim": 3}, {"numComp": 1}):
            try:
                val, dist = gmsh.view.probe(t, x, y, z, **kw)
                print(t, (x, y, z), kw, [r(v) for v in val], r(dist))
            except Exception as e:
                print(t, (x, y, z), kw, "error", e)
    val, dist = gmsh.view.probe(t, 0, 0, 0, xElemCoord=[0, 1, 0, 0], yElemCoord=[0, 0, 1, 0], zElemCoord=[0, 0, 0, 1])
    print("elemcoord", [r(v) for v in val], r(dist))
""")
    # MathEval / Isosurface interpolating another view on a different grid (OctreePost)
    geo("probe_matheval_other_grid", view("coarse", elements("S", "SH", n=2, steps=2)) +
        view("fine", elements("V", "TQSHIY", n=2, steps=2, spacing=0.8)) +
        'Plugin(MathEval).View = 0;\nPlugin(MathEval).OtherView = 1;\nPlugin(MathEval).OtherTimeStep = 1;\n'
        'Plugin(MathEval).Expression0 = "v0 + w0 - w2";\nPlugin(MathEval).Run;\n'
        'Plugin(MathEval).View = 1;\nPlugin(MathEval).OtherView = 0;\nPlugin(MathEval).OtherTimeStep = -1;\n'
        'Plugin(MathEval).ForceInterpolation = 1;\nPlugin(MathEval).TimeStep = 1;\n'
        'Plugin(MathEval).Expression0 = "w0*v0";\nPlugin(MathEval).Expression1 = "v1";\nPlugin(MathEval).Expression2 = "x+y";\n'
        'Plugin(MathEval).Run;\n' + SAVE_ALL)

# ---------------------------------------------------------------- 5. plugins with non-default options
def model_view(dim=3, comps=1, order=1, size=0.45, exprs=None, steps=1, etype="NodeData"):
    """Mesh a unit box/square (OpenCASCADE) and fill a mesh-based view with analytic values."""
    shape = "Box(1) = {0, 0, 0, 1, 1, 1};" if dim == 3 else "Rectangle(1) = {0, 0, 0, 1, 1};"
    ex = exprs or {1: ["Sin(3*x) + y*z + 0.5*y"], 3: ["y - 0.5", "0.5 - x", "0.2*z + 0.1*x*y"],
                   9: ["1+x", "0.2*x*y", "0.1", "0.2*x*y", "0.3*y", "-0.3*x", "0.1", "-0.3*x", "0.5+z*z"]}[comps]
    out = (f'SetFactory("OpenCASCADE");\n{shape}\nPhysical {"Volume" if dim == 3 else "Surface"}(1) = {{1}};\n'
           f'Mesh.MeshSizeMax = {size};\nMesh.ElementOrder = {order};\nMesh {dim};\n')
    for s in range(steps):   # one mesh-based view per step, then combined
        out += f'Plugin(NewView).NumComp = {comps};\nPlugin(NewView).Type = "{etype}";\nPlugin(NewView).Run;\n'
        for i, e in enumerate(ex):
            out += f'Plugin(ModifyComponents).Expression{i} = "({e})*{1 + 0.5 * s}";\n'
        out += f'Plugin(ModifyComponents).View = {s};\nPlugin(ModifyComponents).Run;\n'
    if steps > 1:
        out += 'Combine TimeSteps;\n'
    return out


D = {
    "s3": view("s3", elements("S", "SHIY", steps=2, n=2)),
    "v3": view("v3", elements("V", "SHIY", steps=2, n=2)),
    "t3": view("t3", elements("T", "SHIY", steps=2, n=2)),
    "s2": view("s2", elements("S", "TQ", steps=2, n=3)),
    "v2": view("v2", elements("V", "TQ", steps=2, n=3)),
    "t2": view("t2", elements("T", "TQ", steps=2, n=3)),
    "s1": view("s1", elements("S", "LP", steps=2, n=3)),
    "all": view("all", elements("S", steps=2) + elements("V", steps=2, row=4) + elements("T", steps=2, row=8)),
}


def plug(cid, data, plugin, opts=None, pre="", post="", extra=None, kind="cli"):
    body = (D.get(data, data) + pre +
            "".join(f'Plugin({plugin}).{k} = {v if not isinstance(v, str) else chr(34) + v + chr(34)};\n'
                    for k, v in (opts or {}).items()) +
            f'Plugin({plugin}).Run;\n' + post + SAVE_ALL)
    geo(cid, body, kind=kind, extra=extra)


def pyplug(cid, data, plugin, opts, post=""):
    body = ("gmsh.initialize(sys.argv)\ngmsh.option.setNumber('General.Terminal', 1)\ngmsh.open('data.geo')\n" +
            "".join(f"gmsh.plugin.set{'String' if isinstance(v, str) else 'Number'}({plugin!r}, {k!r}, {v!r})\n"
                    for k, v in opts.items()) +
            f"print('new view', gmsh.plugin.run({plugin!r}))\n" + post +
            "for i, t in enumerate(gmsh.view.getTags()):\n    gmsh.view.write(t, 'out_%d.pos' % i)\ngmsh.finalize()\n")
    py(cid, body, extra={"data.geo": D.get(data, data)})


def gen_plugins():
    box = dict(X0=0.2, Y0=0.1, Z0=0.1, X1=2.8, Y1=0.4, Z1=0.2, X2=0.1, Y2=2.5, Z2=0.2, X3=0.3, Y3=0.2, Z3=0.9,
               NumPointsU=5, NumPointsV=4, NumPointsW=3)
    for k, (data, o) in {"noboundary_connect": ("s3", dict(Boundary=0, ConnectPoints=1)),
                         "boundary_points": ("s3", dict(Boundary=1, ConnectPoints=0)),
                         "noboundary_points": ("v3", dict(Boundary=0, ConnectPoints=0)),
                         "boundary_vector": ("v3", dict(Boundary=1, ConnectPoints=1)),
                         "tensor": ("t3", dict(Boundary=0, ConnectPoints=1)),
                         "flat_w1": ("s3", dict(NumPointsW=1, Boundary=1)),
                         "line_v1w1": ("s3", dict(NumPointsV=1, NumPointsW=1)),
                         "model": (model_view(3), dict(Boundary=0, ConnectPoints=1, View=0))}.items():
        plug(f"plugin_CutBox_{k}", data, "CutBox", {**box, **o})
    grid = dict(X0=0.1, Y0=0.1, Z0=0.3, X1=2.9, Y1=0.3, Z1=0.3, X2=0.2, Y2=2.8, Z2=0.4, NumPointsU=6, NumPointsV=5)
    for k, (data, o) in {"points": ("s3", dict(ConnectPoints=0)), "line": ("v3", dict(NumPointsV=1)),
                         "tensor": ("t3", {}), "model_vector": (model_view(3, 3), dict(View=0))}.items():
        plug(f"plugin_CutGrid_{k}", data, "CutGrid", {**grid, **o})
    par = dict(MinU=0, MaxU=6.2832, NumPointsU=24, MinV=0, MaxV=3.1416, NumPointsV=8, View=0,
               X="0.5+0.4*Cos(u)*Sin(v)", Y="0.5+0.4*Sin(u)*Sin(v)", Z="0.5+0.4*Cos(v)")
    for k, (data, o) in {"connect": (model_view(3), dict(ConnectPoints=1)),
                         "curve": (model_view(3, 3), dict(NumPointsV=1, MinV=1.0)),
                         "points_list": ("v3", dict(ConnectPoints=0, X="1+0.5*Cos(u)", Y="0.5+0.5*Sin(u)", Z="0.3*v")),
                         "bad_expr": ("s3", dict(X="Cos(u", ConnectPoints=1))}.items():
        plug(f"plugin_CutParametric_{k}", data, "CutParametric", {**par, **o})
    plane = dict(A=1, B=0.3, C=0.2, D=-1.0, View=0)
    for k, (data, o) in {"extract_pos": ("s3", dict(ExtractVolume=1)), "extract_neg": ("s3", dict(ExtractVolume=-1)),
                         "vector": ("v3", {}), "tensor_extract": ("t3", dict(ExtractVolume=1)),
                         "surface_to_lines": ("s2", dict(C=0, D=-1.2)), "lines_to_points": ("s1", dict(B=0, C=0, D=-0.5)),
                         "model_hidden": (model_view(3, 3), dict(A=0, C=1, D=-0.5, Visible=0)),
                         "adaptive_highorder": (monomial_view("ho", "S", 3, n=2) +
                                                'View[0].AdaptVisualizationGrid = 1;\nView[0].MaxRecursionLevel = 2;\n',
                                                dict(A=0, B=0, C=1, D=-0.3, RecurLevel=4, TargetError=1e-2))}.items():
        plug(f"plugin_CutPlane_{k}", data, "CutPlane", {**plane, **o})
    sph = dict(Xc=1.6, Yc=0.5, Zc=0.3, R=0.8, View=0)
    for k, (data, o) in {"extract_pos": ("s3", dict(ExtractVolume=1)), "extract_neg": ("v3", dict(ExtractVolume=-1)),
                         "surface": ("v2", dict(Zc=0)), "tensor": ("t3", {}),
                         "model": (model_view(3), dict(Xc=0.5, Yc=0.5, Zc=0.5, R=0.4, ExtractVolume=1))}.items():
        plug(f"plugin_CutSphere_{k}", data, "CutSphere", {**sph, **o})
    for k, (data, o) in {"otherview": (D["s3"] + D["v3"], dict(View=0, Value=0.8, OtherView=1, OtherTimeStep=1)),
                         "extract_pos": ("s3", dict(View=0, Value=0.5, ExtractVolume=1)),
                         "extract_neg_step": ("s3", dict(View=0, Value=1.2, ExtractVolume=-1, OtherTimeStep=1)),
                         "vector": ("v3", dict(View=0, Value=0.6)), "surface": ("s2", dict(View=0, Value=0.9)),
                         "lines": ("s1", dict(View=0, Value=0.7)),
                         "list_otherview_incompatible": (model_view(3) + 'Plugin(MathEval).Expression0 = "x";\nPlugin(MathEval).Run;\n',
                                                         dict(View=0, Value=1.0, OtherView=1)),
                         "model_otherview": (model_view(3, 1, steps=2), dict(View=0, Value=1.0, OtherView=0, OtherTimeStep=1)),
                         "highorder_recur": (monomial_view("ho", "H", 2, n=1) + 'View[0].AdaptVisualizationGrid = 1;\n',
                                             dict(View=0, Value=0.1, RecurLevel=4, TargetError=1e-3))}.items():
        plug(f"plugin_Isosurface_{k}", data, "Isosurface", o)
    for k, (data, o) in {"vector3d": ("v3", dict(Eigenvalue=1)), "vector2d": ("v2", {}),
                         "tensor": ("t3", dict(Eigenvalue=3)), "model": (model_view(3, 3), dict(View=0))}.items():
        plug(f"plugin_Lambda2_{k}", data, "Lambda2", {"View": 0, **o})
    for k, o in {"3d_center": dict(ThreeD=1, X=0.5, Y=0.5, Z=0.5, Text="3D note", Align="Center", Font="Courier-Bold", FontSize=20),
                 "2d_right_view0": dict(X=-20, Y=-20, Text="corner", Align="Right", Font="Times-Italic", View=0),
                 "2d_top": dict(X=100000, Y=10, Text="title", Align="Center")}.items():
        plug(f"plugin_Annotate_{k}", "s2", "Annotate", o)
    pts2 = view("cloud2", [element("S", "P", (0.37 * i % 2.1, 0.53 * i % 1.7, 0)) for i in range(14)] +
                [element("V", "P", (0.31 * i % 1.9, 0.47 * i % 1.3, 0)) for i in range(9)])
    pts3 = view("cloud3", [element("S", "P", (0.37 * i % 2.1, 0.53 * i % 1.7, 0.29 * i % 1.1)) for i in range(30)] +
                [element("V", "P", (0.31 * i % 1.9, 0.47 * i % 1.3, 0.23 * i % 0.9)) for i in range(20)])
    plug("plugin_Triangulate_points", pts2, "Triangulate", dict(View=0))
    plug("plugin_Triangulate_3dpoints", pts3, "Triangulate", dict(View=0))
    plug("plugin_Triangulate_too_few", view("few", [element("S", "P", (0, 0, 0)), element("S", "P", (1, 0, 0))]), "Triangulate", dict(View=0))
    plug("plugin_Tetrahedralize_points", pts3, "Tetrahedralize", dict(View=0))
    plug("plugin_Tetrahedralize_too_few", view("few", [element("S", "P", (0, 0, 0)), element("S", "P", (1, 0, 0))]), "Tetrahedralize", dict(View=0))
    plug("plugin_NearestNeighbor_points", pts3, "NearestNeighbor", dict(View=0))
    for k in ("S", "V", "T"):
        plug(f"plugin_MakeSimplex_{k}", view("m", elements(k, "QHIY", steps=2)), "MakeSimplex", dict(View=0))
    plug("plugin_Scal2Tens_6comp", D["s3"] * 3, "Scal2Tens",
         dict(NumberOfComponents=6, View0=0, View1=1, View2=2, View3=0, View4=1, View5=2, NameNewView="tens6"))
    plug("plugin_Scal2Tens_4comp", D["s2"] * 2, "Scal2Tens", dict(NumberOfComponents=4, View0=0, View1=1, View2=0, View3=1))
    plug("plugin_Scal2Tens_bad_ncomp", D["s2"], "Scal2Tens", dict(NumberOfComponents=5, View0=0))
    plug("plugin_Scal2Vec_xyz", D["s3"] + D["s3"], "Scal2Vec", dict(ViewX=0, ViewY=1, ViewZ=0, NameNewView="vec"))
    plug("plugin_Scal2Vec_x_only", D["s2"], "Scal2Vec", dict(ViewX=0, ViewY=-1, ViewZ=-1))
    plug("plugin_Remove_everything", "all", "Remove",
         dict(Text2D=0, Text3D=0, Points=1, Lines=1, Triangles=1, Quadrangles=1, Tetrahedra=1, Hexahedra=0,
              Prisms=1, Pyramids=0, Scalar=0, Vector=1, Tensor=1, View=0))
    plug("plugin_Remove_strings", view("s", elements("S", "TQ"), strings=True), "Remove", dict(Text2D=1, Text3D=1, View=0))
    for k, (data, o) in {"frommesh": (model_view(3), dict(FromMesh=1, View=0)), "hidden_vector": ("v3", dict(Visible=0, View=0)),
                         "quads": ("s2", dict(View=0)), "tensor": ("t3", dict(View=0)),
                         "highorder_list": (view("o2", elements("S", "SHI", order=2, n=1)), dict(View=0))}.items():
        plug(f"plugin_Skin_{k}", data, "Skin", o)
    sl = dict(X0=0.1, Y0=0.1, Z0=0.1, X1=2.5, Y1=0.2, Z1=0.1, X2=0.1, Y2=2.4, Z2=0.3, NumPointsU=3, NumPointsV=3,
              DT=0.05, MaxIter=40)
    for k, (data, o) in {"otherview": (D["v3"] + D["s3"], dict(View=0, OtherView=1)),
                         "timestep1": ("v3", dict(View=0, TimeStep=1)),
                         "surface": ("v2", dict(View=0, Z0=0, Z1=0, Z2=0)),
                         "model": (model_view(3, 3), dict(View=0, X0=0.2, Y0=0.2, Z0=0.5, X1=0.8, Y1=0.2, Z1=0.5,
                                                          X2=0.2, Y2=0.8, Z2=0.5))}.items():
        plug(f"plugin_StreamLines_{k}", data, "StreamLines", {**sl, **o})
    for k, (data, o) in {"newton": ("v3", dict(A2=2, A1=0.5, A0=0.1, TimeStep=1)),
                         "first_order": ("v2", dict(A2=0, A1=1, A0=0, Z0=0, Z1=0, Z2=0))}.items():
        plug(f"plugin_Particles_{k}", data, "Particles", {**sl, "View": 0, **o})
    for k, o in {"overtime": dict(OverTime=1), "argument": dict(Argument=1), "overtime_argument": dict(OverTime=1, Argument=1, Visible=0)}.items():
        plug(f"plugin_MinMax_{k}", "v3", "MinMax", {"View": 0, **o})
        plug(f"plugin_MinMax_{k}_model", model_view(2, 1, steps=3), "MinMax", {"View": 0, **o})
    for k, (data, o) in {"dim1": ("all", dict(Dimension=1)), "dim2_vector": ("v2", dict(Dimension=2)),
                         "dim3": ("s3", dict(Dimension=3)),
                         "model_flux": (model_view(3, 3), dict(Dimension=2)),
                         "model_hidden": (model_view(2, 1, steps=3), dict(Visible=0))}.items():
        plug(f"plugin_Integrate_{k}", data, "Integrate", {"View": 0, **o})
    plug("plugin_Eigenvectors_noscale", "t3", "Eigenvectors", dict(ScaleByEigenvalues=0, View=0))
    plug("plugin_Eigenvectors_2d", "t2", "Eigenvectors", dict(View=0))
    plug("plugin_Eigenvalues_all", "all", "Eigenvalues", dict(View=0))
    plug("plugin_Eigenvalues_model", model_view(3, 9), "Eigenvalues", dict(View=0))
    for k, o in {"overall": dict(MinVal=0.5, MaxVal=1.5), "step_dim": dict(MinVal=-10, MaxVal=10, TimeStep=1, Dimension=2),
                 "hidden": dict(MinVal=0, MaxVal=0.8, Visible=0, Dimension=3)}.items():
        plug(f"plugin_ExtractElements_{k}", "all", "ExtractElements", {"View": 0, **o})
    plug("plugin_ExtractElements_model", model_view(3), "ExtractElements", dict(View=0, MinVal=0.5, MaxVal=1.2))
    for k, o in {"full": dict(TimeStep=-1, OtherView=1, Expression0="v0+w1", Expression1="w0*x", Expression2="v2"),
                 "tensor": dict(TimeStep=1, Expression0="v0", Expression1="v1", Expression2="v2",
                                Expression3="v1", Expression4="v0", Expression5="0", Expression6="v2", Expression7="0", Expression8="1"),
                 "interp": dict(OtherView=1, ForceInterpolation=1, OtherTimeStep=0, Expression0="w0", Expression1="w1", Expression2="w2")}.items():
        plug(f"plugin_MathEval_{k}", D["v3"] + D["v3"], "MathEval", {"View": 0, **o})
    plug("plugin_MathEval_model_physical", model_view(3), "MathEval", dict(View=0, PhysicalGroup=1, Expression0="v0*x"))
    plug("plugin_MathEval_model_dimension", model_view(3), "MathEval", dict(View=0, Dimension=2, Expression0="v0*y"))
    plug("plugin_MathEval_bad_step", "s3", "MathEval", dict(View=0, TimeStep=7, OtherTimeStep=9, Expression0="v0"))
    for k, (data, o) in {"otherview": (D["v3"] + D["s3"], dict(View=0, OtherView=1, Expression0="v0*w0", Expression1="-v1")),
                         "step": ("t3", dict(View=0, TimeStep=1, Expression0="v0+1", Expression4="v4*2")),
                         "force_interp": (model_view(3) + D["s3"],
                                          dict(View=0, OtherView=1, ForceInterpolation=1, OtherTimeStep=1, Expression0="v0-w0"))}.items():
        plug(f"plugin_ModifyComponents_{k}", data, "ModifyComponents", o)
    plug("plugin_HarmonicToTime_options", "v3", "HarmonicToTime",
         dict(View=0, RealPart=0, ImaginaryPart=1, NumSteps=5, TimeSign=1, Frequency=2, NumPeriods=2))
    plug("plugin_HarmonicToTime_model", model_view(2, 1, steps=2), "HarmonicToTime", dict(View=0, NumSteps=4))
    plug("plugin_ModulusPhase_swap", "v3", "ModulusPhase", dict(View=0, RealPart=1, ImaginaryPart=0))
    plug("plugin_ModulusPhase_model", model_view(2, 3, steps=2), "ModulusPhase", dict(View=0))
    plug("plugin_Smooth_model", model_view(2, 3), "Smooth", dict(View=0))
    plug("plugin_SphericalRaise_options", "s2", "SphericalRaise", dict(View=0, Xc=1, Yc=1, Zc=-1, Raise=0.3, Offset=-0.5, TimeStep=1))
    plug("plugin_Transform_vectors", "v3", "Transform",
         dict(View=0, A11=0, A12=-1, A21=1, A22=0, A33=2, Tx=1, Ty=-1, Tz=0.5, SwapOrientation=1))
    plug("plugin_Transform_model", model_view(3, 3), "Transform", dict(View=0, A11=2, A22=0.5, Tz=1))
    plug("plugin_Transform_tensor", "t3", "Transform", dict(View=0, A12=0.5, SwapOrientation=1))
    for k, (data, o) in {"otherview": (D["s2"] + D["v2"], dict(View=0, OtherView=1, Factor=0.2, TimeStep=1)),
                         "model_smoothing": (model_view(2, 3), dict(View=0, Factor=0.1, SmoothingAngle=30)),
                         "model_scalar_normal": (model_view(2, 1), dict(View=0, Factor=0.3))}.items():
        plug(f"plugin_Warp_{k}", data, "Warp", o)
    for p in ("Gradient", "Curl", "Divergence"):
        src = "s" if p == "Gradient" else "v"
        plug(f"plugin_{p}_all_types", view("a", elements(src.upper(), "LTQSHIY", steps=2)), p, dict(View=0))
        plug(f"plugin_{p}_model", model_view(3, 1 if src == "s" else 3), p, dict(View=0))
        plug(f"plugin_{p}_highorder_model", model_view(2, 1 if src == "s" else 3, order=2), p, dict(View=0))
    plug("plugin_LongitudeLatitude_sphere", 'SetFactory("OpenCASCADE");\nSphere(1) = {0, 0, 0, 1};\nMesh.MeshSizeMax = 0.5;\nMesh 2;\n'
         'Plugin(NewView).Run;\nPlugin(ModifyComponents).Expression0 = "x*y+z";\nPlugin(ModifyComponents).Run;\n',
         "LongitudeLatitude", dict(View=0))
    pyplug("plugin_GaussPoints_order", model_view(3), "GaussPoints", dict(Order=2, Dimension=3, PhysicalGroup=1))
    pyplug("plugin_GaussPoints_dim2", model_view(2, 3), "GaussPoints", dict(Order=1, Dimension=2))
    pyplug("plugin_Summation_views", D["s3"] * 3, "Summation", {"View 0": 0, "View 1": 1, "View 2": 2, "Resuling View Name": "sum"})
    pyplug("plugin_Summation_model", model_view(2, steps=2), "Summation", {"View 0": 0, "View 1": 0})
    pyplug("plugin_CutMesh_split", model_view(2) + 'Plugin(NewView).Run;\nPlugin(ModifyComponents).View = 1;\n'
           'Plugin(ModifyComponents).Expression0 = "x-0.45";\nPlugin(ModifyComponents).Run;\n',
           "CutMesh", dict(View=1, Split=1, SaveTri=1), post='gmsh.write("cut.msh")\n')
    pyplug("plugin_CutMesh_nosplit", model_view(2) + 'Plugin(NewView).Run;\nPlugin(ModifyComponents).View = 1;\n'
           'Plugin(ModifyComponents).Expression0 = "(x-0.5)^2+(y-0.5)^2-0.1";\nPlugin(ModifyComponents).Run;\n',
           "CutMesh", dict(View=1, Split=0), post='gmsh.write("cut.msh")\n')
    plug("plugin_NewView_types", model_view(3), "NewView", dict(NumComp=3, Value=2.5, Type="ElementData", PhysicalGroup=1),
         post='Plugin(NewView).Type = "ElementNodeData";\nPlugin(NewView).NumComp = 9;\nPlugin(NewView).Run;\n'
              'Plugin(NewView).Type = "Bogus";\nPlugin(NewView).Run;\n')

# ---------------------------------------------------------------- 6. mesh plugins with non-default options
BOX = ('SetFactory("OpenCASCADE");\nBox(1) = {0, 0, 0, 1, 1, 0.5};\nCylinder(2) = {0.5, 0.5, -0.1, 0, 0, 0.7, 0.2};\n'
       'BooleanDifference(3) = {Volume{1}; Delete;}{Volume{2}; Delete;};\nPhysical Point(1) = {1};\n'
       'Physical Curve(2) = {1, 2};\nPhysical Surface(3) = {1};\nPhysical Volume(4) = {3};\nMesh.MeshSizeMax = 0.3;\n')
RECT = ('SetFactory("OpenCASCADE");\nRectangle(1) = {0, 0, 0, 1, 1};\nDisk(2) = {0.5, 0.5, 0, 0.2};\n'
        'BooleanDifference(3) = {Surface{1}; Delete;}{Surface{2}; Delete;};\nPhysical Point(1) = {1};\n'
        'Physical Curve(2) = {5};\nPhysical Surface(3) = {3};\nMesh.MeshSizeMax = 0.15;\n')


def gen_mesh_plugins():
    # (PhysicalPoint > 0 segfaults the gold, in 2D and 3D: left out)
    for k, (g, dim, o) in {"all_boundaries_2d": (RECT, 2, dict(MinScale=0.1, MaxScale=2)),
                           "line": (BOX, 3, dict(PhysicalLine=2)),
                           "surface_2d": (RECT, 2, dict(PhysicalLine=2, MinScale=1, MaxScale=0.5)),
                           "pde": (RECT, 2, dict(DistanceType=1)),
                           "pde_surface": (BOX, 3, dict(PhysicalSurface=3, DistanceType=0.5))}.items():
        plug(f"plugin_Distance_{k}", g + f"Mesh {dim};\n", "Distance", o)
    plug("plugin_Bubbles_shrink", RECT + "Mesh 2;\n", "Bubbles", dict(ShrinkFactor=0.3, OutputFile="bubbles_out.geo"))
    sphere = ('SetFactory("OpenCASCADE");\nSphere(1) = {0, 0, 0, 1};\nMesh.MeshSizeMax = 0.6;\nMesh 2;\n')
    for name, ex in (("E", (("0", "Cos(2*z)", "0"), ("0", "Sin(2*z)", "0"))), ("H", (("Cos(2*z)", "0", "0"), ("Sin(2*z)", "0", "0")))):
        for s, e in enumerate(ex):
            sphere += 'Plugin(NewView).NumComp = 3;\nPlugin(NewView).Run;\n'
            sphere += "".join(f'Plugin(ModifyComponents).Expression{i} = "{x}";\n' for i, x in enumerate(e))
            sphere += ('Plugin(ModifyComponents).View = PostProcessing.NbViews - 1;\nPlugin(ModifyComponents).Run;\n'
                       f'View[PostProcessing.NbViews - 1].Name = "{name}";\n')
    sphere += 'Combine TimeStepsByViewName;\n'
    plug("plugin_NearToFarField_raw", sphere, "NearToFarField",
         dict(Wavenumber=2, NumPointsPhi=8, NumPointsTheta=5, EView=0, HView=1, Normalize=0, dB=0, NegativeTime=1,
              RFar=5, MatlabOutputFile="ff.m"))
    plug("plugin_NearToFarField_db", sphere, "NearToFarField",
         dict(Wavenumber=1, PhiStart=0.5, PhiEnd=3, NumPointsPhi=6, ThetaStart=0.2, ThetaEnd=2, NumPointsTheta=4,
              EView=0, HView=1, MatlabOutputFile=""))
    plug("plugin_NearToFarField_list_surface", D["v2"] + D["v2"].replace('"v2"', '"v2b"'), "NearToFarField",
         dict(EView=0, HView=1, NumPointsPhi=4, NumPointsTheta=3))
    amp = (RECT + "Mesh 2;\nSave \"fine.msh\";\n" + 'Plugin(NewView).Run;\nPlugin(ModifyComponents).Expression0 = "1+x";\n'
           'Plugin(ModifyComponents).View = 0;\nPlugin(ModifyComponents).Run;\nPlugin(NewView).Run;\n'
           'Plugin(ModifyComponents).Expression0 = "0.5*y";\nPlugin(ModifyComponents).View = 1;\nPlugin(ModifyComponents).Run;\n'
           'Combine TimeSteps;\nPlugin(NewView).Run;\nPlugin(ModifyComponents).Expression0 = "x*x+y";\n'
           'Plugin(ModifyComponents).View = 1;\nPlugin(ModifyComponents).Run;\n')
    plug("plugin_FieldFromAmplitudePhase_meshfile", amp, "FieldFromAmplitudePhase",
         dict(Wavenumber=3, AmplitudeView=0, PhaseView=1, MeshFile="fine.msh"))
    plug("plugin_FieldFromAmplitudePhase_not_complex", D["s2"] * 2, "FieldFromAmplitudePhase",
         dict(AmplitudeView=0, PhaseView=1, MeshFile="none.msh"))
    seeds = "5\n0\n1 1 1\n0.2 0.3 0.4 1\n0.7 0.2 0.6 2\n0.4 0.8 0.3 3\n0.8 0.7 0.8 4\n0.3 0.5 0.9 5\n"
    plug("plugin_VoroMetal_microstructure", "", "VoroMetal", dict(ComputeBestSeeds=0, ComputeMicrostructure=1, SeedsFile="seeds.txt"),
         extra={"seeds.txt": seeds})
    plug("plugin_VoroMetal_best_seeds", "", "VoroMetal", dict(ComputeBestSeeds=1, ComputeMicrostructure=0, SeedsFile="seeds.txt"),
         extra={"seeds.txt": seeds})
    plug("plugin_VoroMetal_missing_file", "", "VoroMetal", dict(SeedsFile="nope.txt"))
    for k, o in {"all": dict(PhysicalVolumes="4", PhysicalSurfaces="3", PhysicalCurves="2", OutputPhysical=100),
                 "surfaces_auto": dict(PhysicalSurfaces="3", OutputPhysical=-1)}.items():
        plug(f"plugin_SpanningTree_{k}", BOX + "Mesh 3;\n", "SpanningTree", o, post='Save "tree.msh";\n')
    for k, o in {"vol_edges": dict(InputDimension=3, InputPhysicalGroup=4, OuputDimension=1, OuputPhysicalGroup=500),
                 "surf_nodes": dict(InputDimension=2, InputPhysicalGroup=3, OuputDimension=0, OuputPhysicalGroup=600),
                 "vol_faces": dict(InputDimension=3, InputPhysicalGroup=4, OuputDimension=2)}.items():
        plug(f"plugin_MeshSubEntities_{k}", BOX + "Mesh 3;\n", "MeshSubEntities", o, post='Save "sub.msh";\n')
    plug("plugin_ExtractEdges_angle", BOX + "Mesh 2;\n", "ExtractEdges", dict(Angle=10, IncludeBoundary=0))
    plug("plugin_ExtractEdges_boundary", RECT + "Mesh 2;\n", "ExtractEdges", dict(Angle=80, IncludeBoundary=1))
    # (Plugin(CurvedBndDist) does not return on order-2/3 meshes: left out)
    plug("plugin_DiscretizationError_order2", RECT + "Mesh.ElementOrder = 2;\nMesh 2;\n", "DiscretizationError", dict(SuperSamplingNodes=4))
    crack2 = ('Point(1) = {0, 0, 0}; Point(2) = {2, 0, 0}; Point(3) = {2, 1, 0}; Point(4) = {0, 1, 0};\n'
              'Point(5) = {0.5, 0.5, 0}; Point(6) = {1.5, 0.5, 0}; Point(7) = {0, 0.5, 0};\n'
              'Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 7}; Line(8) = {7, 1};\n'
              'Line(5) = {5, 6}; Line(6) = {7, 5};\nCurve Loop(1) = {1, 2, 3, 4, 8};\nPlane Surface(1) = {1};\n'
              'Line{5, 6} In Surface{1};\nPhysical Curve(10) = {5, 6};\nPhysical Point(11) = {7};\n'
              'Physical Surface(12) = {1};\nMesh.MeshSizeMax = 0.2;\nMesh 2;\n')
    plug("plugin_Crack_2d_open", crack2, "Crack", dict(Dimension=1, PhysicalGroup=10, OpenBoundaryPhysicalGroup=11,
                                                       NormalX=0, NormalY=1, NormalZ=0, NewPhysicalGroup=20, DebugView=1),
         post='Save "crack.msh";\n')
    plug("plugin_Crack_2d_swap", crack2, "Crack", dict(Dimension=1, PhysicalGroup=10, NormalZ=-1, SwapOrientation=1),
         post='Save "crack.msh";\n')
    crack3 = ('SetFactory("OpenCASCADE");\nBox(1) = {0, 0, 0, 1, 1, 1};\nRectangle(10) = {0.2, 0.2, 0.5, 0.5, 0.5};\n'
              'Surface{10} In Volume{1};\nPhysical Surface(10) = {10};\nPhysical Volume(1) = {1};\nMesh.MeshSizeMax = 0.3;\nMesh 3;\n')
    plug("plugin_Crack_3d", crack3, "Crack", dict(Dimension=2, PhysicalGroup=10, NewPhysicalGroup=30, DebugView=1),
         post='Save "crack.msh";\n')
    plug("plugin_Crack_bad_dimension", crack2, "Crack", dict(Dimension=3, PhysicalGroup=10))
    plug("plugin_Crack_missing_group", crack2, "Crack", dict(Dimension=1, PhysicalGroup=99))
    for k, (g, o) in {"jac_ige_icn_3d": (BOX + "Mesh.ElementOrder = 2;\nMesh.MeshSizeMax = 0.5;\nMesh 3;\n",
                                         dict(JacobianDeterminant=1, IGEMeasure=1, ICNMeasure=1, CreateView=1, DimensionOfElements=3)),
                      "hide_2d": (RECT + "Mesh.ElementOrder = 2;\nMesh 2;\n",
                                  dict(JacobianDeterminant=1, CreateView=1, HidingThreshold=0.9, ThresholdGreater=0, DimensionOfElements=2)),
                      "recompute": (RECT + "Mesh 2;\n", dict(ICNMeasure=1, CreateView=1, Recompute=1, HidingThreshold=0.5))}.items():
        plug(f"plugin_AnalyseMeshQuality_{k}", g, "AnalyseMeshQuality", o)
    annulus = ('SetFactory("OpenCASCADE");\nDisk(1) = {0, 0, 0, 1};\nDisk(2) = {0, 0, 0, 0.4};\n'
               'BooleanDifference(3) = {Surface{1}; Delete;}{Surface{2}; Delete;};\nPhysical Surface(1) = {3};\n'
               'Physical Curve(2) = {2};\nPhysical Curve(3) = {3};\nMesh.MeshSizeMax = 0.3;\nMesh 2;\n'
               'Plugin(HomologyComputation).DomainPhysicalGroups = "1";\nPlugin(HomologyComputation).ComputeCohomology = 1;\n'
               'Plugin(HomologyComputation).HomologyPhysicalGroupsBegin = 100;\n'
               'Plugin(HomologyComputation).CohomologyPhysicalGroupsBegin = 200;\nPlugin(HomologyComputation).Run;\n')
    plug("plugin_HomologyPostProcessing_transform", annulus, "HomologyPostProcessing",
         dict(TransformationMatrix="2", PhysicalGroupsOfOperatedChains="100", NameForResultChains="t"),
         post='Save "homology.msh";\n')
    plug("plugin_HomologyPostProcessing_compatible", annulus, "HomologyPostProcessing",
         dict(PhysicalGroupsOfOperatedChains="100", PhysicalGroupsOfOperatedChains2="200",
              PhysicalGroupsToTraceResults="1", ApplyBoundaryOperatorToResults=1), post='Save "homology.msh";\n')
    plug("plugin_HomologyPostProcessing_bad_matrix", annulus, "HomologyPostProcessing",
         dict(TransformationMatrix="1, 0; 0, 1", PhysicalGroupsOfOperatedChains="100"))

# ---------------------------------------------------------------- 7. drawing (GUI): views, mesh, geometry, gl2ps
ROT = "General.Trackball = 0;\nGeneral.RotationX = -50;\nGeneral.RotationY = 10;\nGeneral.RotationZ = -20;\n"


# PDF output carries its creation date in a binary file: blank it (same length, xref stays valid)
PDF_DATE = ("python3 -c \"import re,glob; [open(f,'wb').write(re.sub(rb'CreationDate \\(D:\\d+', "
            "lambda m: re.sub(rb'\\d', b'0', m.group()), d)) for f in glob.glob('*.pdf') for d in [open(f,'rb').read()]]\"")


def mixed_msh():
    """MSH 2.2 file with two elements of every 3D type plus their faces' neighbours (one entity per type)."""
    nodes, elems = [], []
    types = {"S": 4, "H": 5, "I": 6, "Y": 7, "T": 2, "Q": 3}
    for gi, g in enumerate("SHIYTQ"):
        for k in range(2):
            ids = []
            for (x, y, z) in REF[g]:
                nodes.append((gi * 1.5 + x + 0.2 * k * y, k * 1.5 + y, z))
                ids.append(len(nodes))
            elems.append(f"{len(elems) + 1} {types[g]} 2 {gi + 1} {gi + 1} " + " ".join(map(str, ids)))
    return ("$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n%d\n" % len(nodes) +
            "".join(f"{i} {x:g} {y:g} {z:g}\n" for i, (x, y, z) in enumerate(nodes, 1)) +
            "$EndNodes\n$Elements\n%d\n" % len(elems) + "\n".join(elems) + "\n$EndElements\n")


def gui(cid, scene, steps, svg=True, extra=None):
    """steps: list of (option text, output name); each prints PNG, the first one also SVG (svg=True; gl2ps
    output of shaded 3D scenes is large, so not for every step)."""
    body = scene + "".join(o + (PRINTV if svg and i == 0 else PRINT).format(n=n) for i, (o, n) in enumerate(steps)) + "Exit;\n"
    geo(cid, body, kind="gui", extra=extra)


V = {k: view(k, elements(k[0].upper(), steps=2, n=1), strings=(k == "s")) for k in ("s", "v", "t")}


def gen_gui_views():
    for it in (1, 2, 3, 4):
        gui(f"draw_intervals{it}_all_types", V["s"] + ROT, [(f"View[0].IntervalsType = {it};\nView[0].NbIso = 7;\n", f"s{it}"),
                                                           ("View[0].GlyphLocation = 2;\nView[0].TimeStep = 1;\n", f"s{it}_node_step1")])
    for vt in range(1, 7):
        gui(f"draw_vectortype{vt}", V["v"] + ROT,
            [(f"View[0].VectorType = {vt};\nView[0].ArrowSizeMax = 40;\nView[0].ArrowSizeMin = 5;\n", f"v{vt}"),
             ("View[0].GlyphLocation = 2;\nView[0].CenterGlyphs = 1;\nView[0].DisplacementFactor = 0.3;\n", f"v{vt}_node"),
             ("View[0].CenterGlyphs = 2;\nView[0].IntervalsType = 3;\nView[0].RangeType = 3;\n", f"v{vt}_center2")], svg=vt in (2, 5))
    gui("draw_vector_externalview", V["v"] + V["s"] + ROT,
        [("View[0].ExternalView = 1;\nView[1].Visible = 0;\n", "ext"),
         ("View[0].VectorType = 5;\nView[0].ExternalView = 1;\nView[0].IntervalsType = 1;\n", "ext_disp_iso"),
         ("View[0].VectorType = 5;\nView[0].IntervalsType = 4;\n", "ext_disp_numeric")])
    for tt in (1, 3, 5, 7):
        gui(f"draw_tensortype{tt}_{tt + 1}", V["t"] + ROT,
            [(f"View[0].TensorType = {tt};\n", f"t{tt}"), (f"View[0].TensorType = {tt + 1};\nView[0].GlyphLocation = 2;\n", f"t{tt + 1}")],
            svg=tt in (1, 3))
    gui("draw_tensor_types_2d_model", model_view(2, 9, size=0.3),
        [(f"View[0].TensorType = {tt};\n", f"t{tt}") for tt in (2, 4, 5, 8)], svg=False)
    pts = view("p", elements("S", "PL", n=4, steps=1) + elements("V", "PL", n=3, row=1))
    gui("draw_point_line_types", pts,
        [(f"View[0].PointType = {p};\nView[0].LineType = {l};\nView[0].PointSize = 6;\nView[0].LineWidth = 4;\n", f"p{p}_l{l}")
         for p, l in ((0, 1), (1, 2), (2, 0), (3, 1))], svg=True)   # first step only: spheres are large
    gui("draw_boundary_skin_explode", V["s"] + ROT,
        [("View[0].Boundary = 1;\n", "b1"), ("View[0].Boundary = 2;\n", "b2"), ("View[0].Boundary = 3;\n", "b3"),
         ("View[0].Boundary = 0;\nView[0].DrawSkinOnly = 1;\n", "skin"),
         ("View[0].DrawSkinOnly = 0;\nView[0].Explode = 0.6;\nView[0].ShowElement = 1;\n", "explode")], svg=False)
    gui("draw_normals_tangents", V["s"] + ROT,
        [("View[0].Normals = 20;\nView[0].Tangents = 20;\n", "nt"),
         ("View[0].Normals = 10;\nView[0].Tangents = 0;\nView[0].IntervalsType = 1;\n", "n_iso")])
    gui("draw_offset_transform_raise", V["s"],
        [("View[0].OffsetX = 1;\nView[0].OffsetY = -0.5;\nView[0].OffsetZ = 0.2;\nView[0].RaiseZ = 0.5;\n", "offset_raise"),
         ("View[0].TransformXX = 0.5;\nView[0].TransformXY = 0.4;\nView[0].TransformYX = -0.4;\nView[0].TransformZZ = 2;\n", "transform"),
         ("View[0].NormalRaise = 0.4;\nView[0].RaiseX = 0.2;\nView[0].RaiseY = 0.1;\n" + ROT, "normal_raise")])
    gui("draw_generalized_raise", V["s"] + V["v"] + ROT,
        [("View[0].UseGeneralizedRaise = 1;\nView[0].GeneralizedRaiseView = 1;\nView[0].GeneralizedRaiseFactor = 0.4;\n"
          'View[0].GeneralizedRaiseX = "v0";\nView[0].GeneralizedRaiseY = "v1*0.5";\nView[0].GeneralizedRaiseZ = "v2+v0";\nView[1].Visible = 0;\n', "genraise"),
         ('View[0].GeneralizedRaiseView = -1;\nView[0].GeneralizedRaiseZ = "Sin(v0)";\n', "genraise_self")])
    gui("draw_light_smooth_transparency", model_view(3, size=0.35) + ROT,
        [("View[0].SmoothNormals = 1;\nView[0].AngleSmoothNormals = 60;\n", "smooth"),
         ("View[0].Light = 0;\n", "nolight"),
         ("View[0].Light = 1;\nView[0].LightTwoSide = 0;\nView[0].LightLines = 0;\nView[0].IntervalsType = 1;\n", "onesided_iso"),
         ("View[0].ColormapAlpha = 0.4;\nView[0].IntervalsType = 2;\nGeneral.Light0X = 0.3;\nGeneral.Light0Y = -0.7;\nGeneral.Shininess = 0.8;\n", "alpha"),
         ("View[0].FakeTransparency = 1;\nView[0].ColormapAlphaPower = 2;\n", "fake")], svg=False)
    gui("draw_colormaps", V["s"],
        [(f"View[0].ColormapNumber = {c};\n", f"cmap{c}") for c in range(0, 24, 2)], svg=False)
    gui("draw_colormap_modifiers", V["s"],
        [("View[0].ColormapInvert = 1;\nView[0].ColormapSwap = 1;\n", "invswap"),
         ("View[0].ColormapRotation = 10;\nView[0].ColormapBias = 0.3;\nView[0].ColormapCurvature = 0.4;\nView[0].ColormapBeta = 0.5;\n", "bias"),
         ("View[0].ColorTable = {Red, Green, {0, 0, 255}, {255, 255, 0, 128}, White};\n", "table"),
         ("View[0].ColormapNumber = 11;\nView[0].ColormapAlpha = 0.5;\nView[0].ColormapAlphaPower = -1;\n", "alpha_power"),
         ("View[0].ColorTable = {Black};\n", "table_one")], svg=False)
    gui("draw_range_scale_types", V["s"],
        [("View[0].RangeType = 2;\nView[0].CustomMin = 0.5;\nView[0].CustomMax = 1.5;\nView[0].SaturateValues = 1;\n", "custom_sat"),
         ("View[0].RangeType = 3;\nView[0].SaturateValues = 0;\nView[0].TimeStep = 1;\n", "per_step"),
         ("View[0].RangeType = 2;\nView[0].CustomMin = 0.01;\nView[0].CustomMax = 3;\nView[0].ScaleType = 2;\nView[0].IntervalsType = 3;\n", "log"),
         ("View[0].ScaleType = 3;\nView[0].IntervalsType = 1;\nView[0].NbIso = 4;\n", "doublelog"),
         ('View[0].Format = "%.2e";\nView[0].NbIso = 3;\nView[0].IntervalsType = 3;\nView[0].ScaleType = 1;\n', "format")])
    gui("draw_scale_positions", V["s"] + V["v"] + V["t"],
        [("View[0].AutoPosition = 0;\nView[0].PositionX = 50;\nView[0].PositionY = -50;\nView[0].Width = 30;\nView[0].Height = 300;\n", "manual"),
         ("View[0].PositionX = 100000;\nView[0].PositionY = 100000;\n", "centered"),
         ("PostProcessing.HorizontalScales = 0;\nView[0].AutoPosition = 1;\n", "vertical"),
         ("PostProcessing.HorizontalScales = 1;\nView[1].ShowScale = 0;\n", "horizontal2"),
         ("View[0].ShowScale = 0;\nView[2].ShowScale = 0;\nView[1].ShowScale = 1;\n", "horizontal1")])
    gui("draw_multistep_showtime", view("ts", elements("S", "TQ", steps=4), times=[0, 0.25, 1, 2.5]),
        [(f"View[0].ShowTime = {st};\nView[0].TimeStep = {st % 4};\n", f"st{st}") for st in range(8)], svg=False)
    gui("draw_sampling_components_stipple", V["v"] + view("l", elements("S", "L", n=5)),
        [("View[0].Sampling = 3;\n", "sampling"),
         ("View[0].Sampling = 1;\nView[0].ForceNumComponents = 1;\nView[0].ComponentMap0 = 2;\n", "force1"),
         ("View[0].ForceNumComponents = 9;\nView[0].ComponentMap4 = 1;\n", "force9"),
         ("View[0].ForceNumComponents = 0;\nView[1].Stipple = 1;\nView[1].LineWidth = 3;\n"
          'View[1].Stipple0 = "1*0x1F1F";\nView[1].Stipple1 = "2*0x5555";\n', "stipple")])
    gui("draw_visibility_filters", view("all", elements("S", steps=1) + elements("V", row=4) + elements("T", row=8)) + ROT,
        [("View[0].DrawPoints = 0;\nView[0].DrawLines = 0;\nView[0].DrawTriangles = 0;\n", "no012"),
         ("View[0].DrawQuadrangles = 0;\nView[0].DrawTetrahedra = 0;\nView[0].DrawHexahedra = 0;\n", "no_qth"),
         ("View[0].DrawPrisms = 0;\nView[0].DrawPyramids = 0;\nView[0].DrawPoints = 1;\nView[0].DrawScalars = 0;\n", "vectors_tensors"),
         ("View[0].DrawVectors = 0;\nView[0].DrawScalars = 1;\nView[0].DrawTensors = 0;\nView[0].DrawTrihedra = 0;\n", "scalars")], svg=False)


GRAPH_SP = view("graph space", [element("S", "L", (0.25 * i, 0, 0), steps=3, scale=0.25) for i in range(10)])
GRAPH_TIME = view("graph time", [element("S", "P", (0.3 * i, 0, 0), steps=6) for i in range(4)], times=[0, 1, 2, 4, 8, 16])
GRAPH_Y = view("graph y", [element("S", "L", (0, 0, 0)).replace("SL(0,0,0,1,0,0)", "SL(0,0,0,0,1,0)"),
                           element("S", "L", (0, 0, 0)).replace("SL(0,0,0,1,0,0)", "SL(0,1,0,0,2,0)")])


def gen_gui_graphs():
    gui("graph2d_space_axes", GRAPH_SP,
        [(f"View[0].Type = 2;\nView[0].Axes = {a};\nView[0].AxesTicsX = {3 + a};\nView[0].AxesTicsY = -{a + 2};\n", f"axes{a}")
         for a in range(0, 6)], svg=False)
    gui("graph2d_space_labels_formats", GRAPH_SP,
        [('View[0].Type = 2;\nView[0].Axes = 2;\nView[0].AxesLabelX = "position";\nView[0].AxesLabelY = "value";\n'
          'View[0].AxesFormatX = "%.1f";\nView[0].AxesFormatY = "%.3e";\n', "labels"),
         ("View[0].AbscissaRangeType = 2;\nView[0].CustomAbscissaMin = 0.5;\nView[0].CustomAbscissaMax = 2;\n"
          "View[0].RangeType = 2;\nView[0].CustomMin = 0;\nView[0].CustomMax = 4;\n", "custom_ranges"),
         ("View[0].ScaleType = 2;\nView[0].IntervalsType = 1;\n", "log_iso"),
         ("View[0].IntervalsType = 3;\nView[0].PointType = 1;\nView[0].PointSize = 5;\n", "discrete_points"),
         ("View[0].IntervalsType = 4;\nView[0].PointType = 2;\nView[0].LineType = 1;\nView[0].GlyphLocation = 2;\n", "numeric")])
    gui("graph2d_time", GRAPH_TIME,
        [(f"View[0].Type = 3;\nView[0].Axes = 1;\nView[0].ShowTime = {s};\nView[0].PointType = {s % 4};\n", f"time{s}")
         for s in (0, 1, 3)], svg=True)
    gui("graph2d_plain_y", GRAPH_Y + GRAPH_SP,
        [("View[0].Type = 4;\nView[1].Type = 4;\nView[0].Axes = 3;\n", "plain"),
         ("View[1].Visible = 0;\nView[0].Axes = 4;\n", "single")], svg=True)
    gui("graph2d_autopositions", GRAPH_SP + GRAPH_TIME,
        [(f"View[0].Type = 2;\nView[1].Type = 3;\nView[0].AutoPosition = {a};\nView[1].AutoPosition = {12 - a if a > 1 else a};\n"
          "View[0].Axes = 1;\nView[1].Axes = 1;\n", f"auto{a}") for a in range(0, 12)], svg=False)
    gui("graph2d_manual_and_model_coords", GRAPH_SP + GRAPH_TIME + GRAPH_SP.replace("graph space", "second"),
        [("View[0].Type = 2;\nView[1].Type = 3;\nView[2].Type = 2;\nView[0].AutoPosition = 0;\n"
          "View[0].PositionX = 100000;\nView[0].PositionY = 50;\nView[0].Width = 300;\nView[0].Height = 150;\n", "manual_center"),
         ("View[0].AutoPosition = 12;\nView[0].PositionX = 0;\nView[0].PositionY = 0;\nView[0].Width = 2;\nView[0].Height = 1;\n", "model"),
         ("View[0].AutoPosition = 1;\nView[1].AutoPosition = 1;\nView[2].AutoPosition = 1;\n", "three_auto"),
         ("View[0].AutoPosition = 0;\nView[0].PositionX = -10;\nView[0].PositionY = -10;\n", "manual_neg")], svg=False)
    gui("graph2d_model_based", model_view(2, size=0.25) + 'Plugin(CutGrid).NumPointsV = 1;\nPlugin(CutGrid).NumPointsU = 30;\n'
        'Plugin(CutGrid).X0 = 0; Plugin(CutGrid).Y0 = 0.3; Plugin(CutGrid).Z0 = 0;\nPlugin(CutGrid).X1 = 1; Plugin(CutGrid).Y1 = 0.3; Plugin(CutGrid).Z1 = 0;\n'
        'Plugin(CutGrid).X2 = 0; Plugin(CutGrid).Y2 = 1; Plugin(CutGrid).Z2 = 0;\nPlugin(CutGrid).View = 0;\nPlugin(CutGrid).Run;\nView[0].Visible = 0;\n',
        [("View[1].Type = 2;\nView[1].Axes = 2;\n", "cut_line_graph"), ("View[1].Type = 4;\n", "cut_line_plain")])


def gen_gui_annotations():
    strings = ('View "texts" {\n'
               + "".join(f'T2({20 + 120 * (a % 3)},{30 + 40 * (a // 3)},{14 + (f << 8) + (a << 16)}){{"font {f} align {a}"}};\n'
                         for a, f in zip(range(9), (0, 1, 2, 3, 4, 5, 6, 7, 8)))
               + 'T2(-10,-10,0){"bottom right"};\nT2(100000,100000,24){"centered big"};\n'
               + 'T3(0,0,0,0){"origin"};\nT3(1,1,0,' + str(18 + (2 << 8) + (7 << 16)) + '){"centred 3D"};\n'
               + 'T2(300,300,0){"file://t4_image.png@80x60"};\nT3(0.5,0.5,0,0){"file://t4_image.png@1x0.5,1,0,0,0,1,0"};\n'
               + 'T3(1.5,0,0,0){"file://t4_image.png@0.5x0.5"};\n'
               + "".join(element("S", "T", (i, 0, 0)) for i in range(2)) + "\n};\n")
    gui("draw_strings_fonts_images", strings, [("", "texts"), ("View[0].DrawStrings = 0;\n", "nostrings"),
                                               ("View[0].DrawStrings = 1;\nPrint.Text = 0;\n", "print_notext")],
        extra={"t4_image.png": None})
    gui("draw_view_axes", V["s"] + ROT,
        [(f"View[0].Axes = {a};\nView[0].AxesTicsX = {a + 2};\nView[0].AxesTicsY = -3;\nView[0].AxesTicsZ = 0;\n", f"axes{a}")
         for a in range(1, 6)] +
        [('View[0].AxesMikado = 1;\nView[0].AxesAutoPosition = 0;\nView[0].AxesMinX = -1;\nView[0].AxesMaxX = 14;\n'
          'View[0].AxesMinY = -1;\nView[0].AxesMaxY = 5;\nView[0].AxesMinZ = 0;\nView[0].AxesMaxZ = 2;\n'
          'View[0].AxesLabelX = "X";\nView[0].AxesLabelY = "Y";\nView[0].AxesLabelZ = "Z";\nView[0].AxesFormatZ = "%.0f";\n', "mikado")], svg=False)
    gui("draw_general_axes", 'Include "t1.geo";\nMesh 2;\n' + ROT,
        [(f"General.Axes = {a};\nGeneral.AxesTicsX = {a + 3};\nGeneral.AxesMikado = {a % 2};\n", f"gaxes{a}") for a in range(1, 6)] +
        [("General.SmallAxes = 1;\nGeneral.SmallAxesPositionX = -60;\nGeneral.SmallAxesPositionY = 40;\nGeneral.SmallAxesSize = 50;\n"
          'General.AxesLabelX = "x axis";\nGeneral.AxesFormatY = "%.2g";\nGeneral.AxesAutoPosition = 0;\nGeneral.AxesMinX = 0;\n'
          "General.AxesMaxX = 0.1;\nGeneral.AxesMinY = 0;\nGeneral.AxesMaxY = 0.3;\n", "small_axes")], svg=False,
        extra={"t1.geo": None})
    gui("draw_background_image", V["s"] + "General.BackgroundImageFileName = \"t4_image.png\";\n",
        [("General.BackgroundImagePositionX = 10;\nGeneral.BackgroundImagePositionY = 10;\n", "bg_page"),
         ("General.BackgroundImage3D = 1;\nGeneral.BackgroundImageWidth = 2;\nGeneral.BackgroundImageHeight = 1;\n", "bg_3d"),
         ("General.BackgroundGradient = 2;\nGeneral.BackgroundImageFileName = \"\";\n", "gradient2"),
         ("General.BackgroundGradient = 3;\n", "gradient3"), ("General.BackgroundGradient = 4;\n", "gradient4")], svg=False,
        extra={"t4_image.png": None})


def gen_gui_clip_camera():
    scene = 'Include "t5.geo";\nMesh.MeshSizeFactor = 2;\nMesh 3;\n' + ROT
    clip = "General.Clip0A = 1;\nGeneral.Clip0B = 0.2;\nGeneral.Clip0C = 0;\nGeneral.Clip0D = -0.5;\n"
    gui("draw_clip_mesh", scene,
        [(clip + "Mesh.Clip = 1;\nMesh.VolumeFaces = 1;\n", "clip_mesh"),
         ("General.ClipWholeElements = 1;\n", "whole"),
         ("General.ClipOnlyDrawIntersectingVolume = 1;\n", "intersecting"),
         ("General.ClipOnlyVolume = 1;\nGeneral.ClipOnlyDrawIntersectingVolume = 0;\nGeneral.Clip1A = 0;\nGeneral.Clip1B = 1;\n"
          "General.Clip1D = -0.4;\nMesh.Clip = 3;\n", "two_planes"),
         ("Geometry.Clip = 1;\nGeneral.ClipPositionX = 10;\nGeneral.ClipFactor = 3;\n", "geom_clip")], extra={"t5.geo": None})
    gui("draw_clip_view", V["s"] + ROT,
        [(clip.replace("-0.5", "-3") + "View[0].Clip = 1;\n", "view_clip"),
         ("General.Clip2A = 0;\nGeneral.Clip2C = 1;\nGeneral.Clip2D = -0.5;\nView[0].Clip = 5;\nView[0].IntervalsType = 1;\n", "view_clip2"),
         ("General.ClipWholeElements = 1;\n", "whole")])
    gui("draw_camera_perspective", 'Include "t5.geo";\nMesh 2;\n' + ROT,
        [("General.Orthographic = 0;\nGeneral.ClipFactor = 2;\n", "persp"),
         ("General.Camera = 1;\nGeneral.CameraAperture = 30;\n", "camera"),
         ("General.CameraEyeSeparationRatio = 3;\nGeneral.CameraFocalLengthRatio = 2;\nGeneral.ScaleX = 1.5;\nGeneral.ScaleY = 1.5;\n", "camera_zoom"),
         ("General.Camera = 0;\nGeneral.Orthographic = 1;\nGeneral.TranslationX = 0.1;\nGeneral.RotationCenterGravity = 0;\n"
          "General.RotationCenterX = 0.5;\nGeneral.Trackball = 1;\nGeneral.TrackballQuaternion0 = 0.2;\nGeneral.TrackballQuaternion3 = 0.9;\n", "quat")],
        extra={"t5.geo": None})


def gen_gui_mesh_geo():
    t5 = 'Include "t5.geo";\nMesh.MeshSizeFactor = 2;\n'
    gui("draw_mesh_surface_volume_colors", t5 + "Mesh 3;\n" + ROT,
        [(f"Mesh.SurfaceFaces = 1;\nMesh.VolumeFaces = 1;\nMesh.ColorCarousel = {c};\n", f"carousel{c}") for c in range(4)] +
        [("Mesh.Explode = 0.7;\nMesh.SurfaceEdges = 0;\nMesh.VolumeEdges = 1;\n", "explode"),
         ("Mesh.Light = 0;\nMesh.Explode = 1;\n", "nolight"),
         ("Mesh.Light = 1;\nMesh.LightTwoSide = 0;\nMesh.SmoothNormals = 1;\nMesh.AngleSmoothNormals = 60;\n", "smooth"),
         ("Mesh.DrawSkinOnly = 1;\nMesh.LightLines = 2;\n", "skin")], svg=False, extra={"t5.geo": None})
    gui("draw_mesh_labels_normals", 'Include "t1.geo";\nMesh.MeshSizeFactor = 3;\nMesh 2;\n',
        [(f"Mesh.NodeLabels = 1;\nMesh.SurfaceLabels = 1;\nMesh.LineLabels = 1;\nMesh.LabelType = {lt};\n", f"labels{lt}") for lt in range(5)] +
        [("Mesh.NodeLabels = 0;\nMesh.SurfaceLabels = 0;\nMesh.LineLabels = 0;\nMesh.Normals = 0.02;\nMesh.Tangents = 0.02;\n", "normals"),
         ("Mesh.Points = 1;\nMesh.PointType = 1;\nMesh.PointSize = 6;\nMesh.LineWidth = 3;\n", "spheres")], svg=True,
        extra={"t1.geo": None})
    gui("draw_mesh_quality_filters", t5 + "Mesh 3;\n" + ROT,
        [("Mesh.VolumeFaces = 1;\nMesh.QualityType = 2;\nMesh.QualityInf = 0.3;\nMesh.QualitySup = 0.8;\n", "quality"),
         ("Mesh.QualityInf = 0;\nMesh.QualitySup = 0;\nMesh.RadiusInf = 0.02;\nMesh.RadiusSup = 0.5;\n", "radius"),
         ("Mesh.RadiusInf = 0;\nMesh.RadiusSup = 0;\nMesh.VolumeLabels = 1;\nMesh.LabelSampling = 5;\n", "vol_labels")], svg=False,
        extra={"t5.geo": None})
    gui("draw_mesh_partitions", t5 + "Mesh 3;\nPartitionMesh 4;\n" + ROT,
        [("Mesh.ColorCarousel = 3;\nMesh.SurfaceFaces = 1;\n", "parts"),
         ("Mesh.VolumeFaces = 1;\nMesh.Explode = 0.8;\n", "parts_vol")], svg=False, extra={"t5.geo": None})
    for o in (2,):
        gui(f"draw_mesh_high_order{o}", f'SetFactory("OpenCASCADE");\nSphere(1) = {{0, 0, 0, 1}};\nMesh.MeshSizeMax = 0.8;\n'
            f'Mesh.ElementOrder = {o};\nMesh 3;\n' + ROT,
            [("Mesh.SurfaceFaces = 1;\nMesh.NumSubEdges = 4;\n", "faces"),
             ("Mesh.VolumeFaces = 1;\nMesh.SurfaceFaces = 0;\nMesh.Clip = 1;\nGeneral.Clip0A = 1;\nMesh.NumSubEdges = 1;\n", "clipped"),
             ("Mesh.Clip = 0;\nMesh.NodeLabels = 1;\nMesh.Points = 1;\n", "nodes")], svg=(o == 2))
    gui("draw_mesh_quads_hexes_prisms_pyramids", 'Merge "mixed.msh";\n' + ROT,
        [("Mesh.VolumeFaces = 1;\nMesh.Explode = 0.8;\n", "vol"), ("Mesh.VolumeFaces = 0;\nMesh.SurfaceFaces = 1;\nMesh.Dual = 1;\n", "dual"),
         ("Mesh.Dual = 0;\nMesh.Voronoi = 1;\n", "voronoi")], svg=False, extra={"mixed.msh": mixed_msh()})
    gui("draw_geometry_styles", 'SetFactory("OpenCASCADE");\nBox(1) = {0, 0, 0, 1, 1, 1};\nSphere(2) = {1, 1, 1, 0.5};\n'
        'BooleanUnion{Volume{1}; Delete;}{Volume{2}; Delete;}\n' + ROT,
        [(f"Geometry.SurfaceType = {st};\nGeometry.PointType = {st % 2};\nGeometry.CurveType = {st};\nGeometry.PointSize = 6;\n"
          "Geometry.CurveWidth = 3;\n", f"style{st}") for st in range(3)] +
        [("Geometry.Normals = 30;\nGeometry.Tangents = 30;\n", "normals"),
         ("Geometry.PointLabels = 1;\nGeometry.CurveLabels = 1;\nGeometry.SurfaceLabels = 1;\nGeometry.VolumeLabels = 1;\nGeometry.LabelType = 2;\n", "labels"),
         ("Geometry.LabelType = 3;\nGeometry.Light = 0;\nGeometry.HighlightOrphans = 1;\n", "labels3"),
         ("Geometry.LabelType = 4;\nGeometry.LightTwoSide = 0;\nGeometry.Transform = 1;\n", "labels4")], svg=False)


def gen_gui_print():
    sc = V["s"] + ROT
    # (EpsQuality = 0, raster output, and EpsCompress = 1 differ from run to run: left out)
    for k, o in {
                 "bsp_nocull": "Print.EpsQuality = 2;\nPrint.EpsOcclusionCulling = 0;\nPrint.EpsBestRoot = 0;\n",
                 "nosort_ps3": "Print.EpsQuality = 3;\nPrint.EpsPS3Shading = 1;\nPrint.Background = 1;\n",
                 "factors_notext": "Print.EpsLineWidthFactor = 3;\nPrint.EpsPointSizeFactor = 2;\nPrint.Text = 0;\nPrint.Background = 1;\n"}.items():
        body = sc + o + "".join(f'Print "out.{e}";\n' for e in ("eps", "ps", "pdf", "svg"))
        geo(f"print_gl2ps_{k}", body + "Exit;\n", kind="gui")
        CASES[f"print_gl2ps_{k}"] = (CASES[f"print_gl2ps_{k}"][0] + " ; " + PDF_DATE,) + CASES[f"print_gl2ps_{k}"][1:]
    geo("print_tex_options", sc + 'Print "a.tex";\nPrint.TexAsEquation = 1;\nPrint.TexForceFontSize = 1;\nPrint.TexWidthInMm = 80;\n'
        'Print "b.tex";\nPrint.TexWidthInMm = 0;\nPrint "c.tex";\nExit;\n', kind="gui")
    for k, o in {"default": "", "no2d_axis": "Print.PgfTwoDim = 0;\nPrint.PgfExportAxis = 1;\n",
                 "horizontal": "Print.PgfHorizontalBar = 1;\nPrint.PgfExportAxis = 1;\n"}.items():
        geo(f"print_pgf_{k}", V["s"] + V["v"].replace('"v"', '"v2"') + "View[1].Visible = 0;\n" + o +
            'Print "out.pgf";\nView[1].Visible = 1;\nPrint "two.pgf";\nView[0].ShowScale = 0;\nView[1].ShowScale = 0;\nPrint "none.pgf";\n'
            'Print "out.tikz";\nExit;\n', kind="gui")
    geo("print_gif_options", sc + "".join(f'Print.GifDither = {d};\nPrint.GifSort = {s};\nPrint.GifInterlace = {i};\n'
                                          f'Print.GifTransparent = {t};\nPrint "g{d}{s}{i}{t}.gif";\n'
                                          for d, s, i, t in ((1, 0, 0, 0), (0, 0, 1, 1), (1, 1, 1, 0))) + "Exit;\n", kind="gui")
    # (Print.Width/Height hang the gold under Xvfb: left out)
    geo("print_jpeg_background", sc + 'Print.JpegQuality = 30;\nPrint.JpegSmoothing = 50;\nPrint "q30.jpg";\n'
        'Print.Background = 1;\nPrint "bg.svg";\nPrint "bg.ppm";\nPrint.CompositeWindows = 1;\nPrint "composite.png";\nExit;\n', kind="gui")
    # X3D export of views (needs the vertex arrays built by drawing)
    for k, (scene, o) in {"surface": (model_view(2, size=0.3), ""), "volume_vector": (V["v"] + V["s"], "Print.X3dTransparency = 0.5;\n"),
                          "options": (model_view(3, size=0.5), "Print.X3dPrecision = 1e-3;\nPrint.X3dCompatibility = 1;\nPrint.X3dRemoveInnerBorders = 1;\n"),
                          "mesh_and_view": (model_view(3, size=0.5), "Print.X3dSurfaces = 2;\nPrint.X3dEdges = 1;\nPrint.X3dVertices = 1;\n"
                                            "Print.X3dVolumes = 1;\nPrint.X3dColorize = 1;\n")}.items():
        geo(f"x3d_view_{k}", scene + o + 'Draw;\nSave View[0] "view.x3d";\nPrint "out.x3d";\n'
            + ('Save View[1] "view1.x3d";\n' if "vector" in k else "") + "Exit;\n", kind="gui")


def gen_gui_data():
    for g in "TH":
        gui(f"draw_adaptive_{g}", monomial_view("hi", g, 3, n=2) + monomial_view("hv", g, 2, kind="V", n=2) + ROT +
            "View[0].MaxRecursionLevel = 3;\nView[0].TargetError = 1e-3;\nView[0].AdaptVisualizationGrid = 1;\n"
            "View[1].MaxRecursionLevel = 2;\nView[1].TargetError = -1;\nView[1].AdaptVisualizationGrid = 1;\nView[1].OffsetY = 3;\n",
            [("", "adapt"), ("View[0].IntervalsType = 1;\nView[1].VectorType = 2;\n", "adapt_iso"),
             ("View[0].MaxRecursionLevel = 1;\nView[0].IntervalsType = 3;\n", "adapt_level1")], svg=(g == "T"))
    gui("draw_adaptive_model_order2", model_view(3, size=0.6, order=2, exprs=["Sin(5*x)*Cos(4*y)+z"]) + ROT,
        [("View[0].MaxRecursionLevel = 2;\nView[0].TargetError = -1;\nView[0].AdaptVisualizationGrid = 1;\n", "adapt"),
         ("View[0].IntervalsType = 1;\nView[0].NbIso = 15;\n", "adapt_iso"),
         ("View[0].AdaptVisualizationGrid = 0;\n", "plain")], svg=False)
    mixed = MSH_MESH + "".join(nodedata("temp", t, 0.1 * t, 1, [[i, num(fs(x, y, 0, t))] for i, (x, y) in enumerate(
        [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1), (0, 2), (1, 2)], 1)]) for t in range(3))
    mixed += nodedata("vel", 0, 0, 3, [[i, 1, -0.3 * i, 0.5] for i in range(1, 9)])
    mixed += "$ElementData\n1\n\"pressure\"\n1\n0\n3\n0\n1\n5\n1 1.5\n2 2.5\n3 3.5\n4 4.5\n5 5.5\n$EndElementData\n"
    mixed += ("$ElementNodeData\n1\n\"stress\"\n1\n0\n3\n0\n9\n2\n2 3 " + " ".join(["1 0 0 0 2 0 0 0 3"] * 3) +
              "\n3 3 " + " ".join(["0 1 0 1 0 0 0 0 -1"] * 3) + "\n$EndElementNodeData\n")
    gui("draw_model_based_types", 'Merge "data.msh";\n',
        [("View[1].Visible = 0;\nView[2].Visible = 0;\nView[3].Visible = 0;\nView[0].TimeStep = 2;\nView[0].IntervalsType = 1;\n", "node_iso"),
         ("View[0].Visible = 0;\nView[1].Visible = 1;\nView[1].VectorType = 4;\nView[1].GlyphLocation = 2;\n", "vel"),
         ("View[1].Visible = 0;\nView[2].Visible = 1;\nView[2].IntervalsType = 3;\nView[2].ShowElement = 1;\n", "elementdata"),
         ("View[2].Visible = 0;\nView[3].Visible = 1;\nView[3].TensorType = 6;\n", "tensor_ellipsoid"),
         ("View[3].TensorType = 7;\nMesh.SurfaceEdges = 1;\n", "tensor_frame")], extra={"data.msh": mixed})
    gui("draw_model_3d_iso_vector", model_view(3, 1, size=0.35) + model_view(3, 3, size=0.35).split("Mesh 3;\n", 1)[1]
        .replace("View = 0", "View = 1") + ROT,
        [("View[0].IntervalsType = 1;\nView[0].NbIso = 6;\nView[1].Visible = 0;\n", "isosurfaces"),
         ("View[0].Visible = 0;\nView[1].Visible = 1;\nView[1].VectorType = 3;\nView[1].Sampling = 2;\n", "pyramids"),
         ("View[1].VectorType = 6;\nView[1].Sampling = 1;\nView[1].GlyphLocation = 2;\n", "comets"),
         ("View[1].VectorType = 5;\nView[1].DisplacementFactor = 0.5;\nView[1].ExternalView = 0;\nView[0].Visible = 0;\n", "displacement_ext")],
        svg=False)
    gui("draw_list_order2_and_strings", view("o2", elements("S", "LTQSHI", order=2, n=1) + elements("V", "TQ", order=2, n=1, row=2), strings=True) + ROT,
        [("", "o2"), ("View[0].AdaptVisualizationGrid = 1;\nView[0].MaxRecursionLevel = 2;\n", "o2_adapt"),
         ("View[0].IntervalsType = 1;\n", "o2_adapt_iso")], svg=False)
    gui("draw_alias_combined_views", D["s3"] + "Alias View[0];\nAliasWithOptions View[0];\n" + ROT +
        "View[1].OffsetX = 6;\nView[1].IntervalsType = 3;\nView[2].OffsetY = 4;\nView[2].Visible = 1;\n",
        [("", "aliases"), ("Delete View[0];\n", "orig_deleted"),
         ("Combine ElementsFromAllViews;\n", "combined")], svg=False)

# near-duplicates of other cases, dropped to keep the group small
DROP = {"plugin_MinMax_overtime", "plugin_MinMax_argument", "plugin_MinMax_overtime_argument_model",
        "plugin_Isosurface_lines", "plugin_Isosurface_extract_pos", "plugin_CutBox_line_v1w1",
        "plugin_CutBox_noboundary_points", "plugin_CutPlane_lines_to_points", "plugin_CutPlane_vector",
        "image_merge_pgm", "image_merge_pbm", "plugin_Distance_line", "plugin_Skin_tensor",
        "plugin_Gradient_model", "plugin_Curl_model", "plugin_Divergence_model", "plugin_MathEval_interp",
        "plugin_HarmonicToTime_model", "plugin_ModulusPhase_model", "plugin_ExtractElements_hidden",
        "plugin_StreamLines_surface", "plugin_Annotate_2d_top", "plugin_Triangulate_3dpoints",
        "plugin_Scal2Tens_4comp", "plugin_Scal2Vec_x_only", "plugin_CutGrid_tensor", "plugin_CutSphere_tensor",
        "plugin_CutSphere_surface", "plugin_Crack_missing_group", "plugin_VoroMetal_missing_file",
        "model_med_nodedata9", "x3d_view_surface", "list_all24_save_msh_nomesh", "list_all24_save_msh41",
        "adapt_monomial_o3_L", "adapt_monomial_o3_Q", "probe_list_S", "plugin_CutBox_flat_w1",
        "plugin_CutParametric_points_list", "plugin_CutPlane_surface_to_lines", "plugin_Isosurface_vector",
        "plugin_Isosurface_surface", "plugin_Lambda2_model", "plugin_MakeSimplex_S", "plugin_Remove_strings",
        "plugin_Skin_quads", "plugin_StreamLines_timestep1", "plugin_Particles_first_order", "plugin_Integrate_dim1",
        "plugin_Eigenvectors_2d", "plugin_Eigenvalues_all", "plugin_ExtractElements_model",
        "plugin_MathEval_model_dimension", "plugin_ModifyComponents_step", "plugin_Transform_tensor",
        "plugin_Warp_model_scalar_normal", "plugin_GaussPoints_dim2", "plugin_Summation_model", "plugin_CutMesh_nosplit",
        "plugin_Distance_pde", "plugin_NearToFarField_list_surface", "plugin_FieldFromAmplitudePhase_not_complex",
        "plugin_SpanningTree_surfaces_auto", "plugin_ExtractEdges_boundary", "plugin_AnalyseMeshQuality_recompute",
        "plugin_Crack_bad_dimension", "msh_data_unknown_element", "draw_intervals2_all_types",
        "draw_intervals3_all_types", "print_pgf_no2d_axis"}


# ---------------------------------------------------------------- main
if __name__ == "__main__":
    import sys
    for name in [n for n in list(globals()) if n.startswith("gen_")]:
        globals()[name]()
    drop = {c.lower() for c in DROP}
    assert drop <= set(CASES), drop - set(CASES)
    for cid in drop:
        del CASES[cid]
    only = sys.argv[1:]
    for d in HERE.iterdir():
        if d.is_dir() and (d / "cmd").is_file() and (not only or any(d.name.startswith(o) for o in only)):
            shutil.rmtree(d)
    for cid, (cmd, text, kind) in sorted(CASES.items()):
        if only and not any(cid.startswith(o) for o in only):
            continue
        d = HERE / cid
        d.mkdir()
        for name, content in text.items():
            if content is None:
                shutil.copy(next(SRC.glob(f"**/{name}")), d / name)
            elif isinstance(content, bytes):
                (d / name).write_bytes(content)
            else:
                (d / name).write_text(content)
        (d / "cmd").write_text(cmd + "\n")
        (d / "kind").write_text(kind + "\n")
    print(f"{len(CASES)} cases")
