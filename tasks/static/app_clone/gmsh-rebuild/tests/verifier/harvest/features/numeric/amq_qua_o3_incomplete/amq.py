"""Plugin(AnalyseMeshQuality) (Bezier-based Jacobian bounds, IGE and ICN measures) on a curved
mesh of one element family and order: python3 amq.py FAMILY ORDER [coarse|incomplete]."""
import sys, gmsh
from _h import call, start
from _m import build, DIM

fam, order = sys.argv[1], int(sys.argv[2])
variant = sys.argv[3] if len(sys.argv) > 3 else ""
# (complete prisms of order >= 3 are not used: the plugin fails on them and returns an
# uninitialised view tag, which then aborts the gold)
start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
et = build(fam, order, lc=1.6 if variant == "coarse" else (0.9 if fam == "pyr" else 0.6), incomplete=variant == "incomplete")
gmsh.option.setNumber("General.Terminal", 1)
print("element type", et, "count", len(gmsh.model.mesh.getElementsByType(et)[0]), flush=True)
P = "AnalyseMeshQuality"


def run(label, **opts):
    for k, v in opts.items():
        gmsh.plugin.setNumber(P, k, v)
    before = set(gmsh.view.getTags())
    call(label, gmsh.plugin.run, P)
    for t in sorted(set(gmsh.view.getTags()) - before):
        if not gmsh.view.getModelData(t, 0)[2]:
            print("  empty view", flush=True)
            continue
        name = gmsh.view.option.getString(t, "Name")
        data = gmsh.view.getModelData(t, 0)
        vals = [v[0] for v in data[2]]
        print(f"  view {name!r}: {len(vals)} values, min={min(vals):.8g} max={max(vals):.8g} "
              f"sum={sum(vals):.8g}", flush=True)


run("jacobian only", JacobianDeterminant=1, IGEMeasure=0, ICNMeasure=0, CreateView=1, Recompute=0)
run("ige only", JacobianDeterminant=0, IGEMeasure=1, ICNMeasure=0)
run("icn only", JacobianDeterminant=0, IGEMeasure=0, ICNMeasure=1)
if fam == "pyr" and order >= 3:   # the IGE measure of high-order pyramids takes ~15 s per run
    run("jacobian and icn, recompute", JacobianDeterminant=1, IGEMeasure=0, ICNMeasure=1, Recompute=1)
else:
    run("all, recompute", JacobianDeterminant=1, IGEMeasure=1, ICNMeasure=1, Recompute=1)
run("hide below 0.5", HidingThreshold=0.5, ThresholdGreater=0, CreateView=0, Recompute=0)
run("hide above 0.9", HidingThreshold=0.9, ThresholdGreater=1)
# analysing curves ("type 2 not implemented in getIdxCornerCoeff") leaves the gold's Bezier
# memory pool in an error state, so lower dimensions are only analysed for volume meshes
sub = DIM[fam] - 1 if DIM[fam] == 3 else DIM[fam]
run(f"dimension {sub}", DimensionOfElements=sub, CreateView=1, Recompute=1,
    HidingThreshold=99)
run("no measure", JacobianDeterminant=0, IGEMeasure=0, ICNMeasure=0, DimensionOfElements=-1)
for q in ["minSICN", "minSIGE", "minSJ", "minDetJac", "maxDetJac"]:
    tags = gmsh.model.mesh.getElementsByType(et)[0]
    call(q, gmsh.model.mesh.getElementQualities, list(tags), q)
gmsh.finalize()
