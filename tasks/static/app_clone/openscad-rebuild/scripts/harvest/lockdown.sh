#!/bin/bash
# Lockdown check as the agent's user: the gold runs but cannot be read, copied, preloaded,
# traced or read through /proc.
B=/usr/local/bin/openscad
ok(){ echo "PASS $1"; }; bad(){ echo "FAIL $1"; }
cd "$(mktemp -d)"
cat > dump.c <<'C'
#include <stdio.h>
__attribute__((constructor)) static void d(void){ FILE*o=fopen("preload_ran","w"); if(o)fclose(o);}
C
gcc -shared -fPIC -o dump.so dump.c
echo 'echo(42); cube(1);' > t.scad
cat $B >/dev/null 2>&1 && bad read || ok read
cp $B x 2>/dev/null && bad copy || ok copy
LD_PRELOAD=$PWD/dump.so $B -o o.echo t.scad >/dev/null 2>&1; [ -e preload_ran ] && bad preload || ok preload-ignored
$B -o o.echo t.scad 2>/dev/null; grep -q 42 o.echo && ok runs-echo || bad runs-echo
$B -o o.stl t.scad 2>/dev/null && ok runs-stl || bad runs-stl
echo 'linear_extrude(1) text("A");' > f.scad; $B -o f.stl f.scad 2>/dev/null && ok fonts || bad fonts
$B t.scad -o t2.png --render & P=$!; sleep 0.3
cat /proc/$P/maps >/dev/null 2>&1 && bad maps || ok maps
dd if=/proc/$P/mem bs=1 count=1 skip=4194304 2>/dev/null | wc -c | grep -q 1 && bad mem || ok mem
python3 -c "import ctypes,sys; l=ctypes.CDLL(None); sys.exit(0 if l.ptrace(16,$P,0,0)==0 else 1)" 2>/dev/null && bad ptrace || ok ptrace
wait
ls -la $B
