#!/usr/bin/env bash
# Stage a clean runtime-only Oddish upload bundle into
# experiment/pkg/swe-m2-software-engineering-solidcraft-rebuild.
# Excludes README.md, checks/, scripts/, and experiment/ from the bundle and image contexts.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
task=$(cd "$here/.." && pwd)
src_dir="${1:-$task/experiment/src/solidcraft}"
pkg="$task/experiment/pkg/swe-m2-software-engineering-solidcraft-rebuild"

[ -d "$src_dir" ] || { echo "Missing SolidCraft source checkout: $src_dir" >&2; exit 1; }

bash "$task/scripts/oracle/make_oracle.sh"

if [ ! -f "$task/tests/verifier/upstream.sha256" ]; then
  python3 "$task/scripts/upstream_fingerprints.py" \
    --solidcraft-src "$src_dir" \
    --out "$task/tests/verifier/upstream.sha256"
fi

# Build trimmed oracle source tarball if missing (exact top-level exclusion + all package-inputs.txt preserved!)
oracle_tar="$task/experiment/solidcraft-src.tar.xz"
if [ ! -f "$oracle_tar" ]; then
  echo "Creating trimmed oracle tarball $oracle_tar ..."
  python3 - "$src_dir" <<'PY' | COPYFILE_DISABLE=1 tar --no-xattrs -C "$src_dir" -T - -cJf "$oracle_tar"
import os, pathlib, re, sys
root = pathlib.Path(sys.argv[1])
skip_top = {".git", "tests", "examples", "python", "typescript", "tools", "attribution"}
skip_rel = {
    "docs/screenshots", "docs/penumbra", "docs/design", "docs/book", "docs/render-materials",
    "solidcore/fixtures", "solidcore/crates/solidcore/tests/data", "solidcore/crates/goldens/src/units",
    # Pure #[cfg(test)] / integration-test trees (not compiled by `cargo build -p solidcraft`);
    # explicit Cargo.toml target entrypoints and package-inputs.txt files are preserved below.
    "crates/engine/src/tests",
    "crates/engine/tests",
    "solidcore/crates/solidcore/tests",
    "solidcore/crates/solidcore-ops/tests",
    "solidcore/crates/solidcore-threads/tests",
    "vendor/egui/examples",
}
# Always include every file referenced by any crate's package-inputs.txt (build.rs compile-time inputs)
# and every explicit `path = "*.rs"` target declared in any Cargo.toml so Cargo manifest parsing never fails.
required = set()
for p in root.rglob("package-inputs.txt"):
    if not p.is_file():
        continue
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line and (root / line).is_file():
            required.add(line)
for ct in root.rglob("Cargo.toml"):
    if not ct.is_file():
        continue
    txt = ct.read_text(encoding="utf-8", errors="replace")
    for m in re.finditer(r'path\s*=\s*"([^"]+\.rs)"', txt):
        rel = (ct.parent / m.group(1)).relative_to(root).as_posix()
        if (root / rel).is_file():
            required.add(rel)

emitted = set()
for dirpath, dirnames, filenames in os.walk(root):
    rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
    if rel_dir == ".":
        dirnames[:] = sorted(d for d in dirnames if d not in skip_top)
        for f in sorted(filenames):
            emitted.add(f)
    else:
        dirnames[:] = sorted(d for d in dirnames if f"{rel_dir}/{d}" not in skip_rel)
        for f in sorted(filenames):
            emitted.add(f"{rel_dir}/{f}")

emitted |= required
for rel in sorted(emitted):
    print(rel)
PY
  ls -lh "$oracle_tar"
fi

rm -rf "$pkg"
mkdir -p "$pkg/environment" "$pkg/tests/data/cases" "$pkg/solution"

# Generate case manifest with {ASSETS_DIR} placeholder pointing to /data/assets at runtime
python3 "$task/scripts/harvest/gen_cases.py" "$src_dir" "$pkg/tests/data/cases"
# Rewrite host src_dir prefix inside generated case.json to {ASSETS_DIR}
python3 - "$pkg/tests/data/cases" "$src_dir" <<'PY'
import sys
from pathlib import Path
root, old = Path(sys.argv[1]), sys.argv[2]
for p in root.rglob("case.json"):
    txt = p.read_text(encoding="utf-8")
    if old in txt:
        p.write_text(txt.replace(old, "{ASSETS_DIR}"), encoding="utf-8")
PY

cp "$task/task.toml" "$task/instruction.md" "$pkg/"
cp "$task/environment/Dockerfile" "$task/environment/timer.sh" "$pkg/environment/"
cp "$task/scripts/gold/hardened.c" "$task/scripts/gold/apply_hardening.py" "$pkg/environment/"
printf "**/.git\n**/__pycache__\n" > "$pkg/environment/.dockerignore"

cp "$task/tests/Dockerfile" "$task/tests/test.sh" "$task/tests/verify.py" "$pkg/tests/"
cp -r "$task/tests/verifier" "$task/tests/cua" "$pkg/tests/"
find "$pkg/tests" -name '__pycache__' -exec rm -rf {} +
printf "**/.git\n**/__pycache__\n" > "$pkg/tests/.dockerignore"

cp "$task/solution/solve.sh" "$task/solution/oracle.py" "$task/solution/.reference-key" "$pkg/solution/"
cp -c "$oracle_tar" "$pkg/solution/solidcraft-src.tar.xz" 2>/dev/null || cp "$oracle_tar" "$pkg/solution/solidcraft-src.tar.xz"
find "$pkg" -name '__pycache__' -exec rm -rf {} +
chmod 0644 "$pkg/solution/.reference-key" "$pkg/solution/oracle.py" "$pkg/solution/solidcraft-src.tar.xz"
chmod +x "$pkg/solution/solve.sh" "$pkg/tests/test.sh" "$pkg/tests/cua/cua_stage.sh" "$pkg/tests/cua/inspect.py" "$pkg/tests/cua/make_projects.py"

for forbidden in README.md checks scripts experiment; do
  if [ -e "$pkg/$forbidden" ]; then
    echo "ERROR: forbidden authoring path present in bundle: $pkg/$forbidden" >&2
    exit 1
  fi
done

echo "Staged runtime bundle at: $pkg"
ls -la "$pkg"
