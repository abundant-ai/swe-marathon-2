import json,os,sys
S=os.environ['SHARED']  # folder holding shared/base_ccx_summary.json
b={f['filename']:f for f in json.load(open(S+'/shared/base_ccx_summary.json'))['files']}
m={f['filename']:f for f in json.load(open(sys.argv[1]))['files']}
rows=[]
for k,f in m.items():
    d=f['line_covered']-b.get(k,{'line_covered':0})['line_covered']
    rows.append((d,k,b.get(k,{}).get('line_covered',0),f['line_covered'],f['line_total']))
rows.sort(reverse=True)
tot=sum(r[0] for r in rows); print('gain',tot)
for r in rows[:int(sys.argv[2]) if len(sys.argv)>2 else 40]: print('%5d %-28s %5d -> %5d / %5d'%r)
