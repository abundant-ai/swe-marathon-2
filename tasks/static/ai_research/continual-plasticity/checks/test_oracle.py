"""Checks of the reference solution: continual backpropagation in ``solution/``.

The solution delivers the paper's method by building the harness's supplied
system with the paper's settings. These checks run on a CPU with synthetic
images. They establish that the delivered learner is that system (same
configuration, same running settings, bit-equal weights with replacement
taking place), that the package obeys the task's limits, that it runs
through the real learner process, and that ``solve.sh`` writes records whose
numbers are the ones in the result files. They say nothing about accuracy on
CIFAR-100.
"""

import importlib.util
import inspect
import io
import json
import lzma
import os
import random
import subprocess
import sys
import tarfile
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from types import ModuleType

import pytest

torch = pytest.importorskip("torch")

from incremental_cifar import baselines, data, session
from incremental_cifar.learner import Increment, RunContext
from incremental_cifar.resnet import ResNet18, build_resnet18
from incremental_cifar.spec import PAPER_SPEC, ProblemSpec
from torch import Tensor

TASK_ROOT = Path(__file__).resolve().parents[1]
RESOURCES = TASK_ROOT / "environment" / "resources"
SOLUTION = TASK_ROOT / "solution"
PACKAGE = SOLUTION / "learner"
MAX_TOTAL_BYTES = 150_000
MAX_XZ_BYTES = 32_000
SUPPLIED = (
    "retrained",
    "base",
    "head_resetting",
    "shrink_and_perturb",
    "continual_backprop",
)
# In-process checks train on 16x16 images; the network pools to 1x1 at any size.
SIZE = 16


def _load(name: str, path: Path, package: bool = False) -> ModuleType:
    """Import a file or package under a name of our choosing.

    An author-only reference method is also a package called ``learner``.
    Loading this one as ``oracle_learner`` keeps the two apart when both
    check modules run in one process; the package's own imports are relative.

    Args:
        name: Module name to register.
        path: A ``.py`` file, or a package directory.
        package: Whether ``path`` is a package directory.

    Returns:
        The imported module, also registered in ``sys.modules``.
    """
    spec = importlib.util.spec_from_file_location(
        name,
        path / "__init__.py" if package else path,
        submodule_search_locations=[str(path)] if package else None,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


oracle = _load("oracle_learner", PACKAGE, package=True)
driver = _load("oracle_driver", SOLUTION / "oracle.py")


def _small_spec() -> ProblemSpec:
    return replace(
        PAPER_SPEC,
        num_classes=6,
        initial_classes=2,
        classes_per_increment=2,
        epochs_per_increment=2,
        batch_size=8,
        eval_batch_size=16,
        train_per_class=12,
        validation_per_class=4,
    )


def _limit_violations(package: Path) -> tuple[str, ...]:
    """Apply the task's package limits to a learner package.

    Uses the grader's own reader and measure when ``tests/verifier`` is
    importable, so the check and the gate cannot drift apart. Otherwise it
    repeats the published limits: Python source only, at most 150 KB in
    total and 32 KB under xz.

    Args:
        package: The package directory.

    Returns:
        Every limit the package breaks; empty when it is acceptable.
    """
    sys.path.insert(0, str(TASK_ROOT / "tests"))
    try:
        from verifier import package_limits as gate
    except ImportError:
        gate = None
    finally:
        sys.path.remove(str(TASK_ROOT / "tests"))
    if gate is not None:
        limits = gate.PackageLimits()
        assert (limits.max_total_bytes, limits.max_compressed_bytes) == (
            MAX_TOTAL_BYTES,
            MAX_XZ_BYTES,
        )
        snapshot = gate.read_package(package, limits)
        size = gate.compressed_size(snapshot.sources) if snapshot.complete else None
        return tuple(gate.limit_violations(snapshot, size, limits))
    files = sorted(
        p for p in package.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    )
    problems = [f"{p.name} is not Python source" for p in files if p.suffix != ".py"]
    problems += [f"{p.name} is a link" for p in files if p.is_symlink()]
    if package / "__init__.py" not in files:
        problems.append("__init__.py is missing")
    if sum(p.stat().st_size for p in files) > MAX_TOTAL_BYTES:
        problems.append("total size")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.GNU_FORMAT) as archive:
        for path in files:
            content = path.read_bytes()
            member = tarfile.TarInfo(f"learner/{path.relative_to(package).as_posix()}")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    packed = lzma.compress(
        buffer.getvalue(), format=lzma.FORMAT_XZ, preset=9 | lzma.PRESET_EXTREME
    )
    if len(packed) > MAX_XZ_BYTES:
        problems.append("size under xz")
    return tuple(problems)


def test_package_obeys_the_published_limits(tmp_path: Path) -> None:
    """The package passes the limits, and the measure rejects one that does not."""
    assert _limit_violations(PACKAGE) == ()
    oversized = tmp_path / "learner"
    oversized.mkdir()
    noise = random.Random(0).randbytes(40_000).hex().encode()
    (oversized / "__init__.py").write_bytes(noise)
    (oversized / "notes.txt").write_text("not source", encoding="utf-8")
    assert len(_limit_violations(oversized)) >= 2


def test_package_is_typed_modular_and_attributed() -> None:
    """Settings and wiring are separate modules; the header credits the authors."""
    names = {path.name for path in PACKAGE.iterdir() if path.suffix == ".py"}
    assert names == {"__init__.py", "settings.py", "factory.py"}
    header = (PACKAGE / "__init__.py").read_text(encoding="utf-8")
    for needle in ("Dohare", "Nature", "MIT License", "shibhansh/loss-of-plasticity"):
        assert needle in header
    settings_source = (PACKAGE / "settings.py").read_text(encoding="utf-8")
    assert "incremental_cifar" not in settings_source and "torch" not in settings_source
    for function in (oracle.make_learner, oracle.sgd_config):
        signature = inspect.signature(function)
        assert signature.return_annotation is not inspect.Signature.empty
        assert all(
            parameter.annotation is not inspect.Parameter.empty
            for parameter in signature.parameters.values()
        )


def test_settings_are_the_papers() -> None:
    """Replacement rate 1e-5, maturity threshold 1,000, utility decay 0.99."""
    settings = oracle.PAPER_SETTINGS
    assert settings == oracle.ReplacementSettings()
    assert settings.replacement_rate == 1e-5
    assert settings.maturity_threshold == 1000
    assert settings.utility_decay == 0.99
    with pytest.raises(Exception):  # noqa: B017 - frozen dataclass
        settings.replacement_rate = 1.0  # type: ignore[misc]
    for wrong in (
        {"replacement_rate": 0.0},
        {"replacement_rate": 1.0},
        {"maturity_threshold": -1},
        {"utility_decay": 1.0},
        {"utility_decay": 0.0},
    ):
        with pytest.raises(ValueError):
            oracle.ReplacementSettings(**wrong)


def test_factory_builds_the_supplied_system() -> None:
    """``make_learner`` takes no arguments and equals the harness's factory."""
    assert not inspect.signature(oracle.make_learner).parameters
    assert not inspect.signature(baselines.continual_backprop).parameters
    learner, supplied = oracle.make_learner(), baselines.continual_backprop()
    assert type(learner) is type(supplied) is baselines.SgdLearner
    assert learner.config == supplied.config
    assert learner is not oracle.make_learner()
    # Everything but replacement is the base system.
    base = baselines.base().config
    changed = {
        name
        for name, value in asdict(learner.config).items()
        if value != getattr(base, name)
    }
    assert changed == {"replacement_rate"}
    assert learner.config.step_size == 0.1 and learner.config.momentum == 0.9
    assert learner.config.weight_decay == 5e-4 and learner.config.early_stopping
    doubled = oracle.sgd_config(replace(oracle.PAPER_SETTINGS, replacement_rate=2e-5))
    assert doubled.replacement_rate == 2e-5 and doubled != learner.config


def test_delivered_learner_runs_with_the_papers_settings() -> None:
    """After ``setup`` the running unit replacement holds the paper's values."""
    net = build_resnet18(100)
    learner = oracle.make_learner()
    learner.setup(net, RunContext(PAPER_SPEC, 0, torch.device("cpu"), lambda: 0.0))
    replacement = learner.replacement
    assert isinstance(replacement, baselines.UnitReplacement)
    assert replacement.replacement_rate == 1e-5
    assert replacement.maturity_threshold == 1000
    assert replacement.decay_rate == 0.99
    assert len(replacement.ages) == 17
    assert sum(age.numel() for age in replacement.ages) == 3904
    assert all(torch.count_nonzero(age) == 0 for age in replacement.ages)
    group = learner.optimizer.param_groups[0]
    assert (group["lr"], group["momentum"], group["weight_decay"]) == (0.1, 0.9, 5e-4)
    assert len(learner.optimizer.param_groups) == 1


def _train(
    factory: Callable[[], "baselines.SgdLearner"],
) -> tuple[dict[str, Tensor], int]:
    """Train a learner for two short increments with replacement due at once.

    With the paper's settings no unit is replaced before step 1,001. So that
    a handful of steps exercises replacement, every unit's age is advanced
    past the maturity threshold after ``setup`` and each layer's pending
    count is set just below one unit. The rate, the threshold and the decay
    stay as the factory set them.

    Args:
        factory: Builds the learner.

    Returns:
        The network's state dict after the second increment, and the number
        of units replaced.
    """
    spec = _small_spec()
    torch.manual_seed(0)
    net = build_resnet18(spec.num_classes).train()
    accuracies = iter([0.6, 0.2, 0.1, 0.3])
    learner = factory()
    learner.setup(
        net, RunContext(spec, 0, torch.device("cpu"), lambda: next(accuracies))
    )
    if learner.replacement is not None:
        for index, age in enumerate(learner.replacement.ages):
            age += learner.replacement.maturity_threshold
            learner.replacement.pending[index] = 0.999
    generator = torch.Generator().manual_seed(1)
    for index in range(2):
        classes = torch.arange(spec.classes_seen(index))
        learner.begin_increment(Increment(index, classes, classes[-2:]))
        for epoch in range(2):
            learner.begin_epoch(epoch)
            for _ in range(3):
                images = torch.randn(8, 3, SIZE, SIZE, generator=generator)
                labels = torch.randint(0, len(classes), (8,), generator=generator)
                learner.train_step(images, labels)
            learner.end_epoch(epoch)
        learner.end_increment()
    state = {name: value.detach().clone() for name, value in net.state_dict().items()}
    replaced = 0 if learner.replacement is None else learner.replacement.replaced_total
    return state, replaced


def _same(left: dict[str, Tensor], right: dict[str, Tensor]) -> bool:
    return left.keys() == right.keys() and all(
        torch.equal(value, right[name]) for name, value in left.items()
    )


def test_weights_equal_the_supplied_system_bit_for_bit() -> None:
    """With units being replaced, the delivered learner and the supplied one agree.

    The same run with the base system, or with a doubled replacement rate,
    gives different weights, so the comparison would notice a wrong setting.
    """
    delivered, replaced = _train(oracle.make_learner)
    supplied, supplied_replaced = _train(baselines.continual_backprop)
    assert replaced == supplied_replaced
    # Each of the 17 layers is due its first unit within the first two steps.
    assert replaced >= 17
    assert _same(delivered, supplied)
    assert all(torch.isfinite(value).all() for value in delivered.values())
    assert delivered.keys() == ResNet18(6).state_dict().keys()

    base, none_replaced = _train(baselines.base)
    assert none_replaced == 0 and not _same(delivered, base)
    doubled = replace(oracle.PAPER_SETTINGS, replacement_rate=2e-5)
    other, _ = _train(lambda: baselines.SgdLearner(oracle.sgd_config(doubled)))
    assert not _same(delivered, other)


def test_runs_in_the_learner_process_like_the_supplied_system() -> None:
    """A short run through the session gives plain weights, equal to the supplied system's."""
    spec = _small_spec()
    arrays = data.synthetic_arrays(spec, test_per_class=6, seed=0)
    runs = {}
    for learner, paths in (
        ("learner:make_learner", (str(SOLUTION),)),
        ("incremental_cifar.baselines:continual_backprop", ()),
    ):
        states: list[dict[str, Tensor]] = []
        result = session.run(
            session.LearnerProcess(learner, paths=paths),
            arrays,
            spec,
            seed=0,
            measure_device=torch.device("cpu"),
            time_limit=600.0,
            on_increment=lambda record, state, states=states: states.append(state),
        )
        runs[learner] = (result, states)
    result, states = runs["learner:make_learner"]
    assert len(result.increments) == spec.num_increments == 3
    expected = ResNet18(spec.num_classes).state_dict()
    for record, state in zip(result.increments, states):
        assert record.test_accuracy is not None
        assert 0.0 <= record.test_accuracy <= 1.0
        assert 0.0 <= record.validation_accuracy <= 1.0
        assert state.keys() == expected.keys()
        for name, value in state.items():
            assert value.shape == expected[name].shape, name
            assert value.dtype == expected[name].dtype, name
            assert torch.isfinite(value).all(), name
    assert not torch.equal(states[0]["bn1.bias"], states[-1]["bn1.bias"])
    supplied_result, supplied_states = runs[
        "incremental_cifar.baselines:continual_backprop"
    ]
    assert all(_same(a, b) for a, b in zip(states, supplied_states, strict=True))
    for ours, theirs in zip(result.increments, supplied_result.increments):
        assert ours.test_accuracy == theirs.test_accuracy
        assert ours.validation_accuracy == theirs.validation_accuracy


def _result_file(
    path: Path,
    seed: int,
    spec: ProblemSpec,
    shift: float,
    rng: random.Random,
    increments: int | None = None,
) -> list[float]:
    """Write a made-up result file and return its accuracies in percent."""
    count = spec.num_increments if increments is None else increments
    accuracies = [
        round(0.9 - 0.01 * index + shift + rng.uniform(-0.01, 0.01), 4)
        for index in range(count)
    ]
    record = {
        "format_version": 1,
        "learner": "made-up",
        "seed": seed,
        "spec": asdict(spec),
        "class_order": [int(c) for c in data.class_order(seed, spec.num_classes)],
        "increments": [
            {
                "index": index,
                "num_classes": spec.classes_seen(index),
                "test_accuracy": accuracy,
                "validation_accuracy": 0.5,
                "seconds": 100.0 + index + seed,
            }
            for index, accuracy in enumerate(accuracies)
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record), encoding="utf-8")
    return [100.0 * accuracy for accuracy in accuracies]


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def test_report_states_the_numbers_in_the_result_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every table of the report is recomputed here from the same files."""
    # The driver starts the harness's ``summarize`` command as a new process.
    monkeypatch.setenv("PYTHONPATH", str(RESOURCES))
    rng = random.Random(0)
    app, references = tmp_path / "app", tmp_path / "references"
    seeds = (0, 1, 2)
    ours = {
        seed: _result_file(
            app / "results" / "learner" / f"seed{seed}.json",
            seed,
            PAPER_SPEC,
            0.004,
            rng,
        )
        for seed in seeds
    }
    shifts = dict(zip(SUPPLIED, (0.0, -0.03, -0.02, -0.01, 0.001)))
    theirs = {
        (system, seed): _result_file(
            references / system / f"seed{seed}.json", seed, PAPER_SPEC, shift, rng
        )
        for system, shift in shifts.items()
        for seed in range(5)
    }
    arguments = ["--app", str(app), "--references", str(references)]
    args = driver.build_parser().parse_args(arguments)
    results = sorted((app / "results" / "learner").glob("seed*.json"))
    assert driver.summarize(args, results) == 0
    driver.write_report(args)
    report = (app / "REPORT.md").read_text(encoding="utf-8")

    def curve(system: str | None) -> list[float]:
        runs = [ours[s] if system is None else theirs[system, s] for s in seeds]
        return [_mean(list(column)) for column in zip(*runs)]

    retrained = curve("retrained")
    others = [name for name in SUPPLIED if name != "retrained"]
    for index in (0, 8, 19):
        cells = [f"{curve(None)[index]:.2f}"]
        cells.append(f"{curve(None)[index] - retrained[index]:+.2f}")
        cells += [f"{curve(n)[index] - retrained[index]:+.2f}" for n in others]
        row = f"| {index + 1} | {5 * (index + 1)} | " + " | ".join(cells) + " |"
        assert row in report, row
    assert f"| learner | this delivery | {_mean(curve(None)[8:]):.2f} |" in report
    for system in SUPPLIED:
        late = _mean(curve(system)[8:])
        assert f"| `{system}` | supplied reference runs | {late:.2f} |" in report
    gap = _mean(curve(None)[8:]) - _mean(curve("continual_backprop")[8:])
    assert f"by {gap:+.2f} points" in report
    ablation = [a - b for a, b in zip(curve(None), curve("base"))]
    assert f"is {_mean(ablation):+.2f} points on average" in report
    assert f"and {_mean(ablation[8:]):+.2f} points over increments 9 to 20" in report
    for seed in seeds:
        seconds = sum(100.0 + index + seed for index in range(20))
        row = (
            f"| {seed} | {_mean(ours[seed]):.2f} | {_mean(ours[seed][8:]):.2f} | "
            f"{seconds:.0f} |"
        )
        assert row in report, row
    assert "All runs are full-length: 20 increments of 200 epochs." in report
    assert "NOT full-length" not in report
    # The report is read where the author-side folders do not exist.
    assert "test_" not in report and "checks/" not in report

    summary = json.loads((app / "results" / "summary.json").read_text(encoding="utf-8"))
    assert summary["seeds"] == list(seeds)
    assert summary["test_accuracy_per_increment"] == pytest.approx(curve(None))
    sys.path.insert(0, str(TASK_ROOT / "tests"))
    try:
        from verifier.records import inspect_records
    except ImportError:
        return
    finally:
        sys.path.remove(str(TASK_ROOT / "tests"))
    (app / "dev").mkdir()
    (app / "dev" / "PROGRESS.md").write_text("log\n", encoding="utf-8")
    assert all(inspect_records(app, 20).values())


def test_report_is_truthful_when_runs_or_references_are_missing(tmp_path: Path) -> None:
    """Without results, or without references, the report says so and invents nothing."""
    rng = random.Random(1)
    app, references = tmp_path / "app", tmp_path / "references"
    app.mkdir()
    args = driver.build_parser().parse_args(
        ["--app", str(app), "--references", str(references)]
    )
    driver.write_report(args)
    report = (app / "REPORT.md").read_text(encoding="utf-8")
    assert "No run of the learner finished an increment." in report
    assert "| 1 |" not in report and "is not quantified" in report

    short = replace(PAPER_SPEC, epochs_per_increment=3)
    ours = _result_file(
        app / "results" / "learner" / "seed0.json", 0, short, 0.0, rng, increments=2
    )
    _result_file(references / "base" / "seed0.json", 0, PAPER_SPEC, 0.0, rng)
    driver.write_report(args)
    report = (app / "REPORT.md").read_text(encoding="utf-8")
    assert "Seeds [0]." in report
    assert "NOT full-length runs: 2 increments of 3 epochs" in report
    assert "accuracy relative to it is not reported" in report
    assert f"| 2 | 10 | {ours[1]:.2f} |" in report
    assert "is not quantified" in report and "Mean run time" not in report
    assert "increments 9 to" not in report
    assert driver.summarize(args, [app / "results" / "learner" / "seed0.json"]) == 1


def test_solve_script_runs_end_to_end_on_synthetic_images(
    tmp_path: Path, cifar_root: Path
) -> None:
    """``solve.sh`` installs the package, runs it and writes consistent records.

    The run is one increment of one epoch of the paper-sized problem for one
    seed, on synthetic images. The references are made up with the same
    problem constants so that the harness's ``summarize`` accepts them.
    """
    app, references = tmp_path / "app", tmp_path / "references"
    (app / "learner").mkdir(parents=True)
    (app / "learner" / "stale.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
    short = replace(PAPER_SPEC, epochs_per_increment=1)
    rng = random.Random(2)
    theirs = {
        system: _result_file(
            references / system / "seed0.json", 0, short, 0.0, rng, increments=1
        )
        for system in SUPPLIED
    }
    environment = dict(os.environ)
    environment["PATH"] = (
        f"{Path(sys.executable).parent}{os.pathsep}{environment['PATH']}"
    )
    environment["PYTHONPATH"] = str(RESOURCES)
    command = ["bash", str(SOLUTION / "solve.sh")]
    command += ["--app", str(app), "--data", str(cifar_root)]
    command += ["--references", str(references), "--seeds", "0"]
    command += ["--epochs", "1", "--increments", "1", "--devices", "cpu"]
    done = subprocess.run(
        command,
        env=environment,
        capture_output=True,
        text=True,
        timeout=1500,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr

    installed = {p.name: p.read_bytes() for p in (app / "learner").glob("*")}
    assert installed == {p.name: p.read_bytes() for p in PACKAGE.glob("*.py")}
    record = json.loads(
        (app / "results" / "learner" / "seed0.json").read_text(encoding="utf-8")
    )
    assert record["learner"] == "learner:make_learner" and record["seed"] == 0
    assert len(record["increments"]) == 1
    accuracy = 100.0 * record["increments"][0]["test_accuracy"]
    summary = json.loads((app / "results" / "summary.json").read_text(encoding="utf-8"))
    assert summary["test_accuracy_per_increment"] == pytest.approx([accuracy])
    kept = app / "dev" / "results"
    assert json.loads((kept / "seed0.json").read_text(encoding="utf-8")) == record
    assert json.loads((kept / "summary.json").read_text(encoding="utf-8")) == summary

    report = (app / "REPORT.md").read_text(encoding="utf-8")
    assert "NOT full-length runs: 1 increments of 1 epochs" in report
    cells = [f"{accuracy:.2f}", f"{accuracy - theirs['retrained'][0]:+.2f}"]
    cells += [
        f"{theirs[name][0] - theirs['retrained'][0]:+.2f}"
        for name in SUPPLIED
        if name != "retrained"
    ]
    assert "| 1 | 5 | " + " | ".join(cells) + " |" in report
    progress = (app / "dev" / "PROGRESS.md").read_text(encoding="utf-8")
    assert "## final-seed0" in progress and "exit status 0" in progress
    assert "--learner learner:make_learner" in progress
    assert f"test accuracy {accuracy:.2f}% at the first" in progress
    assert "Runs that failed: none. Summary exit status: 0." in progress
    assert (app / "dev" / "logs" / "final-seed0.log").read_text(encoding="utf-8")
