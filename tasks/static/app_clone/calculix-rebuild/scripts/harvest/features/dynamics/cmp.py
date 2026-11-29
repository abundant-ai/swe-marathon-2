import json,os,sys
S=os.path.join(os.environ['SHARED'], 'shared')  # base coverage trace
b={f['filename']:f for f in json.load(open(S+'/base_ccx_summary.json'))['files']}
m=json.load(open('cov_merged_summary.json')); mf={f['filename']:f for f in m['files']}
T=sys.argv[1:] or ['complexfreq.c','arpackcs.c','steadystate.c','mafillsmcsas.f','cyclicsymmetrymodels.f','dyna.c','expand.c','arpackbu.c','linstatic.c','arpack.c','greens.f','substructuregenerates.f','substructurematrixoutputs.f','matrixassembles.f','retainednodaldofss.f','modaldampings.f','modaldynamics.f','steadystatedynamicss.f','complexfrequencys.f','dynamics.f','frequencys.f','basemotions.f','dampings.f','selectcyclicsymmetrymodess.f','readforce.f','forcesolve.f','matrixstorage.c','mafillcorio.f','coriolissolve.f','writeevcscomplex.f','calcmac.f','writemaccs.f']
tb=tm=tt=0
for n in T:
    x=b.get(n,{'line_covered':0,'line_total':0}); y=mf.get(n)
    if not y: print(n,'missing'); continue
    tb+=x['line_covered']; tm+=y['line_covered']; tt+=y['line_total']
    print(f"{n:32s} {x['line_covered']:5d} -> {y['line_covered']:5d} / {y['line_total']}")
print('targets', tb,'->',tm,'/',tt, ' merged total', m['line_covered'],'/',m['line_total'], m['line_percent'])
