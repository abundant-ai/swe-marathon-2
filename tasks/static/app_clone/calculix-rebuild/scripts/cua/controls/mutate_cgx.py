#!/usr/bin/env python3
"""Negative control for the CUA stage: small, plausible bugs in the reference cgx, each aimed at
one rubric criterion. The CUA stage should catch every one of them.

mutate_cgx.py <cgx/src> [visual]   (edits the source in place; fails if an anchor is not found exactly once)

Expected verdicts (rubric.json): open_results PASS, hardcopy_graph PASS, contour_plots PARTIAL,
deformed_shape PARTIAL, view_render PARTIAL (M3), view_navigate PASS, bc_export PARTIAL, end_to_end PARTIAL,
sets_and_picking FAIL or PARTIAL, prepro_mesh FAIL, errors FAIL, enquire_nodes PARTIAL,
cut_center_zoom PARTIAL, result_display PARTIAL, sweep_body PARTIAL, seeded_postpro FAIL (M1 on every legend), engineer_session FAIL (M4 in the
written support file), result_vectors PARTIAL (M9), result_display PASS, element_types PASS,
dataset_sequence and derived_results not PASS (M1), geometry_ops PASS or PARTIAL (M6 on `prnt se`); reward about 0.46-0.50
(10 criteria, before the last four were added: 0.44-0.50).
"""
import re
import sys
from pathlib import Path

src = Path(sys.argv[1])

MUTATIONS = [
    # contour_plots, end_to_end: the legend's top label is 3 % high (the bands and colours are right)
    ("M1 legend max", "extGL.c", 'else sprintf ( string, "%-10.2e ", bmax);',
     'else sprintf ( string, "%-10.2e ", bmax*1.03);', 2),
    # deformed_shape: `scal d <f>` scales the deformation by f/2
    ("M2 scal d", "setFunktions.c", "if(x!=0.) anim_faktor*=x;", "if(x!=0.) anim_faktor*=x*0.5;", 1),
    # view_render: Toggle Culling Back/Front does nothing
    ("M3 culling", "cgx.c",
     "      glLightModelf(GL_LIGHT_MODEL_TWO_SIDE, lmodel_twoside);\n      glCullFace ( GL_FRONT );\n      }\n"
     "    else\n      {\n      glLightModelf(GL_LIGHT_MODEL_TWO_SIDE, lmodel_oneside);\n      glCullFace ( GL_BACK );",
     "      ;\n      }\n    else\n      {\n      ;", 1),
    # bc_export: `send <set> abq spc <dofs> <value>` drops the set's last node
    ("M4 spc last node", "sendSet.c",
     "        for (j=0; j<set[setNr].anz_n; j++ )\n        {\n          if (compare( format, \"abq\", 3)== 3)\n"
     "          {\n            if( dofstring[i]=='t') fprintf(handle, \"%d, %d, , %s\\n\",set[setNr].node[j], DOFT, val1  );",
     "        for (j=0; j<set[setNr].anz_n-1; j++ )\n        {\n          if (compare( format, \"abq\", 3)== 3)\n"
     "          {\n            if( dofstring[i]=='t') fprintf(handle, \"%d, %d, , %s\\n\",set[setNr].node[j], DOFT, val1  );", 1),
    # errors: an out-of-range dataset (`ds 99`) exits instead of printing an error
    ("M5 ds crash", "cgx.c",
     '      errMsg ("ERROR: Dataset %d not known, max Dataset %d\\n", lc[i], anz->l );',
     '      exit(3);', 1),
    # enquire_nodes: a single Enquire pick prints the value 2 % high (the max/min search is right)
    ("M7 enquire value", "pickFunktions.c", 'printf ("%d v= %e ", name[1], rm);',
     'printf ("%d v= %e ", name[1], rm*1.02);', 1),
    # cut_center_zoom: the Zoom rectangle and `zoom` magnify 20 % less
    ("M8 zoom", "cgx.c", "      if (dx_cur<dy_cur) ds*=dy_cur/2.;\n      else ds*=dx_cur/2.;",
     "      if (dx_cur<dy_cur) ds*=dy_cur/2.*1.25;\n      else ds*=dx_cur/2.*1.25;", 1),
    # result_display: vector-plot arrows are half as long
    ("M9 vector length", "cgx.c", "drawNodes_vector( dsSequence.ds[0], v_dim, entity_v, v_factor*0.025*v_scale",
     "drawNodes_vector( dsSequence.ds[0], v_dim, entity_v, v_factor*0.0125*v_scale", 1),
    # sweep_body: `swep ... tra` makes one division more than asked for
    ("M10 swep div", "copyEntity.c",
     '    sscanf( record, "%*s%*s%*s%*s%*s%*s%d", &ldiv );\n  }\n  else if ((compare(name, "sca", 3) == 3)',
     '    sscanf( record, "%*s%*s%*s%*s%*s%*s%d", &ldiv ); ldiv+=1;\n  }\n  else if ((compare(name, "sca", 3) == 3)', 1),
]

# Visual-only bugs: nothing a terminal prints or a file holds changes, only what is drawn. The
# CUA must catch them from the screenshots (the judge sees the agent's shots). Expected verdicts:
# contour_plots, seeded_postpro and engineer_session not PASS (V1, V3), view_navigate not PASS (V2),
# deformed_shape not PASS (V3); the criteria that only compare numbers or files PASS.
VISUAL = [
    # V1: the model's contour colours are inverted against the legend (the legend is right)
    ("V1 contour colours", "extFunktions.c", "      define_rgb( (float)buf/(steps-1), &r,&g,&b);",
     "      define_rgb( 1.f-(float)buf/(steps-1), &r,&g,&b);", 1),
    # V2: `rot u` turns the model down instead of up
    ("V2 rot u", "cgx.c", "  if (type[0]=='u') rot_u(angle);", "  if (type[0]=='u') rot_u(-angle);", 1),
    # V3: the deformed shape moves the other way in z (displacement values are right)
    ("V3 deformed z", "cgx.c",
     "            n_disp[node[i].nr].nz = node[node[i].nr].nz + lcase[lc].dat[2][node[i].nr] * amplitude;",
     "            n_disp[node[i].nr].nz = node[node[i].nr].nz - lcase[lc].dat[2][node[i].nr] * amplitude;", 1),
]
if len(sys.argv) > 2 and sys.argv[2] == "visual":
    MUTATIONS = VISUAL

for name, f, old, new, count in MUTATIONS:
    p = src / f
    s = p.read_text(errors="surrogateescape")
    n = s.count(old)
    if n != count:
        sys.exit(f"{name}: anchor found {n} times in {f}, expected {count}")
    p.write_text(s.replace(old, new), errors="surrogateescape")
    print(f"applied {name}")

if MUTATIONS is VISUAL:
    sys.exit(0)

# prepro_mesh, sets_and_picking: `prnt se` reports one node too many for the set `all`
p = src / "setFunktions.c"
s = p.read_text(errors="surrogateescape")
pat = re.compile(r'(printf \("%-5d %s stat:%c n:%d e:%d[^;]*?set\[i\]\.flag, )set\[i\]\.anz_n,')
s, n = pat.subn(r"\1set[i].anz_n+(set[i].name[0]=='a'&&set[i].name[1]=='l'&&set[i].name[2]=='l'&&!set[i].name[3]),", s)
if n != 2:
    sys.exit(f"M6 prnt se: {n} anchors, expected 2")
p.write_text(s, errors="surrogateescape")
print("applied M6 prnt se all +1")
