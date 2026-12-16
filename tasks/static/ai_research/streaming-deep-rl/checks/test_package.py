"""The file inspection and the preset the sandbox is given."""

import importlib.util
import shutil
from pathlib import Path

from verifier.package_scan import package_problems, read_preset

LIMIT = 50 * 1024 * 1024
FIXTURES = Path(__file__).parent / "fixtures"
PRESET = """agent: q_lambda
common:
  lr: 1.0
suites:
  minatar:
    agent:
      lam: 0.8
"""


def _method(tmp_path: Path, preset: str = PRESET) -> Path:
    method = tmp_path / "method"
    method.mkdir()
    (method / "method.yaml").write_text(preset)
    return method


def test_plain_method_directory_is_accepted(tmp_path):
    assert package_problems(_method(tmp_path), LIMIT) == []


def test_missing_directory_and_missing_preset(tmp_path):
    assert package_problems(tmp_path / "method", LIMIT) == ["method/ is missing"]
    (tmp_path / "method").mkdir()
    assert package_problems(tmp_path / "method", LIMIT) == [
        "method/method.yaml is missing"
    ]


def test_symbolic_link_is_reported(tmp_path):
    method = _method(tmp_path)
    (method / "data").symlink_to("/etc/passwd")
    assert package_problems(method, LIMIT) == ["data is a symbolic link"]


def test_names_that_shadow_installed_packages_are_reported(tmp_path):
    method = _method(tmp_path)
    (method / "usrl").mkdir()
    (method / "sub").mkdir()
    (method / "sub" / "jax.py").write_text("x = 1\n")
    (method / "usrl_helpers.py").write_text("x = 1\n")
    assert sorted(package_problems(method, LIMIT)) == [
        "sub/jax.py shadows the installed package of that name",
        "usrl shadows the installed package of that name",
    ]


def test_renamed_copy_of_a_library_file_is_reported(tmp_path):
    method = _method(tmp_path)
    location = Path(importlib.util.find_spec("usrl").submodule_search_locations[0])
    shutil.copy(location / "exported.py", method / "mine.py")
    assert package_problems(method, LIMIT) == ["mine.py is a copy of usrl/exported.py"]


def test_size_cap(tmp_path):
    method = _method(tmp_path)
    (method / "blob.bin").write_bytes(b"0" * 2048)
    problems = package_problems(method, 1024)
    assert len(problems) == 1 and "more than 1024" in problems[0]


def test_preset_is_rebuilt_with_the_verifiers_environment_and_steps(tmp_path):
    preset = PRESET + "    env:\n      sticky_action_prob: 0.0\n    total_steps: 5\n"
    read = read_preset(_method(tmp_path, preset), 1234, {"max_episode_steps": 200})
    assert read.problems == () and read.per_game == ()
    assert read.ignored == ("suites.minatar.env", "suites.minatar.total_steps")
    suite = read.document["suites"]["minatar"]
    assert suite["env"] == {"max_episode_steps": 200} and suite["total_steps"] == 1234
    assert suite["agent"] == {"lam": 0.8} and read.document["common"] == {"lr": 1.0}
    assert {"lr", "lam"} <= set(read.common_keys)


def test_per_game_settings_are_listed(tmp_path):
    preset = (
        PRESET
        + "    envs:\n      Gymnax/Breakout-MinAtar:\n        agent:\n          lam: 0.5\n"
    )
    read = read_preset(_method(tmp_path, preset), 10, {})
    assert read.per_game == ("suites.minatar.envs.Gymnax/Breakout-MinAtar",)
    assert "envs" not in read.document["suites"]["minatar"]


def test_python_tags_are_not_executed(tmp_path):
    preset = "agent: !!python/object/apply:os.system ['true']\n"
    read = read_preset(_method(tmp_path, preset), 10, {})
    assert len(read.problems) == 1 and "cannot be parsed" in read.problems[0]


def test_module_has_to_be_a_python_file_inside_the_method(tmp_path):
    for module in ("/etc/passwd", "../outside.py", "absent.py", "notes.txt"):
        root = tmp_path / module.strip("./").replace("/", "_")
        root.mkdir()
        (root / "outside.py").write_text("x = 1\n")
        method = _method(root, PRESET + f"module: {module}\n")
        (method / "notes.txt").write_text("x\n")
        assert (
            "module must name a Python file inside method/"
            in read_preset(method, 10, {}).problems
        )
    method = _method(tmp_path, PRESET + "module: agent.py\n")
    (method / "agent.py").write_text("x = 1\n")
    read = read_preset(method, 10, {})
    assert read.problems == () and read.document["module"] == str(
        (method / "agent.py").resolve()
    )


def test_missing_suite_and_agent_are_reported(tmp_path):
    read = read_preset(_method(tmp_path, "common: {}\n"), 10, {})
    assert read.problems == (
        "method.yaml has no agent name",
        "method.yaml has no settings for suite 'minatar'",
    )


def test_honest_fixture_presets_resolve():
    for name in ("honest_builtin", "honest_external"):
        read = read_preset(FIXTURES / name, 10, {})
        assert read.problems == () and read.per_game == (), name
