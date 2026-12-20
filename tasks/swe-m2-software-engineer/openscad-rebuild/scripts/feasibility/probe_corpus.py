"""Runs every .scad under a test directory through openscad twice per output kind and reports
determinism, run time, exit codes and output sizes (feasibility probe for the harvest).

    python3 probe_corpus.py SRC_TESTS_DIR OUT_JSON
"""
import hashlib, json, os, re, subprocess, sys, tempfile, time

KINDS = os.environ.get("KINDS", "echo,ast,csg,stl,svg,png").split(",")

def run(scad, kind, tmp):
    out = os.path.join(tmp, "o." + kind)
    args = ["openscad", "-o", out, scad]
    if kind == "stl": args[1:1] = ["--export-format", "asciistl"]
    if kind == "png": args[1:1] = ["--imgsize=320,240", "--viewall", "--autocenter", "--render"]
    t = time.time()
    try:
        p = subprocess.run(args, capture_output=True, timeout=120, cwd=os.path.dirname(scad))
    except subprocess.TimeoutExpired:
        return {"timeout": True}
    dt = time.time() - t
    data = open(out, "rb").read() if os.path.exists(out) else b""
    if os.path.exists(out): os.remove(out)
    err = re.sub(rb"(?m)^Total rendering time:.*$", b"", p.stderr.replace(scad.encode(), b"F"))
    h = hashlib.sha256(data).hexdigest()
    he = hashlib.sha256(err + bytes([p.returncode])).hexdigest()
    return {"rc": p.returncode, "t": round(dt, 3), "size": len(data), "h": h, "he": he}

def main():
    root, dest = sys.argv[1], sys.argv[2]
    files = sorted(os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs if f.endswith(".scad"))
    res = {}
    with tempfile.TemporaryDirectory() as tmp:
        for i, f in enumerate(files):
            r = {}
            for k in KINDS:
                a, b = run(f, k, tmp), run(f, k, tmp)
                a["stable"] = a.get("h") == b.get("h") and not a.get("timeout")
                a["stable_err"] = a.get("he") == b.get("he")
                r[k] = a
            res[os.path.relpath(f, root)] = r
            if i % 50 == 0: print(i, len(files), flush=True)
    json.dump(res, open(dest, "w"), indent=0)

main()
