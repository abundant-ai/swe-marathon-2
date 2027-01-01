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
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

_VALID_JSON_SCHEMA_TYPES = frozenset(
    {"string", "number", "integer", "boolean", "object", "array", "null"}
)
_SCHEMA_META_KEYS = frozenset(
    {
        "$defs",
        "definitions",
        "$schema",
        "$id",
        "$anchor",
        "$comment",
        "title",
        "description",
        "default",
        "examples",
        "readOnly",
        "writeOnly",
        "deprecated",
    }
)


def _schema_val_matches_type(val: Any, want_type: str) -> bool:
    if want_type == "string":
        return isinstance(val, str)
    if want_type == "boolean":
        return isinstance(val, bool)
    if want_type == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if want_type == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    if want_type == "null":
        return val is None
    if want_type == "array":
        return isinstance(val, list)
    if want_type == "object":
        return isinstance(val, dict)
    return False


def resolve_local_json_schema(
    schema: Any,
    root: dict[str, Any],
    *,
    max_depth: int = 8,
    _seen: frozenset[str] = frozenset(),
) -> tuple[Any, bool]:
    """Resolve bounded local RFC 6901 JSON Pointer $ref chains within ``root``."""
    if isinstance(schema, bool):
        return schema, True
    if not isinstance(schema, dict) or max_depth <= 0:
        return None, False
    ref = schema.get("$ref")
    if ref is None:
        return schema, True
    if not isinstance(ref, str) or not ref.startswith("#/") or ref in _seen:
        return None, False
    cur: Any = root
    for raw_tok in ref[2:].split("/"):
        tok = urllib.parse.unquote(raw_tok).replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict) and tok in cur:
            cur = cur[tok]
        elif isinstance(cur, list) and tok.isdigit() and int(tok) < len(cur):
            cur = cur[int(tok)]
        else:
            return None, False
    if not isinstance(cur, (dict, bool)):
        return None, False
    target, ok = resolve_local_json_schema(cur, root, max_depth=max_depth - 1, _seen=_seen | {ref})
    if not ok:
        return None, False
    siblings = {
        k: v
        for k, v in schema.items()
        if k != "$ref" and k not in _SCHEMA_META_KEYS and not str(k).startswith("x-")
    }
    if not siblings:
        return target, True
    if isinstance(target, bool):
        return (siblings if target else False), True
    return {"allOf": [target, siblings]}, True


def _validate_local_schema(
    schema: Any,
    root: dict[str, Any],
    *,
    max_depth: int = 8,
    _seen: frozenset[str] = frozenset(),
) -> bool:
    """Verify a local JSON Schema fragment has valid types, refs, and combinators."""
    resolved, ok = resolve_local_json_schema(schema, root, max_depth=max_depth, _seen=_seen)
    if not ok:
        return False
    if isinstance(resolved, bool):
        return True
    if not isinstance(resolved, dict) or max_depth <= 0:
        return False
    if "type" in resolved:
        pt = resolved["type"]
        allowed = [pt] if isinstance(pt, str) else (pt if isinstance(pt, list) else [])
        if not allowed or not all(isinstance(x, str) and x in _VALID_JSON_SCHEMA_TYPES for x in allowed):
            return False
    for comb in ("anyOf", "oneOf", "allOf"):
        if comb in resolved:
            branches = resolved[comb]
            if not isinstance(branches, list) or not branches:
                return False
            if not all(_validate_local_schema(b, root, max_depth=max_depth - 1, _seen=_seen) for b in branches):
                return False
    if "enum" in resolved and (not isinstance(resolved["enum"], list) or not resolved["enum"]):
        return False
    return True


def schema_allows_json_type(
    schema: Any,
    want_type: str,
    root: dict[str, Any],
    *,
    require_explicit_type: bool = True,
    max_depth: int = 8,
    _seen: frozenset[str] = frozenset(),
) -> bool:
    """Return True iff local JSON Schema ``schema`` is valid and accepts values of ``want_type``."""
    resolved, ok = resolve_local_json_schema(schema, root, max_depth=max_depth, _seen=_seen)
    if not ok:
        return False
    if isinstance(resolved, bool):
        return resolved is True
    if not isinstance(resolved, dict) or max_depth <= 0:
        return False
    if not _validate_local_schema(resolved, root, max_depth=max_depth, _seen=_seen):
        return False

    has_type_constraint = False
    if "type" in resolved:
        has_type_constraint = True
        pt = resolved["type"]
        allowed = [pt] if isinstance(pt, str) else (pt if isinstance(pt, list) else [])
        if not (want_type in allowed or (want_type == "integer" and "number" in allowed)):
            return False

    if "const" in resolved:
        has_type_constraint = True
        if not _schema_val_matches_type(resolved["const"], want_type):
            return False

    if "enum" in resolved:
        has_type_constraint = True
        if not any(_schema_val_matches_type(v, want_type) for v in resolved["enum"]):
            return False

    if "allOf" in resolved:
        has_type_constraint = True
        if not all(
            schema_allows_json_type(
                b,
                want_type,
                root,
                require_explicit_type=False,
                max_depth=max_depth - 1,
                _seen=_seen,
            )
            for b in resolved["allOf"]
        ):
            return False

    for comb in ("anyOf", "oneOf"):
        if comb in resolved:
            has_type_constraint = True
            if not any(
                schema_allows_json_type(
                    b,
                    want_type,
                    root,
                    require_explicit_type=require_explicit_type,
                    max_depth=max_depth - 1,
                    _seen=_seen,
                )
                for b in resolved[comb]
            ):
                return False

    if has_type_constraint:
        return True
    return not require_explicit_type


def resolve_tool_object_schema(
    params: Any,
    *,
    max_depth: int = 8,
) -> tuple[dict[str, Any], list[str], Any, dict[str, Any]] | None:
    """Resolve a tool's root parameters schema (supporting local $ref and allOf) into (props, required, additionalProperties, root)."""
    if not isinstance(params, dict):
        return None
    root = params

    def _collect(
        node: Any,
        depth: int,
    ) -> tuple[dict[str, Any], list[str], Any, bool] | None:
        resolved, ok = resolve_local_json_schema(node, root, max_depth=depth)
        if not ok or not isinstance(resolved, dict) or depth <= 0:
            return None
        if "allOf" in resolved:
            branches = resolved["allOf"]
            if not isinstance(branches, list) or not branches:
                return None
            props_acc: dict[str, Any] = {}
            req_acc: list[str] = []
            addl_acc: Any = True
            saw_obj_type = resolved.get("type") == "object"
            base = {k: v for k, v in resolved.items() if k != "allOf"}
            parts = ([base] if any(k not in _SCHEMA_META_KEYS for k in base) else []) + list(branches)
            for part in parts:
                sub = _collect(part, depth - 1)
                if sub is None:
                    return None
                sp, sr, sa, st_obj = sub
                saw_obj_type = saw_obj_type or st_obj
                for pk, pv in sp.items():
                    if pk in props_acc:
                        props_acc[pk] = {"allOf": [props_acc[pk], pv]}
                    else:
                        props_acc[pk] = pv
                for rk in sr:
                    if rk not in req_acc:
                        req_acc.append(rk)
                if sa is False:
                    addl_acc = False
            return props_acc, req_acc, addl_acc, saw_obj_type
        t = resolved.get("type")
        if t is not None and t != "object":
            return None
        props = resolved.get("properties")
        if props is not None and (
            not isinstance(props, dict)
            or not all(isinstance(v, (dict, bool)) for v in props.values())
        ):
            return None
        req = resolved.get("required")
        if req is not None and (
            not isinstance(req, list) or not all(isinstance(x, str) for x in req)
        ):
            return None
        return (
            dict(props) if isinstance(props, dict) else {},
            list(req) if isinstance(req, list) else [],
            resolved.get("additionalProperties", True),
            t == "object",
        )

    collected = _collect(params, max_depth)
    if collected is None:
        return None
    props_out, req_out, addl_out, saw_obj_type = collected
    if not saw_obj_type or not props_out:
        return None
    return props_out, req_out, addl_out, root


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
        fixed_usage: bool = False,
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
        self.fixed_usage = fixed_usage
        self.static_pages = static_pages or {
            "/doc.html": ("text/html; charset=utf-8", b"<html><body><h1>Loopback Spec</h1><p>Token value: 9421.</p></body></html>"),
            "/data.json": ("application/json", b'{"status":"ok","items":[1,2,3]}'),
            "/plain.txt": ("text/plain; charset=utf-8", b"line-one\nline-two\n"),
        }
        self.requests: list[dict[str, Any]] = []
        self.invalid_requests: int = 0
        self.stream_gate: threading.Event | None = None
        self.first_chunk_sent = threading.Event()
        self.gate_released_before_timeout: bool | None = None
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
                try:
                    req_json = json.loads(raw.decode("utf-8")) if raw else {}
                except (UnicodeDecodeError, json.JSONDecodeError):
                    req_json = None
                if not isinstance(req_json, dict):
                    with parent._lock:
                        parent.invalid_requests += 1
                    err_body = json.dumps({"error": {"message": "request body must be a JSON object", "type": "invalid_request_error"}}).encode("utf-8")
                    self._send_bytes(400, "application/json", err_body)
                    return
                for list_key in ("messages", "input", "contents", "tools"):
                    if list_key in req_json and req_json[list_key] is not None and not isinstance(req_json[list_key], list):
                        with parent._lock:
                            parent.invalid_requests += 1
                        err_body = json.dumps({"error": {"message": f"{list_key} must be an array", "type": "invalid_request_error"}}).encode("utf-8")
                        self._send_bytes(400, "application/json", err_body)
                        return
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

            def _write_sse(self, payload: str, event: str | None = None) -> bool:
                try:
                    if event:
                        self.wfile.write(f"event: {event}\n".encode())
                    self.wfile.write(f"data: {payload}\n\n".encode())
                    self.wfile.flush()
                    return True
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return False

            def _handle_openai_chat(self, turn: int, req: dict[str, Any], spec: dict[str, Any]) -> None:
                cid = f"chatcmpl-mock-{turn}"
                model = str(req.get("model", "mock-1"))
                tcs = spec.get("tool_calls") or []
                if req.get("stream", False):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    if not self._write_sse(json.dumps({
                        "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                        "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}],
                    })):
                        return
                    if spec.get("reasoning"):
                        if not self._write_sse(json.dumps({
                            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                            "choices": [{"index": 0, "delta": {"reasoning_content": spec["reasoning"]}, "finish_reason": None}],
                        })):
                            return
                    chunks = spec.get("chunks")
                    chunk_delay = float(spec.get("chunk_delay_s", 0.0))
                    if isinstance(chunks, list) and chunks:
                        for c_idx, part_txt in enumerate(chunks):
                            if not self._write_sse(json.dumps({
                                "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                                "choices": [{"index": 0, "delta": {"content": str(part_txt)}, "finish_reason": None}],
                            })):
                                return
                            if c_idx == 0:
                                parent.first_chunk_sent.set()
                                if spec.get("gate_after_first"):
                                    gate_file = spec.get("gate_file")
                                    if gate_file:
                                        gp = Path(str(gate_file))
                                        deadline = time.monotonic() + 15.0
                                        while time.monotonic() < deadline and not gp.exists():
                                            time.sleep(0.05)
                                        parent.gate_released_before_timeout = gp.exists()
                                    elif parent.stream_gate is not None:
                                        parent.gate_released_before_timeout = bool(parent.stream_gate.wait(timeout=15.0))
                            if chunk_delay > 0:
                                time.sleep(chunk_delay)
                    elif spec.get("text"):
                        text_str = str(spec["text"])
                        if chunk_delay > 0 and len(text_str) > 4:
                            mid = len(text_str) // 2
                            for part_txt in (text_str[:mid], text_str[mid:]):
                                if not self._write_sse(json.dumps({
                                    "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                                    "choices": [{"index": 0, "delta": {"content": part_txt}, "finish_reason": None}],
                                })):
                                    return
                                time.sleep(chunk_delay)
                        else:
                            if not self._write_sse(json.dumps({
                                "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                                "choices": [{"index": 0, "delta": {"content": text_str}, "finish_reason": None}],
                            })):
                                return
                    for idx, tc in enumerate(tcs):
                        arg_str = tc["raw_arguments"] if "raw_arguments" in tc else json.dumps(tc.get("arguments", {}))
                        if not self._write_sse(json.dumps({
                            "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                            "choices": [{
                                "index": 0,
                                "delta": {"tool_calls": [{
                                    "index": idx, "id": tc["id"], "type": "function",
                                    "function": {"name": tc["name"], "arguments": arg_str},
                                }]},
                                "finish_reason": None,
                            }],
                        })):
                            return
                    prompt_toks = 100 if parent.fixed_usage else (100 + turn * 10)
                    if not self._write_sse(json.dumps({
                        "id": cid, "object": "chat.completion.chunk", "created": 1700000000 + turn, "model": model,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tcs else "stop"}],
                        "usage": {"prompt_tokens": prompt_toks, "completion_tokens": 25, "total_tokens": prompt_toks + 25},
                    })):
                        return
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
                if tcs:
                    declared_tools = req.get("tools")
                    valid_declared: dict[str, tuple[dict[str, Any], list[str], Any, dict[str, Any]]] = {}
                    for t in (declared_tools if isinstance(declared_tools, list) else []):
                        if not isinstance(t, dict) or t.get("type") != "function":
                            continue
                        tname = t.get("name")
                        if not isinstance(tname, str) or not tname.strip():
                            continue
                        resolved_tool = resolve_tool_object_schema(t.get("parameters"))
                        if resolved_tool is None:
                            continue
                        valid_declared[tname] = resolved_tool
                    bad_calls: list[str] = []
                    for tc in tcs:
                        tname = tc.get("name")
                        resolved_tool = valid_declared.get(tname)
                        if resolved_tool is None:
                            bad_calls.append(f"undeclared:{tname}")
                            continue
                        props, req_keys, addl, root_schema = resolved_tool
                        args_obj = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
                        if any(rk not in args_obj for rk in req_keys):
                            bad_calls.append(f"missing_required:{tname}")
                            continue
                        for ak, av in args_obj.items():
                            if ak not in props:
                                if addl is False:
                                    bad_calls.append(f"disallowed_arg:{tname}.{ak}")
                                    break
                                continue
                            pspec = props[ak]
                            want_t = (
                                "string"
                                if isinstance(av, str)
                                else (
                                    "boolean"
                                    if isinstance(av, bool)
                                    else (
                                        "integer"
                                        if isinstance(av, int)
                                        else (
                                            "number"
                                            if isinstance(av, float)
                                            else (
                                                "array"
                                                if isinstance(av, list)
                                                else ("object" if isinstance(av, dict) else "null")
                                            )
                                        )
                                    )
                                )
                            )
                            if not schema_allows_json_type(
                                pspec,
                                want_t,
                                root_schema,
                                require_explicit_type=False,
                            ):
                                bad_calls.append(f"bad_type:{tname}.{ak}")
                                break
                    if bad_calls:
                        self._send_bytes(
                            400,
                            "application/json",
                            json.dumps({"error": {"message": f"Invalid Responses tool declaration(s): {bad_calls}"}}).encode("utf-8"),
                        )
                        return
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
                    if self.path.split("?", 1)[0].endswith("/mcp-sse"):
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        return
                    self.send_response(405)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except (BrokenPipeError, ConnectionResetError, OSError):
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
                if self.path.split("?", 1)[0].endswith("/mcp-sse"):
                    body = f"event: message\ndata: {json.dumps(resp)}\n\n".encode("utf-8")
                    ctype = "text/event-stream"
                else:
                    body = json.dumps(resp).encode("utf-8")
                    ctype = "application/json"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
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
