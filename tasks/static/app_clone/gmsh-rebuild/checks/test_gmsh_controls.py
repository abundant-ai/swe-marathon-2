"""Check control isolation against the pinned Gmsh source without compiling 24 builds."""

import runpy
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]
DRIVER = TASK / "scripts/cua/controls/mutate_gmsh.py"


def test_isolated_mutations(tmp_path: Path) -> None:
    """Apply each edit independently and verify exactly the intended source delta."""
    driver = runpy.run_path(str(DRIVER))
    controls = driver["MUTATIONS"]
    ids = {
        c["id"]
        for path in (TASK / "tests/cua/sessions").glob("*.toml")
        for c in tomllib.loads(path.read_text())["criterion"]
    }
    assert {c[0] for c in controls} == ids
    paths = {name for _, files, *_ in controls + driver["INJECTION"] for name in files}
    with tarfile.open(TASK / "solution/upstream-sources.tar.xz") as source:
        originals = {
            name: source.extractfile("gmsh/" + name)
            .read()
            .decode(errors="surrogateescape")
            for name in paths
        }
    for name, text in originals.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, errors="surrogateescape")

    for cid, files, old, new, _ in controls:
        subprocess.run([sys.executable, DRIVER, tmp_path, "--only", cid], check=True)
        for name, text in originals.items():
            path = tmp_path / name
            expected = text.replace(old, new) if name in files else text
            assert path.read_text(errors="surrogateescape") == expected, (cid, name)
            if name in files:
                assert text != expected, cid
                path.write_text(text, errors="surrogateescape")

    # Existing all-defect and injection controls must still work together.
    result = subprocess.run(
        [sys.executable, DRIVER, tmp_path, "--inject"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.count("applied ") == len(controls) + len(driver["INJECTION"])
