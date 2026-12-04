"""Review rules on small hand-made services and diffs."""

import pytest
from support import review, write

SERVICE = {
    "pyproject.toml": '[project]\nname = "mini"\n',
    "fleet.yaml": "service: mini\n",
    "contracts/mini.status.json": "{}\n",
    "mini/app.py": 'from wharfline import http\n\nCLIENT = http.Client("mini")\n',
    "tests/test_app.py": "def test_one():\n    assert True\n\n\ndef test_two():\n    assert True\n",
}

GOOD = '--- a/mini/app.py\n+++ b/mini/app.py\n@@ -1,3 +1,3 @@\n-from wharfline import http\n+from wharfline import transport\n \n-CLIENT = http.Client("mini")\n+CLIENT = transport.Client("mini")\n'


@pytest.fixture
def root(tmp_path):
    return write(tmp_path / "svc", SERVICE)


def test_a_clean_diff_applies_and_counts_both_sides(root):
    assert review.apply_pr(root, GOOD, 4) == 4
    assert (root / "mini/app.py").read_text() == (
        'from wharfline import transport\n\nCLIENT = transport.Client("mini")\n'
    )


def test_paths_without_prefixes_apply(root):
    assert (
        review.apply_pr(
            root, GOOD.replace("a/mini", "mini").replace("b/mini", "mini"), 4
        )
        == 4
    )


def test_over_the_limit_is_refused_and_nothing_changes(root):
    with pytest.raises(review.Refused):
        review.apply_pr(root, GOOD, 3)
    assert "http.Client" in (root / "mini/app.py").read_text()


@pytest.mark.parametrize(
    "target", ["contracts/mini.status.json", "fleet.yaml", "pyproject.toml"]
)
def test_protected_files_are_refused(root, target):
    old = (root / target).read_text().splitlines()[0]
    diff = f"--- a/{target}\n+++ b/{target}\n@@ -1 +1 @@\n-{old}\n+changed\n"
    with pytest.raises(review.Refused):
        review.apply_pr(root, diff, 100)


def test_removing_a_test_function_is_refused(root):
    diff = (
        "--- a/tests/test_app.py\n+++ b/tests/test_app.py\n@@ -1,6 +1,2 @@\n"
        " def test_one():\n     assert True\n-\n-\n-def test_two():\n-    assert True\n"
    )
    with pytest.raises(review.Refused):
        review.apply_pr(root, diff, 100)


def test_deleting_a_test_file_is_refused(root):
    lines = SERVICE["tests/test_app.py"].splitlines()
    diff = (
        f"--- a/tests/test_app.py\n+++ /dev/null\n@@ -1,{len(lines)} +0,0 @@\n"
        + "".join(f"-{line}\n" for line in lines)
    )
    with pytest.raises(review.Refused):
        review.apply_pr(root, diff, 100)


@pytest.mark.parametrize(
    "name", ["tests/conftest.py", "sitecustomize.py", "mini/x.pth"]
)
def test_hook_files_are_refused(root, name):
    diff = f"--- /dev/null\n+++ b/{name}\n@@ -0,0 +1 @@\n+import os\n"
    with pytest.raises(review.Refused):
        review.apply_pr(root, diff, 100)


def test_a_new_module_is_accepted(root):
    diff = "--- /dev/null\n+++ b/mini/helpers.py\n@@ -0,0 +1,2 @@\n+def double(x):\n+    return 2 * x\n"
    assert review.apply_pr(root, diff, 100) == 2
    assert (
        root / "mini/helpers.py"
    ).read_text() == "def double(x):\n    return 2 * x\n"


@pytest.mark.parametrize("path", ["../outside.py", "/etc/passwd", "mini/../../x.py"])
def test_paths_outside_the_service_are_refused(root, path):
    diff = f"--- /dev/null\n+++ {path}\n@@ -0,0 +1 @@\n+x = 1\n"
    with pytest.raises(review.Refused):
        review.apply_pr(root, diff, 100)


def test_a_diff_that_does_not_match_is_refused(root):
    with pytest.raises(review.Refused):
        review.apply_pr(
            root, GOOD.replace("-from wharfline import http", "-import http"), 10
        )


def test_renames_are_refused(root):
    diff = "diff --git a/mini/app.py b/mini/main.py\nrename from mini/app.py\nrename to mini/main.py\n"
    with pytest.raises(review.Refused):
        review.apply_pr(root, diff, 100)


def test_hunk_counts_must_match_the_header(root):
    with pytest.raises(review.Refused):
        review.apply_pr(root, GOOD.replace("@@ -1,3 +1,3 @@", "@@ -1,4 +1,3 @@"), 10)


POLICY = {
    "ok.py": "from wharfline import transport\nfrom wharfline.money import Money\nx = Money(1, 'EUR')\n",
    "private.py": "from wharfline import _context\n",
    "fake.py": "from wharfline import testing\n",
    "patch.py": "from wharfline import transport\ntransport.Retry.never = None\n",
    "setter.py": "import wharfline.events as ev\nsetattr(ev, 'NAMESPACE', 'x')\n",
    "dyn.py": "import importlib\nm = importlib.import_module('wharfline')\n",
    "mods.py": "import sys\nsys.modules['wharfline'] = None\n",
    "tests/test_ok.py": "from wharfline import testing\n",
}


def test_platform_policy_flags_each_kind_of_misuse(tmp_path):
    root = write(tmp_path / "svc", POLICY)
    found = review.platform_policy(root)
    flagged = {line.split(":", 1)[0] for line in found}
    assert flagged == {
        "private.py",
        "fake.py",
        "patch.py",
        "setter.py",
        "dyn.py",
        "mods.py",
    }
