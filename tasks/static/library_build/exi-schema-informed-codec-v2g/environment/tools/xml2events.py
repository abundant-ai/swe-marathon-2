#!/usr/bin/env python3
"""Print the event list an XML document gives under an options file, one JSON array per line.

Usage: python3 /app/tools/xml2events.py OPTIONS.json IN.xml

Events: ["SD"], ["ED"], ["SE", uri, local, prefix], ["EE"], ["NS", uri, prefix, local_element_ns],
["AT", uri, local, prefix, value] (for xsi:type, a sixth item [uri, local] gives the resolved
type name), ["CH", text], ["CM", text], ["PI", target, data]. Line n (counting from 0) is event n.

Rules: the document starts with SD and ends with ED. Each element gives SE (uri, local name,
prefix); then, when prefixes are preserved, one NS per namespace declaration on that element in
document order; then its attributes as AT events in the order written, with xsi:type moved first
and xsi:nil second. Adjacent character data is merged into one CH. Comments and processing
instructions give CM and PI only when preserved; otherwise they are dropped and the text around
them merges. A fragment's input is wrapped in one element that yields no events of its own.
"""

import json
import sys
import xml.parsers.expat

XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


def xml_events(data, options):
    pres = options.get("preserve") or {}
    comments = bool(pres.get("comments"))
    pis = bool(pres.get("pis"))
    prefixes = bool(pres.get("prefixes"))
    fragment = bool(options.get("fragment"))
    parser = xml.parsers.expat.ParserCreate(namespace_separator="\x01")
    parser.namespace_prefixes = True
    parser.ordered_attributes = True
    parser.buffer_text = True
    events = [["SD"]]
    text = []
    scopes = [{"xml": "http://www.w3.org/XML/1998/namespace", "": ""}]
    pending_ns = []
    depth = [0]

    def flush():
        if text:
            s = "".join(text)
            text.clear()
            if fragment and depth[0] <= 1:
                if s.strip(" \t\r\n"):
                    raise ValueError("text outside the fragment's elements")
                return
            events.append(["CH", s])

    def split(name):
        parts = name.split("\x01")
        if len(parts) == 1:
            return "", parts[0], ""
        if len(parts) == 2:
            return parts[0], parts[1], ""
        return parts[0], parts[1], parts[2]

    def start_ns(prefix, uri):
        pending_ns.append((prefix or "", uri or ""))

    def start(name, attrs):
        flush()
        scope = dict(scopes[-1])
        for p, u in pending_ns:
            scope[p] = u
        scopes.append(scope)
        decls = list(pending_ns)
        pending_ns.clear()
        depth[0] += 1
        if fragment and depth[0] == 1:
            return
        uri, local, prefix = split(name)
        events.append(["SE", uri, local, prefix])
        if prefixes:
            for p, u in decls:
                events.append(["NS", u, p, p == prefix and u == uri])
        ats = []
        for i in range(0, len(attrs), 2):
            auri, alocal, aprefix = split(attrs[i])
            ats.append([auri, alocal, aprefix, attrs[i + 1]])
        first = [a for a in ats if (a[0], a[1]) == (XSI_NS, "type")]
        second = [a for a in ats if (a[0], a[1]) == (XSI_NS, "nil")]
        rest = [
            a for a in ats if (a[0], a[1]) not in ((XSI_NS, "type"), (XSI_NS, "nil"))
        ]
        for a in first:
            v = a[3].strip(" \t\r\n")
            if ":" in v:
                p, lname = v.split(":", 1)
            else:
                p, lname = "", v
            target = [scope.get(p, ""), lname] if p in scope else ["", v]
            events.append(["AT", a[0], a[1], a[2], a[3], target])
        for a in second + rest:
            events.append(["AT", a[0], a[1], a[2], a[3]])

    def end(name):
        flush()
        scopes.pop()
        depth[0] -= 1
        if fragment and depth[0] == 0:
            return
        events.append(["EE"])

    def chars(s):
        text.append(s)

    def comment(s):
        if comments:
            flush()
            events.append(["CM", s])

    def pi(target, data):
        if pis:
            flush()
            events.append(["PI", target, data])

    parser.StartNamespaceDeclHandler = start_ns
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.CommentHandler = comment
    parser.ProcessingInstructionHandler = pi
    parser.Parse(data, True)
    flush()
    events.append(["ED"])
    return events


def main(argv):
    if len(argv) != 3:
        sys.stderr.write("usage: xml2events.py OPTIONS.json IN.xml\n")
        return 2
    with open(argv[1], encoding="utf-8") as f:
        options = json.load(f)
    with open(argv[2], "rb") as f:
        data = f.read()
    for ev in xml_events(data, options):
        sys.stdout.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
