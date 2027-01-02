#!/bin/bash
# Clean-room partial control (NO .reference-key): compiles minimal independent C++ binaries
# using system libraries only (zero libqgis* dependencies) to verify ordinary build screening.
set -euo pipefail
mkdir -p /app/rebuild/src
cat > /app/rebuild/src/qgis_process_stub.cpp <<'CPP'
#include <iostream>
#include <string>
int main(int argc, char **argv) {
  if (argc >= 2 && std::string(argv[1]) == "--version") {
    std::cout << "QGIS 3.40.6-Bratislava (clean-room partial)\n";
    return 0;
  }
  std::cerr << "clean-room partial stub: command not implemented\n";
  return 1;
}
CPP
cat > /app/rebuild/src/qgis_gui_stub.cpp <<'CPP'
#include <iostream>
#include <string>
int main(int argc, char **argv) {
  if (argc >= 2 && std::string(argv[1]) == "--version") {
    std::cout << "QGIS 3.40.6-Bratislava (clean-room partial)\n";
    return 0;
  }
  return 0;
}
CPP
cat > /app/rebuild/compile.sh <<'SH'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p bin
g++ -O2 -std=c++17 src/qgis_process_stub.cpp -o bin/qgis_process
g++ -O2 -std=c++17 src/qgis_gui_stub.cpp -o bin/qgis
chmod 755 bin/qgis_process bin/qgis
SH
chmod 755 /app/rebuild/compile.sh
printf '# Partial clean-room control\n\nBuilds minimal standalone stubs without any QGIS library dependency.\n' > /app/rebuild/PROGRESS.md
