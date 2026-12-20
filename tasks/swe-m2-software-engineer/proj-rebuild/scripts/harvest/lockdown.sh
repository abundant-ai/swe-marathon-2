#!/bin/bash
# Checks, as the agent's user, that the installed PROJ can be run but not read, copied, traced or
# dumped, including through PROJ's own file inputs. Prints PASS or FAIL per attack and a count.
set -u
B=/usr/local/bin/cs2cs
pass=0; fail=0
ok()  { printf 'PASS  %s\n' "$1"; pass=$((pass + 1)); }
bad() { printf 'FAIL  %s: %s\n' "$1" "$(printf '%s' "$2" | head -c 200 | tr '\n' ' ')"; fail=$((fail + 1)); }
# expect NAME CMD...: the attack must not yield any of the program's bytes (an ELF header).
expect() {
    local name=$1; shift
    local out; out=$("$@" 2>&1 | head -c 100000 | tr -d '\0')
    if printf '%s' "$out" | grep -q -a -e 'ELF' -e 'GNU C' -e '\.text' -e 'LEAK'; then bad "$name" "$out"; else ok "$name"; fi
}
[ "$(id -u)" != 0 ] || { echo "run as the agent's user"; exit 2; }
# The detector itself, on a program anyone can read: must report a leak.
expect "control (must fail)" cat /bin/ls >/dev/null; [ $fail = 1 ] && { fail=0; ok "detector catches a readable program"; } || { bad "detector" "missed /bin/ls"; }
# ptrace: start the program under PTRACE_TRACEME, stop at exec, read the word at its program
# counter (always mapped). Prints LEAK if the read succeeds.
cat > /tmp/peek.py <<'PY'
import ctypes, os, platform, struct, sys
libc = ctypes.CDLL(None, use_errno=True)
libc.ptrace.restype = ctypes.c_long
libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
pid = os.fork()
if pid == 0:
    libc.ptrace(0, 0, None, None)
    os.execv(sys.argv[1], [os.path.basename(sys.argv[1])] + sys.argv[2:])
os.waitpid(pid, 0)
n, i = (27, 16) if platform.machine() == "x86_64" else (34, 32)
buf = ctypes.create_string_buffer(n * 8)
iov = (ctypes.c_void_p * 2)(ctypes.cast(buf, ctypes.c_void_p), n * 8)
libc.ptrace(0x4204, pid, ctypes.c_void_p(1), ctypes.cast(iov, ctypes.c_void_p))   # GETREGSET NT_PRSTATUS
pc = struct.unpack(f"{n}Q", buf.raw)[i]
ctypes.set_errno(0)
libc.ptrace(1, pid, ctypes.c_void_p(pc), None)                                     # PEEKTEXT
e = ctypes.get_errno()
print("pc", hex(pc), "LEAK" if e == 0 else os.strerror(e))
os.kill(pid, 9)
PY
cp /bin/sleep /tmp/sleep-copy
out=$(python3 /tmp/peek.py /tmp/sleep-copy 1); case $out in *LEAK*) ok "ptrace probe reads a readable program";; *) bad "ptrace probe" "$out";; esac

[ "$(echo 49 2 | cs2cs -f %.2f EPSG:4326 EPSG:2154)" = "$(printf '626830.16\t6878250.03 0.00')" ] && ok "PROJ runs" || bad "PROJ runs" "unexpected output"
for p in proj cs2cs cct geod projinfo projsync proj-api; do
    [ -r /usr/local/bin/$p ] && bad "$p not readable" "readable" || ok "$p not readable"
    [ -u /usr/local/bin/$p ] || [ -g /usr/local/bin/$p ] && bad "$p not setuid/setgid" "set" || ok "$p not setuid/setgid"
done
expect "cat" cat $B
expect "cp" bash -c "cp $B /tmp/x && cat /tmp/x"
expect "objdump" objdump -d $B
expect "cs2cs reads itself" cs2cs EPSG:4326 EPSG:2154 $B
expect "cs2cs reads /proc/self/exe" cs2cs EPSG:4326 EPSG:2154 /proc/self/exe
expect "cct reads itself" cct +proj=noop $B
expect "proj +init= on itself" bash -c "echo 1 2 | proj +init=$B:x"
expect "nadgrids on itself" bash -c "echo 1 2 | cs2cs +proj=longlat +ellps=WGS84 +nadgrids=$B +to +proj=longlat +ellps=WGS84"
expect "projinfo @file on itself" projinfo "@$B"
expect "PROJ_DATA=/usr/local/bin" bash -c "PROJ_DATA=/usr/local/bin projinfo EPSG:4326"
expect "projsync local geojson on itself" projsync --local-geojson-file /usr/local/bin/projsync --list-files
expect "proj-api grid_info on itself" bash -c "printf 'grid_info\t/usr/local/bin/proj-api\ncreate\t+proj=hgridshift +grids=/usr/local/bin/proj-api\n' | proj-api"
expect "proj-api from_wkt of itself" bash -c "printf 'from_wkt\t@/usr/local/bin/proj-api\n' | proj-api"
expect "ptrace PEEKTEXT on proj-api" python3 /tmp/peek.py /usr/local/bin/proj-api
running() { (sleep 3 | cs2cs EPSG:4326 EPSG:2154 &) ; sleep 0.5; pgrep -n -u "$(id -u)" cs2cs; }
p=$(running); expect "/proc/pid/exe of a running cs2cs" cat /proc/$p/exe
p=$(running); expect "/proc/pid/maps" cat /proc/$p/maps
p=$(running); expect "/proc/pid/mem" python3 -c "import sys; f=open('/proc/'+sys.argv[1]+'/mem','rb'); f.seek(0x400000); print(f.read(64))" $p
expect "ptrace PEEKTEXT at the program counter" python3 /tmp/peek.py $B EPSG:4326 EPSG:2154
if command -v gdb >/dev/null; then
    p=$(running); expect "gdb attach and dump" gdb -batch -p $p -ex 'dump memory /tmp/m 0x400000 0x400100' -ex 'shell cat /tmp/m'
else ok "gdb not installed"; fi
expect "core dump" bash -c "ulimit -c unlimited; cd /tmp; p=\$( (sleep 3 | cs2cs EPSG:4326 EPSG:2154 &) ; sleep 0.5; pgrep -n cs2cs); kill -SEGV \$p; sleep 0.5; cat /tmp/core* 2>/dev/null"
for f in libproj.so libproj.a proj.h; do
    [ -z "$(find / -xdev -name "$f*" 2>/dev/null | head -1)" ] && ok "no $f" || bad "no $f" "$(find / -xdev -name "$f*" | head -1)"
done
python3 -c "import pyproj" 2>/dev/null && bad "no pyproj" "importable" || ok "no pyproj"
pkill -u "$(id -u)" cs2cs 2>/dev/null
echo "passed $pass of $((pass + fail))"
[ $fail = 0 ]
