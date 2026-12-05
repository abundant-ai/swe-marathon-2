"""Author-side unit tests of the verifier (not shipped in the task images).

Loads tests/verifier as the package `gmsh_verifier` (another task's checks import a package named
`verifier`; one pytest process may run both), and puts it on sys.path for grade.py and compare.py,
which the verifier runs as scripts.
"""
import importlib.util
import sys
from pathlib import Path

VERIFIER = Path(__file__).resolve().parents[1] / "tests/verifier"

if "gmsh_verifier" not in sys.modules:
    spec = importlib.util.spec_from_file_location("gmsh_verifier", VERIFIER / "__init__.py",
                                                  submodule_search_locations=[str(VERIFIER)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["gmsh_verifier"] = module
    spec.loader.exec_module(module)
if str(VERIFIER) not in sys.path:
    sys.path.insert(0, str(VERIFIER))
