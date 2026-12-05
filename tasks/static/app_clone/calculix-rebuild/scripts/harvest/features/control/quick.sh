#!/bin/bash
# quick.sh <case ids...>: run each case once on the gold (no coverage), print rc and output tail
G=$(cd "$(dirname "$0")" && pwd)
docker run --rm --cpus 1 --memory 1g -v $G:/g calculix-gold:2.24 bash -c '
cd /tmp; for id in '"$*"'; do
  line=$(grep "\"id\": \"$id\"" /g/cases.jsonl); rm -rf w; mkdir w; cd w
  python3 -c "
import json,sys,shutil,os,subprocess
c=json.loads(sys.argv[1])
for f in c[\"inputs\"]: shutil.copy(\"/g/\"+f, os.path.basename(f))
steps=c.get(\"steps\",[{\"job\":c[\"id\"]}])
for st in steps:
  if \"copy\" in st:
    s,t=st[\"copy\"]
    if os.path.exists(s): shutil.copy(s,t)
    continue
  p=subprocess.run([\"ccx\",\"-i\",st[\"job\"]],capture_output=True,timeout=300,env=dict(os.environ,OMP_NUM_THREADS=\"1\"))
  out=p.stdout.decode(errors=\"replace\")
  print(\"== \",st[\"job\"],\"rc\",p.returncode)
  L=[l for l in out.splitlines() if (\"ERROR\" in l or \"WARNING\" in l or \"rror\" in l)]
  print(\"\n\".join(L[:8])); print(\"\n\".join(out.splitlines()[-4:]))
" "$line"
  ls | head -20 | tr "\n" " "; echo; [ -n "$SHOW" ] && for f in *.dat; do head -c 3000 $f | tail -c 1500; done
  cd ..
done'
