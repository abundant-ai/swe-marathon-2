"""Geometry commands: body, gbod, gsur, lcmb, line, lnor, fil, int, corrad, del, copy, move, merg, comp."""

BLK = ["blk.fbd"]
PLATE = ["plate.fbd"]


def add(case):
    # body from top/bottom surfaces: missing side surfaces are generated
    case("body_auto", BLK, """
read blk.fbd
prnt se
prnt b b1
prnt s A001
prnt s A002
prnt s A003
prnt s A004
elty all he8
mesh all
prnt info
send all fbd
""")

    # body from five / six explicit surfaces, from a set of surfaces, gbod with signs
    case("body_explicit", BLK, """
read blk.fbd
body ! s1 s2 A001 A002 A003 A004
prnt se all
seta ss s s1 s2 A001 A002 A003 A004
body bset ss
prnt b bset
gbod bg NORM - s1 + s2 - A001 - A002 - A003 - A004
prnt b bg
gbod ! NORM + s1 - s2 + A001 + A002 + A003 + A004
prnt se
del b b1
del b bset
elty all he20
mesh all
prnt info
send all abq
""")

    # body from 5 surfaces (wedge) and meshing it with pentas
    case("body_wedge", [], """
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 0 1 0
pnt p4 0 0 2
pnt p5 1 0 2
pnt p6 0 1 2
line l1 p1 p2 2
line l2 p2 p3 2
line l3 p3 p1 2
line l4 p4 p5 2
line l5 p5 p6 2
line l6 p6 p4 2
line l7 p1 p4 4
line l8 p2 p5 4
line l9 p3 p6 4
gsur s1 + BLEND + l1 + l2 + l3
gsur s2 + BLEND + l4 + l5 + l6
body b1 s1 s2
prnt b b1
elty all he8
mesh all
prnt info
send all abq
""")

    # gsur with 3, 4 and 5 edges, lcmb edges, automatic names, mesh each
    case("gsur_lcmb", [], """
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 2 0 0
pnt p4 2 1 0
pnt p5 0 1 0
pnt p6 1 2 0
line l1 p1 p2 2
line l2 p2 p3 2
line l3 p3 p4 2
line l4 p4 p5 4
line l5 p5 p1 2
lcmb c1 + l1 + l2
prnt c c1
gsur s4 + BLEND + c1 + l3 + l4 + l5
prnt s s4
gsur s5 + BLEND + l1 + l2 + l3 + l4 + l5
prnt s s5
line l6 p4 p6 2
line l7 p6 p5 2
gsur ! + BLEND - l4 + l6 + l7
prnt se all
lcmb c2 + l6
lcmb c2 ADD + l7
prnt c c2
gsur s6 - BLEND + l4 + c2
del s s5
elty all qu4
mesh all
prnt info
length all
send all abq
""")

    # all three line types, coded bias in the division, explicit bias, automatic name
    case("line_types", [], """
pnt p1 0 0 0
pnt p2 4 0 0
pnt pc 2 -2 0
pnt p3 0 2 0
pnt q1 1 1.5 0
pnt q2 2 2.5 0
pnt q3 3 1.5 0
pnt p4 4 2 0
line l1 p1 p2 8
line l2 p1 p2 pc 6
seqa sq1 pnt q1 q2 q3
line l3 p3 p4 sq1 10
line l4 p3 p1 -404
line l5 p4 p2 10130
line l6 p1 p3 5 1.2
line ! p2 p4 3
prnt l l1
prnt l l2
prnt l l3
prnt l l4
prnt l l5
prnt l l6
prnt se all
seta s1 l l1
length s1
seta s2 l l2
length s2
seta s3 l l3
length s3
length all
elty all be2
mesh all
prnt info
send all abq
""")

    # lnor: line normal to the plane of three points, given as points and as a set
    case("lnor", [], """
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 1 1 0
lnor n1 p1 p2 p3 2.5
prnt l n1
seta pp p p3 p1 p2
lnor ! pp 1.5
seqa sq pnt p2 p3 p1
lnor n3 sq 1.
prnt se all
prnt p *
length all
send all fbd
""")

    # fil and int on intersecting lines
    case("fil_int", [], """
pnt p1 0 0 0
pnt p2 4 0 0
pnt p3 4 3 0
line l1 p1 p2 4
line l2 p2 p3 4
fil l1 l2 1.0
prnt se all
length all
pnt q1 1 -1 0
pnt q2 1 2 0
pnt q3 -1 1 0
pnt q4 3 1 0
line m1 q1 q2 4
line m2 q3 q4 4
int m1 m2
prnt se all
seta lm l m1
length lm
send all fbd
""")

    # corrad: move the centre of an arc so it runs tangentially into a straight line
    case("corrad", [], """
pnt p1 0 0 0
pnt p2 2 0 0
pnt p3 3 1 0
pnt pc 2.2 0.9 0
line l1 p1 p2 4
line l2 p2 p3 pc 4
prnt p pc
seta arc l l1 l2
corrad arc
prnt p pc
prnt l l2
length arc
send all fbd
""")

    # del of every entity kind, dependent deletion, zero length lines, empty sets
    case("del_entities", BLK, """
read blk.fbd
valu vx 3.5
valu !vy 4
prnt v
del v \\vx
prnt v
seta empty1 p p1
setr empty1 p p1
seta e2 l l1
del se0
prnt se
del p p8
prnt se all
del l l1
prnt se all
del s s2
prnt se all
pnt p9 0 0 0
line lz p1 p9 2
seta lz l lz
del l0 lz
prnt se lz
elty all qu4
mesh all
prnt info
del mesh
prnt info
del se e2
del pic
prnt se
""")

    # copy with every transformation
    case("copy_transforms", PLATE, """
read plate.fbd
pnt q0 0 0 0
pnt qx 1 0 0
seta pl s s1
comp pl do
copy pl c1 tra 0 0 1
copy pl c2 scal 2 q0
copy pl c3 scal 1 2 3 q0
copy pl c4 rot q0 qx 90
copy pl c5 rot x 45
copy pl c6 rot q0 y 30
copy pl c7 mir x
copy pl c8 mir q0 qx
copy pl c9 mir qx y
copy pl c10 rad x 1
copy pl c11 rad q0 qx 2
copy pl c12 rad pq0 0.5
prnt se
send all fbd
""")

    # copy of a mesh with results and the append option
    case("copy_mesh_append", PLATE, """
read plate.fbd
elty all qu4
mesh all
seta pl s s1
comp pl do
seta sub p p1
copy pl c1 tra 0 0 2 a
prnt se
copy pl c2 rot z 90 a
copy pl c3 nor 0.5
prnt se
prnt info
send all abq
""")

    # move with every transformation, printing the moved point
    case("move_transforms", PLATE, """
read plate.fbd
pnt q0 0 0 0
pnt qx 1 0 0
seta mv p p3
move mv tra 1 2 3
prnt p p3
move mv scal 2
prnt p p3
move mv scal 1 2 3 q0
prnt p p3
move mv rot x 90
prnt p p3
move mv rot q0 qx 90
prnt p p3
move mv rot q0 y 45
prnt p p3
move mv mir x
prnt p p3
move mv mir q0 qx
prnt p p3
move mv rad x 1
prnt p p3
move mv rad pq0 1
prnt p p3
move mv rad q0 qx 0.5
prnt p p3
move mv rot x 10 0 30 4
prnt p p3
move mv rad x 1. 0. 2. 4.
prnt p p3
length all
send all fbd
""")

    # move equ (snap to nearest point/node) and move nor on a mesh
    case("move_equ_nor", PLATE, """
read plate.fbd
pnt t1 2.004 0.003 0
pnt t2 0.002 1.001 0
seta trg p t1 t2
seta src p p2 p4
move src equ trg 0.01
prnt p p2
prnt p p4
elty all qu4
mesh all
seta nn n all
move nn nor 0.25
prnt n 1
prnt n 5
send all abq
""")

    # merge points, lines, surfaces, nodes and elements after copying
    case("merg", PLATE, """
read plate.fbd
seta pl s s1
comp pl do
copy pl c1 tra 0 0 0
prnt se
merg p all
prnt se
merg l all
merg s all
prnt se
elty all qu4
mesh all
prnt info
seta cc s s1
comp cc do
copy cc c2 tra 2 0 0
prnt info
merg n all 0.001
prnt info
merg e all
prnt info
send all abq
""")

    # merg with tolerance and nolock (degenerate line)
    case("merg_tol_nolock", [], """
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 1.05 0 0
pnt p4 2 0 0
line l1 p1 p2 2
line l2 p3 p4 2
line l3 p2 p3 1
gtol
merg p all 0.01
prnt se all
merg p all 0.1
prnt se all
merg p all 0.1 nolock
prnt se all
length all
""")

    # comp in every direction and with wildcards
    case("comp_modes", BLK, """
read blk.fbd
seta a l l1
comp a do
prnt se a
seta b l l1
comp b up
prnt se b
seta c l l1
comp c p
prnt se c
lcmb cx + l1 + l2
seta d l l2
comp d c
prnt se d
elty all he8
mesh all
seta nds n 1 - 9 1
comp nds e
prnt se nds
seta nf n all
comp nf f
prnt se nf
seta Eone b b1
seta Etwo s s1
comp E* do
prnt se E*
seta g s s2
comp g do
prnt se g
""")

    # alias names: '!' defines, '%' references, '?' enquires (Commands section intro)
    case("alias_names", [], """
pnt !P1 0 0 0
pnt !P2 3 0 0
pnt !P3 3 2 0
pnt !P4 0 2 0
line !L1 %P1 %P2 6
line !L2 %P2 %P3 4
line !L3 %P3 %P4 6
line !L4 %P4 %P1 4
gsur !S1 + BLEND + %L1 + %L2 + %L3 + %L4
prnt l ?L1
prnt p ?P3
prnt s ?S1
prnt se all
seta !SA s %S1
elty all qu4
mesh all
prnt info
length all
send all fbd
""")

    # deleting shapes and nurbs created for unstructured meshing, bodies, surfaces in sets
    case("del_shapes_nurbs", ["blk.fbd"], """
read blk.fbd
seta s1s s s1
elty s1s tr3u
mesh s1s
prnt se all
prnt info
del mesh
del S N001
del b b1
prnt se all
del s s1
del sh H001
prnt se all
del s A001
prnt se all
""")
