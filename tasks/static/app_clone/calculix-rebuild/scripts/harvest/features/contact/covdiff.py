#!/usr/bin/env python3
"""per-file coverage of the contact/constraint target files: base -> merged
    covdiff.py <base_summary.json> <merged_summary.json> [--all]"""
import json, re, sys
b = {f["filename"]: f for f in json.load(open(sys.argv[1]))["files"]}
m = {f["filename"]: f for f in json.load(open(sys.argv[2]))["files"]}
pat = re.compile(r"mortar|contact|mpc|rigidbod|coupling|equation|^ties|tiedcont|gentied|gapcond|friction|surfacebeh|"
                 r"surfaceinter|clearance|damping|^gap|spring|dashpot|cyclicsym|distrib|meanrot|umpc|planempc|"
                 r"straightmpc|beammpc|nonlinmpc|changesurf|changefric|changecont|adjustcont|createtied|"
                 r"tiefaccont|nodestied|slavintmortar|massless|checkimpacts|fricheat|frictionheat|gapheat", re.I)
rows = []
for n, f in m.items():
    if pat.search(n) or "--all" in sys.argv:
        bf = b.get(n, {"line_covered": 0})
        if f["line_covered"] != bf["line_covered"] or "--all" in sys.argv:
            rows.append((n, f["line_total"], bf["line_covered"], f["line_covered"]))
rows.sort(key=lambda r: -(r[3] - r[2]))
T = [0, 0, 0]
for n, t, c0, c1 in rows:
    print("%-28s %5d %5d -> %5d  (+%d)" % (n, t, c0, c1, c1 - c0))
tt = sum(f["line_total"] for n, f in m.items() if pat.search(n))
c0 = sum(b.get(n, {"line_covered": 0})["line_covered"] for n in m if pat.search(n))
c1 = sum(f["line_covered"] for n, f in m.items() if pat.search(n))
print("target files: %d lines, %d -> %d covered (%.1f%% -> %.1f%%)" % (tt, c0, c1, 100 * c0 / tt, 100 * c1 / tt))
bt = json.load(open(sys.argv[1])); mt = json.load(open(sys.argv[2]))
print("total: %d -> %d of %d" % (bt["line_covered"], mt["line_covered"], mt["line_total"]))
