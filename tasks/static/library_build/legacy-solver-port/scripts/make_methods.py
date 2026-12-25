"""Hidden cases with another Hamiltonian (AM1, PM3 or PM6) in the areas that already exist (version 47).

Run inside the mopac-linref image:

  docker run --rm -v <task>/tests/private:/src:ro -v <task>/scripts:/scripts:ro -v <out>:/out mopac-linref \
      python3 -u /scripts/make_methods.py /src /out METHOD stepN/case [stepN/case ...]

Every case is an existing hidden case of the area (the seed) with the method keyword PM7 replaced by METHOD; the output
case is named <case>_<method>.  What changes with the method:

* FORCE (kind force): the seed geometry is a PM7 stationary point, so it is first optimized with METHOD
  (`PRECISE EF GNORM=0.01`, same charge and spin keywords) and the FORCE input uses that geometry (Cartesian).
* protein single points (kinds scale, cosmoscale; PM6 only): the reference is the original's MOZYME run of the same input
  (MOZYME added to the keyword line), as for the PM7 protein references.
* everything else: the seed input as it is.

The reference is built from the original's AUX file (and, as for the PM7 references, the main output for the C.I. state
table, the ARC file for Z-matrix internal coordinates and the XYZ profile for reaction paths), with the fields of the
seed reference.  Screening (as make_step7.py / make_step8.py): no error, no fallback converger (except area 11), the
same result when the job is repeated and when it runs with one thread, and for Cartesian molecular inputs on three
rotated and translated copies (rotation-invariant fields), every field within half the area's limit.  Rejected cases
are written to /out/rejected.json with the reason.
"""

import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

import numpy as np

MOPAC = "/build/mopac"
SRC, OUT, METHOD = sys.argv[1], sys.argv[2], sys.argv[3].upper()
CASES = sys.argv[4:]
LISTED = 10
MULT = {
    "SINGLET": 1,
    "DOUBLET": 2,
    "TRIPLET": 3,
    "QUARTET": 4,
    "QUINTET": 5,
    "SEXTET": 6,
    "SEPTET": 7,
    "OCTET": 8,
}
NUM = r"[-+]?\d*\.?\d+(?:[EeDd][-+]?\d+)?"
# half of the limits of each area (verify_core.py), for the screening runs
SP = {
    "heat_of_formation": 1e-4,
    "gradients": 1e-3,
    "atom_charges": 1e-5,
    "ionization_potential": 1e-4,
    "dipole": 1e-4,
}
LIM = {
    "sp": SP,
    "dsp": SP,
    "recovery": SP,
    "opt": {**SP, "geometry": 1e-3},
    "dopt": {**SP, "geometry": 1e-3},
    "force": {"heat_of_formation": 1e-4, "zero_point_energy": 1e-3, "frequencies": 0.2},
    "fmt": {**SP, "geometry": 1e-3},
    "cosmo": {
        "heat_of_formation": 0.05,
        "atom_charges": 2e-3,
        "ionization_potential": 2e-3,
        "dipole": 2e-3,
        "area": 1e-2,
        "volume": 5e-2,
    },
    "cosmograd": {
        "heat_of_formation": 0.05,
        "atom_charges": 2e-3,
        "ionization_potential": 2e-3,
        "dipole": 2e-3,
        "area": 1e-2,
        "volume": 5e-2,
        "gradients": 5e-3,
    },
    "cosmoopt": {
        "heat_of_formation": 0.05,
        "atom_charges": 2e-3,
        "ionization_potential": 2e-3,
        "dipole": 2e-3,
        "area": 1e-2,
        "volume": 5e-2,
        "geometry": 3e-3,
    },
    "ci": {
        "heat_of_formation": 1e-4,
        "atom_charges": 1e-5,
        "ionization_potential": 1e-4,
        "dipole": 1e-4,
        "state_energy": 5e-4,
        "excitation_energy": 5e-4,
        "state_energies": 5e-4,
    },
    "ciopt": {
        "heat_of_formation": 5e-4,
        "state_energy": 5e-4,
        "excitation_energy": 5e-4,
        "geometry": 3e-3,
    },
    "pbc": {
        "heat_of_formation": 1e-3,
        "gradients": 1e-2,
        "atom_charges": 1e-4,
        "ionization_potential": 1e-3,
    },
    "ts": {"heat_of_formation": 1e-3, "frequencies": 1.0, "geometry": 3e-3},
    "path": {"heat_of_formation": 5e-3, "geometry": 3e-3},
    "scale": {"heat_of_formation": 1.0, "atom_charges": 0.02},
    "cosmoscale": {
        "heat_of_formation": 0.5,
        "atom_charges": 0.02,
        "area": 1e-2,
        "volume": 5e-2,
    },
}
FRAME_DEPENDENT = {"gradients"}
BAD = (
    "UNABLE",
    "FAILED",
    "NOT ACHIEVED",
    "ERROR",
    "DEGENERATE ENERGY LEVELS",
    "TOO LARGE",
    "ATOM_EL_MISSING",
)


def scal(t, tag):
    ms = re.findall(re.escape(tag) + r"=\s*(" + NUM + ")", t)
    return float(ms[-1].replace("D", "E")) if ms else None


def blk(t, tag):
    ms = list(re.finditer(re.escape(tag) + r"\[\d+\]=\s*((?:\s*" + NUM + r")+)", t))
    return [float(x.replace("D", "E")) for x in ms[-1].group(1).split()] if ms else None


def dist(x):
    x = np.array(x, float).reshape(-1, 3)
    d = x[:, None] - x[None]
    return np.sqrt((d * d).sum(-1))


def run(name, text, extra=(), threads=None, timeout=900):
    """Run the original on one input; returns the texts of its output files."""
    d = tempfile.mkdtemp(prefix="mm_")
    try:
        open(os.path.join(d, name + ".mop"), "w").write(text)
        for src, dst in extra:
            shutil.copy(src, os.path.join(d, dst))
        env = dict(os.environ)
        if threads:
            env["OMP_NUM_THREADS"] = str(threads)
        try:
            subprocess.run(
                [MOPAC, name + ".mop"],
                cwd=d,
                env=env,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"error": "timeout"}
        res = {}
        for ext in ("aux", "out", "arc", "xyz"):
            p = os.path.join(d, name + "." + ext)
            if os.path.exists(p):
                res[ext] = open(p, errors="replace").read()
        return res
    finally:
        shutil.rmtree(d, ignore_errors=True)


def rot(seed):
    q = np.random.RandomState(seed).randn(4)
    q /= np.linalg.norm(q)
    a, b, c, d = q
    return np.array(
        [
            [a * a + b * b - c * c - d * d, 2 * (b * c - a * d), 2 * (b * d + a * c)],
            [2 * (b * c + a * d), a * a - b * b + c * c - d * d, 2 * (c * d - a * b)],
            [2 * (b * d - a * c), 2 * (c * d + a * b), a * a - b * b - c * c + d * d],
        ]
    )


def cart_rows(text):
    """(head lines, [(el, xyz, flags)]) of a Cartesian .mop with three header lines."""
    L = text.split("\n")
    rows = []
    for ln in L[3:]:
        p = ln.split()
        if not p:
            break
        rows.append(
            (
                p[0],
                np.array([float(p[1]), float(p[3]), float(p[5])]),
                (p[2], p[4], p[6]),
            )
        )
    return L[:3], rows


def write_cart(head, el, xyz, flags):
    body = "\n".join(
        "%-2s %16.10f %s %16.10f %s %16.10f %s"
        % (e, x[0], f[0], x[1], f[1], x[2], f[2])
        for e, x, f in zip(el, xyz, flags)
    )
    return "\n".join(head) + "\n" + body + "\n"


def build(kind, seed, res, keywords):
    """The reference of one run, with the seed's fields."""
    t, out = res.get("aux", ""), res.get("out", "")
    if "HEAT_OF_FORMATION" not in t:
        return {
            "error": "no result: "
            + " ".join(re.findall(r"\*\s+(.*?)\s+\*\n", out)[-2:])[:160]
        }
    bad = [w for w in BAD if w in out]
    if kind != "recovery" and "CONVERGERS ARE NOW FORCED ON" in out:
        bad.append("fallback converger")
    if bad:
        return {"error": "output flags: " + ",".join(bad)}
    r = {"kind": kind, "keywords": keywords}
    for k in seed:
        if k in ("kind", "keywords"):
            continue
        if k == "heat_of_formation":
            r[k] = scal(t, "HEAT_OF_FORMATION:KCAL/MOL")
        elif k == "gradients":
            r[k] = blk(t, "GRADIENTS:KCAL/MOL/ANGSTROM")
        elif k == "atom_charges":
            r[k] = blk(t, "ATOM_CHARGES")
        elif k == "dipole":
            r[k] = scal(t, "DIPOLE:DEBYE")
        elif k == "ionization_potential":
            r[k] = scal(t, "IONIZATION_POTENTIAL:EV")
        elif k == "optimized_geometry":
            r[k] = blk(t, "ATOM_X_OPT:ANGSTROMS")
        elif k == "area":
            r[k] = scal(t, "AREA:SQUARE ANGSTROMS")
        elif k == "volume":
            r[k] = scal(t, "VOLUME:CUBIC ANGSTROMS")
        elif k == "zero_point_energy":
            r[k] = scal(t, "ZERO_POINT_ENERGY:KCAL/MOL")
        elif k == "frequencies":
            fr = blk(t, "VIB._FREQ:CM(-1)")
            if fr is None:
                return {"error": "no frequencies"}
            r[k] = sorted(fr[: len(seed[k])])
        elif k in ("state_energy", "excitation_energy"):
            r[k] = scal(
                t,
                "STATE_ENERGY_ABSOLUTE:EV"
                if k == "state_energy"
                else "STATE_ENERGY_RELATIVE:EV",
            )
        elif k in ("state_energies", "state_multiplicities"):
            rows = []
            if "ABSOLUTE     RELATIVE" in out:
                for ln in out.split("ABSOLUTE     RELATIVE")[-1].splitlines():
                    m = re.match(
                        r"^\s*(\d+)\+?\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(\d+)\+?\s+(\S+)\s*(\S*)",
                        ln,
                    )
                    if m:
                        rows.append((float(m.group(3)), MULT.get(m.group(5), 0)))
            if not rows:
                return {"error": "no state table"}
            n = min(len(rows), LISTED)
            r["state_energies"] = [x[0] for x in rows[:n]]
            r["state_multiplicities"] = [x[1] for x in rows[:n]]
        elif k == "n_configurations":
            m = re.search(r"NO OF CONFIGURATIONS CONSIDERED =\s*(\d+)", out)
            r[k] = int(m.group(1)) if m else None
        elif k == "internal_coordinates":
            L = res.get("arc", "").split("\n")
            idx = [i for i, ln in enumerate(L) if "FINAL GEOMETRY OBTAINED" in ln]
            if not idx:
                return {"error": "no arc"}
            rows = []
            for ln in L[idx[-1] + 4 :]:
                p = ln.split()
                if len(p) < 9 or not re.match(r"^[A-Za-z]{1,2}$", p[0]):
                    break
                rows.append([float(p[1]), float(p[3]), float(p[5])])
            r[k] = rows
        elif k == "path_points":
            frames = re.findall(
                r"HEAT OF FORMATION =\s*("
                + NUM
                + r") KCAL\s*\n((?:\s*[A-Za-z]{1,2}(?:\s+"
                + NUM
                + r"){3}\s*\n)+)",
                res.get("xyz", ""),
            )
            if len(frames) != len(seed[k]):
                return {"error": "profile has %d points" % len(frames)}
            r[k] = [
                {
                    "coordinate": p["coordinate"],
                    "heat_of_formation": float(h),
                    "optimized_geometry": [
                        float(v)
                        for ln in body.strip().splitlines()
                        for v in ln.split()[1:4]
                    ],
                }
                for p, (h, body) in zip(seed[k], frames)
            ]
        elif k == "convergence_status":
            r[k] = "converged"
        else:
            r[k] = seed[
                k
            ]  # elements, variant, limits, n_translation_vectors, state_multiplicity
        if r.get(k) is None:
            return {"error": "missing " + k}
    if kind == "ts" and sum(x < 0 for x in r["frequencies"]) != 1:
        return {"error": "not one imaginary frequency"}
    return r


def spread(kind, a, b, invariant_only):
    """Largest field difference / half limit between two references (inf on any mismatch)."""
    worst, field = 0.0, ""
    for k, tv in LIM[kind].items():
        if invariant_only and k in FRAME_DEPENDENT:
            continue
        if k == "geometry":
            if "optimized_geometry" in a:
                e = float(
                    np.max(
                        np.abs(
                            dist(a["optimized_geometry"])
                            - dist(b["optimized_geometry"])
                        )
                    )
                )
            elif "path_points" in a:
                e = max(
                    float(
                        np.max(
                            np.abs(
                                dist(p["optimized_geometry"])
                                - dist(q["optimized_geometry"])
                            )
                        )
                    )
                    for p, q in zip(a["path_points"], b["path_points"])
                )
            else:
                continue
        elif k == "heat_of_formation" and "path_points" in a:
            e = max(
                abs(p["heat_of_formation"] - q["heat_of_formation"])
                for p, q in zip(a["path_points"], b["path_points"])
            )
        else:
            if k not in a:
                continue
            x, y = (
                np.atleast_1d(np.array(a[k], float)),
                np.atleast_1d(np.array(b[k], float)),
            )
            if x.shape != y.shape:
                return math.inf
            e = float(np.max(np.abs(x - y)))
        if e / (0.5 * tv) > worst:
            worst, field = e / (0.5 * tv), k
    spread.field = field
    return worst


def process(spec):
    step, case = spec.split("/")
    sd = os.path.join(SRC, step, "hidden", case)
    seed = json.load(open(os.path.join(sd, case + ".json")))
    kind = seed["kind"]
    text = open(os.path.join(sd, case + ".mop")).read()
    first = text.split("\n", 1)[0]
    assert first.startswith("PM7 "), first
    extra = [
        (p, os.path.basename(p))
        for p in glob.glob(sd + "/*")
        if not p.endswith((".mop", ".json", ".aux"))
    ]
    name = case + "_" + METHOD.lower()
    kw = METHOD + first[3:]
    text = kw + "\n" + text.split("\n", 1)[1]
    timeout = 3600 if kind in ("scale", "cosmoscale") else 900
    if kind == "force":
        pre_kw = re.sub(r"\bFORCE\b", "EF GNORM=0.01", kw)
        pre = run(name, pre_kw + "\n" + text.split("\n", 1)[1])
        x = blk(pre.get("aux", ""), "ATOM_X_OPT:ANGSTROMS")
        if x is None or any(w in pre.get("out", "") for w in BAD):
            return spec, {"error": "pre-optimization failed"}
        head, rows = cart_rows(text)
        text = write_cart(
            head, [r[0] for r in rows], np.array(x).reshape(-1, 3), [r[2] for r in rows]
        )
    # the reference run: AUX(PRECISION=9) in place of any AUX (printing only; it changes no result), MOZYME for protein single points
    rkw = re.sub(r"\bAUX(\([^)]*\))?", "", kw).rstrip() + " AUX(PRECISION=9)"
    if kind in ("scale", "cosmoscale"):
        rkw += " MOZYME"
    ref_text = rkw + "\n" + text.split("\n", 1)[1]

    def full(r2):
        """reference of one run; for a TS search the frequencies come from a separate PRECISE FORCE run at the
        saddle (final AUX Cartesian coordinates to 13 decimals), as in the brief."""
        if "error" in r2:
            return r2
        if kind != "ts":
            return build(kind, seed, r2, kw)
        x = blk(r2.get("aux", ""), "ATOM_X_OPT:ANGSTROMS")
        if x is None:
            return {"error": "no saddle"}
        fkw = re.sub(r"\bTS\b", "FORCE", re.sub(r"\s*GNORM=\S+", "", rkw))
        hd, rw = cart_rows(ref_text)
        body = "\n".join(
            "%-2s %.13f 1 %.13f 1 %.13f 1" % (r[0], *v)
            for r, v in zip(rw, np.array(x).reshape(-1, 3))
        )
        f = run(name, fkw + "\n" + hd[1] + "\n\n" + body + "\n")
        fr = blk(f.get("aux", ""), "VIB._FREQ:CM(-1)")
        if fr is None:
            return {"error": "no frequencies"}
        merged = dict(r2)
        merged["aux"] = (
            r2["aux"]
            + "\n VIB._FREQ:CM(-1)[%03d]= " % len(fr)
            + " ".join(map(repr, fr))
            + "\n"
        )
        return build(kind, seed, merged, kw)

    res = run(name, ref_text, extra, timeout=timeout)
    if "error" in res:
        return spec, res
    ref = full(res)
    if "error" in ref:
        return spec, ref
    # screening
    checks = [("repeat", run(name, ref_text, extra, timeout=timeout), False)]
    if kind not in ("scale", "cosmoscale"):
        checks.append(
            (
                "one thread",
                run(name, ref_text, extra, threads=1, timeout=timeout),
                False,
            )
        )
    # rotated copies: not for Z-matrix, PDB and periodic inputs, nor for COSMO (its surface depends on the frame)
    cart = (
        kind
        not in ("fmt", "path", "pbc", "cosmo", "cosmograd", "cosmoopt", "cosmoscale")
        and "GEO_DAT" not in kw.upper()
    )
    if cart:
        head, rows = cart_rows(ref_text)
        nrot = 1 if kind in ("scale", "cosmoscale") else 3
        for s in range(1, nrot + 1):
            xyz = np.array([r[1] for r in rows]) @ rot(s).T + np.array([0.3, -0.2, 0.1])
            t2 = write_cart(head, [r[0] for r in rows], xyz, [r[2] for r in rows])
            checks.append(
                ("rotated %d" % s, run(name, t2, extra, timeout=timeout), True)
            )
    worst = 0.0
    for label, r2, inv in checks:
        b = full(r2)
        if "error" in b:
            return spec, {"error": label + ": " + b["error"]}
        # same input: within half the limit; rotated copy: within the limit
        sp = spread(kind, ref, b, inv) * (0.5 if inv else 1.0)
        if sp > 1.0:
            return spec, {
                "error": "%s differs in %s (%.2f of half the limit)"
                % (label, spread.field, sp)
            }
        worst = max(worst, sp)
    od = os.path.join(OUT, step, name)
    os.makedirs(od, exist_ok=True)
    open(os.path.join(od, name + ".mop"), "w").write(text)
    for src, dst in extra:
        shutil.copy(src, os.path.join(od, dst))
    json.dump(ref, open(os.path.join(od, name + ".json"), "w"), indent=1)
    return spec, {"ok": name, "spread": round(worst, 3)}


if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor

    os.makedirs(OUT, exist_ok=True)
    rej = {}
    with ThreadPoolExecutor(int(os.environ.get("NP", "6"))) as ex:
        for spec, r in ex.map(process, CASES):
            print(spec, r, flush=True)
            if "error" in r:
                rej[spec + ":" + METHOD] = r["error"]
    path = os.path.join(OUT, "rejected.json")
    old = json.load(open(path)) if os.path.exists(path) else {}
    old.update(rej)
    json.dump(old, open(path, "w"), indent=1)
