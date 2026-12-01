"""Shared helper for the harvest API scripts (numeric feature copy: numpy scalars printed as
numbers, near-zero values and cancelling sums printed as 0): call an API function, print a
stable digest of the result (or the error), and keep going."""
import gmsh, math, sys


def dig(x, depth=0):
    if hasattr(x, "ndim") and x.ndim == 0:   # numpy scalar
        x = x.item()
    if isinstance(x, (list, tuple)) or (hasattr(x, "shape") and hasattr(x, "tolist")):
        x = list(x.tolist()) if hasattr(x, "tolist") else list(x)
        if depth > 1 or len(x) > 12:
            flat = []
            def walk(v):
                if isinstance(v, (list, tuple)) or hasattr(v, "tolist"):
                    for y in (v.tolist() if hasattr(v, "tolist") else v):
                        walk(y)
                else:
                    flat.append(v)
            walk(x)
            nums = [float(v) for v in flat if isinstance(v, (int, float))]
            s, a = sum(nums), sum(abs(v) for v in nums)
            if abs(s) <= 1e-9 * max(1.0, a):   # cancellation noise
                s = 0.0
            return f"<{len(x)} items, {len(flat)} leaves, sum={s:.10g}, abs={a:.10g}>"
        return "[" + ", ".join(dig(y, depth + 1) for y in x) + "]"
    if isinstance(x, float) or type(x).__name__.startswith("float"):
        return f"{0.0 if abs(x) < 1e-12 else float(x):.10g}"
    if type(x).__name__.startswith(("int", "uint")):
        return repr(int(x))
    return repr(x)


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
