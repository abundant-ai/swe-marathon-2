"""The Hamiltonian of the job (PM7, PM6, AM1 or PM3), fixed for the whole process.

run.py reads the keyword line before any other module is imported and puts the method into PM7_METHOD, so the
parameter tables (params.py) are built once for that method.  The flags mirror MOPAC's method_pm7 / method_pm6 /
method_am1 / method_pm3; PM6_FAMILY is MOPAC's "method_pm6 .or. method_pm7" test.

FEATHER is MOPAC's l_feather: on for PM7, and for PM6 when MOZYME is used (run_param.F90: `index(keywrd, " MOZ") /= 0
.and. index(keywrd, " PM6") /= 0`).  The protein single points are references of MOZYME runs, so the linear-scaling
path switches it on for PM6 (set_feather).
"""

import os

NAME = os.environ.get("PM7_METHOD", "PM7").upper()
if NAME not in ("PM7", "PM6", "AM1", "PM3"):
    raise ValueError("unsupported Hamiltonian " + NAME)
PM7 = NAME == "PM7"
PM6 = NAME == "PM6"
AM1 = NAME == "AM1"
PM3 = NAME == "PM3"
PM6_FAMILY = PM6 or PM7
FEATHER = PM7

# htype of setup_nhco (moldat.F90): the N-H-C=O torsion constant of each method
HTYPES = {"PM7": 3.1595, "PM6": 2.5, "AM1": 3.3191, "PM3": 7.1853}
HTYPE = HTYPES[NAME]


def set_feather(on):
    """MOPAC's l_feather for this process (see the module docstring)."""
    global FEATHER
    FEATHER = bool(on)


def from_keywords(line):
    """The method named on a MOPAC keyword line (PM7 if none is named)."""
    words = line.upper().split()
    for m in ("PM6", "AM1", "PM3", "PM7"):
        if m in words:
            return m
    return "PM7"
