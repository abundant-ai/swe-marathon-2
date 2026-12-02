"""Task configuration, image inputs, data preparation and the runtime bundle.

These checks run the author scripts against temporary copies of the task, so
they never write into the maintained tree. The reference-run campaign needs
PyTorch and is skipped without it; everything else needs only NumPy.
"""

import hashlib
import importlib.util
import io
import json
import pickle
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

import numpy as np
import pytest

TASK_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = TASK_ROOT.parents[3]
sys.path.insert(0, str(TASK_ROOT / "scripts"))

import make_reference_runs
import package
import prepare_data
from task_paths import (
    PASS_SYSTEM,
    PUBLIC_SEEDS,
    RELEASE_EPOCHS_PER_INCREMENT,
    SYSTEMS,
    task_paths,
)

SECRET = "check-only-secret-0123456789"
AUTHOR_ONLY = ("README.md", "checks", "scripts", "experiment")
ARTIFACTS = ["/app/learner"]
EVALUATION_SEEDS = [123456789, 987654321]
COPY_IGNORE = shutil.ignore_patterns(
    "experiment", "data", "private", "harness", "__pycache__", ".ruff_cache", "*.pyc"
)


def copy_task(destination: Path) -> Path:
    """Copy the maintained task files to a scratch directory.

    Used by the checks that run the packager or the preparation scripts.
    Generated inputs (data, private files, the staged harness) and caches
    are left behind, and an ``experiment/`` folder is added so the checks
    can show it stays out of the bundle.

    Args:
        destination: Directory to create.

    Returns:
        ``destination``, holding the copy.
    """
    shutil.copytree(TASK_ROOT, destination, ignore=COPY_IGNORE)
    (destination / "experiment").mkdir()
    (destination / "experiment" / "notes.txt").write_text("scratch\n", encoding="utf-8")
    return destination


def cifar_archive(path: Path, classes: int, per_class_test: int) -> dict[str, object]:
    """Write a small archive laid out like ``cifar-100-python.tar.gz``.

    Used in place of the real download. Records are pickled with protocol 2
    and byte-string keys, as Python 3 sees the original files, and the
    archive carries the original's stray editor backup file.

    Args:
        path: Archive file to create.
        classes: Number of classes.
        per_class_test: Test images per class; twice as many training images.

    Returns:
        ``md5`` of the archive and the ``test`` record that went into it.
    """
    rng = np.random.default_rng(7)

    def record(per_class: int, label: bytes) -> dict[bytes, object]:
        labels = rng.permutation(np.repeat(np.arange(classes), per_class))
        return {
            b"filenames": [
                f"image_{index:06d}.png".encode() for index in range(labels.size)
            ],
            b"batch_label": label,
            b"fine_labels": [int(value) for value in labels],
            b"coarse_labels": [int(value) // 5 for value in labels],
            b"data": rng.integers(0, 256, size=(labels.size, 3072), dtype=np.uint8),
        }

    test = record(per_class_test, b"testing batch 1 of 1")
    members = {
        "train": pickle.dumps(record(2 * per_class_test, b"training batch 1 of 1"), 2),
        "test": pickle.dumps(test, 2),
        "meta": pickle.dumps({b"fine_label_names": [b"x"] * classes}, 2),
        "file.txt~": b"",
    }
    with tarfile.open(path, "w:gz") as tar:
        for name, content in members.items():
            info = tarfile.TarInfo(f"cifar-100-python/{name}")
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return {"md5": hashlib.md5(path.read_bytes()).hexdigest(), "test": test}


def grader_device_list() -> list[str]:
    """List one device per GPU of the grader's container in task.toml.

    Returns:
        ``cuda:0`` up to ``cuda:<gpus - 1>``.
    """
    config = tomllib.loads((TASK_ROOT / "task.toml").read_text(encoding="utf-8"))
    return [f"cuda:{i}" for i in range(config["verifier"]["environment"]["gpus"])]


def usable_config() -> dict[str, object]:
    """Build a grader configuration the packager accepts for the fixture.

    Returns:
        The fields ``make_reference_runs.py`` writes, with made-up numbers.
    """
    return {
        "seeds": list(EVALUATION_SEEDS),
        "spec": {},
        "late_start": 8,
        "pass_system": PASS_SYSTEM,
        "pass_margin": 0.4,
        "time_limit_seconds": 30.0,
        "devices": grader_device_list(),
        "test_per_class": 50,
    }


def grader_module(name: str) -> object:
    """Import one module of the grader from the maintained tree.

    Args:
        name: Module name below ``verifier``.

    Returns:
        The imported module.
    """
    sys.path.insert(0, str(TASK_ROOT / "tests"))
    try:
        return importlib.import_module(f"verifier.{name}")
    finally:
        sys.path.remove(str(TASK_ROOT / "tests"))


def fake_run(
    path: Path, seed: int, increments: int = 20, accuracy: float = 0.5
) -> None:
    """Write a result file with the harness's layout and made-up accuracies.

    Stands in for a full-length reference run where a check only needs the
    packager to find complete files.

    Args:
        path: File to create; parents are created.
        seed: Seed recorded in the file.
        increments: Number of increments recorded.
        accuracy: Test accuracy recorded at every increment.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "format_version": 1,
        "learner": "incremental_cifar.baselines:base",
        "seed": seed,
        "spec": {
            **package.problem_constants(task_paths(TASK_ROOT)),  # type: ignore[dict-item]
            "num_classes": 5 * increments,
        },
        "class_order": list(range(5 * increments)),
        "increments": [
            {
                "index": index,
                "num_classes": 5 * (index + 1),
                "test_accuracy": accuracy,
                "validation_accuracy": 0.5,
                "seconds": 1.0,
            }
            for index in range(increments)
        ],
    }
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")


@pytest.fixture
def prepared_task(tmp_path: Path) -> Path:
    """Return a task copy with every prepared input in place, all of it fake.

    The data comes from ``prepare_data.py`` run on a small generated
    archive; reference runs, grader files and the configuration are
    stand-ins with the right names and keys. Only the pass system has runs
    for the evaluation seeds, as the calibration leaves them.
    """
    root = copy_task(tmp_path / "task")
    archive = cifar_archive(tmp_path / "archive.tar.gz", classes=10, per_class_test=4)
    assert (
        prepare_data.main(
            [
                "--task-root",
                str(root),
                "--archive",
                str(tmp_path / "archive.tar.gz"),
                "--archive-md5",
                str(archive["md5"]),
                "--split-secret",
                SECRET,
                "--test-per-class",
                "2",
            ]
        )
        == 0
    )
    paths = task_paths(root)
    for system in SYSTEMS:
        for seed in PUBLIC_SEEDS:
            fake_run(paths.public_reference / system / f"seed{seed}.json", seed)
    for seed in EVALUATION_SEEDS:
        fake_run(paths.private_reference / PASS_SYSTEM / f"seed{seed}.json", seed)
    fake_run(
        paths.private_root
        / "replicates"
        / "r1"
        / PASS_SYSTEM
        / f"seed{EVALUATION_SEEDS[0]}.json",
        EVALUATION_SEEDS[0],
        19,
    )
    (paths.private_root / "calibration.json").write_text("{}\n", encoding="utf-8")
    (paths.private_root / "seeds.json").write_text('{"seeds": []}\n', encoding="utf-8")
    paths.config.write_text(json.dumps(usable_config()), encoding="utf-8")
    for name in ("Dockerfile", "test.sh", "verify.py"):
        target = root / "tests" / name
        if not target.exists():
            target.parent.mkdir(exist_ok=True)
            target.write_text("# stand-in\n", encoding="utf-8")
    return root


def bundle_files(result: dict[str, object]) -> set[str]:
    """List the files of a written bundle.

    Args:
        result: The mapping returned by ``package.package``.

    Returns:
        Bundle-relative names with forward slashes.
    """
    bundle = Path(str(result["task_path"]))
    return {
        path.relative_to(bundle).as_posix()
        for path in bundle.rglob("*")
        if path.is_file()
    }


def copy_sources(dockerfile: Path) -> list[str]:
    """Collect the build-context sources of every COPY and ADD instruction.

    Args:
        dockerfile: A Dockerfile.

    Returns:
        The source arguments of each instruction that copies from the build
        context; instructions with ``--from`` copy from another image and
        are left out.
    """
    text = re.sub(r"\\\n", " ", dockerfile.read_text(encoding="utf-8"))
    sources: list[str] = []
    for line in text.splitlines():
        words = line.split()
        if not words or words[0].upper() not in {"COPY", "ADD"}:
            continue
        if any(word.startswith("--from") for word in words):
            continue
        arguments = [word for word in words[1:] if not word.startswith("--")]
        sources += arguments[:-1]
    return sources


def test_task_toml_follows_the_owner_decisions() -> None:
    """task.toml is single-step, GPU-backed, offline apart from the model endpoint."""
    config = tomllib.loads((TASK_ROOT / "task.toml").read_text(encoding="utf-8"))
    assert config["schema_version"] == "1.4"
    assert "steps" not in config
    # Only the learner package is delivered, never the whole workspace.
    assert config["artifacts"] == ARTIFACTS
    assert config["task"]["name"] == "abundant/swe-m2_ai-research_continual-plasticity"
    assert config["task"]["description"].count(".") == 1
    assert isinstance(config["task"]["authors"], list)
    assert config["metadata"]["reward_type"] == "continuous"
    assert "task_rating" not in config["metadata"]

    agent = config["agent"]
    # Two hours, for the 3-epoch version of the task.
    assert agent["timeout_sec"] == 2 * 3600
    instruction = (TASK_ROOT / "instruction.md").read_text(encoding="utf-8")
    assert "You have **2 hours**" in instruction
    assert "1 day" not in instruction and "5 days" not in instruction
    assert agent["user"] not in {"root", ""}
    assert agent["network_mode"] == "allowlist"
    assert len(agent["allowed_hosts"]) == 1
    assert "toronto" not in agent["allowed_hosts"][0]
    assert not agent["allowed_hosts"][0].startswith("*")

    environment = config["environment"]
    assert environment["network_mode"] == "no-network"
    assert environment["gpus"] == 1
    assert environment["gpu_types"] and all(
        "A100" in t or "H100" in t for t in environment["gpu_types"]
    )
    for key in ("cpus", "memory_mb", "storage_mb", "build_timeout_sec"):
        assert environment[key] > 0

    verifier = config["verifier"]
    assert verifier["environment_mode"] == "separate"
    assert verifier["user"] == "root"
    assert verifier["network_mode"] == "no-network"
    assert "allowed_hosts" not in verifier
    # An estimated 6-minute base run gives a backstop of about 31.5 minutes
    # per seed plus one self-check of 15 (see the comment in task.toml);
    # four seeds on the one device must fit one after another, twice over.
    assert verifier["timeout_sec"] >= 2 * (4 * 31.5 + 15) * 60
    assert verifier["environment"]["network_mode"] == "no-network"
    # The grader's learner accounts cover at most eight devices.
    assert 1 <= verifier["environment"]["gpus"] <= 8
    assert verifier["environment"]["gpu_types"] == environment["gpu_types"]


def test_agent_user_exists_in_the_image() -> None:
    """The account named in task.toml is the one the agent Dockerfile creates."""
    config = tomllib.loads((TASK_ROOT / "task.toml").read_text(encoding="utf-8"))
    dockerfile = (TASK_ROOT / "environment" / "Dockerfile").read_text(encoding="utf-8")
    user = config["agent"]["user"]
    assert re.search(rf"useradd [^&\n]*\b{re.escape(user)}\b", dockerfile)
    assert f"chown -R {user}:{user} /app" in dockerfile
    assert config["environment"]["workdir"] == "/app"
    assert "WORKDIR /app" in dockerfile
    # Large files have a writable place outside the delivered workspace, and
    # the documented size command has its tools.
    assert "--create-home" in dockerfile
    assert f"test -w /home/{user}" in dockerfile
    packages = re.search(r"apt-get install[^&]*", dockerfile).group(0).split()  # type: ignore[union-attr]
    assert {"tar", "xz-utils"} <= set(packages)


def test_dockerfiles_copy_only_runtime_inputs() -> None:
    """No Dockerfile copies author-only folders, a parent directory, or a whole context."""
    dockerfiles = [TASK_ROOT / "environment" / "Dockerfile"]
    if (TASK_ROOT / "tests" / "Dockerfile").is_file():
        dockerfiles.append(TASK_ROOT / "tests" / "Dockerfile")
    for dockerfile in dockerfiles:
        sources = copy_sources(dockerfile)
        assert sources, dockerfile
        for source in sources:
            parts = Path(source).parts
            assert ".." not in parts, (dockerfile, source)
            assert source not in {".", "./", "*"}, (dockerfile, source)
            assert not source.startswith(("http://", "https://")), (dockerfile, source)
            for name in AUTHOR_ONLY:
                assert name not in parts, (dockerfile, source)


def test_agent_image_inputs_are_an_allowlist() -> None:
    """The agent build context admits only packages, harness and the public data."""
    lines = [
        line.strip()
        for line in (TASK_ROOT / "environment" / ".dockerignore")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert lines[0] == "*"
    assert {line[1:] for line in lines if line.startswith("!")} == {
        "pyproject.toml",
        "uv.lock",
        "resources",
        "data/cifar-100-python/train",
        "data/cifar-100-python/test",
        "data/cifar-100-python/meta",
    }
    dockerfile = (TASK_ROOT / "environment" / "Dockerfile").read_text(encoding="utf-8")
    assert "torchvision" not in dockerfile
    assert "toronto" not in dockerfile
    project = tomllib.loads(
        (TASK_ROOT / "environment" / "pyproject.toml").read_text(encoding="utf-8")
    )
    dependencies = project["project"]["dependencies"]
    assert all("==" in dependency for dependency in dependencies)
    assert not any(dependency.startswith("torchvision") for dependency in dependencies)
    lock = (TASK_ROOT / "environment" / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "torch"' in lock and 'name = "torchvision"' not in lock


def test_dry_run_bundle_holds_only_runtime_files(tmp_path: Path) -> None:
    """A dry run bundles task.toml, instruction.md, environment/, tests/ and solution/ only."""
    root = copy_task(tmp_path / "task")
    for name in AUTHOR_ONLY:
        assert (root / name).exists()
    result = package.package(root, tmp_path / "dist", allow_unprepared=True)
    files = bundle_files(result)
    assert {"task.toml", "instruction.md", "environment/Dockerfile"} <= files
    assert {name.split("/")[0] for name in files} == {
        "task.toml",
        "instruction.md",
        "environment",
        "tests",
        "solution",
    }
    solution = {
        path.relative_to(TASK_ROOT).as_posix()
        for path in (TASK_ROOT / "solution").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    assert {"solution/solve.sh", "solution/oracle.py"} <= solution
    assert {name for name in files if name.startswith("solution/")} == solution
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in files)
    assert (
        Path(str(result["task_path"])).name == "swe-m2_ai-research_continual-plasticity"
    )
    assert result["files"] == len(files)
    manifest = json.loads(
        (Path(str(result["task_path"])).parent / "BUNDLE_MANIFEST.json").read_text(
            "utf-8"
        )
    )
    assert set(manifest["files"]) == files


def test_staged_harness_is_byte_identical(tmp_path: Path) -> None:
    """The grader's harness copy, staged and bundled, equals the maintained source."""
    root = copy_task(tmp_path / "task")
    stale = root / "tests" / "harness" / "incremental_cifar" / "stale.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("old = True\n", encoding="utf-8")
    cache = root / "environment" / "resources" / "incremental_cifar" / ".ruff_cache"
    cache.mkdir(exist_ok=True)
    (cache / "entry").write_text("cache\n", encoding="utf-8")
    result = package.package(root, tmp_path / "dist", allow_unprepared=True)
    source = TASK_ROOT / "environment" / "resources" / "incremental_cifar"
    expected = {
        path.relative_to(source).as_posix(): path.read_bytes()
        for path in source.rglob("*")
        if path.is_file()
        and not {"__pycache__", ".ruff_cache"} & set(path.parts)
        and path.suffix != ".pyc"
    }
    assert expected
    for copy in (
        root / "tests" / "harness" / "incremental_cifar",
        Path(str(result["task_path"])) / "tests" / "harness" / "incremental_cifar",
    ):
        found = {
            path.relative_to(copy).as_posix(): path.read_bytes()
            for path in copy.rglob("*")
            if path.is_file()
        }
        assert found == expected
    for name in ("pyproject.toml", "uv.lock"):
        assert (root / "tests" / "harness" / name).read_bytes() == (
            TASK_ROOT / "environment" / name
        ).read_bytes()


def test_packager_refuses_assessment_vocabulary(tmp_path: Path) -> None:
    """A solver-readable file that names the grader stops the packager."""
    root = copy_task(tmp_path / "task")
    note = root / "environment" / "resources" / "NOTE.md"
    note.write_text("Shared with the verifier image.\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"environment/resources/NOTE.md:1: verifier"):
        package.package(root, tmp_path / "dist", allow_unprepared=True)
    assert not (tmp_path / "dist").exists()


def test_packager_vocabulary_matches_the_readable_file_check() -> None:
    """The packager and checks/test_solver_visible.py reject the same words."""
    spec = importlib.util.spec_from_file_location(
        "solver_visible_patterns", Path(__file__).with_name("test_solver_visible.py")
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert package.FORBIDDEN.pattern == module.FORBIDDEN.pattern
    assert package.FORBIDDEN.flags == module.FORBIDDEN.flags
    assert package.VOCABULARY_SOURCE == Path(__file__).with_name(
        "test_solver_visible.py"
    )
    # The packager holds no pattern of its own to fall out of date.
    source = (TASK_ROOT / "scripts" / "package.py").read_text(encoding="utf-8")
    assert "re.compile(\n" not in source and "FORBIDDEN = re.compile" not in source


def test_packager_applies_the_whole_vocabulary(tmp_path: Path) -> None:
    """Words the readable-file check added later stop the packager as well."""
    for number, phrase in enumerate(
        ["the evaluation seeds", "a secret half", "the solver sees", "l_best"]
    ):
        root = copy_task(tmp_path / f"task{number}")
        note = root / "environment" / "resources" / "NOTE.md"
        note.write_text(f"About {phrase}.\n", encoding="utf-8")
        with pytest.raises(ValueError, match=r"environment/resources/NOTE.md:1: "):
            package.package(root, tmp_path / "dist", allow_unprepared=True)
    with pytest.raises(ValueError, match="missing vocabulary source"):
        package.load_forbidden(tmp_path / "absent.py")
    (tmp_path / "empty.py").write_text("FORBIDDEN = 'text'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="defines no FORBIDDEN pattern"):
        package.load_forbidden(tmp_path / "empty.py")


def test_packager_refuses_missing_inputs(tmp_path: Path) -> None:
    """Without the dry-run flag, absent data and reference runs stop the packager."""
    root = copy_task(tmp_path / "task")
    with pytest.raises(ValueError) as error:
        package.package(root, tmp_path / "dist", allow_unprepared=False)
    message = str(error.value)
    assert "missing environment/data/cifar-100-python/test" in message
    assert "missing tests/private/data/cifar-100-python/test" in message
    assert "environment/resources/reference_runs/retrained/seed4.json" in message
    assert "tests/private/config.json" in message
    assert not (tmp_path / "dist").exists()


def test_full_bundle_ships_private_inputs_only_under_tests(
    prepared_task: Path, tmp_path: Path
) -> None:
    """With every input prepared, private files appear under tests/private and nowhere else."""
    result = package.package(prepared_task, tmp_path / "dist", allow_unprepared=False)
    files = bundle_files(result)
    private = {name for name in files if name.startswith("tests/private/")}
    assert {
        "tests/private/config.json",
        "tests/private/data/cifar-100-python/train",
        "tests/private/data/cifar-100-python/test",
        f"tests/private/reference/{PASS_SYSTEM}/seed123456789.json",
        f"tests/private/reference/{PASS_SYSTEM}/seed987654321.json",
    } <= private
    assert {name.split("/")[3] for name in private if "/reference/" in name} == {
        PASS_SYSTEM
    }
    assert not any("replicates" in name for name in private)
    assert "tests/private/calibration.json" not in files
    assert "tests/private/seeds.json" not in files
    assert "tests/private/data/split_manifest.json" not in files
    assert "environment/data/SOURCE.json" not in files
    assert {
        "environment/data/cifar-100-python/train",
        "environment/data/cifar-100-python/test",
        "environment/data/cifar-100-python/meta",
        "environment/resources/reference_runs/base/seed0.json",
    } <= files
    bundle = Path(str(result["task_path"]))
    assert (bundle / "environment/data/cifar-100-python/test").read_bytes() != (
        bundle / "tests/private/data/cifar-100-python/test"
    ).read_bytes()
    assert not any(
        "123456789" in name or "987654321" in name
        for name in files
        if name.startswith("environment/")
    )


def test_packager_refuses_private_inputs_in_the_agent_context(
    prepared_task: Path, tmp_path: Path
) -> None:
    """A private file or an evaluation seed under environment/ stops the packager."""
    paths = task_paths(prepared_task)
    leaked = paths.public_data / "extra"
    shutil.copy2(paths.private_data / "test", leaked)
    with pytest.raises(ValueError, match="is identical to environment/data"):
        package.package(prepared_task, tmp_path / "dist", allow_unprepared=False)
    leaked.unlink()

    shutil.copy2(
        paths.private_reference / PASS_SYSTEM / "seed123456789.json",
        paths.public_reference / "base" / "seed123456789.json",
    )
    with pytest.raises(ValueError, match="an evaluation seed appears in"):
        package.package(prepared_task, tmp_path / "dist", allow_unprepared=False)
    (paths.public_reference / "base" / "seed123456789.json").unlink()

    config = json.loads(paths.config.read_text(encoding="utf-8"))
    config["seeds"] = [3, 987654321]
    paths.config.write_text(json.dumps(config), encoding="utf-8")
    fake_run(paths.private_reference / PASS_SYSTEM / "seed3.json", 3)
    with pytest.raises(ValueError, match="evaluation seed 3 is a public seed"):
        package.package(prepared_task, tmp_path / "dist", allow_unprepared=False)


def refusal(root: Path, destination: Path, config: dict[str, object]) -> str:
    """Write a grader configuration and return the packager's refusal.

    Args:
        root: A prepared task copy.
        destination: Output directory, which must stay absent.
        config: The configuration to write.

    Returns:
        The message of the ``ValueError`` the packager raised.
    """
    task_paths(root).config.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError) as error:
        package.package(root, destination, allow_unprepared=False)
    assert not destination.exists()
    return str(error.value)


def test_packager_refuses_an_unusable_grader_configuration(
    prepared_task: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configuration the grader would reject, or that never fails anyone, stops the packager."""
    paths = task_paths(prepared_task)
    dist = tmp_path / "dist"
    good = usable_config()

    for margin in (0, 0.0, -0.1, None, True, "0.4", float("nan")):
        message = refusal(prepared_task, dist, {**good, "pass_margin": margin})
        assert "pass_margin must be positive" in message, margin
    for limit in (0, -5, -0.0, None, True, "30", float("inf")):
        message = refusal(prepared_task, dist, {**good, "time_limit_seconds": limit})
        assert "time_limit_seconds must be positive" in message, limit
    # The stored runs sit at 50%, so a margin of 50 points or more fails no one.
    for margin in (50.0, 50.5, 1000):
        message = refusal(prepared_task, dist, {**good, "pass_margin": margin})
        assert "not usable: pass margin" in message, margin

    # Settings the grader would run but that score another problem than the
    # instruction's: increments 9 to 20 of the task's problem, 50 withheld
    # test images per class, against continual backpropagation.
    tiny = {"num_classes": 10, "train_per_class": 12}
    for field, value, expected in (
        ("spec", tiny, "spec must be {}"),
        ("late_start", 1, "late_start must be 8"),
        ("late_start", 9, "late_start must be 8"),
        ("pass_system", "retrained", "pass_system must be 'continual_backprop'"),
        ("test_per_class", 7, "test_per_class must be 50"),
        ("test_per_class", 2, "test_per_class must be 50"),
    ):
        message = refusal(prepared_task, dist, {**good, field: value})
        assert expected in message, (field, value)
    # What the grader's own parser rejects is reported in its words.
    for field, value in (
        ("seeds", [1, 1]),
        ("seeds", []),
        ("late_start", -1),
        ("late_start", 8.0),
        ("pass_system", "../reference"),
        ("namespaces", "sometimes"),
        ("devices", ["cuda:0", "cuda:0"]),
        ("devices", ["gpu0"]),
        ("devices", ["cuda:x"]),
    ):
        message = refusal(prepared_task, dist, {**good, field: value})
        assert "the grader refuses tests/private/config.json" in message, field

    old = {key: value for key, value in good.items() if not key.startswith("pass_")}
    old |= {"reference_system": "retrained", "l_best": 1.0, "margin": 0.4, "range": 1.5}
    message = refusal(prepared_task, dist, old)
    assert "keys differ from the contract" in message
    for name in ("l_best", "margin", "range", "reference_system", "pass_margin"):
        assert f"'{name}'" in message
    assert "keys differ" in refusal(prepared_task, dist, {**good, "extra": 1})

    gpus = len(good["devices"])  # type: ignore[arg-type]
    for devices in (
        [f"cuda:{i}" for i in range(gpus + 1)],
        [f"cuda:{i}" for i in range(gpus - 1)],
        [],
        "cuda:0",
    ):
        message = refusal(prepared_task, dist, {**good, "devices": devices})
        assert f"gpus in task.toml ({gpus})" in message or (
            "the grader refuses tests/private/config.json" in message
            and "devices" in message
        ), devices

    anchor = paths.private_reference / PASS_SYSTEM / "seed987654321.json"
    kept = anchor.read_text(encoding="utf-8")
    missing = f"missing or incomplete tests/private/reference/{PASS_SYSTEM}/seed987654321.json"
    anchor.unlink()
    assert missing in refusal(prepared_task, dist, good)
    # Self-consistent, but a 95-class problem and not the evaluated one.
    fake_run(anchor, 987654321, increments=19)
    assert package.run_is_complete(anchor)
    assert missing in refusal(prepared_task, dist, good)
    fake_run(anchor, 5)
    assert missing in refusal(prepared_task, dist, good)
    # Runs of another system do not stand in for the pass system's.
    fake_run(paths.private_reference / "retrained" / "seed987654321.json", 987654321)
    assert missing in refusal(prepared_task, dist, good)
    anchor.write_text(kept, encoding="utf-8")
    message = refusal(prepared_task, dist, {**good, "late_start": 20})
    assert "late_start must be 8" in message and "no late accuracy" in message
    message = refusal(prepared_task, dist, {**good, "spec": {"classes": 3}})
    assert "spec does not describe a problem" in message
    public = paths.public_reference / "base" / "seed2.json"
    fake_run(public, 2, increments=19)
    message = refusal(prepared_task, dist, good)
    assert "missing or incomplete environment/resources/reference_runs/base/seed2" in (
        message
    )
    fake_run(public, 2)

    for seed in EVALUATION_SEEDS:
        fake_run(
            paths.private_reference / PASS_SYSTEM / f"seed{seed}.json", seed, 20, 0
        )
    assert "must be above 0 and below 100" in refusal(prepared_task, dist, good)
    for seed in EVALUATION_SEEDS:
        fake_run(
            paths.private_reference / PASS_SYSTEM / f"seed{seed}.json", seed, 20, 1
        )
    assert "must be above 0 and below 100" in refusal(prepared_task, dist, good)
    for seed in EVALUATION_SEEDS:
        fake_run(paths.private_reference / PASS_SYSTEM / f"seed{seed}.json", seed)

    # A reference only the grader's loader objects to: a class order that is
    # not a permutation of the classes.
    record = json.loads(anchor.read_text(encoding="utf-8"))
    anchor.write_text(
        json.dumps({**record, "class_order": [0] * 100}), encoding="utf-8"
    )
    message = refusal(prepared_task, dist, good)
    assert "the grader refuses tests/private" in message and "class order" in message
    anchor.write_text(kept, encoding="utf-8")

    # Without the grader's code there is nothing to check against, even when
    # another tree's grader is importable from the search path.
    monkeypatch.syspath_prepend(str(TASK_ROOT / "tests"))
    verifier = prepared_task / "tests" / "verifier"
    verifier.rename(verifier.with_name("verifier_away"))
    assert "cannot load the grader's" in refusal(prepared_task, dist, good)
    verifier.with_name("verifier_away").rename(verifier)

    # The settings the grader accepts beyond the calibrated ones pass.
    config = grader_module("config")
    assert package.CONFIG_KEYS == set(config.REQUIRED_FIELDS)  # type: ignore[attr-defined]
    optional = {"namespaces": "auto", "backstop_grace_seconds": 300.0}
    assert set(optional) <= set(config.OPTIONAL_FIELDS)  # type: ignore[attr-defined]
    paths.config.write_text(json.dumps({**good, **optional}), encoding="utf-8")
    package.package(prepared_task, dist, allow_unprepared=False)


def test_run_length_is_one_setting(prepared_task: Path, tmp_path: Path) -> None:
    """Three epochs per increment, read everywhere from the harness default.

    The reference-run script, the packager and the grader configuration all
    take the length from ``ProblemSpec``'s default; a run of the paper's
    length is a run of another problem, and a harness whose default drifts
    from the instruction's number stops the packager.
    """
    pytest.importorskip("torch")
    released = make_reference_runs.problem_spec({})
    constants = package.problem_constants(task_paths(TASK_ROOT))
    assert RELEASE_EPOCHS_PER_INCREMENT == 3
    assert released.epochs_per_increment == RELEASE_EPOCHS_PER_INCREMENT
    assert constants == make_reference_runs.spec_constants(released)
    assert usable_config()["spec"] == {}
    instruction = (TASK_ROOT / "instruction.md").read_text(encoding="utf-8")
    assert "| 3 epochs per increment" in instruction
    assert "The paper trains 200 epochs per increment and this task uses 3" in (
        instruction
    )

    path = tmp_path / "reference" / "seed3.json"
    fake_run(path, 3)
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["spec"]["epochs_per_increment"] == 3
    long = tmp_path / "reference" / "seed4.json"
    paper_length = {**record["spec"], "epochs_per_increment": 200}
    long.write_text(
        json.dumps({**record, "seed": 4, "spec": paper_length}), encoding="utf-8"
    )
    assert not make_reference_runs.is_complete(long, 4, released)
    assert package.run_curve(long, 4, constants) is None
    paper = make_reference_runs.problem_spec({"epochs_per_increment": 200})
    assert make_reference_runs.is_complete(long, 4, paper)

    spec_file = task_paths(prepared_task).harness / "spec.py"
    source = spec_file.read_text(encoding="utf-8")
    assert source.count("epochs_per_increment: int = 3\n") == 1
    spec_file.write_text(
        source.replace(
            "epochs_per_increment: int = 3\n", "epochs_per_increment: int = 200\n"
        ),
        encoding="utf-8",
    )
    message = refusal(prepared_task, tmp_path / "dist", usable_config())
    assert "the default epochs_per_increment must be 3" in message


def test_packager_and_calibration_use_the_graders_arithmetic() -> None:
    """The scripts' late accuracy equals the grader's bit for bit."""
    scoring = grader_module("scoring")
    assert package.grader_modules(TASK_ROOT)[1].late_accuracy.__code__ == (  # type: ignore[index]
        scoring.late_accuracy.__code__  # type: ignore[attr-defined]
    )
    rng = np.random.default_rng(5)
    for _ in range(200):
        seeds = int(rng.integers(1, 6))
        increments = int(rng.integers(2, 21))
        late_start = int(rng.integers(0, increments))
        runs = [
            [float(value) for value in rng.integers(0, 5001, increments) / 5000]
            for _ in range(seeds)
        ]
        ours = make_reference_runs.late_accuracy(runs, late_start)
        theirs = scoring.late_accuracy(dict(enumerate(runs)), late_start)  # type: ignore[attr-defined]
        assert ours == theirs
    # Loading the grader for a scratch tree leaves earlier imports in place.
    assert sys.modules["verifier.scoring"] is scoring


def test_split_halves_are_disjoint_balanced_and_complete() -> None:
    """The two test halves partition the test set with 50 images per class each."""
    labels = np.random.default_rng(3).permutation(np.repeat(np.arange(100), 100))
    public, private = prepare_data.split_test_indices(labels, 50, SECRET)
    assert public.size == private.size == 5000
    assert np.intersect1d(public, private).size == 0
    assert np.array_equal(np.sort(np.concatenate([public, private])), np.arange(10000))
    assert np.bincount(labels[public], minlength=100).tolist() == [50] * 100
    assert np.bincount(labels[private], minlength=100).tolist() == [50] * 100
    prepare_data.check_split(labels, public, private, 50)

    again = prepare_data.split_test_indices(labels, 50, SECRET)
    assert np.array_equal(again[1], private)
    other = prepare_data.split_test_indices(labels, 50, SECRET + "x")
    assert not np.array_equal(other[1], private)


def test_split_rejects_bad_inputs() -> None:
    """Uneven classes and broken partitions are reported, never silently accepted."""
    labels = np.repeat(np.arange(4), 6)
    with pytest.raises(ValueError, match="12 required"):
        prepare_data.split_test_indices(labels, 6, SECRET)
    public, private = prepare_data.split_test_indices(labels, 3, SECRET)
    with pytest.raises(ValueError, match="share"):
        prepare_data.check_split(labels, public, public, 3)
    with pytest.raises(ValueError, match="balanced"):
        prepare_data.check_split(labels, public[:-1], private, 3)
    with pytest.raises(ValueError, match="balanced"):
        prepare_data.check_split(labels, public, private, 2)


def test_prepare_data_writes_both_halves_in_the_archive_format(tmp_path: Path) -> None:
    """From a generated CIFAR-format archive, the staged halves reassemble the test set."""
    root = tmp_path / "task"
    archive = cifar_archive(tmp_path / "archive.tar.gz", classes=10, per_class_test=6)
    arguments = [
        "--task-root",
        str(root),
        "--archive",
        str(tmp_path / "archive.tar.gz"),
        "--archive-md5",
        str(archive["md5"]),
        "--test-per-class",
        "3",
    ]
    assert prepare_data.main(arguments + ["--split-secret", "short"]) == 2
    with pytest.raises(ValueError, match="MD5"):
        prepare_data.main(
            [
                "--task-root",
                str(root),
                "--archive",
                str(tmp_path / "archive.tar.gz"),
                "--split-secret",
                SECRET,
            ]
        )
    assert not root.exists()
    assert prepare_data.main(arguments + ["--split-secret", SECRET]) == 0

    paths = task_paths(root)
    assert sorted(p.name for p in paths.public_data.iterdir()) == [
        "meta",
        "test",
        "train",
    ]
    assert sorted(p.name for p in paths.private_data.iterdir()) == ["test", "train"]
    assert (paths.public_data / "train").read_bytes() == (
        paths.private_data / "train"
    ).read_bytes()

    original = archive["test"]
    rows = {
        bytes(row): label
        for row, label in zip(original[b"data"], original[b"fine_labels"])  # type: ignore[index]
    }
    assert len(rows) == 60
    halves = []
    for directory in (paths.public_data, paths.private_data):
        with (directory / "test").open("rb") as handle:
            record = pickle.load(handle, encoding="bytes")
        assert set(record) == set(original)  # type: ignore[arg-type]
        assert record[b"data"].shape == (30, 3072) and record[b"data"].dtype == np.uint8
        assert len(record[b"filenames"]) == len(record[b"coarse_labels"]) == 30
        assert np.bincount(record[b"fine_labels"], minlength=10).tolist() == [3] * 10
        for row, label in zip(record[b"data"], record[b"fine_labels"]):
            assert rows[bytes(row)] == label
        halves.append({bytes(row) for row in record[b"data"]})
    assert not halves[0] & halves[1]
    assert halves[0] | halves[1] == set(rows)

    manifest = json.loads(
        (paths.private_data.parent / "split_manifest.json").read_text("utf-8")
    )
    assert SECRET not in json.dumps(manifest)
    source = (paths.public_data.parent / "SOURCE.json").read_text("utf-8")
    assert "fingerprint" not in source and "tests/" not in source

    before = (paths.private_data / "test").read_bytes()
    assert prepare_data.main(arguments + ["--split-secret", SECRET + "-other"]) == 2
    assert prepare_data.main(arguments + ["--split-secret", SECRET]) == 0
    assert (paths.private_data / "test").read_bytes() == before


def test_staged_halves_load_through_the_harness(tmp_path: Path) -> None:
    """The harness's loader reads both staged directories without changes."""
    pytest.importorskip("torch")
    from incremental_cifar import data

    root = tmp_path / "task"
    archive = cifar_archive(tmp_path / "archive.tar.gz", classes=10, per_class_test=6)
    assert (
        prepare_data.main(
            [
                "--task-root",
                str(root),
                "--archive",
                str(tmp_path / "archive.tar.gz"),
                "--archive-md5",
                str(archive["md5"]),
                "--test-per-class",
                "3",
                "--split-secret",
                SECRET,
            ]
        )
        == 0
    )
    paths = task_paths(root)
    public = data.load_cifar100(paths.public_data)
    private = data.load_cifar100(paths.private_data)
    assert public.train_images.shape == (120, 32, 32, 3)
    assert np.array_equal(public.train_images, private.train_images)
    assert public.test_images.shape == private.test_images.shape == (30, 32, 32, 3)
    assert np.bincount(private.test_labels, minlength=10).tolist() == [3] * 10
    public_rows = {row.tobytes() for row in public.test_images}
    assert not public_rows & {row.tobytes() for row in private.test_images}


def test_generated_paths_are_git_ignored() -> None:
    """Git ignores the data, private inputs, staged harness and bundles."""
    task = TASK_ROOT.relative_to(REPOSITORY_ROOT).as_posix()
    generated = [
        f"{task}/environment/data/cifar-100-python/test",
        f"{task}/environment/data/SOURCE.json",
        f"{task}/tests/private/config.json",
        f"{task}/tests/private/data/cifar-100-python/test",
        f"{task}/tests/private/reference/retrained/seed1.json",
        f"{task}/tests/private/seeds.json",
        f"{task}/tests/harness/incremental_cifar/session.py",
        f"{task}/tests/harness/uv.lock",
        f"{task}/experiment/dist/bundles/x/task.toml",
        f"{task}/experiment/source/cifar-100-python.tar.gz",
    ]
    for path in generated:
        status = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", path],
            check=False,
            cwd=REPOSITORY_ROOT,
        ).returncode
        assert status == 0, f"not ignored: {path}"
    for path in (
        f"{task}/task.toml",
        f"{task}/environment/Dockerfile",
        f"{task}/scripts/package.py",
    ):
        status = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", path],
            check=False,
            cwd=REPOSITORY_ROOT,
        ).returncode
        assert status == 1, f"ignored: {path}"


def test_late_accuracy_and_noise_margin() -> None:
    """The calibration arithmetic matches hand-computed values."""
    assert make_reference_runs.late_mean([0.5, 0.6, 0.7], 1) == pytest.approx(65.0)
    with pytest.raises(ValueError):
        make_reference_runs.late_mean([0.5], 1)
    assert make_reference_runs.late_accuracy(
        [[0.9, 0.6, 0.7], [0.1, 0.2, 0.4]], 1
    ) == pytest.approx(47.5)
    with pytest.raises(ValueError):
        make_reference_runs.late_accuracy([], 0)
    assert make_reference_runs.noise_margin([[1.0], [2.0]]) == 0.0
    # Within-cell sums of squares 2 and 0.5, two degrees of freedom, three
    # seeds; twice the variance because two noisy means are compared.
    margin = make_reference_runs.noise_margin([[0.0, 2.0], [1.0, 2.0], [5.0]])
    assert margin == pytest.approx(2.0 * (2 * 2.5 / 2 / 3) ** 0.5)
    with pytest.raises(ValueError):
        make_reference_runs.noise_margin([])


def test_calibrate_derives_the_margin_and_the_time_limit() -> None:
    """pass_margin covers two noisy means; the limit is 1.5 x base x 1.10."""
    accuracy = {
        (11, 0): [0.9, 0.50, 0.50],
        (11, 1): [0.1, 0.52, 0.52],
        (12, 0): [0.9, 0.40, 0.44],
        (12, 1): [0.1, 0.40, 0.40],
    }
    numbers = make_reference_runs.calibrate(accuracy, [100.0, 120.0], [11, 12], 2, 1)
    assert numbers["a_pass"] == pytest.approx(46.0)
    assert numbers["a_pass_by_seed"] == {
        "11": pytest.approx(50.0),
        "12": pytest.approx(42.0),
    }
    assert numbers["a_by_replicate"] == [pytest.approx(46.0), pytest.approx(46.0)]
    # Late means 50/52 and 42/40: pooled variance (2 + 2) / 2 = 2. One mean
    # over two seeds has variance 1, the difference of two such means 2.
    assert numbers["pass_margin"] == pytest.approx(2.0 * 2.0**0.5)
    assert numbers["base_seconds"] == [100.0, 120.0]
    assert numbers["slowest_base_seconds"] == 120.0
    assert numbers["published_limit_seconds"] == pytest.approx(1.5 * 120.0)
    assert numbers["time_limit_seconds"] == pytest.approx(1.5 * 120.0 * 1.10)
    assert make_reference_runs.TIME_FACTOR == 1.5
    assert make_reference_runs.TIME_SLACK == 1.10
    single = make_reference_runs.calibrate(accuracy, [100.0], [11, 12], 1, 2)
    assert single["pass_margin"] == 0.0
    assert single["a_pass"] == pytest.approx(47.0)
    with pytest.raises(KeyError):
        make_reference_runs.calibrate(accuracy, [100.0], [11, 13], 1, 1)
    with pytest.raises(ValueError, match="no base run"):
        make_reference_runs.calibrate(accuracy, [], [11, 12], 1, 1)


def test_calibration_plan_and_options(tmp_path: Path) -> None:
    """Private runs are the pass system's only; seeds are 63-bit; a zero margin needs a flag."""
    paths = task_paths(tmp_path / "task")
    jobs = make_reference_runs.plan_jobs(paths, ["base", "retrained"], [0, 1], [77], 3)
    private = [job for job in jobs if job.half == "private"]
    assert {job.system for job in private} == {PASS_SYSTEM}
    assert [job.replicate for job in private] == [0, 1, 2]
    assert private[0].output == paths.private_reference / PASS_SYSTEM / "seed77.json"
    assert all("replicates" in job.output.parts for job in private[1:])
    public = [job for job in jobs if job.half == "public"]
    assert {(job.system, job.seed) for job in public} == {
        (system, seed) for system in ("base", "retrained") for seed in (0, 1)
    }
    assert jobs[0] == private[0]

    seeds = make_reference_runs.evaluation_seeds(tmp_path / "seeds.json", 64)
    assert len(set(seeds)) == 64 and all(0 <= seed < 2**63 for seed in seeds)
    # Sixty-four draws from a 31-bit range would never all exceed it.
    assert max(seeds) >= 2**56
    assert make_reference_runs.evaluation_seeds(tmp_path / "seeds.json", None) == seeds
    assert str(seeds[0]) in (tmp_path / "seeds.json").read_text(encoding="utf-8")

    gpus = len(grader_device_list())
    assert (
        make_reference_runs.grader_devices(None, TASK_ROOT, ["cuda:0"], False)
        == grader_device_list()
    )
    assert make_reference_runs.grader_devices(
        None, TASK_ROOT, ["cpu", "cpu"], True
    ) == [
        "cpu",
        "cpu",
    ]
    assert make_reference_runs.grader_devices(
        "cuda:0,cuda:1", TASK_ROOT, [], False
    ) == [
        "cuda:0",
        "cuda:1",
    ]
    assert gpus >= 1
    with pytest.raises(ValueError, match="each accelerator once"):
        make_reference_runs.grader_devices("cuda:0,cuda:0", TASK_ROOT, [], False)
    with pytest.raises(ValueError, match="each accelerator once"):
        make_reference_runs.grader_devices(",", TASK_ROOT, [], False)

    root = tmp_path / "unused"
    refused = ["--task-root", str(root), "--synthetic", "--late-start", "1"]
    with pytest.raises(ValueError, match="--allow-zero-margin"):
        make_reference_runs.main(refused + ["--replicates", "1"])
    with pytest.raises(ValueError, match="time limit"):
        make_reference_runs.main(refused + ["--systems", "retrained"])
    with pytest.raises(ValueError, match="time limit"):
        make_reference_runs.main(refused + ["--public-seeds"])
    # Reduced problems never aim at the maintained tree, named or by default.
    for reduced in (["--synthetic"], ["--spec-json", "{}"]):
        for target in ([], ["--task-root", str(TASK_ROOT)]):
            with pytest.raises(ValueError, match="scratch copy"):
                make_reference_runs.main(target + reduced)
    assert not root.exists()
    assert make_reference_runs.build_parser().parse_args([]).replicates == 2


def test_stored_runs_of_another_seed_or_problem_are_kept(tmp_path: Path) -> None:
    """A run counts as done only for its own seed and problem, and is never replaced."""
    pytest.importorskip("torch")
    paper = make_reference_runs.problem_spec({})
    small = make_reference_runs.problem_spec(
        {"num_classes": 15, "train_per_class": 12, "validation_per_class": 2}
    )
    assert (paper.num_increments, small.num_increments) == (20, 3)
    path = tmp_path / "reference" / "seed3.json"
    fake_run(path, 3)
    assert make_reference_runs.is_complete(path, 3, paper)
    assert not make_reference_runs.is_complete(path, 4, paper)
    assert not make_reference_runs.is_complete(path, 3, small)
    constants = make_reference_runs.spec_constants(paper)
    assert make_reference_runs.read_run(path, 3, constants) == ([0.5] * 20, 20.0)
    assert make_reference_runs.read_run(path, 4, constants) is None
    assert (
        make_reference_runs.read_run(path, 3, make_reference_runs.spec_constants(small))
        is None
    )
    record = json.loads(path.read_text(encoding="utf-8"))
    partial = tmp_path / "reference" / "seed5.json"
    partial.write_text(
        json.dumps({**record, "seed": 5, "increments": record["increments"][:7]}),
        encoding="utf-8",
    )
    assert not make_reference_runs.is_complete(partial, 5, paper)

    def job(output: Path, seed: int) -> make_reference_runs.Job:
        return make_reference_runs.Job("base", seed, "public", 0, output)

    absent = tmp_path / "reference" / "seed9.json"
    broken = tmp_path / "reference" / "seed8.json"
    broken.write_text("{", encoding="utf-8")
    jobs = [job(path, 3), job(partial, 5), job(absent, 9), job(broken, 8)]
    # Its own files, whole or interrupted, and files that hold no result.
    assert make_reference_runs.foreign_outputs(jobs, paper) == []
    # The same files seen from a campaign on another problem or seed.
    assert make_reference_runs.foreign_outputs(jobs, small) == [path, partial]
    assert make_reference_runs.foreign_outputs([job(path, 4)], paper) == [path]

    # A reduced campaign aimed at a tree that holds full-length runs stops
    # before running anything and leaves every file as it was.
    root = tmp_path / "task"
    paths = task_paths(root)
    stored = paths.public_reference / "base" / "seed0.json"
    fake_run(stored, 0)
    before = stored.read_bytes()
    arguments = ["--task-root", str(root), "--synthetic", "--late-start", "1"]
    arguments += ["--devices", "cpu", "--systems", "base", "--public-seeds", "0"]
    with pytest.raises(ValueError, match="will not be overwritten") as error:
        make_reference_runs.main(arguments + ["--evaluation-seeds", "1"])
    assert str(stored) in str(error.value)
    assert stored.read_bytes() == before
    assert not paths.config.exists()
    assert not paths.private_reference.exists()


def test_reference_campaign_on_synthetic_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The driver writes both run sets and the configuration, and resumes without rerunning.

    Four two-increment runs on generated images: two systems on one public
    seed, and the pass system on one evaluation seed with one noise replicate.
    """
    pytest.importorskip("torch")
    # Two runs share the CPU; one thread each avoids oversubscription.
    monkeypatch.setenv("OMP_NUM_THREADS", "1")
    root = tmp_path / "task"
    tiny = {
        "num_classes": 4,
        "initial_classes": 2,
        "classes_per_increment": 2,
        "epochs_per_increment": 1,
        "batch_size": 8,
        "eval_batch_size": 16,
        "train_per_class": 8,
        "validation_per_class": 2,
    }
    arguments = [
        "--task-root",
        str(root),
        "--synthetic",
        "--devices",
        "cpu,cpu",
        "--systems",
        "base",
        "retrained",
        "--public-seeds",
        "0",
        "--evaluation-seeds",
        "1",
        "--replicates",
        "2",
        "--late-start",
        "1",
        "--test-per-class",
        "3",
        "--spec-json",
        json.dumps(tiny),
    ]
    paths = task_paths(root)
    status = make_reference_runs.main(arguments)
    if status == 1:
        # The CPU replicates agreed exactly: no configuration without the flag.
        assert not paths.config.exists()
        assert make_reference_runs.main(arguments + ["--allow-zero-margin"]) == 0
        assert json.loads(paths.config.read_text("utf-8"))["pass_margin"] == 0.0
    else:
        assert status == 0
        assert json.loads(paths.config.read_text("utf-8"))["pass_margin"] > 0.0
    arguments.append("--allow-zero-margin")
    config = json.loads(paths.config.read_text(encoding="utf-8"))
    assert set(config) == package.CONFIG_KEYS
    seeds = config["seeds"]
    assert len(seeds) == 1 and 4 < seeds[0] < 2**63
    assert config["spec"] == tiny
    assert config["late_start"] == 1
    assert config["pass_system"] == PASS_SYSTEM == "continual_backprop"
    assert config["devices"] == ["cpu", "cpu"] and config["test_per_class"] == 3
    calibration = json.loads(
        (paths.private_root / "calibration.json").read_text("utf-8")
    )
    assert config["pass_margin"] == calibration["pass_margin"] >= 0.0
    assert calibration["slowest_base_seconds"] == max(calibration["base_seconds"])
    assert calibration["published_limit_seconds"] == pytest.approx(
        1.5 * calibration["slowest_base_seconds"]
    )
    assert config["time_limit_seconds"] == calibration["time_limit_seconds"]
    assert config["time_limit_seconds"] == pytest.approx(
        1.5 * 1.10 * calibration["slowest_base_seconds"]
    )
    assert (calibration["time_factor"], calibration["time_slack"]) == (1.5, 1.10)
    assert len(calibration["base_seconds"]) == 1
    assert 0.0 < calibration["a_pass"] < 100.0
    assert len(calibration["a_by_replicate"]) == 2
    assert set(calibration["public_late_accuracy_by_system"]) == {"base", "retrained"}

    outputs = [
        paths.public_reference / system / "seed0.json"
        for system in ("base", "retrained")
    ]
    for seed in seeds:
        outputs.append(paths.private_reference / PASS_SYSTEM / f"seed{seed}.json")
        outputs.append(
            paths.private_root / "replicates" / "r1" / PASS_SYSTEM / f"seed{seed}.json"
        )
    for output in outputs:
        record = json.loads(output.read_text(encoding="utf-8"))
        assert len(record["increments"]) == 2
        assert all(item["test_accuracy"] is not None for item in record["increments"])
        assert package.run_is_complete(output)
    assert record["seed"] == seeds[0]
    assert record["learner"] == f"incremental_cifar.baselines:{PASS_SYSTEM}"
    # No other system is run on an evaluation seed, and no seed leaves tests/private.
    assert sorted(p.name for p in paths.private_reference.iterdir()) == [PASS_SYSTEM]
    assert not any(
        str(seed) in path.name
        for seed in seeds
        for path in paths.public_reference.rglob("*")
    )

    stamps = {output: output.stat().st_mtime_ns for output in outputs}
    victim = outputs[0]
    victim.unlink()
    assert make_reference_runs.main(arguments) == 0
    assert victim.is_file()
    assert all(output.stat().st_mtime_ns == stamps[output] for output in outputs[1:])
    assert json.loads(paths.config.read_text(encoding="utf-8"))["seeds"] == seeds
    with pytest.raises(ValueError, match="holds 1 seeds"):
        make_reference_runs.main(arguments[:11] + ["3"] + arguments[12:])
    with pytest.raises(ValueError, match="unknown ProblemSpec fields"):
        make_reference_runs.problem_spec({"classes": 3})


def test_reference_runs_use_the_thread_counts_of_a_graded_run() -> None:
    """A reference run gets the thread variables the grader gives its processes."""
    isolation = grader_module("isolation")
    environment = make_reference_runs.run_environment(
        {"OMP_NUM_THREADS": "1", "HOME": "/somewhere"}
    )
    assert environment["HOME"] == "/somewhere"
    assert {
        name: environment[name] for name in isolation.THREAD_ENVIRONMENT
    } == isolation.THREAD_ENVIRONMENT
    assert set(make_reference_runs.THREAD_VARIABLES) == set(
        isolation.THREAD_ENVIRONMENT
    )
