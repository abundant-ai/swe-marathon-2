#!/bin/bash
# Build the gold API server and its Python client from a finished gold build tree.
#   build_server.sh GMSH_SRC BUILD_DIR PREFIX
# The server is linked from the same object files as the gold `gmsh` executable (only Main.cpp.o
# is swapped for server.o), so it contains the gold and nothing has to be readable at run time.
# Installs PREFIX/bin/gmsh-api-server and PREFIX/python/{gmsh.py,gmsh_gold_rpc.py,gmsh_rpc_sigs.py}.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); S=$1 B=$2 P=$3
G=$B/rpc; mkdir -p "$G" "$P/bin" "$P/python"
python3 "$here/gen_rpc.py" "$S/api/gmshc.h" "$G"
c++ -O2 -std=c++17 -I"$S/api" -I"$G" -c "$here/server.cpp" -o "$G/server.o"
cd "$B"
L=CMakeFiles/gmsh.dir/link.txt
sed -E "s#[^ ]*src/common/Main\.cpp\.o#$G/server.o#; s# -o gmsh # -o $G/gmsh-api-server #" "$L" > "$G/link.sh"
if ! grep -q "$G/server.o" "$G/link.sh"; then   # objects in a response file
  for r in CMakeFiles/gmsh.dir/objects*.rsp; do
    sed -E "s#[^ ]*src/common/Main\.cpp\.o#$G/server.o#" "$r" > "$G/$(basename "$r")"
    sed -i "s#@$r#@$G/$(basename "$r")#" "$G/link.sh"
  done
fi
grep -q "server.o" "$G/link.sh" "$G"/*.rsp 2>/dev/null || { echo "Main.cpp.o not found in $L"; exit 1; }
grep -q "gmsh-api-server" "$G/link.sh" || { echo "-o gmsh not found in $L"; exit 1; }
bash "$G/link.sh"
install -m 0755 "$G/gmsh-api-server" "$P/bin/"
# stock gmsh.py, loading the RPC stand-in instead of the library
sed -e 's/^lib = CDLL(libpath)$/from gmsh_gold_rpc import lib/' -e 's/^if not libpath:$/if False:/' \
  "$S/api/gmsh.py" > "$P/python/gmsh.py"
grep -q "^from gmsh_gold_rpc import lib" "$P/python/gmsh.py"
cp "$here/gmsh_gold_rpc.py" "$G/gmsh_rpc_sigs.py" "$P/python/"
echo "gold API server: $(ls -l "$P/bin/gmsh-api-server")"
