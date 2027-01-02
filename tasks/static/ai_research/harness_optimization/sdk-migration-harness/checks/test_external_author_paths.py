"""External packaging and generation preserve source, release and prior outputs."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

TASK = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(TASK / "scripts"), str(TASK / "scripts/fleetgen")]

import external_paths
import fleet
import package


def write(root, name, value):
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(value)
    return p


@pytest.fixture
def trees(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    checkout, release = root / "checkout", root / "release"
    monkeypatch.setattr(package, "TASK", checkout)
    monkeypatch.setattr(external_paths, "CHECKOUT", checkout)
    monkeypatch.setattr(package.sync, "TASK", checkout)
    monkeypatch.setattr(package.sync, "FILES", {})
    monkeypatch.setattr(
        package.sync,
        "TREES",
        {checkout / "environment/staging": checkout / "tests/app/staging"},
    )
    write(checkout, "task.toml", '[task]\nname = "abundant/sdk"\n')
    write(checkout, "instruction.md", "instructions")
    write(checkout, "environment/staging/bin/stagectl", "client")
    write(checkout, "environment/staging/bin/checker", "author comparator")
    write(checkout, "environment/staging/cell/comparator.py", "author comparator")
    write(checkout, "tests/app/staging/bin/stagectl", "client")
    write(checkout, "tests/app/staging/bin/checker", "author comparator")
    write(checkout, "tests/private/outdated.json", "private leftover")
    write(checkout, "solution/gold/outdated.py", "reference leftover")
    write(checkout, "solution/solve.sh", "reference launcher")
    write(release, "tests/private/cases/case.json", "case")
    write(release, "tests/private/fleet/service.py", "service")
    write(release, "tests/private/gen/plugin.py", "plugin")
    write(release, "solution/gold/fingerprint/file.py", "truth")
    return root, checkout, release


def test_runtime_allowlist_modes_and_repeat_preservation(trees):
    root, _, release = trees
    output = root / "bundle"
    result = package.package(release, output)
    bundle = Path(result["bundle"])
    paths = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file()}
    assert paths == {
        "task.toml",
        "instruction.md",
        "environment/staging/bin/stagectl",
        "tests/app/staging/bin/stagectl",
        "tests/private/cases/case.json",
        "tests/private/fleet/service.py",
        "solution/gold/fingerprint/file.py",
        "solution/solve.sh",
    }
    assert (bundle / "environment/staging/bin/stagectl").stat().st_mode & 0o777 == 0o755
    assert (bundle / "tests/private/cases/case.json").stat().st_mode & 0o777 == 0o644
    sentinel = write(bundle, "sentinel", "preserve my file")
    with pytest.raises(FileExistsError):
        package.package(release, output)
    assert sentinel.read_text() == "preserve my file"


@pytest.mark.parametrize("bad", ("checkout", "release", "link", "traversal"))
def test_rejects_overlapping_or_indirect_output(trees, bad):
    root, checkout, release = trees
    link = root / "alias"
    link.symlink_to(root, target_is_directory=True)
    roots = {
        "checkout": checkout,
        "release": release,
        "link": link,
        "traversal": root / ".." / root.name,
    }
    with pytest.raises((OSError, ValueError)):
        package.package(release, roots[bad] / "new")
    assert not (roots[bad] / "new").exists()


def test_rejects_release_symlink_before_creating_output(trees):
    root, _, release = trees
    (release / "tests/private/cases/alias.json").symlink_to(root / "absent")
    with pytest.raises(ValueError, match="not an ordinary bundle entry"):
        package.package(release, root / "new")
    assert not (root / "new").exists()


def test_generation_paths_and_private_plugin_are_checked_preflight(trees):
    root, checkout, release = trees
    plugin = release / "tests/private/gen/plugin.py"
    plugin.write_text("raise AssertionError('plugin must not execute')\n")
    old_report = write(root, "existing.json", "known receipt")
    with pytest.raises(OSError):
        fleet.generate("private", root / "new", old_report, plugin)
    alias = root / "alias.py"
    alias.symlink_to(plugin)
    with pytest.raises(OSError):
        fleet.generate("private", root / "new", root / "new.json", alias)
    with pytest.raises(ValueError, match="disjoint"):
        fleet.generate("staging", checkout / "new", root / "new.json", None)
    assert old_report.read_text() == "known receipt"
    assert not (root / "new").exists()
    assert not (checkout / "new").exists()


@pytest.mark.parametrize("kind", ("staging", "private"))
def test_generation_places_reports_outside_product(trees, monkeypatch, kind):
    root, checkout, release = trees
    plugin = release / "tests/private/gen/plugin.py"
    plugin.write_text(
        "SEED=2\nSERVICES=[('ferry','F1')]\nPEERS=[]\nBANKS=[None]\n"
        "def Strategy(*args): return None\n"
    )
    monkeypatch.setattr(fleet, "STAGING", [("ferry", "F1")])
    monkeypatch.setattr(fleet, "Strategy", lambda *a: None)
    monkeypatch.setattr(
        fleet,
        "draw_spec",
        lambda rng, bank, name, *a: SimpleNamespace(name=name, style="F1"),
    )
    monkeypatch.setattr(
        fleet,
        "build",
        lambda spec, *a: SimpleNamespace(
            spec=spec,
            v2={"service.py": "v2"},
            gold={"service.py": "v3"},
            scenarios=[],
            expect={},
            checks=[],
            report={"service": spec.name, "calls": 1, "limit": 1, "problems": []},
        ),
    )
    out, report = root / "generated", root / "report.json"
    assert fleet.generate(kind, out, report, plugin if kind == "private" else None) == 0
    assert json.loads(report.read_text())[0]["service"] == "ferry"
    if kind == "private":
        assert (out / "tests/private/fleet/ferry/service.py").read_text() == "v2"
        assert [
            p.read_text() for p in (out / "solution/gold").glob("*/service.py")
        ] == ["v3"]
    else:
        assert (out / "ferry/service.py").read_text() == "v2"
        assert not (out / "solution").exists()
    assert not (checkout / "experiment").exists()
    assert not list(out.rglob("report.json"))


def test_excluded_comparators_are_never_followed_and_stale_copy_refuses(trees):
    root, checkout, release = trees
    staged = checkout / "tests/app/staging/bin"
    (staged / "indirect-comparator").symlink_to(root / "absent")
    package.package(release, root / "fresh")
    (staged / "stagectl").write_text("stale product copy")
    with pytest.raises(ValueError, match="stale grader tree"):
        package.package(release, root / "refused")
    assert not (root / "refused").exists()
