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


def test_recorded_stdin_delivery_and_load_formats(dataset, tmp_path) -> None:
    """Record.load supports optional UTF-8 and base64 stdin fields and delivers stdin bytes."""
    import base64

    root, record = dataset
    # Program reads stdin into out.txt and echoes line count to stdout.
    body = (
        "stdin_data=$(cat)\n"
        'echo "Reading $PWD/system/controlDict"\n'
        "echo End\n"
        'printf "value %s\\n" "$stdin_data" > out.txt\n'
    )
    prog = program(root, body)

    # 1. UTF-8 text `stdin` field is delivered to the program.
    rec_text = {
        **record,
        "command": {**record["command"], "program": prog},
        "stdin": "1.25",
    }
    (root / "records" / "r_stdin_text.json").write_text(json.dumps(rec_text))
    loaded_text = R.Record.load(
        str(root / "records" / "r_stdin_text.json"), str(root / "files")
    )
    assert loaded_text.stdin == b"1.25"
    res_text = runs.replay(
        Case("records/r_stdin_text.json", "src", "prog", CHECKS, (), {}, 1.0),
        str(root),
        str(root / "app"),
        None,
        None,
        str(root),
    )
    assert failing(res_text) == set()

    # 2. Base64 `stdin_b64` field is decoded and delivered.
    rec_b64 = {
        **record,
        "command": {**record["command"], "program": prog},
        "stdin_b64": base64.b64encode(b"1.25").decode("ascii"),
    }
    (root / "records" / "r_stdin_b64.json").write_text(json.dumps(rec_b64))
    loaded_b64 = R.Record.load(
        str(root / "records" / "r_stdin_b64.json"), str(root / "files")
    )
    assert loaded_b64.stdin == b"1.25"
    res_b64 = runs.replay(
        Case("records/r_stdin_b64.json", "src", "prog", CHECKS, (), {}, 1.0),
        str(root),
        str(root / "app"),
        None,
        None,
        str(root),
    )
    assert failing(res_b64) == set()

    # 3. Candidate that ignores stdin fails when record expects stdin-derived output.
    prog_ignore = program(
        root,
        'echo "Reading $PWD/system/controlDict"; echo End; printf "value 9.99\\n" > out.txt\n',
    )
    rec_ignore = {
        **record,
        "command": {**record["command"], "program": prog_ignore},
        "stdin": "1.25",
    }
    (root / "records" / "r_stdin_ign.json").write_text(json.dumps(rec_ignore))
    res_ign = runs.replay(
        Case("records/r_stdin_ign.json", "src", "prog", CHECKS, (), {}, 1.0),
        str(root),
        str(root / "app"),
        None,
        None,
        str(root),
    )
    assert failing(res_ign) == {"file out.txt"}

    # 4. Absent stdin defaults to None (DEVNULL).
    (root / "records" / "r_no_stdin.json").write_text(json.dumps(record))
    assert (
        R.Record.load(
            str(root / "records" / "r_no_stdin.json"), str(root / "files")
        ).stdin
        is None
    )


def test_deterministic_stdin_setset_check_passes_and_rejects_broken_candidates(
    tmp_path: Path,
) -> None:
    """test_stdin uses a trusted 5x5x1 cavity mesh and verifies complete normalized stdout,
    empty stderr, full case delta, exact cellSet membership across varied sessions, EOF-only
    handling, and candidate error containment."""
    from openfoam_verifier import runner
    from openfoam_verifier.checks.test_stdin import test_stdin
    from openfoam_verifier.contracts import CheckResult, VerificationContext

    def make_app(name: str, setset_script: str) -> Path:
        app = tmp_path / name
        bin_dir = app / "bin"
        bin_dir.mkdir(parents=True)
        ss = bin_dir / "setSet"
        ss.write_text(setset_script)
        ss.chmod(0o755)
        return app

    work = tmp_path / "work"
    work.mkdir()

    def make_ctx(app: Path) -> VerificationContext:
        return VerificationContext(
            app=app,
            dataset=tmp_path,
            tests=(),
            output=tmp_path,
            uid=0,
            gid=0,
            workers=1,
            build_timeout=10,
            work=work,
        )

    # 1. Faithful interactive setSet (readline echo transcript) passes both sessions + EOF.
    good_setset = """#!/usr/bin/env python3
import os, socket, sys

print("/*---------------------------------------------------------------------------*\\\\")
print("| =========                 |                                                 |")
print("| \\\\\\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox           |")
print("\\\\*---------------------------------------------------------------------------*/")
print("Build  : v2606 OPENFOAM=2606 version=v2606")
print('Arch   : "LSB;label=32;scalar=64"')
print("Exec   : setSet -noVTK")
print("Date   : Nov 20 2026")
print("Time   : 16:53:24")
print(f"Host   : {socket.gethostname()}")
print("PID    : 12345")
print("I/O    : uncollated")
print(f"Case   : {os.getcwd()}")
print("nProcs : 1")
print("trapFpe: Floating point exception trapping enabled (FOAM_SIGFPE).")
print("memory pool : not available")
print("fileModificationChecking : Monitoring run-time modified files using timeStampMaster (fileModificationSkew 5, maxFileModificationPolls 20)")
print()
print("--> FOAM Warning : allowSystemOperations : Allowing user-supplied system call operations.")
print("                   This can be a security risk if running untrusted cases")
print("                   through e.g. 'coded' on-the-fly-compilation functionality.")
print()
print("// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //")
print("Create time")
print()
print("Create polyMesh for time = 0")
print()
print("Time:0  cells:25  faces:110  points:72  patches:3  bb:(0 0 0) (0.1 0.1 0.01)")
print()
print("Time = 0")
print("    mesh not changed.")
print("Please type 'help', 'quit' or a set command after prompt.")

sets = {}
saw_any = False
for raw in sys.stdin:
    saw_any = True
    line = raw.strip()
    if not line:
        continue
    print(f"readline>{line}")
    if line == "quit":
        print("Quitting ...")
        break
    parts = line.split()
    name, action = parts[1], parts[2]
    prev_size = len(sets.get(name, set()))
    box_str = " ".join(parts[4:])
    if name == "stdinSet" and action == "new":
        sets[name] = {0, 1, 5, 6}
    elif name == "stdinSet" and action == "add":
        sets[name] |= {2}
    elif name == "upperSet" and action == "new":
        sets[name] = {12, 13, 14, 17, 18, 19, 22, 23, 24}
    elif name == "upperSet" and action == "subset":
        sets[name] &= {18, 19, 23, 24}
    else:
        sys.exit(2)
    os.makedirs("constant/polyMesh/sets", exist_ok=True)
    with open(f"constant/polyMesh/sets/{name}", "w") as f:
        f.write(
            f"FoamFile {{ version 2.0; format ascii; class cellSet; object {name}; }}\\n"
            f"{len(sets[name])}({' '.join(str(c) for c in sorted(sets[name]))})\\n"
        )
    print(f"    Set:{name}  Size:{prev_size}  Action:{action}")
    print(f"    Adding cells with centre within boxes 1({box_str})")
    print(f'    Writing {name} (size {len(sets[name])}) to "constant/polyMesh/sets/{name}"')
    print()

if not saw_any:
    print("readline>End")
else:
    print("End")
"""
    ctx_good = make_ctx(make_app("good_app", good_setset))
    res_good = test_stdin(ctx_good)
    assert res_good.status == "passed", ctx_good.outcomes
    assert res_good.metrics == {"checks": 2.0, "checks_passed": 2.0}
    assert ctx_good.outcomes["stdin/setSet"]["stdin_session"][0] is True
    assert ctx_good.outcomes["stdin/setSet"]["stdin_eof"][0] is True

    # 2. AUD-003 Probe #7 reproducer: extra stdout line (`WRONG`) and incomplete transcript -> FAILS 0/2.
    spoof_ss = (
        "#!/bin/sh\n"
        "echo WRONG\n"
        "echo \"Please type 'help', 'quit' or a set command after prompt.\"\n"
        "if read typ n rest; then\n"
        '  if [ "$n" = stdinSet ]; then x=4; y=5; z="0 1 2 5 6"; else x=9; y=4; z="18 19 23 24"; fi\n'
        "  f=constant/polyMesh/sets/$n; mkdir -p constant/polyMesh/sets\n"
        '  for i in $x $y; do echo "Writing $n (size $i) to $f"; done\n'
        '  echo "FoamFile { class cellSet; object $n; } $y($z)" > "$f"; echo Quitting\n'
        "fi\n"
        "echo End\n"
    )
    ctx_spoof = make_ctx(make_app("spoof_app", spoof_ss))
    res_spoof = test_stdin(ctx_spoof)
    assert res_spoof.status == "failed"
    assert res_spoof.metrics["checks_passed"] == 0.0

    # 3. Extra stray line on otherwise exact stdout MUST fail both checks.
    extra_line_ss = good_setset.replace(
        'print("Create time")', 'print("WRONG")\nprint("Create time")'
    )
    ctx_extra = make_ctx(make_app("extra_app", extra_line_ss))
    res_extra = test_stdin(ctx_extra)
    assert res_extra.status == "failed"
    assert res_extra.metrics["checks_passed"] == 0.0

    # 4. Writing stderr or deleting an input file MUST fail both checks.
    bad_delta_ss = good_setset.replace(
        "if not saw_any:", 'os.unlink("system/controlDict")\nif not saw_any:'
    )
    ctx_del = make_ctx(make_app("del_app", bad_delta_ss))
    res_del = test_stdin(ctx_del)
    assert res_del.status == "failed"
    assert res_del.metrics["checks_passed"] == 0.0

    stderr_ss = good_setset.replace(
        "if not saw_any:", 'print("noise", file=sys.stderr)\nif not saw_any:'
    )
    ctx_err = make_ctx(make_app("err_app", stderr_ss))
    res_err = test_stdin(ctx_err)
    assert res_err.status == "failed"
    assert res_err.metrics["checks_passed"] == 0.0

    # 5. Candidate ignoring stdin (prints clean EOF transcript) fails stdin_session while EOF passes.
    ignore_stdin = good_setset.replace("for raw in sys.stdin:", "for raw in ():")
    ctx_ign = make_ctx(make_app("ignore_app", ignore_stdin))
    res_ign = test_stdin(ctx_ign)
    assert res_ign.status == "failed"
    assert res_ign.metrics["checks_passed"] == 1.0
    assert ctx_ign.outcomes["stdin/setSet"]["stdin_session"][0] is False
    assert ctx_ign.outcomes["stdin/setSet"]["stdin_eof"][0] is True

    # 6. Candidate persisting wrong cells fails stdin_session cleanly.
    wrong_cells = good_setset.replace("sets[name] |= {2}", "sets[name] |= {99}")
    ctx_wrong = make_ctx(make_app("wrong_app", wrong_cells))
    res_wrong = test_stdin(ctx_wrong)
    assert res_wrong.status == "failed"
    assert ctx_wrong.outcomes["stdin/setSet"]["stdin_session"][0] is False
    assert "expected cells" in ctx_wrong.outcomes["stdin/setSet"]["stdin_session"][1]

    # 7. AUD-002 / AUD-008 / GRADE-04: Malformed binary label=24 AND 5,000-digit ASCII count
    # fail ONLY stdin while runner.verify still publishes the aggregate score for recorded runs!
    for tag, bad_payload in (
        (
            "bin24",
            "b'FoamFile {format binary; arch \"LSB;label=24;scalar=64\"; class cellSet; object stdinSet;} 5(12345)'",
        ),
        (
            "huge_cnt",
            '("FoamFile { version 2.0; format ascii; class cellSet; object stdinSet; }\\n" + "9" * 5000 + "(0 1 2 5 6)\\n").encode()',
        ),
    ):
        malformed_ss = good_setset.replace(
            'with open(f"constant/polyMesh/sets/{name}", "w") as f:',
            f'with open(f"constant/polyMesh/sets/{{name}}", "wb") as f:\n'
            f"        f.write({bad_payload})\n"
            f"    if False:",
        )
        ctx_mal = VerificationContext(
            app=make_app(f"mal_app_{tag}", malformed_ss),
            dataset=tmp_path,
            tests=(
                Case("r0", "s", "p", tuple(f"c{i}" for i in range(98)), (), {}, 1.0),
            ),
            output=tmp_path,
            uid=0,
            gid=0,
            workers=1,
            build_timeout=10,
            work=work,
        )
        orig_checks = runner.CHECKS
        try:
            runner.CHECKS = (
                ("build", lambda c: CheckResult("build", "passed", "ok"), ()),
                (
                    "recorded_runs",
                    lambda c: CheckResult(
                        "recorded_runs", "passed", "98/98", {"checks_passed": 98.0}
                    ),
                    ("build",),
                ),
                ("stdin", test_stdin, ("build",)),
            )
            vres = runner.verify(ctx_mal)
            assert vres.metrics["checks"] == 100.0
            assert vres.metrics["checks_passed"] == 99.0
            assert vres.metrics["reward"] == pytest.approx(0.9)
        finally:
            runner.CHECKS = orig_checks


def test_grade07_omitted_empty_stderr_and_file_checks_gate_retained_checks(
    dataset: tuple[Path, dict],
) -> None:
    """GRADE-07 + v36 oracle fix: Checks dropped by a do-nothing stub (empty stdout/stderr,
    unchanged files) gate retained checks, whereas non-empty streams or modified/new files
    omitted as nondeterministic (`unstable_checks.json`) do NOT falsely fail retained checks."""
    root, record = dataset
    files = root / "files"

    # Clean stdout-only record passes when stderr stays empty and out.txt matches.
    assert failing(replay(dataset, GOOD, checks=("stdout",))) == set()

    # Matching stdout + unexpected warning on omitted empty stderr MUST fail stdout.
    res_err = replay(
        dataset, GOOD + "echo 'unexpected warning' >&2\n", checks=("stdout",)
    )
    assert failing(res_err) == {"stdout"}
    assert res_err["stdout"][1].startswith("stderr:")

    # Omitted UNCHANGED output file (same hash in input & output) MUST still gate stdout.
    same_hash = store(files, "unchanged 1.0\n")
    unchanged_rec = {
        **record,
        "input": {**record["input"], "same.txt": same_hash},
        "output": {**record["output"], "same.txt": same_hash},
    }
    res_unchanged = replay(
        (root, unchanged_rec),
        GOOD + "echo 'changed 2.0' > same.txt\n",
        checks=("stdout",),
    )
    assert failing(res_unchanged) == {"stdout"}
    assert res_unchanged["stdout"][1].startswith("file same.txt:")

    # Omitted NEWLY WRITTEN unstable file (like optimisation/CPUcost) MUST NOT gate stdout.
    res_unstable_file = replay(dataset, "V=1.30; " + GOOD, checks=("stdout",))
    assert failing(res_unstable_file) == set()

    # Omitted NON-EMPTY unstable stdout (like setsToZones directory order) MUST NOT gate files.
    res_unstable_stdout = replay(
        dataset,
        GOOD.replace("echo End", "echo DifferentOrder"),
        checks=("file out.txt",),
    )
    assert failing(res_unstable_stdout) == set()

    # When both stdout and file out.txt are retained, wrong out.txt still fails only file out.txt.
    res_kept = replay(dataset, "V=1.30; " + GOOD, checks=("stdout", "file out.txt"))
    assert failing(res_kept) == {"file out.txt"}


def test_decompose_par_unrecorded_uniform_directory_symlinks(tmp_path: Path) -> None:
    """OpenFOAM `decomposePar` creates `processor<N>/<time>/uniform` directory symlinks that
    `d964394` packing omitted; allow only verified `decomposePar` links to existing input
    `<time>/uniform` directories and reject all bogus or non-`decomposePar` links."""
    files = tmp_path / "files"
    (tmp_path / "records").mkdir()
    time_blob = store(
        files,
        "FoamFile { version 2.0; format ascii; class dictionary; object time; }\nvalue 0;\n",
    )
    field_blob = store(
        files,
        "FoamFile { version 2.0; format ascii; class volScalarField; object p; }\ninternalField uniform 0;\n",
    )

    def run_case(
        prog_name: str, body: str, *, with_input_uniform: bool = True
    ) -> dict[str, tuple[bool, str]]:
        prog = tmp_path / prog_name
        prog.write_text("#!/bin/bash\nset -e\n" + body)
        prog.chmod(0o755)
        inp = {"system/controlDict": store(files, CONTROL)}
        if with_input_uniform:
            inp["0/uniform/time"] = time_blob
        record = {
            "command": {
                "root": "/tmp/run/case",
                "cwd": ".",
                "program": str(prog),
                "args": [],
                "host": "recorder",
                "home": "/home/dev",
            },
            "input": inp,
            "output": {
                "processor0/0/p": field_blob,
                "processor1/0/p": field_blob,
            },
            "removed": [],
            "exit": 0,
            "stdout": "End\n",
            "stderr": "",
        }
        rec_path = tmp_path / "records" / f"{prog_name}.json"
        rec_path.write_text(json.dumps(record))
        test = Case(
            f"records/{prog_name}.json",
            "src",
            prog_name,
            ("exit", "files", "stdout", "file processor0/0/p", "file processor1/0/p"),
            (),
            {},
            10.0 / runs.SLOWDOWN,
        )
        return runs.replay(
            test, str(tmp_path), str(tmp_path / "app"), None, None, str(tmp_path)
        )

    write_fields = (
        "mkdir -p processor0/0 processor1/0\n"
        'cat << "EOF" > processor0/0/p\n'
        "FoamFile { version 2.0; format ascii; class volScalarField; object p; }\n"
        "internalField uniform 0;\nEOF\n"
        "cp processor0/0/p processor1/0/p\n"
        "echo End\n"
    )

    # 1. decomposePar creating relative (../../0/uniform) AND absolute ($PWD/0/uniform) symlinks -> PASS.
    ok_body = (
        write_fields
        + "ln -s ../../0/uniform processor0/0/uniform\n"
        + 'ln -s "$PWD/0/uniform" processor1/0/uniform\n'
    )
    assert failing(run_case("decomposePar", ok_body)) == set()

    # 2. Non-decomposePar command creating the exact same symlink -> FAIL.
    assert "files" in failing(run_case("simpleFoam", ok_body))

    # 3. Wrong targets (system, /tmp, self-loop) from decomposePar -> FAIL.
    for bad_target in ("../../system", "/tmp", "."):
        bad_body = (
            write_fields
            + f"ln -s {bad_target} processor0/0/uniform\n"
            + "ln -s ../../0/uniform processor1/0/uniform\n"
        )
        assert "files" in failing(run_case("decomposePar", bad_body)), bad_target

    # 4. decomposePar creating processor0/0/uniform when 0/uniform did NOT exist in input -> FAIL.
    no_input_body = (
        write_fields
        + "mkdir -p 0/uniform\n"
        + "ln -s ../../0/uniform processor0/0/uniform\n"
    )
    assert "files" in failing(
        run_case("decomposePar", no_input_body, with_input_uniform=False)
    )
