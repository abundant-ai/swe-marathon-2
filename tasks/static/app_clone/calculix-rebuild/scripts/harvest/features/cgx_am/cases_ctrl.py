"""Control and session commands: if/else if/else/endif, while/endwhile, valu, stack, break, asgn,
gtol, help, exit, aver, init, menu, msg, cntr."""


def add(case):
    # if / else if / else with numeric and string compares, nested in while loops
    case("if_while", [], """
valu i 0
valu n 5
valu sum 0
while i < n
  valu i + i 1
  valu i int i
  valu sum + sum i
  if i == 2
    valu msg & two i
    prnt v msg
  else if i > 3
    valu big & big i
    prnt v big
  else
    valu other & oth i
    prnt v other
  endif
  valu j 0
  while j < 2
    valu j + j 1
    valu j int j
    valu pn & P i
    valu pn & pn j
    pnt pn i j 0
  endwhile
endwhile
prnt v sum
valu s1 abc
valu s2 abc
if s1 eq s2
  prnt v s1
endif
if s1 ne s2
  prnt v s2
else
  valu neq different
  prnt v neq
endif
if 3 != 4
  valu c34 yes
  prnt v c34
endif
prnt se all
send all fbd
""")

    # valu arithmetic and string functions, push/pop on the stack
    case("valu_ops", [], """
valu a 3.
valu b 4.
valu c * a b
valu d / a b
valu e - a b
valu f + a b
valu g pow a 2
valu h sqr b
valu i abs e
valu j max a b
valu k min a b
valu l2 log b
valu m log10 b
valu n2 sin 0.5
valu o cos 0.5
valu p2 tan 0.5
valu q asin 0.5
valu r acos 0.5
valu s atan 0.5
valu t exp 1
valu u int f
valu v float d
valu w & a b
prnt v
stack on
valu str a.b.c
valu str push .
prnt st
valu x1 pop
valu x2 pop 2
prnt v x1
prnt v x2
valu text one_two
valu text push _
prnt st si
valu y1 pop
prnt v y1
stack free
prnt st
stack off
valu !hidden 7
send all fbd
""")

    # stack fed by length, area, gtol, prnt; values used in later geometry
    case("stack_values", ["plate.fbd"], """
read plate.fbd
stack on
length all
valu len pop
gtol
valu gt pop
elty all qu4
mesh all
seta ff f all
area ff
valu ar pop
prnt info
prnt st
stack off
prnt v
pnt pl len ar 0
prnt p pl
""")

    # break ends the command file early; commands after it are not executed
    case("break_file", ["plate.fbd"], """
read plate.fbd
prnt se all
send all fbd
break
pnt never 9 9 9
send all abq
""")

    # asgn: leading characters of new names, start numbers, options
    case("asgn_names", [], """
asgn p U
asgn l V
asgn c W
asgn s X
asgn b Y
asgn se Z
asgn sh K
pnt ! 0 0 0
pnt ! 1 0 0
pnt ! 1 1 0
pnt ! 0 1 0
pnt ! 0 0 1
prnt se all
seta ! all
prnt se
asgn alpha 0.3
asgn beta 0.3
asgn nadapt 3
asgn thrds 1
asgn mem free
asgn mem keep
asgn usr MYKEY my message
asgn tetgen
asgn netgen
asgn rbe 0.5e-6
asgn rbe mpc
asgn bg on
asgn bg off
asgn graph on
asgn graph off
asgn viewformat png
asgn viewer xview
prnt info
send all fbd
""")

    # gtol: query, automatic, explicit; its effect on merg
    case("gtol_merg", ["plate.fbd"], """
read plate.fbd
gtol
gtol auto
gtol 0.2
gtol
pnt q1 2.1 0 0
pnt q2 0 1.15 0
merg p all
prnt se all
gtol 0.001
pnt q3 2.0005 1 0
merg p all
prnt se all
""")

    # help text and exit (writes the geometry as <input>.fbd)
    case("help", [], """
help
""")
    case("exit_save", ["plate.fbd"], """
read plate.fbd
elty all qu4
mesh all
exit
""")

    # aver: average node/point locations and nodal values
    case("aver_pnts", ["plate.fbd"], """
read plate.fbd
seta av p p1 p3
aver av
prnt p p1
prnt p p3
elty all qu4
mesh all
seta an n 1 2 3
aver an
prnt n 1
""")

    # menu definition (stored; no GUI here) and init line read back
    case("menu_init", ["plate.fbd"], """
menu myread read plate.fbd
init 1 1 0.5 0.5 1 1
read plate.fbd
prnt se
""")

    # error cases for geometry commands
    case("err_geo", ["plate.fbd"], """
read plate.fbd
line bad p1 p1 4
body bb s1
gsur sx + BLEND + l1 + l2
lcmb cc + l1 + lnone
copy noset x tra 1 0 0
move noset tra 1 0 0
merg p noset
div noset 3
bia noset 2
elty noset he8
mesh noset
del p nopnt
comp noset do
flip noset
prnt se
""")
