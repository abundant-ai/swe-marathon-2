#!/usr/bin/env python3
"""Generate the gold API server dispatch and the client signature table from gmshc.h.

  gen_rpc.py gmshc.h OUTDIR   ->  OUTDIR/dispatch.inc (C++), OUTDIR/gmsh_rpc_sigs.py

The Gmsh C API only uses a few parameter shapes (see gmshc.h): scalars, strings, (pointer, size)
input vectors, (pointer, sizes, count) vectors of vectors, and the matching output forms with
`**` / `***` pointers that the callee allocates. Each C parameter group becomes one "kind";
server and client walk the same kind list, so the wire format needs no per-function code on the
client side.
"""
import re, sys
from pathlib import Path

ELEM = {"int": ("i", "int"), "size_t": ("z", "size_t"), "double": ("d", "double")}
SKIP = {"gmshFree", "gmshMalloc"}            # handled locally by the client
UNSUPPORTED = {"gmshModelOccImportShapesNativePointer"}  # takes a raw OCC pointer


def parse(header):
    s = re.sub(r"/\*.*?\*/", "", Path(header).read_text(), flags=re.S)
    out, pos = [], 0
    while True:
        mm = re.compile(r"^GMSH_API\s", re.M).search(s, pos)
        if not mm:
            return out
        i = mm.start()
        j = s.find("(", i)
        head = s[i + len("GMSH_API"):j].split()
        name = head[-1].lstrip("*")
        rtype = " ".join(head[:-1]) + ("*" * head[-1].count("*"))
        depth, k = 0, j
        while True:
            if s[k] == "(":
                depth += 1
            elif s[k] == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        params, d, cur = [], 0, ""
        for ch in s[j + 1:k]:
            if ch == "," and d == 0:
                params.append(cur); cur = ""; continue
            d += ch == "("; d -= ch == ")"; cur += ch
        if cur.strip():
            params.append(cur)
        ps = []
        for p in params:
            p = " ".join(p.split())
            if "(*" in p:
                ps.append(("callback", re.search(r"\(\*\s*(\w+)\)", p).group(1)))
            else:
                m = re.match(r"(.*?)\s*(\w+)$", p)
                ps.append((m.group(1).replace(" *", "*").replace("* ", "*").replace("*", " *").strip(), m.group(2)))
        out.append((rtype.strip(), name, ps))
        pos = k


def norm(t):
    return " ".join(t.replace("*", " * ").split())


def kinds(name, ps):
    """C parameters -> list of (kind, elem, argname). Consumes paired size parameters."""
    ks, i = [], 0
    P = [(norm(t), n) for t, n in ps]

    def expect(off, t, n):
        if i + off >= len(P) or P[i + off] != (t, n):
            raise SystemExit(f"{name}: expected {t} {n} at {i + off}, got {P[i + off:i + off + 1]}")

    while i < len(P):
        t, n = P[i]
        if t == "callback":
            expect(1, "void *", n + "_data"); ks.append(("cb", "", n)); i += 2; continue
        if name == "gmshInitialize" and n == "argc":
            expect(1, "char * *", "argv"); ks.append(("argv", "", "argv")); i += 2; continue
        if n == "ierr" and t == "int *":
            ks.append(("ierr", "", n)); i += 1; continue
        m = re.fullmatch(r"(const )?(int|size_t|double)", t)
        if m:
            ks.append(("in", ELEM[m.group(2)][0], n)); i += 1; continue
        if t == "const char *":
            ks.append(("istr", "", n)); i += 1; continue
        m = re.fullmatch(r"const (int|size_t|double) \*", t)
        if m:
            expect(1, "const size_t", n + "_n"); ks.append(("ivec", ELEM[m.group(1)][0], n)); i += 2; continue
        if t == "const char * const *":
            expect(1, "const size_t", n + "_n"); ks.append(("ivstr", "", n)); i += 2; continue
        m = re.fullmatch(r"const (int|size_t|double) \* const \*", t)
        if m:
            expect(1, "const size_t *", n + "_n"); expect(2, "const size_t", n + "_nn")
            ks.append(("ivv", ELEM[m.group(1)][0], n)); i += 3; continue
        m = re.fullmatch(r"(int|size_t|double) \* \*", t)
        if m:
            expect(1, "size_t *", n + "_n"); ks.append(("ovec", ELEM[m.group(1)][0], n)); i += 2; continue
        if t == "char * *":
            ks.append(("ostr", "", n)); i += 1; continue
        if t == "char * * *":
            expect(1, "size_t *", n + "_n"); ks.append(("ovstr", "", n)); i += 2; continue
        m = re.fullmatch(r"(int|size_t|double) \* \* \*", t)
        if m:
            expect(1, "size_t * *", n + "_n"); expect(2, "size_t *", n + "_nn")
            ks.append(("ovv", ELEM[m.group(1)][0], n)); i += 3; continue
        m = re.fullmatch(r"(int|size_t|double) \*", t)
        if m:
            ks.append(("out", ELEM[m.group(1)][0], n)); i += 1; continue
        if t == "const void *":
            ks.append(("voidp", "", n)); i += 1; continue
        raise SystemExit(f"{name}: unknown parameter {t} {n}")
    return ks


CT = {"i": "int", "z": "size_t", "d": "double"}


def server_case(fid, rtype, name, ks):
    L = [f"  case {fid}: {{ // {name}"]
    call, post = [], []
    for j, (k, e, n) in enumerate(ks):
        v = f"a{j}"
        if k == "in":
            L.append(f"    {CT[e]} {v} = rd<{CT[e]}>();"); call.append(v)
        elif k == "istr":
            L.append(f"    std::string {v} = rd_str();"); call.append(f"{v}.c_str()")
        elif k == "ivec":
            L.append(f"    std::vector<{CT[e]}> {v} = rd_vec<{CT[e]}>();"); call += [f"{v}.data()", f"{v}.size()"]
        elif k == "ivstr":
            L.append(f"    std::vector<std::string> {v} = rd_vstr(); std::vector<const char *> {v}p = cstrs({v});")
            call += [f"{v}p.data()", f"{v}.size()"]
        elif k == "ivv":
            L.append(f"    std::vector<std::vector<{CT[e]}>> {v} = rd_vv<{CT[e]}>(); std::vector<const {CT[e]} *> {v}p; std::vector<size_t> {v}n;")
            L.append(f"    for(auto &x : {v}) {{ {v}p.push_back(x.data()); {v}n.push_back(x.size()); }}")
            call += [f"{v}p.data()", f"{v}n.data()", f"{v}.size()"]
        elif k == "argv":
            L.append(f"    std::vector<std::string> {v} = rd_vstr(); std::vector<char *> {v}p;")
            L.append(f"    for(auto &x : {v}) {v}p.push_back(const_cast<char *>(x.c_str())); {v}p.push_back(nullptr);")
            call += [f"(int){v}.size()", f"{v}p.data()"]
        elif k == "cb":
            call += ["&size_callback", "nullptr"]
        elif k == "voidp":
            call.append("nullptr")
        elif k == "ierr":
            call.append("&ierr")
        elif k == "out":
            L.append(f"    {CT[e]} {v} = 0;"); call.append(f"&{v}"); post.append(f"    wr<{CT[e]}>({v});")
        elif k == "ostr":
            L.append(f"    char *{v} = nullptr;"); call.append(f"&{v}")
            post.append(f"    wr_str({v}); gmshFree({v});")
        elif k == "ovstr":
            L.append(f"    char **{v} = nullptr; size_t {v}_n = 0;"); call += [f"&{v}", f"&{v}_n"]
            post.append(f"    wr<uint64_t>({v}_n); for(size_t q = 0; q < {v}_n; q++) {{ wr_str({v}[q]); gmshFree({v}[q]); }} gmshFree({v});")
        elif k == "ovec":
            L.append(f"    {CT[e]} *{v} = nullptr; size_t {v}_n = 0;"); call += [f"&{v}", f"&{v}_n"]
            post.append(f"    wr_arr({v}, {v}_n); gmshFree({v});")
        elif k == "ovv":
            L.append(f"    {CT[e]} **{v} = nullptr; size_t *{v}_n = nullptr; size_t {v}_nn = 0;")
            call += [f"&{v}", f"&{v}_n", f"&{v}_nn"]
            post.append(f"    wr<uint64_t>({v}_nn); for(size_t q = 0; q < {v}_nn; q++) {{ wr_arr({v}[q], {v}_n[q]); gmshFree({v}[q]); }} gmshFree({v}); gmshFree({v}_n);")
    L.append("    int ierr = 0;")
    ret = "" if rtype == "void" else f"{rtype} r = "
    L.append(f"    {ret}{name}({', '.join(call)});")
    L.append("    begin_reply(); wr<int>(ierr);")
    if rtype != "void":
        L.append(f"    wr<{rtype}>(r);")
    L += post
    L.append("    end_reply();")
    L.append("  } break;")
    return "\n".join(L)


def main():
    header, outdir = sys.argv[1], Path(sys.argv[2])
    outdir.mkdir(parents=True, exist_ok=True)
    fns = [f for f in parse(header) if f[1] not in SKIP]
    table, cases = {}, []
    for fid, (rtype, name, ps) in enumerate(fns):
        ks = kinds(name, ps)
        table[name] = (fid, {"void": "", "int": "i", "double": "d"}.get(rtype, "?"), [(k, e) for k, e, _ in ks])
        if name not in UNSUPPORTED:
            if rtype not in ("void", "int", "double"):
                raise SystemExit(f"{name}: return type {rtype}")
            cases.append(server_case(fid, rtype, name, ks))
    (outdir / "dispatch.inc").write_text("// generated by gen_rpc.py from gmshc.h\n" + "\n".join(cases) + "\n")
    with open(outdir / "gmsh_rpc_sigs.py", "w") as f:
        f.write("# generated by gen_rpc.py from gmshc.h: name -> (id, return kind, [(kind, elem)])\n")
        f.write(f"UNSUPPORTED = {sorted(UNSUPPORTED)!r}\nSIGS = {{\n")
        for n, v in table.items():
            f.write(f"  {n!r}: {v!r},\n")
        f.write("}\n")
    print(f"{len(fns)} functions, {len(cases)} served")


if __name__ == "__main__":
    main()
