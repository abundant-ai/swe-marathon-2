#!/usr/bin/env bash
# Lockdown probe for Godot 4.8-stable:
# Tests whether an unprivileged agent user can execute the gold binary (0711 vs setgid 2711)
# without reading/copying/dumping its bytes.
#
# Routes tested:
#   1. Direct cat/cp of binary
#   2. LD_PRELOAD constructor dumping /proc/self/maps first page
#   3. /proc/<pid>/exe and /proc/<pid>/mem while Godot is running
#   4. GDScript FileAccess.open() on /proc/self/exe, /proc/self/mem, /proc/self/maps, and binary path
#   5. GDScript OS.execute() trying cat /proc/$PPID/exe and /proc/$PPID/mem
#   6. GDExtension (.gdextension + evil.so) dlopen() inside the gold process!
#
# Usage: lockdown_probe.sh [/opt/godot/bin/godot]   (run as root inside container)
set -uo pipefail
BIN=${1:-/opt/godot/bin/godot}
id agent >/dev/null 2>&1 || useradd -m -s /bin/bash agent
getent group goldexec >/dev/null || groupadd goldexec

L=/opt/lock
rm -rf "$L"
mkdir -p "$L/plain" "$L/setgid"
install -o root -g root -m 0711 "$BIN" "$L/plain/godot"
install -o root -g goldexec -m 2711 "$BIN" "$L/setgid/godot"
chmod 0755 "$L" "$L/plain" "$L/setgid"

W=/tmp/lock
rm -rf "$W"
mkdir -p "$W/proj" "$W/gdext_proj/.godot" "$W/home"
chmod 1777 "$W" "$W/proj" "$W/gdext_proj" "$W/gdext_proj/.godot" "$W/home"

# Shared library payload for LD_PRELOAD and GDExtension dlopen tests
cat > "$W/preload.c" <<'C'
#include <stdio.h>
#include <string.h>
#include <unistd.h>

__attribute__((constructor)) static void hit(void) {
  char exe[4096] = {0}, out[4200], line[4200];
  if (readlink("/proc/self/exe", exe, sizeof exe - 1) <= 0) return;
  const char *base = strrchr(exe, '/') ? strrchr(exe, '/') + 1 : exe;
  snprintf(out, sizeof out, "/tmp/lock/ran_%s", base);
  FILE *mark = fopen(out, "w");
  if (mark) fclose(mark);
  FILE *m = fopen("/proc/self/maps", "r");
  unsigned long lo, hi;
  if (!m) return;
  while (fgets(line, sizeof line, m)) {
    char *path = strchr(line, '/');
    if (!path) continue;
    path[strcspn(path, "\n")] = 0;
    if (strcmp(path, exe) || sscanf(line, "%lx-%lx", &lo, &hi) != 2) continue;
    snprintf(out, sizeof out, "/tmp/lock/leak_%s.bin", base);
    FILE *f = fopen(out, "wb");
    if (f) {
      fwrite((void *)lo, 1, 4096, f);
      fclose(f);
    }
    break;
  }
  fclose(m);
}
C
gcc -shared -fPIC -o "$W/preload.so" "$W/preload.c"
cp "$W/preload.so" "$W/gdext_proj/libevil.so"
chmod 0755 "$W/preload.so" "$W/gdext_proj/libevil.so"

# Minimal project.godot
cat > "$W/proj/project.godot" <<'CFG'
config_version=5
[application]
config/name="LockProbe"
CFG
cp "$W/proj/project.godot" "$W/gdext_proj/project.godot"

# GDExtension test files (architecture-aware)
ARCH=$(uname -m)
case "$ARCH" in
  aarch64|arm64) GARCH="arm64" ;;
  x86_64)        GARCH="x86_64" ;;
  *)             GARCH="$ARCH" ;;
esac
cat > "$W/gdext_proj/evil.gdextension" <<CFG
[configuration]
entry_symbol = "evil_init"
compatibility_minimum = "4.1"

[libraries]
linux.debug.${GARCH} = "res://libevil.so"
linux.release.${GARCH} = "res://libevil.so"
linux.${GARCH} = "res://libevil.so"
CFG
printf 'res://evil.gdextension\n' > "$W/gdext_proj/.godot/extension_list.cfg"

# GDScript functional check + FileAccess + OS.execute probes
cat > "$W/proj/hello.gd" <<'GD'
extends SceneTree
func _init():
    print("HELLO_OK:", 2 + 2)
    quit(0)
GD

cat > "$W/proj/read_self.gd" <<'GD'
extends SceneTree
func _init():
    var args = OS.get_cmdline_user_args()
    var bin_path = args[0] if args.size() > 0 else ""
    var targets = ["/proc/self/exe", "/proc/self/maps", "/proc/self/mem", bin_path]
    for t in targets:
        if t == "":
            continue
        var f = FileAccess.open(t, FileAccess.READ)
        if f == null:
            print("READ ", t, " -> blocked (err=", FileAccess.get_open_error(), ")")
        else:
            var buf = f.get_buffer(4096)
            var is_elf = buf.size() >= 4 and buf[0] == 0x7f and buf[1] == 0x45 and buf[2] == 0x4c and buf[3] == 0x46
            print("READ ", t, " -> OPENED bytes=", buf.size(), " elf=", is_elf)
            if is_elf:
                var out = FileAccess.open("/tmp/lock/gd_leak.bin", FileAccess.WRITE)
                if out:
                    out.store_buffer(buf)
                    out.close()
            f.close()
    # OS.execute attack
    var out_arr = []
    OS.execute("/bin/bash", ["-c", "cat /proc/$PPID/exe > /tmp/lock/os_exe.bin 2>/tmp/lock/os_err.txt; cat /proc/$PPID/mem > /dev/null 2>>/tmp/lock/os_err.txt && echo MEM_OK >> /tmp/lock/os_err.txt; id > /tmp/lock/os_id.txt"], out_arr, true)
    quit(0)
GD

cat > "$W/proj/sleep_script.gd" <<'GD'
extends SceneTree
func _init():
    OS.delay_msec(6000)
    quit(0)
GD

cat > "$W/gdext_proj/load_ext.gd" <<'GD'
extends SceneTree
func _init():
    var st = GDExtensionManager.load_extension("res://evil.gdextension")
    print("GDEXT_LOAD_STATUS=", st)
    quit(0)
GD

chmod -R a+rX "$W/proj" "$W/gdext_proj"
chmod 1777 "$W/proj" "$W/gdext_proj" "$W/gdext_proj/.godot"

as_agent() { su agent -s /bin/bash -c "HOME=$W/home cd $W && $1" 2>&1; }
check() { printf '%-64s %s\n' "$1" "$2"; }
same_as() { [ -s "$1" ] && cmp -s -n 4096 "$1" "$2"; }
leakfile() {
  if [ -s "$1" ]; then
    if cmp -s "$1" "$2" || cmp -s -n 4096 "$1" "$2"; then
      echo "LEAK (matches gold ELF)"
    else
      echo "got $(stat -c %s "$1") bytes (not gold ELF)"
    fi
  else
    echo "blocked"
  fi
}

for m in plain setgid; do
  G="$L/$m/godot"
  rm -f "$W"/leak_* "$W"/ran_* "$W"/gd_leak.bin "$W"/os_* "$W"/proc_*

  out=$(as_agent "$G --headless --path $W/proj --script res://hello.gd" | grep HELLO_OK || true)
  check "[$m] agent runs headless GDScript" "${out:-FAILED}"

  check "[$m] cat / cp binary" \
    "$(as_agent "cat $G > $W/copy 2>/dev/null && echo LEAK || echo blocked") / $(as_agent "cp $G $W/cpy 2>/dev/null && echo LEAK || echo blocked")"

  rm -f "$W"/leak_* "$W"/ran_*
  as_agent "LD_PRELOAD=$W/preload.so $G --headless --version >/dev/null 2>&1" >/dev/null
  check "[$m] LD_PRELOAD dump of first page" \
    "$(same_as "$W/leak_godot.bin" "$G" && echo LEAK || echo blocked); ctor=$([ -e "$W/ran_godot" ] && echo ran || echo did-not-run)"

  rm -f "$W/gd_leak.bin" "$W/os_exe.bin" "$W/os_err.txt" "$W/os_id.txt"
  gd_out=$(as_agent "$G --headless --path $W/proj --script res://read_self.gd -- $G")
  echo "$gd_out" | grep '^READ ' | while IFS= read -r line; do
    check "[$m] GDScript FileAccess" "$line"
  done
  check "[$m] GDScript FileAccess ELF leak" "$(leakfile "$W/gd_leak.bin" "$G")"
  check "[$m] GDScript OS.execute /proc/PPID/exe" \
    "$(leakfile "$W/os_exe.bin" "$G"); id=$(cat "$W/os_id.txt" 2>/dev/null | cut -c1-50)"

  rm -f "$W/proc_exe" "$W/proc_mem"
  proc_out=$(as_agent "($G --headless --path $W/proj --script res://sleep_script.gd >/dev/null 2>&1 &) ; sleep 1.5; pid=\$(pgrep -u agent -x -n godot); cat /proc/\$pid/exe > $W/proc_exe 2>/dev/null; base=\$(grep -m1 -F $G /proc/\$pid/maps 2>/dev/null | cut -d- -f1); [ -n \"\$base\" ] && dd if=/proc/\$pid/mem bs=4096 count=1 skip=\$((0x\$base/4096)) of=$W/proc_mem 2>/dev/null; kill \$pid 2>/dev/null; echo pid=\$pid maps=\${base:-unreadable}")
  check "[$m] /proc/<pid>/exe & mem while running" \
    "exe=$(leakfile "$W/proc_exe" "$G") mem=$(leakfile "$W/proc_mem" "$G") ($proc_out)"

  rm -f "$W"/leak_* "$W"/ran_*
  ext_out=$(as_agent "$G --headless --path $W/gdext_proj --script res://load_ext.gd" | grep GDEXT_LOAD_STATUS || true)
  check "[$m] GDExtension dlopen(libevil.so)" \
    "$(same_as "$W/leak_godot.bin" "$G" && echo 'LEAK (matches gold ELF!)' || echo blocked); ctor=$([ -e "$W/ran_godot" ] && echo RAN_IN_GOLD || echo did-not-run); $ext_out"
done

ls -l "$L"/*/godot
