"""Stand-in for the gold libgmsh.so in the stock gmsh.py.

The gold Gmsh API runs in a separate locked process (gmsh-api-server); this module gives
gmsh.py a `lib` object whose attributes behave like the C API functions it calls through
ctypes. Arguments are read from the ctypes objects gmsh.py passes, sent to the server, and the
results are written back into the `byref` outputs, with arrays this module allocates (released
by `lib.gmshFree`). gmsh.py itself is unchanged apart from loading this instead of the library.

Known differences from loading the library in process: Gmsh's own terminal output is flushed at
the end of each call (so its interleaving with Python's print may differ), and
gmsh.model.occ.importShapesNativePointer is not available.
"""
import atexit, ctypes, os, struct, subprocess, sys
from ctypes import (POINTER, addressof, c_char, c_char_p, c_double, c_int, c_size_t, c_void_p,
                    cast, memmove, sizeof)

from gmsh_rpc_sigs import SIGS, UNSUPPORTED

SERVER = os.environ.get("GMSH_GOLD_API_SERVER", "/opt/gold/bin/gmsh-api-server")
CT = {"i": c_int, "z": c_size_t, "d": c_double}
FMT = {"i": "<i", "z": "<Q", "d": "<d"}
_keep = {}   # address -> ctypes objects backing arrays handed to gmsh.py
_size_cb = [None]   # the callback given to setSizeCallback; the server calls it during meshing


class _Conn:
    def __init__(self):
        self.p = None
        self.cwd = None

    def start(self):
        rq_r, rq_w = os.pipe()
        rs_r, rs_w = os.pipe()
        self.p = subprocess.Popen([SERVER, str(rq_r), str(rs_w)], pass_fds=(rq_r, rs_w),
                                  stdin=subprocess.DEVNULL)
        os.close(rq_r); os.close(rs_w)
        self.w = os.fdopen(rq_w, "wb", buffering=1 << 16)
        self.r = os.fdopen(rs_r, "rb", buffering=1 << 16)

    def read(self, n):
        b = self.r.read(n) if n else b""
        if len(b) != n:   # the server exited (e.g. Exit in a .geo): exit like the library would
            rc = self.p.wait()
            sys.stdout.flush(); sys.stderr.flush()
            os._exit(rc if rc >= 0 else 128 - rc)
        return b

    def sync_cwd(self):
        d = os.getcwd()
        if d != self.cwd:
            b = d.encode()
            self.w.write(struct.pack("<IQ", 0xFFFFFFFF, len(b)) + b); self.w.flush()
            self.read(1); self.read(4)
            self.cwd = d


_c = _Conn()


@atexit.register
def _stop():
    if _c.p and _c.p.poll() is None:
        try:
            _c.w.close()
        except OSError:
            pass
        try:
            _c.p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            _c.p.kill()


def _addr(p):
    """Address of the data behind a ctypes array / pointer / numpy ctypes helper."""
    if p is None:
        return 0
    if hasattr(p, "data") and isinstance(getattr(p, "data"), int):   # numpy .ctypes
        return p.data
    if isinstance(p, ctypes.Array):
        return addressof(p)
    return cast(p, c_void_p).value or 0


def _raw(p, n, e):
    return ctypes.string_at(_addr(p), n * sizeof(CT[e])) if n else b""


def _val(x):
    return x.value if hasattr(x, "value") else x


def _bstr(s):
    s = _val(s)
    return b"" if s is None else (s if isinstance(s, bytes) else str(s).encode())


def _pack_str(b):
    return struct.pack("<Q", len(b)) + b


def _set_ptr(ptr_obj, target):
    """Make the ctypes pointer object ptr_obj point at target (kept alive until gmshFree)."""
    a = addressof(target)
    _keep[a] = target
    memmove(addressof(ptr_obj), ctypes.byref(c_void_p(a)), sizeof(c_void_p))


def _arr(e, data, n):
    a = (CT[e] * max(n, 1))()
    if n:
        memmove(a, data, len(data))
    return a


class _Fn:
    def __init__(self, name):
        self.name = name
        self.id, self.rkind, self.kinds = SIGS[name]
        self.restype = None
        self.argtypes = None

    def __call__(self, *args):
        if self.name in UNSUPPORTED:
            raise Exception(f"{self.name} is not available through the gold API server")
        if _c.p is None:
            _c.start()
        _c.sync_cwd()
        out, i, outs = [struct.pack("<I", self.id)], 0, []
        for k, e in self.kinds:
            if k == "in":
                out.append(struct.pack(FMT[e], int(_val(args[i])) if e != "d" else float(_val(args[i])))); i += 1
            elif k == "istr":
                out.append(_pack_str(_bstr(args[i]))); i += 1
            elif k == "ivec":
                n = int(_val(args[i + 1])); out.append(struct.pack("<Q", n) + _raw(args[i], n, e)); i += 2
            elif k == "ivstr":
                n = int(_val(args[i + 1]))
                out.append(struct.pack("<Q", n) + b"".join(_pack_str(_bstr(args[i][j])) for j in range(n))); i += 2
            elif k == "ivv":
                arrays, sizes, nn = args[i], args[i + 1], int(_val(args[i + 2]))
                part = [struct.pack("<Q", nn)]
                for j in range(nn):
                    n = int(sizes[j]); part.append(struct.pack("<Q", n) + _raw(arrays[j], n, e))
                out.append(b"".join(part)); i += 3
            elif k == "argv":
                n = int(_val(args[i]))
                out.append(struct.pack("<Q", n) + b"".join(_pack_str(_bstr(args[i + 1][j])) for j in range(n))); i += 2
            elif k == "cb":
                _size_cb[0] = args[i]; i += 2
            elif k == "voidp":
                i += 1
            else:   # outputs and ierr: byref objects
                if k in ("ovec", "ovstr"):
                    outs.append((k, e, args[i]._obj, args[i + 1]._obj)); i += 2
                elif k == "ovv":
                    outs.append((k, e, args[i]._obj, args[i + 1]._obj, args[i + 2]._obj)); i += 3
                else:
                    outs.append((k, e, args[i]._obj)); i += 1
        _c.w.write(b"".join(out)); _c.w.flush()
        rd = _c.read
        while rd(1) == b"\x01":   # size callback from the server
            dim, tag, x, y, z, lc = struct.unpack("<iidddd", rd(40))
            cb = _size_cb[0]
            v = cb(dim, tag, x, y, z, lc, None) if cb is not None else lc
            _c.w.write(struct.pack("<d", float(v))); _c.w.flush()
        ierr = struct.unpack("<i", rd(4))[0]
        ret = None
        if self.rkind:
            ret = struct.unpack(FMT[self.rkind], rd(8 if self.rkind == "d" else 4))[0]
        for o in outs:
            k, e = o[0], o[1]
            if k == "ierr":
                o[2].value = ierr
            elif k == "out":
                o[2].value = struct.unpack(FMT[e], rd(sizeof(CT[e])))[0]
            elif k == "ostr":
                n = struct.unpack("<Q", rd(8))[0]
                buf = ctypes.create_string_buffer(rd(n), n + 1)
                _set_ptr(o[2], buf)
            elif k == "ovec":
                n = struct.unpack("<Q", rd(8))[0]
                _set_ptr(o[2], _arr(e, rd(n * sizeof(CT[e])), n)); o[3].value = n
            elif k == "ovstr":
                n = struct.unpack("<Q", rd(8))[0]
                ptrs = (c_void_p * max(n, 1))()
                for j in range(n):
                    m = struct.unpack("<Q", rd(8))[0]
                    buf = ctypes.create_string_buffer(rd(m), m + 1)
                    _keep[addressof(buf)] = buf; ptrs[j] = addressof(buf)
                _set_ptr(o[2], ptrs); o[3].value = n
            elif k == "ovv":
                nn = struct.unpack("<Q", rd(8))[0]
                ptrs = (c_void_p * max(nn, 1))(); sizes = (c_size_t * max(nn, 1))()
                for j in range(nn):
                    n = struct.unpack("<Q", rd(8))[0]
                    a = _arr(e, rd(n * sizeof(CT[e])), n)
                    _keep[addressof(a)] = a; ptrs[j] = addressof(a); sizes[j] = n
                _set_ptr(o[2], ptrs); _set_ptr(o[3], sizes); o[4].value = nn
        return ret


def _free(p):
    _keep.pop(_addr(p), None)


class _Lib:
    def __init__(self):
        self.gmshFree = _free
        self.gmshMalloc = lambda n: ctypes.cast(ctypes.create_string_buffer(int(_val(n))), c_void_p)

    def __getattr__(self, name):
        if name not in SIGS:
            raise AttributeError(name)
        f = _Fn(name)
        setattr(self, name, f)
        return f


lib = _Lib()
