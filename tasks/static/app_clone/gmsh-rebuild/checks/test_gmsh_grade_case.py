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
    for rel in (
        "gen_cases.py",
        "gui_session.py",
        "api/_h.py",
        "api/api_mesh_queries.py",
        "features/numeric/api_mesh_edit/api_mesh_edit.py",
    ):
        assert (src_h / rel).read_bytes() == (dst_h / rel).read_bytes(), f"{rel} out of sync"
    assert (
        src_h / "features/numeric/_gen/numsrc/api_mesh_edit.py"
    ).read_bytes() == (dst_h / "features/numeric/api_mesh_edit/api_mesh_edit.py").read_bytes()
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
    """QA-08 + teardown resilience: early exit before post-shot actions fails (rc=5),
    mid-step crashes fail with crash rc, expected ctrl+q passes, completed-case forced
    SIGTERM/SIGKILL teardowns are marked distinctly and kill the child process group without
    flaking rc, and transient xdotool errors retry once before failing with rc=7."""
    import json
    import os
    import subprocess
    import sys
    import time

    task = Path(__file__).resolve().parents[1]
    drv = task / "tests/verifier/harvest/gui_session.py"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    quit_flag = tmp_path / "quit_seen.flag"
    flake_flag = tmp_path / "xdo_flaked_once.flag"
    (fake_bin / "xdotool").write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        "if sys.argv[1] == 'search':\n"
        "    print('12345')\n"
        "elif sys.argv[1] == 'getwindowgeometry':\n"
        "    print('WIDTH=800\\nHEIGHT=600')\n"
        "elif sys.argv[1] == 'key' and 'ctrl+q' in sys.argv[2:]:\n"
        f"    pathlib.Path({str(quit_flag)!r}).write_text('quit')\n"
        "elif sys.argv[1] == 'key' and 'F12' in sys.argv[2:]:\n"
        f"    fl = pathlib.Path({str(flake_flag)!r})\n"
        "    if not fl.exists():\n"
        "        fl.write_text('1')\n"
        "        sys.exit(1)\n"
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
    assert r1.stdout == ""
    t1 = dlog1.read_text()
    assert "early_exit 5" in t1 and "gmsh exited rc=0" in t1

    # 2. Expected ctrl+q exit during steps -> rc=0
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

    # 3. Forced SIGTERM teardown after completed steps -> rc=0 and marked forced_sigterm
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

    # 4. Forced SIGKILL teardown after completed steps -> kills whole process group (incl. grandchild),
    # marks forced_sigkill in driver log, and exits 0 (no live-drop rc flake on completed GUI cases)
    shot_dir4 = tmp_path / "shots4"
    shot_dir4.mkdir()
    dlog4 = tmp_path / "driver4.log"
    grandchild_pid_file = tmp_path / "grandchild.pid"
    r4 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir4),
            "--driver-log", str(dlog4),
            str(steps3), "--", sys.executable, "-c",
            "import pathlib, signal, subprocess, sys, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "gc = subprocess.Popen([sys.executable, '-c', "
            "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)']); "
            f"pathlib.Path({str(grandchild_pid_file)!r}).write_text(str(gc.pid)); "
            "time.sleep(30)",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20,
    )
    assert r4.returncode == 0, dlog4.read_text()
    assert "teardown forced_sigkill" in dlog4.read_text()
    gc_pid = int(grandchild_pid_file.read_text().strip())
    # Give the kernel a brief moment to reap the SIGKILLed grandchild
    alive = True
    for _ in range(20):
        try:
            os.kill(gc_pid, 0)
            time.sleep(0.05)
        except ProcessLookupError:
            alive = False
            break
    assert not alive, f"grandchild pid {gc_pid} survived process-group SIGKILL"

    # 5. Mid-step nonzero crash STILL strictly fails with child's rc (not masked by teardown)
    shot_dir5 = tmp_path / "shots5"
    shot_dir5.mkdir()
    dlog5 = tmp_path / "driver5.log"
    shot5_path = shot_dir5 / "shot_mesh.png"
    r5 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir5),
            "--driver-log", str(dlog5),
            str(steps1), "--", sys.executable, "-c",
            f"import pathlib, sys, time; p = pathlib.Path({str(shot5_path)!r}); "
            "dl = time.monotonic() + 10.0\n"
            "while not p.is_file() and time.monotonic() < dl:\n"
            "    time.sleep(0.02)\n"
            "sys.exit(9)\n",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15,
    )
    assert r5.returncode == 9, dlog5.read_text()
    assert "early_exit 9" in dlog5.read_text()

    # 6. Clean teardown with nonzero exit rc STILL fails (only forced teardown ignores signal rc)
    shot_dir6 = tmp_path / "shots6"
    shot_dir6.mkdir()
    dlog6 = tmp_path / "driver6.log"
    quit_flag.unlink(missing_ok=True)
    r6 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir6),
            "--driver-log", str(dlog6),
            str(steps3), "--", sys.executable, "-c",
            f"import pathlib, sys, time; p = pathlib.Path({str(quit_flag)!r}); "
            "dl = time.monotonic() + 10.0\n"
            "while not p.is_file() and time.monotonic() < dl:\n"
            "    time.sleep(0.02)\n"
            "sys.exit(42)\n",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15,
    )
    assert r6.returncode == 42, dlog6.read_text()
    assert "teardown clean" in dlog6.read_text()

    # 7. Transient single-shot xdotool hiccup retries once after 0.2s and succeeds cleanly
    shot_dir7 = tmp_path / "shots7"
    shot_dir7.mkdir()
    dlog7 = tmp_path / "driver7.log"
    steps7 = tmp_path / "steps7.json"
    steps7.write_text(json.dumps({"settle": 0.0, "steps": [{"key": "F12"}, {"shot": "ok"}]}))
    r7 = subprocess.run(
        [
            sys.executable, "-I", str(drv),
            "--shot-dir", str(shot_dir7),
            "--driver-log", str(dlog7),
            str(steps7), "--", sys.executable, "-c", "import time; time.sleep(30)",
        ],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15,
    )
    assert r7.returncode == 0, dlog7.read_text()
    assert flake_flag.exists()
    assert "xdotool err" not in dlog7.read_text()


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


def test_api_mesh_queries_tag_invariant_and_detects_broken_invariants(tmp_path):
    """Blocker 3: api_mesh_queries.py produces identical stdout when unstructured interior node/element
    tags are permuted/offset, while keeping exact digests on FIXED_DISCRETE_MESH and catching violations."""
    import os
    import subprocess
    import sys

    task = Path(__file__).resolve().parents[1]
    script = task / "tests/verifier/harvest/api/api_mesh_queries.py"
    api_dir = task / "tests/verifier/harvest/api"
    mock_dir = tmp_path / "mock_gmsh"
    mock_dir.mkdir()

    # Lightweight self-consistent mock gmsh module controlled via MOCK_MODE env var
    (mock_dir / "gmsh.py").write_text(
        "import os\n"
        "MODE = os.environ.get('MOCK_MODE', 'base')\n"
        "_PROPS = {\n"
        "    2: ('Triangle 3', 2, 1, 3, [0.0, 0.0, 1.0, 0.0, 0.0, 1.0], 3),\n"
        "    4: ('Tetrahedron 4', 3, 1, 4, [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0], 4),\n"
        "}\n"
        "class _State:\n"
        "    def __init__(self):\n"
        "        self.reset()\n"
        "    def reset(self):\n"
        "        self.fname = ''\n"
        "        self.dim = 2\n"
        "        self.fixed = False\n"
        "        self.nodes = {}       # tag -> (x, y, z, edim, etag)\n"
        "        self.elems = {}       # tag -> (etype, [n...], edim, etag)\n"
        "        self.nb_part = 0\n"
        "        self.order = 1\n"
        "        self.extra_ents = []\n"
        "        self.discrete_ents = []\n"
        "S = _State()\n"
        "def initialize(argv=None): pass\n"
        "def finalize(): pass\n"
        "def clear(): S.reset()\n"
        "def open(fname):\n"
        "    S.fname = fname\n"
        "    S.dim = 2 if fname == 't1.geo' else 3\n"
        "class option:\n"
        "    @staticmethod\n"
        "    def setNumber(k, v): pass\n"
        "class _Mesh:\n"
        "    def generate(self, dim):\n"
        "        S.dim = dim\n"
        "        S.nodes.clear(); S.elems.clear(); S.nb_part = 0; S.order = 1; S.extra_ents = []\n"
        "        shift = 5.0 if MODE == 'bad_bbox' else 0.0\n"
        "        if dim == 2:\n"
        "            pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0), (0.5 + shift, 0.5, 0.0)]\n"
        "            ntags = [1, 2, 3, 4, 105] if MODE == 'permuted' else [1, 2, 3, 4, 5]\n"
        "            for t, p in zip(ntags, pts):\n"
        "                S.nodes[t] = (*p, 2, 1)\n"
        "            a, b, c, d, m = ntags\n"
        "            etags = [201, 202, 203, 204] if MODE == 'permuted' else [1, 2, 3, 4]\n"
        "            tris = [[a, b, m], [b, c, m], [c, d, m], [d, a, m]]\n"
        "            for etag, ns in zip(etags, tris):\n"
        "                S.elems[etag] = (2, ns, 2, 1)\n"
        "        else:\n"
        "            pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (0.25 + shift, 0.25, 0.25)]\n"
        "            ntags = [1, 2, 3, 4, 105] if MODE == 'permuted' else [1, 2, 3, 4, 5]\n"
        "            for t, p in zip(ntags, pts):\n"
        "                S.nodes[t] = (*p, 3, 1)\n"
        "            a, b, c, d, m = ntags\n"
        "            etags = [301, 302, 303, 304] if MODE == 'permuted' else [1, 2, 3, 4]\n"
        "            tets = [[a, b, c, m], [a, b, m, d], [b, c, m, d], [c, a, m, d]]\n"
        "            for etag, ns in zip(etags, tets):\n"
        "                S.elems[etag] = (4, ns, 3, 1)\n"
        "    def addNodes(self, dim, tag, nodeTags, coords):\n"
        "        for i, t in enumerate(nodeTags):\n"
        "            S.nodes[int(t)] = (float(coords[3*i]), float(coords[3*i+1]), float(coords[3*i+2]), dim, tag)\n"
        "    def addElements(self, dim, tag, etypes, etags_l, enodes_l):\n"
        "        for et, ets, ens in zip(etypes, etags_l, enodes_l):\n"
        "            n_per = _PROPS[et][3]\n"
        "            for k, etag in enumerate(ets):\n"
        "                S.elems[int(etag)] = (int(et), [int(x) for x in ens[k*n_per:(k+1)*n_per]], dim, tag)\n"
        "    def getNodes(self, dim=-1, tag=-1, includeBoundary=False, returnParametricCoord=True):\n"
        "        tags, coords = [], []\n"
        "        for t, (x, y, z, d, tg) in S.nodes.items():\n"
        "            if (dim < 0 or d == dim) and (tag < 0 or tg == tag):\n"
        "                tags.append(t); coords.extend([x, y, z])\n"
        "        return tags, coords, []\n"
        "    def getElements(self, dim=-1, tag=-1):\n"
        "        by_t = {}\n"
        "        for etag, (et, ns, d, tg) in S.elems.items():\n"
        "            if (dim < 0 or d == dim) and (tag < 0 or tg == tag):\n"
        "                by_t.setdefault(et, ([], []))\n"
        "                by_t[et][0].append(etag); by_t[et][1].extend(ns)\n"
        "        ets = sorted(by_t)\n"
        "        return ets, [by_t[e][0] for e in ets], [by_t[e][1] for e in ets]\n"
        "    def getMaxNodeTag(self):\n"
        "        if MODE == 'bad_max_node' and not S.fixed:\n"
        "            return 999999\n"
        "        if MODE == 'bad_fixed' and S.fixed:\n"
        "            return 999999\n"
        "        return max(S.nodes) if S.nodes else 0\n"
        "    def getMaxElementTag(self):\n"
        "        return max(S.elems) if S.elems else 0\n"
        "    def getNodesForPhysicalGroup(self, dim, tag):\n"
        "        nt, nc, _ = self.getNodes(dim, tag)\n"
        "        return nt, nc\n"
        "    def getElementTypes(self):\n"
        "        return sorted({v[0] for v in S.elems.values()})\n"
        "    def getElementProperties(self, et): return _PROPS[et]\n"
        "    def getElementsByType(self, et):\n"
        "        ets, ens = [], []\n"
        "        for etag, (t, ns, _, _) in S.elems.items():\n"
        "            if t == et:\n"
        "                ets.append(etag); ens.extend(ns)\n"
        "        return ets, ens\n"
        "    def getNodesByElementType(self, et):\n"
        "        _, ens = self.getElementsByType(et)\n"
        "        coords = []\n"
        "        for n in ens:\n"
        "            coords.extend(S.nodes[n][:3])\n"
        "        return ens, coords, []\n"
        "    def getBarycenters(self, et, tag=-1, fast=False, primary=True):\n"
        "        ets, ens = self.getElementsByType(et)\n"
        "        n_per = _PROPS[et][3]\n"
        "        out = []\n"
        "        for k in range(len(ets)):\n"
        "            ns = ens[k*n_per:(k+1)*n_per]\n"
        "            for j in range(3):\n"
        "                out.append(sum(S.nodes[n][j] for n in ns) / n_per)\n"
        "        return out\n"
        "    def getElementEdgeNodes(self, et):\n"
        "        ets, ens = self.getElementsByType(et)\n"
        "        n_per = _PROPS[et][3]\n"
        "        out = []\n"
        "        for k in range(len(ets)):\n"
        "            ns = ens[k*n_per:(k+1)*n_per]\n"
        "            out.extend([ns[0], ns[1]])\n"
        "        return out\n"
        "    def getElementFaceNodes(self, et, ft):\n"
        "        ets, ens = self.getElementsByType(et)\n"
        "        if ft != 3: return []\n"
        "        n_per = _PROPS[et][3]\n"
        "        out = []\n"
        "        for k in range(len(ets)):\n"
        "            ns = ens[k*n_per:(k+1)*n_per]\n"
        "            out.extend(ns[:3])\n"
        "        return out\n"
        "    def getIntegrationPoints(self, et, rule): return [0.25, 0.25, 0.25], [1.0]\n"
        "    def getJacobians(self, et, ip):\n"
        "        ets, _ = self.getElementsByType(et)\n"
        "        n = len(ets)\n"
        "        return [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0] * n, [1.0] * n, [0.25, 0.25, 0.25] * n\n"
        "    def getBasisFunctions(self, et, ip, fs): return 1, [0.5], 1\n"
        "    def getNumberOfKeys(self, et, fs): return 1\n"
        "    def getNumberOfOrientations(self, et, fs): return 1\n"
        "    def getBasisFunctionsOrientation(self, et, fs): return [0] * len(self.getElementsByType(et)[0])\n"
        "    def getKeys(self, et, fs):\n"
        "        n = len(self.getElementsByType(et)[0])\n"
        "        return [1] * n, list(range(1, n + 1)), [0.0, 0.0, 0.0] * n\n"
        "    def getKeysInformation(self, tk, ek, et, fs): return [(0, 1)] * len(tk)\n"
        "    def getElementQualities(self, etags, q): return [0.5] * len(etags)\n"
        "    def createEdges(self): pass\n"
        "    def createFaces(self): pass\n"
        "    def getAllEdges(self):\n"
        "        ks = list(S.nodes)\n"
        "        return [1], [ks[0], ks[1]]\n"
        "    def getAllFaces(self, ft):\n"
        "        ks = list(S.nodes)\n"
        "        return [1], [ks[0], ks[1], ks[2]]\n"
        "    def getEdges(self, en): return list(range(1, len(en)//2 + 1)), [1] * (len(en)//2)\n"
        "    def getElementByCoordinates(self, x, y, z, dim=-1):\n"
        "        for etag, (et, ns, d, _) in S.elems.items():\n"
        "            if dim < 0 or d == dim:\n"
        "                return etag, et, ns, 0.25, 0.25, 0.25\n"
        "        raise RuntimeError('not found')\n"
        "    def getElementsByCoordinates(self, x, y, z, dim=-1):\n"
        "        return [etag for etag, (_, _, d, _) in S.elems.items() if dim < 0 or d == dim]\n"
        "    def getElement(self, etag): return S.elems[etag]\n"
        "    def getNode(self, ntag):\n"
        "        x, y, z, d, tg = S.nodes[ntag]\n"
        "        return [x, y, z], [], d, tg\n"
        "    def getLocalCoordinatesInElement(self, etag, x, y, z): return 0.25, 0.25, 0.25\n"
        "    def getElementType(self, nm, order, ser=False): return 2 if nm == 'Triangle' else 11\n"
        "    def getDuplicateNodes(self): return []\n"
        "    def removeDuplicateNodes(self): pass\n"
        "    def removeDuplicateElements(self): pass\n"
        "    def computeRenumbering(self, meth):\n"
        "        ks = list(S.nodes)\n"
        "        return ks, list(range(1, len(ks) + 1))\n"
        "    def renumberNodes(self):\n"
        "        old_keys = list(S.nodes)\n"
        "        mp = {old: i + 1 for i, old in enumerate(old_keys)}\n"
        "        S.nodes = {mp[k]: v for k, v in S.nodes.items()}\n"
        "        S.elems = {ek: (et, [mp[n] for n in ns], d, tg) for ek, (et, ns, d, tg) in S.elems.items()}\n"
        "    def renumberElements(self):\n"
        "        S.elems = {i + 1: v for i, v in enumerate(S.elems.values())}\n"
        "    def getSizes(self, ents): return [0.1] * len(ents)\n"
        "    def optimize(self, meth='', force=False, niter=1): pass\n"
        "    def refine(self):\n"
        "        e0 = next(iter(S.elems))\n"
        "        S.elems[max(S.elems) + 1] = S.elems[e0]\n"
        "    def setOrder(self, o):\n"
        "        if o > S.order:\n"
        "            S.nodes[max(S.nodes) + 1] = (0.5, 0.5, 0.0, S.dim, 1)\n"
        "        elif o < S.order and len(S.nodes) > 4:\n"
        "            S.nodes.pop(max(S.nodes))\n"
        "        S.order = o\n"
        "    def splitQuadrangles(self): pass\n"
        "    def recombine(self): pass\n"
        "    def partition(self, n):\n"
        "        S.nb_part = n; S.extra_ents = [(S.dim, 1001), (S.dim, 1002)]\n"
        "    def getGhostElements(self, dim, tag): return [], []\n"
        "    def unpartition(self):\n"
        "        S.nb_part = 0; S.extra_ents = []\n"
        "    def reverse(self): pass\n"
        "    def affineTransform(self, mat):\n"
        "        tx, ty, tz = mat[3], mat[7], mat[11]\n"
        "        S.nodes = {k: (x + tx, y + ty, z + tz, d, tg) for k, (x, y, z, d, tg) in S.nodes.items()}\n"
        "    def clear(self):\n"
        "        S.nodes.clear(); S.elems.clear()\n"
        "class model:\n"
        "    mesh = _Mesh()\n"
        "    @staticmethod\n"
        "    def add(name): S.fixed = True\n"
        "    @staticmethod\n"
        "    def addDiscreteEntity(dim, tag): S.discrete_ents.append((dim, tag))\n"
        "    @staticmethod\n"
        "    def getEntities(dim=-1):\n"
        "        base = [(S.dim, 1)] + S.extra_ents\n"
        "        return [e for e in base if dim < 0 or e[0] == dim]\n"
        "    @staticmethod\n"
        "    def getBoundary(ents, c, o, r): return [(S.dim - 1, 1)]\n"
        "    @staticmethod\n"
        "    def getBoundingBox(d, t): return (0.0, 0.0, 0.0, 1.0, 1.0, 0.0 if S.dim == 2 else 1.0)\n"
        "    @staticmethod\n"
        "    def getDimension(): return S.dim\n"
        "    @staticmethod\n"
        "    def getPhysicalGroups(): return [(S.dim, 1)]\n"
        "    @staticmethod\n"
        "    def getEntitiesForPhysicalGroup(d, tg): return [1]\n"
        "    @staticmethod\n"
        "    def getPhysicalName(d, tg): return 'dom'\n"
        "    @staticmethod\n"
        "    def getType(d, tg): return 'Plane' if d == 2 else 'Volume'\n"
        "    @staticmethod\n"
        "    def getParent(d, tg): return (-1, -1)\n"
        "    @staticmethod\n"
        "    def getAdjacencies(d, tg): return ([], [])\n"
        "    @staticmethod\n"
        "    def getPhysicalGroupsForEntity(d, tg): return [1]\n"
        "    @staticmethod\n"
        "    def getEntityName(d, tg): return ''\n"
        "    @staticmethod\n"
        "    def getPartitions(d, tg): return []\n"
        "    @staticmethod\n"
        "    def getParametrizationBounds(d, tg): return ([0.0]*d, [1.0]*d)\n"
        "    @staticmethod\n"
        "    def getValue(d, tg, par): return [0.5, 0.5, 0.0]\n"
        "    @staticmethod\n"
        "    def getDerivative(d, tg, par): return [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]\n"
        "    @staticmethod\n"
        "    def getSecondDerivative(d, tg, par): return [0.0]*9\n"
        "    @staticmethod\n"
        "    def getCurvature(d, tg, par): return [0.0]\n"
        "    @staticmethod\n"
        "    def getPrincipalCurvatures(tg, par): return ([0.0], [0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0])\n"
        "    @staticmethod\n"
        "    def getNormal(tg, par): return [0.0, 0.0, 1.0]\n"
        "    @staticmethod\n"
        "    def getClosestPoint(d, tg, p): return (p, [0.5]*d)\n"
        "    @staticmethod\n"
        "    def isInside(d, tg, par, p): return 1\n"
        "    @staticmethod\n"
        "    def getParametrization(d, tg, p): return [0.5]*d\n"
        "    @staticmethod\n"
        "    def getNumberOfPartitions(): return S.nb_part\n"
    )

    def _run(mode: str) -> str:
        env = dict(os.environ)
        env["PYTHONPATH"] = f"{mock_dir}:{api_dir}"
        env["MOCK_MODE"] = mode
        r = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, f"mode={mode} rc={r.returncode}\n{r.stdout}\n{r.stderr}"
        return r.stdout

    out_base = _run("base")
    out_perm = _run("permuted")
    assert ": FAIL" not in out_base, [ln for ln in out_base.splitlines() if "FAIL" in ln]
    assert "===== FIXED_DISCRETE_MESH" in out_base
    assert "fixed_maxNode: 80" in out_base
    assert "fixed_maxNodeAfter: 8" in out_base
    # Permuted/offset interior node & element tags MUST produce byte-identical stdout!
    assert out_base == out_perm

    # Broken maxNode invariant MUST diverge and report FAIL
    out_bad_max = _run("bad_max_node")
    assert out_bad_max != out_base
    assert "maxNode: FAIL" in out_bad_max

    # Broken mesh bounding box MUST diverge and report FAIL
    out_bad_bb = _run("bad_bbox")
    assert out_bad_bb != out_base
    assert "nodesAll: FAIL" in out_bad_bb

    # Broken fixed discrete mesh query MUST diverge on exact digest
    out_bad_fixed = _run("bad_fixed")
    assert out_bad_fixed != out_base
    assert "fixed_maxNode: 999999" in out_bad_fixed


def test_cf_b4d4492c_split_partition_bijection_matching(tmp_path):
    """cf_b4d4492c: split partition mesh files (`out_1.msh`, `out_2.msh`, `out_3.msh`) pass when
    partition IDs are permuted 1-to-1 with matching geometry and internal partition tags, while
    duplicate partitions, wrong internal partition IDs, and swapped unpartitioned files fail."""
    def _split_msh41(pid: int, n_parts: int, x0: float, ent_tag: int) -> str:
        x1 = x0 + 1.0
        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Entities\n0 0 1 0\n"
            "1 0 0 0 3 1 0 0 0\n"
            "$EndEntities\n"
            "$PartitionedEntities\n"
            f"{n_parts}\n0\n"
            "0 0 1 0\n"
            f"{ent_tag} 2 1 1 {pid} {x0} 0 0 {x1} 1 0 0 0\n"
            "$EndPartitionedEntities\n"
            "$Nodes\n1 4 1 4\n"
            f"2 {ent_tag} 0 4\n"
            "1\n2\n3\n4\n"
            f"{x0} 0 0\n{x1} 0 0\n{x1} 1 0\n{x0} 1 0\n"
            "$EndNodes\n"
            "$Elements\n1 2 1 2\n"
            f"2 {ent_tag} 2 2\n"
            "1 1 2 3\n"
            "2 1 3 4\n"
            "$EndElements\n"
        )

    def _unpart_msh41(x0: float) -> str:
        x1 = x0 + 1.0
        return (
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Nodes\n1 4 1 4\n2 1 0 4\n1\n2\n3\n4\n"
            f"{x0} 0 0\n{x1} 0 0\n{x1} 1 0\n{x0} 1 0\n"
            "$EndNodes\n"
            "$Elements\n1 2 1 2\n2 1 2 2\n1 1 2 3\n2 1 3 4\n$EndElements\n"
        )

    g1 = _split_msh41(1, 3, 0.0, ent_tag=10)
    g2 = _split_msh41(2, 3, 1.0, ent_tag=11)
    g3 = _split_msh41(3, 3, 2.0, ent_tag=12)

    # Candidate permutes partition IDs: cand_1 has gold_2's region, cand_2 has gold_3's, cand_3 has gold_1's
    c1_perm = _split_msh41(1, 3, 1.0, ent_tag=20)
    c2_perm = _split_msh41(2, 3, 2.0, ent_tag=21)
    c3_perm = _split_msh41(3, 3, 0.0, ent_tag=22)

    gold_log = "Info : Running 'gmsh'\nInfo : Meshing 2D...\nInfo : Done meshing 2D\nInfo : Partitioning mesh...\nInfo : Done partitioning mesh\nInfo : 12 nodes 6 elements\n"
    cand_log = "Info : Running 'gmsh'\nInfo : Meshing 2D...\nInfo : Done meshing 2D\nInfo : Partitioning mesh...\nInfo : Done partitioning mesh\nInfo : 14 nodes 6 elements\n"

    # 1. Valid 3-way permutation passes (score 1.0, including <log> via mesh_gen_log_equivalent)
    c_case = tmp_path / "p1" / "f_mesh" / "part_savetopology_split"
    c_case.mkdir(parents=True)
    (c_case / "cmd").write_text("$GMSH case.geo -2 -part 3 -o out.msh")
    out1 = tmp_path / "o1"
    for ph, fls, lg in [
        ("goldA", {"out_1.msh": g1, "out_2.msh": g2, "out_3.msh": g3}, gold_log),
        ("goldB", {"out_1.msh": g1, "out_2.msh": g2, "out_3.msh": g3}, gold_log),
        ("cand", {"out_1.msh": c1_perm, "out_2.msh": c2_perm, "out_3.msh": c3_perm}, cand_log),
    ]:
        d = out1 / ph / "f_mesh__part_savetopology_split"
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "log").write_text(lg)
        for fn, txt in fls.items():
            (d / "files" / fn).write_text(txt)
    r_ok = grade.grade_case(c_case, out1, {"cases": set(), "components": {}})
    assert r_ok["status"] == "graded" and r_ok["score"] == 1.0, r_ok

    # 2. Duplicate partition geometry (cand_1 and cand_2 both cover x=[0,1]) MUST FAIL (no bijection!)
    out2 = tmp_path / "o2"
    c1_dup = _split_msh41(1, 3, 0.0, ent_tag=30)
    c2_dup = _split_msh41(2, 3, 0.0, ent_tag=31)
    c3_dup = _split_msh41(3, 3, 2.0, ent_tag=32)
    for ph, fls in [
        ("goldA", {"out_1.msh": g1, "out_2.msh": g2, "out_3.msh": g3}),
        ("goldB", {"out_1.msh": g1, "out_2.msh": g2, "out_3.msh": g3}),
        ("cand", {"out_1.msh": c1_dup, "out_2.msh": c2_dup, "out_3.msh": c3_dup}),
    ]:
        d = out2 / ph / "f_mesh__part_savetopology_split"
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "log").write_text(gold_log)
        for fn, txt in fls.items():
            (d / "files" / fn).write_text(txt)
    r_dup = grade.grade_case(c_case, out2, {"cases": set(), "components": {}})
    assert r_dup["status"] == "graded" and r_dup["score"] < 1.0, r_dup

    # 3. Wrong internal partition tag (out_1.msh internally claims partition 2) MUST FAIL!
    out3 = tmp_path / "o3"
    c1_bad_pid = _split_msh41(2, 3, 1.0, ent_tag=20)  # filename _1 but internal pid 2!
    for ph, fls in [
        ("goldA", {"out_1.msh": g1, "out_2.msh": g2, "out_3.msh": g3}),
        ("goldB", {"out_1.msh": g1, "out_2.msh": g2, "out_3.msh": g3}),
        ("cand", {"out_1.msh": c1_bad_pid, "out_2.msh": c2_perm, "out_3.msh": c3_perm}),
    ]:
        d = out3 / ph / "f_mesh__part_savetopology_split"
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "log").write_text(gold_log)
        for fn, txt in fls.items():
            (d / "files" / fn).write_text(txt)
    r_bad_pid = grade.grade_case(c_case, out3, {"cases": set(), "components": {}})
    assert r_bad_pid["status"] == "graded" and r_bad_pid["score"] < 1.0, r_bad_pid

    # 4. Unpartitioned mesh_1.msh / mesh_2.msh swapped MUST NOT pass via split-partition bijection!
    c_unp = tmp_path / "p4" / "f_mesh" / "two_steps"
    c_unp.mkdir(parents=True)
    (c_unp / "cmd").write_text("$GMSH a.geo -2 -o mesh_1.msh && $GMSH b.geo -2 -o mesh_2.msh")
    out4 = tmp_path / "o4"
    u1, u2 = _unpart_msh41(0.0), _unpart_msh41(5.0)
    for ph, fls in [
        ("goldA", {"mesh_1.msh": u1, "mesh_2.msh": u2}),
        ("goldB", {"mesh_1.msh": u1, "mesh_2.msh": u2}),
        ("cand", {"mesh_1.msh": u2, "mesh_2.msh": u1}),
    ]:
        d = out4 / ph / "f_mesh__two_steps"
        (d / "files").mkdir(parents=True)
        (d / "rc").write_text("0\n")
        (d / "log").write_text("ok\n")
        for fn, txt in fls.items():
            (d / "files" / fn).write_text(txt)
    r_unp = grade.grade_case(c_unp, out4, {"cases": set(), "components": {}})
    assert r_unp["status"] == "graded" and r_unp["score"] == 0.0, r_unp


def test_cf_f3a86c3b_api_mesh_edit_tag_and_count_invariant(tmp_path):
    """cf_f3a86c3b: api_mesh_edit.py produces byte-identical stdout when unstructured node/element
    tags and counts vary, while catching broken reverse/reorder/remove/callback invariants and
    diverging on broken FIXED_DISCRETE_MESH tag-level operations."""
    import os
    import subprocess
    import sys

    task = Path(__file__).resolve().parents[1]
    script_dir = task / "tests/verifier/harvest/features/numeric/api_mesh_edit"
    script = script_dir / "api_mesh_edit.py"
    mock_dir = tmp_path / "mock_gmsh_edit"
    mock_dir.mkdir()

    (mock_dir / "gmsh.py").write_text(
        "import os\n"
        "MODE = os.environ.get('MOCK_MODE', 'base')\n"
        "class _State:\n"
        "    def __init__(self):\n"
        "        self.reset()\n"
        "    def reset(self):\n"
        "        self.stage = 'none'\n"
        "        self.embedded = {}\n"
        "        self.nodes = {}          # tag -> (x, y, z, dim, ent)\n"
        "        self.elems = []          # list of [etag, etype, [n...], dim, ent]\n"
        "        self.edges = []          # list of (etag, n0, n1)\n"
        "        self.faces3 = []         # list of (ftag, n0, n1, n2)\n"
        "        self.transfinite = False\n"
        "        self.cb = None\n"
        "        self.hom_reqs = []\n"
        "        self.phys = []\n"
        "        self.fields = {}\n"
        "        self.fixed = False\n"
        "S = _State()\n"
        "def initialize(argv=None): pass\n"
        "def finalize(): pass\n"
        "def clear(): S.reset()\n"
        "class option:\n"
        "    @staticmethod\n"
        "    def setNumber(k, v): pass\n"
        "class _Occ:\n"
        "    def addBox(self, *a): S.stage = 'box_rect' if S.stage == 'none' else S.stage; return 1\n"
        "    def addRectangle(self, *a):\n"
        "        if S.stage == 'circle_rect': return 2\n"
        "        S.stage = 'box_rect'; return 7\n"
        "    def addCylinder(self, *a): S.stage = 'box_cyl'; return 2\n"
        "    def addCircle(self, *a): S.stage = 'circle_rect'; return 1\n"
        "    def addPoint(self, *a): return 10\n"
        "    def addLine(self, *a): return 20\n"
        "    def synchronize(self): pass\n"
        "class _Field:\n"
        "    def add(self, typ):\n"
        "        fid = len(S.fields) + 1\n"
        "        S.fields[fid] = {'type': typ, 'Sampling': 20.0}\n"
        "        return fid\n"
        "    def setNumbers(self, fid, opt, vals): S.fields[fid][opt] = list(vals)\n"
        "    def getNumbers(self, fid, opt):\n"
        "        if fid not in S.fields: raise ValueError('bad field')\n"
        "        if opt not in S.fields[fid]: raise ValueError('bad opt')\n"
        "        return S.fields[fid][opt]\n"
        "    def getNumber(self, fid, opt): return S.fields[fid][opt]\n"
        "    def getString(self, fid, opt): raise ValueError('not string')\n"
        "    def getType(self, fid): return S.fields[fid]['type']\n"
        "    def list(self): return sorted(S.fields)\n"
        "    def remove(self, fid):\n"
        "        if fid not in S.fields: raise ValueError('bad field')\n"
        "        del S.fields[fid]\n"
        "class _Mesh:\n"
        "    field = _Field()\n"
        "    def embed(self, dim, tags, inDim, inTag):\n"
        "        S.embedded.setdefault((inDim, inTag), []).extend([(dim, t) for t in tags])\n"
        "    def getEmbedded(self, dim, tag):\n"
        "        if dim not in (2, 3) or tag == 9999: raise ValueError('bad entity')\n"
        "        return list(S.embedded.get((dim, tag), []))\n"
        "    def removeEmbedded(self, dimTags, dim=-1):\n"
        "        for dt in dimTags:\n"
        "            if dt[1] == 99: raise ValueError('bad entity')\n"
        "            if dim < 0: S.embedded.pop(dt, None)\n"
        "            else: S.embedded[dt] = [x for x in S.embedded.get(dt, []) if x[0] != dim]\n"
        "    def clear(self, dimTags=None):\n"
        "        if dimTags:\n"
        "            dts = set(dimTags)\n"
        "            S.elems = [e for e in S.elems if (e[3], e[4]) not in dts]\n"
        "        else:\n"
        "            S.nodes.clear(); S.elems.clear()\n"
        "    def _populate_s7(self, off):\n"
        "        # Unit square [2,3]x[0,1] split into 4 triangles (base) or 6 triangles (permuted)\n"
        "        pts = [(2.0,0.0,0.0),(3.0,0.0,0.0),(3.0,1.0,0.0),(2.0,1.0,0.0),(2.5,0.5,0.0)]\n"
        "        ids = [off+10+i for i in range(5)]\n"
        "        for tid, p in zip(ids, pts): S.nodes[tid] = (*p, 2, 7)\n"
        "        # Embedded curve c=20 shares node ids[4]\n"
        "        S.nodes[ids[4]] = (2.5, 0.5, 0.0, 1, 20)\n"
        "        if MODE == 'permuted':\n"
        "            mid = off + 99\n"
        "            S.nodes[mid] = (2.5, 0.0, 0.0, 2, 7)\n"
        "            tris = [[ids[0],mid,ids[4]],[mid,ids[1],ids[4]],[ids[1],ids[2],ids[4]],[ids[2],ids[3],ids[4]],[ids[3],ids[0],ids[4]]]\n"
        "        else:\n"
        "            tris = [[ids[0],ids[1],ids[4]],[ids[1],ids[2],ids[4]],[ids[2],ids[3],ids[4]],[ids[3],ids[0],ids[4]]]\n"
        "        for k, ns in enumerate(tris):\n"
        "            S.elems.append([off + 500 + k, 2, list(ns), 2, 7])\n"
        "    def generate(self, dim):\n"
        "        off = 1000 if MODE == 'permuted' else 0\n"
        "        if S.stage == 'box_rect':\n"
        "            if dim == 2 and S.nodes:\n"
        "                self._populate_s7(off + 200)\n"
        "                return\n"
        "            S.nodes.clear(); S.elems.clear()\n"
        "            # Embedded point p=10 at (0.5,0.5,0.5)\n"
        "            pid = off + 1\n"
        "            S.nodes[pid] = (0.5, 0.5, 0.5, 0, 10)\n"
        "            for k, p in enumerate([(0,0,0),(1,0,0),(0,1,0),(0,0,1)], start=2):\n"
        "                S.nodes[off+k] = (float(p[0]), float(p[1]), float(p[2]), 3, 1)\n"
        "            S.elems.append([off+100, 4, [off+2, off+3, off+4, pid], 3, 1])\n"
        "            S.elems.append([off+101, 2, [off+2, off+3, off+4], 2, 1])\n"
        "            self._populate_s7(off)\n"
        "        elif S.stage == 'box_cyl':\n"
        "            S.nodes.clear(); S.elems.clear()\n"
        "            for k in range(1, 9): S.nodes[off+k] = (0.0, 0.0, 0.0, 3, 1)\n"
        "            S.elems.append([off+1, 15, [off+1], 0, 1])\n"
        "            n_lines = 5 if MODE == 'permuted' else 4\n"
        "            for k in range(n_lines): S.elems.append([off+10+k, 1, [off+1, off+2], 1, 1])\n"
        "            S.elems.append([off+50, 2, [off+1, off+2, off+3], 2, 2])\n"
        "            n_tets = 12 if MODE == 'permuted' else 8\n"
        "            for k in range(n_tets): S.elems.append([off+200+k, 4, [off+1, off+2, off+3, off+4], 3, 2])\n"
        "            if S.transfinite:\n"
        "                n_quads = 12 if MODE == 'permuted' else 8\n"
        "                for k in range(n_quads): S.elems.append([off+300+k, 3, [off+1,off+2,off+3,off+4], 2, 1])\n"
        "                n_hex = 16 if MODE == 'permuted' else 8\n"
        "                for k in range(n_hex): S.elems.append([off+400+k, 5, [off+1]*8, 3, 1])\n"
        "        elif S.stage == 'circle_rect':\n"
        "            S.nodes.clear(); S.elems.clear()\n"
        "            if S.cb is not None:\n"
        "                S.cb(2, 1, 3.5, 0.5, 0.0, 1.0)\n"
        "                cnt = 4 if MODE == 'bad_callback' else (40 if MODE == 'permuted' else 30)\n"
        "            else:\n"
        "                cnt = 12 if MODE == 'permuted' else 10\n"
        "            for k in range(1, cnt + 1): S.nodes[off+k] = (float(k), 0.0, 0.0, 1, 1)\n"
        "    def addNodes(self, dim, tag, ntags, coords):\n"
        "        for i, t in enumerate(ntags):\n"
        "            S.nodes[int(t)] = (float(coords[3*i]), float(coords[3*i+1]), float(coords[3*i+2]), dim, tag)\n"
        "    def addElements(self, dim, tag, etypes, etags_l, enodes_l):\n"
        "        for et, ets, ens in zip(etypes, etags_l, enodes_l):\n"
        "            n_per = 3 if et == 2 else 4\n"
        "            for k, etag in enumerate(ets):\n"
        "                S.elems.append([int(etag), int(et), [int(x) for x in ens[k*n_per:(k+1)*n_per]], dim, tag])\n"
        "    def getNodes(self, dim=-1, tag=-1, includeBoundary=False):\n"
        "        tags, coords = [], []\n"
        "        for t, (x, y, z, d, tg) in S.nodes.items():\n"
        "            if (dim < 0 or d == dim) and (tag < 0 or tg == tag):\n"
        "                tags.append(t); coords.extend([x, y, z])\n"
        "        if includeBoundary and dim == 3 and tag == 1 and not tags:\n"
        "            for t, (x, y, z, d, tg) in S.nodes.items():\n"
        "                tags.append(t); coords.extend([x, y, z]); break\n"
        "        return tags, coords, []\n"
        "    def getElements(self, dim=-1, tag=-1):\n"
        "        by_t = {}\n"
        "        for etag, et, ns, d, tg in S.elems:\n"
        "            if (dim < 0 or d == dim) and (tag < 0 or tg == tag):\n"
        "                by_t.setdefault(et, ([], []))\n"
        "                by_t[et][0].append(etag); by_t[et][1].extend(ns)\n"
        "        ets = sorted(by_t)\n"
        "        return ets, [by_t[e][0] for e in ets], [by_t[e][1] for e in ets]\n"
        "    def getElementsByType(self, et, tag=-1):\n"
        "        ets, ens = [], []\n"
        "        for etag, t, ns, d, tg in S.elems:\n"
        "            if t == et and (tag < 0 or tg == tag):\n"
        "                ets.append(etag); ens.extend(ns)\n"
        "        return ets, ens\n"
        "    def getElement(self, etag):\n"
        "        for t, et, ns, d, tg in S.elems:\n"
        "            if t == etag: return et, list(ns), d, tg\n"
        "        raise ValueError('unknown element')\n"
        "    def createEdges(self):\n"
        "        S.edges = [(1, 1, 2), (2, 2, 3)]\n"
        "    def createFaces(self):\n"
        "        S.faces3 = [(1, 1, 2, 3), (2, 2, 3, 4)]\n"
        "    def getFaces(self, ftype, nodes):\n"
        "        if ftype not in (3, 4): raise ValueError('bad face type')\n"
        "        if len(nodes) % ftype != 0: raise ValueError('wrong size')\n"
        "        if ftype == 4: return [0] * (len(nodes) // 4), [1] * (len(nodes) // 4)\n"
        "        k = len(nodes) // 3\n"
        "        return list(range(10, 10 + k)), [1] * k\n"
        "    def getEdges(self, nodes):\n"
        "        if len(nodes) % 2 != 0: raise ValueError('odd')\n"
        "        raise ValueError('unknown node')\n"
        "    def addEdges(self, tags, nodes):\n"
        "        if len(nodes) != 2 * len(tags): raise ValueError('mismatch')\n"
        "    def addFaces(self, ftype, tags, nodes):\n"
        "        if ftype not in (3, 4): raise ValueError('bad type')\n"
        "        if len(nodes) != ftype * len(tags): raise ValueError('mismatch')\n"
        "    def getAllEdges(self):\n"
        "        return [e[0] for e in S.edges], [n for e in S.edges for n in e[1:]]\n"
        "    def getAllFaces(self, ftype):\n"
        "        if ftype == 4: return [], []\n"
        "        return [f[0] for f in S.faces3], [n for f in S.faces3 for n in f[1:]]\n"
        "    def reverseElements(self, tags):\n"
        "        if any(t == 999999 for t in tags): raise ValueError('unknown')\n"
        "        if MODE == 'bad_reverse' and not S.fixed: return\n"
        "        if MODE == 'bad_fixed' and S.fixed: return\n"
        "        tset = set(tags)\n"
        "        for e in S.elems:\n"
        "            if e[0] in tset and len(e[2]) == 3:\n"
        "                e[2] = [e[2][0], e[2][2], e[2][1]]\n"
        "    def reorderElements(self, et, tag, ordering):\n"
        "        if et == 99 or tag == 9999: raise ValueError('bad')\n"
        "        idxs = [i for i, e in enumerate(S.elems) if e[1] == et and e[4] == tag]\n"
        "        if len(ordering) != len(idxs) or any(o < 0 or o >= len(idxs) for o in ordering):\n"
        "            raise ValueError('bad ordering')\n"
        "        if MODE == 'bad_reorder' and not S.fixed: return\n"
        "        old = [S.elems[i] for i in idxs]\n"
        "        for pos, idx in enumerate(idxs):\n"
        "            S.elems[idx] = old[ordering[pos]]\n"
        "    def removeElements(self, dim, tag, tags=None):\n"
        "        if tag == 9999: raise ValueError('bad entity')\n"
        "        if MODE == 'bad_remove' and not S.fixed and tags: return\n"
        "        if tags is None:\n"
        "            S.elems = [e for e in S.elems if not (e[3] == dim and e[4] == tag)]\n"
        "        else:\n"
        "            tset = set(tags)\n"
        "            S.elems = [e for e in S.elems if not (e[3] == dim and e[4] == tag and e[0] in tset)]\n"
        "    def reclassifyNodes(self): pass\n"
        "    def getLastEntityError(self): return []\n"
        "    def getLastNodeError(self): return []\n"
        "    def setTransfiniteAutomatic(self, dimTags=None, cornerAngle=2.35, recombine=True):\n"
        "        if dimTags and any(t == 99 for _, t in dimTags): raise ValueError('bad')\n"
        "        S.transfinite = True\n"
        "    def removeConstraints(self, dimTags=None):\n"
        "        if dimTags and any(t == 99 for _, t in dimTags): raise ValueError('bad')\n"
        "        S.transfinite = False\n"
        "    def getElementTypes(self): return sorted({e[1] for e in S.elems})\n"
        "    def setSizeAtParametricPoints(self, dim, tag, pts, sizes):\n"
        "        if dim != 1 or tag == 99 or len(pts) != len(sizes): raise ValueError('bad')\n"
        "    def setSizeCallback(self, cb): S.cb = cb\n"
        "    def removeSizeCallback(self): S.cb = None\n"
        "    def addHomologyRequest(self, typ, dom=None, sub=None, dims=None):\n"
        "        if typ not in ('Homology', 'Cohomology'): raise ValueError('bad type')\n"
        "        S.hom_reqs.append((typ, tuple(dims or ())))\n"
        "    def clearHomologyRequests(self): S.hom_reqs.clear()\n"
        "    def computeHomology(self):\n"
        "        if not S.hom_reqs: return []\n"
        "        S.phys = [(0, 1), (1, 1)]\n"
        "        return list(S.phys)\n"
        "class model:\n"
        "    occ = _Occ()\n"
        "    mesh = _Mesh()\n"
        "    @staticmethod\n"
        "    def add(name): S.fixed = (name == 'fixed_edit')\n"
        "    @staticmethod\n"
        "    def addDiscreteEntity(d, tg): pass\n"
        "    @staticmethod\n"
        "    def getPhysicalGroups(): return list(S.phys)\n"
    )

    def _run(mode: str) -> str:
        env = dict(os.environ)
        env["PYTHONPATH"] = f"{mock_dir}:{script_dir}"
        env["MOCK_MODE"] = mode
        r = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, f"mode={mode} rc={r.returncode}\n{r.stdout}\n{r.stderr}"
        return r.stdout

    out_base = _run("base")
    out_perm = _run("permuted")
    assert ": FAIL" not in out_base, [ln for ln in out_base.splitlines() if "FAIL" in ln]
    assert "===== FIXED_DISCRETE_MESH" in out_base
    assert out_base == out_perm

    out_bad_rev = _run("bad_reverse")
    assert out_bad_rev != out_base and "element after reverse: FAIL" in out_bad_rev

    out_bad_reord = _run("bad_reorder")
    assert out_bad_reord != out_base and "after reorder: FAIL" in out_bad_reord

    out_bad_rem = _run("bad_remove")
    assert out_bad_rem != out_base and "after removal: FAIL" in out_bad_rem

    out_bad_cb = _run("bad_callback")
    assert out_bad_cb != out_base and "nodes without callback: FAIL" in out_bad_cb

    out_bad_fixed = _run("bad_fixed")
    assert out_bad_fixed != out_base


def test_v50_probe_isolation_and_per_slot_uids(tmp_path, monkeypatch):
    """cf_8fa44f4efbd1: executed verifier `.py` probes live outside candidate-owned `w` in a
    read-only directory, concurrent candidate slots use distinct UIDs disjoint from INSPECT_UID,
    and `/tmp/gmsh-probes` is cleaned in harness.SHARED."""
    import harness

    assert "/tmp/gmsh-probes" in harness.SHARED
    uids = grade._allocate_candidate_uids(10001, 8)
    assert len(uids) == 8 and len(set(uids)) == 8
    assert 0 not in uids and 10001 not in uids and grade.INSPECT_UID not in uids

    work = tmp_path / "work"
    homes = tmp_path / "homes"
    probes = tmp_path / "probes"
    work.mkdir()
    homes.mkdir()
    probes.mkdir()
    monkeypatch.setattr(grade, "WORK", work)
    monkeypatch.setattr(grade, "HOMES", homes)
    monkeypatch.setattr(grade, "PROBES", probes)

    prog = tmp_path / "prog"
    (prog / "bin").mkdir(parents=True)
    (prog / "lib").mkdir(parents=True)
    (prog / "bin/gmsh").write_text("#!/bin/sh\nexit 0\n")
    (prog / "bin/gmsh").chmod(0o755)
    tree = tmp_path / "tree"
    (tree / "tutorials/python").mkdir(parents=True)
    (tree / "tutorials/python/input.txt").write_text("hello-tree\n")
    (tree / "tutorials/python/demo.py").write_text(
        "from pathlib import Path\n"
        "import sys\n"
        "p = Path(__file__).parent\n"
        "assert not (p / 'demo.py').exists(), 'probe leaked into candidate workdir'\n"
        "data = (p / 'input.txt').read_text().strip()\n"
        "(p / 'out.txt').write_text(f'{data}:{sys.argv[1:]}\\n')\n"
    )

    # Case B: shipped case.py + helper _h.py (like model_elementdata9_msh22)
    c_feat = tmp_path / "cases/f_post/model_probe_test"
    c_feat.mkdir(parents=True)
    (c_feat / "kind").write_text("py\n")
    (c_feat / "cmd").write_text("python3 case.py\n")
    (c_feat / "_h.py").write_text("VAL = 42\n")
    (c_feat / "case.py").write_text(
        "import os, _h\n"
        "from pathlib import Path\n"
        "assert not Path('case.py').exists(), 'case.py must not be inside candidate workdir'\n"
        "assert not Path('_h.py').exists(), '_h.py must not be inside candidate workdir'\n"
        "assert not os.access(__file__, os.W_OK), 'probe script must be read-only'\n"
        "Path('result.txt').write_text(f'ok:{_h.VAL}\\n')\n"
    )

    # Case A: tree-backed upstream Python script using __file__
    c_tree = tmp_path / "cases/suite/py_demo"
    c_tree.mkdir(parents=True)
    (c_tree / "kind").write_text("py\n")
    (c_tree / "tree").write_text("tutorials\n")
    (c_tree / "cmd").write_text("cd tutorials/python && python3 demo.py -nopopup\n")

    out = tmp_path / "out"
    import queue
    displays: queue.Queue = queue.Queue()
    grade.run_case(c_feat, tree, out, prog, None, 30.0, displays, aslr=True)
    assert (out / "f_post__model_probe_test/rc").read_text().strip() == "0", (
        (out / "f_post__model_probe_test/log").read_text()
    )
    assert (out / "f_post__model_probe_test/files/result.txt").read_text().strip() == "ok:42"

    grade.run_case(c_tree, tree, out, prog, None, 30.0, displays, aslr=True)
    assert (out / "suite__py_demo/rc").read_text().strip() == "0", (
        (out / "suite__py_demo/log").read_text()
    )
    assert (out / "suite__py_demo/files/tutorials/python/out.txt").read_text().strip() == "hello-tree:['-nopopup']"
    assert list(probes.iterdir()) == []


def test_v52_log_only_meshing_and_probe_path_mask(tmp_path):
    """cf_942689321cee & probe traceback mask: log-only unstructured meshing cases (such as
    `f_mesh/ls_errors`) allow density-equivalent node/element counts while keeping parser Error
    diagnostics strict; `/tmp/gmsh-probes/<case>_<hex>/` traceback paths normalize cleanly."""
    import compare

    tb_a = b'  File "/tmp/gmsh-probes/f_io__elem_type1/probe.py", line 12, in <module>\n'
    tb_b = b'  File "/tmp/gmsh-probes/f_io__elem_type1_1c94594121d4/probe.py", line 12, in <module>\n'
    assert compare.mask(tb_a) == compare.mask(tb_b)

    c = tmp_path / "cases/f_mesh/ls_errors"
    c.mkdir(parents=True)
    (c / "cmd").write_text("$GMSH case.geo -parse_and_exit -nopopup\n")
    (c / "kind").write_text("cli\n")
    (c / "case.geo").write_text(
        'SetFactory("OpenCASCADE");\nRectangle(1) = {-1,-1,0, 2,2};\nMesh.MeshSizeMax = 0.25;\nMesh 2;\n'
        'Levelset Plane(1) = {1, 2};\n'
    )

    out = tmp_path / "out"
    cid_s = "f_mesh__ls_errors"
    gold_log = (
        "Info    : Running 'gmsh case.geo -parse_and_exit -nopopup'\n"
        "Info    : Meshing 1D...\n"
        "Info    : Done meshing 1D (Wall 0.01s)\n"
        "Info    : Meshing 2D...\n"
        "Info    : Done meshing 2D (Wall 0.02s)\n"
        "Info    : 185 nodes 372 elements\n"
        "Error   : 'case.geo', line 5: syntax error\n"
    )
    cand_ok = gold_log.replace("185 nodes 372 elements", "186 nodes 374 elements")
    cand_bad_err = cand_ok.replace("syntax error", "different error")
    cand_bad_cnt = gold_log.replace("185 nodes 372 elements", "5 nodes 4 elements")

    for phase_dir in ("goldA", "goldB"):
        d = out / phase_dir / cid_s
        d.mkdir(parents=True, exist_ok=True)
        (d / "rc").write_text("1\n")
        (d / "log").write_text(gold_log)

    def _grade_cand(log_text: str) -> dict:
        d = out / "cand" / cid_s
        d.mkdir(parents=True, exist_ok=True)
        (d / "rc").write_text("1\n")
        (d / "log").write_text(log_text)
        return grade.grade_case(c, out, {"cases": set(), "components": {}, "layout_components": {}})

    assert _grade_cand(cand_ok)["score"] == 1.0
    assert _grade_cand(cand_bad_err)["score"] == 0.0
    assert _grade_cand(cand_bad_cnt)["score"] == 0.0


def test_saved_cli_log_and_debug_mesh_equivalence(tmp_path):
    """Saved CLI `-log run.log` files on unstructured meshing cases (e.g. `cli__log_t1`) and
    `-v 99` debug traces use semantic mesh-log equivalence while rejecting missing/empty/bogus
    logs or dropped debug verbosity."""
    import compare
    import re
    import mesh_equiv

    c = tmp_path / "cases/cli/log_t1"
    c.mkdir(parents=True)
    (c / "cmd").write_text("$GMSH t1.geo -2 -log run.log -nopopup -o out.msh\n")
    (c / "kind").write_text("cli\n")

    # Two equivalent 2D triangulations of the unit square [0,1]^2: 4 nodes/2 tris vs 5 nodes/4 tris
    gold_msh = (
        "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        "$Nodes\n4\n1 0 0 0\n2 1 0 0\n3 1 1 0\n4 0 1 0\n$EndNodes\n"
        "$Elements\n2\n1 2 2 1 1 1 2 3\n2 2 2 1 1 1 3 4\n$EndElements\n"
    )
    cand_msh = (
        "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        "$Nodes\n5\n1 0 0 0\n2 1 0 0\n3 1 1 0\n4 0 1 0\n5 0.5 0.5 0\n$EndNodes\n"
        "$Elements\n4\n"
        "1 2 2 1 1 1 2 5\n2 2 2 1 1 2 3 5\n3 2 2 1 1 3 4 5\n4 2 2 1 1 4 1 5\n"
        "$EndElements\n"
    )
    gold_log = (
        "Info    : Running 'gmsh t1.geo -2 -log run.log -nopopup -o out.msh'\n"
        "Info    : Reading 't1.geo'...\n"
        "Info    : Done reading 't1.geo'\n"
        "Info    : Meshing 1D...\n"
        "Info    : Done meshing 1D (Wall 0.01s)\n"
        "Info    : Meshing 2D...\n"
        "Info    : Done meshing 2D (Wall 0.02s)\n"
        "Info    : 4 nodes 2 elements\n"
        "Info    : Writing 'out.msh'...\n"
        "Info    : Done writing 'out.msh'\n"
    )
    cand_log_ok = gold_log.replace("4 nodes 2 elements", "5 nodes 4 elements")

    out = tmp_path / "out"
    cid_s = "cli__log_t1"
    for phase_dir in ("goldA", "goldB"):
        d = out / phase_dir / cid_s
        (d / "files").mkdir(parents=True, exist_ok=True)
        (d / "rc").write_text("0\n")
        (d / "log").write_text(gold_log)
        (d / "files/out.msh").write_text(gold_msh)
        (d / "files/run.log").write_text(gold_log)

    def _grade(run_log_text: str | None) -> dict:
        d = out / "cand" / cid_s
        (d / "files").mkdir(parents=True, exist_ok=True)
        (d / "rc").write_text("0\n")
        (d / "log").write_text(cand_log_ok)
        (d / "files/out.msh").write_text(cand_msh)
        rl = d / "files/run.log"
        if run_log_text is None:
            rl.unlink(missing_ok=True)
        else:
            rl.write_text(run_log_text)
        return grade.grade_case(c, out, {"cases": set(), "components": {}, "layout_components": {}})

    assert _grade(cand_log_ok)["score"] == 1.0
    assert _grade(None)["score"] < 1.0
    assert _grade("")["score"] < 1.0
    assert _grade(cand_log_ok.replace("5 nodes 4 elements", "50000 nodes 90000 elements"))["score"] < 1.0
    assert _grade(cand_log_ok.replace("Info    : Writing 'out.msh'...\n", ""))["score"] < 1.0
    assert _grade(cand_log_ok + "Error   : failed\n")["score"] < 1.0

    # `-v 99` Debug traces: alternative debug lines pass when both emit Debug; dropping Debug fails
    g_dbg = tmp_path / "g_dbg.log"
    c_dbg_ok = tmp_path / "c_dbg_ok.log"
    c_dbg_none = tmp_path / "c_dbg_none.log"
    g_dbg.write_text(gold_log + "Debug   : internal delaunay pass 1\n")
    c_dbg_ok.write_text(cand_log_ok + "Debug   : clean-room frontal pass 7\n")
    c_dbg_none.write_text(cand_log_ok)
    assert mesh_equiv.mesh_gen_log_equivalent(g_dbg, c_dbg_ok, compare.mask, (5, 4), (4, 2))
    assert not mesh_equiv.mesh_gen_log_equivalent(g_dbg, c_dbg_none, compare.mask, (5, 4), (4, 2))


def test_1d_cli_mesh_renumbering_and_statreport_equivalence(tmp_path):
    """1D CLI meshing (`cli__1_t1`, `-1`) permits clean-room node/element tag relabeling while
    rejecting wrong geometry/lengths and keeping `-clmax -1` strict; `-statreport` tables allow
    density-equivalent triangle/edge counts while rejecting missing/unappended/bogus rows."""
    import re
    import mesh_equiv

    # `-1` standalone is a 1D meshing flag; `-clmax -1` is a negative numeric argument (strict)
    assert mesh_equiv._cmd_has_meshing_flag("$GMSH t1.geo -1 -nopopup -o out.msh")
    assert not mesh_equiv._cmd_has_meshing_flag("$GMSH t1.geo -clmax -1 -nopopup -0 -o b.geo_unrolled")

    c = tmp_path / "cases/cli/1_t1"
    c.mkdir(parents=True)
    (c / "cmd").write_text("$GMSH t1.geo -1 -nopopup -o out.msh\n")
    (c / "kind").write_text("cli\n")

    gold_1d = (
        "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        "$Nodes\n4\n1 0 0 0\n2 1 0 0\n3 1 1 0\n4 0 1 0\n$EndNodes\n"
        "$Elements\n4\n"
        "1 1 2 1 1 1 2\n2 1 2 1 2 2 3\n3 1 2 1 3 3 4\n4 1 2 1 4 4 1\n"
        "$EndElements\n"
    )
    # Bijectively relabeled tags (nodes +100, elements +500), identical geometry
    relabeled_1d = (
        "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n"
        "$Nodes\n4\n101 0 0 0\n102 1 0 0\n103 1 1 0\n104 0 1 0\n$EndNodes\n"
        "$Elements\n4\n"
        "501 1 2 1 1 101 102\n502 1 2 1 2 102 103\n503 1 2 1 3 103 104\n504 1 2 1 4 104 101\n"
        "$EndElements\n"
    )
    bad_len_1d = relabeled_1d.replace("102 1 0 0", "102 2 0 0")

    out = tmp_path / "out"
    cid_s = "cli__1_t1"
    log_1d = "Info    : Meshing 1D...\nInfo    : Done meshing 1D\nInfo    : 4 nodes 4 elements\n"
    for phase_dir in ("goldA", "goldB"):
        d = out / phase_dir / cid_s
        (d / "files").mkdir(parents=True, exist_ok=True)
        (d / "rc").write_text("0\n")
        (d / "log").write_text(log_1d)
        (d / "files/out.msh").write_text(gold_1d)

    def _grade_1d(msh_text: str) -> dict:
        d = out / "cand" / cid_s
        (d / "files").mkdir(parents=True, exist_ok=True)
        (d / "rc").write_text("0\n")
        (d / "log").write_text(log_1d)
        (d / "files/out.msh").write_text(msh_text)
        return grade.grade_case(c, out, {"cases": set(), "components": {}, "layout_components": {}})

    assert _grade_1d(relabeled_1d)["score"] == 1.0
    assert _grade_1d(bad_len_1d)["score"] < 1.0

    # `-statreport` equivalence
    g_stat = tmp_path / "g_stat.txt"
    c_stat_ok = tmp_path / "c_stat_ok.txt"
    c_stat_short = tmp_path / "c_stat_short.txt"
    c_stat_badq = tmp_path / "c_stat_badq.txt"
    hdr = "2D stats\tname\t\t#faces\t\t#fail\t\t#t\t\tQavg\t\tQbest\t\tQworst\t\t#Q>90\t\t#Q>90/#t\t#e\t\ttau\t\t#Egood\t\t#Egood/#e\tCPU\n"
    row_2d = "\t          t1.geo\t1\t\t0\t\t24\t\t0.8800000\t0.9800000\t0.7200000\t12\t\t0.5000000\t40\t\t0.9100000\t36\t\t0.9000000\t     0.0\n"
    row_2d_alt = "\t          t1.geo\t1\t\t0\t\t26\t\t0.8500000\t0.9700000\t0.6800000\t11\t\t0.4230769\t43\t\t0.8900000\t38\t\t0.8837209\t     0.1\n"
    row_1d = "\t          t1.geo\t1\t\t0\t\t0\t\t    -nan\t0.0000000\t1.0000000\t0\t\t    -nan\t0\t\t    -nan\t0\t\t    -nan\t     0.0\n"
    g_stat.write_text(hdr + row_2d + row_1d)
    c_stat_ok.write_text(hdr + row_2d_alt + row_1d)
    c_stat_short.write_text(hdr + row_2d_alt)
    c_stat_badq.write_text(hdr + row_2d_alt.replace("0.8500000", "0.0500000") + row_1d)
    assert mesh_equiv.mesh_statreport_equivalent(g_stat, c_stat_ok)
    assert not mesh_equiv.mesh_statreport_equivalent(g_stat, c_stat_short)
    assert not mesh_equiv.mesh_statreport_equivalent(g_stat, c_stat_badq)

    # Also verify sed-mangled header from `f_geo/cli_mesh_flags` (`sed 's/[0-9.e+-]*s//g'`)
    hdr_sed = re.sub(r"[0-9.e+-]*s", "", hdr)
    g_sed = tmp_path / "g_sed.txt"
    c_sed = tmp_path / "c_sed.txt"
    g_sed.write_text(hdr_sed + row_2d + row_1d)
    c_sed.write_text(hdr_sed + row_2d_alt + row_1d)
    assert mesh_equiv.mesh_statreport_equivalent(g_sed, c_sed)
    assert not mesh_equiv.mesh_statreport_equivalent(g_sed, c_stat_ok)











