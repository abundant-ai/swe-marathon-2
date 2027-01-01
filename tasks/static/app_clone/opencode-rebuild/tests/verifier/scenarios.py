"""Declarative multi-surface scenario runner for opencode-rebuild grading.

Executes any case from /data/cases/cases.json against either stock gold
(/opt/gold/bin/opencode) or an unprivileged submission (/app/rebuild/bin/opencode)
under identical canonical workspace paths and loopback mock fixtures, returning
normalized observable components for strict A/B comparison.
"""
from __future__ import annotations

import base64
from html.parser import HTMLParser
import http.client
import json
import os
import pty
import queue
import re
import select
import shutil
import signal
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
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
from .mock_servers import (
    HttpMcpServer,
    MultiProtocolMockServer,
    resolve_tool_object_schema,
    schema_allows_json_type,
    write_stdio_mcp_script,
)

MAX_OUTPUT_BYTES = 2 * 1024 * 1024
_VAR_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


def _is_opaque_id(val: Any) -> bool:
    """Validate any non-empty printable ASCII opaque identifier (e.g. '1', 'ses_abc', UUIDs)."""
    if not isinstance(val, str):
        return False
    s = val.strip()
    return bool(s) and all(32 < ord(ch) < 127 for ch in s)


def _decode_tool_result_content(raw: Any) -> tuple[str, bool]:
    """Decode provider tool-result content into canonical text while preserving non-text blocks structurally."""
    if isinstance(raw, str):
        return raw, True
    if isinstance(raw, list):
        segments: list[str] = []
        text_buf: list[str] = []
        for part in raw:
            if not isinstance(part, dict):
                return "", False
            ptype = part.get("type")
            if ptype in ("text", "output_text", "input_text") and isinstance(part.get("text"), str):
                text_buf.append(part["text"])
            elif isinstance(ptype, str) and ptype.strip():
                if text_buf:
                    segments.append("".join(text_buf))
                    text_buf.clear()
                segments.append(json.dumps(part, sort_keys=True, separators=(",", ":")))
            else:
                return "", False
        if text_buf:
            segments.append("".join(text_buf))
        return "\n".join(segments), True
    if isinstance(raw, dict):
        if raw.get("type") in ("text", "output_text", "input_text") and isinstance(raw.get("text"), str):
            return raw["text"], True
        return json.dumps(raw, sort_keys=True, separators=(",", ":")), True
    return "", False


class _VisibleHtmlTextParser(HTMLParser):
    _SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "title"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self.chunks.append(data)


def _extract_visible_html_text(raw_html: str) -> str:
    """Extract rendered visible text from HTML, excluding comments, scripts, and styles."""
    parser = _VisibleHtmlTextParser()
    parser.feed(raw_html)
    parser.close()
    return " ".join(part.strip() for part in parser.chunks if part.strip())


def _is_title_generation_request(body: dict[str, Any]) -> bool:
    """Detect auxiliary title-generation LLM requests that do not carry the main conversation."""
    top_instr = str(body.get("instructions") or "").lower()
    if "name conversations" in top_instr or "generate a title" in top_instr:
        return True
    sys_val = body.get("system")
    if isinstance(sys_val, str) and ("name conversations" in sys_val.lower() or "generate a title" in sys_val.lower()):
        return True
    if isinstance(sys_val, list):
        stxt = " ".join(str(p.get("text", "")) for p in sys_val if isinstance(p, dict) and isinstance(p.get("text"), str)).lower()
        if "name conversations" in stxt or "generate a title" in stxt:
            return True
    for key in ("messages", "input"):
        arr = body.get(key)
        if not isinstance(arr, list):
            continue
        for item in arr:
            if not isinstance(item, dict) or item.get("role") not in ("system", "developer"):
                continue
            mc = item.get("content")
            if isinstance(mc, str):
                mtxt = mc
            elif isinstance(mc, list):
                mtxt = " ".join(str(p.get("text", "")) for p in mc if isinstance(p, dict) and isinstance(p.get("text"), str))
            else:
                mtxt = ""
            low = mtxt.lower()
            if "name conversations" in low or "generate a title" in low:
                return True
    return False


def _extract_llm_generation_messages(req: dict[str, Any]) -> list[tuple[str, str]] | None:
    """Extract ordered (role, text) pairs from a non-title LLM generation request."""
    body = req.get("body")
    if not isinstance(body, dict) or _is_title_generation_request(body):
        return None
    out_turns: list[tuple[str, str]] = []
    if isinstance(body.get("messages"), list):
        for m in body["messages"]:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "")
            mc = m.get("content")
            if role == "tool":
                dec, ok = _decode_tool_result_content(mc)
                out_turns.append(("tool", dec if ok else ""))
            elif isinstance(mc, str):
                out_turns.append((role, mc))
            elif isinstance(mc, list):
                txts: list[str] = []
                for p in mc:
                    if not isinstance(p, dict):
                        continue
                    if p.get("type") in ("text", "output_text", "input_text") and isinstance(p.get("text"), str):
                        txts.append(p["text"])
                    elif p.get("type") == "tool_result":
                        dec, ok = _decode_tool_result_content(p.get("content"))
                        if ok:
                            out_turns.append(("tool", dec))
                if txts:
                    out_turns.append((role, "".join(txts)))
            else:
                out_turns.append((role, ""))
        return out_turns
    if isinstance(body.get("input"), list):
        for item in body["input"]:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "function_call_output":
                dec, ok = _decode_tool_result_content(item.get("output"))
                out_turns.append(("tool", dec if ok else ""))
                continue
            role = str(item.get("role") or "")
            if not role:
                continue
            ic = item.get("content")
            if isinstance(ic, str):
                out_turns.append((role, ic))
            elif isinstance(ic, list):
                txts = [
                    str(p.get("text", ""))
                    for p in ic
                    if isinstance(p, dict) and isinstance(p.get("text"), str)
                ]
                out_turns.append((role, "".join(txts)))
        return out_turns
    if isinstance(body.get("contents"), list):
        for citem in body["contents"]:
            if not isinstance(citem, dict):
                continue
            raw_role = str(citem.get("role") or "")
            role = "assistant" if raw_role == "model" else raw_role
            parts = citem.get("parts")
            if isinstance(parts, list):
                txts = [str(pt.get("text", "")) for pt in parts if isinstance(pt, dict) and isinstance(pt.get("text"), str)]
                out_turns.append((role, "".join(txts)))
        return out_turns
    return None


def _check_ordered_llm_turns(
    requests: list[dict[str, Any]],
    expected_turns: list[tuple[str, str]],
) -> bool:
    """Return True iff at least one non-title LLM generation request contains expected (role, needle) turns in order."""
    if not expected_turns:
        return True
    for req in requests:
        turns = _extract_llm_generation_messages(req)
        if not turns:
            continue
        pos = 0
        matched_all = True
        for exp_role, exp_needle in expected_turns:
            found = False
            while pos < len(turns):
                r_role, r_txt = turns[pos]
                pos += 1
                if r_role == exp_role and exp_needle in r_txt:
                    found = True
                    break
            if not found:
                matched_all = False
                break
        if matched_all:
            return True
    return False


def _collect_script_tool_names(llm_script: dict[str, Any] | None) -> dict[str, str]:
    """Map every scripted tool call ID in llm_script to its expected function name."""
    mapping: dict[str, str] = {}
    if not isinstance(llm_script, dict):
        return mapping

    def _add_tcs(tcs: Any) -> None:
        if not isinstance(tcs, list):
            return
        for tc in tcs:
            if isinstance(tc, dict) and isinstance(tc.get("id"), str) and isinstance(tc.get("name"), str):
                mapping[tc["id"]] = tc["name"]

    for step in llm_script.get("steps") or []:
        if isinstance(step, dict):
            _add_tcs(step.get("tool_calls"))
    for rule in llm_script.get("prompt_rules") or []:
        if not isinstance(rule, dict):
            continue
        for sub_k in ("before_tool", "response"):
            sub = rule.get(sub_k)
            if isinstance(sub, dict):
                _add_tcs(sub.get("tool_calls"))
    return mapping


def _validate_llm_tool_pairing(
    requests: list[dict[str, Any]],
    expected_call_names: dict[str, str],
    seen_tool_result_ids: set[str],
) -> bool:
    """Verify every tool result sent to the LLM is paired with a preceding valid assistant tool call across protocols."""
    if not requests:
        return False
    paired_ids: set[str] = set()
    saw_gen_req = False
    for req in requests:
        body = req.get("body")
        if not isinstance(body, dict) or _is_title_generation_request(body):
            continue
        saw_gen_req = True
        path = str(req.get("path") or "").lower()
        if isinstance(body.get("messages"), list):
            is_anthropic = path.endswith("/messages")
            seen_calls: dict[str, str] = {}
            for m in body["messages"]:
                if not isinstance(m, dict):
                    return False
                role = m.get("role")
                if is_anthropic:
                    mc = m.get("content")
                    if role == "assistant" and isinstance(mc, list):
                        for p in mc:
                            if isinstance(p, dict) and p.get("type") == "tool_use":
                                tid = p.get("id")
                                tname = p.get("name")
                                tinp = p.get("input")
                                exp_n = expected_call_names.get(str(tid)) if isinstance(tid, str) else None
                                if (
                                    not isinstance(tid, str)
                                    or not tid.strip()
                                    or not isinstance(tname, str)
                                    or not tname.strip()
                                    or not isinstance(tinp, dict)
                                    or (exp_n is not None and tname != exp_n)
                                ):
                                    return False
                                seen_calls[tid] = tname
                    elif role == "user" and isinstance(mc, list):
                        for p in mc:
                            if isinstance(p, dict) and p.get("type") == "tool_result":
                                tid = p.get("tool_use_id")
                                _, ok_c = _decode_tool_result_content(p.get("content"))
                                if not isinstance(tid, str) or tid not in seen_calls or not ok_c:
                                    return False
                                paired_ids.add(tid)
                else:
                    if role == "assistant" and isinstance(m.get("tool_calls"), list):
                        for tc in m["tool_calls"]:
                            if not isinstance(tc, dict):
                                return False
                            tc_id = tc.get("id")
                            fn = tc.get("function")
                            fn_name = fn.get("name") if isinstance(fn, dict) else None
                            fn_args = fn.get("arguments") if isinstance(fn, dict) else None
                            parsed_args = None
                            if isinstance(fn_args, str) and fn_args.strip():
                                try:
                                    parsed_args = json.loads(fn_args)
                                except (json.JSONDecodeError, ValueError):
                                    parsed_args = None
                            elif isinstance(fn_args, dict):
                                parsed_args = fn_args
                            exp_n = expected_call_names.get(str(tc_id)) if isinstance(tc_id, str) else None
                            if (
                                tc.get("type") != "function"
                                or not isinstance(tc_id, str)
                                or not tc_id.strip()
                                or not isinstance(fn, dict)
                                or not isinstance(fn_name, str)
                                or not fn_name.strip()
                                or not isinstance(parsed_args, dict)
                                or (exp_n is not None and fn_name != exp_n)
                            ):
                                return False
                            seen_calls[tc_id] = fn_name
                    elif role == "tool":
                        tid = m.get("tool_call_id")
                        _, ok_c = _decode_tool_result_content(m.get("content"))
                        if not isinstance(tid, str) or tid not in seen_calls or not ok_c:
                            return False
                        paired_ids.add(tid)
        elif isinstance(body.get("input"), list):
            seen_calls = {}
            for item in body["input"]:
                if not isinstance(item, dict):
                    return False
                itype = item.get("type")
                if itype == "function_call":
                    cid = item.get("call_id")
                    cname = item.get("name")
                    cargs = item.get("arguments")
                    parsed_args = None
                    if isinstance(cargs, str) and cargs.strip():
                        try:
                            parsed_args = json.loads(cargs)
                        except (json.JSONDecodeError, ValueError):
                            parsed_args = None
                    elif isinstance(cargs, dict):
                        parsed_args = cargs
                    exp_n = expected_call_names.get(str(cid)) if isinstance(cid, str) else None
                    if (
                        not isinstance(cid, str)
                        or not cid.strip()
                        or not isinstance(cname, str)
                        or not cname.strip()
                        or not isinstance(parsed_args, dict)
                        or (exp_n is not None and cname != exp_n)
                    ):
                        return False
                    seen_calls[cid] = cname
                elif itype == "function_call_output":
                    cid = item.get("call_id")
                    _, ok_c = _decode_tool_result_content(item.get("output"))
                    if not isinstance(cid, str) or cid not in seen_calls or not ok_c:
                        return False
                    paired_ids.add(cid)
        elif isinstance(body.get("contents"), list):
            seen_names: set[str] = set()
            for citem in body["contents"]:
                if not isinstance(citem, dict):
                    return False
                parts = citem.get("parts")
                if not isinstance(parts, list):
                    continue
                for pt in parts:
                    if not isinstance(pt, dict):
                        continue
                    fc = pt.get("functionCall")
                    if isinstance(fc, dict) and isinstance(fc.get("name"), str) and fc["name"].strip():
                        seen_names.add(fc["name"])
                    fr = pt.get("functionResponse")
                    if isinstance(fr, dict):
                        fname = fr.get("name")
                        if not isinstance(fname, str) or fname not in seen_names:
                            return False
                        paired_ids.add(fname)
    if not saw_gen_req:
        return False
    return all(tid in paired_ids for tid in seen_tool_result_ids)


_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


def _decode_strict_utf8(raw: bytes) -> tuple[str, bool]:
    """Decode subprocess bytes strictly as UTF-8, reporting invalid bytes without raising."""
    try:
        return raw.decode("utf-8"), True
    except UnicodeDecodeError:
        return "__INVALID_UTF8__", False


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


def _copy_confined_sqlite_snapshot(home: Path, snap_dir: Path, *, max_bytes: int = 64 * 1024 * 1024) -> bool:
    """Safely copy bounded regular SQLite DB/WAL/SHM files from home using O_NOFOLLOW + O_NONBLOCK FDs."""
    snap_dir.mkdir(parents=True, exist_ok=True)
    dir_fd = -1
    try:
        dir_fd = os.open(str(home), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in (".local", "share", "opencode"):
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
        copied_main = False
        open_flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        for fname in ("opencode.db", "opencode.db-wal", "opencode.db-shm"):
            fd = -1
            dst_fd = -1
            try:
                fd = os.open(fname, open_flags, dir_fd=dir_fd)
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
                    if fname == "opencode.db":
                        return False
                    continue
                dst = snap_dir / fname
                dst_fd = os.open(
                    str(dst),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                )
                total = 0
                with os.fdopen(fd, "rb", closefd=True) as src_f:
                    fd = -1
                    with os.fdopen(dst_fd, "wb", closefd=True) as dst_f:
                        dst_fd = -1
                        while True:
                            chunk = src_f.read(65536)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > max_bytes:
                                dst.unlink(missing_ok=True)
                                if fname == "opencode.db":
                                    return False
                                break
                            dst_f.write(chunk)
                if fname == "opencode.db":
                    copied_main = True
            except OSError:
                if fname == "opencode.db":
                    return False
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                if dst_fd >= 0:
                    try:
                        os.close(dst_fd)
                    except OSError:
                        pass
        return copied_main
    except OSError:
        return False
    finally:
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _inspect_sqlite_db(
    home: Path,
    *,
    uid: int | None = None,
    snapshot_dir: Path | None = None,
) -> tuple[bool, bool]:
    """Copy $XDG_DATA_HOME/opencode/opencode.db safely to a private snapshot and validate SQLite integrity."""
    own_tmp = snapshot_dir is None
    snap = snapshot_dir if snapshot_dir is not None else Path(tempfile.mkdtemp(prefix="oc-sqlsnap-"))
    try:
        if not _copy_confined_sqlite_snapshot(home, snap):
            return False, False
        db_copy = snap / "opencode.db"
        if uid is not None:
            subprocess.run(["chown", "-R", f"{uid}:{uid}", str(snap)], check=False)
            check_code = (
                "import sqlite3, sys\n"
                "p = sys.argv[1]\n"
                "conn = sqlite3.connect(f'file:{p}?mode=ro', uri=True, timeout=3.0)\n"
                "try:\n"
                "    qc = conn.execute('PRAGMA quick_check').fetchone()\n"
                "    tables = [r[0] for r in conn.execute(\"SELECT name FROM sqlite_master WHERE type='table'\").fetchall()]\n"
                "    ok = bool(qc and str(qc[0]).lower() == 'ok' and len(tables) >= 1)\n"
                "    sys.exit(0 if ok else 2)\n"
                "finally:\n"
                "    conn.close()\n"
            )
            r_chk = subprocess.run(
                [sys.executable, "-I", "-c", check_code, str(db_copy)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10.0,
                check=False,
                user=uid,
                group=uid,
                extra_groups=[],
                cwd="/",
                env={"PATH": "/usr/bin:/bin", "HOME": str(snap), "TMPDIR": str(snap)},
            )
            return True, r_chk.returncode == 0
        try:
            conn = sqlite3.connect(f"file:{db_copy.as_posix()}?mode=ro", uri=True, timeout=3.0)
            try:
                qc = conn.execute("PRAGMA quick_check").fetchone()
                tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                valid_db = bool(qc and str(qc[0]).lower() == "ok" and len(tables) >= 1)
                return True, valid_db
            finally:
                conn.close()
        except sqlite3.Error:
            return True, False
    finally:
        if own_tmp:
            shutil.rmtree(snap, ignore_errors=True)


def _canonicalize_search_output(cid: str, text: str) -> str:
    """Canonicalize filesystem traversal order for glob/grep tool outputs while preserving all entries and line order."""
    if not text.strip():
        return text
    if cid.startswith("g_"):
        lines = text.splitlines()
        path_lines: list[str] = []
        other_lines: list[str] = []
        for ln in lines:
            if ln.startswith(("/WORK/", "src/", ".")) or ("/" in ln and not ln.startswith(("Found ", "No ", "Error", "("))):
                path_lines.append(ln)
            else:
                other_lines.append(ln)
        if len(path_lines) >= 2:
            path_lines.sort()
            return "\n".join(path_lines + other_lines)
        return text
    if cid.startswith("gr_"):
        lines = text.splitlines()
        header: list[str] = []
        blocks: list[tuple[str, list[str]]] = []
        cur_hdr: str | None = None
        cur_lines: list[str] = []
        for ln in lines:
            is_file_hdr = (
                ln.endswith(":")
                and not ln.startswith((" ", "\t"))
                and ("/" in ln or "." in ln)
            )
            if is_file_hdr:
                if cur_hdr is not None:
                    blocks.append((cur_hdr, cur_lines))
                cur_hdr = ln
                cur_lines = [ln]
            elif cur_hdr is not None:
                cur_lines.append(ln)
            else:
                header.append(ln)
        if cur_hdr is not None:
            blocks.append((cur_hdr, cur_lines))
        if len(blocks) >= 2:
            cleaned_blocks = [
                (hdr, [ln for ln in blines if ln.strip()])
                for hdr, blines in blocks
            ]
            cleaned_blocks.sort(key=lambda b: b[0])
            rebuilt = [ln for ln in header if ln.strip()]
            for _, blines in cleaned_blocks:
                rebuilt.extend(blines)
            return "\n".join(rebuilt)
        return text
    return text


def _bound_tool_result(raw: str) -> str:
    """Preserve head and tail of large tool outputs so truncation markers remain visible."""
    if len(raw) <= 4000:
        return raw
    return raw[:3200] + "\n...[MID_OMITTED]...\n" + raw[-800:]


_EVENT_PART_TYPES: dict[str, str] = {
    "step_start": "step-start",
    "step_finish": "step-finish",
    "reasoning": "reasoning",
    "text": "text",
    "tool_use": "tool",
}


def _canonicalize_parallel_stderr(text: str) -> str:
    """Canonicalize completion order of parallel tool lines within each step header while preserving step order and diffs."""
    if not text.strip():
        return text
    text = re.sub(r"/worktree/[0-9a-f]+/[a-z0-9-]+", "/worktree/<WT>", text)
    lines = text.splitlines()
    sections: list[tuple[str | None, list[str]]] = []
    cur_hdr: str | None = None
    cur_body: list[str] = []
    for ln in lines:
        if ln.startswith("> "):
            if cur_hdr is not None or cur_body:
                sections.append((cur_hdr, cur_body))
            cur_hdr = ln
            cur_body = []
        else:
            cur_body.append(ln)
    if cur_hdr is not None or cur_body:
        sections.append((cur_hdr, cur_body))

    tool_prefixes = ("→ ", "← ", "⚙ ", "✗ ", "✓ ", "● ", "◆ ", "~ ", "$ ", "✱ ", "% ")
    out_lines: list[str] = []
    for hdr, body in sections:
        if hdr is not None:
            out_lines.append(hdr)
        blocks: list[list[str]] = []
        preamble: list[str] = []
        cur_blk: list[str] | None = None
        for bl in body:
            if bl.startswith(tool_prefixes):
                if cur_blk is not None:
                    blocks.append(cur_blk)
                cur_blk = [bl]
            elif cur_blk is not None:
                cur_blk.append(bl)
            else:
                preamble.append(bl)
        if cur_blk is not None:
            blocks.append(cur_blk)
        out_lines.extend(preamble)
        if len(blocks) >= 2:
            had_blank_sep = any(bool(b) and not b[-1].strip() for b in blocks)
            cleaned_blocks: list[list[str]] = []
            for blk in blocks:
                trimmed = list(blk)
                while len(trimmed) > 1 and not trimmed[-1].strip():
                    trimmed.pop()
                cleaned_blocks.append(trimmed)
            cleaned_blocks.sort(key=lambda b: "\n".join(b))
            for b_i, blk in enumerate(cleaned_blocks):
                if b_i > 0 and had_blank_sep:
                    out_lines.append("")
                out_lines.extend(blk)
        else:
            for blk in blocks:
                out_lines.extend(blk)
    return "\n".join(out_lines).strip()


def _parse_sse_stream_lines(lines: Any) -> list[tuple[str, dict[str, Any]]]:
    """Parse SSE byte/text lines strictly per WHATWG EventSource framing.

    Accumulates ``data:`` fields until a blank separator line dispatches the event.
    Supports ``\\r\\n``, ``\\n``, and ``\\r`` line endings plus multiline ``data:`` joined with ``\\n``.
    Unterminated trailing data without a blank line is NOT dispatched.
    """
    dispatched: list[tuple[str, dict[str, Any]]] = []
    data_lines: list[str] = []
    expanded: list[str] = []
    for raw_line in lines:
        if isinstance(raw_line, (bytes, bytearray)):
            chunk = raw_line.decode("utf-8", errors="replace")
        else:
            chunk = str(raw_line)
        # Split on CRLF, LF, or bare CR per WHATWG EventSource spec.
        parts = re.split(r"\r\n|\n|\r", chunk)
        if chunk.endswith(("\r\n", "\n", "\r")):
            parts = parts[:-1]
        expanded.extend(parts)
    for s in expanded:
        if s == "":
            if data_lines:
                payload = "\n".join(data_lines)
                data_lines.clear()
                try:
                    ev = json.loads(payload)
                except (json.JSONDecodeError, ValueError):
                    continue
                if isinstance(ev, dict) and isinstance(ev.get("type"), str) and ev["type"]:
                    dispatched.append((payload, ev))
            continue
        if s.startswith(":"):
            continue
        if s.startswith("data:"):
            val = s[5:]
            if val.startswith(" "):
                val = val[1:]
            data_lines.append(val)
    return dispatched


def _validate_message_records(
    resp_body: Any,
    spec: dict[str, Any],
    ctx_vars: dict[str, str],
) -> bool:
    """Validate structured /api/session/{id}/message JSON array records, turn ordering, and fork boundaries."""
    if not isinstance(resp_body, dict):
        return False
    data = resp_body.get("data")
    if not isinstance(data, list):
        return False
    seen_ids: set[str] = set()
    turns: list[tuple[int | float, int, str, str, list[dict[str, Any]]]] = []
    all_texts: list[str] = []
    raw_records: list[dict[str, Any]] = []
    for idx, rec in enumerate(data):
        if not isinstance(rec, dict):
            return False
        raw_records.append(rec)
        rid = rec.get("id")
        rtype = rec.get("type")
        if not isinstance(rid, str) or not rid.strip() or rid in seen_ids:
            return False
        if not isinstance(rtype, str) or not rtype.strip():
            return False
        seen_ids.add(rid)
        created: int | float = 0
        t_obj = rec.get("time")
        if isinstance(t_obj, dict) and isinstance(t_obj.get("created"), (int, float)) and not isinstance(t_obj.get("created"), bool):
            created = t_obj["created"]
        if rtype == "user":
            utxt = rec.get("text")
            if isinstance(utxt, str):
                txt = utxt
            elif isinstance(rec.get("content"), list):
                txt = "".join(
                    str(p.get("text", ""))
                    for p in rec["content"]
                    if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
                )
            else:
                return False
            turns.append((created, idx, "user", txt, []))
            all_texts.append(txt)
        elif rtype == "assistant":
            content = rec.get("content")
            if not isinstance(content, list) or not content:
                return False
            parts_txt: list[str] = []
            typed_blobs: list[str] = []
            rec_tools: list[dict[str, Any]] = []
            has_substantive = False
            for p in content:
                if not isinstance(p, dict):
                    return False
                ptype = p.get("type")
                if not isinstance(ptype, str) or not ptype.strip():
                    return False
                if ptype == "text":
                    ptxt = p.get("text")
                    if not isinstance(ptxt, str):
                        return False
                    parts_txt.append(ptxt)
                    typed_blobs.append(ptxt)
                    if ptxt.strip():
                        has_substantive = True
                else:
                    if any(k != "type" and v not in (None, "", [], {}) for k, v in p.items()):
                        has_substantive = True
                    if ptype in ("tool", "tool_use", "tool-use", "tool_call", "tool-call", "tool_result", "tool-result"):
                        rec_tools.append(p)
                    typed_blobs.append(json.dumps(p, sort_keys=True))
            if not has_substantive:
                return False
            txt = "".join(parts_txt)
            turns.append((created, idx, "assistant", txt, rec_tools))
            all_texts.append(txt)
            all_texts.extend(typed_blobs)
        else:
            if isinstance(rec.get("text"), str):
                all_texts.append(rec["text"])
            if isinstance(rec.get("content"), list):
                for p in rec["content"]:
                    if isinstance(p, dict):
                        if p.get("type") == "text" and isinstance(p.get("text"), str):
                            all_texts.append(p["text"])
                        elif isinstance(p.get("type"), str) and p["type"].strip():
                            all_texts.append(json.dumps(p, sort_keys=True))
    if len(turns) < int(spec.get("min_turns", 2)):
        return False
    # OpenCode returns messages newest-first (desc); normalize to chronological order.
    if len(turns) >= 2:
        try:
            if all(t[0] > 0 for t in turns) and turns[0][0] > turns[-1][0]:
                turns = list(reversed(turns))
            elif turns[0][2] == "assistant" and turns[-1][2] == "user":
                turns = list(reversed(turns))
        except (OverflowError, TypeError):
            return False
    ordered_want = spec.get("ordered_turns") or []
    pos = 0
    for want in ordered_want:
        wtype = str(want.get("type", ""))
        wsubs: list[str] = []
        if "contains" in want and want["contains"] is not None:
            wsubs.append(_sub_vars(str(want["contains"]), ctx_vars))
        for extra_c in want.get("contains_all") or []:
            wsubs.append(_sub_vars(str(extra_c), ctx_vars))
        matched = False
        while pos < len(turns):
            _, _, rtype, rtxt, _ = turns[pos]
            pos += 1
            if rtype == wtype and all(ws in rtxt for ws in wsubs):
                matched = True
                break
        if not matched:
            return False

    _NON_RESULT_KEYS = frozenset(
        {"metadata", "title", "input", "rawInput", "arguments", "type", "id", "callID", "toolCallId", "status", "time", "state"}
    )

    def _extract_tool_result_text(tp: dict[str, Any]) -> str:
        """Extract substantive tool result text strictly from output/content fields (never empty containers, input, title, or metadata)."""
        chunks: list[str] = []

        def _collect_val(val: Any) -> None:
            if isinstance(val, str):
                if val.strip():
                    chunks.append(val)
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                chunks.append(str(val))
            elif isinstance(val, list):
                part_texts: list[str] = []
                for item in val:
                    if isinstance(item, str):
                        if item.strip():
                            part_texts.append(item)
                    elif isinstance(item, dict):
                        if isinstance(item.get("text"), str):
                            if item["text"].strip():
                                part_texts.append(item["text"])
                        elif item.get("type") == "content" and "content" in item:
                            _collect_val(item["content"])
                        else:
                            filtered = {k: v for k, v in item.items() if k not in _NON_RESULT_KEYS and v not in (None, "", [], {})}
                            if filtered:
                                chunks.append(json.dumps(filtered, sort_keys=True))
                if part_texts:
                    chunks.append("".join(part_texts))
            elif isinstance(val, dict):
                if isinstance(val.get("text"), str) and val["text"].strip():
                    chunks.append(val["text"])
                elif isinstance(val.get("output"), str) and val["output"].strip():
                    chunks.append(val["output"])
                elif "content" in val and val["content"] not in (None, "", [], {}):
                    _collect_val(val["content"])
                else:
                    filtered = {k: v for k, v in val.items() if k not in _NON_RESULT_KEYS and v not in (None, "", [], {})}
                    if filtered:
                        chunks.append(json.dumps(filtered, sort_keys=True))

        state_obj = tp.get("state")
        if isinstance(state_obj, dict):
            for rk in ("content", "output", "result"):
                if rk in state_obj and state_obj[rk] is not None:
                    _collect_val(state_obj[rk])
        for rk in ("output", "result"):
            if rk in tp and tp[rk] is not None:
                _collect_val(tp[rk])
        if tp.get("type") in ("tool_result", "tool-result") and tp.get("content") is not None:
            _collect_val(tp["content"])
        return "\n".join(c for c in chunks if c.strip())

    # Flatten tool parts in chronological turn order and match required_tools 1-to-1 respecting turn order
    chrono_tools: list[tuple[int, int, dict[str, Any]]] = []
    for t_idx, (_, _, _, _, rec_tools) in enumerate(turns):
        for p_idx, tp in enumerate(rec_tools):
            chrono_tools.append((t_idx, p_idx, tp))
    used_tool_slots: set[tuple[int, int]] = set()
    prev_turn_idx = -1
    for tspec in spec.get("required_tools") or []:
        want_name = _sub_vars(str(tspec.get("name_contains", "")), ctx_vars)
        want_status = _sub_vars(str(tspec.get("status", "")), ctx_vars)
        want_out = _sub_vars(str(tspec.get("output_contains", "")), ctx_vars)
        want_nonempty = bool(tspec.get("nonempty_output"))
        after_user = _sub_vars(str(tspec.get("after_user", "")), ctx_vars)
        until_assistant = _sub_vars(str(tspec.get("until_assistant", "")), ctx_vars)
        min_turn_bound = prev_turn_idx
        max_turn_bound = len(turns) - 1
        if after_user or until_assistant:
            u_idx = -1
            if after_user:
                for ti, (_, _, rtype, rtxt, _) in enumerate(turns):
                    if rtype == "user" and after_user in rtxt:
                        u_idx = ti
                        break
                if u_idx < 0:
                    return False
                min_turn_bound = max(min_turn_bound, u_idx + 1)
            if until_assistant:
                a_idx = -1
                search_start = (u_idx + 1) if u_idx >= 0 else 0
                for ti in range(search_start, len(turns)):
                    _, _, rtype, rtxt, _ = turns[ti]
                    if rtype == "user" and u_idx >= 0:
                        break
                    if rtype == "assistant" and until_assistant in rtxt:
                        a_idx = ti
                        break
                if a_idx < 0:
                    return False
                max_turn_bound = min(max_turn_bound, a_idx)
        matched_tool = False
        for t_idx, p_idx, tp in chrono_tools:
            if t_idx < min_turn_bound or t_idx > max_turn_bound or (t_idx, p_idx) in used_tool_slots:
                continue
            tname = str(tp.get("name") or tp.get("tool") or "")
            if want_name and want_name not in tname:
                continue
            state_obj = tp.get("state") if isinstance(tp.get("state"), dict) else {}
            tstatus = str(state_obj.get("status") or tp.get("status") or "")
            if want_status and tstatus != want_status:
                continue
            res_text = _extract_tool_result_text(tp)
            if want_nonempty and not res_text.strip():
                continue
            if want_out and want_out not in res_text:
                continue
            used_tool_slots.add((t_idx, p_idx))
            prev_turn_idx = t_idx
            matched_tool = True
            break
        if not matched_tool:
            return False
    for rspec in spec.get("required_records") or []:
        want_types = {str(x) for x in (rspec.get("types") or [])}
        want_sub = _sub_vars(str(rspec.get("contains", "")), ctx_vars)
        if not any(
            (not want_types or rec.get("type") in want_types)
            and (not want_sub or want_sub in json.dumps(rec, sort_keys=True))
            for rec in raw_records
        ):
            return False
    for req_t in spec.get("required_text") or []:
        rsub = _sub_vars(str(req_t), ctx_vars)
        if not any(rsub in t for t in all_texts):
            return False
    for bad in spec.get("forbidden_text") or []:
        bsub = _sub_vars(str(bad), ctx_vars)
        if any(bsub in t for t in all_texts):
            return False
    return True


def _validate_session_list_records(
    resp_body: Any,
    spec: dict[str, Any],
    ctx_vars: dict[str, str],
) -> bool:
    """Validate structured /api/session JSON list records."""
    if not isinstance(resp_body, dict):
        return False
    data = resp_body.get("data")
    if not isinstance(data, list):
        return False
    by_id: dict[str, dict[str, Any]] = {}
    for rec in data:
        if not isinstance(rec, dict):
            return False
        rid = rec.get("id")
        if not isinstance(rid, str) or not rid.strip():
            return False
        by_id[rid] = rec
    for req in spec.get("require") or []:
        want_id = _sub_vars(str(req.get("id", "")), ctx_vars)
        rec = by_id.get(want_id)
        if rec is None:
            return False
        if "title" in req and rec.get("title") != _sub_vars(str(req["title"]), ctx_vars):
            return False
        if "directory" in req:
            want_dir = _sub_vars(str(req["directory"]), ctx_vars).rstrip("/")
            loc = rec.get("location") if isinstance(rec.get("location"), dict) else {}
            got_dir = loc.get("directory") if isinstance(loc.get("directory"), str) else rec.get("directory")
            if not isinstance(got_dir, str) or got_dir.rstrip("/") != want_dir:
                return False
    return True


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
        return {(_sub_vars(k, ctx_vars) if isinstance(k, str) else k): _sub_vars(v, ctx_vars) for k, v in obj.items()}
    return obj


def _extract_path(obj: Any, dotted: str) -> Any:
    """Traverse dot-separated keys / integer list indices (including negative) in a JSON object."""
    cur = obj
    for part in dotted.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and (part.isdigit() or (part.startswith("-") and part[1:].isdigit())):
            idx = int(part)
            cur = cur[idx] if -len(cur) <= idx < len(cur) else None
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
    raw_response: bool = False,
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
            if raw_response:
                return resp.status, hdrs, raw.decode("utf-8", errors="replace")
            try:
                return resp.status, hdrs, json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                return resp.status, hdrs, raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read(MAX_OUTPUT_BYTES)
        hdrs = {k.lower(): v for k, v in exc.headers.items()}
        if raw_response:
            return exc.code, hdrs, raw.decode("utf-8", errors="replace")
        try:
            return exc.code, hdrs, json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return exc.code, hdrs, raw.decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, socket.timeout, http.client.HTTPException, UnicodeEncodeError, ValueError, OSError) as exc:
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
    """Perform a minimal RFC 6455 client WebSocket handshake, validate upgrade headers, and decode server frames."""
    import hashlib

    key = base64.b64encode(os.urandom(16)).decode("ascii")
    expected_accept = base64.b64encode(
        hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
    ).decode("ascii")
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
        if b"\r\n\r\n" not in resp:
            return f"WS_HANDSHAKE_FAILED:{resp[:120].decode(errors='replace')}"
        hdr_raw, leftover = resp.split(b"\r\n\r\n", 1)
        hdr_lines = hdr_raw.decode("latin-1").split("\r\n")
        status_line = hdr_lines[0] if hdr_lines else ""
        if not status_line.startswith("HTTP/1.1 101"):
            return f"WS_HANDSHAKE_FAILED:{status_line[:120]}"
        hdr_map: dict[str, str] = {}
        for hline in hdr_lines[1:]:
            if ":" in hline:
                hk, hv = hline.split(":", 1)
                hdr_map[hk.strip().lower()] = hv.strip()
        conn_tokens = {t.strip().lower() for t in hdr_map.get("connection", "").split(",") if t.strip()}
        if (
            hdr_map.get("upgrade", "").lower() != "websocket"
            or "upgrade" not in conn_tokens
            or hdr_map.get("sec-websocket-accept", "") != expected_accept
        ):
            return "WS_HANDSHAKE_INVALID_HEADERS"

        def _send_frame(opcode: int, payload: bytes) -> None:
            mask = os.urandom(4)
            header = bytearray([0x80 | opcode])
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

        _send_frame(0x1, send_text.encode("utf-8"))
        sock.settimeout(0.3)
        buf = bytearray(leftover)
        decoded = bytearray()
        valid_frames = 0
        deadline = time.time() + wait_sec
        closed = False
        while not closed:
            while len(buf) >= 2:
                b0, b1 = buf[0], buf[1]
                rsv = b0 & 0x70
                opcode = b0 & 0x0F
                masked = bool(b1 & 0x80)
                if rsv != 0 or masked or opcode not in (0x0, 0x1, 0x2, 0x8, 0x9, 0xA):
                    return "WS_PROTOCOL_ERROR:invalid_frame"
                plen = b1 & 0x7F
                pos = 2
                if plen == 126:
                    if len(buf) < 4:
                        break
                    plen = struct.unpack("!H", buf[2:4])[0]
                    pos = 4
                elif plen == 127:
                    if len(buf) < 10:
                        break
                    plen = struct.unpack("!Q", buf[2:10])[0]
                    pos = 10
                if len(buf) < pos + plen:
                    break
                frame_payload = bytes(buf[pos : pos + plen])
                del buf[: pos + plen]
                valid_frames += 1
                if opcode in (0x0, 0x1, 0x2):
                    decoded.extend(frame_payload)
                elif opcode == 0x9:
                    _send_frame(0xA, frame_payload)
                elif opcode == 0x8:
                    closed = True
                    break
            if closed or time.time() >= deadline:
                break
            try:
                data = sock.recv(4096)
                if not data:
                    break
                buf.extend(data)
            except TimeoutError:
                continue
        if buf or valid_frames == 0:
            return "WS_PROTOCOL_ERROR:unframed_or_truncated"
        return decoded.decode("utf-8", errors="ignore")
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

        # Gather tool call IDs already completed and concatenated message text
        seen_ids: set[str] = set()
        msg_blobs: list[str] = []
        last_user_blob = ""
        for m in req.get("messages", []) or []:
            if not isinstance(m, dict):
                continue
            if m.get("role") == "tool" and m.get("tool_call_id"):
                seen_ids.add(str(m["tool_call_id"]))
            content = m.get("content")
            cur_parts: list[str] = []
            if isinstance(content, str):
                msg_blobs.append(content)
                cur_parts.append(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict):
                        if part.get("type") == "tool_result" and part.get("tool_use_id"):
                            seen_ids.add(str(part["tool_use_id"]))
                        s_part = json.dumps(part)
                        msg_blobs.append(s_part)
                        cur_parts.append(s_part)
            if m.get("role") == "user" and cur_parts:
                last_user_blob = "\n".join(cur_parts)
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

        def _resolve_tool_suffixes(spec_obj: dict[str, Any]) -> dict[str, Any]:
            for tc in spec_obj.get("tool_calls") or []:
                if tc.get("match_tool_suffix"):
                    suf = tc.pop("match_tool_suffix")
                    matched = next((name for name in tools if name.endswith(suf)), None)
                    if matched:
                        tc["name"] = matched
            return spec_obj

        if not tools and llm_script.get("title_text") and not llm_script.get("ignore_no_tools"):
            for match_rule in llm_script.get("prompt_rules", []):
                if match_rule.get("allow_no_tools") and match_rule["contains"] in joined:
                    return _sub_vars(match_rule["response"], ctx_vars)
            return {"text": str(llm_script["title_text"])}

        # Optional one-shot HTTP error injection (e.g. 429 retry test)
        fail_first = llm_script.get("fail_first_status")
        if fail_first and retry_counts.get("fail_first", 0) < int(llm_script.get("fail_first_count", 1)):
            retry_counts["fail_first"] = retry_counts.get("fail_first", 0) + 1
            return {"http_status": int(fail_first), "retry_after": "0"}

        # Prompt-specific overrides (supports match_last_user so later turns are not shadowed by earlier history)
        for match_rule in llm_script.get("prompt_rules", []):
            if match_rule.get("require_no_tools") and tools:
                continue
            haystack = last_user_blob if match_rule.get("match_last_user") else joined
            if match_rule["contains"] in haystack:
                if match_rule.get("not_contains") and match_rule["not_contains"] in joined:
                    continue
                req_id = match_rule.get("tool_call_id")
                if req_id and req_id not in seen_ids:
                    return _resolve_tool_suffixes(_sub_vars(match_rule["before_tool"], ctx_vars))
                return _resolve_tool_suffixes(_sub_vars(match_rule["response"], ctx_vars))

        # Ordered multi-turn steps keyed by first tool_call id not yet seen
        for step in llm_script.get("steps", []):
            step_tcs = step.get("tool_calls") or []
            if not step_tcs:
                continue
            first_id = str(step_tcs[0]["id"])
            if first_id not in seen_ids:
                return _resolve_tool_suffixes(_sub_vars(step, ctx_vars))

        return _sub_vars({"text": llm_script.get("final_text", "DONE_OK")}, ctx_vars)

    return script_fn


def _seed_workspace(
    work_root: Path,
    case: dict[str, Any],
    llm_port: int | None,
    http_mcp_port: int | None,
    uid: int | None,
    *,
    gate_dir: Path | None = None,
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
    if case.get("enable_stdio_mcp") or case.get("stage_stdio_mcp"):
        write_stdio_mcp_script(mcp_path)

    ctx_vars = {
        "WORK": str(proj),
        "HOME": str(home),
        "LLM_PORT": str(llm_port or 0),
        "HTTP_MCP_PORT": str(http_mcp_port or 0),
        "HTTP_MCP_URL": f"http://127.0.0.1:{http_mcp_port}/mcp" if http_mcp_port else "",
        "STDIO_MCP": str(mcp_path),
        "GATE_FILE": str((gate_dir or work_root) / "stream.gate"),
    }

    # Seed project files with deterministic distinct mtimes so mtime-sorted tools (e.g. glob/grep) are stable across runs
    files = case.get("files") or {"README.md": "# Probe\n"}
    base_mtime = 1700000000
    for fidx, (rel, content) in enumerate(sorted(files.items())):
        p = proj / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_sub_vars(content, ctx_vars), encoding="utf-8")
        ts = base_mtime + fidx * 10
        try:
            os.utime(p, (ts, ts))
        except OSError:
            pass

    # Seed project opencode.json before git commit when commit_config=True (e.g. git worktree cases)
    cfg = _build_default_config(case, llm_port, http_mcp_port, mcp_path)
    if cfg is not None and case.get("commit_config"):
        cfg_name = str(case.get("config_filename", "opencode.json"))
        cfg_path = proj / cfg_name
        if isinstance(cfg, str):
            cfg_path.write_text(_sub_vars(cfg, ctx_vars), encoding="utf-8")
        else:
            cfg_path.write_text(json.dumps(_sub_vars(cfg, ctx_vars), indent=2), encoding="utf-8")

    # Optional git repo init
    if case.get("git_init", True):
        subprocess.run(["git", "init", "-q"], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        subprocess.run(["git", "add", "."], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        subprocess.run(["git", "commit", "-qm", "initial commit"], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        for extra_br in case.get("git_extra_branches") or []:
            subprocess.run(["git", "branch", str(extra_br)], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)
        if case.get("git_checkout_branch"):
            subprocess.run(["git", "checkout", "-q", str(case["git_checkout_branch"])], cwd=proj, env=env, stdin=subprocess.DEVNULL, check=True)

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

    # Seed project opencode.json (or opencode.jsonc) if not already committed above
    if cfg is not None and not case.get("commit_config"):
        cfg_name = str(case.get("config_filename", "opencode.json"))
        cfg_path = proj / cfg_name
        if isinstance(cfg, str):
            cfg_path.write_text(_sub_vars(cfg, ctx_vars), encoding="utf-8")
        else:
            cfg_path.write_text(json.dumps(_sub_vars(cfg, ctx_vars), indent=2), encoding="utf-8")

    if case.get("unset_password"):
        (work_root / "home_pw2").mkdir(parents=True, exist_ok=True)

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
        if case.get("enable_http_mcp"):
            mcp_servers["remote_calc"] = {
                "type": "remote",
                "url": f"http://127.0.0.1:{http_mcp_port}/mcp",
                "codemode": False,
            }
        if case.get("enable_sse_mcp"):
            mcp_servers["sse_calc"] = {
                "type": "remote",
                "url": f"http://127.0.0.1:{http_mcp_port}/mcp-sse",
                "codemode": False,
            }
    if mcp_servers:
        cfg["mcp"] = {"servers": mcp_servers}

    for k, v in (case.get("config_overrides") or {}).items():
        cfg[k] = v
    return cfg


def _mask_file_exact(content: str, work_dir: str, home_dir: str) -> str:
    """Substitute volatile workspace/home paths while preserving exact indentation and trailing newlines."""
    res = content
    if work_dir:
        res = res.replace(work_dir, "/WORK")
    if home_dir:
        res = res.replace(home_dir, "/HOME")
    return res


def _popen_kwargs(uid: int | None, cwd: Path, env: dict[str, str]) -> dict[str, Any]:
    kw: dict[str, Any] = {"cwd": str(cwd), "env": env}
    if uid is not None:
        kw["user"] = uid
        kw["group"] = uid
        kw["extra_groups"] = []
    return kw


def _wait_server(base_url: str, password: str | None, timeout: float = 20.0) -> bool:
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

    priv_root = Path(tempfile.mkdtemp(prefix="oc_priv_"))
    try:
        if case.get("llm_script") is not None:
            llm = MultiProtocolMockServer(lambda turn, p, req: _make_script_fn(case["llm_script"], ctx_holder)(turn, p, req))
            # Build stateful callback once per case so retry counters persist across turns
            cb = _make_script_fn(case["llm_script"], ctx_holder)
            llm.script_fn = cb
        if case.get("enable_http_mcp") or case.get("enable_sse_mcp") or case.get("stage_http_mcp"):
            http_mcp = HttpMcpServer()

        home, proj, env, ctx_vars = _seed_workspace(
            work_root,
            case,
            llm.port if llm else None,
            http_mcp.port if http_mcp else None,
            uid,
            gate_dir=priv_root,
        )
        if case.get("check_sqlite_restore"):
            pristine_proj = priv_root / "pristine_proj"
            if pristine_proj.exists():
                shutil.rmtree(pristine_proj)
            shutil.copytree(proj, pristine_proj, symlinks=True)
            ctx_vars["_PRISTINE_PROJ"] = str(pristine_proj)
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
                components, timed_out = _run_server_api_case(case, binary_cmd, proj, home, env, ctx_vars, llm, uid, timeout)
            elif kind == "acp":
                components, timed_out = _run_acp_case(case, binary_cmd, proj, home, env, ctx_vars, llm, uid, timeout)
            elif kind == "tui_pty":
                components, timed_out = _run_tui_pty_case(case, binary_cmd, proj, home, env, ctx_vars, llm, uid, timeout)
            elif kind == "webui_playwright":
                components, timed_out = _run_webui_case(case, binary_cmd, proj, home, env, ctx_vars, llm, uid, timeout)
            elif kind == "service_lifecycle":
                components, timed_out = _run_service_case(case, binary_cmd, proj, home, env, ctx_vars, llm, uid, timeout)
            elif kind == "tui_default_entry":
                components, timed_out = _run_tui_default_entry_case(case, binary_cmd, proj, home, env, ctx_vars, llm, uid, timeout)
            elif kind == "auth_login_pty":
                components, timed_out = _run_auth_login_pty_case(case, binary_cmd, proj, home, env, ctx_vars, uid, timeout)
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
        shutil.rmtree(priv_root, ignore_errors=True)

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
            timeout=timeout,
            check=False,
            **_popen_kwargs(uid, proj, env),
        )
    except subprocess.TimeoutExpired:
        return {"rc": {"kind": "exact", "value": -1}}, True

    stdout_str, stdout_utf8 = _decode_strict_utf8(r.stdout[:MAX_OUTPUT_BYTES])
    stderr_str, stderr_utf8 = _decode_strict_utf8(r.stderr[:MAX_OUTPUT_BYTES])
    utf8_ok = stdout_utf8 and stderr_utf8
    bin_str = binary_cmd[-1]
    tmp_dir = env["TMPDIR"]
    out: dict[str, Any] = {
        "rc": {"kind": "exact", "value": r.returncode if utf8_ok else -2},
    }
    if case.get("check_stdout", True):
        out["stdout"] = {"kind": "text", "value": mask_text(stdout_str, work_dir=str(proj), home_dir=str(home), tmp_dir=tmp_dir, bin_path=bin_str)}
    if case.get("check_stderr", True):
        out["stderr"] = {"kind": "text", "value": mask_text(stderr_str, work_dir=str(proj), home_dir=str(home), tmp_dir=tmp_dir, bin_path=bin_str)}
    if case.get("stdout_contains"):
        for idx, needle in enumerate(case["stdout_contains"]):
            out[f"stdout_has_{idx}"] = {"kind": "exact", "value": stdout_utf8 and (needle in stdout_str)}
    if case.get("stderr_contains"):
        for idx, needle in enumerate(case["stderr_contains"]):
            out[f"stderr_has_{idx}"] = {"kind": "exact", "value": stderr_utf8 and (needle in stderr_str)}
    if case.get("stdout_json"):
        try:
            parsed = json.loads(stdout_str) if stdout_utf8 else None
            if not stdout_utf8:
                raise json.JSONDecodeError("invalid utf8", "", 0)
            out["stdout_json"] = {"kind": "json", "value": normalize_json(parsed, work_dir=str(proj), home_dir=str(home), tmp_dir=tmp_dir)}
        except json.JSONDecodeError:
            out["stdout_json"] = {"kind": "exact", "value": "INVALID_JSON"}
    return out, False


def _validate_cli_session_list(
    raw_stdout: str,
    *,
    expected_len: int | None = None,
    distinct: bool = False,
) -> tuple[bool, list[str]]:
    """Validate JSON array returned by `opencode session list --format json` with typed metadata."""
    try:
        parsed = json.loads(raw_stdout)
    except (json.JSONDecodeError, ValueError):
        return False, []
    if not isinstance(parsed, list):
        return False, []
    if expected_len is not None and len(parsed) != expected_len:
        return False, []
    sids: list[str] = []
    for item in parsed:
        if not isinstance(item, dict):
            return False, []
        sid = item.get("id")
        if not _is_opaque_id(sid):
            return False, []
        has_title = isinstance(item.get("title"), str)
        has_proj_or_dir = (
            (isinstance(item.get("directory"), str) and bool(item["directory"].strip()))
            or (isinstance(item.get("projectId"), str) and bool(item["projectId"].strip()))
            or (isinstance(item.get("projectID"), str) and bool(item["projectID"].strip()))
        )
        has_time = (
            (isinstance(item.get("created"), (int, float)) and not isinstance(item.get("created"), bool))
            or (isinstance(item.get("updated"), (int, float)) and not isinstance(item.get("updated"), bool))
            or isinstance(item.get("time"), dict)
        )
        if not (has_title and has_proj_or_dir and has_time):
            return False, []
        sids.append(sid.strip())
    if len(set(sids)) != len(sids):
        return False, []
    return True, sids


def _validate_cli_session_export(
    raw_stdout: str,
    *,
    expected_sid: str = "",
    required: list[str] | None = None,
    ordered_turns: list[tuple[str, str]] | None = None,
    forbidden: list[str] | None = None,
) -> bool:
    """Validate JSON object returned by `opencode session export <id>` with typed speaker turns."""
    try:
        doc = json.loads(raw_stdout)
    except (json.JSONDecodeError, ValueError):
        return False
    if not isinstance(doc, dict):
        return False
    info = doc.get("info")
    msgs = doc.get("messages")
    if not isinstance(info, dict) or not isinstance(msgs, list) or not msgs:
        return False
    info_id = info.get("id")
    if not _is_opaque_id(info_id):
        return False
    if expected_sid and info_id.strip() != expected_sid.strip():
        return False
    # Reuse strict message record validator: requires unique IDs, speaker types, and rejects untyped blobs.
    if not _validate_message_records(
        {"data": msgs},
        {"min_turns": 2, "forbidden_text": [str(x) for x in (forbidden or []) if x]},
        {},
    ):
        return False
    # Extract chronologically ordered speaker-attributed turns (user & assistant) and verify sequence.
    turns: list[tuple[int | float, int, str, str]] = []
    for idx, rec in enumerate(msgs):
        rtype = rec.get("type")
        if rtype not in ("user", "assistant"):
            continue
        created: int | float = 0
        t_obj = rec.get("time")
        if isinstance(t_obj, dict) and isinstance(t_obj.get("created"), (int, float)) and not isinstance(t_obj.get("created"), bool):
            created = t_obj["created"]
        if rtype == "user":
            if isinstance(rec.get("text"), str):
                txt = rec["text"]
            else:
                txt = "".join(
                    str(p.get("text", ""))
                    for p in rec.get("content", [])
                    if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
                )
        else:
            txt = "".join(
                str(p.get("text", ""))
                for p in rec.get("content", [])
                if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
            )
        turns.append((created, idx, rtype, txt))
    if not any(t[2] == "user" for t in turns) or not any(t[2] == "assistant" for t in turns):
        return False
    if all(t[0] > 0 for t in turns):
        turns.sort(key=lambda t: (t[0], t[1]))
    if ordered_turns:
        pos = 0
        for want_speaker, want_text in ordered_turns:
            if not want_text:
                continue
            found = -1
            for ti in range(pos, len(turns)):
                if turns[ti][2] == want_speaker and str(want_text) in turns[ti][3]:
                    found = ti
                    break
            if found < 0:
                return False
            pos = found + 1
    elif required:
        pos = 0
        for nd in required:
            if not nd:
                continue
            s_nd = str(nd)
            found = -1
            for ti in range(pos, len(turns)):
                if s_nd in turns[ti][3]:
                    found = ti
                    break
            if found < 0:
                return False
            pos = found + 1
    return True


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
        req_start = len(llm.requests) if llm is not None else 0
        try:
            r = subprocess.run(
                binary_cmd + args,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
                **_popen_kwargs(uid, proj, env),
            )
        except subprocess.TimeoutExpired:
            out[f"run{ridx}_rc"] = {"kind": "exact", "value": -1}
            return out, True

        stdout_str, stdout_utf8 = _decode_strict_utf8(r.stdout[:MAX_OUTPUT_BYTES])
        stderr_str, stderr_utf8 = _decode_strict_utf8(r.stderr[:MAX_OUTPUT_BYTES])
        utf8_ok = stdout_utf8 and stderr_utf8
        out[f"run{ridx}_rc"] = {"kind": "exact", "value": r.returncode if utf8_ok else -2}
        check_streams = bool(inv.get("check_default_streams")) or (
            not inv.get("skip_default_streams")
            and not inv.get("parse_json_events")
            and inv.get("check_json_len") is None
            and any(a == "run" for a in args[:3])
        )
        if check_streams:
            norm_out = "\n".join(
                ln.rstrip()
                for ln in _strip_ansi(
                    mask_text(stdout_str if stdout_utf8 else "", work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
                ).splitlines()
            ).strip()
            norm_err = "\n".join(
                ln.rstrip()
                for ln in _strip_ansi(
                    mask_text(stderr_str if stderr_utf8 else "", work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
                ).splitlines()
            ).strip()
            norm_err = _canonicalize_parallel_stderr(norm_err)
            out[f"run{ridx}_default_stdout"] = {"kind": "text", "value": norm_out}
            out[f"run{ridx}_default_stderr"] = {"kind": "text", "value": norm_err}
        if inv.get("check_nonempty_stdout"):
            out[f"run{ridx}_stdout_nonempty"] = {"kind": "exact", "value": stdout_utf8 and len(stdout_str.strip()) > 0}
        if inv.get("check_json_len") is not None:
            list_ok, sids = _validate_cli_session_list(
                stdout_str if stdout_utf8 else "",
                expected_len=int(inv["check_json_len"]),
                distinct=bool(inv.get("check_distinct_session_ids")),
            )
            if list_ok and inv.get("check_distinct_session_ids") and isinstance(inv.get("check_fork_exports"), dict):
                fe = inv["check_fork_exports"]
                inherited = [str(x) for x in fe.get("inherited", [])]
                fork_only = str(fe.get("fork_only", ""))
                inherited_turns = [
                    (str(t[0]), str(t[1]))
                    for t in (fe.get("inherited_turns") or [])
                    if isinstance(t, (list, tuple)) and len(t) == 2
                ]
                fork_only_turns = [
                    (str(t[0]), str(t[1]))
                    for t in (fe.get("fork_only_turns") or [])
                    if isinstance(t, (list, tuple)) and len(t) == 2
                ]
                fork_forbidden = [fork_only] + [t[1] for t in fork_only_turns if t[1] != fork_only]
                with_fork = 0
                without_fork = 0
                for sid in sids:
                    try:
                        ex = subprocess.run(
                            binary_cmd + ["session", "--standalone", "export", sid],
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            timeout=20.0,
                            check=False,
                            **_popen_kwargs(uid, proj, env),
                        )
                        ex_txt, ex_u8 = _decode_strict_utf8(ex.stdout[:MAX_OUTPUT_BYTES])
                    except subprocess.TimeoutExpired:
                        ex = None
                        ex_txt, ex_u8 = "", False
                    if ex is not None and ex.returncode == 0 and ex_u8:
                        if fork_only and _validate_cli_session_export(
                            ex_txt,
                            expected_sid=sid,
                            required=None if inherited_turns else (inherited + [fork_only]),
                            ordered_turns=(inherited_turns + fork_only_turns) if inherited_turns else None,
                        ):
                            with_fork += 1
                        elif fork_only and _validate_cli_session_export(
                            ex_txt,
                            expected_sid=sid,
                            required=None if inherited_turns else inherited,
                            ordered_turns=inherited_turns or None,
                            forbidden=[x for x in fork_forbidden if x],
                        ):
                            without_fork += 1
                out[f"run{ridx}_fork_isolation_ok"] = {
                    "kind": "exact",
                    "value": with_fork == 1 and without_fork == 1,
                }
            out[f"run{ridx}_json_len"] = {"kind": "exact", "value": list_ok}
            if inv.get("check_session_ids_contain"):
                sid_set = set(sids) if list_ok else set()
                for cidx, want_tpl in enumerate(inv["check_session_ids_contain"]):
                    want_id = _sub_vars(str(want_tpl), ctx_vars)
                    out[f"run{ridx}_sid_has_{cidx}"] = {
                        "kind": "exact",
                        "value": list_ok and bool(want_id) and "${" not in want_id and want_id in sid_set,
                    }
            if inv.get("check_session_ids_absent"):
                sid_set = set(sids) if list_ok else set()
                for cidx, bad_tpl in enumerate(inv["check_session_ids_absent"]):
                    bad_id = _sub_vars(str(bad_tpl), ctx_vars)
                    out[f"run{ridx}_sid_absent_{cidx}"] = {
                        "kind": "exact",
                        "value": list_ok and bool(bad_id) and "${" not in bad_id and bad_id not in sid_set,
                    }
        if llm is not None and inv.get("llm_req_ordered_turns"):
            exp_turns = [
                (str(t[0]), _sub_vars(str(t[1]), ctx_vars))
                for t in inv["llm_req_ordered_turns"]
                if isinstance(t, (list, tuple)) and len(t) == 2
            ]
            out[f"run{ridx}_llm_ordered_turns_ok"] = {
                "kind": "exact",
                "value": _check_ordered_llm_turns(llm.requests[req_start:], exp_turns),
            }
        if llm is not None and inv.get("llm_req_contains"):
            inv_gen_turns = [
                t
                for rq in llm.requests[req_start:]
                for t in (_extract_llm_generation_messages(rq) or [])
            ]
            inv_req_text = "\n".join(txt for _, txt in inv_gen_turns)
            for lidx, needle in enumerate(inv["llm_req_contains"]):
                out[f"run{ridx}_llm_has_{lidx}"] = {"kind": "exact", "value": str(needle) in inv_req_text}
        if inv.get("parse_json_events"):
            ev_types: list[str] = []
            ev_objs: list[dict[str, Any]] = []
            all_lines_json = stdout_utf8
            for raw_line in stdout_str.splitlines() if stdout_utf8 else []:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    all_lines_json = False
                    continue
                if isinstance(ev, dict) and isinstance(ev.get("type"), str) and isinstance(ev.get("part"), dict):
                    ev_types.append(ev["type"])
                    ev_objs.append(ev)
                else:
                    all_lines_json = False
            step_pairs = 0
            in_step = False
            steps_balanced = True
            envelope_valid = len(ev_objs) >= 3
            seen_sids: set[str] = set()
            seen_part_ids: set[str] = set()
            cur_step_mid: str | None = None
            step_finish_reasons: list[str] = []
            step_tokens_seq: list[dict[str, Any]] = []
            step_event_seq: list[list[str]] = []
            cur_step_events: list[str] = []
            step_tokens_ok = True
            completed_tools: list[dict[str, Any]] = []
            tool_outputs: list[str] = []
            reasoning_chunks: list[str] = []
            text_chunks: list[str] = []

            def _canonicalize_step_events(ev_seq: list[str]) -> list[str]:
                out_seq: list[str] = []
                tool_run: list[str] = []
                for item in ev_seq:
                    if item.startswith("tool_use:"):
                        tool_run.append(item)
                    else:
                        if tool_run:
                            out_seq.extend(sorted(tool_run))
                            tool_run = []
                        out_seq.append(item)
                if tool_run:
                    out_seq.extend(sorted(tool_run))
                return out_seq
            for ev in ev_objs:
                etype = ev["type"]
                part = ev["part"]
                ts = ev.get("timestamp")
                esid = ev.get("sessionID")
                psid = part.get("sessionID")
                pmid = part.get("messageID")
                ptype = part.get("type")
                pid = part.get("id")
                want_ptype = _EVENT_PART_TYPES.get(etype)
                ptype_ok = (
                    want_ptype is not None
                    and isinstance(ptype, str)
                    and ptype == want_ptype
                )
                pid_ok = isinstance(pid, str) and bool(pid.strip()) and pid not in seen_part_ids
                if isinstance(pid, str) and pid.strip():
                    seen_part_ids.add(pid)
                if not (
                    isinstance(ts, (int, float))
                    and not isinstance(ts, bool)
                    and ts > 0
                    and _is_opaque_id(esid)
                    and psid == esid
                    and _is_opaque_id(pmid)
                    and ptype_ok
                    and pid_ok
                ):
                    envelope_valid = False
                else:
                    seen_sids.add(esid)
                if etype == "step_start":
                    if in_step:
                        steps_balanced = False
                    in_step = True
                    cur_step_mid = pmid if isinstance(pmid, str) else None
                    cur_step_events = []
                elif etype == "step_finish":
                    if not in_step or (cur_step_mid and pmid != cur_step_mid):
                        steps_balanced = False
                    else:
                        step_pairs += 1
                        in_step = False
                        step_event_seq.append(_canonicalize_step_events(cur_step_events))
                        cur_step_events = []
                    cur_step_mid = None
                    reason = part.get("reason")
                    if isinstance(reason, str) and reason.strip():
                        step_finish_reasons.append(reason)
                    else:
                        envelope_valid = False
                    toks = part.get("tokens")
                    if not (
                        isinstance(toks, dict)
                        and isinstance(toks.get("input"), (int, float))
                        and not isinstance(toks.get("input"), bool)
                        and toks["input"] > 0
                        and isinstance(toks.get("output"), (int, float))
                        and not isinstance(toks.get("output"), bool)
                        and toks["output"] > 0
                    ):
                        step_tokens_ok = False
                    else:
                        step_tokens_seq.append({"input": toks["input"], "output": toks["output"]})
                elif etype == "reasoning":
                    if not in_step or (cur_step_mid and pmid != cur_step_mid):
                        steps_balanced = False
                    rtxt = part.get("text")
                    if isinstance(rtxt, str) and rtxt.strip():
                        reasoning_chunks.append(rtxt)
                        if not cur_step_events or cur_step_events[-1] != "reasoning":
                            cur_step_events.append("reasoning")
                elif etype == "text":
                    if not in_step or (cur_step_mid and pmid != cur_step_mid):
                        steps_balanced = False
                    ttxt = part.get("text")
                    if isinstance(ttxt, str) and ttxt.strip():
                        text_chunks.append(ttxt)
                        if not cur_step_events or cur_step_events[-1] != "text":
                            cur_step_events.append("text")
                elif etype == "tool_use":
                    if not in_step or (cur_step_mid and pmid != cur_step_mid):
                        steps_balanced = False
                    tname = part.get("tool")
                    st = part.get("state") if isinstance(part.get("state"), dict) else {}
                    tstatus = st.get("status")
                    tinp = st.get("input")
                    tout = st.get("output")
                    inp_norm = (
                        normalize_json(tinp, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
                        if isinstance(tinp, (dict, list))
                        else None
                    )
                    out_masked = (
                        mask_text(tout, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
                        if isinstance(tout, str)
                        else ""
                    )
                    tname_s = tname if isinstance(tname, str) else ""
                    cur_step_events.append(f"tool_use:{tname_s}")
                    completed_tools.append({
                        "tool": tname_s,
                        "status": tstatus if isinstance(tstatus, str) else "",
                        "input": inp_norm,
                        "has_output": bool(out_masked.strip()),
                    })
                    tool_outputs.append(out_masked)
            if in_step or len(seen_sids) != 1:
                steps_balanced = False
                if len(seen_sids) != 1:
                    envelope_valid = False
            has_structured_tool = any(t["tool"] and t["status"] == "completed" and t["has_output"] for t in completed_tools)
            coalesced_reasoning = mask_text("".join(reasoning_chunks), work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
            coalesced_text = mask_text("".join(text_chunks), work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
            out[f"run{ridx}_all_lines_json"] = {"kind": "exact", "value": all_lines_json and len(ev_objs) >= 3}
            out[f"run{ridx}_envelope_valid"] = {"kind": "exact", "value": envelope_valid}
            out[f"run{ridx}_event_types"] = {"kind": "set_superset", "value": sorted(set(ev_types))}
            out[f"run{ridx}_event_count_ge3"] = {"kind": "exact", "value": len(ev_objs) >= 3}
            out[f"run{ridx}_step_pairs"] = {"kind": "exact", "value": step_pairs}
            out[f"run{ridx}_steps_balanced"] = {"kind": "exact", "value": steps_balanced and step_pairs >= 1}
            out[f"run{ridx}_step_finish_reasons"] = {"kind": "json", "value": step_finish_reasons}
            out[f"run{ridx}_step_event_seq"] = {"kind": "json", "value": step_event_seq}
            out[f"run{ridx}_step_tokens_ok"] = {"kind": "exact", "value": step_tokens_ok and step_pairs >= 1}
            out[f"run{ridx}_step_tokens_seq"] = {"kind": "json", "value": step_tokens_seq}
            out[f"run{ridx}_structured_tool"] = {"kind": "exact", "value": has_structured_tool}
            out[f"run{ridx}_structured_text"] = {"kind": "exact", "value": bool(coalesced_text.strip())}
            out[f"run{ridx}_tools_seq"] = {"kind": "json", "value": completed_tools}
            for ti, to in enumerate(tool_outputs):
                out[f"run{ridx}_tool_out_{ti}"] = {"kind": "text", "value": to}
            if coalesced_reasoning.strip() or "reasoning" in ev_types:
                out[f"run{ridx}_reasoning_text"] = {"kind": "text", "value": coalesced_reasoning}
            out[f"run{ridx}_final_text"] = {"kind": "text", "value": coalesced_text}
            start_idx = next((i for i, t in enumerate(ev_types) if "start" in t), -1)
            finish_idx = max((i for i, t in enumerate(ev_types) if "finish" in t), default=-1)
            out[f"run{ridx}_event_order_ok"] = {"kind": "exact", "value": start_idx >= 0 and finish_idx > start_idx}
            structured_blobs = "\n".join(
                [
                    coalesced_text,
                    coalesced_reasoning,
                    *(
                        json.dumps({
                            "text": ev["part"].get("text"),
                            "tool": ev["part"].get("tool"),
                            "state": ev["part"].get("state"),
                        })
                        for ev in ev_objs
                        if ev["type"] in ("text", "tool_use")
                    ),
                ]
            )
            if inv.get("json_event_contains"):
                for eidx, needle in enumerate(inv["json_event_contains"]):
                    out[f"run{ridx}_ev_has_{eidx}"] = {"kind": "exact", "value": needle in structured_blobs}
        if inv.get("stdout_contains"):
            for idx, needle in enumerate(inv["stdout_contains"]):
                sub_nd = _sub_vars(str(needle), ctx_vars)
                out[f"run{ridx}_has_{idx}"] = {"kind": "exact", "value": stdout_utf8 and (sub_nd in stdout_str)}
            if not inv.get("parse_json_events"):
                raw_wire_markers = ("data: {", '"candidates"', '"content_block_delta"', '"choices"')
                out[f"run{ridx}_decoded_stdout_ok"] = {
                    "kind": "exact",
                    "value": stdout_utf8 and bool(stdout_str.strip()) and not any(m in stdout_str for m in raw_wire_markers),
                }
        if inv.get("stdout_not_contains"):
            inv_new_llm = llm is not None and len(llm.requests) > req_start
            inv_matched_required = bool(inv.get("stdout_contains")) and all(
                bool(out.get(f"run{ridx}_has_{i}", {}).get("value"))
                for i in range(len(inv["stdout_contains"]))
            )
            inv_had_positive = (
                inv_new_llm
                or inv_matched_required
                or bool(out.get(f"run{ridx}_json_len", {}).get("value"))
                or (
                    bool(inv.get("parse_json_events"))
                    and bool(out.get(f"run{ridx}_all_lines_json", {}).get("value"))
                )
            )
            for idx, needle in enumerate(inv["stdout_not_contains"]):
                sub_nd = _sub_vars(str(needle), ctx_vars)
                out[f"run{ridx}_absent_{idx}"] = {
                    "kind": "exact",
                    "value": stdout_utf8 and inv_had_positive and (sub_nd not in stdout_str),
                }
        if inv.get("save_json_path"):
            try:
                parsed_save = json.loads(stdout_str) if stdout_utf8 else None
            except (json.JSONDecodeError, ValueError):
                parsed_save = None
            for var_name, dotted in inv["save_json_path"].items():
                val = _extract_path(parsed_save, dotted)
                val_s = str(val).strip() if isinstance(val, (str, int, float)) and not isinstance(val, bool) else ""
                ok_s = _is_opaque_id(val_s)
                out[f"run{ridx}_saved_{var_name}"] = {"kind": "exact", "value": ok_s}
                if ok_s:
                    ctx_vars[var_name] = val_s
        if "session" in args[:3] and "export" in args[:4]:
            exp_idx = args.index("export")
            exp_sid = args[exp_idx + 1] if exp_idx + 1 < len(args) and not args[exp_idx + 1].startswith("-") else ""
            req_needles = [_sub_vars(str(x), ctx_vars) for x in (inv.get("stdout_contains") or [])]
            forb_needles = [_sub_vars(str(x), ctx_vars) for x in (inv.get("stdout_not_contains") or [])]
            exp_turns = [
                (str(t[0]), _sub_vars(str(t[1]), ctx_vars))
                for t in (inv.get("export_ordered_turns") or [])
                if isinstance(t, (list, tuple)) and len(t) == 2
            ]
            out[f"run{ridx}_export_json_valid"] = {
                "kind": "exact",
                "value": stdout_utf8
                and _validate_cli_session_export(
                    stdout_str,
                    expected_sid=exp_sid,
                    required=None if exp_turns else req_needles,
                    ordered_turns=exp_turns or None,
                    forbidden=forb_needles,
                ),
            }
        if inv.get("save_stdout_to_file"):
            dest_p = home.parent / str(inv["save_stdout_to_file"])
            payload_txt = stdout_str if stdout_utf8 else ""
            if uid is not None:
                subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        (
                            "import os, pathlib, sys, tempfile; "
                            "dst = pathlib.Path(sys.argv[1]); "
                            "fd, tmp = tempfile.mkstemp(prefix='.export_tmp_', dir=str(dst.parent)); "
                            "f = os.fdopen(fd, 'w', encoding='utf-8'); "
                            "f.write(sys.stdin.read()); f.close(); "
                            "os.replace(tmp, dst)"
                        ),
                        str(dest_p),
                    ],
                    input=payload_txt,
                    text=True,
                    capture_output=True,
                    timeout=10.0,
                    **_popen_kwargs(uid, home.parent, env),
                )
            else:
                if dest_p.is_symlink():
                    dest_p.unlink()
                dest_p.write_text(payload_txt, encoding="utf-8")
            ctx_vars["EXPORT_FILE"] = str(dest_p)
            out[f"run{ridx}_saved_file_nonempty"] = {"kind": "exact", "value": stdout_utf8 and len(stdout_str.strip()) > 20}
        if inv.get("check_stats_populated"):
            spec = inv["check_stats_populated"]
            low = stdout_str.lower() if stdout_utf8 else ""
            if isinstance(spec, dict):
                def _tok_present(tok: str) -> bool:
                    t = tok.lower().strip()
                    if not t:
                        return False
                    pat = re.escape(t)
                    if t[0].isdigit():
                        pat = r"(?<![0-9,])" + pat
                    if t[-1].isdigit():
                        pat = pat + r"(?![0-9,])"
                    return bool(re.search(pat, low))
                tokens_ok = all(_tok_present(str(tok)) for tok in spec.get("contains", []))
                out[f"run{ridx}_stats_populated"] = {"kind": "exact", "value": stdout_utf8 and tokens_ok}
            else:
                has_sections = all(k in low for k in ("session", "token"))
                nums = [int(n.replace(",", "")) for n in re.findall(r"\b\d[\d,]*\b", stdout_str)] if stdout_utf8 else []
                has_nonzero = any(n >= 1 for n in nums)
                out[f"run{ridx}_stats_populated"] = {"kind": "exact", "value": stdout_utf8 and has_sections and has_nonzero}
        for rel in inv.get("check_files_after") or []:
            content_after = _read_confined_file(proj, rel)
            if content_after is not None:
                out[f"run{ridx}_file:{rel}"] = {"kind": "exact", "value": _mask_file_exact(content_after, str(proj), str(home))}
            else:
                out[f"run{ridx}_file:{rel}"] = {"kind": "exact", "value": "__MISSING__"}

    # Capture requested workspace files safely (preserving exact whitespace, indentation, and final newline)
    for rel in case.get("check_files", []):
        content = _read_confined_file(proj, rel)
        if content is not None:
            out[f"file:{rel}"] = {"kind": "exact", "value": _mask_file_exact(content, str(proj), str(home))}
        else:
            out[f"file:{rel}"] = {"kind": "exact", "value": "__MISSING__"}

    # Capture normalized tool results returned to the mock LLM (decoding provider blocks before masking & length bucketing)
    if llm is not None and case.get("check_tool_results", True):
        tool_results: dict[str, tuple[str, int]] = {}
        for req in llm.requests:
            body = req.get("body")
            if not isinstance(body, dict):
                continue
            raw_msgs = body.get("messages")
            for m in raw_msgs if isinstance(raw_msgs, list) else []:
                if isinstance(m, dict) and m.get("role") == "tool" and m.get("tool_call_id"):
                    cid = str(m["tool_call_id"])
                    dec_c, ok_c = _decode_tool_result_content(m.get("content", ""))
                    if ok_c:
                        masked_c = mask_text(dec_c, work_dir=str(proj), home_dir=str(home))
                        tool_results.setdefault(cid, (_bound_tool_result(masked_c), len(masked_c)))
                    else:
                        tool_results.setdefault(cid, ("__MALFORMED_TOOL_RESULT__", -1))
                elif isinstance(m, dict) and isinstance(m.get("content"), list):
                    for part in m["content"]:
                        if isinstance(part, dict) and part.get("type") == "tool_result" and part.get("tool_use_id"):
                            cid = str(part["tool_use_id"])
                            dec_c, ok_c = _decode_tool_result_content(part.get("content", ""))
                            if ok_c:
                                masked_c = mask_text(dec_c, work_dir=str(proj), home_dir=str(home))
                                tool_results.setdefault(cid, (_bound_tool_result(masked_c), len(masked_c)))
                            else:
                                tool_results.setdefault(cid, ("__MALFORMED_TOOL_RESULT__", -1))
            raw_input = body.get("input")
            for item in raw_input if isinstance(raw_input, list) else []:
                if isinstance(item, dict) and item.get("type") == "function_call_output" and item.get("call_id"):
                    cid = str(item["call_id"])
                    dec_c, ok_c = _decode_tool_result_content(item.get("output", ""))
                    if ok_c:
                        masked_c = mask_text(dec_c, work_dir=str(proj), home_dir=str(home))
                        tool_results.setdefault(cid, (_bound_tool_result(masked_c), len(masked_c)))
                    else:
                        tool_results.setdefault(cid, ("__MALFORMED_TOOL_RESULT__", -1))
        for cid, (txt, masked_len) in sorted(tool_results.items()):
            val_txt = _canonicalize_search_output(cid, txt) if case.get("canonicalize_search_order") else txt
            out[f"tool:{cid}"] = {"kind": "text", "value": val_txt}
            if case.get("check_tool_lengths"):
                out[f"tool:{cid}:len_bucket"] = {"kind": "exact", "value": (masked_len // 100) if masked_len >= 0 else -1}
        script_tool_names = _collect_script_tool_names(case.get("llm_script"))
        if script_tool_names:
            out["llm_tool_pairing_ok"] = {
                "kind": "exact",
                "value": _validate_llm_tool_pairing(llm.requests, script_tool_names, set(tool_results.keys())),
            }
        out["llm_called"] = {"kind": "exact", "value": len(llm.requests) > 0 and llm.invalid_requests == 0}
        if case.get("provider_protocol") and case.get("provider_protocol") != "openai-compatible":
            out["llm_paths"] = {
                "kind": "set_superset",
                "value": sorted({str(r["path"]) for r in llm.requests}),
            }
        if case.get("provider_protocol") == "google":
            want_prompt = str(case.get("check_gemini_prompt", ""))
            gem_ok = False
            for r in llm.requests:
                if "generatecontent" not in str(r.get("path", "")).lower():
                    continue
                b = r.get("body")
                if not isinstance(b, dict):
                    continue
                contents = b.get("contents")
                if not isinstance(contents, list) or not contents:
                    continue
                has_user_prompt = False
                for citem in contents:
                    if not isinstance(citem, dict) or citem.get("role") != "user":
                        continue
                    parts = citem.get("parts")
                    if not isinstance(parts, list):
                        continue
                    ptxt = " ".join(
                        str(pt.get("text", ""))
                        for pt in parts
                        if isinstance(pt, dict) and isinstance(pt.get("text"), str)
                    )
                    if ptxt.strip() and (not want_prompt or want_prompt in ptxt):
                        has_user_prompt = True
                        break
                tools_raw = b.get("tools")
                has_gem_tools = isinstance(tools_raw, list) and any(
                    isinstance(t, dict)
                    and isinstance(t.get("functionDeclarations"), list)
                    and any(
                        isinstance(fd, dict) and isinstance(fd.get("name"), str) and fd["name"].strip()
                        for fd in t["functionDeclarations"]
                    )
                    for t in tools_raw
                )
                if has_user_prompt and has_gem_tools:
                    gem_ok = True
                    break
            out["gemini_req_contract_ok"] = {"kind": "exact", "value": gem_ok}
        if case.get("provider_protocol") == "anthropic":
            want_prompt = str(case.get("check_anthropic_prompt", ""))
            fail_count = int((case.get("llm_script") or {}).get("fail_first_count", 0))
            valid_anth_reqs = 0
            for r in llm.requests:
                if not str(r.get("path", "")).endswith("/messages"):
                    continue
                b = r.get("body")
                if not isinstance(b, dict):
                    continue
                model_ok = isinstance(b.get("model"), str) and bool(b["model"].strip())
                max_tok_ok = isinstance(b.get("max_tokens"), int) and not isinstance(b.get("max_tokens"), bool) and b["max_tokens"] > 0
                stream_ok = b.get("stream") is True
                msgs_raw = b.get("messages")
                has_user_prompt = False
                if isinstance(msgs_raw, list):
                    for m in msgs_raw:
                        if not isinstance(m, dict) or m.get("role") != "user":
                            continue
                        mc = m.get("content")
                        if isinstance(mc, str):
                            mtxt = mc
                        elif isinstance(mc, list):
                            mtxt = " ".join(
                                str(p.get("text", ""))
                                for p in mc
                                if isinstance(p, dict) and isinstance(p.get("text"), str)
                            )
                        else:
                            mtxt = ""
                        if mtxt.strip() and (not want_prompt or want_prompt in mtxt):
                            has_user_prompt = True
                            break
                tools_raw = b.get("tools")
                has_anth_tools = isinstance(tools_raw, list) and any(
                    isinstance(t, dict)
                    and isinstance(t.get("name"), str)
                    and t["name"].strip()
                    and isinstance(t.get("input_schema"), dict)
                    for t in tools_raw
                )
                if model_ok and max_tok_ok and stream_ok and has_user_prompt and has_anth_tools:
                    valid_anth_reqs += 1
            out["anthropic_req_contract_ok"] = {"kind": "exact", "value": valid_anth_reqs >= 1 + fail_count}
        if case.get("provider_protocol") == "openai-responses":
            want_prompt = str(case.get("check_responses_prompt", ""))
            want_model = str(case.get("check_responses_model", "gpt-mock-1"))
            want_tools = [str(x) for x in (case.get("check_responses_tools") or ["read", "patch"])]
            want_tool_args: dict[str, dict[str, str]] = case.get("check_responses_tool_args") or {
                "read": {"path": "string"},
                "patch": {"patchText": "string"},
            }
            valid_resp_reqs = 0
            invalid_resp_reqs = 0
            for r in llm.requests:
                if not str(r.get("path", "")).endswith("/responses"):
                    continue
                b = r.get("body")
                if not isinstance(b, dict):
                    continue
                inp_raw = b.get("input")
                has_user_prompt = False
                top_instr = str(b.get("instructions") or "").lower()
                is_title_req = ("name conversations" in top_instr) or ("generate a title" in top_instr)
                if isinstance(inp_raw, list):
                    for item in inp_raw:
                        if not isinstance(item, dict):
                            continue
                        role = item.get("role")
                        ic = item.get("content")
                        if isinstance(ic, str):
                            itxt = ic
                        elif isinstance(ic, list):
                            itxt = " ".join(
                                str(p.get("text", ""))
                                for p in ic
                                if isinstance(p, dict) and isinstance(p.get("text"), str)
                            )
                        else:
                            itxt = ""
                        if role in ("developer", "system") and (
                            "name conversations" in itxt.lower() or "generate a title" in itxt.lower()
                        ):
                            is_title_req = True
                        if role == "user" and itxt.strip() and (not want_prompt or want_prompt in itxt):
                            has_user_prompt = True
                if not has_user_prompt or is_title_req:
                    continue
                model_ok = b.get("model") == want_model
                tools_raw = b.get("tools")
                valid_tool_schemas: dict[str, tuple[dict[str, Any], list[str], Any, dict[str, Any]]] = {}
                if isinstance(tools_raw, list):
                    for t in tools_raw:
                        if not isinstance(t, dict) or t.get("type") != "function":
                            continue
                        tname = t.get("name")
                        if not isinstance(tname, str) or not tname.strip():
                            continue
                        resolved_tool = resolve_tool_object_schema(t.get("parameters"))
                        if resolved_tool is not None:
                            valid_tool_schemas[tname] = resolved_tool
                has_resp_tools = True
                for wt in want_tools:
                    resolved_tool = valid_tool_schemas.get(wt)
                    if resolved_tool is None:
                        has_resp_tools = False
                        break
                    props, _, _, root_schema = resolved_tool
                    req_args = want_tool_args.get(wt) or {}
                    for arg_name, arg_type in req_args.items():
                        if arg_name not in props:
                            has_resp_tools = False
                            break
                        if not schema_allows_json_type(
                            props[arg_name],
                            arg_type,
                            root_schema,
                            require_explicit_type=True,
                        ):
                            has_resp_tools = False
                            break
                    if not has_resp_tools:
                        break
                if model_ok and has_resp_tools:
                    valid_resp_reqs += 1
                else:
                    invalid_resp_reqs += 1
            out["responses_req_contract_ok"] = {
                "kind": "exact",
                "value": valid_resp_reqs >= int(case.get("check_responses_min_turns", 1)) and invalid_resp_reqs == 0,
            }
        if case.get("check_openai_chat_contract"):
            spec = case["check_openai_chat_contract"]
            want_prompt = str(spec.get("prompt", ""))
            want_model = str(spec.get("model", "mock-1"))
            want_tools = [str(x) for x in (spec.get("tools") or [])]
            want_tool_args: dict[str, dict[str, str]] = spec.get("tool_args") or {}
            want_tool_ids = [str(x) for x in (spec.get("tool_ids") or [])]
            want_tool_call_names: dict[str, str] = {
                str(k): str(v) for k, v in (spec.get("tool_call_names") or {}).items()
            }
            min_turns = int(spec.get("min_turns", 1))
            valid_jtypes = {"string", "number", "integer", "boolean", "object", "array", "null"}
            valid_chat_reqs = 0
            invalid_chat_reqs = 0
            final_paired_ids: set[str] = set()
            for r in llm.requests:
                if not str(r.get("path", "")).endswith("/chat/completions"):
                    continue
                b = r.get("body")
                if not isinstance(b, dict):
                    invalid_chat_reqs += 1
                    continue
                msgs_raw = b.get("messages")
                tools_raw = b.get("tools")
                is_title_req = False
                has_user_prompt = False
                seen_asst_call_ids: set[str] = set()
                paired_tool_ids: set[str] = set()
                msgs_valid = isinstance(msgs_raw, list) and len(msgs_raw) > 0
                if isinstance(msgs_raw, list):
                    for m in msgs_raw:
                        if not isinstance(m, dict):
                            msgs_valid = False
                            break
                        role = m.get("role")
                        mc = m.get("content")
                        if isinstance(mc, str):
                            mtxt = mc
                        elif isinstance(mc, list):
                            mtxt = " ".join(
                                str(p.get("text", ""))
                                for p in mc
                                if isinstance(p, dict) and isinstance(p.get("text"), str)
                            )
                        else:
                            mtxt = ""
                        if role in ("system", "developer") and (
                            "name conversations" in mtxt.lower() or "generate a title" in mtxt.lower()
                        ):
                            is_title_req = True
                        if role == "user" and mtxt.strip() and (not want_prompt or want_prompt in mtxt):
                            has_user_prompt = True
                        if role == "assistant" and isinstance(m.get("tool_calls"), list):
                            for tc in m["tool_calls"]:
                                fn = tc.get("function") if isinstance(tc, dict) else None
                                tc_id = tc.get("id") if isinstance(tc, dict) else None
                                fn_name = fn.get("name") if isinstance(fn, dict) else None
                                fn_args = fn.get("arguments") if isinstance(fn, dict) else None
                                parsed_args = None
                                if isinstance(fn_args, str) and fn_args.strip():
                                    try:
                                        parsed_args = json.loads(fn_args)
                                    except (json.JSONDecodeError, ValueError):
                                        parsed_args = None
                                exp_name = want_tool_call_names.get(str(tc_id)) if isinstance(tc_id, str) else None
                                if (
                                    not isinstance(tc, dict)
                                    or tc.get("type") != "function"
                                    or not isinstance(tc_id, str)
                                    or not tc_id.strip()
                                    or not isinstance(fn, dict)
                                    or not isinstance(fn_name, str)
                                    or not fn_name.strip()
                                    or (exp_name is not None and fn_name != exp_name)
                                    or not isinstance(parsed_args, dict)
                                ):
                                    msgs_valid = False
                                    break
                                seen_asst_call_ids.add(tc_id)
                        if role == "tool":
                            tid = m.get("tool_call_id")
                            if not isinstance(tid, str) or not tid.strip() or tid not in seen_asst_call_ids:
                                msgs_valid = False
                                break
                            paired_tool_ids.add(tid)
                if is_title_req and not tools_raw:
                    continue
                model_ok = b.get("model") == want_model
                stream_ok = b.get("stream") is True
                valid_tool_schemas: dict[str, tuple[dict[str, Any], list[str], Any, dict[str, Any]]] = {}
                if isinstance(tools_raw, list):
                    for t in tools_raw:
                        fn = t.get("function") if isinstance(t, dict) else None
                        if not (
                            isinstance(t, dict)
                            and t.get("type") == "function"
                            and isinstance(fn, dict)
                            and isinstance(fn.get("name"), str)
                            and fn["name"].strip()
                        ):
                            continue
                        resolved_tool = resolve_tool_object_schema(fn.get("parameters"))
                        if resolved_tool is not None:
                            valid_tool_schemas[fn["name"]] = resolved_tool
                tools_ok = True
                for wt in want_tools:
                    resolved_tool = valid_tool_schemas.get(wt)
                    if resolved_tool is None:
                        tools_ok = False
                        break
                    props, _, _, root_schema = resolved_tool
                    for arg_name, arg_type in (want_tool_args.get(wt) or {}).items():
                        if arg_name not in props:
                            tools_ok = False
                            break
                        if not schema_allows_json_type(
                            props[arg_name],
                            arg_type,
                            root_schema,
                            require_explicit_type=True,
                        ):
                            tools_ok = False
                            break
                    if not tools_ok:
                        break
                if msgs_valid and has_user_prompt and model_ok and stream_ok and tools_ok:
                    valid_chat_reqs += 1
                    final_paired_ids = paired_tool_ids
                else:
                    invalid_chat_reqs += 1
            paired_ok = all(tid in final_paired_ids for tid in want_tool_ids)
            out["openai_chat_req_contract_ok"] = {
                "kind": "exact",
                "value": valid_chat_reqs >= min_turns and invalid_chat_reqs == 0 and paired_ok,
            }
        if case.get("check_mcp_config_json"):
            cfg_txt = _read_confined_file(proj, "opencode.json")
            try:
                cfg_obj = json.loads(cfg_txt) if cfg_txt is not None else None
            except (json.JSONDecodeError, ValueError):
                cfg_obj = None
            mcp_obj = cfg_obj.get("mcp") if isinstance(cfg_obj, dict) else None
            mcp_srv_cfg = mcp_obj.get("servers") if isinstance(mcp_obj, dict) else None
            norm_mcp = normalize_json(mcp_srv_cfg, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
            if ctx_vars.get("STDIO_MCP"):
                norm_mcp = json.loads(json.dumps(norm_mcp).replace(ctx_vars["STDIO_MCP"], "/STDIO_MCP"))
            out["mcp_config_servers"] = {"kind": "json", "value": norm_mcp}
        if case.get("check_llm_request_contains"):
            all_req_text = json.dumps(llm.requests)
            for idx, needle in enumerate(case["check_llm_request_contains"]):
                out[f"llm_req_has_{idx}"] = {"kind": "exact", "value": str(needle) in all_req_text}

    if case.get("check_git_worktrees_min") is not None or case.get("check_worktree_files"):
        wt_r = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            **_popen_kwargs(uid, proj, env),
        )
        wt_paths = [
            Path(ln.removeprefix("worktree ").strip())
            for ln in wt_r.stdout.splitlines()
            if ln.startswith("worktree ")
        ]
        if case.get("check_git_worktrees_min") is not None:
            out["git_worktrees_ok"] = {
                "kind": "exact",
                "value": wt_r.returncode == 0 and len(wt_paths) >= int(case["check_git_worktrees_min"]),
            }
        if case.get("check_worktree_files"):
            proj_res = proj.resolve()
            secondary_wts = [p for p in wt_paths if p.exists() and p.resolve() != proj_res]
            for rel in case["check_worktree_files"]:
                wt_val = "__MISSING__"
                for wt_dir in secondary_wts:
                    fc = _read_confined_file(wt_dir, rel)
                    if fc is not None:
                        wt_val = _mask_file_exact(fc, str(wt_dir), str(home))
                        break
                out[f"wt_file:{rel}"] = {"kind": "exact", "value": wt_val}

    return out, False


_CORE_HTTP_KEYS = frozenset(
    {
        "id",
        "sessionID",
        "title",
        "name",
        "path",
        "file",
        "uri",
        "type",
        "role",
        "status",
        "providerID",
        "modelID",
        "label",
        "active",
        "command",
        "content",
        "text",
        "output",
        "stdout",
        "stderr",
        "snapshot",
        "directory",
        "branch",
        "url",
        "key",
        "value",
        "space",
        "action",
        "resources",
        "prompt",
        "cron",
        "schedule",
        "filename",
        "mimeType",
        "exitCode",
        "pid",
        "items",
        "parts",
        "messages",
        "diff",
        "files",
        "agents",
        "models",
        "providers",
        "servers",
        "tools",
        "time",
        "state",
        "error",
        "message",
        "code",
    }
)


_NONEMPTY_STR_HTTP_KEYS = frozenset(
    {
        "id",
        "sessionID",
        "title",
        "name",
        "label",
        "directory",
        "path",
        "command",
        "branch",
        "uri",
        "providerID",
        "modelID",
        "action",
        "space",
        "filename",
        "url",
        "key",
    }
)


def _val_type_tag(v: Any, *, key: str = "") -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, str):
        if key in _NONEMPTY_STR_HTTP_KEYS:
            return "nonempty_str" if v.strip() else "empty_str"
        return "str"
    if isinstance(v, list):
        return "list"
    if isinstance(v, dict):
        return "dict"
    return type(v).__name__


def _strip_log_only_stubs(obj: Any) -> Any:
    """Remove synthetic {'log': ...} stub dicts/fields so they cannot satisfy substring assertions."""
    if isinstance(obj, dict):
        if set(obj.keys()) == {"log"}:
            return {}
        return {k: _strip_log_only_stubs(v) for k, v in obj.items() if k != "log"}
    if isinstance(obj, list):
        return [_strip_log_only_stubs(x) for x in obj]
    return obj


def _record_has_real_identity_or_content(rec: dict[str, Any]) -> bool:
    """Return True when a resource dict carries at least one non-empty substantive identity/content field."""
    for k in (
        "id",
        "sessionID",
        "title",
        "name",
        "label",
        "directory",
        "path",
        "file",
        "uri",
        "command",
        "branch",
        "url",
        "providerID",
        "modelID",
        "key",
        "value",
        "space",
        "action",
        "filename",
        "text",
        "content",
        "output",
        "snapshot",
        "prompt",
        "schedule",
        "cron",
    ):
        v = rec.get(k)
        if isinstance(v, str) and v.strip():
            return True
        if isinstance(v, (list, dict)) and bool(v):
            return True
    return False


def _extract_http_contains_surface(resp_body: Any, clean_path: str) -> Any:
    """Extract the route-appropriate substantive payload surface for check_contains assertions."""
    if clean_path.endswith("/output"):
        if isinstance(resp_body, dict) and "data" in resp_body:
            d = resp_body["data"]
            if isinstance(d, str):
                return d
            if isinstance(d, dict):
                return {k: d[k] for k in ("output", "stdout", "stderr", "text") if k in d}
            return ""
        return resp_body
    if clean_path.endswith("/snapshot"):
        if isinstance(resp_body, dict) and "data" in resp_body:
            d = resp_body["data"]
            if isinstance(d, str):
                return d
            if isinstance(d, dict):
                return {k: d[k] for k in ("snapshot", "text", "content", "screen") if k in d}
            return ""
        return resp_body
    if isinstance(resp_body, dict) and isinstance(resp_body.get("data"), list):
        items = resp_body["data"]
        if items and all(isinstance(x, dict) for x in items):
            valid_items = [
                _strip_log_only_stubs(x)
                for x in items
                if _record_has_real_identity_or_content(x)
            ]
            return {**{k: _strip_log_only_stubs(v) for k, v in resp_body.items() if k != "data"}, "data": valid_items}
    if isinstance(resp_body, list) and resp_body and all(isinstance(x, dict) for x in resp_body):
        return [_strip_log_only_stubs(x) for x in resp_body if _record_has_real_identity_or_content(x)]
    return _strip_log_only_stubs(resp_body)


def _http_envelope_sig(
    body: Any,
    *,
    content_type: str = "",
    expected_sid: str = "",
    expected_res_id: str = "",
    is_openapi: bool = False,
    method: str = "",
    req_body: Any = None,
    clean_path: str = "",
    status_code: int = 0,
) -> Any:
    """Summarize structural JSON/error envelope, typed fields, media type, and resource identity of an HTTP response."""
    base_ct = content_type.split(";", 1)[0].strip().lower()
    if isinstance(body, dict):
        root_keys = sorted(
            str(k) for k in body if not (is_openapi and k == "components")
        )
        sig: dict[str, Any] = {"type": "dict", "keys": root_keys}
        if base_ct:
            sig["media_type"] = base_ct
        if isinstance(body.get("_tag"), str):
            sig["_tag"] = body["_tag"]
            sig["has_message"] = isinstance(body.get("message"), str) and bool(body["message"].strip())
        if isinstance(body.get("kind"), str):
            sig["kind"] = body["kind"]
        if status_code >= 400:
            err_msg = body.get("message") or body.get("error") or body.get("detail")
            if not isinstance(err_msg, str) and isinstance(body.get("data"), dict):
                err_msg = body["data"].get("message") or body["data"].get("error")
            sig["has_error_message"] = isinstance(err_msg, str) and bool(err_msg.strip())
        data = body.get("data")
        if isinstance(data, dict):
            d_sig: dict[str, Any] = {"type": "dict", "keys": sorted(str(k) for k in data)}
            if "id" in data:
                d_sig["id_type"] = type(data["id"]).__name__
                d_sig["has_id"] = _is_opaque_id(data["id"])
                if expected_res_id:
                    d_sig["id_matches_req"] = data["id"] == expected_res_id
            if "sessionID" in data:
                d_sig["sessionID_type"] = type(data["sessionID"]).__name__
                if expected_sid:
                    d_sig["session_id_matches"] = data["sessionID"] == expected_sid
            for bk in ("interrupted", "active", "archived", "paused", "ok", "status", "type", "role"):
                bv = data.get(bk)
                if isinstance(bv, (bool, str)):
                    d_sig[bk] = bv
            core_types = {
                str(k): _val_type_tag(v, key=str(k))
                for k, v in sorted(data.items())
                if k in _CORE_HTTP_KEYS
            }
            if core_types:
                d_sig["core_types"] = core_types
            if len(data) > 1:
                d_sig["has_non_null_non_id"] = any(
                    k != "id" and v is not None for k, v in data.items()
                )
            if method == "POST" and isinstance(req_body, dict):
                for rk in ("title", "name", "label", "command", "space"):
                    rv = req_body.get(rk)
                    if isinstance(rv, str) and rv.strip() and rk in data:
                        d_sig[f"req_{rk}_matches"] = data.get(rk) == rv
            if clean_path.endswith(("/output", "/snapshot")):
                txt_val = (
                    data.get("output")
                    if "output" in data
                    else data.get("snapshot")
                    if "snapshot" in data
                    else data.get("text")
                    if "text" in data
                    else data.get("content")
                )
                d_sig["has_text_payload"] = isinstance(txt_val, str) and bool(txt_val.strip())
            sig["data"] = d_sig
        elif isinstance(data, list):
            if data:
                all_dicts = all(isinstance(x, dict) for x in data)
                d_list: dict[str, Any] = {
                    "type": "list",
                    "nonempty": True,
                    "all_dicts": all_dicts,
                }
                if all_dicts:
                    if any(set(x.keys()) == {"log"} for x in data):
                        d_list["has_log_only_stub"] = True
                    common_core = sorted(
                        set.intersection(*(set(x.keys()) for x in data)) & _CORE_HTTP_KEYS
                    )
                    if common_core:
                        cct: dict[str, str] = {}
                        for ck in common_core:
                            tags = {_val_type_tag(x.get(ck), key=ck) for x in data}
                            if len(tags) == 1:
                                cct[ck] = next(iter(tags))
                        if cct:
                            d_list["common_core_types"] = cct
                sig["data"] = d_list
            else:
                sig["data"] = {"type": "list"}
        elif data is None and "data" in body:
            sig["data"] = {"type": "null"}
        elif "data" in body:
            sig["data"] = {"type": _val_type_tag(data)}
            if clean_path.endswith(("/output", "/snapshot")):
                sig["data"]["has_text_payload"] = isinstance(data, str) and bool(data.strip())
        for bk in ("interrupted", "ok", "status"):
            bv = body.get(bk)
            if isinstance(bv, (bool, str)):
                sig[bk] = bv
        return sig
    if isinstance(body, list):
        sig_l: dict[str, Any] = {"type": "list"}
        if body:
            all_dicts = all(isinstance(x, dict) for x in body)
            sig_l["nonempty"] = True
            sig_l["all_dicts"] = all_dicts
            if all_dicts:
                if any(set(x.keys()) == {"log"} for x in body):
                    sig_l["has_log_only_stub"] = True
                common_core = sorted(
                    set.intersection(*(set(x.keys()) for x in body)) & _CORE_HTTP_KEYS
                )
                if common_core:
                    cct_l: dict[str, str] = {}
                    for ck in common_core:
                        tags = {_val_type_tag(x.get(ck), key=ck) for x in body}
                        if len(tags) == 1:
                            cct_l[ck] = next(iter(tags))
                    if cct_l:
                        sig_l["common_core_types"] = cct_l
        if base_ct:
            sig_l["media_type"] = base_ct
        return sig_l
    if isinstance(body, str) and body.strip():
        return {"type": "nonempty_str"}
    return {"type": "empty"}


def _evaluate_openapi_doc(
    resp_body: Any,
    check_openapi_paths: list[str],
    sname: str,
) -> dict[str, dict[str, Any]]:
    """Compute canonical OpenAPI 3.1 contract signatures with local JSON Pointer $ref resolution."""
    out: dict[str, dict[str, Any]] = {}
    raw_paths = resp_body.get("paths") if isinstance(resp_body, dict) else None
    raw_comps = resp_body.get("components") if isinstance(resp_body, dict) else None
    raw_schemas = raw_comps.get("schemas") if isinstance(raw_comps, dict) else None
    paths_map = raw_paths if isinstance(raw_paths, dict) else {}
    valid_json_types = {"object", "array", "string", "number", "integer", "boolean", "null"}
    meta_only_keys = {
        "description",
        "title",
        "default",
        "example",
        "examples",
        "deprecated",
        "readOnly",
        "writeOnly",
        "$comment",
        "$id",
        "$schema",
        "$defs",
        "definitions",
        "externalDocs",
        "xml",
    }

    def _is_meta_key(k: Any) -> bool:
        return isinstance(k, str) and (k in meta_only_keys or k.startswith("x-"))

    def _is_meta_only(d: Any) -> bool:
        return isinstance(d, dict) and all(_is_meta_key(k) for k in d)

    def _is_open_addl(v: Any) -> bool:
        return v is True or (isinstance(v, dict) and _is_meta_only(v))

    def _resolve_local_ref(
        obj: Any,
        seen: frozenset[str] = frozenset(),
        *,
        single_hop: bool = False,
    ) -> tuple[Any, frozenset[str]]:
        """Resolve local RFC 6901 JSON Pointer $ref against resp_body (OpenAPI 3.1)."""
        if not isinstance(obj, dict) or not isinstance(obj.get("$ref"), str):
            return obj, seen
        ref = obj["$ref"]
        if not ref.startswith("#/"):
            return None, seen
        if ref in seen:
            return {"$ref": "cycle"}, seen
        cur: Any = resp_body
        for raw_tok in ref[2:].split("/"):
            tok = urllib.parse.unquote(raw_tok).replace("~1", "/").replace("~0", "~")
            if isinstance(cur, dict) and tok in cur:
                cur = cur[tok]
            elif isinstance(cur, list) and tok.isdigit() and int(tok) < len(cur):
                cur = cur[int(tok)]
            else:
                return None, seen
        if not isinstance(cur, (dict, bool)):
            return None, seen
        next_seen = seen | {ref}
        if single_hop:
            return cur, next_seen
        if isinstance(cur, bool):
            return cur, next_seen
        siblings = {k: v for k, v in obj.items() if k != "$ref"}
        target, final_seen = _resolve_local_ref(cur, next_seen)
        if target is None:
            return None, final_seen
        if target == {"$ref": "cycle"} or isinstance(target, bool):
            return target, final_seen
        if siblings and isinstance(target, dict):
            merged = dict(target)
            merged.update(siblings)
            return merged, final_seen
        return target, final_seen

    def _schema_signature(s: Any, seen: frozenset[str] = frozenset(), depth: int = 0) -> Any:
        if isinstance(s, bool):
            return {"type": "any" if s else "never"}
        if not isinstance(s, dict):
            return None
        if depth > 8:
            return {"type": "deep"}
        if not s or _is_meta_only(s):
            return {"type": "any"}
        ref = s.get("$ref")
        if isinstance(ref, str):
            siblings = {k: v for k, v in s.items() if k != "$ref"}
            non_meta_sibs = {k: v for k, v in siblings.items() if not _is_meta_key(k)}
            if non_meta_sibs:
                # OpenAPI 3.1 / JSON Schema 2020-12: $ref with structural siblings is conjunctive (allOf),
                # never a dictionary override that drops target constraints.
                return _schema_signature({"allOf": [{"$ref": ref}, non_meta_sibs]}, seen, depth)
            resolved, next_seen = _resolve_local_ref({"$ref": ref}, seen, single_hop=True)
            if resolved is None:
                return None
            if resolved == {"$ref": "cycle"}:
                return {"$ref": "cycle"}
            return _schema_signature(resolved, next_seen, depth)
        def _val_matches_schema_type(val: Any, schema_type: Any) -> bool:
            if not isinstance(schema_type, str):
                return True
            if schema_type == "string":
                return isinstance(val, str)
            if schema_type == "boolean":
                return isinstance(val, bool)
            if schema_type == "integer":
                return isinstance(val, int) and not isinstance(val, bool)
            if schema_type == "number":
                return isinstance(val, (int, float)) and not isinstance(val, bool)
            if schema_type == "null":
                return val is None
            if schema_type == "array":
                return isinstance(val, list)
            if schema_type == "object":
                return isinstance(val, dict)
            return False

        def _canonical_literal_set(values: list[Any], schema_type: Any = None) -> dict[str, Any]:
            dedup: dict[tuple[str, str], Any] = {}
            for ev in values:
                ekey = (type(ev).__name__, json.dumps(ev, sort_keys=True))
                dedup.setdefault(ekey, ev)
            ev_list = [dedup[k] for k in sorted(dedup)]
            if isinstance(schema_type, str) and not all(_val_matches_schema_type(ev, schema_type) for ev in ev_list):
                return {"type": schema_type, "enum": ev_list}
            if len(ev_list) == 1:
                if ev_list[0] is None:
                    return {"type": "null"}
                return {"const": ev_list[0]}
            if len(ev_list) == 2 and all(type(ev) is bool for ev in ev_list):
                return {"type": "boolean"}
            return {"enum": ev_list}

        def _intersect_sig_with_types(bsig: Any, allowed_types: set[str]) -> Any:
            if not isinstance(bsig, dict):
                return bsig
            if bsig == {"type": "never"}:
                return None
            if bsig == {"type": "any"}:
                st = sorted(allowed_types)
                return {"type": st[0]} if len(st) == 1 else {"union": [{"type": x} for x in st]}
            if set(bsig.keys()) == {"const"}:
                v = bsig["const"]
                return bsig if any(_val_matches_schema_type(v, at) for at in allowed_types) else None
            if set(bsig.keys()) == {"enum"}:
                kept = [v for v in bsig["enum"] if any(_val_matches_schema_type(v, at) for at in allowed_types)]
                return _canonical_literal_set(kept) if kept else None
            if set(bsig.keys()) == {"union"} and isinstance(bsig.get("union"), list):
                sub_kept: list[Any] = []
                sub_seen: set[str] = set()
                for sb in bsig["union"]:
                    ib = _intersect_sig_with_types(sb, allowed_types)
                    if ib is None:
                        continue
                    ibk = json.dumps(ib, sort_keys=True)
                    if ibk not in sub_seen:
                        sub_seen.add(ibk)
                        sub_kept.append(ib)
                if not sub_kept:
                    return None
                sub_kept.sort(key=lambda x: json.dumps(x, sort_keys=True))
                return sub_kept[0] if len(sub_kept) == 1 else {"union": sub_kept}
            bt = bsig.get("type")
            if bt == "object_constraints_only":
                if allowed_types == {"object"}:
                    upgraded = dict(bsig)
                    upgraded["type"] = "object"
                    return upgraded
                non_obj = sorted(allowed_types - {"object"})
                parts_out: list[Any] = [{"type": x} for x in non_obj]
                if "object" in allowed_types:
                    upgraded = dict(bsig)
                    upgraded["type"] = "object"
                    parts_out.append(upgraded)
                if not parts_out:
                    return None
                parts_out.sort(key=lambda x: json.dumps(x, sort_keys=True))
                return parts_out[0] if len(parts_out) == 1 else {"union": parts_out}
            if isinstance(bt, str) and bt in valid_json_types:
                if bt in allowed_types or (bt == "integer" and "number" in allowed_types):
                    return bsig
                if bt == "number" and "integer" in allowed_types:
                    narrowed = dict(bsig)
                    narrowed["type"] = "integer"
                    return narrowed
                return None
            st = sorted(allowed_types)
            tsig = {"type": st[0]} if len(st) == 1 else {"union": [{"type": x} for x in st]}
            pair = sorted([tsig, bsig], key=lambda x: json.dumps(x, sort_keys=True))
            return {"allOf": pair}

        for comp_k in ("anyOf", "oneOf"):
            if comp_k in s:
                branches = s.get(comp_k)
                if not isinstance(branches, list) or not branches:
                    return None
                pt = s.get("type")
                allowed_types: set[str] | None = None
                if isinstance(pt, str):
                    if pt not in valid_json_types:
                        return None
                    allowed_types = {pt}
                elif isinstance(pt, list):
                    if not pt or not all(isinstance(x, str) and x in valid_json_types for x in pt):
                        return None
                    allowed_types = set(pt)
                elif pt is not None:
                    return None
                branch_sigs: list[Any] = []
                seen_keys: set[str] = set()
                for item in branches:
                    bsig = _schema_signature(item, seen, depth)
                    if bsig is None:
                        return None
                    if allowed_types is not None:
                        bsig = _intersect_sig_with_types(bsig, allowed_types)
                        if bsig is None:
                            continue
                    # Flatten nested unions produced by branch intersection
                    expanded_items = (
                        bsig["union"]
                        if isinstance(bsig, dict) and set(bsig.keys()) == {"union"} and isinstance(bsig.get("union"), list)
                        else [bsig]
                    )
                    for eb in expanded_items:
                        bkey = json.dumps(eb, sort_keys=True)
                        if bkey not in seen_keys:
                            seen_keys.add(bkey)
                            branch_sigs.append(eb)
                if not branch_sigs:
                    union_sig: Any = {"type": "never"}
                elif all(
                    isinstance(b, dict) and set(b.keys()) in ({"const"}, {"enum"})
                    for b in branch_sigs
                ):
                    merged_lits: list[Any] = []
                    for b in branch_sigs:
                        if "const" in b:
                            merged_lits.append(b["const"])
                        else:
                            merged_lits.extend(b["enum"])
                    union_sig = _canonical_literal_set(merged_lits)
                else:
                    branch_sigs.sort(key=lambda x: json.dumps(x, sort_keys=True))
                    union_sig = branch_sigs[0] if len(branch_sigs) == 1 else {"union": branch_sigs}
                extra_sibs = {
                    k: v for k, v in s.items()
                    if k not in (comp_k, "type") and not _is_meta_key(k)
                }
                if extra_sibs:
                    extra_sig = _schema_signature(extra_sibs, seen, depth)
                    if extra_sig is None:
                        return None
                    pair = sorted([extra_sig, union_sig], key=lambda x: json.dumps(x, sort_keys=True))
                    return {"allOf": pair}
                return union_sig
        if "allOf" in s:
            parts = s.get("allOf")
            if not isinstance(parts, list) or not parts:
                return None
            structural_parts = [p for p in parts if not _is_meta_only(p)]
            base_only = {k: v for k, v in s.items() if k != "allOf"}
            if not structural_parts:
                if _is_meta_only(base_only):
                    return {"type": "any"}
                return _schema_signature(base_only, seen, depth)
            if _is_meta_only(base_only) and len(structural_parts) == 1:
                return _schema_signature(structural_parts[0], seen, depth)
            # Flatten nested allOf / $ref conjunctions (preserving unevaluatedProperties scope)
            conj_raw: list[Any] = []
            if not _is_meta_only(base_only):
                conj_raw.append(base_only)
            conj_raw.extend(structural_parts)
            resolved_conjs: list[dict[str, Any]] = []
            merged_seen = seen
            all_dicts_no_cycle = True
            has_false_conj = False
            pending_conjs = list(conj_raw)
            while pending_conjs:
                cp = pending_conjs.pop(0)
                if isinstance(cp, bool):
                    if cp is False:
                        has_false_conj = True
                    continue
                if isinstance(cp, dict) and isinstance(cp.get("$ref"), str):
                    cp_sibs = {k: v for k, v in cp.items() if k != "$ref" and not _is_meta_key(k)}
                    rcp, next_s = _resolve_local_ref({"$ref": cp["$ref"]}, merged_seen, single_hop=True)
                    if isinstance(rcp, bool):
                        if rcp is False:
                            has_false_conj = True
                        if cp_sibs:
                            pending_conjs.insert(0, cp_sibs)
                        continue
                    if not isinstance(rcp, dict) or rcp == {"$ref": "cycle"}:
                        all_dicts_no_cycle = False
                        break
                    merged_seen = next_s
                    pending_conjs.insert(0, rcp)
                    if cp_sibs:
                        pending_conjs.insert(1, cp_sibs)
                elif isinstance(cp, dict) and isinstance(cp.get("allOf"), list) and cp["allOf"]:
                    sub_base = {k: v for k, v in cp.items() if k != "allOf"}
                    if not _is_meta_only(sub_base):
                        pending_conjs.insert(0, sub_base)
                    for sp in reversed(cp["allOf"]):
                        if not _is_meta_only(sp):
                            pending_conjs.insert(0, sp)
                elif isinstance(cp, dict):
                    if not _is_meta_only(cp):
                        resolved_conjs.append(cp)
                else:
                    all_dicts_no_cycle = False
                    break
            if all_dicts_no_cycle and has_false_conj:
                return {"type": "never"}
            if all_dicts_no_cycle and not resolved_conjs:
                return {"type": "any"}
            if all_dicts_no_cycle and resolved_conjs and all("unevaluatedProperties" not in c for c in resolved_conjs):
                # Validate required fields across all conjuncts up front so malformed values fail cleanly (never crash)
                for c in resolved_conjs:
                    if "required" in c and not (
                        isinstance(c["required"], list) and all(isinstance(x, str) for x in c["required"])
                    ):
                        return None

                def _is_open_object_fragment(c: dict[str, Any]) -> bool:
                    for k, v in c.items():
                        if _is_meta_key(k):
                            continue
                        if k == "type":
                            if v != "object":
                                return False
                        elif k == "properties":
                            if not isinstance(v, dict):
                                return False
                        elif k == "required":
                            if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                                return False
                        elif k == "additionalProperties":
                            if not _is_open_addl(v):
                                return False
                        else:
                            return False
                    return True

                if len(resolved_conjs) >= 2 and all(_is_open_object_fragment(c) for c in resolved_conjs):
                    merged_props: dict[str, Any] = {}
                    merged_prop_sigs: dict[str, str] = {}
                    merged_req: set[str] = set()
                    any_obj_type = False
                    props_compatible = True
                    for c in resolved_conjs:
                        if c.get("type") == "object":
                            any_obj_type = True
                        if isinstance(c.get("required"), list):
                            merged_req.update(c["required"])
                        cprops = c.get("properties")
                        if isinstance(cprops, dict):
                            for pk, pv in cprops.items():
                                psig = _schema_signature(pv, merged_seen, depth + 1)
                                if psig is None:
                                    return None
                                pkey_json = json.dumps(psig, sort_keys=True)
                                if pk in merged_prop_sigs and merged_prop_sigs[pk] != pkey_json:
                                    props_compatible = False
                                    break
                                merged_prop_sigs[pk] = pkey_json
                                merged_props[pk] = pv
                        if not props_compatible:
                            break
                    if props_compatible and (any_obj_type or merged_props or merged_req):
                        merged_open: dict[str, Any] = {}
                        if any_obj_type:
                            merged_open["type"] = "object"
                        if merged_props:
                            merged_open["properties"] = merged_props
                        if merged_req:
                            merged_open["required"] = sorted(merged_req)
                        return _schema_signature(merged_open, merged_seen, depth)

                def _is_obj_modifier(c: dict[str, Any]) -> bool:
                    nk = {
                        k
                        for k in c
                        if not _is_meta_key(k)
                        and not (k == "additionalProperties" and _is_open_addl(c[k]))
                    }
                    if not nk:
                        return False
                    if nk == {"type"}:
                        return c.get("type") == "object"
                    if nk == {"required"}:
                        return isinstance(c.get("required"), list)
                    if nk == {"type", "required"}:
                        return c.get("type") == "object" and isinstance(c.get("required"), list)
                    return False

                non_mod = [c for c in resolved_conjs if not _is_obj_modifier(c)]
                mods = [c for c in resolved_conjs if _is_obj_modifier(c)]
                if mods and len(non_mod) <= 1:
                    target_obj = non_mod[0] if non_mod else {}
                    t_kind = target_obj.get("type")
                    target_is_obj_compat = (
                        not non_mod
                        or t_kind == "object"
                        or (
                            t_kind is None
                            and any(
                                k in target_obj
                                for k in ("properties", "required", "additionalProperties")
                            )
                        )
                    )
                    if target_is_obj_compat:
                        merged_obj = dict(target_obj)
                        if any(mc.get("type") == "object" for mc in mods):
                            merged_obj["type"] = "object"
                        raw_req = merged_obj.get("required")
                        req_set: set[str] = set(raw_req) if isinstance(raw_req, list) else set()
                        for mc in mods:
                            if isinstance(mc.get("required"), list):
                                req_set.update(mc["required"])
                        if req_set:
                            merged_obj["required"] = sorted(req_set)
                        return _schema_signature(merged_obj, merged_seen, depth)
                # Multi-branch conjunction without unevaluatedProperties: sign flattened conjuncts,
                # upgrade object_constraints_only when another conjunct asserts type: object,
                # and drop redundant bare {"type": "object"} when another branch already asserts object.
                flat_sigs: list[Any] = []
                for c in resolved_conjs:
                    csig = _schema_signature(c, merged_seen, depth)
                    if csig is None:
                        return None
                    if csig != {"type": "any"}:
                        flat_sigs.append(csig)
                has_obj_assert = any(isinstance(fs, dict) and fs.get("type") == "object" for fs in flat_sigs)
                if has_obj_assert:
                    upgraded_sigs: list[Any] = []
                    for fs in flat_sigs:
                        if isinstance(fs, dict) and fs.get("type") == "object_constraints_only":
                            uf = dict(fs)
                            uf["type"] = "object"
                            upgraded_sigs.append(uf)
                        else:
                            upgraded_sigs.append(fs)
                    has_rich_obj = any(
                        isinstance(fs, dict) and fs.get("type") == "object" and fs != {"type": "object"}
                        for fs in upgraded_sigs
                    )
                    if has_rich_obj:
                        upgraded_sigs = [fs for fs in upgraded_sigs if fs != {"type": "object"}]
                    flat_sigs = upgraded_sigs
                dedup_sigs: list[Any] = []
                seen_fkeys: set[str] = set()
                for fs in flat_sigs:
                    fk = json.dumps(fs, sort_keys=True)
                    if fk not in seen_fkeys:
                        seen_fkeys.add(fk)
                        dedup_sigs.append(fs)
                if not dedup_sigs:
                    return {"type": "any"}
                dedup_sigs.sort(key=lambda x: json.dumps(x, sort_keys=True))
                return dedup_sigs[0] if len(dedup_sigs) == 1 else {"allOf": dedup_sigs}
            all_sigs = []
            if not _is_meta_only(base_only):
                bs = _schema_signature(base_only, seen, depth)
                if bs is None:
                    return None
                all_sigs.append(bs)
            for p in structural_parts:
                ps = _schema_signature(p, seen, depth)
                if ps is None:
                    return None
                all_sigs.append(ps)
            all_sigs.sort(key=lambda x: json.dumps(x, sort_keys=True))
            return all_sigs[0] if len(all_sigs) == 1 else {"allOf": all_sigs}
        if isinstance(s.get("enum"), list) and s["enum"]:
            return _canonical_literal_set(s["enum"], s.get("type"))
        if "const" in s:
            return _canonical_literal_set([s["const"]], s.get("type"))
        t = s.get("type")
        if isinstance(t, list) and t and all(isinstance(x, str) and x in valid_json_types for x in t):
            uniq = sorted(set(t))
            branch_sigs: list[Any] = []
            seen_bkeys: set[str] = set()
            for ty in uniq:
                b: dict[str, Any] = {"type": ty}
                if ty == "object":
                    for ok in ("properties", "required", "additionalProperties", "unevaluatedProperties"):
                        if ok in s:
                            b[ok] = s[ok]
                elif ty == "array":
                    if "items" in s:
                        b["items"] = s["items"]
                bsig = _schema_signature(b, seen, depth)
                if bsig is None:
                    return None
                bkey = json.dumps(bsig, sort_keys=True)
                if bkey not in seen_bkeys:
                    seen_bkeys.add(bkey)
                    branch_sigs.append(bsig)
            branch_sigs.sort(key=lambda x: json.dumps(x, sort_keys=True))
            return branch_sigs[0] if len(branch_sigs) == 1 else {"union": branch_sigs}
        has_obj_kw = any(k in s for k in ("properties", "required", "additionalProperties", "unevaluatedProperties"))
        if t == "object" or (t is None and has_obj_kw):
            if "properties" in s and not isinstance(s["properties"], dict):
                return None
            if "required" in s and not (
                isinstance(s["required"], list) and all(isinstance(x, str) for x in s["required"])
            ):
                return None
            if "additionalProperties" in s and not isinstance(s["additionalProperties"], (dict, bool)):
                return None
            props = s.get("properties")
            addl = s.get("additionalProperties")
            has_uneval = "unevaluatedProperties" in s
            has_props = isinstance(props, dict) and bool(props)
            uneval_sig = (
                _schema_signature(s["unevaluatedProperties"], seen, depth + 1)
                if has_uneval
                else None
            )
            if has_uneval and uneval_sig is None:
                return None
            simple_uneval_false = (
                has_uneval
                and uneval_sig == {"type": "never"}
                and "additionalProperties" not in s
                and all(
                    k in ("type", "properties", "required", "unevaluatedProperties") or _is_meta_key(k)
                    for k in s
                )
            )
            sig_type = "object" if t == "object" else "object_constraints_only"
            if depth >= 4:
                return {"type": sig_type}
            sig: dict[str, Any] = {"type": sig_type}
            if has_props:
                prop_sigs: dict[str, Any] = {}
                for pk in sorted(props):
                    psig = _schema_signature(props[pk], seen, depth + 1)
                    if psig is None:
                        return None
                    prop_sigs[pk] = psig
                sig["props"] = prop_sigs
            req_raw = s.get("required")
            if isinstance(req_raw, list) and req_raw:
                sig["required"] = sorted(req_raw)
            if simple_uneval_false:
                sig["additional"] = False
            else:
                if "additionalProperties" in s:
                    asig = _schema_signature(addl, seen, depth + 1)
                    if asig is None:
                        return None
                    if asig == {"type": "never"}:
                        sig["additional"] = False
                    elif asig == {"type": "any"}:
                        if has_uneval:
                            sig["additional"] = True
                    else:
                        sig["additional"] = asig
                if has_uneval:
                    sig["unevaluated"] = uneval_sig
            if sig == {"type": "object_constraints_only"}:
                return {"type": "any"}
            return sig
        if t == "array":
            if "items" not in s:
                isig: Any = {"type": "any"}
            else:
                isig = _schema_signature(s.get("items"), seen, depth + 1)
                if isig is None:
                    return None
            return {"type": "array"} if depth >= 4 else {"type": "array", "items": isig}
        if isinstance(t, str) and t in valid_json_types:
            return {"type": t}
        if isinstance(t, list) and t and all(isinstance(x, str) and x in valid_json_types for x in t):
            uniq = sorted(set(t))
            return {"type": uniq[0]} if len(uniq) == 1 else {"union": [{"type": x} for x in uniq]}
        if t is None:
            non_meta = sorted(k for k in s if not _is_meta_key(k))
            return {"type": "schema", "keys": non_meta} if non_meta else {"type": "any"}
        return None

    def _valid_content_schemas(content_obj: Any) -> dict[str, Any]:
        if not isinstance(content_obj, dict):
            return {}
        cts: dict[str, Any] = {}
        for ct in sorted(content_obj):
            media = content_obj[ct]
            if isinstance(ct, str) and isinstance(media, dict):
                ssig = _schema_signature(media.get("schema"))
                if ssig is not None:
                    cts[ct] = ssig
        return cts

    def _valid_op_contract(
        op_def: dict[str, Any],
        path_params: Any = None,
    ) -> dict[str, Any] | None:
        op_id = op_def.get("operationId")
        if not isinstance(op_id, str) or not op_id.strip():
            return None
        res_obj = op_def.get("responses")
        if not isinstance(res_obj, dict):
            return None
        res_sig: dict[str, dict[str, Any]] = {}
        for code in sorted(res_obj):
            rspec_raw = res_obj[code]
            if not isinstance(code, str) or not (code == "default" or (len(code) == 3 and code.isdigit())):
                continue
            rspec, _ = _resolve_local_ref(rspec_raw)
            if not isinstance(rspec, dict) or rspec == {"$ref": "cycle"}:
                continue
            desc = rspec.get("description")
            if not (isinstance(desc, str) and desc.strip()):
                continue
            res_sig[code] = _valid_content_schemas(rspec.get("content"))
        if not res_sig:
            return None
        merged_params: dict[tuple[str, str], list[Any]] = {}
        for raw_plist in (path_params, op_def.get("parameters")):
            if isinstance(raw_plist, list):
                for prm_raw in raw_plist:
                    prm, _ = _resolve_local_ref(prm_raw)
                    if (
                        isinstance(prm, dict)
                        and prm != {"$ref": "cycle"}
                        and isinstance(prm.get("name"), str)
                        and isinstance(prm.get("in"), str)
                    ):
                        psig = _schema_signature(prm.get("schema"))
                        if psig is not None:
                            merged_params[(prm["name"], prm["in"])] = [
                                prm["name"],
                                prm["in"],
                                bool(prm.get("required", False)),
                                psig,
                            ]
        params_sig = [merged_params[k] for k in sorted(merged_params)]
        req_body_raw = op_def.get("requestBody")
        req_body, _ = _resolve_local_ref(req_body_raw)
        if not isinstance(req_body, dict) or req_body == {"$ref": "cycle"}:
            req_body = None
        req_cts = _valid_content_schemas(req_body.get("content")) if isinstance(req_body, dict) else {}
        req_required = bool(req_body.get("required", False)) if isinstance(req_body, dict) else False
        return {
            "operationId": op_id,
            "params": params_sig,
            "req": req_cts,
            "req_required": req_required,
            "res": res_sig,
        }

    out[f"{sname}:openapi_maps_valid"] = {
        "kind": "exact",
        "value": isinstance(raw_paths, dict)
        and (raw_comps is None or isinstance(raw_comps, dict))
        and (raw_schemas is None or isinstance(raw_schemas, dict)),
    }
    http_methods = {"get", "post", "put", "patch", "delete", "head", "options"}
    excluded_prefixes = (
        "/api/pair",
        "/auth/connect",
        "/api/debug/heap-dump",
        "/api/machine",
        "/api/experimental/machine",
        "/api/experimental/browser/tunnel",
        "/api/upgrade",
        "/api/uninstall",
    )
    valid_path_count = 0
    valid_op_count = 0
    seen_op_ids: set[str] = set()
    dup_op_ids = False
    op_group_ids: dict[str, dict[str, dict[str, str]]] = {
        "session": {},
        "vcs_fs_worktree": {},
        "mcp_pty_shell": {},
        "config_provider_model": {},
        "experimental": {},
        "core_other": {},
    }
    op_group_contracts: dict[str, dict[str, dict[str, Any]]] = {k: {} for k in op_group_ids}

    def _route_group(path_str: str) -> str:
        if path_str.startswith("/api/experimental"):
            return "experimental"
        if path_str.startswith("/api/session"):
            return "session"
        if path_str.startswith(("/api/vcs", "/api/fs", "/api/worktree", "/api/project", "/api/location")):
            return "vcs_fs_worktree"
        if path_str.startswith(("/api/mcp", "/api/pty", "/api/shell")):
            return "mcp_pty_shell"
        if path_str.startswith(("/api/config", "/api/provider", "/api/model", "/api/agent", "/api/command", "/api/skill")):
            return "config_provider_model"
        return "core_other"

    for p_key, p_val_raw in sorted(paths_map.items()):
        p_val, _ = _resolve_local_ref(p_val_raw)
        if not isinstance(p_key, str) or not isinstance(p_val, dict) or p_val == {"$ref": "cycle"}:
            continue
        if p_key.startswith(excluded_prefixes):
            continue
        p_ops = 0
        p_methods: dict[str, str] = {}
        p_contracts: dict[str, Any] = {}
        path_item_params = p_val.get("parameters")
        for m_k, op_v in sorted(p_val.items()):
            if m_k in http_methods and isinstance(op_v, dict):
                contract = _valid_op_contract(op_v, path_params=path_item_params)
                if contract is not None:
                    op_id_clean = contract["operationId"].strip()
                    if op_id_clean in seen_op_ids:
                        dup_op_ids = True
                    seen_op_ids.add(op_id_clean)
                    p_methods[m_k] = op_id_clean
                    p_contracts[m_k] = contract
                    p_ops += 1
        if p_ops > 0:
            valid_path_count += 1
            valid_op_count += p_ops
            grp = _route_group(p_key)
            op_group_ids[grp][p_key] = p_methods
            op_group_contracts[grp][p_key] = p_contracts
    out[f"{sname}:valid_paths_min"] = {"kind": "exact", "value": valid_path_count >= 100}
    out[f"{sname}:valid_ops_min"] = {"kind": "exact", "value": valid_op_count >= 150}
    out[f"{sname}:unique_op_ids"] = {"kind": "exact", "value": (not dup_op_ids) and len(seen_op_ids) >= 150}
    for grp_name, grp_map in op_group_ids.items():
        out[f"{sname}:op_group_ids_{grp_name}"] = {"kind": "json", "value": grp_map}
        out[f"{sname}:op_group_contracts_{grp_name}"] = {"kind": "json", "value": op_group_contracts[grp_name]}
    for oidx, req_p in enumerate(check_openapi_paths):
        op_obj, _ = _resolve_local_ref(paths_map.get(req_p))
        op_sig: dict[str, Any] = {}
        if isinstance(op_obj, dict) and op_obj != {"$ref": "cycle"}:
            req_path_params = op_obj.get("parameters")
            for m in sorted(op_obj):
                if m in http_methods and isinstance(op_obj[m], dict):
                    contract = _valid_op_contract(op_obj[m], path_params=req_path_params)
                    if contract is not None:
                        op_sig[m] = contract
        out[f"{sname}:oapi_path_{oidx}"] = {"kind": "json", "value": op_sig}
    return out


def _run_server_api_case(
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
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    unset_pw = bool(case.get("unset_password"))
    if unset_pw:
        env = {k: v for k, v in env.items() if k != "OPENCODE_PASSWORD"}
        password: str | None = None
    else:
        password = env["OPENCODE_PASSWORD"]
    ctx_vars["BASE_URL"] = base
    ctx_vars["DIR_Q"] = urllib.parse.quote(str(proj))
    ctx_vars["WORK_MOVED_Q"] = urllib.parse.quote(str(proj / "moved_dir"))
    ctx_vars["SUB_DIR_Q"] = urllib.parse.quote(str(proj / "sub"))
    ctx_vars["SIB_DIR_Q"] = urllib.parse.quote(str(proj / "sib"))

    def start_srv(
        bind_port: int | None = None,
        srv_env: dict[str, str] | None = None,
        *,
        capture_stdout: bool = False,
    ) -> subprocess.Popen[str]:
        p = port if bind_port is None else bind_port
        e = env if srv_env is None else srv_env
        return subprocess.Popen(
            binary_cmd + ["serve", "--port", str(p), "--hostname", "127.0.0.1", *(case.get("serve_args") or [])],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
            stderr=subprocess.STDOUT if capture_stdout else subprocess.DEVNULL,
            text=True,
            start_new_session=True,
            **_popen_kwargs(uid, proj, e),
        )

    def _stop_srv_tree(proc: subprocess.Popen[str], *, sigkill: bool = False) -> None:
        import signal

        sig = signal.SIGKILL if sigkill else signal.SIGTERM
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            if sigkill:
                proc.kill()
            else:
                proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        if uid is not None:
            kill_user(uid)

    def _port_closed(check_port: int, wait_s: float = 2.0) -> bool:
        dead = time.monotonic() + wait_s
        while time.monotonic() < dead:
            try:
                with socket.create_connection(("127.0.0.1", check_port), timeout=0.2):
                    pass
            except OSError:
                return True
            time.sleep(0.05)
        return False

    srv = start_srv(capture_stdout=unset_pw)
    srv_lines: list[str] = []
    gen_pw_box: list[str] = []
    gen_pw_ev = threading.Event()

    def _drain_srv_stdout() -> None:
        if srv.stdout is None:
            return
        try:
            for ln in srv.stdout:
                if len(srv_lines) < 200:
                    srv_lines.append(ln)
                if "server password " in ln and not gen_pw_box:
                    pw_val = ln.split("server password ", 1)[1].strip()
                    if pw_val:
                        gen_pw_box.append(pw_val)
                        gen_pw_ev.set()
        except OSError:
            pass

    if unset_pw:
        threading.Thread(target=_drain_srv_stdout, daemon=True).start()

    sse_events: list[str] = []
    sse_records: list[dict[str, Any]] = []
    sse_ct_ok_box: list[bool] = [False]
    sse_gate_bucket_box: list[tuple[str, int] | None] = [None]
    sse_ready = threading.Event()
    stop_sse = threading.Event()
    saved_raw: dict[str, Any] = {}
    out: dict[str, Any] = {}

    sse_gate_needle = str((case.get("sse_check") or {}).get("gate_on_needle") or "")
    sse_gate_file = Path(ctx_vars["GATE_FILE"])
    if sse_gate_needle:
        sse_gate_file.unlink(missing_ok=True)

    def sse_worker() -> None:
        req = urllib.request.Request(f"{base}/api/event?directory={urllib.parse.quote(str(proj))}")
        if password is not None:
            tok = base64.b64encode(f"opencode:{password}".encode()).decode("ascii")
            req.add_header("Authorization", f"Basic {tok}")
        sse_sess_var = str((case.get("sse_check") or {}).get("session_var") or "")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_ct = str(resp.headers.get("Content-Type", ""))
                media_type = raw_ct.split(";", 1)[0].strip().lower()
                ct_ok = media_type == "text/event-stream"
                sse_ct_ok_box[0] = ct_ok
                sse_ready.set()
                if not ct_ok:
                    return
                data_lines: list[str] = []
                buf = ""
                pending_lf = False
                sse_bucket_accum: dict[tuple[str, int], str] = {}
                read_fn = getattr(resp, "read1", None) or resp.read

                def _dispatch_line(s: str) -> None:
                    if s == "":
                        if data_lines:
                            payload = "\n".join(data_lines)
                            data_lines.clear()
                            try:
                                ev = json.loads(payload)
                            except (json.JSONDecodeError, ValueError):
                                return
                            if isinstance(ev, dict) and isinstance(ev.get("type"), str) and ev["type"]:
                                sse_events.append(ev["type"])
                                sse_records.append(ev)
                                if sse_gate_needle and ev["type"] == "session.text.delta":
                                    ev_data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
                                    want_sid = ctx_vars.get(sse_sess_var, "") if sse_sess_var else ""
                                    sid_ok = (not want_sid) or (str(ev_data.get("sessionID") or "") == want_sid)
                                    amid = ev_data.get("assistantMessageID")
                                    ord_v = ev_data.get("ordinal")
                                    delta_s = ev_data.get("delta")
                                    if (
                                        sid_ok
                                        and isinstance(amid, str)
                                        and bool(amid.strip())
                                        and isinstance(ord_v, int)
                                        and not isinstance(ord_v, bool)
                                        and isinstance(delta_s, str)
                                    ):
                                        bkey = (amid, ord_v)
                                        sse_bucket_accum[bkey] = sse_bucket_accum.get(bkey, "") + delta_s
                                        if (
                                            sse_gate_bucket_box[0] is None
                                            and sse_gate_needle in sse_bucket_accum[bkey]
                                        ):
                                            sse_gate_bucket_box[0] = bkey
                                            sse_gate_file.write_text("go", encoding="utf-8")
                        return
                    if s.startswith(":"):
                        return
                    if s.startswith("data:"):
                        val = s[5:]
                        if val.startswith(" "):
                            val = val[1:]
                        data_lines.append(val)

                while not stop_sse.is_set():
                    raw_chunk = read_fn(4096) if getattr(resp, "read1", None) else resp.read(1)
                    if not raw_chunk:
                        break
                    chunk_s = raw_chunk.decode("utf-8", errors="replace")
                    if pending_lf:
                        pending_lf = False
                        if chunk_s.startswith("\n"):
                            chunk_s = chunk_s[1:]
                    buf += chunk_s
                    while True:
                        idx_r = buf.find("\r")
                        idx_n = buf.find("\n")
                        if idx_r == -1 and idx_n == -1:
                            break
                        if idx_r != -1 and (idx_n == -1 or idx_r < idx_n):
                            if idx_r == len(buf) - 1:
                                _dispatch_line(buf[:idx_r])
                                buf = ""
                                pending_lf = True
                                break
                            line_str = buf[:idx_r]
                            buf = buf[idx_r + 2 :] if buf[idx_r + 1 : idx_r + 2] == "\n" else buf[idx_r + 1 :]
                            _dispatch_line(line_str)
                        else:
                            line_str = buf[:idx_n]
                            buf = buf[idx_n + 1 :]
                            _dispatch_line(line_str)
        except (OSError, urllib.error.URLError, http.client.HTTPException):
            sse_ready.set()
            return

    try:
        if unset_pw:
            gen_pw_ev.wait(timeout=min(10.0, timeout))
            if gen_pw_box:
                password = gen_pw_box[0]
            out["generated_password_printed"] = {"kind": "exact", "value": bool(gen_pw_box)}
        if not _wait_server(base, password, timeout=min(20.0, timeout)):
            return {**out, "server_ready": {"kind": "exact", "value": False}}, True
        out["server_ready"] = {"kind": "exact", "value": True}
        substantive_signals = 0
        http_step_count = 0
        distinct_http_sigs: set[tuple[int, str]] = set()
        if unset_pw:
            st_wrong, _, _ = _http_call(
                base,
                "GET",
                "/api/info",
                f"{password or 'x'}_wrong_pw",
                allow_transport_errors=(uid is not None),
            )
            out["wrong_gen_pw_status"] = {"kind": "exact", "value": st_wrong}
            home2 = home.parent / "home_pw2"
            if uid is None:
                home2.mkdir(parents=True, exist_ok=True)
            env2 = dict(env)
            env2["HOME"] = str(home2)
            env2["XDG_DATA_HOME"] = str(home2 / ".local" / "share")
            env2["XDG_CONFIG_HOME"] = str(home2 / ".config")
            env2["XDG_CACHE_HOME"] = str(home2 / ".cache")
            port2 = _free_port()
            pw2_box: list[str] = []
            pw2_ev = threading.Event()
            srv2 = start_srv(bind_port=port2, srv_env=env2, capture_stdout=True)

            def _drain_srv2() -> None:
                if srv2.stdout is None:
                    return
                try:
                    for ln in srv2.stdout:
                        if "server password " in ln and not pw2_box:
                            v = ln.split("server password ", 1)[1].strip()
                            if v:
                                pw2_box.append(v)
                                pw2_ev.set()
                except OSError:
                    pass

            threading.Thread(target=_drain_srv2, daemon=True).start()
            try:
                pw2_ev.wait(timeout=min(10.0, timeout))
                pw2 = pw2_box[0] if pw2_box else ""
                out["generated_password_varies"] = {
                    "kind": "exact",
                    "value": bool(password) and bool(pw2) and pw2 != password,
                }
                if bool(password) and bool(pw2) and pw2 != password:
                    substantive_signals += 1
            finally:
                try:
                    import signal

                    os.killpg(srv2.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    srv2.terminate()
                try:
                    srv2.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(srv2.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        srv2.kill()
                    try:
                        srv2.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass

        if case.get("subscribe_sse"):
            threading.Thread(target=sse_worker, daemon=True).start()
            sse_ready.wait(timeout=3.0)
            time.sleep(0.2)

        for idx, step in enumerate(case.get("steps", [])):
            sname = str(step.get("name", f"step_{idx}"))
            action = str(step.get("action", "http"))

            if action == "wait_http_contains":
                w_path = _sub_vars(str(step["path"]), ctx_vars)
                needles = [_sub_vars(str(x), ctx_vars) for x in (step.get("contains") or [])]
                wh_dead = time.monotonic() + float(step.get("timeout", 5.0))
                while time.monotonic() < wh_dead:
                    st_w, _, body_w = _http_call(
                        base, "GET", w_path, password, timeout=5.0, allow_transport_errors=(uid is not None)
                    )
                    raw_w = json.dumps(body_w) if isinstance(body_w, (dict, list)) else str(body_w)
                    if st_w == 200 and all(nd in raw_w for nd in needles):
                        break
                    time.sleep(0.2)
                continue

            if action == "wait_sse":
                needles = [_sub_vars(str(x), ctx_vars) for x in (step.get("contains") or [])]
                ws_dead = time.monotonic() + float(step.get("timeout", 5.0))
                matched = False
                while time.monotonic() < ws_dead:
                    for ev in list(sse_records):
                        if not isinstance(ev, dict):
                            continue
                        ev_type = str(ev.get("type") or "")
                        payload_obj = None
                        for pk in ("data", "properties", "payload"):
                            if isinstance(ev.get(pk), dict) and ev[pk]:
                                payload_obj = ev[pk]
                                break
                        if payload_obj is None:
                            continue
                        payload_blob = json.dumps(payload_obj, sort_keys=True)
                        if needles and needles[0] == ev_type:
                            if all(nd in payload_blob for nd in needles[1:]):
                                matched = True
                                break
                        elif all(nd in payload_blob for nd in needles):
                            matched = True
                            break
                    if matched:
                        break
                    time.sleep(0.1)
                out[f"{sname}:sse_matched"] = {"kind": "exact", "value": matched}
                if matched:
                    substantive_signals += 1
                continue

            if action == "sleep":
                time.sleep(float(step.get("seconds", 0.5)))
                continue

            if action == "wait_first_chunk":
                got = llm.first_chunk_sent.wait(timeout=float(step.get("timeout", 10.0))) if llm is not None else False
                out[f"{sname}:first_chunk"] = {"kind": "exact", "value": got}
                continue

            if action == "wait_file":
                target_f = proj / str(step["file"])
                wf_dead = time.monotonic() + float(step.get("timeout", 10.0))
                while time.monotonic() < wf_dead and not target_f.exists():
                    time.sleep(0.05)
                out[f"{sname}:exists"] = {"kind": "exact", "value": target_f.exists()}
                continue

            if action == "touch_file":
                rel_touch = str(step["file"])
                content_touch = str(step.get("content", "1"))
                if uid is not None:
                    subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            "import os, pathlib, sys; p = pathlib.Path(sys.argv[1]); p.write_text(sys.argv[2], encoding='utf-8')",
                            rel_touch,
                            content_touch,
                        ],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        timeout=10.0,
                        check=False,
                        **_popen_kwargs(uid, proj, env),
                    )
                else:
                    target_f = proj / rel_touch
                    target_f.write_text(content_touch, encoding="utf-8")
                continue

            if action == "restart":
                old_port = port
                _stop_srv_tree(srv, sigkill=bool(step.get("sigkill")))
                old_closed = _port_closed(old_port, wait_s=2.0)
                port = _free_port()
                base = f"http://127.0.0.1:{port}"
                ctx_vars["BASE_URL"] = base
                srv = start_srv(bind_port=port)
                ok_boot = _wait_server(base, password, timeout=15.0) and srv.poll() is None
                out[f"{sname}:old_port_closed"] = {"kind": "exact", "value": old_closed}
                out[f"{sname}:restarted"] = {"kind": "exact", "value": ok_boot}
                continue

            if action == "cli_api":
                args = _sub_vars(step["args"], ctx_vars)
                cmd = binary_cmd + (args if step.get("no_server_flag") else ["--server", base, *args])
                run_cwd = (proj / str(step["cwd_subdir"])) if step.get("cwd_subdir") else proj
                stdin_data: bytes | None = None
                if "stdin_var" in step:
                    stdin_data = str(ctx_vars.get(str(step["stdin_var"]), "")).encode("utf-8")
                elif "stdin_text" in step:
                    stdin_data = _sub_vars(str(step["stdin_text"]), ctx_vars).encode("utf-8")
                try:
                    r = subprocess.run(
                        cmd,
                        input=stdin_data,
                        stdin=None if stdin_data is not None else subprocess.DEVNULL,
                        capture_output=True,
                        timeout=20.0,
                        check=False,
                        **_popen_kwargs(uid, run_cwd, env),
                    )
                except subprocess.TimeoutExpired:
                    out[f"{sname}:rc"] = {"kind": "exact", "value": -1}
                    return out, True
                cli_out, cli_utf8 = _decode_strict_utf8(r.stdout[:MAX_OUTPUT_BYTES])
                cli_err, cli_err_utf8 = _decode_strict_utf8(r.stderr[:MAX_OUTPUT_BYTES])
                out[f"{sname}:rc"] = {"kind": "exact", "value": r.returncode if (cli_utf8 and cli_err_utf8) else -2}
                if r.returncode == 0 and cli_utf8 and cli_out.strip():
                    substantive_signals += 1
                if step.get("save_stdout") and cli_utf8:
                    ctx_vars[str(step["save_stdout"])] = cli_out
                if step.get("check_stdout_contains"):
                    for cidx, nd in enumerate(step["check_stdout_contains"]):
                        out[f"{sname}:out_has_{cidx}"] = {"kind": "exact", "value": cli_utf8 and (_sub_vars(str(nd), ctx_vars) in cli_out)}
                if step.get("check_stdout_not_contains"):
                    for cidx, nd in enumerate(step["check_stdout_not_contains"]):
                        out[f"{sname}:out_absent_{cidx}"] = {"kind": "exact", "value": cli_utf8 and (_sub_vars(str(nd), ctx_vars) not in cli_out)}
                if step.get("check_stderr_contains"):
                    for cidx, nd in enumerate(step["check_stderr_contains"]):
                        out[f"{sname}:err_has_{cidx}"] = {"kind": "exact", "value": cli_err_utf8 and (_sub_vars(str(nd), ctx_vars) in cli_err)}
                if step.get("check_json_valid"):
                    try:
                        parsed_j = json.loads(cli_out) if cli_utf8 else None
                        j_ok = isinstance(parsed_j, (list, dict))
                    except (json.JSONDecodeError, ValueError):
                        j_ok = False
                    out[f"{sname}:json_valid"] = {"kind": "exact", "value": j_ok}
                if step.get("check_auth_list_records"):
                    try:
                        parsed_al = json.loads(cli_out) if cli_utf8 else None
                    except (json.JSONDecodeError, ValueError):
                        parsed_al = None
                    al_ok = False
                    if isinstance(parsed_al, list) and parsed_al and all(isinstance(r, dict) for r in parsed_al):
                        # Support grouped provider records ([{id, connections: [{id, label, ...}]}])
                        # or flat credential records ([{integrationID, id, label, ...}]).
                        prov_labels: dict[str, set[str]] = {}
                        seen_conn_ids: set[str] = set()
                        recs_valid = True
                        if all(isinstance(r.get("connections"), list) for r in parsed_al):
                            for prec in parsed_al:
                                pid = prec.get("id")
                                if not isinstance(pid, str) or not pid.strip():
                                    recs_valid = False
                                    break
                                conns = prec["connections"]
                                for c in conns:
                                    if not isinstance(c, dict):
                                        recs_valid = False
                                        break
                                    cid = c.get("id")
                                    lbl = c.get("label")
                                    if not (_is_opaque_id(cid) and cid not in seen_conn_ids and isinstance(lbl, str) and lbl.strip()):
                                        recs_valid = False
                                        break
                                    seen_conn_ids.add(str(cid).strip())
                                    prov_labels.setdefault(pid, set()).add(lbl.strip())
                                if not recs_valid:
                                    break
                        else:
                            for crec in parsed_al:
                                pid = crec.get("integrationID") or crec.get("provider")
                                cid = crec.get("id")
                                lbl = crec.get("label")
                                if not (
                                    isinstance(pid, str)
                                    and pid.strip()
                                    and _is_opaque_id(cid)
                                    and cid not in seen_conn_ids
                                    and isinstance(lbl, str)
                                    and lbl.strip()
                                ):
                                    recs_valid = False
                                    break
                                seen_conn_ids.add(str(cid).strip())
                                prov_labels.setdefault(pid.strip(), set()).add(lbl.strip())
                        if recs_valid:
                            al_ok = all(
                                all(str(lbl) in prov_labels.get(str(spec_r["provider"]), set()) for lbl in (spec_r.get("labels") or []))
                                for spec_r in step["check_auth_list_records"]
                            )
                    out[f"{sname}:auth_list_ok"] = {"kind": "exact", "value": al_ok}
                    if al_ok:
                        substantive_signals += 1
                if step.get("check_auth_export_active"):
                    want_spec = step["check_auth_export_active"]
                    try:
                        parsed_exp = json.loads(cli_out) if cli_utf8 else None
                    except (json.JSONDecodeError, ValueError):
                        parsed_exp = None
                    active_ok = False
                    if isinstance(parsed_exp, list) and len(parsed_exp) == len(want_spec):
                        seen_cids: set[str] = set()
                        by_label: dict[str, tuple[bool, str]] = {}
                        all_rec_ok = True
                        for rec in parsed_exp:
                            if not isinstance(rec, dict):
                                all_rec_ok = False
                                break
                            cid = rec.get("id")
                            lbl = rec.get("label")
                            act = rec.get("active")
                            val = rec.get("value")
                            key_s = val.get("key") if isinstance(val, dict) else None
                            if not (
                                isinstance(cid, str)
                                and cid.strip()
                                and cid not in seen_cids
                                and isinstance(lbl, str)
                                and lbl.strip()
                                and isinstance(act, bool)
                                and isinstance(key_s, str)
                                and key_s.strip()
                            ):
                                all_rec_ok = False
                                break
                            seen_cids.add(cid)
                            by_label[lbl] = (act, key_s)
                        if all_rec_ok and len(by_label) == len(want_spec):
                            active_ok = True
                            for wlbl, winfo in want_spec.items():
                                got = by_label.get(str(wlbl))
                                if got is None:
                                    active_ok = False
                                    break
                                if isinstance(winfo, dict):
                                    if got[0] is not bool(winfo.get("active")) or (
                                        "key" in winfo and got[1] != str(winfo["key"])
                                    ):
                                        active_ok = False
                                        break
                                elif got[0] is not bool(winfo):
                                    active_ok = False
                                    break
                    out[f"{sname}:auth_active_ok"] = {"kind": "exact", "value": active_ok}
                if step.get("check_json"):
                    try:
                        if not cli_utf8:
                            raise json.JSONDecodeError("invalid utf8", "", 0)
                        out[f"{sname}:json"] = {"kind": "json", "value": normalize_json(json.loads(cli_out), work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])}
                    except (json.JSONDecodeError, ValueError):
                        out[f"{sname}:json"] = {"kind": "exact", "value": "INVALID_JSON"}
                continue

            if action == "poll_permission":
                ses_id = _sub_vars(step["session_id"], ctx_vars)
                want_action = str(step.get("expect_action", ""))
                want_res_sub = _sub_vars(str(step.get("expect_resource_contains", "")), ctx_vars)
                found_id = None
                for _ in range(40):
                    st_p, _, bp = _http_call(
                        base,
                        "GET",
                        f"/api/session/{ses_id}/permission?directory={ctx_vars['DIR_Q']}",
                        password,
                        allow_transport_errors=(uid is not None),
                    )
                    plist = bp.get("data") if isinstance(bp, dict) and isinstance(bp.get("data"), list) else None
                    if st_p == 200 and isinstance(plist, list) and plist:
                        for rec in plist:
                            if not isinstance(rec, dict):
                                continue
                            rid = rec.get("id")
                            rsid = rec.get("sessionID")
                            ract = rec.get("action")
                            rres = rec.get("resources")
                            if not (
                                isinstance(rid, str)
                                and rid.strip()
                                and rsid == ses_id
                                and isinstance(ract, str)
                                and ract.strip()
                                and (not want_action or ract == want_action)
                                and isinstance(rres, list)
                                and len(rres) > 0
                                and all(isinstance(r, str) and bool(r.strip()) for r in rres)
                                and (not want_res_sub or any(want_res_sub in r for r in rres))
                            ):
                                continue
                            found_id = rid.strip()
                            break
                        if found_id:
                            break
                    time.sleep(0.2)
                out[f"{sname}:found"] = {"kind": "exact", "value": found_id is not None}
                if found_id:
                    ctx_vars[step.get("save_as", "perm_id")] = found_id
                continue

            if action == "poll_form":
                ses_id = _sub_vars(step["session_id"], ctx_vars)
                want_prompt = _sub_vars(str(step.get("expect_prompt_contains", "")), ctx_vars)
                want_options = [_sub_vars(str(o), ctx_vars) for o in (step.get("expect_options") or [])]
                want_ftypes = {str(x) for x in (step.get("expect_field_types") or [])}
                select_opt = _sub_vars(str(step.get("select_option", "")), ctx_vars)
                found_id = None
                found_key = None
                found_opt_val = None
                for _ in range(40):
                    st_f, _, bf = _http_call(
                        base,
                        "GET",
                        f"/api/session/{ses_id}/form?directory={ctx_vars['DIR_Q']}",
                        password,
                        allow_transport_errors=(uid is not None),
                    )
                    flist = bf.get("data") if isinstance(bf, dict) and isinstance(bf.get("data"), list) else None
                    if st_f == 200 and isinstance(flist, list) and flist:
                        for rec in flist:
                            if not isinstance(rec, dict):
                                continue
                            raw_fid = rec.get("id")
                            if not (isinstance(raw_fid, str) and raw_fid.strip() and rec.get("sessionID") == ses_id):
                                continue
                            fields = rec.get("fields")
                            if not (isinstance(fields, list) and fields):
                                continue
                            form_texts = [
                                rec.get(k) for k in ("title", "description", "prompt") if isinstance(rec.get(k), str)
                            ]
                            for fld in fields:
                                if not isinstance(fld, dict):
                                    continue
                                fkey = fld.get("key")
                                ftype = fld.get("type")
                                if not (
                                    isinstance(fkey, str)
                                    and fkey.strip()
                                    and isinstance(ftype, str)
                                    and ftype.strip()
                                    and (not want_ftypes or ftype in want_ftypes)
                                ):
                                    continue
                                field_texts = form_texts + [
                                    fld.get(k)
                                    for k in ("title", "label", "description", "prompt", "question")
                                    if isinstance(fld.get(k), str)
                                ]
                                if want_prompt and not any(want_prompt in ft for ft in field_texts):
                                    continue
                                chosen_val = None
                                if want_options:
                                    opts = fld.get("options")
                                    if not isinstance(opts, list) or len(opts) < len(want_options):
                                        continue
                                    parsed_opts: list[tuple[str, str]] = []
                                    opts_valid = True
                                    for o in opts:
                                        if isinstance(o, str) and o.strip():
                                            ov = o.strip()
                                            parsed_opts.append((ov, ov))
                                        elif isinstance(o, dict):
                                            raw_v = o.get("value")
                                            if not isinstance(raw_v, str) or not raw_v.strip():
                                                opts_valid = False
                                                break
                                            ov = raw_v.strip()
                                            raw_l = o.get("label")
                                            ol = raw_l.strip() if isinstance(raw_l, str) and raw_l.strip() else ov
                                            parsed_opts.append((ov, ol))
                                        else:
                                            opts_valid = False
                                            break
                                    if not opts_valid:
                                        continue
                                    matched_vals: dict[str, str] = {}
                                    for wo in want_options:
                                        mv = next((ov for ov, ol in parsed_opts if ov == wo or ol == wo), None)
                                        if mv is None:
                                            break
                                        matched_vals[wo] = mv
                                    if len(matched_vals) != len(want_options):
                                        continue
                                    if len(set(matched_vals.values())) != len(want_options):
                                        continue
                                    if select_opt:
                                        chosen_val = matched_vals.get(select_opt)
                                        if chosen_val is None:
                                            chosen_val = next(
                                                (ov for ov, ol in parsed_opts if ov == select_opt or ol == select_opt),
                                                None,
                                            )
                                        if chosen_val is None:
                                            continue
                                found_id = raw_fid.strip()
                                found_key = fkey.strip()
                                found_opt_val = chosen_val
                                break
                            if found_id:
                                break
                        if found_id:
                            break
                    time.sleep(0.2)
                out[f"{sname}:found"] = {"kind": "exact", "value": bool(found_id)}
                if found_id:
                    ctx_vars[step.get("save_as", "form_id")] = found_id
                if found_key:
                    ctx_vars[step.get("save_key_as", "form_key")] = found_key
                if found_opt_val is not None and step.get("save_option_as"):
                    ctx_vars[str(step["save_option_as"])] = found_opt_val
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
                    raw_info = inner.get("info")
                    raw_msgs = inner.get("messages")
                    info = dict(raw_info) if isinstance(raw_info, dict) else {}
                    msgs = list(raw_msgs) if isinstance(raw_msgs, list) else []
                    if info and _is_opaque_id(info.get("id")) and isinstance(raw_msgs, list):
                        # Allocate collision-free 1-to-1 fresh session & message IDs so sequential IDs never collide on import
                        existing_ids: set[str] = {info["id"]}
                        for m in msgs:
                            if isinstance(m, dict):
                                for id_k in ("id", "parentID", "sessionID"):
                                    iv = m.get(id_k)
                                    if isinstance(iv, str) and iv:
                                        existing_ids.add(iv)
                        allocated_ids: set[str] = set()
                        id_map: dict[str, str] = {}
                        seq_counter = 1

                        def _alloc_fresh_id(orig: str) -> str:
                            nonlocal seq_counter
                            if orig in id_map:
                                return id_map[orig]
                            if "_" in orig:
                                pref = orig.split("_", 1)[0] + "_"
                            else:
                                pref = orig[:4]
                            while True:
                                cand = f"{pref}imp{seq_counter:06d}"
                                seq_counter += 1
                                if cand not in existing_ids and cand not in allocated_ids:
                                    allocated_ids.add(cand)
                                    id_map[orig] = cand
                                    return cand

                        orig_id = info["id"]
                        new_id = _alloc_fresh_id(orig_id)
                        for m in msgs:
                            if isinstance(m, dict):
                                mid = m.get("id")
                                if _is_opaque_id(mid):
                                    _alloc_fresh_id(mid)
                        info["id"] = new_id
                        info["title"] = str(step.get("title", "Imported Session"))
                        new_msgs = []
                        for m in msgs:
                            if isinstance(m, dict):
                                m2 = dict(m)
                                mid = m2.get("id")
                                if isinstance(mid, str) and mid in id_map:
                                    m2["id"] = id_map[mid]
                                pid = m2.get("parentID")
                                if isinstance(pid, str) and pid in id_map:
                                    m2["parentID"] = id_map[pid]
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
                if imp_id is not None and _is_opaque_id(str(imp_id)):
                    var_name = str(step.get("save_as", "imp_sid"))
                    ctx_vars[var_name] = str(imp_id).strip()
                    ctx_vars[f"{var_name}_Q"] = urllib.parse.quote(str(imp_id).strip())
                    out[f"{sname}:has_id"] = {"kind": "exact", "value": True}
                    substantive_signals += 1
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
            has_unresolved_var = bool(_VAR_RE.search(path)) or (
                raw_body is not None and bool(_VAR_RE.search(raw_body.decode("utf-8", errors="ignore")))
            ) or (body is not None and bool(_VAR_RE.search(json.dumps(body))))
            if has_unresolved_var:
                st, resp_hdrs, resp_body = 0, {}, ""
            else:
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
                    raw_response=bool(step.get("raw_response")),
                )
            http_step_count += 1
            if not has_unresolved_var and st > 0:
                body_sig = (
                    json.dumps(resp_body, sort_keys=True)[:512]
                    if isinstance(resp_body, (dict, list))
                    else str(resp_body)[:512]
                )
                distinct_http_sigs.add((st, body_sig))
            out[f"{sname}:status"] = {"kind": "exact", "value": st}
            step_pos_total = 0
            step_pos_passed = 0
            resp_ct = resp_hdrs.get("content-type", "")
            base_ct = resp_ct.split(";", 1)[0].strip().lower()
            clean_path = path.split("?", 1)[0]
            m_sid = re.search(r"/(?:experimental/)?session/([^/?]+)", clean_path)
            req_sid = m_sid.group(1) if (m_sid and m_sid.group(1) not in ("stats", "import", "active")) else ""
            m_res = re.search(r"/(?:pty|shell|persistent-pty|blob|artifacts|automation|credential)/([^/?]+)", clean_path)
            req_res_id = m_res.group(1) if (m_res and m_res.group(1) not in ("providers",)) else ""
            m_ses_exact = re.search(r"/(?:experimental/)?session/([^/?]+)$", clean_path)
            m_msg_exact = re.search(r"/(?:experimental/)?session/([^/?]+)/message/([^/?]+)$", clean_path)
            if not req_res_id and m_msg_exact:
                req_res_id = m_msg_exact.group(2)
            elif not req_res_id and m_ses_exact and m_ses_exact.group(1) not in ("stats", "import", "active"):
                req_res_id = m_ses_exact.group(1)
            if not step.get("raw_response") and not step.get("check_body"):
                env_sig = _http_envelope_sig(
                    resp_body,
                    content_type=resp_ct,
                    expected_sid=req_sid,
                    expected_res_id=req_res_id,
                    is_openapi=bool(step.get("check_openapi_paths")),
                    method=method,
                    req_body=body,
                    clean_path=clean_path,
                    status_code=st,
                )
                if env_sig != {"type": "empty"}:
                    out[f"{sname}:resp_envelope"] = {"kind": "json", "value": env_sig}
            if (
                method == "GET"
                and clean_path.endswith("/message")
                and st == 200
                and isinstance(resp_body, dict)
                and isinstance(resp_body.get("data"), list)
                and len(resp_body["data"]) >= 1
                and not step.get("check_message_records")
            ):
                auto_msg_spec: dict[str, Any] = {
                    "min_turns": 1,
                    "required_text": list(step.get("check_contains") or []),
                    "forbidden_text": list(step.get("check_not_contains") or []),
                }
                auto_ok = _validate_message_records(resp_body, auto_msg_spec, ctx_vars)
                out[f"{sname}:msg_records_valid"] = {"kind": "exact", "value": auto_ok}
                step_pos_total += 1
                if auto_ok:
                    step_pos_passed += 1
                    substantive_signals += 1
            if step.get("save_raw_as"):
                saved_raw[str(step["save_raw_as"])] = resp_body

            def _extract_single_msg_substantive(rec: Any) -> str:
                if not isinstance(rec, dict):
                    return ""
                parts_out: list[str] = []
                if isinstance(rec.get("text"), str) and rec["text"].strip():
                    parts_out.append(rec["text"])
                content = rec.get("content")
                if isinstance(content, list):
                    for p in content:
                        if not isinstance(p, dict):
                            continue
                        if p.get("type") == "text" and isinstance(p.get("text"), str) and p["text"].strip():
                            parts_out.append(p["text"])
                        elif p.get("type") in ("tool", "tool_use", "tool-use", "tool_call", "tool-call", "tool_result", "tool-result"):
                            st_o = p.get("state") if isinstance(p.get("state"), dict) else {}
                            for rk in ("content", "output", "result"):
                                rv = st_o.get(rk) if rk in st_o else p.get(rk)
                                if rv not in (None, "", [], {}):
                                    dec_t, ok_t = _decode_tool_result_content(rv)
                                    if ok_t and dec_t.strip():
                                        parts_out.append(dec_t)
                if isinstance(rec.get("outcome"), str) and rec["outcome"].strip():
                    parts_out.append(rec["outcome"])
                return "\n".join(parts_out).strip()

            for var_name, mspec in (step.get("save_message_id_matching") or {}).items():
                want_t = str(mspec.get("type", ""))
                want_c = _sub_vars(str(mspec.get("contains", "")), ctx_vars)
                found_mid = ""
                data_arr = resp_body.get("data") if isinstance(resp_body, dict) else None
                if isinstance(data_arr, list):
                    for mrec in data_arr:
                        if not isinstance(mrec, dict):
                            continue
                        if want_t and mrec.get("type") != want_t:
                            continue
                        msub = _extract_single_msg_substantive(mrec)
                        if want_c and want_c not in msub:
                            continue
                        if _is_opaque_id(mrec.get("id")):
                            found_mid = str(mrec["id"]).strip()
                            break
                saved_ok = bool(found_mid)
                out[f"{sname}:saved_{var_name}"] = {"kind": "exact", "value": saved_ok}
                step_pos_total += 1
                if saved_ok:
                    step_pos_passed += 1
                    substantive_signals += 1
                    ctx_vars[var_name] = found_mid
                    ctx_vars[f"{var_name}_Q"] = urllib.parse.quote(found_mid)

            if step.get("check_matches_listed_message"):
                mlspec = step["check_matches_listed_message"]
                src_raw = saved_raw.get(str(mlspec.get("from_raw", "")))
                target_mid = ctx_vars.get(str(mlspec.get("id_var", "")), "")
                exp_type = str(mlspec.get("expected_type", ""))
                want_c = _sub_vars(str(mlspec.get("contains", "")), ctx_vars)
                listed_rec = None
                if isinstance(src_raw, dict) and isinstance(src_raw.get("data"), list) and target_mid:
                    for item in src_raw["data"]:
                        if isinstance(item, dict) and item.get("id") == target_mid:
                            listed_rec = item
                            break
                got_data = resp_body.get("data") if isinstance(resp_body, dict) else None
                got_sub = _extract_single_msg_substantive(got_data)
                listed_sub = _extract_single_msg_substantive(listed_rec)
                ml_ok = (
                    isinstance(got_data, dict)
                    and isinstance(listed_rec, dict)
                    and bool(target_mid)
                    and got_data.get("id") == target_mid
                    and got_data.get("type") == listed_rec.get("type")
                    and (not exp_type or got_data.get("type") == exp_type)
                    and bool(got_sub)
                    and got_sub == listed_sub
                    and (not want_c or want_c in got_sub)
                )
                out[f"{sname}:msg_matches_listed"] = {"kind": "exact", "value": ml_ok}
                step_pos_total += 1
                if ml_ok:
                    step_pos_passed += 1
                    substantive_signals += 1

            for var_name, dotted in (step.get("save") or {}).items():
                val = _extract_path(resp_body, dotted)
                val_s = str(val).strip() if isinstance(val, (str, int, float)) and not isinstance(val, bool) else ""
                is_ascii_clean = bool(val_s) and all(32 < ord(ch) < 127 for ch in val_s)
                saved_ok = is_ascii_clean if var_name != "wt_dir" else (bool(val_s) and val_s.isascii())
                out[f"{sname}:saved_{var_name}"] = {"kind": "exact", "value": saved_ok}
                step_pos_total += 1
                if saved_ok:
                    step_pos_passed += 1
                    ctx_vars[var_name] = val_s
                    ctx_vars[f"{var_name}_Q"] = urllib.parse.quote(val_s)
            for rel in step.get("check_files_after") or []:
                fc = _read_confined_file(proj, rel)
                out[f"{sname}:file:{rel}"] = {
                    "kind": "exact",
                    "value": _mask_file_exact(fc, str(proj), str(home)) if fc is not None else "__MISSING__",
                }
                orig_fixture = (case.get("files") or {}).get(rel)
                if fc is not None and (orig_fixture is None or fc != orig_fixture):
                    substantive_signals += 1

            if step.get("check_distinct_from"):
                for d_idx, pair in enumerate(step["check_distinct_from"]):
                    a_val = str(_sub_vars(pair[0], ctx_vars))
                    b_val = str(_sub_vars(pair[1], ctx_vars))
                    distinct_ok = (
                        bool(a_val)
                        and bool(b_val)
                        and "${" not in a_val
                        and "${" not in b_val
                        and a_val != b_val
                    )
                    out[f"{sname}:distinct_{d_idx}"] = {"kind": "exact", "value": distinct_ok}
                    step_pos_total += 1
                    if distinct_ok:
                        step_pos_passed += 1
                        substantive_signals += 1
            if step.get("check_body"):
                if isinstance(resp_body, (dict, list)):
                    if not step.get("raw_response") and base_ct != "application/json":
                        out[f"{sname}:body"] = {"kind": "json", "value": {"__wrong_media_type__": base_ct}}
                    else:
                        out[f"{sname}:body"] = {"kind": "json", "value": normalize_json(resp_body, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])}
                else:
                    out[f"{sname}:body"] = {"kind": "text", "value": mask_text(str(resp_body)[:4000], work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])}
            if step.get("check_exact_body") is not None:
                want_eb = _sub_vars(str(step["check_exact_body"]), ctx_vars)
                eb_ok = isinstance(resp_body, str) and resp_body == want_eb
                out[f"{sname}:exact_body_ok"] = {"kind": "exact", "value": eb_ok}
                step_pos_total += 1
                if eb_ok:
                    step_pos_passed += 1
                    substantive_signals += 1
            if step.get("check_html_visible_text"):
                vis_txt = _extract_visible_html_text(resp_body) if isinstance(resp_body, str) else ""
                for hidx, nd in enumerate(step["check_html_visible_text"]):
                    h_ok = isinstance(resp_body, str) and (_sub_vars(str(nd), ctx_vars) in vis_txt)
                    out[f"{sname}:html_vis_{hidx}"] = {"kind": "exact", "value": h_ok}
                    step_pos_total += 1
                    if h_ok:
                        step_pos_passed += 1
                        substantive_signals += 1
            if step.get("check_sse_frames"):
                parsed_frames = (
                    _parse_sse_stream_lines(resp_body.splitlines(keepends=True))
                    if isinstance(resp_body, str)
                    else []
                )
                frames_ok = bool(parsed_frames)
                if frames_ok:
                    for fspec in step["check_sse_frames"]:
                        want_ft = str(fspec.get("type", ""))
                        want_fsid = _sub_vars(str(fspec.get("session_id", "")), ctx_vars) if fspec.get("session_id") else ""
                        if not any(
                            ev.get("type") == want_ft
                            and (
                                not want_fsid
                                or (
                                    "${" not in want_fsid
                                    and want_fsid
                                    in (
                                        ev.get("aggregateID"),
                                        ev.get("sessionID"),
                                        _extract_path(ev, "data.sessionID"),
                                        _extract_path(ev, "properties.sessionID"),
                                    )
                                )
                            )
                            for _, ev in parsed_frames
                        ):
                            frames_ok = False
                            break
                out[f"{sname}:sse_frames_ok"] = {"kind": "exact", "value": frames_ok}
                step_pos_total += 1
                if frames_ok:
                    step_pos_passed += 1
                    substantive_signals += 1
            if step.get("check_paths"):
                for pidx, dotted in enumerate(step["check_paths"]):
                    val = _extract_path(resp_body, dotted)
                    out[f"{sname}:path_{pidx}"] = {"kind": "json", "value": normalize_json(val, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])}
                    step_pos_total += 1
                    if val is not None:
                        step_pos_passed += 1
            if step.get("check_exact_paths"):
                for ep_idx, (dotted, expected_tpl) in enumerate(sorted(step["check_exact_paths"].items())):
                    raw_val = _extract_path(resp_body, dotted)
                    expected_val = _sub_vars(str(expected_tpl), ctx_vars)
                    exact_ok = (
                        isinstance(raw_val, str)
                        and bool(expected_val)
                        and "${" not in expected_val
                        and raw_val == expected_val
                    )
                    out[f"{sname}:exact_{ep_idx}"] = {"kind": "exact", "value": exact_ok}
                    step_pos_total += 1
                    if exact_ok:
                        step_pos_passed += 1
                        substantive_signals += 1
            if step.get("check_contains") or step.get("check_not_contains"):
                is_raw_step = bool(step.get("raw_response"))
                is_json_body = isinstance(resp_body, (dict, list))
                cleaned_body = _extract_http_contains_surface(resp_body, clean_path) if is_json_body else resp_body
                raw_s = json.dumps(cleaned_body) if is_json_body else (str(resp_body) if is_raw_step else "")
                full_raw_s = json.dumps(resp_body) if is_json_body else (str(resp_body) if is_raw_step else "")
                if step.get("check_contains"):
                    for cidx, needle in enumerate(step["check_contains"]):
                        sub_nd = _sub_vars(needle, ctx_vars)
                        val_ok = (
                            (is_json_body or is_raw_step)
                            and bool(sub_nd)
                            and "${" not in sub_nd
                            and (sub_nd in raw_s)
                        )
                        out[f"{sname}:has_{cidx}"] = {"kind": "exact", "value": val_ok}
                        step_pos_total += 1
                        if val_ok:
                            step_pos_passed += 1
                            if sub_nd not in ("data", "location") and len(sub_nd) >= 3:
                                substantive_signals += 1
                if step.get("check_not_contains"):
                    body_nontrivial = (
                        (isinstance(resp_body, dict) and bool(resp_body))
                        or (isinstance(resp_body, list) and bool(resp_body))
                        or (is_raw_step and isinstance(resp_body, str) and bool(resp_body.strip()))
                    )
                    for cidx, needle in enumerate(step["check_not_contains"]):
                        sub_nd = _sub_vars(needle, ctx_vars)
                        val_ok = (
                            body_nontrivial
                            and not has_unresolved_var
                            and bool(sub_nd)
                            and "${" not in sub_nd
                            and (sub_nd not in full_raw_s)
                            and (step_pos_total == 0 or step_pos_passed > 0)
                        )
                        out[f"{sname}:absent_{cidx}"] = {"kind": "exact", "value": val_ok}
            if step.get("check_message_records"):
                mr_ok = _validate_message_records(resp_body, step["check_message_records"], ctx_vars)
                out[f"{sname}:msg_records_ok"] = {"kind": "exact", "value": mr_ok}
                step_pos_total += 1
                if mr_ok:
                    step_pos_passed += 1
                    substantive_signals += 1
            if step.get("check_session_list_records"):
                sl_ok = _validate_session_list_records(resp_body, step["check_session_list_records"], ctx_vars)
                out[f"{sname}:session_list_ok"] = {"kind": "exact", "value": sl_ok}
                step_pos_total += 1
                if sl_ok:
                    step_pos_passed += 1
                    substantive_signals += 1
            if step.get("check_records"):
                rec_list = (
                    resp_body.get("data")
                    if isinstance(resp_body, dict) and isinstance(resp_body.get("data"), list)
                    else (resp_body if isinstance(resp_body, list) else None)
                )
                recs_ok = (
                    isinstance(rec_list, list)
                    and len(rec_list) > 0
                    and all(isinstance(r, dict) for r in rec_list)
                )
                if recs_ok and isinstance(rec_list, list):
                    for rspec in step["check_records"]:
                        want_match = rspec.get("match") or {}
                        want_contains = rspec.get("contains") or {}
                        want_nonempty = rspec.get("nonempty") or []
                        matched_rec: dict[str, Any] | None = None
                        for rec in rec_list:
                            ok_rec = True
                            for rk, rv in want_match.items():
                                sub_v = _sub_vars(rv, ctx_vars)
                                if isinstance(sub_v, str) and "${" in sub_v:
                                    ok_rec = False
                                    break
                                actual_v = _extract_path(rec, rk) if "." in rk else rec.get(rk)
                                if isinstance(sub_v, bool):
                                    if not isinstance(actual_v, bool) or actual_v is not sub_v:
                                        ok_rec = False
                                        break
                                elif actual_v != sub_v:
                                    ok_rec = False
                                    break
                            if not ok_rec:
                                continue
                            for rk, rv in want_contains.items():
                                sub_v = str(_sub_vars(rv, ctx_vars))
                                keys = rk.split("|")
                                matched_val = False
                                for cand_k in keys:
                                    actual_v = _extract_path(rec, cand_k) if "." in cand_k else rec.get(cand_k)
                                    if isinstance(actual_v, str) and sub_v in actual_v:
                                        matched_val = True
                                        break
                                if not matched_val:
                                    ok_rec = False
                                    break
                            if not ok_rec:
                                continue
                            for rk in want_nonempty:
                                actual_v = _extract_path(rec, rk) if "." in rk else rec.get(rk)
                                if isinstance(actual_v, str):
                                    if not actual_v.strip():
                                        ok_rec = False
                                        break
                                elif not actual_v:
                                    ok_rec = False
                                    break
                            if ok_rec:
                                matched_rec = rec
                                break
                        if matched_rec is None:
                            recs_ok = False
                            for save_var in (rspec.get("save") or {}):
                                out[f"{sname}:saved_{save_var}"] = {"kind": "exact", "value": False}
                            break
                        for save_var, save_path in (rspec.get("save") or {}).items():
                            sval = _extract_path(matched_rec, save_path)
                            sval_s = str(sval).strip() if isinstance(sval, (str, int, float)) and not isinstance(sval, bool) else ""
                            s_ok = _is_opaque_id(sval_s)
                            out[f"{sname}:saved_{save_var}"] = {"kind": "exact", "value": s_ok}
                            if s_ok:
                                ctx_vars[save_var] = sval_s
                                ctx_vars[f"{save_var}_Q"] = urllib.parse.quote(sval_s)
                                substantive_signals += 1
                else:
                    for rspec in step["check_records"]:
                        for save_var in (rspec.get("save") or {}):
                            out[f"{sname}:saved_{save_var}"] = {"kind": "exact", "value": False}
                out[f"{sname}:records_ok"] = {"kind": "exact", "value": recs_ok}
                step_pos_total += 1
                if recs_ok:
                    step_pos_passed += 1
                    substantive_signals += 1
            if step.get("check_diff_entries"):
                entries = (
                    resp_body.get("data")
                    if isinstance(resp_body, dict) and isinstance(resp_body.get("data"), list)
                    else (resp_body if isinstance(resp_body, list) else None)
                )
                diff_ok = isinstance(entries, list) and len(entries) > 0
                if diff_ok and isinstance(entries, list):
                    for dspec in step["check_diff_entries"]:
                        want_file = str(dspec.get("file", ""))
                        want_status = str(dspec.get("status", ""))
                        min_add = int(dspec.get("min_additions", 0))
                        min_del = int(dspec.get("min_deletions", 0))
                        patch_needles = [str(x) for x in (dspec.get("patch_contains") or [])]
                        matched = False
                        for rec in entries:
                            if not isinstance(rec, dict):
                                continue
                            fname = rec.get("file") if isinstance(rec.get("file"), str) else rec.get("path")
                            if not isinstance(fname, str) or not (fname == want_file or fname.endswith("/" + want_file)):
                                continue
                            if want_status and rec.get("status") != want_status:
                                continue
                            adds = rec.get("additions")
                            dels = rec.get("deletions")
                            if (
                                not isinstance(adds, int)
                                or isinstance(adds, bool)
                                or adds < min_add
                                or not isinstance(dels, int)
                                or isinstance(dels, bool)
                                or dels < min_del
                            ):
                                continue
                            patch_s = rec.get("patch") if isinstance(rec.get("patch"), str) else rec.get("diff")
                            if not isinstance(patch_s, str) or not patch_s.strip():
                                continue
                            if all(nd in patch_s for nd in patch_needles):
                                matched = True
                                break
                        if not matched:
                            diff_ok = False
                            break
                out[f"{sname}:diff_entries_ok"] = {"kind": "exact", "value": diff_ok}
            if step.get("check_fs_entries"):
                fspec = step["check_fs_entries"]
                loc_dir = _extract_path(resp_body, "location.directory")
                loc_ok = isinstance(loc_dir, str) and loc_dir.rstrip("/") == str(proj).rstrip("/")
                entries = resp_body.get("data") if isinstance(resp_body, dict) else None
                fs_ok = (
                    loc_ok
                    and isinstance(entries, list)
                    and len(entries) > 0
                    and all(
                        isinstance(rec, dict)
                        and isinstance(rec.get("path"), str)
                        and bool(rec["path"].strip())
                        and rec.get("type") in ("file", "directory", "symlink")
                        for rec in entries
                    )
                )
                if fs_ok and isinstance(entries, list):
                    for espec in fspec.get("entries") or []:
                        want_p = str(espec.get("path", "")).rstrip("/")
                        want_t = str(espec.get("type", ""))
                        if not any(
                            rec["path"].rstrip("/") == want_p and (not want_t or rec["type"] == want_t)
                            for rec in entries
                        ):
                            fs_ok = False
                            break
                out[f"{sname}:fs_entries_ok"] = {"kind": "exact", "value": fs_ok}
            if step.get("check_vcs_status_entries"):
                loc_dir = _extract_path(resp_body, "location.directory")
                loc_ok = isinstance(loc_dir, str) and loc_dir.rstrip("/") == str(proj).rstrip("/")
                entries = resp_body.get("data") if isinstance(resp_body, dict) else None
                vst_ok = loc_ok and isinstance(entries, list) and len(entries) > 0
                if vst_ok and isinstance(entries, list):
                    for vspec in step["check_vcs_status_entries"]:
                        want_f = str(vspec.get("file", ""))
                        want_st = str(vspec.get("status", ""))
                        min_add = int(vspec.get("min_additions", 0))
                        min_del = int(vspec.get("min_deletions", 0))
                        if not any(
                            isinstance(rec, dict)
                            and isinstance(rec.get("file"), str)
                            and (rec["file"] == want_f or rec["file"].endswith("/" + want_f))
                            and (not want_st or rec.get("status") == want_st)
                            and isinstance(rec.get("additions"), int)
                            and not isinstance(rec.get("additions"), bool)
                            and rec["additions"] >= min_add
                            and isinstance(rec.get("deletions"), int)
                            and not isinstance(rec.get("deletions"), bool)
                            and rec["deletions"] >= min_del
                            for rec in entries
                        ):
                            vst_ok = False
                            break
                out[f"{sname}:vcs_status_ok"] = {"kind": "exact", "value": vst_ok}
            if step.get("check_mcp_resources"):
                mspec = step["check_mcp_resources"]
                loc_dir = _extract_path(resp_body, "location.directory")
                loc_ok = isinstance(loc_dir, str) and loc_dir.rstrip("/") == str(proj).rstrip("/")
                data_obj = resp_body.get("data") if isinstance(resp_body, dict) else None
                resources = data_obj.get("resources") if isinstance(data_obj, dict) else None
                mres_ok = (
                    loc_ok
                    and isinstance(resources, list)
                    and all(
                        isinstance(rec, dict)
                        and isinstance(rec.get("server"), str)
                        and bool(rec["server"].strip())
                        and isinstance(rec.get("uri"), str)
                        and bool(rec["uri"].strip())
                        and isinstance(rec.get("name"), str)
                        and bool(rec["name"].strip())
                        for rec in resources
                    )
                )
                if mres_ok and isinstance(resources, list):
                    for exp_r in mspec.get("required") or []:
                        if not any(
                            rec.get("server") == exp_r.get("server")
                            and rec.get("uri") == exp_r.get("uri")
                            and (not exp_r.get("name") or rec.get("name") == exp_r.get("name"))
                            and (not exp_r.get("mimeType") or rec.get("mimeType") == exp_r.get("mimeType"))
                            for rec in resources
                        ):
                            mres_ok = False
                            break
                    absent_srvs = set(mspec.get("absent_servers") or [])
                    if absent_srvs and any(rec.get("server") in absent_srvs for rec in resources):
                        mres_ok = False
                out[f"{sname}:mcp_resources_ok"] = {"kind": "exact", "value": mres_ok}
            if step.get("check_mcp_servers"):
                mspec = step["check_mcp_servers"]
                loc_dir = _extract_path(resp_body, "location.directory")
                loc_ok = isinstance(loc_dir, str) and loc_dir.rstrip("/") == str(proj).rstrip("/")
                entries = resp_body.get("data") if isinstance(resp_body, dict) else None
                msrv_ok = (
                    loc_ok
                    and isinstance(entries, list)
                    and all(isinstance(rec, dict) and isinstance(rec.get("name"), str) for rec in entries)
                )
                if msrv_ok and isinstance(entries, list):
                    by_name = {rec["name"]: rec for rec in entries}
                    for exp_s in mspec.get("required") or []:
                        rec = by_name.get(str(exp_s.get("name", "")))
                        if rec is None:
                            msrv_ok = False
                            break
                        want_st = exp_s.get("status")
                        if want_st is not None:
                            st_obj = rec.get("status")
                            actual_st = st_obj.get("status") if isinstance(st_obj, dict) else st_obj
                            if actual_st != want_st:
                                msrv_ok = False
                                break
                    for absent_n in mspec.get("absent_names") or []:
                        if str(absent_n) in by_name:
                            msrv_ok = False
                            break
                out[f"{sname}:mcp_servers_ok"] = {"kind": "exact", "value": msrv_ok}
            if step.get("check_form_records"):
                fspec = step["check_form_records"]
                data_val = resp_body.get("data") if isinstance(resp_body, dict) else None

                def _form_matches(rec: Any, exp: dict[str, Any]) -> bool:
                    if not isinstance(rec, dict):
                        return False
                    if exp.get("id") is not None and rec.get("id") != _sub_vars(str(exp["id"]), ctx_vars):
                        return False
                    if exp.get("sessionID") is not None and rec.get("sessionID") != _sub_vars(str(exp["sessionID"]), ctx_vars):
                        return False
                    if exp.get("title") is not None and rec.get("title") != exp["title"]:
                        return False
                    if exp.get("fields") is not None:
                        flds = rec.get("fields")
                        if not isinstance(flds, list) or len(flds) < len(exp["fields"]):
                            return False
                        for ef in exp["fields"]:
                            if not any(
                                isinstance(rf, dict)
                                and rf.get("key") == ef.get("key")
                                and rf.get("type") == ef.get("type")
                                for rf in flds
                            ):
                                return False
                    st = rec.get("state")
                    if exp.get("status") is not None:
                        if not isinstance(st, dict) or st.get("status") != exp["status"]:
                            return False
                    if "answer" in exp:
                        if not isinstance(st, dict) or st.get("answer") != exp["answer"]:
                            return False
                    if exp.get("message") is not None:
                        if not isinstance(st, dict) or st.get("message") != exp["message"]:
                            return False
                    return True

                form_ok = False
                if fspec.get("single"):
                    form_ok = _form_matches(data_val, fspec["single"])
                elif isinstance(data_val, list):
                    form_ok = all(
                        isinstance(r, dict)
                        and isinstance(r.get("id"), str)
                        and bool(r["id"].strip())
                        for r in data_val
                    )
                    if form_ok:
                        for req_f in fspec.get("required") or []:
                            if not any(_form_matches(r, req_f) for r in data_val):
                                form_ok = False
                                break
                        absent_ids = {_sub_vars(str(x), ctx_vars) for x in (fspec.get("absent_ids") or [])}
                        if absent_ids and any(r["id"] in absent_ids for r in data_val):
                            form_ok = False
                out[f"{sname}:form_records_ok"] = {"kind": "exact", "value": form_ok}
            if step.get("check_config_layers"):
                layers_ok = isinstance(resp_body, list)
                cur_idx = -1
                if isinstance(resp_body, list):
                    for spec in step["check_config_layers"]:
                        want_type = spec.get("type")
                        want_suffix = str(spec.get("path_suffix", ""))
                        want_info = spec.get("info_has") or {}
                        want_keys = spec.get("info_keys") or []
                        matched_at = -1
                        for r_i in range(cur_idx + 1, len(resp_body)):
                            rec = resp_body[r_i]
                            if not isinstance(rec, dict):
                                continue
                            if want_type and rec.get("type") != want_type:
                                continue
                            r_path = mask_text(
                                str(rec.get("path", "")),
                                work_dir=str(proj),
                                home_dir=str(home),
                                tmp_dir=env["TMPDIR"],
                            )
                            if want_suffix and not r_path.endswith(want_suffix):
                                continue
                            info = rec.get("info")
                            if (want_info or want_keys) and not isinstance(info, dict):
                                continue
                            if any(
                                (_extract_path(info, k) if "." in k else info.get(k)) != v
                                for k, v in want_info.items()
                            ):
                                continue
                            if any(_extract_path(info, dk) is None for dk in want_keys):
                                continue
                            matched_at = r_i
                            break
                        if matched_at < 0:
                            layers_ok = False
                            break
                        cur_idx = matched_at
                out[f"{sname}:layers_ok"] = {"kind": "exact", "value": layers_ok}
            if step.get("check_headers"):
                for hk in step["check_headers"]:
                    out[f"{sname}:hdr_{hk.lower()}"] = {"kind": "exact", "value": hk.lower() in resp_hdrs}
            if step.get("check_header_values"):
                for hk, expected_v in step["check_header_values"].items():
                    actual_v = resp_hdrs.get(hk.lower())
                    out[f"{sname}:hdrval_{hk.lower()}"] = {"kind": "exact", "value": actual_v == expected_v}
            if step.get("check_media_type"):
                actual_mt = resp_hdrs.get("content-type", "").split(";", 1)[0].strip().lower()
                out[f"{sname}:media_type_ok"] = {"kind": "exact", "value": actual_mt == str(step["check_media_type"]).strip().lower()}
            if step.get("check_media_type_not"):
                actual_mt = resp_hdrs.get("content-type", "").split(";", 1)[0].strip().lower()
                out[f"{sname}:media_type_not_ok"] = {"kind": "exact", "value": bool(actual_mt) and actual_mt != str(step["check_media_type_not"]).strip().lower()}
            if step.get("check_openapi_paths"):
                out.update(_evaluate_openapi_doc(resp_body, list(step["check_openapi_paths"]), sname))
            if step.get("check_min_len"):
                target = _extract_path(resp_body, step["check_min_len"]["path"]) if step["check_min_len"].get("path") else resp_body
                actual_len = len(target) if isinstance(target, (list, dict, str)) else -1
                out[f"{sname}:min_len"] = {"kind": "exact", "value": actual_len >= int(step["check_min_len"]["min"])}
            if step.get("check_max_len"):
                target = _extract_path(resp_body, step["check_max_len"]["path"]) if step["check_max_len"].get("path") else resp_body
                actual_len = len(target) if isinstance(target, (list, dict, str)) else 999999
                out[f"{sname}:max_len"] = {"kind": "exact", "value": actual_len <= int(step["check_max_len"]["max"])}
            if step.get("check_min_num"):
                target = _extract_path(resp_body, step["check_min_num"]["path"])
                actual_ok = isinstance(target, (int, float)) and not isinstance(target, bool) and target >= float(step["check_min_num"]["min"])
                out[f"{sname}:min_num"] = {"kind": "exact", "value": actual_ok}
            if step.get("check_min_nums"):
                for mn_idx, spec in enumerate(step["check_min_nums"]):
                    target = _extract_path(resp_body, spec["path"])
                    actual_ok = isinstance(target, (int, float)) and not isinstance(target, bool) and target >= float(spec["min"])
                    out[f"{sname}:min_num_{mn_idx}"] = {"kind": "exact", "value": actual_ok}
                    step_pos_total += 1
                    if actual_ok:
                        step_pos_passed += 1
                        substantive_signals += 1
            for extra_ok_k in (
                f"{sname}:diff_entries_ok",
                f"{sname}:fs_entries_ok",
                f"{sname}:vcs_status_ok",
                f"{sname}:mcp_resources_ok",
                f"{sname}:mcp_servers_ok",
                f"{sname}:form_records_ok",
                f"{sname}:layers_ok",
                f"{sname}:min_len",
                f"{sname}:min_num",
                f"{sname}:oapi_ver_3_1",
            ):
                if extra_ok_k in out:
                    step_pos_total += 1
                    if out[extra_ok_k]["value"] is True:
                        step_pos_passed += 1
                        if extra_ok_k == f"{sname}:min_len":
                            ml_target = _extract_path(resp_body, step["check_min_len"]["path"]) if step["check_min_len"].get("path") else resp_body
                            if isinstance(ml_target, list) or (isinstance(ml_target, dict) and len(ml_target) >= 5):
                                substantive_signals += 1
                        else:
                            substantive_signals += 1
            if st == 200 and step_pos_total > 0 and step_pos_passed == 0:
                out[f"{sname}:status"] = {"kind": "exact", "value": -3}

        if case.get("subscribe_sse"):
            time.sleep(0.3)
            stop_sse.set()
            out["sse_content_type_ok"] = {"kind": "exact", "value": bool(sse_ct_ok_box[0])}
            # Exclude async background catalog refresh notifications that depend on startup timing
            stable_sse_events = sorted({et for et in sse_events if et != "models-dev.refreshed"})
            out["sse_events"] = {"kind": "set_superset", "value": stable_sse_events}

            def _sse_payload_dict(ev: Any) -> dict[str, Any] | None:
                if not isinstance(ev, dict):
                    return None
                for pk in ("data", "properties", "payload", "session"):
                    pv = ev.get(pk)
                    if isinstance(pv, dict) and bool(pv):
                        return pv
                return None

            def _sse_has_str(d: dict[str, Any], *keys: str) -> bool:
                for k in keys:
                    v = d.get(k)
                    if isinstance(v, str) and v.strip():
                        return True
                return False

            def _sse_extract_sid(d: dict[str, Any]) -> str:
                for k in ("sessionID", "sessionId", "session_id"):
                    v = d.get(k)
                    if isinstance(v, str) and v.strip():
                        return v.strip()
                nested = d.get("session")
                if isinstance(nested, dict) and isinstance(nested.get("id"), str) and nested["id"].strip():
                    return nested["id"].strip()
                if isinstance(d.get("id"), str) and d["id"].strip():
                    return d["id"].strip()
                return ""

            def _sse_extract_call_id(d: dict[str, Any]) -> str:
                for k in ("callID", "toolCallID", "callId", "id"):
                    v = d.get(k)
                    if isinstance(v, str) and v.strip():
                        return v.strip()
                return ""

            sse_check = case.get("sse_check")
            want_sid_for_sse = (
                ctx_vars.get(str(sse_check.get("session_var") or ""), "")
                if isinstance(sse_check, dict)
                else ""
            )
            observed_sids: set[str] = {
                str(v).strip()
                for k, v in ctx_vars.items()
                if (k == "sid" or k.startswith("sid_") or k.endswith("_sid")) and isinstance(v, str) and v.strip()
            }
            if want_sid_for_sse:
                observed_sids.add(want_sid_for_sse)
            if not observed_sids:
                for i, ev in enumerate(sse_records):
                    if sse_events[i] == "session.created":
                        csid = _sse_extract_sid(_sse_payload_dict(ev) or {})
                        if csid:
                            observed_sids.add(csid)

            started_tool_names: dict[tuple[str, str], str] = {}
            called_tool_keys: set[tuple[str, str]] = set()
            for i, ev in enumerate(sse_records):
                et_i = sse_events[i]
                if et_i != "session.tool.input.started":
                    continue
                pd_i = _sse_payload_dict(ev) or {}
                sid_i = _sse_extract_sid(pd_i)
                cid_i = _sse_extract_call_id(pd_i)
                if not (sid_i and cid_i) or (observed_sids and sid_i not in observed_sids):
                    continue
                tname = pd_i.get("tool") or pd_i.get("name") or pd_i.get("toolName") or ""
                if isinstance(tname, dict):
                    tname = tname.get("name") or tname.get("id") or ""
                if isinstance(tname, str) and tname.strip():
                    started_tool_names[(sid_i, cid_i)] = tname.strip()
            for i, ev in enumerate(sse_records):
                et_i = sse_events[i]
                if et_i != "session.tool.called":
                    continue
                pd_i = _sse_payload_dict(ev) or {}
                sid_i = _sse_extract_sid(pd_i)
                cid_i = _sse_extract_call_id(pd_i)
                if not (sid_i and cid_i) or (observed_sids and sid_i not in observed_sids):
                    continue
                has_tool_or_input = (
                    _sse_has_str(pd_i, "tool", "name", "toolName")
                    or (isinstance(pd_i.get("tool"), dict) and _sse_has_str(pd_i["tool"], "name", "id"))
                    or isinstance(pd_i.get("input"), dict)
                    or ((sid_i, cid_i) in started_tool_names)
                )
                if has_tool_or_input:
                    called_tool_keys.add((sid_i, cid_i))

            def _substantive_result_val(val: Any) -> bool:
                if isinstance(val, str):
                    return bool(val.strip())
                if isinstance(val, list):
                    return any(_substantive_result_val(x) for x in val)
                if isinstance(val, dict):
                    non_content_keys = {
                        "type",
                        "kind",
                        "role",
                        "state",
                        "status",
                        "ok",
                        "done",
                        "success",
                        "format",
                        "mime",
                        "mimetype",
                        "id",
                        "name",
                    }
                    for rk, rv in val.items():
                        if str(rk).lower() in non_content_keys:
                            continue
                        if _substantive_result_val(rv):
                            return True
                        if isinstance(rv, (int, float)) and not isinstance(rv, bool):
                            return True
                    return False
                return False

            def _meaningful_error_val(val: Any) -> bool:
                if isinstance(val, bool) or val is None:
                    return False
                if isinstance(val, str):
                    return bool(val.strip())
                if isinstance(val, dict):
                    return any(
                        str(k).lower() not in ("type", "kind") and isinstance(v, str) and bool(v.strip())
                        for k, v in val.items()
                    )
                return False

            def _has_num_usage(obj: Any, *, positive_only: bool = False, in_tokens: bool = False) -> bool:
                if isinstance(obj, dict):
                    for uk, uv in obj.items():
                        uk_l = str(uk).lower()
                        is_token_key = (
                            "token" in uk_l
                            or uk_l in ("input", "output", "total", "prompt", "completion")
                            or (not positive_only and uk_l == "reasoning")
                            or (in_tokens and uk_l in ("read", "write", "cached") and not positive_only)
                        )
                        if (
                            isinstance(uv, (int, float))
                            and not isinstance(uv, bool)
                            and ((uv > 0) if positive_only else (uv >= 0))
                            and is_token_key
                        ):
                            return True
                        if isinstance(uv, dict) and _has_num_usage(
                            uv,
                            positive_only=positive_only,
                            in_tokens=in_tokens or ("token" in uk_l) or uk_l in ("usage", "cache"),
                        ):
                            return True
                return False

            def _sse_event_struct_ok(et: str, pdict: dict[str, Any] | None) -> bool:
                if not isinstance(pdict, dict) or not pdict:
                    return False
                if set(pdict.keys()) in ({"ok"}, {"log"}):
                    return False
                esid = ""
                if et.startswith("session."):
                    esid = _sse_extract_sid(pdict)
                    if not esid:
                        return False
                    if observed_sids and et != "session.created" and esid not in observed_sids:
                        return False
                if et == "session.tool.called":
                    cid_v = _sse_extract_call_id(pdict)
                    return bool(esid and cid_v) and ((esid, cid_v) in called_tool_keys)
                if et == "session.tool.success":
                    cid_v = _sse_extract_call_id(pdict)
                    call_linked = bool(esid and cid_v) and ((esid, cid_v) in called_tool_keys)
                    has_res = any(
                        _substantive_result_val(pdict.get(k))
                        for k in ("output", "result", "content")
                    )
                    return call_linked and has_res
                if et == "session.tool.failed":
                    cid_v = _sse_extract_call_id(pdict)
                    call_linked = bool(esid and cid_v) and ((esid, cid_v) in called_tool_keys)
                    has_err = any(
                        _meaningful_error_val(pdict.get(k))
                        for k in ("error", "message", "reason", "output")
                    )
                    return call_linked and has_err
                if et == "session.usage.updated":
                    return _has_num_usage(pdict, positive_only=False)
                if et == "permission.asked":
                    has_pid = _sse_has_str(pdict, "id", "requestID", "permissionID")
                    has_sid = _sse_has_str(pdict, "sessionID", "sessionId")
                    psid = _sse_extract_sid(pdict)
                    sid_ok = (not observed_sids) or (psid in observed_sids)
                    has_act = _sse_has_str(pdict, "action", "tool", "permission", "type")
                    return has_pid and has_sid and sid_ok and has_act
                if et == "permission.replied":
                    has_pid = _sse_has_str(pdict, "id", "requestID", "permissionID")
                    has_dec = _sse_has_str(pdict, "decision", "reply", "response", "action") or isinstance(
                        pdict.get("approved"), bool
                    )
                    return has_pid and has_dec
                if et == "filesystem.changed":
                    has_path = _sse_has_str(pdict, "path", "file", "relativePath") or (
                        isinstance(pdict.get("paths"), list) and any(isinstance(x, str) and x.strip() for x in pdict["paths"])
                    ) or (
                        isinstance(pdict.get("files"), list) and any(isinstance(x, str) and x.strip() for x in pdict["files"])
                    )
                    return has_path
                return True

            lifecycle_ev_indices = [
                i
                for i, et in enumerate(sse_events)
                if et.startswith(("session.", "permission.", "filesystem."))
            ]
            usage_ev_indices = [i for i, et in enumerate(sse_events) if et == "session.usage.updated"]
            usage_positive_ok = (not usage_ev_indices) or any(
                _has_num_usage(_sse_payload_dict(sse_records[i]) or {}, positive_only=True)
                for i in usage_ev_indices
            )
            if lifecycle_ev_indices:
                has_payload = usage_positive_ok and all(
                    _sse_event_struct_ok(sse_events[i], _sse_payload_dict(sse_records[i]))
                    for i in lifecycle_ev_indices
                )
            else:
                has_payload = any(_sse_payload_dict(ev) is not None for ev in sse_records)
            out["sse_has_payload"] = {"kind": "exact", "value": has_payload}
            tool_ev_indices = [
                i for i, et in enumerate(sse_events) if et in ("session.tool.called", "session.tool.success", "session.tool.failed")
            ]
            if tool_ev_indices:
                out["sse_tool_lifecycle_ok"] = {
                    "kind": "exact",
                    "value": all(_sse_event_struct_ok(sse_events[i], _sse_payload_dict(sse_records[i])) for i in tool_ev_indices),
                }
            if usage_ev_indices:
                out["sse_usage_ok"] = {
                    "kind": "exact",
                    "value": usage_positive_ok and all(
                        _sse_event_struct_ok(sse_events[i], _sse_payload_dict(sse_records[i])) for i in usage_ev_indices
                    ),
                }
            if isinstance(sse_check, dict):
                payload_blobs = [
                    json.dumps(_strip_log_only_stubs(_sse_payload_dict(ev) or {}), sort_keys=True)
                    for ev in sse_records
                ]
                if sse_check.get("session_var"):
                    want_sid = ctx_vars.get(str(sse_check["session_var"]), "")
                    out["sse_corr_session"] = {
                        "kind": "exact",
                        "value": bool(want_sid) and any(
                            _sse_extract_sid(_sse_payload_dict(ev) or {}) == want_sid
                            for ev in sse_records
                        ),
                    }
                for cidx, needle in enumerate(sse_check.get("contains") or []):
                    sub_needle = _sub_vars(str(needle), ctx_vars)
                    out[f"sse_payload_has_{cidx}"] = {
                        "kind": "exact",
                        "value": bool(sub_needle) and "${" not in sub_needle and any(sub_needle in b for b in payload_blobs),
                    }
                if sse_check.get("required_event_payloads"):
                    req_ev_ok = True
                    for ev_spec in sse_check["required_event_payloads"]:
                        want_et = str(ev_spec.get("type", ""))
                        want_nds = [_sub_vars(str(x), ctx_vars) for x in (ev_spec.get("contains") or [])]
                        if any("${" in nd for nd in want_nds):
                            req_ev_ok = False
                            break
                        found_ev = False
                        for i, ev in enumerate(sse_records):
                            if sse_events[i] != want_et:
                                continue
                            pdict = _sse_payload_dict(ev)
                            if not _sse_event_struct_ok(want_et, pdict):
                                continue
                            pblob = json.dumps(_strip_log_only_stubs(pdict), sort_keys=True)
                            if all(nd in pblob for nd in want_nds):
                                found_ev = True
                                break
                        if not found_ev:
                            req_ev_ok = False
                            break
                    out["sse_required_payloads_ok"] = {"kind": "exact", "value": req_ev_ok}
                    if req_ev_ok:
                        substantive_signals += 1
                if sse_check.get("distinct_deltas"):
                    want_sid = ctx_vars.get(str(sse_check.get("session_var") or ""), "")
                    needles = [_sub_vars(str(x), ctx_vars) for x in sse_check["distinct_deltas"]]
                    want_full_text = _sub_vars(str(sse_check.get("expected_text") or ""), ctx_vars)
                    # Correlate started -> distinct ordered deltas -> ended on the SAME (sessionID, assistantMessageID, ordinal)
                    by_key: dict[tuple[str, int], dict[str, Any]] = {}
                    for i, ev in enumerate(sse_records):
                        et = sse_events[i]
                        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
                        esid = str(data.get("sessionID") or "")
                        amid = str(data.get("assistantMessageID") or "")
                        ord_v = data.get("ordinal")
                        if not esid or (want_sid and esid != want_sid) or not amid or not isinstance(ord_v, int):
                            continue
                        bucket = by_key.setdefault((amid, ord_v), {"started": None, "deltas": [], "ended": None})
                        if et == "session.text.started" and bucket["started"] is None:
                            bucket["started"] = i
                        elif et == "session.text.delta" and isinstance(data.get("delta"), str):
                            bucket["deltas"].append((i, data["delta"]))
                        elif et == "session.text.ended" and isinstance(data.get("text"), str):
                            bucket["ended"] = (i, data["text"])
                    corr_ok = False
                    for bkey, bucket in by_key.items():
                        if sse_gate_needle and bkey != sse_gate_bucket_box[0]:
                            continue
                        st_i = bucket["started"]
                        deltas = bucket["deltas"]
                        en = bucket["ended"]
                        if st_i is None or en is None or len(deltas) < len(needles):
                            continue
                        en_i, en_text = en
                        # Verify incremental multi-delta progress across ordered needles regardless of chunk splits
                        accum = ""
                        char_pos = 0
                        prev_delta_j = -1
                        matched_indices: list[int] = []
                        delta_bounds: list[tuple[int, int, int]] = []
                        for j, (ev_idx, dtxt) in enumerate(deltas):
                            accum += dtxt
                            delta_bounds.append((j, ev_idx, len(accum)))
                        for nd in needles:
                            c_idx = accum.find(nd, char_pos)
                            if c_idx < 0:
                                matched_indices = []
                                break
                            end_char = c_idx + len(nd)
                            comp_j = next((j for j, _, end_len in delta_bounds if end_len >= end_char), -1)
                            if comp_j <= prev_delta_j:
                                matched_indices = []
                                break
                            prev_delta_j = comp_j
                            char_pos = end_char
                            matched_indices.append(delta_bounds[comp_j][1])
                        reconstructed = accum
                        if (
                            len(matched_indices) == len(needles)
                            and st_i < matched_indices[0]
                            and matched_indices[-1] < en_i
                            and reconstructed == en_text
                            and (not want_full_text or reconstructed == want_full_text)
                        ):
                            corr_ok = True
                            break
                    out["sse_distinct_deltas_ok"] = {"kind": "exact", "value": corr_ok}
                    if corr_ok:
                        substantive_signals += 1
                if sse_gate_needle:
                    out["sse_gate_released_in_time"] = {
                        "kind": "exact",
                        "value": bool(llm is not None and llm.gate_released_before_timeout is True),
                    }
                if sse_check.get("check_delta_before_idle"):
                    first_delta = next(
                        (i for i, et in enumerate(sse_events) if "delta" in et.lower() or "first-token" in et.lower()),
                        -1,
                    )
                    last_terminal = max(
                        (i for i, et in enumerate(sse_events) if any(w in et.lower() for w in ("succeeded", "ended", "idle", "completed"))),
                        default=-1,
                    )
                    out["sse_order_ok"] = {"kind": "exact", "value": first_delta >= 0 and last_terminal > first_delta}

        if llm is not None and case.get("check_llm_request_contains"):
            all_req_text = json.dumps(llm.requests)
            for idx, needle in enumerate(case["check_llm_request_contains"]):
                has_nd = str(needle) in all_req_text
                out[f"llm_req_has_{idx}"] = {"kind": "exact", "value": has_nd}
                if has_nd:
                    substantive_signals += 1
        if llm is not None and case.get("check_tool_results_contain"):
            tr_map: dict[str, str] = {}
            for rq in llm.requests:
                body = rq.get("body") if isinstance(rq, dict) else None
                if not isinstance(body, dict):
                    continue
                msgs = body.get("messages")
                if isinstance(msgs, list):
                    for m in msgs:
                        if isinstance(m, dict) and m.get("role") == "tool" and isinstance(m.get("tool_call_id"), str):
                            dec_c, ok_c = _decode_tool_result_content(m.get("content"))
                            tr_map[m["tool_call_id"]] = dec_c if ok_c else ""
                        elif isinstance(m, dict) and isinstance(m.get("content"), list):
                            for part in m["content"]:
                                if isinstance(part, dict) and part.get("type") == "tool_result" and isinstance(part.get("tool_use_id"), str):
                                    dec_c, ok_c = _decode_tool_result_content(part.get("content"))
                                    tr_map[part["tool_use_id"]] = dec_c if ok_c else ""
                inp = body.get("input")
                if isinstance(inp, list):
                    for item in inp:
                        if isinstance(item, dict) and item.get("type") == "function_call_output" and isinstance(item.get("call_id"), str):
                            dec_c, ok_c = _decode_tool_result_content(item.get("output"))
                            tr_map[item["call_id"]] = dec_c if ok_c else ""
            for tid, needle in sorted(case["check_tool_results_contain"].items()):
                tr_ok = str(needle) in tr_map.get(str(tid), "")
                out[f"tool_res_has:{tid}"] = {"kind": "exact", "value": tr_ok}
                if tr_ok:
                    substantive_signals += 1
        if llm is not None:
            srv_script_tools = _collect_script_tool_names(case.get("llm_script"))
            if srv_script_tools and llm.requests:
                seen_srv_tids: set[str] = set()
                for rq in llm.requests:
                    b_rq = rq.get("body") if isinstance(rq, dict) else None
                    if not isinstance(b_rq, dict):
                        continue
                    for m in b_rq.get("messages") if isinstance(b_rq.get("messages"), list) else []:
                        if isinstance(m, dict) and m.get("role") == "tool" and isinstance(m.get("tool_call_id"), str):
                            seen_srv_tids.add(m["tool_call_id"])
                        elif isinstance(m, dict) and isinstance(m.get("content"), list):
                            for p in m["content"]:
                                if isinstance(p, dict) and p.get("type") == "tool_result" and isinstance(p.get("tool_use_id"), str):
                                    seen_srv_tids.add(p["tool_use_id"])
                    for item in b_rq.get("input") if isinstance(b_rq.get("input"), list) else []:
                        if isinstance(item, dict) and item.get("type") == "function_call_output" and isinstance(item.get("call_id"), str):
                            seen_srv_tids.add(item["call_id"])
                out["llm_tool_pairing_ok"] = {
                    "kind": "exact",
                    "value": _validate_llm_tool_pairing(llm.requests, srv_script_tools, seen_srv_tids),
                }

        if case.get("check_git_repo"):
            gr = subprocess.run(
                ["git", "rev-parse", "--is-inside-work-tree"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                **_popen_kwargs(uid, proj, env),
            )
            out["git_repo_initialized"] = {
                "kind": "exact",
                "value": (proj / ".git").is_dir() and gr.returncode == 0 and gr.stdout.strip() == "true",
            }
            if out["git_repo_initialized"]["value"]:
                substantive_signals += 1

        if case.get("check_sqlite_db"):
            # Quiesce candidate/gold server BEFORE snapshotting & inspecting SQLite so root never
            # touches live candidate-owned directories or creates WAL/SHM sidecars in home.
            _stop_srv_tree(srv, sigkill=False)
            snap_dir = Path(tempfile.mkdtemp(prefix="oc-sqlsnap-"))
            rest_home: Path | None = None
            try:
                db_exists, db_valid = _inspect_sqlite_db(home, uid=uid, snapshot_dir=snap_dir)
                out["sqlite_db_exists"] = {"kind": "exact", "value": db_exists}
                out["sqlite_db_valid"] = {"kind": "exact", "value": db_valid}
                if db_exists and db_valid:
                    substantive_signals += 1
                restore_cfg = case.get("check_sqlite_restore")
                if isinstance(restore_cfg, dict) and db_exists and db_valid:
                    # Behavioral verification: restore from the verifier-owned snapshot into a fresh
                    # root-created HOME outside candidate-owned home.parent, fresh TMPDIR, and pristine
                    # project fixtures at the same logical path.
                    rest_home = Path(tempfile.mkdtemp(prefix="oc-sqlrest-"))
                    rest_data_dir = rest_home / ".local" / "share" / "opencode"
                    rest_data_dir.mkdir(parents=True, exist_ok=True)
                    rest_tmp = rest_home / "tmp"
                    rest_tmp.mkdir(parents=True, exist_ok=True)
                    for fname in ("opencode.db", "opencode.db-wal", "opencode.db-shm"):
                        sf = snap_dir / fname
                        if sf.is_file() and not sf.is_symlink():
                            shutil.copy2(sf, rest_data_dir / fname)
                    # Remove prior HOME, prior TMPDIR, and replace proj with pristine fixture snapshot
                    shutil.rmtree(home, ignore_errors=True)
                    old_tmp = Path(env["TMPDIR"])
                    if old_tmp.exists():
                        shutil.rmtree(old_tmp, ignore_errors=True)
                    pristine_proj = Path(ctx_vars["_PRISTINE_PROJ"]) if ctx_vars.get("_PRISTINE_PROJ") else (home.parent / ".pristine_proj")
                    if pristine_proj.is_dir():
                        shutil.rmtree(proj, ignore_errors=True)
                        shutil.copytree(pristine_proj, proj, symlinks=True)
                    if uid is not None:
                        subprocess.run(["chown", "-R", f"{uid}:{uid}", str(rest_home), str(proj)], check=False)
                    env_rest = dict(env)
                    env_rest["HOME"] = str(rest_home)
                    env_rest["TMPDIR"] = str(rest_tmp)
                    env_rest["XDG_DATA_HOME"] = str(rest_home / ".local" / "share")
                    env_rest["XDG_CONFIG_HOME"] = str(rest_home / ".config")
                    env_rest["XDG_CACHE_HOME"] = str(rest_home / ".cache")
                    env_rest["XDG_STATE_HOME"] = str(rest_home / ".local" / "state")
                    port_r = _free_port()
                    base_r = f"http://127.0.0.1:{port_r}"
                    srv_r = start_srv(bind_port=port_r, srv_env=env_rest)
                    try:
                        ok_r = _wait_server(base_r, password, timeout=15.0) and srv_r.poll() is None
                        out["sqlite_restore_boot"] = {"kind": "exact", "value": ok_r}
                        r_path = _sub_vars(str(restore_cfg["path"]), ctx_vars)
                        st_r, _, body_r = _http_call(
                            base_r, "GET", r_path, password, timeout=15.0, allow_transport_errors=(uid is not None)
                        )
                        out["sqlite_restore_status"] = {"kind": "exact", "value": st_r}
                        if restore_cfg.get("check_message_records"):
                            out["sqlite_restore_msg_records_ok"] = {
                                "kind": "exact",
                                "value": _validate_message_records(body_r, restore_cfg["check_message_records"], ctx_vars),
                            }
                        else:
                            raw_r = json.dumps(body_r) if isinstance(body_r, (dict, list)) else str(body_r)
                            for ridx, nd in enumerate(restore_cfg.get("contains") or []):
                                out[f"sqlite_restore_has_{ridx}"] = {"kind": "exact", "value": _sub_vars(str(nd), ctx_vars) in raw_r}
                    finally:
                        _stop_srv_tree(srv_r, sigkill=False)
            finally:
                shutil.rmtree(snap_dir, ignore_errors=True)
                if rest_home is not None:
                    shutil.rmtree(rest_home, ignore_errors=True)

        if case.get("check_mcp_config_json"):
            cfg_txt = _read_confined_file(proj, "opencode.json")
            try:
                cfg_obj = json.loads(cfg_txt) if cfg_txt is not None else None
            except (json.JSONDecodeError, ValueError):
                cfg_obj = None
            mcp_obj = cfg_obj.get("mcp") if isinstance(cfg_obj, dict) else None
            mcp_srv_cfg = mcp_obj.get("servers") if isinstance(mcp_obj, dict) else None
            norm_mcp = normalize_json(mcp_srv_cfg, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
            if ctx_vars.get("STDIO_MCP"):
                norm_mcp = json.loads(json.dumps(norm_mcp).replace(ctx_vars["STDIO_MCP"], "/STDIO_MCP"))
            out["mcp_config_servers"] = {"kind": "json", "value": norm_mcp}

        for rel in case.get("check_files", []):
            content = _read_confined_file(proj, rel)
            out[f"file:{rel}"] = {
                "kind": "exact",
                "value": _mask_file_exact(content, str(proj), str(home)) if content is not None else "__MISSING__",
            }
        non_constant_http = (http_step_count < 2) or (len(distinct_http_sigs) >= 2)
        out["server_substantive_ok"] = {
            "kind": "exact",
            "value": (substantive_signals > 0) and non_constant_http,
        }
        return out, False
    finally:
        stop_sse.set()
        if sse_gate_needle:
            sse_gate_file.write_text("go", encoding="utf-8")
        _stop_srv_tree(srv, sigkill=False)


def _run_acp_case(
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
    proc = subprocess.Popen(
        binary_cmd + ["acp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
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
        bad_stdout_lines = 0
        valid_v2_responses = 0
        acp_completed_tool_ids: set[str] = set()

        def _extract_acp_tool_output(upd: dict[str, Any]) -> str:
            """Extract substantive tool result text strictly from ACP output/content fields (never rawInput, input, title, or metadata)."""
            _skip_k = frozenset({"rawInput", "input", "title", "locations", "metadata", "type", "toolCallId", "sessionUpdate", "status", "name", "kind"})
            parts_o: list[str] = []

            def _walk(v: Any) -> None:
                if isinstance(v, str):
                    if v.strip():
                        parts_o.append(v)
                elif isinstance(v, (int, float)) and not isinstance(v, bool):
                    parts_o.append(str(v))
                elif isinstance(v, list):
                    for it in v:
                        _walk(it)
                elif isinstance(v, dict):
                    if isinstance(v.get("text"), str) and v["text"].strip():
                        parts_o.append(v["text"])
                    elif "content" in v and v["content"] not in (None, "", [], {}):
                        _walk(v["content"])
                    elif isinstance(v.get("output"), str) and v["output"].strip():
                        parts_o.append(v["output"])
                    else:
                        filt = {k: val for k, val in v.items() if k not in _skip_k and val not in (None, "", [], {})}
                        if filt:
                            parts_o.append(json.dumps(filt, sort_keys=True))

            for rk in ("content", "rawOutput", "output", "result"):
                if rk in upd and upd[rk] is not None:
                    _walk(upd[rk])
            return "\n".join(parts_o)

        def _extract_acp_tool_path(upd: dict[str, Any]) -> str:
            chunks_p: list[str] = []
            for pk in ("locations", "rawInput", "input", "title"):
                if pk in upd and upd[pk] is not None:
                    chunks_p.append(json.dumps(upd[pk], sort_keys=True) if not isinstance(upd[pk], str) else upd[pk])
            return "\n".join(chunks_p)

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
            notif_objs: list[dict[str, Any]] = []
            notifs_valid_v2 = True
            matched_resp: dict[str, Any] | None = None
            cancel_after = req_spec.get("cancel_after_s")
            cancel_on_needle = req_spec.get("cancel_on_notif_contains")
            cancel_sent = False
            cancel_triggered_by_agent = False
            cancel_sid = str(_sub_vars(req_spec.get("cancel_session_id", "${acp_sid}"), ctx_vars))
            cancel_deadline = (time.time() + float(cancel_after)) if cancel_after is not None else None
            deadline = time.time() + float(req_spec.get("wait", 15.0))

            def _acp_stream_text(
                objs: list[dict[str, Any]],
                *,
                session_id: str = "",
                updates: tuple[str, ...] = ("agent_message_chunk",),
            ) -> str:
                chunks: dict[str, list[str]] = {}
                for m in objs:
                    if m.get("method") != "session/update":
                        continue
                    params = m.get("params")
                    if not isinstance(params, dict):
                        continue
                    if session_id and params.get("sessionId") != session_id:
                        continue
                    upd = params.get("update")
                    if not isinstance(upd, dict):
                        continue
                    su = upd.get("sessionUpdate")
                    cobj = upd.get("content")
                    if su in updates and isinstance(cobj, dict):
                        txt = cobj.get("text")
                        if isinstance(txt, str):
                            chunks.setdefault(su, []).append(txt)
                return "\n".join("".join(v) for v in chunks.values())

            while time.time() < deadline:
                should_cancel = False
                triggered_by_agent = False
                if not cancel_sent and (cancel_deadline is not None or cancel_on_needle is not None):
                    if cancel_on_needle is not None:
                        needle_s = str(_sub_vars(cancel_on_needle, ctx_vars))
                        agent_so_far = _acp_stream_text(
                            notif_objs,
                            session_id=cancel_sid if (cancel_sid and "${" not in cancel_sid) else "",
                            updates=("agent_message_chunk",),
                        )
                        if needle_s in agent_so_far:
                            should_cancel = True
                            triggered_by_agent = True
                        elif cancel_deadline is not None and time.time() >= cancel_deadline:
                            should_cancel = True
                    elif cancel_deadline is not None and (time.time() >= cancel_deadline or notifications):
                        should_cancel = True
                if should_cancel:
                    try:
                        proc.stdin.write(
                            json.dumps({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": cancel_sid}}) + "\n"
                        )
                        proc.stdin.flush()
                        cancel_sent = True
                        if triggered_by_agent:
                            cancel_triggered_by_agent = True
                    except BrokenPipeError:
                        break
                rem = min(0.15, max(0.05, deadline - time.time())) if ((cancel_deadline is not None or cancel_on_needle is not None) and not cancel_sent) else max(0.05, deadline - time.time())
                try:
                    line = line_q.get(timeout=rem)
                except queue.Empty:
                    if cancel_deadline is not None and time.time() < deadline:
                        continue
                    break
                if line is None:
                    break
                line = line.strip()
                if not line:
                    continue
                if not line.startswith("{"):
                    bad_stdout_lines += 1
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    bad_stdout_lines += 1
                    continue
                if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                    bad_stdout_lines += 1
                    continue
                has_res = "result" in msg
                has_err = "error" in msg
                if "method" not in msg and msg.get("id") == req_id and req_id is not None:
                    if has_res == has_err:
                        bad_stdout_lines += 1
                        continue
                    matched_resp = msg
                    break
                if "method" in msg:
                    if has_res or has_err:
                        bad_stdout_lines += 1
                        continue
                    if msg.get("jsonrpc") != "2.0":
                        notifs_valid_v2 = False
                    notifications.append(str(msg["method"]))
                    notif_blobs.append(line)
                    notif_objs.append(msg)
            msg_ok = (
                matched_resp is not None
                and "result" in matched_resp
                and "error" not in matched_resp
                and matched_resp.get("jsonrpc") == "2.0"
            )
            if msg_ok:
                valid_v2_responses += 1
            if cancel_deadline is not None or cancel_on_needle is not None:
                out[f"msg{idx}_cancel_sent_before_reply"] = {
                    "kind": "exact",
                    "value": cancel_triggered_by_agent if cancel_on_needle is not None else cancel_sent,
                }
            if msg_ok and matched_resp is not None:
                res_obj = matched_resp["result"]
                if isinstance(res_obj, dict):
                    if isinstance(res_obj.get("agentCapabilities"), dict):
                        ac = res_obj["agentCapabilities"]
                        mcp_c = ac.get("mcpCapabilities")
                        prm_c = ac.get("promptCapabilities")
                        ses_c = ac.get("sessionCapabilities")
                        out[f"msg{idx}_capabilities_sig"] = {
                            "kind": "json",
                            "value": {
                                "loadSession": bool(ac.get("loadSession")),
                                "mcp_caps_valid": isinstance(mcp_c, dict)
                                and any(isinstance(v, bool) for v in mcp_c.values()),
                                "prompt_caps_valid": isinstance(prm_c, dict)
                                and any(isinstance(v, bool) for v in prm_c.values()),
                                "session_caps_valid": isinstance(ses_c, dict)
                                and all(k in ses_c for k in ("list", "fork", "resume", "delete")),
                            },
                        }
                    if isinstance(res_obj.get("configOptions"), list):
                        cfg_list = res_obj["configOptions"]

                        def _extract_choice_values(opts: Any) -> tuple[bool, set[str]]:
                            if not isinstance(opts, list) or not opts:
                                return False, set()
                            vals: set[str] = set()
                            for entry in opts:
                                if not isinstance(entry, dict):
                                    return False, set()
                                if "options" in entry:
                                    gname = entry.get("name")
                                    sub = entry.get("options")
                                    if not isinstance(gname, str) or not gname.strip() or not isinstance(sub, list) or not sub:
                                        return False, set()
                                    for ch in sub:
                                        if (
                                            not isinstance(ch, dict)
                                            or not isinstance(ch.get("value"), str)
                                            or not ch["value"].strip()
                                            or not isinstance(ch.get("name"), str)
                                            or not ch["name"].strip()
                                        ):
                                            return False, set()
                                        vals.add(ch["value"])
                                else:
                                    if (
                                        not isinstance(entry.get("value"), str)
                                        or not entry["value"].strip()
                                        or not isinstance(entry.get("name"), str)
                                        or not entry["name"].strip()
                                    ):
                                        return False, set()
                                    vals.add(entry["value"])
                            return bool(vals), vals

                        cfg_schema_ok = bool(cfg_list)
                        seen_cfg_ids: set[str] = set()
                        for o in cfg_list:
                            if not (
                                isinstance(o, dict)
                                and isinstance(o.get("id"), str)
                                and bool(o["id"].strip())
                                and isinstance(o.get("name"), str)
                                and bool(o["name"].strip())
                                and isinstance(o.get("type"), str)
                                and bool(o["type"].strip())
                                and isinstance(o.get("currentValue"), str)
                                and bool(o["currentValue"].strip())
                            ):
                                cfg_schema_ok = False
                                break
                            seen_cfg_ids.add(o["id"])
                            choices_ok, choice_vals = _extract_choice_values(o.get("options"))
                            if not choices_ok or o["currentValue"] not in choice_vals:
                                cfg_schema_ok = False
                                break
                            if o["id"] == "model" and not {"mock/mock-1", "mock/mock-fast"}.issubset(choice_vals):
                                cfg_schema_ok = False
                                break
                            if o["id"] == "mode" and not {"build", "plan"}.issubset(choice_vals):
                                cfg_schema_ok = False
                                break
                        if not {"model", "mode"}.issubset(seen_cfg_ids):
                            cfg_schema_ok = False
                        out[f"msg{idx}_cfg_schema_ok"] = {"kind": "exact", "value": cfg_schema_ok}
                if req_spec.get("check_config_values"):
                    cfg_opts = res_obj.get("configOptions") if isinstance(res_obj, dict) else None
                    opt_map = {
                        str(o.get("id")): o.get("currentValue")
                        for o in (cfg_opts if isinstance(cfg_opts, list) else [])
                        if isinstance(o, dict) and isinstance(o.get("id"), str)
                    }
                    for oid in req_spec["check_config_values"]:
                        out[f"msg{idx}_cfg_{oid}"] = {"kind": "json", "value": opt_map.get(str(oid))}
                for var_name, dotted in (req_spec.get("save") or {}).items():
                    val = _extract_path(matched_resp["result"], dotted)
                    val_s = str(val).strip() if isinstance(val, (str, int, float)) and not isinstance(val, bool) else ""
                    saved_ok = _is_opaque_id(val_s)
                    out[f"msg{idx}_saved_{var_name}"] = {"kind": "exact", "value": saved_ok}
                    if saved_ok:
                        ctx_vars[var_name] = val_s
                if req_spec.get("check_distinct_from"):
                    for d_idx, pair in enumerate(req_spec["check_distinct_from"]):
                        a_val = str(_sub_vars(pair[0], ctx_vars))
                        b_val = str(_sub_vars(pair[1], ctx_vars))
                        distinct_ok = (
                            bool(a_val)
                            and bool(b_val)
                            and "${" not in a_val
                            and "${" not in b_val
                            and a_val != b_val
                        )
                        out[f"msg{idx}_distinct_{d_idx}"] = {"kind": "exact", "value": distinct_ok}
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
                            isinstance(rec, dict)
                            and rec.get("sessionId") == target_sid
                            and isinstance(rec.get("cwd"), str)
                            and bool(rec["cwd"].strip())
                            and isinstance(rec.get("title"), str)
                            for rec in sessions
                        )
                    )
                    out[f"msg{idx}_list_has_session"] = {"kind": "exact", "value": found_member}
                if req_spec.get("check_session_id_absent_in_list"):
                    absent_sid = str(_sub_vars(req_spec["check_session_id_absent_in_list"], ctx_vars))
                    sessions = matched_resp["result"].get("sessions") if isinstance(matched_resp["result"], dict) else None
                    absent_ok = (
                        bool(absent_sid)
                        and "${" not in absent_sid
                        and isinstance(sessions, list)
                        and all(
                            not (isinstance(rec, dict) and rec.get("sessionId") == absent_sid) for rec in sessions
                        )
                    )
                    out[f"msg{idx}_list_absent_session"] = {"kind": "exact", "value": absent_ok}
            if req_spec.get("check_notifications"):
                out[f"msg{idx}_notifs"] = {"kind": "set_superset", "value": sorted(set(notifications))}
                out[f"msg{idx}_notifs_jsonrpc_2"] = {
                    "kind": "exact",
                    "value": bool(notifications) and notifs_valid_v2,
                }
            scoped_objs = notif_objs
            scoped_blobs = notif_blobs
            if req_spec.get("expect_notif_session_id"):
                want_sid = str(_sub_vars(req_spec["expect_notif_session_id"], ctx_vars))
                scoped_objs = [
                    m
                    for m in notif_objs
                    if isinstance(m.get("params"), dict) and m["params"].get("sessionId") == want_sid
                ]
                matched_sid = bool(want_sid) and "${" not in want_sid and len(scoped_objs) > 0
                out[f"msg{idx}_notif_sid_match"] = {"kind": "exact", "value": matched_sid}
                scoped_blobs = [json.dumps(m) for m in scoped_objs]
            if req_spec.get("expect_tool_lifecycle"):
                tl = req_spec["expect_tool_lifecycle"]
                tool_name = str(tl.get("tool_name", "read"))
                path_need = str(_sub_vars(tl.get("path_contains", ""), ctx_vars))
                res_need = str(_sub_vars(tl.get("result_contains", ""), ctx_vars))
                reply_need = str(_sub_vars(tl.get("reply_contains", ""), ctx_vars))
                started_tools: dict[str, dict[str, Any]] = {}
                completed_ok = False
                agent_chunks: list[str] = []
                for m in scoped_objs:
                    upd = m.get("params", {}).get("update") if isinstance(m.get("params"), dict) else None
                    if not isinstance(upd, dict):
                        continue
                    su = upd.get("sessionUpdate")
                    tcid = upd.get("toolCallId")
                    if su == "tool_call" and _is_opaque_id(tcid):
                        if str(upd.get("name") or upd.get("kind") or "") == tool_name:
                            started_tools[str(tcid).strip()] = upd
                    elif su == "tool_call_update" and isinstance(tcid, str) and tcid.strip() in started_tools:
                        if upd.get("status") == "completed":
                            start_u = started_tools[tcid.strip()]
                            path_blob = _extract_acp_tool_path(start_u) + "\n" + _extract_acp_tool_path(upd)
                            out_blob = _extract_acp_tool_output(upd)
                            if (not path_need or path_need in path_blob) and (not res_need or res_need in out_blob):
                                completed_ok = True
                                acp_completed_tool_ids.add(tcid.strip())
                    elif su == "agent_message_chunk":
                        cobj = upd.get("content")
                        txt = cobj.get("text", "") if isinstance(cobj, dict) else ""
                        if isinstance(txt, str):
                            agent_chunks.append(txt)
                reply_ok = reply_need in "".join(agent_chunks)
                out[f"msg{idx}_tool_lifecycle_ok"] = {"kind": "exact", "value": completed_ok}
                out[f"msg{idx}_agent_reply_ok"] = {"kind": "exact", "value": reply_ok}
            if req_spec.get("expect_load_history"):
                lh = req_spec["expect_load_history"]
                u_need = str(_sub_vars(lh.get("user_contains", ""), ctx_vars))
                r_need = str(_sub_vars(lh.get("result_contains", ""), ctx_vars))
                a_need = str(_sub_vars(lh.get("assistant_contains", ""), ctx_vars))
                user_chunks: list[str] = []
                agent_hist_chunks: list[str] = []
                replay_started_ids: set[str] = set()
                r_ok = False
                for m in scoped_objs:
                    upd = m.get("params", {}).get("update") if isinstance(m.get("params"), dict) else None
                    if not isinstance(upd, dict):
                        continue
                    su = upd.get("sessionUpdate")
                    cobj = upd.get("content")
                    tcid = upd.get("toolCallId")
                    if su == "user_message_chunk" and isinstance(cobj, dict):
                        txt = cobj.get("text", "")
                        if isinstance(txt, str):
                            user_chunks.append(txt)
                    elif su == "tool_call" and _is_opaque_id(tcid):
                        replay_started_ids.add(str(tcid).strip())
                    elif su == "tool_call_update" and upd.get("status") == "completed":
                        out_blob = _extract_acp_tool_output(upd)
                        id_corr_ok = (
                            not acp_completed_tool_ids
                            or (isinstance(tcid, str) and (tcid.strip() in acp_completed_tool_ids or tcid.strip() in replay_started_ids))
                        )
                        if id_corr_ok and (not r_need or r_need in out_blob):
                            r_ok = True
                    elif su == "agent_message_chunk" and isinstance(cobj, dict):
                        txt = cobj.get("text", "")
                        if isinstance(txt, str):
                            agent_hist_chunks.append(txt)
                out[f"msg{idx}_load_user_ok"] = {"kind": "exact", "value": u_need in "".join(user_chunks)}
                out[f"msg{idx}_load_tool_ok"] = {"kind": "exact", "value": r_ok}
                out[f"msg{idx}_load_assistant_ok"] = {"kind": "exact", "value": a_need in "".join(agent_hist_chunks)}
            if req_spec.get("expect_notif_contains"):
                req_sid_raw = (
                    payload.get("params", {}).get("sessionId")
                    if isinstance(payload.get("params"), dict)
                    else None
                )
                target_sid = (
                    str(req_sid_raw)
                    if isinstance(req_sid_raw, str) and req_sid_raw and "${" not in req_sid_raw
                    else ""
                )
                agent_notifs = _acp_stream_text(
                    scoped_objs,
                    session_id=target_sid,
                    updates=("agent_message_chunk",),
                )
                for nidx, needle in enumerate(_sub_vars(req_spec["expect_notif_contains"], ctx_vars)):
                    s_nd = str(needle)
                    out[f"msg{idx}_notif_has_{nidx}"] = {
                        "kind": "exact",
                        "value": s_nd in agent_notifs,
                    }
            if req_spec.get("expect_notif_absent"):
                all_notifs = "\n".join(scoped_blobs)
                coalesced_notifs = _acp_stream_text(
                    scoped_objs,
                    updates=("agent_message_chunk", "user_message_chunk", "agent_thought_chunk"),
                )
                for nidx, needle in enumerate(_sub_vars(req_spec["expect_notif_absent"], ctx_vars)):
                    s_nd = str(needle)
                    out[f"msg{idx}_notif_absent_{nidx}"] = {
                        "kind": "exact",
                        "value": bool(scoped_objs) and (s_nd not in all_notifs) and (s_nd not in coalesced_notifs),
                    }
        out["acp_stdout_framing_clean"] = {
            "kind": "exact",
            "value": bad_stdout_lines == 0 and valid_v2_responses == len(case.get("messages", [])),
        }
        if llm is not None and case.get("check_llm_request_contains"):
            out["acp_llm_called"] = {"kind": "exact", "value": len(llm.requests) > 0 and llm.invalid_requests == 0}
            all_req_text = json.dumps(llm.requests)
            for lidx, needle in enumerate(case["check_llm_request_contains"]):
                out[f"acp_llm_has_{lidx}"] = {"kind": "exact", "value": str(needle) in all_req_text}
        if llm is not None and case.get("check_llm_model"):
            want_m = str(case["check_llm_model"])
            out["acp_llm_model_ok"] = {
                "kind": "exact",
                "value": any(
                    isinstance(r.get("body"), dict) and str(r["body"].get("model", "")) == want_m
                    for r in llm.requests
                ),
            }
        return out, False
    finally:
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass
                try:
                    proc.kill()
                    proc.wait(timeout=1.5)
                except (subprocess.TimeoutExpired, OSError):
                    pass
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if uid is not None:
            kill_user(uid)
        reader_t.join(timeout=1.0)
        if not reader_t.is_alive():
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass


def _run_tui_pty_case(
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
    standalone = bool(case.get("standalone"))
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    password = env["OPENCODE_PASSWORD"]
    srv: subprocess.Popen[str] | None = None
    if not standalone:
        srv = subprocess.Popen(
            binary_cmd + ["serve", "--port", str(port), "--hostname", "127.0.0.1"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **_popen_kwargs(uid, proj, env),
        )
    out: dict[str, Any] = {}
    try:
        if srv is not None and not _wait_server(base, password, timeout=15.0):
            return {"server_ready": {"kind": "exact", "value": False}}, True
        # Optional pre-seeded sessions on the server before launching the TUI (e.g. session switching & diff inspection)
        if srv is not None and case.get("seed_sessions"):
            dq = urllib.parse.quote(str(proj))
            for s_spec in case["seed_sessions"]:
                st_s, _, sb = _http_call(
                    base, "POST", f"/api/session?directory={dq}", password,
                    body={"title": str(s_spec["title"])},
                    allow_transport_errors=(uid is not None),
                )
                s_id = _extract_path(sb, "data.id")
                if st_s == 200 and isinstance(s_id, str) and s_spec.get("prompt"):
                    _http_call(
                        base, "POST", f"/api/session/{s_id}/prompt?directory={dq}", password,
                        body={"text": str(s_spec["prompt"]), "model": {"providerID": "mock", "id": "mock-1"}},
                        allow_transport_errors=(uid is not None),
                    )
                    _http_call(
                        base, "POST", f"/api/experimental/session/{s_id}/wait?directory={dq}", password,
                        body={},
                        allow_transport_errors=(uid is not None),
                    )
        default_args = ["--standalone", str(proj)] if standalone else ["--server", base, str(proj)]
        tui_args = _sub_vars(case.get("tui_args") or default_args, {**ctx_vars, "BASE_URL": base})
        llm_reqs_before_tui = len(llm.requests) if llm is not None else 0
        if case.get("use_tmux"):
            sock_name = f"oc_{os.getpid()}_{port}"
            tmux_cmd = ["tmux", "-L", sock_name]

            def _capture_pane() -> str:
                cap = subprocess.run(
                    [*tmux_cmd, "capture-pane", "-p", "-S", "-100", "-t", "tui"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                    **_popen_kwargs(uid, proj, env),
                )
                return mask_text(cap.stdout, work_dir=str(proj), home_dir=str(home))

            try:
                subprocess.run(
                    [*tmux_cmd, "new-session", "-d", "-s", "tui", "-x", "120", "-y", "40", "-c", str(proj), *(binary_cmd + tui_args)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=15.0,
                    check=False,
                    **_popen_kwargs(uid, proj, env),
                )
                ready_text = case.get("ready_text")
                if ready_text:
                    r_deadline = time.monotonic() + float(case.get("ready_timeout", 15.0))
                    ready_seen_at: float | None = None
                    while time.monotonic() < r_deadline:
                        pane_r = _capture_pane().lower()
                        if str(ready_text).lower() in pane_r:
                            if ready_seen_at is None:
                                ready_seen_at = time.monotonic()
                            if (
                                not case.get("require_prompt_response")
                                or "mock" in pane_r
                                or (time.monotonic() - ready_seen_at) >= 2.5
                            ):
                                break
                        time.sleep(0.25)
                    time.sleep(0.8 if case.get("require_prompt_response") else 0.5)
                else:
                    time.sleep(float(case.get("boot_wait", 2.0)))

                gated = case.get("gated_stream")
                if isinstance(gated, dict) and llm is not None:
                    llm.stream_gate = threading.Event()

                all_panes: list[str] = [_capture_pane()]
                init_pane = all_panes[0].lower()
                if case.get("initial_has"):
                    for iidx, nd in enumerate(case["initial_has"]):
                        out[f"init_has_{iidx}"] = {"kind": "exact", "value": str(nd).lower() in init_pane}
                if case.get("initial_absent"):
                    for iidx, nd in enumerate(case["initial_absent"]):
                        out[f"init_absent_{iidx}"] = {"kind": "exact", "value": str(nd).lower() not in init_pane}
                for sidx, step in enumerate(case.get("keystrokes", [])):
                    req_before = len(llm.requests) if llm is not None else 0
                    raw_send = str(step.get("send", ""))
                    if raw_send in ("\\r", "\r", "Enter"):
                        sk = [*tmux_cmd, "send-keys", "-t", "tui", "Enter"]
                    elif raw_send in ("\\x1b", "\x1b", "Escape"):
                        sk = [*tmux_cmd, "send-keys", "-t", "tui", "Escape"]
                    elif raw_send in ("\\x1b[Z", "\x1b[Z", "BTab"):
                        sk = [*tmux_cmd, "send-keys", "-t", "tui", "BTab"]
                    elif raw_send in ("\\x15", "\x15", "C-u"):
                        sk = [*tmux_cmd, "send-keys", "-t", "tui", "C-u"]
                    else:
                        sk = [*tmux_cmd, "send-keys", "-t", "tui", "-l", raw_send]
                    subprocess.run(sk, stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, env))
                    # On prompt-submitting TUI cases, confirm literal prompt text echoed before continuing
                    # (handles slow TUI input-handler mount under CPU load without ever crediting non-interactive stubs).
                    if (
                        case.get("require_prompt_response")
                        and raw_send
                        and raw_send not in ("\\r", "\r", "Enter", "\\x1b", "\x1b", "Escape", "\\x1b[Z", "\x1b[Z", "BTab", "\\x15", "\x15", "C-u")
                        and not raw_send.startswith(("/", "!"))
                    ):
                        echo_probe = raw_send[:12].lower()
                        e_dead = time.monotonic() + 2.0
                        echoed = False
                        while time.monotonic() < e_dead:
                            if echo_probe in _capture_pane().lower():
                                echoed = True
                                break
                            time.sleep(0.15)
                        if not echoed:
                            subprocess.run(sk, stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, env))
                            time.sleep(0.5)
                    wait_txt = step.get("wait_text")
                    wait_file = step.get("wait_file_contains")
                    if wait_txt:
                        w_start = time.monotonic()
                        w_deadline = w_start + float(step.get("wait_timeout", 15.0))
                        retried_enter = False
                        while time.monotonic() < w_deadline:
                            pane_now = _capture_pane()
                            if str(wait_txt).lower() in pane_now.lower():
                                all_panes.append(pane_now)
                                break
                            if (
                                not retried_enter
                                and case.get("require_prompt_response")
                                and raw_send in ("\\r", "\r", "Enter")
                                and llm is not None
                                and len(llm.requests) == req_before
                                and (time.monotonic() - w_start) >= 3.0
                            ):
                                retried_enter = True
                                subprocess.run(sk, stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, env))
                            time.sleep(0.2)
                    elif isinstance(wait_file, dict):
                        w_deadline = time.monotonic() + float(step.get("wait_timeout", 10.0))
                        f_rel = str(wait_file["file"])
                        f_need = str(wait_file["contains"])
                        while time.monotonic() < w_deadline:
                            fc = _read_confined_file(proj, f_rel)
                            if fc is not None and f_need in fc:
                                break
                            time.sleep(0.2)
                    else:
                        time.sleep(float(step.get("wait", 0.6)))
                    all_panes.append(_capture_pane())
                    if step.get("capture_has"):
                        cur_pane = all_panes[-1].lower()
                        for hidx, nd in enumerate(step["capture_has"]):
                            out[f"step{sidx}_has_{hidx}"] = {"kind": "exact", "value": str(nd).lower() in cur_pane}
                    if step.get("capture_absent"):
                        cur_pane = all_panes[-1].lower()
                        for aidx, nd in enumerate(step["capture_absent"]):
                            out[f"step{sidx}_absent_{aidx}"] = {"kind": "exact", "value": str(nd).lower() not in cur_pane}
                    for rel in step.get("check_files_after") or []:
                        fc = _read_confined_file(proj, rel)
                        out[f"step{sidx}_file:{rel}"] = {
                            "kind": "exact",
                            "value": _mask_file_exact(fc, str(proj), str(home)) if fc is not None else "__MISSING__",
                        }
                    if step.get("check_llm_no_new_requests") and llm is not None:
                        out[f"step{sidx}_no_new_llm_req"] = {"kind": "exact", "value": len(llm.requests) == req_before}

                if isinstance(gated, dict) and llm is not None and llm.stream_gate is not None:
                    first_nd = str(gated["first"])
                    second_nd = str(gated["second"])
                    p_deadline = time.monotonic() + 10.0
                    partial_ok = False
                    while time.monotonic() < p_deadline:
                        pane_now = _capture_pane()
                        if first_nd in pane_now:
                            partial_ok = second_nd not in pane_now
                            all_panes.append(pane_now)
                            break
                        time.sleep(0.15)
                    out["tui_stream_partial_visible"] = {"kind": "exact", "value": partial_ok}
                    llm.stream_gate.set()
                    c_deadline = time.monotonic() + 10.0
                    complete_ok = False
                    while time.monotonic() < c_deadline:
                        pane_now = _capture_pane()
                        if first_nd in pane_now and second_nd in pane_now:
                            complete_ok = True
                            all_panes.append(pane_now)
                            break
                        time.sleep(0.15)
                    out["tui_stream_complete_visible"] = {"kind": "exact", "value": complete_ok}

                plain = "\n".join(all_panes)
                post_plain = "\n".join(all_panes[1:]).lower()
                nonblank_chars = len("".join(all_panes[-1].split()))
                out["tui_rendered"] = {"kind": "exact", "value": nonblank_chars >= int(case.get("min_nonblank_chars", 20))}
                if case.get("require_prompt_response"):
                    exp_prompt = str(case.get("expected_prompt_text") or "")
                    if not exp_prompt:
                        for ks in case.get("keystrokes") or []:
                            rs = str(ks.get("send") or "")
                            if rs and rs not in ("\\r", "\r", "Enter", "\\x1b", "\x1b", "Escape", "\\x1b[Z", "\x1b[Z", "BTab", "\\x15", "\x15", "C-u") and not rs.startswith(("/", "!")):
                                exp_prompt = rs
                                break
                    new_tui_reqs = llm.requests[llm_reqs_before_tui:] if llm is not None else []
                    prompt_dispatched_ok = (
                        llm is not None
                        and len(new_tui_reqs) > 0
                        and llm.invalid_requests == 0
                        and (not exp_prompt or _check_ordered_llm_turns(new_tui_reqs, [("user", exp_prompt)]))
                    )
                    out["tui_llm_called"] = {
                        "kind": "exact",
                        "value": prompt_dispatched_ok,
                    }
                    for pidx, pnd in enumerate(case.get("post_submit_expect_text") or []):
                        pnd_l = str(pnd).lower()
                        out[f"tui_post_has_{pidx}"] = {
                            "kind": "exact",
                            "value": (pnd_l not in init_pane) and (pnd_l in post_plain),
                        }
                for idx, needle in enumerate(case.get("expect_text", [])):
                    out[f"tui_has_{idx}"] = {"kind": "exact", "value": needle.lower() in plain.lower()}
            finally:
                if llm is not None and llm.stream_gate is not None:
                    llm.stream_gate.set()
                subprocess.run(
                    [*tmux_cmd, "kill-server"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=5.0,
                    check=False,
                    **_popen_kwargs(uid, proj, env),
                )
        else:
            mfd, sfd = pty.openpty()
            # Set canonical 120x40 terminal window size
            import fcntl
            import termios
            fcntl.ioctl(sfd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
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
            nonblank_chars = len("".join(plain.split()))
            out["tui_rendered"] = {"kind": "exact", "value": len(raw_bytes) > 256 and nonblank_chars >= int(case.get("min_nonblank_chars", 20))}
            out["tui_alt_screen"] = {"kind": "exact", "value": b"\x1b[?1049h" in raw_bytes}
            for idx, needle in enumerate(case.get("expect_text", [])):
                out[f"tui_has_{idx}"] = {"kind": "exact", "value": needle.lower() in plain.lower()}
        if case.get("check_mcp_config_json"):
            cfg_txt = _read_confined_file(proj, "opencode.json")
            try:
                cfg_obj = json.loads(cfg_txt) if cfg_txt is not None else None
            except (json.JSONDecodeError, ValueError):
                cfg_obj = None
            mcp_obj = cfg_obj.get("mcp") if isinstance(cfg_obj, dict) else None
            mcp_srv_cfg = mcp_obj.get("servers") if isinstance(mcp_obj, dict) else None
            norm_mcp = normalize_json(mcp_srv_cfg, work_dir=str(proj), home_dir=str(home), tmp_dir=env["TMPDIR"])
            if ctx_vars.get("STDIO_MCP"):
                norm_mcp = json.loads(json.dumps(norm_mcp).replace(ctx_vars["STDIO_MCP"], "/STDIO_MCP"))
            out["mcp_config_servers"] = {"kind": "json", "value": norm_mcp}

        for rel in case.get("check_files", []):
            content = _read_confined_file(proj, rel)
            out[f"file:{rel}"] = {
                "kind": "exact",
                "value": _mask_file_exact(content, str(proj), str(home)) if content is not None else "__MISSING__",
            }
        # Optional post-TUI server API verification (verify sessions & typed messages persisted via TUI!)
        if srv is not None and (
            case.get("verify_sessions_min") is not None
            or case.get("verify_session_messages_contain")
            or case.get("verify_session_messages_turns")
        ):
            st, _, body = _http_call(
                base,
                "GET",
                f"/api/session?directory={urllib.parse.quote(str(proj))}",
                password,
                allow_transport_errors=(uid is not None),
            )
            slist = body.get("data", body) if isinstance(body, dict) else body
            if case.get("verify_sessions_min") is not None:
                valid_sids = (
                    st == 200
                    and isinstance(slist, list)
                    and len(slist) >= int(case["verify_sessions_min"])
                    and all(isinstance(s, dict) and _is_opaque_id(s.get("id")) for s in slist)
                )
                out["tui_sessions_ok"] = {"kind": "exact", "value": valid_sids}
            if case.get("verify_session_messages_turns") or case.get("verify_session_messages_contain"):
                fetched_bodies: list[Any] = []
                if st == 200 and isinstance(slist, list) and slist:
                    for ses in slist[:3]:
                        sid = ses.get("id") if isinstance(ses, dict) else None
                        if _is_opaque_id(sid):
                            mst, _, mbody = _http_call(
                                base,
                                "GET",
                                f"/api/session/{urllib.parse.quote(str(sid))}/message?directory={urllib.parse.quote(str(proj))}",
                                password,
                                allow_transport_errors=(uid is not None),
                            )
                            if mst == 200:
                                fetched_bodies.append(mbody)
                if case.get("verify_session_messages_turns"):
                    turns_spec = {
                        "min_turns": len(case["verify_session_messages_turns"]),
                        "ordered_turns": case["verify_session_messages_turns"],
                    }
                    out["tui_msg_records_ok"] = {
                        "kind": "exact",
                        "value": any(_validate_message_records(mb, turns_spec, ctx_vars) for mb in fetched_bodies),
                    }
                if case.get("verify_session_messages_contain"):
                    for midx, needle in enumerate(case["verify_session_messages_contain"]):
                        nd_spec = {"min_turns": 2, "required_text": [str(needle)]}
                        out[f"tui_msg_has_{midx}"] = {
                            "kind": "exact",
                            "value": any(_validate_message_records(mb, nd_spec, ctx_vars) for mb in fetched_bodies),
                        }
        return out, False
    finally:
        if srv is not None and srv.poll() is None:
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
    llm: MultiProtocolMockServer | None,
    uid: int | None,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    password = env["OPENCODE_PASSWORD"]
    srv = subprocess.Popen(
        binary_cmd + ["serve", "--port", str(port), "--hostname", "127.0.0.1"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **_popen_kwargs(uid, proj, env),
    )
    out: dict[str, Any] = {}
    try:
        if not _wait_server(base, password, timeout=15.0):
            return {"server_ready": {"kind": "exact", "value": False}}, True

        # Optional cross-surface pre-seed via CLI run --server or REST API -> inspect & continue in Web UI!
        seed_title = str(case.get("seed_session_title") or "")
        seed_prompt = str(case.get("seed_session_prompt") or "")
        seed_reply = str(case.get("seed_session_reply") or "")
        followup_cfg = case.get("browser_followup") or {}
        seed_id = ""
        if seed_title and case.get("seed_via_cli_run"):
            r_seed = subprocess.run(
                binary_cmd + ["run", "--server", base, "--auto", "--title", seed_title, "--model", "mock/mock-1", seed_prompt],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=min(25.0, timeout),
                check=False,
                **_popen_kwargs(uid, proj, env),
            )
            seed_out, seed_u8 = _decode_strict_utf8(r_seed.stdout[:MAX_OUTPUT_BYTES])
            _, seed_eu8 = _decode_strict_utf8(r_seed.stderr[:MAX_OUTPUT_BYTES])
            out["cli_seed_rc"] = {"kind": "exact", "value": r_seed.returncode if (seed_u8 and seed_eu8) else -2}
            out["cli_seed_has_reply"] = {"kind": "exact", "value": seed_u8 and (seed_reply in seed_out)}
            r_ls = subprocess.run(
                binary_cmd + ["--server", base, "session", "list", "--format", "json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=15.0,
                check=False,
                **_popen_kwargs(uid, proj, env),
            )
            ls_out, ls_u8 = _decode_strict_utf8(r_ls.stdout[:MAX_OUTPUT_BYTES])
            try:
                ls_data = json.loads(ls_out) if (r_ls.returncode == 0 and ls_u8) else []
            except json.JSONDecodeError:
                ls_data = []
            if isinstance(ls_data, list):
                for item in ls_data:
                    if isinstance(item, dict) and isinstance(item.get("id"), str) and item.get("title") == seed_title:
                        seed_id = item["id"].strip()
                        break
            out["seed_session_ok"] = {"kind": "exact", "value": _is_opaque_id(seed_id)}
            out["seed_session_listed"] = {"kind": "exact", "value": isinstance(ls_data, list) and len(ls_data) == 1 and bool(seed_id)}
        elif seed_title:
            st_s, _, sb = _http_call(
                base, "POST", f"/api/session?directory={urllib.parse.quote(str(proj))}", password,
                body={"title": seed_title},
                allow_transport_errors=(uid is not None),
            )
            seed_id_raw = _extract_path(sb, "data.id")
            seed_id = str(seed_id_raw).strip() if seed_id_raw is not None else ""
            out["seed_session_ok"] = {"kind": "exact", "value": st_s == 200 and _is_opaque_id(seed_id)}
            if seed_id and seed_prompt:
                _http_call(
                    base, "POST", f"/api/session/{seed_id}/prompt?directory={urllib.parse.quote(str(proj))}", password,
                    body={"text": seed_prompt, "model": {"providerID": "mock", "id": "mock-1"}},
                    allow_transport_errors=(uid is not None),
                )
                _http_call(
                    base, "POST", f"/api/experimental/session/{seed_id}/wait?directory={urllib.parse.quote(str(proj))}", password,
                    body={},
                    allow_transport_errors=(uid is not None),
                )
            st_l, _, lb = _http_call(
                base, "GET", f"/api/session?directory={urllib.parse.quote(str(proj))}", password,
                allow_transport_errors=(uid is not None),
            )
            sess_list = lb.get("data") if isinstance(lb, dict) else (lb if isinstance(lb, list) else None)
            listed_ok = False
            if st_l == 200 and isinstance(sess_list, list) and seed_id:
                for rec in sess_list:
                    if (
                        isinstance(rec, dict)
                        and rec.get("id") == seed_id
                        and isinstance(rec.get("title"), str)
                        and seed_title in rec["title"]
                    ):
                        listed_ok = True
                        break
            out["seed_session_listed"] = {"kind": "exact", "value": listed_ok}
            if seed_prompt and llm is not None:
                seed_prompt_seen = any(
                    seed_prompt in json.dumps(rq.get("body") or {})
                    for rq in llm.requests
                    if isinstance(rq, dict)
                )
                out["seed_llm_prompt_seen"] = {"kind": "exact", "value": seed_prompt_seen}

        # Check root HTML delivery; Chromium verifies actual subresource loading & offline locality below.
        st_html, hdrs, html_body = _http_call(base, "GET", "/", None, allow_transport_errors=(uid is not None))
        root_delivery_ok = (
            st_html == 200
            and "text/html" in hdrs.get("content-type", "").lower()
            and bool(str(html_body).strip())
        )
        if not case.get("use_playwright", True):
            out["webui_delivery_ok"] = {"kind": "exact", "value": root_delivery_ok}

        # Run headless Chromium via Playwright if installed in verifier image.
        # Verify real app rendering, rendered seeded title in DOM, reload persistence, and optional incremental streaming.
        if case.get("use_playwright", True):
            stream_cfg = case.get("test_streaming") or {}
            test_unauth = bool(case.get("test_unauth_login"))
            gate_file = ctx_vars["GATE_FILE"]
            Path(gate_file).unlink(missing_ok=True)
            pw_script = (
                "import base64, json, pathlib, sys, time, urllib.parse\n"
                "from playwright.sync_api import sync_playwright\n"
                "url, pw, seed_title, seed_reply, proj_dir, stream_json, gate_file, test_unauth_s, followup_json = sys.argv[1:10]\n"
                "stream_cfg = json.loads(stream_json)\n"
                "followup_cfg = json.loads(followup_json)\n"
                "test_unauth = (test_unauth_s == '1')\n"
                "auth = 'Basic ' + base64.b64encode(f'opencode:{pw}'.encode()).decode('ascii')\n"
                "res = {'loaded': False, 'http_errors': 0, 'asset_failures': 0, 'external_requests': 0, 'page_errors': 0, 'has_app_ui': False, 'seed_visible': False, 'seed_opened': False, 'followup_ok': False, 'reload_ok': False, 'stream_partial_ok': False, 'stream_complete_ok': False, 'unauth_gate_ok': False, 'unauth_wrong_pw_rejected': False, 'unauth_login_ok': False}\n"
                "def dom_text(page):\n"
                "    return page.evaluate('''() => {\n"
                "        const parts = [];\n"
                "        const walk = (root) => {\n"
                "            if (!root) return;\n"
                "            if (root === document.body && root.innerText) parts.push(root.innerText);\n"
                "            for (const el of root.querySelectorAll('[aria-label]')) {\n"
                "                if (el.hidden || el.getAttribute('aria-hidden') === 'true') continue;\n"
                "                const cs = getComputedStyle(el);\n"
                "                if (cs.display === 'none' || cs.visibility === 'hidden') continue;\n"
                "                const r = el.getBoundingClientRect();\n"
                "                if (r.width >= 8 && r.height >= 8) parts.push(el.getAttribute('aria-label') || '');\n"
                "            }\n"
                "            for (const el of root.querySelectorAll('*')) {\n"
                "                if (el.shadowRoot) {\n"
                "                    parts.push(el.shadowRoot.textContent || '');\n"
                "                    walk(el.shadowRoot);\n"
                "                }\n"
                "            }\n"
                "        };\n"
                "        walk(document.body);\n"
                "        return parts.join(' ');\n"
                "    }''')\n"
                "def has_rendered_app_ui(page):\n"
                "    return page.evaluate('''() => {\n"
                "        const nonEditable = new Set(['password', 'search', 'button', 'submit', 'reset', 'checkbox', 'radio', 'hidden', 'file', 'image', 'range', 'color']);\n"
                "        const collect = (root, sel, out) => {\n"
                "            if (!root) return;\n"
                "            for (const el of root.querySelectorAll(sel)) out.push(el);\n"
                "            for (const el of root.querySelectorAll('*')) {\n"
                "                if (el.shadowRoot) collect(el.shadowRoot, sel, out);\n"
                "            }\n"
                "        };\n"
                "        const canvases = [];\n"
                "        collect(document, 'canvas', canvases);\n"
                "        const hasCanvas = canvases.some(c => {\n"
                "            const cs = getComputedStyle(c);\n"
                "            const r = c.getBoundingClientRect();\n"
                "            return !c.hidden && cs.display !== 'none' && cs.visibility !== 'hidden' && r.width >= 300 && r.height >= 200;\n"
                "        });\n"
                "        const inputs = [];\n"
                "        collect(document, 'textarea, input, [contenteditable], [role=\"textbox\"]', inputs);\n"
                "        const hasInteractive = inputs.some(el => {\n"
                "            if (el.hidden || el.disabled || el.readOnly) return false;\n"
                "            if (el.hasAttribute('contenteditable') && !el.isContentEditable) return false;\n"
                "            if (el.tagName === 'INPUT' && nonEditable.has((el.getAttribute('type') || 'text').toLowerCase())) return false;\n"
                "            const hint = ((el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('placeholder') || '') + ' ' + (el.getAttribute('name') || '')).toLowerCase();\n"
                "            if ((hint.includes('search') || hint.includes('filter')) && !/(prompt|message|ask|chat|send)/.test(hint)) return false;\n"
                "            const cs = getComputedStyle(el);\n"
                "            if (cs.display === 'none' || cs.visibility === 'hidden') return false;\n"
                "            const r = el.getBoundingClientRect();\n"
                "            if (hasCanvas) return r.width >= 1 && r.height >= 1;\n"
                "            return parseFloat(cs.opacity || '1') > 0 && r.width >= 40 && r.height >= 16;\n"
                "        });\n"
                "        return hasInteractive;\n"
                "    }''')\n"
                "def visible_box(loc):\n"
                "    cnt = loc.count()\n"
                "    for i in range(min(cnt, 5)):\n"
                "        el = loc.nth(i)\n"
                "        try:\n"
                "            if not el.is_visible(): continue\n"
                "            box = el.bounding_box()\n"
                "            if box and box['width'] >= 20 and box['height'] >= 10:\n"
                "                return box\n"
                "        except Exception:\n"
                "            continue\n"
                "    return None\n"
                "def click_box(page, box):\n"
                "    if box:\n"
                "        page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)\n"
                "def active_is_input(page):\n"
                "    try:\n"
                "        return bool(page.evaluate(\"() => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement; return !!a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA' || a.isContentEditable || a.getAttribute('role') === 'textbox'); }\"))\n"
                "    except Exception:\n"
                "        return False\n"
                "def has_large_canvas(page):\n"
                "    try:\n"
                "        return bool(page.evaluate('''() => Array.from(document.querySelectorAll('canvas')).some(c => {\n"
                "            const cs = getComputedStyle(c);\n"
                "            const r = c.getBoundingClientRect();\n"
                "            return !c.hidden && cs.display !== 'none' && cs.visibility !== 'hidden' && r.width >= 300 && r.height >= 200;\n"
                "        })'''))\n"
                "    except Exception:\n"
                "        return False\n"
                "def focus_prompt_field(page, fallback_y):\n"
                "    import re as _re\n"
                "    def _is_usable_prompt(el):\n"
                "        try:\n"
                "            return bool(el.evaluate('''e => {\n"
                "                if (e.hidden || e.disabled || e.readOnly) return false;\n"
                "                if (e.hasAttribute('contenteditable') && !e.isContentEditable) return false;\n"
                "                const tag = (e.tagName || '').toUpperCase();\n"
                "                const typ = (e.getAttribute('type') || 'text').toLowerCase();\n"
                "                if (tag === 'INPUT' && ['password', 'search', 'button', 'submit', 'reset', 'checkbox', 'radio', 'hidden', 'file', 'image', 'range', 'color'].includes(typ)) return false;\n"
                "                const hint = ((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('placeholder') || '') + ' ' + (e.getAttribute('name') || '')).toLowerCase();\n"
                "                if ((hint.includes('search') || hint.includes('filter')) && !/(prompt|message|ask|chat|send)/.test(hint)) return false;\n"
                "                const cs = getComputedStyle(e);\n"
                "                if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0) return false;\n"
                "                const r = e.getBoundingClientRect();\n"
                "                return r.width >= 40 && r.height >= 16;\n"
                "            }'''))\n"
                "        except Exception:\n"
                "            return False\n"
                "    locs = (\n"
                "        page.get_by_role('textbox', name=_re.compile(r'prompt|message|ask|chat|send', _re.I)),\n"
                "        page.get_by_label(_re.compile(r'prompt|message|ask|chat|send', _re.I)),\n"
                "        page.get_by_role('textbox'),\n"
                "        page.locator('textarea, [contenteditable], [role=\"textbox\"], input:not([type]), input[type=\"text\"]'),\n"
                "    )\n"
                "    for loc in locs:\n"
                "        try:\n"
                "            cnt = loc.count()\n"
                "        except Exception:\n"
                "            cnt = 0\n"
                "        for i in range(cnt - 1, max(-1, cnt - 12), -1):\n"
                "            el = loc.nth(i)\n"
                "            try:\n"
                "                if not el.is_visible() or not _is_usable_prompt(el):\n"
                "                    continue\n"
                "                el.click(timeout=1500)\n"
                "                try:\n"
                "                    el.focus()\n"
                "                except Exception:\n"
                "                    pass\n"
                "                page.wait_for_timeout(120)\n"
                "                if active_is_input(page):\n"
                "                    return True\n"
                "            except Exception:\n"
                "                continue\n"
                "    if has_large_canvas(page):\n"
                "        page.mouse.click(640, fallback_y)\n"
                "        page.wait_for_timeout(150)\n"
                "        return True\n"
                "    return False\n"
                "def focus_password_field(page):\n"
                "    for loc in (\n"
                "        page.locator('input[type=\"password\"]'),\n"
                "        page.get_by_label('Password'),\n"
                "        page.locator('input[autocomplete*=\"password\" i], input[name*=\"pass\" i], input[placeholder*=\"password\" i]'),\n"
                "    ):\n"
                "        try:\n"
                "            cnt = loc.count()\n"
                "        except Exception:\n"
                "            cnt = 0\n"
                "        for i in range(min(cnt, 5)):\n"
                "            el = loc.nth(i)\n"
                "            try:\n"
                "                if not el.is_visible(): continue\n"
                "                el.click(timeout=1500)\n"
                "                el.focus()\n"
                "                page.wait_for_timeout(120)\n"
                "                if active_is_input(page):\n"
                "                    return\n"
                "            except Exception:\n"
                "                continue\n"
                "    pw_lbl = visible_box(page.get_by_text('Password', exact=True))\n"
                "    if pw_lbl:\n"
                "        page.mouse.click(pw_lbl['x'] + 60, pw_lbl['y'] + pw_lbl['height'] + 22)\n"
                "        page.wait_for_timeout(150)\n"
                "        if active_is_input(page):\n"
                "            return\n"
                "script_deadline = time.monotonic() + 45.0\n"
                "def _dead(sec):\n"
                "    return min(time.monotonic() + sec, script_deadline)\n"
                "with sync_playwright() as p:\n"
                "    b = p.chromium.launch(headless=True, args=['--no-sandbox', '--disable-gpu'])\n"
                "    try:\n"
                "        if test_unauth and time.monotonic() < script_deadline:\n"
                "            uctx = b.new_context(viewport={'width': 1280, 'height': 800})\n"
                "            try:\n"
                "                upage = uctx.new_page()\n"
                "                upage.goto(url, wait_until='domcontentloaded', timeout=10000)\n"
                "                u_dead = _dead(6.0)\n"
                "                u_body = ''\n"
                "                while time.monotonic() < u_dead:\n"
                "                    u_body = dom_text(upage)\n"
                "                    if any(k in u_body.lower() for k in ('connect to a server', 'use password', 'password')):\n"
                "                        break\n"
                "                    upage.wait_for_timeout(200)\n"
                "                res['unauth_gate_ok'] = any(k in u_body.lower() for k in ('connect to a server', 'use password', 'password')) and (not seed_title or seed_title not in u_body)\n"
                "                if res['unauth_gate_ok'] and time.monotonic() < script_deadline:\n"
                "                    use_pw_box = visible_box(upage.get_by_text('Use password'))\n"
                "                    if use_pw_box:\n"
                "                        click_box(upage, use_pw_box)\n"
                "                        upage.wait_for_timeout(500)\n"
                "                    # Submit wrong password and verify login is rejected without exposing sessions\n"
                "                    focus_password_field(upage)\n"
                "                    upage.keyboard.type('wrong-browser-pw-999')\n"
                "                    cbtn = visible_box(upage.get_by_role('button', name='Connect'))\n"
                "                    if cbtn:\n"
                "                        click_box(upage, cbtn)\n"
                "                    else:\n"
                "                        upage.keyboard.press('Enter')\n"
                "                    upage.wait_for_timeout(1200)\n"
                "                    w_body = dom_text(upage)\n"
                "                    still_gated = any(k in w_body.lower() for k in ('connect to a server', 'password', 'invalid', 'unauthorized', 'connect'))\n"
                "                    res['unauth_wrong_pw_rejected'] = still_gated and (not seed_title or seed_title not in w_body)\n"
                "                    # Submit real password and verify authenticated workspace opens\n"
                "                    focus_password_field(upage)\n"
                "                    upage.keyboard.press('Control+A')\n"
                "                    upage.keyboard.press('Backspace')\n"
                "                    upage.keyboard.type(pw)\n"
                "                    cbtn2 = visible_box(upage.get_by_role('button', name='Connect'))\n"
                "                    if cbtn2:\n"
                "                        click_box(upage, cbtn2)\n"
                "                    else:\n"
                "                        upage.keyboard.press('Enter')\n"
                "                    l_dead = _dead(7.0)\n"
                "                    l_ok = False\n"
                "                    while time.monotonic() < l_dead:\n"
                "                        l_body = dom_text(upage)\n"
                "                        if 'connect to a server' not in l_body.lower() and (has_rendered_app_ui(upage) or (seed_title and seed_title in l_body)):\n"
                "                            if not seed_title or seed_title in l_body:\n"
                "                                l_ok = True\n"
                "                                break\n"
                "                            sb_u = visible_box(upage.get_by_text('Search sessions'))\n"
                "                            if sb_u:\n"
                "                                click_box(upage, sb_u)\n"
                "                                upage.wait_for_timeout(700)\n"
                "                                if seed_title in dom_text(upage):\n"
                "                                    l_ok = True\n"
                "                                    break\n"
                "                        upage.wait_for_timeout(250)\n"
                "                    res['unauth_login_ok'] = l_ok\n"
                "            except Exception:\n"
                "                pass\n"
                "            finally:\n"
                "                uctx.close()\n"
                "        ctx = b.new_context(viewport={'width': 1280, 'height': 800}, http_credentials={'username': 'opencode', 'password': pw}, extra_http_headers={'Authorization': auth})\n"
                "        page = ctx.new_page()\n"
                "        page.on('pageerror', lambda e: res.__setitem__('page_errors', res['page_errors'] + 1))\n"
                "        def _on_req(req):\n"
                "            try:\n"
                "                pu = urllib.parse.urlsplit(req.url)\n"
                "                if pu.scheme in ('http', 'https') and pu.hostname not in ('127.0.0.1', 'localhost'):\n"
                "                    res['external_requests'] += 1\n"
                "            except Exception:\n"
                "                res['external_requests'] += 1\n"
                "        def _on_req_fail(req):\n"
                "            if '/api/' not in req.url and not req.url.startswith('ws') and (req.failure or '') != 'net::ERR_ABORTED':\n"
                "                res['asset_failures'] += 1\n"
                "        page.on('request', _on_req)\n"
                "        page.on('requestfailed', _on_req_fail)\n"
                "        page.on('response', lambda r: res.__setitem__('http_errors', res['http_errors'] + (1 if r.status >= 400 and '/api/' not in r.url else 0)))\n"
                "        try:\n"
                "            resp = page.goto(url, wait_until='domcontentloaded', timeout=10000)\n"
                "            deadline = _dead(7.0)\n"
                "            while time.monotonic() < deadline:\n"
                "                if has_rendered_app_ui(page) or (seed_title and seed_title in dom_text(page)):\n"
                "                    break\n"
                "                page.wait_for_timeout(200)\n"
                "            page.wait_for_timeout(800)\n"
                "            res['loaded'] = (resp is not None and resp.status == 200)\n"
                "            body_txt = dom_text(page)\n"
                "            has_input = has_rendered_app_ui(page)\n"
                "            res['has_app_ui'] = has_input and len(body_txt.strip()) > 20\n"
                "            if res['loaded'] and seed_title and time.monotonic() < script_deadline:\n"
                "                already_open = bool(seed_reply) and (seed_reply in body_txt)\n"
                "                sbox = None\n"
                "                opened_search = False\n"
                "                find_dead = _dead(4.0)\n"
                "                while time.monotonic() < find_dead:\n"
                "                    body_txt = dom_text(page)\n"
                "                    already_open = bool(seed_reply) and (seed_reply in body_txt)\n"
                "                    sbox = visible_box(page.get_by_text(seed_title))\n"
                "                    if sbox is not None or already_open:\n"
                "                        break\n"
                "                    if not opened_search:\n"
                "                        btn_box = visible_box(page.get_by_text('Search sessions'))\n"
                "                        if btn_box is not None:\n"
                "                            click_box(page, btn_box)\n"
                "                            opened_search = True\n"
                "                    page.wait_for_timeout(200)\n"
                "                if sbox is not None or already_open:\n"
                "                    res['seed_visible'] = (sbox is not None) or (seed_title in body_txt)\n"
                "                    if not stream_cfg:\n"
                "                        if already_open:\n"
                "                            if opened_search:\n"
                "                                page.keyboard.press('Escape')\n"
                "                                page.wait_for_timeout(400)\n"
                "                            bt_now = dom_text(page)\n"
                "                            if has_rendered_app_ui(page) and len(bt_now.strip()) > 20:\n"
                "                                res['has_app_ui'] = True\n"
                "                            res['seed_opened'] = bool(res['has_app_ui']) and (seed_reply in bt_now)\n"
                "                        elif sbox is not None:\n"
                "                            prev_url = page.url\n"
                "                            click_box(page, sbox)\n"
                "                            open_dead = _dead(7.0)\n"
                "                            while time.monotonic() < open_dead:\n"
                "                                bt_open = dom_text(page)\n"
                "                                if seed_reply and seed_reply in bt_open:\n"
                "                                    break\n"
                "                                if not seed_reply and page.url != prev_url and 'session' in page.url.lower():\n"
                "                                    break\n"
                "                                page.wait_for_timeout(200)\n"
                "                            bt_open = dom_text(page)\n"
                "                            if has_rendered_app_ui(page) and len(bt_open.strip()) > 20:\n"
                "                                res['has_app_ui'] = True\n"
                "                            if seed_reply:\n"
                "                                res['seed_opened'] = (seed_reply in bt_open)\n"
                "                            else:\n"
                "                                res['seed_opened'] = (page.url != prev_url and 'session' in page.url.lower())\n"
                "                        if res['seed_opened'] and followup_cfg and time.monotonic() < script_deadline:\n"
                "                            if focus_prompt_field(page, 720):\n"
                "                                page.wait_for_timeout(250)\n"
                "                                page.keyboard.type(followup_cfg['prompt'])\n"
                "                                page.keyboard.press('Enter')\n"
                "                                f_dead = _dead(10.0)\n"
                "                                while time.monotonic() < f_dead:\n"
                "                                    bt_f = dom_text(page)\n"
                "                                    if followup_cfg['reply'] in bt_f:\n"
                "                                        res['followup_ok'] = (not seed_reply) or (seed_reply in bt_f)\n"
                "                                        break\n"
                "                                    page.wait_for_timeout(150)\n"
                "                    elif not res['has_app_ui'] and sbox is not None:\n"
                "                        click_box(page, sbox)\n"
                "                        sel_dead = _dead(5.0)\n"
                "                        while time.monotonic() < sel_dead:\n"
                "                            if has_rendered_app_ui(page) and len(dom_text(page).strip()) > 20:\n"
                "                                res['has_app_ui'] = True\n"
                "                                break\n"
                "                            page.wait_for_timeout(200)\n"
                "                        if opened_search and not res['has_app_ui']:\n"
                "                            page.keyboard.press('Escape')\n"
                "                            page.wait_for_timeout(400)\n"
                "                    elif opened_search:\n"
                "                        page.keyboard.press('Escape')\n"
                "                        page.wait_for_timeout(400)\n"
                "            if res['loaded'] and stream_cfg and res['has_app_ui'] and time.monotonic() < script_deadline:\n"
                "                if focus_prompt_field(page, 420):\n"
                "                    page.wait_for_timeout(250)\n"
                "                    page.keyboard.type(stream_cfg['prompt'])\n"
                "                    page.keyboard.press('Enter')\n"
                "                    first_nd, second_nd = stream_cfg['first'], stream_cfg['second']\n"
                "                    s_dead = _dead(9.0)\n"
                "                    while time.monotonic() < s_dead:\n"
                "                        bt = dom_text(page)\n"
                "                        if first_nd in bt:\n"
                "                            res['stream_partial_ok'] = (second_nd not in bt)\n"
                "                            break\n"
                "                        page.wait_for_timeout(120)\n"
                "                    pathlib.Path(gate_file).write_text('go')\n"
                "                    c_dead = _dead(9.0)\n"
                "                    while time.monotonic() < c_dead:\n"
                "                        bt = dom_text(page)\n"
                "                        if first_nd in bt and second_nd in bt:\n"
                "                            res['stream_complete_ok'] = True\n"
                "                            break\n"
                "                        page.wait_for_timeout(120)\n"
                "            if res['loaded'] and res['has_app_ui'] and time.monotonic() < script_deadline:\n"
                "                r2 = page.reload(wait_until='domcontentloaded', timeout=10000)\n"
                "                rel_dead = _dead(7.0)\n"
                "                body2 = ''\n"
                "                has_input2 = False\n"
                "                while time.monotonic() < rel_dead:\n"
                "                    body2 = dom_text(page)\n"
                "                    has_input2 = has_rendered_app_ui(page)\n"
                "                    if seed_title and not stream_cfg:\n"
                "                        want_ok = has_input2 and (not seed_reply or seed_reply in body2) and (not followup_cfg or followup_cfg.get('reply', '') in body2)\n"
                "                    else:\n"
                "                        want_ok = has_input2 and (not stream_cfg or stream_cfg.get('second', '') in body2)\n"
                "                    if want_ok:\n"
                "                        break\n"
                "                    page.wait_for_timeout(200)\n"
                "                if seed_title and not stream_cfg:\n"
                "                    if seed_reply:\n"
                "                        seed_persisted = (seed_reply in body2) and (not followup_cfg or followup_cfg.get('reply', '') in body2)\n"
                "                    else:\n"
                "                        seed_persisted = ('session' in page.url.lower() and has_input2)\n"
                "                    res['reload_ok'] = (r2 is not None and r2.status == 200 and has_input2 and len(body2.strip()) > 20 and seed_persisted)\n"
                "                else:\n"
                "                    res['reload_ok'] = (r2 is not None and r2.status == 200 and has_input2 and len(body2.strip()) > 20 and (not stream_cfg or stream_cfg.get('second', '') in body2))\n"
                "        except Exception:\n"
                "            res['loaded'] = False\n"
                "        finally:\n"
                "            pathlib.Path(gate_file).write_text('go')\n"
                "    finally:\n"
                "        b.close()\n"
                "print(json.dumps(res))\n"
            )
            pw_res: dict[str, Any] | None = None
            last_err = ""
            timed_out = False
            for _attempt in range(2):
                Path(gate_file).unlink(missing_ok=True)
                try:
                    r_pw = subprocess.run(
                        [
                            sys.executable, "-I", "-c", pw_script, base + "/", password,
                            seed_title, seed_reply, str(proj), json.dumps(stream_cfg),
                            gate_file, "1" if test_unauth else "0", json.dumps(followup_cfg),
                        ],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=60.0,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    Path(gate_file).write_text("go")
                    timed_out = True
                    last_err = "playwright subprocess timed out after 60s"
                    continue
                if r_pw.returncode == 0 and r_pw.stdout.strip().startswith("{"):
                    try:
                        pw_res = json.loads(r_pw.stdout.strip())
                        break
                    except json.JSONDecodeError:
                        pass
                timed_out = False
                last_err = f"rc={r_pw.returncode}: {(r_pw.stderr or r_pw.stdout)[-500:]}"
            if pw_res is None:
                if uid is not None and timed_out:
                    pw_res = {
                        "loaded": False,
                        "http_errors": 1,
                        "asset_failures": 0,
                        "external_requests": 0,
                        "page_errors": 0,
                        "has_app_ui": False,
                        "seed_visible": False,
                        "seed_opened": False,
                        "followup_ok": False,
                        "reload_ok": False,
                        "stream_partial_ok": False,
                        "stream_complete_ok": False,
                        "unauth_gate_ok": False,
                        "unauth_wrong_pw_rejected": False,
                        "unauth_login_ok": False,
                    }
                else:
                    phase = "Gold" if uid is None else "Submission"
                    raise EvaluationError(f"{phase} Playwright Chromium infrastructure crash after retry ({last_err})")
            out["webui_delivery_ok"] = {
                "kind": "exact",
                "value": (
                    root_delivery_ok
                    and bool(pw_res.get("loaded"))
                    and bool(pw_res.get("has_app_ui"))
                    and int(pw_res.get("http_errors", 1)) == 0
                    and int(pw_res.get("asset_failures", 1)) == 0
                    and int(pw_res.get("external_requests", 1)) == 0
                ),
            }
            if stream_cfg:
                workflow_exercised = bool(pw_res.get("stream_partial_ok")) or bool(pw_res.get("stream_complete_ok"))
            elif followup_cfg:
                workflow_exercised = bool(pw_res.get("seed_opened")) or bool(pw_res.get("followup_ok"))
            elif seed_title:
                workflow_exercised = bool(pw_res.get("seed_visible")) and bool(pw_res.get("seed_opened"))
            elif test_unauth:
                workflow_exercised = bool(pw_res.get("unauth_login_ok"))
            else:
                workflow_exercised = bool(pw_res.get("has_app_ui"))
            out["pw_clean_runtime"] = {
                "kind": "exact",
                "value": (
                    workflow_exercised
                    and int(pw_res.get("http_errors", 1)) == 0
                    and int(pw_res.get("page_errors", 1)) == 0
                ),
            }
            out["pw_reload_ok"] = {"kind": "exact", "value": bool(pw_res.get("reload_ok"))}
            if test_unauth:
                out["pw_unauth_gate_ok"] = {"kind": "exact", "value": bool(pw_res.get("unauth_gate_ok"))}
                out["pw_unauth_wrong_pw_rejected"] = {"kind": "exact", "value": bool(pw_res.get("unauth_wrong_pw_rejected"))}
                out["pw_unauth_login_ok"] = {"kind": "exact", "value": bool(pw_res.get("unauth_login_ok"))}
            if seed_title:
                out["pw_seed_visible"] = {"kind": "exact", "value": bool(pw_res.get("seed_visible"))}
                if not stream_cfg:
                    out["pw_seed_opened"] = {"kind": "exact", "value": bool(pw_res.get("seed_opened"))}
            if followup_cfg:
                out["pw_followup_ok"] = {"kind": "exact", "value": bool(pw_res.get("followup_ok"))}
                r_ls2 = subprocess.run(
                    binary_cmd + ["--server", base, "session", "list", "--format", "json"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=15.0,
                    check=False,
                    **_popen_kwargs(uid, proj, env),
                )
                ls2_out, ls2_u8 = _decode_strict_utf8(r_ls2.stdout[:MAX_OUTPUT_BYTES])
                try:
                    ls2_data = json.loads(ls2_out) if (r_ls2.returncode == 0 and ls2_u8) else []
                except json.JSONDecodeError:
                    ls2_data = []
                same_only = (
                    isinstance(ls2_data, list)
                    and len(ls2_data) == 1
                    and isinstance(ls2_data[0], dict)
                    and bool(seed_id)
                    and ls2_data[0].get("id") == seed_id
                )
                out["handoff_no_duplicate_session"] = {"kind": "exact", "value": same_only}
                export_ok = False
                if same_only and all(32 < ord(ch) < 127 for ch in seed_id):
                    r_ex = subprocess.run(
                        binary_cmd + ["--server", base, "session", "export", seed_id],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        timeout=15.0,
                        check=False,
                        **_popen_kwargs(uid, proj, env),
                    )
                    ex_out, ex_u8 = _decode_strict_utf8(r_ex.stdout[:MAX_OUTPUT_BYTES])
                    if r_ex.returncode == 0 and ex_u8:
                        f_prompt = str(followup_cfg.get("prompt", ""))
                        f_reply = str(followup_cfg.get("reply", ""))
                        export_ok = _validate_cli_session_export(
                            ex_out,
                            expected_sid=seed_id,
                            ordered_turns=[
                                ("user", seed_prompt),
                                ("assistant", seed_reply),
                                ("user", f_prompt),
                                ("assistant", f_reply),
                            ],
                        )
                out["handoff_export_has_both_turns"] = {"kind": "exact", "value": export_ok}
            if stream_cfg:
                out["pw_stream_partial_ok"] = {"kind": "exact", "value": bool(pw_res.get("stream_partial_ok"))}
                out["pw_stream_complete_ok"] = {"kind": "exact", "value": bool(pw_res.get("stream_complete_ok"))}
        return out, False
    finally:
        if srv is not None and srv.poll() is None:
            srv.terminate()
            try:
                srv.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv.kill()


def _run_service_case(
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
    """Exercise background service configuration, start/status/restart/stop, client reuse, and CLI reload."""
    svc_env = {k: v for k, v in env.items() if k != "OPENCODE_PASSWORD"}
    out: dict[str, Any] = {}
    url_re = re.compile(r"^https?://(?:127\.0\.0\.1|localhost):(\d+)/?$")
    cfg_p = proj / "opencode.json"
    seeded_cfg: dict[str, Any] = {}
    if cfg_p.is_file():
        seeded_cfg = json.loads(cfg_p.read_text(encoding="utf-8"))

    def _run_cmd(args: list[str], cmd_timeout: float = 15.0) -> tuple[int, str, bool]:
        try:
            r = subprocess.run(
                binary_cmd + args,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=cmd_timeout,
                check=False,
                **_popen_kwargs(uid, proj, svc_env),
            )
        except subprocess.TimeoutExpired:
            return -1, "", True
        txt, u8 = _decode_strict_utf8(r.stdout[:MAX_OUTPUT_BYTES])
        _, eu8 = _decode_strict_utf8(r.stderr[:MAX_OUTPUT_BYTES])
        return (r.returncode if (u8 and eu8) else -2), txt.strip(), False

    try:
        rc, _, to = _run_cmd(["service", "set", "env", "QA_SVC_VAR", "HELLO_99"])
        out["set_env_rc"] = {"kind": "exact", "value": rc}
        if to:
            return out, True

        rc, val, to = _run_cmd(["service", "get", "env", "QA_SVC_VAR"])
        out["get_env_rc"] = {"kind": "exact", "value": rc}
        out["get_env_val"] = {"kind": "exact", "value": val}
        if to:
            return out, True

        rc, _, to = _run_cmd(["service", "unset", "env", "QA_SVC_VAR"])
        out["unset_env_rc"] = {"kind": "exact", "value": rc}
        if to:
            return out, True

        rc, val2, to = _run_cmd(["service", "get", "env", "QA_SVC_VAR"])
        out["get_env_after_unset_empty"] = {"kind": "exact", "value": rc == 0 and val2 == ""}
        if to:
            return out, True

        def _probe_live_service_api(svc_url: str) -> bool:
            st, _, body = _http_call(
                svc_url.rstrip("/"),
                "GET",
                "/api/info",
                None,
                timeout=5.0,
                allow_transport_errors=True,
            )
            return st in (200, 401) and isinstance(body, dict) and bool(body)

        rc, start_url, to = _run_cmd(["service", "start"], cmd_timeout=20.0)
        m_start = url_re.match(start_url)
        out["start_rc"] = {"kind": "exact", "value": rc}
        out["start_url_ok"] = {"kind": "exact", "value": bool(m_start)}
        if to or not m_start:
            return out, to
        out["start_live_http_ok"] = {"kind": "exact", "value": _probe_live_service_api(start_url)}

        rc, status_url, to = _run_cmd(["service", "status"])
        out["status_running_ok"] = {"kind": "exact", "value": rc == 0 and status_url == start_url}
        if to:
            return out, True

        # Client run reusing background service (no --standalone)
        llm_before = len(llm.requests) if llm is not None else 0
        rc, run_out, to = _run_cmd(
            ["run", "--auto", "--model", "mock/mock-1", "Service ping SVC_PING_77"],
            cmd_timeout=min(25.0, timeout),
        )
        out["client_run_rc"] = {"kind": "exact", "value": rc}
        out["client_run_has_reply"] = {"kind": "exact", "value": "SVC_PONG_77" in run_out}
        out["client_run_llm_called"] = {
            "kind": "exact",
            "value": llm is not None
            and any("SVC_PING_77" in json.dumps(req) for req in llm.requests[llm_before:]),
        }
        if to:
            return out, True

        rc_pre, pre_list_out, to = _run_cmd(["session", "list", "--format", "json"])
        pre_ok, pre_sids = (
            _validate_cli_session_list(pre_list_out) if rc_pre == 0 else (False, [])
        )
        pre_sid = pre_sids[0] if (pre_ok and pre_sids) else ""
        out["pre_restart_session_ok"] = {"kind": "exact", "value": bool(pre_sid)}
        if to:
            return out, True

        # Update project config from our immutable seeded snapshot (never parse candidate-modified files)
        reloaded_cfg = dict(seeded_cfg)
        reloaded_cfg["username"] = "svc-reloaded-99"
        cfg_payload = json.dumps(reloaded_cfg, indent=2)
        if uid is not None:
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import os, pathlib, sys, tempfile; "
                        "dst = pathlib.Path(sys.argv[1]); "
                        "fd, tmp = tempfile.mkstemp(prefix='.cfg_reload_', dir=str(dst.parent)); "
                        "f = os.fdopen(fd, 'w', encoding='utf-8'); "
                        "f.write(sys.stdin.read()); f.close(); "
                        "os.replace(tmp, dst)"
                    ),
                    str(cfg_p),
                ],
                input=cfg_payload,
                text=True,
                capture_output=True,
                timeout=10.0,
                **_popen_kwargs(uid, proj, env),
            )
        else:
            if cfg_p.is_symlink():
                cfg_p.unlink()
            cfg_p.write_text(cfg_payload, encoding="utf-8")

        rc, rel_out, to = _run_cmd(["reload"])
        out["reload_rc"] = {"kind": "exact", "value": rc}
        out["reload_nonempty"] = {"kind": "exact", "value": bool(rel_out)}
        if to:
            return out, True

        rc, cfg_out, to = _run_cmd(["debug", "config"])
        out["config_reloaded_ok"] = {"kind": "exact", "value": rc == 0 and "svc-reloaded-99" in cfg_out}
        if to:
            return out, True

        # Restart service and verify persisted session survives with real listener & history
        rc, restart_url, to = _run_cmd(["service", "restart"], cmd_timeout=20.0)
        m_restart = url_re.match(restart_url)
        out["restart_rc"] = {"kind": "exact", "value": rc}
        out["restart_url_ok"] = {"kind": "exact", "value": bool(m_restart)}
        if to:
            return out, True
        out["restart_live_http_ok"] = {
            "kind": "exact",
            "value": bool(m_restart) and _probe_live_service_api(restart_url),
        }

        rc, list_out, to = _run_cmd(["session", "list", "--format", "json"])
        post_ok, post_sids = (
            _validate_cli_session_list(list_out) if rc == 0 else (False, [])
        )
        persisted_same = post_ok and bool(pre_sid) and (pre_sid in post_sids)
        out["persisted_after_restart"] = {"kind": "exact", "value": persisted_same}
        if to:
            return out, True

        export_ok = False
        if persisted_same and all(32 < ord(ch) < 127 for ch in pre_sid):
            rc_ex, ex_out, to_ex = _run_cmd(["session", "export", pre_sid], cmd_timeout=15.0)
            if to_ex:
                return out, True
            export_ok = rc_ex == 0 and _validate_cli_session_export(
                ex_out,
                expected_sid=pre_sid,
                ordered_turns=[("user", "SVC_PING_77"), ("assistant", "SVC_PONG_77")],
            )
        out["persisted_messages_after_restart"] = {"kind": "exact", "value": export_ok}

        rc, _, to = _run_cmd(["service", "stop"], cmd_timeout=15.0)
        out["stop_rc"] = {"kind": "exact", "value": rc}
        if to:
            return out, True

        rc, stop_status, to = _run_cmd(["service", "status"])
        out["status_stopped_ok"] = {"kind": "exact", "value": rc == 0 and stop_status.lower() == "stopped"}
        if m_restart:
            port_chk = int(m_restart.group(1))
            closed = False
            dead = time.monotonic() + 3.0
            while time.monotonic() < dead:
                try:
                    with socket.create_connection(("127.0.0.1", port_chk), timeout=0.2):
                        pass
                except OSError:
                    closed = True
                    break
                time.sleep(0.05)
            out["port_closed_after_stop"] = {"kind": "exact", "value": closed}
        return out, False
    finally:
        try:
            subprocess.run(
                binary_cmd + ["service", "stop"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=8.0,
                check=False,
                **_popen_kwargs(uid, proj, svc_env),
            )
        except (subprocess.TimeoutExpired, OSError):
            pass
        if uid is not None:
            kill_user(uid)


def _run_tui_default_entry_case(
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
    """Launch bare `opencode` (no --standalone/--server), verify background service auto-start, exit, and --continue --prompt reuse."""
    svc_env = {k: v for k, v in env.items() if k != "OPENCODE_PASSWORD"}
    out: dict[str, Any] = {}
    url_re = re.compile(r"^https?://(?:127\.0\.0\.1|localhost):(\d+)/?$")
    sock_name = f"oc_bare_{os.getpid()}_{_free_port()}"
    tmux_cmd = ["tmux", "-L", sock_name]

    def _run_cmd(args: list[str], cmd_timeout: float = 15.0) -> tuple[int, str, bool]:
        try:
            r = subprocess.run(
                binary_cmd + args,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=cmd_timeout,
                check=False,
                **_popen_kwargs(uid, proj, svc_env),
            )
        except subprocess.TimeoutExpired:
            return -1, "", True
        txt, u8 = _decode_strict_utf8(r.stdout[:MAX_OUTPUT_BYTES])
        _, eu8 = _decode_strict_utf8(r.stderr[:MAX_OUTPUT_BYTES])
        return (r.returncode if (u8 and eu8) else -2), txt.strip(), False

    def _capture_pane() -> str:
        cap = subprocess.run(
            [*tmux_cmd, "capture-pane", "-p", "-t", "tui"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
            **_popen_kwargs(uid, proj, svc_env),
        )
        return mask_text(cap.stdout, work_dir=str(proj), home_dir=str(home))

    def _wait_pane_all(needles: list[str], wait_s: float = 18.0) -> tuple[bool, str]:
        dead = time.monotonic() + wait_s
        last = ""
        lows = [n.lower() for n in needles]
        while time.monotonic() < dead:
            last = _capture_pane()
            cur_low = last.lower()
            if all(n in cur_low for n in lows):
                return True, last
            time.sleep(0.25)
        return False, last

    def _valid_live_service_url(u: str) -> bool:
        m = url_re.match(u)
        if not m or len(m.group(1)) > 5:
            return False
        pnum = int(m.group(1))
        if not (1 <= pnum <= 65535):
            return False
        try:
            with socket.create_connection(("127.0.0.1", pnum), timeout=1.0):
                return True
        except OSError:
            return False

    first_prompt = str(case.get("first_prompt", "DEFAULT_START_PROMPT_51"))
    first_reply = str(case.get("first_reply", "DEFAULT_START_REPLY_51"))
    cont_prompt = str(case.get("continue_prompt", "CONTINUE_PROMPT_52"))
    cont_reply = str(case.get("continue_reply", "CONTINUE_REPLY_52"))

    try:
        # 1. Launch bare `opencode` with NO --standalone and NO --server; wait until BOTH Build and Mock 1 settle
        subprocess.run(
            [*tmux_cmd, "new-session", "-d", "-s", "tui", "-x", "120", "-y", "40", "-c", str(proj), *binary_cmd],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15.0,
            check=False,
            **_popen_kwargs(uid, proj, svc_env),
        )
        ready_ok, _ = _wait_pane_all(["Build", "Mock 1"], 18.0)
        if uid is None and not ready_ok:
            return {**out, "bare_home_ready": {"kind": "exact", "value": False}}, True
        out["bare_home_ready"] = {"kind": "exact", "value": ready_ok}
        if ready_ok:
            time.sleep(0.4)
            subprocess.run([*tmux_cmd, "send-keys", "-t", "tui", "-l", first_prompt], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))
            subprocess.run([*tmux_cmd, "send-keys", "-t", "tui", "Enter"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))
            got_first, _ = _wait_pane_all([first_reply], 15.0)
            out["bare_first_turn_ok"] = {"kind": "exact", "value": got_first}
            subprocess.run([*tmux_cmd, "send-keys", "-t", "tui", "C-c"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))
            time.sleep(0.4)
            subprocess.run([*tmux_cmd, "send-keys", "-t", "tui", "C-c"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))
            time.sleep(0.6)
        else:
            out["bare_first_turn_ok"] = {"kind": "exact", "value": False}
        subprocess.run([*tmux_cmd, "kill-server"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))

        # 2. Verify background service was auto-started, reports a valid port, and is actively listening
        rc1, url1, to = _run_cmd(["service", "status"])
        if to:
            return out, True
        out["service_autostarted_ok"] = {"kind": "exact", "value": rc1 == 0 and _valid_live_service_url(url1)}

        # 3. Relaunch bare `opencode --continue --prompt ...` (still NO --standalone/--server)
        subprocess.run(
            [*tmux_cmd, "new-session", "-d", "-s", "tui", "-x", "120", "-y", "40", "-c", str(proj), *(binary_cmd + ["--continue", "--prompt", cont_prompt])],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15.0,
            check=False,
            **_popen_kwargs(uid, proj, svc_env),
        )
        got_cont, cont_pane = _wait_pane_all([cont_reply], 18.0)
        out["continue_prompt_reply_ok"] = {"kind": "exact", "value": got_cont}
        out["continue_preserves_first_reply"] = {"kind": "exact", "value": got_cont and (first_reply.lower() in cont_pane.lower())}
        subprocess.run([*tmux_cmd, "send-keys", "-t", "tui", "C-c"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))
        time.sleep(0.4)
        subprocess.run([*tmux_cmd, "send-keys", "-t", "tui", "C-c"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))
        time.sleep(0.6)
        subprocess.run([*tmux_cmd, "kill-server"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))

        # 4. Verify the SAME live background service URL was reused and single session holds both turns
        rc2, url2, to = _run_cmd(["service", "status"])
        if to:
            return out, True
        out["service_reused_same_url"] = {"kind": "exact", "value": rc2 == 0 and _valid_live_service_url(url2) and url2 == url1}

        rc_ls, ls_txt, to = _run_cmd(["session", "list", "--format", "json"])
        if to:
            return out, True
        one_ses, ls_sids = (
            _validate_cli_session_list(ls_txt, expected_len=1) if rc_ls == 0 else (False, [])
        )
        out["continue_single_session_ok"] = {"kind": "exact", "value": one_ses}
        both_exported = False
        if one_ses and ls_sids:
            sid = ls_sids[0]
            rc_ex, ex_txt, _ = _run_cmd(["session", "export", sid])
            both_exported = rc_ex == 0 and _validate_cli_session_export(
                ex_txt,
                expected_sid=sid,
                ordered_turns=[
                    ("user", first_prompt),
                    ("assistant", first_reply),
                    ("user", cont_prompt),
                    ("assistant", cont_reply),
                ],
            )
        out["continue_export_has_both_turns"] = {"kind": "exact", "value": both_exported}
        return out, False
    finally:
        try:
            subprocess.run([*tmux_cmd, "kill-server"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5.0, check=False, **_popen_kwargs(uid, proj, svc_env))
        except (subprocess.TimeoutExpired, OSError):
            pass
        try:
            subprocess.run(binary_cmd + ["service", "stop"], stdin=subprocess.DEVNULL, capture_output=True, timeout=8.0, check=False, **_popen_kwargs(uid, proj, svc_env))
        except (subprocess.TimeoutExpired, OSError):
            pass
        if uid is not None:
            kill_user(uid)


def _run_auth_login_pty_case(
    case: dict[str, Any],
    binary_cmd: list[str],
    proj: Path,
    home: Path,
    env: dict[str, str],
    ctx_vars: dict[str, str],
    uid: int | None,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    """Exercise local API-key `auth login --method key` in a real PTY (masked input + persistence) plus non-TTY rejection."""
    import fcntl
    import termios

    out: dict[str, Any] = {}
    integration = str(case.get("integration", "openai"))
    secret_key = str(case.get("secret_key", "sk-pty-login-test-123"))

    # 1. Negative control: non-TTY stdin must fail with interactive-terminal error
    try:
        r_neg = subprocess.run(
            binary_cmd + ["--standalone", "auth", "login", integration, "--method", "key"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15.0,
            check=False,
            **_popen_kwargs(uid, proj, env),
        )
    except subprocess.TimeoutExpired:
        return {"non_tty_rc": {"kind": "exact", "value": -1}}, True
    neg_out, neg_u8 = _decode_strict_utf8(r_neg.stdout[:MAX_OUTPUT_BYTES])
    neg_err, neg_eu8 = _decode_strict_utf8(r_neg.stderr[:MAX_OUTPUT_BYTES])
    neg_combined = (neg_out + "\n" + neg_err).lower() if (neg_u8 and neg_eu8) else ""
    out["non_tty_rejected_rc"] = {"kind": "exact", "value": r_neg.returncode != 0 and neg_u8 and neg_eu8}
    out["non_tty_mentions_tty"] = {"kind": "exact", "value": "interactive terminal" in neg_combined or "tty" in neg_combined}

    # 2. Interactive PTY login with sized terminal, masked input, and completion check
    mfd, sfd = pty.openpty()
    fcntl.ioctl(sfd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
    proc = subprocess.Popen(
        binary_cmd + ["--standalone", "auth", "login", integration, "--method", "key"],
        stdin=sfd,
        stdout=sfd,
        stderr=sfd,
        close_fds=True,
        **_popen_kwargs(uid, proj, env),
    )
    os.close(sfd)
    buf = bytearray()
    sent_key = False
    timed_out = False
    try:
        dead = time.monotonic() + min(20.0, timeout)
        while time.monotonic() < dead:
            rl, _, _ = select.select([mfd], [], [], 0.1)
            if rl:
                try:
                    chunk = os.read(mfd, 4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                except OSError:
                    break
            plain_so_far = _strip_ansi(buf.decode("utf-8", errors="replace")).lower()
            if not sent_key and "api key" in plain_so_far:
                time.sleep(0.15)
                try:
                    os.write(mfd, (secret_key + "\r").encode("utf-8"))
                except OSError:
                    break
                sent_key = True
            if proc.poll() is not None:
                while True:
                    rl2, _, _ = select.select([mfd], [], [], 0.05)
                    if not rl2:
                        break
                    try:
                        c2 = os.read(mfd, 4096)
                        if not c2:
                            break
                        buf.extend(c2)
                    except OSError:
                        break
                break
        try:
            rc_pty = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.terminate()
            try:
                rc_pty = proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                rc_pty = proc.wait(timeout=3)
    finally:
        try:
            os.close(mfd)
        except OSError:
            pass

    pty_txt = _strip_ansi(buf.decode("utf-8", errors="replace"))
    out["pty_login_rc"] = {"kind": "exact", "value": -1 if timed_out else rc_pty}
    out["pty_prompt_masked"] = {"kind": "exact", "value": sent_key and (secret_key not in pty_txt)}
    out["pty_connected_ok"] = {"kind": "exact", "value": bool(re.search(r"\bconnected\b", pty_txt.lower()))}  # anti-cheat-ok: checks CLI auth status output word boundary, not source scan

    # 3. Verify stored account persists across fresh standalone relaunch (list + export)
    try:
        r_ls = subprocess.run(
            binary_cmd + ["--standalone", "auth", "list", "--format", "json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15.0,
            check=False,
            **_popen_kwargs(uid, proj, env),
        )
        r_ex = subprocess.run(
            binary_cmd + ["--standalone", "auth", "export", integration],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15.0,
            check=False,
            **_popen_kwargs(uid, proj, env),
        )
    except subprocess.TimeoutExpired:
        return out, True
    ls_out, ls_u8 = _decode_strict_utf8(r_ls.stdout[:MAX_OUTPUT_BYTES])
    ex_out, ex_u8 = _decode_strict_utf8(r_ex.stdout[:MAX_OUTPUT_BYTES])
    try:
        ls_data = json.loads(ls_out) if (r_ls.returncode == 0 and ls_u8) else None
    except (json.JSONDecodeError, ValueError):
        ls_data = None
    try:
        ex_data = json.loads(ex_out) if (r_ex.returncode == 0 and ex_u8) else None
    except (json.JSONDecodeError, ValueError):
        ex_data = None
    out["list_has_integration"] = {
        "kind": "exact",
        "value": isinstance(ls_data, list)
        and any(
            isinstance(x, dict)
            and x.get("id") == integration
            and isinstance(x.get("connections"), list)
            and len(x["connections"]) >= 1
            for x in ls_data
        ),
    }
    out["export_has_key"] = {
        "kind": "exact",
        "value": isinstance(ex_data, list)
        and any(
            isinstance(x, dict)
            and x.get("integrationID") == integration
            and x.get("active") is True
            and isinstance(x.get("value"), dict)
            and x["value"].get("key") == secret_key
            for x in ex_data
        ),
    }
    return out, timed_out
