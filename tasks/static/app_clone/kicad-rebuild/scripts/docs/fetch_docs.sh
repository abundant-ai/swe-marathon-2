#!/bin/bash
# Downloads the published KiCad 10.0 English manuals into environment/docs, as PDF and as plain
# text (pdftotext, run in a container so the result does not depend on the host).
# usage: scripts/docs/fetch_docs.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
out=environment/docs
mkdir -p "$out"
for m in getting_started_in_kicad introduction kicad eeschema pcbnew cli pl_editor gerbview pcb_calculator; do
    curl -sSfL --retry 3 -o "$out/$m.pdf" "https://docs.kicad.org/10.0/en/$m/$m.pdf"
done
# The file-format reference from KiCad's developer documentation, as plain text.
mkdir -p "$out/file-formats"
for p in sexpr-intro sexpr-schematic sexpr-symbol-lib sexpr-pcb sexpr-footprint sexpr-worksheet; do
    curl -sSfL --retry 3 -o "$out/file-formats/$p.html" "https://dev-docs.kicad.org/en/file-formats/$p/index.html"
done
docker run --rm -v "$PWD/$out:/d" debian:trixie-slim bash -c \
    'apt-get update -qq && apt-get install -y -qq poppler-utils >/dev/null && apt-get install -y -qq html2text >/dev/null && for f in /d/*.pdf; do pdftotext -layout "$f" "${f%.pdf}.txt"; done && for f in /d/file-formats/*.html; do html2text -nobs -utf8 -width 100 "$f" > "${f%.html}.txt" && rm "$f"; done'
cat > "$out/README.md" <<'MD'
# KiCad 10.0 documentation

The English manuals published at https://docs.kicad.org/10.0/en/, as PDF and as plain text
extracted from the PDF. `cli` describes `kicad-cli`; `eeschema` is the schematic editor manual.
`file-formats/` holds the file format reference from https://dev-docs.kicad.org/en/file-formats/.
MD
ls -la "$out"
