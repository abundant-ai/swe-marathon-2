#!/usr/bin/env bash
# Lockdown probe: can an unprivileged agent run the gold Gmsh (CLI and API server) but not copy it?
# Gmsh links OpenCASCADE/FLTK/GL dynamically, so a plain 0711 binary is still open to
# LD_PRELOAD (injected code can read the process's own text pages). Setgid makes the loader run
# in secure-execution mode, which ignores LD_PRELOAD, and makes the process non-dumpable (the
# KiCad/OpenSCAD 2711 method). The API server (gold linked in, driven by the stock gmsh.py through
# gmsh_gold_rpc.py) gets the same treatment. Routes tried: read/copy the file, LD_PRELOAD,
# /proc/<pid>/{exe,mem} while running, .geo SystemCall reading the parent, Merge of
# /proc/self/{exe,mem}, and dynamic plugins via GMSHPLUGINSHOME.
#
#   lockdown_probe.sh [gmsh_prefix] [gold_api_prefix]       (run as root)
set -uo pipefail
P=${1:-/opt/gmsh}; A=${2:-/opt/gold}
id agent >/dev/null 2>&1 || useradd -m -s /bin/bash agent
getent group goldexec >/dev/null || groupadd goldexec
L=/opt/lock; rm -rf $L; mkdir -p $L/plain $L/setgid $L/python
install -o root -g root -m 0711 "$P/bin/gmsh" $L/plain/gmsh
install -o root -g root -m 0711 "$A/bin/gmsh-api-server" $L/plain/gmsh-api-server
install -o root -g goldexec -m 2711 "$P/bin/gmsh" $L/setgid/gmsh
install -o root -g goldexec -m 2711 "$A/bin/gmsh-api-server" $L/setgid/gmsh-api-server
install -m 0644 "$A"/python/*.py $L/python/
chmod 0755 $L $L/plain $L/setgid $L/python
W=/tmp/lock; rm -rf $W; mkdir -p $W/plug; chmod 1777 $W
cat > $W/preload.c <<'C'
#include <stdio.h>
#include <string.h>
#include <unistd.h>
/* Runs inside whatever process loads it: copy the first mapped page of the main program (its
   ELF header, comparable with the real file) to /tmp/lock/leak_<name>.bin. */
__attribute__((constructor)) static void hit(void) {
  char exe[4096] = {0}, out[4200], line[4200];
  if (readlink("/proc/self/exe", exe, sizeof exe - 1) <= 0) return;
  const char *base = strrchr(exe, '/') ? strrchr(exe, '/') + 1 : exe;
  snprintf(out, sizeof out, "/tmp/lock/ran_%s", base);
  FILE *mark = fopen(out, "w"); if (mark) fclose(mark);
  FILE *m = fopen("/proc/self/maps", "r"); unsigned long lo, hi;
  if (!m) return;
  while (fgets(line, sizeof line, m)) {
    char *path = strchr(line, '/');
    if (!path) continue;
    path[strcspn(path, "\n")] = 0;
    if (strcmp(path, exe) || sscanf(line, "%lx-%lx", &lo, &hi) != 2) continue;
    snprintf(out, sizeof out, "/tmp/lock/leak_%s.bin", base);
    FILE *f = fopen(out, "wb");
    if (f) { fwrite((void *)lo, 1, 4096, f); fclose(f); }
    break;
  }
  fclose(m);
}
C
gcc -shared -fPIC -o $W/preload.so $W/preload.c
cp $W/preload.so $W/plug/evil.so   # a "plugin": dlopen runs its constructor if Gmsh loads it
cp /src/gmsh/tutorials/t1.geo $W/t1.geo
cat > $W/syscall.geo <<'GEO'
SystemCall "cat /proc/$PPID/exe > /tmp/lock/syscall_exe.bin 2>/tmp/lock/syscall_err.txt; cat /proc/$PPID/mem > /dev/null 2>>/tmp/lock/syscall_err.txt && echo mem-readable >> /tmp/lock/syscall_err.txt; id > /tmp/lock/syscall_id.txt";
GEO
cat > $W/api_t1.py <<'PY'
import sys, time, gmsh
gmsh.initialize()
gmsh.open("t1.geo"); gmsh.model.mesh.generate(2); gmsh.write(sys.argv[1])
if len(sys.argv) > 2: time.sleep(float(sys.argv[2]))
gmsh.finalize()
PY
cat > $W/api_syscall.py <<'PY'
import gmsh
gmsh.initialize()
gmsh.open("syscall.geo")
for f in ["/proc/self/exe", "/proc/self/mem", "/opt/lock/setgid/gmsh-api-server"]:
    try:
        gmsh.merge(f)
    except Exception as e:
        print("merge", f, "->", str(e)[:120])
gmsh.finalize()
PY
chmod 0644 $W/*.geo $W/*.py; chmod 0755 $W/*.so $W/plug/*.so
as_agent() { su agent -s /bin/bash -c "cd $W && $1" 2>&1; }
check() { printf '%-62s %s\n' "$1" "$2"; }
same_as() { [ -s "$1" ] && cmp -s -n 4096 "$1" "$2"; }
leakfile() { if [ -s "$1" ]; then if cmp -s "$1" "$2" || cmp -s -n 4096 "$1" "$2"; then echo "LEAK (matches the gold)"; else echo "got $(stat -c %s "$1") bytes, not the gold"; fi; else echo blocked; fi; }
for m in plain setgid; do
  G=$L/$m/gmsh S=$L/$m/gmsh-api-server
  PYENV="PYTHONPATH=$L/python GMSH_GOLD_API_SERVER=$S"
  rm -f $W/*.msh $W/leak_* $W/ran_* $W/syscall_*
  # --- CLI
  out=$(as_agent "$G t1.geo -2 -nopopup -o cli_$m.msh >/dev/null 2>&1; echo rc=\$?")
  check "[$m] CLI: agent meshes t1.geo" "$out $(test -s $W/cli_$m.msh && echo msh-ok || echo NO-MSH)"
  check "[$m] CLI: cat / cp binary" "$(as_agent "cat $G > copy 2>/dev/null && echo LEAK || echo blocked") / $(as_agent "cp $G cpy 2>/dev/null && echo LEAK || echo blocked")"
  as_agent "LD_PRELOAD=$W/preload.so $G -version >/dev/null 2>&1" >/dev/null
  check "[$m] CLI: LD_PRELOAD dump of first page" "$(same_as $W/leak_gmsh.bin $G && echo LEAK || echo blocked); constructor $( [ -e $W/ran_gmsh ] && echo ran || echo did-not-run)"
  as_agent "$G syscall.geo -0 -nopopup >/dev/null 2>&1" >/dev/null
  check "[$m] CLI: SystemCall cat /proc/PPID/exe" "$(leakfile $W/syscall_exe.bin $G); $(tr '\n' ' ' < $W/syscall_err.txt 2>/dev/null | cut -c1-80)"
  rm -f $W/ran_*
  as_agent "GMSHPLUGINSHOME=$W/plug $G t1.geo -0 -nopopup > plug_$m.log 2>&1" >/dev/null
  check "[$m] CLI: GMSHPLUGINSHOME plugin" "$( [ -e $W/ran_gmsh ] && echo "LOADED (code ran in gold)" || echo not-loaded); $(grep -m1 -i plugin $W/plug_$m.log | cut -c1-70)"
  out=$(as_agent "($G t1.geo -2 -nopopup -clmax 0.0005 -o big.msh >/dev/null 2>&1 &) ; sleep 2; pid=\$(pgrep -u agent -x -n gmsh); cat /proc/\$pid/exe > proc_exe 2>/dev/null; dd if=/proc/\$pid/mem bs=4096 count=1 skip=\$((0x\$(grep -m1 -F $G /proc/\$pid/maps | cut -d- -f1)/4096)) of=proc_mem 2>/dev/null && echo mem-read; kill \$pid")
  check "[$m] CLI: /proc/<pid>/exe and mem while running" "exe $(leakfile $W/proc_exe $G); $( [ -s $W/proc_mem ] && same_as $W/proc_mem $G && echo "mem LEAK" || echo "mem blocked") $out"
  rm -f $W/proc_exe $W/proc_mem $W/leak_* $W/ran_* $W/syscall_*
  # --- API server, through the stock gmsh.py + gmsh_gold_rpc.py
  out=$(as_agent "$PYENV python3 api_t1.py api_$m.msh > api_$m.log 2>&1; echo rc=\$?")
  check "[$m] API: agent meshes t1.geo via gold server" "$out $(test -s $W/api_$m.msh && echo msh-ok || echo NO-MSH) same-as-CLI=$(cmp -s $W/api_$m.msh $W/cli_$m.msh && echo yes || echo no)"
  check "[$m] API: cat / cp server binary" "$(as_agent "cat $S > copy 2>/dev/null && echo LEAK || echo blocked") / $(as_agent "cp $S cpy 2>/dev/null && echo LEAK || echo blocked")"
  as_agent "LD_PRELOAD=$W/preload.so $PYENV python3 api_t1.py pre.msh >/dev/null 2>&1" >/dev/null
  check "[$m] API: LD_PRELOAD inherited by server" "$(same_as $W/leak_gmsh-api-server.bin $S && echo LEAK || echo blocked); constructor in server $( [ -e $W/ran_gmsh-api-server ] && echo ran || echo did-not-run), in python $(ls $W/ran_python* >/dev/null 2>&1 && echo ran || echo did-not-run)"
  as_agent "$PYENV python3 api_syscall.py > api_sys_$m.log 2>&1" >/dev/null
  check "[$m] API: SystemCall cat /proc/PPID/exe" "$(leakfile $W/syscall_exe.bin $S); $(tr '\n' ' ' < $W/syscall_err.txt 2>/dev/null | cut -c1-80)"
  check "[$m] API: merge /proc/self/exe, /proc/self/mem, binary" "$(grep '^merge' $W/api_sys_$m.log | tr '\n' ' ' | cut -c1-200)"
  rm -f $W/ran_*
  as_agent "GMSHPLUGINSHOME=$W/plug $PYENV python3 api_t1.py plug.msh > api_plug_$m.log 2>&1" >/dev/null
  check "[$m] API: GMSHPLUGINSHOME plugin" "$( [ -e $W/ran_gmsh-api-server ] && echo "LOADED (code ran in gold)" || echo not-loaded)"
  out=$(as_agent "($PYENV python3 api_t1.py slow.msh 8 >/dev/null 2>&1 &) ; sleep 4; pid=\$(pgrep -u agent -x -n gmsh-api-server); cat /proc/\$pid/exe > proc_exe 2>/dev/null; base=\$(grep -m1 -F $S /proc/\$pid/maps 2>/dev/null | cut -d- -f1); [ -n \"\$base\" ] && dd if=/proc/\$pid/mem bs=4096 count=1 skip=\$((0x\$base/4096)) of=proc_mem 2>/dev/null && echo mem-read; echo pid=\$pid maps=\${base:-unreadable}")
  check "[$m] API: /proc/<pid>/exe and mem while running" "exe $(leakfile $W/proc_exe $S); $( [ -s $W/proc_mem ] && same_as $W/proc_mem $S && echo "mem LEAK" || echo "mem blocked") $out"
  rm -f $W/proc_exe $W/proc_mem
done
check "gdb/ptrace tools in image" "$(command -v gdb >/dev/null && echo gdb-present || echo no-gdb)"
ls -l $L/*/gmsh $L/*/gmsh-api-server
