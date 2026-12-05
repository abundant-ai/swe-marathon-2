"""Post-processing commands on a small ccx result: ds (all forms), graph, map, enq, dist, area,
length, cut, call, hcpy and the colour-scale commands (max, min, mm, maxc, maxr, minc, minr).

cant.inp: C3D20R cantilever (upstream beamp.inp mesh, 261 nodes, z from 0 to 8); step 1 ramps a
tip load in 4 increments (*AMPLITUDE RAMP), step 2 adds a z-load in 2 increments. Datasets:
DISP 1,5,9,13,17,20; STRESS 2,6,10,14,18,21; FORC 3,7,11,15; ERROR 4,8,12,16,19,22.
"""

# cant.frd was produced once by the gold ccx from cant.inp and is shipped as an input, so the cgx
# cases do not depend on ccx (and its DATE/TIME header stays fixed).
CANT = ["cant.frd"]
PRE = []


def post(case, name, cmds, extra=()):
    case(name, CANT + list(extra), "read cant.frd\n" + cmds.strip("\n"), PRE)


def add(case):
    # ds selection: by number, last, negative offset, entity; prints ds info lines
    post(case, "ds_select", """
ds 1
ds 2
ds l
ds -1
ds -3
ds 1 e 1
ds 1 e 2
ds 1 e 4
ds 2 e 7
ds l e 1
ds -2 e 3
ds 30 e 1
""")

    # ds arithmetic between datasets, new dataset and in place ('c')
    for op, nm in [("+", "add"), ("-", "sub"), ("*", "mul"), ("/", "div")]:
        post(case, f"ds_arith_{nm}", f"""
ds 13 {op} 1
ds l e 2
ds l e 4
ds 14 {op} 2
ds l e 1
ds l e 7
send all frd ds23
""")
    post(case, "ds_arith_inplace", """
ds 1 e 2
ds 1 + 5 c
ds 1 e 2
ds 2 - 6 c
ds 2 e 1
send all frd ds1
send all frd ds2
""")

    # ds scale, offset, power on all entities and on one entity
    post(case, "ds_scale_offset_power", """
ds 1 s 2
ds 1 e 2
ds 1 o 100.
ds 1 e 2
ds 2 s 0.5 1
ds 2 e 1
ds 2 o 10. 3
ds 2 e 3
ds 5 p 2 2
ds 5 e 2
ds 5 p 0.5 4
ds 5 e 4
send all frd ds1
send all frd ds2
send all frd ds5
""")

    # ds parameter records, also over a range of datasets with a step
    post(case, "ds_param", """
ds 1 r TAMB 1
ds 1
prnt par
ds 1 5 17 r LOADF 2.5
ds 9
prnt par
prnt par LOADF
prnt usr
graph -p time DISP LOADF
send all frd ds9
""")

    # ds generation: new dataset, entity definitions, node values, finalization
    case("ds_generate", ["plate.fbd"], """
read plate.fbd
elty all qu4
mesh all
ds g VELOCITY 3 0.5 vtext 1 7 myanalysis
ds e VX 1 2 1
ds e VY 2 2 2
ds e VZ 3 2 3
node 1 v 1. 2. 3.
node 2 v 4. 5. 6.
node 7 v -1. 0.5 2.
ds f
ds 1 e 1
ds 1 e 2
ds g TEMP
ds g TEMP 0 1e4 renamed
ds 1
send all frd ds1
ds g PRESS 1
ds e P
node 3 v 7.5
node 4 vs 8.5
ds f
ds 2 e 1
send all frd ds2
""")

    # ds history / animation selections ('eh', 'ah', 'a', 'e' with up to four entities)
    post(case, "ds_history", """
ds 1 eh 2
ds 1 9 eh 2
ds 2 6 18 eh 1
ds 2 6 18 eh 1 2 3 4
ds 1 ah 2
ds -1 a
ds -2 a 2
ds 1 e 1 2 3
ds 1 e 1 2 3 4
graph all nr
""")

    # graph: node history vs dataset nr/time/descr, explicit dataset + entity, range
    post(case, "graph_history", """
seta tip n 5 6
asgn graph off
ds 1 eh 2
graph tip nr
graph tip time
graph tip descr
graph tip time DISP D2
graph tip time DISP D2 5 20
graph tip nr STRESS SZZ
asgn graph 11
graph tip time DISP ALL
""")

    # graph length along node sets and along a line through the result
    post(case, "graph_length", """
asgn graph off
ds 1 e 2
seta edge n 1 2 9 10 11 12 13 14
graph edge length
graph edge length -
graph edge length +c
prnt se Nedge
pnt pa 0 0 0
pnt pb 0 0 8
line la pa pb 8
seta ls l la
graph ls length +
graph ls length -
""")

    # graph of amplitudes and materials from the input deck
    case("graph_amp_mat", ["matamp.inp"], """
read matamp.inp inp
ds g DUMMY 1
ds f
asgn graph off
prnt amp
prnt amp RAMP
prnt amp R*
prnt mat
prnt mat STEEL
prnt mat A*
graph RAMP amp
graph R* amp
graph STEEL mat
graph * mat
""")

    # map results volume -> volume, surface -> surface, directional and with 'nex'
    post(case, "map_volu", """
seto master
seta master se all
setc
asgn n 1001
asgn e 1001
pnt q1 0.1 0.1 0.5
pnt q2 0.9 0.1 0.5
pnt q3 0.9 0.9 0.5
pnt q4 0.1 0.9 0.5
line m1 q1 q2 2
line m2 q2 q3 2
line m3 q3 q4 2
line m4 q4 q1 2
gsur sm + BLEND + m1 + m2 + m3 + m4
seta sl s sm
comp sl do
swep sl sl2 tra 0 0 7 7
seto slave
seta slave b all
comp slave do
setc
elty slave he8
mesh slave
seta sn n slave
map sn master volu ds1
ds 1 e 2
send sn frd ds1
map sn master volu ds2
send sn frd ds2
""")
    post(case, "map_surf", """
seta mf f all
seta mff f all
comp mff do
asgn n 2001
asgn e 2001
pnt q1 0 0 1.25
pnt q2 1 0 1.25
pnt q3 1 0 6.75
pnt q4 0 0 6.75
line m1 q1 q2 3
line m2 q2 q3 9
line m3 q3 q4 3
line m4 q4 q1 9
gsur sm + BLEND + m1 + m2 + m3 + m4
seta sl s sm
comp sl do
elty sl qu4
mesh sl
seta sn n sl
seta se e sl
comp sn do
map sn mff surf ds1
map sn mff surf ds
ds 1 e 2
send sn frd ds1
send sn frd ds5
""")
    post(case, "map_dir", """
seta mff f all
comp mff do
asgn n 2001
asgn e 2001
pnt q1 -0.5 0.2 1.0
pnt q2 -0.5 0.8 1.0
pnt q3 -0.5 0.8 7.0
pnt q4 -0.5 0.2 7.0
line m1 q1 q2 2
line m2 q2 q3 6
line m3 q3 q4 2
line m4 q4 q1 6
gsur sm + BLEND + m1 + m2 + m3 + m4
seta sl s sm
comp sl do
elty sl qu4
mesh sl
seta sn n sl
comp sn do
map sn mff x ds1
send sn frd ds1
move sn tra 0 0 20
map sn mff x ds5 nex
prnt se -notMapped
send sn frd ds5
""")

    # enq: locate entities and extreme values by coordinates, cylinder coordinates, set
    post(case, "enq_modes", """
ds 1 e 2
seta nds n all
stack on
enq nds e1 rec 0 0 8 0.01 i
prnt se e1
enq nds e2 rec _ _ 8 0.01 a
prnt se e2
enq nds e3 rec _ _ 4 0.6 h
prnt se e3
enq nds e4 rec _ _ 4 0.6 l
prnt se e4
enq nds e5 rec _ _ _ 0.01 h 0.01
prnt se e5
enq nds e6 cz 1.414 45 _ 0.01 a
prnt se e6
enq nds e7 cz _ 0 4 0.01 a
prnt se e7
seta ref n 5
enq nds e8 set ref 1.5 h
prnt se e8
enq nds e9 set ref 1.5 a
prnt se e9
prnt st
""")
    post(case, "enq_geo", """
pnt q1 0 0 8
pnt q2 1 0 8
line lq q1 q2 2
seta gg p q1 q2
seta gg l lq
enq gg g1 rec 0.5 0 8 0.01 a
prnt se g1
enq gg g2 rec 0 0 8 0.01 i
prnt se g2
enq gg g3 cx 8 0 0 0.01 a
prnt se g3
""")

    # dist between sets, single entities and to target surfaces/shapes
    case("dist_sets", ["blk.fbd"], """
read blk.fbd
stack on
dist all
seta a p p1
seta b p p7
dist a b
seta c p p2 p3 p6 p7
dist a c
elty all qu4
mesh all
seta top s s2
comp top do
seta tn n top
pnt r0 0 0 -2
pnt rz 0 0 5
seta bot s s1
comp bot do
dist tn bot tra 0 0 -1 0
dist tn bot tra 0 0 -1 0.25
dist tn bot rad r0 rz 0
prnt st
""")

    # area and length with an active dataset (averaged values), centre of gravity
    post(case, "area_length_ds", """
ds 2 e 3
seta fx f 21 22 23 24
area fx
ds 2 e 7
seta fall f all
area fall
stack on
area fx
prnt st
pnt pa 0 0 0
pnt pb 0 0 8
pnt pc 1 1 8
line la pa pb 8
line lb pb pc 4
seta ll l la lb
length ll
prnt st
""")

    # cut: plane through three nodes / three points / one node and a vector dataset
    post(case, "cut_plane", """
ds 2 e 7
cut 1 2 6
prnt se -qcut
comp -qcut do
area -qcut
ucut
pnt c1 0 0 4.1
pnt c2 1 0 4.1
pnt c3 0 1 4.1
cut c1 c2 c3
prnt se -qcut
comp -qcut do
area -qcut
ucut
seta cs n 1 2 6
cut cs
prnt se -qcut
ds 1 e 1 2 3
cut 120
prnt se -qcut
""")

    # call: list user functions and run the bundled ones
    post(case, "call_user", """
call
ds 2 e 1
call hydro
ds l e 1
call abs 1 2
ds 1 e 2
seta tip n 5 6 7 8\ncall add tip 3 2
ds l e 1
send all frd ds23
""")

    # colour-scale and display state commands, with a hardcopy request at the end
    post(case, "scale_display", """
ds 2 e 7
max 300 i
min 0 i
max 250 f l
min 5 e l
ds 6 e 7
max 300 f u
min 0 f u
mm 200 e
mm 150 i l
mm 100 f u
maxr 180 f
minr 10 f
maxc 170 e
minc 20 e
asgn maxc m
asgn minc k
asgn max
asgn maxr
max 1000 l
flpc
flpc
anim tune 3
anim steps 12
anim time 2
anim real on
anim model on
anim elem off
anim real off
frame
cntr 5
cntr 0.5 0.5 4
capt cantilever result
prnt capt
gonly on
gonly off
msg on
ds 1 e 2
msg off
plot e all
plus n all
minus n all
hcpy png cantpic
""")

    # error cases: commands on missing entities, wrong parameters
    post(case, "err_ds", """
ds 99 e 1
ds 1 e 9
ds 1 + 99
ds g
area nosuchset
length nosuchset
graph nosuchset nr
enq nosuch x rec 0 0 0 0.1 a
map a b volu ds1
""")

    # copy a meshed result (cyclic-symmetry style): results travel with the copied nodes
    post(case, "copy_results", """
ds 1 e 2
seta orig e all
comp orig do
copy orig c1 rot y 90
prnt se
prnt n 266
prnt info
ds 1 e 2
copy orig c2 mir x
copy orig c3 tra 2 0 0 a
prnt info
ds 5 e 2
send c1 frd ds1
send c2 frd ds5
""")

    # hardcopy formats, hcpy make/clean, colour maps, user colours, fonts, rotation centre
    post(case, "display_misc", """
ds 2 e 7
cmap classic
cmap gray
cmap inferno
cmap jet
cmap coolwarm
cmap turbo
cmap viridis
col dg 3 89 26 155
col lb 0.5 0.7 1.0
prnt col
seta tipn n 5 6 7 8
cntr tipn
cntr p0
pnt p0 0.5 0.5 0
cntr p0
cntr nosuch
aver tipn
ds 1 e 2
aver tipn
hcpy ps
hcpy ps named
hcpy tga
hcpy gif
hcpy make
hcpy make ls
hcpy clean
cont
""")

    # mshp: per-entity mesh parameters (element type, attribute, lock, density)
    case("mshp", ["blk.fbd"], """
read blk.fbd
mshp s1 s 9 0 0 1
mshp s2 s 7 -1 1 2.0
mshp b1 b 1 2 0 1
mshp l1 l 11 1 0 1
prnt s s1
prnt s s2
prnt b b1
prnt l l1
elty
elty all qu8
prnt s s2
mesh all
prnt info
send all abq
""")
