"""Removes what legitimately differs between two runs of the same command: dates and times, the
durations and render progress KiCad reports, the run folder and HOME, and KiCad's warning about another instance's
lock file."""

from __future__ import annotations

import collections
import hashlib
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
PROGRESS = re.compile(r"^Rendering: \d+ %\n?", re.MULTILINE)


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
    text = PROGRESS.sub("", DURATION.sub(r"\1<DURATION> \2", text))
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
_PLACEHOLDER_ID = re.compile(r"<(?:ID\d*|DUP_ID:\d+)>")
_PLACEHOLDER_PRIORITY = re.compile(r"\(priority\s+<N>\)")


def _has_placeholder_token(text: str) -> bool:
    """True if `text` already contains literal verifier placeholder tokens inside an id
    field or teardrop priority (which must never be allowed to spoof masked output)."""
    if any(_PLACEHOLDER_ID.search(m.group(0)) for m in _ID_FIELD.finditer(text)):
        return True
    return bool(_PLACEHOLDER_PRIORITY.search(text))


def _count_own_uuids(text: str) -> collections.Counter[str]:
    """Count occurrences of each UUID across all `(uuid ...)` and `(tstamp ...)` fields."""
    counts: collections.Counter[str] = collections.Counter()
    for m in _OWN_ID_FIELD.finditer(text):
        for u in _ID.findall(m.group(0)):
            counts[u.lower()] += 1
    return counts


def number_ids(text: str) -> str:
    """Each distinct id (UUID) replaced by its order of first appearance, <ID0>, <ID1>...: ids
    may be new on each run, but an id used in several places (a group's members, a sheet path,
    a symbol instance) must still name the same item."""
    ids: dict[str, str] = {}

    def one(m):
        chunk = m.group(0).replace("<ID", "<RAW_ID")
        return _ID.sub(
            lambda i: ids.setdefault(i.group(0).lower(), f"<ID{len(ids)}>"), chunk
        )

    return _ID_FIELD.sub(one, text)


def _masked(item: str, uuid_counts: collections.Counter[str] | None = None) -> str:
    def one(m: re.Match[str]) -> str:
        chunk = m.group(0).replace("<ID", "<RAW_ID").replace("<DUP_ID", "<RAW_DUP_ID")
        if uuid_counts is not None and chunk.startswith(("(uuid", "(tstamp")):
            return _ID.sub(
                lambda i: (
                    "<ID>"
                    if uuid_counts.get(i.group(0).lower(), 1) <= 1
                    else f"<DUP_ID:{uuid_counts[i.group(0).lower()]}>"
                ),
                chunk,
            )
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


def _sorted_items(
    text: str, depth: int, uuid_counts: collections.Counter[str] | None = None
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
        return _masked(text, uuid_counts)
    kids = [text[a:b] for a, b in items]
    if depth == 1:
        # Footprints get their own items sorted first, so that what an id names does not
        # depend on their order.
        sorted_kids = []
        for k in kids:
            if k.startswith(_SORTED_CHILDREN):
                sk = _sorted_items(k, 2, uuid_counts)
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
            subs = [(r, k, is_sorted_child)] + (
                [
                    (r[a:b], r[a:b], False)
                    for a, b in (_strict_top_items(r, allow_head_atoms=True) or ())
                ]
                if is_sorted_child
                else []
            )
            for own, body, already_masked in subs:
                i = _own_id(own)
                if i:
                    masked_body = body if already_masked else _masked(body, uuid_counts)
                    names[i] = hashlib.sha1(masked_body.encode()).hexdigest()[:12]

        def members(m):
            ids = re.findall(r'"([^"]*)"', m.group(1))
            return (
                "(members "
                + " ".join(sorted(names.get(i.lower(), "?") for i in ids))
                + ")"
            )

        groups = [(i, r) for i, r in enumerate(raw) if r.startswith("(group")]
        for _ in range(len(groups) + 1):  # groups of groups, resolved until stable
            before = dict(names)
            for i, r in groups:
                kids[i] = _MEMBERS.sub(members, r)
                gid = _own_id(r)
                if gid:
                    digest = hashlib.sha1(
                        _masked(kids[i], uuid_counts).encode()
                    ).hexdigest()
                    names[gid] = digest[:12]
            if names == before:
                break
        kids = [
            re.sub(r"\(priority \d+\)", "(priority <N>)", k)
            if k.startswith("(zone") and "(teardrop" in k
            else k
            for k in kids
        ]
        kids = [
            k if r.startswith(_SORTED_CHILDREN) else _masked(k, uuid_counts)
            for r, k in zip(raw, kids)
        ]
    else:
        kids = [_masked(k, uuid_counts) for k in kids]
    return text[: items[0][0]] + "\n".join(sorted(kids)) + text[items[-1][1] :]


def canonical_board(text: str) -> str:
    """A board file as a set of items: KiCad's importers write a board's items (footprints,
    tracks, graphics, zones, groups) and the items of each footprint in a different order on
    each run, with new random ids, and KiCad gives teardrop zones different priorities on each
    run. So the items of the board and of each footprint are sorted and their ids masked; a
    group's members are compared as the items they name, and teardrop priorities are masked.
    Items still must match one for one, and each group must hold the same items. Malformed
    s-expressions are returned untouched so they never match a valid board."""
    if _has_placeholder_token(text):
        return "\0invalid-placeholder\n" + text
    out = _sorted_items(text, 1)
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


def _bridged(description: str) -> str:
    return description if "Mask" in description else "<bridged item>"


_NET = re.compile(r"\[[^\]]*\]")


def _net(description: str) -> str:
    m = _NET.search(description)
    return m.group(0) if m else description


def _sort_json_report(j):
    """DRC/ERC JSON with each violation's items and each list of violations sorted; the items
    of NET_VIOLATIONS reduced to their net."""
    import json

    def key(v):
        return json.dumps(v, sort_keys=True)

    def fix(lst):
        for v in lst:
            if isinstance(v, dict) and isinstance(v.get("items"), list):
                if v.get("type") in NET_VIOLATIONS:
                    if isinstance(v.get("description"), str):
                        v["description"] = _ACTUAL.sub(")", v["description"])
                    v["items"] = [
                        {"net": _net(str(i.get("description", "")))}
                        if isinstance(i, dict)
                        else i
                        for i in v["items"]
                    ]
                elif v.get("type") in BRIDGE_VIOLATIONS:
                    v["items"] = [
                        {"item": _bridged(str(i.get("description", "")))}
                        if isinstance(i, dict)
                        else i
                        for i in v["items"]
                    ]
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
    NET_VIOLATIONS reduced to their net."""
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
            if lines[i].startswith(tuple(f"[{t}]" for t in NET_VIOLATIONS)):
                head[0] = _ACTUAL.sub(")", head[0])
                items = ["    @ " + _net(line.split("): ", 1)[-1]) for line in items]
            elif lines[i].startswith(tuple(f"[{t}]" for t in BRIDGE_VIOLATIONS)):
                items = [
                    line if "Mask" in line else "    @ <bridged item>" for line in items
                ]
            items = sorted(items)
            blocks.append(tuple(head + items))
            i = j
        else:
            flush()
            out.append(lines[i])
            i += 1
    flush()
    return "\n".join(out)


def canonical(rel: str, text: str) -> str:
    """Per-format canonical form, after normalise(). KiCad writes these differently on each run:
    random ids (numbered by first appearance), the order of a board's items (canonical_board),
    and the order of DRC/ERC violations (the checks run in parallel)."""
    head = text.lstrip()[:16]
    if rel.endswith((".kicad_mod", ".kicad_pcb", ".kicad_sch")) or head.startswith(
        ("(kicad_pcb", "(kicad_sch", "(footprint", "(module")
    ):  # also a legacy .brd or .sch that `upgrade` rewrote in place
        return (
            canonical_board(text) if head.startswith("(kicad_pcb") else number_ids(text)
        )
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
