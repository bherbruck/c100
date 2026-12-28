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
mkdir "$work/bin" "$work/compiler" "$work/docs" "$work/examples" "$work/examples/network" "$work/std" "$work/tools"

# Never collect paths from the environment or include an unknown source.
# Require the entire direct library to match this explicit, ordered set.
stdlib='std/async.c100
std/base64.c100
std/channels.c100
std/compress.c100
std/core.c100
std/csv.c100
std/fuzz.c100
std/http.c100
std/io.c100
std/json.c100
std/math.c100
std/mem.c100
std/position.c100
std/proof.c100
std/search.c100
std/slice.c100
std/stream.c100
std/test.c100
std/text.c100
std/url.c100
std/utf8.c100
std/ws.c100'
[ ! -L std ] && [ -d std ] || fail "invalid standard library"
set -- std/*.c100
for file in $stdlib; do
    if [ "$#" -eq 0 ] || [ "$1" != "$file" ]; then fail "expected $file"; fi
    shift
done
[ "$#" -eq 0 ] || fail "unexpected standard source"
sources='compiler/seed.c100 docs/direct-dist.md docs/seed-certificates.md docs/seed-editor.md docs/seed-format.md docs/seed-live-native.md docs/seed-mcp.md docs/seed-platform.md docs/seed-tls.md examples/midpoint.c100 examples/modules.c100'
tools='tools/direct.c100 tools/editor.c100 tools/format.c100 tools/pack-ir.c100 tools/package-ir.sh tools/package.c100'
pin=examples/modules.lock
network='examples/network/datagrams.c100 examples/network/dns.c100 examples/network/frames.c100 examples/network/loopback.c100 examples/network/resolver.c100 examples/network/secure.c100 examples/network/transport.c100'
[ -d examples ] && [ ! -L examples ] || fail "invalid examples directory"
files="$sources $pin $network $stdlib $tools"
for file in $sources $network $stdlib $tools; do
    [ ! -L "${file%/*}" ] && [ ! -L "$file" ] && [ -f "$file" ] || fail "invalid input $file"
    cp -P "$file" "$work/$file"
    [ ! -L "$work/$file" ] && [ -f "$work/$file" ] || fail "invalid copy $file"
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
[ ! -L bin ] && [ ! -L bin/c100-ir ] || fail "invalid compiler path"
if [ -e bin/c100-ir ]; then
    [ -f bin/c100-ir ] && [ ! -L "$pin" ] && [ -f "$pin" ] || fail "missing direct compiler or pin"
    adapter=bin/c100
    bin/c100-ir --compiler < "$src" > "$work/first.ll"
else
    [ ! -L build/stage3 ] && [ -f build/stage3 ] || fail "invalid stage 3"
    adapter=tools/direct.sh
    build/stage3 emit-llvm "$src" --compiler > "$work/first.ll"
fi
[ ! -L "$adapter" ] && [ -f "$adapter" ] || fail "invalid command adapter"
cp -P "$adapter" "$work/bin/c100"
[ ! -L "$work/bin/c100" ] && [ -s "$work/bin/c100" ] || fail "invalid command adapter"
link_module "$work/first"
"$work/first" --compiler < "$src" > "$compiler.ll"
link_module "$compiler"
for ext in .ll .o ''; do
    cmp "$work/first$ext" "$compiler$ext" || fail "self-rebuild mismatch $ext"
done

# Check readable emitter templates against the generated values. Compile
# this verifier from the included source, without a prebuilt generator.
"$compiler" --compiler < "$work/tools/pack-ir.c100" > "$work/pack.ll"
link_module "$work/pack"
"$work/pack" --check < "$src" || fail "stale LLVM templates"

# Build the installed command planner from its source, then check a
# representative invocation before creating the distribution.
"$compiler" --compiler < "$work/tools/direct.c100" > "$work/bin/c100-plan.ll"
link_module "$work/bin/c100-plan"
printf '%s\000' run main.c100 --locked pin --print-result --opt 2 '' |
    "$work/bin/c100-plan" > "$work/plan"
printf '7 0 4 0 7 9 10 12 ' | cmp - "$work/plan" || fail "invalid command plan"

# Compile the static stdio language server with the same checked frontend.
"$compiler" --compiler < "$work/tools/editor.c100" > "$work/bin/c100-lsp.ll"
link_module "$work/bin/c100-lsp"

# Compile and check the formatter against its own checked lexer map.
"$compiler" --compiler < "$work/tools/format.c100" > "$work/bin/c100-fmt.ll"
link_module "$work/bin/c100-fmt"
"$compiler" --format-map < "$work/tools/format.c100" > "$work/format-map"
"$work/bin/c100-fmt" --check < "$work/format-map"

# Check every installed root in isolation from the checkout. Also resolve
# the entire catalog as imports so replacing a standard root with an
# unrelated, valid local module cannot bypass its declared name check.
printf 'module catalog;\n' > "$work/catalog.c100"
for file in $stdlib; do
    "$compiler" --check-project < "$work/$file" 3< "$work" 4< "$work" > "$work/check"
    [ ! -s "$work/check" ] || fail "unexpected checker output for $file"
    module=${file#std/}
    printf 'import std.%s;\n' "${module%.c100}" >> "$work/catalog.c100"
done
"$compiler" --check-project < "$work/catalog.c100" 3< "$work/examples" 4< "$work" > "$work/check"
[ ! -s "$work/check" ] || fail "unexpected catalog output"

# The pin is generated in a full release, checked against the shipped
# pin when repacking, and consumed by the actual application build.
app=$work/examples/modules.c100
"$compiler" --lock-project < "$app" 3< "$work/examples" 4< "$work" > "$work/$pin"
[ -s "$work/$pin" ] || fail "missing module lock"
if [ -e bin/c100-ir ]; then
    cmp "$pin" "$work/$pin" || fail "stale installed module lock"
fi
"$compiler" --project-locked-print-result < "$app" 3< "$work/examples" 4< "$work" \
    5< "$work/$pin" > "$work/modules.ll"
link_module "$work/modules"
"$work/modules" > "$work/result"
printf '0\n' | cmp - "$work/result" || fail "standard library result mismatch"

# Also build a single-file program and the archive writer itself.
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
    programs='bin/c100 bin/c100-fmt bin/c100-ir bin/c100-lsp bin/c100-plan'
    for file in $programs; do printf '+ %s/%s\n' "$name" "$file"; done
    for file in $files; do printf '%s\n' "- $name/$file"; done
    printf '\000'
    for file in $programs $files; do
        size=$(wc -c < "$work/$file")
        printf '%s\n' "$size"
        cat "$work/$file"
    done
} > "$work/input"
"$work/package" --archive < "$work/input" > "$work/output"
[ -s "$work/output" ] || fail "empty archive"
if [ "$check" = 1 ]; then
    cmp "$out" "$work/output" >&2
else
    mv -T "$work/output" "$out"
fi
printf '%s\n' "$out"
