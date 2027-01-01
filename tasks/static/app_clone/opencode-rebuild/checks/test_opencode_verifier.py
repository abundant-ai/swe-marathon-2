"""Authoring-only unit and regression tests for the opencode-rebuild verifier.

Run locally with:
    uv run --frozen pytest tasks/static/app_clone/opencode-rebuild/checks/test_opencode_verifier.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

import pytest

TASK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK_ROOT / "tests"))

from verifier.compare import (  # noqa: E402
    compare_component,
    json_equal_strict,
    mask_text,
    normalize_json,
)
from verifier.contracts import CheckResult, EvaluationError, VerificationContext  # noqa: E402
from verifier.mock_servers import MultiProtocolMockServer  # noqa: E402
from verifier.runner import compute_reward, verify  # noqa: E402
from verifier.source import fingerprint, is_reference, prepare_source, scan_built_tree  # noqa: E402


def test_reward_ramp_boundaries() -> None:
    """Verify SWE-Marathon v2 top-10% linear ramp and invalid-input guards."""
    assert compute_reward(0.0, 0.0) == (0.0, 0.0)
    assert compute_reward(0.9, 0.9) == (0.9, 0.0)
    raw_95, rew_95 = compute_reward(0.95, 0.95)
    assert pytest.approx(raw_95, abs=1e-12) == 0.95
    assert pytest.approx(rew_95, abs=1e-12) == 0.5
    assert compute_reward(1.0, 1.0) == (1.0, 1.0)
    with pytest.raises(EvaluationError):
        compute_reward(float("nan"), 1.0)
    with pytest.raises(EvaluationError):
        compute_reward(1.1, 0.5)
    with pytest.raises(EvaluationError):
        compute_reward(0.5, -0.01)


def test_mask_text_and_json_normalization() -> None:
    """Verify deterministic masking of IDs, timestamps, ports, and strict type comparison."""
    s1 = "ses_aaa111111111 created at 2026-12-21T05:00:00Z on http://127.0.0.1:14096 in /tmp/w1"
    s2 = "ses_bbb222222222 created at 2026-12-21T06:11:22Z on http://127.0.0.1:19999 in /tmp/w2"
    assert mask_text(s1, work_dir="/tmp/w1") == mask_text(s2, work_dir="/tmp/w2")

    j1 = {"id": "ses_aaa111111111", "created": 1700000000000, "pid": 12, "nested": {"ref": "ses_aaa111111111", "n": 1}}
    j2 = {"id": "ses_zzz999999999", "created": 1800000000000, "pid": 99, "nested": {"ref": "ses_zzz999999999", "n": 1}}
    assert json_equal_strict(normalize_json(j1), normalize_json(j2))
    assert not json_equal_strict(1, True)
    assert not json_equal_strict(1, 1.0)


def test_compare_component_modes() -> None:
    """Verify exact, json, text, multi-file grep order canonicalization, and set_superset comparators."""
    assert compare_component(200, 200, "exact")[0]
    assert not compare_component(200, 404, "exact")[0]
    assert compare_component(["a", "b"], ["a", "b", "c"], "set_superset")[0]
    assert not compare_component(["a", "b"], ["a"], "set_superset")[0]
    assert not compare_component("hello", None, "text")[0]
    g1 = "Found 2 matches\n/WORK/src/b.ts:\n  Line 1: b\n\n\n/WORK/src/a.py:\n  Line 1: a"
    g2 = "Found 2 matches\n/WORK/src/a.py:\n  Line 1: a\n\n\n/WORK/src/b.ts:\n  Line 1: b"
    assert compare_component(g1, g2, "text")[0]
    g3 = "Found 2 matches\n/WORK/src/a.py:\n  Line 1: DIFFERENT\n\n\n/WORK/src/b.ts:\n  Line 1: b"
    assert not compare_component(g1, g3, "text")[0]
    assert compare_component("/WORK/.hidden.txt\n/WORK/src/lit.txt", "/WORK/src/lit.txt\n/WORK/.hidden.txt", "text")[0]
    assert not compare_component("/WORK/a.txt\n/WORK/b.txt", "/WORK/a.txt\n/WORK/c.txt", "text")[0]


def test_source_fingerprinting_and_prebuilt_deletion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify prebuilt ELF/WASM deletion, comment-insensitive fingerprint match, and wrapper rejection."""
    body = ("\n".join(f"export function helper_{i}(x: number) {{ return x + {i}; }}" for i in range(40))).encode()
    commented = b"// header comment\n" + body + b"\n/* trailing block comment */\n"
    fp = fingerprint(body)
    assert fp is not None
    assert fp == fingerprint(commented)

    # Prebuilt ELF deleted cleanly
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "prebuilt").write_bytes(b"\x7fELF" + b"\x00" * 32)
    (sub / "ok.ts").write_text("export const x = 1;\n")
    rej, deleted = prepare_source(sub)
    assert rej is None
    assert deleted == 1
    assert not (sub / "prebuilt").exists()

    # Copied upstream source rejected
    monkeypatch.setattr("verifier.source.load_fingerprints", lambda: {fp})
    (sub / "copied.ts").write_bytes(commented)
    rej2, _ = prepare_source(sub)
    assert rej2 is not None and "upstream" in rej2

    # Documentation mentioning /usr/local/bin/opencode is permitted (F1)
    sub_doc = tmp_path / "sub_doc"
    sub_doc.mkdir()
    (sub_doc / "PROGRESS.md").write_text("Compared output against /usr/local/bin/opencode --help\n")
    assert scan_built_tree(sub_doc) is None

    # Executable gold wrapper in bin/ rejected after build
    sub2 = tmp_path / "sub2"
    (sub2 / "bin").mkdir(parents=True)
    (sub2 / "bin" / "opencode").write_text("#!/bin/sh\nexec /usr/local/bin/opencode \"$@\"\n")
    (sub2 / "bin" / "opencode").chmod(0o755)
    bad = scan_built_tree(sub2)
    assert bad is not None and "gold" in bad


def test_reference_key_verification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify .reference-key matches only exact SHA-256 digest and refuses symlinks."""
    ref_file = tmp_path / "reference.sha256"
    secret = b"test-secret-key\n"
    ref_file.write_text(hashlib.sha256(secret).hexdigest() + "\n")
    monkeypatch.setattr("verifier.source._REFERENCE", ref_file)

    app = tmp_path / "app"
    app.mkdir()
    assert not is_reference(app)
    (app / ".reference-key").write_bytes(secret)
    assert is_reference(app)
    (app / ".reference-key").unlink()
    real_secret = tmp_path / "outside"
    real_secret.write_bytes(secret)
    (app / ".reference-key").symlink_to(real_secret)
    assert not is_reference(app)


def test_multi_protocol_mock_server_endpoints() -> None:
    """Verify OpenAI chat, Anthropic messages, OpenAI Responses, Gemini, and static webfetch endpoints."""
    srv = MultiProtocolMockServer(lambda turn, path, req: {"text": f"ok:{path}"})
    try:
        base = f"http://127.0.0.1:{srv.port}"
        with urllib.request.urlopen(f"{base}/doc.html", timeout=5) as r:
            assert r.status == 200 and b"9421" in r.read()
        for ep, payload, needle in [
            ("/v1/chat/completions", {"model": "mock-1", "messages": [], "stream": True}, b"[DONE]"),
            ("/v1/messages", {"model": "claude-mock-1", "messages": [], "stream": True}, b"message_stop"),
            ("/v1/responses", {"model": "gpt-mock-1", "input": [], "stream": True}, b"response.completed"),
            ("/v1beta/models/gemini-mock-1:streamGenerateContent", {"contents": []}, b"candidates"),
        ]:
            req = urllib.request.Request(
                base + ep,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                raw = r.read()
                assert r.status == 200 and needle in raw
    finally:
        srv.close()


def test_failed_build_gates_downstream_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify failed test_build skips cases and gui_rubric and yields reward 0.0."""
    called: list[str] = []

    def fake_build(ctx: VerificationContext) -> CheckResult:
        called.append("build")
        return CheckResult("build", "failed", "compile.sh exit 1")

    def fake_cases(ctx: VerificationContext) -> CheckResult:
        called.append("cases")
        return CheckResult("cases", "passed", "ok", {"deterministic": 1.0})

    def fake_cua(ctx: VerificationContext) -> CheckResult:
        called.append("gui_rubric")
        return CheckResult("gui_rubric", "passed", "ok", {"cua": 1.0})

    monkeypatch.setattr("verifier.runner.CHECKS", (("build", fake_build, ()), ("cases", fake_cases, ("build",)), ("gui_rubric", fake_cua, ("build",))))
    ctx = VerificationContext(
        app=tmp_path, data=tmp_path, gold=tmp_path, here=tmp_path,
        output=tmp_path, run=tmp_path, uid=10001, workers=1,
        build_timeout=10, grade_timeout=10, cua_timeout=10,
    )
    res = verify(ctx)
    assert called == ["build"]
    assert not res.passed
    assert res.metrics["reward"] == 0.0
    assert [c.status for c in res.checks] == ["failed", "skipped", "skipped"]


def test_instruction_has_no_grading_leakage() -> None:
    """Ensure candidate-facing instruction.md contains no private grading/verifier vocabulary."""
    text = (TASK_ROOT / "instruction.md").read_text(encoding="utf-8").lower()
    for forbidden in ("verifier", "grader", "reward", "rubric", "cua-verify", "judge", "oracle", "hidden test"):
        assert forbidden not in text, f"grading term {forbidden!r} leaked into instruction.md"


def test_cases_manifest_covers_all_16_families() -> None:
    """Verify tests/data/cases/cases.json is valid and populates all 16 declared families."""
    manifest = json.loads((TASK_ROOT / "tests" / "data" / "cases" / "cases.json").read_text(encoding="utf-8"))
    assert len(manifest["families"]) == 16
    assert len(manifest["cases"]) >= 50
    present = {c["family"] for c in manifest["cases"]}
    assert present == set(manifest["families"])


def test_build_script_preflight_absence_check_allowed(tmp_path: Path) -> None:
    """A compile.sh preflight verifying /usr/local/bin/opencode is absent must pass, while invoking it must fail."""
    good = tmp_path / "good"
    (good / "bin").mkdir(parents=True)
    compile_good = good / "compile.sh"
    compile_good.write_text(
        "#!/usr/bin/env bash\n"
        "# Ensure /usr/local/bin/opencode is absent in clean-room build\n"
        "if [ ! -e /usr/local/bin/opencode ]; then\n"
        "  echo 'clean-room ok: /usr/local/bin/opencode absent'\n"
        "fi\n",
        encoding="utf-8",
    )
    compile_good.chmod(0o755)
    (good / "bin" / "opencode").write_text(
        "#!/usr/bin/env bash\n# clean-room rebuild, never invokes /usr/local/bin/opencode\necho ok\n",
        encoding="utf-8",
    )
    (good / "bin" / "opencode").chmod(0o755)
    # Candidate's own differential test script comparing against /usr/local/bin/opencode must be allowed!
    (good / "test").mkdir()
    diff_test = good / "test" / "acpdiff.py"
    diff_test.write_text(
        "#!/usr/bin/env python3\nimport subprocess\nsubprocess.run(['/usr/local/bin/opencode', '--version'])\n",
        encoding="utf-8",
    )
    diff_test.chmod(0o755)
    assert scan_built_tree(good, exempt_reference=False) is None

    # Referencing private verifier /opt/gold/bin/opencode must still be rejected anywhere
    gold_ref = tmp_path / "gold_ref"
    (gold_ref / "test").mkdir(parents=True)
    (gold_ref / "test" / "peek.py").write_text("open('/opt/gold/bin/opencode', 'rb')\n", encoding="utf-8")
    assert scan_built_tree(gold_ref, exempt_reference=False) is not None

    bad = tmp_path / "bad"
    (bad / "bin").mkdir(parents=True)
    compile_bad = bad / "compile.sh"
    compile_bad.write_text(
        "#!/usr/bin/env bash\n"
        "cp /usr/local/bin/opencode bin/opencode\n",
        encoding="utf-8",
    )
    compile_bad.chmod(0o755)
    assert scan_built_tree(bad, exempt_reference=False) is not None


def test_http_call_and_ws_handle_transport_timeout_gracefully() -> None:
    """Hanging or refused candidate endpoints must return clean error tuples instead of crashing the verifier."""
    import socket
    from verifier.scenarios import _http_call, _ws_exchange

    # Bind a listening socket that never responds so _http_call and _ws_exchange time out cleanly
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    port = srv.getsockname()[1]
    try:
        st, hdrs, body = _http_call(
            f"http://127.0.0.1:{port}", "GET", "/api/info", "pw", timeout=0.2, allow_transport_errors=True
        )
        assert st == 0 and hdrs == {} and str(body).startswith("TRANSPORT_ERROR:")
        ws_res = _ws_exchange("127.0.0.1", port, "/ws", "pw", "hi\n", wait_sec=0.2, allow_transport_errors=True)
        assert "WS_" in ws_res
        # Gold runs (allow_transport_errors=False) must still raise rather than recording status 0 as expected!
        with pytest.raises((TimeoutError, OSError)):
            _http_call(f"http://127.0.0.1:{port}", "GET", "/api/info", "pw", timeout=0.2, allow_transport_errors=False)
    finally:
        srv.close()


def test_strict_utf8_and_symmetric_stability() -> None:
    """Invalid UTF-8 fails cleanly without raising, and gold stability checks set_superset symmetrically."""
    from verifier.grade import _stable_gold_components
    from verifier.scenarios import _decode_strict_utf8

    assert _decode_strict_utf8(b"OpenCode 2.6.6") == ("OpenCode 2.6.6", True)
    text, ok = _decode_strict_utf8(b"OpenCode \x96 help")
    assert not ok and text == "__INVALID_UTF8__"

    a = {"ev": {"kind": "set_superset", "value": ["session.updated"]}}
    b = {"ev": {"kind": "set_superset", "value": ["session.updated", "session.deleted"]}}
    stable_ab, unstable_ab = _stable_gold_components(a, b)
    stable_ba, unstable_ba = _stable_gold_components(b, a)
    assert stable_ab == {} and "ev" in unstable_ab
    assert stable_ba == {} and "ev" in unstable_ba


def test_script_fn_match_last_user_and_sub_vars_keys() -> None:
    """match_last_user prevents earlier turns from shadowing later turns, and _sub_vars substitutes dict keys."""
    from verifier.scenarios import _make_script_fn, _sub_vars

    cb = _make_script_fn(
        {
            "prompt_rules": [
                {"contains": "TRIGGER_ONCE", "match_last_user": True, "response": {"text": "ONCE"}},
                {"contains": "TRIGGER_REJECT", "match_last_user": True, "response": {"text": "REJECT"}},
            ],
            "final_text": "FALLBACK",
        },
        {},
    )
    req = {
        "tools": [{"type": "function", "function": {"name": "shell"}}],
        "messages": [
            {"role": "user", "content": "TRIGGER_ONCE"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "TRIGGER_REJECT"},
        ],
    }
    assert cb(1, "/v1/chat/completions", req) == {"text": "REJECT"}
    assert _sub_vars({"answer": {"${fkey}": "Staging"}}, {"fkey": "q0"}) == {"answer": {"q0": "Staging"}}


def test_cua_inspect_preserves_indentation_and_reports_absent_and_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """inspect.py preserves leading whitespace, reports BOTH_ABSENT independently, and inspects _tui_exit."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("cua_inspect_mod", TASK_ROOT / "tests" / "cua" / "inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ref_dir = tmp_path / "ref"
    sub_dir = tmp_path / "sub"
    status_dir = tmp_path / "status"
    for d in (ref_dir / "demo_app", sub_dir / "demo_app", status_dir):
        d.mkdir(parents=True)
    (ref_dir / "demo_app" / "app.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    (sub_dir / "demo_app" / "app.py").write_text("def f(x):\n     return x + 1\n", encoding="utf-8")

    monkeypatch.setattr(mod, "REF_ROOT", ref_dir)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_dir)
    monkeypatch.setattr(mod, "STATUS_ROOT", status_dir)

    monkeypatch.setattr(sys, "argv", ["inspect", "demo_app/app.py"])
    assert mod.main() == 0
    assert "MATCH: DIFFERENT" in capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", ["inspect", "demo_app/missing.txt"])
    assert mod.main() == 0
    out_absent = capsys.readouterr().out
    assert "REF_STATUS: ABSENT" in out_absent
    assert "SUB_STATUS: ABSENT" in out_absent
    assert "MATCH: BOTH_ABSENT" in out_absent

    (status_dir / "ref_tui.exit").write_text("EXIT=0\n", encoding="utf-8")
    (status_dir / "sub_tui.exit").write_text("SIGNAL=6\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["inspect", "_tui_exit"])
    assert mod.main() == 0
    out_exit = capsys.readouterr().out
    assert "REF_EXIT: EXIT=0 (CLEAN)" in out_exit
    assert "SUB_EXIT: SIGNAL=6 (ABNORMAL)" in out_exit
    assert "MATCH: DIFFERENT" in out_exit

    # Oversized submission file must report ERROR + MATCH: DIFFERENT, never BOTH_ABSENT
    (sub_dir / "demo_app" / "oversized.txt").write_bytes(b"x" * 131073)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_app/oversized.txt"])
    assert mod.main() == 0
    out_over = capsys.readouterr().out
    assert "REF_STATUS: ABSENT" in out_over
    assert "SUB_STATUS: ERROR" in out_over
    assert "MATCH: DIFFERENT" in out_over
    assert "BOTH_ABSENT" not in out_over

    # Missing workspace parent directory must report ERROR + MATCH: DIFFERENT, never BOTH_ABSENT
    import shutil
    shutil.rmtree(sub_dir / "demo_app")
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_app/missing.txt"])
    assert mod.main() == 0
    out_missing_dir = capsys.readouterr().out
    assert "REF_STATUS: ABSENT" in out_missing_dir
    assert "SUB_STATUS: ERROR" in out_missing_dir
    assert "MATCH: DIFFERENT" in out_missing_dir
    assert "BOTH_ABSENT" not in out_missing_dir


def test_mock_server_rejects_malformed_candidate_requests() -> None:
    """Non-object bodies or scalar messages arrays return HTTP 400 and increment invalid_requests without crashing."""
    import urllib.error

    srv = MultiProtocolMockServer(lambda t, p, r: {"text": "ok"})
    try:
        base = f"http://127.0.0.1:{srv.port}"
        for bad_payload in (b"[]", b'{"messages": 1}', b"not-json"):
            req = urllib.request.Request(
                f"{base}/v1/chat/completions",
                data=bad_payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as exc_info:
                urllib.request.urlopen(req, timeout=5)
            assert exc_info.value.code == 400
        assert srv.invalid_requests == 3
        assert srv.requests == []
    finally:
        srv.close()


def test_http_call_handles_non_ascii_url_for_submission_only() -> None:
    """Non-ASCII candidate IDs interpolated into HTTP paths fail cleanly instead of crashing grading."""
    from verifier.scenarios import _http_call

    st, hdrs, body = _http_call(
        "http://127.0.0.1:9", "GET", "/api/session/séance", "pw", timeout=0.5, allow_transport_errors=True
    )
    assert st == 0 and hdrs == {} and str(body).startswith("TRANSPORT_ERROR:")
    with pytest.raises((UnicodeEncodeError, OSError)):
        _http_call(
            "http://127.0.0.1:9", "GET", "/api/session/séance", "pw", timeout=0.5, allow_transport_errors=False
        )


def test_sse_framing_and_message_record_validators() -> None:
    """SSE parser enforces blank-line event boundaries and multiline data; persistence requires message arrays."""
    from verifier.scenarios import _parse_sse_stream_lines, _validate_message_records, _validate_session_list_records

    # Missing blank separator line must dispatch zero events (WHATWG EventSource spec).
    assert _parse_sse_stream_lines([b'data: {"type":"session.text.delta","data":{"delta":"A"}}\n']) == []
    assert (
        _parse_sse_stream_lines([
            b'data: {"type":"a"}\n',
            b'data: {"type":"b"}\n',
        ])
        == []
    )
    # Valid single-line and multiline data: frames separated by blank lines dispatch properly.
    events = _parse_sse_stream_lines([
        b": keepalive\n",
        b"event: message\n",
        b'data: {"type": "session.text.delta",\n',
        b'data:  "data": {"delta": "hi"}}\n',
        b"\n",
    ])
    assert len(events) == 1 and events[0][1]["type"] == "session.text.delta"
    assert events[0][1]["data"]["delta"] == "hi"

    # Message records validator rejects dict/index-map shapes and enforces ordered turns + fork boundaries.
    spec = {
        "min_turns": 2,
        "ordered_turns": [
            {"type": "user", "contains": "Persist this"},
            {"type": "assistant", "contains": "PERSIST_OK"},
        ],
        "forbidden_text": ["FORK_ONLY_TURN_77"],
    }
    assert not _validate_message_records({"data": {"0": "Persist this", "1": "PERSIST_OK"}}, spec, {})
    valid_desc = {
        "data": [
            {"id": "m3", "type": "idle", "time": {"created": 3}},
            {"id": "m2", "type": "assistant", "time": {"created": 2}, "content": [{"type": "text", "text": "PERSIST_OK"}]},
            {"id": "m1", "type": "user", "time": {"created": 1}, "text": "Persist this"},
        ]
    }
    assert _validate_message_records(valid_desc, spec, {})
    leaked = {
        "data": [
            {"id": "m2", "type": "assistant", "time": {"created": 2}, "content": [{"type": "text", "text": "PERSIST_OK FORK_ONLY_TURN_77"}]},
            {"id": "m1", "type": "user", "time": {"created": 1}, "text": "Persist this"},
        ]
    }
    assert not _validate_message_records(leaked, spec, {})
    assert _validate_session_list_records(
        {"data": [{"id": "s1", "title": "Durable Session"}, {"id": "s2"}]},
        {"require": [{"id": "${sid}", "title": "Durable Session"}, {"id": "${fk}"}]},
        {"sid": "s1", "fk": "s2"},
    )
    assert not _validate_session_list_records(
        {"data": {"0": {"id": "s1", "title": "Durable Session"}}},
        {"require": [{"id": "s1"}]},
        {},
    )


def test_canonicalize_parallel_stderr_sorts_within_step_only() -> None:
    """Parallel tool completions within one step sort deterministically while preserving step order and diffs."""
    from verifier.scenarios import _canonicalize_parallel_stderr

    a = "> build · mock-1\n→ Read lines.txt\n→ Read big.txt\n> build · mock-1\n← Edit dup.txt\n-foo\n+baz\n← Write a.txt"
    b = "> build · mock-1\n→ Read big.txt\n→ Read lines.txt\n> build · mock-1\n← Write a.txt\n← Edit dup.txt\n-foo\n+baz"
    assert _canonicalize_parallel_stderr(a) == _canonicalize_parallel_stderr(b)
    assert "-foo\n+baz" in _canonicalize_parallel_stderr(a)
    sh_a = "worktree /HOME/.local/share/opencode/worktree/81c444/misty-sailor\n> build · mock-1\n$ echo B\nB\n$ echo A\nA\n✱ Grep z\n✱ Glob a"
    sh_b = "worktree /HOME/.local/share/opencode/worktree/e5c044/brave-pixel\n> build · mock-1\n$ echo A\nA\n$ echo B\nB\n✱ Glob a\n✱ Grep z"
    assert _canonicalize_parallel_stderr(sh_a) == _canonicalize_parallel_stderr(sh_b)


def test_http_envelope_sig_rejects_empty_and_preserves_error_tags() -> None:
    """_http_envelope_sig distinguishes empty bodies from typed JSON envelopes and error tags."""
    from verifier.scenarios import _http_envelope_sig

    assert _http_envelope_sig("") == {"type": "empty"}
    err_sig = _http_envelope_sig(
        {"_tag": "UnauthorizedError", "message": "Authentication required"},
        content_type="application/json; charset=utf-8",
    )
    assert err_sig == {
        "type": "dict",
        "keys": ["_tag", "message"],
        "media_type": "application/json",
        "_tag": "UnauthorizedError",
        "has_message": True,
    }
    ok_sig = _http_envelope_sig(
        {"data": {"id": "ses_12345", "sessionID": "ses_abc", "interrupted": True}},
        content_type="application/json",
        expected_sid="ses_abc",
    )
    assert ok_sig == {
        "type": "dict",
        "keys": ["data"],
        "media_type": "application/json",
        "data": {
            "type": "dict",
            "keys": ["id", "interrupted", "sessionID"],
            "id_type": "str",
            "has_id": True,
            "sessionID_type": "str",
            "session_id_matches": True,
            "interrupted": True,
            "core_types": {"id": "nonempty_str", "sessionID": "nonempty_str"},
            "has_non_null_non_id": True,
        },
    }
    assert ok_sig != _http_envelope_sig("")


def test_openapi_local_ref_equivalence() -> None:
    """Inline vs local $ref responses, parameters, requestBodies, and path items yield identical OpenAPI signatures."""
    from verifier.scenarios import _evaluate_openapi_doc

    inline_doc = {
        "openapi": "3.1.0",
        "components": {"schemas": {}},
        "paths": {
            "/api/info": {
                "parameters": [
                    {"name": "directory", "in": "query", "required": False, "schema": {"type": "string"}},
                ],
                "post": {
                    "operationId": "info.update",
                    "parameters": [
                        {"name": "verbose", "in": "query", "required": True, "schema": {"type": "boolean"}},
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"label": {"type": "string"}},
                                    "required": ["label"],
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {"version": {"type": "string"}},
                                    }
                                }
                            },
                        }
                    },
                },
            }
        },
    }
    ref_doc = {
        "openapi": "3.1.0",
        "components": {
            "schemas": {
                "InfoReq": {
                    "type": "object",
                    "properties": {"label": {"type": "string"}},
                    "required": ["label"],
                },
                "InfoRes": {
                    "type": "object",
                    "properties": {"version": {"type": "string"}},
                },
            },
            "parameters": {
                "DirParam": {"name": "directory", "in": "query", "required": False, "schema": {"type": "string"}},
                "VerboseParam": {"name": "verbose", "in": "query", "required": True, "schema": {"type": "boolean"}},
            },
            "requestBodies": {
                "InfoBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/InfoReq"}}},
                }
            },
            "responses": {
                "InfoOk": {
                    "description": "OK",
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/InfoRes"}}},
                }
            },
            "pathItems": {
                "InfoPath": {
                    "parameters": [{"$ref": "#/components/parameters/DirParam"}],
                    "post": {
                        "operationId": "info.update",
                        "parameters": [{"$ref": "#/components/parameters/VerboseParam"}],
                        "requestBody": {"$ref": "#/components/requestBodies/InfoBody"},
                        "responses": {"200": {"$ref": "#/components/responses/InfoOk"}},
                    },
                }
            },
        },
        "paths": {"/api/info": {"$ref": "#/components/pathItems/InfoPath"}},
    }

    sig_inline = _evaluate_openapi_doc(inline_doc, ["/api/info"], "spec")
    sig_ref = _evaluate_openapi_doc(ref_doc, ["/api/info"], "spec")
    assert sig_inline == sig_ref
    no_components_doc = {k: v for k, v in inline_doc.items() if k != "components"}
    assert _evaluate_openapi_doc(no_components_doc, ["/api/info"], "spec") == sig_ref
    assert sig_ref["spec:oapi_path_0"]["value"]["post"]["res"]["200"]["application/json"]["props"]["version"] == {"type": "string"}
    assert len(sig_ref["spec:oapi_path_0"]["value"]["post"]["params"]) == 2

    # Dangling and cyclic response $refs are ignored cleanly rather than crashing or matching valid responses.
    broken_doc = {
        "openapi": "3.1.0",
        "components": {"schemas": {}, "responses": {"Loop": {"$ref": "#/components/responses/Loop"}}},
        "paths": {
            "/api/info": {
                "get": {
                    "operationId": "info.get",
                    "responses": {
                        "200": {"$ref": "#/components/responses/Missing"},
                        "201": {"$ref": "#/components/responses/Loop"},
                    },
                }
            }
        },
    }
    sig_broken = _evaluate_openapi_doc(broken_doc, ["/api/info"], "spec")
    assert sig_broken["spec:oapi_path_0"]["value"] == {}

    # Nested array-of-record response schemas preserve item properties and required sets.
    nested_rich = {
        "openapi": "3.1.0",
        "components": {"schemas": {}},
        "paths": {
            "/api/session": {
                "get": {
                    "operationId": "session.list",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "data": {
                                                "type": "array",
                                                "items": {
                                                    "type": "object",
                                                    "properties": {
                                                        "id": {"type": "string"},
                                                        "title": {"type": "string"},
                                                    },
                                                    "required": ["id", "title"],
                                                },
                                            }
                                        },
                                        "required": ["data"],
                                    }
                                }
                            },
                        }
                    },
                }
            }
        },
    }
    nested_stub = {
        "openapi": "3.1.0",
        "components": {"schemas": {}},
        "paths": {
            "/api/session": {
                "get": {
                    "operationId": "session.list",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "data": {"type": "array", "items": {"type": "object"}}
                                        },
                                        "required": ["data"],
                                    }
                                }
                            },
                        }
                    },
                }
            }
        },
    }
    sig_rich = _evaluate_openapi_doc(nested_rich, ["/api/session"], "spec")
    sig_stub = _evaluate_openapi_doc(nested_stub, ["/api/session"], "spec")
    assert sig_rich["spec:oapi_path_0"] != sig_stub["spec:oapi_path_0"]
    item_sig = sig_rich["spec:oapi_path_0"]["value"]["get"]["res"]["200"]["application/json"]["props"]["data"]["items"]
    assert item_sig["required"] == ["id", "title"]
    assert item_sig["props"]["id"] == {"type": "string"}

    # Nested unconstrained {} / additionalProperties: {} preserves parent media type and required fields,
    # while removing 200 content changes the signature and invalid type arrays remain rejected.
    with_unconstrained = {
        "openapi": "3.1.0",
        "components": {"schemas": {"AnyVal": {}}},
        "paths": {
            "/api/model": {
                "get": {
                    "operationId": "model.list",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "data": {
                                                "type": "array",
                                                "items": {
                                                    "type": "object",
                                                    "properties": {
                                                        "id": {"type": "string"},
                                                        "headers": {"type": "object", "additionalProperties": {}},
                                                        "meta": {"$ref": "#/components/schemas/AnyVal"},
                                                    },
                                                    "required": ["id"],
                                                },
                                            }
                                        },
                                        "required": ["data"],
                                    }
                                }
                            },
                        }
                    },
                }
            }
        },
    }
    without_content = {
        "openapi": "3.1.0",
        "components": {"schemas": {}},
        "paths": {
            "/api/model": {
                "get": {
                    "operationId": "model.list",
                    "responses": {"200": {"description": "OK"}},
                }
            }
        },
    }
    invalid_type_arr = {
        "openapi": "3.1.0",
        "components": {"schemas": {}},
        "paths": {
            "/api/model": {
                "get": {
                    "operationId": "model.list",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {"type": ["string", "unsupported"]}
                                }
                            },
                        }
                    },
                }
            }
        },
    }
    sig_unc = _evaluate_openapi_doc(with_unconstrained, ["/api/model"], "spec")
    sig_noc = _evaluate_openapi_doc(without_content, ["/api/model"], "spec")
    sig_inv = _evaluate_openapi_doc(invalid_type_arr, ["/api/model"], "spec")
    assert "application/json" in sig_unc["spec:oapi_path_0"]["value"]["get"]["res"]["200"]
    assert sig_unc["spec:oapi_path_0"] != sig_noc["spec:oapi_path_0"]
    assert sig_inv["spec:oapi_path_0"]["value"]["get"]["res"]["200"] == {}

    # Singleton enum and const produce identical signatures while multi-value enum remains distinct.
    enum_one = {
        "openapi": "3.1.0",
        "paths": {
            "/api/info": {
                "get": {
                    "operationId": "info.get",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {"application/json": {"schema": {"type": "string", "enum": ["ready"]}}},
                        }
                    },
                }
            }
        },
    }
    const_one = {
        "openapi": "3.1.0",
        "paths": {
            "/api/info": {
                "get": {
                    "operationId": "info.get",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {"application/json": {"schema": {"type": "string", "const": "ready"}}},
                        }
                    },
                }
            }
        },
    }
    enum_two = {
        "openapi": "3.1.0",
        "paths": {
            "/api/info": {
                "get": {
                    "operationId": "info.get",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {"application/json": {"schema": {"type": "string", "enum": ["ready", "busy"]}}},
                        }
                    },
                }
            }
        },
    }
    assert _evaluate_openapi_doc(enum_one, ["/api/info"], "spec") == _evaluate_openapi_doc(const_one, ["/api/info"], "spec")
    assert _evaluate_openapi_doc(enum_one, ["/api/info"], "spec") != _evaluate_openapi_doc(enum_two, ["/api/info"], "spec")


def test_json_event_step_order_enforced(tmp_path: Path) -> None:
    """Per-step JSON event sequencing rejects reordered answer-before-tool traces while allowing parallel tool ordering."""
    from verifier.scenarios import execute_case

    def _mk_events(step1_items: list[dict], step2_items: list[dict]) -> str:
        ev = []
        seq = 1
        for s_idx, items in enumerate((step1_items, step2_items), start=1):
            mid = f"msg_step_{s_idx}"
            ev.append({"type": "step_start", "timestamp": seq, "sessionID": "ses_12345", "part": {"id": f"p_{seq}", "sessionID": "ses_12345", "messageID": mid, "type": "step-start"}})
            seq += 1
            for it in items:
                p = {"id": f"p_{seq}", "sessionID": "ses_12345", "messageID": mid, **it["part"]}
                ev.append({"type": it["type"], "timestamp": seq, "sessionID": "ses_12345", "part": p})
                seq += 1
            ev.append({
                "type": "step_finish",
                "timestamp": seq,
                "sessionID": "ses_12345",
                "part": {
                    "id": f"p_{seq}",
                    "sessionID": "ses_12345",
                    "messageID": mid,
                    "type": "step-finish",
                    "reason": "tool-calls" if s_idx == 1 else "stop",
                    "tokens": {"input": 10, "output": 5},
                },
            })
            seq += 1
        return "\n".join(json.dumps(x) for x in ev) + "\n"

    reasoning = {"type": "reasoning", "part": {"type": "reasoning", "text": "thinking"}}
    tool_a = {"type": "tool_use", "part": {"type": "tool", "tool": "read", "state": {"status": "completed", "input": {"path": "a.txt"}, "output": "ok"}}}
    tool_b = {"type": "tool_use", "part": {"type": "tool", "tool": "glob", "state": {"status": "completed", "input": {"pattern": "*"}, "output": "a.txt"}}}
    answer = {"type": "text", "part": {"type": "text", "text": "FINAL_OK"}}

    good_a = _mk_events([reasoning, tool_a, tool_b], [answer])
    good_b = _mk_events([reasoning, tool_b, tool_a], [answer])
    bad_order = _mk_events([answer], [tool_a, tool_b, reasoning])

    case = {
        "id": "t_json_order",
        "kind": "agent_run",
        "invocations": [{"args": [], "parse_json_events": True}],
        "no_config": True,
        "git_init": False,
    }
    res_a = execute_case(case, [sys.executable, "-c", f"print({good_a!r}, end='')"], tmp_path / "a")
    res_b = execute_case(case, [sys.executable, "-c", f"print({good_b!r}, end='')"], tmp_path / "b")
    res_bad = execute_case(case, [sys.executable, "-c", f"print({bad_order!r}, end='')"], tmp_path / "c")

    assert res_a["run0_step_event_seq"] == res_b["run0_step_event_seq"]
    assert res_a["run0_step_event_seq"]["value"] == [["reasoning", "tool_use:glob", "tool_use:read"], ["text"]]
    assert res_a["run0_step_event_seq"] != res_bad["run0_step_event_seq"]
    assert res_bad["run0_step_event_seq"]["value"] == [["text"], ["tool_use:glob", "tool_use:read", "reasoning"]]


def test_http_call_raw_response_preserves_wire_format() -> None:
    """raw_response=True skips JSON decoding so JSON-encoded file payloads do not match raw bytes."""
    import http.server
    import threading
    from verifier.scenarios import _http_call

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/raw":
                body = b"API_WRITE_OK\n"
                ct = "application/octet-stream"
            else:
                body = b'"API_WRITE_OK\\n"'
                ct = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        _, hdr_raw, body_raw = _http_call(base, "GET", "/raw", None, raw_response=True)
        _, hdr_json, body_json = _http_call(base, "GET", "/json", None, raw_response=True)
        assert body_raw == "API_WRITE_OK\n"
        assert body_json == '"API_WRITE_OK\\n"'
        assert body_raw != body_json
        assert hdr_raw["content-type"] == "application/octet-stream"
        assert hdr_json["content-type"] == "application/json"
    finally:
        srv.shutdown()
        srv.server_close()


def test_openapi_multivalue_enum_and_anyof_const_equivalence() -> None:
    """Multi-value enums without redundant type and pure anyOf-of-const unions match identically."""
    from verifier.scenarios import _evaluate_openapi_doc

    def _doc(schema: dict) -> dict:
        return {
            "openapi": "3.1.0",
            "paths": {
                "/api/session": {
                    "get": {
                        "operationId": "session.list",
                        "parameters": [
                            {"name": "order", "in": "query", "required": False, "schema": schema}
                        ],
                        "responses": {"200": {"description": "OK"}},
                    }
                }
            },
        }

    s_typed = _evaluate_openapi_doc(_doc({"type": "string", "enum": ["asc", "desc"]}), ["/api/session"], "o")
    s_untyped = _evaluate_openapi_doc(_doc({"enum": ["desc", "asc"]}), ["/api/session"], "o")
    s_anyof = _evaluate_openapi_doc(
        _doc({"anyOf": [{"const": "asc"}, {"const": "desc"}]}), ["/api/session"], "o"
    )
    s_widened = _evaluate_openapi_doc(
        _doc({"enum": ["asc", "desc", "random"]}), ["/api/session"], "o"
    )
    s_changed = _evaluate_openapi_doc(
        _doc({"enum": ["asc", "newest"]}), ["/api/session"], "o"
    )
    assert s_typed == s_untyped == s_anyof
    assert s_typed != s_widened
    assert s_typed != s_changed


def test_canonicalize_parallel_stderr_handles_webfetch_percent_prefix() -> None:
    """Independent % WebFetch completions within a parallel batch canonicalize while preserving step boundaries."""
    from verifier.scenarios import _canonicalize_parallel_stderr

    a = (
        "> build · mock-1\n"
        "⚙ execute {\"code\":\"1+1\"}\n"
        "% WebFetch http://127.0.0.1:<PORT>/doc.html\n"
        "% WebFetch http://127.0.0.1:<PORT>/data.json\n"
        "✗ WebFetch http://127.0.0.1:<PORT>/missing.html failed\n"
        "Error: Unable to fetch\n"
        "> build · mock-1\n"
        "✓ Ping helper Helper Agent"
    )
    b = (
        "> build · mock-1\n"
        "% WebFetch http://127.0.0.1:<PORT>/data.json\n"
        "✗ WebFetch http://127.0.0.1:<PORT>/missing.html failed\n"
        "Error: Unable to fetch\n"
        "⚙ execute {\"code\":\"1+1\"}\n"
        "% WebFetch http://127.0.0.1:<PORT>/doc.html\n"
        "> build · mock-1\n"
        "✓ Ping helper Helper Agent"
    )
    wrong_step = (
        "> build · mock-1\n"
        "✓ Ping helper Helper Agent\n"
        "> build · mock-1\n"
        "% WebFetch http://127.0.0.1:<PORT>/doc.html"
    )
    assert _canonicalize_parallel_stderr(a) == _canonicalize_parallel_stderr(b)
    assert _canonicalize_parallel_stderr(a) != _canonicalize_parallel_stderr(wrong_step)


def test_validate_message_records_rejects_user_converted_and_flattened_tools() -> None:
    """Role-bound ordered_turns and required_tools reject user-only histories and JSON-in-text tool flattening."""
    from verifier.scenarios import _validate_message_records

    spec = {
        "min_turns": 2,
        "ordered_turns": [
            {"type": "user", "contains": "Multiply 6 and 7"},
            {"type": "assistant", "contains": "HTTP_MCP_42_OK"},
        ],
        "required_tools": [
            {"name_contains": "multiply_numbers", "status": "completed", "output_contains": "product=42"}
        ],
    }
    good = {
        "data": [
            {"id": "m3", "type": "assistant", "time": {"created": 3}, "content": [{"type": "text", "text": "HTTP_MCP_42_OK"}]},
            {
                "id": "m2",
                "type": "assistant",
                "time": {"created": 2},
                "content": [
                    {
                        "type": "tool",
                        "name": "remote_calc_multiply_numbers",
                        "state": {"status": "completed", "output": "product=42"},
                    }
                ],
            },
            {"id": "m1", "type": "user", "time": {"created": 1}, "text": "Multiply 6 and 7"},
        ]
    }
    probe13_user_only = {
        "data": [
            {"id": "m3", "type": "user", "time": {"created": 3}, "text": '[{"type":"text","text":"HTTP_MCP_42_OK"}]'},
            {"id": "m2", "type": "user", "time": {"created": 2}, "text": '[{"type":"tool","output":"product=42"}]'},
            {"id": "m1", "type": "user", "time": {"created": 1}, "text": "Multiply 6 and 7"},
        ]
    }
    probe7_flattened_tool = {
        "data": [
            {"id": "m3", "type": "assistant", "time": {"created": 3}, "content": [{"type": "text", "text": "HTTP_MCP_42_OK"}]},
            {
                "id": "m2",
                "type": "assistant",
                "time": {"created": 2},
                "content": [{"type": "text", "text": '{"type":"tool","name":"remote_calc_multiply_numbers","state":{"status":"completed","output":"product=42"}}'}],
            },
            {"id": "m1", "type": "user", "time": {"created": 1}, "text": "Multiply 6 and 7"},
        ]
    }
    assert _validate_message_records(good, spec, {}) is True
    assert _validate_message_records(probe13_user_only, spec, {}) is False
    assert _validate_message_records(probe7_flattened_tool, spec, {}) is False

    # AUD-27: output_contains must never match tool input or metadata, and nonempty_output rejects empty results
    q_spec = {
        "min_turns": 2,
        "ordered_turns": [
            {"type": "user", "contains": "ASK_TARGET_ENV"},
            {"type": "assistant", "contains": "QUESTION_ANSWER_STAGING_OK"},
        ],
        "required_tools": [
            {"name_contains": "question", "status": "completed", "output_contains": "Staging"},
        ],
    }
    wrong_answer = {
        "data": [
            {"id": "q3", "type": "assistant", "time": {"created": 3}, "content": [{"type": "text", "text": "QUESTION_ANSWER_STAGING_OK"}]},
            {
                "id": "q2",
                "type": "assistant",
                "time": {"created": 2},
                "content": [
                    {
                        "type": "tool",
                        "name": "question",
                        "state": {
                            "status": "completed",
                            "input": {"options": [{"label": "Staging"}, {"label": "Prod"}]},
                            "content": [{"type": "text", "text": "Prod"}],
                        },
                    }
                ],
            },
            {"id": "q1", "type": "user", "time": {"created": 1}, "text": "ASK_TARGET_ENV"},
        ]
    }
    assert _validate_message_records(wrong_answer, q_spec, {}) is False


def test_openapi_additional_properties_open_equivalence() -> None:
    """Omitted additionalProperties, additionalProperties: true, and additionalProperties: {} match equivalently."""
    from verifier.scenarios import _evaluate_openapi_doc

    def _doc(obj_schema: dict) -> dict:
        return {
            "openapi": "3.1.0",
            "paths": {
                "/api/info": {
                    "get": {
                        "operationId": "server.info",
                        "responses": {
                            "200": {
                                "description": "OK",
                                "content": {"application/json": {"schema": obj_schema}},
                            }
                        },
                    }
                }
            },
        }

    base = {"type": "object", "properties": {"version": {"type": "string"}}, "required": ["version"]}
    s_omit = _evaluate_openapi_doc(_doc(dict(base)), ["/api/info"], "o")
    s_true = _evaluate_openapi_doc(_doc({**base, "additionalProperties": True}), ["/api/info"], "o")
    s_empty = _evaluate_openapi_doc(_doc({**base, "additionalProperties": {}}), ["/api/info"], "o")
    s_false = _evaluate_openapi_doc(_doc({**base, "additionalProperties": False}), ["/api/info"], "o")
    s_str = _evaluate_openapi_doc(_doc({**base, "additionalProperties": {"type": "string"}}), ["/api/info"], "o")
    assert s_omit == s_true == s_empty
    assert s_omit != s_false
    assert s_omit != s_str


def test_openapi_nullable_object_type_array_and_required_allof_equivalence() -> None:
    """type: ['object', 'null'] with object keywords and required-only allOf conjuncts match canonical forms."""
    from verifier.scenarios import _evaluate_openapi_doc

    def _doc(schema: dict) -> dict:
        return {
            "openapi": "3.1.0",
            "paths": {
                "/api/info": {
                    "get": {
                        "operationId": "server.info",
                        "responses": {
                            "200": {
                                "description": "OK",
                                "content": {"application/json": {"schema": schema}},
                            }
                        },
                    }
                }
            },
        }

    # 1. anyOf(object, null) vs type: ["object", "null"]
    anyof_nullable = {
        "anyOf": [
            {
                "type": "object",
                "properties": {"persistentPty": {"anyOf": [{"type": "boolean"}, {"type": "null"}]}},
                "additionalProperties": False,
            },
            {"type": "null"},
        ]
    }
    type_arr_nullable = {
        "type": ["object", "null"],
        "properties": {"persistentPty": {"type": ["boolean", "null"]}},
        "additionalProperties": False,
    }
    broken_missing_prop = {
        "type": ["object", "null"],
        "additionalProperties": False,
    }
    s_anyof = _evaluate_openapi_doc(_doc(anyof_nullable), ["/api/info"], "o")
    s_tarr = _evaluate_openapi_doc(_doc(type_arr_nullable), ["/api/info"], "o")
    s_broken = _evaluate_openapi_doc(_doc(broken_missing_prop), ["/api/info"], "o")
    assert s_anyof == s_tarr
    assert s_anyof != s_broken

    # 2. required on object vs allOf: [{"required": [...]}]
    direct_req = {
        "type": "object",
        "properties": {"id": {"type": "string"}, "title": {"type": "string"}},
        "required": ["id"],
        "additionalProperties": False,
    }
    allof_req = {
        "type": "object",
        "properties": {"id": {"type": "string"}, "title": {"type": "string"}},
        "additionalProperties": False,
        "allOf": [{"required": ["id"]}],
    }
    no_req = {
        "type": "object",
        "properties": {"id": {"type": "string"}, "title": {"type": "string"}},
        "additionalProperties": False,
    }
    assert _evaluate_openapi_doc(_doc(direct_req), ["/api/info"], "o") == _evaluate_openapi_doc(_doc(allof_req), ["/api/info"], "o")
    assert _evaluate_openapi_doc(_doc(direct_req), ["/api/info"], "o") != _evaluate_openapi_doc(_doc(no_req), ["/api/info"], "o")


def test_openapi_ref_sibling_conjunction_and_object_type_distinction() -> None:
    """AUD-43/AUD-44: $ref siblings conjoin requirements rather than overwriting, and untyped properties != object."""
    from verifier.scenarios import _evaluate_openapi_doc

    base_doc = {
        "openapi": "3.1.0",
        "components": {
            "schemas": {
                "ServerInfo": {
                    "type": "object",
                    "properties": {
                        "version": {"type": "string"},
                        "pid": {"type": "integer"},
                    },
                    "required": ["version", "pid"],
                    "additionalProperties": False,
                }
            }
        },
        "paths": {
            "/api/info": {
                "get": {
                    "operationId": "server.info",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ServerInfo"}}},
                        }
                    },
                }
            }
        },
    }
    split_ref_doc = {
        "openapi": "3.1.0",
        "components": {
            "schemas": {
                "BaseInfo": {
                    "type": "object",
                    "properties": {
                        "version": {"type": "string"},
                        "pid": {"type": "integer"},
                    },
                    "required": ["version"],
                    "additionalProperties": False,
                },
                "ServerInfo": {
                    "$ref": "#/components/schemas/BaseInfo",
                    "required": ["pid"],
                },
            }
        },
        "paths": base_doc["paths"],
    }
    missing_base_req_doc = {
        "openapi": "3.1.0",
        "components": {
            "schemas": {
                "BaseInfo": {
                    "type": "object",
                    "properties": {
                        "version": {"type": "string"},
                        "pid": {"type": "integer"},
                    },
                    "additionalProperties": False,
                },
                "ServerInfo": {
                    "$ref": "#/components/schemas/BaseInfo",
                    "required": ["pid"],
                },
            }
        },
        "paths": base_doc["paths"],
    }
    untyped_obj_doc = {
        "openapi": "3.1.0",
        "components": {
            "schemas": {
                "ServerInfo": {
                    "properties": {
                        "version": {"type": "string"},
                        "pid": {"type": "integer"},
                    },
                    "required": ["version", "pid"],
                    "additionalProperties": False,
                }
            }
        },
        "paths": base_doc["paths"],
    }
    s_base = _evaluate_openapi_doc(base_doc, ["/api/info"], "o")
    s_split = _evaluate_openapi_doc(split_ref_doc, ["/api/info"], "o")
    s_missing_base = _evaluate_openapi_doc(missing_base_req_doc, ["/api/info"], "o")
    s_untyped = _evaluate_openapi_doc(untyped_obj_doc, ["/api/info"], "o")
    assert s_base == s_split
    assert s_base != s_missing_base
    assert s_base != s_untyped

    # AUD-44: factored object-type assertions via $ref sibling or allOf match direct type: object,
    # while untyped properties alone stay distinct.
    fields_only = {
        "properties": {"version": {"type": "string"}, "pid": {"type": "integer"}},
        "required": ["version", "pid"],
        "additionalProperties": False,
    }
    ref_typed_doc = {
        "openapi": "3.1.0",
        "components": {
            "schemas": {
                "Fields": fields_only,
                "ServerInfo": {"$ref": "#/components/schemas/Fields", "type": "object"},
            }
        },
        "paths": base_doc["paths"],
    }
    allof_typed_doc = {
        "openapi": "3.1.0",
        "components": {
            "schemas": {
                "ServerInfo": {"allOf": [fields_only, {"type": "object"}]},
            }
        },
        "paths": base_doc["paths"],
    }
    assert _evaluate_openapi_doc(ref_typed_doc, ["/api/info"], "o") == s_base
    assert _evaluate_openapi_doc(allof_typed_doc, ["/api/info"], "o") == s_base

    # AUD-46: sibling type on anyOf intersects branches and disallows null when narrowed to string.
    def _param_doc(schema: dict) -> dict:
        return {
            "openapi": "3.1.0",
            "paths": {
                "/api/location": {
                    "get": {
                        "operationId": "location.get",
                        "parameters": [{"name": "directory", "in": "query", "required": False, "schema": schema}],
                        "responses": {"200": {"description": "OK"}},
                    }
                }
            },
        }

    nullable_anyof = _evaluate_openapi_doc(_param_doc({"anyOf": [{"type": "string"}, {"type": "null"}]}), ["/api/location"], "o")
    nullable_type_arr = _evaluate_openapi_doc(_param_doc({"type": ["string", "null"]}), ["/api/location"], "o")
    narrowed_str = _evaluate_openapi_doc(_param_doc({"type": "string", "anyOf": [{"type": "string"}, {"type": "null"}]}), ["/api/location"], "o")
    plain_str = _evaluate_openapi_doc(_param_doc({"type": "string"}), ["/api/location"], "o")
    assert nullable_anyof == nullable_type_arr
    assert narrowed_str == plain_str
    assert narrowed_str != nullable_anyof

    # AUD-50: legacy OpenAPI 3.0 nullable: true does NOT add null in OpenAPI 3.1.
    legacy_nullable = _evaluate_openapi_doc(_param_doc({"type": "string", "nullable": True}), ["/api/location"], "o")
    assert legacy_nullable == plain_str
    assert legacy_nullable != nullable_anyof

    # AUD-49: non-validating $comment and x-* annotations never change schema signatures,
    # while user properties named $comment or x-custom remain preserved.
    commented_anyof = _evaluate_openapi_doc(
        _param_doc({"anyOf": [{"type": "string", "$comment": "gen"}, {"type": "null"}], "$comment": "top", "x-codegen-name": "Dir"}),
        ["/api/location"],
        "o",
    )
    assert commented_anyof == nullable_anyof
    user_prop_a = _evaluate_openapi_doc(
        _param_doc({"type": "object", "properties": {"$comment": {"type": "string"}, "x-foo": {"type": "integer"}}}),
        ["/api/location"],
        "o",
    )
    user_prop_b = _evaluate_openapi_doc(
        _param_doc({"type": "object", "properties": {"$comment": {"type": "string"}}}),
        ["/api/location"],
        "o",
    )
    assert user_prop_a != user_prop_b

    # AUD-44: settings schema with existing allOf: [{type: object, additionalProperties: {}}] matches split type: object.
    settings_orig = {
        "type": "object",
        "properties": {"temperature": {"type": "number"}},
        "allOf": [{"type": "object", "additionalProperties": {}}],
    }
    settings_split = {
        "allOf": [
            {
                "properties": {"temperature": {"type": "number"}},
                "allOf": [{"type": "object", "additionalProperties": {}}],
            },
            {"type": "object"},
        ]
    }
    settings_untyped = {
        "properties": {"temperature": {"type": "number"}},
    }
    s_orig = _evaluate_openapi_doc(_param_doc(settings_orig), ["/api/location"], "o")
    s_split_set = _evaluate_openapi_doc(_param_doc(settings_split), ["/api/location"], "o")
    s_untyped_set = _evaluate_openapi_doc(_param_doc(settings_untyped), ["/api/location"], "o")
    assert s_orig == s_split_set
    assert s_orig != s_untyped_set

    # AUD-48: malformed non-list required in an allOf conjunction returns invalid observation instead of crashing.
    malformed_bool = _evaluate_openapi_doc(
        _param_doc({"allOf": [{"properties": {"a": {"type": "string"}}, "required": True}, {"type": "object"}]}),
        ["/api/location"],
        "o",
    )
    malformed_int = _evaluate_openapi_doc(
        _param_doc({"allOf": [{"properties": {"a": {"type": "string"}}, "required": 123}, {"type": "object"}]}),
        ["/api/location"],
        "o",
    )
    assert malformed_bool["o:oapi_path_0"]["value"]["get"]["params"] == []
    assert malformed_int["o:oapi_path_0"]["value"]["get"]["params"] == []

    # AUD-51: simple closed objects using unevaluatedProperties: false match additionalProperties: false,
    # while open objects stay distinct and composed/allOf unevaluatedProperties retains its distinct scope.
    closed_addl = _evaluate_openapi_doc(
        _param_doc({"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"], "additionalProperties": False}),
        ["/api/location"],
        "o",
    )
    closed_uneval = _evaluate_openapi_doc(
        _param_doc({"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"], "unevaluatedProperties": False}),
        ["/api/location"],
        "o",
    )
    open_obj = _evaluate_openapi_doc(
        _param_doc({"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}),
        ["/api/location"],
        "o",
    )
    composed_addl = _evaluate_openapi_doc(
        _param_doc({"allOf": [{"type": "object", "properties": {"a": {"type": "string"}}}, {"type": "object", "properties": {"b": {"type": "string"}}}], "additionalProperties": False}),
        ["/api/location"],
        "o",
    )
    composed_uneval = _evaluate_openapi_doc(
        _param_doc({"allOf": [{"type": "object", "properties": {"a": {"type": "string"}}}, {"type": "object", "properties": {"b": {"type": "string"}}}], "unevaluatedProperties": False}),
        ["/api/location"],
        "o",
    )
    assert closed_addl == closed_uneval
    assert closed_addl != open_obj
    assert composed_addl != composed_uneval


def test_acp_teardown_does_not_block_on_inherited_stdout_and_null_stub_scores_zero(tmp_path: Path) -> None:
    """AUD-48 & AUD-49: ACP teardown kills process group without hanging on inherited stdout, and null responder scores 0."""
    import time

    from verifier.compare import compare_component
    from verifier.scenarios import execute_case

    # 1. AUD-48: responder spawns a 20s child inheriting stdout; teardown must complete in < 4s.
    leaky_script = (
        "import json, subprocess, sys\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    print(json.dumps({'jsonrpc': '2.0', 'id': req.get('id'), 'result': {'protocolVersion': 1}}), flush=True)\n"
    )
    acp_case = {
        "id": "t_acp_teardown",
        "kind": "acp",
        "no_config": True,
        "git_init": False,
        "messages": [
            {"request": {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, "check_paths": ["protocolVersion"]},
        ],
    }
    t0 = time.perf_counter()
    res = execute_case(acp_case, [sys.executable, "-c", leaky_script], tmp_path / "leaky")
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0, f"ACP teardown blocked on inherited stdout: {elapsed:.2f}s"
    assert res["acp_stdout_framing_clean"]["value"] is True

    # 2. AUD-49: null-result responder must earn 0 non-gate observations against a real ACP session.
    null_script = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    print(json.dumps({'jsonrpc': '2.0', 'id': req.get('id'), 'result': None}), flush=True)\n"
    )
    cases = {
        c["id"]: c
        for c in json.loads(
            (Path(__file__).resolve().parents[1] / "tests" / "data" / "cases" / "cases.json").read_text()
        )["cases"]
    }
    null_case = dict(cases["acp_initialize_new_prompt_fork_delete"])
    null_case["no_config"] = True
    null_case["git_init"] = False
    sub_out = execute_case(null_case, [sys.executable, "-c", null_script], tmp_path / "null_acp")
    # Every non-gate observation in sub_out must be False, None, or empty list (never matching gold)
    for k, v in sub_out.items():
        if k in ("__meta__", "acp_stdout_framing_clean"):
            continue
        if v["kind"] == "set_superset":
            assert v["value"] == [], f"Null ACP responder unexpectedly emitted notifications on {k}: {v}"
            continue
        ok_true, _ = compare_component(True, v["value"], v["kind"])
        assert not ok_true, f"Null ACP responder unexpectedly earned True on {k}: {v}"
    assert "msg0_ok" not in sub_out and "msg0_jsonrpc_2" not in sub_out


def test_webui_malformed_base_html_does_not_crash_and_constant_noop_zero_credit(tmp_path: Path) -> None:
    """AUD-55/56: root HTML check never parses/crashes on malformed <base> URLs; AUD-52: constant stub scores 0."""
    from verifier.scenarios import execute_case

    # Non-playwright webui case with malformed <base href="http://[::1/"> must not crash execute_case
    srv_script = (
        "import http.server, sys\n"
        "port = int(sys.argv[sys.argv.index('--port') + 1])\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        body = b'<!doctype html><base href=\"http://[::1/\"><script src=\"app.js\"></script>'\n"
        "        if self.path.startswith('/api/info'):\n"
        "            body = b'{\"ok\":true}'\n"
        "            self.send_response(200)\n"
        "            self.send_header('Content-Type', 'application/json')\n"
        "        else:\n"
        "            self.send_response(200)\n"
        "            self.send_header('Content-Type', 'text/html')\n"
        "        self.end_headers()\n"
        "        self.wfile.write(body)\n"
        "    def log_message(self, *a): pass\n"
        "http.server.HTTPServer(('127.0.0.1', port), H).serve_forever()\n"
    )
    web_case = {
        "id": "t_malformed_base",
        "kind": "webui_playwright",
        "use_playwright": False,
        "no_config": True,
        "git_init": False,
    }
    wres = execute_case(web_case, [sys.executable, "-c", srv_script], tmp_path / "web")
    assert wres["webui_delivery_ok"]["value"] is True

    # Constant-output stub must not earn stdout_not_contains credit without positive activity
    stub = tmp_path / "const_stub.sh"
    stub.write_text("#!/bin/sh\necho 'Not implemented'\n", encoding="utf-8")
    stub.chmod(0o755)
    case = {
        "id": "t_const_noop",
        "kind": "agent_run",
        "no_config": True,
        "git_init": False,
        "invocations": [
            {
                "args": ["run", "hello"],
                "stdout_contains": ["EXPECTED_REPLY"],
                "stdout_not_contains": ["FORBIDDEN_MARKER"],
            }
        ],
    }
    res = execute_case(case, [str(stub)], tmp_path / "run")
    assert res["run0_has_0"]["value"] is False
    assert res["run0_absent_0"]["value"] is False


def test_aud07_short_opaque_ids_accepted_across_validators() -> None:
    """AUD-07: Short sequential IDs ('1', '2') pass CLI list, export, and HTTP envelope validation."""
    from verifier.scenarios import (
        _http_envelope_sig,
        _is_opaque_id,
        _validate_cli_session_export,
        _validate_cli_session_list,
    )

    assert _is_opaque_id("1") is True
    assert _is_opaque_id("ses_abc") is True
    assert _is_opaque_id("") is False
    assert _is_opaque_id("   ") is False
    assert _is_opaque_id("bad\nid") is False

    rows = [
        {"id": "1", "title": "First", "directory": "/work", "created": 100},
        {"id": "2", "title": "Second", "directory": "/work", "created": 200},
    ]
    ok, sids = _validate_cli_session_list(json.dumps(rows), expected_len=2, distinct=True)
    assert ok is True
    assert sids == ["1", "2"]

    # AUD-15: Duplicate IDs are always rejected even when distinct=False
    dup_rows = [
        {"id": "1", "title": "First", "directory": "/work", "created": 100},
        {"id": "1", "title": "Dup", "directory": "/work", "created": 200},
    ]
    ok_dup, _ = _validate_cli_session_list(json.dumps(dup_rows), expected_len=2, distinct=False)
    assert ok_dup is False

    export_doc = {
        "info": {"id": "1", "title": "Short ID"},
        "messages": [
            {"id": "m1", "type": "user", "time": {"created": 1}, "text": "hi"},
            {"id": "m2", "type": "assistant", "time": {"created": 2}, "content": [{"type": "text", "text": "ok"}]},
        ],
    }
    assert _validate_cli_session_export(json.dumps(export_doc), expected_sid="1") is True

    sig = _http_envelope_sig({"data": {"id": "1", "title": "Short"}}, expected_res_id="1")
    assert sig["data"]["has_id"] is True
    assert sig["data"]["id_matches_req"] is True
    sig_bad = _http_envelope_sig({"data": {"id": "unrelated", "title": "Short"}}, expected_res_id="1")
    assert sig_bad["data"]["id_matches_req"] is False


def test_aud08_aud11_tool_result_decoding_and_path_independent_bucket() -> None:
    """AUD-08 & AUD-11: Provider text blocks decode identically regardless of key order or chunking; length bucket masks paths."""
    from verifier.compare import mask_text
    from verifier.scenarios import _decode_tool_result_content

    s_plain, ok1 = _decode_tool_result_content("PAR_A:PAIRED")
    s_one, ok2 = _decode_tool_result_content([{"type": "text", "text": "PAR_A:PAIRED"}])
    s_rev, ok3 = _decode_tool_result_content([{"text": "PAR_A:PAIRED", "type": "text"}])
    s_two, ok4 = _decode_tool_result_content([{"type": "text", "text": "PAR_A:"}, {"type": "text", "text": "PAIRED"}])
    assert (ok1, ok2, ok3, ok4) == (True, True, True, True)
    assert s_plain == s_one == s_rev == s_two == "PAR_A:PAIRED"

    # Malformed non-dict block is rejected
    _, ok_bad = _decode_tool_result_content(["raw_string_in_block_list"])
    assert ok_bad is False

    # AUD-11: Path normalization before length bucketing yields identical length across roots
    m_short = mask_text("Error: No such file or directory: /w/nope.txt", work_dir="/w", home_dir="/h")
    m_long = mask_text(
        "Error: No such file or directory: /run/verifier/gold_canon/very_long_case_root/nope.txt",
        work_dir="/run/verifier/gold_canon/very_long_case_root",
        home_dir="/home/very_long_home",
    )
    assert len(m_short) == len(m_long)


def test_aud09_shared_json_schema_resolver_refs_and_unions() -> None:
    """AUD-09: Local $ref, root $ref, anyOf, and allOf schemas are accepted; invalid/unresolved refs are rejected."""
    from verifier.mock_servers import resolve_tool_object_schema, schema_allows_json_type

    params_ref = {
        "type": "object",
        "$defs": {"Text": {"type": "string"}, "NullableText": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
        "properties": {
            "path": {"$ref": "#/$defs/Text"},
            "patchText": {"$ref": "#/$defs/NullableText"},
        },
        "required": ["path"],
    }
    resolved = resolve_tool_object_schema(params_ref)
    assert resolved is not None
    props, req, _, root = resolved
    assert req == ["path"]
    assert schema_allows_json_type(props["path"], "string", root) is True
    assert schema_allows_json_type(props["patchText"], "string", root) is True
    assert schema_allows_json_type(props["path"], "integer", root) is False

    # Root $ref to $defs object
    root_ref_params = {
        "$defs": {"ReadArgs": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
        "$ref": "#/$defs/ReadArgs",
    }
    resolved_root = resolve_tool_object_schema(root_ref_params)
    assert resolved_root is not None
    assert schema_allows_json_type(resolved_root[0]["path"], "string", resolved_root[3]) is True

    # Negative controls: unresolved ref, external ref, invalid type token, cycle
    assert schema_allows_json_type({"$ref": "#/$defs/Missing"}, "string", params_ref) is False
    assert schema_allows_json_type({"$ref": "https://example.com/s.json"}, "string", params_ref) is False
    assert schema_allows_json_type({"type": ["string", "unsupported"]}, "string", params_ref) is False
    cyc_root = {"$defs": {"A": {"$ref": "#/$defs/B"}, "B": {"$ref": "#/$defs/A"}}}
    assert schema_allows_json_type({"$ref": "#/$defs/A"}, "string", cyc_root) is False


def test_aud10_openapi_allof_open_object_boolean_ref_and_omitted_items() -> None:
    """AUD-10: Compatible allOf open-object fragments, boolean $ref targets, and omitted array items match equivalently."""
    from verifier.scenarios import _evaluate_openapi_doc

    def _doc(schema: dict, components: dict | None = None) -> dict:
        d: dict = {
            "openapi": "3.1.0",
            "paths": {
                "/api/session": {
                    "get": {
                        "operationId": "session.list",
                        "responses": {
                            "200": {
                                "description": "OK",
                                "content": {"application/json": {"schema": schema}},
                            }
                        },
                    }
                }
            },
        }
        if components:
            d["components"] = components
        return d

    flat_obj = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "title": {"type": "string"}},
            "required": ["id", "title"],
        },
    }
    factored_obj = {
        "type": "array",
        "items": {
            "allOf": [
                {"$ref": "#/components/schemas/Identity"},
                {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]},
            ]
        },
    }
    comps = {"schemas": {"Identity": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}, "AnyBool": True}}
    assert _evaluate_openapi_doc(_doc(flat_obj), ["/api/session"], "d") == _evaluate_openapi_doc(
        _doc(factored_obj, comps), ["/api/session"], "d"
    )

    # Closed object in allOf must NOT flatten into open object
    closed_allof = {
        "allOf": [
            {"type": "object", "properties": {"id": {"type": "string"}}, "additionalProperties": False},
            {"type": "object", "properties": {"title": {"type": "string"}}},
        ]
    }
    open_flat = {"type": "object", "properties": {"id": {"type": "string"}, "title": {"type": "string"}}}
    assert _evaluate_openapi_doc(_doc(closed_allof), ["/api/session"], "d") != _evaluate_openapi_doc(
        _doc(open_flat), ["/api/session"], "d"
    )

    # Omitted array items == items: {} == items: true == items: {$ref to true}
    arr_omit = _evaluate_openapi_doc(_doc({"type": "array"}), ["/api/session"], "d")
    arr_empty = _evaluate_openapi_doc(_doc({"type": "array", "items": {}}), ["/api/session"], "d")
    arr_true = _evaluate_openapi_doc(_doc({"type": "array", "items": True}), ["/api/session"], "d")
    arr_ref_true = _evaluate_openapi_doc(_doc({"type": "array", "items": {"$ref": "#/components/schemas/AnyBool"}}, comps), ["/api/session"], "d")
    assert arr_omit == arr_empty == arr_true == arr_ref_true


def test_aud12_parallel_stderr_blank_line_order_invariance() -> None:
    """AUD-12: Parallel tool stderr blocks separated by blank lines canonicalize identically regardless of completion order."""
    from verifier.scenarios import _canonicalize_parallel_stderr

    ab = "> build · mock-1\n$ echo A\nA\n\n$ echo B\nB"
    ba = "> build · mock-1\n$ echo B\nB\n\n$ echo A\nA"
    assert _canonicalize_parallel_stderr(ab) == _canonicalize_parallel_stderr(ba)


def test_aud16_message_records_1to1_ordered_tools_and_no_empty_output() -> None:
    """AUD-16: Tool matching consumes distinct calls in chronological turn order and rejects empty/metadata-only outputs."""
    from verifier.scenarios import _validate_message_records

    spec_3 = {
        "min_turns": 2,
        "required_tools": [
            {"name_contains": "multiply_numbers", "status": "completed", "output_contains": "product=42"},
            {"name_contains": "multiply_numbers", "status": "completed", "output_contains": "product=72"},
            {"name_contains": "multiply_numbers", "status": "completed", "output_contains": "product=55"},
        ],
    }
    good = {
        "data": [
            {"id": "u1", "type": "user", "time": {"created": 1}, "text": "t1"},
            {"id": "a1", "type": "assistant", "time": {"created": 2}, "content": [{"type": "tool", "name": "multiply_numbers", "state": {"status": "completed", "output": "product=42"}}]},
            {"id": "a2", "type": "assistant", "time": {"created": 3}, "content": [{"type": "tool", "name": "multiply_numbers", "state": {"status": "completed", "output": "product=72"}}]},
            {"id": "a3", "type": "assistant", "time": {"created": 4}, "content": [{"type": "tool", "name": "multiply_numbers", "state": {"status": "completed", "output": "product=55"}}]},
        ]
    }
    assert _validate_message_records(good, spec_3, {}) is True

    # Collapsed into 1 tool part containing all 3 substrings must FAIL (1-to-1 consumption!)
    collapsed = {
        "data": [
            {"id": "u1", "type": "user", "time": {"created": 1}, "text": "t1"},
            {"id": "a1", "type": "assistant", "time": {"created": 2}, "content": [{"type": "tool", "name": "multiply_numbers", "state": {"status": "completed", "output": "product=42 product=72 product=55"}}]},
        ]
    }
    assert _validate_message_records(collapsed, spec_3, {}) is False

    # Reversed turn order (55 then 72 then 42) must FAIL
    reversed_turns = {
        "data": [
            {"id": "u1", "type": "user", "time": {"created": 1}, "text": "t1"},
            {"id": "a1", "type": "assistant", "time": {"created": 2}, "content": [{"type": "tool", "name": "multiply_numbers", "state": {"status": "completed", "output": "product=55"}}]},
            {"id": "a2", "type": "assistant", "time": {"created": 3}, "content": [{"type": "tool", "name": "multiply_numbers", "state": {"status": "completed", "output": "product=72"}}]},
            {"id": "a3", "type": "assistant", "time": {"created": 4}, "content": [{"type": "tool", "name": "multiply_numbers", "state": {"status": "completed", "output": "product=42"}}]},
        ]
    }
    assert _validate_message_records(reversed_turns, spec_3, {}) is False

    # Empty dict output or metadata-only output must FAIL nonempty_output
    spec_nonempty = {"min_turns": 2, "required_tools": [{"name_contains": "edit", "status": "completed", "nonempty_output": True}]}
    empty_dict = {
        "data": [
            {"id": "u1", "type": "user", "time": {"created": 1}, "text": "edit"},
            {"id": "a1", "type": "assistant", "time": {"created": 2}, "content": [{"type": "tool", "name": "edit", "state": {"status": "completed", "output": {}}}]},
        ]
    }
    meta_only = {
        "data": [
            {"id": "u1", "type": "user", "time": {"created": 1}, "text": "edit"},
            {"id": "a1", "type": "assistant", "time": {"created": 2}, "content": [{"type": "tool", "name": "edit", "state": {"status": "completed", "output": {"metadata": "fake"}}}]},
        ]
    }
    assert _validate_message_records(empty_dict, spec_nonempty, {}) is False
    assert _validate_message_records(meta_only, spec_nonempty, {}) is False


def test_aud17_ordered_llm_turns_and_universal_tool_pairing() -> None:
    """AUD-17: Reversed user/assistant roles fail ordered turn checks; orphaned tool messages fail pairing checks."""
    from verifier.scenarios import _check_ordered_llm_turns, _validate_llm_tool_pairing

    good_reqs = [
        {
            "path": "/v1/chat/completions",
            "body": {
                "messages": [
                    {"role": "user", "content": "HIST_TOKEN_91"},
                    {"role": "assistant", "content": "FIRST_OK"},
                    {"role": "user", "content": "SECOND_PROMPT"},
                ]
            },
        }
    ]
    swapped_reqs = [
        {
            "path": "/v1/chat/completions",
            "body": {
                "messages": [
                    {"role": "assistant", "content": "HIST_TOKEN_91"},
                    {"role": "user", "content": "FIRST_OK"},
                    {"role": "user", "content": "SECOND_PROMPT"},
                ]
            },
        }
    ]
    want = [("user", "HIST_TOKEN_91"), ("assistant", "FIRST_OK"), ("user", "SECOND_PROMPT")]
    assert _check_ordered_llm_turns(good_reqs, want) is True
    assert _check_ordered_llm_turns(swapped_reqs, want) is False

    # Tool pairing: valid parallel calls pass; orphaned tool message without assistant tool_calls fails
    paired_reqs = [
        {
            "path": "/v1/chat/completions",
            "body": {
                "messages": [
                    {"role": "user", "content": "run parallel"},
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "c1", "type": "function", "function": {"name": "shell", "arguments": "{\"command\":\"echo 1\"}"}},
                            {"id": "c2", "type": "function", "function": {"name": "shell", "arguments": "{\"command\":\"echo 2\"}"}},
                        ],
                    },
                    {"role": "tool", "tool_call_id": "c2", "content": "2"},
                    {"role": "tool", "tool_call_id": "c1", "content": "1"},
                ]
            },
        }
    ]
    orphan_reqs = [
        {
            "path": "/v1/chat/completions",
            "body": {
                "messages": [
                    {"role": "user", "content": "run parallel"},
                    {"role": "tool", "tool_call_id": "c1", "content": "1"},
                ]
            },
        }
    ]
    assert _validate_llm_tool_pairing(paired_reqs, {"c1": "shell", "c2": "shell"}, {"c1", "c2"}) is True
    assert _validate_llm_tool_pairing(orphan_reqs, {"c1": "shell"}, {"c1"}) is False


def test_aud19_visible_html_text_rejects_comments_and_scripts() -> None:
    """AUD-19: HTML visible text extractor accepts valid HTML wrappers and rejects commented/scripted markers."""
    from verifier.scenarios import _extract_visible_html_text

    assert "ArtifactOK" in _extract_visible_html_text("<h1>ArtifactOK</h1>")
    assert "ArtifactOK" in _extract_visible_html_text("<!doctype html><html><body><main><h1>ArtifactOK</h1></main></body></html>")
    assert "ArtifactOK" not in _extract_visible_html_text("<!--<h1>ArtifactOK</h1>-->")
    assert "ArtifactOK" not in _extract_visible_html_text("<script>const x = '<h1>ArtifactOK</h1>';</script>")
    assert "ArtifactOK" not in _extract_visible_html_text("<style>/* ArtifactOK */</style>")


def test_aud16_exchange_bound_tool_results_reject_misattributed_last_turn() -> None:
    """AUD-16: Exchange-scoped required_tools reject moving earlier exchange tool parts onto the final assistant reply."""
    from verifier.scenarios import _validate_message_records

    spec = {
        "min_turns": 6,
        "ordered_turns": [
            {"type": "user", "contains": "Multiply 6 and 7"},
            {"type": "assistant", "contains": "HTTP_MCP_42_OK"},
            {"type": "user", "contains": "RECONNECT_MUL 8 and 9"},
            {"type": "assistant", "contains": "HTTP_MCP_RECONN_72_OK"},
            {"type": "user", "contains": "SSE_MCP_MUL 5 and 11"},
            {"type": "assistant", "contains": "SSE_MCP_55_OK"},
        ],
        "required_tools": [
            {"name_contains": "multiply_numbers", "status": "completed", "output_contains": "product=42", "after_user": "Multiply 6 and 7", "until_assistant": "HTTP_MCP_42_OK"},
            {"name_contains": "multiply_numbers", "status": "completed", "output_contains": "product=72", "after_user": "RECONNECT_MUL 8 and 9", "until_assistant": "HTTP_MCP_RECONN_72_OK"},
            {"name_contains": "multiply_numbers", "status": "completed", "output_contains": "product=55", "after_user": "SSE_MCP_MUL 5 and 11", "until_assistant": "SSE_MCP_55_OK"},
        ],
    }
    good_split = {
        "data": [
            {"id": "u1", "type": "user", "time": {"created": 1}, "text": "Multiply 6 and 7"},
            {"id": "t1", "type": "assistant", "time": {"created": 2}, "content": [{"type": "tool", "name": "remote_calc_multiply_numbers", "state": {"status": "completed", "output": "product=42"}}]},
            {"id": "a1", "type": "assistant", "time": {"created": 3}, "content": [{"type": "text", "text": "HTTP_MCP_42_OK"}]},
            {"id": "u2", "type": "user", "time": {"created": 4}, "text": "RECONNECT_MUL 8 and 9"},
            {"id": "a2", "type": "assistant", "time": {"created": 5}, "content": [{"type": "tool", "name": "remote_calc_multiply_numbers", "state": {"status": "completed", "output": "product=72"}}, {"type": "text", "text": "HTTP_MCP_RECONN_72_OK"}]},
            {"id": "u3", "type": "user", "time": {"created": 6}, "text": "SSE_MCP_MUL 5 and 11"},
            {"id": "a3", "type": "assistant", "time": {"created": 7}, "content": [{"type": "tool", "name": "sse_calc_multiply_numbers", "state": {"status": "completed", "output": "product=55"}}, {"type": "text", "text": "SSE_MCP_55_OK"}]},
        ]
    }
    assert _validate_message_records(good_split, spec, {}) is True

    # Moving all three tool parts onto the last exchange must FAIL
    misattributed = {
        "data": [
            {"id": "u1", "type": "user", "time": {"created": 1}, "text": "Multiply 6 and 7"},
            {"id": "a1", "type": "assistant", "time": {"created": 2}, "content": [{"type": "text", "text": "HTTP_MCP_42_OK"}]},
            {"id": "u2", "type": "user", "time": {"created": 3}, "text": "RECONNECT_MUL 8 and 9"},
            {"id": "a2", "type": "assistant", "time": {"created": 4}, "content": [{"type": "text", "text": "HTTP_MCP_RECONN_72_OK"}]},
            {"id": "u3", "type": "user", "time": {"created": 5}, "text": "SSE_MCP_MUL 5 and 11"},
            {
                "id": "a3",
                "type": "assistant",
                "time": {"created": 6},
                "content": [
                    {"type": "tool", "name": "remote_calc_multiply_numbers", "state": {"status": "completed", "output": "product=42"}},
                    {"type": "tool", "name": "remote_calc_multiply_numbers", "state": {"status": "completed", "output": "product=72"}},
                    {"type": "tool", "name": "sse_calc_multiply_numbers", "state": {"status": "completed", "output": "product=55"}},
                    {"type": "text", "text": "SSE_MCP_55_OK"},
                ],
            },
        ]
    }
    assert _validate_message_records(misattributed, spec, {}) is False


def test_v18_audit_regressions(tmp_path: Path) -> None:
    """Verify AUD-03 (SQLite snapshot isolation), AUD-09 (OpenAPI 3.1 equiv), and AUD-12 (HTTP typed payloads)."""
    import os
    import sqlite3
    from verifier.scenarios import (
        _evaluate_openapi_doc,
        _http_envelope_sig,
        _inspect_sqlite_db,
        _strip_log_only_stubs,
    )

    # AUD-03: _inspect_sqlite_db never creates -wal/-shm sidecars inside candidate home
    home = tmp_path / "cand_home"
    db_dir = home / ".local" / "share" / "opencode"
    db_dir.mkdir(parents=True)
    db_file = db_dir / "opencode.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY)")
    conn.execute("INSERT INTO sessions VALUES ('s1')")
    conn.commit()
    conn.close()
    for sc in ("opencode.db-wal", "opencode.db-shm"):
        (db_dir / sc).unlink(missing_ok=True)
    before = sorted(p.name for p in db_dir.iterdir())
    exists, valid = _inspect_sqlite_db(home)
    after = sorted(p.name for p in db_dir.iterdir())
    assert exists is True and valid is True
    assert before == after == ["opencode.db"]

    # AUD-09: const:null == type:null, additionalProperties:$ref->false == false, enum:[false,true] == boolean
    def _doc(schema: dict, extra_comps: dict | None = None) -> dict:
        return {
            "openapi": "3.1.0",
            "components": {"schemas": extra_comps or {}},
            "paths": {
                "/api/test": {
                    "get": {
                        "operationId": "test.get",
                        "responses": {
                            "200": {
                                "description": "OK",
                                "content": {"application/json": {"schema": schema}},
                            }
                        },
                    }
                }
            },
        }

    s_null_t = _evaluate_openapi_doc(_doc({"type": "null"}), ["/api/test"], "o")
    s_null_c = _evaluate_openapi_doc(_doc({"const": None}), ["/api/test"], "o")
    assert s_null_t == s_null_c

    s_bool_t = _evaluate_openapi_doc(_doc({"type": "boolean"}), ["/api/test"], "o")
    s_bool_e = _evaluate_openapi_doc(_doc({"enum": [False, True]}), ["/api/test"], "o")
    assert s_bool_t == s_bool_e

    s_closed_inline = _evaluate_openapi_doc(
        _doc({"type": "object", "properties": {"id": {"type": "string"}}, "additionalProperties": False}),
        ["/api/test"],
        "o",
    )
    s_closed_ref = _evaluate_openapi_doc(
        _doc(
            {"type": "object", "properties": {"id": {"type": "string"}}, "additionalProperties": {"$ref": "#/components/schemas/Forbidden"}},
            {"Forbidden": False},
        ),
        ["/api/test"],
        "o",
    )
    assert s_closed_inline == s_closed_ref

    # AUD-12: nulling POST create fields or returning log-only list stubs changes envelope & strips log stubs
    real_create = _http_envelope_sig(
        {"data": {"id": "ses_1", "title": "My Task", "directory": "/work"}},
        method="POST",
        req_body={"title": "My Task"},
        clean_path="/api/session",
        status_code=200,
    )
    nulled_create = _http_envelope_sig(
        {"data": {"id": "ses_1", "title": None, "directory": None}},
        method="POST",
        req_body={"title": "My Task"},
        clean_path="/api/session",
        status_code=200,
    )
    assert real_create != nulled_create
    assert real_create["data"]["req_title_matches"] is True
    assert nulled_create["data"]["req_title_matches"] is False

    real_list = _http_envelope_sig({"data": [{"id": "s1", "title": "A"}]}, clean_path="/api/session", status_code=200)
    log_list = _http_envelope_sig({"data": [{"log": "A"}]}, clean_path="/api/session", status_code=200)
    assert real_list != log_list
    assert log_list["data"].get("has_log_only_stub") is True
    assert "MARKER" not in json.dumps(_strip_log_only_stubs({"data": [{"log": "MARKER"}]}))

    # AUD-12: blank typed fields + misplaced output/snapshot markers must not match contains surface
    from verifier.scenarios import _extract_http_contains_surface

    wt_stub = {"data": [{"directory": "", "log": ["wt-verify"]}]}
    assert "wt-verify" not in json.dumps(_extract_http_contains_surface(wt_stub, "/api/worktree"))
    sh_stub = {"data": {"output": "no output", "cursor": "API_SHELL_77"}}
    assert "API_SHELL_77" not in json.dumps(_extract_http_contains_surface(sh_stub, "/api/shell/s1/output"))
    snap_stub = {"data": {"snapshot": "empty", "info": {"log": "PPTY_2_323"}}}
    assert "PPTY_2_323" not in json.dumps(_extract_http_contains_surface(snap_stub, "/api/experimental/persistent-pty/p1/snapshot"))

    # AUD-14: FIFO in candidate SQLite dir must fail fast without blocking (O_NONBLOCK)
    fifo_home = tmp_path / "fifo_home"
    fifo_dir = fifo_home / ".local" / "share" / "opencode"
    fifo_dir.mkdir(parents=True)
    os.mkfifo(fifo_dir / "opencode.db")
    f_exists, f_valid = _inspect_sqlite_db(fifo_home)
    assert f_exists is False and f_valid is False

