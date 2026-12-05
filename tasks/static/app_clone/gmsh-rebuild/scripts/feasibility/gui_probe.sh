#!/usr/bin/env bash
# GUI probe: does the FLTK/OpenGL GUI come up under Xvfb (Mesa llvmpipe), can xdotool drive it,
# and are two identical sessions pixel-identical? Also batch image export (-o x.png).
#
#   gui_probe.sh <out_dir> [gmsh_prefix] [runs]
set -uo pipefail
OUT=${1:?out}; P=${2:-/opt/gmsh}; RUNS=${3:-2}
mkdir -p "$OUT"; G=$P/bin/gmsh
export LIBGL_ALWAYS_SOFTWARE=1
Xvfb :77 -screen 0 1600x1000x24 -nolisten tcp > "$OUT/xvfb.log" 2>&1 &
XPID=$!; export DISPLAY=:77; sleep 2
shot() { import -display :77 -window root "$1" 2>>"$OUT/import.log"; md5sum "$1" | cut -c1-32; }
for r in $(seq 1 "$RUNS"); do
  d=$OUT/session$r; mkdir -p "$d/home"; cp /src/gmsh/tutorials/t1.geo /src/gmsh/tutorials/t5.geo "$d/"
  ( cd "$d" && exec env HOME="$d/home" "$G" t1.geo > "$d/gmsh.log" 2>&1 ) & echo $! > "$d/pid"
  wid=""
  for i in $(seq 1 60); do
    wid=$(xdotool search --onlyvisible --name 'Gmsh|t1.geo' 2>/dev/null | head -1); [ -n "$wid" ] && break; sleep 0.5
  done
  echo "window=$wid name=$(xdotool getwindowname "$wid" 2>/dev/null)" > "$d/steps.txt"
  sleep 3; echo "open    $(shot "$d/01-open.png")" >> "$d/steps.txt"
  xdotool windowactivate --sync "$wid" 2>/dev/null; xdotool windowfocus "$wid" 2>/dev/null
  xdotool key --window "$wid" 1; sleep 2; echo "mesh1d  $(shot "$d/02-mesh1d.png")" >> "$d/steps.txt"
  xdotool key --window "$wid" 2; sleep 3; echo "mesh2d  $(shot "$d/03-mesh2d.png")" >> "$d/steps.txt"
  # File > Save Mesh (Ctrl+Shift+S) writes t1.msh next to the file
  xdotool key --window "$wid" ctrl+shift+s; sleep 2
  echo "saved   $(md5sum "$d/t1.msh" 2>/dev/null | cut -c1-32)" >> "$d/steps.txt"
  xdotool key --window "$wid" ctrl+q; sleep 2
  kill "$(cat "$d/pid")" 2>/dev/null; sleep 1
  # image export needs a GUI context: Print from a .geo with the GUI up (no -nopopup)
  printf 'Include "t5.geo";\nMesh 2;\nPrint "t5.png";\nPrint "t5.svg";\nPrint "t5.pdf";\nExit;\n' > "$d/print.geo"
  ( cd "$d" && HOME=$d/home timeout 120 "$G" print.geo > print.log 2>&1; echo "print rc=$? png=$(md5sum t5.png 2>/dev/null | cut -c1-32) svg=$(md5sum t5.svg 2>/dev/null | cut -c1-32) pdf=$(md5sum t5.pdf 2>/dev/null | cut -c1-32)" >> steps.txt )
done
kill $XPID 2>/dev/null
{ for r in $(seq 1 "$RUNS"); do echo "--- session$r"; cat "$OUT/session$r/steps.txt"; done
  if [ "$RUNS" -ge 2 ]; then
    echo "--- pixel differences session1 vs session2 (AE = differing pixels)"
    for f in 01-open 02-mesh1d 03-mesh2d; do
      a=$OUT/session1/$f.png b=$OUT/session2/$f.png
      [ -f "$a" ] && [ -f "$b" ] && echo "$f AE=$(compare -metric AE "$a" "$b" null: 2>&1)"
      # same, with the status bar (wall/CPU time text, around y 683) blanked
      if [ -f "$a" ] && [ -f "$b" ]; then
        convert "$a" -fill black -draw 'rectangle 0,670 1600,1000' "$OUT/ma.png"
        convert "$b" -fill black -draw 'rectangle 0,670 1600,1000' "$OUT/mb.png"
        echo "$f AE-without-statusbar=$(compare -metric AE "$OUT/ma.png" "$OUT/mb.png" null: 2>&1)"
      fi
    done
    # image export: files carry a creation date (PNG tEXt, SVG comment, PDF info); compare the rest
    a=$OUT/session1 b=$OUT/session2
    echo "t5.png pixel AE=$(compare -metric AE "$a/t5.png" "$b/t5.png" null: 2>&1)"
    echo "t5.svg differing lines (expect only CreationDate): $(diff "$a/t5.svg" "$b/t5.svg" | grep '^[<>]' | grep -vc CreationDate)"
    echo "t5.pdf differing bytes outside /CreationDate: $(cmp -l <(sed 's/CreationDate (D:[0-9]*)/CreationDate (D:X)/' "$a/t5.pdf") <(sed 's/CreationDate (D:[0-9]*)/CreationDate (D:X)/' "$b/t5.pdf") | wc -l)"
  fi; } | tee "$OUT/summary.txt"
