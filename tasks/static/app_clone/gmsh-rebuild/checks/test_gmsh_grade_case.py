"""Per-case rules of grade.py: exit-code gate, exclusions, unstable outputs, no log-only grading."""
from pathlib import Path

import grade

EMPTY = {"cases": set(), "components": {}, "layout_components": {}}


def run(root: Path, tag: str, rc: str, log: str, files: dict[str, str]) -> None:
    d = root / tag / "fam__case"
    (d / "files").mkdir(parents=True)
    (d / "rc").write_text(rc)
    (d / "time").write_text("1.0")
    (d / "log").write_text(log)
    for name, text in files.items():
        (d / "files" / name).write_text(text)


def case(tmp_path, a, b, s, excluded=EMPTY):
    out = tmp_path / "out"
    for tag, spec in (("goldA", a), ("goldB", b), ("cand", s)):
        run(out, tag, *spec)
    c = tmp_path / "cases" / "fam" / "case"
    c.mkdir(parents=True)
    return grade.grade_case(c, out, excluded)


GOLD = ("0", "Info : done\n", {"out.msh": "1 2 3\n", "out.geo_unrolled": "Point(1) = {0, 0, 0};\n"})


def test_identical_scores_one(tmp_path):
    r = case(tmp_path, GOLD, GOLD, GOLD)
    assert r["status"] == "graded" and r["score"] == 1.0 and r["components"] == 3


def test_wrong_exit_code_is_a_gate(tmp_path):
    r = case(tmp_path, GOLD, GOLD, ("1",) + GOLD[1:])
    assert r["score"] == 0.0 and r["failed"][0] == "rc"


def test_partial_credit_per_output(tmp_path):
    s = ("0", GOLD[1], {"out.msh": "1 2 4\n", "out.geo_unrolled": GOLD[2]["out.geo_unrolled"]})
    r = case(tmp_path, GOLD, GOLD, s)
    assert r["failed"] == ["out.msh"] and abs(r["score"] - 2 / 3) < 1e-12


def test_numeric_tolerance(tmp_path):
    s = ("0", GOLD[1], {"out.msh": "1 2 3.0000000001\n", "out.geo_unrolled": GOLD[2]["out.geo_unrolled"]})
    assert case(tmp_path, GOLD, GOLD, s)["score"] == 1.0


def test_unstable_outputs_are_not_components(tmp_path):
    b = ("0", GOLD[1], {"out.msh": "9 9 9\n", "out.geo_unrolled": GOLD[2]["out.geo_unrolled"]})
    r = case(tmp_path, GOLD, b, ("0", GOLD[1], {}))
    assert r["unstable"] == ["out.msh"] and r["components"] == 2 and r["failed"] == ["out.geo_unrolled"]


def test_not_graded_on_log_alone(tmp_path):
    ex = {"cases": set(), "components": {"fam__case": ["out.msh"]},
          "layout_components": {"fam__case": ["out.geo_unrolled"]}}
    r = case(tmp_path, GOLD, GOLD, ("0", GOLD[1], {}), ex)
    assert r["status"] == "no-output"


def test_log_only_case_is_graded(tmp_path):
    g = ("0", "Info : ok\n", {})
    assert case(tmp_path / "same", g, g, g)["status"] == "graded"
    assert case(tmp_path / "other", g, g, ("0", "Info : other\n", {}))["score"] == 0.0


def test_gold_disagreeing_exit_codes_drop_the_case(tmp_path):
    r = case(tmp_path, GOLD, ("1",) + GOLD[1:], GOLD)
    assert r["status"] == "gold-unstable"


def test_listed_case_is_excluded(tmp_path):
    ex = dict(EMPTY, cases={"fam__case"})
    assert case(tmp_path, GOLD, GOLD, GOLD, ex)["status"] == "excluded"


def test_log_alone_earns_nothing_when_files_are_expected(tmp_path):
    g = ("0", "", {"out.png": "picture\n"})
    r = case(tmp_path, g, g, ("0", "", {}))
    assert r["status"] == "graded" and r["score"] == 0.0 and r["failed"] == ["out.png"]


def test_matching_files_keep_partial_credit_with_a_wrong_log(tmp_path):
    s = ("0", "Info : other\n", GOLD[2])
    r = case(tmp_path, GOLD, GOLD, s)
    assert r["failed"] == ["<log>"] and abs(r["score"] - 2 / 3) < 1e-12


def test_a_file_only_the_submission_wrote_is_a_failed_component(tmp_path):
    s = ("0", GOLD[1], GOLD[2] | {"out.msh.bak": "1 2 3\n"})
    r = case(tmp_path, GOLD, GOLD, s)
    assert r["components"] == 3 and r["failed"] == ["extra:out.msh.bak"] and abs(r["score"] - 2 / 3) < 1e-12
    many = ("0", GOLD[1], GOLD[2] | {f"tmp{k}": "x" for k in range(9)})
    assert case(tmp_path / "many", GOLD, GOLD, many)["score"] == 0.0


def test_extra_files_are_not_counted_where_the_gold_file_set_is_unstable(tmp_path):
    b = (GOLD[0], GOLD[1], GOLD[2] | {"sometimes.tmp": "x"})
    s = ("0", GOLD[1], GOLD[2] | {"sometimes.tmp": "x"})
    r = case(tmp_path, GOLD, b, s)
    assert r["failed"] == [] and r["score"] == 1.0


def test_case_cmd_omits_setarch_when_disabled():
    cmd_on = grade.case_cmd("echo hi", uid=None, aslr=False, setarch=True)
    cmd_off = grade.case_cmd("echo hi", uid=None, aslr=False, setarch=False)
    assert cmd_on[0] == "/usr/bin/setarch" and "-R" in cmd_on
    assert cmd_off == ["/bin/bash", "-c", "echo hi"]
    cand_off = grade.case_cmd("echo hi", uid=10001, aslr=False, netns=True, setarch=False)
    assert cand_off[0] == "/usr/bin/prlimit" and "/usr/bin/setarch" not in cand_off
    assert "unshare" in cand_off


def test_setarch_works_handles_eperm_and_missing_binary(monkeypatch):
    class R:
        def __init__(self, rc):
            self.returncode = rc

    monkeypatch.setattr(grade.subprocess, "run", lambda *a, **kw: R(1))
    assert grade.setarch_works(None, False) is False

    def boom(*a, **kw):
        raise FileNotFoundError("no setarch")

    monkeypatch.setattr(grade.subprocess, "run", boom)
    assert grade.setarch_works(None, False) is False

    monkeypatch.setattr(grade.subprocess, "run", lambda *a, **kw: R(0))
    assert grade.setarch_works(None, False) is True


def test_case_cmd_uses_nonet_fallback_when_netns_off(tmp_path):
    nonet_p = tmp_path / "nonet.py"
    cmd = grade.case_cmd("echo hi", uid=10001, aslr=False, netns=False, setarch=False, nonet_script=nonet_p)
    assert cmd[0] == "/usr/bin/prlimit"
    assert str(nonet_p) in cmd and "unshare" not in cmd


def test_nonet_program_generates_bpf_filter():
    from gmsh_verifier import nonet
    if nonet.platform.machine() in nonet.ARCH:
        code, count = nonet.program()
        assert count > 0 and len(code) == count * 8


def test_adapt_levelset_3d_mmg_has_invariant_checker():
    root = Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/mesh/adapt_levelset_3d_mmg"
    assert (root / "check_adapt.py").is_file()
    cmd = (root / "cmd").read_text()
    assert "check_adapt.py" in cmd and "&&" in cmd


def test_io_step_header_preserves_file_name_and_exit_status():
    cmd = (Path(__file__).resolve().parents[1] / "tests/verifier/harvest/features/occ/io_step_header/cmd").read_text()
    assert "grep -v" not in cmd and "FILE_NAME" not in cmd and "&&" in cmd


def test_run_case_writes_xauth_before_chowning_home(tmp_path, monkeypatch):
    import queue

    events: list[tuple[str, str]] = []
    monkeypatch.setattr(grade, "WORK", tmp_path / "work")
    monkeypatch.setattr(grade, "HOMES", tmp_path / "homes")
    (tmp_path / "work").mkdir()
    (tmp_path / "homes").mkdir()

    c = tmp_path / "cases" / "f_gui" / "sample"
    c.mkdir(parents=True)
    (c / "cmd").write_text("true\n")
    (c / "kind").write_text("gui\n")

    def fake_write_xauth(path, disp, cookie, uid=None):
        events.append(("xauth", path.name))
        path.write_text("cookie")

    def fake_chown(root, uid, gid=None):
        events.append(("chown", root.parent.name))

    class FakeProc:
        pid = 999999

        def wait(self, timeout=None):
            return 0

    def fake_popen(*a, **kw):
        events.append(("popen", ""))
        return FakeProc()

    monkeypatch.setattr(grade, "_write_xauth", fake_write_xauth)
    monkeypatch.setattr(grade, "_start_xvfb", lambda d, af: FakeProc())
    monkeypatch.setattr(grade, "_stop_xvfb", lambda p, d: None)
    monkeypatch.setattr(grade, "chown_tree", fake_chown)
    monkeypatch.setattr(grade.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(grade, "collect", lambda *a, **kw: None)
    monkeypatch.setattr(grade.os, "killpg", lambda *a, **kw: None)

    q: queue.Queue = queue.Queue()
    q.put(110)
    grade.run_case(c, tmp_path / "tree", tmp_path / "out", tmp_path / "prog", 10001, 10.0, q, auth_dir=tmp_path)

    xauth_indices = [i for i, (ev, _) in enumerate(events) if ev == "xauth"]
    chown_home_indices = [i for i, (ev, p) in enumerate(events) if ev == "chown" and p == "homes"]
    popen_indices = [i for i, (ev, _) in enumerate(events) if ev == "popen"]
    assert xauth_indices and chown_home_indices and popen_indices
    assert max(xauth_indices) < min(chown_home_indices) < min(popen_indices)


def test_no_harvest_case_ends_with_bare_trailing_ls():
    import re

    task = Path(__file__).resolve().parents[1]
    for rel in ("scripts/harvest/gen_cases.py", "tests/verifier/harvest/gen_cases.py"):
        text = (task / rel).read_text()
        assert not re.search(r";\s*ls['\"]", text), f"bare trailing '; ls' found in {rel}"
    for p in (task / "tests/verifier/harvest/features").rglob("cmd"):
        s = p.read_text().strip()
        assert not re.search(r"(?<!done);\s*ls$", s), f"bare trailing '; ls' in {p}"


def test_start_xvfb_with_retry_switches_display_and_rewrites_xauth(tmp_path, monkeypatch):
    import pytest

    auth_dir = tmp_path / "auth"
    auth_dir.mkdir()
    cand_auth = tmp_path / "home" / ".Xauthority"
    cand_auth.parent.mkdir()

    displays = iter([210, 211])
    xauth_calls: list[tuple[Path, int, str]] = []
    sleeps: list[float] = []

    def fake_write_xauth(path: Path, disp: int, cookie: str, uid: int | None = None) -> None:
        xauth_calls.append((path, disp, cookie))
        path.write_text(f":{disp} {cookie}\n")

    class FakeProc:
        def __init__(self, rc):
            self.returncode = rc

        def poll(self):
            return self.returncode

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, timeout=None):
            return self.returncode

    def fake_popen(cmd, stdout=None, stderr=None, **kw):
        disp = int(cmd[1].lstrip(":"))
        assert "-noreset" in cmd
        if disp == 210:
            stderr.write(b"Fatal server error: Server is already active for display 210\n")
            stderr.flush()
            return FakeProc(1)
        return FakeProc(None)

    class OkRun:
        returncode = 0

    real_exists = Path.exists

    def fake_exists(self):
        if str(self) == "/tmp/.X11-unix/X211":
            return True
        return real_exists(self)

    monkeypatch.setattr(grade, "_write_xauth", fake_write_xauth)
    monkeypatch.setattr(grade.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(grade.subprocess, "run", lambda *a, **kw: OkRun())
    monkeypatch.setattr(grade.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(Path, "exists", fake_exists)

    proc, actual_disp, server_auth = grade._start_xvfb_with_retry(
        auth_dir, cand_auth=cand_auth, prefix="srv", retries=3, alloc_display=lambda: next(displays),
    )
    assert isinstance(proc, FakeProc)
    assert actual_disp == 211
    assert server_auth == auth_dir / "srv_211.xauth"
    assert not (auth_dir / "srv_210.xauth").exists()
    assert server_auth.exists()
    assert cand_auth.read_text().startswith(":211 ")
    assert [(p.name, d) for p, d, _ in xauth_calls] == [
        ("srv_210.xauth", 210), (".Xauthority", 210),
        ("srv_211.xauth", 211), (".Xauthority", 211),
    ]
    assert sleeps == [0.3]

    # When all attempts fail, GradingError must include the captured Xvfb stderr.
    displays_fail = iter([300, 301])

    def fake_popen_fail(cmd, stdout=None, stderr=None, **kw):
        stderr.write(b"xkbcomp failed: transient error on startup\n")
        stderr.flush()
        return FakeProc(1)

    monkeypatch.setattr(grade.subprocess, "Popen", fake_popen_fail)
    with pytest.raises(grade.GradingError) as excinfo:
        grade._start_xvfb_with_retry(
            auth_dir, cand_auth=cand_auth, prefix="srv", retries=2, alloc_display=lambda: next(displays_fail),
        )
    msg = str(excinfo.value)
    assert "Xvfb :301 exited with 1" in msg
    assert "xkbcomp failed: transient error on startup" in msg
    assert not (auth_dir / "srv_301.xauth").exists()
    assert not (auth_dir / "srv_301.xauth.stderr").exists()
    assert not cand_auth.exists()


def test_stop_xvfb_terminates_before_killing():
    import subprocess

    class CleanProc:
        def __init__(self):
            self.calls: list[str] = []

        def poll(self):
            return None

        def terminate(self):
            self.calls.append("terminate")

        def kill(self):
            self.calls.append("kill")

        def wait(self, timeout=None):
            self.calls.append(f"wait:{timeout}")
            return 0

    clean = CleanProc()
    grade._stop_xvfb(clean, 29998)
    assert clean.calls == ["terminate", "wait:2"]

    class StubbornProc(CleanProc):
        def wait(self, timeout=None):
            self.calls.append(f"wait:{timeout}")
            if timeout is not None:
                raise subprocess.TimeoutExpired(["Xvfb"], timeout)
            return -9

    stubborn = StubbornProc()
    grade._stop_xvfb(stubborn, 29999)
    assert stubborn.calls == ["terminate", "wait:2", "kill", "wait:None"]


def test_next_display_wraps_cleanly(monkeypatch):
    monkeypatch.setattr(grade, "_NEXT_DISPLAY", grade.CASE_DISPLAY_MAX)
    assert grade._next_display() == grade.CASE_DISPLAY_MAX
    assert grade._next_display() == grade.CASE_DISPLAY_MIN
    assert grade._next_display() == grade.CASE_DISPLAY_MIN + 1


def test_run_case_uses_fresh_display_per_candidate_gui_case(tmp_path, monkeypatch):
    import queue

    monkeypatch.setattr(grade, "WORK", tmp_path / "work")
    monkeypatch.setattr(grade, "HOMES", tmp_path / "homes")
    (tmp_path / "work").mkdir()
    (tmp_path / "homes").mkdir()

    c = tmp_path / "cases" / "f_gui" / "sample"
    c.mkdir(parents=True)
    (c / "cmd").write_text("true\n")
    (c / "kind").write_text("gui\n")

    seen_env_displays: list[str] = []
    stopped_displays: list[int] = []
    next_disps = iter([501, 502])

    class FakeProc:
        pid = 999999

        def wait(self, timeout=None):
            return 0

    def fake_write_xauth(path, disp, cookie, uid=None):
        path.write_text(f":{disp} {cookie}\n")

    def fake_popen(cmd, env=None, **kw):
        seen_env_displays.append(env["DISPLAY"])
        return FakeProc()

    monkeypatch.setattr(grade, "_next_display", lambda: next(next_disps))
    monkeypatch.setattr(grade, "_write_xauth", fake_write_xauth)
    monkeypatch.setattr(grade, "_start_xvfb", lambda d, af: FakeProc())
    monkeypatch.setattr(grade, "_stop_xvfb", lambda p, d: stopped_displays.append(d))
    monkeypatch.setattr(grade, "chown_tree", lambda *a, **kw: None)
    monkeypatch.setattr(grade.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(grade, "collect", lambda *a, **kw: None)
    monkeypatch.setattr(grade.os, "killpg", lambda *a, **kw: None)

    q: queue.Queue = queue.Queue()
    q.put(0)  # single concurrency slot token
    grade.run_case(c, tmp_path / "tree", tmp_path / "out1", tmp_path / "prog", 10001, 10.0, q, auth_dir=tmp_path)
    grade.run_case(c, tmp_path / "tree", tmp_path / "out2", tmp_path / "prog", 10001, 10.0, q, auth_dir=tmp_path)

    assert seen_env_displays == [":501", ":502"]
    assert stopped_displays == [501, 502]
    assert q.get_nowait() == 0


def test_kill_all_xvfb_waits_for_pgrep(monkeypatch):
    calls: list[list[str]] = []
    pgrep_rcs = iter([0, 0, 1])

    class R:
        def __init__(self, rc):
            self.returncode = rc

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if cmd[0] == "pgrep":
            return R(next(pgrep_rcs))
        return R(0)

    monkeypatch.setattr(grade.subprocess, "run", fake_run)
    monkeypatch.setattr(grade.time, "sleep", lambda s: None)

    grade._kill_all_xvfb(timeout=5.0)
    assert calls[0] == ["pkill", "-KILL", "-x", "Xvfb"]
    assert calls[1:] == [["pgrep", "-x", "Xvfb"]] * 3


def test_gold_c_catches_third_run_flake_without_excusing_wrong_candidate(tmp_path):
    c = tmp_path / "fam" / "c"
    c.mkdir(parents=True)
    out = tmp_path / "out"
    excluded = {"cases": set(), "components": {}}

    def write_run(tag, rc, log, files):
        d = out / tag / "fam__c"
        d.mkdir(parents=True, exist_ok=True)
        (d / "rc").write_text(rc + "\n")
        (d / "log").write_text(log)
        for n, body in files.items():
            p = d / "files" / n
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body)

    # goldA == goldB on out.msh, goldC differs on <log> (ASLR flake) but agrees on out.msh
    write_run("goldA", "0", "order A\n", {"out.msh": "mesh\n"})
    write_run("goldB", "0", "order A\n", {"out.msh": "mesh\n"})
    write_run("goldC", "0", "order B\n", {"out.msh": "mesh\n"})
    write_run("cand", "0", "order B\n", {"out.msh": "mesh\n"})
    r = grade.grade_case(c, out, excluded)
    assert r["status"] == "graded" and r["score"] == 1.0 and r["unstable"] == ["<log>"]

    # Wrong candidate on stable out.msh still fails cleanly
    write_run("cand", "0", "order B\n", {"out.msh": "wrong\n"})
    r2 = grade.grade_case(c, out, excluded)
    assert r2["status"] == "graded" and r2["score"] == 0.0 and r2["failed"] == ["out.msh"]


def test_deleted_and_gmsh_rcs_components_are_graded(tmp_path):
    out = tmp_path / "out"
    for tag in ("goldA", "goldB", "cand"):
        d = out / tag / "f_gui__file_delete"
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "time").write_text("1.0\n")
        (d / "log").write_text("deleted\n")
        (d / "files" / "shot_deleted.png").write_bytes(b"PNG")
    (out / "goldA" / "f_gui__file_delete" / "deleted").write_text("sq.geo\n")
    (out / "goldB" / "f_gui__file_delete" / "deleted").write_text("sq.geo\n")
    c = tmp_path / "cases" / "f_gui" / "file_delete"
    c.mkdir(parents=True)

    # Candidate failed to delete sq.geo -> <deleted> fails!
    r_keep = grade.grade_case(c, out, EMPTY)
    assert r_keep["status"] == "graded" and "<deleted>" in r_keep["failed"] and r_keep["score"] < 1.0

    # Candidate deleted sq.geo -> full credit
    (out / "cand" / "f_gui__file_delete" / "deleted").write_text("sq.geo\n")
    r_del = grade.grade_case(c, out, EMPTY)
    assert r_del["status"] == "graded" and r_del["score"] == 1.0

    # Multi-command gmsh_rcs: earlier command failing is caught even when final rc == 0
    for tag, rcs in (("goldA", "0\n0\n"), ("goldB", "0\n0\n"), ("cand", "1\n0\n")):
        d = out / tag / "fmt__msh_t1"
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "time").write_text("1.0\n")
        (d / "log").write_text("ok\n")
        (d / "gmsh_rcs").write_text(rcs)
        (d / "files" / "out.msh").write_text("mesh\n")
    c2 = tmp_path / "cases" / "fmt" / "msh_t1"
    c2.mkdir(parents=True)
    r_rc = grade.grade_case(c2, out, EMPTY)
    assert r_rc["status"] == "graded" and "<gmsh_rcs>" in r_rc["failed"] and r_rc["score"] < 1.0


def test_grade_case_isolates_candidate_comparison_exceptions(tmp_path, monkeypatch):
    out = tmp_path / "out"
    for tag in ("goldA", "goldB", "cand"):
        run(out, tag, *GOLD)
    c = tmp_path / "cases" / "fam" / "case"
    c.mkdir(parents=True)

    real_same = grade.same_file

    def flaky_same(name, pa, pb):
        if name == "out.msh" and "/cand/" in str(pb):
            raise ValueError("malformed numeric payload")
        return real_same(name, pa, pb)

    monkeypatch.setattr(grade, "same_file", flaky_same)
    r = grade.grade_case(c, out, EMPTY)
    assert r["status"] == "graded" and r["failed"] == ["out.msh"] and abs(r["score"] - 2 / 3) < 1e-12


def test_write_diffs_handles_non_utf8_filenames(tmp_path):
    out = tmp_path / "out"
    for tag in ("goldA", "goldB", "cand"):
        run(out, tag, "0", "ok\n", {"a.txt": "hello\n"})
    bad_name = "bad_\udcff.msh"
    results = [{
        "case": "fam__case", "family": "fam", "status": "graded",
        "rc": ["0", "0", "0"], "failed": [f"extra:{bad_name}"],
    }]
    dst = tmp_path / "diffs.txt"
    grade.write_diffs(results, out, dst)
    text = dst.read_text(encoding="utf-8")
    assert "fam__case" in text and "extra:bad_" in text


def test_phys_remove_and_gui_shots_and_h_digest():
    import importlib.util
    import json
    import sys

    task = Path(__file__).resolve().parents[1]
    gui_dir = task / "tests/verifier/harvest/features/gui"
    # QA-05: phys_remove_curve and phys_remove_surface must select Remove ([58, 128]), not Add ([58, 110])
    for name, expected_sub in (("phys_remove_curve", [108, 164]), ("phys_remove_surface", [108, 182])):
        steps = json.loads((gui_dir / name / "steps.json").read_text())["steps"]
        clicks = [s["click"] for s in steps if "click" in s]
        assert [58, 128] in clicks and [58, 110] not in clicks, (name, clicks)
        assert expected_sub in clicks, (name, clicks)

    # QA-13: every GUI feature session must capture at least one screenshot
    for d in sorted(gui_dir.iterdir()):
        sf = d / "steps.json"
        if sf.is_file():
            steps = json.loads(sf.read_text())["steps"]
            assert any("shot" in st for st in steps), f"{d.name} has no shot step"

    # QA-09: _h.py digest must distinguish shape (transposes) and ordering (permutations)
    fake_gmsh = type(sys)("gmsh")
    old_gmsh = sys.modules.get("gmsh")
    sys.modules["gmsh"] = fake_gmsh
    try:
        spec = importlib.util.spec_from_file_location("_h_test", task / "tests/verifier/harvest/api/_h.py")
        h_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(h_mod)
        arr = [float(k) for k in range(1, 21)]
        perm = list(reversed(arr))
        assert h_mod.dig(arr) != h_mod.dig(perm)
        mat = [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]
        mat_t = [[1.0, 4.0], [2.0, 5.0], [3.0, 6.0]]
        assert h_mod.dig(mat) != h_mod.dig(mat_t)
    finally:
        if old_gmsh is None:
            sys.modules.pop("gmsh", None)
        else:
            sys.modules["gmsh"] = old_gmsh


def test_gui_session_staged_identically_for_gold_and_candidate_and_ctrl_under_0711(tmp_path, monkeypatch):
    import queue

    ctrl_root = tmp_path / "gmsh-ctrl"
    monkeypatch.setattr(grade, "WORK", tmp_path / "work")
    monkeypatch.setattr(grade, "HOMES", tmp_path / "homes")
    monkeypatch.setattr(grade, "CTRL", ctrl_root)
    (tmp_path / "work").mkdir()
    (tmp_path / "homes").mkdir()

    c = tmp_path / "cases" / "f_gui" / "file_open"
    c.mkdir(parents=True)
    (c / "cmd").write_text("python3 gui_session.py steps.json -- $GMSH sq.geo\n")
    (c / "kind").write_text("gui\n")
    (c / "gui_session.py").write_text("# driver\n")
    (c / "steps.json").write_text('{"steps": [{"shot": "s0"}]}\n')
    (c / "sq.geo").write_text("Point(1) = {0,0,0};\n")

    observed: dict[str, dict] = {}
    chowned: list[tuple[Path, int]] = []

    class FakeProc:
        pid = 999999

        def wait(self, timeout=None):
            return 0

    def fake_write_xauth(path, disp, cookie, uid=None):
        path.write_text(f":{disp} {cookie}\n")

    def fake_chown_tree(root, uid, gid=None):
        chowned.append((root, uid))

    def make_popen(tag):
        def fake_popen(cmd, cwd=None, env=None, **kw):
            w_files = sorted(p.name for p in Path(cwd).iterdir())
            shot_dir = Path(cmd[cmd.index("--shot-dir") + 1])
            (shot_dir / "shot_s0.png").write_bytes(b"PNGDATA")
            observed[tag] = {"cmd": cmd, "w_files": w_files, "shot_dir": shot_dir}
            return FakeProc()
        return fake_popen

    monkeypatch.setattr(grade, "_write_xauth", fake_write_xauth)
    monkeypatch.setattr(grade, "_start_xvfb", lambda d, af: FakeProc())
    monkeypatch.setattr(grade, "_stop_xvfb", lambda p, d: None)
    monkeypatch.setattr(grade, "chown_tree", fake_chown_tree)
    monkeypatch.setattr(grade.os, "chown", lambda *a, **kw: None)
    monkeypatch.setattr(grade.os, "killpg", lambda *a, **kw: None)

    # 1. Gold run (uid=None)
    monkeypatch.setattr(grade.subprocess, "Popen", make_popen("gold"))
    q: queue.Queue = queue.Queue()
    q.put(110)
    grade.run_case(c, tmp_path / "tree", tmp_path / "out_gold", tmp_path / "prog", None, 10.0, q, auth_dir=tmp_path)

    # 2. Candidate isolated_gui run (uid=10001, root)
    monkeypatch.setattr(grade.os, "geteuid", lambda: 0)
    monkeypatch.setattr(grade.subprocess, "Popen", make_popen("cand"))
    q2: queue.Queue = queue.Queue()
    q2.put(0)
    grade.run_case(c, tmp_path / "tree", tmp_path / "out_cand", tmp_path / "prog", 10001, 10.0, q2, auth_dir=tmp_path)

    # Both gold and candidate see identical file lists in w (no gui_session.py or steps.json)
    assert observed["gold"]["w_files"] == ["sq.geo"]
    assert observed["cand"]["w_files"] == ["sq.geo"]
    assert str(c / "gui_session.py") in observed["gold"]["cmd"]
    assert str(c / "gui_session.py") in observed["cand"]["cmd"]
    # Candidate ctrl_dir was staged under 0711 CTRL (NOT under 0700 out_cand) and cleaned up afterwards
    cand_shot_dir = observed["cand"]["shot_dir"]
    assert cand_shot_dir.is_relative_to(ctrl_root)
    assert (ctrl_root.stat().st_mode & 0o777) == 0o711
    assert not cand_shot_dir.parent.exists()
    assert any(p == cand_shot_dir.parent and u == grade.INSPECT_UID for p, u in chowned)
    # Screenshots copied into dst/files on both sides
    assert (tmp_path / "out_gold" / "f_gui__file_open" / "files" / "shot_s0.png").read_bytes() == b"PNGDATA"
    assert (tmp_path / "out_cand" / "f_gui__file_open" / "files" / "shot_s0.png").read_bytes() == b"PNGDATA"


def test_gui_session_driver_env_uses_driver_home_and_root_cwd(tmp_path):
    import json
    import os
    import shutil
    import subprocess
    import sys
    import tempfile

    task = Path(__file__).resolve().parents[1]
    drv = task / "tests/verifier/harvest/gui_session.py"
    # When pytest runs as root (e.g. inside Docker preflight), pytest's tmp_path parent
    # (/tmp/pytest-of-root) is 0700 root:root, so the unprivileged --driver-uid (10002)
    # cannot traverse it to execute fake xdotool/import or write shots. Use a dedicated
    # 0755 scratch root under /tmp when running as root and clean it up in finally.
    is_root = os.geteuid() == 0
    root_dir = Path(tempfile.mkdtemp(prefix="gmsh-drv-test_", dir="/tmp")) if is_root else tmp_path
    try:
        if is_root:
            os.chmod(root_dir, 0o755)
        fake_bin = root_dir / "bin"
        fake_bin.mkdir(mode=0o755)
        log_file = root_dir / "driver_calls.jsonl"
        log_file.write_text("")
        os.chmod(log_file, 0o666)
        (fake_bin / "xdotool").write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            f"with open({str(log_file)!r}, 'a') as f:\n"
            "    f.write(json.dumps({'tool': 'xdotool', 'args': sys.argv[1:], 'cwd': os.getcwd(), "
            "'home': os.environ.get('HOME'), 'tmp': os.environ.get('TMPDIR'), 'xauth': os.environ.get('XAUTHORITY')}) + '\\n')\n"
            "if sys.argv[1] == 'search':\n"
            "    print('12345')\n"
            "elif sys.argv[1] == 'getwindowgeometry':\n"
            "    print('WIDTH=800\\nHEIGHT=600')\n"
        )
        (fake_bin / "import").write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            f"with open({str(log_file)!r}, 'a') as f:\n"
            "    f.write(json.dumps({'tool': 'import', 'args': sys.argv[1:], 'cwd': os.getcwd(), "
            "'home': os.environ.get('HOME'), 'tmp': os.environ.get('TMPDIR'), 'xauth': os.environ.get('XAUTHORITY')}) + '\\n')\n"
            "Path(sys.argv[-1]).write_bytes(b'PNG')\n"
        )
        os.chmod(fake_bin / "xdotool", 0o755)
        os.chmod(fake_bin / "import", 0o755)

        ctrl_dir = root_dir / "ctrl"
        shot_dir = ctrl_dir / "shots"
        shot_dir.mkdir(parents=True)
        ctrl_xauth = ctrl_dir / "ctrl.xauth"
        ctrl_xauth.write_text("cookie")
        if is_root:
            os.chown(ctrl_dir, 10002, 10002)
            os.chown(shot_dir, 10002, 10002)
            os.chown(ctrl_xauth, 10002, 10002)
            os.chmod(ctrl_dir, 0o755)
            os.chmod(shot_dir, 0o755)
            os.chmod(ctrl_xauth, 0o600)
        steps = root_dir / "steps.json"
        steps.write_text(json.dumps({"settle": 0.0, "steps": [{"shot": "ok"}]}))
        work = root_dir / "work"
        work.mkdir(mode=0o755)
        cand_home = root_dir / "cand_home"
        cand_home.mkdir(mode=0o755)
        env = dict(os.environ)
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '/usr/bin:/bin')}"
        env["HOME"] = str(cand_home)
        env["TMPDIR"] = str(cand_home)
        env["XAUTHORITY"] = str(cand_home / ".Xauthority")

        r = subprocess.run(
            [
                sys.executable, "-I", str(drv),
                "--driver-uid", "10002",
                "--shot-dir", str(shot_dir),
                "--ctrl-xauth", str(ctrl_xauth),
                str(steps), "--", sys.executable, "-c", "import time; time.sleep(1.5)",
            ],
            cwd=work, env=env, capture_output=True, text=True, timeout=15,
        )
        assert r.returncode == 0, r.stdout + r.stderr
        assert (shot_dir / "shot_ok.png").read_bytes() == b"PNG"
        calls = [json.loads(ln) for ln in log_file.read_text().splitlines()]
        assert any(c["tool"] == "xdotool" for c in calls)
        assert any(c["tool"] == "import" for c in calls)
        expected_dhome = str((ctrl_dir / "home").resolve())
        for c in calls:
            assert c["cwd"] == "/"
            assert Path(c["home"]).resolve() == Path(expected_dhome)
            assert Path(c["tmp"]).resolve() == Path(expected_dhome)
            assert c["xauth"] == str(ctrl_xauth)
    finally:
        if is_root:
            shutil.rmtree(root_dir, ignore_errors=True)


def test_harvest_scripts_and_tests_in_sync_and_excluded_json_valid():
    import json

    task = Path(__file__).resolve().parents[1]
    src_h = task / "scripts/harvest"
    dst_h = task / "tests/verifier/harvest"
    for rel in ("gen_cases.py", "gui_session.py", "api/_h.py"):
        assert (src_h / rel).read_bytes() == (dst_h / rel).read_bytes(), f"{rel} out of sync"
    master_drv = (dst_h / "gui_session.py").read_bytes()
    for copy in (dst_h / "features").rglob("gui_session.py"):
        assert copy.read_bytes() == master_drv, f"stale gui_session.py in {copy}"
        rel = copy.relative_to(dst_h)
        assert (src_h / rel).read_bytes() == master_drv, f"stale scripts/harvest copy {rel}"

    excl = json.loads((task / "tests/verifier/data/excluded.json").read_text())
    comps = excl["components"]
    assert "shot_end.png" in comps["f_gui__mesh_highorder_generate"]
    assert "shot_w11.png" in comps["guix__dlg_viewopts_t5_0"]
    assert "shot_w23.png" in comps["guix__dlg_visibility_v1_1"]


def test_gui_log_gate_rejects_blank_window_with_matching_gmsh_log_and_driver_json(tmp_path):
    """QA-07: redirected gmsh.log and driver echoed action JSON never bypass the file gate."""
    driver_log = (
        'window found\n'
        'geometry 800 650\n'
        '0 {"click": [34, 56]}\n'
        '1 {"shot": "mesh"}\n'
        '2 {"key": "ctrl+shift+s"}\n'
        'gmsh rc 0\n'
        'teardown clean\n'
    )
    gmsh_log = "Info : Done meshing 3D (Wall 0.1s)\n"
    out = tmp_path / "out"
    for tag in ("goldA", "goldB"):
        d = out / tag / "f_gui__geo_add_box"
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "time").write_text("1.0\n")
        (d / "log").write_text(driver_log)
        (d / "files" / "gmsh.log").write_text(gmsh_log)
        (d / "files" / "shot_mesh.png").write_bytes(b"GOLD_PNG")
        (d / "files" / "model.msh").write_text("GOLD_MSH\n")

    c = tmp_path / "cases" / "f_gui" / "geo_add_box"
    c.mkdir(parents=True)
    (c / "cmd").write_text(
        'python3 gui_session.py steps.json -- bash -c \'exec $GMSH model.geo > gmsh.log 2>&1\'\n'
    )

    # 1. Blank/wrong screenshot + missing mesh + matching driver log and gmsh.log -> MUST score 0.0
    cand = out / "cand" / "f_gui__geo_add_box"
    (cand / "files").mkdir(parents=True)
    (cand / "rc").write_text("0\n")
    (cand / "time").write_text("1.0\n")
    (cand / "log").write_text(driver_log)
    (cand / "files" / "gmsh.log").write_text(gmsh_log)
    (cand / "files" / "shot_mesh.png").write_bytes(b"BLANK_PNG")
    r_blank = grade.grade_case(c, out, EMPTY)
    assert r_blank["status"] == "graded"
    assert r_blank["score"] == 0.0
    assert r_blank["components"] == 3  # gmsh.log, model.msh, shot_mesh.png (driver <log> not scored)
    assert set(r_blank["failed"]) == {"model.msh", "shot_mesh.png"}

    # 2. Matching screenshot + matching gmsh.log + missing mesh -> 2/3 (NOT 3/4 inflated by driver log)
    (cand / "files" / "shot_mesh.png").write_bytes(b"GOLD_PNG")
    r_partial = grade.grade_case(c, out, EMPTY)
    assert r_partial["status"] == "graded"
    assert r_partial["components"] == 3
    assert r_partial["failed"] == ["model.msh"]
    assert abs(r_partial["score"] - 2 / 3) < 1e-12

    # 3. Oracle parity: all outputs match -> 1.0
    (cand / "files" / "model.msh").write_text("GOLD_MSH\n")
    r_oracle = grade.grade_case(c, out, EMPTY)
    assert r_oracle["status"] == "graded" and r_oracle["score"] == 1.0 and r_oracle["failed"] == []

    # 4. If all substantive outputs are excluded leaving only gmsh.log (+ driver <log>) -> no-output
    ex_all = {
        "cases": set(),
        "components": {"f_gui__geo_add_box": ["shot_mesh.png", "model.msh"]},
        "layout_components": {},
    }
    r_no_out = grade.grade_case(c, out, ex_all)
    assert r_no_out["status"] == "no-output"


def test_gui_session_premature_exit_before_post_shot_action_and_teardown_marking(tmp_path):
    """QA-08: early exit before post-shot actions fails (rc=5), expected ctrl+q passes,
    and forced SIGTERM/SIGKILL teardowns are marked distinctly (SIGKILL fails with rc=6)."""
    import json
    import os
    import subprocess
    import sys

    task = Path(__file__).resolve().parents[1]
    drv = task / "tests/verifier/harvest/gui_session.py"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    quit_flag = tmp_path / "quit_seen.flag"
    (fake_bin / "xdotool").write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "if sys.argv[1] == 'search':\n"
        "    print('12345')\n"
        "elif sys.argv[1] == 'getwindowgeometry':\n"
        "    print('WIDTH=800\\nHEIGHT=600')\n"
        "elif sys.argv[1] == 'key' and 'ctrl+q' in sys.argv[2:]:\n"
        f"    pathlib.Path({str(quit_flag)!r}).write_text('quit')\n"
    )
    (fake_bin / "import").write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        "Path(sys.argv[-1]).write_bytes(b'PNG')\n"
    )
    os.chmod(fake_bin / "xdotool", 0o755)
    os.chmod(fake_bin / "import", 0o755)
    env = dict(os.environ)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '/usr/bin:/bin')}"

    # 1. Premature clean exit right after final screenshot, BEFORE post-shot ctrl+shift+s save -> rc=5
    # Synchronize deterministically on shot_mesh.png creation so emulation/CPU speed never races.
    shot_dir1 = tmp_path / "shots1"
    shot_dir1.mkdir()
    dlog1 = tmp_path / "driver1.log"
    steps1 = tmp_path / "steps1.json"
    steps1.write_text(json.dumps({
        "settle": 0.0,
        "steps": [
            {"shot": "mesh"},
            {"click": [400, 13]},
            {"key": "ctrl+shift+s"},
            {"wait": 0.1},
        ],
    }))
    shot1_path = shot_dir1 / "shot_mesh.png"
    r1 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir1),
            "--driver-log", str(dlog1),
            str(steps1), "--", sys.executable, "-c",
            f"import pathlib, time; p = pathlib.Path({str(shot1_path)!r}); "
            "dl = time.monotonic() + 10.0\n"
            "while not p.is_file() and time.monotonic() < dl:\n"
            "    time.sleep(0.02)\n",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15,
    )
    assert r1.returncode == 5, r1.stdout + r1.stderr + dlog1.read_text()
    assert r1.stdout == ""  # driver bookkeeping went to --driver-log, not <log>
    t1 = dlog1.read_text()
    assert "early_exit 5" in t1 and "gmsh exited rc=0" in t1

    # 2. Expected ctrl+q exit during steps -> rc=0 (child exits deterministically upon ctrl+q)
    shot_dir2 = tmp_path / "shots2"
    shot_dir2.mkdir()
    dlog2 = tmp_path / "driver2.log"
    steps2 = tmp_path / "steps2.json"
    steps2.write_text(json.dumps({
        "settle": 0.0,
        "steps": [
            {"shot": "before"},
            {"key": "ctrl+q"},
            {"wait": 0.1},
            {"shot": "after"},
        ],
    }))
    r2 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir2),
            "--driver-log", str(dlog2),
            str(steps2), "--", sys.executable, "-c",
            f"import pathlib, time; p = pathlib.Path({str(quit_flag)!r}); "
            "dl = time.monotonic() + 10.0\n"
            "while not p.is_file() and time.monotonic() < dl:\n"
            "    time.sleep(0.02)\n",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15,
    )
    assert r2.returncode == 0, dlog2.read_text()
    assert "early_exit" not in dlog2.read_text()

    # 3. Forced SIGTERM teardown is distinctly marked in driver log
    shot_dir3 = tmp_path / "shots3"
    shot_dir3.mkdir()
    dlog3 = tmp_path / "driver3.log"
    steps3 = tmp_path / "steps3.json"
    steps3.write_text(json.dumps({"settle": 0.0, "steps": [{"shot": "ok"}]}))
    r3 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir3),
            "--driver-log", str(dlog3),
            str(steps3), "--", sys.executable, "-c", "import time; time.sleep(30)",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15,
    )
    assert r3.returncode == 0, dlog3.read_text()
    assert "teardown forced_sigterm" in dlog3.read_text()

    # 4. Wedged process ignoring SIGTERM requires SIGKILL -> marked forced_sigkill and fails (rc=6)
    shot_dir4 = tmp_path / "shots4"
    shot_dir4.mkdir()
    dlog4 = tmp_path / "driver4.log"
    r4 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir4),
            "--driver-log", str(dlog4),
            str(steps3), "--", sys.executable, "-c",
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20,
    )
    assert r4.returncode == 6, dlog4.read_text()
    assert "teardown forced_sigkill" in dlog4.read_text()

    # 5. Child exiting with nonzero error (rc=3) or crashing with SIGSEGV after SIGTERM MUST fail
    shot_dir5 = tmp_path / "shots5"
    shot_dir5.mkdir()
    dlog5 = tmp_path / "driver5.log"
    r5 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir5),
            "--driver-log", str(dlog5),
            str(steps3), "--", sys.executable, "-c",
            "import signal, sys, time; signal.signal(signal.SIGTERM, lambda *a: sys.exit(3)); time.sleep(30)",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15,
    )
    assert r5.returncode == 3, dlog5.read_text()
    assert "teardown forced_sigterm" in dlog5.read_text()

    shot_dir6 = tmp_path / "shots6"
    shot_dir6.mkdir()
    dlog6 = tmp_path / "driver6.log"
    r6 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir6),
            "--driver-log", str(dlog6),
            str(steps3), "--", sys.executable, "-c",
            "import os, signal, time; "
            "signal.signal(signal.SIGTERM, lambda *a: (signal.signal(signal.SIGSEGV, signal.SIG_DFL), os.kill(os.getpid(), signal.SIGSEGV))); "
            "time.sleep(30)",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15,
    )
    assert r6.returncode == 139, dlog6.read_text()
    assert "teardown forced_sigterm" in dlog6.read_text()


def test_guix_key_only_shot_before_returns_no_output_and_excluded_cases_clean(tmp_path):
    """QA-07: guix__key_* cases whose post-action shot_after.png is excluded never grade on
    shot_before.png alone, and no-op -nopopup GUI scripts are excluded."""
    import json

    task = Path(__file__).resolve().parents[1]
    excl = json.loads((task / "tests/verifier/data/excluded.json").read_text())
    cases_set = set(excl["cases"])
    comps_map = excl["components"]

    # 1. No-op -nopopup GUI-only API scripts are excluded in both excluded.json and gen_cases.py
    assert "api__examples__api__gui.py" in cases_set
    assert "api__examples__api__split_window.py" in cases_set
    gen_src = (task / "scripts/harvest/gen_cases.py").read_text()
    assert "examples/api/gui.py" in gen_src and "examples/api/split_window.py" in gen_src

    # 2. All 15 guix__key_* shortcut cases with unstable shot_after.png are case-excluded, not shot_after-only
    for kcase in (
        "guix__key_ctrl+e_t5", "guix__key_ctrl+e_v1", "guix__key_ctrl+i_t5",
        "guix__key_ctrl+l_t5", "guix__key_ctrl+l_v1", "guix__key_ctrl+n_t5",
        "guix__key_ctrl+n_v1", "guix__key_ctrl+o_t5", "guix__key_ctrl+o_v1",
        "guix__key_ctrl+r_t5", "guix__key_ctrl+r_v1", "guix__key_shift+ctrl+h_t5",
        "guix__key_shift+ctrl+h_v1", "guix__key_shift+ctrl+o_t5", "guix__key_shift+ctrl+o_v1",
    ):
        assert kcase in cases_set, f"{kcase} must be case-excluded"
        assert kcase not in comps_map, f"{kcase} should not remain in components"

    # 3. Guard in grade_case: even if a guix__key_* case only has shot_before.png left -> no-output
    out = tmp_path / "out"
    for tag in ("goldA", "goldB", "cand"):
        d = out / tag / "guix__key_ctrl+o_v1"
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "time").write_text("1.0\n")
        (d / "log").write_text("window found\n")
        (d / "files" / "shot_before.png").write_bytes(b"BEFORE_PNG")
        (d / "files" / "shot_after.png").write_bytes(b"AFTER_CAND" if tag == "cand" else b"AFTER_GOLD")

    c = tmp_path / "cases" / "guix" / "key_ctrl+o_v1"
    c.mkdir(parents=True)
    (c / "cmd").write_text("python3 gui_session.py steps.json -- $GMSH t1.geo view1.pos\n")

    excl_only_after = {"cases": set(), "components": {"guix__key_ctrl+o_v1": ["shot_after.png"]}, "layout_components": {}}
    r = grade.grade_case(c, out, excl_only_after)
    assert r["status"] == "no-output"


def test_qa04_gui_session_negative_coords_use_double_dash_and_fail_on_xdo_error(tmp_path):
    """QA-04: gui_session.py passes '--' before negative coordinates so xdotool never parses
    them as options, and fails cleanly (rc=7) if a required xdotool action fails."""
    import json
    import os
    import subprocess
    import sys

    task = Path(__file__).resolve().parents[1]
    drv = task / "tests/verifier/harvest/gui_session.py"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    calls_log = tmp_path / "xdo_calls.jsonl"
    (fake_bin / "xdotool").write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        f"with open({str(calls_log)!r}, 'a') as f:\n"
        "    f.write(json.dumps(args) + '\\n')\n"
        "if args[0] == 'search':\n"
        "    print('12345')\n"
        "elif args[0] == 'getwindowgeometry':\n"
        "    print('WIDTH=800\\nHEIGHT=650')\n"
        "elif args[0] == 'mousemove':\n"
        "    # Reject negative coordinate without preceding '--' just like real xdotool!\n"
        "    seen_sep = False\n"
        "    for a in args[1:]:\n"
        "        if a == '--':\n"
        "            seen_sep = True\n"
        "        elif not seen_sep and a.startswith('-') and a[1:].isdigit():\n"
        "            sys.exit(1)\n"
        "elif args[0] == 'click' and '99' in args:\n"
        "    sys.exit(1)\n"
    )
    os.chmod(fake_bin / "xdotool", 0o755)
    env = dict(os.environ)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '/usr/bin:/bin')}"

    steps_neg = tmp_path / "steps_neg.json"
    steps_neg.write_text(json.dumps({
        "settle": 0.0,
        "steps": [
            {"click": [-34, 283]},
            {"drag": [-10, 100, -5, 120]},
            {"scroll": [-1, 571], "dir": "up", "n": 1},
            {"type": "-option"},
        ],
    }))
    r_ok = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            str(steps_neg), "--", sys.executable, "-c", "import time; time.sleep(30)",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20,
    )
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    xdo_calls = [json.loads(ln) for ln in calls_log.read_text().splitlines()]
    mm_calls = [c for c in xdo_calls if c and c[0] == "mousemove"]
    assert mm_calls and all("--" in c for c in mm_calls), mm_calls

    # Failed required xdotool input action stops and returns rc=7 (never silently passes with rc=0)
    steps_fail = tmp_path / "steps_fail.json"
    steps_fail.write_text(json.dumps({"settle": 0.0, "steps": [{"click": [10, 10], "button": 99}]}))
    r_fail = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            str(steps_fail), "--", sys.executable, "-c", "import time; time.sleep(30)",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20,
    )
    assert r_fail.returncode == 7, r_fail.stdout + r_fail.stderr


def test_grade_all_cases_completes_past_batch_boundary_without_hanging(tmp_path):
    """Regression: >128 cases must complete across recycled worker batches (no Python 3.13 hang)."""
    out = tmp_path / "out"
    cases_dir = tmp_path / "cases" / "fam"
    todo = []
    for idx in range(150):
        c = cases_dir / f"c{idx:03d}"
        c.mkdir(parents=True)
        todo.append(c)
        for tag in ("goldA", "goldB", "cand"):
            d = out / tag / f"fam__c{idx:03d}"
            (d / "files").mkdir(parents=True)
            (d / "rc").write_text("0\n")
            (d / "time").write_text("0.1\n")
            (d / "log").write_text("Info : ok\n")
    results = grade._grade_all_cases(todo, out, EMPTY, jobs=4)
    assert len(results) == 150
    assert [r["case"] for r in results] == [f"fam__c{idx:03d}" for idx in range(150)]
    assert all(r["status"] == "graded" and r["score"] == 1.0 for r in results)






