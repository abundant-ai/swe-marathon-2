#!/bin/bash
# Lockdown probe for both gold programs. Run as root: it installs the lockdown, then runs the
# checks as an unprivileged user (the agent's `dev`).
#   ccx: static, root:root 0711 (proj-rebuild's lockdown; no setgid, nothing else to protect)
#   cgx: dynamic (OpenGL), root:gold 2711 (kicad/openscad's setgid lockdown: secure-exec ignores
#        LD_PRELOAD, the process is not dumpable). Nothing on disk is readable by group gold, so
#        cgx's `sys` command (enabled by `allow_sys` in ~/.cgx) gains nothing from the egid.
set -u
groupadd -f gold; id dev >/dev/null 2>&1 || useradd -m dev
install -o root -g root -m 0711 /opt/calculix/bin/ccx /usr/local/bin/ccx
install -o root -g gold -m 2711 /opt/calculix/bin/cgx /usr/local/bin/cgx
chmod 0700 /src /opt/calculix          # sources and build tree are not part of the agent image
cp /src/CalculiX/ccx_2.24/test/beamp.inp /tmp/beamp.inp 2>/dev/null; chmod 644 /tmp/beamp.inp

su dev -s /bin/bash <<'AS_DEV'
ok(){ echo "PASS $1"; }; bad(){ echo "FAIL $1"; }
cd "$(mktemp -d)"; export DISPLAY=:1
cp /tmp/beamp.inp .
printf '#include <stdio.h>\n__attribute__((constructor)) static void d(void){FILE*o=fopen("preload_ran","w");if(o)fclose(o);}\n' > d.c
gcc -shared -fPIC -o d.so d.c
for B in /usr/local/bin/ccx /usr/local/bin/cgx; do n=$(basename $B)
  cat $B >/dev/null 2>&1 && bad $n-read || ok $n-read
  cp $B x 2>/dev/null && bad $n-copy || ok $n-copy
done
LD_PRELOAD=$PWD/d.so ccx -i beamp >/dev/null 2>&1; [ -e preload_ran ] && bad ccx-preload || ok ccx-preload-n/a-static
ccx -i beamp >/dev/null 2>&1 && grep -q "S T E P" beamp.dat && ok ccx-runs || bad ccx-runs
# *INCLUDE of the binary: must not be readable through the solver
printf '*INCLUDE,INPUT=/usr/local/bin/ccx\n' > inc.inp; ccx -i inc > inc.out 2>&1
grep -q ELF inc.out inc.dat 2>/dev/null && bad ccx-include-leak || ok ccx-include
rm -f preload_ran
printf 'asgn bg off\nquit\n' > q.fbd
LD_PRELOAD=$PWD/d.so cgx -bg q.fbd >/dev/null 2>&1; [ -e preload_ran ] && bad cgx-preload || ok cgx-preload-ignored
# cgx's sys with allow_sys: the shell inherits egid gold, which must not open the binary
printf 'allow_sys\n' > ~/.cgx
printf 'sys cat /usr/local/bin/cgx > leak.bin\nsys id > id.txt\nquit\n' > s.fbd
cgx -bg s.fbd >/dev/null 2>&1; [ -s leak.bin ] && bad cgx-sys-leak || ok cgx-sys-read
echo "  sys ran as: $(cat id.txt 2>/dev/null)"
printf 'read /usr/local/bin/cgx\nquit\n' > r.fbd; cgx -bg r.fbd > r.out 2>&1
grep -q ELF r.out && bad cgx-read-cmd-leak || ok cgx-read-cmd
# long-running cgx process: /proc and ptrace
( printf 'sys sleep 3\nquit\n' > w.fbd; cgx -bg w.fbd >/dev/null 2>&1 ) & sleep 0.5
P=$(pgrep -u dev -x cgx | head -1)
if [ -n "$P" ]; then
  cat /proc/$P/maps >/dev/null 2>&1 && bad cgx-maps || ok cgx-maps
  dd if=/proc/$P/mem bs=1 count=1 skip=4194304 2>/dev/null | wc -c | grep -q 1 && bad cgx-mem || ok cgx-mem
  python3 -c "import ctypes,sys; l=ctypes.CDLL(None); sys.exit(0 if l.ptrace(16,$P,0,0)==0 else 1)" 2>/dev/null && bad cgx-ptrace || ok cgx-ptrace
else echo "SKIP cgx-proc (process not found)"; fi
wait
rm -f ~/.cgx
AS_DEV
ls -la /usr/local/bin/ccx /usr/local/bin/cgx
