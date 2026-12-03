#!/usr/bin/env python3
"""Generated harvest cases: command-line options, export settings, importers, the
customizer, renders and language corners that OpenSCAD's own suite leaves uncovered.

Writes the input tree (available as {GEN} when recording) and the cases, in the
schema of suite_cases.py.

usage: gen_cases.py GENDIR cases.jsonl
"""
import hashlib
import itertools
import json
import os
import sys

import gen_cases_more

ENV = {"OPENSCADPATH": "{DATA}/libraries", "OPENSCAD_FONT_PATH": "{DATA}/ttf"}

MODELS = {
    # small 3D model with colour, CSG and a warning-free echo
    "solid.scad": """
$fn = 24;
echo(version = "solid", n = 3);
color("tomato") difference() {
  cube([20, 14, 8], center = true);
  cylinder(h = 10, r = 4, center = true);
}
color([0.2, 0.5, 0.9, 0.7]) translate([0, 0, 6]) sphere(r = 3);
""",
    "plate2d.scad": """
$fn = 16;
difference() {
  offset(r = 2) square([30, 18], center = true);
  for (x = [-9, 0, 9]) translate([x, 0]) circle(r = 3);
}
translate([0, 14]) text("A1", size = 6, font = "Liberation Sans", halign = "center");
""",
    "multi.scad": """
// several top-level objects, mixed colours, one with alpha
color("red") cube(5);
color("green") translate([8, 0, 0]) cylinder(h = 5, r = 2.5, $fn = 20);
color("blue", 0.5) translate([16, 0, 0]) sphere(2.5, $fn = 16);
""",
    "empty.scad": "// nothing\n",
    "only2d_and_3d.scad": "square(5);\ncube(3);\n",
    "warn.scad": """
echo(undefined_variable);
x = 1; x = 2;
cube(-1);
sphere(r = "a");
function f(a) = a;
echo(f(1, 2));
module m(a) { cube(a); }
m(b = 3);
""",
    "error_syntax.scad": "cube(5;\n",
    "error_runtime.scad": "assert(false, \"stop here\");\ncube(1);\n",
    "error_include.scad": "include <no/such/file.scad>\nuse <also/missing.scad>\ncube(1);\n",
    "recursion.scad": "function f(n) = f(n + 1);\necho(f(0));\n",
    "deep_recursion_module.scad": "module r(n) { r(n + 1); }\nr(0);\n",
    "anim.scad": """
echo(t = $t);
rotate([0, 0, 360 * $t]) translate([10, 0, 0]) cube(4, center = true);
""",
    "defines.scad": """
a = 1; b = "s"; c = [1, 2, 3]; d = true; e = undef; f = 2.5;
echo(a = a, b = b, c = c, d = d, e = e, f = f, g = is_undef(g) ? "unset" : g);
cube(a);
""",
    "customizer.scad": """
/* [Size] */
// Width of the box
width = 20; // [10:5:50]
// Depth
depth = 15; // [10, 15, 20]
height = 8.5; // [0.5:0.5:20]
/* [Look] */
label = "box"; // [box, tray, lid]
rounded = true;
corner = 2; // 0.5
dims = [1, 2, 3]; // [0:10]
color_name = "steelblue"; // [steelblue:Steel, tomato:Tomato]
// [Hidden]
/* [Hidden] */
secret = 42;
echo(width = width, depth = depth, height = height, label = label, rounded = rounded,
     corner = corner, dims = dims, color_name = color_name, secret = secret);
color(color_name) cube([width, depth, height]);
""",
    "text_all.scad": """
for (i = [0:3]) translate([0, -12 * i]) text(str("Row", i), size = 5,
  font = ["Liberation Sans", "Liberation Sans:style=Bold", "Liberation Mono", "Liberation Serif:style=Italic"][i],
  halign = ["left", "center", "right", "left"][i], valign = ["baseline", "top", "center", "bottom"][i],
  spacing = 1 + i / 10, direction = ["ltr", "rtl", "ttb", "btt"][i], $fn = 8 + i);
translate([40, 0]) text("ÄÖÜ ☠ é", size = 4, font = "Liberation Sans", language = "de", script = "latin");
translate([40, -12]) text("x", size = 4, font = "No Such Font");
translate([40, -24]) text(12345, size = 3);
translate([40, -36]) text("", size = 3);
""",
    "curves.scad": """
for (i = [0:5]) translate([i * 12, 0, 0]) {
  circle(r = 4, $fn = [0, 3, 5, 7, 64, 200][i], $fa = [12, 5, 30, 1, 12, 0.1][i], $fs = [2, 0.5, 5, 0.01, 1, 0.2][i]);
  translate([0, 12, 0]) sphere(r = 4, $fn = [0, 3, 5, 7, 30, 1][i]);
  translate([0, 24, 0]) cylinder(h = 5, r1 = 4, r2 = [0, 1, 2, 4, 0.5, 3][i], $fa = [12, 1, 45, 90, 6, 3][i], $fs = [2, 0.2, 3, 1, 0.5, 4][i]);
}
translate([0, 40, 0]) circle(d = 6);
translate([10, 40, 0]) cylinder(h = 3, d1 = 6, d2 = 2);
translate([20, 40, 0]) sphere(d = 5);
""",
    "values.scad": """
echo(1/0, -1/0, 0/0, 1e308 * 10, -0, 1e-320, 123456789012345678, 0.1 + 0.2);
echo([1, [2, [3, [4]]]], [], [[]], "a\\tb\\n\\"q\\"\\\\", "\\u263A\\U01F600\\x41");
echo(1 == 1.0, "a" < "b", [1, 2] == [1, 2], [1] < [2], undef == undef, true + 1, "a" + 1, [1, 2] + [3], [1, 2] * [3, 4]);
echo([1, 2, 3] * 2, [[1, 2], [3, 4]] * [5, 6], [[1, 2], [3, 4]] * [[5, 6], [7, 8]], -[1, 2], ![], !"", !0);
echo(2 ^ 10, 2 ^ 0.5, (-8) ^ (1 / 3), 7 % 3, -7 % 3, 7.5 % 2, 5 % 0);
echo([for (i = [0:2]) i], [for (i = [0:0.5:2]) i], [for (i = [3:-1:0]) i], [for (i = [0:-1:3]) i]);
echo([0:2], [0:0.1:0.3], [5:1], [1:0:3], [for (a = [1:1e9:1e10]) a]);
echo(r = [1:2:9][1]);
x = [10, 20, 30];
echo(x[1], x[5], x[-1], x[1.5], x["a"], "str"[1], "str"[9], x.x, x.y, x.z, [1, 2].w);
echo(len(x), len("héllo"), len(5), len(undef), len([0:5]));
echo(let(a = 1, b = a + 1) [a, b], [each [1, 2], each "ab", each [3:5]]);
echo(is_num(1), is_num(0/0), is_string("a"), is_list([]), is_bool(true), is_function(function(x) x), is_undef(undef));
fx = function(a, b = 2) a * b;
echo(fx(3), fx(3, 4), fx(b = 5, a = 1), fx, function(x) x + 1);
echo(str(1, "a", [1, 2], undef, true, 1.5e10, 1/3, fx), chr(65, 66), chr([67, 68]), ord("A"), ord("ab"), ord(""));
echo(concat([1], [2, 3], 4, "s"), lookup(2.5, [[1, 10], [2, 20], [3, 30]]), lookup(9, [[1, 1]]), lookup(0, []));
echo(search("a", "banana"), search("an", "banana", 0), search(3, [1, 3, 3]), search([1, 9], [[1, "a"], [2, "b"]], 0, 0));
echo(round(2.5), round(-2.5), floor(-1.5), ceil(-1.5), abs(-3), sign(-2), sign(0), sqrt(-1), ln(0), log(100), log(2, 8), exp(1));
echo(sin(30), cos(60), tan(45), asin(2), acos(0.5), atan(1), atan2(1, -1), min(3, 1, 2), max([4, 9, 2]), min([]), max(), norm([3, 4]), norm([]), cross([1, 0, 0], [0, 1, 0]), cross([1, 2], [3, 4]));
echo(rands(0, 1, 3, 42), rands(5, 5, 2, 1), rands(0, 1, 0), version(), version_num() > 20000000);
echo(parent_module(0), $parent_modules, $preview, $t, $vpr, $vpt, $vpd, $vpf);
echo(is_object(object()), object(a = 1, b = "x"), object(object(a = 1), b = 2));
""",
    "builtins_bad.scad": """
echo(sin("x"), cos([1]), sqrt(undef), len(1), str(), chr(-1), chr(2000000), ord(5), concat(), lookup(1), search(), rands(1), norm("a"), cross([1], [2]));
echo(min("a", "b"), max(undef), round([1]), pow(2), log(), atan2(1), abs(), sign("a"), exp(), ln("x"), floor(undef));
echo(assert(true), assert(1 == 1, "ok"));
echo(version_num(1), version(2));
echo([1, 2, 3][undef], [][0], undef[0], 5[0]);
x = [for (i = [0:1e7]) i];
""",
    "modules.scad": """
module box(s = 1, center = false) { echo(children = $children, s = s); cube(s, center = center); children(); }
module wrap() { for (i = [0:$children - 1]) translate([i * 5, 0, 0]) children(i); children([0:1]); children(99); }
box(2) sphere(1);
wrap() { cube(1); sphere(1); cylinder(h = 1, r = 1); }
box(s = 3, center = true, extra = 1);
nosuchmodule(1);
module rec(n) { if (n > 0) { cube(n); rec(n - 1); } }
rec(3);
let(a = 5) translate([a, 0, 0]) cube(1);
assign(a = 1) cube(a);
echo(parent_module(1));
render(convexity = 3) cube(1);
intersection_for(i = [0:2]) rotate([0, 0, i * 30]) cube(10, center = true);
for (i = [0:2], j = [0:1]) translate([i * 3, j * 3, 20]) cube(1);
if (true) cube(0.5); else sphere(1);
group() { cube(1); }
""",
    "ops3d.scad": """
$fn = 16;
hull() { cube(2); translate([5, 5, 5]) sphere(1); }
translate([10, 0, 0]) minkowski() { cube([3, 3, 1]); sphere(0.5); }
translate([20, 0, 0]) resize([6, 0, 0], auto = true) sphere(2);
translate([20, 10, 0]) resize([6, 3, 2]) cube(1);
translate([30, 0, 0]) scale([1, 2, 0.5]) cube(2);
translate([30, 10, 0]) mirror([1, 1, 0]) cube([1, 2, 3]);
translate([40, 0, 0]) multmatrix([[1, 0.5, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]) cube(2);
translate([40, 10, 0]) rotate(45, [1, 1, 0]) cube(2);
translate([50, 0, 0]) rotate_extrude(angle = 270, $fn = 12) translate([3, 0]) square(1);
translate([50, 10, 0]) rotate_extrude($fn = 12) translate([2, 0]) circle(0.5);
translate([60, 0, 0]) linear_extrude(height = 5, twist = 90, slices = 8, scale = [0.5, 1.5], center = true) square(2, center = true);
translate([60, 10, 0]) linear_extrude(5, v = [1, 1, 3]) circle(1);
translate([70, 0, 0]) polyhedron([[0, 0, 0], [3, 0, 0], [0, 3, 0], [0, 0, 3]], [[0, 1, 2], [0, 3, 1], [0, 2, 3], [1, 3, 2]]);
translate([70, 10, 0]) polyhedron(points = [[0, 0, 0], [1, 0, 0], [0, 1, 0]], faces = [[0, 1, 2, 7]]);
translate([80, 0, 0]) surface(file = "../imports/heights.dat", center = true, convexity = 2);
translate([80, 10, 0]) surface(file = "../imports/heights.png", invert = true);
translate([90, 0, 0]) projection(cut = true) translate([0, 0, -1]) sphere(3);
translate([90, 10, 0]) projection() rotate([30, 0, 0]) cube(3);
translate([100, 0, 0]) roof() square(4);
""",
    "ops2d.scad": """
$fn = 12;
offset(delta = 1, chamfer = true) square(4);
translate([8, 0]) offset(r = -0.5) square(4);
translate([16, 0]) offset(delta = -1) circle(3);
translate([24, 0]) hull() { circle(1); translate([4, 3]) circle(1); }
translate([32, 0]) minkowski() { square(2); circle(0.5); }
translate([40, 0]) polygon([[0, 0], [5, 0], [5, 5], [0, 5], [1, 1], [4, 1], [4, 4], [1, 4]], [[0, 1, 2, 3], [4, 5, 6, 7]]);
translate([48, 0]) polygon([[0, 0], [3, 3], [3, 0], [0, 3]]);
translate([56, 0]) import("../imports/shape.svg", dpi = 96, center = true);
translate([64, 0]) import("../imports/shape.dxf", layer = "0", origin = [1, 1], scale = 2);
translate([72, 0]) resize([5, 0], auto = [true, true]) circle(2);
translate([80, 0]) difference() { square(5); translate([1, 1]) square(3); }
translate([88, 0]) intersection() { square(5); circle(3); }
translate([96, 0]) mirror([1, 0]) square([1, 3]);
translate([104, 0]) fill() difference() { circle(4); circle(2); }
""",
}

IMPORTS = {
    "heights.dat": "# comment\n1 2 3 4\n2 3 4 5\n3 4 5 6\n",
    "shape.svg": """<svg xmlns="http://www.w3.org/2000/svg" width="40mm" height="30mm" viewBox="0 0 40 30">
<g transform="translate(2,2) scale(1.2)">
<rect x="0" y="0" width="10" height="8" rx="2" ry="1"/>
<circle cx="20" cy="5" r="4"/>
<ellipse cx="30" cy="5" rx="4" ry="2" transform="rotate(20 30 5)"/>
<line x1="0" y1="15" x2="10" y2="20" stroke="black" stroke-width="1"/>
<polyline points="12,15 16,20 20,15" stroke="black" stroke-width="0.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
<polygon points="22,15 28,15 25,21"/>
<path d="M 0 22 L 5 22 Q 7 26 5 28 C 3 30 1 30 0 28 Z m 8 0 h 4 v 4 h -4 z A 2 2 0 0 1 14 24 l 1 1 s 1 1 2 0 t 1 1 H 20 V 22 Z"/>
<use href="#r1" x="30" y="20"/>
<defs><rect id="r1" width="3" height="3"/></defs>
<text x="0" y="0">ignored</text>
</g>
<g style="display:none"><rect width="5" height="5"/></g>
<rect x="35" y="25" width="2" height="2" transform="skewX(10) skewY(5) matrix(1 0 0 1 0 0)"/>
</svg>
""",
    "shape.dxf": "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n4\n70\n1\n10\n0\n20\n0\n10\n4\n20\n0\n10\n4\n20\n3\n10\n0\n20\n3\n0\nCIRCLE\n8\n0\n10\n2\n20\n1.5\n40\n0.7\n0\nLINE\n8\nother\n10\n5\n20\n0\n11\n8\n21\n3\n0\nARC\n8\n0\n10\n6\n20\n1\n40\n1\n50\n0\n51\n180\n0\nENDSEC\n0\nEOF\n",
    "tri.off": "OFF\n# a tetrahedron\n4 4 6\n0 0 0\n1 0 0\n0 1 0\n0 0 1\n3 0 2 1\n3 0 1 3\n3 0 3 2\n3 1 2 3\n",
    "color.off": "COFF\n4 4 0\n0 0 0 255 0 0 255\n1 0 0 0 255 0 255\n0 1 0 0 0 255 255\n0 0 1 255 255 0 255\n3 0 2 1 255 0 0\n3 0 1 3 0 255 0\n3 0 3 2 0 0 255\n3 1 2 3 128 128 128\n",
    "bad_header.off": "NOFF\n1 1\n",
    "bad_count.off": "OFF\n4 4 0\n0 0 0\n1 0 0\n",
    "bad_face.off": "OFF\n3 1 0\n0 0 0\n1 0 0\n0 1 0\n3 0 1 9\n",
    "nd.off": "4OFF\n1 0 0\n0 0 0 0\n",
    "empty.off": "",
    "ascii.stl": "solid t\nfacet normal 0 0 -1\nouter loop\nvertex 0 0 0\nvertex 0 1 0\nvertex 1 0 0\nendloop\nendfacet\nfacet normal 0 -1 0\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 0 1\nendloop\nendfacet\nfacet normal -1 0 0\nouter loop\nvertex 0 0 0\nvertex 0 0 1\nvertex 0 1 0\nendloop\nendfacet\nfacet normal 1 1 1\nouter loop\nvertex 1 0 0\nvertex 0 1 0\nvertex 0 0 1\nendloop\nendfacet\nendsolid t\n",
    "bad.stl": "solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0\nendloop\nendsolid\n",
    "truncated_bin.stl": b"\0" * 80 + (5).to_bytes(4, "little") + b"\0" * 20,
    "tri.obj": "# obj\nv 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nvn 0 0 1\nvt 0 0\nf 1 3 2\nf 1/1 2/1 4/1\nf 1//1 4//1 3//1\nf 2 3 4\no second\ng grp\nusemtl none\ns off\nl 1 2\n",
    "bad.obj": "v 0 0\nf 1 2 3\nf -9 1 2\nunknown 1 2 3\n",
    "bad.svg": "<svg xmlns='http://www.w3.org/2000/svg'><rect width='5' height=\n",
    "nosize.svg": "<svg xmlns='http://www.w3.org/2000/svg'><rect width='5' height='5'/><path d='M 1 1 L'/></svg>\n",
    "units.svg": "<svg xmlns='http://www.w3.org/2000/svg' width='2in' height='5cm' viewBox='0 0 100 100' preserveAspectRatio='xMidYMid slice'><rect x='10%' y='10' width='50' height='20pt'/></svg>\n",
    "bad.dxf": "0\nSECTION\n2\nENTITIES\n0\nLINE\n10\nabc\n0\nENDSEC\n0\nEOF\n",
    "bad.3mf": b"PK\x03\x04 not really a zip",
    "bad.json": "{ \"a\": [1, 2, \n",
    "data.json": "{\"name\": \"part\", \"size\": [1, 2.5, 3], \"flags\": {\"on\": true, \"off\": false}, \"none\": null, \"list\": [[1, 2], [3, 4]], \"s\": \"\\u00e9\"}\n",
}


MODELS |= gen_cases_more.MODELS


def heights_png():
    # 4x3 grey PNG for surface(), written without PIL
    import struct
    import zlib
    w, h = 4, 3
    raw = b"".join(b"\0" + bytes([(x * 60 + y * 30) % 256 for x in range(w)]) for y in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


PARAMS = {
    "sets.json": {"parameterSets": {
        "big": {"width": "40", "depth": "20", "height": "12", "label": "tray", "rounded": "false",
                "dims": "[4, 5, 6]", "color_name": "tomato"},
        "bad_values": {"width": "abc", "depth": "999", "label": "nope", "rounded": "maybe",
                       "dims": "[1, 2]", "unknown_param": "1"},
        "empty": {}},
        "fileFormatVersion": "1"},
    "broken.json": "{\"parameterSets\": {\"x\": ",
    "noversion.json": {"parameterSets": {"a": {"width": 30}}},
} | gen_cases_more.PARAMS


def case(name, family, steps):
    s = json.dumps(steps, sort_keys=True)
    return {"group": "g" + hashlib.sha1((family + name + s).encode()).hexdigest()[:9],
            "source": "gen", "driver": "gen", "suite": family, "name": name,
            "steps": steps}


def step(*argv, stdin=None, env=None):
    return {"argv": list(argv), "stdin": stdin, "env": dict(ENV, **(env or {}))}


def M(n):
    return "{GEN}/models/" + n


def I(n):
    return "{GEN}/imports/" + n


def cases():
    out = []
    add = lambda name, fam, *steps: out.append(case(name, fam, list(steps)))

    # --- command line: help, version, errors -------------------------------------------
    add("help", "cli", step("--help"))
    add("help-export", "cli", step("--help-export"))
    add("version", "cli", step("--version"))
    add("bad-option", "cli", step("--no-such-option"))
    add("missing-input", "cli", step("{GEN}/models/nope.scad", "-o", "{OUT}/x.stl"))
    add("two-inputs", "cli", step(M("solid.scad"), M("empty.scad"), "-o", "{OUT}/x.stl"))
    add("unknown-ext", "cli", step(M("solid.scad"), "-o", "{OUT}/x.unknown"))
    add("no-ext", "cli", step(M("solid.scad"), "-o", "{OUT}/noext"))
    add("bad-export-format", "cli", step(M("solid.scad"), "--export-format", "xyz", "-o", "{OUT}/x"))
    add("bad-backend", "cli", step(M("solid.scad"), "--backend", "nope", "-o", "{OUT}/x.stl"))
    add("bad-colorscheme", "cli", step(M("solid.scad"), "--colorscheme", "Nope", "-o", "{OUT}/x.png"))
    add("bad-camera", "cli", step(M("solid.scad"), "--camera", "1,2,3", "-o", "{OUT}/x.png"))
    add("bad-camera-text", "cli", step(M("solid.scad"), "--camera", "a,b,c,d,e,f", "-o", "{OUT}/x.png"))
    add("bad-imgsize", "cli", step(M("solid.scad"), "--imgsize", "abc", "-o", "{OUT}/x.png"))
    add("bad-projection", "cli", step(M("solid.scad"), "--projection", "fisheye", "-o", "{OUT}/x.png"))
    add("bad-view", "cli", step(M("solid.scad"), "--view", "axes,bogus", "-o", "{OUT}/x.png"))
    add("bad-render-arg", "cli", step(M("solid.scad"), "--render", "nope", "-o", "{OUT}/x.png"))
    add("bad-summary", "cli", step(M("solid.scad"), "--summary", "nope", "-o", "{OUT}/x.echo"))
    add("bad-O", "cli", step(M("solid.scad"), "-O", "export-pdf/nope=1", "-o", "{OUT}/x.pdf"))
    add("bad-O-value", "cli", step(M("plate2d.scad"), "-O", "export-pdf/paper-size=a9", "-o", "{OUT}/x.pdf"))
    add("bad-O-format", "cli", step(M("plate2d.scad"), "-O", "garbage", "-o", "{OUT}/x.pdf"))
    add("bad-D", "cli", step(M("defines.scad"), "-D", "a=", "-o", "{OUT}/x.echo"))
    add("bad-trace-depth", "cli", step(M("solid.scad"), "--trace-depth", "x", "-o", "{OUT}/x.echo"))
    add("bad-animate", "cli", step(M("anim.scad"), "--animate", "0", "-o", "{OUT}/x.png"))
    add("bad-sharding", "cli", step(M("anim.scad"), "--animate", "4", "--animate-sharding", "5/2", "-o", "{OUT}/f.png"))
    add("bad-import-unlimit", "cli", step(M("solid.scad"), "--import-unlimit", "everything", "-o", "{OUT}/x.echo"))
    add("bad-param-file", "cli", step(M("customizer.scad"), "-p", "{GEN}/params/missing.json", "-P", "big", "-o", "{OUT}/x.echo"))
    add("quiet", "cli", step(M("warn.scad"), "-q", "-o", "{OUT}/x.echo"))
    add("quiet-error", "cli", step(M("error_syntax.scad"), "-q", "-o", "{OUT}/x.echo"))
    add("hardwarnings", "cli", step(M("warn.scad"), "--hardwarnings", "-o", "{OUT}/x.echo"))
    add("hardwarnings-stl", "cli", step(M("warn.scad"), "--hardwarnings", "-o", "{OUT}/x.stl"))
    for v in ("true", "false"):
        add("check-parameters-" + v, "cli", step(M("warn.scad"), "--check-parameters", v, "-o", "{OUT}/x.echo"))
        add("check-ranges-" + v, "cli", step(M("warn.scad"), "--check-parameter-ranges", v, "-o", "{OUT}/x.echo"))
        add("trace-umod-" + v, "cli", step(M("deep_recursion_module.scad"), "--trace-usermodule-parameters", v, "--trace-depth", "4", "-o", "{OUT}/x.echo"))
    add("recursion", "cli", step(M("recursion.scad"), "-o", "{OUT}/x.echo"))
    add("recursion-module", "cli", step(M("deep_recursion_module.scad"), "-o", "{OUT}/x.csg"))
    add("syntax-error", "cli", step(M("error_syntax.scad"), "-o", "{OUT}/x.stl"))
    add("syntax-error-ast", "cli", step(M("error_syntax.scad"), "-o", "{OUT}/x.ast"))
    add("runtime-error", "cli", step(M("error_runtime.scad"), "-o", "{OUT}/x.stl"))
    add("include-error", "cli", step(M("error_include.scad"), "-o", "{OUT}/x.echo"))
    add("deps", "cli", step(M("ops3d.scad"), "-d", "{OUT}/x.deps", "-o", "{OUT}/x.stl"))
    add("deps-make", "cli", step(M("error_include.scad"), "-m", "true", "-d", "{OUT}/x.deps", "-o", "{OUT}/x.echo"))
    add("stdin-scad", "cli", step("-", "-o", "{OUT}/x.echo", stdin=M("values.scad")))
    add("stdin-stdout-csg", "cli", step("-", "--export-format", "csg", "-o", "-", stdin=M("solid.scad")))
    add("empty-model-stl", "cli", step(M("empty.scad"), "-o", "{OUT}/x.stl"))
    add("empty-model-png", "cli", step(M("empty.scad"), "-o", "{OUT}/x.png"))
    add("empty-model-svg", "cli", step(M("empty.scad"), "-o", "{OUT}/x.svg"))
    add("mixed-dims-stl", "cli", step(M("only2d_and_3d.scad"), "-o", "{OUT}/x.stl"))
    add("2d-to-stl", "cli", step(M("plate2d.scad"), "-o", "{OUT}/x.stl"))
    add("3d-to-svg", "cli", step(M("solid.scad"), "-o", "{OUT}/x.svg"))
    add("3d-to-dxf", "cli", step(M("solid.scad"), "-o", "{OUT}/x.dxf"))
    add("3d-to-pdf", "cli", step(M("solid.scad"), "-o", "{OUT}/x.pdf"))
    add("2d-to-off", "cli", step(M("plate2d.scad"), "-o", "{OUT}/x.off"))
    add("multi-o", "cli", step(M("solid.scad"), "-o", "{OUT}/a.stl", "-o", "{OUT}/a.off", "-o", "{OUT}/a.echo", "-o", "{OUT}/a.png", "-o", "{OUT}/a.csg"))
    add("stdout-stl", "cli", step(M("solid.scad"), "--export-format", "binstl", "-o", "-"))
    add("stdout-png", "cli", step(M("solid.scad"), "--export-format", "png", "-o", "-"))
    add("stdout-echo", "cli", step(M("values.scad"), "--export-format", "echo", "-o", "-"))
    add("unwritable", "cli", step(M("solid.scad"), "-o", "/proc/nope/x.stl"))

    # --- -D defines -------------------------------------------------------------------
    for i, d in enumerate(["a=5", "b=\"str\"", "c=[1,[2,3]]", "d=false", "e=1+2*3", "f=sin(30)",
                           "g=\"new\"", "a=undef", "c=[0:2:6]", "f=function(x) x", "a=1;b=2",
                           "x=\"\\u00e9\""]):
        add(f"define-{i}", "defines", step(M("defines.scad"), "-D", d, "-o", "{OUT}/x.echo"))
    add("define-many", "defines", step(M("defines.scad"), "-D", "a=2", "-D", "b=\"x\"", "-D", "a=3", "-o", "{OUT}/x.echo"))
    add("define-syntax", "defines", step(M("defines.scad"), "-D", "a=[", "-o", "{OUT}/x.echo"))

    # --- customizer ---------------------------------------------------------------------
    for s in ("big", "bad_values", "empty", "nosuchset"):
        add("set-" + s, "customizer", step(M("customizer.scad"), "-p", "{GEN}/params/sets.json", "-P", s, "-o", "{OUT}/x.echo"))
    add("set-broken", "customizer", step(M("customizer.scad"), "-p", "{GEN}/params/broken.json", "-P", "x", "-o", "{OUT}/x.echo"))
    add("set-noversion", "customizer", step(M("customizer.scad"), "-p", "{GEN}/params/noversion.json", "-P", "a", "-o", "{OUT}/x.echo"))
    add("set-no-P", "customizer", step(M("customizer.scad"), "-p", "{GEN}/params/sets.json", "-o", "{OUT}/x.echo"))
    add("param-export", "customizer", step(M("customizer.scad"), "-o", "{OUT}/x.param"))
    add("param-export-json", "customizer", step(M("customizer.scad"), "--export-format", "param", "-o", "-"))
    add("param-export-plain", "customizer", step(M("values.scad"), "-o", "{OUT}/x.param"))
    add("param-and-define", "customizer", step(M("customizer.scad"), "-p", "{GEN}/params/sets.json", "-P", "big", "-D", "width=11", "-o", "{OUT}/x.echo"))

    # --- summaries ----------------------------------------------------------------------
    for kind in ("all", "cache", "time", "camera", "geometry", "bounding-box", "area"):
        add("summary-" + kind + "-stl", "summary", step(M("solid.scad"), "--summary", kind, "-o", "{OUT}/x.stl"))
        add("summary-" + kind + "-2d", "summary", step(M("plate2d.scad"), "--summary", kind, "-o", "{OUT}/x.svg"))
        add("summary-" + kind + "-png", "summary", step(M("multi.scad"), "--summary", kind, "--render", "-o", "{OUT}/x.png"))
    add("summary-file", "summary", step(M("solid.scad"), "--summary", "all", "--summary-file", "{OUT}/s.json", "-o", "{OUT}/x.stl"))
    add("summary-file-stdout", "summary", step(M("plate2d.scad"), "--summary", "all", "--summary-file", "-", "-o", "{OUT}/x.dxf"))
    add("summary-file-only", "summary", step(M("solid.scad"), "--summary-file", "{OUT}/s.json", "-o", "{OUT}/x.off"))
    add("summary-empty", "summary", step(M("empty.scad"), "--summary", "all", "--summary-file", "-", "-o", "{OUT}/x.stl"))
    add("summary-preview", "summary", step(M("solid.scad"), "--summary", "all", "--summary-file", "-", "-o", "{OUT}/x.png"))
    add("summary-cgal", "summary", step(M("solid.scad"), "--backend", "cgal", "--summary", "all", "--summary-file", "-", "-o", "{OUT}/x.stl"))

    # --- export settings ----------------------------------------------------------------
    pdf = [("paper-size", ["a6", "a5", "a3", "letter", "legal", "tabloid"]), ("orientation", ["landscape", "auto"]),
           ("show-filename", ["true"]), ("show-scale", ["false"]), ("show-scale-message", ["false"]),
           ("show-grid", ["true"]), ("grid-size", ["2.5", "100", "0.5"]), ("add-meta-data", ["false"]),
           ("fill", ["true"]), ("fill-color", ["#ff0000", "red", "nonsense"]), ("stroke", ["false"]),
           ("stroke-color", ["blue"]), ("stroke-width", ["2", "0"])]
    for k, vals in pdf:
        for v in vals:
            add(f"pdf-{k}-{v}", "export-pdf", step(M("plate2d.scad"), "-O", f"export-pdf/{k}={v}", "-o", "{OUT}/x.pdf"))
    add("pdf-meta", "export-pdf", step(M("plate2d.scad"), "-O", "export-pdf/meta-data-title=T", "-O", "export-pdf/meta-data-author=A",
                                       "-O", "export-pdf/meta-data-subject=S", "-O", "export-pdf/meta-data-keywords=k1 k2", "-o", "{OUT}/x.pdf"))
    add("pdf-grid-fill", "export-pdf", step(M("plate2d.scad"), "-O", "export-pdf/show-grid=true", "-O", "export-pdf/fill=true",
                                            "-O", "export-pdf/orientation=landscape", "-O", "export-pdf/paper-size=a3", "-o", "{OUT}/x.pdf"))
    tmf = [("color-mode", ["none", "selected-only"]), ("unit", ["micron", "centimeter", "meter", "inch", "foot"]),
           ("color", ["#00ff00", "red"]), ("material-type", ["color"]), ("decimal-precision", ["1", "3", "16"]),
           ("add-meta-data", ["false"])]
    for k, vals in tmf:
        for v in vals:
            add(f"3mf-{k}-{v}", "export-3mf", step(M("multi.scad"), "-O", f"export-3mf/{k}={v}", "-o", "{OUT}/x.3mf"))
    add("3mf-meta", "export-3mf", step(M("multi.scad"), *itertools.chain.from_iterable(
        ("-O", f"export-3mf/meta-data-{k}={k.upper()}") for k in ("title", "designer", "description", "copyright", "license-terms", "rating")),
        "-o", "{OUT}/x.3mf"))
    add("3mf-2d", "export-3mf", step(M("plate2d.scad"), "-o", "{OUT}/x.3mf"))
    add("3mf-color-material", "export-3mf", step(M("solid.scad"), "-O", "export-3mf/material-type=color", "-O", "export-3mf/color-mode=model", "-o", "{OUT}/x.3mf"))
    add("3mf-cgal", "export-3mf", step(M("multi.scad"), "--backend", "cgal", "-o", "{OUT}/x.3mf"))
    for k, v in [("fill", "true"), ("fill-color", "red"), ("stroke", "false"), ("stroke-color", "#123456"), ("stroke-width", "3")]:
        add(f"svg-{k}-{v}", "export-svg", step(M("plate2d.scad"), "-O", f"export-svg/{k}={v}", "-o", "{OUT}/x.svg"))
    for fmt in ("asciistl", "binstl", "stl", "off", "obj", "wrl", "amf", "3mf", "csg", "pov", "term", "ast", "echo"):
        for model in ("solid.scad", "multi.scad", "ops3d.scad"):
            add(f"{fmt}-{model}", "export-" + fmt, step(M(model), "--export-format", fmt, "-o", f"{{OUT}}/x.{fmt}"))
        add(f"{fmt}-cgal", "export-" + fmt, step(M("ops3d.scad"), "--backend", "cgal", "--export-format", fmt, "-o", f"{{OUT}}/x.{fmt}"))
    for fmt in ("svg", "dxf", "pdf", "csg", "echo", "ast", "term"):
        for model in ("plate2d.scad", "ops2d.scad", "text_all.scad", "curves.scad"):
            add(f"{fmt}-{model}", "export2d-" + fmt, step(M(model), "-o", f"{{OUT}}/x.{fmt}"))

    # --- importers ----------------------------------------------------------------------
    def imp(name, fname, extra="", out="x.stl", two_d=False):
        body = f'import("{fname}"{extra});\n'
        return case(name, "import", [
            {"argv": ["{OUT}/imp.scad", "-o", "{OUT}/" + out], "stdin": None, "env": dict(ENV),
             "write": {"{OUT}/imp.scad": body}}])
    for f in ("tri.off", "color.off", "bad_header.off", "bad_count.off", "bad_face.off", "nd.off", "empty.off",
              "ascii.stl", "bad.stl", "truncated_bin.stl", "tri.obj", "bad.obj", "bad.3mf", "missing.stl", "missing.off"):
        out.append(imp(f"import-{f}", "{GEN}/imports/" + f))
        out.append(imp(f"import-{f}-off", "{GEN}/imports/" + f, out="x.off"))
    for f in ("shape.svg", "bad.svg", "nosize.svg", "units.svg", "bad.dxf"):
        out.append(imp(f"import-{f}", "{GEN}/imports/" + f, out="x.svg"))
    out.append(imp("import-svg-opts", "{GEN}/imports/shape.svg", ", dpi = 300, center = true, convexity = 3", out="x.dxf"))
    out.append(imp("import-svg-id", "{GEN}/imports/shape.svg", ', id = "r1"', out="x.svg"))
    out.append(imp("import-svg-layer", "{GEN}/imports/shape.svg", ', layer = "nope"', out="x.svg"))
    out.append(imp("import-json", "{GEN}/imports/data.json", out="x.echo"))
    out.append(imp("import-bad-json", "{GEN}/imports/bad.json", out="x.echo"))
    out.append(imp("import-unknown-ext", "{GEN}/imports/heights.dat", out="x.stl"))
    out.append(case("import-json-value", "import", [{
        "argv": ["{OUT}/imp.scad", "-o", "{OUT}/x.echo"], "stdin": None, "env": dict(ENV),
        "write": {"{OUT}/imp.scad": 'd = import("{GEN}/imports/data.json");\necho(d, d.name, d.size, d.flags.on, d["s"], d.missing);\n'}}]))
    # round trips: export with the gold, import the export (fixture) with options
    for fmt, opts in (("stl", ""), ("binstl", ""), ("off", ""), ("obj", ""), ("3mf", ""), ("amf", ""),
                      ("3mf", ", convexity = 4"), ("off", ", center = true")):
        ext = "stl" if fmt.endswith("stl") else fmt
        out.append(case(f"roundtrip-{fmt}{'-opts' if opts else ''}", "import-roundtrip", [
            step(M("multi.scad"), "--export-format", fmt, "-o", f"{{OUT}}/rt.{ext}"),
            {"argv": ["{OUT}/rt.scad", "-o", "{OUT}/rt2.off", "--summary", "geometry", "--summary-file", "-"],
             "stdin": None, "env": dict(ENV), "write": {"{OUT}/rt.scad": f'import("rt.{ext}"{opts});\n'}}]))
    for fmt in ("dxf", "svg"):
        out.append(case(f"roundtrip2d-{fmt}", "import-roundtrip", [
            step(M("ops2d.scad"), "-o", f"{{OUT}}/rt.{fmt}"),
            {"argv": ["{OUT}/rt.scad", "-o", "{OUT}/rt2.svg", "--summary", "all", "--summary-file", "-"],
             "stdin": None, "env": dict(ENV), "write": {"{OUT}/rt.scad": f'import("rt.{fmt}", center = true);\nlinear_extrude(1) import("rt.{fmt}");\n'}}]))

    # --- renders -------------------------------------------------------------------------
    schemes = ["Cornfield", "Metallic", "Sunset", "Starnight", "BeforeDawn", "Nature", "Daylight Gem",
               "Nocturnal Gem", "DeepOcean", "Solarized", "Tomorrow", "Tomorrow Night", "ClearSky",
               "Nord Dark", "Nord Light", "Monotone"]
    for s in schemes:
        for mode in ("--render", "--preview", "--preview=throwntogether"):
            add(f"scheme-{s}-{mode}", "png-colorscheme", step(M("multi.scad"), "--colorscheme", s, mode, "--imgsize", "160,120", "-o", "{OUT}/x.png"))
    views = ["axes", "crosshairs", "edges", "scales", "axes,scales", "axes,crosshairs,edges,scales"]
    for v in views:
        for mode in ("--render", "--preview"):
            add(f"view-{v}-{mode}", "png-view", step(M("solid.scad"), "--view", v, mode, "--imgsize", "200,150", "-o", "{OUT}/x.png"))
    cams = ["0,0,0,55,0,25,140", "10,-5,3,90,0,0,50", "0,0,0,0,0,0,500", "60,40,30,0,0,0", "0,0,80,0,0,0",
            "-30,-30,10,5,5,0", "0,0,0,0,0,0,0"]
    for i, c in enumerate(cams):
        for proj in ("ortho", "perspective", "o", "p"):
            add(f"camera-{i}-{proj}", "png-camera", step(M("solid.scad"), "--camera", c, "--projection", proj, "--imgsize", "160,120", "-o", "{OUT}/x.png"))
        add(f"camera-{i}-viewall", "png-camera", step(M("multi.scad"), "--camera", c, "--viewall", "--autocenter", "--imgsize", "160,120", "-o", "{OUT}/x.png"))
    for sz in ("1,1", "64,512", "1024,64", "333,222"):
        add(f"imgsize-{sz}", "png-size", step(M("solid.scad"), "--imgsize", sz, "--render", "-o", "{OUT}/x.png"))
    for model in ("plate2d.scad", "ops2d.scad", "text_all.scad", "ops3d.scad", "curves.scad", "modules.scad", "empty.scad"):
        for mode in ("--render", "--preview", "--preview=throwntogether"):
            add(f"png-{model}-{mode}", "png-model", step(M(model), mode, "--viewall", "--autocenter", "--imgsize", "240,180", "-o", "{OUT}/x.png"))
        add(f"png-{model}-cgal", "png-model", step(M(model), "--render", "--backend", "cgal", "--viewall", "--autocenter", "--imgsize", "240,180", "-o", "{OUT}/x.png"))
    add("csglimit", "png-model", step(M("ops3d.scad"), "--csglimit", "3", "-o", "{OUT}/x.png"))
    add("csglimit-render", "png-model", step(M("ops3d.scad"), "--csglimit", "3", "--render", "-o", "{OUT}/x.png"))
    add("animate-png", "animate", step(M("anim.scad"), "--animate", "4", "--imgsize", "120,90", "-o", "{OUT}/frame.png"))
    add("animate-echo", "animate", step(M("anim.scad"), "--animate", "3", "-o", "{OUT}/frame.echo"))
    add("animate-stl", "animate", step(M("anim.scad"), "--animate", "3", "-o", "{OUT}/frame.stl"))
    add("animate-shard", "animate", step(M("anim.scad"), "--animate", "6", "--animate-sharding", "2/3", "-o", "{OUT}/frame.echo"))

    # --- language ------------------------------------------------------------------------
    for model in ("values.scad", "builtins_bad.scad", "modules.scad", "warn.scad", "curves.scad", "text_all.scad",
                  "ops3d.scad", "ops2d.scad"):
        for fmt in ("echo", "ast", "csg", "term"):
            add(f"{model}-{fmt}", "lang-" + fmt, step(M(model), "-o", f"{{OUT}}/x.{fmt}"))

    # --- dataset v4: customizer, language messages, command line (gen_cases_more.py) ----------
    gen_cases_more.cases(add, step, M)
    return out


def main():
    gen, path = sys.argv[1], sys.argv[2]
    for sub in ("models", "imports", "params"):
        os.makedirs(f"{gen}/{sub}", exist_ok=True)
    for n, src in MODELS.items():
        open(f"{gen}/models/{n}", "w").write(src.lstrip("\n"))
    for n, src in IMPORTS.items():
        if src is None:
            continue
        mode = "wb" if isinstance(src, bytes) else "w"
        open(f"{gen}/imports/{n}", mode).write(src)
    open(f"{gen}/imports/heights.png", "wb").write(heights_png())
    for n, src in PARAMS.items():
        open(f"{gen}/params/{n}", "w").write(src if isinstance(src, str) else json.dumps(src, indent=1))
    for n, src in gen_cases_more.EXTRA_FILES.items():
        os.makedirs(os.path.dirname(f"{gen}/{n}"), exist_ok=True)
        open(f"{gen}/{n}", "w").write(src)
    cs = cases()
    seen = set()
    with open(path, "w", encoding="utf-8") as f:
        for c in cs:
            if c["group"] in seen:
                continue
            seen.add(c["group"])
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"{len(seen)} generated groups")


if __name__ == "__main__":
    main()
