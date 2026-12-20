#!/usr/bin/env python3
"""Turn the OpenSCAD invocations logged from OpenSCAD's own ctest suite
(argv_logger.sh -> invocations.jsonl) into harvest cases.

A case is one OpenSCAD invocation with placeholders instead of paths:
  {DATA}  a writable copy of OpenSCAD's tests/data tree with the files cmake
          generates into the build's tests/data (models, fonts, imports)
  {EXAMPLES}  a copy of OpenSCAD's examples/ folder
  {OUT}   the case's own empty working folder (also the working directory)
Calls that belong to one test (export, then import and render) form a group;
record.py runs a group's calls in order in one {OUT} folder, and the files a
later call reads from {OUT} become that case's fixtures, so every case can be
replayed alone.

usage: suite_cases.py invocations.jsonl cases.jsonl
"""
import collections
import hashlib
import json
import os
import sys

SRC_DATA = "/src/tests/data"
SKIP_EXT = {"nefdbg", "nef3"}  # CGAL debug dumps, not a user format


ROOTS = [(SRC_DATA, "{DATA}"), ("/bc/tests/data", "{DATA}"), ("/src/examples", "{EXAMPLES}"),
         ("/src/libraries", "{LIBRARIES}")]


def sub_path(tok, outdirs):
    for prefix, ph in ROOTS:
        if tok == prefix or tok.startswith(prefix + "/"):
            return ph + tok[len(prefix):]
    for d in outdirs:
        if tok.startswith(d + "/"):
            return "{OUT}/" + tok[len(d) + 1:]
    if tok.startswith("/bc/") or tok.startswith("/src/"):
        raise ValueError("unmapped path " + tok)
    return tok


def sub_token(tok, outdirs):
    # --opt=/path and -Dvar="/path" style tokens
    if tok.startswith("/"):
        return sub_path(tok, outdirs)
    for key in ("=",):
        if key in tok:
            head, _, tail = tok.partition(key)
            if tail.startswith("/"):
                return head + key + sub_path(tail, outdirs)
            for prefix, ph in ROOTS:
                if prefix in tail:
                    return head + key + tail.replace(prefix, ph)
    for prefix, ph in ROOTS:
        tok = tok.replace(prefix, ph)
    return tok


def suite_and_name(parent):
    a = parent
    suite = name = None
    for i, x in enumerate(a):
        if x == "-t" and i + 1 < len(a):
            suite = a[i + 1]
        if x == "-f" and i + 1 < len(a):
            name = a[i + 1]
    script = next((os.path.basename(x) for x in a if x.endswith(".py")), "ctest")
    if suite is None:
        suite = script.replace(".py", "")
        for x in a:
            if x.startswith("--format="):
                suite += "-" + x.split("=", 1)[1].lower()
    if name is None:
        model = next((x for x in a if x.startswith(SRC_DATA)), None)
        name = os.path.basename(model) if model else "misc"
    return script, suite, name


def main():
    rows = [json.loads(l) for l in open(sys.argv[1])]
    groups = collections.OrderedDict()
    for r in rows:
        groups.setdefault(tuple(r["parent"]), []).append(r)
    out = open(sys.argv[2], "w")
    n = skipped = 0
    reasons = collections.Counter()
    for parent, calls in groups.items():
        script, suite, name = suite_and_name(list(parent))
        if script == "ctest":
            # the 15 direct calls (relative output paths, --info) are separate tests
            subgroups = [[c] for c in calls]
        else:
            subgroups = [calls]
        for sg in subgroups:
            # output folders: dirname of every -o path outside the data tree, and cwd
            outdirs = set()
            for c in sg:
                a = c["argv"]
                for i, x in enumerate(a):
                    if x == "-o" and i + 1 < len(a) and a[i + 1].startswith("/bc/"):
                        outdirs.add(os.path.dirname(a[i + 1]))
                outdirs.add(c["cwd"])
            outdirs = sorted(outdirs, key=len, reverse=True)
            gid = hashlib.sha1(json.dumps([parent, [c["argv"] for c in sg]]).encode()).hexdigest()[:10]
            steps = []
            try:
                for c in sg:
                    a = c["argv"]
                    if "--info" in a:
                        raise ValueError("--info")
                    outs = [a[i + 1] for i, x in enumerate(a) if x == "-o" and i + 1 < len(a)]
                    if any(o.rsplit(".", 1)[-1] in SKIP_EXT for o in outs):
                        raise ValueError("cgal-debug-format")
                    argv = [sub_token(x, outdirs) for x in a]
                    stdin = None
                    if not c["stdin_tty"] and "--stdin" in parent:
                        tool = parent.index("/bc/openscad")
                        stdin = sub_path(parent[tool + 1], outdirs)
                    env = {k: sub_token(v, outdirs) for k, v in c["env"].items()
                           if k in ("OPENSCADPATH", "OPENSCAD_FONT_PATH")}
                    steps.append({"argv": argv, "stdin": stdin, "env": env})
            except ValueError as e:
                skipped += 1
                reasons[str(e).split(" ")[0]] += 1
                if "unmapped" in str(e): print("  ", e, file=sys.stderr)
                continue
            rec = {"group": gid, "source": "suite", "driver": script, "suite": suite,
                   "name": name, "steps": steps}
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    print(f"{n} groups, {sum(1 for _ in open(sys.argv[2]))} written, skipped {skipped} {dict(reasons)}")


if __name__ == "__main__":
    main()
