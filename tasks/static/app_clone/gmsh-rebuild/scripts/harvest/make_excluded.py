#!/usr/bin/env python3
"""Write tests/verifier/data/excluded.json from a harvest round's determinism.json (two gold
recordings, setarch -R, one thread):

  make_excluded.py determinism.json tests/verifier/data/excluded.json

- cases: the gold crashed or timed out (rc 124/134/139), plus upstream API scripts known to print
  process or thread details or to be nondeterministic (probes v1-v3), and import_perf.py (a 570 MB
  mesh, too slow to compare);
- components: per case, the outputs that differed between the two recordings (structure, numbers,
  pixels or bytes), so a case still counts for its other outputs.
The grader also runs the gold twice live and drops whatever differs there.
"""
import json, sys
from pathlib import Path

CRASH = {"124", "134", "137", "139"}
KNOWN = ["api__examples__api__" + n for n in ("multi_process.py", "multi_thread.py", "onelab_run.py",
                                              "fractures.py", "mesh_quality.py", "import_perf.py",
                                              "onelab_run_auto.py", "onelab_test.py")]
d = json.load(open(sys.argv[1]))
cases = sorted({c for c, e in d.items() if e["rc"] in CRASH or e["status"] == "rc-differs"} | set(KNOWN))
comps = {c: sorted(e["bad"]) for c, e in sorted(d.items()) if c not in cases and e["bad"]}
Path(sys.argv[2]).write_text(json.dumps({"cases": cases, "components": comps},
                                        indent=0) + "\n")
print(f"{len(cases)} cases, {sum(map(len, comps.values()))} components in {len(comps)} cases excluded")
