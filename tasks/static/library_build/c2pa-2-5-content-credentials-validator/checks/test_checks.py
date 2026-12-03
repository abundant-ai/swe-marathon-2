"""Repository checks that need no private inputs: the scorer fixtures and the collect-step canaries.

Each runs in its own interpreter, because other tasks' suites also import a package named `verifier`.
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _run(script):
    r = subprocess.run(
        [sys.executable, "-I", os.path.join(HERE, script)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr


def test_scorer_fixtures():
    _run("scorer_fixtures.py")


def test_collect_canaries():
    _run("collect_canary.py")
