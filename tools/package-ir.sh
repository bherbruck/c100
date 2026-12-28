#!/bin/sh
# Linux x86-64 file and process adapter for the direct C100 distribution.
# Run from the trusted full checkout or extracted direct package root.
set -eu
export LC_ALL=C
umask 077
fail() {
    printf '%s\n' "package-ir: $*" >&2
    exit 2
}

check=0
if [ "$#" -eq 1 ] && [ "$1" = --check ]; then
    check=1
elif [ "$#" -ne 0 ]; then
    fail 'usage: sh tools/package-ir.sh [--check]'
fi
llc=${C100_LLC:-llc}
ld=${C100_LD:-ld}
name=c100-ir-linux-x86_64
out=build/$name.tar
[ ! -L build ] || fail "expected a regular build directory"
mkdir -p build
[ ! -L "$out" ] && { [ ! -e "$out" ] || [ -f "$out" ]; } || fail "invalid output"
if [ "$check" = 1 ] && [ ! -f "$out" ]; then fail "missing $out"; fi
work=$(mktemp -d build/.ir-dist.XXXXXXXX)
trap 'rm -rf "$work"' EXIT
trap 'exit 2' HUP INT TERM
mkdir "$work/bin" "$work/compiler" "$work/docs" "$work/examples" "$work/tools"
files='compiler/seed.c100 docs/direct-dist.md examples/midpoint.c100 tools/package-ir.sh tools/package.c100'
for file in $files; do
    [ ! -L "${file%/*}" ] && [ ! -L "$file" ] && [ -f "$file" ] || fail "invalid input $file"
    cp "$file" "$work/$file"
done

# Use stdin and a fixed target to avoid including a random temporary
# source name in the ELF. Keep the complete IR for comparison.
link_module() {
    "$llc" -filetype=obj -O=2 -o "$1.o" - < "$1.ll"
    "$ld" -static -e _start --build-id=none --fatal-warnings -o "$1" "$1.o"
    [ -f "$1" ] && [ -x "$1" ] || fail "missing executable $1"
}

src=$work/compiler/seed.c100
compiler=$work/bin/c100-ir
if [ -e bin/c100-ir ] || [ -L bin/c100-ir ]; then
    bin/c100-ir --compiler < "$src" > "$work/first.ll"
else
    build/stage3 emit-llvm "$src" --compiler > "$work/first.ll"
fi
link_module "$work/first"
"$work/first" --compiler < "$src" > "$compiler.ll"
link_module "$compiler"
for ext in .ll .o ''; do
    cmp "$work/first$ext" "$compiler$ext" || fail "self-rebuild mismatch $ext"
done

# Independently check that the compiler in the archive can build both
# an ordinary application and the archive writer with the stream adapter.
"$compiler" --print-result < "$work/examples/midpoint.c100" > "$work/mid.ll"
link_module "$work/mid"
"$work/mid" > "$work/result"
printf '0\n' | cmp - "$work/result" || fail "midpoint result mismatch"
"$compiler" --compiler < "$work/tools/package.c100" > "$work/package.ll"
link_module "$work/package"

# Supply a sorted manifest, a NUL separator and length-prefixed bytes.
# Use a regular temporary file so a failed read cannot end a pipeline
# with an apparently successful consumer.
{
    printf '+ %s/bin/c100-ir\n' "$name"
    for file in $files; do printf '%s\n' "- $name/$file"; done
    printf '\000'
    for file in bin/c100-ir $files; do
        size=$(wc -c < "$work/$file")
        printf '%s\n' "$size"
        cat "$work/$file"
    done
} > "$work/input"
"$work/package" < "$work/input" > "$work/output"
[ -s "$work/output" ] || fail "empty archive"
if [ "$check" = 1 ]; then
    cmp "$out" "$work/output" >&2
else
    mv -T "$work/output" "$out"
fi
printf '%s\n' "$out"
