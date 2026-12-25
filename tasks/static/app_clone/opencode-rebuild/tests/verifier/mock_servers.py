"""Deterministic loopback mock servers for offline opencode-rebuild verification.

Provides four self-contained local servers that require zero external network:
1. Multi-protocol LLM mock server supporting:
   - OpenAI Chat Completions (/v1/chat/completions, streaming SSE + non-streaming)
   - OpenAI Responses API (/v1/responses, streaming SSE)
   - Anthropic Messages API (/v1/messages, streaming SSE)
   - Google Gemini generateContent (/v1beta/models/...:streamGenerateContent, SSE)
   - Local static HTML/JSON/text pages for `webfetch` tool verification
   - Fault injection (429 retryable rate limits, 500 server errors, malformed tool JSON)
2. Local stdio MCP JSON-RPC 2.0 server script generator (tools + resources + error tool).
3. Local loopback HTTP MCP server (JSON-RPC over POST /mcp).
"""
from __future__ import annotations

import http.server
import json
import socketserver
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any


class MultiProtocolMockServer:
    """Thread-safe loopback HTTP server implementing deterministic LLM + webfetch fixtures.

    Used by scenario runners during both Gold (Run A / Run B) and Submission
    phases so both implementations receive identical scripted model responses.
    """

    def __init__(
        self,
        script_fn: Callable[[int, str, dict[str, Any]], dict[str, Any]],
        static_pages: dict[str, tuple[str, bytes]] | None = None,
        port: int = 0,
    ) -> None:
        """Start the loopback server on an ephemeral 127.0.0.1 port.

        Args:
            script_fn: Callback `(turn_index, path, request_json) -> response_spec`.
                `response_spec` keys: `text`, `reasoning`, `tool_calls`, `http_status`,
                `retry_after`, `raw_arguments` (for malformed JSON testing).
            static_pages: Optional mapping of URL path -> (content_type, body_bytes)
                served via GET for `webfetch` tests.
        """
        self.script_fn = script_fn
        self.static_pages = static_pages or {
            "/doc.html": ("text/html; charset=utf-8", b"<html><body><h1>Loopback Spec</h1><p>Token value: 9421.</p></body></html>"),
            "/data.json": ("application/json", b'{"status":"ok","items":[1,2,3]}'),
            "/plain.txt": ("text/plain; charset=utf-8", b"line-one\nline-two\n"),
        }
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                path_only = self.path.split("?", 1)[0]
                if path_only.endswith("/models"):
                    body = json.dumps({
                        "object": "list",
                        "data": [
                            {"id": "mock-1", "object": "model", "created": 1700000000, "owned_by": "mock"},
                            {"id": "mock-fast", "object": "model", "created": 1700000000, "owned_by": "mock"},
                        ],
                    }).encode("utf-8")
                    self._send_bytes(200, "application/json", body)
                    return
                if path_only in parent.static_pages:
                    ctype, body = parent.static_pages[path_only]
                    self._send_bytes(200, ctype, body)
                    return
                self._send_bytes(404, "text/plain", b"not found")

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                req_json = json.loads(raw.decode("utf-8")) if raw else {}
                path_only = self.path.split("?", 1)[0]
                with parent._lock:
                    turn = len(parent.requests)
                    parent.requests.append({"path": path_only, "body": req_json})
                spec = parent.script_fn(turn, path_only, req_json)
                status = int(spec.get("http_status", 200))
                if status != 200:
                    err_body = json.dumps({
                        "error": {"message": spec.get("error_message", "transient error"), "type": "rate_limit_error"},
                    }).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Retry-After", str(spec.get("retry_after", "0")))
                    self.send_header("Content-Length", str(len(err_body)))
                    self.end_headers()
                    self.wfile.write(err_body)
                    return

                if path_only.endswith("/messages"):
                    self._handle_anthropic(turn, req_json, spec)
                elif path_only.endswith("/responses"):
                    self._handle_openai_responses(turn, req_json, spec)
                elif "generatecontent" in path_only.lower():
                    self._handle_google_gemini(turn, path_only, spec)
                else:
                    self._handle_openai_chat(turn, req_json, spec)

            def _send_bytes(self, code: int, ctype: str, body: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _write_sse(self, payload: str, event: str | None = None) -> None:
                if event:
                    self.wfile.write(f"event: {event}\n".encode())
                self.wfile.write(f"data: {payload}\n\n".encode())
                self.wfile.flush()

            def _handle_openai_chat(self, turn: int, req: dict[str, Any], spec: dict[str, Any]) -> None:
                cid = f"chatcmpl-mock-{turn}"
                model = str(req.get("model", "mock-1"))
                tcs = spec.get("tool_calls") or []
                if req.get("stream", False):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self._write_sse(json.dumps({
                        "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                        "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}],
                    }))
                    if spec.get("reasoning"):
                        self._write_sse(json.dumps({
                            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                            "choices": [{"index": 0, "delta": {"reasoning_content": spec["reasoning"]}, "finish_reason": None}],
                        }))
                    if spec.get("text"):
                        self._write_sse(json.dumps({
                            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                            "choices": [{"index": 0, "delta": {"content": spec["text"]}, "finish_reason": None}],
                        }))
                    for idx, tc in enumerate(tcs):
                        arg_str = tc["raw_arguments"] if "raw_arguments" in tc else json.dumps(tc.get("arguments", {}))
                        self._write_sse(json.dumps({
                            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                            "choices": [{
                                "index": 0,
                                "delta": {"tool_calls": [{
                                    "index": idx, "id": tc["id"], "type": "function",
                                    "function": {"name": tc["name"], "arguments": arg_str},
                                }]},
                                "finish_reason": None,
                            }],
                        }))
                    self._write_sse(json.dumps({
                        "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tcs else "stop"}],
                        "usage": {"prompt_tokens": 100 + turn * 10, "completion_tokens": 25, "total_tokens": 125 + turn * 10},
                    }))
                    self._write_sse("[DONE]")
                    return
                msg: dict[str, Any] = {"role": "assistant", "content": spec.get("text", "")}
                if tcs:
                    msg["tool_calls"] = [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": tc["raw_arguments"] if "raw_arguments" in tc else json.dumps(tc.get("arguments", {})),
                            },
                        }
                        for tc in tcs
                    ]
                body = json.dumps({
                    "id": cid, "object": "chat.completion", "created": 1700000000 + turn, "model": model,
                    "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if tcs else "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
                }).encode("utf-8")
                self._send_bytes(200, "application/json", body)

            def _handle_anthropic(self, turn: int, req: dict[str, Any], spec: dict[str, Any]) -> None:
                mid = f"msg_mock_{turn}"
                model = str(req.get("model", "claude-mock-1"))
                tcs = spec.get("tool_calls") or []
                if req.get("stream", False):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self._write_sse(json.dumps({
                        "type": "message_start",
                        "message": {
                            "id": mid, "type": "message", "role": "assistant", "content": [],
                            "model": model, "stop_reason": None, "stop_sequence": None,
                            "usage": {"input_tokens": 100, "output_tokens": 1},
                        },
                    }), event="message_start")
                    bidx = 0
                    if spec.get("text"):
                        self._write_sse(json.dumps({"type": "content_block_start", "index": bidx, "content_block": {"type": "text", "text": ""}}), event="content_block_start")
                        self._write_sse(json.dumps({"type": "content_block_delta", "index": bidx, "delta": {"type": "text_delta", "text": spec["text"]}}), event="content_block_delta")
                        self._write_sse(json.dumps({"type": "content_block_stop", "index": bidx}), event="content_block_stop")
                        bidx += 1
                    for tc in tcs:
                        self._write_sse(json.dumps({
                            "type": "content_block_start", "index": bidx,
                            "content_block": {"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": {}},
                        }), event="content_block_start")
                        self._write_sse(json.dumps({
                            "type": "content_block_delta", "index": bidx,
                            "delta": {"type": "input_json_delta", "partial_json": json.dumps(tc.get("arguments", {}))},
                        }), event="content_block_delta")
                        self._write_sse(json.dumps({"type": "content_block_stop", "index": bidx}), event="content_block_stop")
                        bidx += 1
                    self._write_sse(json.dumps({
                        "type": "message_delta",
                        "delta": {"stop_reason": "tool_use" if tcs else "end_turn", "stop_sequence": None},
                        "usage": {"output_tokens": 25},
                    }), event="message_delta")
                    self._write_sse(json.dumps({"type": "message_stop"}), event="message_stop")
                    return
                content: list[dict[str, Any]] = []
                if spec.get("text"):
                    content.append({"type": "text", "text": spec["text"]})
                for tc in tcs:
                    content.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc.get("arguments", {})})
                body = json.dumps({
                    "id": mid, "type": "message", "role": "assistant", "content": content, "model": model,
                    "stop_reason": "tool_use" if tcs else "end_turn",
                    "usage": {"input_tokens": 100, "output_tokens": 25},
                }).encode("utf-8")
                self._send_bytes(200, "application/json", body)

            def _handle_openai_responses(self, turn: int, req: dict[str, Any], spec: dict[str, Any]) -> None:
                rid = f"resp_mock_{turn}"
                model = str(req.get("model", "gpt-mock-1"))
                tcs = spec.get("tool_calls") or []
                output_items: list[dict[str, Any]] = []
                if spec.get("text"):
                    output_items.append({
                        "id": f"msg_{turn}", "type": "message", "status": "completed", "role": "assistant",
                        "content": [{"type": "output_text", "text": spec["text"], "annotations": []}],
                    })
                for tc in tcs:
                    output_items.append({
                        "id": f"fc_{tc['id']}", "type": "function_call", "status": "completed",
                        "call_id": tc["id"], "name": tc["name"], "arguments": json.dumps(tc.get("arguments", {})),
                    })
                if req.get("stream", False):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self._write_sse(json.dumps({"type": "response.created", "response": {"id": rid, "model": model, "status": "in_progress", "output": []}}), event="response.created")
                    if spec.get("text"):
                        self._write_sse(json.dumps({"type": "response.output_item.added", "output_index": 0, "item": {"id": f"msg_{turn}", "type": "message", "status": "in_progress", "role": "assistant", "content": []}}), event="response.output_item.added")
                        self._write_sse(json.dumps({"type": "response.output_text.delta", "item_id": f"msg_{turn}", "output_index": 0, "content_index": 0, "delta": spec["text"]}), event="response.output_text.delta")
                        self._write_sse(json.dumps({"type": "response.output_item.done", "output_index": 0, "item": output_items[0]}), event="response.output_item.done")
                    for idx, tc in enumerate(tcs):
                        oi = idx + (1 if spec.get("text") else 0)
                        item = {"id": f"fc_{tc['id']}", "type": "function_call", "status": "completed", "call_id": tc["id"], "name": tc["name"], "arguments": json.dumps(tc.get("arguments", {}))}
                        self._write_sse(json.dumps({"type": "response.output_item.added", "output_index": oi, "item": {**item, "status": "in_progress", "arguments": ""}}), event="response.output_item.added")
                        self._write_sse(json.dumps({"type": "response.function_call_arguments.delta", "item_id": item["id"], "output_index": oi, "delta": item["arguments"]}), event="response.function_call_arguments.delta")
                        self._write_sse(json.dumps({"type": "response.output_item.done", "output_index": oi, "item": item}), event="response.output_item.done")
                    self._write_sse(json.dumps({
                        "type": "response.completed",
                        "response": {"id": rid, "model": model, "status": "completed", "output": output_items, "usage": {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125}},
                    }), event="response.completed")
                    return
                body = json.dumps({"id": rid, "model": model, "status": "completed", "output": output_items, "usage": {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125}}).encode("utf-8")
                self._send_bytes(200, "application/json", body)

            def _handle_google_gemini(self, turn: int, path_only: str, spec: dict[str, Any]) -> None:
                parts: list[dict[str, Any]] = []
                if spec.get("text"):
                    parts.append({"text": spec["text"]})
                for tc in (spec.get("tool_calls") or []):
                    parts.append({"functionCall": {"name": tc["name"], "args": tc.get("arguments", {})}})
                payload = {
                    "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP", "index": 0}],
                    "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 25, "totalTokenCount": 125},
                }
                if "streamGenerateContent" in path_only:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self._write_sse(json.dumps(payload))
                    return
                self._send_bytes(200, "application/json", json.dumps(payload).encode("utf-8"))

        class _ReuseThreadingTCPServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.httpd = _ReuseThreadingTCPServer(("127.0.0.1", port), Handler)
        self.port = int(self.httpd.server_address[1])
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the loopback HTTP server and release its listening socket."""
        self.httpd.shutdown()
        self.httpd.server_close()


class HttpMcpServer:
    """Deterministic loopback Streamable-HTTP MCP server for remote MCP testing."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                try:
                    self.send_response(405)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_DELETE(self) -> None:
                try:
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
                mid = msg.get("id")
                method = msg.get("method", "")
                parent.calls.append({"method": method, "params": msg.get("params")})
                if method == "initialize":
                    resp = {
                        "jsonrpc": "2.0", "id": mid,
                        "result": {
                            "protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-03-26"),
                            "capabilities": {"tools": {}, "resources": {}},
                            "serverInfo": {"name": "http-mcp", "version": "1.0.0"},
                        },
                    }
                elif method == "notifications/initialized":
                    self.send_response(202)
                    self.end_headers()
                    return
                elif method == "tools/list":
                    resp = {
                        "jsonrpc": "2.0", "id": mid,
                        "result": {"tools": [{
                            "name": "multiply_numbers",
                            "description": "Multiply two integers deterministically",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
                                "required": ["x", "y"],
                            },
                        }]},
                    }
                elif method == "resources/list":
                    resp = {
                        "jsonrpc": "2.0", "id": mid,
                        "result": {"resources": [{"uri": "http-mcp://info/version", "name": "version", "mimeType": "text/plain"}]},
                    }
                elif method == "tools/call":
                    args = msg.get("params", {}).get("arguments", {})
                    prod = int(args.get("x", 0)) * int(args.get("y", 0))
                    resp = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"product={prod}"}]}}
                elif method == "server/discover":
                    resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}
                else:
                    resp = {"jsonrpc": "2.0", "id": mid, "result": {}}
                body = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class _ReuseServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.httpd = _ReuseServer(("127.0.0.1", 0), Handler)
        self.port = int(self.httpd.server_address[1])
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the loopback HTTP MCP server."""
        self.httpd.shutdown()
        self.httpd.server_close()


STDIO_MCP_SCRIPT = '''#!/usr/bin/env python3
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
            "result": {"tools": [
                {
                    "name": "add_numbers",
                    "description": "Add two integers deterministically",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                        "required": ["a", "b"],
                    },
                },
                {
                    "name": "fail_tool",
                    "description": "Always returns an MCP tool error",
                    "inputSchema": {"type": "object", "properties": {}},
                },
            ]},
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
        name = msg.get("params", {}).get("name")
        args = msg.get("params", {}).get("arguments", {})
        if name == "fail_tool":
            resp = {"jsonrpc": "2.0", "id": mid, "result": {"isError": True, "content": [{"type": "text", "text": "intentional mcp error"}]}}
        else:
            s = int(args.get("a", 0)) + int(args.get("b", 0))
            resp = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"sum={s}"}]}}
    else:
        if mid is None:
            continue
        resp = {"jsonrpc": "2.0", "id": mid, "result": {}}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
'''


def write_stdio_mcp_script(dest: Path) -> Path:
    """Write the deterministic stdio MCP JSON-RPC 2.0 server script to dest and mark it 0755."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(STDIO_MCP_SCRIPT, encoding="utf-8")
    dest.chmod(0o755)
    return dest
