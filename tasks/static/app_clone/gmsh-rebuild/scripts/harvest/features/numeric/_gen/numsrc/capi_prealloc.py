"""The four C API functions the Python module does not wrap (gmshModelMeshPreallocate*), called
through ctypes on a tetrahedral and a hexahedral mesh, with valid and invalid arguments."""
import sys, gmsh
from ctypes import POINTER, byref, c_double, c_int, c_size_t
from _h import start

start(sys.argv[:1])
lib = gmsh.lib


def show(label, ierr, *arrays):
    out = []
    for ptr, n in arrays:
        vals = [ptr[i] for i in range(n.value)]
        out.append(f"n={n.value} sum={sum(vals):.10g}")
        if n.value:
            lib.gmshFree(ptr)
    print(f"{label}: ierr={ierr.value} " + " | ".join(out), flush=True)


def prealloc(et, tag=-1, npts=4):
    ierr = c_int()
    j, d, c = POINTER(c_double)(), POINTER(c_double)(), POINTER(c_double)()
    jn, dn, cn = c_size_t(), c_size_t(), c_size_t()
    for flags in [(1, 1, 1), (1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, 0)]:
        lib.gmshModelMeshPreallocateJacobians(c_int(et), c_int(npts), *[c_int(f) for f in flags],
                                              byref(j), byref(jn), byref(d), byref(dn), byref(c), byref(cn),
                                              c_int(tag), byref(ierr))
        show(f"jacobians type {et} tag {tag} flags {flags}", ierr, (j, jn), (d, dn), (c, cn))
    b, bn = POINTER(c_double)(), c_size_t()
    lib.gmshModelMeshPreallocateBarycenters(c_int(et), byref(b), byref(bn), c_int(tag), byref(ierr))
    show(f"barycenters type {et} tag {tag}", ierr, (b, bn))
    o, on = POINTER(c_int)(), c_size_t()
    lib.gmshModelMeshPreallocateBasisFunctionsOrientation(c_int(et), byref(o), byref(on), c_int(tag), byref(ierr))
    show(f"orientations type {et} tag {tag}", ierr, (o, on))
    for et_flag, nt_flag in [(1, 1), (1, 0), (0, 1), (0, 0)]:
        e, en, n, nn = POINTER(c_size_t)(), c_size_t(), POINTER(c_size_t)(), c_size_t()
        lib.gmshModelMeshPreallocateElementsByType(c_int(et), c_int(et_flag), c_int(nt_flag), byref(e), byref(en),
                                                   byref(n), byref(nn), c_int(tag), byref(ierr))
        show(f"elements type {et} tag {tag} flags {(et_flag, nt_flag)}", ierr, (e, en), (n, nn))


occ = gmsh.model.occ
occ.addBox(0, 0, 0, 1, 1, 1); occ.addCylinder(3, 0, 0, 0, 0, 1, 0.5)
occ.synchronize()
gmsh.model.mesh.setTransfiniteAutomatic([(3, 1)])
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.4)
gmsh.model.mesh.generate(3)
gmsh.model.mesh.setOrder(2)
for et in (11, 12, 9, 10):
    prealloc(et)
prealloc(11, 2, 1)
prealloc(12, 1, 0)
prealloc(11, 1)        # no tetrahedra in the box
prealloc(11, 99)       # no such volume
prealloc(999)          # no such element type
gmsh.finalize()
