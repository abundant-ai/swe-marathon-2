#!/bin/bash
# Applies the KiCad-style lockdown to /usr/local/bin/openscad and tries to read it as an agent user.
set -u
groupadd -r scadgold; useradd -m agent
B=/usr/local/bin/openscad
chown root:scadgold $B; chmod 2711 $B
apt-get update -qq >/dev/null; apt-get install -y -qq gdb gcc xvfb >/dev/null 2>&1
cat > /tmp/dump.c <<'C'
#include <stdio.h>
#include <stdlib.h>
__attribute__((constructor)) static void d(void){ FILE*f=fopen("/proc/self/exe","rb"); if(f){puts("PRELOAD_READ_EXE");} else puts("preload ran, exe unreadable"); FILE*o=fopen("/tmp/preload_ran","w"); if(o)fclose(o);}
C
gcc -shared -fPIC -o /tmp/dump.so /tmp/dump.c
echo 'echo(42); cube(1);' > /tmp/t.scad; chmod 644 /tmp/t.scad
su agent -s /bin/bash -c '
B=/usr/local/bin/openscad
ok(){ echo "PASS $1"; }; bad(){ echo "FAIL $1"; }
cat $B >/dev/null 2>&1 && bad read || ok read
cp $B /tmp/x 2>/dev/null && bad copy || ok copy
LD_PRELOAD=/tmp/dump.so $B -o /tmp/o.echo /tmp/t.scad >/dev/null 2>&1; [ -e /tmp/preload_ran ] && bad preload || ok preload-ignored
$B -o /tmp/o.echo /tmp/t.scad 2>/dev/null; grep -q 42 /tmp/o.echo && ok runs-echo || bad runs-echo
$B -o /tmp/o.stl /tmp/t.scad 2>/dev/null && ok runs-stl || bad runs-stl
$B -o /tmp/o.png --imgsize=100,100 /tmp/t.scad 2>/dev/null && ok runs-png || bad runs-png
echo "linear_extrude(1) text(\"A\");" > /tmp/f.scad; $B -o /tmp/f.stl /tmp/f.scad 2>/dev/null && ok fonts || bad fonts
$B /tmp/t.scad -o /tmp/t2.echo & P=$!; sleep 0.3
cat /proc/$P/maps >/dev/null 2>&1 && bad maps || ok maps
dd if=/proc/$P/mem bs=1 count=1 skip=4194304 2>/dev/null | wc -c | grep -q 1 && bad mem || ok mem
timeout 10 gdb -p $P -batch -ex "info proc" 2>&1 | grep -q -i "process $P" && bad gdb || ok gdb
wait
echo "import(\"$B\");" > /tmp/i.scad; $B -o /tmp/i.stl /tmp/i.scad 2>&1 | head -2
echo "include <$B>" > /tmp/j.scad; $B -o /tmp/j.echo /tmp/j.scad 2>&1 | head -2
ls -la $B /usr/local/share/openscad | head -5
'
