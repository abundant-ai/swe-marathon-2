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
