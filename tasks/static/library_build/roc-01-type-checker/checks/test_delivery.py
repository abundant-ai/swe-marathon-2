"""Checks of the collect step (environment/pack/pack-rebuild) and of the checker's delivery and run
steps (tests/verify.py: check_tree, holds_reference, the run folders, the deadline and memory
rules, faults of the check's own, the process sweep) on small trees in a temporary folder, and of
what null deliveries score.

usage: python3 -m pytest checks/test_delivery.py   (or: python3 checks/test_delivery.py)

Ownership changes need root, so os.chown and os.lchown are replaced by no-ops here; everything
else runs as written. The process-sweep check needs Linux (/proc with per-thread entries).
"""

import bz2
import gzip
import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))
# loaded by name once the checker's folder is on the path
verify = importlib.import_module("verify")
report = importlib.import_module("roccheck.report")
score = importlib.import_module("roccheck.score")


def load_pack():
    path = os.path.join(TASK, "environment", "pack", "pack-rebuild")
    loader = importlib.machinery.SourceFileLoader("pack_rebuild", path)
    spec = importlib.util.spec_from_loader("pack_rebuild", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


pack = load_pack()


class Sandbox:
    def __init__(self):
        self.top = os.path.realpath(tempfile.mkdtemp(prefix="deliv-"))
        self.tree = os.path.join(self.top, "rebuild")
        self.out = os.path.join(self.top, "out")
        os.mkdir(self.tree)
        os.mkdir(self.out)
        self.saved = {}

    def __enter__(self):
        for mod, names in (
            (pack, {"TREE": self.tree, "STATE": self.top, "OUT": self.out}),
            (
                verify,
                {
                    "REBUILD": self.tree,
                    "PROGRAM": os.path.join(self.tree, "roc-check"),
                    "MANIFEST": os.path.join(self.out, "manifest.json"),
                    "REFERENCE_DIGESTS": os.path.join(self.top, "reference.json"),
                    "SCAN_ROOT": self.top,
                    "RUN_ROOT": os.path.join(self.top, "runs"),
                },
            ),
        ):
            for k, v in names.items():
                self.saved[(mod, k)] = getattr(mod, k)
                setattr(mod, k, v)
        self.saved[(os, "chown")] = os.chown
        self.saved[(os, "lchown")] = os.lchown
        os.chown = lambda *a, **k: None
        os.lchown = lambda *a, **k: None
        if not sys.platform.startswith("linux"):
            self.saved[(verify, "remove_tree")] = verify.remove_tree

            def remove_tree(path):
                shutil.rmtree(path, ignore_errors=True)
                return not os.path.lexists(path)

            verify.remove_tree = remove_tree
        return self

    def __exit__(self, *exc):
        for (mod, k), v in self.saved.items():
            setattr(mod, k, v)
        shutil.rmtree(self.top, ignore_errors=True)

    def write(self, rel, data, mode=0o644):
        path = os.path.join(self.tree, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as h:
            h.write(data)
        os.chmod(path, mode)
        return path

    def collect(self):
        """The collect step without ending processes: tidy, record, write the manifest."""
        pack.tidy()
        entries, why = pack.record()
        manifest = {"entries": entries or [], "refused": why, "error": None}
        with open(os.path.join(self.out, "manifest.json"), "w") as h:
            json.dump(manifest, h)
        return manifest


def test_tidy_removes_pipes_and_outward_links_and_keeps_inward_ones():
    with Sandbox() as s:
        s.write("roc-check", b"#!/bin/sh\n", 0o755)
        s.write("lib/data.txt", b"x")
        os.mkfifo(os.path.join(s.tree, "pipe"))
        os.symlink("/etc/passwd", os.path.join(s.tree, "outward"))
        os.symlink(
            os.path.join(s.tree, "lib", "data.txt"), os.path.join(s.tree, "inward")
        )
        os.symlink("..", os.path.join(s.tree, "up"))
        man = s.collect()
        names = {e["path"]: e for e in man["entries"]}
        assert "pipe" not in names and "outward" not in names and "up" not in names
        assert names["inward"] == {
            "path": "inward",
            "type": "link",
            "target": "lib/data.txt",
        }
        assert names["roc-check"]["mode"] & 0o111


def test_inward_links_keep_their_text_chains_and_dangling_ones_included():
    with Sandbox() as s:
        s.write("roc-check", b"#!/bin/sh\n", 0o755)
        s.write("rules/schema.json", b"{}")
        os.symlink("rules/schema.json", os.path.join(s.tree, "v1"))
        os.symlink("v1", os.path.join(s.tree, "active"))
        os.symlink("rules/later.json", os.path.join(s.tree, "pending"))
        os.symlink("../rebuild/rules", os.path.join(s.tree, "again"))
        os.symlink(
            os.path.join(s.tree, "rules", "schema.json"),
            os.path.join(s.tree, "absolute"),
        )
        os.symlink("../later.txt", os.path.join(s.tree, "rules", "beside"))
        os.symlink("../../outside.txt", os.path.join(s.tree, "rules", "away"))
        os.symlink("/etc/hostname", os.path.join(s.tree, "rules", "far"))
        os.symlink("rules/far", os.path.join(s.tree, "through"))
        man = s.collect()
        names = {e["path"]: e for e in man["entries"]}
        assert names["active"]["target"] == "v1"
        assert names["v1"]["target"] == "rules/schema.json"
        assert names["pending"]["target"] == "rules/later.json"
        assert names["again"]["target"] == "../rebuild/rules"
        assert names["absolute"]["target"] == "rules/schema.json"
        assert names["rules/beside"]["target"] == "../later.txt"
        for gone in ("rules/away", "rules/far", "through"):
            assert gone not in names, gone


def test_an_absolute_link_keeps_the_entry_it_names():
    """An absolute target through an inward link and `..` names what the kernel resolves (a/lib),
    not what its text reads as (lib); an absolute link to nothing does not survive."""
    with Sandbox() as s:
        s.write("a/lib", b"#!/bin/sh\necho a\n", 0o755)
        os.mkdir(os.path.join(s.tree, "a", "deep"))
        os.symlink("a/deep", os.path.join(s.tree, "jump"))
        os.symlink(
            os.path.join(s.tree, "jump", "..", "lib"), os.path.join(s.tree, "roc-check")
        )
        os.symlink(
            os.path.join(s.tree, "a", "nothing"), os.path.join(s.tree, "nowhere")
        )
        os.symlink("jump/../lib", os.path.join(s.tree, "relative"))
        before = os.path.realpath(os.path.join(s.tree, "roc-check"))
        man = s.collect()
        names = {e["path"]: e for e in man["entries"]}
        assert names["roc-check"]["target"] == "a/lib"
        assert os.path.realpath(os.path.join(s.tree, "roc-check")) == before
        assert names["relative"]["target"] == "jump/../lib"
        assert "nowhere" not in names


def test_delivered_modes():
    assert verify.delivered_mode(0o755) == 0o755
    assert verify.delivered_mode(0o700) == 0o755
    assert verify.delivered_mode(0o600) == 0o644
    assert verify.delivered_mode(0o640) == 0o644
    assert verify.delivered_mode(0o4775) == 0o755
    assert verify.delivered_mode(0o2711) == 0o755
    assert verify.delivered_mode(0o666) == 0o644
    assert verify.delivered_mode(0o744) == 0o755


def test_a_tree_that_arrives_as_recorded_is_usable_and_extra_files_go():
    with Sandbox() as s:
        s.write("roc-check", b"#!/bin/sh\necho\n", 0o755)
        s.collect()
        os.chmod(os.path.join(s.tree, "roc-check"), 0o644)
        s.write("planted", b"late")
        usable, note = verify.check_tree()
        assert usable and note == ""
        assert not os.path.exists(os.path.join(s.tree, "planted"))
        assert os.stat(os.path.join(s.tree, "roc-check")).st_mode & 0o111


def test_a_changed_or_missing_file_is_not_delivered():
    with Sandbox() as s:
        s.write("roc-check", b"#!/bin/sh\n", 0o755)
        s.write("lib/a.py", b"print(1)\n")
        s.collect()
        s.write("lib/a.py", b"print(2)\n")
        try:
            verify.check_tree()
            raise AssertionError("a changed file was accepted")
        except verify.NotDelivered:
            pass
        os.unlink(os.path.join(s.tree, "lib/a.py"))
        try:
            verify.check_tree()
            raise AssertionError("a missing file was accepted")
        except verify.NotDelivered:
            pass


def test_a_refused_or_empty_tree_scores_without_running():
    with Sandbox() as s:
        with open(os.path.join(s.out, "manifest.json"), "w") as h:
            json.dump({"entries": [], "refused": "the folder was over 500 MB"}, h)
        usable, note = verify.check_tree()
        assert not usable and "500 MB" in note
    # the collect step's own failure is no result at all, never a 0
    with Sandbox() as s:
        with open(os.path.join(s.out, "manifest.json"), "w") as h:
            json.dump(
                {
                    "entries": [],
                    "refused": None,
                    "error": "a process could not be ended",
                },
                h,
            )
        try:
            verify.check_tree()
            raise AssertionError("a failed collect step was graded")
        except verify.NotDelivered:
            pass
    with Sandbox() as s:
        s.collect()
        usable, note = verify.check_tree()
        assert usable and "no /app/rebuild/roc-check" in note


def fake_build(s):
    build = bytes((i * 7919) % 251 for i in range(200_000))
    chunks = [build[i : i + 64].hex() for i in range(50_000, 150_000, 2_000)]
    with open(os.path.join(s.top, "reference.json"), "w") as h:
        json.dump(
            {
                "sha256": hashlib.sha256(build).hexdigest(),
                "size": len(build),
                "chunks": chunks,
            },
            h,
        )
    return build, chunks


def test_the_reference_copy_scan_looks_across_the_tree_and_inside_packed_files():
    with Sandbox() as s:
        build, chunks = fake_build(s)
        s.write("roc-check", b"#!/bin/sh\n", 0o755)
        assert verify.holds_reference({}) == ""
        s.write("lib/copy.bin", build[40_000:160_000])
        assert "substantial part" in verify.holds_reference({})
        os.unlink(os.path.join(s.tree, "lib/copy.bin"))
        # the whole build, gzip-packed
        s.write("lib/whole.gz", gzip.compress(build))
        assert "holds the release build" in verify.holds_reference({})
        os.unlink(os.path.join(s.tree, "lib/whole.gz"))
        # a few samples in each of many files: together they are a substantial part
        for k in range(verify.SAMPLE_HITS):
            s.write(f"parts/p{k}", b"x" + bytes.fromhex(chunks[k]) + b"y")
        assert "substantial part" in verify.holds_reference({})
        shutil.rmtree(os.path.join(s.tree, "parts"))
        # one sample fewer than the threshold is not
        for k in range(verify.SAMPLE_HITS - 1):
            s.write(f"parts/p{k}", bytes.fromhex(chunks[k]))
        assert verify.holds_reference({}) == ""
        shutil.rmtree(os.path.join(s.tree, "parts"))
        # inside a zip inside a tar, bzip2-packed
        inner = os.path.join(s.top, "inner.zip")
        with zipfile.ZipFile(inner, "w") as z:
            z.writestr("data/blob", build[30_000:170_000])
        tar_path = os.path.join(s.top, "outer.tar")
        with tarfile.open(tar_path, "w") as t:
            t.add(inner, arcname="inner.zip")
        with open(tar_path, "rb") as h:
            s.write("lib/outer.tar.bz2", bz2.compress(h.read()))
        metrics = {}
        assert "substantial part" in verify.holds_reference(metrics)
        assert metrics["copy_scan"]["samples_found"] >= verify.SAMPLE_HITS


def test_run_folders_are_open_to_their_own_group_alone():
    with Sandbox() as s:
        work = os.path.join(s.top, "w")
        verify.private_dir(work, 4321, 0o750)
        verify.write_project(
            work, {"main.roc": "main! = |_| {}\n", "sub/x.roc": "x"}, 4321
        )
        assert os.stat(work).st_mode & 0o777 == 0o750
        assert os.stat(os.path.join(work, "sub")).st_mode & 0o777 == 0o750
        assert os.stat(os.path.join(work, "main.roc")).st_mode & 0o777 == 0o640
        assert os.stat(os.path.join(work, "sub", "x.roc")).st_mode & 0o777 == 0o640


class FakeProc:
    def __init__(self, code):
        self.code = code
        self.pid = 999_999

    def poll(self):
        return self.code


def fake_run(code, started_ago):
    return {
        "proc": FakeProc(code),
        "t0": time.monotonic() - started_ago,
        "stopped": None,
        "exit": None,
        "uid": 4242,
        "top": None,
    }


def test_an_exit_after_eight_seconds_is_late_and_memory_samples_count_after_exit():
    run = fake_run(0, verify.LIMIT_SECONDS + 0.05)
    assert verify.poll_run(run, None) and run["stopped"] == "over 8 s"
    run = fake_run(0, 1.0)
    assert verify.poll_run(run, None) and run["stopped"] is None
    # an exit first seen late is late, even if it is seen on the same pass as the deadline
    run = fake_run(0, 1.0)
    run["exit_seen"] = run["t0"] + verify.LIMIT_SECONDS + 0.01
    assert verify.poll_run(run, None) and run["stopped"] == "over 8 s"
    # a sample taken while the run went on counts even though its first process has exited
    run = fake_run(0, 1.0)
    big = [(10, 10, "S", verify.MEMORY_BYTES + 4096)]
    assert verify.poll_run(run, {4242: big}) and run["stopped"] == "over 1 GB of memory"
    # and so do the leftovers sampled while they are ended
    run = fake_run(0, 1.0)
    verify.over_memory(run, big)
    assert run["stopped"] == "over 1 GB of memory"


def test_an_unreadable_memory_cgroup_is_a_fault_of_the_check():
    with Sandbox() as s:
        try:
            verify.MemoryCgroups.over(os.path.join(s.top, "no-such-cgroup"))
            raise AssertionError("an unreadable cgroup read as clean")
        except verify.RunFault:
            pass
        os.mkdir(os.path.join(s.top, "cg"))
        with open(os.path.join(s.top, "cg", "memory.events"), "w") as h:
            h.write("low 0\nhigh 0\nmax 3\noom 0\noom_kill 0\n")
        assert verify.MemoryCgroups.over(os.path.join(s.top, "cg")) == (False, 3)
        with open(os.path.join(s.top, "cg", "memory.events"), "w") as h:
            h.write("max 3\noom 1\noom_kill 1\n")
        assert verify.MemoryCgroups.over(os.path.join(s.top, "cg")) == (True, 3)


def test_a_run_the_check_cannot_set_up_is_retried_then_not_graded():
    """Writing the project fails (its folder cannot be made): the project is tried again, and the
    second failure is a GraderFault, never a 0 for the delivery."""
    import pwd

    with Sandbox():
        me = pwd.getpwuid(os.getuid()).pw_name
        saved = list(verify.FREE)
        verify.FREE[:] = [me]
        project = {
            "id": "p/broken",
            "family": "F1",
            "files": {"main.roc": "x"},
            "expected": [],
        }
        try:
            verify.run_round([project], {}, False, __import__("collections").Counter())
            raise AssertionError("a run that could not be set up was graded")
        except verify.GraderFault as e:
            assert "could not be set up" in str(e)
        finally:
            verify.FREE[:] = saved


PTHREAD_EXIT = r"""
import ctypes, os, threading, time
if os.fork() == 0:
    os.setsid()
    threading.Thread(target=time.sleep, args=(60,), daemon=False).start()
    time.sleep(0.2)
    ctypes.CDLL(None).pthread_exit(None)
time.sleep(0.5)
"""


def test_a_process_whose_first_thread_exited_is_found_and_ended():
    """A forked, setsid'd process whose main thread called pthread_exit shows a zombie leader;
    its other thread still runs and must be found and ended."""
    if not sys.platform.startswith("linux"):
        print("  (skipped: needs Linux)")
        return
    uid = os.getuid()
    before = {t[0] for t in verify.tasks_by_uid([uid])[uid]}
    subprocess.run([sys.executable, "-I", "-c", PTHREAD_EXIT], check=True, timeout=30)
    time.sleep(0.3)
    found = [t for t in verify.tasks_by_uid([uid])[uid] if t[0] not in before]
    leaders = [t for t in found if t[0] == t[1]]
    others = [t for t in found if t[0] != t[1] and t[2] not in verify.GONE]
    assert leaders and leaders[0][2] in verify.GONE, found
    assert others, found
    verify.kill_tasks(others)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        left = [
            t
            for t in verify.tasks_by_uid([uid])[uid]
            if t[0] == others[0][0] and t[2] not in verify.GONE
        ]
        if not left:
            break
        time.sleep(0.05)
    assert not left, left


def null_runs():
    """Output of null deliveries on one broken program (1 expected report) and its clean twin."""
    h = "── ✗ type mismatch ─────── main.roc:"
    return {
        "empty output": ("", ""),
        "a header at 1:1": (h + "1:1\n", ""),
        "a header at the first definition": (h + "2:1\n", ""),
        "No errors": ("", "No errors found in 3ms for main.roc\n"),
    }


def test_null_deliveries_score_zero():
    expected = [{"key": ("✗", "type mismatch", "main.roc", 5, 9), "types": ["Str"]}]
    projects = []
    for f in score.POINTS:
        projects.append({"id": f + "/broken", "family": f, "expected": expected})
        projects.append({"id": f + "/clean", "family": f, "expected": []})
    for name, (err, out) in null_runs().items():
        produced = report.reports_of(err, out)
        results = {p["id"]: produced for p in projects}
        fam = score.family_scores(projects, score.credits_of(projects, results))
        assert score.reward(fam) == 0.0, name
    for name in ("a crash with no output", "a timeout", "nothing delivered"):
        results = {p["id"]: None for p in projects}
        fam = score.family_scores(projects, score.credits_of(projects, results))
        assert score.reward(fam) == 0.0, name
    # replaying the visible examples' recorded output prints reports at the wrong places
    replay = report.reports_of(
        "── ✗ type mismatch ─────── main.roc:2:9\n\nIt has the type:\n\n    Str\n", ""
    )
    results = {p["id"]: replay for p in projects}
    fam = score.family_scores(projects, score.credits_of(projects, results))
    assert score.reward(fam) == 0.0


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
