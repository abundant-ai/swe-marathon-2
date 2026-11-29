"""Removes what legitimately differs between two runs of the same command: dates and times, the
run folder and HOME, and KiCad's warning about another instance's lock file."""

from __future__ import annotations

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
UUID = re.compile(
    r'\(uuid "?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"?\)'
)
# a folder a jobset run makes for itself, whatever its name (KiCad's are UUIDs)
TMP_JOB = re.compile(r"(<TMP>|/tmp)/[^/\s\"'<>]+")
LOCK_WARNING = re.compile(r"^.*Invalid lock file .*\n?", re.MULTILINE)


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
    return LOCK_WARNING.sub("", text)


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


def canonical_board(text: str) -> str:
    """A board file with its teardrop zones, which KiCad writes in a different order and with
    different priorities and ids on each run, sorted and without priority or id."""
    keep, drops, last = [], [], 0
    for a, b in _top_items(text):
        item = text[a:b]
        if item.startswith("(zone") and "(teardrop" in item:
            keep.append(text[last:a])
            drops.append(
                UUID.sub(
                    "(uuid <UUID>)", re.sub(r"\(priority \d+\)", "(priority <N>)", item)
                )
            )
            last = b
    if not drops:
        return text
    return "".join(keep) + text[last:] + "\n".join(sorted(drops))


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

    key = lambda v: json.dumps(v, sort_keys=True)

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
        out.extend(l for b in sorted(blocks) for l in b)
        blocks.clear()

    while i < len(lines):
        if lines[i].startswith("["):
            j = i + 1
            while j < len(lines) and lines[j].startswith((" ", "\t")):
                j += 1
            head = [l for l in lines[i:j] if not l.lstrip().startswith("@(")]
            items = [l for l in lines[i:j] if l.lstrip().startswith("@(")]
            if lines[i].startswith(tuple(f"[{t}]" for t in NET_VIOLATIONS)):
                head[0] = _ACTUAL.sub(")", head[0])
                items = ["    @ " + _net(l.split("): ", 1)[-1]) for l in items]
            elif lines[i].startswith(tuple(f"[{t}]" for t in BRIDGE_VIOLATIONS)):
                items = [l if "Mask" in l else "    @ <bridged item>" for l in items]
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
    random ids for items an upgrade adds (footprints, boards, schematics), the order of
    teardrop zones, and the order of DRC/ERC violations (the checks run in parallel)."""
    if rel.endswith((".kicad_mod", ".kicad_pcb", ".kicad_sch")):
        text = UUID.sub("(uuid <UUID>)", text)
        return canonical_board(text) if rel.endswith(".kicad_pcb") else text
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
