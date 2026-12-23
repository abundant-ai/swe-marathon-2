"""Replaying a recorded run with a stand-in program: each check passes only when the program
reproduces that part of the recorded outcome."""

import hashlib
import json
import os
from pathlib import Path

import pytest
from openfoam_verifier import recorded as R
from openfoam_verifier.checks import test_recorded_runs as runs
from openfoam_verifier.contracts import Test as Case

CONTROL = "FoamFile { version 2.0; format ascii; class dictionary; object controlDict; }\nendTime 1;\n"
OUT = "value 1.25\n"
CHECKS = ("exit", "files", "stdout", "stderr", "file out.txt")


def store(files_dir, text):
    data = text.encode()
    h = hashlib.sha256(data).hexdigest()
    (files_dir / h[:2]).mkdir(parents=True, exist_ok=True)
    (files_dir / h[:2] / h).write_bytes(data)
    return h


@pytest.fixture
def dataset(tmp_path):
    """A one-record dataset like the published one: records/*.json and files/<h[:2]>/<h>."""
    files = tmp_path / "files"
    (tmp_path / "records").mkdir()
    record = {
        "command": {
            "root": "/tmp/run/cavity",
            "cwd": ".",
            "program": "",
            "args": [],
            "host": "recorder",
            "home": "/home/dev",
        },
        "input": {"system/controlDict": store(files, CONTROL)},
        "output": {"out.txt": store(files, OUT)},
        "removed": [],
        "exit": 0,
        "stdout": "Reading /tmp/run/cavity/system/controlDict\nEnd\n",
        "stderr": "",
    }
    return tmp_path, record


def program(tmp_path, body):
    path = tmp_path / "prog.sh"
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)
    return str(path)


GOOD = 'echo "Reading $PWD/system/controlDict"; echo End; printf "value %s\\n" "${V:-1.25}" > out.txt\n'


def replay(dataset, body, timeout=10.0, checks=CHECKS):
    root, record = dataset
    record = {
        **record,
        "command": {**record["command"], "program": program(root, body)},
    }
    (root / "records" / "r.json").write_text(json.dumps(record))
    test = Case(
        "records/r.json", "src", "prog", checks, (), {}, timeout / runs.SLOWDOWN
    )
    return runs.replay(test, str(root), str(root / "app"), None, None, str(root))


def failing(result):
    return {name for name, (ok, _) in result.items() if not ok}


def test_faithful_program_passes_every_check(dataset):
    assert failing(replay(dataset, GOOD)) == set()


def test_rounding_in_last_digit_passes(dataset):
    assert failing(replay(dataset, "V=1.26; " + GOOD)) == set()


def test_wrong_value_fails_only_that_file(dataset):
    assert failing(replay(dataset, "V=1.30; " + GOOD)) == {"file out.txt"}


def test_wrong_output_fails_stdout(dataset):
    assert failing(replay(dataset, GOOD.replace("echo End", "echo Finished"))) == {
        "stdout"
    }


# every check of a run also requires its exit code and file changes
def test_wrong_exit_code_fails_every_check(dataset):
    assert failing(replay(dataset, GOOD + "exit 3\n")) == set(CHECKS)


def test_extra_file_fails_every_check(dataset):
    assert failing(replay(dataset, GOOD + "touch extra.txt\n")) == set(CHECKS)


def test_changed_input_fails_every_check(dataset):
    assert failing(replay(dataset, GOOD + "echo x >> system/controlDict\n")) == set(
        CHECKS
    )


def test_missing_output_fails_every_check(dataset):
    assert failing(replay(dataset, GOOD + "rm out.txt\n")) == set(CHECKS)


def test_exit_code_counts_where_its_own_check_was_dropped(dataset):
    assert failing(replay(dataset, GOOD + "exit 3\n", checks=("stdout",))) == {"stdout"}
    assert failing(replay(dataset, GOOD, checks=("stdout",))) == set()


def test_log_files_are_ignored(dataset):
    assert failing(replay(dataset, GOOD + "echo noise > log.prog\n")) == set()
    assert (
        failing(replay(dataset, GOOD + "mkdir -p sub && echo noise > sub/log.prog\n"))
        == set()
    )


def test_log_directory_cannot_hide_extra_files(dataset):
    """Files inside a log.* directory or symlinks named log.* must fail the files gate."""
    res_dir = replay(dataset, GOOD + "mkdir -p log.mesh && echo x > log.mesh/points\n")
    assert failing(res_dir) == set(CHECKS)
    assert "log.mesh/points" in res_dir["files"][1]

    res_nested = replay(
        dataset, GOOD + "mkdir -p sub/log.foo && echo x > sub/log.foo/bar\n"
    )
    assert failing(res_nested) == set(CHECKS)
    assert "sub/log.foo/bar" in res_nested["files"][1]

    res_symlink = replay(dataset, GOOD + "ln -s system log.dir\n")
    assert failing(res_symlink) == set(CHECKS)
    assert "log.dir" in res_symlink["files"][1]


def test_timeout_fails_every_check(dataset, monkeypatch):
    monkeypatch.setattr(runs, "MIN_SECONDS", 1)  # keeps the test short
    assert failing(replay(dataset, "sleep 5\n" + GOOD, timeout=1.0)) == set(CHECKS)


def replay_as(dataset, program_name):
    root, record = dataset
    record = {**record, "command": {**record["command"], "program": program_name}}
    (root / "records" / "r.json").write_text(json.dumps(record))
    test = Case("records/r.json", "src", "prog", CHECKS, (), {}, 10 / runs.SLOWDOWN)
    return runs.replay(test, str(root), str(root / "app"), None, None, str(root))


def test_missing_program_fails_every_check(dataset):
    assert failing(replay_as(dataset, str(dataset[0] / "absent"))) == set(CHECKS)


def test_output_written_as_a_link_fails(dataset):
    body = GOOD + 'cp out.txt .copy; ln -sf "$PWD/.copy" out.txt\n'
    assert "file out.txt" in failing(replay(dataset, body))


def test_mpirun_is_the_systems(dataset, monkeypatch):
    monkeypatch.setattr(R, "MPIRUN", program(dataset[0], GOOD))
    assert failing(replay_as(dataset, "mpirun")) == set()


def test_input_snapshot_is_out_of_the_programs_reach(dataset):
    root, record = dataset
    path = root / "records" / "r.json"
    path.write_text(
        json.dumps({**record, "command": {**record["command"], "program": "true"}})
    )
    rec = R.Record.load(str(path), str(root / "files"))
    run = R.Run(
        rec, R.Limits(env={"PATH": "/usr/bin:/bin"}, timeout=10), work_root=str(root)
    )
    try:
        assert not run.before.startswith(run.work + "/")
        assert os.stat(run.private).st_mode & 0o777 == 0o700
    finally:
        run.close()


def test_time_limit_and_processes():
    assert runs.time_limit(Case("r", "s", "p", (), (), {}, 0.1)) == runs.MIN_SECONDS
    assert runs.time_limit(Case("r", "s", "p", (), (), {}, 2.0)) == 2.0 * runs.SLOWDOWN
    assert R.processes("mpirun", ["-np", "4", "simpleFoam", "-parallel"]) == 4
    assert R.processes("simpleFoam", ["-np", "4"]) == 1


def test_folder_link_above_an_output_is_not_followed(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "p").write_text("secret\n")
    (tmp_path / "case").mkdir()
    (tmp_path / "case" / "0.1").symlink_to(tmp_path / "elsewhere")
    assert not R._regular(str(tmp_path / "case"), "0.1/p")
    (tmp_path / "case" / "0.2").mkdir()
    (tmp_path / "case" / "0.2" / "p").write_text("value\n")
    assert R._regular(str(tmp_path / "case"), "0.2/p")


def test_missing_dataset_content_is_an_evaluation_error(dataset):
    from openfoam_verifier.contracts import EvaluationError

    root, record = dataset
    h = record["output"]["out.txt"]
    (root / "files" / h[:2] / h).unlink()
    with pytest.raises(EvaluationError):
        replay(dataset, GOOD)


def test_silent_executable(dataset: tuple[Path, dict]) -> None:
    """An installed executable that exits successfully without doing any work earns zero."""
    assert failing(replay(dataset, "exit 0\n")) == set(CHECKS)


def test_internal_errors_propagate(
    dataset: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing comparator invalidates evaluation instead of lowering the candidate score."""

    def broken(*args: object) -> None:
        """Model an internal comparison failure after the run has finished."""
        raise RuntimeError("internal regression")

    monkeypatch.setattr(runs.R, "check", broken)
    with pytest.raises(RuntimeError, match="internal regression"):
        replay(dataset, GOOD)


def test_case_root_symlink_is_not_followed(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "p").write_text("secret\n")
    link_root = tmp_path / "case_link"
    link_root.symlink_to(target)
    assert not R._regular(str(link_root), "p")


def test_host_launch_oserror_raises_evaluation_error(dataset, monkeypatch):
    import errno

    from openfoam_verifier.contracts import EvaluationError

    def boom(*args, **kwargs):
        raise OSError(errno.ENOMEM, "Cannot allocate memory")

    monkeypatch.setattr(R.subprocess, "Popen", boom)
    with pytest.raises(EvaluationError):
        replay(dataset, GOOD)


def test_bounded_stream_capture_caps_infinite_stdout_and_stderr(
    dataset, monkeypatch
) -> None:
    """Excessive stdout or stderr fails the run cleanly without OOM or full timeout."""
    monkeypatch.setattr(R, "MAX_STREAM_BYTES", 4096)
    monkeypatch.setattr(runs, "MIN_SECONDS", 5)

    out_res = replay(dataset, "yes spam\n", timeout=5.0)
    assert failing(out_res) == set(CHECKS)
    assert "stdout exceeded" in out_res["stdout"][1]

    err_res = replay(dataset, "yes spam >&2\n", timeout=5.0)
    assert failing(err_res) == set(CHECKS)
    assert "stderr exceeded" in err_res["stderr"][1]


def test_deeply_nested_candidate_dir_and_chown_enametoolong_fail_cleanly(
    dataset, tmp_path, monkeypatch
) -> None:
    """ENAMETOOLONG from deeply nested candidate directories fails the case cleanly."""
    import errno

    # 1. _chown_tree itself tolerates ENAMETOOLONG without raising.
    target = tmp_path / "tree"
    (target / "sub").mkdir(parents=True)

    def fake_chown(path, uid, gid, *, follow_symlinks=False):
        if str(path).endswith("sub"):
            raise OSError(errno.ENAMETOOLONG, "File name too long")

    monkeypatch.setattr(R.os, "chown", fake_chown)
    R._chown_tree(target, 0, 0)

    # 2. Run.__init__ catches OSError during post-run teardown and fails files cleanly.
    root, record = dataset
    rec_path = root / "records" / "r_chown.json"
    rec_path.write_text(
        json.dumps(
            {**record, "command": {**record["command"], "program": program(root, GOOD)}}
        )
    )
    rec = R.Record.load(str(rec_path), str(root / "files"))
    chown_calls = 0

    def fail_on_rechown(_root, uid, _gid):
        nonlocal chown_calls
        chown_calls += 1
        if uid == 0:
            raise OSError(errno.ENAMETOOLONG, "File name too long")

    real_popen = R.subprocess.Popen

    def no_user_popen(cmd, **kwargs):
        kwargs.pop("user", None)
        kwargs.pop("group", None)
        kwargs.pop("extra_groups", None)
        return real_popen(cmd, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(R.os, "geteuid", lambda: 0)
        mp.setattr(R, "_chown_tree", fail_on_rechown)
        mp.setattr(R, "kill_user", lambda _uid: None)
        mp.setattr(R, "clean_user_temp", lambda _uid: None)
        mp.setattr(R.subprocess, "Popen", no_user_popen)
        run = R.Run(
            rec,
            R.Limits(env={"PATH": "/usr/bin:/bin"}, timeout=5.0, uid=10105, gid=10105),
            work_root=str(root),
        )
        try:
            assert chown_calls == 2
            assert run.fs_error is not None and "File name too long" in run.fs_error
            checks = R.check(run)
            assert not checks["files"].ok
        finally:
            run.close()

    # 3. A candidate creating a directory tree deeper than PATH_MAX fails cleanly (not EvaluationError).
    body = (
        GOOD
        + 'python3 -c \'import os\nfor _ in range(300):\n os.mkdir("aaaaaaaaaaaaaaa"); os.chdir("aaaaaaaaaaaaaaa")\n\'\n'
    )
    res = replay(dataset, body)
    assert failing(res) == set(CHECKS)
    assert "files:" in res["stdout"][1] or "unreadable" in res["files"][1]


def test_unexpected_directory_symlink_fails_files_gate(dataset) -> None:
    """Creating a bogus directory symlink (including a self-loop) fails the files gate."""
    res_dir_link = replay(dataset, GOOD + "ln -s system latest\n")
    assert failing(res_dir_link) == set(CHECKS)
    assert "latest" in res_dir_link["files"][1]

    res_loop_link = replay(dataset, GOOD + "ln -s . loop\n")
    assert failing(res_loop_link) == set(CHECKS)
    assert "loop" in res_loop_link["files"][1]

    # An expected directory symlink recorded in output still passes.
    root, record = dataset
    rec_with_link = {
        **record,
        "output": {**record["output"], "latest": "link:system"},
    }
    res_expected = replay((root, rec_with_link), GOOD + "ln -s system latest\n")
    assert failing(res_expected) == set()
