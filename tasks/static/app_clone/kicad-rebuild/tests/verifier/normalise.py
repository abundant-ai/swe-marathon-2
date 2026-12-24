"""Removes what legitimately differs between two runs of the same command: dates and times, the
durations and render progress KiCad reports, the run folder and HOME, and KiCad's warning about another instance's
lock file."""

from __future__ import annotations

import collections
import hashlib
import math
import re

DATES = [
    (
        re.compile(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:?\d{2}|Z)?"
        ),
        "<DATE>",
    ),
    (re.compile(r"D:\d{14}([+-]\d{2}'\d{2}'?|Z)?"), "<PDFDATE>"),
    # Before the bare day and time below, which would otherwise take their parts.
    (re.compile(r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w* \w+ +\d+ [\d:]+ \d{4}"), "<CDATE>"),
    (
        re.compile(r"\d{1,2}/\d{1,2}/\d{2,4} \d{1,2}:\d{2}(:\d{2})? ?([AP]M)?"),
        "<USDATE>",
    ),
    (re.compile(r"(?<=_DATE=)\d{8}\.\d{6}"), "<ODBDATE>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}"), "<DAY>"),
    (re.compile(r"\d{2}:\d{2}:\d{2}"), "<TIME>"),
]
# a folder a jobset run makes for itself, whatever its name (KiCad's are UUIDs)
TMP_JOB = re.compile(r"(<TMP>|/tmp)/[^/\s\"'<>]+")
LOCK_WARNING = re.compile(r"^.*Invalid lock file .*\n?", re.MULTILINE)
# How long a step took ("Export time 0.929 s", "Rendering time 0.148 s"): a measurement, not output.
DURATION = re.compile(r"(\b[Tt]ime:? )\d+(?:\.\d+)? ?(m?s)\b")
# The ray tracer's progress lines ("Rendering: 87 %"): how many it prints depends on timing.
# Stripped only from stdout/stderr streams (compare_stream), never from exported files.
PROGRESS = re.compile(r"^Rendering: \d+ %(?:\r?\n|\Z)", re.MULTILINE)


def normalise(text: str, root: str, home: str | None = None) -> str:
    """`text` with the run folder `root` written as <ROOT>, HOME as <HOME>, TMPDIR (HOME's
    sibling `tmp`) as <TMP>, the folders jobsets make there or in /tmp as <TMP>/<UUID>, and dates
    replaced."""
    text = text.replace(root, "<ROOT>")
    if home:
        if home.endswith("/home"):
            text = text.replace(home[: -len("home")] + "tmp", "<TMP>")
        text = text.replace(home, "<HOME>")
    text = TMP_JOB.sub("<TMP>/<UUID>", text)
    for pattern, token in DATES:
        text = pattern.sub(token, text)
    text = DURATION.sub(r"\1<DURATION> \2", text)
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


# Where a board holds generated ids: its items' (uuid ...), sheet (path ...), group (members ...)
# and old (tstamp ...); not text strings that happen to look like one.
_ID_FIELD = re.compile(r"\((?:uuid|tstamp|path|members)\b[^()]*")
_OWN_ID_FIELD = re.compile(r"\((?:uuid|tstamp)\b[^()]*")
_PATH_FIELD = re.compile(r"\(path\b[^()]*")
_PLACEHOLDER_ID = re.compile(r"<(?:ID\d*|DUP_ID:\d+|DUP_PATH:\d+)>")
_PLACEHOLDER_PRIORITY = re.compile(r"\(priority\s+<N>\)")


def _has_placeholder_token(text: str) -> bool:
    """True if `text` already contains literal verifier placeholder tokens inside an id
    field or teardrop priority (which must never be allowed to spoof masked output)."""
    if any(_PLACEHOLDER_ID.search(m.group(0)) for m in _ID_FIELD.finditer(text)):
        return True
    return bool(_PLACEHOLDER_PRIORITY.search(text))


def _count_own_uuids(
    text: str,
) -> tuple[
    collections.Counter[str], collections.Counter[str], collections.Counter[str]
]:
    """Count occurrences of each UUID across `(uuid ...)`/`(tstamp ...)` fields, plus
    per-UUID and per-full-path counts across `(path ...)` fields so collapsing distinct
    footprints onto the same schematic symbol UUID is detected while fresh UUIDs and
    shared hierarchical sheet prefixes still match."""
    own_counts: collections.Counter[str] = collections.Counter()
    for m in _OWN_ID_FIELD.finditer(text):
        for u in _ID.findall(m.group(0)):
            own_counts[u.lower()] += 1
    path_uuid_counts: collections.Counter[str] = collections.Counter()
    path_full_counts: collections.Counter[str] = collections.Counter()
    for m in _PATH_FIELD.finditer(text):
        chunk = m.group(0)
        uuids = _ID.findall(chunk)
        if uuids:
            for u in uuids:
                path_uuid_counts[u.lower()] += 1
            path_full_counts["/".join(u.lower() for u in uuids)] += 1
    return own_counts, path_uuid_counts, path_full_counts


def seed_ids(text: str, ids: dict[str, str]) -> None:
    """Register every UUID in KiCad s-expression id fields of `text` into `ids` in first-
    appearance order, anchoring unchanged project files identically on both expected and
    candidate runs."""
    for m in _ID_FIELD.finditer(text):
        for u in _ID.findall(m.group(0)):
            ids.setdefault(u.lower(), f"<ID{len(ids)}>")


def number_ids(text: str, ids: dict[str, str] | None = None) -> str:
    """Each distinct id (UUID) replaced by its order of first appearance, <ID0>, <ID1>...: ids
    may be new on each run, but an id used in several places (a group's members, a sheet path,
    a symbol instance) must still name the same item. Pass a shared `ids` dict across multiple
    KiCad s-expression files produced by one run to enforce cross-file UUID consistency."""
    if ids is None:
        ids = {}

    def one(m):
        chunk = m.group(0).replace("<ID", "<RAW_ID")
        return _ID.sub(
            lambda i: ids.setdefault(i.group(0).lower(), f"<ID{len(ids)}>"), chunk
        )

    return _ID_FIELD.sub(one, text)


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
) -> str:
    if isinstance(uuid_counts, tuple):
        own_counts, path_uuid_counts, path_full_counts = uuid_counts
    else:
        own_counts, path_uuid_counts, path_full_counts = uuid_counts, None, None

    def one(m: re.Match[str]) -> str:
        chunk = (
            m.group(0)
            .replace("<ID", "<RAW_ID")
            .replace("<DUP_ID", "<RAW_DUP_ID")
            .replace("<DUP_PATH", "<RAW_DUP_PATH")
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

    return _ID_FIELD.sub(one, item)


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
        for mm in _MEMBERS.finditer(r):
            for raw_id in re.findall(r'"([^"]*)"', mm.group(1)):
                target = idx_by_gid.get(raw_id.lower())
                if target is not None:
                    nbrs.append(target)
        adj[idx] = nbrs

    for scc in _tarjan_sccs(nodes, adj):
        is_cyclic = len(scc) > 1 or (scc[0] in adj[scc[0]])
        if not is_cyclic:
            idx = scc[0]
            r = raw_by_idx[idx]
            resolved = _MEMBERS.sub(
                lambda m: (
                    "(members "
                    + " ".join(
                        sorted(
                            names.get(i.lower(), "?")
                            for i in re.findall(r'"([^"]*)"', m.group(1))
                        )
                    )
                    + ")"
                ),
                r,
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
                resolved1 = _MEMBERS.sub(
                    lambda m, _scc_gids=scc_gids: (
                        "(members "
                        + " ".join(
                            sorted(
                                "<CYCLE>"
                                if i.lower() in _scc_gids
                                else names.get(i.lower(), "?")
                                for i in re.findall(r'"([^"]*)"', m.group(1))
                            )
                        )
                        + ")"
                    ),
                    r,
                )
                gid = gid_by_idx[idx]
                if gid:
                    pass1[gid] = digest_fn(resolved1)
            for idx in scc:
                r = raw_by_idx[idx]
                resolved2 = _MEMBERS.sub(
                    lambda m, _pass1=pass1: (
                        "(members "
                        + " ".join(
                            sorted(
                                f"<CYCLE:{_pass1[i.lower()]}>"
                                if i.lower() in _pass1
                                else names.get(i.lower(), "?")
                                for i in re.findall(r'"([^"]*)"', m.group(1))
                            )
                        )
                        + ")"
                    ),
                    r,
                )
                kids[idx] = resolved2
                gid = gid_by_idx[idx]
                if gid:
                    names[gid] = digest_fn(resolved2)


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
    of each footprint too, and a teardrop zone's priority masked. A group's members, which are
    ids, become the sorted list of what those items are (a hash of their canonical text).
    Returns None if `text` is not a well-formed balanced s-expression."""
    if depth == 1:
        if _has_placeholder_token(text):
            return None
        uuid_counts = _count_own_uuids(text)
    items = (
        _strict_top_items(text, expected_head="kicad_pcb", allow_head_atoms=False)
        if depth == 1
        else _strict_top_items(text, allow_head_atoms=True)
    )
    if items is None:
        return None
    if not items:
        return _masked(text, uuid_counts, shared_ids)
    kids = [text[a:b] for a, b in items]
    if depth == 1:
        # Footprints get their own items sorted first, so that what an id names does not
        # depend on their order.
        sorted_kids = []
        for k in kids:
            if k.startswith(_SORTED_CHILDREN):
                sk = _sorted_items(k, 2, uuid_counts, shared_ids)
                if sk is None:
                    return None
                sorted_kids.append(sk)
            else:
                sorted_kids.append(k)
        kids = sorted_kids
        raw = [text[a:b] for a, b in items]
        names = {}
        for r, k in zip(
            raw, kids
        ):  # what each id names: a board item or a footprint's item
            is_sorted_child = r.startswith(_SORTED_CHILDREN)
            parent_tag = (
                hashlib.sha1(k.encode()).hexdigest()[:12] if is_sorted_child else ""
            )
            subs = [(r, k, is_sorted_child, "")] + (
                [
                    (r[a:b], r[a:b], False, parent_tag)
                    for a, b in (_strict_top_items(r, allow_head_atoms=True) or ())
                ]
                if is_sorted_child
                else []
            )
            for own, body, already_masked, ptag in subs:
                i = _own_id(own)
                if i:
                    masked_body = (
                        body
                        if already_masked
                        else _masked(body, uuid_counts, shared_ids)
                    )
                    payload = f"{ptag}|{masked_body}" if ptag else masked_body
                    names[i] = hashlib.sha1(payload.encode()).hexdigest()[:12]

        groups = [(i, r) for i, r in enumerate(raw) if r.startswith("(group")]
        _resolve_group_digests(
            groups,
            kids,
            names,
            lambda resolved: hashlib.sha1(
                _masked(resolved, uuid_counts, shared_ids).encode()
            ).hexdigest()[:12],
        )
        kids = [
            re.sub(r"\(priority \d+\)", "(priority <N>)", k)
            if k.startswith("(zone") and "(teardrop" in k
            else k
            for k in kids
        ]
        kids = [
            k if r.startswith(_SORTED_CHILDREN) else _masked(k, uuid_counts, shared_ids)
            for r, k in zip(raw, kids)
        ]
    else:
        kids = [_masked(k, uuid_counts, shared_ids) for k in kids]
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
    if coords and len(coords) == len(items):
        if all(x == 0.0 and y == 0.0 for x, y in coords):
            out.append({"<flag>": "all_origin"})
        if vtype == "unconnected_items" and len(set(coords)) < len(coords):
            out.append({"<flag>": "duplicate_positions"})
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
    if coords and len(coords) == len(items):
        if all(x == 0.0 and y == 0.0 for x, y in coords):
            out.append("\0all_origin")
        if vtype == "unconnected_items" and len(set(coords)) < len(coords):
            out.append("\0dup_positions")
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
    """DRC/ERC JSON with each violation's items and each list of violations sorted; the items
    of NET_VIOLATIONS/BRIDGE_VIOLATIONS reduced only after validating their required schema."""
    import json

    def key(v):
        return json.dumps(v, sort_keys=True)

    def fix(lst):
        for v in lst:
            if isinstance(v, dict) and isinstance(v.get("items"), list):
                vtype = v.get("type")
                if isinstance(vtype, str) and vtype in NET_VIOLATIONS:
                    if isinstance(v.get("description"), str):
                        v["description"] = _ACTUAL.sub(")", v["description"])
                    v["items"] = _normalise_report_items(v["items"], "net", vtype)
                elif isinstance(vtype, str) and vtype in BRIDGE_VIOLATIONS:
                    v["items"] = _normalise_report_items(v["items"], "bridge", vtype)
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
    indented lines) sorted, and each block's "@(...)" item lines sorted; the items of
    NET_VIOLATIONS/BRIDGE_VIOLATIONS reduced only after validating coordinates and item text."""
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
            if vtype in NET_VIOLATIONS:
                head[0] = _ACTUAL.sub(")", head[0])
                items = _normalise_report_text_items(items, "net", vtype)
            elif vtype in BRIDGE_VIOLATIONS:
                items = _normalise_report_text_items(items, "bridge", vtype)
            items = sorted(items)
            blocks.append(tuple(head + items))
            i = j
        else:
            flush()
            out.append(lines[i])
            i += 1
    flush()
    return "\n".join(out)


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
