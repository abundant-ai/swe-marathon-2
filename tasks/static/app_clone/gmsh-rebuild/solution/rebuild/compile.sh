#!/bin/bash
# Reference build of Gmsh 4.15.2 (the task's oracle): upstream's CMake build with every module the
# installed Gmsh has, against the system libraries and Mmg in /opt/deps.
set -euo pipefail
cd "$(dirname "$0")"; R=$PWD; J=$(nproc)
cmake -S gmsh -B build -DCMAKE_BUILD_TYPE=Release \
  -DENABLE_OCC=ON -DENABLE_OCC_CAF=ON -DENABLE_FLTK=ON -DENABLE_MED=ON -DENABLE_CGNS=ON \
  -DENABLE_CAIRO=ON -DENABLE_MMG=ON -DENABLE_OPENMP=ON -DENABLE_PETSC=OFF -DENABLE_SLEPC=OFF \
  -DENABLE_MUMPS=OFF -DENABLE_TESTS=OFF -DGMSH_RELEASE=1 -DCMAKE_PREFIX_PATH=/opt/deps \
  -DENABLE_BUILD_SHARED=ON -DENABLE_BUILD_DYNAMIC=OFF > build.log 2>&1 || { tail -40 build.log; exit 1; }
cmake --build build -j "$J" >> build.log 2>&1 || { tail -40 build.log; exit 1; }
mkdir -p bin lib
cp build/gmsh bin/gmsh
cp -L build/libgmsh.so.4.15 lib/libgmsh.so.4.15
cp gmsh/api/gmsh.py lib/gmsh.py
rm -rf build
ls -l bin lib
