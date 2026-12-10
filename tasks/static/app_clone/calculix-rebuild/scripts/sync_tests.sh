#!/bin/bash
# Copy what the verifier needs from scripts/ into tests/ (the verifier's build context), and nothing
# else: the scripts that rebuild the case bundle and run the GUI sessions, the comparison and
# masking rules, the case lists, the input files those cases name, and the graded case list from
# the dataset packaging. Authoring notes, coverage and run helpers stay out.
#   scripts/sync_tests.sh [graded.jsonl]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); task=$(cd "$here/.." && pwd)
src=$here/harvest; dst=$task/tests/verifier/harvest
rm -rf "$dst"; mkdir -p "$dst"
python3 - "$src" "$dst" <<'PY'
import json, shutil, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(src))
from build_bundle import UPSTREAM_INPUTS
keep = {"build_bundle.py", "gen_cases.py", "mutate_cases.py", "option_cases.py", "cgx_cases.py",
        "compare.py", "normalize.py", "gui_sessions.py", "data/suite.jsonl", "data/cli.jsonl",
        "features/gui/sessions_extra.py", "features/gui/plate.fbd",
        "features/cgx_nz/cases/cube.stl", "features/cgx_nz/cases/two.vol"}
keep |= {str(p.relative_to(src)) for p in (src / "features/gui/src").rglob("*") if p.is_file()}
groups = ["dynamics", "sensitivity", "materials", "control", "thermal", "contact", "cfd", "cgx_am", "cgx_nz", "cgx_gap"]
for g in groups:
    cases = src / "features" / g / "cases.jsonl"
    keep.add(str(cases.relative_to(src)))
    for line in cases.read_text().splitlines():
        if line.strip():
            for f in json.loads(line).get("inputs", []):
                if (g, f) not in UPSTREAM_INPUTS:
                    keep.add(f"features/{g}/{f}")
for rel in sorted(keep):
    s, d = src / rel, dst / rel
    if not s.is_file():
        sys.exit(f"missing input: {rel}")
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(s, d)
print(f"{len(keep)} files")
PY
if [ $# -ge 1 ]; then mkdir -p "$task/tests/verifier/data"; cp "$1" "$task/tests/verifier/data/graded.jsonl"; fi
chmod -R u+rwX,go+rX "$dst"
# no author paths or authoring notes may ship
if grep -rIl -e '/Users/' -e 'claude-501' -e 'scratchpad' "$dst"; then echo "local paths found above" >&2; exit 1; fi
du -sh "$dst"
