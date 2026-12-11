"""Build hidden cases whose input carries no AUX keyword (the original's optional auxiliary output). Run inside the
mopac-linref image:

  docker run --rm -v <task>/scripts:/scripts:ro -v <task>/tests/private:/refs:ro -v <out>:/out mopac-linref \
      python3 /scripts/make_noaux.py /out

Every other job of the task carries AUX(PRECISION=9), because the references are read from that file. For each source
case below (an existing hidden case) the new case is the same input with the AUX keyword removed (and its own title).
The original is run on the source input (with AUX) and on the new input (without AUX). The reference of the new case is
the stored reference of the source case, kept only when
  * the run with AUX reproduces the stored heat of formation of the source case exactly, and
  * the main output files (.out) of the two runs agree line for line, apart from lines that name the job, the keywords,
    the files or the date and time, and apart from blocks that only the run with AUX prints (with AUX, FORCE also prints
    the dipole of the input geometry): no line of the run without AUX is missing from or different in the run with AUX.
    AUX changes what is written, not what is computed.
Protein single points (area 3): the references are the original's MOZYME results, so both runs add MOZYME, and the
run with AUX must reproduce the stored heat within half of the area's limit (the stored input was written from the
geometry of the reference run). The protein optimization with a fixed number of cycles (area 9) likewise only within half
of its limit (0.25 kcal/mol): the original's own result moves by up to 0.23 kcal/mol between runs. A PDB job keeps its PDB file under the new case's name (GEO_DAT names it).
A source marked bare instead gets a bare AUX keyword in place of AUX(PRECISION=9) (case name with _aux): the AUX file
is then written with the default precision, and the same main-output comparison applies.
Names given after the output folder restrict the run to those source cases.
Output: /out/step<N>/hidden/<case>/<case>.{mop,json[,pdb]}; a log of the comparison is printed.
"""

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

OUT = sys.argv[1] if len(sys.argv) > 1 else "/out"
REFS = "/refs"
MOPAC = "/build/mopac"
SOURCES = [
    (1, "aniline"),
    (1, "pyridine_opt"),
    (2, "toluene"),
    (4, "fixed_urea_opt"),
    (4, "dummy_benzene"),
    (5, "cosmo_methylammonium"),
    (6, "cosmo_grad_methoxy_radical"),
    (7, "d_iodobenzene"),
    (7, "d_silver_fluoride_opt"),
    (8, "ci_formamide_c4r3"),
    (10, "pbc_ptfe_layer"),
    # added for version 23: the input paths of the v22 audit (PDB, plain Z-matrix, protein single point and protein
    # fixed-cycle optimization)
    (4, "pdb_acetate"),
    (4, "zmat_bromomethane"),
    (3, "crambin_1ejg", {"extra": "MOZYME", "heat_tol": 0.5}),
    (9, "bR1ap9_a54_98_c3", {"heat_tol": 0.25}),
    # added for version 34 (v33 audit: the only periodic job without AUX was a layer): a polymer and a crystal
    (10, "pbc_hf_chain"),
    (10, "pbc_ammonia_crystal"),
    # added for version 38 (v35 probe audits): AUX-free optimizations of ordinary, non-standard, linear-group and
    # dummy-atom Z-matrices (before, only the fixed-coordinate optimization was run without AUX)
    (4, "zmat_methanol_opt"),
    (4, "zmat_odd_ethanol_wide_opt"),
    (4, "zmat_linear_chloroacetonitrile_opt"),
    (4, "dummy_pyridine_opt"),
    # and jobs with a bare AUX keyword (default precision) instead of AUX(PRECISION=9); the new case keeps AUX
    (1, "acetate", {"bare": True}),
    (2, "methanethiol", {"bare": True}),
    (4, "zmat_urea_opt", {"bare": True}),
    (6, "cosmo_grad_acetate", {"bare": True}),
    (7, "d_iron_trichloride_opt", {"bare": True}),
]
ONLY = set(sys.argv[2:])
SKIP = re.compile(
    r"AUX|TIME|SECOND|DATE|CPU|WALL|JOB|VERSION|MOPAC|\.MOP|\.ARC|\.AUX|\.OUT|MON |TUE |WED |THU |FRI |SAT |SUN |"
    r"KEYWORD|PRECISION|NOINTER|TITLE|STACK|LICENSE|THREAD",
    re.I,
)


def name_of(source, bare=False):
    tag = "_aux" if bare else "_noaux"
    return source[:-4] + tag + "_opt" if source.endswith("_opt") else source + tag


def run(text, files=None):
    d = tempfile.mkdtemp()
    try:
        open(f"{d}/j.mop", "w").write(text)
        for n, content in (files or {}).items():
            open(f"{d}/{n}", "w").write(content)
        subprocess.run(
            ["env", "-i", "PATH=/usr/bin:/bin", MOPAC, "j.mop"],
            cwd=d,
            capture_output=True,
            timeout=7200,
            check=False,
        )
        out = open(f"{d}/j.out").read() if os.path.exists(f"{d}/j.out") else ""
        aux = open(f"{d}/j.aux").read() if os.path.exists(f"{d}/j.aux") else ""
        return out, aux
    finally:
        shutil.rmtree(d, ignore_errors=True)


def body(out, names):
    keep = []
    for ln in out.splitlines():
        if SKIP.search(ln) or any(n in ln for n in names):
            continue
        keep.append(ln.rstrip())
    return keep


def main():
    for step, src, *opt in SOURCES:
        opt = opt[0] if opt else {}
        if ONLY and src not in ONLY:
            continue
        base = f"{REFS}/step{step}/hidden/{src}"
        ref = json.load(open(f"{base}/{src}.json"))
        lines = open(f"{base}/{src}.mop").read().splitlines()
        bare = opt.get("bare", False)
        case = name_of(src, bare)
        kw = re.sub(r"\s*\bAUX(\([^)]*\))?", " AUX" if bare else "", lines[0]).strip()
        assert ("AUX" in kw.split()) if bare else ("AUX" not in kw.upper())
        pdb_a, pdb_b = {}, {}
        if os.path.exists(f"{base}/{src}.pdb"):
            content = open(f"{base}/{src}.pdb").read()
            assert f'GEO_DAT="{src}.pdb"' in kw
            kw = kw.replace(f'GEO_DAT="{src}.pdb"', f'GEO_DAT="{case}.pdb"')
            pdb_a, pdb_b = {f"{src}.pdb": content}, {f"{case}.pdb": content}
        text = "\n".join([kw, case] + lines[2:]) + "\n"
        extra = opt.get("extra", "")
        out_a, aux_a = run(
            "\n".join([(lines[0] + " " + extra).strip()] + lines[1:]) + "\n", pdb_a
        )
        out_b, aux_b = run(
            "\n".join([(kw + " " + extra).strip()] + text.splitlines()[1:]) + "\n",
            pdb_b,
        )
        m = re.search(r"HEAT_OF_FORMATION:KCAL/MOL=\s*(\S+)", aux_a)
        heat = float(m.group(1).replace("D", "E")) if m else None
        if heat is None:
            # an optimization stopped after a fixed number of cycles (area 9): the heat of the kept geometry as the
            # main output prints it, which is where scripts/make_step9.py reads the reference
            hs = re.findall(
                r"CURRENT (?:BEST )?VALUE OF HEAT OF FORMATION =\s*(-?\d+\.\d+)", out_a
            )
            heat = float(hs[-1]) if hs else None
        tol = opt.get("heat_tol", 0.0)
        same_heat = (
            heat is not None and abs(heat - float(ref["heat_of_formation"])) <= tol
        )
        a, b = body(out_a, (src, case)), body(out_b, (src, case))
        if not a or not b:
            print(f"step{step} {case}: no output", flush=True)
            continue
        ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        diff = [
            (a[i1:i2], b[j1:j2])
            for tag, i1, i2, j1, j2 in ops
            if tag in ("replace", "insert")
        ]
        only_aux = sum(i2 - i1 for tag, i1, i2, j1, j2 in ops if tag == "delete")
        ok = same_heat and (bool(aux_b) if bare else not aux_b) and not diff and len(b) > 20
        print(
            f"step{step} {case:36s} heat {'reproduced' if same_heat else 'NOT REPRODUCED'} (diff {heat - float(ref['heat_of_formation']) if heat is not None else None}); "
            f".out lines {len(a)}/{len(b)}, only with AUX {only_aux}, differing blocks {len(diff)}; aux without AUX: {bool(aux_b)} -> "
            + ("kept" if ok else "DROPPED"),
            flush=True,
        )
        for x, y in diff[:3]:
            print("   <", x, "\n   >", y)
        if not ok:
            continue
        d = f"{OUT}/step{step}/hidden/{case}"
        os.makedirs(d, exist_ok=True)
        open(f"{d}/{case}.mop", "w").write(text)
        for n, content in pdb_b.items():
            open(f"{d}/{n}", "w").write(content)
        rec = dict(ref)
        rec["keywords"] = kw
        json.dump(rec, open(f"{d}/{case}.json", "w"), indent=1)


if __name__ == "__main__":
    main()
