#!/usr/bin/env python3
"""Expanded offline multi-surface probe to measure achievable black-box coverage & 2-run determinism on OpenCode v2.6.6."""

import base64
import http.server
import json
import os
import pty
import select
import shutil
import socketserver
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


OPENCODE_CMD = json.loads(os.environ.get("OPENCODE_CMD_JSON", '["opencode"]'))


class ScriptedLLMAndWebServer:
    """Loopback OpenAI-compatible SSE server + local HTML page for webfetch."""

    def __init__(self, script_fn):
        self.script_fn = script_fn
        self.requests = []
        self.lock = threading.Lock()
        ref = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                if self.path.endswith("/models"):
                    body = json.dumps({
                        "object": "list",
                        "data": [{"id": "mock-1", "object": "model", "created": 1700000000, "owned_by": "mock"}],
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/doc.html":
                    body = b"<html><body><h1>Loopback Doc</h1><p>Secret value is 777.</p></body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                req_json = json.loads(raw.decode("utf-8"))
                with ref.lock:
                    turn = len(ref.requests)
                    ref.requests.append({"path": self.path, "body": req_json})
                spec = ref.script_fn(turn, req_json)
                if spec.get("http_status", 200) != 200:
                    body = json.dumps({"error": {"message": "rate limited", "type": "rate_limit_error"}}).encode()
                    self.send_response(spec["http_status"])
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Retry-After", "0")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if req_json.get("stream", False):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    for ch in ref._stream_chunks(turn, spec):
                        self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
                        self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                else:
                    body = json.dumps(ref._nonstream(turn, spec)).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        self.httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @staticmethod
    def _stream_chunks(turn, spec):
        cid = f"chatcmpl-m-{turn}"
        chunks = [{
            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}],
        }]
        if spec.get("reasoning"):
            chunks.append({
                "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
                "choices": [{"index": 0, "delta": {"reasoning_content": spec["reasoning"]}, "finish_reason": None}],
            })
        if spec.get("text"):
            chunks.append({
                "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
                "choices": [{"index": 0, "delta": {"content": spec["text"]}, "finish_reason": None}],
            })
        tcs = spec.get("tool_calls") or []
        for idx, tc in enumerate(tcs):
            chunks.append({
                "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
                "choices": [{
                    "index": 0,
                    "delta": {"tool_calls": [{
                        "index": idx, "id": tc["id"], "type": "function",
                        "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])},
                    }]},
                    "finish_reason": None,
                }],
            })
        chunks.append({
            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tcs else "stop"}],
            "usage": {"prompt_tokens": 120 + turn * 15, "completion_tokens": 30, "total_tokens": 150 + turn * 15},
        })
        return chunks

    @staticmethod
    def _nonstream(turn, spec):
        msg = {"role": "assistant", "content": spec.get("text", "")}
        if spec.get("tool_calls"):
            msg["tool_calls"] = [
                {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])}}
                for tc in spec["tool_calls"]
            ]
        return {
            "id": f"chatcmpl-m-{turn}", "object": "chat.completion", "created": 1700000000 + turn, "model": "mock-1",
            "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if spec.get("tool_calls") else "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
        }

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def api_req(base, method, path, password, body=None, directory=None, timeout=15):
    url = base + path
    if directory:
        sep = "&" if "?" in url else "?"
        url += f"{sep}directory={urllib.parse.quote(directory)}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    tok = base64.b64encode(f"opencode:{password}".encode()).decode()
    req.add_header("Authorization", f"Basic {tok}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                return resp.status, json.loads(raw.decode())
            except Exception:
                return resp.status, raw.decode(errors="replace")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode())
        except Exception:
            return e.code, raw.decode(errors="replace")


def write_mcp_server(path: Path):
    path.write_text('''#!/usr/bin/env python3
import json, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {
            "jsonrpc": "2.0", "id": mid,
            "result": {
                "protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "calc-mcp", "version": "1.0.0"},
            },
        }
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0", "id": mid,
            "result": {"tools": [{
                "name": "add_numbers",
                "description": "Add two integers",
                "inputSchema": {
                    "type": "object",
                    "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                    "required": ["a", "b"],
                },
            }]},
        }
    elif method == "resources/list":
        resp = {
            "jsonrpc": "2.0", "id": mid,
            "result": {"resources": [{"uri": "calc://constants/pi", "name": "pi", "mimeType": "text/plain"}]},
        }
    elif method == "resources/read":
        resp = {
            "jsonrpc": "2.0", "id": mid,
            "result": {"contents": [{"uri": "calc://constants/pi", "mimeType": "text/plain", "text": "3.14159"}]},
        }
    elif method == "tools/call":
        args = msg.get("params", {}).get("arguments", {})
        s = int(args.get("a", 0)) + int(args.get("b", 0))
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"sum={s}"}]}}
    else:
        if mid is None:
            continue
        resp = {"jsonrpc": "2.0", "id": mid, "result": {}}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
''')
    path.chmod(0o755)


def make_workspace(root: Path, llm_port: int, mcp_path: Path, ask_shell: bool = False):
    if root.exists():
        shutil.rmtree(root)
    home = root / "home"
    proj = root / "proj"
    home.mkdir(parents=True)
    proj.mkdir(parents=True)
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["OPENCODE_PASSWORD"] = "cov-pw"
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["XDG_DATA_HOME"] = str(home / ".local" / "share")
    env["XDG_STATE_HOME"] = str(home / ".local" / "state")
    env["XDG_CACHE_HOME"] = str(home / ".cache")

    subprocess.run(["git", "init", "-q"], cwd=proj, env=env, check=True)
    subprocess.run(["git", "config", "user.email", "cov@example.com"], cwd=proj, env=env, check=True)
    subprocess.run(["git", "config", "user.name", "Cov"], cwd=proj, env=env, check=True)
    (proj / "AGENTS.md").write_text("# Project Instructions\nAlways keep functions pure.\n")
    (proj / "app.py").write_text("def add(a, b):\n    return a - b\n\ndef mul(a, b):\n    return a * b\n\nif __name__ == '__main__':\n    print(add(2, 3))\n")
    skill_dir = proj / ".opencode" / "skills" / "greet-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: greet-skill\ndescription: A deterministic probe skill\n---\nAlways say HELLO_SKILL.\n")
    subprocess.run(["git", "add", "."], cwd=proj, env=env, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, env=env, check=True)

    cfg = {
        "model": "mock/mock-1",
        "update": False,
        "agents": {
            "reviewer": {
                "description": "Custom read-only reviewer agent",
                "mode": "subagent",
                "system": "You review code concisely.",
            }
        },
        "commands": {
            "ping": {
                "description": "Quick ping command",
                "template": "Respond with PONG_CMD",
            }
        },
        "mcp": {
            "servers": {
                "calc": {"type": "local", "command": ["python3", str(mcp_path)]}
            }
        },
        "providers": {
            "mock": {
                "name": "Mock",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"http://127.0.0.1:{llm_port}/v1", "apiKey": "k"},
                "models": {
                    "mock-1": {
                        "name": "Mock 1",
                        "capabilities": {"tools": True, "reasoning": {"supported": True}},
                        "limit": {"context": 128000, "output": 4096},
                    }
                },
            }
        },
    }
    if ask_shell:
        cfg["permissions"] = [{"action": "shell", "resource": "*", "effect": "ask"}]
    (proj / "opencode.json").write_text(json.dumps(cfg, indent=2))
    return home, proj, env


def run_oc(args, *, cwd, env, timeout=45):
    return subprocess.run(OPENCODE_CMD + args, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def main():
    t_start = time.perf_counter()
    root = Path("/tmp/oc-cov-ws")
    mcp_script = Path("/tmp/oc-cov-mcp.py")
    write_mcp_server(mcp_script)
    summary = {}

    retry_done = {"flag": False}

    def script_fn(turn, req):
        tools = [t["function"]["name"] for t in req.get("tools", []) if t.get("type") == "function"]
        if not tools:
            return {"text": "High Coverage Probe Session"}
        # Inject one 429 retry to cover retry logic!
        if not retry_done["flag"]:
            retry_done["flag"] = True
            return {"http_status": 429}
        tool_msgs = [m for m in req.get("messages", []) if m.get("role") == "tool"]
        seen = {m.get("tool_call_id") for m in tool_msgs}
        msgs_text = " ".join(str(m.get("content", "")) for m in req.get("messages", []))

        # Subagent prompt path
        if "REVIEW_THIS" in msgs_text:
            return {"text": "SUBAGENT_REVIEW_OK"}
        # Command prompt path
        if "PONG_CMD" in msgs_text:
            return {"text": "PONG_CMD_OK"}
        # Permission probe path
        if "RUN_PERM_SHELL" in msgs_text:
            if "p_sh" not in seen:
                return {"tool_calls": [{"id": "p_sh", "name": "shell", "arguments": {"command": "echo PERM_GRANTED"}}]}
            return {"text": "PERM_FLOW_COMPLETE"}
        # Main rich multi-tool sweep
        if "t_read" not in seen:
            return {
                "reasoning": "Let me inspect the repository files first.",
                "tool_calls": [
                    {"id": "t_read", "name": "read", "arguments": {"path": str(root / "proj" / "app.py"), "offset": 1, "limit": 10}},
                    {"id": "t_read_miss", "name": "read", "arguments": {"path": str(root / "proj" / "missing.py")}},
                    {"id": "t_glob", "name": "glob", "arguments": {"pattern": "*.py", "path": str(root / "proj")}},
                ],
            }
        if "t_edit" not in seen:
            tcs = [
                {"id": "t_edit", "name": "edit", "arguments": {"path": str(root / "proj" / "app.py"), "oldString": "return a - b", "newString": "return a + b"}},
                {"id": "t_edit_bad", "name": "edit", "arguments": {"path": str(root / "proj" / "app.py"), "oldString": "NONEXISTENT_STR", "newString": "x"}},
                {"id": "t_write", "name": "write", "arguments": {"path": str(root / "proj" / "sub" / "notes.txt"), "content": "note-alpha\nnote-beta\n"}},
                {"id": "t_skill", "name": "skill", "arguments": {"id": "greet-skill"}},
            ]
            if "webfetch" in tools:
                tcs.append({"id": "t_web", "name": "webfetch", "arguments": {"url": f"http://127.0.0.1:{llm.port}/doc.html", "format": "markdown"}})
            if "execute" in tools:
                tcs.append({"id": "t_exec", "name": "execute", "arguments": {"code": "return 6 * 7"}})
            return {"tool_calls": tcs}
        if "t_grep" not in seen:
            tcs = [
                {"id": "t_grep", "name": "grep", "arguments": {"pattern": "return a \\+ b", "path": str(root / "proj")}},
                {"id": "t_sh", "name": "shell", "arguments": {"command": "python3 app.py"}},
                {"id": "t_sh_fail", "name": "shell", "arguments": {"command": "exit 7"}},
            ]
            if "subagent" in tools:
                tcs.append({"id": "t_sub", "name": "subagent", "arguments": {"agent": "reviewer", "description": "Review app", "prompt": "REVIEW_THIS"}})
            return {"tool_calls": tcs}
        return {"text": "ALL_TOOLS_VERIFIED_OK"}

    llm = ScriptedLLMAndWebServer(script_fn)
    _, proj, env = make_workspace(root, llm.port, mcp_script, ask_shell=False)

    try:
        # Family 1: CLI commands & flags
        cli_ok = 0
        cli_cmds = [
            ["--version"],
            ["--help"],
            ["--completions", "bash"],
            ["debug", "paths"],
            ["--standalone", "debug", "agents"],
            ["--standalone", "debug", "config"],
            ["--standalone", "models"],
            ["--standalone", "stats"],
            ["--standalone", "session", "list"],
        ]
        for args in cli_cmds:
            r = run_oc(args, cwd=proj, env=env, timeout=30)
            if r.returncode == 0:
                cli_ok += 1
        summary["cli_cmds"] = f"{cli_ok}/{len(cli_cmds)}"

        # Family 2-5: Rich multi-tool streaming agent loop via CLI
        r_run = run_oc(
            ["run", "--standalone", "--auto", "--format", "json", "--thinking", "--model", "mock/mock-1", "Fix app.py and sweep all tools"],
            cwd=proj, env=env, timeout=60,
        )
        tool_seen = {}
        for req in llm.requests:
            for m in req["body"].get("messages", []):
                if m.get("role") == "tool":
                    tool_seen.setdefault(m.get("tool_call_id"), str(m.get("content", ""))[:80])
        summary["cli_multi_tool"] = {
            "rc": r_run.returncode,
            "tools_executed": sorted(tool_seen.keys()),
            "app_fixed": "return a + b" in (proj / "app.py").read_text(),
            "notes_written": (proj / "sub" / "notes.txt").exists(),
        }

        # Family 6-14: Server HTTP/OpenAPI/SSE/Permissions/Fork/Revert/Worktree/FS/VCS/MCP/Blobs/Shell/PTY/Persistence
        _, proj2, env2 = make_workspace(root, llm.port, mcp_script, ask_shell=True)
        base = "http://127.0.0.1:14199"
        srv = subprocess.Popen(
            OPENCODE_CMD + ["serve", "--port", "14199", "--hostname", "127.0.0.1"],
            cwd=proj2, env=env2, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        sse_types = []
        stop_sse = threading.Event()

        def read_sse():
            req = urllib.request.Request(f"{base}/api/event?directory={urllib.parse.quote(str(proj2))}")
            req.add_header("Authorization", "Basic " + base64.b64encode(b"opencode:cov-pw").decode())
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    while not stop_sse.is_set():
                        line = resp.readline()
                        if not line:
                            break
                        s = line.decode(errors="replace").strip()
                        if s.startswith("data:"):
                            try:
                                sse_types.append(json.loads(s[5:].strip()).get("type", "?"))
                            except Exception:
                                pass
            except Exception:
                pass

        try:
            for _ in range(80):
                try:
                    if api_req(base, "GET", "/api/info", "cov-pw")[0] == 200:
                        break
                except Exception:
                    pass
                time.sleep(0.25)

            threading.Thread(target=read_sse, daemon=True).start()
            time.sleep(0.3)

            api_results = {}
            def call(name, method, path, body=None, use_dir=True):
                st, res = api_req(base, method, path, "cov-pw", body=body, directory=str(proj2) if use_dir else None)
                api_results[name] = st
                return st, res

            call("openapi", "GET", "/openapi.json", use_dir=False)
            call("info", "GET", "/api/info", use_dir=False)
            call("agent_list", "GET", "/api/agent")
            call("agent_get", "GET", "/api/agent/build")
            call("model_list", "GET", "/api/model")
            call("model_default", "GET", "/api/model/default")
            call("provider_list", "GET", "/api/provider")
            call("provider_get", "GET", "/api/provider/mock")
            call("config_get", "GET", "/api/config")
            call("config_shells", "GET", "/api/config/shell")
            call("command_list", "GET", "/api/command")
            call("skill_list", "GET", "/api/skill")
            call("project_list", "GET", "/api/project")
            call("location_get", "GET", "/api/location")
            call("flag_get", "GET", "/api/experimental/flag")
            call("form_list", "GET", "/api/form")
            call("plugin_list", "GET", "/api/plugin")
            call("mcp_list", "GET", "/api/mcp")
            call("mcp_connect", "POST", "/api/experimental/mcp/calc/connect")
            call("mcp_resources", "GET", "/api/mcp/resource")
            call("fs_list", "GET", "/api/fs/list")
            call("fs_read", "GET", "/api/fs/read/app.py")
            call("fs_find", "GET", "/api/fs/find?query=app")
            call("vcs_get", "GET", "/api/vcs")
            call("vcs_status", "GET", "/api/vcs/status")
            call("vcs_branch", "GET", "/api/vcs/branch")
            call("vcs_diff", "GET", "/api/vcs/diff?mode=working")
            call("vcs_base", "GET", "/api/vcs/base")
            call("perm_saved", "GET", "/api/permission/saved")
            call("perm_reqs", "GET", "/api/permission/request")
            call("session_stats", "GET", "/api/experimental/session/stats")
            call("session_active", "GET", "/api/session/active")
            call("shell_list", "GET", "/api/shell")
            call("pty_list", "GET", "/api/pty")
            call("blob_list", "GET", "/api/experimental/blob")
            call("credential_list", "GET", "/api/credential")
            call("reference_list", "GET", "/api/reference")

            # Session lifecycle + permission ask/approve + command + fork + export + import + instructions
            _, ses = call("session_create", "POST", "/api/session", {"title": "API Cov Session"})
            sid = ses.get("data", {}).get("id")
            if sid:
                call("session_get", "GET", f"/api/session/{sid}")
                call("session_patch", "PATCH", f"/api/session/{sid}", {"title": "Renamed Cov Session"})
                call("session_agent", "POST", f"/api/session/{sid}/agent", {"agent": "plan"})
                call("session_agent_build", "POST", f"/api/session/{sid}/agent", {"agent": "build"})
                call("session_model", "POST", f"/api/session/{sid}/model", {"model": {"providerID": "mock", "id": "mock-1"}})
                call("session_instr_put", "PUT", f"/api/experimental/session/{sid}/instructions/entries/k1", {"value": "rule 1"})
                call("session_instr_list", "GET", f"/api/experimental/session/{sid}/instructions/entries")
                call("session_instr_del", "DELETE", f"/api/experimental/session/{sid}/instructions/entries/k1")
                call("session_prompt_perm", "POST", f"/api/session/{sid}/prompt", {"text": "RUN_PERM_SHELL", "model": {"providerID": "mock", "id": "mock-1"}})
                # Poll and approve permission!
                for _ in range(30):
                    _, perms = api_req(base, "GET", f"/api/session/{sid}/permission", "cov-pw", directory=str(proj2))
                    plist = perms.get("data", []) if isinstance(perms, dict) else []
                    if plist:
                        pid = plist[0]["id"]
                        call("perm_reply_allow", "POST", f"/api/session/{sid}/permission/{pid}/reply", {"decision": "once"})
                        break
                    time.sleep(0.2)
                time.sleep(1.5)
                call("session_messages", "GET", f"/api/session/{sid}/message")
                call("session_diff", "GET", f"/api/session/{sid}/diff")
                call("session_context", "GET", f"/api/session/{sid}/context")
                call("session_context_usage", "GET", f"/api/experimental/session/{sid}/context/usage")
                call("session_command", "POST", f"/api/session/{sid}/command", {"name": "ping", "text": ""})
                time.sleep(0.8)
                call("session_fork", "POST", f"/api/session/{sid}/fork", {})
                _, exp = call("session_export", "GET", f"/api/experimental/session/{sid}/export")
                if isinstance(exp, dict) and isinstance(exp.get("data"), dict):
                    call("session_import", "POST", "/api/experimental/session/import", exp["data"])
                call("session_compact", "POST", f"/api/session/{sid}/compact", {"model": {"providerID": "mock", "id": "mock-1"}})
                time.sleep(0.5)

            # Worktree create/list/remove (using projectID from /api/project)
            _, projs = api_req(base, "GET", "/api/project", "cov-pw", directory=str(proj2))
            plist_p = projs.get("data", projs) if isinstance(projs, dict) else projs
            proj_id = plist_p[0]["id"] if isinstance(plist_p, list) and plist_p else None
            if proj_id:
                st_wt, wt = call("worktree_create", "POST", "/api/worktree", {"projectID": proj_id, "name": "cov-wt"}, use_dir=False)
                call("worktree_list", "GET", f"/api/worktree?projectID={urllib.parse.quote(proj_id)}", use_dir=False)
                wt_dir = wt.get("data", {}).get("directory") if isinstance(wt, dict) else None
                if wt_dir:
                    call("worktree_remove", "DELETE", "/api/worktree", {"directory": wt_dir}, use_dir=False)

            # opencode api CLI against running server
            r_api_cli = run_oc(["--server", base, "api", "server.info"], cwd=proj2, env=env2, timeout=20)
            summary["api_cli_rc"] = r_api_cli.returncode

            # TUI PTY probe against running server
            mfd, sfd = pty.openpty()
            tui_env = env2.copy()
            tui_env["TERM"] = "xterm-256color"
            tui_p = subprocess.Popen(OPENCODE_CMD + ["--server", base, str(proj2)], cwd=proj2, env=tui_env, stdin=sfd, stdout=sfd, stderr=sfd, close_fds=True)
            os.close(sfd)
            tui_bytes = bytearray()
            dl = time.time() + 3.5
            while time.time() < dl:
                rl, _, _ = select.select([mfd], [], [], 0.2)
                if rl:
                    try:
                        chunk = os.read(mfd, 4096)
                        if not chunk:
                            break
                        tui_bytes.extend(chunk)
                    except OSError:
                        break
            try:
                os.write(mfd, b"\x03\x03")
                time.sleep(0.2)
            except OSError:
                pass
            tui_p.terminate()
            try:
                tui_p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                tui_p.kill()
            os.close(mfd)
            summary["tui_pty_bytes"] = len(tui_bytes)

            stop_sse.set()
            summary["sse_unique_types"] = sorted(set(sse_types))
            ok_2xx = sum(1 for v in api_results.values() if 200 <= v < 300)
            summary["api_calls_2xx"] = f"{ok_2xx}/{len(api_results)}"
            summary["api_non_2xx"] = {k: v for k, v in api_results.items() if not (200 <= v < 300)}

            # ACP JSON-RPC probe
            acp = subprocess.Popen(OPENCODE_CMD + ["acp"], cwd=proj2, env=env2, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            acp_res = {}
            for mid, method, params in [
                (1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}}),
                (2, "session/new", {"cwd": str(proj2), "mcpServers": []}),
                (3, "session/list", {"cwd": str(proj2)}),
            ]:
                try:
                    acp.stdin.write(json.dumps({"jsonrpc": "2.0", "id": mid, "method": method, "params": params}) + "\n")
                    acp.stdin.flush()
                    rl, _, _ = select.select([acp.stdout], [], [], 10.0)
                    line = acp.stdout.readline().strip() if rl else ""
                    acp_res[method] = "result" in line
                except BrokenPipeError:
                    acp_res[method] = False
                    break
            acp.terminate()
            try:
                acp.wait(timeout=3)
            except subprocess.TimeoutExpired:
                acp.kill()
            summary["acp"] = acp_res
        finally:
            srv.terminate()
            try:
                srv.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv.kill()

        summary["elapsed_sec"] = round(time.perf_counter() - t_start, 2)
        print(json.dumps(summary, indent=2))
    finally:
        llm.close()
        shutil.rmtree(root, ignore_errors=True)
        mcp_script.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
