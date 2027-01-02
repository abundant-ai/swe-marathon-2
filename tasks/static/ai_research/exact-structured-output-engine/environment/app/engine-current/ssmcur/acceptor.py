"""Byte acceptor for the current engine: a JSON reader that follows the schema as it goes.

The schema is flattened into a "shape" per value: its type(s), enum, string limits and pattern, number
limits, object properties and array items. Bytes are accepted while they fit the shape at the current
position; values are checked against their limits when they end.
"""

import re

from .shapes import shape_of


class Frame:
    __slots__ = ("count", "key", "keys", "kind", "next_prop", "phase", "shape")

    def __init__(self, kind, shape):
        self.kind = kind
        self.shape = shape
        self.keys = []
        self.next_prop = 0
        self.count = 0
        self.key = None
        self.phase = "start"

    def copy(self):
        f = Frame(self.kind, self.shape)
        f.keys = list(self.keys)
        f.next_prop = self.next_prop
        f.count = self.count
        f.key = self.key
        f.phase = self.phase
        return f


class State:
    """The reader's state: a stack of frames and the scalar being written."""

    __slots__ = ("done", "lead", "scalar", "shape", "space", "stack")

    def __init__(self, shape):
        self.stack = []
        self.scalar = None
        self.shape = shape
        self.done = False
        self.lead = True
        self.space = 0

    def copy(self):
        s = State(self.shape)
        s.stack = [f.copy() for f in self.stack]
        s.scalar = None if self.scalar is None else dict(self.scalar)
        s.done = self.done
        s.lead = self.lead
        s.space = self.space
        return s


ESC = {'"': '"', "\\": "\\", "n": "\n"}


class Acceptor:
    def __init__(self, compiled, mode):
        self.c = compiled
        self.ws = mode != "compact"

    def start(self):
        return State(self.c.root)

    # -- the shape expected at the current position
    def value_shape(self, st):
        if not st.stack:
            return st.shape
        f = st.stack[-1]
        sh = f.shape
        if f.kind == "o":
            props = sh.get("properties", {})
            if f.key in props:
                return shape_of(self.c, props[f.key])
            ap = sh.get("additionalProperties", True)
            return shape_of(self.c, ap)
        pre = sh.get("prefixItems", [])
        if f.count < len(pre):
            return shape_of(self.c, pre[f.count])
        return shape_of(self.c, sh.get("items", True))

    def step(self, st, ch):
        """Feed one character (a str of length 1, or a raw byte above 0x7f as chr(byte)); False if refused."""
        if st.done:
            return False
        if st.scalar is not None:
            return self.step_scalar(st, ch)
        if st.lead and ch in " \n":
            return True
        if not st.stack:
            st.lead = False
            return self.begin_value(st, ch)
        f = st.stack[-1]
        if self.ws and st.space:
            if ch != " ":
                return False
            st.space = 0
            return True
        if f.kind == "o":
            return self.step_object(st, f, ch)
        return self.step_array(st, f, ch)

    def begin_value(self, st, ch):
        sh = self.value_shape(st)
        types = sh.get("types")
        if ch == "{" and (types is None or "object" in types):
            st.stack.append(Frame("o", sh))
            return True
        if ch == "[" and (types is None or "array" in types):
            st.stack.append(Frame("a", sh))
            return True
        if ch == '"' and (types is None or "string" in types):
            st.scalar = {
                "kind": "s",
                "text": "",
                "esc": None,
                "shape": sh,
                "key": False,
            }
            return True
        if (
            (ch == "-" or ch.isdigit())
            and ch in "-0123456789"
            and (types is None or "number" in types or "integer" in types)
        ):
            st.scalar = {"kind": "n", "text": ch, "shape": sh}
            return True
        for word in ("true", "false", "null"):
            want = "boolean" if word != "null" else "null"
            if ch == word[0] and (types is None or want in types):
                st.scalar = {"kind": "l", "text": ch, "word": word, "shape": sh}
                return True
        return False

    def step_object(self, st, f, ch):
        sh = f.shape
        props = list(sh.get("properties", {}))
        if f.phase in ("start", "comma"):
            if ch == "}" and f.phase == "start":
                return self.close(st, f)
            if ch == '"':
                st.scalar = {
                    "kind": "s",
                    "text": "",
                    "esc": None,
                    "shape": {},
                    "key": True,
                }
                return True
            return False
        if f.phase == "colon":
            if ch == ":":
                f.phase = "value"
                if self.ws:
                    st.space = 1
                return True
            return False
        if f.phase == "value":
            return self.begin_value(st, ch)
        if f.phase == "after":
            if ch == ",":
                f.phase = "comma"
                if self.ws:
                    st.space = 1
                return True
            if ch == "}":
                return self.close(st, f)
            return False
        del props
        return False

    def step_array(self, st, f, ch):
        sh = f.shape
        if f.phase in ("start", "comma"):
            if ch == "]" and f.phase == "start":
                return self.close(st, f)
            mx = sh.get("maxItems")
            if mx is not None and f.count >= mx:
                return False
            if f.count >= len(sh.get("prefixItems", [])) and sh.get("items") is False:
                return False
            return self.begin_value(st, ch)
        if f.phase == "after":
            if ch == ",":
                f.phase = "comma"
                if self.ws:
                    st.space = 1
                return True
            if ch == "]":
                return self.close(st, f)
        return False

    def close(self, st, f):
        sh = f.shape
        if f.kind == "o":
            for r in sh.get("required", []):
                if r not in f.keys:
                    return False
        else:
            if f.count < sh.get("minItems", 0):
                return False
        st.stack.pop()
        self.value_done(st)
        return True

    def value_done(self, st):
        if not st.stack:
            st.done = True
            return
        f = st.stack[-1]
        f.phase = "after"
        if f.kind == "a":
            f.count += 1

    # -- scalars
    def step_scalar(self, st, ch):
        sc = st.scalar
        k = sc["kind"]
        if k == "s":
            return self.step_string(st, sc, ch)
        if k == "n":
            return self.step_number(st, sc, ch)
        word = sc["word"]
        nxt = sc["text"] + ch
        if not word.startswith(nxt):
            return False
        sc["text"] = nxt
        if nxt == word:
            sh = sc["shape"]
            val = {"true": True, "false": False, "null": None}[word]
            if "enum" in sh and not any(v is val for v in sh["enum"]):
                return False
            st.scalar = None
            self.value_done(st)
        return True

    def step_string(self, st, sc, ch):
        if sc["esc"] is not None:
            if ch in ESC:
                sc["text"] += ESC[ch]
                sc["esc"] = None
                return self.string_prefix_ok(sc)
            return False
        if ch == "\\":
            sc["esc"] = ""
            return True
        if ch == '"':
            return self.end_string(st, sc)
        if ord(ch) < 0x20:
            return False
        sc["text"] += ch
        return self.string_prefix_ok(sc)

    def string_prefix_ok(self, sc):
        text = sc["text"]
        if sc["key"]:
            return True
        sh = sc["shape"]
        if "enum" in sh and not any(
            isinstance(v, str) and v.startswith(text) for v in sh["enum"]
        ):
            return False
        mx = sh.get("maxLength")
        return not (mx is not None and utf16_len(text) > mx)

    def end_string(self, st, sc):
        text = sc["text"]
        if sc["key"]:
            f = st.stack[-1]
            props = list(f.shape.get("properties", {}))
            if text in f.keys:
                return False
            if text in props:
                idx = props.index(text)
                if idx < f.next_prop:
                    return False
                f.next_prop = idx + 1
            elif f.shape.get("additionalProperties", True) is False:
                return False
            f.keys.append(text)
            f.key = text
            f.phase = "colon"
            st.scalar = None
            return True
        sh = sc["shape"]
        if "enum" in sh and text not in [v for v in sh["enum"] if isinstance(v, str)]:
            return False
        if utf16_len(text) < sh.get("minLength", 0):
            return False
        if "pattern" in sh and re.fullmatch(sh["pattern"], text) is None:
            return False
        st.scalar = None
        self.value_done(st)
        return True

    def step_number(self, st, sc, ch):
        text = sc["text"]
        if ch.isdigit() and ch in "0123456789":
            cand = text + ch
            if re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]*)?", cand) is None:
                return False
            if cand == "-0":
                return False
            sc["text"] = cand
            return True
        if ch == "." and "." not in text and text not in ("-",):
            if "integer" in (sc["shape"].get("types") or ()):
                return False
            sc["text"] = text + ch
            return True
        if text.endswith(".") or text == "-":
            return False
        if not self.number_ok(sc):
            return False
        st.scalar = None
        self.value_done(st)
        if not st.stack:
            return False
        return self.step(st, ch)

    def number_ok(self, sc):
        sh = sc["shape"]
        v = float(sc["text"])
        if "minimum" in sh and v < sh["minimum"]:
            return False
        if "maximum" in sh and v > sh["maximum"]:
            return False
        return not (
            "enum" in sh
            and not any(
                isinstance(e, (int, float)) and not isinstance(e, bool) and e == v
                for e in sh["enum"]
            )
        )

    def accepting(self, st):
        if st.done:
            return True
        sc = st.scalar
        return bool(
            not st.stack
            and sc is not None
            and sc["kind"] == "n"
            and not sc["text"].endswith(".")
            and sc["text"] != "-"
        )


def utf16_len(text):
    return sum(2 if ord(c) > 0xFFFF else 1 for c in text)
