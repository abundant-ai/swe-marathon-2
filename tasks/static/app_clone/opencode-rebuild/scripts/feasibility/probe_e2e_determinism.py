#!/usr/bin/env python3
"""Probe 2 (complete): Full offline deterministic mock-LLM agent loop, MCP, API/SSE, permissions, fork, diff, persistence, Web UI assets, TUI PTY, ACP, and 2-run determinism."""

import base64
import http.server
import json
import os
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


class ScriptedLLMServer:
    """Deterministic local OpenAI-compatible streaming SSE server."""

    def __init__(self, script_fn):
        self.script_fn = script_fn
        self.requests = []
        self.lock = threading.Lock()
        server_ref = self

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
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                req_json = json.loads(raw.decode("utf-8"))
                with server_ref.lock:
                    turn = len(server_ref.requests)
                    server_ref.requests.append({"path": self.path, "body": req_json})
                resp_spec = server_ref.script_fn(turn, req_json)
                if req_json.get("stream", False):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    for ch in server_ref._build_stream_chunks(turn, resp_spec):
                        self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
                        self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                else:
                    body = json.dumps(server_ref._build_nonstream(turn, resp_spec)).encode()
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
    def _build_stream_chunks(turn, spec):
        cid = f"chatcmpl-mock-{turn}"
        chunks = [{
            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}],
        }]
        if spec.get("text"):
            chunks.append({
                "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
                "choices": [{"index": 0, "delta": {"content": spec["text"]}, "finish_reason": None}],
            })
        tool_calls = spec.get("tool_calls") or []
        for idx, tc in enumerate(tool_calls):
            chunks.append({
                "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
                "choices": [{
                    "index": 0,
                    "delta": {"tool_calls": [{"index": idx, "id": tc["id"], "type": "function",
                                              "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])}}]},
                    "finish_reason": None,
                }],
            })
        chunks.append({
            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": "mock-1",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tool_calls else "stop"}],
            "usage": {"prompt_tokens": 100 + turn * 10, "completion_tokens": 25, "total_tokens": 125 + turn * 10},
        })
        return chunks

    @staticmethod
    def _build_nonstream(turn, spec):
        msg = {"role": "assistant", "content": spec.get("text", "")}
        if spec.get("tool_calls"):
            msg["tool_calls"] = [
                {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])}}
                for tc in spec["tool_calls"]
            ]
        return {
            "id": f"chatcmpl-mock-{turn}", "object": "chat.completion", "created": 1700000000 + turn, "model": "mock-1",
            "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if spec.get("tool_calls") else "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
        }

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def api_req(base_url, method, path, password, body=None, directory=None, timeout=15):
    url = base_url + path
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
                return resp.status, raw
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
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "probe-mcp", "version": "1.0.0"},
            },
        }
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0", "id": mid,
            "result": {"tools": [{
                "name": "add_numbers",
                "description": "Add two integers deterministically",
                "inputSchema": {
                    "type": "object",
                    "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                    "required": ["a", "b"],
                },
            }]},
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


def setup_fixed_env(root: Path, llm_port: int, mcp_path: Path | None = None, ask_shell: bool = False):
    if root.exists():
        shutil.rmtree(root)
    home = root / "home"
    proj = root / "proj"
    home.mkdir(parents=True)
    proj.mkdir(parents=True)
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["OPENCODE_PASSWORD"] = "probe-pw"
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["XDG_DATA_HOME"] = str(home / ".local" / "share")
    env["XDG_STATE_HOME"] = str(home / ".local" / "state")
    env["XDG_CACHE_HOME"] = str(home / ".cache")
    subprocess.run(["git", "init", "-q"], cwd=proj, env=env, check=True)
    subprocess.run(["git", "config", "user.email", "p@example.com"], cwd=proj, env=env, check=True)
    subprocess.run(["git", "config", "user.name", "Probe"], cwd=proj, env=env, check=True)
    (proj / "app.py").write_text("def add(a, b):\n    return a - b\n\nif __name__ == '__main__':\n    print(add(2, 3))\n")
    subprocess.run(["git", "add", "."], cwd=proj, env=env, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, env=env, check=True)

    cfg = {
        "model": "mock/mock-1",
        "update": False,
        "providers": {
            "mock": {
                "name": "Mock",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"http://127.0.0.1:{llm_port}/v1", "apiKey": "mock-key"},
                "models": {
                    "mock-1": {
                        "name": "Mock 1",
                        "capabilities": {"tools": True},
                        "limit": {"context": 128000, "output": 4096},
                    }
                },
            }
        },
    }
    if mcp_path is not None:
        cfg["mcp"] = {"servers": {"calc": {"type": "local", "command": ["python3", str(mcp_path)]}}}
    if ask_shell:
        cfg["permissions"] = [{"action": "shell", "resource": "*", "effect": "ask"}]
    (proj / "opencode.json").write_text(json.dumps(cfg, indent=2))
    return home, proj, env


def run_cli_2run_determinism():
    fixed_root = Path("/tmp/oc-canon-ws")
    mcp_script = Path("/tmp/oc-canon-mcp.py")
    write_mcp_server(mcp_script)
    results = []
    all_tools = []

    for run_idx in range(2):
        def script_fn(turn, req):
            tools = [t["function"]["name"] for t in req.get("tools", []) if t.get("type") == "function"]
            if tools and run_idx == 0 and not all_tools:
                all_tools.extend(tools)
            if not tools:
                return {"text": "Fix add function"}
            tool_msgs = [m for m in req.get("messages", []) if m.get("role") == "tool"]
            seen_ids = {m.get("tool_call_id") for m in tool_msgs}
            if "call_1" not in seen_ids:
                return {"tool_calls": [{"id": "call_1", "name": "read", "arguments": {"path": str(fixed_root / "proj" / "app.py")}}]}
            if "call_2" not in seen_ids:
                tcs = [
                    {
                        "id": "call_2", "name": "edit",
                        "arguments": {
                            "path": str(fixed_root / "proj" / "app.py"),
                            "oldString": "return a - b",
                            "newString": "return a + b",
                        },
                    },
                    {
                        "id": "call_2b", "name": "write",
                        "arguments": {
                            "path": str(fixed_root / "proj" / "result.txt"),
                            "content": "patched-ok\n",
                        },
                    },
                ]
                mcp_tool = next((t for t in tools if "add_numbers" in t), None)
                if mcp_tool:
                    tcs.append({"id": "call_mcp", "name": mcp_tool, "arguments": {"a": 19, "b": 23}})
                return {"tool_calls": tcs}
            if "call_3" not in seen_ids:
                return {"tool_calls": [
                    {"id": "call_3", "name": "grep", "arguments": {"pattern": "return a \\+ b", "path": str(fixed_root / "proj")}},
                    {"id": "call_4", "name": "shell", "arguments": {"command": "python3 app.py"}},
                ]}
            py_out = next((m.get("content", "") for m in tool_msgs if m.get("tool_call_id") == "call_4"), "")
            mcp_out = next((m.get("content", "") for m in tool_msgs if m.get("tool_call_id") == "call_mcp"), "")
            return {"text": f"FIXED_OK py={str(py_out).strip()} mcp={str(mcp_out).strip()}"}

        llm = ScriptedLLMServer(script_fn)
        _, proj, env = setup_fixed_env(fixed_root, llm.port, mcp_path=mcp_script)
        try:
            r = subprocess.run(
                ["opencode", "run", "--standalone", "--auto", "--format", "json", "--model", "mock/mock-1", "Fix app.py"],
                cwd=proj, env=env, capture_output=True, text=True, timeout=45,
            )
            seen_tc = {}
            for req in llm.requests:
                for m in req["body"].get("messages", []):
                    if m.get("role") == "tool":
                        seen_tc.setdefault(m.get("tool_call_id"), str(m.get("content", "")))
            results.append({
                "rc": r.returncode,
                "app_py": (proj / "app.py").read_text(),
                "result_txt": (proj / "result.txt").read_text() if (proj / "result.txt").exists() else None,
                "tool_results": seen_tc,
                "turns": len(llm.requests),
            })
        finally:
            llm.close()
    shutil.rmtree(fixed_root, ignore_errors=True)
    mcp_script.unlink(missing_ok=True)

    print("=== 1. CLI MULTI-TOOL AGENT LOOP + MCP + 2-RUN DETERMINISM ===")
    print("Tools exposed:", all_tools)
    for i, res in enumerate(results):
        print(f"Run {i}: rc={res['rc']} turns={res['turns']} result_txt={res['result_txt']!r} fixed={'a + b' in res['app_py']}")
        for k, v in sorted(res["tool_results"].items()):
            print(f"  {k}: {v[:120]!r}")
    print(f"BYTE-IDENTICAL 2-RUN DETERMINISM: rc={results[0]['rc']==results[1]['rc']} app_py={results[0]['app_py']==results[1]['app_py']} result_txt={results[0]['result_txt']==results[1]['result_txt']} all_tool_results={results[0]['tool_results']==results[1]['tool_results']}")


def run_server_permissions_sse_webui_acp():
    fixed_root = Path("/tmp/oc-srv-ws")
    mcp_script = Path("/tmp/oc-srv-mcp.py")
    write_mcp_server(mcp_script)

    def script_fn(turn, req):
        tools = [t["function"]["name"] for t in req.get("tools", []) if t.get("type") == "function"]
        if not tools:
            return {"text": "Server Session"}
        tool_msgs = [m for m in req.get("messages", []) if m.get("role") == "tool"]
        if not tool_msgs:
            return {"tool_calls": [{"id": "s1", "name": "shell", "arguments": {"command": "echo PERM_APPROVED_42"}}]}
        return {"text": f"SERVER_DONE {tool_msgs[-1].get('content', '').strip()}"}

    llm = ScriptedLLMServer(script_fn)
    _, proj, env = setup_fixed_env(fixed_root, llm.port, mcp_path=mcp_script, ask_shell=True)
    base = "http://127.0.0.1:14099"
    srv = subprocess.Popen(
        ["opencode", "serve", "--port", "14099", "--hostname", "127.0.0.1"],
        cwd=proj, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    sse_events = []
    stop_sse = threading.Event()

    def sse_reader():
        req = urllib.request.Request(f"{base}/api/event?directory={urllib.parse.quote(str(proj))}")
        tok = base64.b64encode(b"opencode:probe-pw").decode()
        req.add_header("Authorization", f"Basic {tok}")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                while not stop_sse.is_set():
                    line = resp.readline()
                    if not line:
                        break
                    s = line.decode(errors="replace").strip()
                    if s.startswith("data:"):
                        try:
                            ev = json.loads(s[5:].strip())
                            sse_events.append(ev.get("type", "?"))
                        except Exception:
                            pass
        except Exception:
            pass

    try:
        for _ in range(50):
            try:
                st, _ = api_req(base, "GET", "/api/info", "probe-pw")
                if st == 200:
                    break
            except Exception:
                pass
            time.sleep(0.2)

        t_sse = threading.Thread(target=sse_reader, daemon=True)
        t_sse.start()
        time.sleep(0.3)

        print("\n=== 2. SERVER API + MCP STATUS + SSE + PERMISSIONS + FORK + EXPORT + WEB ASSETS ===")
        s_mcp, mcp_st = api_req(base, "GET", "/api/mcp", "probe-pw", directory=str(proj))
        print(f"  GET /api/mcp      -> {s_mcp} {str(mcp_st)[:200]}")

        s_cr, ses = api_req(base, "POST", "/api/session", "probe-pw", body={"title": "Probe Session"}, directory=str(proj))
        ses_id = ses["data"]["id"]
        s_pr, pr_res = api_req(
            base, "POST", f"/api/session/{ses_id}/prompt", "probe-pw",
            body={"text": "Run echo", "model": {"providerID": "mock", "id": "mock-1"}},
            directory=str(proj),
        )
        print(f"  POST /prompt      -> {s_pr} {str(pr_res)[:160]}")

        # Poll permission request and approve!
        approved = False
        for _ in range(30):
            s_p, perms = api_req(base, "GET", f"/api/session/{ses_id}/permission", "probe-pw", directory=str(proj))
            plist = perms.get("data", []) if isinstance(perms, dict) else []
            if plist:
                req_id = plist[0].get("id")
                s_rep, rep = api_req(
                    base, "POST", f"/api/session/{ses_id}/permission/{req_id}/reply", "probe-pw",
                    body={"reply": "once"}, directory=str(proj),
                )
                print(f"  PERMISSION INTERCEPTED & REPLIED! req_id={req_id} status={s_rep} body={str(rep)[:120]}")
                approved = True
                break
            time.sleep(0.2)
        if not approved:
            print("  No pending permission seen (check permissions config format)")

        # Wait for assistant message
        time.sleep(2.0)
        s_ml, msgs = api_req(base, "GET", f"/api/session/{ses_id}/message", "probe-pw", directory=str(proj))
        mlist = msgs.get("data", []) if isinstance(msgs, dict) else []
        print(f"  GET /message      -> {s_ml} count={len(mlist)}")
        s_fk, forked = api_req(base, "POST", f"/api/session/{ses_id}/fork", "probe-pw", body={}, directory=str(proj))
        fk_id = forked.get("data", {}).get("id") if isinstance(forked, dict) else None
        print(f"  POST /fork        -> {s_fk} forked_id={fk_id}")
        s_ex, exp = api_req(base, "GET", f"/api/experimental/session/{ses_id}/export", "probe-pw", directory=str(proj))
        print(f"  GET /export       -> {s_ex} exported_len={len(json.dumps(exp))}")

        # Web UI assets offline check
        s_html, html_b = api_req(base, "GET", "/", "probe-pw")
        html_str = html_b.decode(errors="replace") if isinstance(html_b, bytes) else str(html_b)
        import re
        wasm_m = re.search(r'href="(app_bg\.wasm[^"]*)"', html_str)
        wasm_st = api_req(base, "GET", "/" + wasm_m.group(1), "probe-pw")[0] if wasm_m else None
        print(f"  Web UI offline: GET / -> {s_html} ({len(html_str)}B), GET /{wasm_m.group(1) if wasm_m else '?'} -> {wasm_st}")

        stop_sse.set()
        print(f"  SSE /api/event captured {len(sse_events)} events: {sse_events[:12]}")

        # Restart persistence
        srv.terminate()
        srv.wait(timeout=5)
        srv2 = subprocess.Popen(
            ["opencode", "serve", "--port", "14099", "--hostname", "127.0.0.1"],
            cwd=proj, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        try:
            for _ in range(40):
                try:
                    if api_req(base, "GET", "/api/info", "probe-pw")[0] == 200:
                        break
                except Exception:
                    pass
                time.sleep(0.2)
            s_ls, sessions = api_req(base, "GET", "/api/session", "probe-pw", directory=str(proj))
            ids = [s.get("id") for s in sessions.get("data", [])]
            print(f"  Restart persistence: sessions={len(ids)} orig={ses_id in ids} fork={fk_id in ids}")

            # ACP stdio JSON-RPC probe
            print("\n=== 3. ACP JSON-RPC PROBE ===")
            acp = subprocess.Popen(
                ["opencode", "acp"],
                cwd=proj, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            acp.stdin.write(json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": 1, "clientCapabilities": {}},
            }) + "\n")
            acp.stdin.flush()
            rlist, _, _ = select.select([acp.stdout], [], [], 8.0)
            acp_line = acp.stdout.readline().strip() if rlist else "<timeout>"
            print(f"  ACP initialize: {acp_line[:220]}")
            acp.stdin.write(json.dumps({
                "jsonrpc": "2.0", "id": 2, "method": "session/new",
                "params": {"cwd": str(proj), "mcpServers": []},
            }) + "\n")
            acp.stdin.flush()
            rlist2, _, _ = select.select([acp.stdout], [], [], 8.0)
            acp_line2 = acp.stdout.readline().strip() if rlist2 else "<timeout>"
            print(f"  ACP session/new: {acp_line2[:220]}")
            acp.terminate()
            try:
                acp.wait(timeout=3)
            except subprocess.TimeoutExpired:
                acp.kill()
        finally:
            srv2.terminate()
            try:
                srv2.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv2.kill()
    finally:
        if srv.poll() is None:
            srv.kill()
        llm.close()
        shutil.rmtree(fixed_root, ignore_errors=True)
        mcp_script.unlink(missing_ok=True)


if __name__ == "__main__":
    run_cli_2run_determinism()
    run_server_permissions_sse_webui_acp()
