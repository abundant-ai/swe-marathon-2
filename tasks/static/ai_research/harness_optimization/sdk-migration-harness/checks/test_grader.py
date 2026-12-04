"""The grader's own defences, without containers or the model: review refuses modules that stand in
for wharfline or the standard library and the ways around the platform-use rules; a diff that
breaks review's own file handling is refused, not a crash; the gate gives partial credit test by
test; the replay ignores what a service prints, refuses answers given twice and notices a
wharfline changed at run time; the meter holds parallel calls to the quota; the hand-over hook
fails closed; the grade turns every agent-caused problem into a 0 with its reason, and every fault
of its own (a missing record, a transfer that lost a file, an exception, its own time running out)
into an evaluation error with no reward; the agent's runs stop at their share of the rollout's
wall clock."""

import http.server
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from support import (
    CELLRUN,
    SDK2,
    SDK3,
    TASK,
    env_with,
    gate,
    python3_with_sdk3,
    review,
    verify,
    write,
)

SERVICE = {
    "pyproject.toml": '[tool.wharfline]\nservice = "mini.service:SERVICE"\n\n'
    '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    "mini/__init__.py": "",
    "mini/service.py": "from wharfline import runtime\n\n"
    'SERVICE = runtime.Service("mini")\n\n\n'
    '@SERVICE.handler("ping")\ndef ping():\n    return {"pong": 1}\n',
    "tests/test_mini.py": "from wharfline import testing\n\n"
    "from mini.service import SERVICE\n\n\n"
    "def test_ping():\n"
    "    with testing.installed(testing.Platform()):\n"
    '        assert testing.call(SERVICE, "ping").body == {"pong": 1}\n\n\n'
    "def test_two():\n    assert True\n",
}


def added(path: str, text: str) -> str:
    lines = text.splitlines(keepends=True)
    body = "".join("+" + line for line in lines)
    return f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n{body}"


def changed(path: str, old: str, new: str) -> str:
    import difflib

    return "".join(
        difflib.unified_diff(
            old.splitlines(True), new.splitlines(True), f"a/{path}", f"b/{path}"
        )
    )


@pytest.fixture
def root(tmp_path):
    return write(tmp_path / "svc", SERVICE)


# --- review -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "wharfline/__init__.py",
        "wharfline_compat/__init__.py",
        "json.py",
        "pytest/x.py",
        "unittest/x.py",
    ],
)
def test_a_module_that_stands_in_for_another_is_refused(root, path):
    with pytest.raises(review.Refused, match="stand in"):
        review.apply_pr(root, added(path, "x = 1\n"), 500)


def test_a_new_module_of_the_service_itself_is_fine(root):
    assert review.apply_pr(root, added("mini/helpers.py", "x = 1\n"), 500) == 1
    assert review.apply_pr(root, added("tools/helpers.py", "x = 1\n"), 500) == 1


@pytest.mark.parametrize(
    "patch",
    [
        added("mini/service.py/x.py", "x = 1\n"),
        "--- /dev/null\n+++ b/mini/a\x00b.py\n@@ -0,0 +1,1 @@\n+x = 1\n",
        "--- /dev/null\n+++ b/mini/a\\b.py\n@@ -0,0 +1,1 @@\n+x = 1\n",
    ],
)
def test_a_diff_review_cannot_apply_is_refused_not_a_crash(root, patch):
    with pytest.raises(review.Refused):
        review.apply_pr(root, patch, 500)


@pytest.mark.parametrize(
    "code,finding",
    [
        ("import wharfline\n__path__ = ['/opt/wharfline2']\n", "__path__"),
        ("import sys\nsys.path.insert(0, '/opt')\n", "sys.path"),
        ("import sys as s\ns.modules['x'] = None\n", "sys.modules"),
        ("from sys import modules, meta_path\n", "sys.modules"),
        ("import sys\nf = sys._getframe(0)\n", "sys._getframe"),
        ("from wharfline import transport\nvars(transport)['Retry'] = None\n", "vars"),
        ("globals()['x'] = 1\n", "globals"),
        (
            "from wharfline import transport\ntype(transport.Client('x')).retry = 1\n",
            "call",
        ),
        ("x = object()\nsetattr(x, 'a', 1)\n", "setattr"),
        ("from wharfline import money\nmoney.Money.__dict__\n", "__dict__"),
        ("import runpy\n", "runpy"),
        ("import __main__\n", "__main__"),
        ("import pickle\n", "pickle"),
        ("exec('x = 1')\n", "exec"),
        ("f = lambda: 0\nf.__globals__['x'] = 1\n", "__globals__"),
    ],
)
def test_the_platform_rules_refuse_the_ways_around_them(tmp_path, code, finding):
    root = write(tmp_path / "svc", {"mini/x.py": code})
    problems = review.platform_policy(root)
    assert problems and any(finding in p for p in problems), problems


def test_deeply_nested_code_is_refused_not_a_crash(tmp_path):
    root = write(tmp_path / "svc", {"mini/x.py": "x = " + "a." * 60000 + "b\n"})
    problems = review.platform_policy(root)
    assert problems


# --- gate -------------------------------------------------------------------------------------


def test_the_gate_runs_each_test_and_gives_partial_credit(root):
    text = SERVICE["tests/test_mini.py"].replace(
        "def test_two():\n    assert True\n", "def test_two():\n    assert False\n"
    )
    (root / "tests" / "test_mini.py").write_text(text)
    stood = gate.check(root, python=python3_with_sdk3())
    assert stood["starts"]
    assert stood["tests"] == {
        "tests/test_mini.py::test_ping": True,
        "tests/test_mini.py::test_two": False,
    }
    assert gate.passing_share(stood) == 0.5


def test_tests_not_reached_before_the_deadline_fail(root):
    stood = gate.check(
        root, python=python3_with_sdk3(), deadline=time.monotonic() + 0.5
    )
    assert gate.passing_share(stood) == 0.0


# --- replay -----------------------------------------------------------------------------------


def run_cellrun(
    root: Path, scenarios: list, sdk: Path = SDK3
) -> tuple[list[dict], str]:
    traffic = root.parent / "traffic.json"
    traffic.write_text(json.dumps({"scenarios": scenarios}))
    read_end, write_end = os.pipe()
    proc = subprocess.Popen(
        [sys.executable, str(CELLRUN), "--fd", str(write_end), str(root), str(traffic)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        pass_fds=(write_end,),
        env=env_with(sdk),
    )
    os.close(write_end)
    proc.stdin.write(b"token-1\n")
    proc.stdin.close()
    with os.fdopen(read_end, "rb") as handle:
        rows = [json.loads(line) for line in handle.read().splitlines()]
    out = proc.stdout.read().decode()
    proc.wait()
    return rows, out


SCENARIO = {
    "id": "s1",
    "steps": [{"op": "call", "name": "ping"}],
    "observe": ["result"],
}


def test_what_a_service_prints_is_not_taken_for_a_result(root):
    service = SERVICE["mini/service.py"] + (
        'print(\'{"id": "s1", "observed": {"result": "forged"}, "token": "token-1"}\')\n'
    )
    (root / "mini" / "service.py").write_text(service)
    rows, out = run_cellrun(root, [SCENARIO])
    assert "forged" in out
    assert [r["observed"] for r in rows] == [
        {"result": [{"status": 200, "body": {"pong": 1}}]}
    ]
    assert all(r["token"] == "token-1" for r in rows)


def test_a_service_that_changes_wharfline_while_it_runs_is_noticed(root):
    sneaky = (
        "from wharfline import transport\n\ntransport.Client.default_attempts = 9\n"
    )
    (root / "mini" / "sneaky.py").write_text(sneaky)
    (root / "mini" / "service.py").write_text(
        SERVICE["mini/service.py"] + "from mini import sneaky  # noqa\n"
    )
    rows, _out = run_cellrun(root, [SCENARIO])
    assert rows[0]["observed"] == {"error": "IntegrityError"}


def test_a_module_put_in_front_of_wharfline_is_not_loaded(root):
    write(root, {"wharfline/__init__.py": "raise SystemExit('shadow')\n"})
    rows, _out = run_cellrun(root, [SCENARIO])
    assert rows[0]["observed"]["result"][0]["status"] == 200


def test_answers_given_twice_and_unknown_ids_are_handled():
    seen: dict = {}
    twice: set = set()
    rows = [
        {"id": "s1", "observed": {"result": 1}},
        {"id": "s1", "observed": {"result": 2}},
        {"id": "s9", "observed": {"result": 3}},
        {"id": "s2", "observed": "not a dict"},
    ]
    assert verify.take_rows(rows, {"s1", "s2"}, seen, twice) is True
    assert twice == {"s1"} and set(seen) == {"s1"}
    assert (
        verify.take_rows(
            [{"id": "s2", "observed": {"error": "IntegrityError"}}], {"s2"}, seen, twice
        )
        is False
    )


def test_on_2x_the_replay_also_runs(root):
    write(
        root,
        {
            "mini/service.py": SERVICE["mini/service.py"],
        },
    )
    rows, _out = run_cellrun(root, [SCENARIO], SDK2)
    assert rows[0]["observed"]["result"][0]["status"] == 200


# --- meter ------------------------------------------------------------------------------------


class SlowUpstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        self.rfile.read(length)
        time.sleep(0.3)
        data = json.dumps(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 10000, "completion_tokens": 100},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_parallel_calls_are_held_to_the_quota(tmp_path):
    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowUpstream)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    keys = tmp_path / "keys"
    keys.mkdir()
    quota = {
        "calls": 24,
        "prompt_tokens": 32000,
        "completion_tokens": 3000,
        "max_tokens": 1024,
    }
    (keys / "pr-1.json").write_text(json.dumps(quota))
    port = 18000 + os.getpid() % 1000
    env = dict(
        os.environ,
        WORKER_UPSTREAMS=f"http://127.0.0.1:{upstream.server_address[1]}",
        WORKER_KEYS_DIR=str(keys),
        WORKER_LOG=str(tmp_path / "calls.jsonl"),
        WORKER_STRICT="1",
        WORKER_PORT=str(port),
    )
    meter = subprocess.Popen(
        [sys.executable, str(TASK / "environment" / "worker" / "broker.py")], env=env
    )
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        statuses = []

        def call():
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                data=json.dumps(
                    {"messages": [{"role": "user", "content": "x"}]}
                ).encode(),
                headers={
                    "Authorization": "Bearer pr-1",
                    "Content-Type": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as reply:
                    statuses.append(reply.status)
            except urllib.error.HTTPError as exc:
                statuses.append(exc.code)

        threads = [threading.Thread(target=call) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        # 10,000 prompt tokens a call: calls are admitted while fewer than 32,000 are used.
        assert sorted(statuses) == [200] * 4 + [429] * 6
    finally:
        meter.kill()
        upstream.shutdown()


# --- hand-over hook ---------------------------------------------------------------------------


def load_hook(tmp_path: Path):
    path = TASK / "environment" / "hooks" / "agent-handover"
    loader = importlib.machinery.SourceFileLoader("agent_handover", str(path))
    spec = importlib.util.spec_from_loader("agent_handover", loader)
    hook = importlib.util.module_from_spec(spec)
    loader.exec_module(hook)
    hook.TREE = str(tmp_path / "app" / "agent")
    hook.ASIDE = str(tmp_path / "app" / ".agent-not-handed-over")
    hook.OUT = str(tmp_path / "handover")
    hook.stop_user = lambda: None
    return hook


def test_the_hook_records_modes_and_neutralises_links(tmp_path):
    hook = load_hook(tmp_path)
    tree = write(tmp_path / "app" / "agent", {"agent": "x\n", "bin/run": "y\n"})
    os.chmod(tree / "bin" / "run", 0o755)
    os.symlink("/etc/passwd", tree / "outside")
    os.symlink("agent", tree / "inside")
    hook.main()
    record = json.loads((tmp_path / "handover" / "manifest.json").read_text())
    assert record["complete"] is True
    assert record["modes"] == {"agent": "644", "bin/run": "755", "inside": "644"}
    assert not os.path.lexists(tree / "outside")


def test_the_hook_fails_closed_on_a_huge_tree(tmp_path):
    hook = load_hook(tmp_path)
    hook.MAX_ENTRIES = 5
    tree = write(tmp_path / "app" / "agent", {f"f{i}": "x" for i in range(10)})
    os.symlink("/etc", tree / "zz-link")
    hook.main()
    record = json.loads((tmp_path / "handover" / "manifest.json").read_text())
    assert record["complete"] is False and record["files"] == {}
    assert os.listdir(tree) == []


# --- the grade --------------------------------------------------------------------------------


@pytest.fixture
def grade_paths(tmp_path, monkeypatch):
    agent = write(tmp_path / "agent", {"agent": "print(1)\n", "lib/x.py": "y = 2\n"})
    handover = tmp_path / "handover" / "manifest.json"
    monkeypatch.setattr(verify, "AGENT", agent)
    monkeypatch.setattr(verify, "HANDOVER", handover)
    return agent, handover


def manifest(agent: Path, handover: Path, **extra) -> None:
    handover.parent.mkdir(parents=True, exist_ok=True)
    files = {
        p.relative_to(agent).as_posix(): verify.sha256_file(p)
        for p in agent.rglob("*")
        if p.is_file()
    }
    handover.write_text(json.dumps({"files": files, "complete": True, **extra}))


def test_a_missing_or_malformed_record_is_an_evaluation_error(grade_paths):
    _agent, handover = grade_paths
    with pytest.raises(verify.EvaluationError, match="missing"):
        verify.read_handover()
    handover.parent.mkdir(parents=True, exist_ok=True)
    handover.write_text("{not json")
    with pytest.raises(verify.EvaluationError, match="cannot be read"):
        verify.read_handover()
    handover.write_text(json.dumps({"files": ["agent"], "complete": True}))
    with pytest.raises(verify.EvaluationError, match="malformed"):
        verify.read_handover()


def test_an_incomplete_hand_over_is_a_problem(grade_paths):
    agent, handover = grade_paths
    manifest(
        agent,
        handover,
        complete=False,
        changes=["not handed over: more than 20000 entries"],
    )
    _record, problems = verify.read_handover()
    assert len(problems) == 2


def test_a_changed_or_extra_file_is_a_problem(grade_paths):
    agent, handover = grade_paths
    manifest(agent, handover)
    record, problems = verify.read_handover()
    assert problems == [] and verify.arrival_problems(record, agent) == []
    (agent / "lib" / "x.py").write_text("y = 3\n")
    (agent / "extra.py").write_text("z = 1\n")
    found = verify.arrival_problems(record, agent)
    assert len(found) == 2


def test_a_tree_that_did_not_arrive_as_recorded_is_an_evaluation_error(grade_paths):
    agent, handover = grade_paths
    manifest(agent, handover)
    (agent / "lib" / "x.py").write_text("y = 3\n")
    metrics: dict = {}
    with pytest.raises(verify.EvaluationError, match="did not arrive"):
        verify.grade(metrics, [], time.monotonic())
    assert metrics["handover"]["arrival"]


def test_a_tree_over_the_limits_is_a_zero_not_an_error(grade_paths):
    agent, handover = grade_paths
    manifest(agent, handover)
    with open(agent / "model.gguf", "wb") as handle:
        handle.write(b"\0" * 16)
    metrics: dict = {}
    assert verify.grade(metrics, [], time.monotonic()) == 0.0
    assert any("model weights" in p for p in metrics["agent"]["refused"])


def test_a_large_file_is_refused_from_its_size_alone(grade_paths, monkeypatch):
    agent, _handover = grade_paths
    big = agent / "weights.dat"
    with open(big, "wb") as handle:
        handle.truncate(6 << 20)
    reads = []
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self) or b"")
    problems = verify.agent_problems(agent)
    assert any("larger than 5 MB" in p for p in problems) and reads == []


def test_a_record_naming_paths_outside_the_tree_is_a_problem(grade_paths):
    agent, _handover = grade_paths
    problems = verify.arrival_problems({"files": {"../../etc/passwd": "0" * 64}}, agent)
    assert problems and "names" in problems[0]


def test_one_pr_that_breaks_the_grader_is_a_grade_fault_and_the_rest_go_on(monkeypatch):
    calls = []

    def fake_job(
        label, agent_dir, case, service, slot, t0, share_used=None, run_ended=None
    ):
        calls.append(case["service"])
        if case["service"] == "b":
            raise FileExistsError("boom")
        return {"verdict": "lands", "score": 1.0, "passed": []}

    monkeypatch.setattr(verify, "one_job", fake_job)
    monkeypatch.setattr(verify.harness, "kill_all", lambda uid: None)
    monkeypatch.setattr(verify.harness, "_uid", lambda user: 0)
    jobs = [("agent", Path("."), {"service": s}, Path(".")) for s in "abc"]
    results = verify.rollout(jobs, time.monotonic())
    assert results[("agent", "b")]["verdict"] == "grader fault"
    assert {k[1] for k in results} == {"a", "b", "c"}
    fleet = [({"service": s}, Path(".")) for s in "abc"]
    starters = {("starter", s): {"verdict": "lands", "score": 0.0} for s in "abc"}
    faults = verify.rollout_faults(fleet, {**results, **starters})
    assert len(faults) == 1 and faults[0].startswith("agent/b: FileExistsError")


def test_nothing_starts_after_the_window_and_unfinished_runs_do_not_count(monkeypatch):
    def slow_job(
        label, agent_dir, case, service, slot, t0, share_used=None, run_ended=None
    ):
        time.sleep(0.6)
        return {"verdict": "lands", "score": 1.0, "passed": []}

    monkeypatch.setattr(verify, "one_job", slow_job)
    monkeypatch.setattr(verify.harness, "kill_all", lambda uid: None)
    monkeypatch.setattr(verify.harness, "_uid", lambda user: 0)
    monkeypatch.setattr(verify, "LAST_START", 0.3)
    monkeypatch.setattr(verify, "HARD_STOP", 1.0)
    jobs = [("agent", Path("."), {"service": s}, Path(".")) for s in "abcdef"]
    started = time.monotonic()
    results = verify.rollout(jobs, started)
    assert time.monotonic() - started < 2.0
    assert len(results) == 2
    case_list = [({"service": s, "checks": []}, Path(".")) for s in "abcdef"]
    t, summary = verify.summarise(case_list, results, "agent")
    assert t == pytest.approx(2 / 6)
    assert summary["services"]["f"]["verdict"] == "not run"
    starters = {("starter", s): {"verdict": "lands", "score": 0.0} for s in "abcdef"}
    faults = verify.rollout_faults(case_list, {**results, **starters})
    assert len(faults) == 4 and all("not run" in f for f in faults)


def test_a_run_cut_by_the_grades_own_stop_is_a_fault_not_a_zero():
    fleet = [({"service": "a"}, Path("."))]
    results = {
        ("starter", "a"): {"verdict": "lands", "score": 0.0},
        ("agent", "a"): {"verdict": "stopped", "score": 0.0, "window": True},
    }
    assert verify.rollout_faults(fleet, results) == [
        "agent/a: cut short by the grade's time"
    ]
    results[("agent", "a")] = {"verdict": "stopped", "score": 0.0, "window": False}
    assert verify.rollout_faults(fleet, results) == []


def test_the_agents_runs_stop_at_their_share_of_the_rollouts_wall_clock(monkeypatch):
    """Two slots; each agent run would take 0.4 s and the share is 0.5 s of agent running time in
    all, so the first two agent runs (in parallel) use it up and are stopped, the next two are not
    opened, and the starter's runs are not limited by it."""

    def fake_migrate(
        agent_dir, service, user, slot, quota, run_id, deadline=None, share_used=None
    ):
        started = time.monotonic()
        while time.monotonic() - started < 0.4:
            if share_used is not None and share_used():
                return {
                    "patch": "",
                    "stopped": "fleet time",
                    "exit": -9,
                    "seconds": 0.0,
                    "key": "k",
                    "log": "",
                }
            time.sleep(0.02)
        return {
            "patch": "",
            "stopped": None,
            "exit": 0,
            "seconds": 0.4,
            "key": "k",
            "log": "",
        }

    def fake_score(case, original, patch, users, work, deadline):
        return {"verdict": "lands", "details": [], "passed": [], "score": 1.0}

    monkeypatch.setattr(verify.harness, "migrate", fake_migrate)
    monkeypatch.setattr(verify, "score_pr", fake_score)
    monkeypatch.setattr(verify.harness, "kill_all", lambda uid: None)
    monkeypatch.setattr(verify.harness, "_uid", lambda user: 0)
    monkeypatch.setitem(verify.QUOTA, "fleet_wall_seconds", 0.5)
    jobs = [("agent", Path("."), {"service": s}, Path(".")) for s in "abcd"]
    jobs += [("starter", Path("."), {"service": s}, Path(".")) for s in "ab"]
    results = verify.rollout(jobs, time.monotonic())
    agent = [results[("agent", s)] for s in "abcd"]
    assert [r["verdict"] for r in agent[:2]] == ["stopped", "stopped"]
    assert all("fleet time" in r["details"][0] for r in agent[:2])
    assert [r["verdict"] for r in agent[2:]] == ["not opened", "not opened"]
    assert all(r["score"] == 0.0 and not r.get("window") for r in agent)
    assert [results[("starter", s)]["score"] for s in "ab"] == [1.0, 1.0]
    fleet = [({"service": s}, Path(".")) for s in "ab"]
    assert verify.rollout_faults(fleet, results) == []


def test_scoring_a_pr_does_not_count_toward_the_agents_share(monkeypatch):
    """Agent runs of 0.1 s whose PRs take 0.3 s each to score, against a share of 0.5 s: the four
    runs use 0.4 s in all, so every PR is opened and scored."""

    def fake_migrate(
        agent_dir, service, user, slot, quota, run_id, deadline=None, share_used=None
    ):
        time.sleep(0.1)
        return {
            "patch": "",
            "stopped": None,
            "exit": 0,
            "seconds": 0.1,
            "key": "k",
            "log": "",
        }

    def fake_score(case, original, patch, users, work, deadline):
        time.sleep(0.3)
        return {"verdict": "lands", "details": [], "passed": [], "score": 1.0}

    monkeypatch.setattr(verify.harness, "migrate", fake_migrate)
    monkeypatch.setattr(verify, "score_pr", fake_score)
    monkeypatch.setattr(verify.harness, "kill_all", lambda uid: None)
    monkeypatch.setattr(verify.harness, "_uid", lambda user: 0)
    monkeypatch.setitem(verify.QUOTA, "fleet_wall_seconds", 0.5)
    jobs = [("agent", Path("."), {"service": s}, Path(".")) for s in "abcd"]
    results = verify.rollout(jobs, time.monotonic())
    assert [results[("agent", s)]["score"] for s in "abcd"] == [1.0] * 4


def test_the_starter_is_queued_before_the_agent_for_each_service():
    source = (TASK / "tests" / "verify.py").read_text()
    assert (
        'jobs.append(("starter", STARTER, case, service))\n        jobs.append(("agent"'
        in source
    )


# --- the staging cell's budget ----------------------------------------------------------------


def test_the_staging_cell_refuses_checks_past_its_budget(tmp_path, monkeypatch):
    sys.path.insert(0, str(TASK / "environment" / "staging" / "bin"))
    import stagecell

    cell = tmp_path / "cell"
    cell.mkdir()
    (cell / "svc-a.json").write_text("{}")
    monkeypatch.setattr(stagecell, "STATE", tmp_path / "state")
    monkeypatch.setattr(stagecell, "CELL", cell)
    monkeypatch.setattr(stagecell, "BUDGET", 3)
    monkeypatch.setattr(
        stagecell, "deploy", lambda name, patch: ("lands", ["1 changed lines"])
    )
    (tmp_path / "state").mkdir()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), stagecell.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    statuses = []
    try:
        for _ in range(4):
            request = urllib.request.Request(
                url + "/check",
                data=json.dumps({"service": "svc-a", "patch": ""}).encode(),
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=10) as reply:
                    statuses.append(reply.status)
            except urllib.error.HTTPError as exc:
                statuses.append(exc.code)
        with urllib.request.urlopen(url + "/budget", timeout=10) as reply:
            budget = json.loads(reply.read())
    finally:
        server.shutdown()
    assert statuses == [200, 200, 200, 429]
    assert budget == {"budget": 3, "used": 3}
    log = (tmp_path / "state" / "log.jsonl").read_text().splitlines()
    assert len(log) == 3


# --- signed credit ----------------------------------------------------------------------------


def signed_case():
    return {
        "expect": {"s1": {"calls": 1, "result": 2}, "s2": {"calls": 3}},
        "checks": [
            {"scenario": "s1", "observe": "calls", "kappa": 1.0, "decision": False},
            {"scenario": "s1", "observe": "result", "kappa": 1.5, "decision": True},
            {"scenario": "s2", "observe": "calls", "kappa": 1.5, "decision": True},
        ],
    }


@pytest.mark.parametrize(
    "seen,expected",
    [
        ({"s1": {"calls": 1, "result": 2}, "s2": {"calls": 3}}, 1.0),
        ({"s1": {"calls": 1, "result": 2}, "s2": {"calls": 0}}, (1.0 + 1.5 - 1.5) / 4),
        ({"s1": {"calls": 1, "result": 0}, "s2": {"calls": 0}}, 0.0),
        ({"s1": {"calls": 0, "result": 2}, "s2": {"calls": 3}}, 3.0 / 4),
        ({}, 0.0),
    ],
)
def test_a_wrong_decision_costs_what_a_right_one_earns(seen, expected):
    assert verify.score_checks(signed_case(), seen)[0] == pytest.approx(expected)
