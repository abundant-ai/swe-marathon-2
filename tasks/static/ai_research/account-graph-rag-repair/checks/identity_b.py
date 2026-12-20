"""A second reading of RECORDS.md 2.2 and 2.4, written from the guide's text alone in a different
form from the reference service and the generator: customers are explicit sets of records, and each
step collects every decision on the customers it starts from before applying any of them.

customers(crm, merge_groups) -> list of frozensets of crm ids
"""

from __future__ import annotations

import re
import unicodedata

LEGAL = {"ltd", "limited", "plc", "llp", "inc", "llc", "gmbh"}


def name_form(text):
    t = unicodedata.normalize("NFKC", text or "").casefold().replace("&", " and ")
    words = re.sub(r"[^0-9a-z]+", " ", t).split()
    if len(words) > 1 and words[-1] in LEGAL:
        words.pop()
    return " ".join(words)


def number_form(text):
    t = "".join(ch for ch in (text or "") if ch not in " \t-./").upper()
    return t.zfill(8) if t.isdigit() and len(t) < 8 else t


def domain_form(text):
    t = (text or "").strip().lower()
    head, sep, rest = t.partition("://")
    if (
        sep
        and head
        and head[0].isalpha()
        and all(ch.isalnum() or ch in "+.-" for ch in head)
    ):
        t = rest
    for sep in "/?#":
        t = t.split(sep, 1)[0]
    host, colon, port = t.rpartition(":")
    if colon and port.isdigit() or (colon and not port):
        t = host
    while t.endswith("."):
        t = t[:-1]
    return t.removeprefix("www.")


def postcode_form(text):
    return "".join((text or "").split()).upper()


def _merge_where(parts, together):
    """Merge every set of parts that `together` (a list of sets of part indexes) puts in one."""
    owner = list(range(len(parts)))

    def top(i):
        while owner[i] != i:
            i = owner[i]
        return i

    for idxs in together:
        idxs = sorted(idxs)
        for j in idxs[1:]:
            a, b = top(idxs[0]), top(j)
            if a != b:
                owner[max(a, b)] = min(a, b)
    out = {}
    for i, p in enumerate(parts):
        out.setdefault(top(i), set()).update(p)
    return [frozenset(p) for p in out.values()]


def customers(crm, merge_groups):
    records = sorted(crm)
    number = {r: number_form(crm[r].get("reg_no")) for r in records}
    domain = {r: domain_form(crm[r].get("website")) for r in records}
    namepc = {
        r: (name_form(crm[r].get("name")), postcode_form(crm[r].get("postcode")))
        for r in records
    }
    parts = [frozenset([r]) for r in records]
    where = {r: i for i, r in enumerate(records)}

    # step 1: merges
    together = []
    for g in merge_groups:
        live = {where[r] for r in g if r in where}
        if len(live) > 1:
            together.append(live)
    parts = _merge_where(parts, together)

    # step 2: the same number
    by_number = {}
    for i, p in enumerate(parts):
        for r in p:
            if number[r]:
                by_number.setdefault(number[r], set()).add(i)
    parts = _merge_where(parts, list(by_number.values()))

    # step 3: web domains, every decision taken on the customers of step 2
    has_number = [any(number[r] for r in p) for p in parts]
    used_by = {}
    for i, p in enumerate(parts):
        if has_number[i]:
            for r in p:
                if domain[r]:
                    used_by.setdefault(domain[r], set()).add(i)
    together, left = [], []
    for i, p in enumerate(parts):
        if has_number[i]:
            continue
        targets = set()
        for r in p:
            if domain[r] and len(used_by.get(domain[r], ())) == 1:
                targets |= used_by[domain[r]]
        if len(targets) == 1:
            together.append({i} | targets)
        else:
            left.append(i)
    sharing = {}
    for i in left:
        for r in parts[i]:
            if domain[r] and domain[r] not in used_by:
                sharing.setdefault(domain[r], set()).add(i)
    together += list(sharing.values())
    parts = _merge_where(parts, together)

    # step 4: name and postcode, by linked groups, decided on the customers of step 3
    has_number = [any(number[r] for r in p) for p in parts]
    keyed = {}
    for i, p in enumerate(parts):
        for r in p:
            if namepc[r][1]:
                keyed.setdefault(namepc[r], set()).add(i)
    neighbours = {i: set() for i in range(len(parts))}
    for idxs in keyed.values():
        for i in idxs:
            if not has_number[i]:
                for j in idxs:
                    if j != i:
                        neighbours[i].add(j)
                        neighbours[j].add(i)
    seen, together = set(), []
    for i in range(len(parts)):
        if i in seen:
            continue
        comp, stack = set(), [i]
        while stack:
            x = stack.pop()
            if x not in comp:
                comp.add(x)
                stack.extend(neighbours[x])
        seen |= comp
        if len(comp) > 1 and sum(1 for x in comp if has_number[x]) <= 1:
            together.append(comp)
    return _merge_where(parts, together)


def partition(parts):
    return sorted(sorted(p) for p in parts)
