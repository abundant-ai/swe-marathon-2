"""Removes what legitimately differs between two runs of the same command: dates and times, the
durations and render progress KiCad reports, the run folder and HOME, and KiCad's warning about another instance's
lock file."""

from __future__ import annotations

import collections
import dataclasses
import hashlib
import math
import re
from decimal import Decimal

DATES = [
    (
        re.compile(
            r"(?<![A-Za-z0-9_/-])(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
            r"[T ](?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?"
            r"(?:[+-](?:[01]\d|2[0-3]):?[0-5]\d|Z)?(?![A-Za-z0-9_/-])"
        ),
        "<DATE>",
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9_/-])D:(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
            r"(?:[01]\d|2[0-3])[0-5]\d[0-5]\d(?:[+-]\d{2}'\d{2}'?|Z)?(?![A-Za-z0-9_/-])"
        ),
        "<PDFDATE>",
    ),
    # Before the bare day and time below, which would otherwise take their parts.
    (
        re.compile(
            r"(?<![A-Za-z0-9_/-])(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w* [A-Za-z]+ +"
            r"(?:0?[1-9]|[12]\d|3[01]) (?:[01]?\d|2[0-3]):[0-5]\d:[0-5]\d "
            r"(?:19|20)\d{2}(?![A-Za-z0-9_/-])"
        ),
        "<CDATE>",
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9_/-])(?:0?[1-9]|[12]\d|3[01])/(?:0?[1-9]|[12]\d|3[01])/"
            r"(?:(?:19|20)\d{2}|\d{2}) (?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?"
            r" ?(?:[AP]M)?(?![A-Za-z0-9_/-])"
        ),
        "<USDATE>",
    ),
    (re.compile(r"(?<=_DATE=)\d{8}\.\d{6}"), "<ODBDATE>"),
    (
        re.compile(
            r"(?<![A-Za-z0-9_/-])(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-"
            r"(?:0[1-9]|[12]\d|3[01])(?![A-Za-z0-9_/-])"
        ),
        "<DAY>",
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9_:/-])(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?![A-Za-z0-9_:/-])"
        ),
        "<TIME>",
    ),
]
# a folder a jobset run makes for itself, whatever its name (KiCad's are UUIDs)
TMP_JOB = re.compile(r"(<TMP>|/tmp)/[^/\s\"'<>]+")
# Line-leading wxLog timestamps ("13:12:52: Warning: ...") on stdout/stderr streams only.
WXLOG_TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?=: )", re.MULTILINE)
LOCK_WARNING = re.compile(
    r"^(?:(?:<TIME>|[0-9]{2}:[0-9]{2}:[0-9]{2}):\s*)?(?:Warning:\s*)?Invalid lock file '[^'\r\n]+'\.?\r?\n?",
    re.MULTILINE,
)
# How long a KiCad step took ("Export time 0.929 s", "Rendering time 0.148 s", "Elapsed time: 12 ms"):
# applied ONLY on stdout/stderr streams (is_stream=True), NEVER inside exported files.
DURATION = re.compile(
    r"(\b(?:Export|Render(?:ing)?|Elapsed|Total|Load(?:ing)?|Reload(?:ing)?|Import(?:ing)?|"
    r"Build(?:ing)?|Process(?:ing)?|Execut(?:ion|ing)|Generat(?:ion|ing)|"
    r"Conver(?:sion|ting)|Calculat(?:ion|ing)|Raytrac(?:ing|e)|Scene|Zone fill|"
    r"DRC|ERC|Plot(?:ting)?|Jobset)\s+time:?\s+)\d+(?:\.\d+)?\s?(m?s)\b",
    re.IGNORECASE,
)
# The ray tracer's progress lines ("Rendering: 87 %"): how many it prints depends on timing.
# Stripped only from stdout/stderr streams (compare_stream), never from exported files.
PROGRESS = re.compile(r"^Rendering: (?:100|[1-9]?[0-9]) %(?:\r?\n|\Z)", re.MULTILINE)

# Lines in exported files that are comments or generated timestamp headers where KiCad emits
# run dates/times (Gerber, Drill, Pos, DRC/ERC reports, VRML, PS, STEP, IPC-D-356, GenCAD,
# PCB stats, and netlist headers).
_GENERATED_LINE_PREFIXES = (
    "#",
    ";",
    "//",
    "**",
    "%%",
    "G04",
    "C  ",
    "<!--",
    "*",
    "!",
    "FILE_NAME(",
    "DATE ",
    "TIME ",
    "ERC report (",
    "Date:",
    "- Date:",
    "(Date:",
    ".TIM ",
    "( { EESchema Netlist",
    "Created",
    "Generated",
    "Exported",
    "Timestamp",
    "<title>",
    "<desc>",
)
# Inline structured generated-timestamp fields in exported files (JSON, s-expr, XML, Gerber, ODB++).
_GENERATED_FIELD_RES = (
    re.compile(
        r'"(?:date|creationdate|created|timestamp|datetime)"\s*:\s*"[^"]*"',
        re.IGNORECASE,
    ),
    re.compile(r'\(\s*date\s+(?:"[^"]*"|[^\s()"]+)\s*\)', re.IGNORECASE),
    re.compile(
        r"<(?:date|DateTime|CreationDate|Timestamp)\b[^>]*>[^<]*</(?:date|DateTime|CreationDate|Timestamp)>",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:dateTime|creationDate|CreationDate|CREATION_DATE|SAVE_DATE|_DATE)\s*[:=,]\s*[\"']?[^\"',*<>)\s]+[\"']?",
        re.IGNORECASE,
    ),
)


# IPC-2581 `<HistoryRecord origination="..." lastChange="...">` timestamp attributes
# (including XML namespace prefixes and multi-line start tags).
_IPC_HISTORY_TAG_RE = re.compile(
    r"<(?:[A-Za-z_][\w.-]*:)?HistoryRecord\b[^>]*>",
    re.DOTALL,
)
_IPC_HISTORY_ATTR_RE = re.compile(
    r'(\b(?:origination|lastChange)\s*=\s*)(["\'])([^"\']*)\2'
)
_ISO_DATE_OR_DT_RE = re.compile(
    r"^(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    r"(?:T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?"
    r"(?:[+-](?:[01]\d|2[0-3]):?[0-5]\d|Z)?)?$"
)


def _normalise_ipc_history_tag(m: re.Match[str]) -> str:
    def _sub_attr(am: re.Match[str]) -> str:
        prefix, quote, val = am.group(1), am.group(2), am.group(3)
        if _ISO_DATE_OR_DT_RE.fullmatch(val):
            return f"{prefix}{quote}{_sub_dates(val)}{quote}"
        return am.group(0)

    return _IPC_HISTORY_ATTR_RE.sub(_sub_attr, m.group(0))


def _sub_dates(s: str) -> str:
    for pattern, token in DATES:
        s = pattern.sub(token, s)
    return s


_TABULAR_EXTS = frozenset({".csv", ".tsv"})
_JSON_EXTS = frozenset({".json", ".gbrjob"})
_XML_EXTS = frozenset({".xml", ".cvg", ".xao"})


def _normalise_file_dates(text: str, ext: str = "") -> str:
    """Normalise timestamps in exported files using format-aware rules:
    - CSV/TSV: preserve every line verbatim (no date masking).
    - JSON/gbrjob: mask dates only inside explicit generated timestamp keys.
    - XML: mask dates only in XML comments and `<date>` / `dateTime=` / `creationDate=` fields.
    - Other text formats (Gerber, Drill, Pos, DRC/ERC `.rpt`, netlists, STEP, VRML, ODB++):
      mask dates on recognized generated header/comment lines or inline metadata fields."""
    ext_low = ext.lower()
    if ext_low in _TABULAR_EXTS:
        return text
    out_lines: list[str] = []
    if ext_low in _JSON_EXTS:
        json_date_re = _GENERATED_FIELD_RES[0]
        return json_date_re.sub(lambda m: _sub_dates(m.group(0)), text)
    if ext_low in _XML_EXTS:
        text = _IPC_HISTORY_TAG_RE.sub(_normalise_ipc_history_tag, text)
        xml_res = (_GENERATED_FIELD_RES[2], _GENERATED_FIELD_RES[3])
        for line in text.splitlines(keepends=True):
            if line.lstrip().startswith("<!--"):
                out_lines.append(_sub_dates(line))
                continue
            cur = line
            for field_re in xml_res:
                cur = field_re.sub(lambda m: _sub_dates(m.group(0)), cur)
            out_lines.append(cur)
        return "".join(out_lines)
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith(_GENERATED_LINE_PREFIXES):
            out_lines.append(_sub_dates(line))
            continue
        cur = line
        for field_re in _GENERATED_FIELD_RES:
            cur = field_re.sub(lambda m: _sub_dates(m.group(0)), cur)
        out_lines.append(cur)
    return "".join(out_lines)


def normalise(
    text: str,
    root: str,
    home: str | None = None,
    *,
    is_stream: bool = True,
    ext: str = "",
) -> str:
    """`text` with the run folder `root` written as <ROOT>, HOME as <HOME>, TMPDIR (HOME's
    sibling `tmp`) as <TMP>, and jobset temp folders as <TMP>/<UUID>. When `is_stream=True`
    (stdout/stderr), applies full date and KiCad step-duration masking; when `is_stream=False`
    (exported files), normalises dates using format-aware rules for `ext` and never masks
    durations."""
    text = text.replace(root, "<ROOT>")
    if home:
        if home.endswith("/home"):
            text = text.replace(home[: -len("home")] + "tmp", "<TMP>")
        text = text.replace(home, "<HOME>")
    text = TMP_JOB.sub("<TMP>/<UUID>", text)
    if is_stream:
        text = _sub_dates(text)
        text = WXLOG_TIME.sub("<TIME>", text)
        text = DURATION.sub(r"\1<DURATION> \2", text)
    else:
        text = _normalise_file_dates(text, ext=ext)
    return text


def _top_items(text: str):
    """(start, end) of each child of the root s-expression list."""
    items, depth, start, in_str, i = [], 0, 0, False, 0
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
            if depth == 2:
                start = i
        elif c == ")":
            if depth == 2:
                items.append((start, i + 1))
            depth -= 1
        i += 1
    return items


_ID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_SORTED_CHILDREN = ("(footprint", "(module")


# Where a board/schematic holds generated ids: its items' (uuid ...), sheet (path ...),
# group (members ...) and old (tstamp ...); scanned string-aware so literal quoted text
# such as `(gr_text "(uuid ...)")` is never treated as a generated identifier.
_SEXPR_STR = r'"(?:\\[\s\S]|[^"\\])*(?:"|\Z)'
_SEXPR_ID_OR_STR = re.compile(
    rf'{_SEXPR_STR}|(\((?:uuid|tstamp|path|members)(?=[\s")])(?:[^()"]|{_SEXPR_STR})*)'
)
_SEXPR_OWN_ID_OR_STR = re.compile(
    rf'{_SEXPR_STR}|(\((?:uuid|tstamp)(?=[\s")])(?:[^()"]|{_SEXPR_STR})*)'
)
_SEXPR_PATH_OR_STR = re.compile(
    rf'{_SEXPR_STR}|(\(path(?=[\s")])(?:[^()"]|{_SEXPR_STR})*)'
)
_SEXPR_PRIORITY_OR_STR = re.compile(rf"{_SEXPR_STR}|(\(priority\s+(?:\d+|<N>)\))")
_SEXPR_TEARDROP_PRIORITY_OR_STR = re.compile(rf"{_SEXPR_STR}|(\(priority \d+\))")
_SEXPR_MEMBERS_OR_STR = re.compile(
    rf'{_SEXPR_STR}|(\(members((?:\s+"(?:\\[\s\S]|[^"\\])*")*)\s*\))'
)
_PLACEHOLDER_ID = re.compile(r"<(?:ID\d*|DUP_ID:\d+|DUP_PATH:\d+|PATH_ID:[0-9a-f]+)>")
_PLACEHOLDER_PRIORITY = re.compile(r"\(priority\s+<N>\)")


def _mask_teardrop_priority(text: str) -> str:
    """Replace `(priority <digits>)` with `(priority <N>)` only outside quoted strings."""
    return _SEXPR_TEARDROP_PRIORITY_OR_STR.sub(
        lambda m: "(priority <N>)" if m.group(1) is not None else m.group(0),
        text,
    )


def _iter_members_lists(text: str):
    """Yield the raw member-argument substring of each unquoted `(members ...)` form."""
    for m in _SEXPR_MEMBERS_OR_STR.finditer(text):
        if m.group(1) is not None:
            yield m.group(2)


def _sub_members_lists(text: str, repl_fn) -> str:
    """Substitute each unquoted `(members ...)` form using `repl_fn(args_str)`, leaving
    quoted strings untouched."""
    return _SEXPR_MEMBERS_OR_STR.sub(
        lambda m: repl_fn(m.group(2)) if m.group(1) is not None else m.group(0),
        text,
    )


def _has_placeholder_token(text: str) -> bool:
    """True if `text` already contains literal verifier placeholder tokens inside an unquoted
    id field or teardrop priority (which must never be allowed to spoof masked output)."""
    for m in _SEXPR_ID_OR_STR.finditer(text):
        chunk = m.group(1)
        if chunk is not None and _PLACEHOLDER_ID.search(chunk):
            return True
    for m in _SEXPR_PRIORITY_OR_STR.finditer(text):
        chunk = m.group(1)
        if chunk is not None and _PLACEHOLDER_PRIORITY.search(chunk):
            return True
    return False


def _count_own_uuids(
    text: str,
) -> tuple[
    collections.Counter[str], collections.Counter[str], collections.Counter[str]
]:
    """Count occurrences of each UUID across unquoted `(uuid ...)`/`(tstamp ...)` fields, plus
    per-UUID and per-full-path counts across unquoted `(path ...)` fields so collapsing distinct
    footprints onto the same schematic symbol UUID is detected while fresh UUIDs and
    shared hierarchical sheet prefixes still match."""
    own_counts: collections.Counter[str] = collections.Counter()
    for m in _SEXPR_OWN_ID_OR_STR.finditer(text):
        chunk = m.group(1)
        if chunk is not None:
            for u in _ID.findall(chunk):
                own_counts[u.lower()] += 1
    path_uuid_counts: collections.Counter[str] = collections.Counter()
    path_full_counts: collections.Counter[str] = collections.Counter()
    for m in _SEXPR_PATH_OR_STR.finditer(text):
        chunk = m.group(1)
        if chunk is None:
            continue
        uuids = _ID.findall(chunk)
        if uuids:
            for u in uuids:
                path_uuid_counts[u.lower()] += 1
            path_full_counts["/".join(u.lower() for u in uuids)] += 1
    return own_counts, path_uuid_counts, path_full_counts


def seed_ids(text: str, ids: dict[str, str]) -> None:
    """Register every UUID in unquoted KiCad s-expression id fields of `text` into `ids` in
    first-appearance order, anchoring unchanged project files identically on both expected and
    candidate runs."""
    for m in _SEXPR_ID_OR_STR.finditer(text):
        chunk = m.group(1)
        if chunk is not None:
            for u in _ID.findall(chunk):
                ids.setdefault(u.lower(), f"<ID{len(ids)}>")


def number_ids(text: str, ids: dict[str, str] | None = None) -> str:
    """Each distinct id (UUID) replaced by its order of first appearance, <ID0>, <ID1>...: ids
    may be new on each run, but an id used in several places (a group's members, a sheet path,
    a symbol instance) must still name the same item. Pass a shared `ids` dict across multiple
    KiCad s-expression files produced by one run to enforce cross-file UUID consistency."""
    if ids is None:
        ids = {}

    def one(m: re.Match[str]) -> str:
        chunk = m.group(1)
        if chunk is None:
            return m.group(0)
        chunk = chunk.replace("<ID", "<RAW_ID")
        return _ID.sub(
            lambda i: ids.setdefault(i.group(0).lower(), f"<ID{len(ids)}>"), chunk
        )

    return _SEXPR_ID_OR_STR.sub(one, text)


def _masked(
    item: str,
    uuid_counts: (
        tuple[
            collections.Counter[str],
            collections.Counter[str],
            collections.Counter[str],
        ]
        | collections.Counter[str]
        | None
    ) = None,
    shared_ids: dict[str, str] | None = None,
    path_ids: dict[str, str] | None = None,
) -> str:
    if isinstance(uuid_counts, tuple):
        own_counts, path_uuid_counts, path_full_counts = uuid_counts
    else:
        own_counts, path_uuid_counts, path_full_counts = uuid_counts, None, None

    def one(m: re.Match[str]) -> str:
        raw_chunk = m.group(1)
        if raw_chunk is None:
            return m.group(0)
        chunk = (
            raw_chunk.replace("<ID", "<RAW_ID")
            .replace("<DUP_ID", "<RAW_DUP_ID")
            .replace("<DUP_PATH", "<RAW_DUP_PATH")
            .replace("<PATH_ID", "<RAW_PATH_ID")
        )
        if own_counts is not None and chunk.startswith(("(uuid", "(tstamp")):

            def sub_own(i: re.Match[str]) -> str:
                u = i.group(0).lower()
                cnt = own_counts.get(u, 1)
                if shared_ids and u in shared_ids:
                    tok = shared_ids[u]
                    return tok if cnt <= 1 else f"{tok}<DUP_ID:{cnt}>"
                return "<ID>" if cnt <= 1 else f"<DUP_ID:{cnt}>"

            return _ID.sub(sub_own, chunk)
        if path_uuid_counts is not None and chunk.startswith("(path"):
            uuids = _ID.findall(chunk)
            if not uuids:
                return chunk
            full_key = "/".join(u.lower() for u in uuids)
            full_cnt = (
                path_full_counts.get(full_key, 1) if path_full_counts is not None else 1
            )
            last_idx = len(uuids) - 1
            seen = [0]

            def sub_path_uuid(i: re.Match[str]) -> str:
                idx = seen[0]
                seen[0] += 1
                u = i.group(0).lower()
                if shared_ids and u in shared_ids:
                    tok = shared_ids[u]
                elif path_ids and u in path_ids:
                    tok = path_ids[u]
                else:
                    cnt = path_uuid_counts.get(u, 1)
                    tok = "<ID>" if cnt <= 1 else f"<DUP_ID:{cnt}>"
                if idx == last_idx and full_cnt > 1:
                    return f"{tok}<DUP_PATH:{full_cnt}>"
                return tok

            return _ID.sub(sub_path_uuid, chunk)
        if shared_ids:
            return _ID.sub(lambda i: shared_ids.get(i.group(0).lower(), "<ID>"), chunk)
        return _ID.sub("<ID>", chunk)

    return _SEXPR_ID_OR_STR.sub(one, item)


_MEMBERS = re.compile(r'\(members((?:\s+"[^"]*")*)\s*\)')


def _own_id(item: str) -> str | None:
    """The id of an item: its direct (uuid "...") child."""
    for a, b in _top_items(item):
        m = _ID.search(item, a, b) if item.startswith("(uuid", a) else None
        if m:
            return m.group(0).lower()
    return None


def _strict_top_items(
    text: str,
    *,
    expected_head: str | None = None,
    allow_head_atoms: bool = False,
) -> list[tuple[int, int]] | None:
    """Validate that `text` is a single balanced s-expression with no stray non-whitespace
    tokens between child items or after the closing ')', and return `(start, end)` spans of
    its direct child s-expressions, or `None` if malformed."""
    n = len(text)
    i = 0
    while i < n and text[i].isspace():
        i += 1
    if i >= n or text[i] != "(":
        return None
    i += 1
    if expected_head is not None:
        if not text.startswith(expected_head, i):
            return None
        i += len(expected_head)
        if i >= n or not (text[i].isspace() or text[i] in "()"):
            return None
    elif not allow_head_atoms:
        # Read a single bare head symbol immediately after '('
        j = i
        while j < n and not text[j].isspace() and text[j] not in '()"':
            j += 1
        if j == i:
            return None
        i = j
    items: list[tuple[int, int]] = []
    depth = 1
    start = 0
    in_str = False
    seen_child = False
    root_closed = False
    while i < n:
        c = text[i]
        if root_closed:
            if not c.isspace():
                return None
        elif in_str:
            if c == "\\":
                i += 1
                if i >= n:
                    return None
            elif c == '"':
                in_str = False
        elif depth == 1:
            if c.isspace():
                pass
            elif c == "(":
                depth = 2
                start = i
                seen_child = True
            elif c == ")":
                depth = 0
                root_closed = True
            elif c == '"':
                if seen_child or not allow_head_atoms:
                    return None
                in_str = True
            else:
                if seen_child or not allow_head_atoms:
                    return None
        else:
            if c == '"':
                in_str = True
            elif c == "(":
                depth += 1
            elif c == ")":
                if depth == 2:
                    items.append((start, i + 1))
                depth -= 1
        i += 1
    if in_str or not root_closed or depth != 0:
        return None
    return items


def _tarjan_sccs(nodes: list[int], adj: dict[int, list[int]]) -> list[list[int]]:
    """Iterative Tarjan's SCC algorithm returning components in reverse topological order
    (each component appears after all components it depends on), in O(V + E) time."""
    index_counter = 0
    indices: dict[int, int] = {}
    lowlink: dict[int, int] = {}
    on_stack: set[int] = set()
    tarjan_stack: list[int] = []
    sccs: list[list[int]] = []

    for start in nodes:
        if start in indices:
            continue
        indices[start] = lowlink[start] = index_counter
        index_counter += 1
        tarjan_stack.append(start)
        on_stack.add(start)
        call_stack: list[tuple[int, int]] = [(start, 0)]
        while call_stack:
            v, ei = call_stack[-1]
            nbrs = adj[v]
            if ei < len(nbrs):
                call_stack[-1] = (v, ei + 1)
                w = nbrs[ei]
                if w not in indices:
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    tarjan_stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, 0))
                elif w in on_stack:
                    lowlink[v] = min(lowlink[v], indices[w])
            else:
                call_stack.pop()
                if call_stack:
                    parent = call_stack[-1][0]
                    lowlink[parent] = min(lowlink[parent], lowlink[v])
                if lowlink[v] == indices[v]:
                    comp: list[int] = []
                    while True:
                        w = tarjan_stack.pop()
                        on_stack.remove(w)
                        comp.append(w)
                        if w == v:
                            break
                    sccs.append(comp)
    return sccs


def _resolve_group_digests(
    groups: list[tuple[int, str]],
    kids: list[str],
    names: dict[str, str],
    digest_fn,
) -> None:
    """Resolve nested `(group ...)` member digests in O(G + E) time using iterative Tarjan
    SCC condensation, breaking cycles deterministically without O(G^2) fixed-point scans."""
    if not groups:
        return
    gid_by_idx: dict[int, str | None] = {}
    idx_by_gid: dict[str, int] = {}
    raw_by_idx: dict[int, str] = {}
    for idx, r in groups:
        raw_by_idx[idx] = r
        gid = _own_id(r)
        gid_by_idx[idx] = gid
        if gid:
            idx_by_gid[gid] = idx

    nodes = [idx for idx, _ in groups]
    adj: dict[int, list[int]] = {}
    for idx, r in groups:
        nbrs: list[int] = []
        for member_args in _iter_members_lists(r):
            for raw_id in re.findall(r'"([^"]*)"', member_args):
                target = idx_by_gid.get(raw_id.lower())
                if target is not None:
                    nbrs.append(target)
        adj[idx] = nbrs

    for scc in _tarjan_sccs(nodes, adj):
        is_cyclic = len(scc) > 1 or (scc[0] in adj[scc[0]])
        if not is_cyclic:
            idx = scc[0]
            r = raw_by_idx[idx]
            resolved = _sub_members_lists(
                r,
                lambda args: (
                    "(members "
                    + " ".join(
                        sorted(
                            names.get(i.lower(), "?")
                            for i in re.findall(r'"([^"]*)"', args)
                        )
                    )
                    + ")"
                ),
            )
            kids[idx] = resolved
            gid = gid_by_idx[idx]
            if gid:
                names[gid] = digest_fn(resolved)
        else:
            scc_gids = {gid_by_idx[u] for u in scc if gid_by_idx[u]}
            pass1: dict[str, str] = {}
            for idx in scc:
                r = raw_by_idx[idx]
                resolved1 = _sub_members_lists(
                    r,
                    lambda args, _scc_gids=scc_gids: (
                        "(members "
                        + " ".join(
                            sorted(
                                "<CYCLE>"
                                if i.lower() in _scc_gids
                                else names.get(i.lower(), "?")
                                for i in re.findall(r'"([^"]*)"', args)
                            )
                        )
                        + ")"
                    ),
                )
                gid = gid_by_idx[idx]
                if gid:
                    pass1[gid] = digest_fn(resolved1)
            for idx in scc:
                r = raw_by_idx[idx]
                resolved2 = _sub_members_lists(
                    r,
                    lambda args, _pass1=pass1: (
                        "(members "
                        + " ".join(
                            sorted(
                                f"<CYCLE:{_pass1[i.lower()]}>"
                                if i.lower() in _pass1
                                else names.get(i.lower(), "?")
                                for i in re.findall(r'"([^"]*)"', args)
                            )
                        )
                        + ")"
                    ),
                )
                kids[idx] = resolved2
                gid = gid_by_idx[idx]
                if gid:
                    names[gid] = digest_fn(resolved2)


def _resolve_footprint_children(
    text: str,
    uuid_counts,
    shared_ids: dict[str, str] | None,
    path_ids: dict[str, str] | None = None,
) -> tuple[str, list[tuple[str, str]]] | None:
    """Resolve footprint-local `(group ... (members ...))` references against the footprint's
    children (including nested groups), mask IDs, and sort the footprint's children.
    Returns `(canonical_fp_text, [(raw_child, resolved_masked_child), ...])` or None if
    `text` is not a well-formed s-expression."""
    items = _strict_top_items(text, allow_head_atoms=True)
    if items is None:
        return None
    if not items:
        return _masked(text, uuid_counts, shared_ids, path_ids), []
    raw_kids = [text[a:b] for a, b in items]
    kids = list(raw_kids)
    fp_names: dict[str, str] = {}
    for r in raw_kids:
        if r.startswith("(group"):
            continue
        cid = _own_id(r)
        if cid:
            fp_names[cid] = hashlib.sha1(
                _masked(r, uuid_counts, shared_ids, path_ids).encode()
            ).hexdigest()[:12]
    fp_groups = [(idx, r) for idx, r in enumerate(raw_kids) if r.startswith("(group")]
    if fp_groups:
        _resolve_group_digests(
            fp_groups,
            kids,
            fp_names,
            lambda resolved: hashlib.sha1(
                _masked(resolved, uuid_counts, shared_ids, path_ids).encode()
            ).hexdigest()[:12],
        )
    masked_kids = [_masked(k, uuid_counts, shared_ids, path_ids) for k in kids]
    head = _masked(text[: items[0][0]], uuid_counts, shared_ids, path_ids)
    tail = _masked(text[items[-1][1] :], uuid_counts, shared_ids, path_ids)
    return (
        head + "\n".join(sorted(masked_kids)) + tail,
        list(zip(raw_kids, masked_kids)),
    )


def _canonical_path_id_map(
    raw: list[str],
    base_kids: list[str],
    path_uuid_counts: collections.Counter[str],
    shared_ids: dict[str, str] | None,
) -> dict[str, str]:
    """Canonicalize every unseeded UUID appearing multiple times across `(path ...)` fields
    (such as hierarchical sheet prefixes shared by footprints) by the sorted multiset of
    `(segment_index, item_digest)` of all items whose `(path ...)` references that UUID.
    Preserves exact sheet/hierarchy membership under arbitrary UUID regeneration and item
    reordering while keeping all trusted `shared_ids` anchors untouched."""
    owners: dict[str, list[tuple[int, str]]] = collections.defaultdict(list)
    for r, base_k in zip(raw, base_kids):
        if "(path" not in r:
            continue
        item_sig = hashlib.sha1(base_k.encode()).hexdigest()[:12]
        for m in _SEXPR_PATH_OR_STR.finditer(r):
            chunk = m.group(1)
            if chunk is None:
                continue
            for seg_idx, u_raw in enumerate(_ID.findall(chunk)):
                u = u_raw.lower()
                if shared_ids and u in shared_ids:
                    continue
                if path_uuid_counts.get(u, 0) > 1:
                    owners[u].append((seg_idx, item_sig))
    if not owners:
        return {}
    out: dict[str, str] = {}
    for u, occs in owners.items():
        occs.sort()
        payload = "|".join(f"{seg}:{sig}" for seg, sig in occs)
        out[u] = f"<PATH_ID:{hashlib.sha1(payload.encode()).hexdigest()[:12]}>"
    return out


def _sorted_items(
    text: str,
    depth: int,
    uuid_counts: (
        tuple[
            collections.Counter[str],
            collections.Counter[str],
            collections.Counter[str],
        ]
        | collections.Counter[str]
        | None
    ) = None,
    shared_ids: dict[str, str] | None = None,
) -> str | None:
    """`text` (one s-expression) with its children sorted, ids masked; at depth 1 the children
    of each footprint too (including footprint-local groups), and a teardrop zone's priority
    masked. A group's members, which are ids, become the sorted list of what those items are
    (a hash of their canonical text). Returns None if `text` is not a well-formed balanced
    s-expression."""
    if depth == 1:
        if _has_placeholder_token(text):
            return None
        uuid_counts = _count_own_uuids(text)
    if depth != 1:
        fp_res = _resolve_footprint_children(text, uuid_counts, shared_ids)
        return None if fp_res is None else fp_res[0]
    items = _strict_top_items(text, expected_head="kicad_pcb", allow_head_atoms=False)
    if items is None:
        return None
    if not items:
        return _masked(text, uuid_counts, shared_ids)
    raw = [text[a:b] for a, b in items]

    # Footprints get their own items (and footprint-local groups) resolved and sorted first,
    # so that what an id names does not depend on their order. When unseeded `(path ...)`
    # UUIDs are shared across items (e.g. hierarchical sheet prefixes), derive deterministic
    # `<PATH_ID:...>` tokens from each UUID's sorted owner-item signatures and re-resolve
    # with those tokens so sheet membership is preserved under UUID regeneration and reordering.
    def _build_kids(
        path_ids: dict[str, str] | None,
    ) -> tuple[list[str], dict[int, list[tuple[str, str]]]] | None:
        built: list[str] = []
        subs_map: dict[int, list[tuple[str, str]]] = {}
        for idx, r in enumerate(raw):
            if r.startswith(_SORTED_CHILDREN):
                fp_res = _resolve_footprint_children(
                    r, uuid_counts, shared_ids, path_ids
                )
                if fp_res is None:
                    return None
                sk, subs_pairs = fp_res
                built.append(sk)
                subs_map[idx] = subs_pairs
            else:
                built.append(r)
        return built, subs_map

    pass1 = _build_kids(None)
    if pass1 is None:
        return None
    kids, fp_resolved_subs = pass1
    path_ids: dict[str, str] | None = None
    if isinstance(uuid_counts, tuple):
        base_for_paths = [
            k if r.startswith(_SORTED_CHILDREN) else _masked(k, uuid_counts, shared_ids)
            for r, k in zip(raw, kids)
        ]
        computed_path_ids = _canonical_path_id_map(
            raw, base_for_paths, uuid_counts[1], shared_ids
        )
        if computed_path_ids:
            path_ids = computed_path_ids
            pass2 = _build_kids(path_ids)
            if pass2 is None:
                return None
            kids, fp_resolved_subs = pass2

    names: dict[str, str] = {}
    for idx, (r, k) in enumerate(
        zip(raw, kids)
    ):  # what each id names: a board item or a footprint's item
        is_sorted_child = r.startswith(_SORTED_CHILDREN)
        parent_tag = (
            hashlib.sha1(k.encode()).hexdigest()[:12] if is_sorted_child else ""
        )
        subs: list[tuple[str, str, bool, str]] = [(r, k, is_sorted_child, "")]
        if is_sorted_child:
            subs.extend(
                (raw_sub, masked_sub, True, parent_tag)
                for raw_sub, masked_sub in fp_resolved_subs[idx]
            )
        for own, body, already_masked, ptag in subs:
            i = _own_id(own)
            if i:
                masked_body = (
                    body
                    if already_masked
                    else _masked(body, uuid_counts, shared_ids, path_ids)
                )
                payload = f"{ptag}|{masked_body}" if ptag else masked_body
                names[i] = hashlib.sha1(payload.encode()).hexdigest()[:12]

    groups = [(i, r) for i, r in enumerate(raw) if r.startswith("(group")]
    _resolve_group_digests(
        groups,
        kids,
        names,
        lambda resolved: hashlib.sha1(
            _masked(resolved, uuid_counts, shared_ids, path_ids).encode()
        ).hexdigest()[:12],
    )
    kids = [
        _mask_teardrop_priority(k) if k.startswith("(zone") and "(teardrop" in k else k
        for k in kids
    ]
    kids = [
        k
        if r.startswith(_SORTED_CHILDREN)
        else _masked(k, uuid_counts, shared_ids, path_ids)
        for r, k in zip(raw, kids)
    ]
    return text[: items[0][0]] + "\n".join(sorted(kids)) + text[items[-1][1] :]


def canonical_board(text: str, shared_ids: dict[str, str] | None = None) -> str:
    """A board file as a set of items: KiCad's importers write a board's items (footprints,
    tracks, graphics, zones, groups) and the items of each footprint in a different order on
    each run, with new random ids, and KiCad gives teardrop zones different priorities on each
    run. So the items of the board and of each footprint are sorted and their ids masked; a
    group's members are compared as the items they name, and teardrop priorities are masked.
    Items still must match one for one, and each group must hold the same items. Malformed
    s-expressions are returned untouched so they never match a valid board."""
    if _has_placeholder_token(text):
        return "\0invalid-placeholder\n" + text
    out = _sorted_items(text, 1, shared_ids=shared_ids)
    return text if out is None else out


# Violations for which KiCad reports whichever of several equivalent items its parallel search
# reaches first, a different one from run to run: DRC violations about a whole net (any of its
# pads, tracks or vias), creepage (any of the closest segments, with a slightly different
# distance) and ERC's undriven power pins (any of the identical power symbols). Their items are
# compared by net only, and a creepage violation's actual distance is not compared.
NET_VIOLATIONS = (
    "unconnected_items",
    "skew_out_of_range",
    "creepage",
    "power_pin_not_driven",
)
_ACTUAL = re.compile(r"; actual [^)]*\)")
# A solder mask opening that bridges several items: KiCad names any one of them, even one on the
# other net, so only the mask shape and the number of items are compared.
BRIDGE_VIOLATIONS = ("solder_mask_bridge",)


_NET = re.compile(r"\[[^\]]+\]")
_NIL_UUID = "00000000-0000-0000-0000-000000000000"
_REPORT_TEXT_ITEM = re.compile(
    r"^(\s*)@\(([-+]?\d+(?:\.\d+)?)(\s*(?:mm|in|mils?|um|cm)?),\s*"
    r"([-+]?\d+(?:\.\d+)?)(\s*(?:mm|in|mils?|um|cm)?)\):\s+(.+)$"
)
# Valid KiCad DRC/ERC item description grammar (English C.UTF-8 GetSelectMenuText outputs).
_PCB_ITEM_DESC = re.compile(
    r"^(?:"
    r"(?:(?:PTH|SMD|NPTH|Edge\s+connector|Castellated|Aperture|Custom|Mechanical|Press-fit|Through-hole)\s+pad\b.*(?:\bof\b|\bon\s+\S+))"
    r"|(?:Pad\s+\S+.*(?:\bof\s+\S+|\bon\s+\S+))"
    r"|(?:(?:Track|Arc(?:\s+track)?)\b.*\bon\s+\S+)"
    r"|(?:(?:(?:Through(?:-hole)?|Blind/buried|Blind|Buried|Micro)\s+)?(?:Micro)?[Vv]ia\b.*\bon\s+\S+)"
    r"|(?:(?:(?:Copper|Filled|Keepout)\s+)?(?:[Zz]one|Rule\s+area|Keepout(?:\s+area)?|Teardrop)\b.*(?:\bon\s+\S+|\bof\s+\S+))"
    r"|(?:(?:Graphic\s+|PCB\s+|Copper\s+|Footprint\s+)?(?:[Ll]ine|[Aa]rc|[Cc]ircle|[Rr]ectangle|[Pp]olygon|[Bb]ezier|[Ss]egment|[Ss]hape|[Tt]ext(?:\s+box)?|[Tt]able|[Dd]imension|[Bb]ar\s?code)\b.*(?:\bon\s+\S+|\bof\s+\S+))"
    r"|(?:(?:Reference|Value|Field)\b.*(?:\bof\s+\S+|\bon\s+\S+))"
    r"|(?:Footprint\s+\S+)"
    r"|(?:(?:Board\s+(?:edge|outline)|(?:(?:PTH|NPTH|Drill|Mounting)\s+)?[Hh]ole|Cutout|Net\s+tie)\b)"
    r")"
)
_ERC_ITEM_DESC = re.compile(
    r"^(?:"
    r"(?:Symbol\s+\S+(?:.*\bPin\s+\S+|.*\[[^\]]+\]))"
    r"|(?:(?:(?:Hierarchical|Sheet|Power(?:\s+input|\s+output)?)\s+)?[Pp]in\s+\S+)"
    r"|(?:(?:(?:Global|Hierarchical|Local|Netclass(?:\s+directive)?)\s+)?[Ll]abel\b.*\S)"
    r"|(?:(?:Power\s+symbol|Sheet|Wire|Bus)\s+\S+)"
    r")"
)


def _is_valid_report_item_desc(desc: str, vtype: str) -> bool:
    """True if `desc` matches a legitimate KiCad DRC/ERC item description for `vtype`."""
    s = desc.strip()
    if not s:
        return False
    if vtype == "power_pin_not_driven":
        return bool(_ERC_ITEM_DESC.match(s))
    return bool(_PCB_ITEM_DESC.match(s))


def _is_finite_number(val: object) -> bool:
    if isinstance(val, Decimal):
        return val.is_finite()
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(val)
    )


def _normalise_report_item(
    item: dict,
    kind: str,
    vtype: str = "",
) -> tuple[dict, tuple[float, float] | None, str | None, str | None]:
    """Validate and normalise a nondeterministic DRC/ERC JSON violation item dict while
    preserving its required schema (`pos`, `uuid`, `description`, and any extra keys) and
    returning `(normalised, pos_xy, non_nil_uuid, raw_desc)` for violation-level checks."""
    out: dict[str, object] = {}
    pos_xy: tuple[float, float] | None = None
    non_nil_uuid: str | None = None
    raw_desc: str | None = None
    for k, v in item.items():
        if k == "pos":
            if (
                isinstance(v, dict)
                and "x" in v
                and "y" in v
                and all(
                    isinstance(ck, str) and _is_finite_number(cv)
                    for ck, cv in v.items()
                )
            ):
                pos_xy = (float(v["x"]), float(v["y"]))
                out[k] = {ck: "<NUM>" for ck in v}
            else:
                out[k] = "<INVALID_POS>"
        elif k == "uuid":
            if isinstance(v, str):
                if _ID.fullmatch(v):
                    if v.lower() == _NIL_UUID:
                        out[k] = "<NIL_UUID>"
                    else:
                        non_nil_uuid = v.lower()
                        out[k] = "<UUID>"
                elif v == "":
                    out[k] = ""
                else:
                    out[k] = "<INVALID_UUID>"
            else:
                out[k] = "<INVALID_UUID>"
        elif k == "description":
            if not isinstance(v, str) or not v.strip():
                out[k] = "<INVALID_DESC>"
            else:
                raw_desc = v.strip()
                if kind == "net":
                    m = _NET.search(v)
                    if m:
                        valid_item = _is_valid_report_item_desc(v, vtype)
                        out[k] = {"net": m.group(0), "valid_item": valid_item}
                    else:
                        out[k] = v
                else:  # bridge
                    if "Mask" in v:
                        out[k] = v
                    else:
                        valid_item = _is_valid_report_item_desc(v, vtype)
                        out[k] = {"bridged_item": valid_item}
        else:
            out[k] = v
    return out, pos_xy, non_nil_uuid, raw_desc


def _normalise_report_items(items: list, kind: str, vtype: str) -> list:
    """Normalise all items of a nondeterministic DRC/ERC JSON violation and record
    violation-level structural flags (degenerate origin-only positions, duplicate items,
    duplicate non-nil UUIDs, and coincident endpoints in `unconnected_items`)."""
    out: list = []
    coords: list[tuple[float, float]] = []
    identities: list[tuple[tuple[float, float], str]] = []
    non_nil_uuids: list[str] = []
    for item in items:
        if isinstance(item, dict):
            norm, pos_xy, uid, desc = _normalise_report_item(item, kind, vtype)
            out.append(norm)
            if pos_xy is not None:
                coords.append(pos_xy)
                if desc is not None:
                    identities.append((pos_xy, desc))
            if uid is not None:
                non_nil_uuids.append(uid)
        else:
            out.append(item)
    if (
        coords
        and len(coords) == len(items)
        and all(x == 0.0 and y == 0.0 for x, y in coords)
    ):
        out.append({"<flag>": "all_origin"})
    if (
        identities
        and len(identities) == len(items)
        and len(set(identities)) < len(identities)
    ):
        out.append({"<flag>": "duplicate_items"})
    if len(set(non_nil_uuids)) < len(non_nil_uuids):
        out.append({"<flag>": "duplicate_uuids"})
    return out


def _normalise_report_text_items(items: list[str], kind: str, vtype: str) -> list[str]:
    """Validate `@(x, y): description` syntax, KiCad item identity, and block-level
    non-degeneracy (origin-only positions, duplicate items, coincident `unconnected_items`
    endpoints) on a nondeterministic DRC/ERC text report violation block."""
    out: list[str] = []
    coords: list[tuple[float, float]] = []
    identities: list[tuple[tuple[float, float], str]] = []
    for line in items:
        m = _REPORT_TEXT_ITEM.match(line)
        if not m:
            out.append(f"\0invalid:{line}")
            continue
        indent, xs, u1, ys, u2, desc = m.groups()
        try:
            x, y = float(xs), float(ys)
        except ValueError:
            out.append(f"\0invalid:{line}")
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            out.append(f"\0invalid:{line}")
            continue
        pos_xy = (x, y)
        coords.append(pos_xy)
        identities.append((pos_xy, desc.strip()))
        if kind == "net":
            nm = _NET.search(desc)
            if nm:
                if not _is_valid_report_item_desc(desc, vtype):
                    out.append(f"\0invalid:{line}")
                else:
                    out.append(f"{indent}@(<NUM>{u1}, <NUM>{u2}): <item> {nm.group(0)}")
            else:
                out.append(f"{indent}@(<NUM>{u1}, <NUM>{u2}): {desc}")
        else:  # bridge
            if "Mask" in desc:
                out.append(line)
            elif not _is_valid_report_item_desc(desc, vtype):
                out.append(f"\0invalid:{line}")
            else:
                out.append(f"{indent}@(<NUM>{u1}, <NUM>{u2}): <bridged item>")
    if (
        coords
        and len(coords) == len(items)
        and all(x == 0.0 and y == 0.0 for x, y in coords)
    ):
        out.append("\0all_origin")
    if (
        identities
        and len(identities) == len(items)
        and len(set(identities)) < len(identities)
    ):
        out.append("\0dup_items")
    return out


def _text_violation_type(line: str) -> str | None:
    if not line.startswith("["):
        return None
    end = line.find("]")
    if end <= 1:
        return None
    return line[1:end]


def _sort_json_report(j):
    """DRC/ERC JSON with each violation's items and each list of violations sorted while
    preserving intact item coordinates and descriptions."""
    import json

    def key(v):
        return json.dumps(v, sort_keys=True)

    def fix(lst):
        for v in lst:
            if isinstance(v, dict) and isinstance(v.get("items"), list):
                vtype = v.get("type")
                if vtype == "creepage" and isinstance(v.get("description"), str):
                    v["description"] = _ACTUAL.sub(")", v["description"])
                v["items"].sort(key=key)
        lst.sort(key=key)

    for k in ("violations", "unconnected_items", "schematic_parity"):
        if isinstance(j.get(k), list):
            fix(j[k])
    for sheet in j.get("sheets", []) if isinstance(j.get("sheets"), list) else []:
        if isinstance(sheet, dict) and isinstance(sheet.get("violations"), list):
            fix(sheet["violations"])
    return json.dumps(j, indent=2, sort_keys=True)


def _sort_text_report(text: str) -> str:
    """A DRC/ERC text report with each run of violation blocks (a "[type]: ..." line and its
    indented lines) sorted, and each block's "@(...)" item lines sorted while preserving
    intact item coordinates and descriptions."""
    lines = text.split("\n")
    out, blocks, i = [], [], 0

    def flush():
        out.extend(line for b in sorted(blocks) for line in b)
        blocks.clear()

    while i < len(lines):
        if lines[i].startswith("["):
            j = i + 1
            while j < len(lines) and lines[j].startswith((" ", "\t")):
                j += 1
            head = [line for line in lines[i:j] if not line.lstrip().startswith("@(")]
            items = [line for line in lines[i:j] if line.lstrip().startswith("@(")]
            vtype = _text_violation_type(lines[i])
            if vtype == "creepage":
                head[0] = _ACTUAL.sub(")", head[0])
            items = sorted(items)
            blocks.append(tuple(head + items))
            i = j
        else:
            flush()
            out.append(lines[i])
            i += 1
    flush()
    return "\n".join(out)


# ---------- Trusted board/schematic context for nondeterministic DRC/ERC validation ----------
_DEFAULT_COPPER_LAYERS = ("F.Cu", "B.Cu") + tuple(f"In{k}.Cu" for k in range(1, 31))


@dataclasses.dataclass(frozen=True)
class PadEntry:
    ref: str
    pad_num: str
    net: str
    x: float
    y: float
    radius: float
    uuid: str | None
    layers: frozenset[str] = frozenset({"F.Cu", "B.Cu"})
    shape: str = "circle"
    sx: float = 0.0
    sy: float = 0.0
    angle_deg: float = 0.0
    cx: float = 0.0
    cy: float = 0.0
    rratio: float = 0.0
    mask_layers: frozenset[str] = frozenset()
    mask_margin: float | None = None


@dataclasses.dataclass(frozen=True)
class ViaEntry:
    net: str
    x: float
    y: float
    radius: float
    uuid: str | None
    layers: frozenset[str] = frozenset({"F.Cu", "B.Cu"})


@dataclasses.dataclass(frozen=True)
class TrackEntry:
    net: str
    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    uuid: str | None
    layers: frozenset[str] = frozenset({"F.Cu"})
    mask_layers: frozenset[str] = frozenset()
    mask_margin: float | None = None


@dataclasses.dataclass(frozen=True)
class ArcEntry:
    net: str
    x1: float
    y1: float
    xm: float
    ym: float
    x2: float
    y2: float
    width: float
    uuid: str | None
    layers: frozenset[str] = frozenset({"F.Cu"})
    mask_layers: frozenset[str] = frozenset()
    mask_margin: float | None = None


@dataclasses.dataclass(frozen=True)
class ZonePoly:
    zone_idx: int
    net: str
    layers: frozenset[str]
    pts: tuple[tuple[float, float], ...]
    xmin: float
    ymin: float
    xmax: float
    ymax: float
    uuid: str | None
    is_filled: bool = True


@dataclasses.dataclass(frozen=True)
class ZoneEntry:
    net: str
    xmin: float
    ymin: float
    xmax: float
    ymax: float
    uuid: str | None
    layers: frozenset[str] = frozenset({"F.Cu"})
    poly_indices: tuple[int, ...] = ()


@dataclasses.dataclass(frozen=True)
class ShapeEntry:
    net: str
    xmin: float
    ymin: float
    xmax: float
    ymax: float
    uuid: str | None
    mask_layers: frozenset[str] = frozenset()
    mask_prims: tuple[tuple[tuple[tuple[float, float], ...], float], ...] = ()


@dataclasses.dataclass(frozen=True)
class FootprintEntry:
    ref: str
    x: float
    y: float
    uuid: str | None


@dataclasses.dataclass(frozen=True)
class SchPinEntry:
    refs: frozenset[str]
    pin_num: str
    points: tuple[tuple[float, float], ...]
    pin_uuid: str | None
    sym_uuid: str | None


@dataclasses.dataclass
class BoardData:
    """Parsed items and lazy per-net copper connectivity union-find for one `.kicad_pcb`."""

    name: str = ""
    copper_layers: tuple[str, ...] = ("F.Cu", "B.Cu")
    layer_aliases: dict[str, str] = dataclasses.field(default_factory=dict)
    pads: list[PadEntry] = dataclasses.field(default_factory=list)
    vias: list[ViaEntry] = dataclasses.field(default_factory=list)
    tracks: list[TrackEntry] = dataclasses.field(default_factory=list)
    arcs: list[ArcEntry] = dataclasses.field(default_factory=list)
    zones: list[ZoneEntry] = dataclasses.field(default_factory=list)
    zone_polys: list[ZonePoly] = dataclasses.field(default_factory=list)
    shapes: list[ShapeEntry] = dataclasses.field(default_factory=list)
    footprints: list[FootprintEntry] = dataclasses.field(default_factory=list)
    mask_clearance: float = 0.0
    mask_min_width: float = 0.0
    _net_comp_cache: dict[tuple[str, bool, bool], dict[tuple[str, int], int]] = (
        dataclasses.field(default_factory=dict, repr=False)
    )
    _mask_region_cache: dict[str, dict[tuple[str, int], frozenset[int]]] = (
        dataclasses.field(default_factory=dict, repr=False)
    )
    _known_uuids_cache: frozenset[str] | None = dataclasses.field(
        default=None, repr=False
    )

    def known_uuids(self) -> frozenset[str]:
        """Return lowercase UUIDs of all parsed board items."""
        if self._known_uuids_cache is None:
            uids: set[str] = set()
            for seq in (
                self.pads,
                self.vias,
                self.tracks,
                self.arcs,
                self.zones,
                self.zone_polys,
                self.shapes,
                self.footprints,
            ):
                for item in seq:
                    if item.uuid:
                        uids.add(item.uuid.lower())
            self._known_uuids_cache = frozenset(uids)
        return self._known_uuids_cache

    def net_components(
        self,
        net: str,
        *,
        include_unfilled_zones: bool = True,
        include_filled_zones: bool = True,
    ) -> dict[tuple[str, int], int]:
        """Return `{copper_item_key: component_root}` for all copper items on `net`."""
        key = (net, include_unfilled_zones, include_filled_zones)
        cached = self._net_comp_cache.get(key)
        if cached is None:
            cached = _compute_net_components(
                self,
                net,
                include_unfilled_zones=include_unfilled_zones,
                include_filled_zones=include_filled_zones,
            )
            self._net_comp_cache[key] = cached
        return cached

    def mask_regions(self, side: str) -> dict[tuple[str, int], frozenset[int]]:
        """Return `{item_key: frozenset[mask_region_id]}` for mask apertures and exposed
        copper items on `side` (`'F.Mask'` or `'B.Mask'`)."""
        cached = self._mask_region_cache.get(side)
        if cached is None:
            cached = _compute_mask_regions(self, side)
            self._mask_region_cache[side] = cached
        return cached


@dataclasses.dataclass
class ReportContext:
    """Items parsed from trusted `.kicad_pcb` / `.kicad_sch` inputs for validating
    legitimate KiCad nondeterministic DRC/ERC endpoint selection."""

    boards: list[BoardData] = dataclasses.field(default_factory=list)
    sch_pins: list[SchPinEntry] = dataclasses.field(default_factory=list)
    sch_labels: list[tuple[str, float, float, str | None]] = dataclasses.field(
        default_factory=list
    )
    has_board: bool = False
    has_schematic: bool = False

    def is_empty(self) -> bool:
        return not (self.has_board or self.has_schematic)

    def select_board(self, source_name: str | None = None) -> BoardData | None:
        """Select the `.kicad_pcb` matching the report's `source_name`, falling back to
        the sole board only when there is a single board in the project."""
        if not self.boards:
            return None
        if source_name:
            norm_src = source_name.strip().replace("\\", "/").removeprefix("<ROOT>/")
            base_src = norm_src.rsplit("/", 1)[-1]
            for b in self.boards:
                bn = b.name.replace("\\", "/")
                if bn == norm_src:
                    return b
            base_matches = [
                b
                for b in self.boards
                if b.name.replace("\\", "/").rsplit("/", 1)[-1] == base_src
            ]
            if len(base_matches) == 1:
                return base_matches[0]
            suffix_matches = [
                b
                for b in self.boards
                if b.name.replace("\\", "/").endswith("/" + norm_src)
                or norm_src.endswith("/" + b.name.replace("\\", "/"))
            ]
            if len(suffix_matches) == 1:
                return suffix_matches[0]
        if len(self.boards) == 1:
            return self.boards[0]
        return None


def _unescape_sexpr_str(s: str) -> str:
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return re.sub(r"\\(.)", r"\1", s[1:-1])
    return s


def _head_atoms(expr: str) -> list[str]:
    """Return the head symbol and direct scalar atoms of an s-expression, skipping nested lists."""
    atoms: list[str] = []
    n = len(expr)
    i = 0
    while i < n and expr[i].isspace():
        i += 1
    if i >= n or expr[i] != "(":
        return atoms
    i += 1
    depth = 1
    while i < n and depth > 0:
        c = expr[i]
        if c.isspace():
            i += 1
        elif c == "(":
            depth += 1
            i += 1
            in_str = False
            while i < n and depth > 1:
                ch = expr[i]
                if in_str:
                    if ch == "\\":
                        i += 2
                        continue
                    if ch == '"':
                        in_str = False
                elif ch == '"':
                    in_str = True
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                i += 1
        elif c == ")":
            break
        elif c == '"':
            j = i + 1
            while j < n:
                if expr[j] == "\\":
                    j += 2
                    continue
                if expr[j] == '"':
                    j += 1
                    break
                j += 1
            atoms.append(_unescape_sexpr_str(expr[i:j]))
            i = j
        else:
            j = i
            while j < n and not expr[j].isspace() and expr[j] not in '()"':
                j += 1
            atoms.append(expr[i:j])
            i = j
    return atoms


def _try_float(s: str) -> float | None:
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _item_uuid(expr: str) -> str | None:
    """Direct `(uuid ...)` or full-UUID `(tstamp ...)` child of `expr`, lowercased."""
    for a, b in _top_items(expr):
        if expr.startswith(("(uuid", "(tstamp"), a):
            m = _ID.search(expr, a, b)
            if m:
                return m.group(0).lower()
    return None


def _parse_at(expr: str) -> tuple[float, float, float] | None:
    atoms = _head_atoms(expr)
    if len(atoms) < 3 or atoms[0] != "at":
        return None
    x, y = _try_float(atoms[1]), _try_float(atoms[2])
    if x is None or y is None:
        return None
    rot = _try_float(atoms[3]) if len(atoms) >= 4 else 0.0
    return x, y, 0.0 if rot is None else rot


def _parse_xy_pair(expr: str, tag: str) -> tuple[float, float] | None:
    atoms = _head_atoms(expr)
    if len(atoms) < 3 or atoms[0] != tag:
        return None
    x, y = _try_float(atoms[1]), _try_float(atoms[2])
    if x is None or y is None:
        return None
    return x, y


def _pcb_rotate(
    px: float, py: float, fx: float, fy: float, frot_deg: float
) -> tuple[float, float]:
    """Transform footprint-local `(px, py)` into board coordinates using KiCad's Y-down
    CCW rotation convention."""
    if frot_deg == 0.0:
        return fx + px, fy + py
    rad = math.radians(frot_deg)
    c, s = math.cos(rad), math.sin(rad)
    return fx + px * c + py * s, fy - px * s + py * c


_XY_PAIR_RE = re.compile(
    r"\((?:xy|start|end|mid|center|at)\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)"
)


def _collect_bbox(
    expr: str, transform: tuple[float, float, float] | None = None
) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for m in _XY_PAIR_RE.finditer(expr):
        x, y = _try_float(m.group(1)), _try_float(m.group(2))
        if x is None or y is None:
            continue
        if transform is not None:
            x, y = _pcb_rotate(x, y, *transform)
        xs.append(x)
        ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


_KICAD_NET_UNESCAPES = {
    "{slash}": "/",
    "{backslash}": "\\",
    "{colon}": ":",
    "{lt}": "<",
    "{gt}": ">",
    "{dblquote}": '"',
    "{bar}": "|",
    "{question}": "?",
    "{asterisk}": "*",
    "{space}": " ",
    "{brace}": "{",
    "{{": "{",
}
_KICAD_NET_ESC_RE = re.compile(
    r"\{\{|\{(?:slash|backslash|colon|lt|gt|dblquote|bar|question|asterisk|space|brace)\}"
)


def _unescape_kicad_net(name: str) -> str:
    """Decode KiCad 10 s-expression net-name escapes (e.g. `{slash}` -> `/`) to match
    the unescaped display names printed in DRC reports."""
    if "{" not in name:
        return name
    return _KICAD_NET_ESC_RE.sub(lambda m: _KICAD_NET_UNESCAPES[m.group(0)], name)


def _parse_net_field(expr: str, nets: dict[int, str]) -> str:
    atoms = _head_atoms(expr)
    if len(atoms) >= 3 and atoms[0] == "net":
        return _unescape_kicad_net(atoms[2])
    if len(atoms) >= 2 and atoms[0] == "net":
        try:
            return nets.get(int(atoms[1]), "")
        except ValueError:
            return _unescape_kicad_net(atoms[1])
    return ""


def _expand_copper_layers(
    raw_layers: list[str], board_copper: tuple[str, ...]
) -> frozenset[str]:
    """Expand KiCad layer specs (`"*.Cu"`, `"F&B.Cu"`, `"F.Cu"`, `"In1.Cu"`, ...) to
    concrete copper layer names on `board_copper`."""
    cu_set = set(board_copper) | set(_DEFAULT_COPPER_LAYERS)
    out: set[str] = set()
    for name in raw_layers:
        if name == "*.Cu":
            out.update(board_copper)
        elif name == "F&B.Cu":
            out.update(layer for layer in ("F.Cu", "B.Cu") if layer in cu_set)
        elif name in cu_set or name.endswith(".Cu"):
            out.add(name)
    return frozenset(out)


def _expand_via_layers(
    raw_layers: list[str], board_copper: tuple[str, ...]
) -> frozenset[str]:
    """Expand a via's `(layers top bot)` span to all copper layers between `top` and `bot`."""
    if not raw_layers:
        return frozenset(board_copper)
    if (
        len(raw_layers) >= 2
        and raw_layers[0] in board_copper
        and raw_layers[1] in board_copper
    ):
        i0 = board_copper.index(raw_layers[0])
        i1 = board_copper.index(raw_layers[1])
        lo, hi = (i0, i1) if i0 <= i1 else (i1, i0)
        return frozenset(board_copper[lo : hi + 1])
    expanded = _expand_copper_layers(raw_layers, board_copper)
    return expanded or frozenset(board_copper)


def _extract_pts_list(
    expr: str, transform: tuple[float, float, float] | None = None
) -> tuple[tuple[float, float], ...]:
    pts: list[tuple[float, float]] = []
    for m in _XY_PAIR_RE.finditer(expr):
        x, y = _try_float(m.group(1)), _try_float(m.group(2))
        if x is None or y is None:
            continue
        if transform is not None:
            x, y = _pcb_rotate(x, y, *transform)
        pts.append((x, y))
    return tuple(pts)


def _parse_zone_into_board(
    expr: str,
    nets: dict[int, str],
    board: BoardData,
    transform: tuple[float, float, float] | None = None,
) -> None:
    znet = ""
    znet_id: int | None = None
    zlayers_raw: list[str] = []
    filled_polys: list[tuple[frozenset[str], tuple[tuple[float, float], ...]]] = []
    outline_polys: list[tuple[tuple[float, float], ...]] = []
    for za, zb in _top_items(expr):
        zk = expr[za:zb]
        if zk.startswith("(net_name"):
            zatoms = _head_atoms(zk)
            if len(zatoms) >= 2:
                znet = _unescape_kicad_net(zatoms[1])
        elif zk.startswith("(net"):
            zatoms = _head_atoms(zk)
            if len(zatoms) >= 3:
                znet = _unescape_kicad_net(zatoms[2])
            elif len(zatoms) >= 2:
                try:
                    znet_id = int(zatoms[1])
                except ValueError:
                    znet = _unescape_kicad_net(zatoms[1])
        elif zk.startswith("(layers"):
            zlayers_raw.extend(_head_atoms(zk)[1:])
        elif zk.startswith("(layer"):
            zatoms = _head_atoms(zk)
            if len(zatoms) >= 2:
                zlayers_raw.append(zatoms[1])
        elif zk.startswith("(filled_polygon"):
            fp_layers_raw: list[str] = []
            pts_chunks: list[tuple[tuple[float, float], ...]] = []
            for fa, fb in _top_items(zk):
                fk = zk[fa:fb]
                if fk.startswith("(layer"):
                    fatoms = _head_atoms(fk)
                    if len(fatoms) >= 2:
                        fp_layers_raw.append(fatoms[1])
                elif fk.startswith("(pts"):
                    pts = _extract_pts_list(fk, transform)
                    if len(pts) >= 3:
                        pts_chunks.append(pts)
            fp_layers = _expand_copper_layers(
                fp_layers_raw or zlayers_raw, board.copper_layers
            )
            for pts in pts_chunks:
                filled_polys.append((fp_layers, pts))
        elif zk.startswith("(polygon"):
            pts = _extract_pts_list(zk, transform)
            if len(pts) >= 3:
                outline_polys.append(pts)
    if not znet and znet_id is not None:
        znet = nets.get(znet_id, "")
    zlayers = _expand_copper_layers(zlayers_raw, board.copper_layers) or frozenset(
        board.copper_layers[:1]
    )
    bbox = _collect_bbox(expr, transform)
    if bbox is None:
        return
    zuuid = _item_uuid(expr)
    zone_idx = len(board.zones)
    poly_indices: list[int] = []
    has_filled = bool(filled_polys)
    poly_sources = (
        filled_polys if has_filled else [(zlayers, pts) for pts in outline_polys]
    )
    for players, pts in poly_sources:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        pidx = len(board.zone_polys)
        board.zone_polys.append(
            ZonePoly(
                zone_idx=zone_idx,
                net=znet,
                layers=players or zlayers,
                pts=pts,
                xmin=min(xs),
                ymin=min(ys),
                xmax=max(xs),
                ymax=max(ys),
                uuid=zuuid,
                is_filled=has_filled,
            )
        )
        poly_indices.append(pidx)
    board.zones.append(
        ZoneEntry(
            net=znet,
            xmin=bbox[0],
            ymin=bbox[1],
            xmax=bbox[2],
            ymax=bbox[3],
            uuid=zuuid,
            layers=zlayers,
            poly_indices=tuple(poly_indices),
        )
    )


def _expand_mask_layers(raw_layers: list[str]) -> frozenset[str]:
    out: set[str] = set()
    for name in raw_layers:
        if name == "*.Mask":
            out.update(("F.Mask", "B.Mask"))
        elif name in ("F.Mask", "B.Mask"):
            out.add(name)
    return frozenset(out)


def _shape_stroke_width(expr: str) -> float:
    for a, b in _top_items(expr):
        sub = expr[a:b]
        if sub.startswith("(stroke"):
            for sa, sb in _top_items(sub):
                sk = sub[sa:sb]
                if sk.startswith("(width"):
                    atoms = _head_atoms(sk)
                    if len(atoms) >= 2:
                        wv = _try_float(atoms[1])
                        if wv is not None and wv >= 0.0:
                            return wv
        elif sub.startswith("(width"):
            atoms = _head_atoms(sub)
            if len(atoms) >= 2:
                wv = _try_float(atoms[1])
                if wv is not None and wv >= 0.0:
                    return wv
    return 0.0


def _shape_is_filled(expr: str, default_filled: bool) -> bool:
    for a, b in _top_items(expr):
        sub = expr[a:b]
        if sub.startswith("(fill"):
            atoms = _head_atoms(sub)
            if len(atoms) >= 2:
                val = atoms[1].lower()
                if val in ("solid", "yes"):
                    return True
                if val in ("none", "no"):
                    return False
            for sa, sb in _top_items(sub):
                sk = sub[sa:sb]
                if sk.startswith("(type"):
                    tatoms = _head_atoms(sk)
                    if len(tatoms) >= 2:
                        tval = tatoms[1].lower()
                        if tval in ("solid", "yes"):
                            return True
                        if tval in ("none", "no"):
                            return False
    return default_filled


def _sample_arc_points(
    p1: tuple[float, float],
    pm: tuple[float, float],
    p2: tuple[float, float],
    steps: int = 12,
) -> tuple[tuple[float, float], ...]:
    """Sample `steps + 1` points along the circular arc through `(p1, pm, p2)`."""
    x1, y1 = p1
    xm, ym = pm
    x2, y2 = p2
    d = 2.0 * (x1 * (ym - y2) + xm * (y2 - y1) + x2 * (y1 - ym))
    if abs(d) <= 1e-12:
        return (p1, pm, p2)
    a2 = x1 * x1 + y1 * y1
    m2 = xm * xm + ym * ym
    b2 = x2 * x2 + y2 * y2
    cx = (a2 * (ym - y2) + m2 * (y2 - y1) + b2 * (y1 - ym)) / d
    cy = (a2 * (x2 - xm) + m2 * (x1 - x2) + b2 * (xm - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)
    if not math.isfinite(r) or r <= 1e-12:
        return (p1, pm, p2)
    a1 = math.atan2(y1 - cy, x1 - cx)
    am = math.atan2(ym - cy, xm - cx)
    a_end = math.atan2(y2 - cy, x2 - cx)
    tau = 2.0 * math.pi
    dm = (am - a1) % tau
    d_end = (a_end - a1) % tau
    sweep = d_end if dm <= d_end else d_end - tau
    return tuple(
        (
            cx + r * math.cos(a1 + sweep * i / steps),
            cy + r * math.sin(a1 + sweep * i / steps),
        )
        for i in range(steps + 1)
    )


def _shape_mask_primitives(
    expr: str,
    transform: tuple[float, float, float] | None = None,
) -> tuple[tuple[tuple[tuple[float, float], ...], float], ...]:
    """Convert a graphic shape s-expression on a mask layer into exact `(pts, radius)`
    aperture primitives. Unfilled shapes emit ONLY stroked boundary edges (never a filled
    interior polygon), and unsupported shapes return `()` so intact endpoints are required."""
    sw = _shape_stroke_width(expr)
    half_sw = sw / 2.0

    def _xform(pt: tuple[float, float]) -> tuple[float, float]:
        return _pcb_rotate(pt[0], pt[1], *transform) if transform is not None else pt

    if expr.startswith(("(gr_line", "(fp_line")):
        p1, p2 = None, None
        for a, b in _top_items(expr):
            sub = expr[a:b]
            if sub.startswith("(start"):
                p1 = _parse_xy_pair(sub, "start")
            elif sub.startswith("(end"):
                p2 = _parse_xy_pair(sub, "end")
        if p1 is not None and p2 is not None:
            return (((_xform(p1), _xform(p2)), half_sw),)
        return ()

    if expr.startswith(("(gr_rect", "(fp_rect")):
        p1, p2 = None, None
        for a, b in _top_items(expr):
            sub = expr[a:b]
            if sub.startswith("(start"):
                p1 = _parse_xy_pair(sub, "start")
            elif sub.startswith("(end"):
                p2 = _parse_xy_pair(sub, "end")
        if p1 is None or p2 is None:
            return ()
        corners = tuple(
            _xform(c)
            for c in (
                (p1[0], p1[1]),
                (p2[0], p1[1]),
                (p2[0], p2[1]),
                (p1[0], p2[1]),
            )
        )
        if _shape_is_filled(expr, default_filled=False):
            return ((corners, half_sw),)
        return tuple(((corners[i], corners[(i + 1) % 4]), half_sw) for i in range(4))

    if expr.startswith(("(gr_poly", "(fp_poly")):
        pts: tuple[tuple[float, float], ...] = ()
        for a, b in _top_items(expr):
            sub = expr[a:b]
            if sub.startswith("(pts"):
                pts = _extract_pts_list(sub, transform)
                break
        if len(pts) < 3:
            return ()
        if _shape_is_filled(expr, default_filled=True):
            return ((pts, half_sw),)
        n = len(pts)
        return tuple(((pts[i], pts[(i + 1) % n]), half_sw) for i in range(n))

    if expr.startswith(("(gr_circle", "(fp_circle")):
        center, end_pt = None, None
        for a, b in _top_items(expr):
            sub = expr[a:b]
            if sub.startswith("(center"):
                center = _parse_xy_pair(sub, "center")
            elif sub.startswith("(end"):
                end_pt = _parse_xy_pair(sub, "end")
        if center is None or end_pt is None:
            return ()
        c_pt = _xform(center)
        e_pt = _xform(end_pt)
        rad = math.hypot(e_pt[0] - c_pt[0], e_pt[1] - c_pt[1])
        if _shape_is_filled(expr, default_filled=False):
            return (((c_pt,), rad + half_sw),)
        segs = 32
        ring = [
            (
                c_pt[0] + rad * math.cos(2.0 * math.pi * i / segs),
                c_pt[1] + rad * math.sin(2.0 * math.pi * i / segs),
            )
            for i in range(segs)
        ]
        return tuple(((ring[i], ring[(i + 1) % segs]), half_sw) for i in range(segs))

    if expr.startswith(("(gr_arc", "(fp_arc")):
        p1, pm, p2 = None, None, None
        for a, b in _top_items(expr):
            sub = expr[a:b]
            if sub.startswith("(start"):
                p1 = _parse_xy_pair(sub, "start")
            elif sub.startswith("(mid"):
                pm = _parse_xy_pair(sub, "mid")
            elif sub.startswith("(end"):
                p2 = _parse_xy_pair(sub, "end")
        if p1 is None or pm is None or p2 is None:
            return ()
        apts = _sample_arc_points(_xform(p1), _xform(pm), _xform(p2))
        return tuple(((apts[i], apts[i + 1]), half_sw) for i in range(len(apts) - 1))

    return ()


_INNER_CU_RE = re.compile(r"^In(\d+)\.Cu$")


def _copper_stack_sort_key(item: tuple[int, str]) -> tuple[int, int, int, str]:
    """Order copper layers physically: `F.Cu` first, numbered `In1.Cu..In30.Cu` in stack
    order, any other custom copper layer next, and `B.Cu` last (handles both legacy
    `B.Cu=31` and modern KiCad 9/10 `F.Cu=0, B.Cu=2, In1.Cu=4, In2.Cu=6` numbering)."""
    lid, name = item
    if name == "F.Cu":
        return (0, 0, lid, name)
    m = _INNER_CU_RE.match(name)
    if m:
        return (1, int(m.group(1)), lid, name)
    if name == "B.Cu":
        return (3, 0, lid, name)
    return (2, 0, lid, name)


def _parse_board_into_context(text: str, ctx: ReportContext, name: str = "") -> None:
    if not text.lstrip().startswith("(kicad_pcb"):
        return
    spans = _top_items(text)
    if not spans:
        return
    ctx.has_board = True
    children = [text[a:b] for a, b in spans]
    # Parse declared copper layers in stackup order and board mask setup if present.
    copper_list: list[tuple[int, str]] = []
    layer_aliases: dict[str, str] = {}
    nets: dict[int, str] = {}
    mask_clearance = 0.0
    mask_min_width = 0.0
    for child in children:
        if child.startswith("(layers"):
            for la, lb in _top_items(child):
                latoms = _head_atoms(child[la:lb])
                if len(latoms) >= 2 and latoms[1].endswith(".Cu"):
                    try:
                        lid = int(latoms[0])
                    except ValueError:
                        lid = len(copper_list)
                    copper_list.append((lid, latoms[1]))
                    if len(latoms) >= 4 and latoms[3]:
                        layer_aliases[latoms[3]] = latoms[1]
        elif child.startswith("(setup"):
            for sa, sb in _top_items(child):
                sk = child[sa:sb]
                if sk.startswith("(pad_to_mask_clearance"):
                    satoms = _head_atoms(sk)
                    if len(satoms) >= 2:
                        sv = _try_float(satoms[1])
                        if sv is not None:
                            mask_clearance = sv
                elif sk.startswith("(solder_mask_min_width"):
                    satoms = _head_atoms(sk)
                    if len(satoms) >= 2:
                        sv = _try_float(satoms[1])
                        if sv is not None:
                            mask_min_width = sv
        elif child.startswith(("(net ", "(net\t")):
            atoms = _head_atoms(child)
            if len(atoms) >= 3 and atoms[0] == "net":
                try:
                    nets[int(atoms[1])] = _unescape_kicad_net(atoms[2])
                except ValueError:
                    pass
    if copper_list:
        copper_list.sort(key=_copper_stack_sort_key)
        copper_layers = tuple(dict.fromkeys(lname for _, lname in copper_list))
    else:
        copper_layers = ("F.Cu", "B.Cu")
    board = BoardData(
        name=name,
        copper_layers=copper_layers,
        layer_aliases=layer_aliases,
        mask_clearance=mask_clearance,
        mask_min_width=mask_min_width,
    )

    for child in children:
        if child.startswith(("(footprint", "(module")):
            fx, fy, frot = 0.0, 0.0, 0.0
            ref = ""
            fp_layer = "F.Cu"
            fp_mask_margin: float | None = None
            fp_uuid = _item_uuid(child)
            fp_kids = [child[a:b] for a, b in _top_items(child)]
            for fk in fp_kids:
                if fk.startswith("(at"):
                    parsed = _parse_at(fk)
                    if parsed is not None:
                        fx, fy, frot = parsed
                elif fk.startswith("(layer"):
                    atoms = _head_atoms(fk)
                    if len(atoms) >= 2 and atoms[1].endswith(".Cu"):
                        fp_layer = atoms[1]
                elif fk.startswith("(solder_mask_margin"):
                    atoms = _head_atoms(fk)
                    if len(atoms) >= 2:
                        mv = _try_float(atoms[1])
                        if mv is not None:
                            fp_mask_margin = mv
                elif fk.startswith("(property"):
                    atoms = _head_atoms(fk)
                    if len(atoms) >= 3 and atoms[1] == "Reference":
                        ref = atoms[2]
                elif fk.startswith("(fp_text"):
                    atoms = _head_atoms(fk)
                    if len(atoms) >= 3 and atoms[1] == "reference" and not ref:
                        ref = atoms[2]
            board.footprints.append(FootprintEntry(ref=ref, x=fx, y=fy, uuid=fp_uuid))
            for fk in fp_kids:
                if fk.startswith("(pad"):
                    patoms = _head_atoms(fk)
                    pad_num = patoms[1] if len(patoms) >= 2 else ""
                    pad_type = patoms[2] if len(patoms) >= 3 else ""
                    pad_shape = patoms[3] if len(patoms) >= 4 else "circle"
                    px, py, prot = 0.0, 0.0, 0.0
                    sx, sy = 0.0, 0.0
                    ox, oy = 0.0, 0.0
                    rratio = 0.25 if pad_shape == "roundrect" else 0.0
                    pad_mask_margin = fp_mask_margin
                    pnet = ""
                    players_raw: list[str] = []
                    puuid = _item_uuid(fk)
                    for pk_a, pk_b in _top_items(fk):
                        pk = fk[pk_a:pk_b]
                        if pk.startswith("(at"):
                            at = _parse_at(pk)
                            if at is not None:
                                px, py, prot = at
                        elif pk.startswith("(size"):
                            sz = _parse_xy_pair(pk, "size")
                            if sz is not None:
                                sx, sy = sz
                        elif pk.startswith("(roundrect_rratio"):
                            ratoms = _head_atoms(pk)
                            if len(ratoms) >= 2:
                                rv = _try_float(ratoms[1])
                                if rv is not None:
                                    rratio = max(0.0, min(0.5, rv))
                        elif pk.startswith("(solder_mask_margin"):
                            matoms = _head_atoms(pk)
                            if len(matoms) >= 2:
                                mv = _try_float(matoms[1])
                                if mv is not None:
                                    pad_mask_margin = mv
                        elif pk.startswith("(net"):
                            pnet = _parse_net_field(pk, nets)
                        elif pk.startswith("(layers"):
                            players_raw.extend(_head_atoms(pk)[1:])
                        elif pk.startswith("(drill"):
                            for da, db in _top_items(pk):
                                dk = pk[da:db]
                                if dk.startswith("(offset"):
                                    off = _parse_xy_pair(dk, "offset")
                                    if off is not None:
                                        ox, oy = off
                        elif pk.startswith("(primitives") and pad_shape == "custom":
                            pbbox = _collect_bbox(pk)
                            if pbbox is not None:
                                sx = max(sx, 2.0 * max(abs(pbbox[0]), abs(pbbox[2])))
                                sy = max(sy, 2.0 * max(abs(pbbox[1]), abs(pbbox[3])))
                    if players_raw:
                        players = _expand_copper_layers(players_raw, copper_layers)
                        pmask_layers = _expand_mask_layers(players_raw)
                    elif pad_type == "thru_hole":
                        players = frozenset(copper_layers)
                        pmask_layers = frozenset({"F.Mask", "B.Mask"})
                    else:
                        players = frozenset({fp_layer})
                        pmask_layers = frozenset(
                            {"B.Mask" if fp_layer == "B.Cu" else "F.Mask"}
                        )
                    bx, by = _pcb_rotate(px, py, fx, fy, frot)
                    cx, cy = _pcb_rotate(ox, oy, bx, by, prot)
                    rad = math.hypot(sx, sy) / 2.0 + math.hypot(ox, oy)
                    board.pads.append(
                        PadEntry(
                            ref=ref,
                            pad_num=pad_num,
                            net=pnet,
                            x=bx,
                            y=by,
                            radius=rad,
                            uuid=puuid,
                            layers=players,
                            shape=pad_shape,
                            sx=sx,
                            sy=sy,
                            angle_deg=prot,
                            cx=cx,
                            cy=cy,
                            rratio=rratio,
                            mask_layers=pmask_layers,
                            mask_margin=pad_mask_margin,
                        )
                    )
                elif fk.startswith("(zone"):
                    _parse_zone_into_board(fk, nets, board, (fx, fy, frot))
                elif fk.startswith(
                    (
                        "(fp_line",
                        "(fp_arc",
                        "(fp_circle",
                        "(fp_rect",
                        "(fp_poly",
                        "(fp_curve",
                        "(fp_text",
                    )
                ):
                    sh_layers_raw: list[str] = []
                    for sa, sb in _top_items(fk):
                        sk = fk[sa:sb]
                        if sk.startswith("(layers"):
                            sh_layers_raw.extend(_head_atoms(sk)[1:])
                        elif sk.startswith("(layer"):
                            latoms = _head_atoms(sk)
                            if len(latoms) >= 2:
                                sh_layers_raw.append(latoms[1])
                    bbox = _collect_bbox(fk, (fx, fy, frot))
                    if bbox is not None:
                        board.shapes.append(
                            ShapeEntry(
                                "",
                                *bbox,
                                _item_uuid(fk),
                                mask_layers=_expand_mask_layers(sh_layers_raw),
                                mask_prims=_shape_mask_primitives(fk, (fx, fy, frot)),
                            )
                        )
        elif child.startswith("(via"):
            vx, vy, vrad = None, None, 0.0
            vnet = ""
            vlayers_raw: list[str] = []
            vuuid = _item_uuid(child)
            for a, b in _top_items(child):
                sub = child[a:b]
                if sub.startswith("(at"):
                    at = _parse_at(sub)
                    if at is not None:
                        vx, vy = at[0], at[1]
                elif sub.startswith("(size"):
                    satoms = _head_atoms(sub)
                    if len(satoms) >= 2:
                        sv = _try_float(satoms[1])
                        if sv is not None:
                            vrad = sv / 2.0
                elif sub.startswith("(layers"):
                    vlayers_raw.extend(_head_atoms(sub)[1:])
                elif sub.startswith("(net"):
                    vnet = _parse_net_field(sub, nets)
            if vx is not None and vy is not None:
                board.vias.append(
                    ViaEntry(
                        vnet,
                        vx,
                        vy,
                        vrad,
                        vuuid,
                        _expand_via_layers(vlayers_raw, copper_layers),
                    )
                )
        elif child.startswith("(segment"):
            p1, p2, width, snet = None, None, 0.0, ""
            slayers_raw: list[str] = []
            smask_margin: float | None = None
            suuid = _item_uuid(child)
            for a, b in _top_items(child):
                sub = child[a:b]
                if sub.startswith("(start"):
                    p1 = _parse_xy_pair(sub, "start")
                elif sub.startswith("(end"):
                    p2 = _parse_xy_pair(sub, "end")
                elif sub.startswith("(width"):
                    watoms = _head_atoms(sub)
                    if len(watoms) >= 2:
                        wv = _try_float(watoms[1])
                        if wv is not None:
                            width = wv
                elif sub.startswith("(layers"):
                    slayers_raw.extend(_head_atoms(sub)[1:])
                elif sub.startswith("(layer"):
                    latoms = _head_atoms(sub)
                    if len(latoms) >= 2:
                        slayers_raw.append(latoms[1])
                elif sub.startswith("(solder_mask_margin"):
                    matoms = _head_atoms(sub)
                    if len(matoms) >= 2:
                        mv = _try_float(matoms[1])
                        if mv is not None:
                            smask_margin = mv
                elif sub.startswith("(net"):
                    snet = _parse_net_field(sub, nets)
            if p1 is not None and p2 is not None:
                slayers = _expand_copper_layers(
                    slayers_raw, copper_layers
                ) or frozenset({"F.Cu"})
                smask_layers = _expand_mask_layers(slayers_raw)
                board.tracks.append(
                    TrackEntry(
                        snet,
                        p1[0],
                        p1[1],
                        p2[0],
                        p2[1],
                        width,
                        suuid,
                        slayers,
                        mask_layers=smask_layers,
                        mask_margin=smask_margin,
                    )
                )
        elif child.startswith("(arc"):
            p1, pm, p2, width, anet = None, None, None, 0.0, ""
            alayers_raw: list[str] = []
            amask_margin: float | None = None
            auuid = _item_uuid(child)
            for a, b in _top_items(child):
                sub = child[a:b]
                if sub.startswith("(start"):
                    p1 = _parse_xy_pair(sub, "start")
                elif sub.startswith("(mid"):
                    pm = _parse_xy_pair(sub, "mid")
                elif sub.startswith("(end"):
                    p2 = _parse_xy_pair(sub, "end")
                elif sub.startswith("(width"):
                    watoms = _head_atoms(sub)
                    if len(watoms) >= 2:
                        wv = _try_float(watoms[1])
                        if wv is not None:
                            width = wv
                elif sub.startswith("(layers"):
                    alayers_raw.extend(_head_atoms(sub)[1:])
                elif sub.startswith("(layer"):
                    latoms = _head_atoms(sub)
                    if len(latoms) >= 2:
                        alayers_raw.append(latoms[1])
                elif sub.startswith("(solder_mask_margin"):
                    matoms = _head_atoms(sub)
                    if len(matoms) >= 2:
                        mv = _try_float(matoms[1])
                        if mv is not None:
                            amask_margin = mv
                elif sub.startswith("(net"):
                    anet = _parse_net_field(sub, nets)
            if p1 is not None and pm is not None and p2 is not None:
                alayers = _expand_copper_layers(
                    alayers_raw, copper_layers
                ) or frozenset({"F.Cu"})
                amask_layers = _expand_mask_layers(alayers_raw)
                board.arcs.append(
                    ArcEntry(
                        anet,
                        p1[0],
                        p1[1],
                        pm[0],
                        pm[1],
                        p2[0],
                        p2[1],
                        width,
                        auuid,
                        alayers,
                        mask_layers=amask_layers,
                        mask_margin=amask_margin,
                    )
                )
        elif child.startswith("(zone"):
            _parse_zone_into_board(child, nets, board)
        elif child.startswith(
            (
                "(gr_line",
                "(gr_arc",
                "(gr_circle",
                "(gr_rect",
                "(gr_poly",
                "(gr_curve",
                "(gr_text",
                "(dimension",
                "(table",
            )
        ):
            snet = ""
            sh_layers_raw = []
            for a, b in _top_items(child):
                sub = child[a:b]
                if sub.startswith("(net"):
                    snet = _parse_net_field(sub, nets)
                elif sub.startswith("(layers"):
                    sh_layers_raw.extend(_head_atoms(sub)[1:])
                elif sub.startswith("(layer"):
                    latoms = _head_atoms(sub)
                    if len(latoms) >= 2:
                        sh_layers_raw.append(latoms[1])
            bbox = _collect_bbox(child)
            if bbox is not None:
                board.shapes.append(
                    ShapeEntry(
                        snet,
                        *bbox,
                        _item_uuid(child),
                        mask_layers=_expand_mask_layers(sh_layers_raw),
                        mask_prims=_shape_mask_primitives(child),
                    )
                )

    ctx.boards.append(board)


def _sch_pin_points(
    px: float,
    py: float,
    sx: float,
    sy: float,
    srot_deg: float,
    mirror: str | None,
) -> tuple[tuple[float, float], ...]:
    """Compute schematic pin sheet position(s) from lib_symbol pin `(px, py)` (Y-up) and
    placed symbol `(sx, sy, srot_deg, mirror)` (Y-down)."""
    x0, y0 = px, -py
    rad = math.radians(srot_deg)
    c, s = math.cos(rad), math.sin(rad)

    def _rot(x: float, y: float) -> tuple[float, float]:
        return x * c + y * s, -x * s + y * c

    def _mir(x: float, y: float) -> tuple[float, float]:
        if mirror == "x":
            return x, -y
        if mirror == "y":
            return -x, y
        return x, y

    if mirror is None:
        rx, ry = _rot(x0, y0)
        return ((sx + rx, sy + ry),)
    rx1, ry1 = _mir(*_rot(x0, y0))
    rx2, ry2 = _rot(*_mir(x0, y0))
    p1 = (sx + rx1, sy + ry1)
    p2 = (sx + rx2, sy + ry2)
    if math.hypot(p1[0] - p2[0], p1[1] - p2[1]) <= 1e-6:
        return (p1,)
    return (p1, p2)


def _parse_schematic_into_context(text: str, ctx: ReportContext) -> None:
    if not text.lstrip().startswith("(kicad_sch"):
        return
    spans = _top_items(text)
    if not spans:
        return
    ctx.has_schematic = True
    children = [text[a:b] for a, b in spans]
    # Map lib_id -> {pin_num: list[(px, py)]}
    lib_pins: dict[str, dict[str, list[tuple[float, float]]]] = {}
    for child in children:
        if not child.startswith("(lib_symbols"):
            continue
        for sa, sb in _top_items(child):
            sym = child[sa:sb]
            if not sym.startswith("(symbol"):
                continue
            satoms = _head_atoms(sym)
            if len(satoms) < 2:
                continue
            lib_id = satoms[1]
            pins_map: dict[str, list[tuple[float, float]]] = collections.defaultdict(
                list
            )
            stack = [sym]
            while stack:
                cur = stack.pop()
                for ca, cb in _top_items(cur):
                    sub = cur[ca:cb]
                    if sub.startswith("(symbol"):
                        stack.append(sub)
                    elif sub.startswith("(pin"):
                        px, py, pnum = 0.0, 0.0, ""
                        for pa, pb in _top_items(sub):
                            pk = sub[pa:pb]
                            if pk.startswith("(at"):
                                at = _parse_at(pk)
                                if at is not None:
                                    px, py = at[0], at[1]
                            elif pk.startswith("(number"):
                                natoms = _head_atoms(pk)
                                if len(natoms) >= 2:
                                    pnum = natoms[1]
                        pins_map[pnum].append((px, py))
            lib_pins[lib_id] = dict(pins_map)

    for child in children:
        if child.startswith("(symbol"):
            lib_id = ""
            sx, sy, srot = 0.0, 0.0, 0.0
            mirror: str | None = None
            refs: set[str] = set()
            pin_uuids: dict[str, str | None] = {}
            sym_uuid = _item_uuid(child)
            for sa, sb in _top_items(child):
                sub = child[sa:sb]
                if sub.startswith("(lib_id"):
                    atoms = _head_atoms(sub)
                    if len(atoms) >= 2:
                        lib_id = atoms[1]
                elif sub.startswith("(at"):
                    at = _parse_at(sub)
                    if at is not None:
                        sx, sy, srot = at
                elif sub.startswith("(mirror"):
                    atoms = _head_atoms(sub)
                    if len(atoms) >= 2 and atoms[1] in ("x", "y"):
                        mirror = atoms[1]
                elif sub.startswith("(property"):
                    atoms = _head_atoms(sub)
                    if len(atoms) >= 3 and atoms[1] == "Reference" and atoms[2]:
                        refs.add(atoms[2])
                elif sub.startswith("(pin"):
                    atoms = _head_atoms(sub)
                    if len(atoms) >= 2:
                        pin_uuids[atoms[1]] = _item_uuid(sub)
                elif sub.startswith("(instances"):
                    for m in re.finditer(r'\(reference\s+"((?:\\.|[^"\\])*)"\)', sub):
                        ref_val = re.sub(r"\\(.)", r"\1", m.group(1))
                        if ref_val:
                            refs.add(ref_val)
            ref_set = frozenset(refs)
            lpins = lib_pins.get(lib_id, {})
            all_pin_nums = set(lpins) | set(pin_uuids)
            if not all_pin_nums:
                all_pin_nums = {"1"}
            for pnum in all_pin_nums:
                pts_list: list[tuple[float, float]] = []
                for px, py in lpins.get(pnum, [(0.0, 0.0)]):
                    pts_list.extend(_sch_pin_points(px, py, sx, sy, srot, mirror))
                ctx.sch_pins.append(
                    SchPinEntry(
                        refs=ref_set,
                        pin_num=pnum,
                        points=tuple(pts_list),
                        pin_uuid=pin_uuids.get(pnum),
                        sym_uuid=sym_uuid,
                    )
                )
        elif child.startswith(("(global_label", "(hierarchical_label", "(label")):
            atoms = _head_atoms(child)
            lname = atoms[1] if len(atoms) >= 2 else ""
            for sa, sb in _top_items(child):
                sub = child[sa:sb]
                if sub.startswith("(at"):
                    at = _parse_at(sub)
                    if at is not None:
                        ctx.sch_labels.append((lname, at[0], at[1], _item_uuid(child)))
                        break
        elif child.startswith("(sheet"):
            for sa, sb in _top_items(child):
                sub = child[sa:sb]
                if sub.startswith("(pin"):
                    atoms = _head_atoms(sub)
                    pname = atoms[1] if len(atoms) >= 2 else ""
                    for pa, pb in _top_items(sub):
                        pk = sub[pa:pb]
                        if pk.startswith("(at"):
                            at = _parse_at(pk)
                            if at is not None:
                                ctx.sch_labels.append(
                                    (pname, at[0], at[1], _item_uuid(sub))
                                )
                                break


def build_report_context(
    boards: list[str | tuple[str, str]] | tuple[str | tuple[str, str], ...] = (),
    schematics: list[str] | tuple[str, ...] = (),
) -> ReportContext | None:
    """Build a `ReportContext` from trusted `.kicad_pcb` (`text` or `(rel, text)`) and
    `.kicad_sch` texts."""
    ctx = ReportContext()
    for b in boards:
        if isinstance(b, tuple):
            _parse_board_into_context(b[1], ctx, name=b[0])
        else:
            _parse_board_into_context(b, ctx, name="")
    for s in schematics:
        _parse_schematic_into_context(s, ctx)
    return None if ctx.is_empty() else ctx


_PAD_PREFIX_RE = re.compile(
    r"^(?:(?:PTH|SMD|NPTH|Edge\s+connector|Castellated|Aperture|Custom|Mechanical|Press-fit|Through-hole)\s+)?[Pp]ad\b"
)
_VIA_PREFIX_RE = re.compile(
    r"^(?:(?:Through(?:-hole)?|Blind/buried|Blind|Buried|Micro)\s+)?(?:Micro)?[Vv]ia\b"
)
_TRACK_PREFIX_RE = re.compile(r"^Track\b")
_ARC_PREFIX_RE = re.compile(r"^(?:Arc(?:\s+track)?\b|Track\s*\(arc\)(?=\s|$))")
_ZONE_PREFIX_RE = re.compile(
    r"^(?:(?:Copper|Filled|Keepout)\s+)?(?:[Zz]one|Rule\s+area|Keepout(?:\s+area)?|Teardrop)\b"
)
_FOOTPRINT_PREFIX_RE = re.compile(r"^Footprint\s+(\S+)")
_ERC_SYM_PIN_RE = re.compile(r"^Symbol\s+(\S+)\s+Pin\s+(\S+)")
_ERC_PIN_OF_SYM_RE = re.compile(r"^Pin\s+(\S+).*?\bof\s+symbol\s+(\S+)", re.IGNORECASE)
_ERC_PIN_ONLY_RE = re.compile(
    r"^(?:(?:Hierarchical|Sheet|Power(?:\s+input|\s+output)?)\s+)?[Pp]in\s+(\S+)"
)


def _extract_net_name(desc: str) -> str | None:
    m = _NET.search(desc)
    if not m:
        return None
    val = m.group(0)[1:-1]
    return "" if val == "<no net>" else val


def _parse_pad_desc(desc: str) -> tuple[str | None, str | None, str | None] | None:
    """Return `(pad_num, net_name, ref)` for a KiCad pad description, or None if not a pad."""
    m = _PAD_PREFIX_RE.match(desc.strip())
    if not m:
        return None
    rest = desc.strip()[m.end() :]
    nm = _NET.search(rest)
    if nm:
        pad_num = rest[: nm.start()].strip()
        raw_net = nm.group(0)[1:-1]
        net: str | None = "" if raw_net == "<no net>" else raw_net
        after = rest[nm.end() :].strip()
    else:
        net = None
        m_of = re.search(r"\bof\b|\bon\b", rest)
        if m_of:
            pad_num = rest[: m_of.start()].strip()
            after = rest[m_of.start() :].strip()
        else:
            pad_num = rest.strip()
            after = ""
    ref: str | None = None
    if after.startswith("of ") or after == "of":
        ref_part = after[2:].strip()
        ref_part = re.sub(r"\s+on\s+\S.*$", "", ref_part).strip()
        ref = ref_part
    return pad_num, net, ref


def _point_to_segment_dist(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx, dy = x2 - x1, y2 - y1
    len2 = dx * dx + dy * dy
    if len2 <= 1e-18:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _arc_center(arc: ArcEntry) -> tuple[float, float] | None:
    """Return circumcenter `(ox, oy)` of `arc`, or None if degenerate/collinear."""
    bx, by = arc.xm - arc.x1, arc.ym - arc.y1
    cx, cy = arc.x2 - arc.x1, arc.y2 - arc.y1
    b2 = bx * bx + by * by
    c2 = cx * cx + cy * cy
    d = 2.0 * (bx * cy - by * cx)
    if b2 <= 1e-18 or c2 <= 1e-18 or abs(d) <= 1e-12 * math.sqrt(b2 * c2):
        return None
    ux = (cy * b2 - by * c2) / d
    uy = (bx * c2 - cx * b2) / d
    return arc.x1 + ux, arc.y1 + uy


def _point_near_arc(px: float, py: float, arc: ArcEntry, tol: float) -> bool:
    if (
        math.hypot(px - arc.x1, py - arc.y1) <= tol
        or math.hypot(px - arc.xm, py - arc.ym) <= tol
        or math.hypot(px - arc.x2, py - arc.y2) <= tol
    ):
        return True
    bx, by = arc.xm - arc.x1, arc.ym - arc.y1
    cx, cy = arc.x2 - arc.x1, arc.y2 - arc.y1
    b2 = bx * bx + by * by
    c2 = cx * cx + cy * cy
    d = 2.0 * (bx * cy - by * cx)
    if b2 <= 1e-18 or c2 <= 1e-18 or abs(d) <= 1e-12 * math.sqrt(b2 * c2):
        return _point_to_segment_dist(px, py, arc.x1, arc.y1, arc.x2, arc.y2) <= tol
    ux = (cy * b2 - by * c2) / d
    uy = (bx * c2 - cx * b2) / d
    ox, oy = arc.x1 + ux, arc.y1 + uy
    r = math.hypot(ux, uy)
    if abs(math.hypot(px - ox, py - oy) - r) > tol:
        return False
    # Check point lies on the same side of the chord as the midpoint (same arc branch).
    side_mid = (arc.x2 - arc.x1) * (arc.ym - arc.y1) - (arc.y2 - arc.y1) * (
        arc.xm - arc.x1
    )
    side_pt = (arc.x2 - arc.x1) * (py - arc.y1) - (arc.y2 - arc.y1) * (px - arc.x1)
    return side_mid * side_pt >= -1e-6 * math.sqrt(c2)


def _segments_intersect(
    ax1: float,
    ay1: float,
    ax2: float,
    ay2: float,
    bx1: float,
    by1: float,
    bx2: float,
    by2: float,
) -> bool:
    def _orient(
        px: float, py: float, qx: float, qy: float, rx: float, ry: float
    ) -> float:
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    def _on_seg(
        px: float, py: float, qx: float, qy: float, rx: float, ry: float
    ) -> bool:
        return (
            min(px, rx) - 1e-9 <= qx <= max(px, rx) + 1e-9
            and min(py, ry) - 1e-9 <= qy <= max(py, ry) + 1e-9
        )

    o1 = _orient(ax1, ay1, ax2, ay2, bx1, by1)
    o2 = _orient(ax1, ay1, ax2, ay2, bx2, by2)
    o3 = _orient(bx1, by1, bx2, by2, ax1, ay1)
    o4 = _orient(bx1, by1, bx2, by2, ax2, ay2)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0):
        return True
    if abs(o1) <= 1e-9 and _on_seg(ax1, ay1, bx1, by1, ax2, ay2):
        return True
    if abs(o2) <= 1e-9 and _on_seg(ax1, ay1, bx2, by2, ax2, ay2):
        return True
    if abs(o3) <= 1e-9 and _on_seg(bx1, by1, ax1, ay1, bx2, by2):
        return True
    return abs(o4) <= 1e-9 and _on_seg(bx1, by1, ax2, ay2, bx2, by2)


def _segments_dist(
    ax1: float,
    ay1: float,
    ax2: float,
    ay2: float,
    bx1: float,
    by1: float,
    bx2: float,
    by2: float,
) -> float:
    if _segments_intersect(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    return min(
        _point_to_segment_dist(ax1, ay1, bx1, by1, bx2, by2),
        _point_to_segment_dist(ax2, ay2, bx1, by1, bx2, by2),
        _point_to_segment_dist(bx1, by1, ax1, ay1, ax2, ay2),
        _point_to_segment_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def _point_in_pts(px: float, py: float, pts: tuple[tuple[float, float], ...]) -> bool:
    n = len(pts)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def _pts_edges(
    pts: tuple[tuple[float, float], ...],
) -> tuple[tuple[tuple[float, float], tuple[float, float]], ...]:
    n = len(pts)
    if n < 2:
        return ()
    if n == 2:
        return ((pts[0], pts[1]),)
    return tuple((pts[i], pts[(i + 1) % n]) for i in range(n))


def _poly_dist(
    pts_a: tuple[tuple[float, float], ...], pts_b: tuple[tuple[float, float], ...]
) -> float:
    """Exact Euclidean distance between two shapes represented as point (1), segment (2),
    or polygon (>=3) vertex tuples."""
    if not pts_a or not pts_b:
        return float("inf")
    if len(pts_a) == 1 and len(pts_b) == 1:
        return math.hypot(pts_a[0][0] - pts_b[0][0], pts_a[0][1] - pts_b[0][1])
    if len(pts_b) >= 3 and any(_point_in_pts(px, py, pts_b) for px, py in pts_a):
        return 0.0
    if len(pts_a) >= 3 and any(_point_in_pts(px, py, pts_a) for px, py in pts_b):
        return 0.0
    edges_a = _pts_edges(pts_a)
    edges_b = _pts_edges(pts_b)
    for (ax1, ay1), (ax2, ay2) in edges_a:
        for (bx1, by1), (bx2, by2) in edges_b:
            if _segments_intersect(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
                return 0.0
    best = float("inf")
    for px, py in pts_a:
        for (bx1, by1), (bx2, by2) in edges_b:
            best = min(best, _point_to_segment_dist(px, py, bx1, by1, bx2, by2))
    for px, py in pts_b:
        for (ax1, ay1), (ax2, ay2) in edges_a:
            best = min(best, _point_to_segment_dist(px, py, ax1, ay1, ax2, ay2))
    return best


def _pad_inner_shape(pad: PadEntry) -> tuple[tuple[tuple[float, float], ...], float]:
    """Represent a pad as its exact Minkowski sum `inner_shape + Disk(rr)` so circle, oval,
    roundrect, and oriented rectangle contact tests are all exact."""
    hx = pad.sx / 2.0
    hy = pad.sy / 2.0
    if pad.shape == "circle":
        return ((pad.cx, pad.cy),), max(hx, hy)
    if pad.shape == "oval":
        rr = min(hx, hy)
    elif pad.shape == "roundrect":
        rr = min(pad.sx, pad.sy) * pad.rratio
    else:
        rr = 0.0
    ihx = max(0.0, hx - rr)
    ihy = max(0.0, hy - rr)
    if ihx <= 1e-12 and ihy <= 1e-12:
        return ((pad.cx, pad.cy),), rr
    if ihx <= 1e-12:
        local = ((0.0, -ihy), (0.0, ihy))
    elif ihy <= 1e-12:
        local = ((-ihx, 0.0), (ihx, 0.0))
    else:
        local = ((-ihx, -ihy), (ihx, -ihy), (ihx, ihy), (-ihx, ihy))
    pts = tuple(_pcb_rotate(lx, ly, pad.cx, pad.cy, pad.angle_deg) for lx, ly in local)
    return pts, rr


def _pad_bbox(pad: PadEntry, eps: float) -> tuple[float, float, float, float]:
    pts, rr = _pad_inner_shape(pad)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    m = rr + eps
    return min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m


def _pad_touches_arc(pad: PadEntry, arc: ArcEntry, eps: float) -> bool:
    pts, rr = _pad_inner_shape(pad)
    tol = rr + arc.width / 2.0 + eps
    if (
        _poly_dist(pts, ((arc.x1, arc.y1),)) <= tol
        or _poly_dist(pts, ((arc.xm, arc.ym),)) <= tol
        or _poly_dist(pts, ((arc.x2, arc.y2),)) <= tol
    ):
        return True
    if any(_point_near_arc(px, py, arc, tol) for px, py in pts):
        return True
    for (ax, ay), (bx, by) in _pts_edges(pts):
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        if _point_near_arc(mx, my, arc, tol):
            return True
    return False


def _point_in_or_near_polygon(px: float, py: float, poly: ZonePoly, tol: float) -> bool:
    if (
        px < poly.xmin - tol
        or px > poly.xmax + tol
        or py < poly.ymin - tol
        or py > poly.ymax + tol
    ):
        return False
    pts = poly.pts
    if len(pts) < 3:
        return False
    if _point_in_pts(px, py, pts):
        return True
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if _point_to_segment_dist(px, py, x1, y1, x2, y2) <= tol:
            return True
    return False


def _copper_items_touch(a: tuple, b: tuple, eps: float = 0.005) -> bool:
    """Return True if two same-net copper items `(kind, obj, layers, bbox)` overlap in
    copper layer and exact geometry within `eps` mm."""
    ka, oa, la, _ = a
    kb, ob, lb, _ = b
    if not (la & lb):
        return False
    # Normalize order so ka <= kb alphabetically: arc, pad, track, via, zone_poly
    if ka > kb:
        ka, oa, kb, ob = kb, ob, ka, oa
    if ka == "pad" and kb == "pad":
        # Fast broad-phase circle filter before exact Minkowski-sum oriented pad test
        if math.hypot(oa.cx - ob.cx, oa.cy - ob.cy) > oa.radius + ob.radius + eps:
            return False
        pa, ra = _pad_inner_shape(oa)
        pb, rb = _pad_inner_shape(ob)
        return _poly_dist(pa, pb) <= ra + rb + eps
    if ka == "pad" and kb == "via":
        if math.hypot(oa.cx - ob.x, oa.cy - ob.y) > oa.radius + ob.radius + eps:
            return False
        pa, ra = _pad_inner_shape(oa)
        return _poly_dist(pa, ((ob.x, ob.y),)) <= ra + ob.radius + eps
    if ka == "via" and kb == "via":
        return math.hypot(oa.x - ob.x, oa.y - ob.y) <= oa.radius + ob.radius + eps
    if ka == "pad" and kb == "track":
        if (
            _point_to_segment_dist(oa.cx, oa.cy, ob.x1, ob.y1, ob.x2, ob.y2)
            > oa.radius + ob.width / 2.0 + eps
        ):
            return False
        pa, ra = _pad_inner_shape(oa)
        return (
            _poly_dist(pa, ((ob.x1, ob.y1), (ob.x2, ob.y2)))
            <= ra + ob.width / 2.0 + eps
        )
    if ka == "track" and kb == "via":
        return (
            _point_to_segment_dist(ob.x, ob.y, oa.x1, oa.y1, oa.x2, oa.y2)
            <= ob.radius + oa.width / 2.0 + eps
        )
    if ka == "arc" and kb == "pad":
        return _pad_touches_arc(ob, oa, eps)
    if ka == "arc" and kb == "via":
        return _point_near_arc(ob.x, ob.y, oa, ob.radius + oa.width / 2.0 + eps)
    if ka == "track" and kb == "track":
        return (
            _segments_dist(oa.x1, oa.y1, oa.x2, oa.y2, ob.x1, ob.y1, ob.x2, ob.y2)
            <= (oa.width + ob.width) / 2.0 + eps
        )
    if ka == "arc" and kb == "track":
        tol = (oa.width + ob.width) / 2.0 + eps
        return (
            _point_near_arc(ob.x1, ob.y1, oa, tol)
            or _point_near_arc(ob.x2, ob.y2, oa, tol)
            or _point_to_segment_dist(oa.x1, oa.y1, ob.x1, ob.y1, ob.x2, ob.y2) <= tol
            or _point_to_segment_dist(oa.xm, oa.ym, ob.x1, ob.y1, ob.x2, ob.y2) <= tol
            or _point_to_segment_dist(oa.x2, oa.y2, ob.x1, ob.y1, ob.x2, ob.y2) <= tol
        )
    if ka == "arc" and kb == "arc":
        tol = (oa.width + ob.width) / 2.0 + eps
        return (
            _point_near_arc(ob.x1, ob.y1, oa, tol)
            or _point_near_arc(ob.xm, ob.ym, oa, tol)
            or _point_near_arc(ob.x2, ob.y2, oa, tol)
            or _point_near_arc(oa.x1, oa.y1, ob, tol)
            or _point_near_arc(oa.xm, oa.ym, ob, tol)
            or _point_near_arc(oa.x2, oa.y2, ob, tol)
        )
    if kb == "zone_poly":
        if ka == "pad":
            pa, ra = _pad_inner_shape(oa)
            return _poly_dist(pa, ob.pts) <= ra + eps
        if ka == "via":
            return _point_in_or_near_polygon(oa.x, oa.y, ob, oa.radius + eps)
        if ka == "track":
            tol = oa.width / 2.0 + eps
            return _poly_dist(((oa.x1, oa.y1), (oa.x2, oa.y2)), ob.pts) <= tol
        if ka == "arc":
            tol = oa.width / 2.0 + eps
            return (
                _point_in_or_near_polygon(oa.x1, oa.y1, ob, tol)
                or _point_in_or_near_polygon(oa.xm, oa.ym, ob, tol)
                or _point_in_or_near_polygon(oa.x2, oa.y2, ob, tol)
            )
        if ka == "zone_poly":
            return _poly_dist(oa.pts, ob.pts) <= eps
    return False


def _compute_net_components(
    board: BoardData,
    net: str,
    *,
    include_unfilled_zones: bool = True,
    include_filled_zones: bool = True,
) -> dict[tuple[str, int], int]:
    """Build connected copper islands via union-find over all copper items (`pad`, `via`,
    `track`, `arc`, `zone_poly`) on `net` in `board`. When `include_filled_zones=False`,
    zones remain distinct nodes without merging adjacent pads/tracks (used only when the
    trusted expected DRC report shows a zone did not electrically bridge them)."""
    eps = 0.005
    nodes: list[tuple[tuple[str, int], tuple]] = []
    for idx, p in enumerate(board.pads):
        if p.net == net and p.layers:
            nodes.append((("pad", idx), ("pad", p, p.layers, _pad_bbox(p, eps))))
    for idx, v in enumerate(board.vias):
        if v.net == net and v.layers:
            r = v.radius + eps
            nodes.append(
                (
                    ("via", idx),
                    ("via", v, v.layers, (v.x - r, v.y - r, v.x + r, v.y + r)),
                )
            )
    for idx, t in enumerate(board.tracks):
        if t.net == net and t.layers:
            hw = t.width / 2.0 + eps
            nodes.append(
                (
                    ("track", idx),
                    (
                        "track",
                        t,
                        t.layers,
                        (
                            min(t.x1, t.x2) - hw,
                            min(t.y1, t.y2) - hw,
                            max(t.x1, t.x2) + hw,
                            max(t.y1, t.y2) + hw,
                        ),
                    ),
                )
            )
    for idx, a in enumerate(board.arcs):
        if a.net == net and a.layers:
            hw = a.width / 2.0 + eps
            xs = (a.x1, a.xm, a.x2)
            ys = (a.y1, a.ym, a.y2)
            nodes.append(
                (
                    ("arc", idx),
                    (
                        "arc",
                        a,
                        a.layers,
                        (min(xs) - hw, min(ys) - hw, max(xs) + hw, max(ys) + hw),
                    ),
                )
            )
    zone_nodes: list[tuple[tuple[str, int], tuple]] = []
    for idx, zp in enumerate(board.zone_polys):
        if zp.net != net or not zp.layers:
            continue
        node = (
            ("zone_poly", idx),
            (
                "zone_poly",
                zp,
                zp.layers,
                (zp.xmin - eps, zp.ymin - eps, zp.xmax + eps, zp.ymax + eps),
            ),
        )
        if (zp.is_filled and include_filled_zones) or (
            not zp.is_filled and include_unfilled_zones
        ):
            nodes.append(node)
        else:
            zone_nodes.append(node)
    n = len(nodes)
    if n == 0:
        return {}
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # Sweep-line on xmin for fast O(N log N + overlaps) pair filtering.
    order = sorted(range(n), key=lambda i: nodes[i][1][3][0])
    active: list[int] = []
    for cur in order:
        c_desc = nodes[cur][1]
        c_xmin, c_ymin, _c_xmax, c_ymax = c_desc[3]
        next_active: list[int] = []
        for prev in active:
            p_desc = nodes[prev][1]
            _, p_ymin, p_xmax, p_ymax = p_desc[3]
            if p_xmax < c_xmin:
                continue
            next_active.append(prev)
            if p_ymax < c_ymin or c_ymax < p_ymin:
                continue
            if find(cur) != find(prev) and _copper_items_touch(c_desc, p_desc, eps):
                union(cur, prev)
        next_active.append(cur)
        active = next_active

    result = {nodes[i][0]: find(i) for i in range(n)}
    next_id = n
    for zkey, _ in zone_nodes:
        result[zkey] = next_id
        next_id += 1
    return result


_STATED_ON_RE = re.compile(r"\bon\s+([^\n]+)$")
_CU_LAYER_TOKEN_RE = re.compile(r"\b([A-Za-z0-9_]+\.Cu)\b")
_TRACK_LEN_RE = re.compile(
    r",\s*length\s+([-+]?\d+(?:\.\d+)?)\s*(mm|mils?|in|um|cm)\b",
    re.IGNORECASE,
)


def _extract_stated_copper_layers(
    desc: str, board: BoardData | None = None
) -> frozenset[str]:
    """Extract explicit non-wildcard copper layer names stated after `on ...` in a DRC
    item description (e.g. `on F.Cu` -> `{'F.Cu'}`), mapping any user-defined layer
    aliases declared in `board.layer_aliases` back to canonical copper layer names."""
    m = _STATED_ON_RE.search(desc)
    if not m:
        return frozenset()
    tail = m.group(1)
    if "*.Cu" in tail or "F&B.Cu" in tail:
        return frozenset()
    aliases = board.layer_aliases if board is not None else {}
    out: set[str] = {aliases.get(tok, tok) for tok in _CU_LAYER_TOKEN_RE.findall(tail)}
    for alias, canon in aliases.items():
        if not alias.endswith(".Cu") and re.search(
            rf"(?<![A-Za-z0-9_.-]){re.escape(alias)}(?![A-Za-z0-9_.-])", tail
        ):
            out.add(canon)
    return frozenset(out)


def resolve_board_item(
    desc: str,
    x_mm: float,
    y_mm: float,
    uid: str | None,
    vtype: str,
    board: BoardData,
) -> tuple[str, int] | None:
    """Resolve a PCB DRC item `(desc, x_mm, y_mm, uid)` to its concrete item key
    `('pad'|'via'|'track'|'arc'|'zone_poly'|'zone'|'footprint'|'shape', index)` in `board`,
    or None if no matching item exists."""
    s = desc.strip()
    pos_tol = 0.02
    edge_mode = vtype in ("creepage", "solder_mask_bridge")
    stated_cu = _extract_stated_copper_layers(s, board)

    # 1. Pads
    pad_info = _parse_pad_desc(s)
    if pad_info is not None:
        pad_num, net, ref = pad_info
        for idx, pad in enumerate(board.pads):
            if ref is not None and pad.ref != ref:
                continue
            if pad_num is not None and pad_num != "" and pad.pad_num != pad_num:
                continue
            if net is not None and pad.net != net:
                continue
            if stated_cu and not stated_cu.issubset(pad.layers):
                continue
            if uid is not None and pad.uuid is not None and pad.uuid != uid:
                continue
            tol = (pad.radius + 0.05) if edge_mode else pos_tol
            if math.hypot(x_mm - pad.x, y_mm - pad.y) <= tol:
                return ("pad", idx)
        return None

    # 2. Vias
    if _VIA_PREFIX_RE.match(s):
        net = _extract_net_name(s)
        for idx, via in enumerate(board.vias):
            if net is not None and via.net != net:
                continue
            if stated_cu and not stated_cu.issubset(via.layers):
                continue
            if uid is not None and via.uuid is not None and via.uuid != uid:
                continue
            tol = (via.radius + 0.05) if edge_mode else pos_tol
            if math.hypot(x_mm - via.x, y_mm - via.y) <= tol:
                return ("via", idx)
        return None

    # 3. Arcs (must precede Tracks because KiCad formats arc tracks as `Track (arc) [...]`)
    if _ARC_PREFIX_RE.match(s):
        net = _extract_net_name(s)
        for idx, arc in enumerate(board.arcs):
            if net is not None and arc.net != net:
                continue
            if stated_cu and not stated_cu.issubset(arc.layers):
                continue
            if uid is not None and arc.uuid is not None and arc.uuid != uid:
                continue
            tol = arc.width / 2.0 + 0.05
            if _point_near_arc(x_mm, y_mm, arc, tol):
                return ("arc", idx)
            # KiCad's PCB_ARC::GetPosition() reports the arc's center in DRC reports.
            ctr = _arc_center(arc)
            if ctr is not None and math.hypot(x_mm - ctr[0], y_mm - ctr[1]) <= pos_tol:
                return ("arc", idx)
        return None

    # 4. Tracks
    if _TRACK_PREFIX_RE.match(s):
        net = _extract_net_name(s)
        matches: list[tuple[int, TrackEntry]] = []
        for idx, trk in enumerate(board.tracks):
            if net is not None and trk.net != net:
                continue
            if stated_cu and not stated_cu.issubset(trk.layers):
                continue
            if uid is not None and trk.uuid is not None and trk.uuid != uid:
                continue
            tol = trk.width / 2.0 + 0.05
            if (
                _point_to_segment_dist(x_mm, y_mm, trk.x1, trk.y1, trk.x2, trk.y2)
                <= tol
            ):
                matches.append((idx, trk))
        if not matches:
            return None
        m_len = _TRACK_LEN_RE.search(s)
        if m_len:
            lval = _try_float(m_len.group(1))
            lscale = _MEAS_UNIT_TO_MM.get(m_len.group(2).lower())
            if lval is not None and lscale is not None:
                target_len = lval * lscale
                scored = [
                    (
                        abs(math.hypot(trk.x2 - trk.x1, trk.y2 - trk.y1) - target_len),
                        idx,
                    )
                    for idx, trk in matches
                ]
                best_err, best_idx = min(scored)
                if best_err > 0.05:
                    return None
                return ("track", best_idx)
        return ("track", matches[0][0])

    # 5. Zones / teardrops / rule areas
    if _ZONE_PREFIX_RE.match(s):
        net = _extract_net_name(s)
        margin = 0.2
        for idx, zp in enumerate(board.zone_polys):
            if net is not None and zp.net != net:
                continue
            parent_layers = (
                board.zones[zp.zone_idx].layers
                if 0 <= zp.zone_idx < len(board.zones)
                else zp.layers
            )
            if stated_cu and not stated_cu.issubset(parent_layers):
                continue
            if uid is not None and zp.uuid is not None and zp.uuid != uid:
                continue
            if _point_in_or_near_polygon(x_mm, y_mm, zp, margin):
                return ("zone_poly", idx)
        for idx, z in enumerate(board.zones):
            if net is not None and z.net != net:
                continue
            if stated_cu and not stated_cu.issubset(z.layers):
                continue
            if uid is not None and z.uuid is not None and z.uuid != uid:
                continue
            if (
                z.xmin - margin <= x_mm <= z.xmax + margin
                and z.ymin - margin <= y_mm <= z.ymax + margin
            ):
                if z.poly_indices:
                    cand_polys = [
                        pi
                        for pi in z.poly_indices
                        if not stated_cu or (stated_cu & board.zone_polys[pi].layers)
                    ] or list(z.poly_indices)
                    best_pi = min(
                        cand_polys,
                        key=lambda pi: _poly_dist(
                            ((x_mm, y_mm),), board.zone_polys[pi].pts
                        ),
                    )
                    return ("zone_poly", best_pi)
                return ("zone", idx)
        return None

    # 6. Footprints
    m_fp = _FOOTPRINT_PREFIX_RE.match(s)
    if m_fp:
        ref = m_fp.group(1)
        for idx, fp in enumerate(board.footprints):
            if fp.ref != ref:
                continue
            if uid is not None and fp.uuid is not None and fp.uuid != uid:
                continue
            if math.hypot(x_mm - fp.x, y_mm - fp.y) <= (0.5 if edge_mode else pos_tol):
                return ("footprint", idx)
        return None

    # 7. Graphic / copper shapes, mask openings, text, board edge
    net = _extract_net_name(s)
    margin = 0.5 if edge_mode else 0.05
    for idx, sh in enumerate(board.shapes):
        if net is not None and sh.net and sh.net != net:
            continue
        if uid is not None and sh.uuid is not None and sh.uuid != uid:
            continue
        if (
            sh.xmin - margin <= x_mm <= sh.xmax + margin
            and sh.ymin - margin <= y_mm <= sh.ymax + margin
        ):
            return ("shape", idx)
    if "Mask" in s:
        for idx, pad in enumerate(board.pads):
            tol = pad.radius + 0.5
            if math.hypot(x_mm - pad.x, y_mm - pad.y) <= tol:
                return ("pad", idx)
    return None


def _forest_signature(
    edges: list[tuple[int, int]],
) -> tuple[int, frozenset[frozenset[int]]] | None:
    """Return `(rank, connected_component_sets)` for an edge list, or None if any edge
    connects a component to itself."""
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    rank = 0
    nodes: set[int] = set()
    for a, b in edges:
        if a == b:
            return None
        nodes.add(a)
        nodes.add(b)
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
            rank += 1
    groups: dict[int, set[int]] = collections.defaultdict(set)
    for node in nodes:
        groups[find(node)].add(node)
    return rank, frozenset(frozenset(g) for g in groups.values())


def _item_zone_island_cids(
    key: tuple[str, int],
    board: BoardData,
    comps: dict[tuple[str, int], int],
) -> tuple[int, ...]:
    """Return candidate copper-island component IDs for `key`. Non-zone items return
    their exact singleton `(comps[key],)`. A `zone_poly`/`zone` whose parent `ZoneEntry`
    spans multiple disconnected filled islands returns all of that specific zone's own
    island component IDs (since KiCad's `ZONE::GetPosition()` always reports the zone
    outline's first vertex regardless of which filled island is unconnected)."""
    cid = comps.get(key)
    zidx: int | None = None
    if key[0] == "zone_poly" and 0 <= key[1] < len(board.zone_polys):
        zidx = board.zone_polys[key[1]].zone_idx
    elif key[0] == "zone" and 0 <= key[1] < len(board.zones):
        zidx = key[1]
    if zidx is not None and 0 <= zidx < len(board.zones):
        z = board.zones[zidx]
        if len(z.poly_indices) > 1:
            cids = sorted(
                {
                    comps[("zone_poly", pi)]
                    for pi in z.poly_indices
                    if ("zone_poly", pi) in comps
                }
            )
            if len(cids) > 1:
                return tuple(cids)
    return (cid,) if cid is not None else ()


def _zone_ambiguous_forest_matches(
    e_key_pairs: list[tuple[tuple[str, int], tuple[str, int]]],
    g_key_pairs: list[tuple[tuple[str, int], tuple[str, int]]],
    board: BoardData,
    comps: dict[tuple[str, int], int],
    e_sig: tuple[int, frozenset[frozenset[int]]] | None,
) -> bool:
    """When one or more endpoints refer to a multi-island `ZoneEntry` (ambiguous at
    `ZONE::GetPosition()`), check via bounded backtracking whether assigning each such
    zone endpoint to one of that specific zone's own filled islands yields the exact
    expected spanning-forest signature (with non-zone items fixed to their exact island)."""
    e_cands = [
        (
            _item_zone_island_cids(k0, board, comps),
            _item_zone_island_cids(k1, board, comps),
        )
        for k0, k1 in e_key_pairs
    ]
    g_cands = [
        (
            _item_zone_island_cids(k0, board, comps),
            _item_zone_island_cids(k1, board, comps),
        )
        for k0, k1 in g_key_pairs
    ]
    if any(not a or not b for a, b in e_cands) or any(
        not a or not b for a, b in g_cands
    ):
        return False
    e_has_multi = any(len(a) > 1 or len(b) > 1 for a, b in e_cands)
    g_has_multi = any(len(a) > 1 or len(b) > 1 for a, b in g_cands)
    if not e_has_multi and not g_has_multi:
        return False

    def _can_match_target(
        cand_pairs: list[tuple[tuple[int, ...], tuple[int, ...]]],
        target_sig: tuple[int, frozenset[frozenset[int]]],
    ) -> bool:
        target_rank, target_groups = target_sig
        node_to_group: dict[int, int] = {}
        for gidx, grp in enumerate(target_groups):
            for node in grp:
                node_to_group[node] = gidx
        target_nodes = frozenset(node_to_group)
        if len(cand_pairs) < target_rank:
            return False
        pruned: list[tuple[tuple[int, ...], tuple[int, ...]]] = []
        for a, b in cand_pairs:
            pa = tuple(c for c in a if c in node_to_group)
            pb = tuple(c for c in b if c in node_to_group)
            if not pa or not pb:
                return False
            # Keep only endpoints whose target group appears on the opposite side too.
            ga = {node_to_group[c] for c in pa}
            gb = {node_to_group[c] for c in pb}
            shared_g = ga & gb
            if not shared_g:
                return False
            pa = tuple(c for c in pa if node_to_group[c] in shared_g)
            pb = tuple(c for c in pb if node_to_group[c] in shared_g)
            pruned.append((pa, pb))
        # Order fixed edges first, then smallest-branching zone edges.
        pruned.sort(key=lambda ab: len(ab[0]) * len(ab[1]))
        n_edges = len(pruned)
        # Precompute suffix reachability of target nodes for instant dead-end pruning.
        suffix_nodes: list[frozenset[int]] = [frozenset()] * (n_edges + 1)
        acc: set[int] = set()
        for i in range(n_edges - 1, -1, -1):
            acc.update(pruned[i][0])
            acc.update(pruned[i][1])
            suffix_nodes[i] = frozenset(acc)
        if not target_nodes.issubset(suffix_nodes[0]):
            return False

        parent: dict[int, int] = {node: node for node in target_nodes}
        touched_count: dict[int, int] = dict.fromkeys(target_nodes, 0)
        touched_total = [0]
        budget = [4096]

        def _uf_find(x: int) -> int:
            while parent[x] != x:
                x = parent[x]
            return x

        def _dfs(idx: int, cur_rank: int) -> bool:
            if budget[0] <= 0:
                return False
            rem = n_edges - idx
            if cur_rank + rem < target_rank:
                return False
            if idx == n_edges:
                budget[0] -= 1
                if cur_rank != target_rank or touched_total[0] != len(target_nodes):
                    return False
                groups: dict[int, set[int]] = collections.defaultdict(set)
                for node in target_nodes:
                    groups[_uf_find(node)].add(node)
                return frozenset(frozenset(g) for g in groups.values()) == target_groups
            if touched_total[0] + len(suffix_nodes[idx]) < len(target_nodes):
                return False
            must_merge = cur_rank + rem == target_rank
            a, b = pruned[idx]
            # Deduplicate candidates sharing the exact same current UF root (lossless:
            # untouched nodes are unique singletons; touched nodes in the same UF root
            # produce identical rank, partition, and touched-node set).
            seen_ra: set[int] = set()
            for ca in a:
                ra = _uf_find(ca)
                if ra in seen_ra:
                    continue
                seen_ra.add(ra)
                ga_id = node_to_group[ca]
                seen_rb: set[int] = set()
                for cb in b:
                    if ca == cb or node_to_group[cb] != ga_id:
                        continue
                    rb = _uf_find(cb)
                    if rb in seen_rb:
                        continue
                    seen_rb.add(rb)
                    if must_merge and ra == rb:
                        continue
                    merged = ra != rb
                    if merged:
                        parent[ra] = rb
                    if touched_count[ca] == 0:
                        touched_total[0] += 1
                    touched_count[ca] += 1
                    if touched_count[cb] == 0:
                        touched_total[0] += 1
                    touched_count[cb] += 1
                    ok = _dfs(idx + 1, cur_rank + (1 if merged else 0))
                    touched_count[cb] -= 1
                    if touched_count[cb] == 0:
                        touched_total[0] -= 1
                    touched_count[ca] -= 1
                    if touched_count[ca] == 0:
                        touched_total[0] -= 1
                    if merged:
                        parent[ra] = ra
                    if ok:
                        return True
                    if budget[0] <= 0:
                        return False
            return False

        return _dfs(0, 0)

    if not e_has_multi and e_sig is not None:
        return _can_match_target(g_cands, e_sig)

    if not g_has_multi:
        g_sig = _forest_signature([(a[0], b[0]) for a, b in g_cands])
        return g_sig is not None and _can_match_target(e_cands, g_sig)

    # Both expected and candidate have multi-island zone endpoints: enumerate valid
    # expected signatures (bounded) and check if candidate can match one.
    e_sorted = sorted(e_cands, key=lambda ab: len(ab[0]) * len(ab[1]))
    ebudget = [64]
    echosen: list[tuple[int, int]] = []

    def _edfs(idx: int) -> bool:
        if ebudget[0] <= 0:
            return False
        if idx == len(e_sorted):
            ebudget[0] -= 1
            sig = _forest_signature(echosen)
            return sig is not None and _can_match_target(g_cands, sig)
        a, b = e_sorted[idx]
        for ca in a:
            for cb in b:
                if ca == cb:
                    continue
                echosen.append((ca, cb))
                if _edfs(idx + 1):
                    return True
                echosen.pop()
                if ebudget[0] <= 0:
                    return False
        return False

    return _edfs(0)


def unconnected_components_match(
    exp_pairs: list[
        tuple[
            tuple[str, float, float, str | None], tuple[str, float, float, str | None]
        ]
    ],
    got_pairs: list[
        tuple[
            tuple[str, float, float, str | None], tuple[str, float, float, str | None]
        ]
    ],
    ctx: ReportContext,
    source_name: str | None = None,
) -> bool:
    """Verify that alternative `unconnected_items` endpoint pairs on `source_name` connect
    the exact same disconnected copper components (spanning forest) as `exp_pairs`.
    If unfilled zone outlines merge an expected pair, retries using filled zones and direct
    copper only. Never skips connectivity verification for a net when endpoints cannot be
    separated reliably (falling back to intact unordered tuples, already checked upstream)."""
    board = ctx.select_board(source_name)
    if board is None:
        return False

    def _resolve_keys(
        pairs: list[
            tuple[
                tuple[str, float, float, str | None],
                tuple[str, float, float, str | None],
            ]
        ],
    ) -> dict[str, list[tuple[tuple[str, int], tuple[str, int]]]] | None:
        by_net: dict[str, list[tuple[tuple[str, int], tuple[str, int]]]] = (
            collections.defaultdict(list)
        )
        for (d0, x0, y0, u0), (d1, x1, y1, u1) in pairs:
            net = _extract_net_name(d0)
            if net is None or net != _extract_net_name(d1):
                return None
            k0 = resolve_board_item(d0, x0, y0, u0, "unconnected_items", board)
            k1 = resolve_board_item(d1, x1, y1, u1, "unconnected_items", board)
            if k0 is None or k1 is None:
                return None
            by_net[net].append((k0, k1))
        return by_net

    exp_keys = _resolve_keys(exp_pairs)
    got_keys = _resolve_keys(got_pairs)
    if exp_keys is None or got_keys is None or exp_keys.keys() != got_keys.keys():
        return False

    for net, e_key_pairs in exp_keys.items():
        g_key_pairs = got_keys[net]
        if len(e_key_pairs) != len(g_key_pairs):
            return False
        matched_net = False
        for include_filled, include_unfilled in (
            (True, True),
            (True, False),
            (False, False),
        ):
            comps = board.net_components(
                net,
                include_unfilled_zones=include_unfilled,
                include_filled_zones=include_filled,
            )
            e_edges: list[tuple[int, int]] = []
            valid_exp = True
            for k0, k1 in e_key_pairs:
                c0, c1 = comps.get(k0), comps.get(k1)
                if c0 is None or c1 is None or c0 == c1:
                    valid_exp = False
                    break
                e_edges.append((c0, c1))
            if not valid_exp:
                if _zone_ambiguous_forest_matches(
                    e_key_pairs, g_key_pairs, board, comps, None
                ):
                    matched_net = True
                    break
                continue
            e_sig = _forest_signature(e_edges)
            if e_sig is None:
                if _zone_ambiguous_forest_matches(
                    e_key_pairs, g_key_pairs, board, comps, None
                ):
                    matched_net = True
                    break
                continue
            g_edges: list[tuple[int, int]] = []
            g_direct_ok = True
            for k0, k1 in g_key_pairs:
                c0, c1 = comps.get(k0), comps.get(k1)
                if c0 is None or c1 is None or c0 == c1:
                    g_direct_ok = False
                    break
                g_edges.append((c0, c1))
            if g_direct_ok and _forest_signature(g_edges) == e_sig:
                matched_net = True
                break
            if _zone_ambiguous_forest_matches(
                e_key_pairs, g_key_pairs, board, comps, e_sig
            ):
                matched_net = True
                break
            return False
        if not matched_net:
            return False
    return True


def _pad_mask_shape(
    pad: PadEntry, board_mask_clearance: float
) -> tuple[tuple[tuple[float, float], ...], float]:
    """Return `(inner_pts, radius)` for a pad's solder-mask aperture on its mask layer."""
    margin = pad.mask_margin if pad.mask_margin is not None else board_mask_clearance
    if margin >= 0.0:
        pts, rr = _pad_inner_shape(pad)
        return pts, rr + margin
    shrunk = dataclasses.replace(
        pad,
        sx=max(0.0, pad.sx + 2.0 * margin),
        sy=max(0.0, pad.sy + 2.0 * margin),
    )
    return _pad_inner_shape(shrunk)


def _shape_bbox(
    pts: tuple[tuple[float, float], ...], radius: float, eps: float
) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    m = radius + eps
    return min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m


def _compute_mask_regions(
    board: BoardData, side: str
) -> dict[tuple[str, int], frozenset[int]]:
    """Build connected solder-mask aperture regions on `side` (`'F.Mask'` or `'B.Mask'`)
    and map each mask aperture and each exposed copper item on the matching copper layer to
    the mask region ID(s) it touches."""
    eps = 0.005
    bridge_gap = max(0.0, board.mask_min_width) + eps
    cu_layer = "F.Cu" if side == "F.Mask" else "B.Cu"

    # 1. Collect all mask apertures on `side` (pad mask openings + graphic mask shapes).
    apertures: list[
        tuple[
            tuple[str, int],
            tuple[tuple[float, float], ...],
            float,
            tuple[float, float, float, float],
        ]
    ] = []
    for idx, p in enumerate(board.pads):
        if side in p.mask_layers:
            pts, rr = _pad_mask_shape(p, board.mask_clearance)
            apertures.append((("pad", idx), pts, rr, _shape_bbox(pts, rr, bridge_gap)))
    for idx, sh in enumerate(board.shapes):
        if side in sh.mask_layers and sh.mask_prims:
            for pts, rr in sh.mask_prims:
                apertures.append(
                    (("shape", idx), pts, rr, _shape_bbox(pts, rr, bridge_gap))
                )
    for idx, t in enumerate(board.tracks):
        if side in t.mask_layers:
            margin = (
                t.mask_margin if t.mask_margin is not None else board.mask_clearance
            )
            rr = max(0.0, t.width / 2.0 + margin)
            pts = ((t.x1, t.y1), (t.x2, t.y2))
            apertures.append(
                (("track", idx), pts, rr, _shape_bbox(pts, rr, bridge_gap))
            )
    for idx, a in enumerate(board.arcs):
        if side in a.mask_layers:
            margin = (
                a.mask_margin if a.mask_margin is not None else board.mask_clearance
            )
            rr = max(0.0, a.width / 2.0 + margin)
            apts = _sample_arc_points((a.x1, a.y1), (a.xm, a.ym), (a.x2, a.y2))
            for i in range(len(apts) - 1):
                seg = (apts[i], apts[i + 1])
                apertures.append(
                    (("arc", idx), seg, rr, _shape_bbox(seg, rr, bridge_gap))
                )
    n = len(apertures)
    if n == 0:
        return {}

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    order = sorted(range(n), key=lambda i: apertures[i][3][0])
    active: list[int] = []
    for cur in order:
        _, c_pts, c_rr, (c_xmin, c_ymin, _c_xmax, c_ymax) = apertures[cur]
        next_active: list[int] = []
        for prev in active:
            _, p_pts, p_rr, (_, p_ymin, p_xmax, p_ymax) = apertures[prev]
            if p_xmax < c_xmin:
                continue
            next_active.append(prev)
            if p_ymax < c_ymin or c_ymax < p_ymin:
                continue
            if (
                find(cur) != find(prev)
                and _poly_dist(c_pts, p_pts) <= c_rr + p_rr + bridge_gap
            ):
                union(cur, prev)
        next_active.append(cur)
        active = next_active

    item_regions: dict[tuple[str, int], set[int]] = collections.defaultdict(set)
    for i in range(n):
        item_regions[apertures[i][0]].add(find(i))

    # 2. Associate copper items on `cu_layer` with every mask aperture they touch/overlap.
    #    Use tight (eps-only, not bridge_gap) aperture bboxes for copper exposure.
    ap_tight = [
        (
            find(i),
            apertures[i][1],
            apertures[i][2],
            _shape_bbox(apertures[i][1], apertures[i][2], eps),
        )
        for i in range(n)
    ]

    def _assign_copper(
        key: tuple[str, int],
        pts: tuple[tuple[float, float], ...],
        rr: float,
    ) -> None:
        c_xmin, c_ymin, c_xmax, c_ymax = _shape_bbox(pts, rr, eps)
        for comp_id, a_pts, a_rr, (ax0, ay0, ax1, ay1) in ap_tight:
            if ax1 < c_xmin or c_xmax < ax0 or ay1 < c_ymin or c_ymax < ay0:
                continue
            if _poly_dist(pts, a_pts) <= rr + a_rr + eps:
                item_regions[key].add(comp_id)

    for idx, p in enumerate(board.pads):
        if cu_layer in p.layers:
            pts, rr = _pad_inner_shape(p)
            _assign_copper(("pad", idx), pts, rr)
    for idx, v in enumerate(board.vias):
        if cu_layer in v.layers:
            _assign_copper(("via", idx), ((v.x, v.y),), v.radius)
    for idx, t in enumerate(board.tracks):
        if cu_layer in t.layers:
            _assign_copper(("track", idx), ((t.x1, t.y1), (t.x2, t.y2)), t.width / 2.0)
    for idx, a in enumerate(board.arcs):
        if cu_layer in a.layers:
            apts = _sample_arc_points((a.x1, a.y1), (a.xm, a.ym), (a.x2, a.y2))
            for i in range(len(apts) - 1):
                _assign_copper(("arc", idx), (apts[i], apts[i + 1]), a.width / 2.0)
    for idx, zp in enumerate(board.zone_polys):
        if cu_layer in zp.layers and zp.is_filled:
            _assign_copper(("zone_poly", idx), zp.pts, 0.0)

    return {k: frozenset(v) for k, v in item_regions.items()}


def solder_mask_bridge_matches(
    exp_items: list[tuple[str, float, float, str | None]],
    got_items: list[tuple[str, float, float, str | None]],
    vdesc: str,
    ctx: ReportContext,
    source_name: str | None = None,
) -> bool:
    """Verify that alternative `solder_mask_bridge` items lie within the SAME connected
    solder-mask aperture region on the reported board side as the expected violation.
    Returns False if the bridge region cannot be established (requiring intact endpoints)."""
    board = ctx.select_board(source_name)
    if board is None:
        return False

    exp_keys: list[tuple[str, int]] = []
    for d, x, y, u in exp_items:
        k = resolve_board_item(d, x, y, u, "solder_mask_bridge", board)
        if k is None:
            return False
        exp_keys.append(k)
    got_keys: list[tuple[str, int]] = []
    for d, x, y, u in got_items:
        k = resolve_board_item(d, x, y, u, "solder_mask_bridge", board)
        if k is None:
            return False
        got_keys.append(k)

    # Determine reported solder-mask side from description / item descriptions.
    all_text = " ".join([vdesc] + [d for d, _, _, _ in exp_items])
    has_front = "Front" in all_text or "F.Mask" in all_text
    has_back = "Back" in all_text or "B.Mask" in all_text
    if has_front and not has_back:
        sides: tuple[str, ...] = ("F.Mask",)
    elif has_back and not has_front:
        sides = ("B.Mask",)
    else:
        sides = ("F.Mask", "B.Mask")

    # If expected bridged copper items span multiple nets, require candidate to do so too.
    exp_nets = {
        n
        for d, _, _, _ in exp_items
        if "Mask" not in d
        for n in (_extract_net_name(d),)
        if n
    }
    got_nets = {
        n
        for d, _, _, _ in got_items
        if "Mask" not in d
        for n in (_extract_net_name(d),)
        if n
    }
    if len(exp_nets) >= 2 and len(got_nets) < 2:
        return False

    for side in sides:
        regions = board.mask_regions(side)
        exp_sets = [set(regions.get(k, ())) for k in exp_keys]
        if not exp_sets or any(not s for s in exp_sets):
            continue
        exp_common = set.intersection(*exp_sets)
        if not exp_common:
            continue
        got_sets = [set(regions.get(k, ())) for k in got_keys]
        if not got_sets or any(not s for s in got_sets):
            continue
        got_common = set.intersection(*got_sets)
        if exp_common & got_common:
            return True
    return False


_MEAS_UNIT_TO_MM = {
    "mm": 1.0,
    "in": 25.4,
    "mil": 0.0254,
    "mils": 0.0254,
    "um": 0.001,
    "cm": 10.0,
}
_CREEPAGE_ACTUAL_RE = re.compile(
    r";\s*actual\s+([-+]?\d+(?:\.\d+)?)\s*(mm|mils?|in|um|cm)?\s*\)",
    re.IGNORECASE,
)
_CREEPAGE_MIN_RE = re.compile(
    r"(?:\bmin(?:imum)?(?:\s+creepage)?|\bcreepage)\s+([-+]?\d+(?:\.\d+)?)\s*(mm|mils?|in|um|cm)?\b",
    re.IGNORECASE,
)


def parse_creepage_measurements(
    desc: str,
) -> tuple[float | None, float | None, str | None]:
    """Parse `(min_mm, actual_mm, actual_unit)` from a KiCad creepage description."""
    m_min = _CREEPAGE_MIN_RE.search(desc)
    m_act = _CREEPAGE_ACTUAL_RE.search(desc)
    min_unit = (m_min.group(2) or "").lower() if m_min else ""
    act_unit = (m_act.group(2) or "").lower() if m_act else ""
    min_mm: float | None = None
    if m_min:
        val = _try_float(m_min.group(1))
        if val is not None:
            scale = _MEAS_UNIT_TO_MM.get(min_unit or act_unit or "mm")
            if scale is not None:
                min_mm = val * scale
    actual_mm: float | None = None
    if m_act:
        val = _try_float(m_act.group(1))
        if val is not None:
            scale = _MEAS_UNIT_TO_MM.get(act_unit or min_unit or "mm")
            if scale is not None:
                actual_mm = val * scale
    return min_mm, actual_mm, (act_unit or None)


def creepage_measurements_match(exp_desc: str, got_desc: str) -> bool:
    """Validate that a candidate creepage violation's reported `actual` measurement stays
    within bounded discretization jitter of expected AND still violates the rule minimum."""
    e_min, e_act, e_unit = parse_creepage_measurements(exp_desc)
    g_min, g_act, g_unit = parse_creepage_measurements(got_desc)
    if e_act is None:
        return exp_desc == got_desc
    if g_act is None or g_act < -1e-6:
        return False
    if e_unit and g_unit and e_unit != g_unit:
        return False
    if e_min is not None:
        if g_min is not None and abs(g_min - e_min) > 1e-3:
            return False
        if g_act > e_min + 1e-3:
            return False
    tol = max(0.05, 0.05 * abs(e_act))
    return abs(g_act - e_act) <= tol


def _board_copper_prims(
    key: tuple[str, int], board: BoardData
) -> list[tuple[tuple[tuple[float, float], ...], float]] | None:
    """Return exact 2D `(pts, radius)` copper primitives for a resolved board item key, or
    `None` for non-copper / unsupported geometry."""
    kind, idx = key
    if kind == "pad" and 0 <= idx < len(board.pads):
        return [_pad_inner_shape(board.pads[idx])]
    if kind == "via" and 0 <= idx < len(board.vias):
        v = board.vias[idx]
        return [(((v.x, v.y),), v.radius)]
    if kind == "track" and 0 <= idx < len(board.tracks):
        t = board.tracks[idx]
        return [(((t.x1, t.y1), (t.x2, t.y2)), t.width / 2.0)]
    if kind == "arc" and 0 <= idx < len(board.arcs):
        a = board.arcs[idx]
        apts = _sample_arc_points((a.x1, a.y1), (a.xm, a.ym), (a.x2, a.y2))
        return [((apts[i], apts[i + 1]), a.width / 2.0) for i in range(len(apts) - 1)]
    if kind == "zone_poly" and 0 <= idx < len(board.zone_polys):
        zp = board.zone_polys[idx]
        return [(zp.pts, 0.0)] if len(zp.pts) >= 3 else None
    if kind == "zone" and 0 <= idx < len(board.zones):
        z = board.zones[idx]
        prims = [
            (board.zone_polys[pi].pts, 0.0)
            for pi in z.poly_indices
            if 0 <= pi < len(board.zone_polys) and len(board.zone_polys[pi].pts) >= 3
        ]
        return prims or None
    return None


def _copper_items_min_dist(
    prims_a: list[tuple[tuple[tuple[float, float], ...], float]],
    prims_b: list[tuple[tuple[tuple[float, float], ...], float]],
) -> float:
    best = float("inf")
    for pa, ra in prims_a:
        for pb, rb in prims_b:
            d = max(0.0, _poly_dist(pa, pb) - ra - rb)
            if d < best:
                best = d
                if best == 0.0:
                    return 0.0
    return best


def _board_item_net(key: tuple[str, int], board: BoardData) -> str:
    kind, idx = key
    if kind == "pad" and 0 <= idx < len(board.pads):
        return board.pads[idx].net
    if kind == "via" and 0 <= idx < len(board.vias):
        return board.vias[idx].net
    if kind == "track" and 0 <= idx < len(board.tracks):
        return board.tracks[idx].net
    if kind == "arc" and 0 <= idx < len(board.arcs):
        return board.arcs[idx].net
    if kind == "zone_poly" and 0 <= idx < len(board.zone_polys):
        return board.zone_polys[idx].net
    if kind == "zone" and 0 <= idx < len(board.zones):
        return board.zones[idx].net
    return ""


def _board_item_component_tag(
    key: tuple[str, int], board: BoardData
) -> tuple[str, int] | None:
    net = _board_item_net(key, board)
    if not net:
        return None
    comps = board.net_components(net)
    cid = comps.get(key)
    if cid is None and key[0] == "zone" and 0 <= key[1] < len(board.zones):
        for pi in board.zones[key[1]].poly_indices:
            cid = comps.get(("zone_poly", pi))
            if cid is not None:
                break
    return (net, cid) if cid is not None else None


def creepage_pair_matches(
    exp_items: list[tuple[str, float, float, str | None]],
    got_items: list[tuple[str, float, float, str | None]],
    exp_desc: str,
    got_desc: str,
    ctx: ReportContext,
    source_name: str | None = None,
) -> bool:
    """Validate an alternative `creepage` endpoint pair: measurements must remain a valid
    violation within bounded jitter, the candidate pair's 2D Euclidean copper separation
    must not exceed the reported distance or rule minimum, AND both endpoints must resolve
    to the same physical violation site (same copper-component pair and within local
    proximity of the expected violation pair)."""
    if not creepage_measurements_match(exp_desc, got_desc):
        return False
    if len(exp_items) != 2 or len(got_items) != 2:
        return False
    board = ctx.select_board(source_name)
    if board is None:
        return False
    ek0 = resolve_board_item(*exp_items[0], "creepage", board)
    ek1 = resolve_board_item(*exp_items[1], "creepage", board)
    gk0 = resolve_board_item(*got_items[0], "creepage", board)
    gk1 = resolve_board_item(*got_items[1], "creepage", board)
    if (
        ek0 is None
        or ek1 is None
        or gk0 is None
        or gk1 is None
        or ek0 == ek1
        or gk0 == gk1
    ):
        return False
    e_prims0 = _board_copper_prims(ek0, board)
    e_prims1 = _board_copper_prims(ek1, board)
    g_prims0 = _board_copper_prims(gk0, board)
    g_prims1 = _board_copper_prims(gk1, board)
    if e_prims0 is None or e_prims1 is None or g_prims0 is None or g_prims1 is None:
        return False
    e_min, _, _ = parse_creepage_measurements(exp_desc)
    _, g_act, _ = parse_creepage_measurements(got_desc)
    bounds = [b for b in (e_min, g_act) if b is not None]
    if not bounds:
        return False
    # Candidate must lie on the same unordered copper-component pair as the expected site.
    ec0 = _board_item_component_tag(ek0, board)
    ec1 = _board_item_component_tag(ek1, board)
    gc0 = _board_item_component_tag(gk0, board)
    gc1 = _board_item_component_tag(gk1, board)
    if (
        ec0 is not None
        and ec1 is not None
        and gc0 is not None
        and gc1 is not None
        and {ec0, ec1} != {gc0, gc1}
    ):
        return False

    d_min = _copper_items_min_dist(g_prims0, g_prims1)
    max_allowed = min(bounds) + 0.02
    if d_min > max_allowed:
        # On boards with slots/cutouts where creepage paths wrap around board edges
        # (`d_island < actual`), KiCad's creepage solver merges each copper island into
        # a polygon and may report any representative item from each violating island.
        # Only allow the island-level fallback when both pairs resolve to the exact same
        # copper-island pair AND either the creepage path is strictly longer than direct
        # Euclidean island separation (`d_island < g_act - 0.02`) or the trusted expected
        # pair itself is already a non-closest island representative.
        if (
            ec0 is None
            or ec1 is None
            or gc0 is None
            or gc1 is None
            or {ec0, ec1} != {gc0, gc1}
        ):
            return False

        def _island_prims(
            tag: tuple[str, int],
        ) -> list[tuple[tuple[tuple[float, float], ...], float]]:
            net_name, comp_id = tag
            comps = board.net_components(net_name)
            prims: list[tuple[tuple[tuple[float, float], ...], float]] = []
            for item_key, cid in comps.items():
                if cid == comp_id:
                    ip = _board_copper_prims(item_key, board)
                    if ip:
                        prims.extend(ip)
            return prims

        d_island = _copper_items_min_dist(_island_prims(gc0), _island_prims(gc1))
        if d_island > max_allowed:
            return False
        d_exp = _copper_items_min_dist(e_prims0, e_prims1)
        is_cutout_creepage = g_act is not None and d_island < g_act - 0.02
        if not (is_cutout_creepage or d_exp > max_allowed):
            return False

    # Candidate endpoints must also remain within local physical proximity of the expected
    # violation site (prevents a shared-bus distant site from impersonating this site).
    site_tol = max(2.0, 2.0 * (e_min if e_min is not None else 0.5))
    e_net0, e_net1 = _board_item_net(ek0, board), _board_item_net(ek1, board)
    g_net0, g_net1 = _board_item_net(gk0, board), _board_item_net(gk1, board)
    direct_ok = (
        (not e_net0 or not g_net0 or e_net0 == g_net0)
        and (not e_net1 or not g_net1 or e_net1 == g_net1)
        and _copper_items_min_dist(e_prims0, g_prims0) <= site_tol
        and _copper_items_min_dist(e_prims1, g_prims1) <= site_tol
    )
    swapped_ok = (
        (not e_net0 or not g_net1 or e_net0 == g_net1)
        and (not e_net1 or not g_net0 or e_net1 == g_net0)
        and _copper_items_min_dist(e_prims0, g_prims1) <= site_tol
        and _copper_items_min_dist(e_prims1, g_prims0) <= site_tol
    )
    return direct_ok or swapped_ok


def creepage_group_sites_consistent(
    exp_item_lists: list[list[tuple[str, float, float, str | None]]],
    got_item_lists: list[list[tuple[str, float, float, str | None]]],
    ctx: ReportContext,
    source_name: str | None = None,
) -> bool:
    """Prevent distinct expected creepage pairs in a group from collapsing onto repeated
    copies of a single candidate pair while preserving legitimate duplicate multiplicities."""
    board = ctx.select_board(source_name)
    if board is None:
        return False
    exp_sites: list[frozenset[tuple[str, int]]] = []
    got_sites: list[frozenset[tuple[str, int]]] = []
    for items in exp_item_lists:
        if len(items) != 2:
            return False
        k0 = resolve_board_item(*items[0], "creepage", board)
        k1 = resolve_board_item(*items[1], "creepage", board)
        if k0 is None or k1 is None or k0 == k1:
            return False
        exp_sites.append(frozenset((k0, k1)))
    for items in got_item_lists:
        if len(items) != 2:
            return False
        k0 = resolve_board_item(*items[0], "creepage", board)
        k1 = resolve_board_item(*items[1], "creepage", board)
        if k0 is None or k1 is None or k0 == k1:
            return False
        got_sites.append(frozenset((k0, k1)))
    exp_counts = collections.Counter(exp_sites)
    got_counts = collections.Counter(got_sites)
    return len(got_counts) >= len(exp_counts) and max(got_counts.values()) <= max(
        exp_counts.values()
    )


def uuid_conflicts_with_board(
    desc: str,
    x_mm: float,
    y_mm: float,
    uid: str | None,
    vtype: str,
    ctx: ReportContext,
    source_name: str | None = None,
) -> bool:
    """Return True if `uid` belongs to a known board item in `ctx` that does NOT match
    `(desc, x_mm, y_mm)` (rejects stealing another board item's UUID on unchanged items)."""
    if uid is None or vtype == "power_pin_not_driven":
        return False
    board = ctx.select_board(source_name)
    if board is None:
        return False
    uid_low = uid.lower()
    if uid_low not in board.known_uuids():
        return False
    return resolve_board_item(desc, x_mm, y_mm, uid_low, vtype, board) is None


def item_matches_report_context(
    desc: str,
    x_mm: float,
    y_mm: float,
    uid: str | None,
    vtype: str,
    ctx: ReportContext,
    source_name: str | None = None,
) -> bool:
    """Validate that a candidate DRC/ERC report item `(desc, x_mm, y_mm, uid)` corresponds
    to an actual item in the trusted board/schematic `ctx`."""
    s = desc.strip()
    if vtype == "power_pin_not_driven":
        if not ctx.has_schematic:
            return False
        tol = 0.05
        m_sp = _ERC_SYM_PIN_RE.match(s)
        if m_sp:
            ref, pnum = m_sp.group(1), m_sp.group(2)
            for pin in ctx.sch_pins:
                if (
                    ref in pin.refs
                    and pin.pin_num == pnum
                    and any(
                        math.hypot(x_mm - px, y_mm - py) <= tol for px, py in pin.points
                    )
                ):
                    return True
            return False
        m_ps = _ERC_PIN_OF_SYM_RE.match(s)
        if m_ps:
            pnum, ref = m_ps.group(1), m_ps.group(2)
            for pin in ctx.sch_pins:
                if (
                    ref in pin.refs
                    and pin.pin_num == pnum
                    and any(
                        math.hypot(x_mm - px, y_mm - py) <= tol for px, py in pin.points
                    )
                ):
                    return True
            return False
        m_po = _ERC_PIN_ONLY_RE.match(s)
        if m_po:
            pnum = m_po.group(1)
            for pin in ctx.sch_pins:
                if pin.pin_num == pnum and any(
                    math.hypot(x_mm - px, y_mm - py) <= tol for px, py in pin.points
                ):
                    return True
            return any(
                math.hypot(x_mm - lx, y_mm - ly) <= tol
                for _, lx, ly, _ in ctx.sch_labels
            )
        return any(
            math.hypot(x_mm - lx, y_mm - ly) <= tol for _, lx, ly, _ in ctx.sch_labels
        )

    board = ctx.select_board(source_name)
    if board is None:
        return False
    return resolve_board_item(s, x_mm, y_mm, uid, vtype, board) is not None


def kicad_sexpr_kind(rel: str, text: str) -> str | None:
    """Return 'pcb' for a KiCad board s-expression, 'sexpr' for other KiCad s-expression
    files (.kicad_sch, .kicad_mod, upgraded legacy .sch), or None otherwise."""
    head = text.lstrip()[:16]
    if head.startswith("(kicad_pcb"):
        return "pcb"
    if rel.endswith((".kicad_mod", ".kicad_pcb", ".kicad_sch")) or head.startswith(
        ("(kicad_sch", "(footprint", "(module")
    ):  # also a legacy .brd or .sch that `upgrade` rewrote in place
        return "sexpr"
    return None


def canonical(rel: str, text: str, shared_ids: dict[str, str] | None = None) -> str:
    """Per-format canonical form, after normalise(). KiCad writes these differently on each run:
    random ids (numbered by first appearance, optionally shared across files of one run), the
    order of a board's items (canonical_board), and the order of DRC/ERC violations (the checks
    run in parallel)."""
    kind = kicad_sexpr_kind(rel, text)
    if kind == "pcb":
        return canonical_board(text, shared_ids=shared_ids)
    if kind == "sexpr":
        return number_ids(text, ids=shared_ids)
    head = text[:400]
    if text.lstrip().startswith("{"):
        import json

        try:
            j = json.loads(text)
        except ValueError:
            return text
        schema = j.get("$schema") if isinstance(j, dict) else None
        report = isinstance(schema, str) and ("drc.v1" in schema or "erc.v1" in schema)
        if (
            isinstance(j, dict)
            and (report or "violations" in j)
            and ("violations" in j or "sheets" in j)
        ):
            return _sort_json_report(j)
        return text
    if "** Drc report for" in head or "ERC report (" in head:
        return _sort_text_report(text)
    return text
