"""Shared helper for the harvest API scripts: call an API function, print a stable digest of
the result (or the error), and keep going."""
import gmsh, math, sys


def dig(x, depth=0):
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
            return f"<{len(x)} items, {len(flat)} leaves, sum={sum(nums):.10g}, abs={sum(abs(v) for v in nums):.10g}>"
        return "[" + ", ".join(dig(y, depth + 1) for y in x) + "]"
    if isinstance(x, float):
        return f"{x:.10g}"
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
