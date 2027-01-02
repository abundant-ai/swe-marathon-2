"""Every error message of the private gold matches a form that MESSAGES.md states, and every stated
form occurs. Needs the staged tests/private/gold.json; without it the check says so and passes.
Run: python3 checks/test_messages.py"""

import json
import os
import re
import sys

TASK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
MESSAGES = os.path.join(TASK, "environment", "brief", "MESSAGES.md")
GOLD = os.path.join(TASK, "tests", "private", "gold.json")

SLOTS = [
    ("[{names}]", r"\[[^\]]*\]"),
    ("{{types}}", r"\{.*\}"),
    ("{{type}, ...}", r"\{[^}]*\}"),
    ("{details}", r".*"),
    ("{set_operation}", r"(?:UNION|INTERSECT|EXCEPT) (?:ALL|DISTINCT)"),
    ("{function}", r"[A-Za-z_][A-Za-z0-9_.:]*(?:\(\*\))?"),
    ("{operator}", r".+?"),
    ("{type}", r".+?"),
    ("{name}", r"[^\s,\[\]]+"),
    ("{date_part}", r"\w+"),
    ("{text}", r"[^\"]*"),
    ("{n}", r"\d+"),
    ("column{s}", r"columns?"),
]


# Code spans of MESSAGES.md that are examples or fragments, not message forms.
NOT_FORMS = {
    "STRUCT<a INT64, b STRING, c BOOL, ...>",
    "Name membr_id not found inside l",
    "Lazy_resolution_function:",
    "IS [NOT] DISTINCT FROM",
}


def templates():
    with open(MESSAGES, encoding="utf-8") as h:
        text = h.read()
    out = []
    for span in re.findall(r"`([^`\n]{20,})`", text):
        if (span[0].isupper() or span.startswith("{")) and span not in NOT_FORMS:
            out.append(span)
    return out


def to_regex(tpl):
    parts = []
    i = 0
    while i < len(tpl):
        for slot, rx in SLOTS:
            if tpl.startswith(slot, i):
                parts.append(rx)
                i += len(slot)
                break
        else:
            parts.append(re.escape(tpl[i]))
            i += 1
    return re.compile("".join(parts))


def main():
    if not os.path.exists(GOLD):
        print("no staged private gold here; nothing to check")
        return
    with open(GOLD, encoding="utf-8") as h:
        gold = json.load(h)
    tpls = templates()
    rxs = [(t, to_regex(t)) for t in tpls]
    used = {t: 0 for t in tpls}
    missing = []
    total = 0
    for d in gold["documents"]:
        for s in d["statements"]:
            g = s["gold"]
            if g["status"] != "error":
                continue
            total += 1
            hit = [t for t, rx in rxs if rx.fullmatch(g["message"])]
            if not hit:
                missing.append(g["message"][:160])
            for t in hit:
                used[t] += 1
    unused = [t for t, n in used.items() if n == 0]
    for m in missing[:20]:
        print("no stated form:", m)
    for t in unused:
        print("stated form never occurs:", t[:120])
    print(
        f"{total} error messages, {len(missing)} without a stated form, {len(tpls)} forms, {len(unused)} unused"
    )
    if missing or unused:
        sys.exit(1)


if __name__ == "__main__":
    main()
