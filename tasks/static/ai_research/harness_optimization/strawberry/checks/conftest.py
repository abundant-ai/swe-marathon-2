"""Load only trusted author inputs and the same libraries staged for the images."""

import shutil
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / "tests"),
    str(ROOT / "common"),
    str(ROOT / "tests/private/lib"),
    str(ROOT / "solution"),
]


@pytest.fixture(scope="session")
def private_data(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Lay the private inputs out as the grading image does.

    In the source tree each visit's check file is packed in one archive, so
    that no answer key ships as loose code. The image build puts the files
    back; this does the same in a temporary copy and leaves the tree alone.

    Args:
        tmp_path_factory: Session-wide temporary directory source.
    Returns:
        Data root with the manifest, background and complete visit folders.
    """
    source = ROOT / "tests/private"
    root = tmp_path_factory.mktemp("private")
    shutil.copytree(source / "trajectories", root / "trajectories")
    with tarfile.open(source / "visit_checks.tar") as archive:
        archive.extractall(root / "trajectories", filter="data")
    for name in ("panel.json", "background.json", "personas"):
        (root / name).symlink_to(source / name)
    return root
