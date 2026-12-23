#!/usr/bin/env python3
"""Build the CUA stage's models and per-trial values with the gold Gmsh (batch mode).

    make_models.py GMSH OUTDIR [SEED]

Writes into OUTDIR:
  bracket.step       an OpenCASCADE mounting bracket (plate + upright, bolt holes, a filleted inner
                     corner), exported to STEP; its dimensions are drawn per trial
  heatsink.geo       a parametric finned heat sink: ONELAB parameters, a loop of fins, booleans,
                     physical groups, a Distance/Threshold size field
  beam.msh           a cantilever's 3D mesh with a 4-step nodal displacement field (vector)
  beam_stress.msh    a nodal stress field (scalar) on the same nodes, merged on top of beam.msh
  broken.geo         a 40-line plate-with-holes script with an error on a line deep inside
  parts.geo          a flange blank (plate + hole tool, OpenCASCADE) for interactive booleans/fillets
  assembly.step      two blocks and a dowel pin across their joint: three overlapping solids,
  assembly.geo       and the script that merges it into the OpenCASCADE kernel
  duct.geo           2D flow past a cylinder: a structured-able inlet block, a boundary layer of
                     quads on the cylinder driven by ONELAB parameters
  params.json        the per-trial values the rubric's procedures use ({P:name} placeholders)

None of these files exists in the agent's image: a submission cannot special-case them. Every
number the agent types into a dialog comes from params.json, drawn here per trial.
"""
import json
import os
import random
import subprocess
import sys


def run(gmsh: str, cwd: str, *args: str) -> str:
    p = subprocess.run([gmsh, *args], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=600, env={**os.environ, "OMP_NUM_THREADS": "1"})
    if p.returncode != 0 or "Error" in p.stdout:
        raise SystemExit(f"gold gmsh {' '.join(args)} failed ({p.returncode}):\n{p.stdout[-3000:]}")
    return p.stdout


def r2(x: float) -> float:
    return round(x, 3)


def main() -> None:
    gmsh, out = sys.argv[1], sys.argv[2]
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else int.from_bytes(os.urandom(4), "big")
    rnd = random.Random(seed)
    os.makedirs(out, exist_ok=True)
    src = os.path.join(out, ".src")
    os.makedirs(src, exist_ok=True)

    # --- bracket: plate L x W x T, upright T x W x H, two bolt holes in the plate, one in the upright
    L, W, T = r2(rnd.uniform(0.9, 1.3)), r2(rnd.uniform(0.6, 0.8)), r2(rnd.uniform(0.08, 0.14))
    H, R, F = r2(rnd.uniform(0.6, 0.9)), r2(rnd.uniform(0.05, 0.08)), r2(rnd.uniform(0.04, 0.07))
    bracket = f"""SetFactory("OpenCASCADE");
L = {L}; W = {W}; T = {T}; H = {H}; R = {R}; F = {F};
Box(1) = {{0, 0, 0, L, W, T}};
Box(2) = {{0, 0, 0, T, W, H}};
BooleanUnion(3) = {{ Volume{{1}}; Delete; }}{{ Volume{{2}}; Delete; }};
Cylinder(4) = {{0.7*L, 0.28*W, -0.1, 0, 0, T + 0.2, R}};
Cylinder(5) = {{0.7*L, 0.72*W, -0.1, 0, 0, T + 0.2, R}};
Cylinder(6) = {{-0.1, 0.5*W, 0.7*H, T + 0.2, 0, 0, 1.2*R}};
BooleanDifference(7) = {{ Volume{{3}}; Delete; }}{{ Volume{{4, 5, 6}}; Delete; }};
e() = Curve In BoundingBox {{T - 1e-6, -1e-6, T - 1e-6, T + 1e-6, W + 1e-6, T + 1e-6}};
Fillet{{7}}{{e()}}{{F}}
"""
    open(os.path.join(src, "bracket.geo"), "w").write(bracket)
    run(gmsh, src, "bracket.geo", "-0", "-o", os.path.join(out, "bracket.step"), "-format", "step")
    info = run(gmsh, out, "bracket.step", "-0", "-o", os.path.join(src, "bracket_check.geo_unrolled"))

    # --- heat sink: the ONELAB defaults are drawn per trial; the agent changes the fin count
    nfin = rnd.randint(5, 8)
    hfin = r2(rnd.choice([0.018, 0.02, 0.022, 0.025]))
    lc = r2(rnd.choice([0.004, 0.0045, 0.005]))
    heatsink = f"""// Finned heat sink for a power module (aluminium); mesh for a conjugate heat-transfer run.
SetFactory("OpenCASCADE");
DefineConstant[
  nfin = {{{nfin}, Min 3, Max 12, Step 1, Name "Parameters/1Fin count"}}
  hfin = {{{hfin}, Min 0.01, Max 0.04, Step 0.002, Name "Parameters/2Fin height [m]"}}
  tfin = {{0.0015, Min 0.001, Max 0.003, Step 0.0005, Name "Parameters/3Fin thickness [m]"}}
  lc = {{{lc}, Min 0.002, Max 0.01, Step 0.0005, Name "Parameters/4Mesh size [m]"}}
];
W = 0.05; D = 0.04; base = 0.004;
Box(1) = {{0, 0, 0, W, D, base}};
pitch = (W - tfin) / (nfin - 1);
For i In {{0 : nfin - 1}}
  Box(10 + i) = {{i * pitch, 0, base, tfin, D, hfin}};
EndFor
v() = BooleanUnion{{ Volume{{1}}; Delete; }}{{ Volume{{10 : 10 + nfin - 1}}; Delete; }};
eps = 1e-6;
contact() = Surface In BoundingBox {{-eps, -eps, -eps, W + eps, D + eps, eps}};
all() = Boundary{{ Volume{{v()}}; }};
Physical Volume("sink", 1) = {{v()}};
Physical Surface("contact", 2) = {{contact()}};
Physical Surface("convection", 3) = {{all()}};
Physical Surface("convection", 3) -= {{contact()}};
// finer cells near the heated contact face
Field[1] = Distance;
Field[1].SurfacesList = {{contact()}};
Field[2] = Threshold;
Field[2].InField = 1;
Field[2].SizeMin = lc / 3;
Field[2].SizeMax = lc;
Field[2].DistMin = base / 2;
Field[2].DistMax = base + hfin / 2;
Background Field = 2;
Mesh.MeshSizeExtendFromBoundary = 0;
Mesh.MeshSizeFromPoints = 0;
Mesh.MeshSizeFromCurvature = 0;
"""
    open(os.path.join(out, "heatsink.geo"), "w").write(heatsink)
    run(gmsh, out, "heatsink.geo", "-0", "-o", os.path.join(src, "heatsink_check.geo_unrolled"))

    # --- cantilever beam: mesh + 4-step displacement (vector) + stress (scalar), as a solver writes
    Lb = r2(rnd.uniform(1.6, 2.4))
    amp = r2(rnd.uniform(0.02, 0.05))   # tip deflection at the last step
    # bending in -y (seen in the default view, looking down z); Euler-Bernoulli shape normalised to 1 at the tip: x^2 (3 Lb - x) / (2 Lb^3)
    shape = f"x*x*(3*{Lb}-x)/(2*{Lb}^3)"
    steps = []
    for s in range(1, 5):
        a = r2(amp * s / 4)
        steps.append(f"""Plugin(NewView).NumComp = 3;
Plugin(NewView).Run;
Plugin(MathEval).View = PostProcessing.NbViews - 1;
Plugin(MathEval).Expression0 = "0";
Plugin(MathEval).Expression1 = "-{a}*{shape}";
Plugin(MathEval).Expression2 = "-0.4*{a}*{shape}";
Plugin(MathEval).Run;
Delete View[PostProcessing.NbViews - 2];
View[PostProcessing.NbViews - 1].Name = "Displacement";
""")
    beam = f"""SetFactory("OpenCASCADE");
Box(1) = {{0, 0, 0, {Lb}, 0.1, 0.2}};
Physical Volume("beam", 1) = {{1}};
Physical Surface("clamped", 2) = {{1}};
Mesh.MeshSizeMax = 0.04;
Mesh 3;
{''.join(steps)}
Combine TimeStepsByViewName;
PostProcessing.SaveMesh = 1;
Save View[0] "{os.path.join(out, 'beam.msh')}";
Delete View[0];
Plugin(NewView).NumComp = 1;
Plugin(NewView).Run;
Plugin(MathEval).View = 0;
Plugin(MathEval).Expression0 = "{r2(rnd.uniform(180, 260))}*({Lb}-x)*Fabs(z-0.1)/0.1";
Plugin(MathEval).Expression1 = "";
Plugin(MathEval).Expression2 = "";
Plugin(MathEval).Run;
Delete View[0];
View[0].Name = "von Mises stress [MPa]";
PostProcessing.SaveMesh = 0;
Save View[0] "{os.path.join(out, 'beam_stress.msh')}";
"""
    open(os.path.join(src, "beam.geo"), "w").write(beam)
    run(gmsh, src, "beam.geo", "-0")

    # --- broken script: a plate with four holes; the error sits on line `bad_line`
    hx = [r2(rnd.uniform(0.15, 0.3)), r2(rnd.uniform(0.7, 0.85))]
    lines = ["// Plate with four mounting holes (2D), for a plane-stress model",
             "lc = 0.03;", "Point(1) = {0, 0, 0, lc};", "Point(2) = {1, 0, 0, lc};",
             "Point(3) = {1, 0.6, 0, lc};", "Point(4) = {0, 0.6, 0, lc};",
             "Line(1) = {1, 2};", "Line(2) = {2, 3};", "Line(3) = {3, 4};", "Line(4) = {4, 1};",
             "Curve Loop(1) = {1, 2, 3, 4};", "r = 0.05;", "holes[] = {};"]
    k = 10
    for i, (x, y) in enumerate([(hx[0], 0.15), (hx[1], 0.15), (hx[1], 0.45), (hx[0], 0.45)]):
        lines += [f"// hole {i + 1}", f"c = newp; Point(c) = {{{x}, {y}, 0, lc/2}};",
                  f"Point(c+1) = {{{x}+r, {y}, 0, lc/2}}; Point(c+2) = {{{x}-r, {y}, 0, lc/2}};",
                  f"Circle({k}) = {{c+1, c, c+2}}; Circle({k + 1}) = {{c+2, c, c+1}};",
                  f"Curve Loop({i + 2}) = {{{k}, {k + 1}}}; holes[] += {i + 2};"]
        k += 2
    bad_line = len(lines) + 1
    lines += ["Plane Surface(1) = {1, holes[] ;",                  # the error: a missing closing brace
              "Physical Surface(\"plate\") = {1};",
              "Physical Curve(\"clamped\") = {4};"]
    open(os.path.join(out, "broken.geo"), "w").write("\n".join(lines) + "\n")

    # --- parts.geo: a flange blank (plate + through-hole tool); the GUI bores it and fillets an edge.
    # Place the cylinder slightly off-center so Box(1) and Cylinder(2) have distinct volume center markers.
    Lp, Wp, Tp = r2(rnd.uniform(0.8, 1.2)), r2(rnd.uniform(0.5, 0.8)), r2(rnd.uniform(0.1, 0.2))
    Rh = r2(rnd.uniform(0.1, 0.16))
    parts = f"""// Flange blank: the bore and the edge fillet are made interactively.
SetFactory("OpenCASCADE");
Box(1) = {{0, 0, 0, {Lp}, {Wp}, {Tp}}};
Cylinder(2) = {{{r2(Lp * 0.62)}, {r2(Wp * 0.56)}, -0.1, 0, 0, {r2(Tp + 0.2)}, {Rh}}};
"""
    open(os.path.join(out, "parts.geo"), "w").write(parts)
    run(gmsh, out, "parts.geo", "-0", "-o", os.path.join(src, "parts_check.geo_unrolled"))

    # --- assembly.step: two blocks bolted face to face with a dowel pin across the joint, exported
    # as three separate, overlapping solids (as a CAD assembly arrives): Coherence makes it conformal
    a1, a2, b, c = r2(rnd.uniform(0.6, 0.9)), r2(rnd.uniform(0.4, 0.7)), r2(rnd.uniform(0.4, 0.6)), r2(rnd.uniform(0.3, 0.5))
    rp = r2(rnd.uniform(0.05, 0.08))
    asm = f"""SetFactory("OpenCASCADE");
Box(1) = {{0, 0, 0, {a1}, {b}, {c}}};
Box(2) = {{{a1}, 0, 0, {a2}, {b}, {c}}};
Cylinder(3) = {{{r2(a1 * 0.6)}, {r2(b / 2)}, {r2(c / 2)}, {r2(a1 * 0.4 + a2 * 0.6)}, 0, 0, {rp}}};
"""
    open(os.path.join(src, "assembly.geo"), "w").write(asm)
    run(gmsh, src, "assembly.geo", "-0", "-o", os.path.join(out, "assembly.step"), "-format", "step")
    # the script the engineer works in: the STEP file merged into the OpenCASCADE kernel (Coherence and
    # meshing commands made in the GUI are appended here)
    open(os.path.join(out, "assembly.geo"), "w").write(
        '// Pump bracket assembly as received from CAD (STEP): blocks and dowel pin overlap.\n'
        'SetFactory("OpenCASCADE");\nMerge "assembly.step";\n')

    # --- duct.geo: 2D flow past a cylinder (built-in kernel): an inlet block to be meshed structured
    # in the GUI, a channel with a boundary layer on the cylinder driven by ONELAB parameters
    xc, yc = r2(rnd.uniform(0.18, 0.26)), r2(rnd.uniform(0.19, 0.22))
    hw0, ratio0 = rnd.choice([0.002, 0.0025, 0.003]), rnd.choice([1.15, 1.2, 1.25])
    duct = f"""// Channel flow past a cylinder (2D, incompressible CFD). Surface 1: the inlet block; surface 2:
// the channel with the cylinder, a boundary layer of quads around it.
DefineConstant[
  hwall = {{{hw0}, Min 0.0005, Max 0.01, Step 0.0005, Name "Boundary layer/1First layer [m]"}}
  ratio = {{{ratio0}, Min 1.05, Max 1.5, Step 0.05, Name "Boundary layer/2Growth ratio"}}
  blt = {{0.015, Min 0.005, Max 0.04, Step 0.005, Name "Boundary layer/3Thickness [m]"}}
  lc = {{0.03, Min 0.01, Max 0.06, Step 0.005, Name "Mesh/Size far from the cylinder [m]"}}
];
Lin = 0.3; L = 2.2; H = 0.41; r = 0.05; xc = {xc}; yc = {yc};
Point(1) = {{-Lin, 0, 0, lc}}; Point(2) = {{0, 0, 0, lc}}; Point(3) = {{L, 0, 0, lc}};
Point(4) = {{L, H, 0, lc}}; Point(5) = {{0, H, 0, lc}}; Point(6) = {{-Lin, H, 0, lc}};
Line(1) = {{1, 2}}; Line(2) = {{2, 3}}; Line(3) = {{3, 4}}; Line(4) = {{4, 5}};
Line(5) = {{5, 6}}; Line(6) = {{6, 1}}; Line(7) = {{2, 5}};
Point(10) = {{xc, yc, 0, lc / 4}}; Point(11) = {{xc + r, yc, 0, lc / 4}}; Point(12) = {{xc, yc + r, 0, lc / 4}};
Point(13) = {{xc - r, yc, 0, lc / 4}}; Point(14) = {{xc, yc - r, 0, lc / 4}};
Circle(8) = {{11, 10, 12}}; Circle(9) = {{12, 10, 13}}; Circle(10) = {{13, 10, 14}}; Circle(11) = {{14, 10, 11}};
Curve Loop(1) = {{1, 7, 5, 6}};
Plane Surface(1) = {{1}};
Curve Loop(2) = {{2, 3, 4, -7}};
Curve Loop(3) = {{8, 9, 10, 11}};
Plane Surface(2) = {{2, 3}};
Physical Curve("inlet", 1) = {{6}};
Physical Curve("outlet", 2) = {{3}};
Physical Curve("walls", 3) = {{1, 2, 4, 5}};
Physical Curve("cylinder", 4) = {{8, 9, 10, 11}};
Physical Surface("fluid", 5) = {{1, 2}};
Field[1] = BoundaryLayer;
Field[1].CurvesList = {{8, 9, 10, 11}};
Field[1].Size = hwall;
Field[1].Ratio = ratio;
Field[1].Thickness = blt;
Field[1].Quads = 1;
BoundaryLayer Field = 1;
"""
    open(os.path.join(out, "duct.geo"), "w").write(duct)
    run(gmsh, out, "duct.geo", "-2", "-o", os.path.join(src, "duct_check.msh"))

    px, py = r2(rnd.uniform(0.8, 1.6)), r2(rnd.uniform(0.5, 1.2))
    pts = [(0, 0), (px, 0), (px, py), (0, py)]
    params = {
        "seed": seed,
        "bracket": {"L": L, "W": W, "T": T, "H": H, "R": R, "F": F},
        "heatsink_nfin_default": nfin, "heatsink_nfin_new": rnd.choice([n for n in range(4, 11) if n != nfin]),
        "beam_length": Lb, "broken_line": bad_line,
        "size_factor": rnd.choice([0.25, 0.28, 0.3, 0.32, 0.35]),
        "clip_d": r2(-rnd.uniform(0.3, 0.7) * L),
        "displacement_factor": rnd.choice([20, 25, 30, 35, 40]),
        "intervals": rnd.choice([6, 7, 9, 11, 13]),
        "isovalue": r2(rnd.uniform(0.25, 0.6) * 200 * Lb),
        "phys_name": rnd.choice(["inlet", "wall_left", "support", "load_face", "rim"]) + f"_{rnd.randint(10, 99)}",
        # the Box must be finer than the script's Threshold field (up to lc >= 0.004) over a wide part
        # of the sink, and stop well short of its depth (0.04): a Box that changes nothing, or one
        # whose bounds do not matter, would hide a wrong Box field
        "box_vin": rnd.choice([0.002, 0.0025]),
        "box_xmax": r2(rnd.uniform(0.015, 0.025)),
        "cut_d": r2(-Lb / 2),
        "fillet_r": r2(rnd.uniform(0.02, 0.04)),
        "nparts": rnd.choice([3, 4, 5, 6]),
        "bl_hwall": rnd.choice([v for v in (0.001, 0.0015, 0.002, 0.004) if v != hw0]),
        "bl_ratio": rnd.choice([v for v in (1.1, 1.3, 1.35) if v != ratio0]),
        "nx": rnd.randint(9, 16), "ny": rnd.randint(7, 13),
        "npts": rnd.choice([40, 50, 60, 80]),
        "range_max": rnd.choice([150, 200, 250, 300]),
        "points": ", ".join(f"({x}, {y})" for x, y in pts),
    }
    json.dump(params, open(os.path.join(out, "params.json"), "w"), indent=1)
    subprocess.run(["rm", "-rf", src])
    print(json.dumps(params))
    print(info[-400:])


if __name__ == "__main__":
    main()
