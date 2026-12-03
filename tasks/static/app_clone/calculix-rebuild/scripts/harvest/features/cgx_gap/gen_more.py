"""Set comparison queries (sete) over every entity type and mode on a meshed, shaped model."""


def add(case):
    model = """read sphere_vol.fbd
pnt q1 3 0 0
pnt q2 4 0 0
pnt q3 4 1 0
line m1 q1 q2 2
line m2 q2 q3 2
lcmb C1 + m1 + m2
mesh all
seta A s A001 A002
comp A do
seta AS se A
seta ASH sh SPH1
seta ALL2 n all
seta ALL2 e all
seta ALL2 p all
seta ALL2 l all
seta ALL2 c all
seta ALL2 s all
seta ALL2 b all
seta ALL2 se AS
seta ALL2 sh SPH1
seta SUBC c C1
seta SUBC2 c C1
seta SUBB b B001
seta SUBB2 b B001
seta SUBE e 1 - 10 1
seta SUBE2 e 1 - 10 1
seta SUBN n 1 - 20 1
seta SUBN2 n 1 - 20 1
seta SUBSH2 sh SPH1
stack on
"""
    cmds = []
    for s, ts in (("A", "n e p l s"), ("ALL2", "n e p l c s b se sh"), ("SUBC", "c se"), ("SUBB", "b se"),
                  ("SUBE", "e se"), ("SUBN", "n"), ("ASH", "sh se"), ("AS", "se")):
        for t in ts.split():
            for m in ("min", "max", "strict"):
                cmds.append(f"sete {s} {t} {m}")
    case("sets_sete_all_types", model + "\n".join(cmds) + "\nvalu v pop\nprnt se\n", inputs=["sphere_vol.fbd"])

    # sweep a whole geometric model (body, surfaces, lcmb, shape, sub-sets) upward, then a rotation sweep
    case("swep_whole_model", """read sphere_vol.fbd
pnt q1 3 0 0
pnt q2 4 0 0
pnt q3 4 1 0
line m1 q1 q2 2
line m2 q2 q3 2
lcmb C1 + m1 + m2
seta SUB s A001
seta ALLG p all
seta ALLG l all
seta ALLG c all
seta ALLG s all
seta ALLG b all
seta ALLG se SUB
seta ALLG sh SPH1
swep ALLG UP tra 0 0 2 3 a
prnt se UP
prnt b
seta LIN l m1 m2
comp LIN do
swep LIN ROT rot q1 q2 30 2
prnt se ROT
send all fbd
""", inputs=["sphere_vol.fbd"])
