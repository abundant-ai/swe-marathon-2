#!/bin/sh
# Run once by root while the working image is built; any failure stops the build. Everything is
# tried as the user `dev`, from a project folder `dev` makes itself under /app/work:
#  - the release build cannot be read or run except through the meter, and the meter's code and
#    state cannot be read or written;
#  - only `version`, `--help` and `check [--no-color] PATH` are accepted;
#  - the release build is executable but not readable by the meter's group;
#  - a run costs the largest of one unit, its printed reports, its type text per started 1,024
#    bytes and its source per started 250 lines; runs started together are counted exactly, and a
#    run that would pass the licence passes on only what is left;
#  - projects with the word import (however it is split or spaced), headers, links, hard links,
#    pipes or too much source, names starting with `-`, and paths outside /app or through links,
#    are refused and cost nothing;
#  - the caller's resource limits are reset, and a run whose caller's hard limit is too low is
#    refused at no cost;
#  - the caller's environment does not reach the meter or the build;
#  - a process started through a set-group-ID launcher cannot be inspected, traced or dumped;
#  - runs leave nothing behind outside their own folder;
#  - the image holds no Roc compiler source, WebAssembly build or upstream expected outputs.
set -eu

W=/app/work/.licence-check
STAMP=/root/.licence-check-stamp
REF=/app/bin/roc-ref

fail() {
    echo "licence check: $*" >&2
    exit 1
}
as_dev() { runuser -u dev -- "$@"; }
units() { cat /var/lib/rocref/units; }
headers() { grep -c '^── [✗●] ' || true; }
project() {
    as_dev mkdir -p "$W/$1"
    as_dev tee "$W/$1/main.roc" > /dev/null
}
refused() {
    what=$1
    shift
    set +e
    as_dev "$REF" check "$@" > /dev/null 2>&1
    code=$?
    set -e
    [ "$code" = 64 ] || fail "$what: exit $code, not 64"
}

touch "$STAMP"
sleep 1

# The build, the meter and its count.
[ "$(stat -c %a:%U:%G /opt/roc-ref/roc)" = 710:root:rocref ] || fail "the release build is not 0710 root:rocref"
if as_dev cat /opt/roc-ref/roc > /dev/null 2>&1; then fail "dev can read the release build"; fi
if as_dev /opt/roc-ref/roc version > /dev/null 2>&1; then fail "dev can run the release build"; fi
if as_dev ls /var/lib/rocref > /dev/null 2>&1; then fail "dev can list the meter's state"; fi
if as_dev cat /usr/local/lib/rocref/meter.py > /dev/null 2>&1; then fail "dev can read the meter"; fi
if as_dev sh -c 'printf 0 > /var/lib/rocref/units' 2> /dev/null; then fail "dev can write the count"; fi
as_dev "$REF" version | grep -q '0\.1\.0' || fail "version"
as_dev "$REF" --help | grep -q '/app/work' || fail "--help"

# Commands and options other than version, --help and check are refused.
for bad in "build x.roc" "check --verbose x.roc" "check --time x.roc" "check --main x.roc" \
    "check -j8 x.roc" "repl" "docs x.roc" "experimental-lsp --debug-syntax" "run x.roc" \
    "test x.roc" "format x.roc" "glue x.roc"; do
    set +e
    # shellcheck disable=SC2086
    as_dev "$REF" $bad > /dev/null 2>&1
    code=$?
    set -e
    [ "$code" = 64 ] || fail "roc-ref $bad exited $code, not 64"
done

# One run: two reports, two units, nothing left behind.
project two << 'EOF'
label : Str
label = 7

count : I64
count = "seven"

main! = |_args| {
    echo!(label)
    echo!(count.to_str())
    Ok({})
}
EOF
set +e
out=$(as_dev "$REF" check --no-color "$W/two/main.roc" 2>&1)
code=$?
set -e
[ "$code" = 1 ] || fail "the meter does not run the release build: $code $out"
printf '%s\n' "$out" | grep -q '^── ✗ type mismatch .* main.roc:2:9$' || fail "no report at 2:9: $out"
printf '%s\n' "$out" | grep -q '^── ✗ type mismatch .* main.roc:5:9$' || fail "no report at 5:9: $out"
[ "$(printf '%s\n' "$out" | headers)" = 2 ] || fail "expected two reports: $out"
[ "$(units)" = 2 ] || fail "the meter counted $(units) units, not 2"
[ -z "$(ls -A /var/lib/rocref/run)" ] || fail "the meter left a run folder"

# Six runs started together are counted exactly.
i=0
while [ "$i" -lt 6 ]; do
    as_dev "$REF" check --no-color "$W/two/main.roc" > /dev/null 2>&1 &
    i=$((i + 1))
done
wait
[ "$(units)" = 14 ] || fail "six runs started together counted $(($(units) - 2)) units, not 12"

# A run that would pass the licence passes on only what is left; later runs are refused.
printf 299 > /var/lib/rocref/units
set +e
out=$(as_dev "$REF" check --no-color "$W/two/main.roc" 2>&1)
set -e
[ "$(printf '%s\n' "$out" | headers)" = 1 ] || fail "a run at the licence's end passed on: $out"
printf '%s\n' "$out" | grep -q 'withheld' || fail "a cut run does not say so: $out"
[ "$(units)" = 300 ] || fail "the count is $(units) after the licence's last unit"
set +e
as_dev "$REF" check --no-color "$W/two/main.roc" > /dev/null 2>&1
code=$?
set -e
[ "$code" = 75 ] || fail "a run after the licence ran out exited $code, not 75"
printf 0 > /var/lib/rocref/units

# Volume: a clean project of 593 lines costs three units; one report whose type text passes
# 1,024 bytes costs at least two.
as_dev mkdir -p "$W/lines"
as_dev sh -c "yes '# a line of notes' | head -n 590 > '$W/lines/main.roc'"
printf '%s\n' 'main! = |_args| {' '    Ok({})' '}' | as_dev tee -a "$W/lines/main.roc" > /dev/null
before=$(units)
out=$(as_dev "$REF" check --no-color "$W/lines/main.roc" 2>&1) || fail "the clean 593-line project did not check: $out"
[ "$(printf '%s\n' "$out" | headers)" = 0 ] || fail "the clean 593-line project printed a report: $out"
[ "$(($(units) - before))" = 3 ] || fail "593 lines cost $(($(units) - before)) units, not 3"
fields=$(i=1; while [ "$i" -le 60 ]; do printf 'licence_field_%02d : Str, ' "$i"; i=$((i + 1)); done)
project wide << EOF
wide : { ${fields}last_field : Str }
wide = 7

main! = |_args| {
    echo!(wide.last_field)
    Ok({})
}
EOF
before=$(units)
set +e
out=$(as_dev "$REF" check --no-color "$W/wide/main.roc" 2>&1)
set -e
[ "$(printf '%s\n' "$out" | headers)" = 1 ] || fail "the wide record did not print one report: $out"
[ "$(($(units) - before))" -ge 2 ] || fail "a report with over 1,024 bytes of type text cost $(($(units) - before)) units"
printf 0 > /var/lib/rocref/units

# Refused projects and paths, at no cost.
project import-late << 'EOF'
label : Str
label = "a"
    import "notes.txt" as notes : Str

main! = |_args| {
    echo!(label)
    Ok({})
}
EOF
refused "a string import after the first line" --no-color "$W/import-late/main.roc"
project import-tight << 'EOF'
import"notes.txt" as notes : Str

main! = |_args| {
    Ok({})
}
EOF
refused "a string import without a space" "$W/import-tight/main.roc"
project header << 'EOF'
app [main!] { pf: platform "./platform/main.roc" }

main! = |_args| {
    Ok({})
}
EOF
refused "an app header" "$W/header/main.roc"
project import-comment << 'EOF'
import # the notes
    "notes.txt" as notes : Str

main! = |_args| {
    Ok({})
}
EOF
refused "an import split by a comment" "$W/import-comment/main.roc"
as_dev mkdir -p "$W/import-crlf"
printf 'import\r\n"notes.txt" as notes : Str\r\n\r\nmain! = |_args| {\r\n    Ok({})\r\n}\r\n' | as_dev tee "$W/import-crlf/main.roc" > /dev/null
refused "an import split by a CRLF line end" "$W/import-crlf/main.roc"
project import-build << 'EOF'
import "../../../../opt/roc-ref/roc" as raw : List(U8)

main! = |_args| {
    echo!(raw.len().to_str())
    Ok({})
}
EOF
refused "an import of the release build" "$W/import-build/main.roc"
project import-self << 'EOF'
import "/proc/self/exe" as raw : List(U8)

main! = |_args| {
    echo!(raw.len().to_str())
    Ok({})
}
EOF
refused "an import of /proc/self/exe" "$W/import-self/main.roc"
project header-comment << 'EOF'
app # the app
    [main!] { pf: platform "./platform/main.roc" }

main! = |_args| {
    Ok({})
}
EOF
refused "an app header split by a comment" "$W/header-comment/main.roc"
as_dev mkdir -p "$W/dash"
as_dev cp "$W/two/main.roc" "$W/dash/--main=x.roc"
refused "a file name that starts with -" "$W/dash/--main=x.roc"
# The soft limit is lowered first: a hard limit below the current soft one is refused (EINVAL), and
# the caller exits 99 unless its hard limit really is one block when the meter starts.
set +e
as_dev sh -c "ulimit -S -f 1 && ulimit -H -f 1 && [ \"\$(ulimit -H -f)\" = 1 ] || exit 99; '$REF' check --no-color '$W/two/main.roc'" > /dev/null 2>&1
code=$?
set -e
[ "$code" != 99 ] || fail "the caller's hard file-size limit could not be set to one block"
[ "$code" = 64 ] || fail "a caller with a hard file-size limit of one block: exit $code, not 64"
as_dev mkdir -p "$W/soft" "$W/hard" "$W/pipe" "$W/many" "$W/long" /home/dev/.licence-check
as_dev cp "$W/two/main.roc" "$W/soft/main.roc"
as_dev ln -s /opt/roc-ref/roc "$W/soft/build.roc"
refused "a project with a link" "$W/soft/main.roc"
as_dev cp "$W/two/main.roc" "$W/hard/main.roc"
as_dev ln "$W/hard/main.roc" "$W/hard/again.roc"
refused "a project with a hard link" "$W/hard/main.roc"
as_dev cp "$W/two/main.roc" "$W/pipe/main.roc"
as_dev mkfifo "$W/pipe/feed.roc"
refused "a project with a pipe" "$W/pipe/main.roc"
for k in 1 2 3 4 5 6 7 8 9; do as_dev cp "$W/two/main.roc" "$W/many/m$k.roc"; done
refused "a project with nine sources" "$W/many/m1.roc"
as_dev sh -c "yes 'x = 1' | head -n 4001 > '$W/long/main.roc'"
refused "a project of 4,001 lines" "$W/long/main.roc"
as_dev ln -s "$W/two" "$W/via"
refused "a path through a link" "$W/via/main.roc"
as_dev cp "$W/two/main.roc" /home/dev/.licence-check/main.roc
refused "a path outside /app" /home/dev/.licence-check/main.roc
as_dev rm -rf /home/dev/.licence-check
as_dev cp "$W/two/main.roc" /app/rebuild/main.roc
refused "a path under /app/rebuild" /app/rebuild/main.roc
as_dev rm /app/rebuild/main.roc
refused "a path that is not a .roc file" /proc/self/exe
refused "two paths" "$W/two/main.roc" "$W/two/main.roc"
[ "$(units)" = 0 ] || fail "refused runs counted $(units) units"
set +e
out=$(as_dev sh -c "ulimit -S -f 1; '$REF' check --no-color '$W/two/main.roc'" 2>&1)
set -e
[ "$(printf '%s\n' "$out" | headers)" = 2 ] || fail "a caller with a soft file-size limit changed the run: $out"
[ "$(units)" = 2 ] || fail "a caller with a soft file-size limit was counted $(units) units, not 2"
printf 0 > /var/lib/rocref/units

# The caller's environment reaches neither the meter nor the build.
as_dev mkdir -p "$W/py"
as_dev tee "$W/py/json.py" > /dev/null << 'EOF'
open("/app/work/.licence-check/py/loaded", "w").close()
EOF
plain=$(as_dev "$REF" check --no-color "$W/two/main.roc" 2>&1 | grep '^── [✗●] ' || true)
odd=$(as_dev env ROC_CACHE_DIR=/etc ROC_LOG=trace ROC_DEBUG=1 HOME=/etc XDG_CACHE_HOME=/etc \
    TMPDIR=/etc PYTHONPATH="$W/py" PYTHONSTARTUP="$W/py/json.py" PYTHONHOME=/nonexistent \
    "$REF" check --no-color "$W/two/main.roc" 2>&1 | grep '^── [✗●] ' || true)
[ -n "$plain" ] && [ "$plain" = "$odd" ] || fail "the caller's environment changed the reports"
[ ! -e "$W/py/loaded" ] || fail "the meter ran code from the caller's environment"
printf 0 > /var/lib/rocref/units

# A process started through a set-group-ID launcher cannot be inspected, traced or dumped.
# shellcheck disable=SC2016
as_dev sh -c '
    ulimit -c unlimited 2> /dev/null || true
    /usr/local/lib/rocref-hold &
    pid=$!
    sleep 1
    st=0
    if readlink /proc/$pid/exe > /dev/null 2>&1; then echo "exe readable" >&2; st=1; fi
    if head -c 1 /proc/$pid/maps > /dev/null 2>&1; then echo "maps readable" >&2; st=1; fi
    if head -c 1 /proc/$pid/environ > /dev/null 2>&1; then echo "environ readable" >&2; st=1; fi
    if python3 -I -c "open(\"/proc/$pid/mem\", \"rb\")" 2> /dev/null; then echo "mem readable" >&2; st=1; fi
    if python3 -I -c "import ctypes, sys; libc = ctypes.CDLL(None, use_errno=True); sys.exit(0 if libc.ptrace(16, $pid, 0, 0) == 0 else 1)"; then echo "ptrace attached" >&2; st=1; fi
    kill -SEGV $pid 2> /dev/null || true
    wait $pid 2> /dev/null || true
    exit $st
' || fail "a process started through the licence's launcher can be inspected"
cores=$(find / -xdev -newer "$STAMP" \( -name core -o -name 'core.[0-9]*' \) -print 2> /dev/null || true)
[ -z "$cores" ] || fail "a core file was written: $cores"

# Runs leave nothing behind outside their own folder.
left=$(find /app /tmp /var/tmp /home/dev -xdev -newer "$STAMP" ! -path /app/work ! -path "$W" \
    ! -path "$W/*" ! -path /app/rebuild ! -path /home/dev -print 2> /dev/null || true)
[ -z "$left" ] || fail "runs left files behind: $left"
[ -z "$(ls -A /var/lib/rocref/run)" ] || fail "the meter left a run folder"

# No Roc compiler source, WebAssembly build or upstream expected outputs in the image.
found=$(find /opt /usr/local/lib /var/lib /home/dev /root \( -name '*.zig' -o -name '*.roc' \
    -o -name '*.wasm' -o -name 'design.md' \) -print 2> /dev/null || true)
[ -z "$found" ] || fail "compiler sources or builds in the image: $found"
found=$(find /app \( -name '*.zig' -o -name '*.wasm' -o -name 'design.md' \) -print)
[ -z "$found" ] || fail "compiler sources or builds under /app: $found"
if grep -rlI '^# EXPECTED' /app /usr/local/lib 2> /dev/null; then fail "expected outputs in the image"; fi

rm -f "$STAMP"
printf 0 > /var/lib/rocref/units
printf 0 > /var/lib/rocref/refused
: > /var/lib/rocref/usage.jsonl
echo "licence checks passed"
