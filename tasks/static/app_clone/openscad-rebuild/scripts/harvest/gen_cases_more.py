"""Dataset v4's added cases: the families OpenSCAD's own suite covers least and a strong first
attempt (Opus 5.5, trial 116) scored lowest on: the customizer, the language's messages, and the
command line. Imported by gen_cases.py; same schema. Left out after the harvest: runs that start the
GUI (no input or no -o) and runs on which the gold hangs or aborts (a negative --imgsize or
--animate, a folder as input, the Unicode set exported to .param).
"""

MODELS = {
    # every customizer widget and the comment forms that make one
    "cz_widgets.scad": """
// Box generator
/* [Dimensions] */
// Outer width in mm
width = 40; // [10:1:120]
// Depth (no step: a slider over the range)
depth = 30; // [10:80]
// A spin box with a step
height = 12.5; // 0.5
// Numbers to choose from
wall = 2; // [1, 1.5, 2, 3]
// Labelled numbers
lid = 0; // [0:None, 1:Flat, 2:Snap]
/* [Text] */
label = "BOX"; // 8
style = "plain"; // [plain, bold:Bold face, "outline"]
font_name = "Liberation Sans"; // [Liberation Sans, Liberation Serif:Serif]
/* [Switches] */
// Hollow inside?
hollow = true;
rounded = false; // A comment that is not a widget
/* [Vectors] */
size = [10, 20, 30]; // [0:100]
offset2 = [1.5, -2]; // [-10:0.5:10]
quad = [1, 2, 3, 4];
five = [1, 2, 3, 4, 5];
mixed = [1, "a"];
/* [Odd ones] */
neg = -5; // [-10:10]
tiny = 0.001; // [0:0.0005:0.01]
big = 1e6;
expr = 2 * 3; // [1:10]
ref = width / 2;
s_empty = "";
b_str = "true"; // [true, false]
/* [Hidden] */
hidden_one = 99;
/* [Global] */
global_one = 7;
module part() { cube([width, depth, height]); }
after_module = 3; // [1:5]
echo(width, depth, height, wall, lid, label, style, font_name, hollow, rounded, size, offset2, quad,
     five, mixed, neg, tiny, big, expr, ref, s_empty, b_str, hidden_one, global_one, after_module);
part();
""",
    # parameters whose description and group comments are unusual
    "cz_comments.scad": """
/* [First group] */
/* not a group comment */
// description one
// description two (only the last line counts)
a = 1; // [0:5]

/*[No spaces]*/
b = 2;
/* [  Padded  ] */
c = 3;
/* [Unicode ünïcödé ☠] */
// Ünïcödé description
d = "é"; // [é, ü:U umlaut]
// [Not a group]
e = 5;
f = 6; /* [1:10] */
g = 7; // [1:10] trailing words
h = 8; //[1:3:10]
i = [1, 2]; // [1, 2, 3]
j = true; // [true, false]
k = 0.5; // [0:0.25]
l = 3; // [10:1]
m = "x"; // 0
n = 4; // [a, b, c]
echo(a, b, c, d, e, f, g, h, i, j, k, l, m, n);
cube(a);
""",
    # parameters overridden later, included and used
    "cz_scoping.scad": """
include <cz_lib.scad>
// own width
width = 10; // [1:20]
height = width * 2;
depth = 5; // [1:10]
depth = 6;
echo(width = width, height = height, depth = depth, lib_param = lib_param);
if (true) { inner = 1; }
function f(x) = x + width;
echo(f(1));
""",
    "cz_lib.scad": """
// from the library
lib_param = 4; // [1:8]
""",
    # the language: every kind of message the evaluator prints
    "msg_modules.scad": """
cube("a");
cube([1, 2]);
cube(-1);
cube([1, -2, 3]);
sphere([1, 2]);
sphere(r = -1);
sphere(d = "x");
cylinder(h = -1, r = 1);
cylinder(h = 1, r1 = -1, r2 = 2);
cylinder(h = 1, r = 1, d = 2);
cylinder(1, 2, 3, 4, 5);
square([1, 2, 3]);
square("x");
circle(r = [1]);
circle(r = 0);
polygon("x");
polygon([[0, 0], [1, 0], [0, 1]], [[0, 1, 5]]);
polygon([[0, 0], [1, 0]]);
polygon(points = [[0, 0], [1, 0], [0, 1]], paths = "a");
polyhedron([[0, 0, 0]], [[0, 1, 2]]);
polyhedron(points = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], faces = [[0, 1], [0, 1, 2, 3]]);
polyhedron(points = "x", faces = []);
polyhedron(points = [[0, 0, 0], [1, 0, 0], [0, 1, 0]], triangles = [[0, 1, 2]]);
""",
    "msg_transforms.scad": """
translate([1]) cube(1);
translate("x") cube(1);
translate([1, 2, 3, 4]) cube(1);
rotate("x") cube(1);
rotate(a = 30, v = [0, 0, 0]) cube(1);
rotate([1, 2]) cube(1);
scale(0) cube(1);
scale([1, 0, 1]) cube(1);
scale("x") cube(1);
mirror([0, 0, 0]) cube(1);
mirror("x") cube(1);
multmatrix("x") cube(1);
multmatrix([[1, 0], [0, 1]]) cube(1);
multmatrix([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 2]]) cube(1);
resize([-1, 2, 3]) cube(1);
resize("x") cube(1);
resize([2, 0, 0], auto = [true]) cube(1);
color("nosuchcolour") cube(1);
color("#12") cube(1);
color("#11223344") cube(1);
color([1, 0]) cube(1);
color("red", 2) cube(1);
color(c = "blue", alpha = -1) cube(1);
color(undef) cube(1);
offset(r = 1, delta = 1) square(1);
offset() square(1);
offset(r = "a") square(1);
offset(delta = 1, chamfer = "yes") square(1);
""",
    "msg_extrude.scad": """
linear_extrude(height = -1) square(1);
linear_extrude(height = 0) square(1);
linear_extrude(height = 1, slices = -3) square(1);
linear_extrude(height = 1, twist = "x") square(1);
linear_extrude(height = 1, scale = -1) square(1);
linear_extrude(height = 1, scale = [1, 2, 3]) square(1);
linear_extrude(1, center = "yes") square(1);
linear_extrude(1) cube(1);
linear_extrude(1);
rotate_extrude() translate([-1, 0]) square(2);
rotate_extrude(angle = 0) translate([1, 0]) square(1);
rotate_extrude(angle = 400) translate([1, 0]) square(1);
rotate_extrude(angle = -90, $fn = 8) translate([1, 0]) square(1);
rotate_extrude(start = 45, angle = 90, $fn = 8) translate([1, 0]) square(1);
rotate_extrude() cube(1);
projection() square(1);
projection(cut = "x") cube(1);
hull();
minkowski() cube(1);
minkowski() { square(1); cube(1); }
hull() { square(1); cube(1); }
union() { square(1); cube(1); }
difference() { cube(2); square(1); }
render(convexity = -1) cube(1);
surface(file = "nosuchfile.dat");
surface(file = 5);
import("nosuchfile.stl");
import(5);
import();
text();
text("x", size = 0);
text("x", size = -1);
text("x", halign = "middle", valign = "middle");
text("x", direction = "up");
text("x", spacing = -1);
text(["a", "b"]);
""",
    "msg_language.scad": """
a = 1;
a = 2;
b = c + 1;
function f(x, y = 2) = x + y;
echo(f());
echo(f(1, 2, 3));
echo(f(1, x = 2));
echo(f(z = 1));
echo(f(y = 1, y = 2));
module m(x) { echo(x = x); }
m(1, 2);
m(x = 1, x = 2);
m(y = 1);
undefined_module();
echo(undefined_function(1));
echo(1 + "a", [1] + "a", "a" * 2, -"a", !undef, [1, 2] * "x", undef + 1, true * true);
echo([1, 2] * [1, 2, 3], [[1, 2]] * [1, 2, 3], [1, 2, 3] / 0, 1 / [1, 2]);
echo([1, 2, 3][3], [1, 2, 3][-1], "abc"[5], undef[0], 5[0], true[1], [1, 2]["x"]);
echo(len(), len(1, 2), str(), chr(), ord(), concat(1, 2), max([]), min([1, "a"]));
echo([for (i = [0:0:3]) i]);
echo([for (i = [3:1:0]) i]);
echo([for (i = [0:1:1e10]) i][0]);
echo(let (x = 1, x = 2) x);
echo(each [1, 2]);
x = [for (i = 1) i];
y = [for (i = "ab") i];
z = [for (i = undef) i];
echo(x, y, z);
echo(is_undef(nope), $nope, $fn, $fa, $fs, $children);
$special = 5;
echo($special);
echo(version()[0] > 2000, version_num() > 20000000);
echo(assert(1 == 1), "after assert");
""",
    "msg_trace.scad": """
function inner(x) = assert(x > 0, str("x must be positive, got ", x)) x;
function middle(x) = inner(x - 1);
function outer(x) = middle(x - 1);
module mod_a(n) { mod_b(n); }
module mod_b(n) { echo(outer(n)); }
mod_a(5);
mod_a(1);
""",
    "msg_recursion.scad": """
function deep(n) = n == 0 ? 0 : 1 + deep(n - 1);
echo(deep(1000));
echo(deep(100000));
function tail(n, acc = 0) = n == 0 ? acc : tail(n - 1, acc + 1);
echo(tail(1000000));
module mrec(n) { if (n > 0) mrec(n - 1); else echo("bottom"); }
mrec(500);
mrec(1000000);
""",
    "msg_deprecated.scad": """
assign(a = 1) cube(a);
child();
module m() { child(0); }
m() cube(1);
import_stl("x.stl");
import_off("x.off");
import_dxf("x.dxf");
dxf_linear_extrude(file = "x.dxf");
dxf_rotate_extrude(file = "x.dxf");
echo(dxf_dim(file = "x.dxf"), dxf_cross(file = "x.dxf"));
rotate_extrude() translate([2, 0]) square(1);
linear_extrude(file = "x.dxf", height = 1);
""",
    "msg_numbers.scad": """
echo(0.1, 1e-7, 1e-6, 123456, 1234567, 12345678901, 1e21, 1e22, 123456.789, 0.000123456789);
echo(-0, -0.0, 1/3, 2/3, 1e-300 * 1e-300, 1.5e308 * 10, 0/0 == 0/0, -(0/0));
echo(3.14159265358979, 2.718281828459045, 1.0000001, 0.99999999, 100000000000000000000);
echo(str(0.1 + 0.2), str(1e100), str(-1e-100), str(1/0), str(1/7));
echo(0x10, 0b101, 1_000);
echo(7 | 2, 6 & 3, ~5, 1 << 4, 256 >> 2, 1.5 | 1, -1 >> 1);
echo(5 % 3, -5 % 3, 5 % -3, 5.5 % 2, 2 ^ -1, 0 ^ 0, (-1) ^ 0.5);
echo([1, 2, 3] == [1, 2, 3.0], "abc" == "abc", undef == false, 0 == false, [] == [], "" == []);
echo(1 < "a", "b" > "a", [1, 2] < [1, 3], true < 2, undef < 1);
""",
    "msg_strings.scad": """
echo("tab\\there", "nl\\nhere", "quote\\"", "back\\\\slash", "\\x41\\x7f", "\\u00e9\\u2603", "\\U01F600");
echo("bad \\q escape", "\\x80", "\\u12", "\\U110000");
echo(str("a", 1, [1, "b"], undef, true, 1.5), chr(9731), chr(0), chr(65, [66, 67], "x"), ord("☃"));
echo(len("☃é"), "☃é"[0], "abc"[1], [for (c = "héllo") c], search("l", "héllo", 0));
echo(str("x", 1/3), str(1e-5), str([1.0, 2.50]), str("a" , "b"));
echo(is_string(""), is_string(str()), "" == str(), "a" < "b", "B" < "a");
""",
    "msg_objects.scad": """
o = object(a = 1, b = "two", c = [3]);
echo(o, o.a, o["b"], o.c[0], o.missing, o["missing"]);
p = object(o, b = 2, d = 4);
echo(p, [for (k = p) k], [for (k = p) p[k]], len(p), is_object(p));
q = object([["x", 1], ["y", 2]]);
echo(q, q.x);
echo(object(1), object("a"), object(o, 5));
echo(o == object(a = 1, b = "two", c = [3]), o == p);
f = function(o) o.a + 1;
echo(f(o), f(object(a = 41)));
""",
    "msg_functions.scad": """
add = function(a, b) a + b;
mul = function(a, b = 2) a * b;
compose = function(f, g) function(x) f(g(x));
inc = function(x) x + 1;
echo(add(1, 2), mul(3), compose(inc, inc)(1), add, mul(a = 4, b = 5));
echo([for (f = [add, mul]) f(2, 3)]);
fact = function(n) n <= 1 ? 1 : n * fact(n - 1);
echo(fact(10));
echo(add(1), add(1, 2, 3), add(c = 1));
echo(undef_fn(1), 5(1), "x"(1));
adder = function(n) function(x) x + n;
echo(adder(5)(10), [for (n = [1:3]) adder(n)(0)]);
let (k = function(x) x * x) echo(k(9));
echo(is_function(add), is_function(5), str(add));
""",
    "msg_comprehensions.scad": """
echo([for (i = [0:4]) if (i % 2) i else -i]);
echo([for (i = [0:2]) let (j = i * i) each [i, j]]);
echo([for (i = [0:2], j = [i:2]) [i, j]]);
echo([for (a = 0, b = 1; a < 50; t = a, a = b, b = t + b) a]);
echo([for (i = [0:3]) for (j = [0:i]) if (j == i) j]);
echo([if (true) 1], [if (false) 1], [if (true) 1 else 2], [each []]);
echo([for (i = [1, 2]) i, 5, each [6, 7]]);
echo([for (i = [0:1]) [for (j = [0:1]) i * 2 + j]]);
echo([for (s = ["a", "bc"]) each s]);
echo([for (x = [0:1:3]) x], [for (x = [3:-1:0]) x], [for (x = [0:0.25:1]) x]);
echo(len([for (i = [0:99999]) i]));
echo([for (a = 0; a < 3; a = a + 1) let (b = a * 2) b]);
""",
    "msg_specials.scad": """
echo($fn, $fa, $fs, $t, $preview, $vpr, $vpt, $vpd, $vpf, $children);
module show() echo(fn = $fn, children = $children, parents = $parent_modules, pm0 = parent_module(0), pm1 = parent_module(1));
module outer() { $fn = 7; show(); children(); }
outer() show();
outer($fn = 11) { show(); show(); }
$fn = 3;
show();
module dyn() echo(dyn_var = $dyn_var);
module set() { $dyn_var = "set"; dyn(); }
set();
dyn();
echo(parent_module(5));
for ($i = [1:2]) echo($i);
let ($fs = 0.1) echo($fs);
""",
    "msg_includes.scad": """
include <lib_vars.scad>
use <lib_funcs.scad>
use <lib_missing.scad>
include <lib_missing2.scad>
echo(lib_var, lib_fun(2), lib_used_var);
lib_mod();
echo(lib_var2);
""",
    "lib_vars.scad": """
lib_var = "from include";
lib_var2 = lib_var;
cube(1);
""",
    "lib_funcs.scad": """
lib_used_var = "not visible through use";
function lib_fun(x) = x * 10 + inner_helper();
function inner_helper() = lib_used_var == undef ? -1 : 1;
module lib_mod() echo("lib_mod", lib_used_var);
echo("top level of a used file does not run");
sphere(1);
""",
    "msg_unicode.scad": """
größe = 5;
λ = function(x) x * 2;
echo(größe, λ(größe), "日本語", len("日本語"));
module 箱(s) cube(s);
箱(größe);
echo(ord("é"), chr(233), str("ü", 1));
""",
    "msg_syntax1.scad": "cube(1)\nsphere(2);\n",
    "msg_syntax2.scad": "x = [1, 2;\n",
    "msg_syntax3.scad": "module m( { }\n",
    "msg_syntax4.scad": "echo(\"unterminated);\n",
    "msg_syntax5.scad": "/* unterminated comment\ncube(1);\n",
    "msg_syntax6.scad": "function f(x) = ;\n",
    "msg_syntax7.scad": "a = 1 +* 2;\n",
    "msg_syntax8.scad": "for (i = [0:3) cube(i);\n",
    "msg_syntax9.scad": "cube(1);\n}\n",
    "msg_syntax10.scad": "x = 1;\ninclude <\ncube(x);\n",
    "msg_lexer.scad": "a = 1.2.3;\nb = 0x;\nc = 1e;\nd = @;\necho(a, b, c);\n",
    "msg_geometry.scad": """
polyhedron(points = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], faces = [[0, 1, 2], [0, 1, 3]]);
translate([3, 0, 0]) polyhedron(points = [[0, 0, 0], [2, 0, 0], [0, 2, 0], [0, 0, 2]], faces = [[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3], [0, 1, 2]]);
translate([6, 0, 0]) polyhedron(points = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0.5, 0.5, 1]], faces = [[0, 1, 2, 3], [0, 4, 1], [1, 4, 2], [2, 4, 3], [3, 4, 0]]);
translate([9, 0, 0]) cube(0);
translate([12, 0, 0]) scale([1, 1, 0]) cube(1);
translate([15, 0, 0]) difference() { cube(1); cube(1); }
translate([18, 0, 0]) intersection() { cube(1); translate([5, 0, 0]) cube(1); }
translate([21, 0, 0]) linear_extrude(1) polygon([[0, 0], [1, 1], [1, 0], [0, 1]]);
translate([24, 0, 0]) minkowski() { cube(1); cube(0); }
""",
}

PARAMS = {
    "cz_sets.json": {"fileFormatVersion": "1", "parameterSets": {
        "all_types": {"width": "55", "depth": "33", "height": "7.5", "wall": "3", "lid": "2", "label": "TRAY",
                      "style": "bold", "font_name": "Liberation Serif", "hollow": "false", "rounded": "true",
                      "size": "[1, 2, 3]", "offset2": "[0.5, 0.5]", "quad": "[4, 3, 2, 1]", "five": "[5, 4, 3, 2, 1]",
                      "neg": "-10", "tiny": "0.005", "big": "2e6", "expr": "9", "s_empty": "now set",
                      "b_str": "false", "hidden_one": "1", "global_one": "8", "after_module": "5"},
        "numbers_not_strings": {"width": 60, "hollow": False, "size": [4, 5, 6], "label": 12},
        "out_of_range": {"width": "500", "depth": "-5", "wall": "7", "lid": "9", "style": "nope", "neg": "100"},
        "wrong_types": {"width": "wide", "hollow": "maybe", "size": "[1, 2]", "offset2": "x", "label": "[1, 2]",
                        "quad": "[1, 2, 3]", "height": "true"},
        "expressions": {"width": "10 + 5", "size": "[1+1, 2*2, 3]", "label": "str(1, 2)", "neg": "-(3)"},
        "unknown_keys": {"nonexistent": "1", "WIDTH": "99", " width": "98"},
        "unicode": {"label": "ÄÖÜ☃", "style": "outline"},
        "empty_strings": {"width": "", "label": "", "size": ""},
        "nulls": {"width": None, "label": None},
        "partial": {"depth": "11"},
    }},
    "cz_sets_v2.json": {"fileFormatVersion": "2", "parameterSets": {"a": {"width": "21"}}},
    "cz_sets_noformat.json": {"parameterSets": {"a": {"width": "22"}}},
    "cz_sets_noparams.json": {"fileFormatVersion": "1"},
    "cz_sets_list.json": {"fileFormatVersion": "1", "parameterSets": [{"width": "23"}]},
    "cz_sets_nested.json": {"fileFormatVersion": "1", "parameterSets": {"a": {"width": {"value": "24"}}}},
    "cz_sets_empty.json": "",
    "cz_sets_comments.json": {"fileFormatVersion": "1", "parameterSets": {
        "c1": {"a": "4", "b": "9", "d": "ü", "g": "10", "h": "1", "i": "[3, 3]", "j": "false", "k": "0.75",
               "l": "5", "m": "y", "n": "c"}}},
    "cz_sets_scoping.json": {"fileFormatVersion": "1", "parameterSets": {
        "s": {"width": "3", "height": "100", "depth": "9", "lib_param": "8"}}},
}

ENV = None  # set by gen_cases.cases()


def cases(add, step, M):
    """Adds the cases through gen_cases' helpers."""
    # --- customizer: parameter export (what the customizer reads from a model) ---------------
    for model in ("cz_widgets.scad", "cz_comments.scad", "cz_scoping.scad", "customizer.scad", "values.scad",
                  "empty.scad", "msg_unicode.scad"):
        add(f"param-{model}", "customizer-param", step(M(model), "-o", "{OUT}/x.param"))
        add(f"param-stdout-{model}", "customizer-param", step(M(model), "--export-format", "param", "-o", "-"))
    # --- customizer: parameter sets applied ---------------------------------------------------
    sets = ("all_types", "numbers_not_strings", "out_of_range", "wrong_types", "expressions", "unknown_keys",
            "unicode", "empty_strings", "nulls", "partial", "no_such_set")
    for s in sets:
        for fmt in ("echo", "ast", "csg"):
            add(f"cz-{s}-{fmt}", "customizer-sets",
                step(M("cz_widgets.scad"), "-p", "{GEN}/params/cz_sets.json", "-P", s, "-o", f"{{OUT}}/x.{fmt}"))
        if s != "unicode":  # the gold aborts (SIGABRT) on this one
            add(f"cz-{s}-param", "customizer-sets",
                step(M("cz_widgets.scad"), "-p", "{GEN}/params/cz_sets.json", "-P", s, "-o", "{OUT}/x.param"))
    for f in ("cz_sets_v2.json", "cz_sets_noformat.json", "cz_sets_noparams.json", "cz_sets_list.json",
              "cz_sets_nested.json", "cz_sets_empty.json"):
        add(f"cz-file-{f}", "customizer-sets",
            step(M("cz_widgets.scad"), "-p", f"{{GEN}}/params/{f}", "-P", "a", "-o", "{OUT}/x.echo"))
    add("cz-comments-set", "customizer-sets",
        step(M("cz_comments.scad"), "-p", "{GEN}/params/cz_sets_comments.json", "-P", "c1", "-o", "{OUT}/x.echo"))
    add("cz-scoping-set", "customizer-sets",
        step(M("cz_scoping.scad"), "-p", "{GEN}/params/cz_sets_scoping.json", "-P", "s", "-o", "{OUT}/x.echo"))
    add("cz-scoping-set-ast", "customizer-sets",
        step(M("cz_scoping.scad"), "-p", "{GEN}/params/cz_sets_scoping.json", "-P", "s", "-o", "{OUT}/x.ast"))
    add("cz-P-without-p", "customizer-sets", step(M("cz_widgets.scad"), "-P", "all_types", "-o", "{OUT}/x.echo"))
    add("cz-two-P", "customizer-sets", step(M("cz_widgets.scad"), "-p", "{GEN}/params/cz_sets.json", "-P", "partial",
                                            "-P", "unicode", "-o", "{OUT}/x.echo"))
    add("cz-set-and-D", "customizer-sets", step(M("cz_widgets.scad"), "-p", "{GEN}/params/cz_sets.json", "-P",
                                                "all_types", "-D", "width=1", "-D", "label=\"D\"", "-o", "{OUT}/x.echo"))
    add("cz-set-stl", "customizer-sets", step(M("cz_widgets.scad"), "-p", "{GEN}/params/cz_sets.json", "-P",
                                              "all_types", "-o", "{OUT}/x.stl"))
    add("cz-set-summary", "customizer-sets", step(M("cz_widgets.scad"), "-p", "{GEN}/params/cz_sets.json", "-P",
                                                  "partial", "--summary", "all", "--summary-file", "-", "-o", "{OUT}/x.off"))
    for v in ("true", "false"):
        add(f"cz-check-{v}", "customizer-sets", step(M("cz_widgets.scad"), "-p", "{GEN}/params/cz_sets.json", "-P",
                                                     "out_of_range", "--check-parameters", v,
                                                     "--check-parameter-ranges", v, "-o", "{OUT}/x.echo"))
    for fmt in ("echo", "ast", "csg"):
        add(f"cz-widgets-{fmt}", "customizer-sets", step(M("cz_widgets.scad"), "-o", f"{{OUT}}/x.{fmt}"))
        add(f"cz-comments-{fmt}", "customizer-sets", step(M("cz_comments.scad"), "-o", f"{{OUT}}/x.{fmt}"))

    # --- the language's messages: echo, then the AST and CSG trees of the same model ---------
    for model in ("msg_modules.scad", "msg_transforms.scad", "msg_extrude.scad", "msg_language.scad",
                  "msg_trace.scad", "msg_recursion.scad", "msg_deprecated.scad", "msg_numbers.scad",
                  "msg_strings.scad", "msg_objects.scad", "msg_functions.scad", "msg_comprehensions.scad",
                  "msg_specials.scad", "msg_includes.scad", "msg_unicode.scad", "msg_geometry.scad"):
        add(f"{model}-echo", "lang-messages", step(M(model), "-o", "{OUT}/x.echo"))
        add(f"{model}-ast", "lang-messages", step(M(model), "-o", "{OUT}/x.ast"))
        add(f"{model}-csg", "lang-messages", step(M(model), "-o", "{OUT}/x.csg"))
    for model in ("msg_modules.scad", "msg_transforms.scad", "msg_extrude.scad", "msg_geometry.scad"):
        add(f"{model}-stl", "lang-messages", step(M(model), "-o", "{OUT}/x.stl"))
        add(f"{model}-cgal", "lang-messages", step(M(model), "--backend", "cgal", "-o", "{OUT}/x.off"))
        add(f"{model}-hard", "lang-messages", step(M(model), "--hardwarnings", "-o", "{OUT}/x.stl"))
    for i in range(1, 11):
        for fmt in ("echo", "ast"):
            add(f"syntax{i}-{fmt}", "lang-syntax", step(M(f"msg_syntax{i}.scad"), "-o", f"{{OUT}}/x.{fmt}"))
    add("lexer-echo", "lang-syntax", step(M("msg_lexer.scad"), "-o", "{OUT}/x.echo"))
    for depth in ("0", "2", "12"):
        add(f"trace-depth-{depth}", "lang-messages",
            step(M("msg_trace.scad"), "--trace-depth", depth, "-o", "{OUT}/x.echo"))
        add(f"trace-params-{depth}", "lang-messages",
            step(M("msg_trace.scad"), "--trace-depth", depth, "--trace-usermodule-parameters", "false", "-o", "{OUT}/x.echo"))
    add("lang-stdin-include", "lang-messages",
        step("-", "-o", "{OUT}/x.echo", stdin=M("msg_includes.scad")))
    add("lang-openscadpath", "lang-messages",
        step(M("msg_includes.scad"), "-o", "{OUT}/x.echo", env={"OPENSCADPATH": "{GEN}/models:{DATA}/libraries"}))

    # --- the command line ----------------------------------------------------------------------
    defines = ["a=\"two words\"", "a=\"q\\\"uote\"", "$fn=5", "a=[1:3]", "a=[for (i=[0:2]) i*i]", "a=b",
               "nosuch=1", "a=1 // comment", "a=1;", "a = 7", " a=8", "a=(1)", "a=-1", "a=1e3", "a=0x10",
               "a=true?1:2", "a=let(x=2) x*x", "a=undef_var", "a=\"\\u263A\"", "f=function(x) x*3",
               "a=[1,2", "=1", "a", "a==1", "a=1,b=2", "$t=0.5", "a=$t", "e=[[1],[2]]", "b=str(\"x\",1)"]
    for i, d in enumerate(defines):
        add(f"define2-{i}", "defines-more", step(M("defines.scad"), "-D", d, "-o", "{OUT}/x.echo"))
    add("define2-order", "defines-more", step(M("defines.scad"), "-D", "a=b", "-D", "b=\"later\"", "-o", "{OUT}/x.echo"))
    add("define2-ast", "defines-more", step(M("defines.scad"), "-D", "a=5", "-D", "c=[9]", "-o", "{OUT}/x.ast"))
    add("define2-csg", "defines-more", step(M("defines.scad"), "-D", "a=3", "-o", "{OUT}/x.csg"))
    add("define2-stl", "defines-more", step(M("defines.scad"), "-D", "a=3", "-o", "{OUT}/x.stl"))
    add("define2-module", "defines-more", step(M("msg_specials.scad"), "-D", "$fn=9", "-o", "{OUT}/x.echo"))

    cli = [
        ("o-upper-ext", (M("solid.scad"), "-o", "{OUT}/X.STL")),
        ("o-upper-png", (M("solid.scad"), "-o", "{OUT}/X.PNG")),
        ("o-missing-dir", (M("solid.scad"), "-o", "{OUT}/nodir/x.stl")),
        ("o-twice-same", (M("solid.scad"), "-o", "{OUT}/x.stl", "-o", "{OUT}/x.stl")),
        ("o-format-mismatch", (M("solid.scad"), "--export-format", "off", "-o", "{OUT}/x.stl")),
        ("o-format-asciistl", (M("solid.scad"), "--export-format", "asciistl", "-o", "{OUT}/x.out")),
        ("o-stdout-off", (M("solid.scad"), "--export-format", "off", "-o", "-")),
        ("o-stdout-obj", (M("solid.scad"), "--export-format", "obj", "-o", "-")),
        ("o-stdout-svg", (M("plate2d.scad"), "--export-format", "svg", "-o", "-")),
        ("o-stdout-dxf", (M("plate2d.scad"), "--export-format", "dxf", "-o", "-")),
        ("o-stdout-ast", (M("modules.scad"), "--export-format", "ast", "-o", "-")),
        ("o-stdout-term", (M("modules.scad"), "--export-format", "term", "-o", "-")),
        ("o-stdout-noformat", (M("solid.scad"), "-o", "-")),
        ("only-o", ("-o", "{OUT}/x.stl")),
        ("o-no-value", (M("solid.scad"), "-o")),
        ("D-no-value", (M("solid.scad"), "-o", "{OUT}/x.echo", "-D")),
        ("unknown-short", (M("solid.scad"), "-z", "-o", "{OUT}/x.stl")),
        ("equals-form", (M("solid.scad"), "--export-format=off", "--o={OUT}/x.off")),
        ("render-cgal", (M("solid.scad"), "--render=cgal", "-o", "{OUT}/x.png")),
        ("render-force", (M("solid.scad"), "--render=force", "-o", "{OUT}/x.png")),
        ("preview-tt-stl", (M("solid.scad"), "--preview=throwntogether", "-o", "{OUT}/x.stl")),
        ("preview-bad", (M("solid.scad"), "--preview=nope", "-o", "{OUT}/x.png")),
        ("imgsize-zero", (M("solid.scad"), "--imgsize", "0,0", "-o", "{OUT}/x.png")),
        ("imgsize-one-value", (M("solid.scad"), "--imgsize", "100", "-o", "{OUT}/x.png")),
        ("imgsize-x", (M("solid.scad"), "--imgsize", "100x80", "-o", "{OUT}/x.png")),
        ("camera-8", (M("solid.scad"), "--camera", "1,2,3,4,5,6,7,8", "-o", "{OUT}/x.png")),
        ("camera-spaces", (M("solid.scad"), "--camera", "0, 0, 0, 55, 0, 25, 140", "-o", "{OUT}/x.png")),
        ("camera-stl", (M("solid.scad"), "--camera", "0,0,0,55,0,25,140", "-o", "{OUT}/x.stl")),
        ("viewall-stl", (M("solid.scad"), "--viewall", "--autocenter", "-o", "{OUT}/x.stl")),
        ("colorscheme-stl", (M("solid.scad"), "--colorscheme", "Sunset", "-o", "{OUT}/x.stl")),
        ("view-stl", (M("solid.scad"), "--view", "axes", "-o", "{OUT}/x.echo")),
        ("csglimit-zero", (M("ops3d.scad"), "--csglimit", "0", "-o", "{OUT}/x.png")),
        ("csglimit-bad", (M("ops3d.scad"), "--csglimit", "many", "-o", "{OUT}/x.png")),
        ("animate-1", (M("anim.scad"), "--animate", "1", "-o", "{OUT}/f.echo")),
        ("animate-text", (M("anim.scad"), "--animate", "x", "-o", "{OUT}/f.echo")),
        ("animate-off", (M("anim.scad"), "--animate", "3", "-o", "{OUT}/f.off")),
        ("animate-svg", (M("anim.scad"), "--animate", "2", "-o", "{OUT}/f.svg")),
        ("sharding-1-1", (M("anim.scad"), "--animate", "4", "--animate-sharding", "1/1", "-o", "{OUT}/f.echo")),
        ("sharding-3-3", (M("anim.scad"), "--animate", "7", "--animate-sharding", "3/3", "-o", "{OUT}/f.echo")),
        ("sharding-0", (M("anim.scad"), "--animate", "4", "--animate-sharding", "0/2", "-o", "{OUT}/f.echo")),
        ("sharding-text", (M("anim.scad"), "--animate", "4", "--animate-sharding", "a/b", "-o", "{OUT}/f.echo")),
        ("sharding-no-animate", (M("anim.scad"), "--animate-sharding", "1/2", "-o", "{OUT}/f.echo")),
        ("q-stl", (M("warn.scad"), "-q", "-o", "{OUT}/x.stl")),
        ("q-png", (M("warn.scad"), "-q", "-o", "{OUT}/x.png")),
        ("hard-ast", (M("warn.scad"), "--hardwarnings", "-o", "{OUT}/x.ast")),
        ("hard-csg", (M("warn.scad"), "--hardwarnings", "-o", "{OUT}/x.csg")),
        ("hard-png", (M("warn.scad"), "--hardwarnings", "-o", "{OUT}/x.png")),
        ("hard-clean", (M("solid.scad"), "--hardwarnings", "-o", "{OUT}/x.stl")),
        ("hard-q", (M("warn.scad"), "--hardwarnings", "-q", "-o", "{OUT}/x.echo")),
        ("d-stdout", (M("msg_includes.scad"), "-d", "-", "-o", "{OUT}/x.echo")),
        ("d-png", (M("msg_includes.scad"), "-d", "{OUT}/x.d", "-o", "{OUT}/x.png")),
        ("d-make-false", (M("msg_includes.scad"), "-m", "false", "-d", "{OUT}/x.d", "-o", "{OUT}/x.echo")),
        ("d-make-cmd", (M("msg_includes.scad"), "-m", "touch", "-d", "{OUT}/x.d", "-o", "{OUT}/x.echo")),
        ("backend-manifold", (M("ops3d.scad"), "--backend", "manifold", "-o", "{OUT}/x.off")),
        ("backend-Manifold", (M("ops3d.scad"), "--backend", "Manifold", "-o", "{OUT}/x.off")),
        ("backend-CGAL", (M("ops3d.scad"), "--backend", "CGAL", "-o", "{OUT}/x.off")),
        ("backend-eq", (M("ops3d.scad"), "--backend=cgal", "-o", "{OUT}/x.off")),
        ("enable-unknown", (M("solid.scad"), "--enable", "nosuchfeature", "-o", "{OUT}/x.stl")),
        ("p-only", (M("customizer.scad"), "-p", "{GEN}/params/sets.json", "-o", "{OUT}/x.stl")),
        ("summary-two", (M("solid.scad"), "--summary", "camera", "--summary", "area", "--summary-file", "-", "-o", "{OUT}/x.stl")),
        ("summary-none", (M("solid.scad"), "--summary", "none", "--summary-file", "-", "-o", "{OUT}/x.stl")),
        ("summary-echo", (M("solid.scad"), "--summary", "all", "--summary-file", "-", "-o", "{OUT}/x.echo")),
        ("summary-csg", (M("solid.scad"), "--summary", "all", "--summary-file", "-", "-o", "{OUT}/x.csg")),
        ("summary-bad-file", (M("solid.scad"), "--summary", "all", "--summary-file", "/proc/nope/s.json", "-o", "{OUT}/x.stl")),
        ("input-no-ext", ("{GEN}/models/noext", "-o", "{OUT}/x.echo")),
        ("input-param", ("{GEN}/params/sets.json", "-o", "{OUT}/x.stl")),
        ("input-spaces", ("{GEN}/models/with space.scad", "-o", "{OUT}/x.echo")),
        ("input-unicode", ("{GEN}/models/ünï☃.scad", "-o", "{OUT}/x.echo")),
        ("input-relative-include", ("{GEN}/models/sub/rel.scad", "-o", "{OUT}/x.echo")),
    ]
    for name, argv in cli:
        add("cli2-" + name, "cli-more", step(*argv))
    add("cli2-stdin-empty", "cli-more", step("-", "-o", "{OUT}/x.echo", stdin=M("empty.scad")))
    add("cli2-stdin-error", "cli-more", step("-", "-o", "{OUT}/x.stl", stdin=M("msg_syntax2.scad")))
    add("cli2-stdin-png", "cli-more", step("-", "-o", "{OUT}/x.png", stdin=M("solid.scad")))
    add("cli2-env-fontpath", "cli-more", step(M("text_all.scad"), "-o", "{OUT}/x.svg", env={"OPENSCAD_FONT_PATH": "/nonexistent"}))
    add("cli2-env-badpath", "cli-more", step(M("msg_includes.scad"), "-o", "{OUT}/x.echo", env={"OPENSCADPATH": "/nonexistent"}))


EXTRA_FILES = {
    "models/with space.scad": "echo(\"spaces in the name\");\ncube(1);\n",
    "models/ünï☃.scad": "echo(\"unicode name\");\ncube(1);\n",
    "models/noext": "echo(\"no extension\");\ncube(1);\n",
    "models/sub/rel.scad": "include <../lib_vars.scad>\nuse <sibling.scad>\necho(lib_var, sib(1));\n",
    "models/sub/sibling.scad": "function sib(x) = x + 100;\n",
}
# the customizer's own parameter-set file beside the model (the GUI loads it with the model)
EXTRA_FILES["models/cz_widgets.json"] = __import__("json").dumps(
    {"fileFormatVersion": "1", "parameterSets": {k: v for k, v in PARAMS["cz_sets.json"]["parameterSets"].items()
                                                 if k in ("all_types", "partial", "unicode")}}, indent=1)
