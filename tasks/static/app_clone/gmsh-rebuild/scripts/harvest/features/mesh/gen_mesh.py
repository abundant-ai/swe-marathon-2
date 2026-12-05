#!/usr/bin/env python3
"""Harvest round 3, group mesh: hand-written feature cases.

  gen_mesh.py OUT      writes OUT/<case_id>/{cmd,kind,inputs}
"""
import re, shutil, sys
from pathlib import Path

OUT = Path(sys.argv[1])
CASES = {}
DROP = set("""rc_plate_ra0_topo0 rc_plate_ra1_topo20 rc_plate_ra2_topo0 rc_plate_ra3_topo20 rc_bipartite_lshape
rc3d_rtree_l1_c1 rc3d_rtree_l2_c2 rc3d_rtree_l0_c4 qqs_sizemap2_fillet qqs_topo110_fillet ho3d_cylhole_o3_h3
ho3d_cylhole_o4_h4 opt_netgen_threshold_6 fld_threshold_plain_a6 fld_threshold_sigmoid_a5 fld_threshold_stop_a6
ls_cutmesh_2d_cyl3 per2d_curves_a5 per2d_curves_a6 a3d_random_factor3d a3d_tolerance_initial a3d_delaunay_maxiter
a2d_old_initial_delaunay a3d_algoswitch_failure a2d_initial_only_wrongsize opt_smooth_ratio opt_smoothing_3d
size_extend_2 size_lc_integration part_simple_x4
qqs_boolean opt_cmd_diskquadrangulation qqs_topo1_fillet qqs_plate opt_cmd_quadquasistructured
qqs_boldness_scaling opt_cmd_quadcavityremeshing""".split())




def case(cid, files, cmd=None, kind="cli", dim=None):
    """files: {name: text}; cmd default meshes case.geo in `dim` and writes out.msh."""
    assert re.fullmatch(r"[a-z0-9_-]+", cid), cid
    assert cid not in CASES, cid
    if cmd is None:
        cmd = f"$GMSH case.geo -{dim} -nopopup -o out.msh"
    CASES[cid] = (files, cmd, kind)



GROUP_RULES = [(g, re.compile(rx)) for g, rx in [
    ("bl2d_naca_layers_a", r"bl2d_naca_(quads_fan|tris|betalaw|fanelements)$"),
    ("bl2d_naca_layers_b", r"bl2d_naca_(fansizes|sizeslist|intersect|sizefar)$"),
    ("bl2d_naca_algos", r"bl2d_naca_(algo5|algo1|recombine)$"),
    ("bl2d_naca_ho_fastcurving", r"bl2d_naca_(order2|order3_fastcurve_outer\d)$"),
    ("bl2d_naca_ho_other", r"bl2d_naca_(fastcurve_newalgo|order2_elastic)$"),
    ("blext_cube_a", r"blext_cube_(outward|tets|scalelast)$"),
    ("blext_cube_b", r"blext_cube_(two_index|view_thickness)$"),
    ("blext_2d", r"blext_2d_"),
    ("qt_transl_quadsrc", r"qt_transl_quadsrc_"), ("qt_transl_trisrc", r"qt_transl_trisrc_"),
    ("qt_rotate_axis", r"qt_rotate_axis_"), ("qt_transfquadtri", r"qt_transfquadtri_"),
    ("tf_quad_arrangements", r"tf_quad_"), ("tf_tri_3sided", r"tf_tri_"), ("tf_six_curves", r"tf_six_"),
    ("tf_mismatch_progressions", r"tf_(mismatch_|flexible_blossom|beta_progression)"),
    ("tf_hex_volumes", r"tf_hex_(tets_alternate|tets_right|mixed_prisms|corners_recomb)$"),
    ("tf_hex_high_order", r"tf_hex_order"), ("tf_prism_volumes", r"tf_(prism_|volume_bad_corners)"),
    ("rc_bipartite", r"rc_bipartite_"), ("rc_plate_algorithms", r"rc_plate_ra"),
    ("rc_plate_misc", r"rc_plate_(minqual|delquad_blossomfull|frontal_angle)$"), ("rc3d_rtree_hexdom", r"rc3d_rtree_"),
    ("ho3d_sphere_o4_o5", r"ho3d_sphere_o"), ("ho3d_cylhole_o2", r"ho3d_cylhole_o2_"), ("ho3d_cylhole_o3", r"ho3d_cylhole_o3_"),
    ("ho3d_cylhole_o4", r"ho3d_cylhole_o4_"), ("ho_tolref", r"ho_tolref_"),
    ("opt_cmd_3d", r"opt_cmd_(netgen|gmsh|relocate3d|untangletets|mesquiteimprove3d|nosuchmethod)$"),
    ("opt_cmd_2d_on_3d", r"opt_cmd_(laplace2d|relocate2d|optimize2d|untangletris)$"),
    ("opt_cmd_quads", r"opt_cmd_(diskquadrangulation|quadcavityremeshing|quadquasistructured|laplace2d_quads)$"),
    ("opt_netgen", r"opt_netgen_(threshold_|frontal3d)"), ("opt_crossfield", r"opt_(smooth_crossfield|crossfield_closest)$"),
    ("size_extend_from_boundary", r"size_(extend_|points_off_extend0)"),
    ("fld_threshold", r"fld_threshold_(plain|sigmoid|stop)"),
    ("fld_derived_a", r"fld_(gradient|laplacian|mean)_of_matheval$"),
    ("fld_derived_b", r"fld_((maxeigenhessian|curvature)_of_matheval|gradient_kinds)$"),
    ("fld_bamg_aniso", r"fld_(mathevalaniso|attractoraniso|minaniso_intersect|minaniso)_bamg$"),
    ("fld_aniso_tensor", r"fld_aniso_tensor_algo"), ("fld_errors", r"fld_(unknown_type|automatic_nop4est)$"),
    ("adapt_levelset_2d", r"adapt_levelset_t\d"), ("per2d_curves", r"per2d_"),
    ("per3d_translate", r"per3d_(translate_xyz|affine|translate_hxt|translate_recombine)$"),
    ("per3d_errors", r"per3d_(mesh_size_mismatch|wrong_translation)$"),
    ("emb3d_algorithms", r"emb3d_all_a"), ("emb2d", r"emb2d_"),
    ("cmp_surface", r"cmp_surface_"), ("cmp_curve", r"cmp_(curve|naca_curves)"),
    ("stl_torus", r"stl_torus_(reparam|noreparam|maxtris|direct_volume)$"), ("stl_box", r"stl_box_"),
    ("vis_only_visible", r"vis_only_visible_"), ("ref_subdivision", r"ref_(subdiv|refine_steps_meshadapt)"),
    ("qqs_shapes_a", r"qqs_(box|cyl|sphere|torus)$"), ("qqs_shapes_b", r"qqs_(plate|fillet|boolean)$"),
    ("qqs_sizemap", r"qqs_sizemap"), ("qqs_topology", r"qqs_(topo|boldness_scaling)"),
    ("a3d_multivol", r"a3d_(multivol_|hxt_noopt)"), ("a3d_mmg", r"a3d_mmg_"),
    ("a3d_errors", r"a3d_(hxt_recombine|frontal_quads_pyramids|delaunay_bad_surface)$"),
    ("part_metis_recursive", r"part_metis_rec_"), ("part_metis_kway", r"part_metis_(kway_|weights)"),
    ("part_msh2", r"part_(ghosts_physicals_msh22|convert_msh2)$"), ("part_simple", r"part_simple_"),
    ("crack_2d", r"crack_(2d_|bad_group)"),
    ("ls_cutmesh_2d_a", r"ls_cutmesh_2d_(plane|plane_pn|plane_3pts|sphere|cyl1)$"),
    ("ls_cutmesh_2d_b", r"ls_cutmesh_2d_(cyl2|cone|ellipsoid|quadric|matheval)$"),
    ("ls_cutmesh_2d_c", r"ls_cutmesh_2d_(points|union|intersection|cut|crack)$"),
    ("ls_cutmesh_3d", r"ls_cutmesh_3d_"), ("ls_cutmeshtri_splitmesh", r"ls_(cutmeshtri_|splitmesh_)"),
    ("ls_cutmesh_element_types", r"ls_cutmesh_(order2|quads|hexes)$"), ("ren_options", r"ren_(renumber_off|first_tags)$"),
]]
PENDING = {}

GROUP = []   # stack of [group_id, [(variant_id, files, cmd)]]


class grouped:
    """Collect the geo()/parse() calls made inside into one case: each variant gets its own
    v_<id>.geo and writes v_<id>.msh; the case runs them one after the other."""
    def __init__(self, gid):
        self.gid = gid

    def __enter__(self):
        GROUP.append([self.gid, []])

    def __exit__(self, *a):
        gid, vs = GROUP.pop()
        if not vs:
            return
        files, cmds = {}, []
        for vid, f, cmd in vs:
            for n, t in f.items():
                assert files.get(n, t) == t, (gid, n)
                files[n] = t
            cmds.append(cmd)
        case(gid, files, " ; ".join(cmds))


def _emit(cid, body, files, cmd_of):
    """cmd_of(geo_name, out_stem) -> command line."""
    if cid in DROP:
        return
    gid = next((g for g, rx in GROUP_RULES if rx.match(cid)), None)
    if gid:
        stem = "v_" + cid
        body = body.replace('"out.msh"', f'"{stem}.msh"')
        f = {stem + ".geo": body}
        f.update(files or {})
        PENDING.setdefault(gid, []).append((cid, f, cmd_of(stem + ".geo", stem)))
        return
    if GROUP:
        stem = "v_" + cid
        body = body.replace('"out.msh"', f'"{stem}.msh"')
        f = {stem + ".geo": body}
        f.update(files or {})
        GROUP[-1][1].append((cid, f, cmd_of(stem + ".geo", stem)))
    else:
        f = {"case.geo": body}
        f.update(files or {})
        case(cid, f, cmd_of("case.geo", "out"))


def geo(cid, body, dim=2, extra="", out="out.msh", files=None):
    ext = out.rsplit(".", 1)[1]
    _emit(cid, body, files, lambda g, st: f"$GMSH {g} -{dim} -nopopup {extra} -o {st}.{ext}".replace("  ", " "))


def parse(cid, body, files=None):
    """A .geo that does its own meshing/saving."""
    _emit(cid, body, files, lambda g, st: f"$GMSH {g} -parse_and_exit -nopopup")


def py(cid, body, files=None):
    f = {"case.py": "import gmsh, sys\ngmsh.initialize(sys.argv)\ngmsh.option.setNumber('General.Terminal', 1)\n" + body
         + "\ngmsh.finalize()\n"}
    f.update(files or {})
    case(cid, f, "python3 case.py -nopopup", kind="py")


# ---------------------------------------------------------------- shared geometry
RECT_HOLE = """lc = DefineNumber[0.12];
Point(1)={0,0,0,lc}; Point(2)={2,0,0,lc}; Point(3)={2,1,0,lc}; Point(4)={0,1,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Point(5)={0.6,0.5,0,lc}; Point(6)={0.8,0.5,0,lc}; Point(7)={0.6,0.7,0,lc};
Point(8)={0.4,0.5,0,lc}; Point(9)={0.6,0.3,0,lc};
Circle(5)={6,5,7}; Circle(6)={7,5,8}; Circle(7)={8,5,9}; Circle(8)={9,5,6};
Curve Loop(1)={1,2,3,4}; Curve Loop(2)={5,6,7,8};
Plane Surface(1)={1,2};
Physical Curve("wall")={5,6,7,8}; Physical Curve("outer")={1,2,3,4}; Physical Surface("fluid")={1};
"""

NACA = """// NACA 0012 in a box
N = 25; lcf = 0.2; lcw = 0.03;
For i In {0:N-1}
  x = 0.5*(1-Cos(Pi*i/(N-1)));
  yt = 0.6*(0.2969*Sqrt(x)-0.1260*x-0.3516*x^2+0.2843*x^3-0.1015*x^4);
  Point(100+i) = {x, yt, 0, lcw};
  If(i > 0)
    Point(200+i) = {x, -yt, 0, lcw};
  EndIf
EndFor
Spline(1) = {100:100+N-1};
Spline(2) = {100, 201:200+N-1};
Line(3) = {100+N-1, 200+N-1};
Point(1)={-1,-1,0,lcf}; Point(2)={2.5,-1,0,lcf}; Point(3)={2.5,1,0,lcf}; Point(4)={-1,1,0,lcf};
Line(11)={1,2}; Line(12)={2,3}; Line(13)={3,4}; Line(14)={4,1};
Curve Loop(1)={11,12,13,14}; Curve Loop(2)={1,3,-2};
Plane Surface(1)={1,2};
Physical Curve("airfoil")={1,2,3}; Physical Surface("air")={1};
"""

BOX = """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.3;
"""

L_SHAPE = """lc = 0.15;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1,0.5,0,lc}; Point(4)={0.5,0.5,0,lc};
Point(5)={0.5,1,0,lc}; Point(6)={0,1,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,5}; Line(5)={5,6}; Line(6)={6,1};
Curve Loop(1)={1:6}; Plane Surface(1)={1};
"""


def save_views():
    return 'For i In {0:PostProcessing.NbViews-1}\n  Save View[i] Sprintf("view_%g.pos", i);\nEndFor\n'


# ---------------------------------------------------------------- 2D boundary layer fields
def bl2d():
    def bl(opts, base=NACA, curves="{1,2,3}", fan="{124,224}", tail=""):
        return (base + f"Field[1] = BoundaryLayer;\nField[1].CurvesList = {curves};\n"
                + (f"Field[1].FanPointsList = {fan};\n" if fan else "") + opts + "BoundaryLayer Field = 1;\n" + tail)
    geo("bl2d_naca_quads_fan", bl("Field[1].Size = 0.002;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\n"))
    geo("bl2d_naca_tris", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.2;\nField[1].Thickness = 0.02;\nField[1].Quads = 0;\n"))
    geo("bl2d_naca_betalaw", bl("Field[1].Size = 0.002;\nField[1].BetaLaw = 1;\nField[1].Beta = 1.01;\nField[1].NbLayers = 8;\nField[1].Thickness = 0.04;\nField[1].Quads = 1;\n"))
    geo("bl2d_naca_fanelements", bl("Field[1].Size = 0.002;\nField[1].Ratio = 1.25;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\nMesh.BoundaryLayerFanElements = 12;\n"))
    geo("bl2d_naca_fansizes", bl("Field[1].Size = 0.002;\nField[1].Ratio = 1.25;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\n"
                                  "Field[1].FanPointsSizesList = {3, 8};\n"))
    geo("bl2d_naca_sizeslist", bl("Field[1].Size = 0.002;\nField[1].Ratio = 1.25;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\n"
                                   "Field[1].PointsList = {100, 124, 224};\nField[1].SizesList = {0.001, 0.004, 0.004};\n"))
    geo("bl2d_naca_intersect", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.2;\nField[1].Thickness = 0.03;\nField[1].IntersectMetrics = 1;\nField[1].AnisoMax = 50;\n", fan=""))
    geo("bl2d_naca_sizefar", bl("Field[1].Size = 0.003;\nField[1].SizeFar = 0.05;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\n"))
    geo("bl2d_naca_algo5", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\nMesh.Algorithm = 5;\n"))
    geo("bl2d_naca_algo1", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\nMesh.Algorithm = 1;\n"))
    geo("bl2d_naca_recombine", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\nRecombine Surface{1};\n"))
    geo("bl2d_naca_order2", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\n"
                                "Mesh.ElementOrder = 2;\nMesh.HighOrderOptimize = 4;\n"))
    for ob in [1, 2]:
        geo(f"bl2d_naca_order3_fastcurve_outer{ob}", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\n"
                                                         f"Mesh.ElementOrder = 3;\nMesh.HighOrderOptimize = 4;\nMesh.HighOrderCurveOuterBL = {ob};\nMesh.HighOrderNumLayers = 10;\n"))
    geo("bl2d_naca_fastcurve_newalgo", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\n"
                                          "Mesh.ElementOrder = 2;\nMesh.HighOrderOptimize = 4;\nMesh.HighOrderFastCurvingNewAlgo = 1;\nMesh.HighOrderMaxRho = 0.5;\nMesh.HighOrderMaxAngle = 0.2;\nMesh.HighOrderMaxInnerAngle = 0.3;\n"))
    geo("bl2d_naca_order2_elastic", bl("Field[1].Size = 0.003;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.03;\nField[1].Quads = 1;\n"
                                       "Mesh.ElementOrder = 2;\nMesh.HighOrderOptimize = 2;\n"))
    geo("bl2d_hole_quads", bl("Field[1].Size = 0.005;\nField[1].Ratio = 1.2;\nField[1].Thickness = 0.04;\nField[1].Quads = 1;\n",
                              base=RECT_HOLE, curves="{5,6,7,8}", fan=""))
    geo("bl2d_box_walls_fans", bl("Field[1].Size = 0.005;\nField[1].Ratio = 1.3;\nField[1].Thickness = 0.05;\nField[1].Quads = 1;\n",
                                  base=RECT_HOLE, curves="{1,3}", fan="{1,2,3,4}"))
    geo("bl2d_lshape_tris_nofan", bl("Field[1].Size = 0.005;\nField[1].Ratio = 1.4;\nField[1].Thickness = 0.04;\n",
                                     base=L_SHAPE, curves="{2,3,4}", fan=""))
    # two fields, two surfaces, excluded surface
    two = RECT_HOLE + """Point(20)={2,2,0,lc}; Point(21)={0,2,0,lc};
Line(20)={3,20}; Line(21)={20,21}; Line(22)={21,4};
Curve Loop(3)={20,21,22,-3}; Plane Surface(2)={3};
Field[1] = BoundaryLayer; Field[1].CurvesList = {5:8}; Field[1].Size = 0.005; Field[1].Thickness = 0.04; Field[1].Ratio = 1.2; Field[1].Quads = 1;
Field[2] = BoundaryLayer; Field[2].CurvesList = {21}; Field[2].Size = 0.01; Field[2].Thickness = 0.05; Field[2].Ratio = 1.3;
Field[2].ExcludedSurfacesList = {1}; Field[2].FanPointsList = {};
BoundaryLayer Field = {1, 2};
"""
    geo("bl2d_two_fields_excluded", two)
    # boundary layer combined with a background threshold field
    geo("bl2d_with_background_threshold", NACA + """Field[1] = BoundaryLayer; Field[1].CurvesList = {1,2,3}; Field[1].Size = 0.003;
Field[1].Thickness = 0.02; Field[1].Ratio = 1.3; Field[1].Quads = 1; BoundaryLayer Field = 1;
Field[2] = Distance; Field[2].CurvesList = {1,2,3}; Field[2].Sampling = 40;
Field[3] = Threshold; Field[3].InField = 2; Field[3].SizeMin = 0.02; Field[3].SizeMax = 0.2; Field[3].DistMin = 0.05; Field[3].DistMax = 0.8;
Background Field = 3;
""")
    # curve boundary layer in the 2D curve of a 3D OCC face (non-planar)
    geo("bl2d_occ_disk", """SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Disk(2) = {0,0,0, 0.3};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2}; Delete; }
Mesh.MeshSizeMax = 0.15;
Field[1] = BoundaryLayer; Field[1].CurvesList = {5}; Field[1].Size = 0.005; Field[1].Thickness = 0.05; Field[1].Ratio = 1.3; Field[1].Quads = 1;
BoundaryLayer Field = 1;
""")
    # API: setAsBoundaryLayer + statistics
    py("bl2d_api_naca", f"""
gmsh.model.add('bl')
open('naca.geo','w').write({NACA!r})
gmsh.merge('naca.geo')
f = gmsh.model.mesh.field.add('BoundaryLayer')
gmsh.model.mesh.field.setNumbers(f, 'CurvesList', [1,2,3])
gmsh.model.mesh.field.setNumbers(f, 'FanPointsList', [124, 224])
gmsh.model.mesh.field.setNumber(f, 'Size', 0.002)
gmsh.model.mesh.field.setNumber(f, 'Ratio', 1.25)
gmsh.model.mesh.field.setNumber(f, 'Thickness', 0.03)
gmsh.model.mesh.field.setNumber(f, 'Quads', 1)
gmsh.model.mesh.field.setAsBoundaryLayer(f)
gmsh.model.mesh.generate(2)
for t in gmsh.model.mesh.getElementTypes(2):
    print(gmsh.model.mesh.getElementProperties(t)[0], len(gmsh.model.mesh.getElementsByType(t)[0]))
gmsh.write('out.msh')
""")


# ---------------------------------------------------------------- extruded boundary layers
CUBE_SHELL = """lc = 0.3;
Point(1) = {0,0,0,lc};
l[] = Extrude{1,0,0}{Point{1};};
s[] = Extrude{0,1,0}{Curve{l[1]};};
v[] = Extrude{0,0,1}{Surface{s[1]};};
b[] = Boundary{Volume{v[1]};};
Delete{Volume{v[1]};}
"""

CYL_SURF = """lc = 0.15;
Point(1)={0,0,0,lc}; Point(2)={0.5,0,0,lc}; Point(3)={0,0.5,0,lc}; Point(4)={-0.5,0,0,lc}; Point(5)={0,-0.5,0,lc};
Circle(1)={2,1,3}; Circle(2)={3,1,4}; Circle(3)={4,1,5}; Circle(4)={5,1,2};
c[] = Extrude{0,0,1}{Curve{1:4};};
"""


def blext():
    geo("blext_cube_outward", CUBE_SHELL + "bl[] = Extrude{Surface{b[]}; Layers{{1,1,1},{0.02,0.05,0.1}}; Recombine;};\n", dim=3)
    geo("blext_cube_tets", CUBE_SHELL + "bl[] = Extrude{Surface{b[]}; Layers{{2,2},{0.03,0.1}};};\n", dim=3)
    geo("blext_cube_scalelast", CUBE_SHELL + "bl[] = Extrude{Surface{b[]}; Layers{{1,1,2},{0.02,0.05,0.12}}; Recombine; ScaleLastLayer;};\n", dim=3)
    geo("blext_cube_two_index", CUBE_SHELL + """bl1[] = Extrude{Surface{b[0],b[1],b[2]}; Layers{{1,1},{0.03,0.08}}; Recombine; Using Index[0];};
bl2[] = Extrude{Surface{b[3],b[4],b[5]}; Layers{{1,1},{0.03,0.08}}; Recombine; Using Index[1];};
""", dim=3)
    geo("blext_cube_view_thickness", CUBE_SHELL + """View "thick" {
SH(-1,-1,-1, 2,-1,-1, 2,2,-1, -1,2,-1, -1,-1,2, 2,-1,2, 2,2,2, -1,2,2){1,1,1,1,3,3,3,3};
};
bl[] = Extrude{Surface{b[]}; Layers{{1,1},{0.02,0.06}}; Recombine; Using View[0];};
""", dim=3)
    geo("blext_cylinder_with_volume", CYL_SURF + """bl[] = Extrude{Surface{c[1],c[5],c[9],c[13]}; Layers{{1,1,1},{0.01,0.03,0.06}}; Recombine;};
Printf("bl entities: %g", #bl[]);
""", dim=3)
    # 2D: boundary layer by extruding curves
    geo("blext_2d_curves", """lc = 0.1;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1.5,0.4,0,lc}; Point(4)={2,0.4,0,lc};
Line(1)={1,2}; Spline(2)={2,3,4};
e[] = Extrude{Curve{1,2}; Layers{{1,1,1,1},{0.01,0.025,0.045,0.07}}; Recombine;};
Printf("extruded %g", #e[]);
""", dim=2)
    geo("blext_2d_circle_tris", """lc = 0.08;
Point(1)={0,0,0,lc}; Point(2)={0.5,0,0,lc}; Point(3)={-0.5,0,0,lc};
Circle(1)={2,1,3}; Circle(2)={3,1,2};
e[] = Extrude{Curve{1,2}; Layers{{2,3},{0.03,0.1}};};
""", dim=2)
    py("blext_api_second", """
import math
gmsh.model.add('tube')
gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 1, 0.3)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.12)
gmsh.model.mesh.generate(2)
gmsh.model.occ.remove(gmsh.model.occ.getEntities(3))
gmsh.model.occ.synchronize()
lat = [(2, 1)]
N = 4; d = [0.005]
for i in range(1, N): d.append(d[-1] + 0.005 * 1.5**i)
e = gmsh.model.geo.extrudeBoundaryLayer(lat, [1] * N, d, True, True)
gmsh.model.geo.synchronize()
print('extruded', e)
gmsh.model.mesh.generate(3)
print('nodes', len(gmsh.model.mesh.getNodes()[0]))
gmsh.write('out.msh')
""")


# ---------------------------------------------------------------- QuadTri extrusions
QSRC = """lc = 0.25;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1,1,0,lc}; Point(4)={0,1,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
"""


def quadtri():
    for kw in ["QuadTriNoNewVerts", "QuadTriAddVerts", "QuadTriNoNewVerts RecombLaterals", "QuadTriAddVerts RecombLaterals"]:
        k = kw.replace(" RecombLaterals", "_recl").replace("QuadTri", "").lower()
        # recombined (quad) source, triangle top/laterals required
        geo(f"qt_transl_quadsrc_{k}", QSRC + f"Recombine Surface{{1}};\nTransfinite Curve{{1:4}} = 4;\nTransfinite Surface{{1}};\n"
            f"Extrude{{0,0,1}}{{Surface{{1}}; Layers{{3}}; Recombine; {kw};}}\n", dim=3)
        # unstructured triangle source extruded with Recombine -> prisms split by QuadTri
        geo(f"qt_transl_trisrc_{k}", QSRC + f"Extrude{{0,0,0.6}}{{Surface{{1}}; Layers{{2}}; Recombine; {kw};}}\n", dim=3)
        # rotation touching the axis (degenerate elements)
        geo(f"qt_rotate_axis_{k}", QSRC + f"Recombine Surface{{1}};\n"
            f"Extrude{{{{0,1,0}},{{0,0,0}},Pi/2}}{{Surface{{1}}; Layers{{4}}; Recombine; {kw};}}\n", dim=3)
    # adjacent unstructured volume sharing the lateral surface of the extruded one
    geo("qt_adjacent_tet_volume", QSRC + """Recombine Surface{1};
out[] = Extrude{0,0,1}{Surface{1}; Layers{3}; Recombine; QuadTriAddVerts RecombLaterals;};
// second volume next to the lateral surface x=1
Point(1010)={2,0,0,lc}; Point(1011)={2,1,0,lc};
Line(1020)={2,1010}; Line(1021)={1010,1011}; Line(1022)={1011,3};
Curve Loop(1020)={1020,1021,1022,-2}; Plane Surface(1020)={1020};
v2[] = Extrude{0,0,1}{Surface{1020};};
""", dim=3)
    geo("qt_mixed_src", """lc = 0.2;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1,1,0,lc}; Point(4)={0,1,0,lc}; Point(5)={2,0,0,lc}; Point(6)={2,1,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1}; Line(5)={2,5}; Line(6)={5,6}; Line(7)={6,3};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
Curve Loop(2)={5,6,7,-2}; Plane Surface(2)={2};
Recombine Surface{1};
Extrude{0,0,0.5}{Surface{1,2}; Layers{{1,2},{0.3,1}}; Recombine; QuadTriNoNewVerts RecombLaterals;}
""", dim=3)
    geo("qt_2d_curve", """lc = 0.2;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc};
Line(1)={1,2};
Extrude{0,1,0}{Curve{1}; Layers{4}; QuadTriAddVerts;}
""", dim=2)
    geo("qt_transfquadtri_volume", """lc = 1;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1,1,0,lc}; Point(4)={0,1,0,lc};
Point(5)={0,0,1,lc}; Point(6)={1,0,1,lc}; Point(7)={1,1,1,lc}; Point(8)={0,1,1,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Line(5)={5,6}; Line(6)={6,7}; Line(7)={7,8}; Line(8)={8,5};
Line(9)={1,5}; Line(10)={2,6}; Line(11)={3,7}; Line(12)={4,8};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
Curve Loop(2)={5,6,7,8}; Plane Surface(2)={2};
Curve Loop(3)={1,10,-5,-9}; Plane Surface(3)={3};
Curve Loop(4)={2,11,-6,-10}; Plane Surface(4)={4};
Curve Loop(5)={3,12,-7,-11}; Plane Surface(5)={5};
Curve Loop(6)={4,9,-8,-12}; Plane Surface(6)={6};
Surface Loop(1)={1:6}; Volume(1)={1};
Transfinite Curve{1:12} = 4;
Transfinite Surface{1:6};
Recombine Surface{1,2,3,4};
Transfinite Volume{1};
Recombine Volume{1};
TransfQuadTri{1};
""", dim=3)
    geo("qt_transfquadtri_all", """lc = 1;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1,1,0,lc}; Point(4)={0,1,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
Transfinite Curve{1:4} = 4; Transfinite Surface{1};
out[] = Extrude{0,0,1}{Surface{1};};
Transfinite Curve{:} = 4; Transfinite Surface{:};
Recombine Surface{out[0], out[2]};
Transfinite Volume{out[1]};
TransfQuadTri{:};
""", dim=3)


# ---------------------------------------------------------------- transfinite
def transfinite():
    quad = """Point(1)={0,0,0,1}; Point(2)={2,0,0,1}; Point(3)={2.3,1,0,1}; Point(4)={-0.2,1.2,0,1};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
"""
    for arr in ["Left", "Right", "Alternate", "AlternateLeft", "AlternateRight"]:
        geo(f"tf_quad_{arr.lower()}", quad + f"Transfinite Curve{{1,3}} = 7 Using Progression 1.15;\nTransfinite Curve{{2,4}} = 4 Using Bump 0.3;\n"
            f"Transfinite Surface{{1}} = {{1,2,3,4}} {arr};\n")
    tri = """Point(1)={0,0,0,1}; Point(2)={1,0,0,1}; Point(3)={0.3,0.8,0,1};
Line(1)={1,2}; Circle(2)={2,1,3}; Line(3)={3,1};
Curve Loop(1)={1,2,3}; Plane Surface(1)={1};
Transfinite Curve{1:3} = 6;
"""
    geo("tf_tri_3corners", tri + "Transfinite Surface{1} = {1,2,3};\n")
    geo("tf_tri_3corners_recomb", tri + "Transfinite Surface{1} = {1,2,3};\nRecombine Surface{1};\n")
    geo("tf_tri_transfinitetri", tri + "Transfinite Surface{1} = {1,2,3} Right;\nMesh.TransfiniteTri = 1;\n")
    geo("tf_tri_corner2", tri + "Transfinite Surface{1} = {2,3,1};\nRecombine Surface{1};\n")
    # 6 boundary curves, explicit corners
    six = """Point(1)={0,0,0,1}; Point(2)={1,0,0,1}; Point(3)={2,0,0,1}; Point(4)={2,1,0,1}; Point(5)={1,1.2,0,1}; Point(6)={0,1,0,1};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,5}; Line(5)={5,6}; Line(6)={6,1};
Curve Loop(1)={1:6}; Plane Surface(1)={1};
Transfinite Curve{1,2,4,5} = 5; Transfinite Curve{3,6} = 6;
"""
    geo("tf_six_curves_corners", six + "Transfinite Surface{1} = {1,3,4,6};\nRecombine Surface{1};\n")
    geo("tf_six_curves_nocorners_err", six + "Transfinite Surface{1};\n")
    geo("tf_mismatch_quasi", quad + "Transfinite Curve{1} = 8; Transfinite Curve{3} = 5; Transfinite Curve{2,4} = 4;\n"
        "Transfinite Surface{1};\nMesh.QuasiTransfinite = 1;\nRecombine Surface{1};\n")
    geo("tf_mismatch_error", quad + "Transfinite Curve{1} = 8; Transfinite Curve{3} = 5; Transfinite Curve{2,4} = 4;\n"
        "Transfinite Surface{1};\n")
    geo("tf_flexible_blossom", quad + "Transfinite Curve{1,3} = 9; Transfinite Curve{2,4} = 5;\nTransfinite Surface{1};\n"
        "Recombine Surface{1};\nMesh.FlexibleTransfinite = 1;\nMesh.RecombinationAlgorithm = 1;\nMesh.MeshSizeFactor = 0.5;\n")
    geo("tf_beta_progression", quad + "Transfinite Curve{1} = 10 Using Beta 1.02;\nTransfinite Curve{-3} = 10 Using Beta 1.02;\n"
        "Transfinite Curve{2,4} = 6 Using Progression 0.8;\nTransfinite Surface{1};\nRecombine Surface{1};\n")
    # transfinite volumes: hexahedron, prism (5 faces), with surface arrangements
    hexa = """Point(1)={0,0,0,1}; Point(2)={1,0,0,1}; Point(3)={1,1,0,1}; Point(4)={0,1,0,1};
Point(5)={0,0,1,1}; Point(6)={1.2,0,1,1}; Point(7)={1,1.3,1,1}; Point(8)={0,1,1,1};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Line(5)={5,6}; Line(6)={6,7}; Line(7)={7,8}; Line(8)={8,5};
Line(9)={1,5}; Line(10)={2,6}; Line(11)={3,7}; Line(12)={4,8};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
Curve Loop(2)={5,6,7,8}; Surface(2)={2};
Curve Loop(3)={1,10,-5,-9}; Surface(3)={3};
Curve Loop(4)={2,11,-6,-10}; Surface(4)={4};
Curve Loop(5)={3,12,-7,-11}; Surface(5)={5};
Curve Loop(6)={4,9,-8,-12}; Surface(6)={6};
Surface Loop(1)={1:6}; Volume(1)={1};
Transfinite Curve{1:8} = 5; Transfinite Curve{9:12} = 4 Using Progression 1.3;
"""
    geo("tf_hex_corners_recomb", hexa + "Transfinite Surface{:};\nRecombine Surface{:};\nTransfinite Volume{1} = {1,2,3,4,5,6,7,8};\nRecombine Volume{1};\n", dim=3)
    geo("tf_hex_tets_alternate", hexa + "Transfinite Surface{1:6} Alternate;\nTransfinite Volume{1};\n", dim=3)
    geo("tf_hex_tets_right", hexa + "Transfinite Surface{1:6} Right;\nTransfinite Volume{1};\n", dim=3)
    geo("tf_hex_mixed_prisms", hexa + "Transfinite Surface{:};\nRecombine Surface{3:6};\nTransfinite Volume{1};\n", dim=3)
    geo("tf_hex_order2_incomplete", hexa + "Transfinite Surface{:};\nRecombine Surface{:};\nTransfinite Volume{1};\nRecombine Volume{1};\n"
        "Mesh.ElementOrder = 2;\nMesh.SecondOrderIncomplete = 1;\n", dim=3)
    geo("tf_hex_order3", hexa + "Transfinite Surface{:};\nRecombine Surface{:};\nTransfinite Volume{1};\nRecombine Volume{1};\n"
        "Mesh.ElementOrder = 3;\n", dim=3)
    prism = """Point(1)={0,0,0,1}; Point(2)={1,0,0,1}; Point(3)={0,1,0,1};
Point(4)={0,0,1,1}; Point(5)={1,0,1,1}; Point(6)={0,1,1,1};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,1}; Line(4)={4,5}; Line(5)={5,6}; Line(6)={6,4};
Line(7)={1,4}; Line(8)={2,5}; Line(9)={3,6};
Curve Loop(1)={1,2,3}; Plane Surface(1)={1};
Curve Loop(2)={4,5,6}; Plane Surface(2)={2};
Curve Loop(3)={1,8,-4,-7}; Plane Surface(3)={3};
Curve Loop(4)={2,9,-5,-8}; Plane Surface(4)={4};
Curve Loop(5)={3,7,-6,-9}; Plane Surface(5)={5};
Surface Loop(1)={1:5}; Volume(1)={1};
Transfinite Curve{:} = 5;
Transfinite Surface{1} = {1,2,3}; Transfinite Surface{2} = {4,5,6};
Transfinite Surface{3,4,5};
"""
    geo("tf_prism_volume", prism + "Recombine Surface{3,4,5};\nTransfinite Volume{1} = {1,2,3,4,5,6};\n", dim=3)
    geo("tf_prism_volume_recomb", prism + "Recombine Surface{1:5};\nTransfinite Volume{1} = {1,2,3,4,5,6};\nRecombine Volume{1};\n", dim=3)
    geo("tf_prism_volume_tets", prism + "Transfinite Volume{1} = {1,2,3,4,5,6};\n", dim=3)
    geo("tf_volume_bad_corners", hexa + "Transfinite Surface{:};\nTransfinite Volume{1} = {1,2,3};\n", dim=3)
    # OCC box made transfinite automatically
    geo("tf_occ_auto", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,1};
Box(2) = {2,0,0, 1,1,1};
Coherence;
Mesh.MeshSizeMax = 0.35;
Transfinite Curve{:} = 4;
Transfinite Surface{:};
Transfinite Volume{:};
Recombine Surface{:};
Mesh.Recombine3DAll = 1;
""", dim=3)
    py("tf_api_automatic", """
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.addBox(1, 0, 0, 1, 1, 1)
gmsh.model.occ.fragment([(3, 1)], [(3, 2)])
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.setTransfiniteAutomatic([], 2.35, True)
gmsh.model.mesh.generate(3)
for t in gmsh.model.mesh.getElementTypes():
    print(gmsh.model.mesh.getElementProperties(t)[0], len(gmsh.model.mesh.getElementsByType(t)[0]))
gmsh.write('out.msh')
""")


# ---------------------------------------------------------------- recombination
OCC_PLATE = """SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 2,1};
Disk(2) = {0.6,0.5,0, 0.2};
Disk(3) = {1.4,0.5,0, 0.25, 0.15};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2,3}; Delete; }
Mesh.MeshSizeMax = 0.1;
"""


def recomb():
    geo("rc_bipartite_rect_hole", RECT_HOLE + "Mesh.RecombineAll = 1;\nMesh.RecombinationAlgorithm = 4;\n")
    geo("rc_bipartite_occ_plate", OCC_PLATE + "Mesh.RecombineAll = 1;\nMesh.RecombinationAlgorithm = 4;\n")
    geo("rc_bipartite_lshape", L_SHAPE + "Recombine Surface{1};\nMesh.RecombinationAlgorithm = 4;\n")
    for ra in [0, 1, 2, 3]:
        for topo in [0, 20]:
            geo(f"rc_plate_ra{ra}_topo{topo}", OCC_PLATE + f"Mesh.RecombineAll = 1;\nMesh.RecombinationAlgorithm = {ra};\n"
                f"Mesh.RecombineOptimizeTopology = {topo};\nMesh.RecombineNodeRepositioning = {1 if topo else 0};\n")
    geo("rc_plate_minqual", OCC_PLATE + "Mesh.RecombineAll = 1;\nMesh.RecombineMinimumQuality = 0.5;\nMesh.RecombinationAlgorithm = 0;\n")
    geo("rc_plate_delquad_blossomfull", OCC_PLATE + "Mesh.Algorithm = 8;\nMesh.RecombineAll = 1;\nMesh.RecombinationAlgorithm = 3;\n")
    geo("rc_plate_frontal_angle", OCC_PLATE + "Recombine Surface{1} = 20;\nMesh.Algorithm = 6;\n")
    geo("rc_naca_blossom_subdiv", NACA + "Mesh.RecombineAll = 1;\nMesh.RecombinationAlgorithm = 2;\nMesh.SubdivisionAlgorithm = 1;\n")
    geo("rc_torus_surface_blossom", """SetFactory("OpenCASCADE");
Torus(1) = {0,0,0, 1, 0.4};
Mesh.MeshSizeMax = 0.3;
Mesh.RecombineAll = 1;
Mesh.RecombinationAlgorithm = 1;
Mesh.Algorithm = 6;
""")
    parse("rc_recombine_mesh_command", OCC_PLATE + "Mesh 2;\nSave \"tri.msh\";\nRecombineMesh;\nSave \"quad.msh\";\n")
    # 3D: hex-dominant via rtree (Filler) + hxt combine, conformity variants
    for lvl, conf in [(0, 0), (1, 1), (2, 2), (2, 3), (0, 4)]:
        geo(f"rc3d_rtree_l{lvl}_c{conf}", BOX + f"Mesh.MeshSizeMax = 0.4;\nMesh.Algorithm3D = 9;\nMesh.Recombine3DAll = 1;\n"
            f"Mesh.Recombine3DLevel = {lvl};\nMesh.Recombine3DConformity = {conf};\n", dim=3)
    geo("rc3d_rtree_norecomb", BOX + "Mesh.MeshSizeMax = 0.4;\nMesh.Algorithm3D = 9;\n", dim=3)
    geo("rc3d_rtree_recombine_volume", BOX + "Mesh.MeshSizeMax = 0.4;\nMesh.Algorithm3D = 9;\nRecombine Volume{1};\n", dim=3)
    geo("rc3d_delaunay_recomb_cyl", """SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0, 0,0,1, 0.5};
Mesh.MeshSizeMax = 0.25;
Mesh.Recombine3DAll = 1;
Mesh.Recombine3DLevel = 2;
""", dim=3)
    geo("rc3d_frontal_hex_quads", BOX + "Mesh.Algorithm = 8;\nMesh.RecombineAll = 1;\nMesh.Recombine3DAll = 1;\nMesh.Algorithm3D = 1;\n", dim=3)
    geo("rc3d_subdiv_hex", BOX + "Mesh.MeshSizeMax = 0.5;\nMesh.SubdivisionAlgorithm = 2;\nMesh.RecombineAll = 1;\n", dim=3)
    geo("rc3d_hybrid_pyramids", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Coherence;
Transfinite Curve{:} = 4;
Transfinite Surface{:};
Recombine Surface{:};
Transfinite Volume{1};
Recombine Volume{1};
Mesh.OptimizePyramids = 1;
""", dim=3)


# ---------------------------------------------------------------- high order
SPH = """SetFactory("OpenCASCADE");
Sphere(1) = {0,0,0, 1};
Mesh.MeshSizeMax = 0.6;
"""
CYLHOLE = """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,0.5};
Cylinder(2) = {1,0.5,-0.1, 0,0,0.7, 0.25};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
"""


def highorder():
    for o in [4, 5]:
        geo(f"ho3d_sphere_o{o}", SPH + f"Mesh.ElementOrder = {o};\n", dim=3)
    for o in [2, 3, 4]:
        for ho in [1, 3, 4]:
            geo(f"ho3d_cylhole_o{o}_h{ho}", CYLHOLE + f"Mesh.ElementOrder = {o};\nMesh.HighOrderOptimize = {ho};\n", dim=3)
    geo("ho3d_opt_params", CYLHOLE + """Mesh.ElementOrder = 2;
Mesh.HighOrderOptimize = 2;
Mesh.HighOrderNumLayers = 3;
Mesh.HighOrderPassMax = 3;
Mesh.HighOrderIterMax = 50;
Mesh.HighOrderThresholdMin = 0.5;
Mesh.HighOrderThresholdMax = 1.5;
Mesh.HighOrderPoissonRatio = 0.4;
""", dim=3)
    geo("ho3d_fix_bnd_nodes", CYLHOLE + "Mesh.ElementOrder = 2;\nMesh.HighOrderOptimize = 1;\nMesh.HighOrderFixBoundaryNodes = 1;\nMesh.HighOrderThresholdMin = 0.6;\n", dim=3)
    geo("ho2d_distcad", OCC_PLATE + "Mesh.ElementOrder = 3;\nMesh.HighOrderOptimize = 1;\nMesh.HighOrderDistCAD = 1;\nMesh.HighOrderThresholdMin = 0.9;\n")
    geo("ho3d_distcad", CYLHOLE + "Mesh.ElementOrder = 2;\nMesh.HighOrderOptimize = 1;\nMesh.HighOrderDistCAD = 1;\nMesh.HighOrderThresholdMin = 0.8;\n", dim=3)
    geo("ho2d_primsurfmesh", """SetFactory("OpenCASCADE");
Sphere(1) = {0,0,0, 1};
Mesh.MeshSizeMax = 0.5;
Mesh.ElementOrder = 3;
Mesh.HighOrderOptimize = 1;
Mesh.HighOrderPrimSurfMesh = 1;
Mesh.HighOrderThresholdMin = 0.9;
""")
    geo("ho2d_skip_quality", OCC_PLATE + "Mesh.ElementOrder = 4;\nMesh.HighOrderSkipQualityCheck = 1;\n")
    geo("ho2d_periodic_opt", """SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 1,1};
Disk(2) = {0.5,0.5,0, 0.25};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2}; Delete; }
Mesh.MeshSizeMax = 0.15;
Periodic Curve{8} = {7} Translate{1,0,0};
Mesh.ElementOrder = 3;
Mesh.HighOrderOptimize = 2;
Mesh.HighOrderPeriodic = 1;
Mesh.HighOrderThresholdMin = 0.9;
""")
    geo("ho3d_periodic_save", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Sphere(2) = {0.5,0.5,0.5, 0.3};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Periodic Surface{13} = {8} Translate{1,0,0};
Mesh.ElementOrder = 2;
Mesh.HighOrderOptimize = 2;
Mesh.HighOrderPeriodic = 2;
Mesh.HighOrderSavePeriodic = 1;
""", dim=3)
    geo("ho3d_secondorderlinear", CYLHOLE + "Mesh.ElementOrder = 2;\nMesh.SecondOrderLinear = 1;\n", dim=3)
    geo("ho3d_incomplete_mixed", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Coherence;
Transfinite Curve{:} = 3;
Transfinite Surface{:};
Recombine Surface{:};
Transfinite Volume{1};
Recombine Volume{1};
Mesh.ElementOrder = 2;
Mesh.SecondOrderIncomplete = 1;
""", dim=3)
    for tol in ["1e-2", "1e-10"]:
        geo(f"ho_tolref_{tol.replace('-', 'm')}", CYLHOLE + f"Mesh.ElementOrder = 3;\nMesh.ToleranceReferenceElement = {tol};\n", dim=3)
    # SetOrder / OptimizeMesh commands after meshing
    parse("ho_setorder_commands", CYLHOLE + """Mesh 3;
SetOrder 2;
Save "o2.msh";
OptimizeMesh "HighOrderElastic";
Save "o2_elastic.msh";
SetOrder 3;
OptimizeMesh "HighOrder";
Save "o3_opt.msh";
""")
    parse("ho_fastcurving_cmd_2d", NACA + """Field[1] = BoundaryLayer; Field[1].CurvesList = {1,2,3}; Field[1].Size = 0.003;
Field[1].Thickness = 0.03; Field[1].Ratio = 1.3; Field[1].Quads = 1; BoundaryLayer Field = 1;
Mesh 2;
SetOrder 2;
Mesh.HighOrderCurveOuterBL = 2;
OptimizeMesh "HighOrderFastCurving";
Save "out.msh";
""")
    parse("ho3d_fastcurving_blext", CYL_SURF + """bl[] = Extrude{Surface{c[1],c[5],c[9],c[13]}; Layers{{1,1,1},{0.01,0.03,0.06}}; Recombine;};
Mesh 3;
SetOrder 2;
OptimizeMesh "HighOrderFastCurving";
Save "out.msh";
""")
    py("ho_api_optimize", """
gmsh.model.occ.addDisk(0, 0, 0, 1, 0.6)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.25)
gmsh.model.mesh.generate(2)
gmsh.model.mesh.setOrder(4)
q0 = gmsh.model.mesh.getElementQualities(gmsh.model.mesh.getElementsByType(gmsh.model.mesh.getElementType('triangle', 4))[0], 'minSJ')
print('min sj before %.6f' % min(q0))
gmsh.model.mesh.optimize('HighOrderElastic')
gmsh.model.mesh.optimize('HighOrder', niter=2)
q1 = gmsh.model.mesh.getElementQualities(gmsh.model.mesh.getElementsByType(gmsh.model.mesh.getElementType('triangle', 4))[0], 'minSJ')
print('min sj after %.6f' % min(q1))
gmsh.write('out.msh')
""")


# ---------------------------------------------------------------- optimisers
def optim():
    for how in ["Netgen", "Gmsh", "Relocate3D", "UntangleTets", "Laplace2D", "Relocate2D", "Optimize2D", "UntangleTris",
                "MesquiteImprove3D", "NoSuchMethod"]:
        parse(f"opt_cmd_{how.lower()}", CYLHOLE + f'Mesh.Optimize = 0;\nMesh 3;\nOptimizeMesh "{how}";\nSave "out.msh";\n')
    for how in ["DiskQuadrangulation", "QuadCavityRemeshing", "QuadQuasiStructured"]:
        parse(f"opt_cmd_{how.lower()}", OCC_PLATE + f'Mesh.RecombineAll = 1;\nMesh 2;\nOptimizeMesh "{how}";\nSave "out.msh";\n')
    parse("opt_cmd_laplace2d_quads", OCC_PLATE + 'Mesh.RecombineAll = 1;\nMesh 2;\nOptimizeMesh "Laplace2D";\nOptimizeMesh "Relocate2D";\nSave "out.msh";\n')
    for thr in [0.1, 0.6, 0.9]:
        geo(f"opt_netgen_threshold_{int(thr*10)}", CYLHOLE + f"Mesh.OptimizeNetgen = 1;\nMesh.OptimizeThreshold = {thr};\n", dim=3)
    geo("opt_netgen_frontal3d", CYLHOLE + "Mesh.Algorithm3D = 4;\nMesh.OptimizeNetgen = 1;\n", dim=3)
    geo("opt_netgen_hybrid", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Coherence;
Transfinite Curve{:} = 4; Transfinite Surface{:}; Recombine Surface{:};
Transfinite Volume{1}; Recombine Volume{1};
Mesh.OptimizeNetgen = 1;
""", dim=3)
    py("opt_api_force_niter", """
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.option.setNumber('Mesh.Optimize', 0)
gmsh.model.mesh.generate(3)
def q():
    t = gmsh.model.mesh.getElementsByType(4)[0]
    v = gmsh.model.mesh.getElementQualities(t, 'gamma')
    return min(v), sum(v)/len(v)
print('raw %.5f %.5f' % q())
gmsh.model.mesh.optimize('', force=True)
print('gmsh %.5f %.5f' % q())
gmsh.model.mesh.optimize('Netgen', force=True, niter=3)
print('netgen %.5f %.5f' % q())
gmsh.model.mesh.optimize('Relocate3D', niter=5, dimTags=[(3, 1)])
print('relocate %.5f %.5f' % q())
gmsh.write('out.msh')
""")
    for nm, opts in [("smooth_ratio", "Mesh.Smoothing = 5;\nMesh.SmoothRatio = 1.2;\n"),
                     ("smooth_normals", "Mesh.SmoothNormals = 1;\nMesh.AngleSmoothNormals = 60;\n"),
                     ("smooth_crossfield", "Mesh.SmoothCrossField = 4;\nMesh.Algorithm = 8;\nMesh.RecombineAll = 1;\n"),
                     ("crossfield_closest", "Mesh.CrossFieldClosestPoint = 1;\nMesh.Algorithm = 8;\nMesh.RecombineAll = 1;\n")]:
        geo(f"opt_{nm}", (SPH if "ratio" in nm or "normals" in nm else 'SetFactory("OpenCASCADE");\nCylinder(1) = {0,0,0, 0,0,1, 0.5};\n') + "Mesh.MeshSizeMax = 0.35;\n" + opts, dim=3 if "ratio" in nm else 2)
    geo("opt_smoothing_quads_2d", OCC_PLATE + "Mesh.RecombineAll = 1;\nMesh.Smoothing = 20;\n")
    geo("opt_smoothing_3d", CYLHOLE + "Mesh.Smoothing = 10;\nMesh.Optimize = 0;\n", dim=3)


# ---------------------------------------------------------------- mesh size and fields
def sizes():
    geo("size_curv_isotropic", OCC_PLATE + "Mesh.MeshSizeFromCurvature = 20;\nMesh.MeshSizeFromCurvatureIsotropic = 1;\nMesh.MeshSizeMin = 0.01;\n")
    geo("size_curv_3d_torus", """SetFactory("OpenCASCADE");
Torus(1) = {0,0,0, 1, 0.3};
Mesh.MeshSizeFromCurvature = 12;
Mesh.MeshSizeMax = 0.4;
Mesh.MinimumElementsPerTwoPi = 12;
""", dim=3)
    geo("size_points_off_extend0", RECT_HOLE + "MeshSize{5:9} = 0.01;\nMesh.MeshSizeFromPoints = 0;\nMesh.MeshSizeExtendFromBoundary = 0;\nMesh.MeshSizeMax = 0.2;\n")
    for e in [-3, -2, 2]:
        geo(f"size_extend_{str(e).replace('-', 'm')}", RECT_HOLE + f"MeshSize{{5:9}} = 0.01;\nMesh.MeshSizeExtendFromBoundary = {e};\n")
    geo("size_parametric_points", """SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0, 0,0,1, 0.5};
Mesh.MeshSizeFromParametricPoints = 1;
Mesh.MeshSizeMax = 0.2;
""", dim=2)
    geo("size_min_curve_circle_nodes", RECT_HOLE + "lc = 1;\nMesh.MeshSizeMax = 1;\nMesh.MinimumCircleNodes = 30;\nMesh.MinimumCurveNodes = 5;\nMesh.MinimumLineNodes = 4;\n", dim=1)
    geo("size_lc_integration", NACA + "Mesh.LcIntegrationPrecision = 1e-3;\nMesh.MeshSizeFactor = 0.7;\n", dim=1)
    geo("size_from_boundary_cmd", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
MeshSize{1} = 0.02;
MeshSizeFromBoundary Surface{1} = 0;
Mesh.MeshSizeMax = 0.3;
""", dim=3)
    geo("size_meshalgorithm_per_surface", OCC_PLATE + "Rectangle(10) = {0,1.2,0, 2,1};\nMeshAlgorithm Surface{1} = 1;\nMeshAlgorithm Surface{10} = 8;\nRecombine Surface{10};\n")


def fields():
    thr = """Field[1] = Distance;
Field[1].CurvesList = {5:8};
Field[1].Sampling = 60;
Field[2] = Threshold;
Field[2].InField = 1;
Field[2].SizeMin = 0.01;
Field[2].SizeMax = 0.15;
Field[2].DistMin = 0.05;
Field[2].DistMax = 0.5;
"""
    for nm, extra in [("plain", ""), ("sigmoid", "Field[2].Sigmoid = 1;\n"), ("stop", "Field[2].StopAtDistMax = 1;\n")]:
        for a in [5, 6]:
            geo(f"fld_threshold_{nm}_a{a}", RECT_HOLE + thr + extra + f"Background Field = 2;\nMesh.MeshSizeExtendFromBoundary = 0;\nMesh.Algorithm = {a};\n")
    geo("fld_attractor_alias", RECT_HOLE + """Field[1] = Attractor; Field[1].NodesList = {5}; Field[1].EdgesList = {1};
Field[2] = Threshold; Field[2].IField = 1; Field[2].LcMin = 0.01; Field[2].LcMax = 0.15; Field[2].DistMin = 0.05; Field[2].DistMax = 0.6;
Background Field = 2;
""")
    geo("fld_restrict_min_max", RECT_HOLE + thr + """Field[3] = Box; Field[3].VIn = 0.02; Field[3].VOut = 0.2; Field[3].XMin = 1.2; Field[3].XMax = 1.8; Field[3].YMin = 0.2; Field[3].YMax = 0.8; Field[3].Thickness = 0.2;
Field[4] = Restrict; Field[4].InField = 3; Field[4].CurvesList = {2}; Field[4].SurfacesList = {1}; Field[4].IncludeBoundary = 0;
Field[5] = Min; Field[5].FieldsList = {2, 3};
Field[6] = Max; Field[6].FieldsList = {5, 4};
Field[7] = Min; Field[7].FieldsList = {6, 2};
Background Field = 7;
Mesh.MeshSizeExtendFromBoundary = 0;
""")
    geo("fld_distance_surfaces_3d", CYLHOLE + """Field[1] = Distance; Field[1].SurfacesList = {7}; Field[1].Sampling = 20;
Field[2] = Threshold; Field[2].InField = 1; Field[2].SizeMin = 0.04; Field[2].SizeMax = 0.3; Field[2].DistMin = 0.02; Field[2].DistMax = 0.4;
Background Field = 2;
Mesh.MeshSizeExtendFromBoundary = 0;
""", dim=3)
    geo("fld_distance_points_hxt", CYLHOLE + """Field[1] = Distance; Field[1].PointsList = {1, 2};
Field[2] = MathEval; Field[2].F = "0.03 + 0.4*F1";
Background Field = 2;
Mesh.Algorithm3D = 10;
""", dim=3)
    geo("fld_matheval_xyz_frontal3d", BOX + """Field[1] = MathEval; Field[1].F = "0.05 + 0.3*(x+y+z)/3";
Background Field = 1;
Mesh.Algorithm3D = 4;
""", dim=3)
    for f, lo, hi in [("Gradient", 0.1, 0.4), ("Laplacian", 0.5, 1), ("Mean", 0.05, 0.2), ("MaxEigenHessian", 0.2, 0.6), ("Curvature", 1, 5)]:
        geo(f"fld_{f.lower()}_of_matheval", RECT_HOLE + f"""Field[1] = MathEval; Field[1].F = "0.02 + 0.2*((x-1)^2 + (y-0.5)^2)";
Field[2] = {f}; Field[2].InField = 1; Field[2].Delta = 0.01;
Field[3] = Threshold; Field[3].InField = 2; Field[3].DistMin = {lo}; Field[3].DistMax = {hi}; Field[3].SizeMin = 0.02; Field[3].SizeMax = 0.15;
Background Field = 3;
Mesh.MeshSizeExtendFromBoundary = 0;
""")
    geo("fld_gradient_kinds", RECT_HOLE + """Field[1] = MathEval; Field[1].F = "x*x + y";
Field[2] = Gradient; Field[2].InField = 1; Field[2].Kind = 0;
Field[3] = Gradient; Field[3].InField = 1; Field[3].Kind = 1;
Field[4] = Threshold; Field[4].InField = 2; Field[4].DistMin = 0.5; Field[4].DistMax = 2; Field[4].SizeMin = 0.03; Field[4].SizeMax = 0.15;
Field[5] = Threshold; Field[5].InField = 3; Field[5].DistMin = 0.5; Field[5].DistMax = 2; Field[5].SizeMin = 0.04; Field[5].SizeMax = 0.15;
Field[6] = Min; Field[6].FieldsList = {4, 5};
Background Field = 6;
""")
    geo("fld_param_extend", NACA + """Field[1] = Extend; Field[1].CurvesList = {1,2,3}; Field[1].DistMax = 0.6; Field[1].SizeMax = 0.2; Field[1].Power = 1.5;
Background Field = 1;
Mesh.MeshSizeExtendFromBoundary = 0;
""")
    geo("fld_ball_cylinder_frustum", BOX + """Field[1] = Ball; Field[1].Radius = 0.25; Field[1].Thickness = 0.1; Field[1].VIn = 0.04; Field[1].VOut = 0.3;
Field[1].XCenter = 0.2; Field[1].YCenter = 0.2; Field[1].ZCenter = 0.2;
Field[2] = Cylinder; Field[2].Radius = 0.1; Field[2].VIn = 0.05; Field[2].VOut = 0.3; Field[2].XCenter = 0.8; Field[2].YCenter = 0.8; Field[2].ZAxis = 1;
Field[3] = Frustum; Field[3].X1 = 0; Field[3].Y1 = 1; Field[3].Z1 = 0; Field[3].X2 = 1; Field[3].Y2 = 0; Field[3].Z2 = 1;
Field[3].InnerR1 = 0; Field[3].InnerR2 = 0; Field[3].OuterR1 = 0.1; Field[3].OuterR2 = 0.2;
Field[3].InnerV1 = 0.04; Field[3].InnerV2 = 0.06; Field[3].OuterV1 = 0.3; Field[3].OuterV2 = 0.3;
Field[4] = Min; Field[4].FieldsList = {1,2,3};
Background Field = 4;
""", dim=3)
    geo("fld_constant_embedded", BOX + """Point(100) = {0.5,0.5,0.5};
Point{100} In Volume{1};
Field[1] = Constant; Field[1].VIn = 0.05; Field[1].VOut = 0.3; Field[1].SurfacesList = {1}; Field[1].PointsList = {100};
Field[1].IncludeBoundary = 1; Field[1].IncludeEmbedded = 1;
Background Field = 1;
""", dim=3)
    geo("fld_octree", RECT_HOLE + """Field[1] = MathEval; Field[1].F = "0.01 + 0.2*Sqrt((x-0.6)^2+(y-0.5)^2)";
Field[2] = Octree; Field[2].InField = 1;
Background Field = 2;
""")
    geo("fld_param_mapping", RECT_HOLE + """Field[1] = MathEval; Field[1].F = "0.02 + 0.15*x";
Field[2] = Param; Field[2].InField = 1; Field[2].FX = "2-x"; Field[2].FY = "y"; Field[2].FZ = "0";
Background Field = 2;
""")
    geo("fld_lonlat_stereo", """SetFactory("OpenCASCADE");
Sphere(1) = {0,0,0, 1};
Field[1] = MathEval; Field[1].F = "0.1 + 0.2*Abs(y)";
Field[2] = LonLat; Field[2].InField = 1;
Background Field = 2;
Mesh.MeshSizeMax = 0.4;
""")
    geo("fld_postview_bgm", RECT_HOLE + """View "size" {
ST(0,0,0, 2,0,0, 2,1,0){0.01,0.2,0.2};
ST(0,0,0, 2,1,0, 0,1,0){0.01,0.2,0.05};
};
Field[1] = PostView; Field[1].ViewIndex = 0; Field[1].CropNegativeValues = 1;
Background Field = 1;
Mesh.MeshSizeExtendFromBoundary = 0;
""")
    py("fld_postview_viewtag_closest", f"""
open('m.geo', 'w').write({RECT_HOLE!r})
gmsh.merge('m.geo')
v = gmsh.view.add('size')
gmsh.view.addListData(v, 'ST', 2, [0,2,2, 0,0,1, 0,0,0, 0.01,0.2,0.2, 0,2,0, 0,1,1, 0,0,0, 0.01,0.2,0.05])
print('view tags', gmsh.view.getTags())
f = gmsh.model.mesh.field.add('PostView')
gmsh.model.mesh.field.setNumber(f, 'ViewTag', v)
gmsh.model.mesh.field.setNumber(f, 'UseClosest', 1)
gmsh.model.mesh.field.setAsBackgroundMesh(f)
gmsh.option.setNumber('Mesh.MeshSizeExtendFromBoundary', 0)
gmsh.model.mesh.generate(2)
gmsh.write('out.msh')
""")
    # structured grid file (text format): origin, spacing, dims, values
    vals = " ".join(f"{0.02 + 0.02 * ((i + j + k) % 5):.3f}" for i in range(4) for j in range(4) for k in range(2))
    geo("fld_structured_text", RECT_HOLE + """Field[1] = Structured; Field[1].FileName = "grid.txt"; Field[1].TextFormat = 1;
Field[1].SetOutsideValue = 1; Field[1].OutsideValue = 0.2;
Background Field = 1;
Mesh.MeshSizeExtendFromBoundary = 0;
""", files={"grid.txt": f"0 0 -1\n0.7 0.35 2\n4 4 2\n{vals}\n"})
    geo("fld_automatic_nop4est", BOX + "Field[1] = AutomaticMeshSizeField; Field[1].hMin = 0.05; Field[1].hMax = 0.3;\nBackground Field = 1;\n", dim=1)
    geo("fld_unknown_type", RECT_HOLE + "Field[1] = NoSuchField;\nField[2] = MathEval; Field[2].NoSuchOption = 3;\nBackground Field = 7;\n")
    parse("fld_list_and_delete", RECT_HOLE + """Field[1] = MathEval; Field[1].F = "0.1";
Field[2] = Min; Field[2].FieldsList = {1};
Delete Field[1];
Background Field = 2;
Mesh 2;
Save "out.msh";
""")
    # anisotropic fields with bamg and mmg3d
    geo("fld_mathevalaniso_bamg", RECT_HOLE + """Field[1] = MathEvalAniso;
Field[1].M11 = "2500"; Field[1].M22 = "100 + 2000*y"; Field[1].M12 = "300*x";
Field[1].M33 = "1"; Field[1].M13 = "0"; Field[1].M23 = "0";
Background Field = 1;
Mesh.Algorithm = 7;
""")
    geo("fld_attractoraniso_bamg", RECT_HOLE + """Field[1] = AttractorAnisoCurve; Field[1].CurvesList = {5:8}; Field[1].Sampling = 40;
Field[1].DistMin = 0.02; Field[1].DistMax = 0.4; Field[1].SizeMinNormal = 0.005; Field[1].SizeMaxNormal = 0.15;
Field[1].SizeMinTangent = 0.04; Field[1].SizeMaxTangent = 0.15;
Background Field = 1;
Mesh.Algorithm = 7;
Mesh.AnisoMax = 20;
""")
    geo("fld_minaniso_intersect_bamg", RECT_HOLE + """Field[1] = MathEvalAniso; Field[1].M11 = "400"; Field[1].M22 = "4"; Field[1].M12 = "0"; Field[1].M33 = "1"; Field[1].M13 = "0"; Field[1].M23 = "0";
Field[2] = MathEvalAniso; Field[2].M11 = "4"; Field[2].M22 = "400*(y+0.1)"; Field[2].M12 = "0"; Field[2].M33 = "1"; Field[2].M13 = "0"; Field[2].M23 = "0";
Field[3] = MinAniso; Field[3].FieldsList = {1, 2};
Field[4] = IntersectAniso; Field[4].FieldsList = {1, 2};
Background Field = 4;
Mesh.Algorithm = 7;
""")
    geo("fld_minaniso_bamg", RECT_HOLE + """Field[1] = MathEvalAniso; Field[1].M11 = "400"; Field[1].M22 = "4"; Field[1].M12 = "0"; Field[1].M33 = "1"; Field[1].M13 = "0"; Field[1].M23 = "0";
Field[2] = MathEval; Field[2].F = "0.05";
Field[3] = MinAniso; Field[3].FieldsList = {1, 2};
Background Field = 3;
Mesh.Algorithm = 7;
""")
    geo("fld_aniso_mmg3d", BOX + """Field[1] = MathEvalAniso; Field[1].M11 = "400"; Field[1].M22 = "25"; Field[1].M33 = "25";
Field[1].M12 = "0"; Field[1].M13 = "0"; Field[1].M23 = "0";
Background Field = 1;
Mesh.Algorithm3D = 7;
Mesh.AnisoMax = 10;
""", dim=3)
    geo("fld_threshold_mmg3d", CYLHOLE + """Field[1] = Distance; Field[1].SurfacesList = {7};
Field[2] = Threshold; Field[2].InField = 1; Field[2].SizeMin = 0.05; Field[2].SizeMax = 0.3; Field[2].DistMin = 0.05; Field[2].DistMax = 0.5;
Background Field = 2;
Mesh.Algorithm3D = 7;
""", dim=3)
    # bamg with a tensor post-processing view as metric
    geo("bamg_tensor_view_metric", RECT_HOLE + """View "metric" {
TT(0,0,0, 2,0,0, 2,1,0){400,0,0,0,25,0,0,0,1, 400,0,0,0,25,0,0,0,1, 100,0,0,0,100,0,0,0,1};
TT(0,0,0, 2,1,0, 0,1,0){400,0,0,0,25,0,0,0,1, 100,0,0,0,100,0,0,0,1, 25,0,0,0,400,0,0,0,1};
};
Field[1] = PostView; Field[1].ViewIndex = 0;
Background Field = 1;
Mesh.Algorithm = 7;
""")
    geo("bamg_scalar_view_bgm", OCC_PLATE + """View "size" {
ST(0,0,0, 2,0,0, 2,1,0){0.02,0.1,0.1};
ST(0,0,0, 2,1,0, 0,1,0){0.02,0.1,0.03};
};
Background Mesh View[0];
Mesh.Algorithm = 7;
""")
    geo("bamg_recombine", OCC_PLATE + "Mesh.Algorithm = 7;\nMesh.RecombineAll = 1;\n")
    for a in [1, 5, 6]:
        geo(f"fld_aniso_tensor_algo{a}", RECT_HOLE + """Field[1] = MathEvalAniso; Field[1].M11 = "900"; Field[1].M22 = "36"; Field[1].M12 = "0"; Field[1].M33 = "1"; Field[1].M13 = "0"; Field[1].M23 = "0";
Background Field = 1;
""" + f"Mesh.Algorithm = {a};\n")
    # AdaptMesh with levelsets (meshMetric) techniques 1..5
    for tech, params in [(1, "{0.05, 0.005, 0.1}"), (2, "{300, 0.01, 0.2}"), (3, "{0.05, 0.005, 0.1, 15}"),
                         (4, "{0.05, 0.005, 0.1, 15, 0.03}"), (5, "{0.05, 0.005, 0.1, 15}")]:
        parse(f"adapt_levelset_t{tech}", """SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.15;
Levelset MathEval(1) = "x^2 + y^2 - 0.25";
Mesh 2;
""" + f"AdaptMesh {{{tech}}} {{1}} {{{params}}} {{2, 0}};\nSave \"out.msh\";\n")
    parse("adapt_levelset_meshall", """SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.15;
Levelset Sphere(1) = {{0,0,0}, 0.5};
Mesh 2;
AdaptMesh {1} {1} {{0.05, 0.01, 0.1}} {1, 1};
Save "out.msh";
""")
    parse("adapt_levelset_3d_mmg", """SetFactory("OpenCASCADE");
Box(1) = {-1,-1,-1, 2,2,2};
Mesh.MeshSizeMax = 0.4;
Levelset MathEval(1) = "x^2 + y^2 + z^2 - 0.36";
Mesh 3;
AdaptMesh {1} {1} {{0.1, 0.05, 0.4}} {1, 0};
Save "out.msh";
""")
    parse("adapt_errors", RECT_HOLE + """Levelset MathEval(1) = "x - 1";
AdaptMesh {} {1} {{0.1}} {1, 0};
AdaptMesh {1, 2} {1} {{0.1}} {1, 0};
AdaptMesh {1} {7} {{0.1}} {1, 0};
""")


# ---------------------------------------------------------------- periodic
def periodic():
    sq = """lc = 0.1;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1,1,0,lc}; Point(4)={0,1,0,lc};
Point(5)={0.5,0.5,0,lc}; Point(6)={0.7,0.5,0,lc}; Point(7)={0.3,0.5,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={4,3}; Line(4)={1,4};
Circle(5)={6,5,7}; Circle(6)={7,5,6};
Curve Loop(1)={1,2,-3,-4}; Curve Loop(2)={5,6}; Plane Surface(1)={1,2};
"""
    for a in [1, 5, 6, 8]:
        geo(f"per2d_curves_a{a}", sq + f"Periodic Curve{{3}} = {{1}};\nPeriodic Curve{{2}} = {{4}};\nMesh.Algorithm = {a};\n"
            + ("Mesh.RecombineAll = 1;\n" if a == 8 else ""), extra="-format msh22", out="out.msh")
    geo("per2d_curves_translate_msh4", sq + "Periodic Curve{3} = {1} Translate{0,1,0};\nPeriodic Curve{2} = {4} Translate{1,0,0};\nMesh.ElementOrder = 2;\n")
    geo("per2d_curve_reversed", sq + "Periodic Curve{-3} = {1};\n")
    geo("per2d_bad_nodes_mismatch", sq + "Transfinite Curve{1} = 7;\nTransfinite Curve{3} = 9;\nPeriodic Curve{3} = {1};\n")
    cube = """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.25;
"""
    geo("per3d_translate_xyz", cube + """Periodic Surface{2} = {1} Translate{1,0,0};
Periodic Surface{4} = {3} Translate{0,1,0};
Periodic Surface{6} = {5} Translate{0,0,1};
""", dim=3)
    geo("per3d_affine", cube + "Periodic Surface{2} = {1} Affine{1,0,0,1, 0,1,0,0, 0,0,1,0, 0,0,0,1};\n", dim=3)
    geo("per3d_translate_hxt", cube + "Periodic Surface{2} = {1} Translate{1,0,0};\nMesh.Algorithm3D = 10;\n", dim=3)
    geo("per3d_translate_recombine", cube + "Periodic Surface{2} = {1} Translate{1,0,0};\nMesh.RecombineAll = 1;\nMesh.Algorithm = 8;\n", dim=3)
    geo("per3d_rotate_sector", """SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0, 0,0,1, 1, Pi/3};
Mesh.MeshSizeMax = 0.2;
Periodic Surface{5} = {4} Rotate{{0,0,1},{0,0,0},Pi/3};
""", dim=3)
    geo("per3d_geo_rotate", """lc = 0.2;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={2,0,0,lc};
Point(4)={0,2,0,lc}; Point(5)={0,1,0,lc};
Line(1)={2,3}; Circle(2)={3,1,4}; Line(3)={4,5}; Circle(4)={5,1,2};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
v[] = Extrude{0,0,0.5}{Surface{1};};
Periodic Surface{v[4]} = {v[2]} Rotate{{0,0,1},{0,0,0},Pi/2};
""", dim=3)
    geo("per3d_transfinite", cube + """Transfinite Curve{:} = 5;
Transfinite Surface{:};
Recombine Surface{:};
Transfinite Volume{1};
Periodic Surface{2} = {1} Translate{1,0,0};
""", dim=3)
    geo("per3d_mesh_size_mismatch", cube + "MeshSize{1} = 0.05;\nPeriodic Surface{2} = {1} Translate{1,0,0};\n", dim=3)
    geo("per3d_wrong_translation", cube + "Periodic Surface{2} = {1} Translate{0.5,0,0};\n", dim=3)
    py("per_api_getperiodic", """
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
T = [1,0,0,1, 0,1,0,0, 0,0,1,0, 0,0,0,1]
gmsh.model.mesh.setPeriodic(2, [2], [1], T)
gmsh.model.mesh.generate(3)
tm, nt, nm, a = gmsh.model.mesh.getPeriodicNodes(2, 2, includeHighOrderNodes=False)
print('master', tm, 'nodes', len(nt), 'affine', [round(x, 6) for x in a])
k = gmsh.model.mesh.getPeriodicKeys(gmsh.model.mesh.getElementType('triangle', 1), 'Lagrange', 2)
print('keys', k[0], len(k[1]))
gmsh.write('out.msh')
gmsh.option.setNumber('Mesh.MshFileVersion', 2.2)
gmsh.write('out22.msh')
""")


# ---------------------------------------------------------------- embedded entities
def embedded():
    vol = """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Point(100) = {0.5,0.5,0.5, 0.02};
Point(101) = {0.2,0.2,0.3, 0.05};
Point(102) = {0.8,0.7,0.6, 0.05};
Line(100) = {101, 102};
Rectangle(100) = {0.2,0.2,0.75, 0.6,0.5};
Mesh.MeshSizeMax = 0.25;
"""
    emb = "Point{100} In Volume{1};\nCurve{100} In Volume{1};\nSurface{100} In Volume{1};\n"
    for a in [1, 4, 7, 10]:
        geo(f"emb3d_all_a{a}", vol + emb + f"Mesh.Algorithm3D = {a};\n", dim=3)
    geo("emb3d_hxt_threads1_opt", vol + emb + "Mesh.Algorithm3D = 10;\nMesh.Optimize = 1;\nMesh.OptimizeThreshold = 0.5;\n", dim=3)
    geo("emb2d_points_curves", OCC_PLATE + """Point(100) = {1,0.15,0, 0.01};
Point(101) = {0.2,0.2,0, 0.03}; Point(102) = {0.3,0.8,0, 0.03};
Line(100) = {101,102};
Point{100} In Surface{1};
Curve{100} In Surface{1};
""")
    geo("emb2d_algo_quads", OCC_PLATE + """Point(101) = {0.2,0.2,0, 0.03}; Point(102) = {0.3,0.8,0, 0.03};
Line(100) = {101,102};
Curve{100} In Surface{1};
Mesh.Algorithm = 8; Mesh.RecombineAll = 1;
""")
    geo("emb2d_geo_transfinite_err", """Point(1)={0,0,0,0.1}; Point(2)={1,0,0,0.1}; Point(3)={1,1,0,0.1}; Point(4)={0,1,0,0.1}; Point(5)={0.5,0.5,0,0.1};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Curve Loop(1)={1:4}; Plane Surface(1)={1};
Point{5} In Surface{1};
Transfinite Surface{1};
""")
    geo("emb3d_intersecting_curve_err", vol + "Point(200) = {0.5,0.5,-0.5}; Point(201) = {0.5,0.5,1.5};\nLine(200) = {200,201};\nCurve{200} In Volume{1};\n", dim=3)
    py("emb_api_getembedded", """
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
p = gmsh.model.occ.addPoint(0.5, 0.5, 0.5, 0.05)
gmsh.model.occ.synchronize()
gmsh.model.mesh.embed(0, [p], 3, 1)
print('embedded', gmsh.model.mesh.getEmbedded(3, 1))
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
gmsh.model.mesh.removeEmbedded([(3, 1)])
print('after remove', gmsh.model.mesh.getEmbedded(3, 1))
gmsh.write('out.msh')
""")


# ---------------------------------------------------------------- compounds
def compounds():
    split = """lc = 0.1;
Point(1)={0,0,0,lc}; Point(2)={0.3,0,0,lc}; Point(3)={0.6,0.02,0,lc}; Point(4)={1,0,0,lc};
Point(5)={1,1,0,lc}; Point(6)={0,1,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,5}; Line(5)={5,6}; Line(6)={6,1};
Curve Loop(1)={1:6}; Plane Surface(1)={1};
"""
    geo("cmp_curve", split + "Compound Curve{1,2,3};\n")
    geo("cmp_curve_transfinite", split + "Compound Curve{1,2,3};\nTransfinite Curve{1,2,3} = 12;\n")
    surfs = """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Coherence;
Mesh.MeshSizeMax = 0.2;
"""
    for cc in [0, 1]:
        geo(f"cmp_surface_classify{cc}", surfs + f"Compound Surface{{3, 8}};\nCompound Surface{{5, 10}};\nMesh.CompoundClassify = {cc};\n", dim=2)
    geo("cmp_surface_sizefactor", surfs + "Compound Surface{3, 8};\nMesh.CompoundMeshSizeFactor = 0.5;\n", dim=2)
    geo("cmp_surface_recombine", surfs + "Compound Surface{3, 8};\nMesh.RecombineAll = 1;\n", dim=2)
    geo("cmp_naca_curves", NACA + "Compound Curve{1, 3, 2};\n")


# ---------------------------------------------------------------- STL / discrete
def stl_torus(n=24, m=12, R=1.0, r=0.35):
    import math
    out = ["solid t"]
    def P(i, j):
        u, v = 2 * math.pi * i / n, 2 * math.pi * j / m
        return ((R + r * math.cos(v)) * math.cos(u), (R + r * math.cos(v)) * math.sin(u), r * math.sin(v))
    for i in range(n):
        for j in range(m):
            a, b, c, d = P(i, j), P(i + 1, j), P(i + 1, j + 1), P(i, j + 1)
            for t in ((a, b, c), (a, c, d)):
                out.append(" facet normal 0 0 0\n  outer loop")
                out += [f"   vertex {x:.6f} {y:.6f} {z:.6f}" for x, y, z in t]
                out.append("  endloop\n endfacet")
    out.append("endsolid t")
    return "\n".join(out) + "\n"


def stl_box(nx=4):
    """Cube [0,1]^3 surface, each face split into nx*nx*2 triangles."""
    out = ["solid b"]
    def face(o, u, v):
        for i in range(nx):
            for j in range(nx):
                p = lambda a, b: tuple(o[k] + u[k] * a / nx + v[k] * b / nx for k in range(3))
                for t in ((p(i, j), p(i + 1, j), p(i + 1, j + 1)), (p(i, j), p(i + 1, j + 1), p(i, j + 1))):
                    out.append(" facet normal 0 0 0\n  outer loop")
                    out.extend(f"   vertex {x:.6f} {y:.6f} {z:.6f}" for x, y, z in t)
                    out.append("  endloop\n endfacet")
    face((0, 0, 0), (0, 1, 0), (1, 0, 0)); face((0, 0, 1), (1, 0, 0), (0, 1, 0))
    face((0, 0, 0), (1, 0, 0), (0, 0, 1)); face((0, 1, 0), (0, 0, 1), (1, 0, 0))
    face((0, 0, 0), (0, 0, 1), (0, 1, 0)); face((1, 0, 0), (0, 1, 0), (0, 0, 1))
    out.append("endsolid b")
    return "\n".join(out) + "\n"


def stl():
    T, B = {"torus.stl": stl_torus()}, {"box.stl": stl_box()}
    geo("stl_torus_reparam", 'Merge "torus.stl";\nClassifySurfaces{40*Pi/180, 1, 1, Pi};\nCreateGeometry;\n'
        'Surface Loop(1) = Surface{:};\nVolume(1) = {1};\nMesh.MeshSizeMax = 0.25;\n', dim=3, files=T)
    geo("stl_torus_noreparam", 'Merge "torus.stl";\nClassifySurfaces{40*Pi/180, 1, 0};\nCreateGeometry;\nMesh.MeshSizeMax = 0.2;\n', files=T)
    geo("stl_torus_maxtris", 'Merge "torus.stl";\nMesh.ReparamMaxTriangles = 50;\nClassifySurfaces{40*Pi/180, 1, 1, Pi};\nCreateGeometry;\nMesh.MeshSizeMax = 0.25;\n', files=T)
    geo("stl_box_edges_quads", 'Merge "box.stl";\nClassifySurfaces{30*Pi/180, 1, 1, 30*Pi/180};\nCreateGeometry;\n'
        'Surface Loop(1) = Surface{:};\nVolume(1) = {1};\nMesh.MeshSizeMax = 0.2;\nMesh.Algorithm = 8;\nMesh.RecombineAll = 1;\n', dim=2, files=B)
    geo("stl_box_hxt_volume", 'Merge "box.stl";\nClassifySurfaces{30*Pi/180, 1, 1, 30*Pi/180};\nCreateGeometry;\n'
        'Surface Loop(1) = Surface{:};\nVolume(1) = {1};\nMesh.MeshSizeMax = 0.2;\nMesh.Algorithm3D = 10;\n', dim=3, files=B)
    geo("stl_box_createtopology_only", 'Merge "box.stl";\nCreateTopology;\nMesh.MeshSizeMax = 0.2;\nCreateGeometry;\n', files=B)
    geo("stl_torus_direct_volume", 'Merge "torus.stl";\nSurface Loop(1) = {1};\nVolume(1) = {1};\nMesh.Algorithm3D = 1;\n', dim=3, files=T)
    py("stl_api_classify_angles", """
gmsh.merge('torus.stl')
gmsh.model.mesh.classifySurfaces(0.6, True, True, 0.6, True)
gmsh.model.mesh.createGeometry()
print('surfaces', len(gmsh.model.getEntities(2)), 'curves', len(gmsh.model.getEntities(1)))
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(2)
gmsh.write('out.msh')
""", files=T)


# ---------------------------------------------------------------- only visible / only empty, refinement
def visible_refine():
    two = """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Coherence;
Mesh.MeshSizeMax = 0.3;
"""
    geo("vis_only_visible_3d", two + "Hide{Volume{2};}\nMesh.MeshOnlyVisible = 1;\n", dim=3)
    geo("vis_only_visible_3d_recursive", two + "Recursive Hide{Volume{2};}\nMesh.MeshOnlyVisible = 1;\n", dim=3)
    geo("vis_only_visible_2d", OCC_PLATE + "Rectangle(10) = {0,1.2,0, 2,1};\nHide{Surface{10};}\nMesh.MeshOnlyVisible = 1;\n")
    parse("vis_only_empty", two + """MeshSize{:} = 0.15;
Mesh 3;
Save "first.msh";
Delete Physicals;
Mesh.MeshOnlyEmpty = 1;
Mesh.MeshSizeFactor = 0.5;
Mesh 3;
Save "second.msh";
""")
    py("vis_only_empty_api", """
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.addBox(1, 0, 0, 1, 1, 1)
gmsh.model.occ.fragment([(3, 1)], [(3, 2)])
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
gmsh.model.mesh.clear([(3, 2)])
print('after clear', len(gmsh.model.mesh.getElements(3, 2)[1]))
gmsh.option.setNumber('Mesh.MeshOnlyEmpty', 1)
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.15)
gmsh.model.mesh.generate(3)
print('vol1', len(gmsh.model.mesh.getElements(3, 1)[1][0]), 'vol2', len(gmsh.model.mesh.getElements(3, 2)[1][0]))
gmsh.write('out.msh')
""")
    parse("ref_refinemesh_cmd", two + """Mesh 3;
RefineMesh;
Save "r1.msh";
Mesh.SecondOrderLinear = 1;
RefineMesh;
Save "r2.msh";
""")
    parse("ref_refine_order2_curved", SPH + """Mesh 3;
SetOrder 2;
RefineMesh;
Save "out.msh";
""")
    parse("ref_refine_hex_prism_pyr", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Coherence;
Transfinite Curve{:} = 3;
Transfinite Surface{:};
Recombine Surface{1,2,3,4,5,6};
Transfinite Volume{1};
Recombine Volume{1};
Mesh 3;
RefineMesh;
Save "out.msh";
""")
    geo("ref_subdiv3_barycentric_3d", CYLHOLE + "Mesh.SubdivisionAlgorithm = 3;\n", dim=3)
    geo("ref_subdiv1_order2", OCC_PLATE + "Mesh.SubdivisionAlgorithm = 1;\nMesh.ElementOrder = 2;\n")
    geo("ref_refine_steps_meshadapt", OCC_PLATE + "Mesh.Algorithm = 1;\nMesh.RefineSteps = 3;\nMesh.MeshSizeFromCurvature = 15;\n")
    py("ref_api_split_quads", """
gmsh.model.occ.addRectangle(0, 0, 0, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.2)
gmsh.option.setNumber('Mesh.RecombineAll', 1)
gmsh.model.mesh.generate(2)
gmsh.model.mesh.splitQuadrangles(2)
print('tris after split', len(gmsh.model.mesh.getElementsByType(2)[0]))
gmsh.model.mesh.recombine()
print('quads after recombine', len(gmsh.model.mesh.getElementsByType(3)[0]))
gmsh.model.mesh.refine()
print('after refine', [len(x) for x in gmsh.model.mesh.getElements(2)[1]])
gmsh.model.mesh.splitQuadrangles(4)
gmsh.write('out.msh')
""")


# ---------------------------------------------------------------- quasi-structured quads (algorithm 11)
def quadqs():
    shapes = {
        "box": "Box(1) = {0,0,0, 1,1,1};\nMesh.MeshSizeMax = 0.35;\n",
        "cyl": "Cylinder(1) = {0,0,0, 0,0,1, 0.5};\nMesh.MeshSizeMax = 0.3;\n",
        "sphere": "Sphere(1) = {0,0,0, 1};\nMesh.MeshSizeMax = 0.6;\n",
        "torus": "Torus(1) = {0,0,0, 1, 0.3};\nMesh.MeshSizeMax = 0.4;\n",
        "plate": "Rectangle(1) = {0,0,0, 2,1};\nDisk(2) = {0.6,0.5,0, 0.2};\nBooleanDifference{ Surface{1}; Delete; }{ Surface{2}; Delete; }\nMesh.MeshSizeMax = 0.1;\n",
        "fillet": "Box(1) = {0,0,0, 1,1,1};\nf() = Abs(Boundary{Surface{1};});\nFillet{1}{f(0)}{0.2}\nMesh.MeshSizeMax = 0.3;\n",
        "boolean": "Box(1) = {0,0,0, 1,1,1};\nCylinder(2) = {0.5,0.5,-0.1, 0,0,1.2, 0.25};\nBooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }\nMesh.MeshSizeMax = 0.15;\n",
    }
    for nm, body in shapes.items():
        geo(f"qqs_{nm}", 'SetFactory("OpenCASCADE");\n' + body + "Mesh.Algorithm = 11;\nMesh.QuadqsTopologyOptimizationMethods = 100;\n")
    base = 'SetFactory("OpenCASCADE");\n' + shapes["fillet"] + "Mesh.Algorithm = 11;\n"
    for sm in [1, 2, 3, 4]:
        geo(f"qqs_sizemap{sm}_fillet", base + f"Mesh.QuadqsSizemapMethod = {sm};\nMesh.QuadqsTopologyOptimizationMethods = 100;\n")
    for tm in [100, 10, 1, 110]:
        geo(f"qqs_topo{tm}_fillet", base + f"Mesh.QuadqsTopologyOptimizationMethods = {tm};\n")
    geo("qqs_boldness_scaling", base + "Mesh.QuadqsRemeshingBoldness = 0.9;\nMesh.QuadqsScalingOnTriangulation = 0.5;\n")
    geo("qqs_with_field", 'SetFactory("OpenCASCADE");\n' + shapes["plate"] + """Field[1] = MathEval; Field[1].F = "0.1 + 0.1*x";
Background Field = 1;
Mesh.Algorithm = 11;
Mesh.QuadqsSizemapMethod = 3;
""")
    geo("qqs_hex_volume", 'SetFactory("OpenCASCADE");\n' + shapes["cyl"] + "Mesh.Algorithm = 11;\nMesh.QuadqsTopologyOptimizationMethods = 100;\nMesh.Recombine3DAll = 1;\n", dim=3)
    geo("qqs_geo_kernel_transfinite_mix", """Point(1)={0,0,0,0.2}; Point(2)={1,0,0,0.2}; Point(3)={1,1,0,0.2}; Point(4)={0,1,0,0.2};
Point(5)={2,0,0,0.2}; Point(6)={2,1,0,0.2};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1}; Line(5)={2,5}; Line(6)={5,6}; Line(7)={6,3};
Curve Loop(1)={1:4}; Plane Surface(1)={1}; Curve Loop(2)={5,6,7,-2}; Plane Surface(2)={2};
Transfinite Curve{1,3,4,2} = 8; Transfinite Surface{1};
Mesh.Algorithm = 11;
""")


# ---------------------------------------------------------------- 3D algorithms with options
def algo3d():
    many = """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Sphere(3) = {1,0.5,0.5, 0.3};
BooleanFragments{ Volume{1,2,3}; Delete; }{}
Mesh.MeshSizeMax = 0.2;
"""
    for a in [1, 4, 10]:
        geo(f"a3d_multivol_a{a}", many + f"Mesh.Algorithm3D = {a};\n", dim=3)
    geo("a3d_hxt_noopt", many + "Mesh.Algorithm3D = 10;\nMesh.Optimize = 0;\n", dim=3)
    geo("a3d_hxt_threshold", CYLHOLE + "Mesh.Algorithm3D = 10;\nMesh.OptimizeThreshold = 0.7;\n", dim=3)
    geo("a3d_hxt_internal_surface", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Rectangle(10) = {0.2,0.2,0.5, 0.6,0.6};
BooleanFragments{ Volume{1}; Delete; }{ Surface{10}; Delete; }
Mesh.MeshSizeMax = 0.2;
Mesh.Algorithm3D = 10;
""", dim=3)
    geo("a3d_hxt_recombine", BOX + "Mesh.Algorithm3D = 10;\nMesh.RecombineAll = 1;\nMesh.Algorithm = 8;\n", dim=3)
    geo("a3d_frontal_hole_netgen", CYLHOLE + "Mesh.Algorithm3D = 4;\nMesh.Optimize = 1;\n", dim=3)
    geo("a3d_frontal_quads_pyramids", BOX + "Mesh.Algorithm3D = 4;\nMesh.RecombineAll = 1;\n", dim=3)
    geo("a3d_mmg_cylhole", CYLHOLE + "Mesh.Algorithm3D = 7;\n", dim=3)
    geo("a3d_mmg_anisomax", CYLHOLE + "Mesh.Algorithm3D = 7;\nMesh.AnisoMax = 2;\n", dim=3)
    geo("a3d_initial_only", CYLHOLE + "Mesh.Algorithm3D = 3;\n", dim=3)
    geo("a3d_delaunay_maxiter", CYLHOLE + "Mesh.MaxIterDelaunay3D = 50;\n", dim=3)
    geo("a3d_random_factor3d", CYLHOLE + "Mesh.RandomFactor3D = 1e-10;\n", dim=3)
    geo("a3d_tolerance_initial", CYLHOLE + "Mesh.ToleranceInitialDelaunay = 1e-6;\n", dim=3)
    geo("a3d_delaunay_bad_surface", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {0.5,0.5,0.5, 1,1,1};
Mesh.MeshSizeMax = 0.3;
""", dim=3)
    geo("a3d_algoswitch_failure", OCC_PLATE + "Mesh.Algorithm = 5;\nMesh.AlgorithmSwitchOnFailure = 1;\nMesh.MaxRetries = 3;\n")
    geo("a2d_old_initial_delaunay", OCC_PLATE + "Mesh.Algorithm = 5;\nMesh.OldInitialDelaunay2D = 1;\n")
    geo("a2d_initial_only_wrongsize", OCC_PLATE + "Mesh.Algorithm = 3;\n")


# ---------------------------------------------------------------- partitioning
def partition():
    m = CYLHOLE + "Physical Volume(\"v\") = {1};\nPhysical Surface(\"s\") = {1,2,3};\n"
    combos = {
        "rec_rand": "Mesh.MetisAlgorithm = 1;\nMesh.MetisEdgeMatching = 1;\n",
        "kway_shem_greedy": "Mesh.MetisAlgorithm = 2;\nMesh.MetisEdgeMatching = 2;\nMesh.MetisRefinementAlgorithm = 2;\n",
        "kway_vol_minconn": "Mesh.MetisAlgorithm = 2;\nMesh.MetisObjective = 2;\nMesh.MetisMinConn = 1;\n",
        "kway_cut_minconn": "Mesh.MetisAlgorithm = 2;\nMesh.MetisObjective = 1;\nMesh.MetisMinConn = 1;\nMesh.MetisMaxLoadImbalance = 1.3;\n",
        "rec_sep2": "Mesh.MetisAlgorithm = 1;\nMesh.MetisRefinementAlgorithm = 3;\n",
        "rec_sep1": "Mesh.MetisAlgorithm = 1;\nMesh.MetisRefinementAlgorithm = 4;\n",
        "kway_fm_imbal": "Mesh.MetisAlgorithm = 2;\nMesh.MetisRefinementAlgorithm = 1;\nMesh.MetisMaxLoadImbalance = 1.01;\n",
        "weights": "Mesh.PartitionTetWeight = 5;\nMesh.PartitionTriWeight = 2;\nMesh.PartitionLineWeight = 0;\n",
    }
    for k, o in combos.items():
        geo(f"part_metis_{k}", m + o, dim=3, extra="-part 4")
    geo("part_topology_file", m + "Mesh.PartitionTopologyFile = 1;\nMesh.PartitionCreateTopology = 1;\nMesh.PartitionCreatePhysicals = 1;\n", dim=3, extra="-part 3")
    geo("part_ghosts_physicals_msh22", m + "Mesh.PartitionCreateGhostCells = 1;\nMesh.MshFileVersion = 2.2;\nMesh.PartitionOldStyleMsh2 = 0;\n", dim=3, extra="-part 3")
    geo("part_convert_msh2", m + "Mesh.PartitionConvertMsh2 = 1;\nMesh.MshFileVersion = 2.2;\n", dim=3, extra="-part 3")
    geo("part_savetopology_split", m + "Mesh.SaveTopology = 1;\nMesh.PartitionSplitMeshFiles = 1;\n", dim=3, extra="-part 3")
    geo("part_hybrid_weights", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1}; Box(2) = {1,0,0, 1,1,1}; Coherence;
Transfinite Curve{:} = 4; Transfinite Surface{:}; Recombine Surface{:};
Transfinite Volume{1}; Recombine Volume{1};
Mesh.PartitionHexWeight = 3; Mesh.PartitionPyramidWeight = 2; Mesh.PartitionQuadWeight = 2;
""", dim=3, extra="-part 3")
    geo("part_2d_quads_prisms", OCC_PLATE + "Mesh.RecombineAll = 1;\nMesh.PartitionQuadWeight = 4;\nMesh.PartitionCreatePhysicals = 0;\n", extra="-part 5")
    parse("part_command_and_reread", m + """Mesh 3;
PartitionMesh 4;
Save "part.msh";
Merge "part.msh";
Save "back.msh";
""")
    parse("part_partitionmesh_1", m + "Mesh 3;\nPartitionMesh 1;\nSave \"out.msh\";\nPartitionMesh 0;\n")
    py("part_api_unpartition", """
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
gmsh.model.mesh.partition(3)
print('partitions', gmsh.model.getNumberOfPartitions())
for e in gmsh.model.getEntities(3):
    print(e, gmsh.model.getPartitions(*e), gmsh.model.getParent(*e))
gmsh.write('part.msh')
gmsh.model.mesh.unpartition()
print('after unpartition', gmsh.model.getNumberOfPartitions())
els = gmsh.model.mesh.getElementsByType(4)[0]
parts = [1 + (i % 2) for i in range(len(els))]
gmsh.model.mesh.partition(2, list(els), parts)
gmsh.write('manual.msh')
""")
    for nm, opts in [("x4", "Plugin(SimplePartition).NumSlicesX = 4;\n"),
                     ("xyz", "Plugin(SimplePartition).NumSlicesX = 2;\nPlugin(SimplePartition).NumSlicesY = 2;\nPlugin(SimplePartition).NumSlicesZ = 2;\n"),
                     ("mapping", 'Plugin(SimplePartition).NumSlicesX = 3;\nPlugin(SimplePartition).MappingX = "t^2";\nPlugin(SimplePartition).NumSlicesY = 2;\nPlugin(SimplePartition).MappingY = "Sqrt(t)";\n'),
]:
        parse(f"part_simple_{nm}", m + "Mesh 3;\n" + opts + "Plugin(SimplePartition).Run;\nSave \"out.msh\";\n")


# ---------------------------------------------------------------- plugins on meshes: Crack, VoroMetal, CutMesh/levelsets
def plugins():
    crack2d = """SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 2,1};
Point(10) = {0.5,0.5,0}; Point(11) = {1.5,0.5,0};
Line(10) = {10, 11};
Curve{10} In Surface{1};
Physical Curve(100) = {10};
Physical Point(101) = {10};
Physical Surface(1) = {1};
Mesh.MeshSizeMax = 0.1;
Mesh 2;
"""
    parse("crack_2d_basic", crack2d + "Plugin(Crack).Dimension = 1;\nPlugin(Crack).PhysicalGroup = 100;\nPlugin(Crack).Run;\nSave \"out.msh\";\n")
    parse("crack_2d_open_bnd_newphys", crack2d + "Plugin(Crack).Dimension = 1;\nPlugin(Crack).PhysicalGroup = 100;\n"
          "Plugin(Crack).OpenBoundaryPhysicalGroup = 101;\nPlugin(Crack).NewPhysicalGroup = 200;\nPlugin(Crack).NormalY = 1;\nPlugin(Crack).NormalZ = 0;\n"
          "Plugin(Crack).SwapOrientation = 1;\nPlugin(Crack).DebugView = 1;\nPlugin(Crack).Run;\nSave \"out.msh\";\n" + save_views())
    parse("crack_3d_surface", """SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Rectangle(10) = {0.2,0.2,0.5, 0.6,0.6};
Surface{10} In Volume{1};
Physical Surface(100) = {10};
Physical Curve(101) = {13, 14};
Physical Volume(1) = {1};
Mesh.MeshSizeMax = 0.25;
Mesh 3;
Plugin(Crack).Dimension = 2;
Plugin(Crack).PhysicalGroup = 100;
Plugin(Crack).OpenBoundaryPhysicalGroup = 101;
Plugin(Crack).Run;
Save "out.msh";
""")
    parse("crack_bad_group", crack2d + "Plugin(Crack).Dimension = 1;\nPlugin(Crack).PhysicalGroup = 999;\nPlugin(Crack).Run;\nPlugin(Crack).Dimension = 3;\nPlugin(Crack).Run;\n")
    seeds = "6 0 1 1 1\n0.2 0.2 0.2 1\n0.8 0.3 0.2 1\n0.5 0.8 0.3 1\n0.3 0.5 0.8 1\n0.7 0.7 0.7 1\n0.5 0.2 0.6 1\n"
    parse("voro_metal_microstructure", 'Plugin(VoroMetal).SeedsFile = "seeds.txt";\nPlugin(VoroMetal).ComputeMicrostructure = 1;\nPlugin(VoroMetal).Run;\n'
          'Save "voro.geo_unrolled";\n', files={"seeds.txt": seeds})
    parse("voro_metal_radical", 'Plugin(VoroMetal).SeedsFile = "seeds.txt";\nPlugin(VoroMetal).Run;\nMesh 3;\nSave "out.msh";\n',
          files={"seeds.txt": seeds.replace("6 0 1 1 1", "6 1 1 1 1").replace(" 1\n", " 0.15\n").replace("6 1 0.15 1 1", "6 1 1 1 1")})
    parse("voro_metal_bestseeds", 'Plugin(VoroMetal).SeedsFile = "seeds.txt";\nPlugin(VoroMetal).ComputeBestSeeds = 1;\nPlugin(VoroMetal).ComputeMicrostructure = 0;\nPlugin(VoroMetal).Run;\n',
          files={"seeds.txt": "3 0 1 1 1\n0.25 0.3 0.4 1\n0.75 0.6 0.5 1\n0.4 0.8 0.7 1\n"})
    parse("voro_metal_missing_file", 'Plugin(VoroMetal).SeedsFile = "nofile.txt";\nPlugin(VoroMetal).Run;\n')
    # levelset cut / split of meshes (DiscreteIntegration)
    m2 = 'SetFactory("OpenCASCADE");\nRectangle(1) = {-1,-1,0, 2,2};\nMesh.MeshSizeMax = 0.25;\nMesh 2;\n'
    m3 = 'SetFactory("OpenCASCADE");\nBox(1) = {-1,-1,-1, 2,2,2};\nMesh.MeshSizeMax = 0.5;\nMesh 3;\n'
    ls = {
        "plane": "Levelset Plane(1) = {1, 0.5, 0, -0.1};",
        "plane_pn": "Levelset Plane(1) = {{0,0,0}, {1,1,0}, 0};",
        "plane_3pts": "Levelset Plane(1) = {{0,0,0}, {1,0,0}, {0,1,1}, 0};",
        "sphere": "Levelset Sphere(1) = {{0,0,0}, 0.6};",
        "cyl1": "Levelset Cylinder(1) = {{0,0,-2}, {0,0,1}, 0.5};",
        "cyl2": "Levelset Cylinder(1) = {{0,0,-0.5}, {0,0,1}, 0.6, 1};",
        "cyl3": "Levelset Cylinder(1) = {{0,0,-0.5}, {0,0,1}, 0.3, 0.6, 1};",
        "cone": "Levelset Cone(1) = {{0,0,-1}, {0,0,1}, 0.4};",
        "ellipsoid": "Levelset Ellipsoid(1) = {{0,0,0}, {1,0,0}, 0.7, 0.4, 0.5};",
        "quadric": "Levelset Quadric(1) = {{0,0,0}, {1,0,0}, 1, 1, 0, 0, -0.3};",
        "matheval": 'Levelset MathEval(1) = "x^2 + 2*y^2 - 0.4";',
        "points": "Levelset Point(1) = {{0,0,0}, {0.5,0.5,0}};",
        "union": "Levelset Sphere(1) = {{-0.3,0,0}, 0.4};\nLevelset Sphere(2) = {{0.3,0,0}, 0.4};\nLevelset Union(3) = {1, 2};",
        "intersection": "Levelset Sphere(1) = {{-0.2,0,0}, 0.5};\nLevelset Sphere(2) = {{0.2,0,0}, 0.5};\nLevelset Intersection(3) = {1, 2};",
        "cut": "Levelset Sphere(1) = {{0,0,0}, 0.7};\nLevelset Plane(2) = {0, 1, 0, 0};\nLevelset Cut(3) = {1, 2};",
        "crack": "Levelset Plane(1) = {0, 1, 0, 0};\nLevelset Plane(2) = {1, 0, 0, -0.2};\nLevelset Crack(3) = {1, 2};",
    }
    for nm, d in ls.items():
        last = 3 if nm in ("union", "intersection", "cut", "crack") else 1
        parse(f"ls_cutmesh_2d_{nm}", m2 + d + f"\nLevelset CutMesh {{{last}}};\nSave \"out.msh\";\n")
    for nm in ["sphere", "plane", "union", "cyl1", "matheval"]:
        last = 3 if nm == "union" else 1
        parse(f"ls_cutmesh_3d_{nm}", m3 + ls[nm] + f"\nLevelset CutMesh {{{last}}};\nSave \"out.msh\";\n")
    parse("ls_cutmeshtri_2d", m2 + ls["sphere"] + "\nLevelset CutMeshTri {1};\nSave \"out.msh\";\n")
    parse("ls_cutmeshtri_3d", m3 + ls["sphere"] + "\nLevelset CutMeshTri {1};\nSave \"out.msh\";\n")
    parse("ls_splitmesh_2d", m2 + ls["matheval"] + "\nLevelset SplitMesh {1};\nSave \"out.msh\";\n")
    parse("ls_splitmesh_3d", m3 + ls["plane"] + "\nLevelset SplitMesh {1};\nSave \"out.msh\";\n")
    parse("ls_cutmesh_order2", m2 + "SetOrder 2;\n" + ls["sphere"] + "\nLevelset CutMesh {1};\nSave \"out.msh\";\n")
    parse("ls_cutmesh_quads", 'SetFactory("OpenCASCADE");\nRectangle(1) = {-1,-1,0, 2,2};\nMesh.MeshSizeMax = 0.25;\nMesh.RecombineAll = 1;\nMesh 2;\n'
          + ls["sphere"] + "\nLevelset CutMesh {1};\nSave \"out.msh\";\n")
    parse("ls_cutmesh_hexes", 'SetFactory("OpenCASCADE");\nBox(1) = {-1,-1,-1, 2,2,2};\nTransfinite Curve{:} = 5; Transfinite Surface{:}; Recombine Surface{:};\n'
          'Transfinite Volume{1}; Recombine Volume{1};\nMesh 3;\n' + ls["sphere"] + "\nLevelset CutMesh {1};\nSave \"out.msh\";\n")
    parse("ls_postview_cut", m2 + """Plugin(NewView).Run;
Plugin(MathEval).View = 0;
Plugin(MathEval).Expression0 = "x^2 + y^2 - 0.3";
Plugin(MathEval).Run;
Levelset PostView(1) = {1};
Levelset CutMesh {1};
Save "out.msh";
""")
    for dim, split, tri in [(2, 0, 0), (2, 1, 0), (2, 0, 1), (3, 0, 0), (3, 1, 1)]:
        py(f"plugin_cutmesh_{dim}d_s{split}_t{tri}", f"""
if {dim} == 2:
    gmsh.model.occ.addRectangle(-1, -1, 0, 2, 2)
else:
    gmsh.model.occ.addBox(-1, -1, -1, 2, 2, 2)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.4)
gmsh.model.mesh.generate({dim})
gmsh.plugin.run('NewView')
gmsh.plugin.setNumber('MathEval', 'View', 0)
gmsh.plugin.setString('MathEval', 'Expression0', 'x + 0.3*y - 0.1')
gmsh.plugin.run('MathEval')
gmsh.plugin.setNumber('CutMesh', 'View', 1)
gmsh.plugin.setNumber('CutMesh', 'Split', {split})
gmsh.plugin.setNumber('CutMesh', 'SaveTri', {tri})
gmsh.plugin.run('CutMesh')
print('models', gmsh.model.list())
gmsh.write('out.msh')
""")
    parse("ls_errors", m2 + "Levelset Plane(1) = {1, 2};\nLevelset Union(2) = {7, 8};\nLevelset CutMesh {42};\nLevelset NoSuchThing(3) = {1};\nLevelset Sphere(4) = {{0,0,0}, 1, 2};\n")


# ---------------------------------------------------------------- renumbering, reverse, reorient
def renumber():
    geo("ren_renumber_off", CYLHOLE + "Mesh.Renumber = 0;\n", dim=3)
    parse("ren_commands", CYLHOLE + """Mesh 3;
RenumberMeshNodes;
RenumberMeshElements;
Save "ren.msh";
ReverseMesh Surface{1};
ReverseMesh Curve{1, 2};
Save "rev.msh";
ReorientMesh Volume{1};
Save "reo.msh";
""")
    geo("ren_first_tags", CYLHOLE + "Mesh.FirstNodeTag = 1000;\nMesh.FirstElementTag = 500;\n", dim=3)
    py("ren_api_rcm_hilbert", """
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
gmsh.option.setNumber('Mesh.MeshSizeMax', 0.3)
gmsh.model.mesh.generate(3)
for m in ['RCMK', 'Hilbert', 'Metis']:
    old, new = gmsh.model.mesh.computeRenumbering(m)
    print(m, len(old), list(new[:10]))
    gmsh.model.mesh.renumberNodes(old, new)
    gmsh.write('ren_' + m + '.msh')
oldE, newE = gmsh.model.mesh.computeRenumbering('RCMK', elementTags=[])
gmsh.model.mesh.renumberElements()
gmsh.model.mesh.reverse([(3, 1)])
gmsh.model.mesh.reverseElements(list(gmsh.model.mesh.getElementsByType(4)[0][:5]))
gmsh.write('out.msh')
""")


def main():
    for fn in [bl2d, blext, quadtri, transfinite, recomb, highorder, optim, sizes, fields, periodic, embedded, compounds,
               stl, visible_refine, quadqs, algo3d, partition, plugins, renumber]:
        fn()
    for gid, vs in PENDING.items():
        GROUP.append([gid, vs])
        grouped(gid).__exit__()
    if OUT.exists():
        for d in OUT.iterdir():
            if d.is_dir():
                shutil.rmtree(d)
    OUT.mkdir(parents=True, exist_ok=True)
    for cid, (files, cmd, kind) in CASES.items():
        d = OUT / cid
        d.mkdir()
        for n, t in files.items():
            (d / n).write_text(t)
        (d / "cmd").write_text(cmd + "\n")
        (d / "kind").write_text(kind + "\n")
    print(len(CASES), "cases")


main()
