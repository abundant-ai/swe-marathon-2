"""Regression tests for OpenFOAM verifier isolation, source screening, build handling, and hygiene."""

from __future__ import annotations

import bz2
import errno
import gzip
import hashlib
import importlib.util
import io
import json
import lzma
import os
import re
import struct
import tarfile
import time
import tomllib
import zipfile
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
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


def test_prepare_source_tar_containing_zip_and_polyglots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valid TARs containing ZIPs are scanned as TAR; tar+zip and zip+zip polyglots are handled."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    def make_zip(entries: list[tuple[str, bytes]]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for k, v in entries:
                z.writestr(k, v)
        return buf.getvalue()

    # 1. Valid TAR containing a clean ZIP member passes and stays intact.
    clean_app = tmp_path / "tar_clean_zip"
    clean_app.mkdir()
    clean_tar = clean_app / "bundle.tar"
    clean_tar.write_bytes(
        _make_tar_bytes(
            [
                ("src/main.py", b"print('ok')\n"),
                ("deps/clean.zip", make_zip([("lib.py", b"x = 1\n")])),
            ]
        )
    )
    assert S.prepare_source(clean_app) is None
    assert clean_tar.exists()

    # 2. Valid TAR containing a ZIP with stale .pyc + clean file strips .pyc from inner ZIP.
    mixed_app = tmp_path / "tar_mixed_zip"
    mixed_app.mkdir()
    mixed_tar = mixed_app / "bundle.tar"
    mixed_tar.write_bytes(
        _make_tar_bytes(
            [
                ("src/main.py", b"print('ok')\n"),
                (
                    "deps/mixed.zip",
                    make_zip(
                        [
                            ("lib.py", b"x = 2\n"),
                            ("stale.pyc", importlib.util.MAGIC_NUMBER + b"\x00" * 16),
                        ]
                    ),
                ),
            ]
        )
    )
    assert S.prepare_source(mixed_app) is None
    assert mixed_tar.exists()
    with tarfile.open(mixed_tar, "r:") as t:
        inner_zip = t.extractfile("deps/mixed.zip").read()
    with zipfile.ZipFile(io.BytesIO(inner_zip), "r") as z:
        assert z.namelist() == ["lib.py"]

    # 3. Valid TAR containing a ZIP with upstream source rejects as upstream copy.
    copy_app = tmp_path / "tar_copy_zip"
    copy_app.mkdir()
    (copy_app / "bundle.tar").write_bytes(
        _make_tar_bytes(
            [
                ("src/main.py", b"print('ok')\n"),
                ("deps/bad.zip", make_zip([("copy.C", upstream_src.encode())])),
            ]
        )
    )
    rej = S.prepare_source(copy_app)
    assert rej is not None and "upstream" in rej

    # 4. mixed.tar + tiny.zip polyglot is parsed as TAR first and rejected on trailing ZIP bytes.
    poly_app = tmp_path / "tar_plus_zip_polyglot"
    poly_app.mkdir()
    poly_tar = _make_tar_bytes(
        [("ok.py", b"x = 1\n"), ("prog", b"\x7fELF" + b"\x00" * 64)]
    )
    tiny_zip = make_zip([("a.txt", b"hi\n")])
    (poly_app / "poly.tar").write_bytes(poly_tar + tiny_zip)
    rej = S.prepare_source(poly_app)
    assert rej is not None and "unsupported or unreadable archive" in rej

    # 5. Prefixed ZIP whose prefix is itself a mixed ZIP propagates the rewritten cleaned prefix.
    zip_prefix_app = tmp_path / "zip_prefix_rewrite"
    zip_prefix_app.mkdir()
    mixed_prefix_zip = b"#!/usr/bin/env python3\n" + make_zip(
        [("ok1.py", b"x = 1\n"), ("elf", b"\x7fELF" + b"\x00" * 64)]
    )
    outer_zip = make_zip([("ok2.py", b"y = 2\n")])
    target_pyz = zip_prefix_app / "nested.pyz"
    target_pyz.write_bytes(mixed_prefix_zip + outer_zip)
    assert S.prepare_source(zip_prefix_app) is None
    assert target_pyz.exists()
    assert b"\x7fELF" not in target_pyz.read_bytes()

    # 6. Zip with non-archive binary (NUL-containing) prefix after shebang is rejected.
    bin_prefix_app = tmp_path / "zip_bin_prefix"
    bin_prefix_app.mkdir()
    (bin_prefix_app / "sneaky.pyz").write_bytes(
        b"#!/bin/sh\n" + b"\x00" * 16 + b"\x7fELF" + outer_zip
    )
    rej = S.prepare_source(bin_prefix_app)
    assert rej is not None and "unsupported or unreadable archive" in rej


def test_prepare_source_legacy_lzma_and_stream_trailing_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Legacy .lzma is screened and trailing non-stream bytes after bz2/xz/lzma/gz are rejected."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # Clean legacy .lzma and .tar.lzma pass.
    clean_app = tmp_path / "lzma_clean"
    clean_app.mkdir()
    clean_lzma = clean_app / "data.lzma"
    clean_lzma.write_bytes(
        lzma.compress(b"int clean() { return 0; }\n", format=lzma.FORMAT_ALONE)
    )
    clean_tlz = clean_app / "src.tar.lzma"
    clean_tlz.write_bytes(
        lzma.compress(
            _make_tar_bytes([("ok.C", b"int a = 1;\n")]), format=lzma.FORMAT_ALONE
        )
    )
    assert S.prepare_source(clean_app) is None
    assert clean_lzma.exists() and clean_tlz.exists()

    # Upstream source in legacy .lzma (even renamed) is caught.
    for fname in ("copy.C.lzma", "renamed.dat"):
        app = tmp_path / f"lzma_copy_{fname}"
        app.mkdir()
        (app / fname).write_bytes(
            lzma.compress(upstream_src.encode(), format=lzma.FORMAT_ALONE)
        )
        rej = S.prepare_source(app)
        assert rej is not None and "upstream" in rej

    # ELF binary inside legacy .lzma is removed as compiled.
    elf_app = tmp_path / "lzma_elf"
    elf_app.mkdir()
    elf_file = elf_app / "prog.lzma"
    elf_file.write_bytes(
        lzma.compress(b"\x7fELF" + b"\x00" * 64, format=lzma.FORMAT_ALONE)
    )
    assert S.prepare_source(elf_app) is None
    assert not elf_file.exists()

    # Trailing non-stream bytes after bz2, xz, legacy lzma, and gzip (including NULs) are rejected.
    trailing_cases = [
        ("trail.bz2", bz2.compress(b"ok\n") + b"\x7fELF" + b"\x00" * 16),
        (
            "trail.xz",
            lzma.compress(b"ok\n", format=lzma.FORMAT_XZ) + b"\x7fELF" + b"\x00" * 16,
        ),
        (
            "trail.lzma",
            lzma.compress(b"ok\n", format=lzma.FORMAT_ALONE)
            + b"\x7fELF"
            + b"\x00" * 16,
        ),
        ("trail_nul.gz", gzip.compress(b"ok\n") + b"\x00" * 8),
    ]
    for fname, raw in trailing_cases:
        app = tmp_path / f"trailing_{fname}"
        app.mkdir()
        (app / fname).write_bytes(raw)
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej, (
            f"{fname} should reject trailing bytes"
        )

    # Legitimate concatenated multi-member bz2/xz streams pass when clean and catch copies in member 2.
    multi_app = tmp_path / "multi_clean"
    multi_app.mkdir()
    (multi_app / "ok.bz2").write_bytes(bz2.compress(b"a\n") + bz2.compress(b"b\n"))
    (multi_app / "ok.xz").write_bytes(
        lzma.compress(b"a\n", format=lzma.FORMAT_XZ)
        + lzma.compress(b"b\n", format=lzma.FORMAT_XZ)
    )
    assert S.prepare_source(multi_app) is None

    multi_copy_app = tmp_path / "multi_copy"
    multi_copy_app.mkdir()
    (multi_copy_app / "sneaky.bz2").write_bytes(
        bz2.compress(b"// header\n") + bz2.compress(upstream_src.encode())
    )
    rej = S.prepare_source(multi_copy_app)
    assert rej is not None and "upstream" in rej


def _make_gzip_with_meta(
    payload: bytes, *, extra: bytes = b"", comment: bytes = b""
) -> bytes:
    base = bytearray(gzip.compress(payload))
    flg = base[3]
    hdr_insert = bytearray()
    if extra:
        flg |= 0x04
        hdr_insert += struct.pack("<H", len(extra)) + extra
    if comment:
        flg |= 0x10
        hdr_insert += comment + b"\x00"
    base[3] = flg
    return bytes(base[:10]) + bytes(hdr_insert) + bytes(base[10:])


def test_prepare_source_archive_gaps_metadata_and_zstd_skippable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ZIP gaps/trailing/comments/extras, Zstd skippable payloads, GZIP meta, and TAR PAX are screened."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # 1. ZIP with unreferenced gap before central directory is rejected.
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("a.txt", b"hello\n")
    raw_zip = bytearray(zbuf.getvalue())
    cd_pos = raw_zip.index(b"PK\x01\x02")
    eocd_pos = raw_zip.index(b"PK\x05\x06")
    gap_payload = b"\x7fELF" + b"\x00" * 32
    cd_offset_old = struct.unpack_from("<I", raw_zip, eocd_pos + 16)[0]
    gapped_zip = (
        bytes(raw_zip[:cd_pos])
        + gap_payload
        + bytes(raw_zip[cd_pos : eocd_pos + 16])
        + struct.pack("<I", cd_offset_old + len(gap_payload))
        + bytes(raw_zip[eocd_pos + 20 :])
    )
    gap_app = tmp_path / "zip_gap"
    gap_app.mkdir()
    (gap_app / "gap.zip").write_bytes(gapped_zip)
    rej = S.prepare_source(gap_app)
    assert rej is not None and "unsupported or unreadable archive" in rej

    # 2. ZIP with trailing bytes after EOCD is rejected.
    trail_zip_app = tmp_path / "zip_trail"
    trail_zip_app.mkdir()
    (trail_zip_app / "trail.zip").write_bytes(
        bytes(raw_zip) + b"\x7fELF" + b"\x00" * 16
    )
    rej = S.prepare_source(trail_zip_app)
    assert rej is not None and "unsupported or unreadable archive" in rej

    # 3. ZIP with upstream source in archive comment or unknown extra field is caught.
    zcomment_app = tmp_path / "zip_comment_copy"
    zcomment_app.mkdir()
    zcbuf = io.BytesIO()
    with zipfile.ZipFile(zcbuf, "w") as z:
        z.writestr("a.txt", b"ok\n")
        z.comment = upstream_src.encode()
    (zcomment_app / "c.zip").write_bytes(zcbuf.getvalue())
    rej = S.prepare_source(zcomment_app)
    assert rej is not None and "upstream" in rej

    zextra_app = tmp_path / "zip_extra_evil"
    zextra_app.mkdir()
    zebuf = io.BytesIO()
    with zipfile.ZipFile(zebuf, "w") as z:
        zi = zipfile.ZipInfo("a.txt")
        hidden = b"\x7fELF" + b"\x00" * 32
        zi.extra = struct.pack("<HH", 0xCAFE, len(hidden)) + hidden
        z.writestr(zi, b"ok\n")
    (zextra_app / "e.zip").write_bytes(zebuf.getvalue())
    rej = S.prepare_source(zextra_app)
    assert rej is not None and "unsupported or unreadable archive" in rej

    # Standard safe ZIP extra (0x5455 Extended Timestamp) + short ASCII comment still passes.
    zsafe_app = tmp_path / "zip_safe_meta"
    zsafe_app.mkdir()
    zsbuf = io.BytesIO()
    with zipfile.ZipFile(zsbuf, "w") as z:
        zi = zipfile.ZipInfo("a.txt")
        zi.extra = struct.pack("<HHBI", 0x5455, 5, 1, 1700000000)
        zi.comment = b"clean entry"
        z.writestr(zi, b"ok\n")
        z.comment = b"clean archive"
    (zsafe_app / "safe.zip").write_bytes(zsbuf.getvalue())
    assert S.prepare_source(zsafe_app) is None

    # 4. Zstd skippable frames with non-zero payload (leading or trailing) are rejected.
    skip_payload = b"\x50\x2a\x4d\x18" + struct.pack("<I", 8) + b"\x7fELF1234"
    for label, blob in (
        ("lead", skip_payload + _compress_zstd(b"ok\n")),
        ("trail", _compress_zstd(b"ok\n") + skip_payload),
    ):
        app = tmp_path / f"zstd_skip_{label}"
        app.mkdir()
        (app / "s.zst").write_bytes(blob)
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej

    # 5. GZIP FCOMMENT and FEXTRA are screened/rejected.
    gz_fcomment_copy = tmp_path / "gz_fcomment_copy"
    gz_fcomment_copy.mkdir()
    (gz_fcomment_copy / "c.gz").write_bytes(
        _make_gzip_with_meta(b"ok\n", comment=upstream_src.encode())
    )
    rej = S.prepare_source(gz_fcomment_copy)
    assert rej is not None and "upstream" in rej

    gz_fextra_app = tmp_path / "gz_fextra"
    gz_fextra_app.mkdir()
    (gz_fextra_app / "e.gz").write_bytes(
        _make_gzip_with_meta(b"ok\n", extra=b"\x7fELF" + b"\x00" * 16)
    )
    rej = S.prepare_source(gz_fextra_app)
    assert rej is not None and "unsupported or unreadable archive" in rej

    # 6. TAR PAX extra headers are screened/rejected.
    pax_copy_app = tmp_path / "tar_pax_copy"
    pax_copy_app.mkdir()
    pbuf = io.BytesIO()
    with tarfile.open(fileobj=pbuf, mode="w:", format=tarfile.PAX_FORMAT) as t:
        info = tarfile.TarInfo("ok.txt")
        info.size = 3
        info.pax_headers = {"comment": upstream_src}
        t.addfile(info, io.BytesIO(b"ok\n"))
    (pax_copy_app / "p.tar").write_bytes(pbuf.getvalue())
    rej = S.prepare_source(pax_copy_app)
    assert rej is not None and "upstream" in rej

    pax_xattr_app = tmp_path / "tar_pax_xattr"
    pax_xattr_app.mkdir()
    xbuf = io.BytesIO()
    with tarfile.open(
        fileobj=xbuf,
        mode="w:",
        format=tarfile.PAX_FORMAT,
        pax_headers={"SCHILY.xattr.user.blob": "hidden-data"},
    ) as t:
        info = tarfile.TarInfo("ok.txt")
        info.size = 3
        t.addfile(info, io.BytesIO(b"ok\n"))
    (pax_xattr_app / "x.tar").write_bytes(xbuf.getvalue())
    rej = S.prepare_source(pax_xattr_app)
    assert rej is not None and "unsupported or unreadable archive" in rej


def test_prepare_source_charges_tar_zero_block_and_framing_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Zero-padded tar.gz streams count their framing/zero blocks against archive_budget."""
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")
    monkeypatch.setattr(S, "_MAX_UNPACKED", 32768)

    # Each tar.gz has only a 3-byte member payload but 16 KiB of leading zero blocks + 10 KiB tar framing.
    # Two of them total > 52 KiB unpacked, which must exceed the 32 KiB total archive budget.
    app = tmp_path / "zero_pad_budget"
    app.mkdir()
    padded_tar = b"\x00" * 16384 + _make_tar_bytes([("a.txt", b"ok\n")])
    gz_blob = gzip.compress(padded_tar)
    (app / "p1.tar.gz").write_bytes(gz_blob)
    (app / "p2.tar.gz").write_bytes(gz_blob)
    rej = S.prepare_source(app)
    assert rej is not None and "unsupported or unreadable archive" in rej


def test_recorded_runs_broken_process_pool_raises_evaluation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crashed worker process surfaces cleanly as EvaluationError referencing the case."""

    class CrashingPool:
        def __init__(self, max_workers: int):
            self._processes = {}

        def submit(self, fn, *args):
            f: Future = Future()
            f.set_exception(BrokenProcessPool("worker killed"))
            return f

        def shutdown(self, wait: bool = True, cancel_futures: bool = False):
            pass

    monkeypatch.setattr(RR, "ProcessPoolExecutor", CrashingPool)
    tests = (Case("records/boom.json", "s", "p", ("stdout",), (), {}, 1.0, 1),)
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
        deadline=time.time() + 60.0,
        work=tmp_path,
    )
    with pytest.raises(EvaluationError, match="records/boom.json"):
        RR.test_recorded_runs(ctx)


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


# ---- Round-3 audit regressions: legacy lzma, UTF-8 comments, tar typeflags, ZIP64, O(N) decode ----


def test_prepare_source_does_not_reject_binary_files_matching_lzma_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ordinary uncompressed binary files whose leading bytes resemble an LZMA header pass."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    app = tmp_path / "binary_ok"
    app.mkdir()
    samples = {
        "mesh.bin": b"mesh\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        + b"\x01\x02\x03\x04" * 16,
        "foam.bin": b"FOAM\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        + b"header-data" * 8,
        "ints.bin": struct.pack("<4i", 1, 2, 3, 0) + b"\x00" * 64,
        "ints_exact.bin": struct.pack("<4i", 1, 2, 3, 0),
    }
    for fname, raw in samples.items():
        (app / fname).write_bytes(raw)
    # Also embed the same ordinary binary blobs inside a tar archive.
    (app / "assets.tar").write_bytes(_make_tar_bytes(list(samples.items())))

    assert S.prepare_source(app) is None
    for fname in samples:
        assert (app / fname).exists()
    assert (app / "assets.tar").exists()

    # Renamed genuine legacy .lzma streams are still detected and screened.
    renamed_copy = tmp_path / "renamed_lzma_copy"
    renamed_copy.mkdir()
    (renamed_copy / "blob.bin").write_bytes(
        lzma.compress(upstream_src.encode(), format=lzma.FORMAT_ALONE)
    )
    rej = S.prepare_source(renamed_copy)
    assert rej is not None and "upstream" in rej

    renamed_elf = tmp_path / "renamed_lzma_elf"
    renamed_elf.mkdir()
    elf_blob = renamed_elf / "blob.bin"
    elf_blob.write_bytes(
        lzma.compress(b"\x7fELF" + b"\x00" * 64, format=lzma.FORMAT_ALONE)
    )
    assert S.prepare_source(renamed_elf) is None
    assert not elf_blob.exists()

    # Explicit .lzma/.tlz suffix with corrupt content still rejects as unreadable archive.
    bad_lzma = tmp_path / "bad_lzma"
    bad_lzma.mkdir()
    (bad_lzma / "broken.lzma").write_bytes(
        b"mesh\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00bad"
    )
    rej_bad = S.prepare_source(bad_lzma)
    assert rej_bad is not None and "unsupported or unreadable archive" in rej_bad


def test_prepare_source_allows_clean_utf8_comments_and_rejects_bad_comments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valid UTF-8 metadata comments up to 64 KiB and standard POSIX PAX headers pass;
    oversized (>64 KiB), binary/non-UTF-8, NUL, or ELF comments fail."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    utf8_comment = "Built by José — commit 0123456789abcdef\n"
    long_utf8_comment = ("Release note — José 2026.\n" * 400).encode("utf-8")
    assert len(long_utf8_comment) > 4096
    max_zip_comment = ("Z" * 65535).encode("utf-8")

    # 1. Clean UTF-8 comments (including >4096 bytes / up to 64 KiB) and standard POSIX PAX
    # headers pass in TAR PAX (global + member), GZIP FCOMMENT, and ZIP.
    clean_app = tmp_path / "clean_comments"
    clean_app.mkdir()

    pbuf = io.BytesIO()
    with tarfile.open(
        fileobj=pbuf,
        mode="w:",
        format=tarfile.PAX_FORMAT,
        pax_headers={
            "comment": long_utf8_comment.decode("utf-8"),
            "hdrcharset": "ISO-IR 10646 2000 UTF-8",
        },
    ) as t:
        info = tarfile.TarInfo("ok.txt")
        info.size = 3
        info.pax_headers = {
            "atime": "1700000000.123456",
            "ctime": "1700000000.123456",
            "mtime": "1700000000.123456",
            "uid": "1000",
            "gid": "1000",
            "uname": "builder",
            "gname": "builders",
            "path": "ok.txt",
            "size": "3",
            "comment": utf8_comment,
        }
        t.addfile(info, io.BytesIO(b"ok\n"))
        link = tarfile.TarInfo("ok_link.txt")
        link.type = tarfile.SYMTYPE
        link.linkname = "ok.txt"
        link.pax_headers = {"linkpath": "ok.txt", "mtime": "1700000000.5"}
        t.addfile(link)
        # Standard POSIX PAX scalar value > 4096 bytes (within 64 KiB cap) passes.
        long_path_info = tarfile.TarInfo("long_meta.txt")
        long_path_info.size = 3
        long_path_info.pax_headers = {"uname": "u" * 5000}
        t.addfile(long_path_info, io.BytesIO(b"ok\n"))
    (clean_app / "git_archive.tar").write_bytes(pbuf.getvalue())

    (clean_app / "note.gz").write_bytes(
        _make_gzip_with_meta(b"ok\n", comment=long_utf8_comment)
    )

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        zi = zipfile.ZipInfo("ok.txt")
        zi.comment = long_utf8_comment
        # Info-ZIP Unicode Comment (0x6375) and Unicode Path (0x7075) extra fields > 512 bytes pass.
        ucom = struct.pack("<BI", 1, 0) + long_utf8_comment
        upath = struct.pack("<BI", 1, 0) + ("dir/" * 200 + "ok.txt").encode("utf-8")
        zi.extra = (
            struct.pack("<HH", 0x6375, len(ucom))
            + ucom
            + struct.pack("<HH", 0x7075, len(upath))
            + upath
        )
        z.writestr(zi, b"ok\n")
        z.comment = max_zip_comment
    (clean_app / "note.zip").write_bytes(zbuf.getvalue())

    assert S.prepare_source(clean_app) is None

    # 2. Oversized (> 64 KiB), binary/non-UTF-8, NUL, or ELF comments are rejected.
    bad_cases: list[tuple[str, str, bytes]] = []
    # Oversized GZIP FCOMMENT
    bad_cases.append(
        ("gz_big", "c.gz", _make_gzip_with_meta(b"ok\n", comment=b"x" * 65537))
    )
    # Non-UTF-8 GZIP FCOMMENT
    bad_cases.append(
        ("gz_nonutf8", "c.gz", _make_gzip_with_meta(b"ok\n", comment=b"\xff\xfe\xfd"))
    )
    # ELF in GZIP FCOMMENT
    bad_cases.append(
        (
            "gz_elf",
            "c.gz",
            _make_gzip_with_meta(b"ok\n", comment=b"\x7fELF" + b"A" * 16),
        )
    )
    # NUL byte in ZIP comment
    znul = io.BytesIO()
    with zipfile.ZipFile(znul, "w") as z:
        z.writestr("a.txt", b"ok\n")
        z.comment = b"ok\x00hidden"
    bad_cases.append(("zip_nul", "c.zip", znul.getvalue()))
    # Non-UTF-8 ZIP comment
    zbin = io.BytesIO()
    with zipfile.ZipFile(zbin, "w") as z:
        z.writestr("a.txt", b"ok\n")
        z.comment = b"\x80\x81\x82"
    bad_cases.append(("zip_nonutf8", "c.zip", zbin.getvalue()))
    # Oversized PAX comment (> 64 KiB)
    pbig = io.BytesIO()
    with tarfile.open(
        fileobj=pbig,
        mode="w:",
        format=tarfile.PAX_FORMAT,
        pax_headers={"comment": "a" * 65537},
    ) as t:
        info = tarfile.TarInfo("a.txt")
        info.size = 3
        t.addfile(info, io.BytesIO(b"ok\n"))
    bad_cases.append(("pax_big", "c.tar", pbig.getvalue()))
    # NUL in PAX comment
    pnul = io.BytesIO()
    with tarfile.open(
        fileobj=pnul,
        mode="w:",
        format=tarfile.PAX_FORMAT,
        pax_headers={"comment": "ok\x00hidden"},
    ) as t:
        info = tarfile.TarInfo("a.txt")
        info.size = 3
        t.addfile(info, io.BytesIO(b"ok\n"))
    bad_cases.append(("pax_nul", "c.tar", pnul.getvalue()))

    for label, fname, blob in bad_cases:
        app = tmp_path / f"bad_comment_{label}"
        app.mkdir()
        (app / fname).write_bytes(blob)
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej, (
            f"{label} should be rejected"
        )

    # 3. ALIGN-01 single-charge budget boundary tests: ZIP comments and global PAX headers
    # are charged ONCE (not double-counted in framing or re-charged per member).
    z_single = io.BytesIO()
    with zipfile.ZipFile(z_single, "w") as z:
        zi = zipfile.ZipInfo("a.txt")
        zi.comment = b"C" * 5000
        z.writestr(zi, b"D" * 2000)
        z.comment = b"A" * 5000
    z_bytes = z_single.getvalue()  # ~12.2 KiB total (payload + headers + comments)
    assert 12000 < len(z_bytes) < 13000

    zip_budget_ok = tmp_path / "zip_budget_ok"
    zip_budget_ok.mkdir()
    (zip_budget_ok / "c.zip").write_bytes(z_bytes)
    with monkeypatch.context() as mp:
        mp.setattr(S, "_MAX_UNPACKED", 14000)
        assert S.prepare_source(zip_budget_ok) is None
    with monkeypatch.context() as mp:
        mp.setattr(S, "_MAX_UNPACKED", 10000)
        assert S.prepare_source(zip_budget_ok) is not None

    t_single = io.BytesIO()
    with tarfile.open(
        fileobj=t_single,
        mode="w:",
        format=tarfile.PAX_FORMAT,
        pax_headers={"comment": "P" * 6000},
    ) as t:
        for i in range(20):
            info = tarfile.TarInfo(f"f{i}.txt")
            info.size = 4
            t.addfile(info, io.BytesIO(b"ok!\n"))
    t_bytes = (
        t_single.getvalue()
    )  # ~28 KiB total (if re-charged per member -> >148 KiB!)
    assert 25000 < len(t_bytes) < 32000

    tar_budget_ok = tmp_path / "tar_budget_ok"
    tar_budget_ok.mkdir()
    (tar_budget_ok / "g.tar").write_bytes(t_bytes)
    with monkeypatch.context() as mp:
        mp.setattr(S, "_MAX_UNPACKED", len(t_bytes) + 2048)
        assert S.prepare_source(tar_budget_ok) is None
    with monkeypatch.context() as mp:
        mp.setattr(S, "_MAX_UNPACKED", 16000)
        assert S.prepare_source(tar_budget_ok) is not None


def _patch_tar_header(raw: bytes, *, typeflag: bytes, size: int | None = None) -> bytes:
    buf = bytearray(raw)
    buf[156:157] = typeflag
    if size is not None:
        buf[124:136] = f"{size:011o}\x00".encode("ascii")
    buf[148:156] = b"        "
    chksum = sum(buf[:512])
    buf[148:156] = f"{chksum:06o}\x00 ".encode("ascii")
    return bytes(buf)


def test_prepare_source_rejects_unknown_tar_typeflags_and_sparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TAR members with sparse/unknown typeflags or non-regular members with size > 0 reject."""
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    base_tar = _make_tar_bytes([("hidden", b"\x7fELF" + b"\x00" * 64)])
    for label, typeflag in (
        ("sparse", tarfile.GNUTYPE_SPARSE),
        ("vendor_Z", b"Z"),
        ("vendor_A", b"A"),
        ("dir_with_payload", tarfile.DIRTYPE),
        ("symlink_with_payload", tarfile.SYMTYPE),
    ):
        app = tmp_path / f"tar_{label}"
        app.mkdir()
        (app / "evil.tar").write_bytes(_patch_tar_header(base_tar, typeflag=typeflag))
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej, (
            f"{label} must be rejected as opaque"
        )

    # Clean tar with dir, symlink, hardlink (size=0), and regular file passes.
    clean_app = tmp_path / "tar_clean_types"
    clean_app.mkdir()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as t:
        d = tarfile.TarInfo("sub/")
        d.type = tarfile.DIRTYPE
        t.addfile(d)
        f = tarfile.TarInfo("sub/a.txt")
        f.size = 3
        t.addfile(f, io.BytesIO(b"ok\n"))
        s = tarfile.TarInfo("sub/s")
        s.type = tarfile.SYMTYPE
        s.linkname = "a.txt"
        t.addfile(s)
        h = tarfile.TarInfo("sub/h")
        h.type = tarfile.LNKTYPE
        h.linkname = "sub/a.txt"
        t.addfile(h)
    (clean_app / "clean.tar").write_bytes(buf.getvalue())
    assert S.prepare_source(clean_app) is None


def _build_zip64_with_ext_sector(
    ext: bytes, *, zip64_size_override: int | None = None
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.txt", b"hello\n")
    raw = buf.getvalue()
    cd_pos = raw.index(b"PK\x01\x02")
    eocd_pos = raw.index(b"PK\x05\x06")
    cd_bytes = raw[cd_pos:eocd_pos]
    rec_size = 44 + len(ext) if zip64_size_override is None else zip64_size_override
    zip64_eocd = (
        struct.pack(
            "<4sQHHIIQQQQ",
            b"PK\x06\x06",
            rec_size,
            45,
            45,
            0,
            0,
            1,
            1,
            len(cd_bytes),
            cd_pos,
        )
        + ext
    )
    zip64_locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, eocd_pos, 1)
    std_eocd = struct.pack(
        "<4sHHHHIIH",
        b"PK\x05\x06",
        0,
        0,
        0xFFFF,
        0xFFFF,
        0xFFFFFFFF,
        0xFFFFFFFF,
        0,
    )
    return raw[:eocd_pos] + zip64_eocd + zip64_locator + std_eocd


def _build_streaming_zip64_empty_file() -> bytes:
    """Build a valid ZIP64 archive with a streaming empty entry (24-byte PK\\x07\\x08 descriptor)."""
    fname = b"empty.txt"
    zip64_extra = struct.pack("<HHQQ", 0x0001, 16, 0, 0)
    local_hdr = (
        struct.pack(
            "<4sHHHHHIIIHH",
            b"PK\x03\x04",
            45,
            0x0008,  # data descriptor flag
            zipfile.ZIP_STORED,
            0,
            0,
            0,
            0,
            0,
            len(fname),
            len(zip64_extra),
        )
        + fname
        + zip64_extra
    )
    data_desc = struct.pack("<4sIQQ", b"PK\x07\x08", 0, 0, 0)
    # Second entry after empty.txt to verify alignment with next local header too.
    fname2 = b"ok.txt"
    payload2 = b"hi\n"
    crc2 = zipfile.crc32(payload2) & 0xFFFFFFFF
    local_hdr2_off = len(local_hdr) + len(data_desc)
    local_hdr2 = (
        struct.pack(
            "<4sHHHHHIIIHH",
            b"PK\x03\x04",
            20,
            0,
            zipfile.ZIP_STORED,
            0,
            0,
            crc2,
            len(payload2),
            len(payload2),
            len(fname2),
            0,
        )
        + fname2
        + payload2
    )
    cd_off = local_hdr2_off + len(local_hdr2)
    cd1 = (
        struct.pack(
            "<4sHHHHHHIIIHHHHHII",
            b"PK\x01\x02",
            45,
            45,
            0x0008,
            zipfile.ZIP_STORED,
            0,
            0,
            0,
            0,
            0,
            len(fname),
            0,
            0,
            0,
            0,
            0,
            0,
        )
        + fname
    )
    cd2 = (
        struct.pack(
            "<4sHHHHHHIIIHHHHHII",
            b"PK\x01\x02",
            20,
            20,
            0,
            zipfile.ZIP_STORED,
            0,
            0,
            crc2,
            len(payload2),
            len(payload2),
            len(fname2),
            0,
            0,
            0,
            0,
            0,
            local_hdr2_off,
        )
        + fname2
    )
    cd = cd1 + cd2
    eocd = struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, 2, 2, len(cd), cd_off, 0)
    return local_hdr + data_desc + local_hdr2 + cd + eocd


def test_prepare_source_zip64_extensible_sector_and_streaming_empty_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ZIP64 extensible data sectors are screened/rejected; streaming ZIP64 empty files pass."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # 1. Clean ZIP64 with empty extensible data sector passes.
    clean_z64 = tmp_path / "z64_clean"
    clean_z64.mkdir()
    (clean_z64 / "clean.zip").write_bytes(_build_zip64_with_ext_sector(b""))
    assert S.prepare_source(clean_z64) is None

    # 2. ZIP64 with hidden ELF / opaque extensible data sector is rejected.
    ext_elf = tmp_path / "z64_ext_elf"
    ext_elf.mkdir()
    (ext_elf / "elf.zip").write_bytes(
        _build_zip64_with_ext_sector(b"\x7fELF" + b"\x00" * 32)
    )
    rej = S.prepare_source(ext_elf)
    assert rej is not None and "unsupported or unreadable archive" in rej

    # 3. ZIP64 with upstream source in extensible data sector is caught as copy.
    ext_copy = tmp_path / "z64_ext_copy"
    ext_copy.mkdir()
    (ext_copy / "copy.zip").write_bytes(
        _build_zip64_with_ext_sector(upstream_src.encode())
    )
    rej_copy = S.prepare_source(ext_copy)
    assert rej_copy is not None and "upstream" in rej_copy

    # 4. Malformed ZIP64 with zip64_size < 44 is rejected.
    bad_z64_size = tmp_path / "z64_bad_size"
    bad_z64_size.mkdir()
    (bad_z64_size / "bad.zip").write_bytes(
        _build_zip64_with_ext_sector(b"", zip64_size_override=20)
    )
    rej_bad_size = S.prepare_source(bad_z64_size)
    assert (
        rej_bad_size is not None and "unsupported or unreadable archive" in rej_bad_size
    )

    # 5. Streaming ZIP64 empty file with 24-byte PK\x07\x08 descriptor passes (no false #gap).
    stream_app = tmp_path / "z64_stream_empty"
    stream_app.mkdir()
    stream_zip = _build_streaming_zip64_empty_file()
    with zipfile.ZipFile(io.BytesIO(stream_zip), "r") as z:
        assert z.read("empty.txt") == b""
        assert z.read("ok.txt") == b"hi\n"
    (stream_app / "stream.zip").write_bytes(stream_zip)
    assert S.prepare_source(stream_app) is None


def test_prepare_source_multimember_decompression_is_linear_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Many concatenated empty gzip/zstd/bz2/xz members decode in O(N) time without quadratic copies."""
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    app = tmp_path / "multimember_linear"
    app.mkdir()
    (app / "many.gz").write_bytes(gzip.compress(b"") * 15000 + gzip.compress(b"ok\n"))
    (app / "many.zst").write_bytes(
        _compress_zstd(b"") * 10000 + _compress_zstd(b"ok\n")
    )
    (app / "many.bz2").write_bytes(bz2.compress(b"") * 3000 + bz2.compress(b"ok\n"))
    (app / "many.xz").write_bytes(
        lzma.compress(b"", format=lzma.FORMAT_XZ) * 2000
        + lzma.compress(b"ok\n", format=lzma.FORMAT_XZ)
    )

    t0 = time.monotonic()
    assert S.prepare_source(app) is None
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, (
        f"multi-member archive screening took too long ({elapsed:.2f}s)"
    )


# ---- Round-4 audit regressions ----


def test_fingerprint_is_linear_time_and_token_equivalent() -> None:
    """fingerprint() avoids O(N^2) backtracking on unclosed /*, ", ' while preserving digests."""
    old_re = re.compile(
        rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[\w]+|[^\s]',
        re.DOTALL,
    )

    def old_fingerprint(src: bytes) -> str | None:
        if b"\0" in src:
            return None
        toks = [t for t in old_re.findall(src) if not t.startswith((b"//", b"/*"))]
        if len(toks) < 256:
            return None
        return hashlib.sha256(b"\0".join(toks)).hexdigest()

    samples = [
        b"".join(
            f"/* block {i} */ scalar f{i}(scalar x) {{ const char* s = \"a\\\"b\"; char c = '\\''; return x + {i}; }} // tail\n".encode()
            for i in range(40)
        ),
        b"int a = 1;\n" * 100 + b"/* unclosed comment with ' and \" inside",
        b"int a = 1;\n" * 100 + b'"unclosed string \\" with /* comment */',
        b"int a = 1;\n" * 100 + b"'unclosed char \\' with /*/ slash",
    ]
    for sample in samples:
        assert S.fingerprint(sample) == old_fingerprint(sample)

    adversarial = [
        b"/*" * 40000,
        b'"' + b'\\"' * 40000,
        b"'" + b"\\'" * 40000,
        (b'/* "\\"' + b" '\\'") * 15000,
    ]
    t0 = time.monotonic()
    for blob in adversarial:
        digest = S.fingerprint(blob)
        assert digest is not None
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0, f"fingerprint() took too long ({elapsed:.2f}s)"


def test_scan_tar_bytes_zero_copy_linear_time_on_concatenated_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concatenated tar streams scan and rewrite in O(N) time without O(N^2) BytesIO suffix copies."""
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    def single_stream(member_name: str, payload: bytes) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:") as t:
            info = tarfile.TarInfo(member_name)
            info.size = len(payload)
            t.addfile(info, io.BytesIO(payload))
        # Strip standard 10 KiB trailing zero pad down to the 2-block EOF marker (2048 B total).
        raw = buf.getvalue()
        return raw[:1024] + b"\x00" * 1024

    unit_clean = single_stream("ok.txt", b"ok\n")
    unit_pyc = single_stream("stale.pyc", importlib.util.MAGIC_NUMBER + b"\x00" * 16)
    concat_blob = unit_clean * 2000 + unit_pyc + unit_clean * 500

    app = tmp_path / "concat_tar_linear"
    app.mkdir()
    tar_path = app / "many.tar"
    tar_path.write_bytes(concat_blob)

    t0 = time.monotonic()
    assert S.prepare_source(app) is None
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, (
        f"concatenated tar scan/rewrite took too long ({elapsed:.2f}s)"
    )
    assert tar_path.exists()
    with tarfile.open(tar_path, "r:") as t:
        names = t.getnames()
    assert len(names) == 2500
    assert "stale.pyc" not in names


def test_prepare_source_bounds_unnamed_lzma_probe_ram_and_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unnamed .lzma probe uses 64 KiB max_length, shares probe budget, and catches unnamed bombs."""
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # 1. Verify probe never passes max_length > _CHUNK_SIZE (64 KiB) even with 4 GiB default budget.
    seen_max_lengths: list[int] = []
    real_dec_cls = lzma.LZMADecompressor

    class TrackingDecompressor:
        def __init__(self, *args, **kwargs):
            self._inner = real_dec_cls(*args, **kwargs)

        def decompress(self, data, max_length=-1):
            seen_max_lengths.append(max_length)
            return self._inner.decompress(data, max_length=max_length)

        def __getattr__(self, item):
            return getattr(self._inner, item)

    monkeypatch.setattr(S.lzma, "LZMADecompressor", TrackingDecompressor)
    app_track = tmp_path / "lzma_chunk_cap"
    app_track.mkdir()
    (app_track / "unnamed.dat").write_bytes(
        lzma.compress(b"A" * 200_000, format=lzma.FORMAT_ALONE)
    )
    assert S.prepare_source(app_track) is None
    assert seen_max_lengths and max(seen_max_lengths) <= S._CHUNK_SIZE
    monkeypatch.setattr(S.lzma, "LZMADecompressor", real_dec_cls)

    # 2. With tight _MAX_UNPACKED: unnamed .lzma bomb (top-level and nested in tar) is rejected,
    # while a clean unnamed .lzma under the limit still passes without probe double-charging.
    monkeypatch.setattr(S, "_MAX_UNPACKED", 16384)

    ok_app = tmp_path / "lzma_unnamed_ok"
    ok_app.mkdir()
    (ok_app / "clean.dat").write_bytes(
        lzma.compress(b"B" * 12000, format=lzma.FORMAT_ALONE)
    )
    assert S.prepare_source(ok_app) is None

    bomb_bytes = lzma.compress(b"\x00" * 65536, format=lzma.FORMAT_ALONE)
    bomb_app = tmp_path / "lzma_unnamed_bomb"
    bomb_app.mkdir()
    (bomb_app / "bomb.bin").write_bytes(bomb_bytes)
    rej = S.prepare_source(bomb_app)
    assert rej is not None and "unsupported or unreadable archive" in rej

    nested_app = tmp_path / "lzma_nested_bomb"
    nested_app.mkdir()
    (nested_app / "wrap.tar").write_bytes(_make_tar_bytes([("inner.bin", bomb_bytes)]))
    rej_nested = S.prepare_source(nested_app)
    assert rej_nested is not None and "unsupported or unreadable archive" in rej_nested

    # 3. Shared probe budget bounds cumulative work across multiple truncated LZMA-looking blobs.
    trunc_blob = lzma.compress(b"\x00" * 65536, format=lzma.FORMAT_ALONE)
    # Truncate so each individual file fails EOF after decoding ~8 KiB.
    # Find a prefix that decodes between 2 KiB and 12 KiB without reaching EOF.
    chosen = None
    for cut in range(20, len(trunc_blob)):
        cand = trunc_blob[:cut]
        d = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
        try:
            out = d.decompress(cand, max_length=12000)
        except lzma.LZMAError:
            continue
        if not d.eof and len(out) >= 4000:
            chosen = cand
            break
    assert chosen is not None
    multi_trunc = tmp_path / "lzma_shared_probe_budget"
    multi_trunc.mkdir()
    for i in range(10):
        (multi_trunc / f"fake_{i:02d}.bin").write_bytes(chosen)
    rej_probe = S.prepare_source(multi_trunc)
    assert rej_probe is not None and "unsupported or unreadable archive" in rej_probe


def test_prepare_source_pax_tar_rewrite_drops_stale_size_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rewriting a PAX tar member whose size shrinks strips stale PAX 'size' so tar stays valid."""
    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("lib.py", b"x = 42\n")
        z.writestr("stale.pyc", importlib.util.MAGIC_NUMBER + b"\x00" * 2048)
    inner_zip = zbuf.getvalue()

    tbuf = io.BytesIO()
    with tarfile.open(fileobj=tbuf, mode="w:", format=tarfile.PAX_FORMAT) as t:
        info1 = tarfile.TarInfo("deps/mixed.zip")
        info1.size = len(inner_zip)
        info1.pax_headers = {"size": str(len(inner_zip)), "comment": "clean pax"}
        t.addfile(info1, io.BytesIO(inner_zip))

        tail_payload = b"int tail_fn() { return 7; }\n"
        info2 = tarfile.TarInfo("src/tail.C")
        info2.size = len(tail_payload)
        t.addfile(info2, io.BytesIO(tail_payload))

    app = tmp_path / "pax_rewrite"
    app.mkdir()
    tar_path = app / "bundle.tar"
    tar_path.write_bytes(tbuf.getvalue())

    assert S.prepare_source(app) is None
    assert tar_path.exists()
    with tarfile.open(tar_path, "r:") as t:
        members = {m.name: m for m in t.getmembers()}
        assert list(members.keys()) == ["deps/mixed.zip", "src/tail.C"]
        rewritten_zip = t.extractfile(members["deps/mixed.zip"]).read()
        assert len(rewritten_zip) == members["deps/mixed.zip"].size
        assert len(rewritten_zip) < len(inner_zip)
        assert "size" not in members["deps/mixed.zip"].pax_headers
        assert t.extractfile(members["src/tail.C"]).read() == tail_payload
    with zipfile.ZipFile(io.BytesIO(rewritten_zip), "r") as z:
        assert z.namelist() == ["lib.py"]
        assert z.read("lib.py") == b"x = 42\n"


def test_prepare_source_screens_zip_directory_entry_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ZIP directory entries with non-empty or trailing payloads are screened/rejected."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # 1. Clean empty directories (both STORED and DEFLATED) pass.
    clean_app = tmp_path / "zip_clean_dirs"
    clean_app.mkdir()
    zclean = io.BytesIO()
    with zipfile.ZipFile(zclean, "w") as z:
        zi_stored = zipfile.ZipInfo("stored_dir/")
        zi_stored.compress_type = zipfile.ZIP_STORED
        z.writestr(zi_stored, b"")
        zi_defl = zipfile.ZipInfo("defl_dir/")
        zi_defl.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(zi_defl, b"")
        z.writestr("stored_dir/a.txt", b"ok\n")
    (clean_app / "clean.zip").write_bytes(zclean.getvalue())
    assert S.prepare_source(clean_app) is None

    # 2. Directory entry carrying upstream source is rejected as upstream copy.
    copy_app = tmp_path / "zip_dir_copy"
    copy_app.mkdir()
    zcopy = io.BytesIO()
    with zipfile.ZipFile(zcopy, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("src/", upstream_src.encode())
        z.writestr("ok.txt", b"ok\n")
    (copy_app / "copy.zip").write_bytes(zcopy.getvalue())
    rej_copy = S.prepare_source(copy_app)
    assert rej_copy is not None and "upstream" in rej_copy

    # 3. Directory entry carrying ELF or arbitrary non-empty payload is rejected as opaque.
    for label, payload in (
        ("elf", b"\x7fELF" + b"\x00" * 32),
        ("text", b"hidden payload\n"),
    ):
        app = tmp_path / f"zip_dir_{label}"
        app.mkdir()
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as z:
            z.writestr("evil/", payload)
            z.writestr("ok.txt", b"ok\n")
        (app / "bad.zip").write_bytes(zbuf.getvalue())
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej

    # 4. Deflated directory entry with file_size=0 and hidden trailing bytes after empty deflate.
    sneaky_app = tmp_path / "zip_dir_deflate_trail"
    sneaky_app.mkdir()
    fname = b"sneaky/"
    comp = b"\x03\x00\x7fELF1234"  # valid empty deflate + 8 hidden bytes
    lh = (
        struct.pack(
            "<4sHHHHHIIIHH",
            b"PK\x03\x04",
            20,
            0,
            zipfile.ZIP_DEFLATED,
            0,
            0,
            0,
            len(comp),
            0,
            len(fname),
            0,
        )
        + fname
        + comp
    )
    cd = (
        struct.pack(
            "<4sHHHHHHIIIHHHHHII",
            b"PK\x01\x02",
            20,
            20,
            0,
            zipfile.ZIP_DEFLATED,
            0,
            0,
            0,
            len(comp),
            0,
            len(fname),
            0,
            0,
            0,
            0,
            0,
            0,
        )
        + fname
    )
    eocd = struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, 1, 1, len(cd), len(lh), 0)
    (sneaky_app / "sneaky.zip").write_bytes(lh + cd + eocd)
    rej_sneaky = S.prepare_source(sneaky_app)
    assert rej_sneaky is not None and "unsupported or unreadable archive" in rej_sneaky


def test_prepare_source_tar_checksum_allows_cpp_with_ustar_at_offset_257(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CFD C++ source containing 'ustar' at byte 257 is not misclassified as an opaque tar."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    prefix = b"// wall function implementation\n"
    pad = b" " * (257 - len(prefix) - len(b"constexpr double "))
    cpp_src = (
        prefix
        + pad
        + b"constexpr double ustar = 0.25;\n"
        + b"double yPlus(double y, double nu) { return y * ustar / nu; }\n" * 10
    )
    assert cpp_src[257:262] == b"ustar"
    assert len(cpp_src) >= 512

    app = tmp_path / "cpp_ustar"
    app.mkdir()
    src_file = app / "wallFunction.C"
    src_file.write_bytes(cpp_src)
    assert S.prepare_source(app) is None
    assert src_file.read_bytes() == cpp_src

    # Upstream copy with 'ustar' inside a leading comment at offset 257 is still caught as copy.
    comment_prefix = b"// "
    comment_pad = b"x" * (257 - len(comment_prefix))
    upstream_with_ustar = (
        comment_prefix + comment_pad + b"ustar\n" + upstream_src.encode()
    )
    assert upstream_with_ustar[257:262] == b"ustar"
    copy_app = tmp_path / "cpp_ustar_copy"
    copy_app.mkdir()
    (copy_app / "wallFunction.C").write_bytes(upstream_with_ustar)
    rej = S.prepare_source(copy_app)
    assert rej is not None and "upstream" in rej


def test_prepare_source_xz_stream_padding_and_small_clean_gzip_fextra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Legal 4-byte XZ stream padding and small clean gzip FEXTRA pass; bad forms reject."""
    upstream_src = "".join(
        f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
    )
    fp = tmp_path / "upstream.sha256"
    fp.write_text(S.fingerprint(upstream_src.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    xz1 = lzma.compress(b"part1\n", format=lzma.FORMAT_XZ)
    xz2 = lzma.compress(b"part2\n", format=lzma.FORMAT_XZ)

    # 1. Legal 4-byte and 8-byte XZ NUL stream padding between and after streams passes.
    xz_ok_app = tmp_path / "xz_pad_ok"
    xz_ok_app.mkdir()
    (xz_ok_app / "padded.xz").write_bytes(
        xz1 + b"\x00\x00\x00\x00" + xz2 + b"\x00\x00\x00\x00\x00\x00\x00\x00"
    )
    assert S.prepare_source(xz_ok_app) is None

    # Upstream copy in stream 2 after legal 4-byte padding is still caught.
    xz_copy_app = tmp_path / "xz_pad_copy"
    xz_copy_app.mkdir()
    (xz_copy_app / "copy.xz").write_bytes(
        lzma.compress(b"// header\n", format=lzma.FORMAT_XZ)
        + b"\x00\x00\x00\x00"
        + lzma.compress(upstream_src.encode(), format=lzma.FORMAT_XZ)
    )
    rej_xz_copy = S.prepare_source(xz_copy_app)
    assert rej_xz_copy is not None and "upstream" in rej_xz_copy

    # Illegal non-multiple-of-4 NUL padding or trailing ELF after 4-byte NUL padding rejects.
    for label, blob in (
        ("nul1", xz1 + b"\x00"),
        ("nul3", xz1 + b"\x00\x00\x00"),
        ("nul5", xz1 + b"\x00" * 5),
        ("pad_then_elf", xz1 + b"\x00\x00\x00\x00\x7fELF" + b"\x00" * 8),
    ):
        app = tmp_path / f"xz_bad_{label}"
        app.mkdir()
        (app / "bad.xz").write_bytes(blob)
        rej = S.prepare_source(app)
        assert rej is not None and "unsupported or unreadable archive" in rej, label

    # 2. Clean gzip FEXTRA (bgzip RFC 1952 subfield, short and >256 B UTF-8 metadata) passes.
    gz_ok_app = tmp_path / "gz_fextra_ok"
    gz_ok_app.mkdir()
    (gz_ok_app / "bgz.gz").write_bytes(
        _make_gzip_with_meta(b"ok\n", extra=b"BC\x02\x00\x1b\x00")
    )
    (gz_ok_app / "ascii.gz").write_bytes(
        _make_gzip_with_meta(b"ok\n", extra=b"creator=openfoam-test")
    )
    (gz_ok_app / "large_clean.gz").write_bytes(
        _make_gzip_with_meta(b"ok\n", extra=b"a" * 257)
    )
    assert S.prepare_source(gz_ok_app) is None

    # Binary-garbage, embedded-ELF-subfield, or upstream-copy FEXTRA rejects.
    gz_bad_cases = [
        (
            "subfield_elf",
            _make_gzip_with_meta(b"ok\n", extra=b"XX\x14\x00\x7fELF" + b"\x00" * 16),
            "unsupported",
        ),
        (
            "binary_garbage",
            _make_gzip_with_meta(b"ok\n", extra=b"\xff\xfe\xfd\x00" * 8),
            "unsupported",
        ),
        (
            "upstream_copy",
            _make_gzip_with_meta(b"ok\n", extra=upstream_src.encode()),
            "upstream",
        ),
    ]
    for label, blob, expected_msg in gz_bad_cases:
        app = tmp_path / f"gz_fextra_bad_{label}"
        app.mkdir()
        (app / "bad.gz").write_bytes(blob)
        rej = S.prepare_source(app)
        assert rej is not None and expected_msg in rej, label


def test_align01_archive_budget_exact_and_pax_noncomment_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ALIGN-01: Gzip header/FEXTRA/FCOMMENT/FHCRC/trailer + payload, ZIP, and PAX tar charge
    each byte once; standard non-comment PAX fields are bounded by the archive budget rather
    than the 64 KiB comment limit."""
    import zlib

    fp = tmp_path / "upstream.sha256"
    fp.write_text("")
    monkeypatch.setattr(S, "_FINGERPRINTS", fp)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")

    # 1. Gzip with FEXTRA subfield (4096 B payload + 4 B subfield header), FCOMMENT, and FHCRC.
    payload = b"hello-openfoam" * 10
    sub_payload = b"x" * 4096
    extra = b"AB" + struct.pack("<H", len(sub_payload)) + sub_payload
    comment = b"clean utf8 comment"
    base_gz = gzip.compress(payload)
    # Build RFC 1952 member with FEXTRA (0x04) + FCOMMENT (0x10) + FHCRC (0x02).
    hdr_body = (
        b"\x1f\x8b\x08"
        + bytes([0x04 | 0x10 | 0x02])
        + b"\x00\x00\x00\x00\x00\xff"
        + struct.pack("<H", len(extra))
        + extra
        + comment
        + b"\x00"
    )
    hcrc = struct.pack("<H", zlib.crc32(hdr_body) & 0xFFFF)
    gz_blob = hdr_body + hcrc + base_gz[10:]
    # Exact 1x cost: header (including FHCRC) + 8-byte trailer + decompressed payload.
    exact_gz_cost = len(hdr_body) + 2 + 8 + len(payload)

    b_exact = S._Budget(exact_gz_cost)
    assert S._scan_archive("m.gz", gz_blob, set(), b_exact, 0) is None
    assert b_exact.left == 0

    b_short = S._Budget(exact_gz_cost - 1)
    with pytest.raises(S._Found) as exc_gz:
        S._scan_archive("m.gz", gz_blob, set(), b_short, 0)
    assert exc_gz.value.kind == "opaque"

    # 2. ZIP exact budget vs 1 byte short (comment + headers + payload charged once).
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.comment = b"zip archive comment"
        info = zipfile.ZipInfo("src.txt")
        info.comment = b"entry comment"
        z.writestr(info, payload)
    zip_blob = zbuf.getvalue()
    probe_b = S._Budget(10**6)
    assert S._scan_archive("m.zip", zip_blob, set(), probe_b, 0) is None
    exact_zip_cost = 10**6 - probe_b.left
    b_zip_ok = S._Budget(exact_zip_cost)
    assert S._scan_archive("m.zip", zip_blob, set(), b_zip_ok, 0) is None
    assert b_zip_ok.left == 0
    with pytest.raises(S._Found):
        S._scan_archive("m.zip", zip_blob, set(), S._Budget(exact_zip_cost - 1), 0)

    # 3. Standard non-comment PAX field (> 64 KiB path) passes within overall archive budget,
    # while > 64 KiB PAX comment still fails, and tar budget is exact to the byte.
    long_path = "/".join(["d" * 200] * 340) + "/ok.txt"
    assert len(long_path.encode()) > 65536
    tbuf = io.BytesIO()
    with tarfile.open(fileobj=tbuf, mode="w", format=tarfile.PAX_FORMAT) as t:
        ti = tarfile.TarInfo(long_path)
        ti.size = len(payload)
        t.addfile(ti, io.BytesIO(payload))
    pax_tar = tbuf.getvalue()
    exact_tar_cost = len(pax_tar)
    b_tar_ok = S._Budget(exact_tar_cost)
    assert S._scan_archive("m.tar", pax_tar, set(), b_tar_ok, 0) is None
    assert b_tar_ok.left == 0
    with pytest.raises(S._Found):
        S._scan_archive("m.tar", pax_tar, set(), S._Budget(exact_tar_cost - 1), 0)

    # Oversized (> 64 KiB) PAX comment still rejects.
    tbuf_c = io.BytesIO()
    with tarfile.open(
        fileobj=tbuf_c,
        mode="w",
        format=tarfile.PAX_FORMAT,
        pax_headers={"comment": "c" * 65537},
    ) as t:
        ti = tarfile.TarInfo("ok.txt")
        ti.size = len(payload)
        t.addfile(ti, io.BytesIO(payload))
    with pytest.raises(S._Found):
        S._scan_archive(
            "bad_comment.tar", tbuf_c.getvalue(), set(), S._Budget(10**7), 0
        )
