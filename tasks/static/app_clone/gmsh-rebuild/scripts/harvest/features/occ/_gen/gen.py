#!/usr/bin/env python3
"""Generate features/occ cases (OCC kernel, GModel/GEntity, homology)."""
import shutil, sys
from pathlib import Path

OUT = Path(sys.argv[1])
HERE = Path(__file__).resolve().parent
N = 0

HDR = 'SetFactory("OpenCASCADE");\nGeneral.Terminal = 1;\n'
FTR = r'''
p_[] = Point{:}; c_[] = Curve{:}; s_[] = Surface{:}; v_[] = Volume{:};
Printf("counts %g %g %g %g", #p_[], #c_[], #s_[], #v_[]);
For i_ In {0:#v_[]-1}
  Printf("V%g mass=%.6g", v_[i_], Mass Volume{v_[i_]});
EndFor
For i_ In {0:#s_[]-1}
  Printf("S%g area=%.6g", s_[i_], Mass Surface{s_[i_]});
EndFor
For i_ In {0:#c_[]-1}
  Printf("C%g len=%.6g", c_[i_], Mass Curve{c_[i_]});
EndFor
'''


def case(cid, cmd, files=None, kind="cli", copy_h=False):
    global N
    d = OUT / cid
    assert not d.exists(), d
    d.mkdir(parents=True)
    for name, content in (files or {}).items():
        (d / name).write_text(content)
    if copy_h:
        shutil.copy(HERE / "_h.py", d / "_h.py")
    (d / "cmd").write_text(cmd + "\n")
    (d / "kind").write_text(kind + "\n")
    N += 1


def geo(cid, body, dim=2, extra="", footer=True, out="out.msh", more=""):
    """An OCC .geo case: mesh it, and write the geometry as BREP and unrolled GEO."""
    text = HDR + body.strip() + "\n" + (FTR if footer else "")
    cmd = f"$GMSH case.geo -{dim} -nopopup {extra} -o {out}".replace("  ", " ")
    if more:
        cmd += " ; " + more
    case(cid, cmd, {"case.geo": text})


def py(cid, body, extra_files=None):
    files = {"case.py": "import gmsh, math\nfrom _h import call, start\nstart()\n"
             "m, o = gmsh.model, gmsh.model.occ\n" + body.strip() + "\ngmsh.finalize()\n"}
    files.update(extra_files or {})
    case(cid, "python3 case.py", files, kind="py", copy_h=True)


MS = "Mesh.MeshSizeMax = 0.25;\n"

# ---------------------------------------------------------------- curves (.geo)
geo("curve_circle_variants", MS + """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {0,1,0};
Circle(1) = {2,1,3};                 // 3-point arc
Circle(2) = {0,0,1, 0.5};            // full circle
Circle(3) = {0,0,2, 0.5, 0, Pi/3};   // arc with angles
Circle(4) = {0,0,3, 0.5, Pi/2};      // arc with one angle
Circle(5) = {0,0,4, 0.5, 0, Pi} Plane{1,1,0};
""", dim=1)
geo("curve_circle_bad", """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {2,0,0};
Circle(1) = {1,2,3};
Circle(2) = {1,2};
Circle(3) = {0,0,0,-1};
""", dim=1)
geo("curve_ellipse_variants", MS + """
Point(1) = {0,0,0}; Point(2) = {2,0,0}; Point(3) = {0,1,0}; Point(4) = {-2,0,0};
Ellipse(1) = {2,1,3};          // 3 points: start=major
Ellipse(2) = {2,1,2,3};        // start, center, major, end
Ellipse(3) = {0,0,1, 2, 1};     // full ellipse
Ellipse(4) = {0,0,2, 2, 1, Pi/2};
Ellipse(5) = {0,0,3, 2, 1, -Pi/4, Pi/4};
Ellipse(6) = {0,0,4, 2, 1, 0, Pi} Plane{0,1,1};
""", dim=1)
geo("curve_ellipse_bad", """
Ellipse(1) = {0,0,0, 1, 2};
Ellipse(2) = {0,0,0, 1};
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {0,3,0}; Point(4) = {-1,0,0};
Ellipse(3) = {2,1,3,4};
Point(5) = {4,0,0}; Point(6) = {6,0,0}; Point(7) = {2,0,0};
Ellipse(4) = {6,5,6,7};
""", dim=1)
geo("curve_splines", MS + """
For i In {1:8}
  Point(i) = {Cos(2*Pi*i/8), Sin(2*Pi*i/8), 0.1*i};
EndFor
Spline(1) = {1:8};
BSpline(2) = {1:8};
Bezier(3) = {1:5};
Spline(4) = {1:8,1};     // periodic spline
BSpline(5) = {1:8,1};    // periodic bspline
Line(6) = {1,5};
""", dim=1)
geo("curve_nurbs", MS + """
Point(1) = {0,0,0}; Point(2) = {1,1,0}; Point(3) = {2,0,0}; Point(4) = {3,1,0}; Point(5) = {4,0,0};
Nurbs(1) = {1,2,3,4,5} Knots {0,0,0,0.5,1,1,1} Order 2;
Nurbs(2) = {1,2,3,4,5} Knots {0,0,0,0,0.5,1,1,1,1} Order 3;
Nurbs(3) = {1,2,3,4,5} Knots {0,0,1,1} Order 2;
""", dim=1)
geo("curve_wire_checks", MS + """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,1,0}; Point(4) = {3,3,0};
Line(1) = {1,2}; Line(2) = {2,3}; Line(3) = {3,1}; Line(4) = {4,4};
Wire(1) = {1,2,3};
Wire(2) = {1,2};
Curve Loop(3) = {1,2,3};
Curve Loop(4) = {1,-2,3};
Plane Surface(1) = {3};
Wire(5) = {1,2,77};
""", dim=2)
geo("curve_line_degenerate", """
Point(1) = {0,0,0}; Point(2) = {0,0,0};
Line(1) = {1,2};
Line(2) = {1,99};
""", dim=1)

# ---------------------------------------------------------------- surfaces (.geo)
geo("surf_rect_disk", MS + """
Rectangle(1) = {0,0,0, 2,1};
Rectangle(2) = {0,2,0, 2,1, 0.3};
Disk(4) = {4,0,0, 0.5};
Disk(5) = {4,2,0, 0.8, 0.4};
""")
geo("surf_rect_disk_edge", """
Rectangle(3) = {0,4,0, 2,1, 0.5};  // radius = half height
Rectangle(6) = {0,6,0, 1,1, 2};    // radius too large
Disk(7) = {4,4,0, 0.3, 0.6};       // rx < ry
Rectangle(8) = {0,8,0, -1,1};
""", dim=0, out="out.brep")
geo("surf_filling_points", MS + """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,1,0}; Point(4) = {0,1,0};
Line(1) = {1,2}; Line(2) = {2,3}; Line(3) = {3,4}; Line(4) = {4,1};
Curve Loop(1) = {1,2,3,4};
Point(10) = {0.5,0.5,0.3};
Surface(1) = {1} Using Point{10};
Circle(5) = {3,0,0,1};
Curve Loop(102) = {5};
Surface(2) = {102};
""")
geo("surf_filling_bad", """
Point(1) = {0,0,0}; Point(2) = {1,0,0};
Line(1) = {1,2};
Curve Loop(1) = {1};
Surface(1) = {1, 2};
Surface(2) = {33};
""")
geo("surf_bspline_bezier", MS + """
Point(1) = {0,0,0}; Point(2) = {0.5,-0.2,0.1}; Point(3) = {1,0,0};
Point(4) = {1.2,0.5,0.2}; Point(5) = {1,1,0}; Point(6) = {0.5,1.2,0.1};
Point(7) = {0,1,0}; Point(8) = {-0.2,0.5,0.3};
BSpline(1) = {1,2,3}; BSpline(2) = {3,4,5}; BSpline(3) = {5,6,7}; BSpline(4) = {7,8,1};
Curve Loop(1) = {1,2,3,4};
BSpline Surface(1) = {1};
Point(11) = {3,0,0}; Point(12) = {3.5,-0.2,0.2}; Point(13) = {4,0,0}; Point(14) = {3.5,1,0.4};
Bezier(11) = {11,12,13}; Bezier(12) = {13,14,11};
Curve Loop(102) = {11,12};
Bezier Surface(2) = {102};
Point(21) = {6,0,0}; Point(22) = {7,0,0.3}; Point(23) = {8,0,0}; Point(24) = {7,1,0.5}; Point(25) = {7,2,0};
Bezier(21) = {21,22,23}; Bezier(22) = {23,24,25}; Point(26) = {6.3,1.2,0.2};
Bezier(23) = {25,26,21};
ll = newll; Curve Loop(ll) = {21,22,23};
Bezier Surface(3) = {ll};
""")
geo("surf_bspline_bad", """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,1,0};
Line(1) = {1,2}; Line(2) = {2,3}; Line(3) = {3,1};
Curve Loop(1) = {1,2,3};
BSpline Surface(1) = {1};
BSpline Surface(2) = {1,1};
Bezier Surface(3) = {1};
""")
geo("surf_plane_holes", MS + """
Rectangle(1) = {0,0,0,4,4};
Circle(10) = {1,1,0,0.4}; Circle(11) = {3,3,0,0.4}; Circle(12) = {3,1,0,0.3};
Curve Loop(2) = {10}; Curve Loop(3) = {11}; Curve Loop(4) = {12};
c[] = Boundary{Surface{1};};
Curve Loop(5) = c[];
Plane Surface(2) = {5,2,3,4};
Recursive Delete{ Surface{1}; }
""")
geo("surf_plane_nonplanar", """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,1,1}; Point(4) = {0,1,0};
Line(1) = {1,2}; Line(2) = {2,3}; Line(3) = {3,4}; Line(4) = {4,1};
Curve Loop(1) = {1,2,3,4};
Plane Surface(1) = {1};
""")
geo("surf_loop_sewing", MS + """
Box(1) = {0,0,0,1,1,1};
s[] = Boundary{Volume{1};};
Delete{ Volume{1}; }
Surface Loop(110) = s[] Using Sewing;
Volume(2) = {110};
Box(3) = {2,0,0,1,1,1};
t[] = Boundary{Volume{3};};
Delete{ Volume{3}; }
sl = newsl; Surface Loop(sl) = t[];
Volume(4) = {sl};
""", dim=3)
geo("surf_loop_open", """
Box(1) = {0,0,0,1,1,1};
s[] = Boundary{Volume{1};};
Delete{ Volume{1}; }
Surface Loop(10) = {s[0], s[1], s[2]};
Volume(2) = {10};
""", dim=3)
geo("volume_with_hole", MS + """
Box(1) = {0,0,0,2,2,2};
Sphere(2) = {1,1,1,0.5};
a[] = Boundary{Volume{1};}; b[] = Boundary{Volume{2};};
Delete{ Volume{1,2}; }
Surface Loop(101) = a[]; Surface Loop(102) = b[];
Volume(3) = {101,102};
""", dim=3)

# ---------------------------------------------------------------- primitives (.geo)
geo("prim_sphere_angles", MS + """
Sphere(1) = {0,0,0,1};
Sphere(2) = {3,0,0,1, -Pi/4, Pi/4};
Sphere(3) = {6,0,0,1, -Pi/2, Pi/2, Pi};
Sphere(4) = {9,0,0,1, 0, Pi/2, Pi/2};
""", dim=3)
geo("prim_cylinder_cone_angles", MS + """
Cylinder(1) = {0,0,0, 0,0,2, 0.5};
Cylinder(2) = {2,0,0, 1,1,1, 0.5, Pi/2};
Cone(3) = {4,0,0, 0,0,1, 0.5, 0};
Cone(4) = {6,0,0, 0,0,1, 0.5, 0.2, 3*Pi/2};
Cone(5) = {8,0,0, 0,1,0, 0, 0.5};
""", dim=2)
geo("prim_torus_wedge", MS + """
Torus(1) = {0,0,0, 1, 0.3};
Torus(2) = {3,0,0, 1, 0.3, Pi};
Wedge(3) = {6,0,0, 1,1,1};
Wedge(4) = {8,0,0, 1,1,1, 0.5};
""", dim=3)
geo("prim_bad_args", """
Box(1) = {0,0,0,1,1};
Sphere(2) = {0,0,0};
Cylinder(3) = {0,0,0,0,0,0,1};
Cone(4) = {0,0,0,0,0,1,0,0};
Torus(5) = {0,0,0,1};
Wedge(6) = {0,0,0,1,1};
Rectangle(7) = {0,0,0,1};
Disk(8) = {0,0,0};
Box(9) = {0,0,0,0,1,1};
Sphere(10) = {0,0,0,-1};
""", dim=3)
geo("prim_tag_reuse", """
Box(1) = {0,0,0,1,1,1};
Box(1) = {2,0,0,1,1,1};
Sphere(2) = {5,0,0,1};
SetMaxTag Volume(10);
Box(newv) = {7,0,0,1,1,1};
Printf("newv=%g", newv);
""", dim=0, out="out.brep")
geo("prim_thicksolid_geo", MS + """
Box(1) = {0,0,0,1,1,1};
ThickSolid(2) = {1, 0.1, 6};
Box(3) = {2,0,0,1,1,1};
ThickSolid(4) = {3, -0.1};
Sphere(6) = {5,0,0,0.5};
ThickSolid(7) = {6, 0.05, 1};
""", dim=3)

# ---------------------------------------------------------------- thrusections (.geo)
geo("thru_volume_ruled", MS + """
Circle(1) = {0,0,0,1}; Curve Loop(1) = {1};
Circle(2) = {0,0,1,0.5}; Curve Loop(2) = {2};
Circle(3) = {0,0,2,1}; Curve Loop(3) = {3};
ThruSections(1) = {1,2,3};
Circle(14) = {3,0,0,1}; Curve Loop(14) = {14};
Circle(15) = {3,0,1,0.5}; Curve Loop(15) = {15};
Circle(16) = {3,0,2,1}; Curve Loop(16) = {16};
Ruled ThruSections(2) = {14,15,16};
""", dim=3)
geo("thru_shell_wires", MS + """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,1,0}; Point(4) = {0,1,0};
Line(1) = {1,2}; Line(2) = {2,3}; Line(3) = {3,4}; Line(4) = {4,1};
Wire(1) = {1,2,3,4};
Circle(5) = {0.5,0.5,1,0.4};
Wire(2) = {5};
s[] = ThruSections{1,2};
Printf("shell surfaces %g", #s[]);
Point(10) = {3,0,0}; Point(11) = {4,0,0}; Line(10) = {10,11}; Wire(10) = {10};
Point(12) = {3,0,1}; Point(13) = {4,0.5,1}; Line(11) = {12,13}; Wire(11) = {11};
t[] = Ruled ThruSections{10,11};
""")
geo("thru_degree_option", MS + """
Geometry.OCCThruSectionsDegree = 2;
For i In {0:4}
  Circle(i+1) = {0,0,i, 1 + 0.3*Sin(i)}; Curve Loop(i+1) = {i+1};
EndFor
ThruSections(1) = {1:5};
""", dim=3)
geo("thru_bad", """
Circle(1) = {0,0,0,1}; Curve Loop(1) = {1};
ThruSections(1) = {1};
ThruSections(2) = {1, 55};
""", dim=3)

# ---------------------------------------------------------------- extrusions (.geo)
geo("extrude_layers_recombine", MS + """
Rectangle(1) = {0,0,0,1,1};
Disk(2) = {3,0.5,0,0.5};
Extrude{0,0,1}{ Surface{1}; Layers{4}; Recombine; }
Extrude{0,0,1}{ Surface{2}; Layers{{2,3},{0.3,1}}; }
""", dim=3)
geo("extrude_rotate_layers", MS + """
Rectangle(1) = {1,0,0,0.5,0.5};
Extrude{{0,1,0},{0,0,0},Pi/2}{ Surface{1}; Layers{6}; Recombine; }
Rectangle(10) = {1,0,3,0.5,0.5};
Extrude{{0,1,0},{0,0,3},2*Pi}{ Surface{10}; }
""", dim=3)
geo("extrude_points_curves", MS + """
Point(1) = {0,0,0};
a[] = Extrude{1,0,0}{ Point{1}; Layers{5}; };
b[] = Extrude{0,1,0}{ Curve{a[1]}; Layers{3}; Recombine; };
Printf("a=%g %g b=%g %g", a[0], a[1], b[0], b[1]);
Point(50) = {0.5,0,0};
c[] = Extrude{{0,0,1},{0,0,0},Pi/2}{ Point{50}; };
Circle(20) = {3,0,0,0.5};
d[] = Extrude{0,0,1}{ Curve{20}; };
""")
geo("extrude_wire_pipe", MS + """
Disk(1) = {0,0,0,0.2};
Point(10) = {0,0,0}; Point(11) = {0,0,1}; Point(12) = {1,0,2}; Point(13) = {2,0,2};
BSpline(10) = {10,11,12,13};
Wire(101) = {10};
Extrude{ Surface{1}; } Using Wire {101}
Circle(20) = {3,0,0,0.2};
w = newll; Wire(w) = {10};
Extrude{ Curve{20}; } Using Wire {w}
""", dim=1)
geo("extrude_twist_occ", """
Rectangle(1) = {0,0,0,1,1};
Extrude{{0,0,1},{0,0,1},{0.5,0.5,0},Pi/4}{ Surface{1}; }
Extrude{ Surface{1}; }
""", dim=3)
geo("extrude_scalelastlayer", MS + """
Rectangle(1) = {0,0,0,1,1};
Extrude{0,0,1}{ Surface{1}; Layers{{2,2},{0.5,1}}; Recombine; ScaleLastLayer; }
Physical Volume("ext") = {1};
""", dim=3)
geo("extrude_qualified", MS + """
Rectangle(1) = {0,0,0,1,1};
out[] = Extrude{0,0,1}{ Surface{1}; Layers{3}; };
Printf("top=%g vol=%g n=%g", out[0], out[1], #out[]);
For i In {0:#out[]-1}
  Printf("out[%g]=%g", i, out[i]);
EndFor
Physical Surface("top") = out[0];
Physical Volume("v") = out[1];
""", dim=3)

# ---------------------------------------------------------------- booleans (.geo)
for op in ["BooleanUnion", "BooleanIntersection", "BooleanDifference", "BooleanFragments"]:
    for opt, (od, td) in {"keep": ("", ""), "delobj": ("Delete;", ""), "deltool": ("", "Delete;"),
                          "delboth": ("Delete;", "Delete;"), "recdel": ("Recursive Delete;", "Recursive Delete;"),
                          "delexpr": ("Delete 0;", "Delete 1;")}.items():
        if op != "BooleanFragments" and opt in ("recdel",):
            continue
        geo(f"bool_{op[7:].lower()}_{opt}", MS + f"""
Box(1) = {{0,0,0,1,1,1}};
Cylinder(2) = {{0.8,0.5,0.5, 0,0,1, 0.4}};
r[] = {op}{{ Volume{{1}}; {od} }}{{ Volume{{2}}; {td} }};
Printf("result n=%g", #r[]);
For i In {{0:#r[]-1}}
  Printf("r[%g]=%g", i, r[i]);
EndFor
""", **({"dim": 3} if od and td and "0" not in od else {"dim": 0, "out": "out.brep"}))
geo("bool_section", MS + """
Box(1) = {0,0,0,1,1,1};
Rectangle(100) = {-0.5,-0.5,0.5,2,2};
r[] = BooleanSection{ Volume{1}; Delete; }{ Surface{100}; Delete; };
Printf("section n=%g", #r[]);
""", dim=1)
geo("bool_explicit_tag", MS + """
Box(1) = {0,0,0,1,1,1};
Cylinder(2) = {0.5,0.5,-1, 0,0,3, 0.2};
BooleanDifference(10) = { Volume{1}; Delete; }{ Volume{2}; Delete; };
Box(3) = {2,0,0,1,1,1}; Box(4) = {2.5,0,0,1,1,1};
BooleanUnion(20) = { Volume{3}; Delete; }{ Volume{4}; Delete; };
Box(5) = {5,0,0,1,1,1}; Sphere(6) = {5,0,0,0.5};
BooleanIntersection(30) = { Volume{5}; Delete; }{ Volume{6}; Delete; };
""", dim=3)
geo("bool_explicit_tag_multi", """
Box(1) = {0,0,0,1,1,1}; Box(2) = {3,0,0,1,1,1}; Box(3) = {0.5,0,0,3,0.5,0.5};
BooleanDifference(10) = { Volume{1,2}; Delete; }{ Volume{3}; Delete; };
""", dim=3)
geo("bool_frag_mixed_dims", MS + """
Box(1) = {0,0,0,1,1,1};
Rectangle(200) = {0.2,0.2,0.5,0.6,0.6};
Point(100) = {0.5,0.5,0.25};
Point(101) = {0.1,0.1,0.1}; Point(102) = {0.9,0.9,0.9};
Line(100) = {101,102};
r[] = BooleanFragments{ Volume{1}; Delete; }{ Surface{200}; Curve{100}; Point{100}; Delete; };
Printf("frag n=%g", #r[]);
""", dim=3)
geo("bool_frag_surface_curve", MS + """
Rectangle(1) = {0,0,0,1,1};
Point(10) = {-0.5,0.5,0}; Point(11) = {1.5,0.5,0}; Line(10) = {10,11};
Point(12) = {0.3,0.2,0}; Point(13) = {0.3,0.8,0}; Line(11) = {12,13};
Point(14) = {0.7,0.7,0};
BooleanFragments{ Surface{1}; Delete; }{ Curve{10,11}; Point{14}; Delete; }
""")
geo("bool_frag_curves", """
Point(1) = {0,0,0}; Point(2) = {1,1,0}; Point(3) = {0,1,0}; Point(4) = {1,0,0};
Line(1) = {1,2}; Line(2) = {3,4};
Circle(3) = {0.5,0.5,0,0.3};
r[] = BooleanFragments{ Curve{1}; Delete; }{ Curve{2,3}; Delete; };
Printf("n=%g", #r[]);
""", dim=1)
geo("bool_union_curves_surfs", MS + """
Rectangle(1) = {0,0,0,1,1}; Rectangle(2) = {0.5,0.5,0,1,1}; Disk(3) = {0,0,0,0.3};
BooleanUnion{ Surface{1}; Delete; }{ Surface{2,3}; Delete; }
Rectangle(10) = {3,0,0,1,1}; Disk(11) = {3.5,0.5,0,0.3};
BooleanDifference{ Surface{10}; Delete; }{ Surface{11}; Delete; }
Rectangle(20) = {6,0,0,1,1}; Disk(21) = {6,0,0,0.5};
BooleanIntersection{ Surface{20}; Delete; }{ Surface{21}; Delete; }
""")
geo("bool_all_wildcard", MS + """
Box(1) = {0,0,0,1,1,1}; Box(2) = {0.5,0.5,0.5,1,1,1}; Box(3) = {1,1,1,1,1,1};
BooleanFragments{ Volume{:}; Delete; }{}
""", dim=3)
geo("bool_physical_groups", MS + """
Box(1) = {0,0,0,1,1,1}; Sphere(2) = {1,0,0,0.5}; Cylinder(3) = {0,0,0, 0,0,1, 0.2};
Physical Volume("objs", 7) = {1};
Physical Volume("tools", 8) = {2,3};
BooleanDifference{ Physical Volume{7}; Delete; }{ Physical Volume{8}; Delete; }
""", dim=3)
geo("bool_empty_result", """
Box(1) = {0,0,0,1,1,1}; Box(2) = {5,5,5,1,1,1};
r[] = BooleanIntersection{ Volume{1}; Delete; }{ Volume{2}; Delete; };
Printf("n=%g", #r[]);
r2[] = BooleanDifference{ Volume{77}; }{ Volume{78}; };
""", dim=3)
geo("bool_builtin_error", """
SetFactory("Built-in");
Point(1) = {0,0,0};
BooleanUnion{ Point{1}; }{ Point{1}; }
""", dim=0, footer=False, out="out.brep")
for name, val in [("OCCBooleanPreserveNumbering", 0), ("OCCBooleanGlue", 1), ("OCCBooleanSimplify", 1),
                  ("OCCBooleanNonDestructive", 1), ("OCCBooleanCheckInverted", 1), ("OCCParallel", 1),
                  ("OCCFastUnbind", 1), ("OCCAutoEmbed", 0), ("OCCAutoFix", 0)]:
    geo(f"bool_opt_{name}_{val}", MS + f"""
Geometry.{name} = {val};
Box(1) = {{0,0,0,1,1,1}}; Box(2) = {{1,0,0,1,1,1}}; Box(3) = {{0,1,0,2,1,1}};
Point(50) = {{0.5,0.5,0.5}};
Rectangle(60) = {{0.2,0.2,0.3,0.5,0.5}};
r[] = BooleanFragments{{ Volume{{1,2,3}}; Delete; }}{{ Point{{50}}; Surface{{60}}; Delete; }};
Printf("n=%g", #r[]);
Box(10) = {{4,0,0,1,1,1}}; Box(11) = {{4.5,0,0,1,1,1}};
BooleanUnion{{ Volume{{10}}; Delete; }}{{ Volume{{11}}; Delete; }}
""", dim=3)
geo("coherence_occ", MS + """
Box(1) = {0,0,0,1,1,1}; Box(2) = {1,0,0,1,1,1}; Box(3) = {0.5,0.5,0.5,1,1,1};
Coherence;
""", dim=3)
geo("coherence_point_merge", """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,0,0}; Point(4) = {1,1,0};
Line(1) = {1,2}; Line(2) = {3,4};
Coherence Point{2,3};
""", dim=1)
geo("remove_all_duplicates", """
Rectangle(1) = {0,0,0,1,1}; Rectangle(2) = {1,0,0,1,1};
Rectangle(3) = {0,0,0,1,1};
Coherence;
""")

# ---------------------------------------------------------------- fillet / chamfer (.geo)
geo("fillet_single_radius", MS + """
Box(1) = {0,0,0,1,1,1};
f[] = Fillet{1}{1,2,3,4}{0.1};
Printf("fillet n=%g", #f[]);
""", dim=3)
geo("fillet_per_curve_radii", MS + """
Box(1) = {0,0,0,1,1,1};
Fillet{1}{1,5,9}{0.05,0.1,0.15}
""", dim=3)
geo("fillet_variable_radius", MS + """
Box(1) = {0,0,0,1,1,1};
Fillet{1}{1,2}{0.05,0.2,0.1,0.15}
""", dim=3)
geo("fillet_bad", """
Box(1) = {0,0,0,1,1,1};
Fillet{1}{1,2}{0.1,0.2,0.3}
Fillet{1}{1}{2.0}
Fillet{1}{99}{0.1}
Fillet{55}{1}{0.1}
""", dim=3)
geo("chamfer_variants", MS + """
Box(1) = {0,0,0,1,1,1};
Chamfer{1}{1}{1}{0.1}
Box(2) = {2,0,0,1,1,1};
c[] = Boundary{Volume{2};};
e[] = Boundary{Surface{c[0]};};
Chamfer{2}{e[0],e[1]}{c[0],c[0]}{0.1,0.2,0.05,0.1}
Box(3) = {4,0,0,1,1,1};
c3[] = Boundary{Volume{3};};
e3[] = Boundary{Surface{c3[1]};};
Chamfer{3}{e3[0],e3[1]}{c3[1],c3[1]}{0.1,0.2}
""", dim=3)
geo("chamfer_bad", """
Box(1) = {0,0,0,1,1,1};
Chamfer{1}{1}{5}{0.1}
Chamfer{1}{1,2}{1}{0.1,0.2,0.3}
""", dim=3)
geo("fillet_cylinder_edge", MS + """
Cylinder(1) = {0,0,0, 0,0,1, 0.5};
c[] = Boundary{Volume{1};};
e[] = Boundary{Surface{c[1]};};
Fillet{1}{e[]}{0.1}
""", dim=3)

# ---------------------------------------------------------------- transforms (.geo)
geo("transform_dilate", MS + """
Box(1) = {0,0,0,1,1,1};
Dilate{{0,0,0},2}{ Volume{1}; }
Sphere(2) = {4,0,0,0.5};
Dilate{{4,0,0},{1,2,3}}{ Volume{2}; }
Rectangle(100) = {7,0,0,1,1};
d[] = Dilate{{7,0,0},{2,0.5,1}}{ Duplicata{ Surface{100}; } };
""", dim=3)
geo("transform_affine", MS + """
Box(1) = {0,0,0,1,1,1};
Affine{1,0.5,0,0, 0,1,0,0, 0,0,1,0}{ Volume{1}; }
Box(2) = {3,0,0,1,1,1};
Affine{1,0,0,2, 0,1,0,1, 0,0,1,0, 0,0,0,1}{ Duplicata{ Volume{2}; } }
Affine{1,0,0}{ Volume{2}; }
""", dim=2)
geo("transform_symmetry_rotate", MS + """
Wedge(1) = {0.5,0,0,1,1,1};
Symmetry{1,0,0,0}{ Duplicata{ Volume{1}; } }
Rotate{{0,0,1},{0,0,0},Pi/4}{ Volume{1}; }
Translate{0,0,2}{ Duplicata{ Volume{1}; } }
Cone(5) = {4,0,0,0,0,1,0.5,0};
Symmetry{0,0,1,0}{ Volume{5}; }
""", dim=3)
geo("transform_curves_points", MS + """
Point(1) = {0,0,0}; Point(2) = {1,0,0};
Line(1) = {1,2};
Circle(2) = {0,0,0,0.5};
Rotate{{0,0,1},{0,0,0},Pi/2}{ Duplicata{ Curve{1}; } }
Dilate{{0,0,0},3}{ Duplicata{ Curve{2}; } }
Translate{0,0,1}{ Point{1}; }
Symmetry{0,1,0,-0.5}{ Duplicata{ Curve{1,2}; } }
""", dim=1)
geo("transform_closest_pointsof", MS + """
Box(1) = {0,0,0,1,1,1}; Box(2) = {2,0,0,1,1,1}; Box(3) = {4,0,0,1,1,1};
c[] = Closest{5,0.5,0.5}{ Volume{:}; };
Printf("closest vol %g", c[0]);
c2[] = Closest{0,0,-1}{ Surface{:}; };
Printf("closest surf %g", c2[0]);
p[] = PointsOf{ Volume{2}; };
Printf("pointsof n=%g", #p[]);
b[] = CombinedBoundary{ Volume{:}; };
Printf("combined n=%g", #b[]);
ob[] = OrientedCombinedBoundary{ Volume{1,2}; };
Printf("ocomb n=%g first=%g", #ob[], ob[0]);
o2[] = OrientedBoundary{ Surface{1}; };
Printf("obnd %g %g %g %g", o2[0], o2[1], o2[2], o2[3]);
""", dim=0, out="out.brep")
geo("delete_recursive_occ", MS + """
Box(1) = {0,0,0,1,1,1}; Box(2) = {2,0,0,1,1,1}; Box(3) = {4,0,0,1,1,1};
Delete{ Volume{1}; }
Recursive Delete{ Volume{2}; }
Delete{ Surface{13}; }
Recursive Delete{ Curve{99}; }
""")

# ---------------------------------------------------------------- healing (.geo)
heal_body = """
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,1e-5,0}; Point(4) = {1,1,0}; Point(5) = {0,1,0};
Line(1) = {1,2}; Line(2) = {2,3}; Line(3) = {3,4}; Line(4) = {4,5}; Line(5) = {5,1};
Curve Loop(1) = {1:5};
Plane Surface(1) = {1};
Box(2) = {2,0,0,1,1,1};
s[] = Boundary{Volume{2};}; Delete{ Volume{2}; }
"""
for name, opts in {"default": "", "noall": "Geometry.OCCFixDegenerated=0; Geometry.OCCFixSmallEdges=0; Geometry.OCCFixSmallFaces=0; Geometry.OCCSewFaces=0; Geometry.OCCMakeSolids=0;",
                   "sew_solid": "Geometry.OCCSewFaces=1; Geometry.OCCMakeSolids=1;",
                   "smalledges": "Geometry.OCCFixSmallEdges=1; Geometry.Tolerance=1e-3;",
                   "smallfaces": "Geometry.OCCFixSmallFaces=1; Geometry.OCCFixDegenerated=1; Geometry.Tolerance=1e-4;"}.items():
    geo(f"heal_{name}", MS + opts + "\n" + heal_body + "HealShapes;\n", dim=3)
geo("heal_builtin_error", """
SetFactory("Built-in");
Point(1) = {0,0,0};
HealShapes;
""", dim=0, footer=False, out="out.geo_unrolled")

# ---------------------------------------------------------------- import / export (.geo + cli)
SRC_STEP = HDR + """
Box(1) = {0,0,0,1,1,1};
Sphere(2) = {2,0,0,0.5};
Cylinder(3) = {4,0,0,0,0,1,0.3};
Color Red{ Volume{1}; }
Color Blue{ Surface{7}; }
Color {10,200,30}{ Volume{3}; }
"""
for ext in ["step", "iges", "brep", "xao"]:
    case(f"io_roundtrip_{ext}",
         f"$GMSH src.geo -0 -nopopup -o shape.{ext} && $GMSH imp.geo -2 -nopopup -o out.msh",
         {"src.geo": SRC_STEP, "imp.geo": HDR + MS + f'v() = ShapeFromFile("shape.{ext}");\nPrintf("n=%g", #v());\n' + FTR})
for ext in ["step", "iges", "brep"]:
    case(f"io_merge_{ext}", f"$GMSH src.geo -0 -nopopup -o shape.{ext} && $GMSH shape.{ext} -2 -nopopup -o out.msh",
         {"src.geo": SRC_STEP})
case("io_step_labels", "python3 mk.py && $GMSH imp.geo -0 -nopopup -o out.geo_unrolled && $GMSH imp2.geo -2 -nopopup -o out.msh",
     {"mk.py": """import gmsh
gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 1)
o = gmsh.model.occ
b = o.addBox(0, 0, 0, 1, 1, 1)
s = o.addSphere(3, 0, 0, 0.5)
o.synchronize()
gmsh.model.setEntityName(3, b, "MyBox")
gmsh.model.setEntityName(3, s, "Assembly/MySphere")
gmsh.model.setEntityName(2, 1, "BoxFace1")
gmsh.model.setColor([(3, b)], 255, 0, 0)
gmsh.model.setColor([(2, 7)], 0, 255, 0)
gmsh.model.addPhysicalGroup(3, [b], name="phys_box")
gmsh.write("lab.step")
gmsh.finalize()
""", "imp.geo": HDR + 'Geometry.OCCImportLabels = 1;\nMerge "lab.step";\n' + FTR,
      "imp2.geo": HDR + 'Geometry.OCCImportLabels = 2;\nMerge "lab.step";\nMesh.MeshSizeMax=0.3;\n' + FTR})
case("io_step_labels_api", "python3 mk.py",
     {"mk.py": """import gmsh
gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 1)
o = gmsh.model.occ
b = o.addBox(0, 0, 0, 1, 1, 1); c = o.addCylinder(2, 0, 0, 0, 0, 1, 0.4)
o.synchronize()
gmsh.model.setEntityName(3, b, "Part A")
gmsh.model.setEntityName(3, c, "Part B")
gmsh.model.setColor([(3, c)], 10, 20, 250)
for fmt in ["step", "iges", "xao"]:
    gmsh.write("x." + fmt)
for lab in [0, 1, 2]:
    for fmt in ["step", "iges", "xao"]:
        gmsh.clear()
        gmsh.option.setNumber("Geometry.OCCImportLabels", lab)
        gmsh.merge("x." + fmt)
        ents = gmsh.model.getEntities()
        print(fmt, lab, len(ents))
        for d, t in ents:
            if d >= 2:
                print("  ", d, t, repr(gmsh.model.getEntityName(d, t)), gmsh.model.getColor(d, t))
        for d, t in gmsh.model.getPhysicalGroups():
            print("   phys", d, t, gmsh.model.getPhysicalName(d, t), list(gmsh.model.getEntitiesForPhysicalGroup(d, t)))
gmsh.finalize()
"""}, kind="py")
for opt, val in [("OCCScaling", "2.5"), ("OCCTargetUnit", '"M"'), ("OCCTargetUnit", '"CM"'),
                 ("OCCTargetUnit", '"FT"')]:
    isstr = val.startswith('"')
    s = f'Geometry.{opt} = {val};' if True else ""
    case(f"io_import_{opt}_{val.strip(chr(34)).replace('.', 'p')}",
         f"$GMSH src.geo -0 -nopopup -o shape.step && $GMSH imp.geo -2 -nopopup -o out.msh",
         {"src.geo": SRC_STEP, "imp.geo": HDR + s + '\nMesh.MeshSizeMax = 0.3;\nv() = ShapeFromFile("shape.step");\nb() = BoundingBox Volume{1};\nPrintf("bb %g %g %g %g %g %g", b(0),b(1),b(2),b(3),b(4),b(5));\n' + FTR})
case("io_import_scaling_iges", "$GMSH src.geo -0 -nopopup -o shape.iges && $GMSH imp.geo -0 -nopopup -o out.brep",
     {"src.geo": SRC_STEP, "imp.geo": HDR + 'Geometry.OCCScaling = 0.1;\nv() = ShapeFromFile("shape.iges");\n' + FTR})
case("io_step_header", "$GMSH src.geo -0 -nopopup -o shape.step; grep -v \"^FILE_NAME\\|2026\\|20[0-9][0-9]-\" shape.step | head -40 > header.txt; $GMSH shape.step -0 -nopopup -o back.brep",
     {"src.geo": SRC_STEP + """
Geometry.OCCSTEPDescription = "my description";
Geometry.OCCSTEPImplementationLevel = "2;1";
Geometry.OCCSTEPModelName = "harvest model";
Geometry.OCCSTEPTimeStamp = "2020-01-01T00:00:00";
Geometry.OCCSTEPAuthor = "someone";
Geometry.OCCSTEPOrganization = "org";
Geometry.OCCSTEPPreprocessorVersion = "pp 1";
Geometry.OCCSTEPOriginatingSystem = "harvest";
Geometry.OCCSTEPAuthorization = "none";
Geometry.OCCSTEPSchemaIdentifier = "AUTOMOTIVE_DESIGN";
Geometry.OCCTargetUnit = "M";
"""})
case("io_export_only_visible", "$GMSH src.geo -0 -nopopup -o shape.step && $GMSH shape.step -0 -nopopup -o back.brep && $GMSH back.brep -0 -nopopup -o back.xao",
     {"src.geo": SRC_STEP + "Geometry.OCCExportOnlyVisible = 1;\nHide{ Volume{2}; }\nRecursive Hide{ Volume{3}; }\n"})
case("io_brep_format_version", "$GMSH src.geo -0 -nopopup -string 'Geometry.OCCBrepFormatVersion=1;' -o v1.brep && $GMSH src.geo -0 -nopopup -string 'Geometry.OCCBrepFormatVersion=2;' -o v2.brep && $GMSH v1.brep -0 -nopopup -o back.xao",
     {"src.geo": SRC_STEP})
case("io_import_highest_dim", "$GMSH src.geo -0 -nopopup -o shape.brep && python3 imp.py",
     {"src.geo": SRC_STEP + "Rectangle(100) = {0,3,0,1,1};\nPoint(1000) = {5,5,5};\n", "imp.py": """import gmsh
gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 1)
for hd in [True, False]:
    gmsh.clear()
    out = gmsh.model.occ.importShapes("shape.brep", hd)
    print("highestDimOnly", hd, len(out), out[:6])
    gmsh.model.occ.synchronize()
    print("ents", [len(gmsh.model.getEntities(d)) for d in range(4)])
for fmt in ["brep", "step", "iges", "nonsense"]:
    gmsh.clear()
    try:
        print(fmt, gmsh.model.occ.importShapes("shape.brep", True, fmt))
    except Exception as e:
        print(fmt, "ERROR", e)
try:
    gmsh.model.occ.importShapes("missing.step")
except Exception as e:
    print("missing ERROR", e)
gmsh.finalize()
"""}, kind="py")
case("io_import_bad_file", "printf 'garbage\\n' > bad.step; printf 'garbage\\n' > bad.brep; printf 'garbage\\n' > bad.iges; printf '<xao>' > bad.xao; for f in bad.step bad.brep bad.iges bad.xao; do $GMSH $f -0 -nopopup -o out_$f.msh; echo rc=$?; done",
     {})
case("io_xao_groups_fields", "python3 mk.py && $GMSH g.xao -2 -nopopup -o out.msh",
     {"mk.py": """import gmsh
gmsh.initialize(); gmsh.option.setNumber("General.Terminal", 1)
o = gmsh.model.occ
b = o.addBox(0, 0, 0, 1, 1, 1); s = o.addSphere(0.5, 0.5, 1, 0.3)
o.fragment([(3, b)], [(3, s)])
o.synchronize()
gmsh.model.addPhysicalGroup(3, [1], 10, "bulk")
gmsh.model.addPhysicalGroup(2, [1, 2], 20, "faces")
gmsh.model.addPhysicalGroup(1, [1], 30, "edge")
gmsh.model.addPhysicalGroup(0, [1], 40, "pt")
gmsh.model.setEntityName(3, 1, "vol one")
gmsh.write("g.xao")
gmsh.clear()
gmsh.open("g.xao")
print([(d, t, gmsh.model.getPhysicalName(d, t)) for d, t in gmsh.model.getPhysicalGroups()])
print(len(gmsh.model.getEntities()))
gmsh.finalize()
"""}, kind="py")
case("io_export_mixed_kernel", "$GMSH a.geo -0 -nopopup -o out.step; echo rc=$?; $GMSH a.geo -0 -nopopup -o out.brep; echo rc=$?",
     {"a.geo": "Point(1)={0,0,0};Point(2)={1,0,0};Line(1)={1,2};\n"})
case("io_stl_occ_surface_mesh", "$GMSH a.geo -2 -nopopup -o out.msh",
     {"a.geo": HDR + "Geometry.OCCDisableStl = 1;\nGeometry.OCCBoundsUseStl = 1;\nTorus(1) = {0,0,0,1,0.3};\nSphere(2) = {3,0,0,0.5};\nMesh.MeshSizeMax=0.3;\n" + FTR})
case("io_reorient_mesh", "$GMSH a.geo -2 -nopopup -o out.msh",
     {"a.geo": HDR + "Box(1) = {0,0,0,1,1,1}; Sphere(2) = {0.5,0.5,0.5,0.2};\nBooleanFragments{Volume{1};Delete;}{Volume{2};Delete;}\nReorientMesh Volume{1,2};\nMesh.MeshSizeMax=0.3;\n"})
case("io_merge_twice_step", "$GMSH src.geo -0 -nopopup -o a.step && $GMSH imp.geo -2 -nopopup -o out.msh",
     {"src.geo": SRC_STEP, "imp.geo": HDR + 'Merge "a.step";\nMerge "a.step";\nTranslate{0,3,0}{ Volume{4,5,6}; }\nCoherence;\nMesh.MeshSizeMax=0.4;\n' + FTR})

# ---------------------------------------------------------------- periodicity / mesh constraints on OCC (GModel/GFace)
geo("periodic_occ_affine", MS + """
Box(1) = {0,0,0,1,1,1};
Periodic Surface{2} = {1} Translate{1,0,0};
Periodic Surface{4} = {3} Translate{0,1,0};
Periodic Surface{6} = {5} Translate{0,0,1};
""", dim=3, more="$GMSH out.msh -0 -nopopup -o back.msh")
geo("periodic_occ_rotation", MS + """
Cylinder(1) = {0,0,0,0,0,1,1, Pi/2};
Periodic Surface{5} = {4} Rotate{{0,0,1},{0,0,0},Pi/2};
""", dim=3)
geo("transfinite_occ_box", """
Box(1) = {0,0,0,1,2,3};
Transfinite Curve{:} = 5;
Transfinite Surface{:};
Transfinite Volume{1};
Recombine Surface{:};
""", dim=3)
geo("embed_occ", MS + """
Box(1) = {0,0,0,1,1,1};
Point(100) = {0.5,0.5,0.5, 0.05};
Point(101) = {0.6,0.6,0.1}; Point(102) = {0.8,0.8,0.9};
Line(100) = {101,102};
Rectangle(200) = {0.1,0.1,0.3,0.3,0.3};
Point{100} In Volume{1};
Curve{100} In Volume{1};
Surface{200} In Volume{1};
""", dim=3)
geo("mesh_size_entities_occ", """
Box(1) = {0,0,0,1,1,1};
MeshSize{ PointsOf{ Volume{1}; } } = 0.3;
MeshSize{1,2} = 0.05;
Mesh.MeshSizeFromCurvature = 10;
Sphere(2) = {3,0,0,0.5};
""", dim=2)
geo("compound_occ", MS + """
Rectangle(1) = {0,0,0,1,1}; Rectangle(2) = {1,0,0,1,1};
BooleanFragments{ Surface{1}; Delete; }{ Surface{2}; Delete; }
Compound Surface{1,2};
Compound Curve{1,5};
""")

# ---------------------------------------------------------------- homology (.geo + plugin + API)
HOM_TORUS = HDR + "Mesh.MeshSizeMax = 0.4;\nTorus(1) = {0,0,0,1,0.4};\nPhysical Volume(1) = {1};\nPhysical Surface(2) = {1};\n"
HOM_BOXHOLE = HDR + ("Mesh.MeshSizeMax = 0.35;\nBox(1) = {0,0,0,2,2,1};\nCylinder(2) = {1,1,-1,0,0,3,0.3};\n"
                     "BooleanDifference{Volume{1};Delete;}{Volume{2};Delete;}\nPhysical Volume(1) = {1};\n"
                     "b[] = Boundary{Volume{1};};\nPhysical Surface(2) = b[];\nPhysical Surface(3) = {b[0]};\n")
HOM_SQ = HDR + ("Mesh.MeshSizeMax = 0.3;\nRectangle(1) = {0,0,0,2,2};\nDisk(2) = {0.6,1,0,0.3};\nDisk(3) = {1.4,1,0,0.3};\n"
                "BooleanDifference{Surface{1};Delete;}{Surface{2,3};Delete;}\nPhysical Surface(1) = {1};\n"
                "c[] = Boundary{Surface{1};};\nPhysical Curve(2) = c[];\nPhysical Curve(3) = {c[0]};\n")
homs = {
    "torus_hom_all": (HOM_TORUS, "Homology;", 3),
    "torus_cohom_all": (HOM_TORUS, "Cohomology;", 3),
    "torus_betti": (HOM_TORUS, "Betti;", 3),
    "torus_hom_surface_dom": (HOM_TORUS, "Homology({1}){{2},{}};", 3),
    "torus_cohom_surface_dims": (HOM_TORUS, "Cohomology({1,2}){{2},{}};", 3),
    "boxhole_hom_rel": (HOM_BOXHOLE, "Homology({1,2}){{1},{2}};", 3),
    "boxhole_cohom_rel": (HOM_BOXHOLE, "Cohomology({1,2}){{1},{3}};", 3),
    "boxhole_both": (HOM_BOXHOLE, "Homology({1}){{1},{}};\nCohomology({1}){{1},{}};\nBetti{{1},{}};", 3),
    "boxhole_hom_listform": (HOM_BOXHOLE, "Homology{{1},{}};\nCohomology{1};", 3),
    "sq_hom_2d": (HOM_SQ, "Homology;\nCohomology({1}){{1},{2}};", 2),
    "sq_hom_rel_2d": (HOM_SQ, "Homology({1}){{1},{3}};\nHomology({0}){{1},{}};", 2),
    "sq_hom_quads": (HOM_SQ + "Mesh.RecombineAll = 1;\n", "Homology({1}){{1},{}};\nCohomology({1}){{1},{}};", 2),
    "sq_hom_order2": (HOM_SQ + "Mesh.ElementOrder = 2;\n", "Homology({1}){{1},{}};\nCohomology({1}){{1},{}};", 2),
    "boxhole_hom_hex": (HDR + "Box(1)={0,0,0,1,1,1};\nTransfinite Curve{:}=4;\nTransfinite Surface{:};\nRecombine Surface{:};\nTransfinite Volume{1};\nPhysical Volume(1)={1};\n",
                        "Homology;\nCohomology;", 3),
    "prism_hom": (HDR + "Disk(1)={0,0,0,1};\nDisk(2)={0,0,0,0.4};\nBooleanDifference{Surface{1};Delete;}{Surface{2};Delete;}\nMesh.MeshSizeMax=0.3;\n"
                  "Extrude{0,0,1}{Surface{1};Layers{3};}\nPhysical Volume(1)={1};\n", "Homology;\nCohomology({1}){{1},{}};", 3),
    "pyramid_hom": (HDR + "Box(1)={0,0,0,1,1,1};\nMesh.MeshSizeMax=0.4;\nTransfinite Curve{:}=3;\nTransfinite Surface{1};\nRecombine Surface{1};\nPhysical Volume(1)={1};\n",
                    "Homology;\nCohomology;", 3),
    "hom_bad_physical": (HOM_SQ, "Homology({1}){{77},{}};\nCohomology({5}){{1},{88}};", 2),
    "hom_two_domains": (HOM_BOXHOLE, "Homology({1}){{1},{}};\nHomology({1}){{2},{}};\nCohomology({1}){{2},{3}};", 3),
}
for k, (pre, cmd_, dim) in homs.items():
    case(f"hom_{k}", f"$GMSH a.geo -{dim} -nopopup -o out.msh -format msh2",
         {"a.geo": pre + cmd_ + "\n"})
for k, opts in {"cohom": "Plugin(HomologyComputation).ComputeCohomology=1;",
                "nohom_cohom": "Plugin(HomologyComputation).ComputeHomology=0;Plugin(HomologyComputation).ComputeCohomology=1;",
                "combine0": "Plugin(HomologyComputation).ReductionCombine=0;Plugin(HomologyComputation).ComputeCohomology=1;",
                "combine1_omit0": "Plugin(HomologyComputation).ReductionCombine=1;Plugin(HomologyComputation).ReductionOmit=0;Plugin(HomologyComputation).ComputeCohomology=1;",
                "combine2_noheur": "Plugin(HomologyComputation).ReductionCombine=2;Plugin(HomologyComputation).ReductionHeuristic=0;Plugin(HomologyComputation).ComputeCohomology=1;",
                "nosimplify_noviews": "Plugin(HomologyComputation).PostProcessSimplify=0;Plugin(HomologyComputation).CreatePostProcessingViews=0;",
                "domain_sub": 'Plugin(HomologyComputation).DomainPhysicalGroups="1";Plugin(HomologyComputation).SubdomainPhysicalGroups="3";Plugin(HomologyComputation).ComputeCohomology=1;',
                "immune_dims": 'Plugin(HomologyComputation).ReductionImmunePhysicalGroups="3";Plugin(HomologyComputation).DimensionOfChainsToSave="1";Plugin(HomologyComputation).HomologyPhysicalGroupsBegin=100;Plugin(HomologyComputation).CohomologyPhysicalGroupsBegin=200;Plugin(HomologyComputation).ComputeCohomology=1;',
                "filename": 'Plugin(HomologyComputation).Filename="hom.msh";Plugin(HomologyComputation).ComputeCohomology=1;',
                }.items():
    for mname, pre, dim in (("boxhole", HOM_BOXHOLE, 3), ("sq", HOM_SQ, 2)):
        if mname == "sq" and k in ("filename", "nosimplify_noviews", "combine0"):
            continue
        body = pre + f"Mesh {dim};\n" + opts + "\nPlugin(HomologyComputation).Run;\nSave \"out.msh\";\n" \
            "For i In {0:PostProcessing.NbViews-1}\n  Save View[i] Sprintf(\"view_%g.pos\", i);\nEndFor\n"
        case(f"homplug_{k}_{mname}", "$GMSH a.geo -parse_and_exit -nopopup -format msh2", {"a.geo": body})
py("hom_api", """
o.addTorus(0, 0, 0, 1, 0.4)
o.synchronize()
m.addPhysicalGroup(3, [1], 1)
m.addPhysicalGroup(2, [1], 2)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
m.mesh.generate(3)
call("req1", m.mesh.addHomologyRequest, "Homology", [1], [], [0, 1, 2])
call("req2", m.mesh.addHomologyRequest, "Cohomology", [1], [], [1])
call("req3", m.mesh.addHomologyRequest, "Betti", [2], [], [])
call("req4", m.mesh.addHomologyRequest, "Homology", [2], [], [1])
call("reqbad", m.mesh.addHomologyRequest, "Nonsense", [1], [], [])
r = call("compute", m.mesh.computeHomology)
for d, t in (r or []):
    call(f"name{d}_{t}", m.getPhysicalName, d, t)
    call(f"ents{d}_{t}", m.getEntitiesForPhysicalGroup, d, t)
call("clear", m.mesh.clearHomologyRequests)
call("compute2", m.mesh.computeHomology)
call("req5", m.mesh.addHomologyRequest)
call("compute3", m.mesh.computeHomology)
gmsh.write("out.msh")
""")

# ---------------------------------------------------------------- Python API: occ beyond api_occ.py
py("api_curves_advanced", """
p = [o.addPoint(x, y, 0) for x, y in [(0, 0), (1, 1), (2, 0), (3, 1), (4, 0)]]
call("spline_tangents", o.addSpline, p[:3], -1, [1, 0, 0, 1, 0, 0])
call("spline_tangents_bad", o.addSpline, p[:3], -1, [1, 0, 0])
call("bspline_deg2", o.addBSpline, p, -1, 2)
call("bspline_weights", o.addBSpline, p, -1, 3, [1, 2, 1, 2, 1])
call("bspline_knots", o.addBSpline, p, -1, 2, [], [0, 1, 2, 3], [3, 1, 1, 3])
call("bspline_badknots", o.addBSpline, p, -1, 2, [], [0, 1], [1, 1])
call("bspline_deg1", o.addBSpline, p, -1, 1)
c = o.addPoint(0, 0, 2); a = o.addPoint(2, 0, 2); mj = o.addPoint(0, 1, 2); e = o.addPoint(-2, 0, 2)
call("ellipsearc", o.addEllipseArc, a, c, a, mj)
call("ellipsearc_axis", o.addEllipseArc, a, c, a, e)
call("ellipsearc2", o.addEllipseArc, a, c, mj, e)
call("circlearc_nocenter", o.addCircleArc, p[0], p[1], p[2], -1, False)
call("circle_axes", o.addCircle, 0, 0, 3, 1, -1, 0, math.pi, [1, 1, 1], [1, -1, 0])
call("ellipse_axes", o.addEllipse, 0, 0, 4, 2, 1, -1, 0, 2 * math.pi, [0, 1, 0], [1, 0, 0])
call("ellipse_badradii", o.addEllipse, 0, 0, 5, 1, 2)
call("circle_badaxes", o.addCircle, 0, 0, 6, 1, -1, 0, 1, [0, 0, 0])
call("wire_closed", o.addWire, [o.addCircle(0, 0, 7, 1)], -1, True)
l1 = o.addLine(o.addPoint(0, 0, 8), o.addPoint(1, 0, 8))
call("wire_notclosed", o.addWire, [l1], -1, True)
call("disk_axes", o.addDisk, 0, 0, 9, 1, 0.5, -1, [0, 1, 0], [1, 0, 0])
call("rect_rounded", o.addRectangle, 0, 0, 10, 1, 1, -1, 0.2)
o.synchronize()
for d, t in m.getEntities(1):
    call(f"type{t}", m.getType, d, t)
    call(f"bounds{t}", m.getParametrizationBounds, d, t)
    call(f"len{t}", o.getMass, d, t)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.2)
m.mesh.generate(1)
gmsh.write("out.msh")
""")
py("api_bspline_surfaces", """
P = [o.addPoint(i, j, 0.3 * math.sin(i + j)) for j in range(5) for i in range(5)]
call("bsurf_deg2", o.addBSplineSurface, P, 5, -1, 2, 2)
call("bsurf_weights", o.addBSplineSurface, P, 5, -1, 3, 3, [1.0 + 0.1 * k for k in range(25)])
call("bsurf_knots", o.addBSplineSurface, P, 5, -1, 2, 2, [], [0, 1, 2, 3], [0, 1, 2, 3], [3, 1, 1, 3], [3, 1, 1, 3])
call("bsurf_bad", o.addBSplineSurface, P, 4)
call("bsurf_bad2", o.addBSplineSurface, P, 5, -1, 7, 7)
Q = [o.addPoint(i, j, 3 + 0.2 * i * j) for j in range(4) for i in range(4)]
s = call("bsurf_base", o.addBSplineSurface, Q, 4)
o.synchronize()
# trimmed by wire in parametric space (2D) and 3D
pp = [o.addPoint(x, y, 0) for x, y in [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]]
w = o.addWire([o.addLine(pp[i], pp[(i + 1) % 4]) for i in range(4)])
call("bsurf_trim2d", o.addBSplineSurface, Q, 4, -1, 3, 3, [], [], [], [], [], [w], False)
call("bezsurf_trim2d", o.addBezierSurface, Q, 4, -1, [w], False)
c3 = o.addCircle(1.5, 1.5, 4.0, 0.5)
w3 = o.addWire([c3])
call("bsurf_trim3d", o.addBSplineSurface, Q, 4, -1, 3, 3, [], [], [], [], [], [w3], True)
call("trimmed", o.addTrimmedSurface, s, [w], False)
call("trimmed_none", o.addTrimmedSurface, s)
call("trimmed_bad", o.addTrimmedSurface, 9999)
o.synchronize()
for d, t in m.getEntities(2):
    call(f"type{t}", m.getType, d, t)
    call(f"area{t}", o.getMass, d, t)
    call(f"loops{t}", o.getCurveLoops, t)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
m.mesh.generate(2)
gmsh.write("out.msh")
""")
py("api_fillings", """
def sq(z):
    p = [o.addPoint(x, y, z) for x, y in [(0, 0), (1, 0), (1, 1), (0, 1)]]
    return [o.addLine(p[i], p[(i + 1) % 4]) for i in range(4)]
cl = o.addCurveLoop(sq(0))
pt = o.addPoint(0.5, 0.5, 0.3)
call("fill_pts", o.addSurfaceFilling, cl, -1, [pt])
call("fill_params", o.addSurfaceFilling, o.addCurveLoop(sq(2)), -1, [], 3, 10, 3, True, 1e-4, 1e-3, 0.05, 0.2, 6, 5)
call("fill_bad", o.addSurfaceFilling, 9999)
def bsw(z):
    a = o.addBSpline([o.addPoint(0, 0, z), o.addPoint(0.5, -0.2, z), o.addPoint(1, 0, z)])
    b = o.addBSpline([o.addPoint(1, 0, z), o.addPoint(1.2, 0.5, z + 0.2), o.addPoint(1, 1, z)])
    c = o.addBSpline([o.addPoint(1, 1, z), o.addPoint(0.5, 1.2, z), o.addPoint(0, 1, z)])
    d = o.addBSpline([o.addPoint(0, 1, z), o.addPoint(-0.2, 0.5, z + 0.2), o.addPoint(0, 0, z)])
    return o.addWire([a, b, c, d])
for i, ty in enumerate(["Stretch", "Coons", "Curved", "", "Bogus"]):
    call("bsfill_" + (ty or "def"), o.addBSplineFilling, bsw(4 + i), -1, ty)
def bzw(z, n):
    pts = [o.addPoint(math.cos(2 * math.pi * k / n), math.sin(2 * math.pi * k / n), z) for k in range(n)]
    cs = []
    for k in range(n):
        mid = o.addPoint(1.3 * math.cos(2 * math.pi * (k + .5) / n), 1.3 * math.sin(2 * math.pi * (k + .5) / n), z + 0.3)
        cs.append(o.addBezier([pts[k], mid, pts[(k + 1) % n]]))
    return o.addWire(cs)
for n in [2, 3, 4]:
    for ty in ["Stretch", "Coons", "Curved"]:
        call(f"bzfill_{n}_{ty}", o.addBezierFilling, bzw(10 + n + (0.1 if ty == "Coons" else 0.2 if ty == "Curved" else 0), n), -1, ty)
call("bsfill_line", o.addBSplineFilling, o.addWire(sq(20)))
call("bzfill_5", o.addBezierFilling, bzw(30, 5))
o.synchronize()
for d, t in m.getEntities(2):
    call(f"area{t}", o.getMass, d, t)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.25)
m.mesh.generate(1)
gmsh.write("out.msh")
gmsh.write("out.brep")
""")
py("api_thrusections_options", """
def loop(z, r, n=None):
    if n is None:
        return o.addCurveLoop([o.addCircle(0, 0, z, r)])
    p = [o.addPoint(r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n), z) for k in range(n)]
    return o.addCurveLoop([o.addLine(p[k], p[(k + 1) % n]) for k in range(n)])
for i, (cont, par) in enumerate([("C0", ""), ("G1", ""), ("C1", ""), ("G2", ""), ("C2", ""), ("C3", ""), ("CN", ""),
                                  ("", "ChordLength"), ("", "Centripetal"), ("", "IsoParametric"), ("Bogus", "Bogus")]):
    z = 3 * i
    call(f"thru_{cont}_{par}", o.addThruSections, [loop(z, 1), loop(z + 1, 0.5), loop(z + 2, 0.9)], -1, True, False, 4, cont, par, False)
call("thru_smooth", o.addThruSections, [loop(40, 1), loop(41, 0.5), loop(42, 0.9)], -1, True, False, -1, "", "", True)
call("thru_maxdeg2", o.addThruSections, [loop(50, 1), loop(51, 0.5), loop(52, 0.9)], -1, True, False, 2)
call("thru_ruled_shell", o.addThruSections, [loop(60, 1, 4), loop(61, 0.5, 4)], -1, False, True)
call("thru_square_circle", o.addThruSections, [loop(70, 1, 4), loop(71, 0.5)], -1, True, False)
call("thru_one", o.addThruSections, [loop(80, 1)])
o.synchronize()
for d, t in m.getEntities(3):
    call(f"vol{t}", o.getMass, d, t)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
m.mesh.generate(2)
gmsh.write("out.msh")
""")
py("api_pipe_trihedrons", """
path_pts = [o.addPoint(0, 0, 0), o.addPoint(0, 0, 1), o.addPoint(1, 0, 2), o.addPoint(2, 1, 2)]
path = o.addWire([o.addBSpline(path_pts)])
for i, tri in enumerate(["DiscreteTrihedron", "CorrectedFrenet", "Fixed", "Frenet", "ConstantNormal", "Darboux",
                         "GuideAC", "GuidePlan", "GuideACWithContact", "GuidePlanWithContact", "Bogus"]):
    d = o.addDisk(0, 0, 0, 0.1, 0.1)
    call("pipe_" + tri, o.addPipe, [(2, d)], path, tri)
c = o.addCircle(0, 0, 0, 0.1)
call("pipe_curve", o.addPipe, [(1, c)], path)
p0 = o.addPoint(0.05, 0, 0)
call("pipe_point", o.addPipe, [(0, p0)], path)
call("pipe_badwire", o.addPipe, [(2, o.addDisk(0, 0, 0, 0.1, 0.1))], 9999)
o.synchronize()
for d, t in m.getEntities(3):
    call(f"vol{t}", o.getMass, d, t)
gmsh.write("out.brep")
""")
py("api_extrude_revolve_layers", """
r = o.addRectangle(0, 0, 0, 1, 1)
call("ext_layers", o.extrude, [(2, r)], 0, 0, 1, [2, 3], [0.4, 1], True)
r2 = o.addRectangle(3, 0, 0, 1, 1)
call("ext_onelayer", o.extrude, [(2, r2)], 0, 0, 1, [4])
call("ext_badheights", o.extrude, [(2, o.addRectangle(6, 0, 0, 1, 1))], 0, 0, 1, [2, 3], [1])
r3 = o.addRectangle(1, 3, 0, 0.5, 0.5)
call("rev_layers", o.revolve, [(2, r3)], 0, 3, 0, 0, 1, 0, math.pi / 2, [5], [], True)
r4 = o.addRectangle(1, 6, 0, 0.5, 0.5)
call("rev_full", o.revolve, [(2, r4)], 0, 6, 0, 0, 1, 0, 2 * math.pi)
call("rev_point", o.revolve, [(0, o.addPoint(1, 9, 0))], 0, 9, 0, 0, 0, 1, math.pi)
call("ext_curve", o.extrude, [(1, o.addCircle(0, 12, 0, 0.3))], 0, 0, 1, [3], [], True)
call("ext_all", o.extrude, [(0, o.addPoint(5, 5, 5))], 1, 0, 0, [3])
o.synchronize()
call("ents", m.getEntities)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
m.mesh.generate(3)
call("ntypes", m.mesh.getElementTypes)
gmsh.write("out.msh")
""")
py("api_fillet2d_chamfer2d_offset", """
r = o.addRectangle(0, 0, 0, 2, 1)
o.synchronize()
cl = o.getCurveLoops(r)
call("cloops", lambda: cl)
c = [t for d, t in m.getBoundary([(2, r)], oriented=False)]
call("fillet2d", o.fillet2D, c[0], c[1], 0.2)
call("fillet2d_rev", o.fillet2D, c[2], c[3], 0.1, -1, -1, True)
call("chamfer2d", o.chamfer2D, c[1], c[2], 0.1, 0.2)
call("fillet2d_bad", o.fillet2D, c[0], 9999, 0.1)
call("chamfer2d_bad", o.chamfer2D, 9998, 9999, 0.1, 0.1)
p = [o.addPoint(x, y, 0) for x, y in [(5, 0), (7, 0), (7, 1), (6, 2), (5, 1)]]
ls = [o.addLine(p[i], p[(i + 1) % 5]) for i in range(5)]
loop = o.addCurveLoop(ls)
call("offset_out", o.offsetCurve, loop, 0.2)
call("offset_in", o.offsetCurve, loop, -0.2)
call("offset_circle", o.offsetCurve, o.addCurveLoop([o.addCircle(10, 0, 0, 1)]), 0.5)
call("offset_bad", o.offsetCurve, 9999, 0.1)
call("fillet2d_pt", o.fillet2D, ls[0], ls[1], 0.2, -1, p[1])
o.synchronize()
for d, t in m.getEntities(1):
    call(f"len{t}", o.getMass, d, t)
gmsh.write("out.brep")
""")
py("api_defeature_thick", """
b = o.addBox(0, 0, 0, 2, 2, 1)
cy = o.addCylinder(1, 1, 0.5, 0, 0, 1, 0.2)
o.fuse([(3, b)], [(3, cy)])
o.synchronize()
call("faces_before", lambda: len(m.getEntities(2)))
cyl_faces = [t for d, t in m.getEntities(2) if m.getType(d, t) == "Cylinder" or o.getCenterOfMass(d, t)[2] > 1.2]
call("cyl_faces", lambda: cyl_faces)
call("defeature", o.defeature, [1], cyl_faces, True)
call("defeature_bad", o.defeature, [1], [9999])
o.synchronize()
call("faces_after", lambda: len(m.getEntities(2)))
t = o.addBox(5, 0, 0, 1, 1, 1)
o.synchronize()
top = [tt for d, tt in m.getBoundary([(3, t)], oriented=False) if abs(o.getCenterOfMass(2, abs(tt))[2] - 1) < 1e-6]
call("thick_out", o.addThickSolid, t, top, 0.1)
call("thick_in", o.addThickSolid, t, top, -0.1)
call("thick_noexcl", o.addThickSolid, t, [], 0.05)
call("thick_bad", o.addThickSolid, 9999, [], 0.1)
o.synchronize()
for d, tt in m.getEntities(3):
    call(f"vol{tt}", o.getMass, d, tt)
gmsh.write("out.brep")
""")
py("api_fillet_chamfer_options", """
b = o.addBox(0, 0, 0, 1, 1, 1)
o.synchronize()
e = sorted({abs(t) for d, t in m.getBoundary(m.getBoundary([(3, b)]), False, False)})
call("fillet_keep", o.fillet, [b], e[:2], [0.1], False)
call("fillet_2radii", o.fillet, [b], e[:2], [0.1, 0.2], False)
call("fillet_4radii", o.fillet, [b], e[:2], [0.05, 0.2, 0.1, 0.15], False)
call("fillet_bad3", o.fillet, [b], e[:2], [0.1, 0.2, 0.3], False)
call("fillet_noradii", o.fillet, [b], e[:2], [], False)
f = [t for d, t in m.getBoundary([(3, b)], False, False, False)]
call("chamfer_keep", o.chamfer, [b], e[:1], f[:1], [0.1], False)
call("chamfer_2", o.chamfer, [b], e[:2], f[:2], [0.1, 0.05], False)
call("chamfer_asym", o.chamfer, [b], e[:1], f[:1], [0.1, 0.2], False)
call("chamfer_bad", o.chamfer, [b], e[:2], f[:1], [0.1, 0.2, 0.3], False)
call("fillet_vol_bad", o.fillet, [9999], e[:1], [0.1])
call("fillet_all", o.fillet, [b], e, [0.1], True)
o.synchronize()
for d, t in m.getEntities(3):
    call(f"vol{t}", o.getMass, d, t)
""")
py("api_booleans_tags_maps", """
a = o.addBox(0, 0, 0, 1, 1, 1); b = o.addBox(0.5, 0.5, 0.5, 1, 1, 1); c = o.addSphere(1, 1, 1, 0.3)
call("frag_map", o.fragment, [(3, a), (3, b)], [(3, c)])
call("ents", o.getEntities, 3)
d = o.addBox(5, 0, 0, 1, 1, 1); e = o.addBox(5.5, 0, 0, 1, 1, 1)
call("fuse_tag", o.fuse, [(3, d)], [(3, e)], 100)
call("fuse_tag_used", o.fuse, [(3, o.addBox(10, 0, 0, 1, 1, 1))], [(3, o.addBox(10.5, 0, 0, 1, 1, 1))], 100)
f = o.addBox(15, 0, 0, 1, 1, 1); g = o.addBox(17, 0, 0, 1, 1, 1); h = o.addBox(15.5, 0, 0, 2, 0.5, 0.5)
call("cut_tag_multi", o.cut, [(3, f), (3, g)], [(3, h)], 200)
call("intersect_keep", o.intersect, [(3, f)], [(3, g)], -1, False, False)
call("cut_curves", o.cut, [(1, o.addLine(o.addPoint(0, 5, 0), o.addPoint(2, 5, 0)))], [(1, o.addLine(o.addPoint(1, 4, 0), o.addPoint(1, 6, 0)))])
call("frag_pts_surf", o.fragment, [(2, o.addRectangle(0, 10, 0, 1, 1))], [(0, o.addPoint(0.5, 10.5, 0)), (1, o.addLine(o.addPoint(0.2, 10.2, 0), o.addPoint(0.8, 10.8, 0)))])
call("frag_empty_tool", o.fragment, [(3, o.addBox(20, 0, 0, 1, 1, 1)), (3, o.addBox(20.5, 0, 0, 1, 1, 1))], [])
call("bad_dimtag", o.fuse, [(3, 9999)], [(3, a)])
call("bad_dim", o.fuse, [(4, 1)], [(3, a)])
o.synchronize()
call("final", m.getEntities, 3)
gmsh.option.setNumber("Geometry.OCCBooleanPreserveNumbering", 0)
call("frag_nopreserve", o.fragment, [(3, o.addBox(30, 0, 0, 1, 1, 1))], [(3, o.addBox(30.5, 0, 0, 1, 1, 1))])
gmsh.option.setNumber("Geometry.OCCBooleanSimplify", 1)
call("fuse_simplify", o.fuse, [(3, o.addBox(35, 0, 0, 1, 1, 1))], [(3, o.addBox(36, 0, 0, 1, 1, 1))])
o.synchronize()
call("faces_simpl", lambda: len(m.getEntities(2)))
""")
py("api_queries_closest_distance", """
a = o.addBox(0, 0, 0, 1, 1, 1); b = o.addSphere(3, 0, 0, 0.5); c = o.addCylinder(0, 3, 0, 0, 0, 1, 0.3)
o.synchronize()
call("closest1", o.getClosestEntities, 2, 2, 2, [(3, a), (3, b), (3, c)])
call("closest3", o.getClosestEntities, 2, 2, 2, [(3, a), (3, b), (3, c)], 3)
call("closest_surf", o.getClosestEntities, 0.5, 0.5, 5, o.getEntities(2), 2)
call("closest_bad", o.getClosestEntities, 0, 0, 0, [(3, 9999)])
call("dist_vv", o.getDistance, 3, a, 3, b)
call("dist_pc", o.getDistance, 0, 1, 1, 13)
call("dist_bad", o.getDistance, 3, 9999, 3, a)
call("bbox_all", o.getBoundingBox, -1, -1)
call("bbox_bad", o.getBoundingBox, 3, 9999)
call("inbox_surf", o.getEntitiesInBoundingBox, -0.1, -0.1, -0.1, 1.1, 1.1, 1.1, 2)
call("inbox_all", o.getEntitiesInBoundingBox, -10, -10, -10, 10, 10, 10)
call("mass_bad", o.getMass, 3, 9999)
call("com_curve", o.getCenterOfMass, 1, 1)
call("inertia_surf", o.getMatrixOfInertia, 2, 1)
call("sloops_bad", o.getSurfaceLoops, 9999)
call("cloops_bad", o.getCurveLoops, 9999)
call("maxtags", lambda: [o.getMaxTag(d) for d in range(4)])
o.setMaxTag(3, 50)
call("maxtag_after", o.getMaxTag, 3)
call("newbox", o.addBox, 5, 5, 5, 1, 1, 1)
o.setMaxTag(2, 0)
call("ents0", o.getEntities, 0)
call("ents_dim", o.getEntities, 3)
""")
py("api_transforms_more", """
a = o.addBox(0, 0, 0, 1, 1, 1)
call("rotate_bad", o.rotate, [(3, 9999)], 0, 0, 0, 0, 0, 1, 1)
call("dilate_neg", o.dilate, o.copy([(3, a)]), 0, 0, 0, -1, 1, 1)
call("affine_short", o.affineTransform, [(3, a)], [1, 0, 0])
call("affine_16", o.affineTransform, o.copy([(3, a)]), [2, 0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
call("mirror_bad", o.mirror, [(3, a)], 0, 0, 0, 0)
call("copy_bad", o.copy, [(3, 9999)])
call("copy_many", o.copy, [(3, a), (2, 1), (1, 1), (0, 1)])
call("remove_nonrec", o.remove, [(3, a)])
call("remove_bad", o.remove, [(3, 9999)])
o.synchronize()
call("ents", m.getEntities)
call("remove_rec_surf", o.remove, [(2, 1)], True)
o.synchronize()
call("ents2", m.getEntities)
call("transl_all", o.translate, o.getEntities(), 1, 1, 1)
o.synchronize()
call("bb", m.getBoundingBox, -1, -1)
""")
py("api_heal_params", """
p = [o.addPoint(x, y, 0) for x, y in [(0, 0), (1, 0), (1, 1e-6), (1, 1), (0, 1)]]
l = [o.addLine(p[i], p[(i + 1) % 5]) for i in range(5)]
s = o.addPlaneSurface([o.addCurveLoop(l)])
b = o.addBox(2, 0, 0, 1, 1, 1)
o.synchronize()
faces = m.getBoundary([(3, b)])
o.remove([(3, b)])
call("heal_none", o.healShapes, [], 1e-8, False, False, False, False, False)
call("heal_edges", o.healShapes, [(2, s)], 1e-3, False, True, False, False, False)
call("heal_faces", o.healShapes, [(2, s)], 1e-3, True, False, True, False, False)
call("heal_sew", o.healShapes, [(2, abs(t)) for d, t in faces], 1e-6, False, False, False, True, True)
call("heal_all", o.healShapes)
call("heal_bad", o.healShapes, [(3, 9999)])
o.synchronize()
call("ents", m.getEntities)
call("nurbs", o.convertToNURBS, o.getEntities(3))
call("nurbs_bad", o.convertToNURBS, [(3, 9999)])
o.synchronize()
for d, t in m.getEntities(2):
    call(f"type{t}", m.getType, d, t)
""")
py("api_surface_loop_volume", """
b = o.addBox(0, 0, 0, 1, 1, 1)
o.synchronize()
f = [t for d, t in m.getBoundary([(3, b)])]
o.remove([(3, b)])
call("sl", o.addSurfaceLoop, f, 10)
call("sl_sew", o.addSurfaceLoop, f, 11, True)
call("vol", o.addVolume, [10])
call("vol_bad", o.addVolume, [9999])
call("sl_bad", o.addSurfaceLoop, [9999])
call("sl_open", o.addSurfaceLoop, f[:3])
call("ps_bad", o.addPlaneSurface, [9999])
call("cl_bad", o.addCurveLoop, [9999])
call("line_bad", o.addLine, 9998, 9999)
call("pt_dup", o.addPoint, 0, 0, 0, 0.1, 1)
o.synchronize()
call("sloops", o.getSurfaceLoops, 1)
call("ents", m.getEntities)
""")

# ---------------------------------------------------------------- Python API: GModel / GEntity queries on OCC shapes
py("api_entity_geometry_queries", """
b = o.addBox(0, 0, 0, 1, 1, 1); s = o.addSphere(3, 0, 0, 0.5); t = o.addTorus(6, 0, 0, 1, 0.3)
cy = o.addCylinder(0, 3, 0, 0, 0, 1, 0.4); co = o.addCone(3, 3, 0, 0, 0, 1, 0.4, 0.1)
bs = o.addBSplineSurface([o.addPoint(i, 6 + j, 0.2 * i * j) for j in range(4) for i in range(4)], 4)
o.synchronize()
for d, tg in m.getEntities(2):
    call(f"type{tg}", m.getType, d, tg)
    lo, hi = m.getParametrizationBounds(d, tg)
    uv = [0.3 * lo[0] + 0.7 * hi[0], 0.6 * lo[1] + 0.4 * hi[1]]
    call(f"val{tg}", m.getValue, d, tg, uv)
    call(f"der{tg}", m.getDerivative, d, tg, uv)
    call(f"der2{tg}", m.getSecondDerivative, d, tg, uv)
    call(f"curv{tg}", m.getCurvature, d, tg, uv)
    call(f"pcurv{tg}", m.getPrincipalCurvatures, tg, uv)
    call(f"normal{tg}", m.getNormal, tg, uv)
    x = m.getValue(d, tg, uv)
    call(f"param{tg}", m.getParametrization, d, tg, list(x))
    call(f"closest{tg}", m.getClosestPoint, d, tg, [x[0] + 0.1, x[1] + 0.1, x[2] + 0.1])
    call(f"inside{tg}", m.isInside, d, tg, list(x))
    call(f"insideuv{tg}", m.isInside, d, tg, uv, True)
for d, tg in m.getEntities(1)[:20]:
    call(f"ctype{tg}", m.getType, d, tg)
    lo, hi = m.getParametrizationBounds(d, tg)
    u = [0.5 * (lo[0] + hi[0])]
    call(f"cval{tg}", m.getValue, d, tg, u)
    call(f"cder{tg}", m.getDerivative, d, tg, u)
    call(f"cder2{tg}", m.getSecondDerivative, d, tg, u)
    call(f"ccurv{tg}", m.getCurvature, d, tg, u)
    x = m.getValue(d, tg, u)
    call(f"cparam{tg}", m.getParametrization, d, tg, list(x))
    call(f"creparam{tg}", lambda: [m.reparametrizeOnSurface(d, tg, u, abs(f)) for f in m.getAdjacencies(d, tg)[0]])
for d, tg in m.getEntities(3):
    call(f"vinside{tg}", m.isInside, d, tg, [0.5, 0.5, 0.5, 3, 0, 0, 6, 0, 0.0])
    call(f"vclosest{tg}", m.getClosestPoint, d, tg, [10, 10, 10])
for d, tg in m.getEntities(0)[:5]:
    call(f"pval{tg}", m.getValue, d, tg, [])
    call(f"padj{tg}", m.getAdjacencies, d, tg)
""")
py("api_gmodel_topology_ops", """
a = o.addBox(0, 0, 0, 1, 1, 1); b = o.addBox(1, 0, 0, 1, 1, 1)
o.fragment([(3, a)], [(3, b)])
o.synchronize()
call("bnd", m.getBoundary, [(3, 1), (3, 2)])
call("bnd_comb", m.getBoundary, [(3, 1), (3, 2)], True, False)
call("bnd_rec", m.getBoundary, [(3, 1)], False, False, True)
call("bnd_or", m.getBoundary, [(2, 1)], False, True)
call("bnd_bad", m.getBoundary, [(3, 99)])
for d in range(4):
    for dd, t in m.getEntities(d)[:4]:
        call(f"adj{dd}_{t}", m.getAdjacencies, dd, t)
call("inbox", m.getEntitiesInBoundingBox, 0.9, -0.1, -0.1, 1.1, 1.1, 1.1, 2)
call("inbox_all", m.getEntitiesInBoundingBox, -1, -1, -1, 3, 3, 3)
call("bbox", m.getBoundingBox, 3, 2)
call("bbox_all", m.getBoundingBox, -1, -1)
call("dim", m.getDimension)
m.setEntityName(3, 1, "left"); m.setEntityName(2, 1, "face")
call("names", lambda: [m.getEntityName(d, t) for d, t in m.getEntities()])
m.removeEntityName("left")
call("names2", m.getEntityName, 3, 1)
m.setColor([(3, 1)], 10, 20, 30, 40, True)
call("col", m.getColor, 2, 1)
m.setVisibility([(3, 2)], 0, True)
call("vis", lambda: [m.getVisibility(d, t) for d, t in m.getEntities(2)])
call("setTag", m.setTag, 3, 2, 20)
call("setTag_bad", m.setTag, 3, 99, 21)
call("ents", m.getEntities, 3)
call("remove_rec", m.removeEntities, [(3, 20)], True)
call("after", m.getEntities)
call("remove_bad", m.removeEntities, [(3, 77)])
o.synchronize()
call("after_sync", m.getEntities)
call("props", lambda: [m.getEntityProperties(d, t) for d, t in m.getEntities()[:3]])
""")
py("api_physicals_and_mesh_on_occ", """
o.addBox(0, 0, 0, 1, 1, 1); o.addSphere(0.5, 0.5, 0.5, 0.25)
o.cut([(3, 1)], [(3, 2)])
o.synchronize()
call("pg1", m.addPhysicalGroup, 3, [1], -1, "solid")
call("pg2", m.addPhysicalGroup, 2, [t for d, t in m.getBoundary([(3, 1)], oriented=False)], 7, "bnd")
call("pg_dup", m.addPhysicalGroup, 2, [1], 7)
call("pg_bad", m.addPhysicalGroup, 2, [999])
call("pgs", m.getPhysicalGroups)
call("pfe", m.getPhysicalGroupsForEntity, 2, 1)
call("efp", m.getEntitiesForPhysicalGroup, 2, 7)
call("efp_bad", m.getEntitiesForPhysicalGroup, 2, 99)
m.setPhysicalName(2, 7, "renamed")
call("pname", m.getPhysicalName, 2, 7)
call("rm_pg", m.removePhysicalGroups, [(2, 7)])
call("pgs2", m.getPhysicalGroups)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
m.mesh.generate(3)
call("nn", lambda: len(m.mesh.getNodes()[0]))
call("ne_s", lambda: [len(m.mesh.getElements(2, t)[1]) for d, t in m.getEntities(2)])
o.translate([(3, 1)], 1, 0, 0)
o.synchronize()
call("nn_after_transl", lambda: len(m.mesh.getNodes()[0]))
call("ents", m.getEntities)
gmsh.write("out.msh")
""")
py("api_occ_mesh_setsize_sync", """
b = o.addBox(0, 0, 0, 1, 1, 1)
o.mesh.setSize(o.getEntities(0), 0.5)
o.mesh.setSize([(0, 1)], 0.05)
o.mesh.setSize([(0, 9999)], 0.1)
o.synchronize()
m.mesh.generate(2)
call("nn", lambda: len(m.mesh.getNodes()[0]))
gmsh.option.setNumber("Geometry.OCCBoundsUseStl", 1)
gmsh.option.setNumber("Geometry.OCCDisableStl", 0)
s = o.addSphere(3, 0, 0, 0.5)
o.synchronize()
call("bb_stl", m.getBoundingBox, 3, s)
gmsh.option.setNumber("Mesh.StlRemoveDuplicateTriangles", 1)
m.mesh.clear()
gmsh.option.setNumber("Mesh.Algorithm", 6)
m.mesh.generate(2)
call("nn2", lambda: len(m.mesh.getNodes()[0]))
gmsh.write("out.msh")
""")
py("api_mixed_kernels", """
g = m.geo
p1 = g.addPoint(0, 0, 0); p2 = g.addPoint(1, 0, 0); g.addLine(p1, p2)
g.synchronize()
call("ents_geo", m.getEntities)
o.addBox(2, 0, 0, 1, 1, 1)
o.synchronize()
call("ents_both", m.getEntities)
call("occ_fuse_geo_ent", o.fuse, [(1, 1)], [(3, 1)])
g.addPoint(5, 5, 5, 0.1, 100)
g.synchronize()
call("ents_end", m.getEntities)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
m.mesh.generate(1)
gmsh.write("out.msh")
call("write_brep", gmsh.write, "out.brep")
call("write_step", gmsh.write, "out.step")
""")
py("api_import_and_transform_step", """
o.addBox(0, 0, 0, 1, 1, 1); o.addCylinder(0.5, 0.5, 0, 0, 0, 2, 0.2)
o.fuse([(3, 1)], [(3, 2)])
o.synchronize()
gmsh.write("a.step"); gmsh.write("a.iges"); gmsh.write("a.brep")
gmsh.clear()
v = call("imp", o.importShapes, "a.step")
call("dilate", o.dilate, v, 0, 0, 0, 0.001, 0.001, 0.001)
call("imp2", o.importShapes, "a.iges", False)
call("imp3", o.importShapes, "a.brep")
call("frag", o.fragment, o.getEntities(3), [])
o.synchronize()
call("ents", lambda: [len(m.getEntities(d)) for d in range(4)])
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.3)
m.mesh.generate(2)
gmsh.write("out.msh")
""")

print(N, "cases")
