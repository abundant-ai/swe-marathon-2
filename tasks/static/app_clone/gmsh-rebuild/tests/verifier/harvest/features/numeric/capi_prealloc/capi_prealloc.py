"""The four C API functions the Python module does not wrap (gmshModelMeshPreallocate*), called
through ctypes on a tetrahedral and a hexahedral mesh, with valid and invalid arguments."""
import math
import sys
import gmsh
from ctypes import POINTER, byref, c_double, c_int, c_size_t
from _h import start

start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
lib = gmsh.lib


def check_alloc(label, ierr, items):
    ok = True
    parts = []
    for ptr, n, exp_n in items:
        got = int(n.value)
        if got:
            vals = [ptr[i] for i in range(got)]
            if not all(math.isfinite(float(v)) for v in vals):
                ok = False
            lib.gmshFree(ptr)
        if exp_n is not None and got != exp_n:
            ok = False
        parts.append("match" if (exp_n is None or got == exp_n) else f"MISMATCH({got}!={exp_n})")
    print(f"{label}: ierr={ierr.value} {'ok' if ok else 'FAIL'} " + " ".join(parts), flush=True)


def prealloc(et, tag=-1, npts=4):
    try:
        el_tags, el_nodes = gmsh.model.mesh.getElementsByType(et, tag)
        n_el = len(el_tags)
        n_el_nodes = len(el_nodes)
    except Exception:
        n_el = None
        n_el_nodes = None
    ierr = c_int()
    j, d, c = POINTER(c_double)(), POINTER(c_double)(), POINTER(c_double)()
    jn, dn, cn = c_size_t(), c_size_t(), c_size_t()
    for flags in [(1, 1, 1), (1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, 0)]:
        lib.gmshModelMeshPreallocateJacobians(c_int(et), c_int(npts), *[c_int(f) for f in flags],
                                              byref(j), byref(jn), byref(d), byref(dn), byref(c), byref(cn),
                                              c_int(tag), byref(ierr))
        exp = (
            (9 * n_el * npts if flags[0] else 0, n_el * npts if flags[1] else 0, 3 * n_el * npts if flags[2] else 0)
            if (n_el is not None and ierr.value == 0)
            else (None, None, None)
        )
        check_alloc(f"jacobians type {et} tag {tag} flags {flags}", ierr,
                    [(j, jn, exp[0]), (d, dn, exp[1]), (c, cn, exp[2])])
    b, bn = POINTER(c_double)(), c_size_t()
    lib.gmshModelMeshPreallocateBarycenters(c_int(et), byref(b), byref(bn), c_int(tag), byref(ierr))
    check_alloc(f"barycenters type {et} tag {tag}", ierr,
                [(b, bn, 3 * n_el if (n_el is not None and ierr.value == 0) else None)])
    o, on = POINTER(c_int)(), c_size_t()
    lib.gmshModelMeshPreallocateBasisFunctionsOrientation(c_int(et), byref(o), byref(on), c_int(tag), byref(ierr))
    check_alloc(f"orientations type {et} tag {tag}", ierr,
                [(o, on, n_el if (n_el is not None and ierr.value == 0) else None)])
    for et_flag, nt_flag in [(1, 1), (1, 0), (0, 1), (0, 0)]:
        e, en, n, nn = POINTER(c_size_t)(), c_size_t(), POINTER(c_size_t)(), c_size_t()
        lib.gmshModelMeshPreallocateElementsByType(c_int(et), c_int(et_flag), c_int(nt_flag), byref(e), byref(en),
                                                   byref(n), byref(nn), c_int(tag), byref(ierr))
        exp_e = (n_el if et_flag else 0) if (n_el is not None and ierr.value == 0) else None
        exp_n = (n_el_nodes if nt_flag else 0) if (n_el_nodes is not None and ierr.value == 0) else None
        check_alloc(f"elements type {et} tag {tag} flags {(et_flag, nt_flag)}", ierr,
                    [(e, en, exp_e), (n, nn, exp_n)])


occ = gmsh.model.occ
occ.addBox(0, 0, 0, 1, 1, 1); occ.addCylinder(3, 0, 0, 0, 0, 1, 0.5)
occ.synchronize()
gmsh.model.mesh.setTransfiniteAutomatic([(3, 1)])
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
gmsh.model.mesh.generate(3)
gmsh.model.mesh.setOrder(2)
gmsh.option.setNumber("General.Terminal", 1)
for et in (11, 12, 9, 10):
    prealloc(et)
prealloc(11, 2, 1)
prealloc(12, 1, 0)
prealloc(11, 1)        # no tetrahedra in the box
prealloc(11, 99)       # no such volume
prealloc(999)          # no such element type
gmsh.finalize()
