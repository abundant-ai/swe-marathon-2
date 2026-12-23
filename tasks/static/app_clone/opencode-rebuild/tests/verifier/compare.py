"""Deterministic output normalization and comparison for opencode-rebuild grading.

Handles masking of legitimate per-run variation (ephemeral session/message/part/
permission/project IDs, timestamps, PIDs, ephemeral loopback ports, hostnames,
and temporary directory paths) while preserving strict structural, behavioral,
and content parity.
"""
from __future__ import annotations

import json
import re
from typing import Any

# Ephemeral OpenCode v2.6.6 prefixed IDs (e.g. ses_..., msg_..., prt_..., per_..., job_..., wrk_...)
_OC_ID_RE = re.compile(
    r"\b(?:ses|msg|prt|per|prj|wrk|pty|sh|job|art|blb|aut|crd|frm|evt|spc|inb|err|acp)_[A-Za-z0-9_-]{8,}\b"
)
_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_ISO_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b")
_EPOCH_MS_RE = re.compile(r"\b1[6789]\d{11}\b")
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_PORT_RE = re.compile(r"(http://127\.0\.0\.1:)\d+")
_GIT_SHA_RE = re.compile(r"\b[0-9a-f]{40}\b")

_VOLATILE_JSON_KEYS = frozenset({
    "created",
    "updated",
    "started",
    "completed",
    "ended",
    "timestamp",
    "time",
    "pid",
    "hostname",
    "urls",
    "etag",
    "duration",
    "elapsed",
    "latency",
    "port",
    "commit",
    "sha",
    "hash",
    "revision",
})


def mask_text(text: str, *, work_dir: str = "", home_dir: str = "", tmp_dir: str = "", bin_path: str = "") -> str:
    """Normalize transient identifiers, paths, ports, timestamps, and ANSI codes in text.

    Used by the 2-phase A/B grader before comparing CLI stdout/stderr, tool
    outputs, and terminal snapshots across runs and implementations.

    Args:
        text: Raw captured UTF-8 text.
        work_dir: Workspace root path to replace with /WORK.
        home_dir: Home directory path to replace with /HOME.
        tmp_dir: Temporary directory path to replace with /TMP.
        bin_path: Executable path to replace with opencode.

    Returns:
        Normalized text with ephemeral tokens replaced deterministically by first
        appearance (e.g., <ID_0>, <ID_1>).
    """
    out = _ANSI_RE.sub("", text)
    if bin_path:
        out = out.replace(bin_path, "opencode")
    if work_dir:
        out = out.replace(work_dir, "/WORK")
    if home_dir:
        out = out.replace(home_dir, "/HOME")
    if tmp_dir:
        out = out.replace(tmp_dir, "/TMP")
    out = _PORT_RE.sub(r"\1<PORT>", out)
    out = _ISO_TS_RE.sub("<TS>", out)
    out = _EPOCH_MS_RE.sub("<EPOCH_MS>", out)
    out = _UUID_RE.sub("<UUID>", out)
    out = _GIT_SHA_RE.sub("<GIT_SHA>", out)

    id_map: dict[str, str] = {}

    def _sub_id(match: re.Match[str]) -> str:
        val = match.group(0)
        prefix = val.split("_", 1)[0]
        if val not in id_map:
            id_map[val] = f"<{prefix.upper()}_{len(id_map)}>"
        return id_map[val]

    out = _OC_ID_RE.sub(_sub_id, out)
    lines = [line.rstrip() for line in out.splitlines()]
    return "\n".join(lines).strip()


def normalize_json(
    value: Any,
    *,
    work_dir: str = "",
    home_dir: str = "",
    tmp_dir: str = "",
    _id_map: dict[str, str] | None = None,
) -> Any:
    """Recursively normalize JSON payloads for deterministic A/B parity comparison.

    Masks volatile keys (timestamps, PIDs, hostnames, URLs with random ports)
    and replaces ephemeral prefixed OpenCode IDs consistently by first appearance,
    while preserving key structure, value types (distinguishing 1, 1.0, and true),
    status codes, error tags, and list semantics.

    Args:
        value: Parsed JSON value (dict, list, str, int, float, bool, or None).
        work_dir: Workspace root path to replace with /WORK.
        home_dir: Home directory path to replace with /HOME.
        tmp_dir: Temporary directory path to replace with /TMP.
        _id_map: Internal per-call map ensuring identical IDs normalize identically.

    Returns:
        Normalized JSON-compatible Python structure.
    """
    id_map = {} if _id_map is None else _id_map

    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        s = value
        if work_dir:
            s = s.replace(work_dir, "/WORK")
        if home_dir:
            s = s.replace(home_dir, "/HOME")
        if tmp_dir:
            s = s.replace(tmp_dir, "/TMP")
        s = _PORT_RE.sub(r"\1<PORT>", s)
        s = _ISO_TS_RE.sub("<TS>", s)
        s = _UUID_RE.sub("<UUID>", s)
        s = _GIT_SHA_RE.sub("<GIT_SHA>", s)

        def _sub(match: re.Match[str]) -> str:
            tok = match.group(0)
            prefix = tok.split("_", 1)[0]
            if tok not in id_map:
                id_map[tok] = f"<{prefix.upper()}_{len(id_map)}>"
            return id_map[tok]

        return _OC_ID_RE.sub(_sub, s)
    if isinstance(value, list):
        return [normalize_json(item, work_dir=work_dir, home_dir=home_dir, tmp_dir=tmp_dir, _id_map=id_map) for item in value]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for k in sorted(value.keys()):
            if k in _VOLATILE_JSON_KEYS:
                result[k] = "<VOLATILE>"
            else:
                result[k] = normalize_json(value[k], work_dir=work_dir, home_dir=home_dir, tmp_dir=tmp_dir, _id_map=id_map)
        return result
    return str(value)


def json_equal_strict(expected: Any, actual: Any) -> bool:
    """Compare two normalized JSON values with strict Python type equality (1 != 1.0 != True).

    Args:
        expected: Normalized reference JSON value.
        actual: Normalized submission JSON value.

    Returns:
        True iff types and values match recursively.
    """
    if type(expected) is not type(actual):
        return False
    if isinstance(expected, dict):
        if set(expected.keys()) != set(actual.keys()):
            return False
        return all(json_equal_strict(expected[k], actual[k]) for k in expected)
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return False
        return all(json_equal_strict(a, b) for a, b in zip(expected, actual))
    return expected == actual


def canonical_json_str(value: Any) -> str:
    """Serialize a normalized value into deterministic canonical JSON text."""
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def compare_component(gold_val: Any, sub_val: Any, kind: str = "exact") -> tuple[bool, str]:
    """Compare a single graded component between verified gold output and submission output.

    Args:
        gold_val: Verified stable gold component value.
        sub_val: Submission component value (None if missing).
        kind: Comparison rule: 'exact', 'json', 'set_superset', 'text', or 'int'.

    Returns:
        Tuple of (passed, diagnostic_message).
    """
    if sub_val is None and gold_val is not None:
        return False, "submission missing component"
    if kind == "json":
        ok = json_equal_strict(gold_val, sub_val)
        return ok, "ok" if ok else f"json mismatch: gold={canonical_json_str(gold_val)[:180]} sub={canonical_json_str(sub_val)[:180]}"
    if kind == "set_superset":
        g_set = set(gold_val or [])
        s_set = set(sub_val or [])
        missing = sorted(g_set - s_set)
        return (not missing), ("ok" if not missing else f"missing items: {missing[:10]}")
    if kind == "text":
        g_norm = _canonicalize_multifile_output(str(gold_val).strip())
        s_norm = _canonicalize_multifile_output(str(sub_val).strip())
        ok = g_norm == s_norm
        return ok, "ok" if ok else f"text mismatch: gold={g_norm[:140]!r} sub={s_norm[:140]!r}"
    ok = gold_val == sub_val
    return ok, "ok" if ok else f"mismatch: gold={gold_val!r} sub={sub_val!r}"


def _canonicalize_multifile_output(text: str) -> str:
    """Sort file blocks in grep/glob multi-file outputs to avoid filesystem traversal or mtime tie noise."""
    if text.startswith("Found ") and " matches\n" in text:
        header, rest = text.split("\n", 1)
        blocks = [b.strip() for b in re.split(r"\n\s*\n+", rest.strip()) if b.strip()]
        blocks.sort()
        return header + "\n" + "\n\n".join(blocks)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 2 and all(ln.startswith(("/WORK/", "/HOME/")) for ln in lines):
        return "\n".join(sorted(lines))
    return text
