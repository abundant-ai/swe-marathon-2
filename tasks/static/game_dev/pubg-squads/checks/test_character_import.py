"""Exercise the importer's package requirements for full bodies and cosmetic sleeves."""

import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest


def test_sleeves_use_the_character_skeleton_without_a_second_physics_body() -> None:
    """Verify the exact partial-mesh import outcome from the UE 5.8 Linux editor."""
    art_import = (
        Path(__file__).resolve().parents[1] / "solution/project/Tools/ridge_art.py"
    )
    with patch.dict(sys.modules, {"unreal": SimpleNamespace()}):
        dependencies = runpy.run_path(str(art_import))["character_dependencies"]
    skeleton, physics = object(), object()
    arms = SimpleNamespace(
        skeleton=skeleton, physics_asset=None, get_name=lambda: "ScoutArms"
    )
    body = SimpleNamespace(
        skeleton=skeleton, physics_asset=physics, get_name=lambda: "RidgeScout"
    )
    assert dependencies(arms, body=False) == [skeleton, arms]
    assert dependencies(body, body=True) == [skeleton, body, physics]
    with pytest.raises(RuntimeError, match="no physics asset"):
        dependencies(arms, body=True)
    arms.skeleton = None
    with pytest.raises(RuntimeError, match="no skeleton"):
        dependencies(arms, body=False)
