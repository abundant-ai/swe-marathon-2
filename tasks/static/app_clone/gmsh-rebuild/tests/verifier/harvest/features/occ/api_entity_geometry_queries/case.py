import gmsh, math
from _h import call, start
start()
m, o = gmsh.model, gmsh.model.occ
b = o.addBox(0, 0, 0, 1, 1, 1); s = o.addSphere(3, 0, 0, 0.5); t = o.addTorus(6, 0, 0, 1, 0.3)
cy = o.addCylinder(0, 3, 0, 0, 0, 1, 0.4); co = o.addCone(3, 3, 0, 0, 0, 1, 0.4, 0.1)
bs = o.addBSplineSurface([o.addPoint(i, 6 + j, 0.2 * i * j) for j in range(4) for i in range(4)], 4)
o.synchronize()
for d, tg in m.getEntities(2):
    call(f"type{tg}", m.getType, d, tg)
    lo, hi = m.getParametrizationBounds(d, tg)
    uv = [0.3 * lo[0] + 0.7 * hi[0], 0.6 * lo[1] + 0.4 * hi[1]]
    call(f"val{tg}", m.getValue, d, tg, uv)
    call(f"der{tg}", m.getDerivative, d, tg, uv)
    call(f"der2{tg}", m.getSecondDerivative, d, tg, uv)
    call(f"curv{tg}", m.getCurvature, d, tg, uv)
    call(f"pcurv{tg}", m.getPrincipalCurvatures, tg, uv)
    call(f"normal{tg}", m.getNormal, tg, uv)
    x = m.getValue(d, tg, uv)
    call(f"param{tg}", m.getParametrization, d, tg, list(x))
    call(f"closest{tg}", m.getClosestPoint, d, tg, [x[0] + 0.1, x[1] + 0.1, x[2] + 0.1])
    call(f"inside{tg}", m.isInside, d, tg, list(x))
    call(f"insideuv{tg}", m.isInside, d, tg, uv, True)
for d, tg in m.getEntities(1)[:20]:
    call(f"ctype{tg}", m.getType, d, tg)
    lo, hi = m.getParametrizationBounds(d, tg)
    u = [0.5 * (lo[0] + hi[0])]
    call(f"cval{tg}", m.getValue, d, tg, u)
    call(f"cder{tg}", m.getDerivative, d, tg, u)
    call(f"cder2{tg}", m.getSecondDerivative, d, tg, u)
    call(f"ccurv{tg}", m.getCurvature, d, tg, u)
    x = m.getValue(d, tg, u)
    call(f"cparam{tg}", m.getParametrization, d, tg, list(x))
    call(f"creparam{tg}", lambda: [m.reparametrizeOnSurface(d, tg, u, abs(f)) for f in m.getAdjacencies(d, tg)[0]])
for d, tg in m.getEntities(3):
    call(f"vinside{tg}", m.isInside, d, tg, [0.5, 0.5, 0.5, 3, 0, 0, 6, 0, 0.0])
    call(f"vclosest{tg}", m.getClosestPoint, d, tg, [10, 10, 10])
for d, tg in m.getEntities(0)[:5]:
    call(f"pval{tg}", m.getValue, d, tg, [])
    call(f"padj{tg}", m.getAdjacencies, d, tg)
gmsh.finalize()
