"""Local unit-test adapter package; never included in task runtime bundles."""

import runpy
from pathlib import Path

_canonical = (
    Path(__file__).resolve().parents[4] / "environment/resources/orange_runtime"
)
__path__.append(str(_canonical))
CONTRACT_VERSION = runpy.run_path(str(_canonical / "__init__.py"))["CONTRACT_VERSION"]
