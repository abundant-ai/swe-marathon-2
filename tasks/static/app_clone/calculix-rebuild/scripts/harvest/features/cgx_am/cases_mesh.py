"""Mesh commands: div, bia, elty, mesh, mids, elem, flip, eqal, eprop, mata, mats, grpa, grps, csysa."""

BLK = ["blk.fbd"]
PLATE = ["plate.fbd"]


def add(case):
    # div: default division, per line, set, mult/div, auto with defaults and explicit parameters
    case("div_modes", BLK, """
read blk.fbd
div
div 6
line ln p1 p7
prnt l ln
div l1 8
prnt l l1
seta ls l l2 l3
div ls 5
prnt l l2
div all mult 2
prnt l l3
div all div 2
prnt l l3
div ls mult 3 2
prnt l l2
div all auto
prnt l l1
prnt l l9
div all auto 0.3 10. 0.5
prnt l l1
prnt l l9
elty all he8
mesh all
prnt info
""")

    # bia: line and set, negative factor, mult/div
    case("bia_modes", PLATE, """
read plate.fbd
div l1 8
bia l1 4
prnt l l1
seta ls l l2 l4
bia ls 2 -1
prnt l l2
prnt l l4
bia ls mult 3
prnt l l2
bia ls div 2
prnt l l4
bia l3 1.5 2
prnt l l3
elty all be2
mesh all
send all abq
""")

    # elty: assignment to sets, listing, delete, lock/ulock
    case("elty_assign", BLK, """
read blk.fbd
elty
seta bod b b1
seta sur s s1 s2
seta lin l l1 l2
elty bod he20r
elty sur qu8
elty lin be3
elty
prnt b b1
prnt s s1
prnt l l1
elty sur lock
elty sur qu4
prnt s s1
elty sur ulock
elty sur tr3
prnt s s1
elty all
elty
""")

    # every 1D/2D/3D element type the mapped mesher can produce, written in ccx format
    for t in ["be2", "be2r", "be2f", "be2d", "be3", "be3r", "be3f"]:
        case(f"elty_{t}", PLATE, f"""
read plate.fbd
seta ln l l1 l2
elty ln {t}
mesh all
prnt info
send all abq
""")
    for t in ["tr3", "tr3e", "tr3s", "tr3c", "tr6", "tr6e", "tr6s", "tr6c",
              "qu4", "qu4e", "qu4s", "qu4c", "qu4r", "qu4er", "qu4sr", "qu4cr",
              "qu8", "qu8e", "qu8s", "qu8c", "qu8r", "qu8er", "qu8sr", "qu8cr"]:
        case(f"elty_{t}", PLATE, f"""
read plate.fbd
elty all {t}
mesh all
prnt info
send all abq
""")
    for t in ["he8", "he8f", "he8i", "he8r", "he20", "he20r"]:
        case(f"elty_{t}", BLK, f"""
read blk.fbd
elty all {t}
mesh all
prnt info
send all abq
""")

    # unstructured triangles: tr3u / tr6u with refinement factor and later specialization
    case("elty_tr3u_tr6u", PLATE, """
read plate.fbd
elty all tr3u
mesh all
prnt info
del mesh
elty all tr6u 0.5
mesh all
prnt info
elty all tr6c
send all abq
del mesh
elty all tr3u 2.0
mesh all
prnt info
elty all tr3e
send all abq
""")

    # pentas from a swept triangle mesh: re-attribute pe6 -> pe6f and pe15 -> pe15r
    case("elty_penta_attr", PLATE, """
read plate.fbd
elty all tr3
mesh all
seta tr e all
swep tr new tra 0 0 1 2
prnt info
seta pe e all
setr pe e tr
elty pe pe6f
prnt e 17
prnt se
send all abq
""")

    # mesh options: fast, nolength, noangle, length, angle, lonly, block
    for opt in ["fast", "nolength", "noangle", "length", "angle", "lonly", "fast nolength noangle"]:
        nm = opt.replace(" ", "_")
        case(f"mesh_{nm}", ["sphere_vol.fbd"], f"""
read sphere_vol.fbd
elty all he8
mesh all {opt}
prnt info
send all abq
""")
    case("mesh_block", BLK, """
read blk.fbd
elty all he8
mesh all block
prnt info
prnt se
""")
    # mesh a subset only, then the rest; asgn n/e start numbers
    case("mesh_subset_asgn", BLK, """
read blk.fbd
asgn n 1001
asgn e 501
seta top s s2
elty top qu4
mesh top
prnt info
prnt se all range
elty all
seta bb b b1
elty bb he8
asgn n 5001
asgn e 9001
mesh all
prnt info
prnt se all range
send all abq
""")

    # mids: lin, force, gen on linear elements, rem
    case("mids_modes", ["sphere_vol.fbd"], """
read sphere_vol.fbd
elty all he20
mesh all
seta ele e all
mids ele lin
send all abq
mids ele force
send all abq
mids ele
mids ele rem
prnt se
prnt info
send all abq
""")
    case("mids_gen", BLK, """
read blk.fbd
elty all he8
mesh all
mids all gen
prnt info
send all abq
""")

    # elem: explicit element definition for every documented type and from a face set
    case("elem_types", [], """
node 1 0 0 0
node 2 1 0 0
node 3 1 1 0
node 4 0 1 0
node 5 0 0 1
node 6 1 0 1
node 7 1 1 1
node 8 0 1 1
node 9 0.5 0 0
node 10 1 0.5 0
node 11 0.5 1 0
node 12 0 0.5 0
node 13 0.5 0.5 0
elem 1 1 2 be2
elem 2 1 9 2 be3
elem 3 1 2 3 tr3
elem 4 1 2 3 9 10 13 tr6
elem 5 1 2 3 4 qu4
elem 6 1 2 3 4 9 10 11 12 qu8
elem 7 1 2 3 4 5 6 7 8 he8
elem ! 1 3 4 tr3
prnt info
prnt e 7
send all abq
""")
    # shell elements on the free faces of a volume mesh (elem ! <faceset>)
    case("elem_faces", BLK, """
read blk.fbd
elty all he8
mesh all
seta fc f all
prnt info
elem ! fc
prnt info
seta sh e 18 - 57 1
prnt e 18
prnt e 57
prnt se sh
send sh abq
""")
    case("elem_he20", [], """
node 1 0 0 0
node 2 2 0 0
node 3 2 2 0
node 4 0 2 0
node 5 0 0 2
node 6 2 0 2
node 7 2 2 2
node 8 0 2 2
node 9 1 0 0
node 10 2 1 0
node 11 1 2 0
node 12 0 1 0
node 13 1 0 2
node 14 2 1 2
node 15 1 2 2
node 16 0 1 2
node 17 0 0 1
node 18 2 0 1
node 19 2 2 1
node 20 0 2 1
elem 1 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 he20
prnt info
prnt e 1
send all abq
send all frd
""")

    # flip: elements of a shell set, surfaces, bodies, auto orientation
    case("flip_modes", BLK, """
read blk.fbd
prnt s s1
flip s1
prnt s s1
seta ss s s1 s2
flip ss s
prnt s s2
flip s1 auto
prnt b b1
prnt s A001
seta bb b b1
flip bb b
prnt b b1
elty all qu4
mesh all
seta ee e all
prnt e 1
flip ee e
prnt e 1
send all abq
""")

    # element quality: eqal thresholds, prnt eq, eprop
    case("eqal_eprop", ["sphere_vol.fbd"], """
read sphere_vol.fbd
elty all he8
mesh all
eqal
eqal jbir 1.5
eqal aspr 3
eqal mca 100
eqal
prnt eq all
prnt se -NJBY
eprop all
ds
ds 1 e 1
ds 1 e 2
ds 1 e 3
send all frd ds
""")
    case("eprop_he20", BLK, """
read blk.fbd
move all scal 1 1 3
elty all he20
mesh all
eqal jbir 1.2
prnt eq all
eprop all
ds 1 e 3
send all frd ds
""")

    # material numbers and element groups; nastran output with csysa
    case("mata_grpa", BLK, """
read blk.fbd
elty all he8
mesh all
seta half e 1 - 8 1
mata 7 half
grpa 3 half
mats
prnt se
grps
prnt se
send all frd
send all nas
""")
    case("grpa_dyna", BLK, """
read blk.fbd
elty all he8
mesh all
seta half e 1 - 8 1
grpa 2 half dyna
seta rest e 9 - 16 1
grpa 4 rest
grps
prnt se +grp*
send all frd
""")
    case("csysa_nas", PLATE, """
read plate.fbd
elty all qu4
mesh all
seta nn n 1 - 5 1
csysa 2 nn
send all nas
""")
