#!/usr/bin/env python3
"""Generate the grading cases.

  gen_cases.py SRC OUT            (SRC = Gmsh source tree, e.g. /src/gmsh)

Each case is a folder OUT/<family>/<id>/ holding its input files, `cmd` (one bash command run in
that folder; $GMSH is the gmsh executable, python3 finds gmsh.py on PYTHONPATH) and `kind`
(cli, py or gui; gui cases get an X display). Families:

  cli      every command-line option in the manual, plus bad arguments
  algo     every 1D/2D/3D algorithm, recombination, subdivision, high order, optimisers,
           partitioning, refinement on a pool of built-in and OpenCASCADE models
  opt      every numeric Mesh.* and Geometry.* option set away from its default
  fmt      every mesh, geometry and view output format, and reading each one back
  post     every plugin on scalar, vector, 3D and model-based views; view save formats
  mutate   broken .geo inputs (errors and warnings)
  gui      Print in every image format; every numeric drawing option (General, Geometry, Mesh,
           View, Print) away from its default, printed to PNG and SVG
  api      the Python API scripts in api/, and upstream's own (tutorials/python,
           examples/api), run as upstream's CTest runs them
  suite    every .geo under tutorials/, examples/ and benchmarks/, run as upstream's CTest runs them
           (`gmsh FILE -3 -nopopup -o FILE.case.msh`)
  f_<group> hand-written feature cases (features/<group>/)

With GOLD_GMSH set (a Gmsh executable), fmt also gets cases that read MED and CGNS files written
by that Gmsh (fixtures made here), so reading is checked on files the program under test did not
write itself.

Upstream's material is not copied into the suite cases: their `tree` file names the folder of
SRC the runner copies into the working folder first (tutorials/python scripts read files from
../).
"""
import json, random, re, shutil, sys
from pathlib import Path

SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2])
TUT, EX = SRC / "tutorials", SRC / "examples"
HERE = Path(__file__).resolve().parent
N = 0


def case(family, cid, cmd, files=(), kind="cli", text=None):
    """text: {name: content} written into the case folder."""
    global N
    d = OUT / family / re.sub(r"[^A-Za-z0-9_.+-]", "_", cid)
    assert not d.exists(), d
    d.mkdir(parents=True)
    todo, seen = [Path(f) for f in files], set()
    for name, content in (text or {}).items():   # files a generated input refers to
        todo += [dd / x for x in re.findall(r'"([^"/]+\.\w+)"', content) for dd in (TUT, EX / "boolean")
                 if (dd / x).is_file() and x != name]
    while todo:   # copy each input and every sibling file it Includes/Merges, recursively
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f); shutil.copy(f, d / f.name)
        if f.suffix == ".geo":
            todo += [f.parent / x for x in re.findall(r'"([^"/]+\.\w+)"', f.read_text(errors="replace"))
                     if (f.parent / x).is_file()]
    for name, content in (text or {}).items():
        (d / name).write_text(content)
    (d / "cmd").write_text(cmd + "\n")
    (d / "kind").write_text(kind + "\n")
    N += 1


# --- model pools (fast to mesh; built-in and OCC kernels)
def t(n):
    return TUT / f"t{n}.geo"


M2 = {"t1": [t(1)], "t6": [t(6)], "t11": [t(11)], "t16": [t(16)], "fillet": [EX / "boolean/fillet.geo"]}
M3 = {"t2": [t(2)], "t3": [t(3)], "t5": [t(5)], "t16": [t(16)], "boolean": [EX / "boolean/boolean.geo"],
      "primitives": [EX / "boolean/primitives.geo"]}
M13 = [t(13), TUT / "t13_data.stl"]
VIEWS = {"v1": TUT / "view1.pos", "v2": TUT / "view2.pos", "v3": TUT / "view3.pos",
         "v4": TUT / "view4.pos", "v5": TUT / "view5.msh"}


def g(name, files, dim, extra="", out="out.msh"):
    main = Path(files[0]).name
    return f'$GMSH {main} -{dim} -nopopup {extra} -o {out}'.replace("  ", " ")


# --- cli
def gen_cli():
    T1, T5 = [t(1)], [t(5)]
    flags = {
        "0": "-0", "1": "-1", "2": "-2", "3": "-3", "tol": "-3 -tol 1e-3", "bin": "-2 -bin",
        "refine": "-2 -refine", "bary": "-2 -barycentric_refine", "hybrid": "-3 -hybrid",
        "part3": "-3 -part 3", "partw": "-3 -part 3 -part_weight tet 2", "partsplit": "-3 -part 3 -part_split",
        "partnotopo": "-3 -part 3 -part_no_topo", "parttopo": "-3 -part 3 -part_topo",
        "partghosts": "-3 -part 3 -part_ghosts", "partphys": "-3 -part 3 -part_physicals",
        "partnophys": "-3 -part 3 -part_no_physicals", "parttopopro": "-3 -part 3 -part_topo_pro",
        "pnmsh2": "-3 -preserve_numbering_msh2 -format msh2", "saveall": "-3 -save_all",
        "saveparam": "-2 -save_parametric", "savetopo": "-3 -save_topology", "smooth": "-3 -smooth 5",
        "order2": "-3 -order 2", "order3": "-2 -order 3", "opt": "-3 -optimize", "optnetgen": "-3 -optimize_netgen",
        "optthr": "-3 -optimize -optimize_threshold 0.5", "optho": "-2 -order 2 -optimize_ho",
        "homm": "-2 -order 3 -optimize_ho -ho_min 0.3 -ho_max 2 -ho_nlayers 3", "clscale": "-3 -clscale 0.5",
        "clmin": "-3 -clmin 0.05", "clmax": "-3 -clmax 0.1", "clextend": "-2 -clextend 0", "clcurv": "-2 -clcurv 20",
        "aniso": "-2 -aniso_max 5", "smoothratio": "-3 -smooth_ratio 2", "epslc1d": "-1 -epslc1d 1e-4",
        "swap": "-2 -swapangle 10", "rand": "-2 -rand 1e-6", "check": "-check", "ignper": "-2 -ignore_periocity",
        "nodb": "-2 -nodb", "n": "-n -2", "parse": "-parse_and_exit", "save": "-save", "v0": "-2 -v 0",
        "v1": "-2 -v 1", "v4": "-2 -v 4", "v5": "-2 -v 5", "v99": "-2 -v 99", "log": "-2 -log run.log",
        "string": '-2 -string "Mesh.MeshSizeFactor=0.5;"', "noenv": "-2 -noenv", "nolocale": "-2 -nolocale",
        "cpu": "-2 -cpu", "nt1": "-2 -nt 1", "numsub": "-2 -numsubedges 4", "link": "-2 -link 1",
    }
    for algo in ["meshadapt", "auto", "initial2d", "del2d", "front2d", "bamg", "delquad", "pack", "quadqs",
                 "del3d", "front3d", "mmg3d", "hxt", "initial3d", "rtree", "nonsense"]:
        flags["algo_" + algo] = f"-3 -algo {algo}"
    for k, f in flags.items():
        for mname, m in (("t1", T1), ("t5", T5)):
            if mname == "t1" and re.search(r"-3|part|order 2 -opt|hybrid|tol", f):
                continue
            case("cli", f"{k}_{mname}", f"$GMSH {m[0].name} {f} -nopopup -o out.msh", m)
    for what in ["-version", "-info", "-help", "-help_options", "", "-foo", "-order", "-clscale",
                 "-setnumber", "nofile.geo -2", "t1.geo -2 -o out.unknownext", "t1.geo -4",
                 "t1.geo -format nonsense -2", "t1.geo -part -2"]:
        case("cli", "misc_" + (what or "noargs"), f"$GMSH {what} -nopopup", [t(1)])
    # files and views
    case("cli", "merge_views", "$GMSH t1.geo view1.pos view2.pos -2 -nopopup -o out.msh", [t(1), VIEWS["v1"], VIEWS["v2"]])
    case("cli", "combine", "$GMSH view1.pos view1.pos -combine -nopopup -0 -o out.pos", [VIEWS["v1"]])
    case("cli", "convert", "$GMSH -convert view1.pos view5.msh -nopopup; rc=$?; ls; exit $rc", [VIEWS["v1"], VIEWS["v5"]])
    case("cli", "new", "$GMSH t1.geo -new t5.geo -2 -nopopup -o out.msh", [t(1), t(5)])
    case("cli", "merge", "$GMSH t1.geo -merge view1.pos -2 -nopopup -o out.msh", [t(1), VIEWS["v1"]])
    case("cli", "open", "$GMSH -open t1.geo -2 -nopopup -o out.msh", [t(1)])
    case("cli", "bgm", "$GMSH t1.geo -bgm t7_bgmesh.pos -2 -nopopup -o out.msh", [t(1), TUT / "t7_bgmesh.pos"])
    case("cli", "reclassify", "$GMSH t13_data.stl -reclassify 40 -2 -nopopup -o out.msh", M13)
    case("cli", "reparam", "$GMSH t13_data.stl -reparam 40 -2 -nopopup -o out.msh", M13)
    case("cli", "option_file", "$GMSH t1.geo -option my.opt -2 -nopopup -o out.msh", [t(1)],
         text={"my.opt": "Mesh.Algorithm = 5;\nMesh.MeshSizeFactor = 0.7;\n"})
    case("cli", "setnumber", "$GMSH t21.geo -setnumber nb 3 -2 -nopopup -o out.msh", [t(21)])
    case("cli", "dash_stdin", "echo 'Point(1)={0,0,0}; Printf(\"hello %g\", 2);' | $GMSH - -nopopup", [])
    case("cli", "match", "$GMSH t1.geo -2 -match -nopopup -o out.msh", [t(1)])


# --- algo
def gen_algo():
    for mname, m in M2.items():
        for a in [1, 2, 3, 5, 6, 7, 8, 9, 11]:
            case("algo", f"2d_a{a}_{mname}", g(mname, m, 2, f'-string "Mesh.Algorithm={a};"'), m)
        for ra in [0, 1, 2, 3]:
            case("algo", f"recomb_ra{ra}_{mname}", g(mname, m, 2, f'-string "Mesh.RecombineAll=1;Mesh.RecombinationAlgorithm={ra};"'), m)
        for s in [1, 2, 3]:
            case("algo", f"subdiv{s}_{mname}", g(mname, m, 2, f'-string "Mesh.SubdivisionAlgorithm={s};"'), m)
        for o in [2, 3, 4]:
            for ho in [0, 1, 2, 3, 4]:
                if o == 4 and ho not in (0, 2):
                    continue
                case("algo", f"ho_o{o}_h{ho}_{mname}", g(mname, m, 2, f'-string "Mesh.ElementOrder={o};Mesh.HighOrderOptimize={ho};"'), m)
        case("algo", f"serendip_{mname}", g(mname, m, 2, '-string "Mesh.ElementOrder=2;Mesh.SecondOrderIncomplete=1;"'), m)
        case("algo", f"curv_{mname}", g(mname, m, 2, '-string "Mesh.MeshSizeFromCurvature=12;"'), m)
        case("algo", f"lapl_{mname}", g(mname, m, 2, '-string "Mesh.Smoothing=10;Mesh.Algorithm=1;"'), m)
    for mname, m in M3.items():
        for a in [1, 3, 4, 7, 9, 10]:
            case("algo", f"3d_a{a}_{mname}", g(mname, m, 3, f'-string "Mesh.Algorithm3D={a};"'), m)
        for o in [2, 3]:
            case("algo", f"3d_o{o}_{mname}", g(mname, m, 3, f'-string "Mesh.ElementOrder={o};Mesh.HighOrderOptimize=2;"'), m)
        for opt in ["Mesh.Optimize=0;", "Mesh.OptimizeNetgen=1;", "Mesh.Optimize=1;Mesh.OptimizeThreshold=0.6;",
                    "Mesh.Recombine3DAll=1;", "Mesh.Recombine3DAll=1;Mesh.Recombine3DLevel=2;",
                    "Mesh.SubdivisionAlgorithm=2;", "Mesh.Algorithm3D=10;Mesh.Optimize=1;",
                    "Mesh.Algorithm=8;Mesh.RecombineAll=1;Mesh.Recombine3DAll=1;"]:
            case("algo", f"3dopt_{re.sub('[^A-Za-z0-9]+', '', opt)}_{mname}", g(mname, m, 3, f'-string "{opt}"'), m)
        for np_ in [2, 5]:
            for po in ["", "Mesh.PartitionCreateTopology=0;", "Mesh.PartitionCreateGhostCells=1;",
                       "Mesh.PartitionCreatePhysicals=0;", "Mesh.PartitionSplitMeshFiles=1;",
                       "Mesh.PartitionOldStyleMsh2=1;Mesh.MshFileVersion=2.2;", "Mesh.PartitionTetWeight=3;"]:
                case("algo", f"part{np_}_{re.sub('[^A-Za-z0-9]+', '', po) or 'def'}_{mname}",
                     g(mname, m, 3, f'-part {np_} -string "{po}"' if po else f"-part {np_}"), m)
        case("algo", f"refine2_{mname}", g(mname, m, 3, "-refine -refine"), m)
    # discrete geometry: STL remeshing, compounds, homology via tutorials with options
    for ang in [20, 40, 90]:
        case("algo", f"stl_class{ang}", f'$GMSH t13.geo -2 -nopopup -setnumber angle {ang} -o out.msh', M13)
    for a3 in [1, 10]:
        case("algo", f"stl_vol{a3}", f'$GMSH t13.geo -3 -nopopup -string "Mesh.Algorithm3D={a3};" -o out.msh', M13)


# --- opt: every numeric option from the manual, away from its default
def parse_opts(fname):
    s = (SRC / "doc/texinfo" / fname).read_text()
    out = []
    for m in re.finditer(r"@item (\S+)\n(.*?)\nDefault value: @code\{(.*?)\}", s, re.S):
        name, desc, dv = m.group(1), m.group(2), m.group(3)
        if not re.fullmatch(r"-?[\d.]+(e[-+]?\d+)?", dv):
            continue
        out.append((name, desc, float(dv)))
    return out


def alt(desc, dv):
    """A value different from the default that the option should accept."""
    vals = [int(x) for x in re.findall(r"(\d+):", desc)]
    if vals:
        others = [v for v in vals if v != dv]
        return others[len(others) // 2] if others else dv + 1
    if dv in (0, 1) and ("?" in desc or "Enable" in desc or "Display" in desc or "Use " in desc):
        return 1 - dv
    if dv == 0:
        return 1
    return dv * 2 if abs(dv) < 1e6 else dv / 2


FMT_HINT = {"Bdf": "bdf", "Stl": "stl", "Unv": "unv", "Cgns": "cgns", "Med": "med", "Vtk": "vtk",
            "Msh": "msh", "Ply": "ply2", "Save": "msh", "Binary": "msh", "Inp": "inp",
            "Su2": "su2", "X3d": "x3d", "Neu": "neu", "Key": "key", "Off": "off", "Tochnog": "tochnog"}


def gen_opt():
    for name, desc, dv in parse_opts("opt_mesh.texi"):
        v = alt(desc, dv)
        val = repr(v) if not float(v).is_integer() else str(int(v))
        short = name.split(".", 1)[1]
        ext = next((e for k, e in FMT_HINT.items() if k in short), "msh")
        for mname, m, dim in (("t5", [t(5)], 3), ("t16", [t(16)], 3), ("t1", [t(1)], 2)):
            if mname == "t16" and ext == "msh" and "Partition" not in short and "Algorithm" not in short:
                continue
            case("opt", f"{name}_{val}_{mname}", g(mname, m, dim, f'-string "{name}={val};"', f"out.{ext}"), m)
    for name, desc, dv in parse_opts("opt_geometry.texi"):
        v = alt(desc, dv)
        val = repr(v) if not float(v).is_integer() else str(int(v))
        for mname, m in (("t16", [t(16)]), ("t5", [t(5)]), ("boolean", [EX / "boolean/boolean.geo"])):
            case("opt", f"{name}_{val}_{mname}", g(mname, m, 2, f'-string "{name}={val};"', "out.msh") + " && $GMSH " +
                 Path(m[0]).name + f' -0 -nopopup -string "{name}={val};" -o out.geo_unrolled', m)


# --- fmt
MESH_FMTS = ["msh1", "msh2", "msh22", "msh3", "msh4", "msh40", "msh41", "unv", "vtk", "wrl", "mail", "stl",
             "p3d", "mesh", "bdf", "cgns", "med", "diff", "ir3", "inp", "ply2", "celum", "su2", "x3d", "dat",
             "neu", "m", "key", "off", "rad", "obj", "tochnog", "vtu", "pvtu", "matlab"]
EXT = {f: f for f in MESH_FMTS}
EXT.update({"msh1": "msh", "msh2": "msh", "msh22": "msh", "msh3": "msh", "msh4": "msh", "msh40": "msh", "msh41": "msh"})


def gen_fmt():
    models = {"t1": ([t(1)], 2, ""), "t5": ([t(5)], 3, ""), "t1o2": ([t(1)], 2, "-order 2"),
              "t5part": ([t(5)], 3, "-part 3"), "t16": ([t(16)], 3, ""), "t3hex": ([t(3)], 3, ""),
              "t2o3": ([t(2)], 3, "-order 3")}
    for mname, (m, dim, extra) in models.items():
        for f in MESH_FMTS:
            for b in ([""] + (["-bin"] if f.startswith("msh") or f in ("stl", "vtk", "unv", "ply2", "su2", "vtu", "x3d") else [])):
                cid = f"{f}{'_bin' if b else ''}_{mname}"
                out = f"out.{EXT[f]}"
                cmd = g(mname, m, dim, f"{extra} -format {f} {b}", out)
                cmd += (
                    f' ; rc1=$?; echo "step1_rc=$rc1"; '
                    f'$GMSH {out} -0 -nopopup -o back.msh; rc2=$?; echo "step2_rc=$rc2"; '
                    f'[ "$rc1" -eq 0 ] && exit "$rc2" || exit "$rc1"'
                )
                case("fmt", cid, cmd, m)
        for sv in ["Mesh.SaveAll=1;", "Mesh.SaveGroupsOfNodes=1;", "Mesh.SaveGroupsOfElements=1;",
                   "Mesh.SaveElementTagType=2;", "Mesh.SaveElementTagType=3;"]:
            for f in ["unv", "inp", "bdf", "med", "cgns", "vtk", "su2", "msh22"]:
                case("fmt", f"{f}_{re.sub('[^A-Za-z0-9]+', '', sv)}_{mname}",
                     g(mname, m, dim, f'{extra} -format {f} -string "{sv}"', f"out.{EXT[f]}"), m)
    geo_models = {"t16": t(16), "t18": t(18), "t19": t(19), "fillet": EX / "boolean/fillet.geo", "t20": t(20),
                  "t5": t(5), "t1": t(1)}
    for mname, m in geo_models.items():
        files = [m] + ([TUT / "t20_data.step"] if mname == "t20" else [])
        for ext in ["brep", "step", "iges", "xao", "geo_unrolled", "stl", "opt", "pos"]:
            case("fmt", f"geo_{ext}_{mname}",
                 f'$GMSH {m.name} -0 -nopopup -o out.{ext} ; rc1=$?; echo "step1_rc=$rc1"; '
                 f'$GMSH out.{ext} -2 -nopopup -o back.msh; rc2=$?; echo "step2_rc=$rc2"; '
                 f'[ "$rc1" -eq 0 ] && exit "$rc2" || exit "$rc1"', files)
    for tut in sorted(TUT.glob("t*.geo")):
        if tut.stem in ("t17",):
            continue
        extra = [p for p in TUT.glob(tut.stem + "_*")]
        case("fmt", f"unrolled_{tut.stem}", f"$GMSH {tut.name} -0 -nopopup -o out.geo_unrolled", [tut, *extra])
    for vname, v in VIEWS.items():
        for pf in range(0, 11):
            case("fmt", f"view_fmt{pf}_{vname}",
                 f'$GMSH {v.name} -0 -nopopup -string "PostProcessing.Format={pf};" -o out.pos; rc=$?; ls; exit $rc', [v])
        for ext in ["pos", "msh", "txt", "x3d", "stl", "vtk"]:
            case("fmt", f"view_ext_{ext}_{vname}", f"$GMSH {v.name} -0 -nopopup -o out.{ext}", [v])


# --- post
VECTOR_PLUGINS = {"Curl", "Divergence", "Warp", "StreamLines", "Particles", "Lambda2"}
TENSOR_PLUGINS = {"Eigenvalues", "Eigenvectors"}


def gen_post():
    plugins = re.findall(r"@item Plugin\((\w+)\)", (SRC / "doc/texinfo/plugins.texi").read_text())
    for p in plugins:
        views = ["v2"] if p in VECTOR_PLUGINS else (["v1t"] if p in TENSOR_PLUGINS else ["v1", "v3", "v5"])
        for vn in views:
            if vn == "v1t":
                body = 'Merge "view1.pos";\nPlugin(Scal2Tens).NumberOfComponents = 9;\nPlugin(Scal2Tens).Run;\n'
                files = [VIEWS["v1"]]
            else:
                body = f'Merge "{VIEWS[vn].name}";\n'
                files = [VIEWS[vn]]
            body += (f'Plugin({p}).Run;\nPrintf("views: %g", PostProcessing.NbViews);\n'
                     f'For i In {{0:PostProcessing.NbViews-1}}\n  Save View[i] Sprintf("out_%g.pos", i);\nEndFor\n')
            case("post", f"{p}_{vn}", "$GMSH case.geo -parse_and_exit -nopopup", files, text={"case.geo": body})
    # plugins on a meshed model (mesh-based plugins)
    for p in ["AnalyseMeshQuality", "Crack", "MeshSubEntities", "MeshVolume", "SimplePartition", "SpanningTree",
              "HomologyComputation", "ShowNeighborElements", "Skin", "BoundaryAngles", "Distance", "CurvedBndDist",
              "NewView", "Invisible", "MeshSizeFieldView"]:
        body = f'Include "t5.geo";\nMesh 3;\nPlugin({p}).Run;\nSave "out.msh";\nFor i In {{0:PostProcessing.NbViews-1}}\n  Save View[i] Sprintf("out_%g.pos", i);\nEndFor\n'
        case("post", f"{p}_mesh_t5", "$GMSH case.geo -parse_and_exit -nopopup", [t(5)], text={"case.geo": body})
    # view operations from the .geo language
    ops = {"alias": "Alias View[0];", "aliaswc": "AliasWithOptions View[0];", "combel": "Combine ElementsByViewName;",
           "combts": "Combine TimeStepsByViewName;", "copyopts": "CopyOptions View{0, 0};", "delete": "Delete View[0];",
           "hide": "Hide View[0];"}
    for k, op in ops.items():
        body = f'Merge "view1.pos";\nMerge "view1.pos";\n{op}\nFor i In {{0:PostProcessing.NbViews-1}}\n  Save View[i] Sprintf("out_%g.pos", i);\nEndFor\n'
        case("post", f"op_{k}", "$GMSH case.geo -parse_and_exit -nopopup", [VIEWS["v1"]], text={"case.geo": body})


# --- mutate
def gen_mutate():
    rnd = random.Random(20261129)
    sources = [p for p in sorted(TUT.glob("t*.geo")) if p.stem not in ("t17",)]
    sources += [EX / "boolean" / x for x in ["boolean.geo", "fillet.geo", "primitives.geo", "pipe.geo"]]
    kw = ["Point", "Line", "Curve Loop", "Plane Surface", "Surface Loop", "Volume", "Physical", "Extrude",
          "Transfinite", "Recombine", "Field", "For", "If", "Box", "Sphere", "BooleanDifference"]
    for src in sources:
        s = src.read_text()
        extra = [p for p in src.parent.glob(src.stem + "_*")]
        muts = []
        semis = [m.start() for m in re.finditer(";", s)]
        nums = [m.span() for m in re.finditer(r"(?<![\w.])\d+(\.\d+)?(?![\w.])", s)]
        if semis:
            i = rnd.choice(semis); muts.append(("nosemi", s[:i] + s[i + 1:]))
        if nums:
            a, b = rnd.choice(nums); muts.append(("badnum", s[:a] + "xyz" + s[b:]))
            a, b = rnd.choice(nums); muts.append(("bigtag", s[:a] + "99999" + s[b:]))
        muts.append(("trunc", s[: rnd.randrange(len(s) // 3, len(s))]))
        for k in kw:
            if k in s:
                muts.append((f"typo_{k.replace(' ', '')}", s.replace(k, k[:-1] + k[-1].upper() + "x", 1)))
                break
        for br in "{}()":
            idx = [i for i, c in enumerate(s) if c == br]
            if idx:
                i = rnd.choice(idx); muts.append((f"drop{'lbrace rbrace lparen rparen'.split()['{}()'.index(br)]}", s[:i] + s[i + 1:]))
        lines = s.splitlines(True)
        code = [i for i, l in enumerate(lines) if l.strip() and not l.strip().startswith("//")]
        if code:
            i = rnd.choice(code); muts.append(("dupline", "".join(lines[: i + 1] + lines[i:])))
        muts.append(("undefvar", s + "\nx_undefined = y_undefined + 1;\n"))
        muts.append(("badinclude", 'Include "missing_file.geo";\n' + s))
        for name, body in muts:
            case("mutate", f"{src.stem}_{name}", f"$GMSH {src.name} -3 -nopopup -o out.msh", extra, text={src.name: body})


# --- gui
IMG_FMTS = ["png", "jpg", "ppm", "gif", "svg", "pdf", "eps", "ps", "tex", "pgf", "yuv", "bmp", "tga", "pnm", "pgm", "svgz", "epsz"]


def gen_gui():
    scenes = {
        "t5mesh": ([t(5)], 'Include "t5.geo";\nMesh 2;\n'),
        "t16mesh": ([t(16)], 'Include "t16.geo";\nMesh 2;\n'),
        "v1": ([VIEWS["v1"]], 'Merge "view1.pos";\n'),
        "v2": ([VIEWS["v2"]], 'Merge "view2.pos";\n'),
        "v3": ([VIEWS["v3"]], 'Merge "view3.pos";\n'),
        "v4": ([VIEWS["v4"]], 'Merge "view4.pos";\n'),
        "v5": ([VIEWS["v5"]], 'Merge "view5.msh";\n'),
        "t1geo": ([t(1)], 'Include "t1.geo";\n'),
        "anim": ([VIEWS["v1"]], 'Merge "view1.pos";\nMerge "view1.pos";\nCombine TimeSteps;\n'),
    }
    for f in ["mpg", "png", "gif"]:
        case("gui", f"print_{f}_anim_all", "$GMSH case.geo", scenes["anim"][0], kind="gui",
             text={"case.geo": scenes["anim"][1] + f'Print "out.{f}";\nExit;\n'})
    for sname, (files, body) in scenes.items():
        if sname == "anim":
            continue
        for f in IMG_FMTS:
            case("gui", f"print_{f}_{sname}", "$GMSH case.geo", files, kind="gui",
                 text={"case.geo": body + f'Print "out.{f}";\nExit;\n'})
    for texi, scene in [("opt_general.texi", "t5mesh"), ("opt_geometry.texi", "t1geo"), ("opt_mesh.texi", "t5mesh"),
                        ("opt_view.texi", "v1"), ("opt_print.texi", "t5mesh"), ("opt_post.texi", "v3")]:
        for name, desc, dv in parse_opts(texi):
            v = alt(desc, dv)
            val = repr(v) if not float(v).is_integer() else str(int(v))
            sc = scene
            if texi == "opt_view.texi" and re.search(r"Vector|Glyph|Arrow|Tensor|Displacement", name):
                sc = "v2"
            files, body = scenes[sc]
            nm = name.replace("View.", "View[0].") if name.startswith("View.") else name
            text = body + f"{nm} = {val};\nDraw;\nPrint \"out.png\";\nPrint \"out.svg\";\nExit;\n"
            case("gui", f"{name}_{val}_{sc}", "$GMSH case.geo", files, kind="gui", text={"case.geo": text})


# --- guix: interactive GUI sessions driven by gui_session.py
def shortcut_keys():
    keys = []
    for item in re.findall(r"^@item (.+)$", (SRC / "doc/texinfo/shortcuts.texi").read_text(), re.M):
        k = item.split(" or ")[0].strip()
        k = {"Left arrow": "Left", "Right arrow": "Right", "Up arrow": "Up", "Down arrow": "Down"}.get(k, k)
        if "++" in k or " " in k:
            continue
        keys.append(k.replace("Ctrl", "ctrl").replace("Shift", "shift").replace("Alt", "alt"))
    return keys


DIALOGS = {"options": "shift+ctrl+n", "general": "shift+o", "geometry": "shift+g", "mesh": "shift+m",
           "post": "shift+p", "solver": "shift+s", "viewopts": "shift+w", "viewplugins": "shift+u",
           "visibility": "shift+ctrl+v", "statistics": "ctrl+i", "console": "ctrl+l",
           "plugins": "shift+ctrl+u", "open": "ctrl+o", "merge": "shift+ctrl+o", "export": "ctrl+e",
           "new": "ctrl+n", "rename": "ctrl+r", "clipping": "shift+ctrl+c", "manipulator": "shift+ctrl+m",
           "workspace": "shift+ctrl+h"}
WALK = ["Tab", "Tab", "Tab", "shift+Tab", "space", "Return", "Down", "Up", "Right", "Left", "Page_Down"]


def gen_guix():
    rnd = random.Random(42)
    scenes = {"t5": ([t(5)], "t5.geo", [{"key": "2"}, {"wait": 1.0}]),
              "v1": ([VIEWS["v1"], t(1)], "t1.geo view1.pos", []),
              "t16": ([t(16)], "t16.geo", [{"key": "2"}, {"wait": 1.5}]),
              "t3": ([t(3)], "t3.geo", [])}   # ONELAB parameters (DefineConstant) in the tree
    drv = HERE / "gui_session.py"

    def sess(cid, scene, steps):
        files, args, pre = scenes[scene]
        js = json.dumps({"settle": 2.0, "steps": pre + steps})
        case("guix", cid, f"python3 gui_session.py steps.json -- $GMSH {args}", [drv, *files], kind="gui",
             text={"steps.json": js})

    for k in shortcut_keys():
        for sc in ("t5", "v1"):
            sess(f"key_{k}_{sc}", sc, [{"shot": "before"}, {"key": k}, {"wait": 1.0}, {"shot": "after"}])
    for name, k in DIALOGS.items():
        for sc in ("t5", "v1"):
            for seed in range(3):
                steps = [{"key": k}, {"wait": 1.0}, {"shot": "open"}]
                for j in range(36):
                    steps.append({"key": rnd.choice(WALK)})
                    if j % 12 == 11:
                        steps.append({"shot": f"w{j}"})
                steps.append({"key": "Escape"})
                sess(f"dlg_{name}_{sc}_{seed}", sc, steps)
    for sc in scenes:
        for seed in range(8):
            steps = [{"shot": "start"}]
            for j in range(16):
                r = rnd.random()
                if r < 0.3:
                    steps.append({"drag": [rnd.uniform(0.4, 0.9), rnd.uniform(0.2, 0.8), rnd.uniform(0.4, 0.9), rnd.uniform(0.2, 0.8)],
                                  "button": rnd.choice([1, 1, 2, 3]), **({"mods": "shift"} if rnd.random() < 0.2 else {})})
                elif r < 0.5:
                    steps.append({"scroll": [rnd.uniform(0.4, 0.9), rnd.uniform(0.2, 0.8)], "dir": rnd.choice(["up", "down"]), "n": rnd.randint(1, 4)})
                elif r < 0.85:   # the module tree on the left
                    steps.append({"click": [rnd.uniform(0.02, 0.25), rnd.uniform(0.06, 0.9)]})
                else:
                    steps.append({"click": [rnd.uniform(0.4, 0.9), rnd.uniform(0.2, 0.8)], "button": rnd.choice([1, 3])})
                if j % 4 == 3:
                    steps.append({"shot": f"m{j}"})
            sess(f"mouse_{sc}_{seed}", sc, steps)
    # Initial module launch modes (-g/-m/-s/-p), explicit -display, and -watch pattern (click-free)
    for mflag, mname, sc in [
        ('-g -display "$DISPLAY"', "mode_geom_display", "v1"),
        ("-m", "mode_mesh", "t5"),
        ("-s", "mode_solver", "t3"),
        ("-p", "mode_post", "v1"),
    ]:
        files, args, _ = scenes[sc]
        js = json.dumps({"settle": 2.0, "steps": [{"shot": "init"}]})
        case("guix", mname, f"python3 gui_session.py steps.json -- $GMSH {args} {mflag}", [drv, *files],
             kind="gui", text={"steps.json": js})
    watch_js = json.dumps({"settle": 2.0, "steps": [{"wait": 1.0}, {"shot": "watched"}]})
    case("guix", "watch_pattern", 'python3 gui_session.py steps.json -- $GMSH -watch "view*.pos"',
         [drv, VIEWS["v1"]], kind="gui", text={"steps.json": watch_js})


# --- api
def gen_api():
    for p in sorted((HERE / "api").glob("[!_]*.py")):
        data = [HERE / "api/_h.py"] + sorted((SRC / "doc/texinfo").glob("opt_*.texi")) + [TUT / x for x in ("t1.geo", "t3.geo", "t5.geo", "t16.geo", "t13_data.stl", "view1.pos", "view5.msh", "t20_data.step")]
        kind = "gui" if p.stem.startswith("gui_") else "py"
        case("api", p.stem, f"python3 {p.name} -nopopup", [p, *data], kind=kind)


# --- fmt fixtures: MED and CGNS files written by the gold, to be read by the program under test
def gen_fixtures():
    import os, subprocess, tempfile
    gold = os.environ.get("GOLD_GMSH")
    if not gold:
        return
    for m, dim in (("t1", 2), ("t3", 3), ("t5", 3)):
        for ext in ("med", "cgns"):
            with tempfile.TemporaryDirectory() as td:
                shutil.copy(t(int(m[1:])), td)
                r = subprocess.run([gold, f"{m}.geo", f"-{dim}", "-nopopup", "-o", f"in.{ext}"], cwd=td,
                                   capture_output=True, timeout=600)
                if r.returncode != 0 or not (Path(td) / f"in.{ext}").is_file():
                    print(f"fixture {m}.{ext}: the gold cannot write it (rc {r.returncode}); skipped")
                    continue
                for out in ("msh", "vtk"):
                    case("fmt", f"read_{ext}_{m}_{out}", f"$GMSH in.{ext} -0 -nopopup -o out.{out}", [Path(td) / f"in.{ext}"])
                case("fmt", f"read_{ext}_{m}_remesh", f"$GMSH in.{ext} -{dim} -nopopup -o out.msh",
                     [Path(td) / f"in.{ext}"])


# --- suite: upstream's own test material (tutorials, examples, benchmarks)
def tree_case(family, rel, base, cmd, kind):
    global N
    d = OUT / family / re.sub(r"[^A-Za-z0-9_.+-]", "_", rel.replace("/", "__"))
    assert not d.exists(), d
    d.mkdir(parents=True)
    (d / "cmd").write_text(cmd + "\n"); (d / "kind").write_text(kind + "\n"); (d / "tree").write_text(base + "\n")
    N += 1


_NOPOPUP_NOOP_API = frozenset({"examples/api/gui.py", "examples/api/split_window.py"})


def gen_suite():
    for top in ("tutorials", "examples", "benchmarks"):
        for f in sorted((SRC / top).rglob("*.geo")):
            rel = str(f.relative_to(SRC))
            base = str(f.parent.relative_to(SRC))
            tree_case("suite", rel, base, f"cd {base} && $GMSH {f.name} -3 -nopopup -o {f.stem}.case.msh", "cli")
    for top in ("tutorials/python", "examples/api"):
        for f in sorted((SRC / top).glob("*.py")):
            rel = str(f.relative_to(SRC))
            if rel in _NOPOPUP_NOOP_API:
                continue
            tree_case("api", rel, str(f.parent.parent.relative_to(SRC)),
                      f"cd {f.parent.relative_to(SRC)} && python3 {f.name} -nopopup", "py")


# --- f_<group>: hand-written feature cases (features/<group>/<case>/{cmd,kind,inputs})
def gen_feat():
    for gdir in sorted(p for p in (HERE / "features").iterdir() if p.is_dir()):
        for c in sorted(p for p in gdir.iterdir() if p.is_dir() and (p / "cmd").is_file()):
            d = OUT / f"f_{gdir.name}" / c.name
            shutil.copytree(c, d)
            global N
            N += 1


if __name__ == "__main__":
    if OUT.exists():
        shutil.rmtree(OUT)
    for fam in sys.argv[3:] or ["suite", "cli", "algo", "opt", "fmt", "fixtures", "post", "mutate", "gui", "guix", "api", "feat"]:
        n0 = N
        globals()["gen_" + fam]()
        print(f"{fam:8s} {N - n0:5d} cases")
    print(f"total    {N:5d} cases in {OUT}")
