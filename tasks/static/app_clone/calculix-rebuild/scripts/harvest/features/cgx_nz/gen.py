#!/usr/bin/env python3
"""Generate the cgx_nz cases: cgx batch commands n..z (node .. zoom).

    python3 gen.py        # writes cases/*.fbl (and small data files) and cases.jsonl

Shared inputs (in this folder): blk.fbd (2x1x1 block geometry with face sets X0, X2, TOP,
BOT), blkr.inp (ccx deck on the cgx mesh: heat transfer, thermal stress, load step),
blku.fbd (coarser block on top, for glue/neigh), seg*.fbd (30 deg segments around x/y/z),
rae2822.fbd (cgx airfoil example), beamp.inp / beamhtfc.inp (upstream ccx test decks).
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "cases"
CASES = []

# mesh the block and make node/face sets of three of its faces
MESH = """read blk.fbd
elty all {et}
mesh all
comp X0 d
seta NX0 n X0
comp NX0 f
comp X2 d
seta NX2 n X2
comp NX2 f
comp TOP d
seta NTOP n TOP
comp NTOP f
comp BOT d
seta NBOT n BOT
comp NBOT f
comp Y0 d
seta NY0 n Y0
comp NY0 f
comp Y1 d
seta NY1 n Y1
comp NY1 f
"""

# step that writes the inputs of blkr.inp
MK = MESH.format(et="he8") + """send all abq
send NX0 abq names
send NTOP abq names
quit
"""


def fbl(name, text):
    (OUT / f"{name}.fbl").write_text(text.strip() + "\nquit\n" if not text.strip().endswith("quit") else text.strip() + "\n")


def case(name, text, extra=(), pre=(), data=None):
    """pre: list of steps before the final cgx step; extra: further input files."""
    cid = f"f_xn_{name}"
    fbl(cid, text)
    inputs = list(extra) + [f"cases/{cid}.fbl"]
    if data:
        for fn, body in data.items():
            p = OUT / fn
            if isinstance(body, bytes):
                p.write_bytes(body)
            else:
                p.write_text(body)
            inputs.append(f"cases/{fn}")
    steps = list(pre) + [{"cgx": f"{cid}.fbl"}]
    CASES.append({"id": cid, "family": "cgx_nz", "inputs": inputs, "steps": steps})


def mesh(et="he8"):
    return MESH.format(et=et)


BLK = ["blk.fbd"]
RES = ["blk.fbd", "blkr.inp", "cases/mk.fbl"]
RES_PRE = [{"cgx": "mk.fbl"}, {"job": "blkr"}]
RESULT = mesh() + "read blkr.frd nom\n"
RES20 = ["blk.fbd", "blkr.inp", "cases/mk20.fbl"]
RES20_PRE = [{"cgx": "mk20.fbl"}, {"job": "blkr"}]
RESULT20 = mesh("he20") + "read blkr.frd nom\n"


def main():
    OUT.mkdir(exist_ok=True)
    for p in OUT.iterdir():
        p.unlink()
    (OUT / "mk.fbl").write_text(MK)
    (OUT / "mk20.fbl").write_text(MK.replace("elty all he8", "elty all he20"))

    # ------------------------------------------------------------------ geometry: pnt, node
    case("pnt_forms", """
pnt p1 0 0 0
pnt p2 4 0 0
pnt ! 1 2 3
line l1 p1 p2 4
pnt ! l1 0.25 3
pnt ! p1 p2 0.2 4
pnt p2 4 1 0
node 1 0 0 0
node 2 1 1 1
node 3 2 0 1
seta ns n 1 2 3
pnt ! ns
prnt p p1
prnt p p2
prnt se all
send all fbd
""")
    case("node_define", """
node 10 1. 2. 3.
node 11 2. 2. 3. 0
node 12 3. 2. 3. 0
node 13 4. 2. 3. 1
node ! 5. 5. 5.
node 11 2.5 2. 3.
prnt n 11
prnt n 10
prnt n 13
prnt se all range
seta two n 10 13
prnt se two
send all frd
""")
    case("node_values", RESULT + """
ds 2 e 1
node 5 v 1.5 2.5 3.5
node 6 vs 9.75
prnt n 5
prnt n 6
ds 2 e 1
send all frd ds2
""", extra=RES, pre=RES_PRE)
    case("node_range_holes", mesh() + """
del me 3 4 5
seta part e 1 2 6 - 10 2
prnt se part range
prnt se all range
comp part d
prnt se part range
""", extra=BLK)

    # ------------------------------------------------------------------ nurbs lines / surfaces
    case("nurl_nurs", """
pnt c1 0 0 0
pnt c2 1 0 0.5
pnt c3 2 0 0
pnt p0 0 0 0
pnt p1 2 0 0
pnt q0 0 1 0
pnt q1 2 1 0
nurl N1 DEFINE p0 p1 2 3 6 8
nurl N1 CONTROL 1 c1 1.
nurl N1 CONTROL 2 c2 0.7
nurl N1 CONTROL 3 c3 1.
nurl N1 KNOT 1 0.
nurl N1 KNOT 2 0.
nurl N1 KNOT 3 0.
nurl N1 KNOT 4 1.
nurl N1 KNOT 5 1.
nurl N1 KNOT 6 1.
nurl N1 END
nurl N2 DEFINE COMPACT q0 q1 1 2 4 4
nurl N2 CONTROL 1 0 1 0 1.
nurl N2 CONTROL 2 2 1 0 1.
nurl N2 KNOT 1 0.
nurl N2 KNOT 2 0.
nurl N2 KNOT 3 1.
nurl N2 KNOT 4 1.
nurl N2 END
nurs S1 DEFINE COMPACT 1 1 2 2 4 4
nurs S1 CONTROL 1 1 0 0 0 1.
nurs S1 CONTROL 1 2 0 2 0 1.
nurs S1 CONTROL 2 1 2 0 0 1.
nurs S1 CONTROL 2 2 2 2 1 1.
nurs S1 KNOT U 1 0.
nurs S1 KNOT U 2 0.
nurs S1 KNOT U 3 1.
nurs S1 KNOT U 4 1.
nurs S1 KNOT V 1 0.
nurs S1 KNOT V 2 0.
nurs S1 KNOT V 3 1.
nurs S1 KNOT V 4 1.
nurs S1 END
prnt L N1
prnt L N2
prnt S S1
prnt sh S1
prnt in
send all fbd
""")
    case("nurs_from_surf", """
read blk.fbd
seta faces s stop sx0
nurs ! faces
prnt se faces
prnt s stop
prnt s sx0
elty faces tr3u
mesh faces
prnt in
send faces abq
""", extra=BLK)

    # ------------------------------------------------------------------ shapes, proj
    case("shpe_types", """
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 0 1 0
pnt p4 0 0 2
shpe H1 pln p1 p2 p3
shpe H2 cyl p1 p4 1.5
shpe H3 con p1 p4 1.5 0.5
shpe H4 tor p1 2.0 p4 0.3
shpe H5 sph p1 3.
shpe ! pln p1 p3 p4
prnt sh H1
prnt sh H2
prnt sh H3
prnt sh H4
prnt sh H5
prnt se all
send all fbd
""")
    case("proj_shapes", """
pnt a1 0.5 0.5 3
pnt a2 0.2 -0.3 3
pnt a3 2 0.1 0.2
pnt a4 0.1 2.5 0.3
pnt o0 0 0 0
pnt ox 1 0 0
pnt oy 0 1 0
pnt oz 0 0 1
shpe HP pln o0 ox oy
shpe HS sph o0 1.
shpe HC cyl o0 oz 1.
seta s1 p a1 a2
seta s2 p a3
seta s3 p a4
proj s1 HP nor
prnt p a1
prnt p a2
proj s2 HS nor
prnt p a3
proj s3 HC nor
prnt p a4
""")
    case("proj_modes", """
read blk.fbd
pnt q1 0.5 0.5 3
pnt q2 1.5 0.5 3
pnt q3 3 0.5 0.5
pnt q4 1 3 0.5
pnt q5 1 0.5 -2
pnt ax0 0 0 0
pnt ax1 0 0 1
seta mv1 p q1 q2
seta mv2 p q3
seta mv3 p q4
seta mv4 p q5
seta tgt s stop sx2 sy1 sbot
proj mv1 tgt tra 0 0 -1 0.1
prnt p q1
prnt p q2
proj mv2 tgt rot ax0 ax1
prnt p q3
proj mv3 tgt rad z
prnt p q4
proj mv4 tgt nor 0. 10.
prnt p q5
prnt se -NOPRJ
""", extra=BLK)
    case("proj_nodes_rad", mesh() + """
pnt c0 0 0 0
pnt c1 1 0 0
shpe CY cyl c0 c1 2.
seta ptop n NTOP
proj ptop CY nor
prnt n 1
prnt n 9
send all abq
""", extra=BLK)

    # ------------------------------------------------------------------ swep
    case("swep_geometry", """
pnt p0 0 0 0
pnt p1 1 0 0
pnt px 0 0 1
line l0 p0 p1 4
seta a l l0
swep a b tra 0 1 0 3
seta c se b
swep c d rot p0 px 90 4
seta e l l0
swep e f scal 2 2 2 p0 2
seta g p p1
swep g h rad x 0.5 2
seta i p p1
swep i j mir p0 p1 2
seta k p p0
swep k k2 mir x 2
seta m p p1
swep m m2 rot x 45 3
seta q p p1
swep q q2 rot p0 y 30 2
prnt in
prnt se all
send all fbd
""")
    case("swep_body_append", """
pnt p0 0 0 0
pnt p1 1 0 0
line l0 p0 p1 2
seta base l l0
seta keep l l0
swep base s1 tra 0 1 0 2 a
swep all s2 tra 0 0 1 3
elty all he20
mesh all
prnt se
prnt in
send all abq
""")
    case("swep_shell_elems", """
pnt p0 0 0 0
pnt p1 2 0 0
pnt p2 2 1 0
pnt p3 0 1 0
line a p0 p1 4
line b p1 p2 2
line c p2 p3 4
line d p3 p0 2
surf s1 blend a b c d
elty all qu4
mesh all
seta sh e all
swep sh top tra 0 0 0.5 2
prnt in
seta shn e all
swep shn ring rot x 90 3
prnt in
send all frd
""")
    case("swep_nor", mesh() + """
seta face f NTOP
swep face top2 nor 0.25 2
prnt in
prnt se top2
send top2 abq
""", extra=BLK)

    # ------------------------------------------------------------------ sets
    case("seta_forms", mesh() + """
seta s1 n 1 2 3 4
seta s2 n 1 - 20 3
seta s3 e 1 - 16 5
seta s4 p p1 p2 p3
seta s5 l l*
seta s6 s s*
seta s7 b b1
seta s8 se s4 s5
seta s9 n NTOP
seta s10 p1 l12 sx0
seta sld ld3 all
prnt se
prnt se s*
prnt se s2
prnt se s10
prnt se sld
""", extra=BLK)
    case("seta_disjunct", """
read blk.fbd
elty all he8
mesh all
read blk.fbd add
move all tra 3 0 0
elty all he8
mesh all
seta ! all
prnt se
seta ! l all
prnt se +*
""", extra=BLK)
    case("seta_values", """
valu v1 12.5
valu v2 hello
seta vs v v1 v2
seta vm v \\v1
prnt se vs
prnt se vm
prnt v \\v1
prnt v \\v2
""")
    case("setc_seto_setl", """
pnt a 0 0 0
seta grp p a
seto grp
pnt b 1 0 0
pnt c 2 0 0
setc grp
pnt d 3 0 0
seto
prnt se grp
seta lk p a
setl lk
seto lk
pnt e 4 0 0
setc
prnt se lk
setl lk u
seta lk p d
prnt se lk
setc
""")
    case("sete_seti_setr", mesh() + """
seta A n NTOP
seta B n NX0
seta C se NTOP
seti AB n A B
prnt se AB
sete A n min
sete AB n max
sete A n strict
sete C se strict
seta lines l *
setr lines l l12 l23
setr lines ls *
prnt se lines
setr A n AB
prnt se A
setr C se NTOP
prnt se C
""", extra=BLK)
    case("setr_line_types", """
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 1 1 0
pnt c0 0 1 0
line s1 p1 p2 2
line a1 p2 p3 c0 4
seta all2 l s1 a1
setr all2 la *
prnt se all2
seta all3 l s1 a1
setr all3 ll *
prnt se all3
""")
    case("rnam_zap_new", mesh() + """
rnam NTOP TOPNODES
prnt se TOPNODES
prnt se NTOP
zap X2
prnt in
prnt se
new
prnt in
pnt q 1 1 1
prnt p q
""", extra=BLK)

    # ------------------------------------------------------------------ seqa/seqc/seql, valu/stack
    case("seq_sets", mesh() + """
seqa sq1 nod 1 5 9 13
seqa sq2 pnt p1 p2 p3
prnt sq
prnt sq sq1
seqa sq1 afte 5 nod 21 22
prnt sq sq1
seqa sq1 befo 1 nod 30
seqa sq1 end nod 40 41
prnt sq sq1
seqc sq1
prnt sq sq1
send sq1 seq
""", extra=BLK)
    case("stack_valu", mesh() + """
stack on
volu all
prnt st
prnt st si
valu vz pop
valu vy pop
valu vx pop
valu vol pop
prnt v \\vol
prnt v \\vx
valu dbl * vol 2
valu sq sqr vol
valu mx max vx vy
valu sn sin 1.
valu ex exp 0.5
valu lg log10 100
valu in int 3.7
valu fl float 3
valu ab abs -4.5
valu df - vx vy
valu qt / vol 3
valu pw pow 2 10
valu cs cos 0
valu at atan 1
valu cat & vx _x
prnt v \\dbl
prnt v \\sq
prnt v \\mx
prnt v \\sn
prnt v \\ex
prnt v \\lg
prnt v \\in
prnt v \\fl
prnt v \\ab
prnt v \\df
prnt v \\qt
prnt v \\pw
prnt v \\cs
prnt v \\at
prnt v \\cat
stack free
prnt st si
""", extra=BLK)
    case("read_stack_while", """
read data.txt stack
prnt st si
valu n pop
prnt st si
valu i 0
while i < n
  valu x pop
  valu i + i 1
  pnt ! x 0 0
endwhile
prnt in
prnt se all
""", data={"data.txt": "4.0\n3.0\n2.0\n1.0\n4\n"})

    # ------------------------------------------------------------------ test, txt, norm, volu
    case("test_ops", mesh() + """
valu vv 3
test v \\vv
test v \\nonexist
test n 5
test e 99
test p p1
test l l12
test s sx0
test b b1
test se NTOP
test se nosuchset
test file blk.fbd
test file blk.fbd "body"
test file blk.fbd "nosuchstring"
test file missing.txt
node 1000 0.6 0.3 0.4
node 1001 5 0.5 0.5
seta probe n 1000 1001
test i probe all
""", extra=BLK)
    case("txt_texts", mesh() + """
txt 5
txt NTOP fn
txt 1 e "corner node"
txt 2 l 0.1 0.5
txt 3 r
txt 4 s "first"
txt 4 ""
txt !
prnt se -txt
plot nt all
prnt ve
""", extra=BLK)
    case("norm_nodes", mesh() + """
norm NTOP
norm NX0
stack on
seta one n 1
norm one
prnt st
""", extra=BLK)
    case("volu_mass", """
read beamp.inp
volu all
volu Eall
read deck.inp add
volu all
volu EALL
""", extra=["beamp.inp"], data={"deck.inp": DECK})
    case("volu_dataset", RESULT + """
ds 1 e 1
volu all
ds 4 e 1
volu all
""", extra=RES, pre=RES_PRE)

    # ------------------------------------------------------------------ results: trfm, thrs, typs
    case("trfm_cyl_rec", RESULT + """
ds 2 e 1
prnt n 5
trfm cyl x
ds 2 e 1
prnt n 5
trfm rec x
ds 2 e 1
prnt n 5
trfm cyl z 2 8
send all frd ds
""", extra=RES, pre=RES_PRE)
    case("thrs_groups", RESULT + """
ds 1 e 1
thrs all 200. h
prnt se +*
thrs all 50. l t
prnt se +*
thrs o
""", extra=RES, pre=RES_PRE)
    case("typs_mixed", """
read blk.fbd
elty all he20
mesh all
read blk.fbd add
move all tra 3 0 0
elty X2 qu4
mesh X2
typs
prnt se +typ*
send all frd
""", extra=BLK)

    # ------------------------------------------------------------------ display commands in batch
    case("display_cmds", RESULT + """
ds 4 e 7
plot e all
plus n NTOP r
plus f NX0 b
minus n NTOP
plot fv all
plus ev NTOP
plot la all
plot lp all
plot lc all
plot pa all
plot sa all
plot ba all
plot nt all
plot eq all
plot fb all t 33
prnt ve
rot u 10
rot d 10
rot r 20
rot l 5
rot c 15
rot x
rot -y
rot z
rot n 5
zoom 2
zoom 0. 0. 0.5 0.5
scal s 0.5
scal v 5.
scal d 2.
scal
view fill
view line
view point 2
view edge 3
view edge off
view elem
view elem off
view surf
view volu
view front
view back
view vec
view vec off
view disp
view disp off
view bg w
view bg k
view sh
view sh off
view ill
view ill off
view rul mm
view rul off
wpos 10 10
wsize 400 300
steps 11
ulin my underline
prnt ulin
rep all
ucut
ori all
proc ddiv 4
subm mysub item1 prnt in
prnt in
""", extra=RES, pre=RES_PRE)
    case("prnt_forms", """
read beamp.inp
prnt se
prnt se F*
prnt se FIX
prnt se *bou*
prnt se LOAD range
prnt se Eall range
prnt se Nall range
prnt n 1
prnt e 1
prnt f 1
prnt mat
prnt mat E*
prnt amp
prnt col
prnt eq Eall
prnt se -NJBY
prnt in
prnt usr
prnt par
prnt capt
stack on
prnt se LOAD
prnt n 5
prnt st si
prnt st
""", extra=["beamp.inp"])
    case("prnt_geometry", """
read blk.fbd
prnt p p1
prnt l l12
prnt s sx0
prnt b b1
prnt p p8
prnt l l48
prnt s stop
prnt se all
""", extra=BLK)
    case("prnt_dataset_par", RESULT + """
prnt par
ds 2
prnt par
prnt par STEP
prnt usr
stack on
prnt par STEP
prnt st
""", extra=RES, pre=RES_PRE)

    # ------------------------------------------------------------------ read: inp variants
    case("read_inp_add", """
read beamp.inp
prnt in
read beamp.inp add
prnt in
prnt se
prnt se all range
send all abq
""", extra=["beamp.inp"])
    case("read_inp_nom_ext", """
read beamp.inp
read beamhtfc.inp nom
prnt in
prnt se
read beamp.inp ext
prnt in
""", extra=["beamp.inp", "beamhtfc.inp"])
    case("read_inp_new", """
read blk.fbd
prnt in
read beamhtfc.inp new
prnt in
prnt se
prnt mat
send all abq
""", extra=["blk.fbd", "beamhtfc.inp"])
    case("read_inp_full", """
read deck.inp inp
prnt se
prnt amp
prnt amp A*
prnt mat
ds
send all frd ds
""", data={"deck.inp": DECK})

    # ------------------------------------------------------------------ read: frd variants
    case("read_frd_modes", """
read blkr.frd
prnt in
read blkr.frd add
prnt in
read blkr.frd ext
prnt in
read blkr.frd new
prnt in
send all frd ds1
""", extra=RES, pre=RES_PRE)
    case("read_frd_setname", mesh() + """
send NTOP frd
read NTOP.frd topset
prnt se topset
""", extra=BLK)
    case("read_frd_binary", RESULT + """
send all frd dbin
""", extra=RES, pre=RES_PRE)
    case("read_frd_binary_back", "read all.frd\nprnt in\nds 2 e 1\nprnt n 5\nsend all frd ds\n",
         extra=RES + ["cases/f_xn_bin_mk.fbl"],
         pre=RES_PRE + [{"cgx": "f_xn_bin_mk.fbl"}])
    (OUT / "f_xn_bin_mk.fbl").write_text(RESULT + "send all frd bin\nquit\n")

    # ------------------------------------------------------------------ read: stl, vtk, ng, edg, list
    case("read_stl_ascii", "read cube.stl\nprnt in\nmerg n all\nprnt in\nsend all abq\n",
         data={"cube.stl": STL})
    case("read_stl_binary", "read cubeb.stl\nprnt in\nmerg n all\nprnt in\nsend all stl\n",
         data={"cubeb.stl": stl_binary()})
    case("send_read_stl", "read mesh.stl\nprnt in\nprnt e 1\n",
         extra=BLK + ["cases/f_xn_stl_mk.fbl"], pre=[{"cgx": "f_xn_stl_mk.fbl"}])
    (OUT / "f_xn_stl_mk.fbl").write_text(mesh() + "send all stl\nquit\n")
    case("read_vtk", "read all.vtk vtk\nprnt in\nprnt e 1\nprnt se all range\nsend all abq\n",
         extra=RES + ["cases/f_xn_vtk_mk.fbl"], pre=RES_PRE + [{"cgx": "f_xn_vtk_mk.fbl"}])
    (OUT / "f_xn_vtk_mk.fbl").write_text(RESULT + "send all vtk\nquit\n")
    case("read_vtk_he20", "read all.vtk vtk\nprnt in\nprnt e 1\n",
         extra=BLK + ["cases/f_xn_vtk20_mk.fbl"], pre=[{"cgx": "f_xn_vtk20_mk.fbl"}])
    (OUT / "f_xn_vtk20_mk.fbl").write_text(mesh("he20") + "send all vtk\nquit\n")
    case("read_ng", "read two.vol ng\nprnt in\nprnt se\nprnt e 1\nsend all abq\n", data={"two.vol": NGVOL})
    case("read_ng_ndsb", "read two.vol ng ndsb\nprnt in\nprnt se\nsend all frd\n", data={"two.vol": NGVOL})
    case("read_ng_add", "read blk.fbd\nelty all he8\nmesh all\nread two.vol ng add\nprnt in\n",
         extra=BLK, data={"two.vol": NGVOL})
    case("read_edges", "read mesh.ned edg\nprnt in\nprnt e 1\nsend all abq\n",
         extra=BLK + ["cases/f_xn_edg_mk.fbl"], pre=[{"cgx": "f_xn_edg_mk.fbl"}])
    (OUT / "f_xn_edg_mk.fbl").write_text("read blk.fbd\nelty all be2\nmesh all\nsend all stl\nquit\n")
    case("read_list", mesh() + "read nodes.lst -n2\nprnt se nodes\nread elems.lst -e1\nprnt se elems\nsend elems abq sur\n",
         extra=BLK, data={"nodes.lst": "a 1 x\nb 5 y\nc 9 z\n", "elems.lst": "3, S1\n4, S2\n7, S6\n8\n"})
    case("read_geo_add", """
read blk.fbd
read blk.fbd add
prnt in
prnt se all
prnt p p1
prnt p P001
""", extra=BLK)
    case("save_backup", """
read blk.fbd
pnt pnew 5 5 5
save
""", extra=BLK)

    # ------------------------------------------------------------------ send: formats
    for fmt in ["abq", "ans", "ast", "dar", "dyn", "frd", "gmp", "lst", "nas", "pat", "sam", "tcg", "vtk", "vtu"]:
        case(f"send_fmt_{fmt}", mesh("he20") + f"send all {fmt}\nsend NTOP {fmt} names\n", extra=BLK)
    for fmt in ["abq", "ans", "nas", "frd", "vtk", "tcg", "ast"]:
        case(f"send_shell_{fmt}", """
read blk.fbd
elty all
elty TOP qu8
elty X0 tr6
elty BOT qu4
elty Y0 tr3
mesh all
send all %s
""" % fmt, extra=BLK)
    case("send_fbd_variants", """
read blk.fbd
seta part s stop
send part fbd
send part fbd c
send all fbd f
elty all he8
mesh all
send all fbd e
send init
""", extra=BLK)
    case("send_ng_stl", mesh() + "send all ng\nsend NTOP stl\n", extra=BLK)
    case("send_ds_options", RESULT + """
send all frd ds
send all frd ds+
send all frd ds2
send all frd ds4+
send all frd ds4 e1,3-5
send all abq ds2
send all abq ds2 e1
send all ans ds1
send all nas ds2
send all vtk ds
send all vtu ds2
send all dar ds
send all dar ds v7.1
send all frd comp
send NTOP frd c
""", extra=RES, pre=RES_PRE)
    case("send_skv", RESULT + "send all skv ds1\n", extra=RES, pre=RES_PRE)
    case("send_tmf_sta_crp", RESULT + """
send all abq tmf
send all abq sta 2900.
send all abq crp 1. 2900. 1
send all ans tmf
""", extra=RES, pre=RES_PRE)
    case("send_quadlin", mesh("he20") + "send all abq quadlin\n", extra=BLK)
    case("send_names_all", mesh() + """
send all abq names
send NTOP abq raw
send NX0 abq nam
send NTOP ans names
send NTOP ast names
send NTOP sam names
send NTOP pat names
send all pat names
send NTOP gmp names
seta TOPD#3 se NTOP
send TOPD#3 dyn names
send TOPD#3 dyn sur
""", extra=BLK)
    case("send_sur", mesh("he20") + """
send NTOP abq sur
send NTOP abq sur +
send NTOP abq sur -
send all abq sur
send NTOP frd sur
send NTOP frd nor
""", extra=BLK)

    # ------------------------------------------------------------------ send: loads and BCs
    case("send_spc", mesh() + """
send NX0 abq spc 123
send NX0 abq spc 12356
send NX2 abq spc 1 0.1
send NTOP abq spc nor 0.1
send NTOP abq spc nor 0.1 0.2 0.3
send NTOP abq spc t 300.
send NTOP abq spc p 1.
send NX0 ans spc 123
send NX0 nas spc 123
""", extra=BLK)
    case("send_spc_ds", RESULT20 + """
send NX2 abq spc 1 ds2 e1
send NTOP abq spc nor ds2 e3
send NTOP abq spcf 123 1.
send NTOP abq spcf 1 ds2 e1
send NTOP abq spc t ds1 e1
""", extra=RES20, pre=RES20_PRE)
    case("send_pres_trac", mesh("he20") + """
send NTOP abq pres 0.05
send NTOP abq pres 0.05 -
send NTOP abq pres 0.05 +
send NTOP abq trac 0.05 0.01 0.1
send NTOP abq trac 0.05 0.01 0.1 -
send NTOP ans pres 1.5
send NTOP nas pres 2.5
""", extra=BLK)
    case("send_pres_ds", RESULT20 + """
send NTOP abq pres ds1 e1
send NTOP abq pres lc1 e1 -
send NTOP abq trac ds2 e1
send NTOP abq dflux ds1 e1
send NTOP abq mflow ds1 e1
""", extra=RES20, pre=RES20_PRE)
    case("send_film_rad", mesh() + """
send NTOP abq film 1200. 0.5
send NTOP abq film 1200. 0.5 -
send NTOP abq film n45 0.5
send NTOP abq rad 1200. 0.5
send NTOP abq rad cr1000. 0.7
send NTOP abq rad 1200. 0.5 +
send NTOP abq dflux 0.5
send NTOP abq dflux 0.5 -
send NTOP abq mflow 0.25
send NTOP abq cflux 0.5
send NTOP abq force 1. 20. 0.
send NTOP ans force 1. 2. 3.
send NTOP nas force 1. 2. 3.
""", extra=BLK)
    case("send_film_ds", RESULT20 + """
send NTOP abq film ds1 e1 0.5
send NTOP abq film ds1 e1 ds1 e1
send NTOP abq film sq1-3 e1 0.3
send NTOP abq film n45 ds1 e1
send NTOP abq rad ds1 e1 0.8
send NTOP abq rad ds1 e1 ds1 e1
""", extra=RES20, pre=RES20_PRE)
    case("send_slide", mesh() + """
send NTOP abq slide s
send NX2 abq slide c
prnt se NX2*
send NTOP abq slidef s
send NTOP ans slide s
""", extra=BLK)
    case("send_mpc_rigid", mesh() + """
send NTOP abq mpc 4. 1. 0. 0.
send NX2 abq mpc v4711 3. 0.5 0.5
send NX0 nas mpc n4800
send NX2 abq mpc n4900
""", extra=BLK)

    # ------------------------------------------------------------------ send: two-set MPCs
    SEG = """
read seg.fbd
elty all he8
mesh all
comp CUT0 d
seta DEP n CUT0
comp DEP f
comp CUT1 d
seta IND n CUT1
comp IND f
prnt se
"""
    for tag, cmd in [("rx12_abq", "abq cycmpc rx12 c"), ("rx12_nas", "nas cycmpc rx12 c1"),
                     ("rx12_ans", "ans cycmpc rx12 c1"), ("rx_auto_u", "abq cycmpc rx u"),
                     ("cx12_abq", "abq cycmpc cx12 c"), ("cx12_nas", "nas cycmpc cx12 u1"),
                     ("tx_thermal", "abq cycmpc tx c"), ("px_pressure", "abq cycmpc px c"),
                     ("cycmpcf", "abq cycmpcf rx12 c")]:
        case(f"cycmpc_{tag}", SEG + f"send DEP IND {cmd}\nsend all abq\n", extra=["seg.fbd"])
    # glue: lower he20 block (blk.fbd) and a coarser he8 block on top (blku.fbd)
    GLUE = mesh("he20") + """
read blku.fbd
elty UPPER he8
mesh UPPER
comp UBOT d
seta DEPN n UBOT
comp DEPN f
prnt se DEPN
"""
    GL = BLK + ["blku.fbd"]
    for tag, cmd in [("123_c", "abq areampc 123 c"), ("123_u", "abq areampc 123 u"),
                     ("nas", "nas areampc 123 c1"), ("ans", "ans areampc 123 c1"),
                     ("thermal", "abq areampc t c"), ("pressure", "abq areampc p c"),
                     ("f_offset", "abq areampc 123 f0.01"), ("slide", "abq areampc slide"),
                     ("presfit_f", "abq areampc presfit f"), ("presfit_s", "abq areampc presfit s"),
                     ("presfit_s006", "abq areampc presfit s0.06")]:
        case(f"areampc_{tag}", GLUE + f"send DEPN NTOP {cmd}\nprnt se N*\nsend all abq\n", extra=GL)
    case("gap_elems", GLUE + "send DEPN NTOP abq gap 0. 0. 1. 0.1\n", extra=GL)
    for tag, cmd in [("tie", "abq tie"), ("tie_yes", "abq tie yes"), ("con", "abq con 1e6 0.2"),
                     ("con_tie", "abq con tie"), ("con_plain", "abq con"), ("nsc", "abq nsc 1e6 0.2"),
                     ("nsc_tie", "abq nsc tie"), ("equ", "abq equ"), ("equ_ans", "ans equ"),
                     ("equ_nas", "nas equ"), ("equ_dofs", "abq equ 12 c")]:
        case(f"neigh_{tag}", GLUE + f"neigh all 0.05 {cmd}\nprnt se\n", extra=GL)

    # ------------------------------------------------------------------ CFD exports
    case("send_foam", mesh() + """
send all foam patch NX0 patch NX2 wall NTOP wall NBOT wall NY0 wall NY1
""", extra=BLK)
    case("send_foam_cyclic", mesh() + """
send all foam cyclic NY0 NY1 ry patch NX0 patch NX2 wall NTOP wall NBOT
""", extra=BLK)
    case("send_dolfyn", mesh() + """
send all dolfyn INLE NX0 OUTL NX2 WALL NTOP WALL NBOT SYMP NY0 SYMP NY1
""", extra=BLK)
    case("send_duns_airfoil", """
read rae2822.fbd
valu temperature 288.
valu pressure 1e5
valu u-velocity 247.
valu v-velocity 0.
valu ini-velocity-factor 1.
mesh all block
prnt in
send all duns subsonic-inflow in subsonic-outflow out inviscid-wall wall viscous-wall profil
""", extra=["rae2822.fbd"])
    case("send_isaac_airfoil", """
read rae2822.fbd
valu temperature 288.
valu pressure 1e5
valu u-velocity 247.
valu v-velocity 0.
valu ref-length 0.396
valu ini-velocity-factor 1.
mesh all block
send all isaac WALL profil TANGENCY wall "SUBSONIC OUTFLOW" out JET in
""", extra=["rae2822.fbd"])

    # ------------------------------------------------------------------ split, surf
    case("split_line_surf", """
read blk.fbd
pnt pm 0.7 0 0
split l12 pm
prnt l l12
prnt se all
pnt s1 1.2 0 0
pnt s2 1.2 1 0
pnt s3 1.2 0 1
shpe HS pln s1 s2 s3
seta cutter sh HS
seta tosplit s stop sbot sy0 sy1
split tosplit cutter
prnt in
prnt se all
send all fbd
""", extra=BLK)
    case("surf_define", """
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 1 1 0
pnt p4 0 1 0
pnt p5 0.5 1.5 0
line a p1 p2 2
line b p2 p3 2
line c p3 p4 2
line d p4 p1 2
line e p3 p5 2
line f p5 p4 2
surf S1 blend a b c d
surf ! blend c e f
seta lns l a b c d
surf S3 lns
prnt s S1
prnt s S3
prnt se all
elty all qu4
mesh all
prnt in
""")

    # ------------------------------------------------------------------ more MPC variants
    for ax in ["y", "z"]:
        seg = SEG.replace("read seg.fbd", f"read seg_{ax}.fbd")
        for tag, cmd in [(f"r{ax}12", f"abq cycmpc r{ax}12 c"), (f"c{ax}12_nas", f"nas cycmpc c{ax}12 c1"),
                         (f"r{ax}_ans", f"ans cycmpc r{ax} c1"), (f"t{ax}", f"abq cycmpc t{ax} c"),
                         (f"r{ax}12f", f"abq cycmpcf r{ax}12 c")]:
            case(f"cycmpc_{tag}", seg + f"send DEP IND {cmd}\n", extra=[f"seg_{ax}.fbd"])
    for et in ["he20", "pe6", "pe15"]:
        case(f"cycmpc_{et}", SEG.replace("elty all he8", f"elty all {et}") + "send DEP IND abq cycmpc rx12 c\nsend DEP IND nas cycmpc cx12 c1\nsend all abq\n",
             extra=["seg.fbd"])
    # independent side meshed with other element types (volume and shell)
    for et in ["he8", "pe6", "pe15"]:
        case(f"areampc_ind_{et}", GLUE.replace('mesh("he20")', '').replace("elty all he20", f"elty all {et}").replace(MESH.format(et="he20"), MESH.format(et=et))
             + "send DEPN NTOP abq areampc 123 c\nsend DEPN NTOP nas areampc t c1\nsend all abq\n", extra=GL)
    for et in ["qu4", "qu8", "tr3", "tr6"]:
        case(f"areampc_ind_shell_{et}", f"""
read blk.fbd
elty all
elty TOP {et}
mesh TOP
comp TOP d
seta NTOP n TOP
comp NTOP f
read blku.fbd
elty UPPER he8
mesh UPPER
comp UBOT d
seta DEPN n UBOT
comp DEPN f
send DEPN NTOP abq areampc 123 c
send DEPN NTOP ans areampc 123 c1
send all abq
""", extra=GL)
    case("areampc_nas_dofs", GLUE + """
send DEPN NTOP nas areampc 123456 c1
""", extra=GL)

    # ------------------------------------------------------------------ more send/write variants
    case("send_frd_nor_qu4", mesh() + "send NTOP frd nor\nsend NX0 frd nor\n", extra=BLK)
    case("send_quadlin_pe15", mesh("pe15") + "send all abq quadlin\n", extra=BLK)
    case("send_slidef_he20", mesh("he20") + "send NTOP abq slidef s\nsend NTOP abq slide s\n", extra=BLK)
    case("send_ans_nas_loads_he8", mesh() + """
send NTOP ans pres 1.5
send NTOP nas pres 2.5
send NX0 ans spc 12
send NX0 nas spc 3
send NTOP ans force 0. 0. -1.
send NTOP ans slide s
""", extra=BLK)
    case("send_dyn_elems", mesh() + """
seta SOL#7 e all
send SOL#7 dyn names
seta TS#8 se NTOP
send TS#8 dyn sur
send all dyn
""", extra=BLK)
    case("send_init_ds", RESULT + """
ds 4 e 1
send init
send all fbd
""", extra=RES, pre=RES_PRE)
    case("send_fbd_shapes_nurbs", """
pnt p1 0 0 0
pnt p2 1 0 0
pnt p3 0 1 0
pnt p4 0 0 2
shpe H1 pln p1 p2 p3
shpe H2 cyl p1 p4 1.5
read blk.fbd
seta faces s stop
nurs ! faces
seta geo sh H1 H2
seta geo s stop
comp geo d
send geo fbd
send all fbd
""", extra=BLK)
    case("send_foam_results", RESULT + """
ds 1 e 1
send all foam patch NX0 patch NX2 wall NTOP wall NBOT wall NY0 wall NY1
""", extra=RES, pre=RES_PRE)
    for et in ["pe6", "pe15", "qu4", "tr6"]:
        mk = mesh(et) if et.startswith("pe") else "read blk.fbd\nelty all\nelty TOP %s\nmesh TOP\n" % et
        (OUT / f"f_xn_vtk_{et}_mk.fbl").write_text(mk + "send all vtk\nquit\n")
        case(f"read_vtk_{et}", "read all.vtk vtk\nprnt in\nprnt e 1\nsend all abq\n",
             extra=BLK + [f"cases/f_xn_vtk_{et}_mk.fbl"], pre=[{"cgx": f"f_xn_vtk_{et}_mk.fbl"}])

    # ------------------------------------------------------------------ stop, error cases
    case("stop_nested", """
pnt a 0 0 0
read sub.fbl
prnt se all
pnt c 2 0 0
prnt p c
""", data={"sub.fbl": "pnt b 1 0 0\nprnt p b\nstop\npnt never 9 9 9\n"})
    case("err_send", mesh() + """
send all xyz
send nosuch abq
send NTOP abq bogus
send NTOP nosuch abq areampc 123 c
send NTOP NX0 abq whatever
send NTOP abq spc
""", extra=BLK)
    case("err_read", """
read missing.frd
read missing.inp inp
read missing.stl
read missing.vtk vtk
read missing.vol ng
read missing.fbd
prnt in
""")
    case("err_sets", mesh() + """
swep nosuch other tra 1 0 0 2
proj nosuch NTOP nor
seta newset n 99999
setr nosuch n 1
seti x n nosuch NTOP
sete nosuch n min
rnam nosuch other
zap nosuch
volu nosuch
norm nosuch
prnt se
""", extra=BLK)

    with open(HERE / "cases.jsonl", "w") as f:
        for c in CASES:
            f.write(json.dumps(c) + "\n")
    print(len(CASES), "cases")


DECK = """*HEADING
small deck with amplitudes, materials and boundary data for read inp
*NODE,NSET=NALL
1,0,0,0
2,1,0,0
3,1,1,0
4,0,1,0
5,0,0,1
6,1,0,1
7,1,1,1
8,0,1,1
*ELEMENT,TYPE=C3D8,ELSET=EALL
1,1,2,3,4,5,6,7,8
*NSET,NSET=BOT
1,2,3,4
*NSET,NSET=TOP
5,6,7,8
*ELSET,ELSET=E1
1
*AMPLITUDE,NAME=A1
0.,0.,1.,1.
*AMPLITUDE,NAME=A2,TIME=TOTAL TIME
0.,1.,2.,0.5
*MATERIAL,NAME=STEEL
*ELASTIC
210000.,.3
*DENSITY
7.8e-9
*EXPANSION
1.2e-5
*CONDUCTIVITY
50.
*SPECIFIC HEAT
4.6e8
*SOLID SECTION,ELSET=EALL,MATERIAL=STEEL
*INITIAL CONDITIONS,TYPE=TEMPERATURE
NALL,20.
*STEP
*STATIC
*BOUNDARY
BOT,1,3
*CLOAD,AMPLITUDE=A1
TOP,3,-1.
7,1,0.5
*DLOAD
E1,P2,3.
*TEMPERATURE
NALL,100.
*END STEP
*STEP
*HEAT TRANSFER
*BOUNDARY
BOT,11,11,20.
*DFLUX
E1,S2,5.
*FILM
E1,F2,300.,2.
*RADIATE
E1,R2,500.,0.7
*CFLUX
7,11,1.
*END STEP
"""

STL = """solid cube
""" + "".join(
    f"facet normal 0 0 0\n outer loop\n  vertex {a}\n  vertex {b}\n  vertex {c}\n endloop\nendfacet\n"
    for a, b, c in [
        ("0 0 0", "1 1 0", "1 0 0"), ("0 0 0", "0 1 0", "1 1 0"),
        ("0 0 1", "1 0 1", "1 1 1"), ("0 0 1", "1 1 1", "0 1 1"),
        ("0 0 0", "1 0 0", "1 0 1"), ("0 0 0", "1 0 1", "0 0 1"),
        ("0 1 0", "1 1 1", "1 1 0"), ("0 1 0", "0 1 1", "1 1 1"),
        ("0 0 0", "0 0 1", "0 1 1"), ("0 0 0", "0 1 1", "0 1 0"),
        ("1 0 0", "1 1 0", "1 1 1"), ("1 0 0", "1 1 1", "1 0 1"),
    ]) + "endsolid cube\n"


def stl_binary():
    import struct
    tris = []
    for blk in STL.split("outer loop")[1:]:
        vs = [tuple(map(float, l.split()[1:])) for l in blk.splitlines() if l.strip().startswith("vertex")]
        tris.append(vs)
    b = b"binary stl cube".ljust(80, b" ") + struct.pack("<I", len(tris))
    for vs in tris:
        b += struct.pack("<3f", 0, 0, 0)
        for v in vs:
            b += struct.pack("<3f", *v)
        b += b"\0\0"
    return b


# two tets sharing face 1-2-3, netgen .vol layout
NGVOL = """mesh3d
dimension
3
geomtype
0

# surfnr    bcnr   domin  domout      np      p1      p2      p3
surfaceelements
6
1 1 1 0 3 1 3 2
1 1 1 0 3 1 2 4
1 1 1 0 3 2 3 4
2 2 1 0 3 1 4 3
2 2 1 0 3 1 2 5
2 2 1 0 3 2 3 5

#  matnr      np      p1      p2      p3      p4
volumeelements
2
1 4 1 2 3 4
2 4 1 3 2 5

# surfid  0   p1   p2   trignum1    trignum2   domin/surfnr1    domout/surfnr2   ednr1   dist1   ednr2   dist2
edgesegments
2
1 0 1 2 0 0 0 0 1 0 1 1
1 0 2 3 0 0 0 0 1 0 1 1

#          X             Y             Z
points
5
0.0 0.0 0.0
1.0 0.0 0.0
0.0 1.0 0.0
0.3 0.3 1.0
0.3 0.3 -1.0

endmesh
"""

if __name__ == "__main__":
    main()
