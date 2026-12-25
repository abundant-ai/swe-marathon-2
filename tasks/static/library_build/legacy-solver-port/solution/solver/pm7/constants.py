"""Physical constants (MOPAC 'fpcref(1,:)', CODATA 2018 set) and element tables."""

import math

FPC_1 = 1.602176634  # elementary charge (1e-19 C)
FPC_2 = 14.399645478456
A0 = 0.529177210903  # Bohr radius, Angstrom
EV = 27.211386245988  # Hartree in eV
FPC_8 = 2.99792458e10  # speed of light, cm/s
FPC_9 = 23.060547830619029  # eV -> kcal/mol
PI = 3.14159265358979323846

_SYMBOL_LIST = (
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr "
    "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb "
    "Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn"
).split()
SYMBOLS = {z: sym for z, sym in enumerate(_SYMBOL_LIST, start=1)}
ATOMIC_NUMBER = {v.upper(): k for k, v in SYMBOLS.items()}

# trunc_1 / trunc_2 of MOPAC: smooth NDDO -> point-charge transition (l_feather, on for PM7)
TRUNC_1 = 7.0
TRUNC_2 = 0.22

# atomic masses used for the centre of mass of charged species (dipole origin) and for FORCE (MOPAC 'ams')
from .pm7_data import AMS as _AMS  # noqa: E402

MASS = {z: _AMS[z - 1] for z in SYMBOLS}

# covalent radii used by the bonding / connectivity test (atom_radius_covalent)
