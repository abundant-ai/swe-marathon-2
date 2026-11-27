"""Assemble both offline game images and the Harbor package from allowlisted files."""

import argparse
import ast
import shutil
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "swe-m2_game-development_nine-floors"


def prepare_kit(source: Path, output: Path) -> None:
    """Export the public world, artwork, schema, controls and observation functions.

    Args:
        source: Extracted upstream game package at the pinned source revision.
        output: New kit directory used as an image build input.
    """
    source = source / "craftax/craftax"
    package = output / "expedition"
    package.mkdir(parents=True)
    shutil.copytree(
        source / "assets", package / "assets", ignore=shutil.ignore_patterns("*.pbz2")
    )
    for name in ("world_gen", "util"):
        (package / name).mkdir()
        (package / name / "__init__.py").touch()
    files = {
        "constants.py": "constants.py",
        "craftax_state.py": "state.py",
        "renderer.py": "graphics.py",
        "world_gen/world_gen.py": "world_gen/world_gen.py",
        "world_gen/world_gen_configs.py": "world_gen/world_gen_configs.py",
        "util/noise.py": "util/noise.py",
        "util/maths_utils.py": "util/maths_utils.py",
    }
    for src, dest in files.items():
        data = (source / src).read_text()
        if src == "constants.py":
            data = data.split(
                "@functools.lru_cache(maxsize=None)\ndef load_all_textures():"
            )[0]
            data = data.replace(
                "from craftax.environment_base.util import load_compressed_pickle, save_compressed_pickle",
                "",
            )
        if src == "renderer.py":
            data = data.split("def render_craftax_text(")[0]
            data = data.replace(
                "load_all_textures()[block_pixel_size]",
                "load_all_textures_given_size(block_pixel_size)",
            )
            data = data.replace(
                "def make_craftax_pixel_renderer(",
                "@functools.lru_cache(maxsize=None)\ndef make_craftax_pixel_renderer(",
            )
        data = (
            data.replace("craftax.craftax.game_logic", "expedition.visual_math")
            .replace("craftax.craftax.util.game_logic_utils", "expedition.visual_math")
            .replace("craftax.craftax.craftax_state", "expedition.state")
            .replace("craftax.craftax.", "expedition.")
            .replace("craftax_", "")
        )
        (package / dest).write_text(data)
    utils = (source / "util/game_logic_utils.py").read_text()
    helpers = [
        ast.get_source_segment(utils, node)
        for node in ast.parse(utils).body
        if isinstance(node, ast.FunctionDef)
        and node.name in {"calculate_light_level", "is_boss_vulnerable"}
    ]
    (package / "visual_math.py").write_text(
        "import jax.numpy as jnp\nfrom .util.maths_utils import get_distance_map\n\n"
        + "\n\n".join(helpers)
        + "\n"
    )
    controls = (
        (source / "play_craftax.py")
        .read_text()
        .split("KEY_MAPPING = ", 1)[1]
        .split("\n}", 1)[0]
    )
    (package / "controls.py").write_text(
        "import pygame\nfrom .constants import Action\nKEY_MAPPING = "
        + controls
        + "\n}\n"
    )
    (package / "__init__.py").touch()
    shutil.copy(ROOT / "common/NOTICE", output / "NOTICE")
    for name in ("api.py", "play.py"):
        shutil.copy(ROOT / "common" / name, package / name)
    launcher = output / "play-nine-floors"
    launcher.write_text(
        "#!/usr/bin/env python3\nfrom expedition.play import main\nmain()\n"
    )
    launcher.chmod(0o755)


def package(destination: Path) -> Path:
    """Stage a runtime-only release without modifying the maintained sources.

    Args:
        destination: Parent directory for the package named after the Harbor task.

    Returns:
        Directory that can be passed directly to Oddish and Harbor.
    """
    target = destination / NAME
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        build = Path(tmp)
        with tarfile.open(ROOT / "solution/upstream.tar.gz") as archive:
            archive.extractall(build, filter="data")
        prepare_kit(build / "upstream", build / "kit")
        runtime_files = {
            "environment": (
                ".dockerignore",
                "Dockerfile",
                "requirements.txt",
                "pyproject.toml",
                "resources",
                "rules.py",
            ),
            "tests": (
                ".dockerignore",
                "Dockerfile",
                "judge-requirements.txt",
                "weights.py",
                "test.sh",
                "verify.py",
                "worker.py",
                "compiler.py",
                "verifier",
            ),
            "solution": ("oracle.py", "rules.py", "solve.sh", "upstream.tar.gz"),
        }
        for folder, entries in runtime_files.items():
            output = target / folder
            if output.exists():
                shutil.rmtree(output)
            output.mkdir()
            for entry in entries:
                input_path = ROOT / folder / entry
                if input_path.is_dir():
                    shutil.copytree(
                        input_path,
                        output / entry,
                        ignore=shutil.ignore_patterns(
                            "__pycache__",
                            "*.pyc",
                            ".pytest_cache",
                            ".ruff_cache",
                            ".DS_Store",
                        ),
                    )
                else:
                    shutil.copy2(input_path, output / entry)
        for name in ("environment", "tests"):
            shutil.copytree(build / "kit", target / name / "kit")
        shutil.copy(ROOT / "environment/requirements.txt", target / "tests")
        shutil.copy(ROOT / "solution/upstream.tar.gz", target / "tests")
        for name in ("task.toml", "instruction.md"):
            shutil.copy(ROOT / name, target / name)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=ROOT / "experiment/dist")
    print(package(parser.parse_args().destination))
