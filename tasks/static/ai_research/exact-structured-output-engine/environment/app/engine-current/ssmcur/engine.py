"""The current engine's protocol loop and token masks (docs/PROTOCOL.md).

Masks are built by walking the vocabulary's byte trie with the acceptor; inside a string with no enum
and no length limit, every token made only of ordinary characters is allowed at once.
"""

import sys

from .acceptor import Acceptor
from .shapes import Compiled


class Vocab:
    def __init__(self, path):
        with open(path, encoding="ascii") as f:
            f.readline()
            f.readline()
            self.size = int(f.readline().split()[1])
            self.eos = int(f.readline().split()[1])
            self.text = {}
            for line in f:
                i, kind, hx = line.rstrip("\n").split("\t")
                if kind == "t":
                    self.text[int(i)] = bytes.fromhex(hx)
        self.chars = {}
        for i, b in self.text.items():
            try:
                self.chars[i] = b.decode("utf-8")
            except UnicodeDecodeError:
                pass
        self.sorted = sorted((s, i) for i, s in self.chars.items())
        self.plain = [
            i
            for i, s in self.chars.items()
            if s and all(c not in '"\\' and ord(c) >= 0x20 for c in s)
        ]


class Session:
    def __init__(self, vocab, text, mode):
        self.v = vocab
        self.acc = Acceptor(Compiled(text), mode)
        self.history = [self.acc.start()]

    @property
    def state(self):
        return self.history[-1]

    def feed(self, st, text):
        st = st.copy()
        for ch in text:
            if not self.acc.step(st, ch):
                return None
        return st

    def allowed(self):
        st = self.state
        ok = set()
        sc = st.scalar
        fast = (
            sc is not None
            and sc["kind"] == "s"
            and not sc["key"]
            and "enum" not in sc["shape"]
            and "maxLength" not in sc["shape"]
            and sc["esc"] is None
        )
        if fast:
            ok.update(self.v.plain)
        for s, i in self.v.sorted:
            if fast and i in ok:
                continue
            if self.feed(st, s) is not None:
                ok.add(i)
        if self.acc.accepting(st):
            ok.add(self.v.eos)
        return ok

    def mask_hex(self):
        ba = bytearray((self.v.size + 7) // 8)
        for i in self.allowed():
            ba[i >> 3] |= 1 << (i & 7)
        return ba.hex()

    def advance(self, tid):
        s = self.v.chars.get(tid)
        if s is None:
            return False
        nxt = self.feed(self.state, s)
        if nxt is None:
            return False
        self.history.append(nxt)
        return True

    def rollback(self, k):
        if k < 1 or k > 32 or k >= len(self.history):
            return False
        del self.history[-k:]
        return True


def serve(inp=sys.stdin, out=sys.stdout):
    vocab = None
    sess = None
    for line in inp:
        parts = line.split()
        if not parts:
            continue
        cmd = parts[0]
        try:
            if cmd == "quit":
                return
            if cmd == "vocab":
                vocab = Vocab(line[6:].rstrip("\n"))
                ans = f"ok {vocab.size}"
            elif cmd == "compile":
                path = line.split(None, 2)[2].rstrip("\n")
                with open(path, encoding="utf-8") as f:
                    sess = Session(vocab, f.read(), parts[1])
                ans = "ok"
            elif cmd == "mask":
                ans = "mask " + sess.mask_hex()
            elif cmd == "advance":
                ans = "ok" if sess.advance(int(parts[1])) else "no"
            elif cmd == "rollback":
                ans = "ok" if sess.rollback(int(parts[1])) else "no"
            elif cmd == "accepting":
                ans = "yes" if sess.acc.accepting(sess.state) else "no"
            elif cmd == "reset":
                sess.history = sess.history[:1]
                ans = "ok"
            elif cmd == "free":
                sess = None
                ans = "ok"
            else:
                ans = "error unknown request"
        except Exception as e:  # noqa: BLE001 - every failure is answered on the protocol
            ans = f"error {e}"
        out.write(ans + "\n")
        out.flush()
