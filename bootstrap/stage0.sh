#!/bin/sh
# Run from the checkout root. CC names one executable, possibly containing spaces.
set -eu

fail() {
    printf '%s\n' "stage0: $*" >&2
    exit 1
}

install=0
debug=-g
if [ "$#" -eq 1 ] && [ "$1" = --release ]; then
    # Release files must be independent of the absolute staging path.
    debug=-g0
elif [ "$#" -eq 1 ] && [ "$1" = --install ]; then
    # Keep cold bootstrapping explicit. Only the standalone programs
    # and their sources enter the installation.
    install=1
    debug=-g0
    dest=build/c100-ir-linux-x86_64
    [ ! -e "$dest" ] && [ ! -L "$dest" ] || fail "refusing to replace $dest"
elif [ "$#" -ne 0 ]; then
    fail 'usage: sh bootstrap/stage0.sh [--release | --install]'
fi
[ -f bootstrap/main.c ] && [ -f runtime/trap.c ] || fail 'run from the checkout root'
[ ! -L build ] || fail 'build must be a real directory'
mkdir -p build
outputs='runtime.o host.o shared.o task.o c100'
for file in $outputs; do
    if [ -L "build/$file" ] || { [ -e "build/$file" ] && [ ! -f "build/$file" ]; }; then
        fail "refusing to replace build/$file"
    fi
done

# A private directory on the destination filesystem keeps each rename atomic.
# Install cleanup only after this process has created the directory itself.
stage=build/.stage0.$$
mkdir -m 700 "$stage"
cleanup() {
    for file in $outputs; do rm -f "$stage/$file"; done
    rmdir "$stage"
}
trap cleanup 0
trap 'exit 1' HUP INT TERM

compile() {
    "${CC:-cc}" -std=c99 -O2 "$debug" -Wall -Wextra -Wpedantic "$@"
}
compile -fPIC -c runtime/trap.c -o "$stage/runtime.o"
compile -fPIC -DC100_HOST -c runtime/trap.c -o "$stage/host.o"
compile -fPIC -DC100_SHARED -c runtime/trap.c -o "$stage/shared.o"
compile -fPIC -c runtime/task.c -o "$stage/task.o"

set --
for source in bootstrap/*.c; do
    case $source in
        bootstrap/host.c) continue ;;
    esac
    set -- "$@" "$source"
done
compile -DC100_INTERPRETER "$@" runtime/trap.c runtime/task.c -ldl -lm -o "$stage/c100"

# Verify every output before publishing any of them. Publish the driver last.
for file in $outputs; do
    [ -f "$stage/$file" ] && [ -s "$stage/$file" ] && [ ! -L "$stage/$file" ] ||
        fail "compiler did not produce $file"
done
[ -x "$stage/c100" ] || fail 'compiler output is not executable'
for file in $outputs; do mv -f "$stage/$file" "build/$file"; done

if [ "$install" = 1 ]; then
    build/c100 bootstrap --verify
    sh tools/package-ir.sh --install-tree
fi
