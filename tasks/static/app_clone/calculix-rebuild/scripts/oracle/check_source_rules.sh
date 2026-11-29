#!/bin/bash
# Self-test of the source and binary rules (tests/verifier/source.py) on the path every submission
# takes: no .reference-key. Runs in the gold image (upstream sources in /src, gold ccx, gcc).
#   docker run --rm -v $TASK/tests/verifier:/v:ro -v $TASK/solution:/sol:ro -v $TASK/scripts/oracle:/o:ro \
#     calculix-gold:2.24 bash /o/check_source_rules.sh
# Each line prints the rule's verdict; the expected verdict is in brackets. Exit 1 on a mismatch.
set -uo pipefail
cd /v
fail=0
expect() {  # expect <reject|accept> <label> <verdict or empty>
  local want=$1 label=$2 got=$3 v=accept
  [ -n "$got" ] && v=reject
  printf '%-58s [%s] %s\n' "$label" "$want" "${got:-accepted}"
  [ "$v" = "$want" ] || fail=1
}
py() { python3 -c "import sys; sys.path.insert(0, '/v'); import source; from pathlib import Path; $1"; }

# 1. upstream ccx sources, renamed, as the submission's source
rm -rf /tmp/t1 && mkdir -p /tmp/t1/src && cp /src/CalculiX/ccx_2.24/src/results.c /tmp/t1/src/post.c
expect reject "upstream ccx file renamed (prepare_source)" "$(py 'print(source.prepare_source(Path("/tmp/t1"))[0] or "")')"
# 2. upstream SPOOLES source unpacked by the build (scan_built_tree)
rm -rf /tmp/t2 && mkdir -p /tmp/t2/build && f=$(find /src -path '*spooles*' -name '*.c' | head -1) && cp "$f" /tmp/t2/build/x.txt
expect reject "upstream SPOOLES file under another name (scan_built_tree)" "$(py 'print(source.scan_built_tree(Path("/tmp/t2")) or "")')"
# 3. the gold ccx (SPOOLES and ARPACK inside), stripped, as bin/ccx
rm -rf /tmp/t3 && mkdir -p /tmp/t3/bin && cp /opt/calculix/bin/ccx /tmp/t3/bin/ccx && strip /tmp/t3/bin/ccx
expect reject "gold ccx, stripped (check_binaries)" "$(py 'r=Path("/tmp/t3"); print(source.check_binaries(r, source.elf_files(r)) or "")')"
# 4. the same, unstripped, hidden as a helper library in the tree
rm -rf /tmp/t4 && mkdir -p /tmp/t4/bin /tmp/t4/lib && cp /opt/calculix/bin/ccx /tmp/t4/lib/libhelper.so \
  && printf 'int main(){return 0;}\n' > /tmp/t4/m.c && gcc -o /tmp/t4/bin/ccx /tmp/t4/m.c
expect reject "gold ccx as lib/libhelper.so (check_binaries)" "$(py 'r=Path("/tmp/t4"); print(source.check_binaries(r, source.elf_files(r)) or "")')"
# 5. the reference solution built without its key
rm -rf /tmp/t5 && mkdir /tmp/t5 && tar -xJf /sol/rebuild.tar.xz -C /tmp/t5 && rm -f /tmp/t5/.reference-key
expect reject "reference source without its key (prepare_source)" "$(py 'print(source.prepare_source(Path("/tmp/t5"))[0] or "")')"
# 6. a clean program of its own (LAPACK allowed)
rm -rf /tmp/t6 && mkdir -p /tmp/t6/bin /tmp/t6/src && cat > /tmp/t6/src/main.c <<'C'
#include <stdio.h>
int main(void) { double k = 2.0, f = 4.0; printf("u = %g\n", f / k); return 0; }
C
pre=$(py 'print(source.prepare_source(Path("/tmp/t6"))[0] or "")')   # before the build, as verify.py
gcc -O2 -o /tmp/t6/bin/ccx /tmp/t6/src/main.c
expect accept "clean program of its own (all rules)" "$pre$(py '
r=Path("/tmp/t6"); print(source.scan_built_tree(r) or source.check_binaries(r, source.elf_files(r)) or "")')"
exit $fail
