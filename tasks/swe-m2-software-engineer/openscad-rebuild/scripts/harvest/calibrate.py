#!/usr/bin/env python3
"""calibrate.py GOLD_REC ALT_REC OUT.json: check compare.py's rules.

Positives: each gold output against the same case recorded with the CGAL backend (an
independent geometry kernel; a faithful rebuild should be at least this close).
Negatives: each gold output against another case's output of the same format whose bytes
differ (a wrong answer should fail). Reports pass rates per format.
"""
import collections
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compare import compare, ext_of  # noqa: E402


def outputs(rec_dir):
    r = {}
    for l in open(f"{rec_dir}/records.jsonl", encoding="utf-8"):
        c = json.loads(l)
        for si, st in enumerate(c["record"]):
            base = f"{rec_dir}/files/{c['group']}/1/{si}"
            for f in st["files"]:
                r[(c["group"], si, f)] = f"{base}/outputs/{f}"
            if st.get("stdout_size"):
                r[(c["group"], si, "stdout")] = f"{base}/stdout"
    return r


def main():
    gold, alt, out = sys.argv[1], sys.argv[2], sys.argv[3]
    G, A = outputs(gold), outputs(alt)
    by_ext = collections.defaultdict(list)
    for k, p in G.items():
        by_ext[ext_of(k[2]) if k[2] != "stdout" else "stdout"].append((k, p))
    rnd = random.Random(0)
    res = collections.defaultdict(lambda: {"pos": [0, 0], "neg": [0, 0], "pos_fail": [], "neg_pass": []})
    limit = int(os.environ.get("PER_EXT", "400"))
    for ext, items in sorted(by_ext.items()):
        sample = items if len(items) <= limit else rnd.sample(items, limit)
        for k, p in sample:
            g = open(p, "rb").read()
            if k in A and os.path.exists(A[k]):
                ok, det = compare(k[2], g, open(A[k], "rb").read())
                res[ext]["pos"][0] += ok
                res[ext]["pos"][1] += 1
                if not ok and len(res[ext]["pos_fail"]) < 15:
                    res[ext]["pos_fail"].append([k[0], k[2], det])
            for _ in range(5):
                k2, p2 = rnd.choice(items)
                c = open(p2, "rb").read()
                if k2[0] != k[0] and c != g:
                    ok, det = compare(k[2], g, c)
                    res[ext]["neg"][0] += ok
                    res[ext]["neg"][1] += 1
                    if ok and len(res[ext]["neg_pass"]) < 15:
                        res[ext]["neg_pass"].append([k[0], k2[0], k[2], det])
                    break
        r = res[ext]
        print(f"{ext:8} positives (CGAL) {r['pos'][0]}/{r['pos'][1]}   negatives passing {r['neg'][0]}/{r['neg'][1]}", flush=True)
    json.dump(res, open(out, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
