"""Shared helper for the harvest API scripts: call an API function, print a stable,
shape- and order-sensitive digest of the result (or the error), and keep going."""
import gmsh
import sys


def _is_seq(v):
    return isinstance(v, (list, tuple)) or (hasattr(v, "shape") and hasattr(v, "tolist"))


def _shape(v):
    if hasattr(v, "shape"):
        return tuple(int(d) for d in v.shape)
    if not isinstance(v, (list, tuple)):
        return ()
    if not v:
        return (0,)
    sub = [_shape(y) for y in v]
    if all(s == sub[0] for s in sub):
        return (len(v), *sub[0])
    return (len(v),)


def _fmt_leaf(v):
    if hasattr(v, "ndim") and v.ndim == 0:
        v = v.item()
    if isinstance(v, bool):
        return repr(v)
    if isinstance(v, float) or type(v).__name__.startswith("float"):
        fv = float(v)
        return f"{0.0 if abs(fv) < 1e-12 else fv:.10g}"
    if isinstance(v, int) or type(v).__name__.startswith(("int", "uint")):
        return repr(int(v))
    return repr(v)


def _snap_sum(val, abs_val):
    return 0.0 if abs(val) <= 1e-9 * max(1.0, abs_val) else val


def dig(x, depth=0):
    if hasattr(x, "ndim") and x.ndim == 0:   # numpy scalar
        x = x.item()
    if _is_seq(x):
        shp = _shape(x)
        seq = list(x.tolist()) if hasattr(x, "tolist") else list(x)
        if depth > 1 or len(seq) > 12:
            flat = []

            def walk(v):
                if _is_seq(v):
                    for y in (v.tolist() if hasattr(v, "tolist") else v):
                        walk(y)
                else:
                    if hasattr(v, "ndim") and v.ndim == 0:
                        v = v.item()
                    flat.append(v)

            walk(seq)
            nums = [
                float(v)
                for v in flat
                if (isinstance(v, (int, float)) or type(v).__name__.startswith(("int", "uint", "float")))
                and not isinstance(v, bool)
            ]
            s = sum(nums)
            a = sum(abs(v) for v in nums)
            s = _snap_sum(s, a)
            w1 = _snap_sum(
                sum(((i % 13) + 1) * v for i, v in enumerate(nums)),
                sum(((i % 13) + 1) * abs(v) for i, v in enumerate(nums)),
            )
            w2 = _snap_sum(
                sum((i + 1) * v for i, v in enumerate(nums)),
                sum((i + 1) * abs(v) for i, v in enumerate(nums)),
            )
            n = len(flat)
            if n <= 10:
                idxs = list(range(n))
            else:
                mid = n // 2
                idxs = sorted({0, 1, 2, 3, mid - 1, mid, n - 4, n - 3, n - 2, n - 1})
            sample = ", ".join(_fmt_leaf(flat[k]) for k in idxs)
            return (
                f"<shape={shp}, {n} leaves, sum={s:.10g}, abs={a:.10g}, "
                f"w1={w1:.10g}, w2={w2:.10g}, sample=[{sample}]>"
            )
        return "[" + ", ".join(dig(y, depth + 1) for y in seq) + "]"
    return _fmt_leaf(x)


def call(label, f, *a, **k):
    try:
        r = f(*a, **k)
        print(f"{label}: {dig(r)}", flush=True)
        return r
    except Exception as e:
        print(f"{label}: ERROR {str(e)[:200]}", flush=True)
        return None


def start(argv=None):
    gmsh.initialize(argv if argv is not None else sys.argv)
    gmsh.option.setNumber("General.Terminal", 1)
