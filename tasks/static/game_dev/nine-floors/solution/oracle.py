"""Install an offline working game from the pinned source archive."""

import shutil
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OracleContext:
    """The oracle's trusted source directory and public application destination."""

    source: Path
    application: Path


def oracle(context: OracleContext) -> None:
    """Install the original game package and its public interface adapter.

    Args:
        context: Paths supplied by the local or Harbor solution runner.
    """
    with tempfile.TemporaryDirectory() as work:
        with tarfile.open(context.source / "upstream.tar.gz") as archive:
            archive.extractall(work, filter="data")
        root = Path(work) / "upstream"
        context.application.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            root / "craftax", context.application / "craftax", dirs_exist_ok=True
        )
        shutil.copy(root / "LICENSE", context.application / "UPSTREAM-LICENSE")
        shutil.copy(context.source / "rules.py", context.application / "rules.py")


if __name__ == "__main__":
    oracle(OracleContext(Path(__file__).resolve().parent, Path("/app/game")))
