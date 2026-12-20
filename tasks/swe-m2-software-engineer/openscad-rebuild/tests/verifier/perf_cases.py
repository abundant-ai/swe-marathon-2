"""The performance family's models: large models of the kinds OpenSCAD is used for, each timed
on the gold and on the submission in the same verifier run (perf.py).

Each case: name -> (source, scale, arguments, outputs). `N` in the source is the case's scale
(set so the gold takes seconds, not milliseconds, on the verifier's 16 CPUs). {OUT} is the
run's output folder, {IN} the folder of generated inputs (inputs()).
"""
import math
import struct

STL = ["--export-format", "binstl", "-o", "{OUT}/x.stl"]  # binary: the time is the geometry's, not the text's

CASES = {
    # --- 3D booleans ----------------------------------------------------------------------
    "spheres-union": ("""
N = {n};
union() for (i = [0:N - 1]) {{
  a = i * 137.5; r = 2 + 0.25 * sqrt(i);
  translate([r * cos(a) * 3, r * sin(a) * 3, i * 0.6]) sphere(r = 2.4, $fn = 48);
}}
""", 320, STL, ["x.stl"]),
    "plate-holes": ("""
N = {n};
difference() {{
  translate([-1, -1, 0]) cube([N * 4 + 2, N * 4 + 2, 3]);
  for (x = [0:N - 1], y = [0:N - 1]) translate([x * 4 + 2, y * 4 + 2, -1]) cylinder(h = 5, r = 1.3, $fn = 32);
}}
""", 50, STL, ["x.stl"]),
    "cube-carved": ("""
N = {n};
difference() {{
  cube(60, center = true);
  for (i = [0:N - 1]) rotate([i * 37, i * 61, i * 13]) translate([i % 7 * 6 - 18, 0, 0])
    cube([4, 4, 90], center = true);
}}
""", 300, STL, ["x.stl"]),
    "spheres-intersection": ("""
N = {n};
intersection() {{
  sphere(r = 20, $fn = N);
  translate([8, 0, 0]) sphere(r = 20, $fn = N);
  rotate([90, 0, 0]) cylinder(h = 60, r = 14, center = true, $fn = N);
  rotate([0, 90, 0]) cylinder(h = 60, r = 15, center = true, $fn = N);
}}
""", 600, STL, ["x.stl"]),
    "lattice": ("""
N = {n};
union() for (x = [0:N - 1], y = [0:N - 1], z = [0:N - 1]) translate([x, y, z] * 10) {{
  cube(3, center = true);
  if (x < N - 1) translate([5, 0, 0]) cube([10, 1, 1], center = true);
  if (y < N - 1) translate([0, 5, 0]) cube([1, 10, 1], center = true);
  if (z < N - 1) translate([0, 0, 5]) cube([1, 1, 10], center = true);
}}
""", 15, STL, ["x.stl"]),
    "tree-recursive": ("""
N = {n};
module branch(d, l) {{
  cylinder(h = l, r1 = d / 6, r2 = d / 9, $fn = 16);
  if (d > 0) translate([0, 0, l]) for (k = [0:2]) rotate([0, 0, k * 120 + d * 20]) rotate([35, 0, 0])
    branch(d - 1, l * 0.72);
}}
branch(N, 30);
""", 8, STL, ["x.stl"]),
    "gear-stack": ("""
N = {n};
module gear(t, r) linear_extrude(4) difference() {{
  circle(r, $fn = t * 4);
  for (i = [0:t - 1]) rotate(i * 360 / t) translate([r, 0]) circle(r * 0.08, $fn = 12);
}}
for (k = [0:N - 1]) translate([k % 5 * 50, floor(k / 5) * 50, 0]) difference() {{
  gear(40 + k, 22);
  cylinder(h = 20, r = 4, center = true, $fn = 64);
}}
""", 300, STL, ["x.stl"]),
    # --- Minkowski and hull -----------------------------------------------------------------
    "minkowski-rounded": ("""
N = {n};
minkowski() {{
  difference() {{
    cube([40, 30, 20], center = true);
    for (i = [-1:1]) translate([i * 12, 0, 0]) cylinder(h = 30, r = 4, center = true, $fn = 24);
  }}
  sphere(r = 2, $fn = N);
}}
""", 96, STL, ["x.stl"]),
    "minkowski-nonconvex": ("""
N = {n};
minkowski() {{
  linear_extrude(10) polygon([for (i = [0:N - 1]) let (a = i * 360 / N, r = i % 2 ? 20 : 9) [r * cos(a), r * sin(a)]]);
  rotate([30, 20, 0]) cylinder(h = 3, r = 2, $fn = 16);
}}
""", 240, STL, ["x.stl"]),
    "hull-points": ("""
N = {n};
pts = rands(-50, 50, N * 3, 42);
hull() for (i = [0:N - 1]) translate([pts[3 * i], pts[3 * i + 1], pts[3 * i + 2]]) sphere(r = 2, $fn = 12);
""", 8000, STL, ["x.stl"]),
    "hull-chain": ("""
N = {n};
for (i = [0:N - 2]) hull() {{
  translate([i * 3, 10 * sin(i * 20), 5 * cos(i * 13)]) sphere(r = 2, $fn = 32);
  translate([(i + 1) * 3, 10 * sin((i + 1) * 20), 5 * cos((i + 1) * 13)]) sphere(r = 2, $fn = 32);
}}
""", 600, STL, ["x.stl"]),
    # --- extrusions ---------------------------------------------------------------------------
    "rotate-extrude": ("""
N = {n};
difference() {{
  rotate_extrude($fn = N) polygon(concat([[2, -20]], [for (i = [0:800]) [12 + 4 * sin(i * 2.25) + i * 0.005, -20 + i * 0.05]], [[2, 20]]));
  for (k = [0:N / 10 - 1]) rotate([0, 0, k * 3600 / N]) translate([14, 0, 0]) rotate([0, 90, 0]) cylinder(h = 10, r = 1.5, center = true, $fn = 16);
}}
""", 360, STL, ["x.stl"]),
    "linear-extrude-twist": ("""
N = {n};
linear_extrude(height = 80, twist = 720, slices = N, scale = 0.4)
  polygon([for (i = [0:79]) let (a = i * 360 / 80, r = 20 + (i % 2) * 8) [r * cos(a), r * sin(a)]]);
""", 2400, STL, ["x.stl"]),
    "text-extrude": ("""
N = {n};
lines = ["The quick brown fox jumps over the lazy dog", "PACK MY BOX WITH FIVE DOZEN LIQUOR JUGS",
         "0123456789 !@#$%^&*() {{}}[] <> ?/ |\\\\ ~", "Sphinx of black quartz, judge my vow"];
linear_extrude(3) for (k = [0:N - 1]) translate([0, -k * 14]) text(lines[k % 4], size = 10, font = "Liberation Serif", $fn = 32);
""", 160, STL, ["x.stl"]),
    "polyhedron-torus": ("""
N = {n};
pts = [for (i = [0:N - 1], j = [0:N / 2 - 1]) let (a = i * 360 / N, b = j * 720 / N)
  [(30 + 10 * cos(b)) * cos(a), (30 + 10 * cos(b)) * sin(a), 10 * sin(b)]];
M = N / 2;
faces = [for (i = [0:N - 1], j = [0:M - 1]) let (i2 = (i + 1) % N, j2 = (j + 1) % M)
  [i * M + j, i2 * M + j, i2 * M + j2, i * M + j2]];
difference() {{
  polyhedron(pts, faces);
  for (k = [0:11]) rotate(k * 30) translate([30, 0, 0]) cube([4, 40, 40], center = true);
}}
""", 600, STL, ["x.stl"]),
    "surface-heightmap": ("""
difference() {{
  surface(file = "{{IN}}/heights.dat", center = true, convexity = 5);
  translate([0, 0, 40]) sphere(r = 30, $fn = 64);
}}
""", 0, STL, ["x.stl"]),
    "import-mesh": ("""
N = {n};
difference() {{
  import("{{IN}}/blob.stl");
  for (i = [0:N - 1]) rotate([0, 0, i * 360 / N]) translate([25, 0, 0]) cylinder(h = 100, r = 3, center = true, $fn = 32);
}}
""", 300, STL, ["x.stl"]),
    # --- 2D -----------------------------------------------------------------------------------
    "circles-union-2d": ("""
N = {n};
for (i = [0:N - 1]) translate([(i * 7.3) % 200, floor(i * 7.3 / 200) * 6]) circle(r = 4 + (i % 5) * 0.5, $fn = 96);
""", 30000, ["-o", "{OUT}/x.svg"], ["x.svg"]),
    "offset-round-2d": ("""
N = {n};
offset(r = 1.2, $fn = 96) offset(delta = -0.6) difference() {{
  square(200, center = true);
  for (i = [0:N - 1]) rotate(i * 7) translate([i * 0.3 % 90, 0]) square([3, 1 + i % 4], center = true);
}}
""", 12000, ["-o", "{OUT}/x.dxf"], ["x.dxf"]),
    "projection-cut": ("""
N = {n};
projection(cut = true) translate([0, 0, -5]) union() for (i = [0:N - 1]) rotate([i * 13, i * 7, i * 29]) cube([60, 2, 30], center = true);
""", 360, ["-o", "{OUT}/x.svg"], ["x.svg"]),
    "projection-shadow": ("""
N = {n};
projection() for (i = [0:N - 1]) translate([i % 10 * 12, floor(i / 10) * 12, 0]) rotate([i * 11, i * 23, 0]) cylinder(h = 10, r = 4, $fn = 40);
""", 1500, ["-o", "{OUT}/x.dxf"], ["x.dxf"]),
    # --- the CGAL backend, colours, images ---------------------------------------------------
    "cgal-difference": ("""
N = {n};
difference() {{
  cube([N * 6, N * 6, 4]);
  for (x = [0:N - 1], y = [0:N - 1]) translate([x * 6 + 3, y * 6 + 3, -1]) cylinder(h = 6, r = 2, $fn = 12);
}}
""", 12, ["--backend", "cgal", "-o", "{OUT}/x.off"], ["x.off"]),
    "colored-3mf": ("""
N = {n};
for (i = [0:N - 1]) color([i % 7 / 7, i % 5 / 5, i % 3 / 3]) translate([i % 15 * 10, floor(i / 15) * 10, 0])
  difference() {{ sphere(r = 5, $fn = 40); cube(6, center = true); }}
""", 400, ["-o", "{OUT}/x.3mf"], ["x.3mf"]),
    "render-png": ("""
N = {n};
difference() {{
  sphere(r = 40, $fn = 96);
  for (i = [0:N - 1]) rotate([i * 47, i * 31, 0]) cylinder(h = 100, r = 3, center = true, $fn = 24);
}}
""", 200, ["--render", "--imgsize", "800,600", "-o", "{OUT}/x.png"], ["x.png"]),
    "preview-png": ("""
N = {n};
difference() {{
  cube([N * 5, N * 5, 5]);
  for (x = [0:N - 1], y = [0:N - 1]) translate([x * 5 + 2.5, y * 5 + 2.5, -1]) cylinder(h = 7, r = 1.8, $fn = 24);
}}
""", 60, ["--preview", "--imgsize", "800,600", "--viewall", "-o", "{OUT}/x.png"], ["x.png"]),
    # --- the language ----------------------------------------------------------------------------
    "lang-comprehensions": ("""
N = {n};
v = [for (i = [0:N - 1]) (i * 7919) % 1000];
function sum(l, i = 0, acc = 0) = i == len(l) ? acc : sum(l, i + 1, acc + l[i]);
function qsort(l) = len(l) <= 1 ? l : let (p = l[floor(len(l) / 2)])
  concat(qsort([for (x = l) if (x < p) x]), [for (x = l) if (x == p) x], qsort([for (x = l) if (x > p) x]));
s = qsort([for (i = [0:N / 10 - 1]) v[i]]);
echo(len(v), sum(v), s[0], s[len(s) - 1], max(v), min(v), str(s[floor(len(s) / 2)]));
m = [for (i = [0:99]) [for (j = [0:99]) (i * j) % 17]];
echo([for (r = m) r * r][7]);
""", 2400000, ["-o", "{OUT}/x.echo"], ["x.echo"]),
    "lang-strings": ("""
N = {n};
function rep(s, n) = n == 0 ? "" : str(s, rep(s, n - 1));
t = [for (i = [0:N - 1]) str("item-", i, ":", chr(65 + i % 26))];
echo(len(t), t[N - 1], len(rep("ab", 2000)), search("item-77:", t), ord(t[5][7]));
o = object(a = 1, b = [for (i = [0:999]) i]);
echo(o.b[999], len([for (k = o) k]));
""", 2000000, ["-o", "{OUT}/x.echo"], ["x.echo"]),
}


def inputs():
    """Generated input files: {name: bytes}."""
    rows = []
    for y in range(320):  # a 320 x 320 height map
        rows.append(" ".join(f"{10 * math.sin(x / 9) * math.cos(y / 13) + 0.02 * x * y % 7:.3f}" for x in range(320)))
    heights = ("\n".join(rows) + "\n").encode()
    # a closed bumpy sphere, binary STL (about 180000 triangles)
    nu, nv = 600, 150

    def p(i, j):
        u, v = 2 * math.pi * (i % nu) / nu, math.pi * j / nv
        r = 40 + 3 * math.sin(7 * u) * math.sin(5 * v)
        return (r * math.sin(v) * math.cos(u), r * math.sin(v) * math.sin(u), r * math.cos(v))
    tris = []
    for i in range(nu):
        for j in range(nv):
            a, b, c, d = p(i, j), p(i + 1, j), p(i + 1, j + 1), p(i, j + 1)
            if j > 0:
                tris.append((a, b, c))
            if j < nv - 1:
                tris.append((a, c, d))
    stl = bytearray(b"perf blob".ljust(80, b" ") + struct.pack("<I", len(tris)))
    for t in tris:
        stl += struct.pack("<12fH", 0, 0, 0, *t[0], *t[1], *t[2], 0)
    return {"heights.dat": heights, "blob.stl": bytes(stl)}


def source(name, scale=None):
    src, n, _, _ = CASES[name]
    return src.lstrip("\n").format(n=n if scale is None else scale)
