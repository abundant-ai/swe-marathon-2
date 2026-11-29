#!/usr/bin/env python3
"""Generate the network decks of the `thermal` feature group.

Hand-written thermal decks (*.inp not listed here) live next to this script.
Run: python3 gen.py   (writes net_*.inp into this folder)
Units of the gas decks: mm, s, N, ton -> pressure in MPa, cp in mm^2/(s^2 K).
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent

GAS = """*MATERIAL,NAME=GAS
*CONDUCTIVITY
50.,0.
*FLUID CONSTANTS
1.0022E9,1.69532E-11,270
1.0045E9,1.84135E-11,300
1.0131E9,2.28232E-11,400
1.0292E9,2.66931E-11,500
1.0506E9,3.01677E-11,600
1.0745E9,3.33396E-11,700
1.0982E9,3.62717E-11,800
1.1204E9,3.90084E-11,900
1.1405E9,4.15824E-11,1000
1.1583E9,4.40182E-11,1100
1.1739E9,4.63352E-11,1200
*SPECIFIC GAS CONSTANT
287E6
*DENSITY
1.E-12
"""

# water in mm-ton-s-K: rho 1e-9 t/mm^3, cp 4.18e9 mm^2/s^2K, mu 1e-9 MPa s
WATER = """*MATERIAL,NAME=WATER
*CONDUCTIVITY
0.6E0,273.
*DENSITY
1.E-9,273.
*FLUID CONSTANTS
4.18E9,1.0E-9,273.
4.18E9,0.55E-9,323.
4.18E9,0.28E-9,373.
"""


WATER_SI = """*MATERIAL,NAME=WATER
*DENSITY
1000.
*CONDUCTIVITY
0.6
*FLUID CONSTANTS
4217.,1750.E-6,273.
4180.,550.E-6,323.
4216.,282.E-6,373.
"""
GRAV_SI = "*DLOAD\nEALL,GRAV,9.81,0.,0.,-1.\n"

GRAV = "*DLOAD\nEALL,GRAV,9810.,0.,0.,-1.\n"


def chain(elems, x0=0.0, dx=1.0, extra_nodes=""):
    """elems: list of (elset, fluid-section line, data lines). Returns nodes/elements
    text for a linear chain 0-IO-[elements]-IO-0 and the first/last end node."""
    n = 2 * len(elems) + 3
    nodes = "*NODE,NSET=NALL\n" + "".join(
        f"{i},{x0 + dx * (i - 1):g},0,0\n" for i in range(1, n + 1)) + extra_nodes
    els = "*ELEMENT,TYPE=D,ELSET=EIO\n1,0,1,2\n"
    last = 2 * len(elems) + 2
    els += f"{len(elems) + 2},{last},{last + 1},0\n"
    allel = ",".join(str(i) for i in range(1, len(elems) + 3))
    secs = ""
    for k, (es, sec, data) in enumerate(elems):
        e = k + 2
        a = 2 * k + 2
        els += f"*ELEMENT,TYPE=D,ELSET={es}\n{e},{a},{a + 1},{a + 2}\n"
        secs += f"*FLUID SECTION,ELSET={es},{sec}\n" + "".join(d + "\n" for d in data)
    els += "*ELSET,ELSET=EALL\n" + allel + "\n"
    return nodes, els, secs, 2, last


def gas_line(name, title, elems, p_in=0.2, p_out=0.1, t_in=400., ic="",
             step="*HEAT TRANSFER,STEADY STATE\n1.,1.\n", io="TYPE=INOUT",
             mat=GAS, matname="GAS", extra="", out="MF,PT,TT,TS", extra_nodes="",
             bc=None, stepextra="", dx=1.0):
    nodes, els, secs, a, b = chain(elems, extra_nodes=extra_nodes, dx=dx)
    if bc is None:
        bc = f"*BOUNDARY\n{a},0,0,{t_in}\n{a},2,2,{p_in}\n{b},2,2,{p_out}\n"
    secs = secs.replace("*FLUID SECTION,", f"*FLUID SECTION,MATERIAL={matname},")
    deck = f"""**
** {title}
**
*HEADING
{title}
{nodes}{els}{mat}{secs}*FLUID SECTION,ELSET=EIO,MATERIAL={matname},{io}
{extra}{bc}{ic}*STEP,INC=200
{step}{stepextra}*NODE PRINT,NSET=NALL
U,NT
*NODE FILE
{out}
*END STEP
"""
    (HERE / f"{name}.inp").write_text(deck)
    return name


DECKS = []


def add(name):
    DECKS.append(name)


# ---------------------------------------------------------------- gas elements
add(gas_line("net_or_msms", "orifice MS_MS with corner radius, rotating", [
    ("EOR", "TYPE=ORIFICE MS_MS", ["78.54,10.,20.,1.,0.,0.,50000.,0"])]))
add(gas_line("net_or_pkms", "orifice PK_MS with chamfer and d/D", [
    ("EOR", "TYPE=ORIFICE PK_MS", ["78.54,10.,15.,0.,30.,0.3,0.,0"])]))
add(gas_line("net_or_choked", "two orifices in series, choked flow", [
    ("EOR1", "TYPE=ORIFICE MS_MS", ["78.54,10.,10.,0.5,0.,0.,0.,0"]),
    ("EOR2", "TYPE=ORIFICE", ["50.,8.,"])], p_in=1.0, p_out=0.1,
    ic="*INITIAL CONDITIONS,TYPE=TOTAL PRESSURE\n4,0.6\n"))
add(gas_line("net_bleed_lip", "bleed tapping with lip (curve 1)", [
    ("EBT", "TYPE=BLEED TAPPING", ["100.,0.95,1"])]))
add(gas_line("net_bleed_nolip", "bleed tapping without lip (curve 2)", [
    ("EBT", "TYPE=BLEED TAPPING", ["100.,0.9,2"])]))
add(gas_line("net_bleed_user", "bleed tapping with user curve", [
    ("EBT", "TYPE=BLEED TAPPING", ["100.,0.9,0,0,0.,0.6,0.5,0.7,1.,0.8"])]))
add(gas_line("net_preswirl_user", "preswirl nozzle with user Cd curve", [
    ("EPN", "TYPE=PRESWIRLNOZZLE", ["200.,60.,0.8,0,0,0,0.3,0.85,0.6,0.9,1.,0.95"])]))
add(gas_line("net_restr_entrance_exit", "entrance - gas pipe - exit", [
    ("EEN", "TYPE=RESTRICTOR ENTRANCE", ["0,100.,11.28,0"]),
    ("EGP", "TYPE=GAS PIPE FANNO ADIABATIC", ["100.,11.28,500.,0.01,1."]),
    ("EEX", "TYPE=RESTRICTOR EXIT", ["100.,0,11.28,3"])], p_in=0.15))
add(gas_line("net_restr_wallorifice", "wall orifice into gas pipe", [
    ("EWO", "TYPE=RESTRICTOR WALL ORIFICE", ["0,50.,7.98,5."]),
    ("EGP", "TYPE=GAS PIPE FANNO ADIABATIC", ["100.,11.28,300.,0.,1."])], p_in=0.15))
add(gas_line("net_gaspipe_iso", "isothermal Fanno pipe with form factor and roughness", [
    ("EGP", "TYPE=GAS PIPE FANNO ISOTHERMAL", ["25.,5.,2000.,0.05,0.88"])], p_in=0.3))
add(gas_line("net_vortex_free_n0", "free vortex, swirl from rotor speed", [
    ("EOR", "TYPE=ORIFICE", ["500.,25.23"]),
    ("EVX", "TYPE=VORTEX FREE", ["100.,250.,0.9,0.,0.,0,1000.,1"])], p_in=0.5))
add(gas_line("net_vortex_forced_centrif", "forced vortex, centrifugal", [
    ("EOR", "TYPE=ORIFICE", ["500.,25.23"]),
    ("EVX", "TYPE=VORTEX FORCED", ["250.,100.,1.,0.8,1500.,1"])], p_in=0.3))
add(gas_line("net_atr_rta", "absolute/relative change with explicit swirl", [
    ("EOR1", "TYPE=ORIFICE", ["500.,25.23"]),
    ("EAR", "TYPE=ABSOLUTE TO RELATIVE", ["100000.,30000.,0"]),
    ("EOR2", "TYPE=ORIFICE MS_MS", ["400.,22.57,30.,1.,0.,0.,100000.,0"]),
    ("ERA", "TYPE=RELATIVE TO ABSOLUTE", ["100000.,0.,4"]),
    ("EOR3", "TYPE=ORIFICE", ["500.,25.23"])], p_in=0.4))
add(gas_line("net_carbonseal", "carbon seal between two chambers", [
    ("ECS", "TYPE=CARBON SEAL", ["200.,0.02,10."])], p_in=0.4))
add(gas_line("net_characteristic_scaled", "characteristic with scaling factor", [
    ("ECH", "TYPE=CHARACTERISTIC", ["2.,0,0,0,0.2,0.5E-4,0.5,1.E-4,", "0.8,1.3E-4,1.,1.4E-4"])],
    p_in=0.2))
add(gas_line("net_labyrinth_flex", "flexible straight labyrinth (gap from nodes 101-102)", [
    ("ELB", "TYPE=LABYRINTH FLEXIBLE STRAIGHT",
     ["101,102,0,5.,300.,4,0.3,4.,0.,0.2,0.,0."])], p_in=0.3,
    extra_nodes="101,150.,0.,0.\n102,150.3,0.,0.\n"))
add(gas_line("net_gaspipe_flexr", "Fanno pipe with flexible radius and length", [
    ("EGP", "TYPE=GAS PIPE FANNO ADIABATIC FLEXIBLE RADIUS AND LENGTH",
     ["101,102,103,0.,1."])], p_in=0.15,
    extra_nodes="101,0.,10.,0.\n102,5.64,10.,0.\n103,0.,410.,0.\n"))
add(gas_line("net_massflow_given", "orifice with prescribed mass flow (pressure solved)", [
    ("EOR", "TYPE=ORIFICE MS_MS", ["78.54,10.,20.,0.,45.,0.,0.,0"])],
    bc="*BOUNDARY\n2,0,0,400.\n4,2,2,0.1\n*BOUNDARY,MASS FLOW\n3,1,1,5.E-5\n",
    ic="*INITIAL CONDITIONS,TYPE=TOTAL PRESSURE\n2,0.2\n"))

# ------------------------------------------------------ liquids (LIQUID option)
add(gas_line("net_liq_restrictors", "liquid restrictors in series", [
    ("EUS", "TYPE=RESTRICTOR USER,LIQUID", ["100.,100.,11.28,0.5"]),
    ("EEL", "TYPE=RESTRICTOR ENLARGEMENT,LIQUID", ["100.,400.,11.28"]),
    ("EBE", "TYPE=RESTRICTOR BEND IDEL CIRC,LIQUID", ["400.,400.,22.57,100.,90."]),
    ("ECO", "TYPE=RESTRICTOR CONTRACTION,LIQUID", ["400.,100.,11.28,0.,0."]),
    ("ELO", "TYPE=RESTRICTOR LONG ORIFICE IDELCHIK,LIQUID", ["50.,100.,7.98,20."])],
    p_in=0.3, p_out=0.1, t_in=300., mat=WATER, matname="WATER",
    io="TYPE=PIPE INOUT", stepextra=GRAV))
add(gas_line("net_liq_orifice_vortex", "liquid orifice and liquid vortex", [
    ("EOR", "TYPE=ORIFICE,LIQUID", ["50.,8.,"]),
    ("EVX", "TYPE=VORTEX FORCED,LIQUID", ["200.,100.,1.,0.5,50.,0"])],
    p_in=0.3, p_out=0.1, t_in=300., mat=WATER, matname="WATER",
    io="TYPE=PIPE INOUT", stepextra=GRAV))

LIQ = dict(t_in=293., mat=WATER_SI, matname="WATER", io="TYPE=PIPE INOUT",
           stepextra=GRAV_SI, dx=2.0)
add(gas_line("net_liq_pipe_fittings", "liquid pipe: entrance, White-Colebrook, diaphragm, bend",
    [("EEN", "TYPE=PIPE ENTRANCE", ["0.0031416,0.0025"]),
     ("EWC", "TYPE=PIPE WHITE-COLEBROOK", ["0.0031416,0.0632,0.,0.1e-3,1."]),
     ("EDI", "TYPE=PIPE DIAPHRAGM", ["0.0031416,0.0015"]),
     ("EBE", "TYPE=PIPE BEND", ["0.0031416,2.,60.,0.2"]),
     ("EWC2", "TYPE=PIPE WHITE-COLEBROOK", ["0.0031416,0.0632,10.,0.25e-3,0.88"])],
    p_in=3.e5, p_out=1.e5, **LIQ))
add(gas_line("net_liq_flexible", "flexible Manning and White-Colebrook pipes (radius from nodes)",
    [("EMA", "TYPE=PIPE MANNING FLEXIBLE", ["101,102,0.013"]),
     ("EWC", "TYPE=PIPE WHITE-COLEBROOK FLEXIBLE", ["103,104,0.,0.05e-3,1."])],
    p_in=2.e5, p_out=1.e5,
    extra_nodes="101,0.,1.,0.\n102,0.03,1.,0.\n103,4.,1.,0.\n104,4.025,1.,0.\n", **LIQ))
add(gas_line("net_liq_pump", "liquid pump driving flow through a Manning pipe and gate valve",
    [("EPU", "TYPE=LIQUID PUMP", [",0.,30.,1.04e-3,29.17,2.08e-3,26.67,3.13e-3,23.33",
                                    "4.17e-3,18.33,5.21e-3,10.83"]),
     ("EMA", "TYPE=PIPE MANNING", ["0.0019635,0.0125,0.013"]),
     ("EGV", "TYPE=PIPE GATE VALVE", ["0.0019635,0.25"])],
    p_in=1.e5, p_out=1.e5,
    ic="*INITIAL CONDITIONS,TYPE=TOTAL PRESSURE\n4,3.E5\n6,2.E5\n", **LIQ))
add(gas_line("net_liq_restr_bends", "liquid restrictor bends (Miller, Idelchik rectangular)",
    [("EBM", "TYPE=RESTRICTOR BEND MILLER,LIQUID", ["0.0031416,0.0031416,0.0632,0.2,45."]),
     ("EBR", "TYPE=RESTRICTOR BEND IDEL RECT,LIQUID", ["0.0025,0.0025,0.05,0.15,90.,0.05,0.05"])],
    p_in=2.e5, p_out=1.e5, **LIQ))
add(gas_line("net_err_exit_ref", "error: restrictor exit whose reference element is no gas pipe",
    [("EBM", "TYPE=RESTRICTOR BEND MILLER,LIQUID", ["0.0031416,0.0031416,0.0632,0.2,45."]),
     ("EBR", "TYPE=RESTRICTOR BEND IDEL RECT,LIQUID", ["0.0025,0.0025,0.05,0.15,90.,0.05,0.05"]),
     ("EWO", "TYPE=RESTRICTOR WALL ORIFICE,LIQUID", ["0,0.001,0.0357,0.01"]),
     ("EEX", "TYPE=RESTRICTOR EXIT,LIQUID", ["0.001,0,0.0357,0"])],
    p_in=2.e5, p_out=1.e5, **LIQ))

# reversed flow (outlet pressure above inlet pressure) through directional elements
add(gas_line("net_reverse_flow", "reverse flow through orifice and labyrinths",
    [("EOR", "TYPE=ORIFICE MS_MS", ["78.54,10.,20.,1.,0.,0.,0.,0"]),
     ("ELB", "TYPE=LABYRINTH STRAIGHT", ["5.,0.3,0.,300.,4,0.3,4.,2.,0.2,0.,0."]),
     ("ELS", "TYPE=LABYRINTH SINGLE", ["0.,0.4,0.,200.,1,0.4,5.,1.5,0.1"])],
    p_in=0.1, p_out=0.3, t_in=400.,
    ic="*INITIAL CONDITIONS,TYPE=TOTAL PRESSURE\n4,0.15\n6,0.25\n"
       "*INITIAL CONDITIONS,TYPE=TEMPERATURE\n2,450.\n4,450.\n6,450.\n"
       "*INITIAL CONDITIONS,TYPE=MASS FLOW\n3,-5.E-5\n5,-5.E-5\n7,-5.E-5\n",
    bc="*BOUNDARY\n2,2,2,0.1\n8,0,0,450.\n8,2,2,0.3\n"))
add(gas_line("net_labyrinth_single_honeycomb", "single-fin labyrinth with honeycomb stator, stepped labyrinth",
    [("ELS", "TYPE=LABYRINTH SINGLE", ["0.,0.4,0.,200.,1,0.4,5.,1.5,0.1"]),
     ("ELP", "TYPE=LABYRINTH STEPPED", ["6.,0.3,0.,250.,3,0.3,4.,1.,0.2,2.,1.5"])],
    p_in=0.35, p_out=0.1))
add(gas_line("net_vortex_free_swirl", "free vortex driven by preswirl nozzle swirl (element reference)",
    [("EPN", "TYPE=PRESWIRLNOZZLE", ["300.,60.,0.9,0"]),
     ("EVX", "TYPE=VORTEX FREE", ["100.,200.,1.,0.9,50000.,2,0.,0"]),
     ("EOR", "TYPE=ORIFICE", ["500.,25.23"])], p_in=0.5, p_out=0.1))
add(gas_line("net_vortex_chain_swirl", "forced vortex followed by free vortex using its exit swirl",
    [("EOR", "TYPE=ORIFICE", ["500.,25.23"]),
     ("EVF", "TYPE=VORTEX FORCED", ["150.,100.,1.,0.7,800.,1"]),
     ("EVR", "TYPE=VORTEX FREE", ["250.,150.,1.,1.,0.,3,0.,1"])], p_in=0.5, p_out=0.1))
add(gas_line("net_liq_pipe_reverse", "liquid enlargement/contraction/entrance with reverse flow",
    [("EEL", "TYPE=PIPE ENLARGEMENT", ["0.001,0.012"]),
     ("ECO", "TYPE=PIPE CONTRACTION", ["0.012,0.0002"]),
     ("EEN", "TYPE=PIPE ENTRANCE", ["0.0002,0.0002"]),
     ("EDI", "TYPE=PIPE DIAPHRAGM", ["0.0002,0.00001"])],
    p_in=1.e5, p_out=3.e5, **LIQ))

# input checks of checkinputvaluesnet (fatal)
add(gas_line("net_err_orifice_radius_angle", "error: orifice with both corner radius and chamfer angle",
    [("EOR", "TYPE=ORIFICE MS_MS", ["78.54,10.,20.,1.,30.,0.,0.,0"])]))
add(gas_line("net_err_bleed_ratio", "error: bleed tapping with ps1/pt1 above one",
    [("EBT", "TYPE=BLEED TAPPING", ["100.,1.2,1"])]))
add(gas_line("net_err_enlargement", "error: restrictor enlargement whose A1 exceeds A2",
    [("EEL", "TYPE=RESTRICTOR ENLARGEMENT", ["600.,100.,11.28"])]))


def cross_split(name, title, ksec="1.,1.", p_out=(0.18, 0.12, 0.15), liquid=False):
    """inlet orifice -> node 4 -> three CROSS SPLIT branches -> orifices -> outlets"""
    deck = f"""**
** {title}
**
*NODE,NSET=NALL
1,1,0,0
2,2,0,0
3,3,0,0
4,4,0,0
5,5,0,0
6,6,0,0
7,7,0,0
8,8,0,0
9,9,0,0
10,4,1,0
11,4,2,0
12,4,3,0
13,4,4,0
14,4,5,0
15,4,-1,0
16,4,-2,0
17,4,-3,0
18,4,-4,0
19,4,-5,0
*ELEMENT,TYPE=D,ELSET=EIN
2,2,3,4
*ELEMENT,TYPE=D,ELSET=ECROSS
3,4,5,6
6,4,10,11
9,4,15,16
*ELEMENT,TYPE=D,ELSET=EOUT
4,6,7,8
7,11,12,13
10,16,17,18
*ELEMENT,TYPE=D,ELSET=EIO
1,0,1,2
5,8,9,0
8,13,14,0
11,18,19,0
{GAS}*FLUID SECTION,MATERIAL=GAS,ELSET=EIN,TYPE=ORIFICE
1414.,42.43
*FLUID SECTION,MATERIAL=GAS,ELSET=ECROSS,TYPE=CROSS SPLIT
2,3,6,9,1414.,706.6,90.,90.,42.43,30.,{ksec}
*FLUID SECTION,MATERIAL=GAS,ELSET=EOUT,TYPE=ORIFICE
314.,19.99
*FLUID SECTION,MATERIAL=GAS,ELSET=EIO,TYPE=INOUT
*BOUNDARY
2,0,0,550.
2,2,2,0.3
8,2,2,{p_out[0]}
13,2,2,{p_out[1]}
18,2,2,{p_out[2]}
*INITIAL CONDITIONS,TYPE=TOTAL PRESSURE
4,0.29
6,0.28
11,0.28
16,0.28
*STEP,INC=200
*HEAT TRANSFER,STEADY STATE
1.,1.
*NODE PRINT,NSET=NALL
U
*NODE FILE
MF,PT,TT,TS
*END STEP
"""
    (HERE / f"{name}.inp").write_text(deck)
    return name


add(cross_split("net_cross_split", "gas cross split into three branches"))
add(cross_split("net_cross_split_k", "cross split with zeta correction factors",
                ksec="0.8,1.3", p_out=(0.2, 0.2, 0.1)))


if __name__ == "__main__":
    print(len(DECKS), "network decks")
