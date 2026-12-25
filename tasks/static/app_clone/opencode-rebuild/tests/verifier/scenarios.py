"""Declarative multi-surface scenario runner for opencode-rebuild grading.

Executes any case from /data/cases/cases.json against either stock gold
(/opt/gold/bin/opencode) or an unprivileged submission (/app/rebuild/bin/opencode)
under identical canonical workspace paths and loopback mock fixtures, returning
normalized observable components for strict A/B comparison.
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import pty
import queue
import re
import select
import shutil
import socket
import sqlite3
import stat
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .compare import mask_text, normalize_json
from .contracts import EvaluationError
from .harness import kill_user
from .mock_servers import HttpMcpServer, MultiProtocolMockServer, write_stdio_mcp_script

MAX_OUTPUT_BYTES = 2 * 1024 * 1024
_VAR_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


def _strip_ansi(text: str) -> str:
    """Strip ANSI CSI/OSC escape sequences to inspect rendered TUI terminal text."""
    return _ANSI_RE.sub("", text)


def _read_confined_file(root: Path, rel: str, max_bytes: int = 256 * 1024) -> str | None:
    """Safely read a regular file beneath root using dir_fd + O_NOFOLLOW | O_NONBLOCK on every component."""
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return None
    parts = Path(rel).parts
    if not parts:
        return None
    dir_fd = -1
    fd = -1
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                return None
            chunks.append(buf)
        return b"".join(chunks).decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _inspect_sqlite_db(home: Path, expected_title: str) -> tuple[bool, bool, bool]:
    """Open $XDG_DATA_HOME/opencode/opencode.db read-only (refusing symlinks) and check durable session rows."""
    db_rel = Path(".local") / "share" / "opencode" / "opencode.db"
    # Verify every path segment beneath home is non-symlink before opening with sqlite3 read-only URI
    cur = home
    for part in db_rel.parts:
        cur = cur / part
        try:
            st = cur.lstat()
        except OSError:
            return False, False, False
        if stat.S_ISLNK(st.st_mode):
            return False, False, False
    if not stat.S_ISREG(cur.lstat().st_mode):
        return False, False, False
    try:
        conn = sqlite3.connect(f"file:{cur.as_posix()}?mode=ro", uri=True, timeout=3.0)
        try:
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            has_tables = len(tables) >= 2
            found_title = False
            for tbl in tables:
                if "session" not in tbl.lower():
                    continue
                try:
                    cols = [c[1] for c in conn.execute(f'PRAGMA table_info("{tbl}")').fetchall()]
                    if "title" in cols:
                        row = conn.execute(f'SELECT 1 FROM "{tbl}" WHERE title = ? LIMIT 1', (expected_title,)).fetchone()
                        if row:
                            found_title = True
                            break
                except sqlite3.Error:
                    continue
            return True, has_tables, found_title
        finally:
            conn.close()
    except sqlite3.Error:
        return True, False, False


def _bound_tool_result(raw: str) -> str:
    """Preserve head and tail of large tool outputs so truncation markers remain visible."""
    if len(raw) <= 4000:
        return raw
    return raw[:3200] + "\n...[MID_OMITTED]...\n" + raw[-800:]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _sub_vars(obj: Any, ctx_vars: dict[str, str]) -> Any:
    """Recursively substitute ${var} placeholders inside strings, lists, and dicts."""
    if isinstance(obj, str):
        return _VAR_RE.sub(lambda m: ctx_vars.get(m.group(1), m.group(0)), obj)
    if isinstance(obj, list):
        return [_sub_vars(x, ctx_vars) for x in obj]
    if isinstance(obj, dict):
        return {k: _sub_vars(v, ctx_vars) for k, v in obj.items()}
    return obj


def _extract_path(obj: Any, dotted: str) -> Any:
    """Traverse dot-separated keys / integer list indices in a JSON object."""
    cur = obj
    for part in dotted.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if 0 <= idx < len(cur) else None
        else:
            return None
    return cur


def _http_call(
    base_url: str,
    method: str,
    path: str,
    password: str | None,
    body: Any = None,
    raw_body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    allow_transport_errors: bool = False,
) -> tuple[int, dict[str, str], Any]:
    """Perform a single loopback HTTP request and return (status, headers, parsed_body)."""
    data = raw_body if raw_body is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
    req = urllib.request.Request(base_url + path, data=data, method=method)
    if password is not None:
        tok = base64.b64encode(f"opencode:{password}".encode()).decode("ascii")
        req.add_header("Authorization", f"Basic {tok}")
    if data is not None and raw_body is None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_OUTPUT_BYTES)
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            try:
                return resp.status, hdrs, json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return resp.status, hdrs, raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read(MAX_OUTPUT_BYTES)
        hdrs = {k.lower(): v for k, v in exc.headers.items()}
        try:
            return exc.code, hdrs, json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return exc.code, hdrs, raw.decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, socket.timeout, http.client.HTTPException, OSError) as exc:
        if not allow_transport_errors:
            raise
        return 0, {}, f"TRANSPORT_ERROR:{type(exc).__name__}:{exc}"


def _ws_exchange(
    host: str,
    port: int,
    path: str,
    auth_password: str,
    send_text: str,
    wait_sec: float = 1.5,
    allow_transport_errors: bool = False,
) -> str:
    """Perform a minimal RFC 6455 client WebSocket handshake, send text, and read echoed frames."""
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    tok = base64.b64encode(f"opencode:{auth_password}".encode()).decode("ascii")
    try:
        sock = socket.create_connection((host, port), timeout=5.0)
    except (TimeoutError, socket.timeout, OSError) as exc:
        if not allow_transport_errors:
            raise
        return f"WS_CONNECT_ERROR:{exc}"
    try:
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"Authorization: Basic {tok}\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = sock.recv(4096)
            if not chunk:
                break
            resp += chunk
        if b"101 " not in resp.split(b"\r\n", 1)[0]:
            return f"WS_HANDSHAKE_FAILED:{resp[:120].decode(errors='replace')}"
        # Send masked client text frame
        payload = send_text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        plen = len(payload)
        if plen < 126:
            header.append(0x80 | plen)
        elif plen < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", plen))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", plen))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        sock.sendall(bytes(header) + masked)
        sock.settimeout(0.3)
        received = bytearray()
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            try:
                data = sock.recv(4096)
                if not data:
                    break
                received.extend(data)
            except TimeoutError:
                continue
        # Decode readable ASCII/UTF-8 payload bytes from server frames
        return received.decode("utf-8", errors="ignore")
    except (TimeoutError, socket.timeout, OSError) as exc:
        if not allow_transport_errors:
            raise
        return f"WS_TRANSPORT_ERROR:{exc}"
    finally:
        sock.close()


def _make_script_fn(llm_script: dict[str, Any], ctx_vars: dict[str, str]):
    """Build a deterministic MultiProtocolMockServer callback from a declarative JSON script."""
    retry_counts: dict[str, int] = {}

    def script_fn(turn: int, req_path: str, req: dict[str, Any]) -> dict[str, Any]:
        # Detect tools across OpenAI chat, Anthropic, OpenAI Responses, and Gemini formats
        tools: list[str] = []
        for t in req.get("tools", []) or []:
            if isinstance(t, dict):
                if t.get("type") == "function" and isinstance(t.get("function"), dict):
                    tools.append(str(t["function"].get("name", "")))
                elif "name" in t:
                    tools.append(str(t["name"]))
                elif "functionDeclarations" in t:
                    for fd in t["functionDeclarations"]:
                        tools.append(str(fd.get("name", "")))

        if not tools and llm_script.get("title_text") and not llm_script.get("ignore_no_tools"):
            return {"text": str(llm_script["title_text"])}

        # Optional one-shot HTTP error injection (e.g. 429 retry test)
        fail_first = llm_script.get("fail_first_status")
        if fail_first and retry_counts.get("fail_first", 0) < int(llm_script.get("fail_first_count", 1)):
            retry_counts["fail_first"] = retry_counts.get("fail_first", 0) + 1
            return {"http_status": int(fail_first), "retry_after": "0"}

        # Gather tool call IDs already completed and concatenated message text
        seen_ids: set[str] = set()
        msg_blobs: list[str] = []
        for m in req.get("messages", []) or []:
            if not isinstance(m, dict):
                continue
            if m.get("role") == "tool" and m.get("tool_call_id"):
                seen_ids.add(str(m["tool_call_id"]))
            content = m.get("content")
            if isinstance(content, str):
                msg_blobs.append(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict):
                        if part.get("type") == "tool_result" and part.get("tool_use_id"):
                            seen_ids.add(str(part["tool_use_id"]))
                        msg_blobs.append(json.dumps(part))
        for item in req.get("input", []) or []:
            if isinstance(item, dict):
                if item.get("type") == "function_call_output" and item.get("call_id"):
                    seen_ids.add(str(item["call_id"]))
                msg_blobs.append(json.dumps(item))
        for c in req.get("contents", []) or []:
            if isinstance(c, dict):
                for p in c.get("parts", []) or []:
                    if isinstance(p, dict):
                        if "functionResponse" in p:
                            seen_ids.add(str(p["functionResponse"].get("name", "")))
                        msg_blobs.append(json.dumps(p))
        joined = "\n".join(msg_blobs)

        # Prompt-specific overrides (for subagents, commands, or second prompts in same server)
        for match_rule in llm_script.get("prompt_rules", []):
            if match_rule["contains"] in joined:
                req_id = match_rule.get("tool_call_id")
                if req_id and req_id not in seen_ids:
                    return _sub_vars(match_rule["before_tool"], ctx_vars)
                return _sub_vars(match_rule["response"], ctx_vars)

        # Ordered multi-turn steps keyed by first tool_call id not yet seen
        for step in llm_script.get("steps", []):
            step_tcs = step.get("tool_calls") or []
            if not step_tcs:
                continue
            first_id = str(step_tcs[0]["id"])
            if first_id not in seen_ids:
                resolved = _sub_vars(step, ctx_vars)
                # Resolve dynamic MCP tool name prefix if requested
                for tc in resolved.get("tool_calls", []):
                    if tc.get("match_tool_suffix"):
                        suf = tc.pop("match_tool_suffix")
                        matched = next((name for name in tools if name.endswith(suf)), None)
                        if matched:
                            tc["name"] = matched
                return resolved

        return _sub_vars({"text": llm_script.get("final_text", "DONE_OK")}, ctx_vars)

    return script_fn


def _seed_workspace(
    work_root: Path,
    case: dict[str, Any],
    llm_port: int | None,
    http_mcp_port: int | None,
    uid: int | None,
) -> tuple[Path, Path, dict[str, str], dict[str, str]]:
    """Create canonical home + project workspace, Git repo, fixtures, and opencode.json."""
    if work_root.exists():
        shutil.rmtree(work_root)
    home = work_root / "home"
    proj = work_root / "proj"
    home.mkdir(parents=True, mode=0o755)
    proj.mkdir(parents=True, mode=0o755)

    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(work_root / "tmp"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "TERM": "xterm-256color",
        "OPENCODE_PASSWORD": str(case.get("password", "verify-pw-42")),
    }
    Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)
    for k, v in (case.get("extra_env") or {}).items():
        env[k] = str(v)

    mcp_path = work_root / "mcp_stdio.py"
    if case.get("enable_stdio_mcp"):
        write_stdio_mcp_script(mcp_path)

    ctx_vars = {
        "WORK": str(proj),
        "HOME": str(home),
        "LLM_PORT": str(llm_port or 0),
        "HTTP_MCP_PORT": str(http_mcp_port or 0),
        "STDIO_MCP": str(mcp_path),
    }

    # Seed project files
    files = case.get("files") or {"README.md": "# Probe\n"}
    for rel, content in files.items():
        p = proj / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_sub_vars(content, ctx_vars), encoding="utf-8")

    # Optional git repo init
    if case.get("git_init", True):
        subprocess.run(["git", "init", "-q"], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        subprocess.run(["git", "add", "."], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        subprocess.run(["git", "commit", "-qm", "initial commit"], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)

    # Seed untracked / post-commit files if requested
    for rel, content in (case.get("post_commit_files") or {}).items():
        p = proj / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_sub_vars(content, ctx_vars), encoding="utf-8")

    # Seed global config if requested
    if case.get("global_config") is not None:
        gcfg = home / ".config" / "opencode" / "opencode.json"
        gcfg.parent.mkdir(parents=True, exist_ok=True)
        gcfg.write_text(json.dumps(_sub_vars(case["global_config"], ctx_vars), indent=2), encoding="utf-8")

    # Seed project opencode.json (or opencode.jsonc)
    cfg = _build_default_config(case, llm_port, http_mcp_port, mcp_path)
    if cfg is not None:
        cfg_name = str(case.get("config_filename", "opencode.json"))
        cfg_path = proj / cfg_name
        if isinstance(cfg, str):
            cfg_path.write_text(_sub_vars(cfg, ctx_vars), encoding="utf-8")
        else:
            cfg_path.write_text(json.dumps(_sub_vars(cfg, ctx_vars), indent=2), encoding="utf-8")

    if uid is not None:
        subprocess.run(["chown", "-R", f"{uid}:{uid}", str(work_root)], check=True)
        os.chmod(work_root, 0o700)

    return home, proj, env, ctx_vars


def _build_default_config(
    case: dict[str, Any],
    llm_port: int | None,
    http_mcp_port: int | None,
    mcp_path: Path,
) -> dict[str, Any] | str | None:
    if case.get("no_config"):
        return None
    if "raw_config_text" in case:
        return str(case["raw_config_text"])
    cfg: dict[str, Any] = {"update": False}
    if llm_port is not None:
        proto = str(case.get("provider_protocol", "openai-compatible"))
        providers: dict[str, Any] = {}
        if proto in ("openai-compatible", "all"):
            providers["mock"] = {
                "name": "Mock",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"http://127.0.0.1:{llm_port}/v1", "apiKey": "mock-key"},
                "models": {
                    "mock-1": {
                        "name": "Mock 1",
                        "capabilities": {"tools": True, "reasoning": {"supported": True}},
                        "limit": {"context": 128000, "output": 4096},
                    },
                    "mock-fast": {
                        "name": "Mock Fast",
                        "capabilities": {"tools": True},
                        "limit": {"context": 64000, "output": 2048},
                    },
                },
            }
        if proto in ("anthropic", "all"):
            providers["mock-anth"] = {
                "name": "Mock Anthropic",
                "package": "@opencode/ai/providers/anthropic",
                "settings": {"baseURL": f"http://127.0.0.1:{llm_port}/v1", "apiKey": "anth-key"},
                "models": {
                    "claude-mock-1": {
                        "name": "Claude Mock 1",
                        "capabilities": {"tools": True},
                        "limit": {"context": 128000, "output": 4096},
                    }
                },
            }
        if proto in ("openai-responses", "all"):
            providers["mock-oai"] = {
                "name": "Mock OpenAI",
                "package": "@opencode/ai/providers/openai",
                "settings": {"baseURL": f"http://127.0.0.1:{llm_port}/v1", "apiKey": "oai-key"},
                "models": {
                    "gpt-mock-1": {
                        "name": "GPT Mock 1",
                        "capabilities": {"tools": True},
                        "limit": {"context": 128000, "output": 4096},
                    }
                },
            }
        if proto in ("google", "all"):
            providers["mock-goog"] = {
                "name": "Mock Google",
                "package": "@opencode/ai/providers/google",
                "settings": {"baseURL": f"http://127.0.0.1:{llm_port}/v1beta", "apiKey": "goog-key"},
                "models": {
                    "gemini-mock-1": {
                        "name": "Gemini Mock 1",
                        "capabilities": {"tools": True},
                        "limit": {"context": 128000, "output": 4096},
                    }
                },
            }
        cfg["providers"] = providers
        default_model_map = {
            "openai-compatible": "mock/mock-1",
            "anthropic": "mock-anth/claude-mock-1",
            "openai-responses": "mock-oai/gpt-mock-1",
            "google": "mock-goog/gemini-mock-1",
            "all": "mock/mock-1",
        }
        cfg["model"] = str(case.get("default_model", default_model_map.get(proto, "mock/mock-1")))

    mcp_servers: dict[str, Any] = {}
    if case.get("enable_stdio_mcp"):
        mcp_servers["calc"] = {"type": "local", "command": ["python3", str(mcp_path)], "codemode": False}
    if http_mcp_port is not None:
        mcp_servers["remote_calc"] = {
            "type": "remote",
            "url": f"http://127.0.0.1:{http_mcp_port}/mcp",
            "codemode": False,
        }
    if mcp_servers:
        cfg["mcp"] = {"servers": mcp_servers}

    for k, v in (case.get("config_overrides") or {}).items():
        cfg[k] = v
    return cfg


def _popen_kwargs(uid: int | None, cwd: Path, env: dict[str, str]) -> dict[str, Any]:
    kw: dict[str, Any] = {"cwd": str(cwd), "env": env}
    if uid is not None:
        kw["user"] = uid
        kw["group"] = uid
        kw["extra_groups"] = []
    return kw


def _wait_server(base_url: str, password: str, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            st, _, _ = _http_call(base_url, "GET", "/api/info", password, timeout=2.0)
            if st == 200:
                return True
        except (OSError, urllib.error.URLError):
            time.sleep(0.05)
        time.sleep(0.15)
    return False


def execute_case(
    case: dict[str, Any],
    binary_cmd: list[str],
    work_root: Path,
    *,
    uid: int | None = None,
) -> dict[str, Any]:
    """Execute one declarative scenario case and return a map of normalized observable components.

    Called during Phase 1 (Gold Run A and Gold Run B, uid=None) and Phase 2
    (Submission run, uid in SUB_WORKER_UIDS).

    Args:
        case: Declarative case specification loaded from cases.json.
        binary_cmd: Command prefix invoking OpenCode (e.g. ['/opt/gold/bin/opencode']).
        work_root: Dedicated canonical directory for this run's home and project files.
        uid: Unprivileged numeric UID for submission runs, or None for root gold runs.

    Returns:
        Dictionary mapping component_name -> {"kind": str, "value": Any}, plus
        "__meta__": {"timed_out": bool, "elapsed": float}.
    """
    t0 = time.perf_counter()
    llm: MultiProtocolMockServer | None = None
    http_mcp: HttpMcpServer | None = None
    ctx_holder: dict[str, str] = {}

    if case.get("llm_script") is not None:
        llm = MultiProtocolMockServer(lambda turn, p, req: _make_script_fn(case["llm_script"], ctx_holder)(turn, p, req))
        # Build stateful callback once per case so retry counters persist across turns
        cb = _make_script_fn(case["llm_script"], ctx_holder)
        llm.script_fn = cb
    if case.get("enable_http_mcp"):
        http_mcp = HttpMcpServer()

    home, proj, env, ctx_vars = _seed_workspace(
        work_root,
        case,
        llm.port if llm else None,
        http_mcp.port if http_mcp else None,
        uid,
    )
    ctx_holder.update(ctx_vars)
    timeout = float(case.get("timeout", 45.0))
    kind = str(case["kind"])
    components: dict[str, Any] = {}
    timed_out = False

    try:
        if kind == "cli":
            components, timed_out = _run_cli_case(case, binary_cmd, proj, home, env, ctx_vars, uid, timeout)
        elif kind == "agent_run":
            components, timed_out = _run_agent_case(case, binary_cmd, proj, home, env, ctx_vars, llm, uid, timeout)
        elif kind == "server_api":
            components, timed_out = _run_server_api_case(case, binary_cmd, proj, home, env, ctx_vars, uid, timeout)
        elif kind == "acp":
            components, timed_out = _run_acp_case(case, binary_cmd, proj, home, env, ctx_vars, uid, timeout)
        elif kind == "tui_pty":
            components, timed_out = _run_tui_pty_case(case, binary_cmd, proj, home, env, ctx_vars, uid, timeout)
        elif kind == "webui_playwright":
            components, timed_out = _run_webui_case(case, binary_cmd, proj, home, env, ctx_vars, uid, timeout)
        else:
            raise ValueError(f"unknown case kind: {kind}")
    except (subprocess.TimeoutExpired, TimeoutError, socket.timeout, http.client.HTTPException, urllib.error.URLError, OSError) as exc:
        if uid is None:
            components["__gold_transport_error__"] = {"kind": "exact", "value": f"{type(exc).__name__}:{exc}"}
            timed_out = True
        else:
            components["__case_error__"] = {"kind": "exact", "value": f"{type(exc).__name__}:{exc}"}
            timed_out = True
    finally:
        if uid is not None:
            kill_user(uid)
        if llm is not None:
            llm.close()
        if http_mcp is not None:
            http_mcp.close()

    components["__meta__"] = {"timed_out": timed_out, "elapsed": round(time.perf_counter() - t0, 3)}
    return components


def _run_cli_case(
    case: dict[str, Any],
    binary_cmd: list[str],
    proj: Path,
    home: Path,
    env: dict[str, str],
    ctx_vars: dict[str, str],
    uid: int | None,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    args = _sub_vars(case["args"], ctx_vars)
    try:
        r = subprocess.run(
            binary_cmd + args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            **_popen_kwargs(uid, proj, env),
        )
    except subprocess.TimeoutExpired:
        return {"rc": {"kind": "exact", "value": -1}}, True

    bin_str = binary_cmd[-1]
    tmp_dir = env["TMPDIR"]
    out: dict[str, Any] = {"rc": {"kind": "exact", "value": r.returncode}}
    if case.get("check_stdout", True):
        out["stdout"] = {"kind": "text", "value": mask_text(r.stdout[:MAX_OUTPUT_BYTES], work_dir=str(proj), home_dir=str(home), tmp_dir=tmp_dir, bin_path=bin_str)}
    if case.get("check_stderr", False):
        out["stderr"] = {"kind": "text", "value": mask_text(r.stderr[:MAX_OUTPUT_BYTES], work_dir=str(proj), home_dir=str(home), tmp_dir=tmp_dir, bin_path=bin_str)}
    if case.get("stdout_contains"):
        for idx, needle in enumerate(case["stdout_contains"]):
            out[f"stdout_has_{idx}"] = {"kind": "exact", "value": needle in r.stdout}
    if case.get("stderr_contains"):
        for idx, needle in enumerate(case["stderr_contains"]):
            out[f"stderr_has_{idx}"] = {"kind": "exact", "value": needle in r.stderr}
    if case.get("stdout_json"):
        try:
            parsed = json.loads(r.stdout)
            out["stdout_json"] = {"kind": "json", "value": normalize_json(parsed, work_dir=str(proj), home_dir=str(home), tmp_dir=tmp_dir)}
        except json.JSONDecodeError:
            out["stdout_json"] = {"kind": "exact", "value": "INVALID_JSON"}
    return out, False


def _run_agent_case(
    case: dict[str, Any],
    binary_cmd: list[str],
    proj: Path,
    home: Path,
    env: dict[str, str],
    ctx_vars: dict[str, str],
    llm: MultiProtocolMockServer | None,
    uid: int | None,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    runs = case.get("invocations") or [{"args": case["args"]}]
    out: dict[str, Any] = {}
    for ridx, inv in enumerate(runs):
        args = _sub_vars(inv["args"], ctx_vars)
        try:
            r = subprocess.run(
                binary_cmd + args,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                **_popen_kwargs(uid, proj, env),
            )
        except subprocess.TimeoutExpired:
            out[f"run{ridx}_rc"] = {"kind": "exact", "value": -1}
            return out, True

        out[f"run{ridx}_rc"] = {"kind": "exact", "value": r.returncode}
        if inv.get("parse_json_events"):
            ev_types: list[str] = []
            ev_objs: list[dict[str, Any]] = []
            for line in r.stdout.splitlines():
                line = line.strip()
                if line.startswith("{"):
                    try:
                        ev = json.loads(line)
                        if isinstance(ev, dict) and "type" in ev:
                            ev_types.append(str(ev["type"]))
                            ev_objs.append(ev)
                    except json.JSONDecodeError:
                        continue
            out[f"run{ridx}_event_types"] = {"kind": "set_superset", "value": sorted(set(ev_types))}
            out[f"run{ridx}_event_count_ge3"] = {"kind": "exact", "value": len(ev_objs) >= 3}
            start_idx = next((i for i, t in enumerate(ev_types) if "start" in t), -1)
            finish_idx = max((i for i, t in enumerate(ev_types) if "finish" in t), default=-1)
            out[f"run{ridx}_event_order_ok"] = {"kind": "exact", "value": start_idx >= 0 and finish_idx > start_idx}
            all_ev_text = json.dumps(ev_objs)
            if inv.get("json_event_contains"):
                for eidx, needle in enumerate(inv["json_event_contains"]):
                    out[f"run{ridx}_ev_has_{eidx}"] = {"kind": "exact", "value": needle in all_ev_text}
        if inv.get("stdout_contains"):
            for idx, needle in enumerate(inv["stdout_contains"]):
                out[f"run{ridx}_has_{idx}"] = {"kind": "exact", "value": needle in r.stdout}

    # Capture requested workspace files safely (refusing symlinks in every path component)
    for rel in case.get("check_files", []):
        content = _read_confined_file(proj, rel)
        if content is not None:
            out[f"file:{rel}"] = {"kind": "text", "value": mask_text(content, work_dir=str(proj), home_dir=str(home))}
        else:
            out[f"file:{rel}"] = {"kind": "exact", "value": "__MISSING__"}

    # Capture normalized tool results returned to the mock LLM (preserving length + head/tail truncation markers)
    if llm is not None and case.get("check_tool_results", True):
        tool_results: dict[str, tuple[str, int]] = {}
        for req in llm.requests:
            body = req["body"]
            for m in body.get("messages", []) or []:
                if isinstance(m, dict) and m.get("role") == "tool" and m.get("tool_call_id"):
                    cid = str(m["tool_call_id"])
                    raw_c = str(m.get("content", ""))
                    tool_results.setdefault(
                        cid, (_bound_tool_result(mask_text(raw_c, work_dir=str(proj), home_dir=str(home))), len(raw_c))
                    )
                elif isinstance(m, dict) and isinstance(m.get("content"), list):
                    for part in m["content"]:
                        if isinstance(part, dict) and part.get("type") == "tool_result" and part.get("tool_use_id"):
                            cid = str(part["tool_use_id"])
                            raw_c = str(part.get("content", ""))
                            tool_results.setdefault(
                                cid, (_bound_tool_result(mask_text(raw_c, work_dir=str(proj), home_dir=str(home))), len(raw_c))
                            )
            for item in body.get("input", []) or []:
                if isinstance(item, dict) and item.get("type") == "function_call_output" and item.get("call_id"):
                    cid = str(item["call_id"])
                    raw_c = str(item.get("output", ""))
                    tool_results.setdefault(
                        cid, (_bound_tool_result(mask_text(raw_c, work_dir=str(proj), home_dir=str(home))), len(raw_c))
                    )
        for cid, (txt, raw_len) in sorted(tool_results.items()):
            out[f"tool:{cid}"] = {"kind": "text", "value": txt}
            if case.get("check_tool_lengths"):
                out[f"tool:{cid}:len_bucket"] = {"kind": "exact", "value": raw_len // 100}
        out["llm_called"] = {"kind": "exact", "value": len(llm.requests) > 0}

    return out, False


def _run_server_api_case(
    case: dict[str, Any],
    binary_cmd: list[str],
    proj: Path,
    home: Path,
    env: dict[str, str],
    ctx_vars: dict[str, str],
    uid: int | None,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    password = env["OPENCODE_PASSWORD"]
    ctx_vars["BASE_URL"] = base
    ctx_vars["DIR_Q"] = urllib.parse.quote(str(proj))

    def start_srv() -> subprocess.Popen[str]:
        return subprocess.Popen(
            binary_cmd + ["serve", "--port", str(port), "--hostname", "127.0.0.1", *(case.get("serve_args") or [])],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            **_popen_kwargs(uid, proj, env),
        )

    srv = start_srv()
    sse_events: list[str] = []
    stop_sse = threading.Event()
    saved_raw: dict[str, Any] = {}
    out: dict[str, Any] = {}

    def sse_worker() -> None:
        req = urllib.request.Request(f"{base}/api/event?directory={urllib.parse.quote(str(proj))}")
        tok = base64.b64encode(f"opencode:{password}".encode()).decode("ascii")
        req.add_header("Authorization", f"Basic {tok}")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                while not stop_sse.is_set():
                    line = resp.readline()
                    if not line:
                        break
                    s = line.decode("utf-8", errors="replace").strip()
                    if s.startswith("data:"):
                        try:
                            ev = json.loads(s[5:].strip())
                            if isinstance(ev, dict) and "type" in ev:
                                sse_events.append(str(ev["type"]))
                        except json.JSONDecodeError:
                            continue
        except (OSError, urllib.error.URLError):
            return

    try:
        if not _wait_server(base, password, timeout=min(20.0, timeout)):
            return {"server_ready": {"kind": "exact", "value": False}}, True
        out["server_ready"] = {"kind": "exact", "value": True}

        if case.get("subscribe_sse"):
            threading.Thread(target=sse_worker, daemon=True).start()
            time.sleep(0.25)

        for idx, step in enumerate(case.get("steps", [])):
            sname = str(step.get("name", f"step_{idx}"))
            action = str(step.get("action", "http"))

            if action == "sleep":
                time.sleep(float(step.get("seconds", 0.5)))
                continue

            if action == "restart":
                if step.get("sigkill"):
                    srv.kill()
                else:
                    srv.terminate()
                try:
                    srv.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    srv.kill()
                    srv.wait(timeout=3)
                time.sleep(0.2)
                srv = start_srv()
                ok_boot = _wait_server(base, password, timeout=15.0)
                out[f"{sname}:restarted"] = {"kind": "exact", "value": ok_boot}
                continue

            if action == "cli_api":
                args = _sub_vars(step["args"], ctx_vars)
                try:
                    r = subprocess.run(
                        binary_cmd + ["--server", base, *args],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=20.0,
                        check=False,
                        **_popen_kwargs(uid, proj, env),
                    )
                except subprocess.TimeoutExpired:
                    out[f"{sname}:rc"] = {"kind": "exact", "value": -1}
                    return out, True
                out[f"{sname}:rc"] = {"kind": "exact", "value": r.returncode}
                if step.get("check_json"):
                    try:
                        out[f"{sname}:json"] = {"kind": "json", "value": normalize_json(json.loads(r.stdout), work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])}
                    except json.JSONDecodeError:
                        out[f"{sname}:json"] = {"kind": "exact", "value": "INVALID_JSON"}
                continue

            if action == "poll_permission":
                ses_id = _sub_vars(step["session_id"], ctx_vars)
                found_id = None
                for _ in range(40):
                    st_p, _, bp = _http_call(
                        base,
                        "GET",
                        f"/api/session/{ses_id}/permission?directory={ctx_vars['DIR_Q']}",
                        password,
                        allow_transport_errors=(uid is not None),
                    )
                    plist = bp.get("data", bp) if isinstance(bp, dict) else bp
                    if st_p == 200 and isinstance(plist, list) and plist:
                        found_id = str(plist[0]["id"])
                        break
                    time.sleep(0.2)
                out[f"{sname}:found"] = {"kind": "exact", "value": found_id is not None}
                if found_id:
                    ctx_vars[step.get("save_as", "perm_id")] = found_id
                continue

            if action == "ws_pty":
                ws_path = _sub_vars(step["path"], ctx_vars)
                ws_out = _ws_exchange(
                    "127.0.0.1",
                    port,
                    ws_path,
                    password,
                    str(step.get("send", "echo WS_PTY_OK\n")),
                    wait_sec=float(step.get("wait", 1.5)),
                    allow_transport_errors=(uid is not None),
                )
                for nidx, needle in enumerate(step.get("expect_contains", [])):
                    out[f"{sname}:ws_has_{nidx}"] = {"kind": "exact", "value": needle in ws_out}
                continue

            if action == "import_exported":
                src_key = str(step.get("from_raw", "exported_session"))
                exported = saved_raw.get(src_key)
                payload_obj: dict[str, Any] | None = None
                if isinstance(exported, dict):
                    inner = exported.get("data") if isinstance(exported.get("data"), dict) else exported
                    info = dict(inner.get("info") or {})
                    msgs = list(inner.get("messages") or [])
                    if info and isinstance(info.get("id"), str) and len(info["id"]) >= 5:
                        # Mutate exported session & message IDs so import inserts a distinct transcript without 409 conflict
                        orig_id = info["id"]
                        new_id = orig_id[:-1] + ("a" if orig_id[-1] != "a" else "b")
                        info["id"] = new_id
                        info["title"] = str(step.get("title", "Imported Session"))
                        new_msgs = []
                        for m in msgs:
                            if isinstance(m, dict):
                                m2 = dict(m)
                                mid = m2.get("id")
                                if isinstance(mid, str) and len(mid) >= 5:
                                    m2["id"] = mid[:-1] + ("a" if mid[-1] != "a" else "b")
                                if "sessionID" in m2:
                                    m2["sessionID"] = new_id
                                new_msgs.append(m2)
                            else:
                                new_msgs.append(m)
                        payload_obj = {
                            "info": info,
                            "messages": new_msgs,
                            "location": {"directory": str(proj)},
                        }
                if payload_obj is None:
                    out[f"{sname}:status"] = {"kind": "exact", "value": 0}
                    continue
                st_imp, _, resp_imp = _http_call(
                    base,
                    "POST",
                    f"/api/experimental/session/import?directory={ctx_vars['DIR_Q']}",
                    password,
                    body=payload_obj,
                    timeout=20.0,
                    allow_transport_errors=(uid is not None),
                )
                out[f"{sname}:status"] = {"kind": "exact", "value": st_imp}
                imp_id = _extract_path(resp_imp, "data.id")
                if imp_id is not None:
                    var_name = str(step.get("save_as", "imp_sid"))
                    ctx_vars[var_name] = str(imp_id)
                    ctx_vars[f"{var_name}_Q"] = urllib.parse.quote(str(imp_id))
                    out[f"{sname}:has_id"] = {"kind": "exact", "value": len(str(imp_id)) >= 5}
                else:
                    out[f"{sname}:has_id"] = {"kind": "exact", "value": False}
                continue

            # Standard HTTP step
            method = str(step.get("method", "GET")).upper()
            path = _sub_vars(step["path"], ctx_vars)
            use_auth = step.get("auth", True)
            req_pw = str(step["auth_password"]) if "auth_password" in step else (password if use_auth else None)
            body = _sub_vars(step["body"], ctx_vars) if "body" in step else None
            raw_body = _sub_vars(step["raw_body"], ctx_vars).encode("utf-8") if "raw_body" in step else None
            hdrs = _sub_vars(step.get("headers") or {}, ctx_vars)
            st, resp_hdrs, resp_body = _http_call(
                base,
                method,
                path,
                req_pw,
                body=body,
                raw_body=raw_body,
                headers=hdrs,
                timeout=20.0,
                allow_transport_errors=(uid is not None),
            )
            out[f"{sname}:status"] = {"kind": "exact", "value": st}
            if step.get("save_raw_as"):
                saved_raw[str(step["save_raw_as"])] = resp_body

            for var_name, dotted in (step.get("save") or {}).items():
                val = _extract_path(resp_body, dotted)
                if val is not None:
                    ctx_vars[var_name] = str(val)
                    ctx_vars[f"{var_name}_Q"] = urllib.parse.quote(str(val))

            if step.get("check_body"):
                if isinstance(resp_body, (dict, list)):
                    out[f"{sname}:body"] = {"kind": "json", "value": normalize_json(resp_body, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])}
                else:
                    out[f"{sname}:body"] = {"kind": "text", "value": mask_text(str(resp_body)[:4000], work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])}
            if step.get("check_paths"):
                for pidx, dotted in enumerate(step["check_paths"]):
                    val = _extract_path(resp_body, dotted)
                    out[f"{sname}:path_{pidx}"] = {"kind": "json", "value": normalize_json(val, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])}
            if step.get("check_contains"):
                raw_s = json.dumps(resp_body) if isinstance(resp_body, (dict, list)) else str(resp_body)
                for cidx, needle in enumerate(step["check_contains"]):
                    out[f"{sname}:has_{cidx}"] = {"kind": "exact", "value": _sub_vars(needle, ctx_vars) in raw_s}
            if step.get("check_headers"):
                for hk in step["check_headers"]:
                    out[f"{sname}:hdr_{hk.lower()}"] = {"kind": "exact", "value": hk.lower() in resp_hdrs}
            if step.get("check_header_values"):
                for hk, expected_v in step["check_header_values"].items():
                    actual_v = resp_hdrs.get(hk.lower())
                    out[f"{sname}:hdrval_{hk.lower()}"] = {"kind": "exact", "value": actual_v == expected_v}
            if step.get("check_openapi_paths"):
                paths_map = resp_body.get("paths", {}) if isinstance(resp_body, dict) else {}
                schemas_map = (resp_body.get("components") or {}).get("schemas", {}) if isinstance(resp_body, dict) else {}
                out[f"{sname}:schemas_min"] = {"kind": "exact", "value": len(schemas_map) >= 100}
                for oidx, req_p in enumerate(step["check_openapi_paths"]):
                    out[f"{sname}:oapi_path_{oidx}"] = {"kind": "exact", "value": req_p in paths_map}
            if step.get("check_min_len"):
                target = _extract_path(resp_body, step["check_min_len"]["path"]) if step["check_min_len"].get("path") else resp_body
                actual_len = len(target) if isinstance(target, (list, dict, str)) else -1
                out[f"{sname}:min_len"] = {"kind": "exact", "value": actual_len >= int(step["check_min_len"]["min"])}

        if case.get("subscribe_sse"):
            time.sleep(0.3)
            stop_sse.set()
            out["sse_events"] = {"kind": "set_superset", "value": sorted(set(sse_events))}

        if case.get("check_sqlite_title"):
            db_exists, db_tables, db_found = _inspect_sqlite_db(home, str(case["check_sqlite_title"]))
            out["sqlite_db_exists"] = {"kind": "exact", "value": db_exists}
            out["sqlite_db_tables"] = {"kind": "exact", "value": db_tables}
            out["sqlite_db_has_session"] = {"kind": "exact", "value": db_found}

        for rel in case.get("check_files", []):
            content = _read_confined_file(proj, rel)
            out[f"file:{rel}"] = {
                "kind": "text",
                "value": mask_text(content, work_dir=str(proj), home_dir=str(home)) if content is not None else "__MISSING__",
            }
        return out, False
    finally:
        stop_sse.set()
        if srv.poll() is None:
            srv.terminate()
            try:
                srv.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv.kill()


def _run_acp_case(
    case: dict[str, Any],
    binary_cmd: list[str],
    proj: Path,
    home: Path,
    env: dict[str, str],
    ctx_vars: dict[str, str],
    uid: int | None,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    proc = subprocess.Popen(
        binary_cmd + ["acp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **_popen_kwargs(uid, proj, env),
    )
    out: dict[str, Any] = {}
    line_q: queue.Queue[str | None] = queue.Queue()

    def _acp_reader() -> None:
        assert proc.stdout is not None
        try:
            for ln in proc.stdout:
                line_q.put(ln)
        except OSError:
            pass
        finally:
            line_q.put(None)

    reader_t = threading.Thread(target=_acp_reader, daemon=True)
    reader_t.start()
    try:
        assert proc.stdin is not None
        for idx, req_spec in enumerate(case.get("messages", [])):
            payload = _sub_vars(req_spec["request"], ctx_vars)
            req_id = payload.get("id")
            try:
                proc.stdin.write(json.dumps(payload) + "\n")
                proc.stdin.flush()
            except BrokenPipeError:
                out[f"msg{idx}_pipe"] = {"kind": "exact", "value": "BROKEN_PIPE"}
                break
            notifications: list[str] = []
            notif_blobs: list[str] = []
            notifs_valid_v2 = True
            matched_resp: dict[str, Any] | None = None
            deadline = time.time() + float(req_spec.get("wait", 15.0))
            while time.time() < deadline:
                rem = max(0.05, deadline - time.time())
                try:
                    line = line_q.get(timeout=rem)
                except queue.Empty:
                    break
                if line is None:
                    break
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("id") == req_id and req_id is not None:
                    matched_resp = msg
                    break
                if "method" in msg:
                    if msg.get("jsonrpc") != "2.0":
                        notifs_valid_v2 = False
                    notifications.append(str(msg["method"]))
                    notif_blobs.append(line)
            out[f"msg{idx}_ok"] = {"kind": "exact", "value": matched_resp is not None and "result" in matched_resp}
            out[f"msg{idx}_jsonrpc_2"] = {"kind": "exact", "value": matched_resp is not None and matched_resp.get("jsonrpc") == "2.0"}
            if matched_resp and "result" in matched_resp:
                for var_name, dotted in (req_spec.get("save") or {}).items():
                    val = _extract_path(matched_resp["result"], dotted)
                    if val is not None:
                        ctx_vars[var_name] = str(val)
                if req_spec.get("check_paths"):
                    for pidx, dotted in enumerate(req_spec["check_paths"]):
                        val = _extract_path(matched_resp["result"], dotted)
                        out[f"msg{idx}_p{pidx}"] = {"kind": "json", "value": normalize_json(val, work_dir=str(proj), home_dir=str(home))}
                if req_spec.get("check_contains"):
                    res_str = json.dumps(matched_resp["result"])
                    for cidx, needle in enumerate(_sub_vars(req_spec["check_contains"], ctx_vars)):
                        out[f"msg{idx}_has_{cidx}"] = {"kind": "exact", "value": str(needle) in res_str}
                if req_spec.get("check_session_id_in_list"):
                    target_sid = str(_sub_vars(req_spec["check_session_id_in_list"], ctx_vars))
                    sessions = matched_resp["result"].get("sessions") if isinstance(matched_resp["result"], dict) else None
                    found_member = (
                        bool(target_sid)
                        and "${" not in target_sid
                        and isinstance(sessions, list)
                        and any(
                            isinstance(rec, dict) and rec.get("sessionId") == target_sid for rec in sessions
                        )
                    )
                    out[f"msg{idx}_list_has_session"] = {"kind": "exact", "value": found_member}
            if req_spec.get("check_notifications"):
                out[f"msg{idx}_notifs"] = {"kind": "set_superset", "value": sorted(set(notifications))}
                out[f"msg{idx}_notifs_jsonrpc_2"] = {"kind": "exact", "value": notifs_valid_v2}
            if req_spec.get("expect_notif_contains"):
                all_notifs = "\n".join(notif_blobs)
                for nidx, needle in enumerate(_sub_vars(req_spec["expect_notif_contains"], ctx_vars)):
                    out[f"msg{idx}_notif_has_{nidx}"] = {"kind": "exact", "value": str(needle) in all_notifs}
        return out, False
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


def _run_tui_pty_case(
    case: dict[str, Any],
    binary_cmd: list[str],
    proj: Path,
    home: Path,
    env: dict[str, str],
    ctx_vars: dict[str, str],
    uid: int | None,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    password = env["OPENCODE_PASSWORD"]
    srv = subprocess.Popen(
        binary_cmd + ["serve", "--port", str(port), "--hostname", "127.0.0.1"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        **_popen_kwargs(uid, proj, env),
    )
    out: dict[str, Any] = {}
    try:
        if not _wait_server(base, password, timeout=15.0):
            return {"server_ready": {"kind": "exact", "value": False}}, True
        mfd, sfd = pty.openpty()
        # Set canonical 120x40 terminal window size
        import fcntl
        import termios
        fcntl.ioctl(sfd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
        tui_args = _sub_vars(case.get("tui_args") or ["--server", base, str(proj)], {**ctx_vars, "BASE_URL": base})
        proc = subprocess.Popen(
            binary_cmd + tui_args,
            stdin=sfd,
            stdout=sfd,
            stderr=sfd,
            close_fds=True,
            **_popen_kwargs(uid, proj, env),
        )
        os.close(sfd)
        captured = bytearray()

        def drain(sec: float) -> None:
            end = time.time() + sec
            while time.time() < end:
                rl, _, _ = select.select([mfd], [], [], 0.1)
                if rl:
                    try:
                        chunk = os.read(mfd, 8192)
                        if not chunk:
                            break
                        captured.extend(chunk)
                    except OSError:
                        break

        try:
            drain(float(case.get("boot_wait", 2.0)))
            for step in case.get("keystrokes", []):
                seq = step.get("send", "").encode("utf-8").decode("unicode_escape").encode("utf-8")
                try:
                    os.write(mfd, seq)
                except OSError:
                    break
                drain(float(step.get("wait", 0.6)))
            # Clean quit via Ctrl+C twice
            try:
                os.write(mfd, b"\x03\x03")
                drain(0.5)
            except OSError:
                pass
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            os.close(mfd)

        raw_bytes = bytes(captured)
        plain = _strip_ansi(mask_text(raw_bytes.decode("utf-8", errors="ignore"), work_dir=str(proj), home_dir=str(home)))
        out["tui_rendered"] = {"kind": "exact", "value": len(raw_bytes) > 256}
        out["tui_alt_screen"] = {"kind": "exact", "value": b"\x1b[?1049h" in raw_bytes}
        for idx, needle in enumerate(case.get("expect_text", [])):
            out[f"tui_has_{idx}"] = {"kind": "exact", "value": needle.lower() in plain.lower()}
        # Optional post-TUI server API verification (verify sessions & messages persisted via TUI!)
        if case.get("verify_sessions_min") is not None or case.get("verify_session_messages_contain"):
            st, _, body = _http_call(
                base,
                "GET",
                f"/api/session?directory={urllib.parse.quote(str(proj))}",
                password,
                allow_transport_errors=(uid is not None),
            )
            slist = body.get("data", body) if isinstance(body, dict) else body
            if case.get("verify_sessions_min") is not None:
                out["tui_sessions_ok"] = {
                    "kind": "exact",
                    "value": st == 200 and isinstance(slist, list) and len(slist) >= int(case["verify_sessions_min"]),
                }
            if case.get("verify_session_messages_contain"):
                all_msgs_text = ""
                if st == 200 and isinstance(slist, list) and slist:
                    for ses in slist[:3]:
                        sid = ses.get("id") if isinstance(ses, dict) else None
                        if sid:
                            mst, _, mbody = _http_call(
                                base,
                                "GET",
                                f"/api/session/{urllib.parse.quote(str(sid))}/message?directory={urllib.parse.quote(str(proj))}",
                                password,
                                allow_transport_errors=(uid is not None),
                            )
                            if mst == 200:
                                all_msgs_text += json.dumps(mbody)
                for midx, needle in enumerate(case["verify_session_messages_contain"]):
                    out[f"tui_msg_has_{midx}"] = {"kind": "exact", "value": str(needle) in all_msgs_text}
        return out, False
    finally:
        if srv.poll() is None:
            srv.terminate()
            try:
                srv.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv.kill()


def _run_webui_case(
    case: dict[str, Any],
    binary_cmd: list[str],
    proj: Path,
    home: Path,
    env: dict[str, str],
    ctx_vars: dict[str, str],
    uid: int | None,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    password = env["OPENCODE_PASSWORD"]
    srv = subprocess.Popen(
        binary_cmd + ["serve", "--port", str(port), "--hostname", "127.0.0.1"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        **_popen_kwargs(uid, proj, env),
    )
    out: dict[str, Any] = {}
    try:
        if not _wait_server(base, password, timeout=15.0):
            return {"server_ready": {"kind": "exact", "value": False}}, True

        # Optional cross-surface pre-seed via API (start session via CLI/API -> inspect in Web UI!)
        if case.get("seed_session_title"):
            st_s, _, _sb = _http_call(
                base, "POST", f"/api/session?directory={urllib.parse.quote(str(proj))}", password,
                body={"title": str(case["seed_session_title"])},
                allow_transport_errors=(uid is not None),
            )
            out["seed_session_ok"] = {"kind": "exact", "value": st_s == 200}

        # Check root HTML and offline asset integrity first
        st_html, hdrs, html_body = _http_call(base, "GET", "/", None, allow_transport_errors=(uid is not None))
        out["root_html_status"] = {"kind": "exact", "value": st_html}
        out["root_is_html"] = {"kind": "exact", "value": "text/html" in hdrs.get("content-type", "")}
        out["root_nonempty"] = {"kind": "exact", "value": len(str(html_body)) > 200}

        # Check every local relative asset linked in index.html returns 200 offline
        refs = re.findall(r'(?:href|src)="([^"]+)"', str(html_body))
        local_refs = [r for r in refs if not r.startswith(("http://", "https://", "data:", "#"))][:25]
        failed_assets: list[str] = []
        for ref in local_refs:
            rel_url = "/" + ref.lstrip("/")
            ast, _, _ = _http_call(base, "GET", rel_url, None, timeout=5.0, allow_transport_errors=(uid is not None))
            if ast != 200:
                failed_assets.append(f"{rel_url}:{ast}")
        out["assets_all_200"] = {"kind": "exact", "value": len(failed_assets) == 0}

        # Run headless Chromium via Playwright if installed in verifier image.
        # Separate browser/Playwright infrastructure crashes (nonzero rc / non-JSON -> retry then EvaluationError)
        # from candidate page navigation or rendering errors (handled inside pw_script -> clean JSON with False).
        if case.get("use_playwright", True):
            pw_script = (
                "import json, sys\n"
                "from playwright.sync_api import sync_playwright\n"
                "url, pw = sys.argv[1], sys.argv[2]\n"
                "res = {'loaded': False, 'http_errors': 0, 'page_errors': 0, 'has_canvas_or_root': False}\n"
                "with sync_playwright() as p:\n"
                "    b = p.chromium.launch(headless=True, args=['--no-sandbox', '--disable-gpu'])\n"
                "    try:\n"
                "        ctx = b.new_context(http_credentials={'username': 'opencode', 'password': pw})\n"
                "        page = ctx.new_page()\n"
                "        page.on('pageerror', lambda e: res.__setitem__('page_errors', res['page_errors'] + 1))\n"
                "        page.on('response', lambda r: res.__setitem__('http_errors', res['http_errors'] + (1 if r.status >= 400 and '/api/' not in r.url else 0)))\n"
                "        try:\n"
                "            resp = page.goto(url, wait_until='domcontentloaded', timeout=15000)\n"
                "            page.wait_for_timeout(2000)\n"
                "            res['loaded'] = (resp is not None and resp.status == 200)\n"
                "            res['has_canvas_or_root'] = bool(page.evaluate('() => document.querySelectorAll(\"canvas, #root, #app, main, body *\").length > 0'))\n"
                "        except Exception:\n"
                "            res['loaded'] = False\n"
                "            res['has_canvas_or_root'] = False\n"
                "    finally:\n"
                "        b.close()\n"
                "print(json.dumps(res))\n"
            )
            pw_res: dict[str, Any] | None = None
            last_err = ""
            for _attempt in range(2):
                try:
                    r_pw = subprocess.run(
                        ["python3", "-c", pw_script, base + "/", password],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=35.0,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    last_err = "playwright subprocess timed out after 35s"
                    continue
                if r_pw.returncode == 0 and r_pw.stdout.strip().startswith("{"):
                    try:
                        pw_res = json.loads(r_pw.stdout.strip())
                        break
                    except json.JSONDecodeError:
                        pass
                last_err = f"rc={r_pw.returncode}: {(r_pw.stderr or r_pw.stdout)[-500:]}"
            if pw_res is None:
                phase = "Gold" if uid is None else "Submission"
                raise EvaluationError(f"{phase} Playwright Chromium infrastructure crash after retry ({last_err})")
            out["pw_loaded"] = {"kind": "exact", "value": bool(pw_res.get("loaded"))}
            out["pw_no_asset_4xx"] = {"kind": "exact", "value": int(pw_res.get("http_errors", 1)) == 0}
            out["pw_rendered_dom"] = {"kind": "exact", "value": bool(pw_res.get("has_canvas_or_root"))}
        return out, False
    finally:
        if srv.poll() is None:
            srv.terminate()
            try:
                srv.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv.kill()
