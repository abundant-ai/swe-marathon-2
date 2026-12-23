"""Regression tests for OpenFOAM verifier isolation, source screening, build handling, and hygiene."""

from __future__ import annotations

import errno
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import tarfile
import time
import tomllib
import zipfile
from concurrent.futures import Future
from pathlib import Path

import pytest
from openfoam_verifier import recorded as R
from openfoam_verifier import source as S
from openfoam_verifier.checks import test_build as B
from openfoam_verifier.checks import test_recorded_runs as RR
from openfoam_verifier.contracts import EvaluationError, VerificationContext
from openfoam_verifier.contracts import Test as Case

TASK_DIR = Path(__file__).resolve().parents[1]


# ---- Worker UID isolation & zombie/multithread-safe kill_user ----


def test_worker_slots_distinct_and_rejects_duplicates(tmp_path: Path) -> None:
    ctx = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=(),
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=3,
        build_timeout=10,
        work=tmp_path,
        worker_uids=((10100, 10100), (10101, 10101), (10102, 10102)),
    )
    assert RR._worker_slots(ctx) == [(10100, 10100), (10101, 10101), (10102, 10102)]

    dup = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=(),
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=2,
        build_timeout=10,
        work=tmp_path,
        worker_uids=((10100, 10100), (10100, 10100)),
    )
    with pytest.raises(EvaluationError, match="duplicate worker UIDs"):
        RR._worker_slots(dup)


def test_proc_matches_uid_handles_single_and_multithreaded_zombies(
    tmp_path: Path,
) -> None:
    # Live process matching uid -> True
    live = tmp_path / "100"
    live.mkdir()
    (live / "status").write_text(
        "Name:\tprog\nState:\tS (sleeping)\nThreads:\t1\nUid:\t10100\t10100\t10100\t10100\n"
    )
    assert R._proc_matches_uid(str(live), 10100) is True
    assert R._proc_matches_uid(str(live), 10101) is False

    # Single-threaded zombie -> False (do not hang kill_user)
    zombie = tmp_path / "101"
    zombie.mkdir()
    (zombie / "status").write_text(
        "Name:\tprog\nState:\tZ (zombie)\nThreads:\t1\nUid:\t10100\t10100\t10100\t10100\n"
    )
    assert R._proc_matches_uid(str(zombie), 10100) is False

    # Dead single-threaded process -> False
    dead = tmp_path / "102"
    dead.mkdir()
    (dead / "status").write_text(
        "Name:\tprog\nState:\tX (dead)\nThreads:\t1\nUid:\t10100\t10100\t10100\t10100\n"
    )
    assert R._proc_matches_uid(str(dead), 10100) is False

    # Multithreaded process whose leader is Z but worker thread is alive -> True
    mt_alive = tmp_path / "103"
    (mt_alive / "task" / "103").mkdir(parents=True)
    (mt_alive / "task" / "104").mkdir(parents=True)
    (mt_alive / "status").write_text(
        "Name:\tmt\nState:\tZ (zombie)\nThreads:\t2\nUid:\t10100\t10100\t10100\t10100\n"
    )
    (mt_alive / "task" / "103" / "status").write_text("State:\tZ (zombie)\n")
    (mt_alive / "task" / "104" / "status").write_text("State:\tR (running)\n")
    assert R._proc_matches_uid(str(mt_alive), 10100) is True

    # Multithreaded process whose leader and all threads are zombies -> False
    (mt_alive / "task" / "104" / "status").write_text("State:\tZ (zombie)\n")
    assert R._proc_matches_uid(str(mt_alive), 10100) is False

    # Multithreaded zombie leader with missing/empty task dir -> conservatively True
    mt_unreadable = tmp_path / "105"
    mt_unreadable.mkdir()
    (mt_unreadable / "status").write_text(
        "Name:\tmt\nState:\tZ (zombie)\nThreads:\t3\nUid:\t10100\t10100\t10100\t10100\n"
    )
    assert R._proc_matches_uid(str(mt_unreadable), 10100) is True


def test_kill_user_kills_live_and_ignores_single_thread_zombie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = {"live_alive": True}
    killed: list[tuple[int, int]] = []

    monkeypatch.setattr(R.os.path, "isdir", lambda p: p == "/proc")
    monkeypatch.setattr(R.os, "listdir", lambda p: ["1", "200", "201", "self"])
    monkeypatch.setattr(R.os, "getpid", lambda: 1)

    def fake_matches(pid_dir: str, uid: int) -> bool:
        if pid_dir == "/proc/200":
            return state["live_alive"]
        return False  # 201 is a zombie already filtered by _proc_matches_uid

    def fake_kill(pid: int, sig: int) -> None:
        killed.append((pid, sig))
        if pid == 200:
            state["live_alive"] = False

    monkeypatch.setattr(R, "_proc_matches_uid", fake_matches)
    monkeypatch.setattr(R.os, "kill", fake_kill)
    monkeypatch.setattr(R.time, "sleep", lambda _: None)

    R.kill_user(10100)
    assert killed == [(200, R.signal.SIGKILL)]


def test_clean_user_temp_removes_only_matching_uid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_dir = tmp_path / "tmp"
    tmp_dir.mkdir()
    mine_file = tmp_dir / "mine.txt"
    mine_file.write_text("x")
    mine_dir = tmp_dir / "minedir"
    mine_dir.mkdir()
    (mine_dir / "nested").write_text("y")
    other_file = tmp_dir / "other.txt"
    other_file.write_text("z")

    my_uid = os.getuid()
    real_scandir = os.scandir

    class FakeEntry:
        def __init__(self, entry: os.DirEntry):
            self._e = entry
            self.path = entry.path

        def stat(self, follow_symlinks: bool = False):
            st = self._e.stat(follow_symlinks=follow_symlinks)
            fake_uid = my_uid if "mine" in self._e.name else my_uid + 1
            return os.stat_result(
                (
                    st.st_mode,
                    st.st_ino,
                    st.st_dev,
                    st.st_nlink,
                    fake_uid,
                    st.st_gid,
                    st.st_size,
                    st.st_atime,
                    st.st_mtime,
                    st.st_ctime,
                )
            )

        def is_dir(self, follow_symlinks: bool = False) -> bool:
            return self._e.is_dir(follow_symlinks=follow_symlinks)

    def fake_scandir(path):
        if path == "/tmp":

            class FakeScandir:
                def __init__(self):
                    self._cm = real_scandir(str(tmp_dir))

                def __enter__(self):
                    return (FakeEntry(e) for e in self._cm.__enter__())

                def __exit__(self, *args):
                    return self._cm.__exit__(*args)

            return FakeScandir()
        return real_scandir(path)

    monkeypatch.setattr(R.os.path, "isdir", lambda p: p == "/tmp")
    monkeypatch.setattr(R.os, "scandir", fake_scandir)

    R.clean_user_temp(my_uid)
    assert not mine_file.exists()
    assert not mine_dir.exists()
    assert other_file.exists()


def test_run_0700_workdir_and_root_rechown_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[tuple] = []
    rec = R.Record(
        command={
            "root": "/tmp/run/case",
            "cwd": ".",
            "program": "true",
            "args": [],
            "host": "h",
            "home": "/home/dev",
        },
        input={},
        output={},
        removed=set(),
        exit=0,
        stdout="",
        stderr="",
        blob=lambda h: "",
    )

    monkeypatch.setattr(R.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        R, "_chown_tree", lambda root, uid, gid: events.append(("chown", uid, gid))
    )
    monkeypatch.setattr(R, "kill_user", lambda uid: events.append(("kill_user", uid)))
    monkeypatch.setattr(
        R, "clean_user_temp", lambda uid: events.append(("clean_temp", uid))
    )

    real_popen = R.subprocess.Popen

    def fake_popen(cmd, **kwargs):
        events.append(("spawn", kwargs.get("user"), kwargs.get("group")))
        kwargs.pop("user", None)
        kwargs.pop("group", None)
        kwargs.pop("extra_groups", None)
        return real_popen(cmd, **kwargs)

    monkeypatch.setattr(R.subprocess, "Popen", fake_popen)

    run = R.Run(
        rec,
        R.Limits(env={"PATH": "/usr/bin:/bin"}, timeout=5.0, uid=10105, gid=10105),
        work_root=str(tmp_path),
    )
    try:
        assert os.stat(run.work).st_mode & 0o777 == 0o700
        assert events == [
            ("chown", 10105, 10105),
            ("spawn", 10105, 10105),
            ("kill_user", 10105),
            ("clean_temp", 10105),
            ("chown", 0, 0),
        ]
    finally:
        run.close()


def test_run_spawn_retries_transient_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0
    real_popen = R.subprocess.Popen

    def flaky_popen(cmd, **kwargs):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise OSError(errno.EAGAIN, "Resource temporarily unavailable")
        return real_popen(cmd, **kwargs)

    monkeypatch.setattr(R.subprocess, "Popen", flaky_popen)
    monkeypatch.setattr(R.time, "sleep", lambda _: None)

    rec = R.Record(
        command={
            "root": "/tmp/run/case",
            "cwd": ".",
            "program": "true",
            "args": [],
            "host": "h",
            "home": "/home/dev",
        },
        input={},
        output={},
        removed=set(),
        exit=0,
        stdout="",
        stderr="",
        blob=lambda h: "",
    )
    run = R.Run(
        rec,
        R.Limits(env={"PATH": "/usr/bin:/bin"}, timeout=5.0),
        work_root=str(tmp_path),
    )
    try:
        assert calls == 3
        assert run.rc == 0
    finally:
        run.close()


def test_check_rejects_case_root_replaced_with_symlink(tmp_path: Path) -> None:
    files = tmp_path / "files"
    data = b"ok\n"
    h = hashlib.sha256(data).hexdigest()
    (files / h[:2]).mkdir(parents=True)
    (files / h[:2] / h).write_bytes(data)

    rec = R.Record(
        command={
            "root": "/tmp/run/case",
            "cwd": ".",
            "program": "true",
            "args": [],
            "host": "h",
            "home": "/home/dev",
        },
        input={},
        output={"out.txt": h},
        removed=set(),
        exit=0,
        stdout="",
        stderr="",
        blob=lambda digest: str(files / digest[:2] / digest),
    )
    run = R.Run(
        rec,
        R.Limits(env={"PATH": "/usr/bin:/bin"}, timeout=5.0),
        work_root=str(tmp_path),
    )
    try:
        decoy = tmp_path / "decoy"
        decoy.mkdir()
        (decoy / "out.txt").write_bytes(data)
        os.rmdir(run.root)
        os.symlink(decoy, run.root)
        res = R.check(run)
        assert not res["files"].ok
        assert not res["file out.txt"].ok
    finally:
        run.close()


def test_recorded_runs_exclusive_worker_slots_and_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify at most one in-flight replay per worker UID slot and clean deadline teardown."""
    active_uids: set[int] = set()
    seen_uids: list[int] = []

    class FakePool:
        def __init__(self, max_workers: int):
            self.max_workers = max_workers
            self._processes = {}
            self.shutdown_calls: list[tuple[bool, bool]] = []

        def submit(self, fn, test, dataset, app, uid, gid, work, deadline):
            assert uid not in active_uids, f"UID {uid} scheduled concurrently!"
            active_uids.add(uid)
            seen_uids.append(uid)
            f: Future = Future()
            f.set_result({c: (True, "") for c in test.checks})
            active_uids.remove(uid)
            return f

        def shutdown(self, wait: bool = True, cancel_futures: bool = False):
            self.shutdown_calls.append((wait, cancel_futures))

    monkeypatch.setattr(RR, "ProcessPoolExecutor", FakePool)
    tests = tuple(
        Case(f"r{i}", "s", "p", ("stdout",), (), {}, float(i + 1), 1) for i in range(5)
    )
    ctx = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=tests,
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=2,
        worker_uids=((10100, 10100), (10101, 10101)),
        build_timeout=10,
        deadline=time.time() + 60.0,
        work=tmp_path,
    )
    res = RR.test_recorded_runs(ctx)
    assert res.status == "passed"
    assert set(seen_uids) <= {10100, 10101}
    assert len(ctx.outcomes) == 5

    # Now test already-expired deadline raises EvaluationError instead of marking cases failed
    ctx_expired = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=tests,
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=2,
        worker_uids=((10100, 10100), (10101, 10101)),
        build_timeout=10,
        deadline=time.time() - 1.0,
        work=tmp_path,
    )
    with pytest.raises(EvaluationError, match="5 of 5 recorded runs unmeasured"):
        RR.test_recorded_runs(ctx_expired)
    assert ctx_expired.outcomes == {}


def test_recorded_runs_deadline_terminates_hanging_in_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An in-flight future that outlives the deadline terminates the pool and raises EvaluationError."""
    terminated: list[bool] = []

    class HangingPool:
        def __init__(self, max_workers: int):
            self._processes = {}
            self.shutdown_wait: bool | None = None

        def submit(self, fn, *args):
            return Future()  # never completes

        def shutdown(self, wait: bool = True, cancel_futures: bool = False):
            self.shutdown_wait = wait

    monkeypatch.setattr(RR, "ProcessPoolExecutor", HangingPool)
    monkeypatch.setattr(RR, "DEADLINE_GRACE", 0.05)
    monkeypatch.setattr(
        RR, "_terminate_pool_workers", lambda pool: terminated.append(True)
    )

    tests = (Case("r0", "s", "p", ("stdout",), (), {}, 1.0, 1),)
    ctx = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=tests,
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=1,
        worker_uids=((10100, 10100),),
        build_timeout=10,
        deadline=time.time() + 0.05,
        work=tmp_path,
    )
    with pytest.raises(EvaluationError, match="1 of 1 recorded runs unmeasured"):
        RR.test_recorded_runs(ctx)
    assert ctx.outcomes == {}
    assert terminated


def test_replay_distinguishes_per_case_timeout_from_verifier_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A genuine per-case timeout fails checks; a verifier-deadline cutoff raises EvaluationError."""
    dataset = tmp_path / "dataset"
    (dataset / "files").mkdir(parents=True)
    rec_path = dataset / "case.json"
    rec_path.write_text(
        json.dumps(
            {
                "command": {
                    "root": "/tmp/run/case",
                    "cwd": ".",
                    "program": "sleep",
                    "args": ["5"],
                    "host": "h",
                    "home": "/home/dev",
                },
                "input": {},
                "output": {},
                "removed": [],
                "exit": 0,
                "stdout": "",
                "stderr": "",
            }
        )
    )
    app = tmp_path / "app"
    (app / "bin").mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    case = Case("case.json", "s", "sleep", ("stdout",), (), {}, 0.1, 1)

    # 1. Expired deadline -> EvaluationError before spawning
    with pytest.raises(EvaluationError, match="verifier deadline reached"):
        RR.replay(
            case,
            str(dataset),
            str(app),
            None,
            None,
            str(work),
            deadline=time.time() - 1.0,
        )

    # 2. Deadline tighter than per-case time_limit(case) -> EvaluationError on timeout
    monkeypatch.setattr(RR, "time_limit", lambda _t: 5.0)
    with pytest.raises(EvaluationError, match="verifier deadline reached"):
        RR.replay(
            case,
            str(dataset),
            str(app),
            None,
            None,
            str(work),
            deadline=time.time() + 0.15,
        )

    # 3. Genuine per-case timeout (deadline well beyond per-case limit) -> failed checks
    monkeypatch.setattr(RR, "time_limit", lambda _t: 0.15)
    out = RR.replay(
        case,
        str(dataset),
        str(app),
        None,
        None,
        str(work),
        deadline=time.time() + 60.0,
    )
    assert out["stdout"][0] is False
    assert "timed out" in out["stdout"][1]


# ---- Source screening: .pyc/__pycache__ stripping & zip-bomb bounds ----


def test_prepare_source_strips_pyc_and_pycache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    app = tmp_path / "app"
    app.mkdir()
    (app / "main.py").write_text("print('hi')\n")
    (app / "stray.pyc").write_bytes(b"\x00\x00\x00\x00fake")
    (app / "legacy.pyo").write_bytes(b"\x00\x00\x00\x00fake")
    (app / "disguised.dat").write_bytes(importlib.util.MAGIC_NUMBER + b"\x00" * 16)
    cache = app / "pkg" / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "mod.cpython-313.pyc").write_bytes(
        importlib.util.MAGIC_NUMBER + b"\x00" * 16
    )
    (app / "pkg" / "mod.py").write_text("x = 1\n")

    assert S.prepare_source(app) is None
    assert (app / "main.py").is_file()
    assert (app / "pkg" / "mod.py").is_file()
    assert not (app / "stray.pyc").exists()
    assert not (app / "legacy.pyo").exists()
    assert not (app / "disguised.dat").exists()
    assert not cache.exists()


def _compress_zstd(payload: bytes) -> bytes:
    if S._stdlib_zstd is not None:
        return S._stdlib_zstd.compress(payload)
    assert S._thirdparty_zstd is not None
    return S._thirdparty_zstd.ZstdCompressor().compress(payload)


def test_prepare_source_bounds_zip_gzip_and_zstd_bombs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")
    monkeypatch.setattr(S, "_MAX_UNPACKED", 16384)

    # Clean small archives (zip, zst, tar.zst) are scanned and retained
    clean_app = tmp_path / "clean"
    clean_app.mkdir()
    ok_zip = clean_app / "small.zip"
    with zipfile.ZipFile(ok_zip, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("readme.txt", b"clean data\n")
    ok_zst = clean_app / "table.zst"
    ok_zst.write_bytes(_compress_zstd(b"0.0 1.0 2.0\n"))
    tbuf = io.BytesIO()
    with tarfile.open(fileobj=tbuf, mode="w:") as t:
        payload = b"int clean_fn() { return 0; }\n"
        info = tarfile.TarInfo("src.cpp")
        info.size = len(payload)
        t.addfile(info, io.BytesIO(payload))
    ok_tzst = clean_app / "src.tar.zst"
    ok_tzst.write_bytes(_compress_zstd(tbuf.getvalue()))

    assert S.prepare_source(clean_app) is None
    assert ok_zip.exists()
    assert ok_zst.exists()
    assert ok_tzst.exists()

    # Zip bomb, gzip bomb, tar.gz bomb, and zstd bomb explicitly reject without silent deletion
    bomb_cases: list[tuple[str, bytes]] = []
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("huge.txt", b"A" * 65536)
    bomb_cases.append(("bomb.zip", zbuf.getvalue()))
    bomb_cases.append(("bomb.gz", gzip.compress(b"B" * 65536)))
    tgzbuf = io.BytesIO()
    with tarfile.open(fileobj=tgzbuf, mode="w:gz") as t:
        payload = b"C" * 65536
        info = tarfile.TarInfo("big.txt")
        info.size = len(payload)
        t.addfile(info, io.BytesIO(payload))
    bomb_cases.append(("bomb.tar.gz", tgzbuf.getvalue()))
    bomb_cases.append(("bomb.zst", _compress_zstd(b"D" * 65536)))

    for fname, raw in bomb_cases:
        app = tmp_path / f"case_{fname}"
        app.mkdir()
        target = app / fname
        target.write_bytes(raw)
        rejection = S.prepare_source(app)
        assert (
            rejection is not None and "unsupported or unreadable archive" in rejection
        )
        assert target.exists(), f"{fname} should be rejected, not silently unlinked"


def test_prepare_source_zstd_upstream_compiled_and_opaque_formats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # Upstream source smuggled inside .zst or .tar.zst is rejected
    zst_copy_app = tmp_path / "zst_copy"
    zst_copy_app.mkdir()
    (zst_copy_app / "hidden.cpp.zst").write_bytes(_compress_zstd(upstream_src.encode()))
    rejection = S.prepare_source(zst_copy_app)
    assert rejection is not None and "upstream" in rejection

    # Upstream source inside .zst prefixed with a Zstandard skippable frame is also caught
    skippable_app = tmp_path / "zst_skip"
    skippable_app.mkdir()
    skippable = b"\x50\x2a\x4d\x18\x00\x00\x00\x00" + _compress_zstd(
        upstream_src.encode()
    )
    (skippable_app / "skip.zst").write_bytes(skippable)
    rejection_skip = S.prepare_source(skippable_app)
    assert rejection_skip is not None

    # Compiled ELF binary inside .zst is removed as a compiled build product
    zst_elf_app = tmp_path / "zst_elf"
    zst_elf_app.mkdir()
    elf_zst = zst_elf_app / "prog.zst"
    elf_zst.write_bytes(_compress_zstd(b"\x7fELF" + b"\x00" * 64))
    assert S.prepare_source(zst_elf_app) is None
    assert not elf_zst.exists()

    # Corrupt/truncated .zst, .7z, and .rar explicitly reject the build without silently unlinking
    for name, payload in (
        ("corrupt.zst", b"\x28\xb5\x2f\xfdGARBAGE"),
        ("data.7z", b"7z\xbc\xaf\x27\x1c" + b"\x00" * 32),
        ("data.rar", b"Rar!\x1a\x07\x00" + b"\x00" * 32),
    ):
        app = tmp_path / f"opaque_{name}"
        app.mkdir()
        f = app / name
        f.write_bytes(payload)
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej
        assert f.exists(), f"{name} must not be silently unlinked"


def test_prepare_source_rejects_upstream_copy_inside_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    app = tmp_path / "app"
    app.mkdir()
    zpath = app / "bundle.zip"
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("hidden.txt", upstream_src)

    rejection = S.prepare_source(app)
    assert rejection is not None and "upstream" in rejection


def _make_tar_bytes(members: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as t:
        for member_name, payload in members:
            info = tarfile.TarInfo(member_name)
            info.size = len(payload)
            t.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def _make_v7_tar_bytes(member_name: str, payload: bytes) -> bytes:
    raw = bytearray(_make_tar_bytes([(member_name, payload)]))
    raw[257:512] = b"\x00" * (512 - 257)
    raw[148:156] = b"        "
    chksum = sum(raw[:512])
    raw[148:156] = f"{chksum:06o}\x00 ".encode("ascii")
    return bytes(raw)


def test_prepare_source_screens_v7_tar_prefixed_zip_and_tar_stream_tricks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """V7 tar, prefixed zipapp, leading-zero tar, concatenated tar, and trailing tar junk are caught."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # 1. V7 tar (no 'ustar' magic): ELF removed, upstream copy rejected, clean retained.
    v7_elf_app = tmp_path / "v7_elf"
    v7_elf_app.mkdir()
    v7_elf = v7_elf_app / "legacy.tar"
    v7_elf.write_bytes(_make_v7_tar_bytes("bin/prog", b"\x7fELF" + b"\x00" * 64))
    assert S.prepare_source(v7_elf_app) is None
    assert not v7_elf.exists()

    v7_copy_app = tmp_path / "v7_copy"
    v7_copy_app.mkdir()
    (v7_copy_app / "legacy.tar").write_bytes(
        _make_v7_tar_bytes("copy.C", upstream_src.encode())
    )
    rej = S.prepare_source(v7_copy_app)
    assert rej is not None and "upstream" in rej

    v7_clean_app = tmp_path / "v7_clean"
    v7_clean_app.mkdir()
    v7_clean = v7_clean_app / "clean.tar"
    v7_clean.write_bytes(_make_v7_tar_bytes("own.C", b"int main() { return 0; }\n"))
    assert S.prepare_source(v7_clean_app) is None
    assert v7_clean.exists()

    # 2. Prefixed ZIP / Python zipapp: bytecode-only removed, upstream inside ZIP or prefix rejected.
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("__main__.pyc", importlib.util.MAGIC_NUMBER + b"\x00" * 16)
    pyz_app = tmp_path / "pyz_pyc"
    pyz_app.mkdir()
    pyz_file = pyz_app / "tool.pyz"
    pyz_file.write_bytes(b"#!/usr/bin/env python3\n" + zbuf.getvalue())
    assert S.prepare_source(pyz_app) is None
    assert not pyz_file.exists()

    zbuf_copy = io.BytesIO()
    with zipfile.ZipFile(zbuf_copy, "w") as z:
        z.writestr("copy.C", upstream_src)
    pyz_copy_app = tmp_path / "pyz_copy"
    pyz_copy_app.mkdir()
    (pyz_copy_app / "tool.pyz").write_bytes(
        b"#!/usr/bin/env python3\n" + zbuf_copy.getvalue()
    )
    rej = S.prepare_source(pyz_copy_app)
    assert rej is not None and "upstream" in rej

    zbuf_clean = io.BytesIO()
    with zipfile.ZipFile(zbuf_clean, "w") as z:
        z.writestr("ok.py", b"print(1)\n")
    polyglot_app = tmp_path / "polyglot_prefix"
    polyglot_app.mkdir()
    (polyglot_app / "poly.cpp").write_bytes(
        upstream_src.encode() + zbuf_clean.getvalue()
    )
    rej = S.prepare_source(polyglot_app)
    assert rej is not None and "upstream" in rej

    # 3. Leading-zero-block tar, concatenated tar, and trailing non-zero tar junk.
    lz_app = tmp_path / "leading_zero_tar"
    lz_app.mkdir()
    lz_tar = lz_app / "zeros.tar"
    lz_tar.write_bytes(
        b"\x00" * 1024 + _make_v7_tar_bytes("prog", b"\x7fELF" + b"\x00" * 64)
    )
    assert S.prepare_source(lz_app) is None
    assert not lz_tar.exists()

    concat_app = tmp_path / "concat_tar"
    concat_app.mkdir()
    (concat_app / "concat.tar").write_bytes(
        _make_tar_bytes([("ok.txt", b"hello\n")])
        + _make_tar_bytes([("copy.C", upstream_src.encode())])
    )
    rej = S.prepare_source(concat_app)
    assert rej is not None and "upstream" in rej

    trailing_app = tmp_path / "trailing_tar"
    trailing_app.mkdir()
    (trailing_app / "trail.tar.gz").write_bytes(
        gzip.compress(
            _make_tar_bytes([("ok.txt", b"hello\n")]) + b"\x7fELF" + b"\x00" * 64
        )
    )
    rej = S.prepare_source(trailing_app)
    assert rej is not None and "unsupported or unreadable archive" in rej


def test_prepare_source_strips_pycache_from_source_archive_and_scans_all_members(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mixed source archives strip stale bytecode while retaining clean source and still catch copies."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # Clean source + stale __pycache__ inside .tar.gz and prefixed .pyz -> source retained, .pyc removed.
    mixed_app = tmp_path / "mixed"
    mixed_app.mkdir()
    tgz_path = mixed_app / "pkg.tar.gz"
    tgz_path.write_bytes(
        gzip.compress(
            _make_tar_bytes(
                [
                    ("pkg/mod.py", b"x = 1\n"),
                    (
                        "pkg/__pycache__/mod.cpython-313.pyc",
                        importlib.util.MAGIC_NUMBER + b"\x00" * 16,
                    ),
                ]
            )
        )
    )
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("pkg/mod.py", b"x = 2\n")
        z.writestr("pkg/__pycache__/", b"")
        z.writestr(
            "pkg/__pycache__/mod.cpython-313.pyc",
            importlib.util.MAGIC_NUMBER + b"\x00" * 16,
        )
    pyz_path = mixed_app / "app.pyz"
    pyz_path.write_bytes(b"#!/usr/bin/env python3\n" + zbuf.getvalue())

    assert S.prepare_source(mixed_app) is None
    assert tgz_path.exists()
    with tarfile.open(tgz_path, "r:gz") as t:
        assert t.getnames() == ["pkg/mod.py"]
        assert t.extractfile("pkg/mod.py").read() == b"x = 1\n"
    assert pyz_path.exists()
    assert pyz_path.read_bytes().startswith(b"#!/usr/bin/env python3\n")
    with zipfile.ZipFile(pyz_path, "r") as z:
        assert z.namelist() == ["pkg/mod.py"]
        assert z.read("pkg/mod.py") == b"x = 2\n"

    # A compiled/.pyc member before an upstream copy must NEVER mask the upstream copy.
    masked_app = tmp_path / "masked"
    masked_app.mkdir()
    (masked_app / "bundle.tar.gz").write_bytes(
        gzip.compress(
            _make_tar_bytes(
                [
                    ("a.pyc", importlib.util.MAGIC_NUMBER + b"\x00" * 16),
                    ("copy.C", upstream_src.encode()),
                ]
            )
        )
    )
    rej = S.prepare_source(masked_app)
    assert rej is not None and "upstream" in rej


# ---- test_build bad compile.sh handling ----


def _make_build_ctx(tmp_path: Path, app: Path) -> VerificationContext:
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    return VerificationContext(
        app=app,
        dataset=tmp_path,
        tests=(),
        output=out,
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        build_timeout=10,
        work=work,
    )


def test_build_elf_compile_sh_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    app = tmp_path / "app"
    app.mkdir()
    (app / "compile.sh").write_bytes(b"\x7fELF" + bytes(64))
    res = B.test_build(_make_build_ctx(tmp_path, app))
    assert res.status == "failed"
    assert "compile.sh not found" in res.explanation


def test_build_out_of_tree_symlink_compile_sh_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    outside = tmp_path / "outside.sh"
    outside.write_text("#!/bin/bash\nexit 0\n")
    app = tmp_path / "app"
    app.mkdir()
    (app / "compile.sh").symlink_to(outside)
    res = B.test_build(_make_build_ctx(tmp_path, app))
    assert res.status == "failed"


def test_build_bad_shebang_compile_sh_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    app = tmp_path / "app"
    app.mkdir()
    (app / "compile.sh").write_text("#!/nonexistent/openfoam-interp\necho hi\n")
    res = B.test_build(_make_build_ctx(tmp_path, app))
    assert res.status == "failed"
    assert "could not be executed" in res.explanation


def test_build_valid_compile_sh_succeeds_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    app = tmp_path / "app"
    app.mkdir()
    (app / "compile.sh").write_text(
        "#!/bin/bash\nset -eu\nmkdir -p bin\nprintf '#!/bin/sh\\necho ok\\n' > bin/foamDictionary\nchmod 755 bin/foamDictionary\n"
    )
    ctx = _make_build_ctx(tmp_path, app)
    res = B.test_build(ctx)
    assert res.status == "passed"
    assert res.metrics["programs_built"] == 1.0
    assert list(ctx.work.iterdir()) == []


def test_build_distinguishes_build_timeout_from_verifier_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    app = tmp_path / "app"
    app.mkdir()
    (app / "compile.sh").write_text("#!/bin/bash\nsleep 5\n")

    # Verifier deadline tighter than build_timeout -> EvaluationError
    ctx_deadline = _make_build_ctx(tmp_path, app)
    ctx_deadline.build_timeout = 10.0
    ctx_deadline.deadline = time.time() + 0.15
    with pytest.raises(EvaluationError, match="verifier deadline reached"):
        B.test_build(ctx_deadline)

    # Genuine build_timeout expiry (ample verifier deadline) -> CheckResult("build", "failed", ...)
    ctx_build = _make_build_ctx(tmp_path, app)
    ctx_build.build_timeout = 0.15
    ctx_build.deadline = time.time() + 60.0
    res = B.test_build(ctx_build)
    assert res.status == "failed"
    assert "did not finish" in res.explanation


# ---- Dockerfile hardening, task.toml budget, solve.sh wrappers & prompt hygiene ----


def test_tests_dockerfile_hf_retry_apt_retry_and_worker_uids() -> None:
    text = (TASK_DIR / "tests" / "Dockerfile").read_text()
    fetch_text = (TASK_DIR / "tests" / "fetch_dataset.py").read_text()
    assert "--retries 5" in text and "--timeout 60" in text
    assert "GIT_LFS_SKIP_SMUDGE=1" in text
    assert "fetch_dataset.py" in text
    assert "hf_xet.download_files" in fetch_text
    assert "Acquire::Retries=5" in text
    assert "Acquire::http::Timeout=30" in text
    assert "--fix-missing" in text
    assert "10100" in text and "worker$i" in text


def test_environment_dockerfile_clean_provenance_and_retries() -> None:
    text = (TASK_DIR / "environment" / "Dockerfile").read_text()
    assert "provenance-okay" not in text
    assert "OPENFOAM_TAG=OpenFOAM-v2606" in text
    assert "OPENFOAM_COMMIT=481094fdf34f11ed6d0d603ee59a858a0124236d" in text
    assert "rev-parse HEAD" in text
    assert text.count("Acquire::Retries=5") >= 4
    assert "--fix-missing" in text
    assert "GIT_HTTP_LOW_SPEED_LIMIT" in text


def test_task_toml_timeouts_fit_within_23h_limit() -> None:
    cfg = tomllib.loads((TASK_DIR / "task.toml").read_text())
    total = (
        cfg["agent"]["timeout_sec"]
        + cfg["environment"]["build_timeout_sec"]
        + cfg["verifier"]["environment"]["build_timeout_sec"]
        + cfg["verifier"]["timeout_sec"]
    )
    assert total <= 23 * 3600


def test_solve_sh_wraps_install_bin_helpers_and_documents_oracle() -> None:
    text = (TASK_DIR / "solution" / "solve.sh").read_text()
    assert "install/platforms/current/bin/*" in text
    assert "install/bin/*" in text
    assert "oracle" in text.lower()
    assert "solve_partial.sh" in text


def test_instruction_md_has_no_forbidden_substrings() -> None:
    text = (TASK_DIR / "instruction.md").read_text().lower()
    forbidden = (
        "reference",
        "grader",
        "verifier",
        "reward",
        "oracle",
        "oddish",
        "harbor",
        "harness",
        "scoring",
        "private",
        "hidden",
    )
    found = [w for w in forbidden if w in text]
    assert found == [], f"forbidden substrings in instruction.md: {found}"
    # Also ensure no broken markdown or stray json/code fence issues
    assert not re.search(r"provenance-okay", text)
    # Confirm verify.py constants stay aligned with task.toml
    verify_py = (TASK_DIR / "tests" / "verify.py").read_text()
    assert "DEADLINE = 5.75 * 3600" in verify_py
    assert "WORKER_UID_BASE = 10100" in verify_py
    # Ensure JSON serialization sanity check doesn't fail on empty report
    assert json.loads('{"ok": true}')["ok"] is True
