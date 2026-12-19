"""Generate solution/solver/pm7/method_data.py: the AM1, PM3 and PM6 tables of the elements the port supports.

usage: extract_method_data.py [--src environment/mopac-src/src] [--out solution/solver/pm7/method_data.py]

SWITCH (models/switch.F90) copies one method's tables into the arrays MOPAC uses.  This script reads the same
tables from the vendored source: models/parameters_for_{AM1,PM3,PM6}_C.F90 (element data, Gaussian core-core terms,
v_par) and the bond parameters alpb/xfac from models/alpb_and_xfac_{am1,pm3}.F90 and the alpb_and_xfac_pm6 routine.
Element parameters are written under the PM7 names the port uses (uss7, zs7, ...); a method without d orbitals has no
zd7.  PM3 has no zsn/zpn/zdn/f0sd/g2sd tables (SWITCH leaves those arrays as they are; they matter only for transition
metals, which PM3 does not cover here).
"""

import argparse
import pprint
import re
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
ELEMENTS = (
    1,
    6,
    7,
    8,
    9,
    15,
    16,
    17,
    35,
    13,
    14,
    33,
    53,
    22,
    26,
    27,
    28,
    29,
    40,
    42,
    46,
    47,
)
PM7_NAMES = (
    "uss7 upp7 udd7 zs7 zp7 zd7 betas7 betap7 betad7 gss7 gsp7 gpp7 gp27 hsp7 polvo7 poc_7 zsn7 zpn7 zdn7 f0sd7 g2sd7 alp7"
).split()
NAMES = {
    "AM1": dict(
        zip(
            PM7_NAMES,
            "ussam1 uppam1 uddam1 zsam1 zpam1 zdam1 betasa betapa betada gssam1 gspam1 gppam1 gp2am1 hspam1 polvolam1 "
            "- zsnam1 zpnam1 zdnam1 f0sdam1 g2sdam1 alpam1".split(),
        )
    ),
    "PM3": dict(
        zip(
            PM7_NAMES,
            "usspm3 upppm3 - zspm3 zppm3 - betasp betapp - gsspm3 gsppm3 gpppm3 gp2pm3 hsppm3 polvolpm3 "
            "- - - - - - alppm3".split(),
        )
    ),
    "PM6": dict(
        zip(
            PM7_NAMES,
            "uss6 upp6 udd6 zs6 zp6 zd6 betas6 betap6 betad6 gss6 gsp6 gpp6 gp26 hsp6 polvo6 poc_6 zsn6 zpn6 zdn6 "
            "f0sd6 g2sd6 alp6".split(),
        )
    ),
}
GUESS = {"AM1": "guesa", "PM3": "guesp", "PM6": "gues6"}
FILES = {
    "AM1": "parameters_for_AM1_C.F90",
    "PM3": "parameters_for_PM3_C.F90",
    "PM6": "parameters_for_PM6_C.F90",
}
NUM = r"([-+]?[\d.]+(?:[dDeE][-+]?\d+)?)"


def num(txt):
    return float(txt.lower().replace("d", "e"))


def strip_comments(text):
    return "\n".join(line.split("!")[0] for line in text.splitlines())


def parse(src: Path, method):
    text = strip_comments((src / "models" / FILES[method]).read_text())
    back = {v: k for k, v in NAMES[method].items() if v != "-"}
    params = {z: {} for z in ELEMENTS}
    for m in re.finditer(r"data\s+(\w+)\(\s*(\d+)\s*\)\s*/\s*" + NUM + r"\s*/", text):
        name, z, v = m.group(1), int(m.group(2)), num(m.group(3))
        if z in params and name in back:
            params[z][back[name]] = v
    guess = {z: {k: [0.0] * 4 for k in (1, 2, 3)} for z in ELEMENTS}
    g = GUESS[method]
    for m in re.finditer(
        r"data\s+" + g + r"([123])\(\s*(\d+)\s*,\s*(\d)\s*\)\s*/\s*" + NUM + r"\s*/",
        text,
    ):
        k, z, j, v = int(m.group(1)), int(m.group(2)), int(m.group(3)), num(m.group(4))
        if z in guess:
            guess[z][k][j - 1] = v
    if method == "PM6":
        btext = text[text.index("subroutine alpb_and_xfac_pm6") :]
    else:
        btext = strip_comments(
            (src / "models" / ("alpb_and_xfac_%s.F90" % method.lower())).read_text()
        )
    alpb, xfac = {}, {}
    for m in re.finditer(r"(alpb|xfac)\(\s*(\d+)\s*,\s*(\d+)\s*\)\s*=\s*" + NUM, btext):
        kind, i, j, v = m.group(1), int(m.group(2)), int(m.group(3)), num(m.group(4))
        if i in ELEMENTS and j in ELEMENTS:
            (alpb if kind == "alpb" else xfac)[(i, j)] = v
    v_par = {}
    if method == "PM6":
        for m in re.finditer(
            r"data\s+v_par6\(\s*(\d+)\s*\)\s*/\s*" + NUM + r"\s*/", text
        ):
            v_par[int(m.group(1))] = num(m.group(2))
    # an element exists in a method when SWITCH gives it a one-center energy (uss < -1 is MOPAC's own test for H)
    supported = sorted(z for z in ELEMENTS if params[z].get("uss7", 0.0) < -1e-6)
    pocord = {42: 1.334} if method == "AM1" else {}
    return dict(
        params={z: params[z] for z in supported},
        guess={z: guess[z] for z in supported},
        alpb={
            k: v
            for k, v in sorted(alpb.items())
            if k[0] in supported and k[1] in supported
        },
        xfac={
            k: v
            for k, v in sorted(xfac.items())
            if k[0] in supported and k[1] in supported
        },
        v_par=v_par,
        pocord=pocord,
        supported=supported,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--src", type=Path, default=TASK / "environment" / "mopac-src" / "src"
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=TASK / "solution" / "solver" / "pm7" / "method_data.py",
    )
    a = ap.parse_args()
    data = {m: parse(a.src, m) for m in ("AM1", "PM3", "PM6")}
    body = [
        '"""AM1, PM3 and PM6 tables (generated by scripts/extract_method_data.py from models/parameters_for_*_C.F90 and\n'
        'models/alpb_and_xfac_*.F90 of the MOPAC source -- do not edit by hand).  Element parameters use the PM7 names."""\n',
        "METHODS = " + pprint.pformat(data, width=110, sort_dicts=True),
    ]
    a.out.write_text("\n\n".join(body) + "\n")
    for m, d in data.items():
        print(
            m,
            "elements",
            d["supported"],
            "alpb",
            len(d["alpb"]),
            "xfac",
            len(d["xfac"]),
            "v_par",
            d["v_par"],
        )
