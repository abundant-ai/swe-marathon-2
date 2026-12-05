"""The interface gate: does the submitted teacher follow the public contract?"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from craftax_teacher.teacher_api import TEACHER_BYTES, folder_problems

# The unprivileged user that runs submitted Python.
WORKER_UID = 61001
EXPORT_SECONDS = 900
# Largest traced program accepted. A program carries params.npz as
# constants, so it can approach the teacher folder's own size limit.
PROGRAM_BYTES = 2 * TEACHER_BYTES
# Exit status of a training shard that stopped because the submitted score
# did not run or returned a value outside 0 to 1.
SCORE_EXIT = 76
# Exit status of a training shard that stopped because the submitted generate
# did not run.
GENERATE_EXIT = 77
# The one script of ours the worker user runs; it holds no checks.
EXPORT_SCRIPT = next(
    path
    for path in (
        Path("/opt/worker/export_teacher.py"),
        Path(__file__).resolve().parents[1] / "worker" / "export_teacher.py",
    )
    if path.exists()
)


def worker_identity() -> dict[str, Any]:
    """Return the Popen options that run a child as the worker user.

    Returns:
        user, group and extra_groups for the worker when this process is root.
        An empty dict otherwise, which only happens in local development: the
        real entry point refuses to run unless it is root.
    """
    if os.geteuid() != 0:
        return {}
    return {"user": WORKER_UID, "group": WORKER_UID, "extra_groups": []}


def check_files(folder: Path) -> str:
    """Check the submitted folder's shape without running any of it.

    Args:
        folder: The restored /app/teacher.

    Returns:
        "" when the folder is accepted, otherwise the reasons it is not. The
        rules are the package's own `teacher_api.folder_problems`, which the
        solver's training command applies to the same folder before it
        trains: teacher.py is a regular file, no symbolic link at any depth,
        nothing shadows a fixed package, the size limit holds, and
        params.npz (if present) loads without pickle.
    """
    return "; ".join(folder_problems(folder))


def stage(folder: Path, target: Path) -> None:
    """Copy the teacher to a root-owned, world-readable folder for the worker.

    Args:
        folder: The restored submission.
        target: Destination; replaced if it exists. Files keep their execute
            permission. The folder check has already refused any symbolic
            link; one met here all the same is left out, as are special
            files, so nothing outside the folder is ever copied.
    """
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for top, folders, files in os.walk(folder, followlinks=False):
        here = target / Path(top).relative_to(folder)
        for name in folders:
            if not (Path(top) / name).is_symlink():
                (here / name).mkdir(parents=True, exist_ok=True)
        for name in files:
            source, copy = Path(top) / name, here / name
            if source.is_symlink() or not source.is_file():
                continue
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copy)
            os.chmod(copy, 0o755 if source.stat().st_mode & 0o100 else 0o644)
    for path in [target, *target.rglob("*")]:
        if path.is_dir():
            os.chmod(path, 0o755)


def read_handed_file(folder_fd: int, name: str, limit: int) -> bytes | None:
    """Read a file that an unprivileged process left in its own folder.

    The folder belongs to that process, so the name could be a link, a pipe or
    a device by now, and the folder itself could have been swapped. The file
    is therefore opened through a handle on the folder taken before it was
    handed over, never through its path, and links are not followed.

    Args:
        folder_fd: Open handle on the folder, taken while it was still ours.
        name: The file's name inside that folder.
        limit: Largest size accepted, in bytes.

    Returns:
        The file's bytes, or None when the name is missing, is not a regular
        file, or is larger than the limit.
    """
    try:
        handle = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder_fd
        )
    except OSError:
        return None
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        with os.fdopen(handle, "rb", closefd=False) as opened:
            data = opened.read(limit + 1)
        return data if len(data) <= limit else None
    finally:
        os.close(handle)


def export_teacher(
    teacher: Path, learners: int, envs: int, steps: int, seconds: float = EXPORT_SECONDS
) -> tuple[bytes, bytes, str, str]:
    """Trace the submitted score and generate as the worker user.

    Args:
        teacher: The staged teacher folder.
        learners: Learners per device the programs are traced for.
        envs: Environments in a batch.
        steps: Steps of one outer loop.
        seconds: Longest the two traces may take together.

    Returns:
        (score program, generate program, score problem, generate problem). A
        problem is "" on success. The score is traced first: if it fails,
        generate is not tried and its problem stays "".
    """
    workdir = Path(tempfile.mkdtemp(prefix="export-"))
    score_out, generate_out = workdir / "score.bin", workdir / "generate.bin"
    import craftax_teacher

    package_root = str(Path(craftax_teacher.__file__).resolve().parents[1])
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "JAX_PLATFORMS": "cpu",
        "CUDA_VISIBLE_DEVICES": "",
        "PYTHONPATH": package_root,
        "HOME": str(workdir),
    }
    identity = worker_identity()
    folder_fd = os.open(workdir, os.O_RDONLY | os.O_DIRECTORY)
    if identity:
        os.chown(workdir, WORKER_UID, WORKER_UID)
    try:
        done = subprocess.run(
            [
                sys.executable,
                str(EXPORT_SCRIPT),
                str(teacher),
                str(learners),
                str(envs),
                str(steps),
                str(score_out),
                str(generate_out),
            ],
            env=environment,
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=seconds,
            check=False,
            **identity,
        )
        said = done.stderr.strip()[-600:]
    except subprocess.TimeoutExpired:
        said = "not in time"
    score_blob = read_handed_file(folder_fd, score_out.name, PROGRAM_BYTES)
    generate_blob = read_handed_file(folder_fd, generate_out.name, PROGRAM_BYTES)
    os.close(folder_fd)
    shutil.rmtree(workdir, ignore_errors=True)
    if score_blob is None:
        return b"", b"", "score could not be traced: " + said, ""
    if generate_blob is None:
        return score_blob, b"", "", "generate could not be traced: " + said
    return score_blob, generate_blob, "", ""


def _load(blob: bytes, name: str) -> tuple[Any, str]:
    """Open a traced program; return (program, problem)."""
    from jax import export

    try:
        return export.deserialize(bytearray(blob)), ""
    except Exception as error:  # noqa: BLE001 - Any JAX deserialization error fails the gate cleanly.
        return None, f"{name} program does not load: {error}"[:300]


def load_score(blob: bytes, learners: int, envs: int) -> tuple[Any, str]:
    """Open a traced score program and check the shape of what it returns.

    The program is not run here; its first call is in the training process,
    on a GPU beside the learner.

    Returns:
        (program, problem); problem is "" when it returns one array of shape
        [learners, envs].
    """
    program, problem = _load(blob, "score")
    if problem:
        return None, problem
    shapes = [tuple(out.shape) for out in program.out_avals]
    if shapes != [(learners, envs)]:
        return None, f"score must return one value per level, got shapes {shapes}"
    return program, ""


def load_generate(blob: bytes, learners: int, envs: int) -> tuple[Any, str]:
    """Open a traced generate program and check the shapes of what it returns.

    Returns:
        (program, problem); problem is "" when it returns the fields of a
        level with leading axes [learners, envs].
    """
    import jax
    from craftax_teacher import levels as levels_lib

    program, problem = _load(blob, "generate")
    if problem:
        return None, problem
    fields = jax.tree_util.tree_leaves(levels_lib.template())
    wanted = [(learners, envs, *leaf.shape) for leaf in fields]
    shapes = [tuple(out.shape) for out in program.out_avals]
    if shapes != wanted:
        return None, (
            "generate must return one level, a Craftax world state whose "
            f"fields have a level's shapes; it gave {shapes}, not {wanted}"
        )[:600]
    return program, ""


KNOWN_GOOD = '''"""A minimal teacher that follows the contract."""
import jax


@jax.jit
def score(params, rollout, levels, record, ctx):
    """{score_docstring}
    """
    return rollout.reward.sum(axis=0)


@jax.jit
def generate(params, key, parent, record, ctx):
    """{generate_docstring}
    """
    return parent
'''
HARNESS_SECONDS = 300


def known_good_source() -> str:
    """Return a teacher known to follow the contract, with `Teacher`'s docstrings."""
    import inspect

    from craftax_teacher.teacher_api import Teacher

    def indented(name: str) -> str:
        return inspect.getdoc(getattr(Teacher, name)).replace("\n", "\n    ")

    return KNOWN_GOOD.format(
        score_docstring=indented("score"), generate_docstring=indented("generate")
    )


class HarnessError(RuntimeError):
    """The gate itself does not work. This is never a property of a submission."""


def check_harness(learners: int, envs: int, steps: int) -> None:
    """Prove the gate works on a teacher known to be correct, before any submission.

    Raises:
        HarnessError: The known-good teacher failed the trace or a program
            check, so no submission may be judged by this gate.
    """
    folder = Path(tempfile.mkdtemp(prefix="known-good-")) / "teacher"
    folder.mkdir()
    (folder / "teacher.py").write_text(known_good_source())
    for path in (folder.parent, folder):
        os.chmod(path, 0o755)
    os.chmod(folder / "teacher.py", 0o644)
    try:
        score_blob, generate_blob, problem, other = export_teacher(
            folder, learners, envs, steps, HARNESS_SECONDS
        )
        problem = problem or other
        if not problem:
            _, problem = load_score(score_blob, learners, envs)
        if not problem:
            _, problem = load_generate(generate_blob, learners, envs)
    finally:
        shutil.rmtree(folder.parent, ignore_errors=True)
    if problem:
        raise HarnessError(f"The gate failed on a known-good teacher: {problem}")


def idle_runs(shards: list[dict]) -> int:
    """Count training runs in which no generated level entered the replay buffer.

    Such a run is training without the teacher's generate taking part.
    """
    return sum(
        count == 0 for shard in shards for count in shard["generated_levels_admitted"]
    )


def end_worker_processes() -> None:
    """End every process still running as the worker user.

    The trace of the teacher's functions is the only time submitted Python
    runs. This is the last sweep, before a reward is written: nothing of the submission may still be
    running when the result is published. It does nothing when this process
    is not root.
    """
    if os.geteuid() == 0:
        subprocess.run(["pkill", "-9", "-u", str(WORKER_UID)], check=False)
