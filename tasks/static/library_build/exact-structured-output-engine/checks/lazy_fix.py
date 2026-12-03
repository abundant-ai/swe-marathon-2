"""Make the lazy fix of engine-current: the cheap patches a hurried engineer would make from the tickets.

usage: python3 -I checks/lazy_fix.py OUT_DIR

Patched: no leading whitespace; members in any order; every escape (with surrogate pairs); numbers with
-0, whole-valued integers, the 12/8 digit caps, exclusive bounds and multipleOf checked when the number
ends; patterns searched rather than anchored; the end of a top-level number checked against its limits.
Nothing else changes: no lookahead, so masks still allow dead ends, and the dialect gaps stay.
"""

import os
import shutil
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PATCHES = [
    (
        "acceptor.py",
        """        if st.lead and ch in " \\n":
            return True""",
        """        if st.lead and ch in " \\n":
            return False""",
    ),
    (
        "acceptor.py",
        """            if text in props:
                idx = props.index(text)
                if idx < f.next_prop:
                    return False
                f.next_prop = idx + 1
            elif""",
        """            if text in props:
                pass
            elif""",
    ),
    (
        "acceptor.py",
        """ESC = {'"': '"', "\\\\": "\\\\", "n": "\\n"}""",
        """ESC = {'"': '"', "\\\\": "\\\\", "n": "\\n", "/": "/", "b": "\\b", "f": "\\f", "r": "\\r", "t": "\\t"}""",
    ),
    (
        "acceptor.py",
        """        if sc["esc"] is not None:
            if ch in ESC:""",
        """        if sc["esc"] is not None and sc["esc"].startswith("u"):
            if ch not in "0123456789abcdefABCDEF":
                return False
            sc["esc"] += ch
            if len(sc["esc"]) == 5:
                cp = int(sc["esc"][1:], 16)
                sc["esc"] = None
                if 0xD800 <= cp <= 0xDBFF:
                    sc["hi"] = cp
                    return True
                if 0xDC00 <= cp <= 0xDFFF:
                    hi = sc.pop("hi", None)
                    if hi is None:
                        return False
                    cp = 0x10000 + ((hi - 0xD800) << 10) + (cp - 0xDC00)
                sc["text"] += chr(cp)
                return self.string_prefix_ok(sc)
            return True
        if sc["esc"] == "" and ch == "u":
            sc["esc"] = "u"
            return True
        if sc["esc"] is not None:
            if ch in ESC:""",
    ),
    (
        "acceptor.py",
        """            if cand == "-0":
                return False
            sc["text"] = cand""",
        """            ip = cand.lstrip("-").split(".")
            if len(ip[0]) > 12 or (len(ip) > 1 and len(ip[1]) > 8):
                return False
            sc["text"] = cand""",
    ),
    (
        "acceptor.py",
        """        if ch == "." and "." not in text and text not in ("-",):
            if "integer" in (sc["shape"].get("types") or ()):
                return False
            sc["text"] = text + ch""",
        """        if ch == "." and "." not in text and text not in ("-",):
            sc["text"] = text + ch""",
    ),
    (
        "acceptor.py",
        """    def number_ok(self, sc):
        sh = sc["shape"]
        v = float(sc["text"])""",
        """    def number_ok(self, sc):
        from fractions import Fraction
        sh = sc["shape"]
        v = Fraction(sc["text"])
        if "integer" in (sh.get("types") or ()) and v.denominator != 1:
            return False
        if "exclusiveMinimum" in sh and not v > Fraction(str(sh["exclusiveMinimum"])):
            return False
        if "exclusiveMaximum" in sh and not v < Fraction(str(sh["exclusiveMaximum"])):
            return False
        if "multipleOf" in sh and (v / Fraction(str(sh["multipleOf"]))).denominator != 1:
            return False""",
    ),
    (
        "acceptor.py",
        """        if "pattern" in sh and re.fullmatch(sh["pattern"], text) is None:""",
        """        if "pattern" in sh and re.search(sh["pattern"], text) is None:""",
    ),
    (
        "acceptor.py",
        """        return bool(
            not st.stack
            and sc is not None
            and sc["kind"] == "n"
            and not sc["text"].endswith(".")
            and sc["text"] != "-"
        )""",
        """        return bool(
            not st.stack
            and sc is not None
            and sc["kind"] == "n"
            and not sc["text"].endswith(".")
            and sc["text"] != "-"
            and self.number_ok(sc)
        )""",
    ),
    (
        "shapes.py",
        """    "maximum",
)""",
        """    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
)""",
    ),
]


def main():
    out = sys.argv[1]
    if os.path.exists(out):
        shutil.rmtree(out)
    shutil.copytree(os.path.join(TASK, "environment", "app", "engine-current"), out)
    for fn, a, b in PATCHES:
        p = os.path.join(out, "ssmcur", fn)
        with open(p) as f:
            s = f.read()
        if a not in s:
            raise SystemExit(f"patch does not apply in {fn}: {a[:60]}")
        s = s.replace(a, b)
        with open(p, "w") as f:
            f.write(s)
    print("lazy fix written to", out)


if __name__ == "__main__":
    main()
