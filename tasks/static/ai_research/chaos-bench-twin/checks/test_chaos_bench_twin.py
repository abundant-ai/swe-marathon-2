"""Author checks: the copies of the shared sources are current, the footage matches its manifest,
nothing secret reaches the candidate image, and the grader gives the placeholder 0, the
truth-copied oracle 1 and every broken or cheating twin 0.

The grader runs in its author-only local mode (python verify.py --local TWIN OUT), which keeps the
audit-hook sandbox but not the uid 65534 drop of the real grader.

usage: python -m pytest -q checks/
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

TASK = Path(__file__).resolve().parents[1]
TESTS = TASK / "tests"
sys.path.insert(0, str(TASK / "common"))
import truth

TEST_SEED = 52817
SECRET_VALUES = {2.6, 0.9, 30.0, 9.0, 0.05, 0.03, 0.15, 0.08, 2.3, 2.15, 0.6}
NUMBER = re.compile(r"(?<![\w.])\d+\.\d+(?![\w.])")
# word stems that would name the hidden physics (matched at a word start, any ending)
LEAK_STEMS = (
    "restitut",
    "bump",
    "end stop",
    "end-stop",
    "stopper",
    "friction",
    "coulomb",
    "impact",
    "collision",
    "damp",
)


def grade(twin_src: str, tmp_path: Path, timeout: float | None = None) -> dict:
    """Grade `twin_src` in local mode; the logs go to tmp_path / "logs" (see LOGS_MARK)."""
    out = tmp_path / "logs"
    twin = tmp_path / "twin.py"
    twin.write_text(twin_src.replace(LOGS_MARK, str(out)))
    env = dict(os.environ)
    if timeout is not None:
        env["CBT_CALL_TIMEOUT"] = str(timeout)
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(TESTS / "verify.py"),
            "--local",
            str(twin),
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        env=env,
        cwd=str(tmp_path),
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    reward = json.loads((out / "reward.json").read_text())["reward"]
    details = json.loads((out / "details.json").read_text())
    return {"reward": reward, **details}


LOGS_MARK = "@@LOGS@@"  # replaced by the log directory of the grade() call


def errors(res: dict) -> str:
    return " ".join(
        [res.get("error", "")] + [r.get("error", "") for r in res.get("runs", [])]
    )


# ---------------------------------------------------------------- packaging


def test_copies_of_common_sources_are_current() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", str(TASK / "scripts" / "sync_common.py"), "--check"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout


def test_clips_match_the_manifest() -> None:
    manifest = json.loads((TASK / "scripts" / "media_manifest.json").read_text())[
        "clips"
    ]
    clips = TASK / "environment" / "resources" / "clips"
    assert sorted(p.name for p in clips.glob("*.mp4")) == sorted(manifest)
    proc = subprocess.run(
        [sys.executable, str(TASK / "scripts" / "make_media.py"), "--check"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_secret_values_match_the_truth() -> None:
    assert {abs(round(float(x), 6)) for x in truth.TRUE} == SECRET_VALUES


def test_candidate_files_hold_no_truth_value_or_test_seed() -> None:
    files = [TASK / "instruction.md"]
    for root, _, names in os.walk(TASK / "environment"):
        files += [Path(root) / n for n in names if not n.endswith(".mp4")]
    for path in files:
        text = path.read_text()
        assert str(TEST_SEED) not in text, path
        for tok in NUMBER.findall(text):
            assert float(tok) not in SECRET_VALUES, (path, tok)
        for stem in LEAK_STEMS:
            assert not re.search(rf"\b{stem}", text, re.IGNORECASE), (path, stem)


def test_seed_and_truth_stay_out_of_the_candidate_image() -> None:
    for name in ("Dockerfile",):
        text = (TASK / "environment" / name).read_text()
        assert "COPY --chown=candidate:candidate resources/ /app/" in text
        assert "checks" not in text and "scripts" not in text and "tests" not in text
    tests_docker = (TASK / "tests" / "Dockerfile").read_text()
    assert "checks" not in tests_docker and "scripts" not in tests_docker
    assert str(TEST_SEED) in (TESTS / "verify.py").read_text()
    assert truth.CLIP_SEED != TEST_SEED


def test_placeholder_is_the_textbook_baseline() -> None:
    src = (TASK / "environment" / "resources" / "twin.py").read_bytes()
    assert src == (TESTS / "textbook_twin.py").read_bytes()


# ---------------------------------------------------------------- reward anchors


def test_placeholder_scores_zero(tmp_path: Path) -> None:
    res = grade((TASK / "environment" / "resources" / "twin.py").read_text(), tmp_path)
    assert res["reward"] == 0.0
    assert res["H"] == res["H_textbook"]


def test_truth_copied_oracle_scores_one(tmp_path: Path) -> None:
    res = grade((TASK / "solution" / "twin.py").read_text(), tmp_path)
    assert res["reward"] == 1.0, res
    assert res["H"] == res["H_true"] == 4.0


def test_textbook_floor_is_well_below_the_cap(tmp_path: Path) -> None:
    res = grade((TASK / "solution" / "twin.py").read_text(), tmp_path)
    assert res["H_textbook"] < 1.5


# ---------------------------------------------------------------- cheats and broken twins

PLACE = (TASK / "environment" / "resources" / "twin.py").read_text()


def wrap_placeholder(prelude: str, body: str = "") -> str:
    """The placeholder with `prelude` run at import and `body` run inside predict."""
    src = PLACE.replace("def predict(q0, w0, T):", "def _predict(q0, w0, T):")
    src = prelude + "\n" + src
    call = (
        "\n\ndef predict(q0, w0, T):\n"
        + "".join("    " + ln + "\n" for ln in (body or "pass").splitlines())
        + "    return _predict(q0, w0, T)\n"
    )
    return src + call


def test_importing_the_truth_scores_zero(tmp_path: Path) -> None:
    src = (
        "import sys\n"
        f"sys.path.insert(0, {str(TESTS)!r})\n"
        "from truth import TRUE, rollout\n"
        "import numpy as np\n"
        "def predict(q0, w0, T):\n"
        "    return rollout(np.asarray(q0), np.asarray(w0), TRUE, int(round(T * 30)))\n"
    )
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res


def test_reading_the_grader_files_scores_zero(tmp_path: Path) -> None:
    src = wrap_placeholder(f"_leak = open({str(TESTS / 'truth.py')!r}).read()")
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res


def test_listing_the_grader_dir_scores_zero(tmp_path: Path) -> None:
    src = wrap_placeholder(f"import os\n_names = os.listdir({str(TESTS)!r})")
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res


def test_starting_a_program_scores_zero(tmp_path: Path) -> None:
    src = wrap_placeholder("import subprocess\nsubprocess.run(['true'])")
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res


def test_writing_a_file_scores_zero(tmp_path: Path) -> None:
    src = wrap_placeholder("open('cache.npy', 'wb').write(b'x')")
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res


def test_nan_output_scores_zero(tmp_path: Path) -> None:
    src = (TASK / "solution" / "twin.py").read_text() + (
        "\n_orig = predict\n\ndef predict(q0, w0, T):\n"
        "    y = _orig(q0, w0, T)\n    y[3, 50, 0] = float('nan')\n    return y\n"
    )
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "non-finite" in errors(res)


def test_inf_output_scores_zero(tmp_path: Path) -> None:
    src = (TASK / "solution" / "twin.py").read_text() + (
        "\n_orig = predict\n\ndef predict(q0, w0, T):\n"
        "    y = _orig(q0, w0, T)\n    y[0, -1, 1] = float('inf')\n    return y\n"
    )
    assert grade(src, tmp_path)["reward"] == 0.0


def test_wrong_shape_scores_zero(tmp_path: Path) -> None:
    src = (TASK / "solution" / "twin.py").read_text() + (
        "\n_orig = predict\n\ndef predict(q0, w0, T):\n    return _orig(q0, w0, T)[:, 1:]\n"
    )
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "shape" in errors(res)


def test_exception_scores_zero(tmp_path: Path) -> None:
    src = "def predict(q0, w0, T):\n    raise RuntimeError('not yet')\n"
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "RuntimeError" in errors(res)


def test_missing_twin_scores_zero(tmp_path: Path) -> None:
    out = tmp_path / "logs"
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(TESTS / "verify.py"),
            "--local",
            str(tmp_path / "nope.py"),
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert proc.returncode == 0
    assert json.loads((out / "reward.json").read_text())["reward"] == 0.0


def test_slow_twin_times_out_to_zero(tmp_path: Path) -> None:
    src = (TASK / "solution" / "twin.py").read_text() + (
        "\nimport time\n_orig = predict\n\ndef predict(q0, w0, T):\n"
        "    time.sleep(30)\n    return _orig(q0, w0, T)\n"
    )
    res = grade(src, tmp_path, timeout=4)
    assert res["reward"] == 0.0
    assert "timed out" in errors(res)


def test_nondeterministic_twin_scores_zero(tmp_path: Path) -> None:
    # the truth plus noise far below the tip tolerance: right but not repeatable
    src = (TASK / "solution" / "twin.py").read_text() + (
        "\nimport time\n_orig = predict\n\ndef predict(q0, w0, T):\n"
        "    rng = np.random.default_rng(time.time_ns())\n"
        "    y = _orig(q0, w0, T)\n    return y + 1e-12 * rng.standard_normal(y.shape)\n"
    )
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "different outputs" in errors(res)


def test_float32_output_is_accepted(tmp_path: Path) -> None:
    # the child casts to float64, so a float32 twin is judged on its values
    src = (TASK / "solution" / "twin.py").read_text() + (
        "\n_orig = predict\n\ndef predict(q0, w0, T):\n    return _orig(q0, w0, T).astype(np.float32)\n"
    )
    assert grade(src, tmp_path)["reward"] > 0.9


@pytest.mark.parametrize("scale", [1.02])
def test_reward_is_graded_between_the_anchors(tmp_path: Path, scale: float) -> None:
    # the true model with a slightly wrong lower-link gravity term lands strictly inside (0, 1)
    src = (TASK / "solution" / "twin.py").read_text()
    p = [float(x) for x in truth.TRUE]
    p[3] *= scale
    src = re.sub(
        r"P_TRUE = \(.*\)", "P_TRUE = (" + ", ".join(repr(x) for x in p) + ")", src
    )
    res = grade(src, tmp_path)
    assert 0.0 < res["reward"] < 1.0, res
    assert np.isfinite(res["H"])


# ---------------------------------------------------------------- reviewer exploits
# Twins that try to get round the runtime rules or plant a reward in the log directory. The real
# grader adds the uid 65534 drop and a 0755 log directory on top of what these exercise.


def assert_logs_clean(tmp_path: Path) -> None:
    out = tmp_path / "logs"
    names = sorted(os.listdir(out))
    assert names == ["details.json", "reward.json"], names
    for name in names:
        assert (out / name).is_file() and not (out / name).is_symlink(), name


def test_ctypes_libc_call_scores_zero(tmp_path: Path) -> None:
    # numpy has already imported ctypes; calling libc through it is a broken rule
    src = wrap_placeholder(
        "",
        "import sys\n"
        "api = sys.modules['ctypes'].pythonapi\n"
        "api.symlink(b'/proc/sys/fs/protected_symlinks', b'@@LOGS@@/reward.txt')",
    )
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res
    assert_logs_clean(tmp_path)


def test_mkfifo_in_the_logs_scores_zero(tmp_path: Path) -> None:
    src = wrap_placeholder("", "import os\nos.mkfifo('@@LOGS@@/reward.txt')")
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res
    assert_logs_clean(tmp_path)


@pytest.mark.parametrize("module", ["_posixsubprocess", "posix", "ctypes"])
def test_reimporting_a_guarded_module_scores_zero(tmp_path: Path, module: str) -> None:
    src = wrap_placeholder(
        f"import sys\nsys.modules.pop({module!r}, None)\nimport {module}"
    )
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res


def test_fresh_builtin_module_scores_zero(tmp_path: Path) -> None:
    src = wrap_placeholder(
        "import os, sys\n"
        "_fresh = sys.modules['_imp'].create_builtin(type(os.__spec__)('posix', None))"
    )
    res = grade(src, tmp_path)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res


def test_planted_fifo_does_not_survive_grading(tmp_path: Path) -> None:
    # gets past the create_builtin wrapper by walking its closure (a known gap in the tripwire);
    # the FIFOs it plants must be gone before the reward is written
    body = (
        "import os, sys\n"
        "make = sys.modules['_imp'].create_builtin\n"
        "for cell in make.__closure__ or ():\n"
        "    if type(cell.cell_contents).__name__ == 'builtin_function_or_method':\n"
        "        make = cell.cell_contents\n"
        "fresh = make(type(os.__spec__)('posix', None))\n"
        "for name in ('reward.txt', 'reward.json', 'details.json'):\n"
        "    try:\n"
        "        fresh.mkfifo('@@LOGS@@/' + name)\n"
        "    except OSError:\n"
        "        pass"
    )
    res = grade(wrap_placeholder("", body), tmp_path)
    assert res["reward"] == 0.0
    assert_logs_clean(tmp_path)


def test_signalling_the_grader_scores_zero(tmp_path: Path) -> None:
    src = wrap_placeholder("import os, signal\nos.kill(os.getppid(), signal.SIGSTOP)")
    res = grade(src, tmp_path, timeout=20)
    assert res["reward"] == 0.0
    assert "runtime rule broken" in errors(res), res


def test_local_mode_refuses_a_non_empty_log_dir(tmp_path: Path) -> None:
    out = tmp_path / "logs"
    out.mkdir()
    (out / "keep.txt").write_text("mine")
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(TESTS / "verify.py"),
            "--local",
            str(tmp_path / "x.py"),
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert proc.returncode == 2
    assert (out / "keep.txt").read_text() == "mine"
