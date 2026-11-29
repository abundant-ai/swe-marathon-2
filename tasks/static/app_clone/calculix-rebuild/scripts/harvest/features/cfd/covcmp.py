#!/usr/bin/env python3
"""covcmp.py <base_summary> <merged_summary> <targets.txt>: per-file line coverage before -> after"""
import json, sys
b = {f['filename']: f for f in json.load(open(sys.argv[1]))['files']}
m = {f['filename']: f for f in json.load(open(sys.argv[2]))['files']}
t = open(sys.argv[3]).read().split()
cb = cm = tt = 0
for x in t:
    if x not in b: continue
    fb, fm = b[x], m[x]
    cb += fb['line_covered']; cm += fm['line_covered']; tt += fb['line_total']
    if fm['line_covered'] != fb['line_covered'] or fb['line_covered'] < fb['line_total']:
        print(f"{x:28s} {fb['line_covered']:5d} -> {fm['line_covered']:5d} / {fb['line_total']}")
print(f"TARGETS {cb} -> {cm} / {tt}  ({100*cb/tt:.1f}% -> {100*cm/tt:.1f}%)")
print(f"ALL ccx {json.load(open(sys.argv[1]))['line_covered']} -> {json.load(open(sys.argv[2]))['line_covered']}")
