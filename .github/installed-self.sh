#!/bin/sh
# Linux x86-64. Start with the installed stage3 executable. Rebuild the
# stream compiler from C100 three times, then compile a program with it.
# Docker, tar, ldd, readelf, sha256sum, awk and cmp run on the test host.
set -eu
export LC_ALL=C
root=$(mktemp -d)
image=
cleanup() {
    if [ -n "$image" ]; then docker image rm "$image" >/dev/null; fi
    rm -rf "$root"
}
trap cleanup EXIT
base=$root/base
mkdir -p "$base/bin" "$base/lib" "$base/lib64" "$base/src" "$base/tmp" "$base/work"
cp compiler/seed.c100 examples/midpoint.c100 "$base/src/"
cp build/stage3 "$root/c100"
cp -L "${C100_LLC:-$(command -v llc)}" "$root/llc"
cp -L "${C100_LD:-$(command -v ld)}" "$root/ld"
cp -L "$(command -v strace)" "$base/bin/strace"
cp -L /lib64/ld-linux-x86-64.so.2 "$base/lib64/"
# Only the observer, two sources and resolved dynamic dependencies
# persist in the image. Each job mounts exactly its own executable.
for exe in "$root/c100" "$root/llc" "$root/ld" "$base/bin/strace"; do
    ldd "$exe" > "$root/deps"
    printf '%s\n' "${exe##*/}"
    cat "$root/deps"
    while read -r name arrow rest; do
        [ "$arrow" = '=>' ] || continue
        case "$name" in *clang*|*Clang*) exit 1 ;; esac
        dep=${rest% (*}
        case "$dep" in /*) ;; *) exit 1 ;; esac
        if [ -f "$base/lib/$name" ]; then
            cmp "$dep" "$base/lib/$name"
        else
            cp -L "$dep" "$base/lib/$name"
        fi
    done < "$root/deps"
done
chmod -R a+rX "$base"
tar -C "$base" -cf "$root/base.tar" .
image=$(docker import "$root/base.tar")
cd "$root"
sha256sum c100 llc ld base/src/*.c100
./llc --version | sed -n '1p'
./ld --version | sed -n '1p'

# Every invocation gets a new directory. llc and ld see a stable input
# name so even a backend that records its source path is reproducible.
# The compiler and application built here must use only their streams.
trace() {
    job=$1
    tool=$2
    input=$3
    output=$4
    shift 4
    stdin=/dev/null
    if [ "$tool" != c100 ] && [ "$input" != - ]; then
        case "$input" in /src/*) stdin="base$input" ;; esac
    fi
    printf '\n%s  %s %s\n' "$job" "$tool" "$*"
    docker run --rm -i --pull=never --read-only --network=none --cap-drop=ALL \
        --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
        --tmpfs /tmp:mode=1777 -e PATH=/bin -e LC_ALL=C -e LD_LIBRARY_PATH=/lib \
        -v "$root/$tool:/bin/$tool:ro" -v "$root/$job:/work" -w /work "$image" \
        /bin/strace -ff -qq -s 192 -o /work/trace \
        -e trace=execve,execveat,open,openat,openat2,creat,read,write,writev \
        "/bin/$tool" "$@" < "$stdin" > "$job.stdout"
    awk -F'"' -v tool="$tool" -v src="$input" -v dest="$output" \
        -v bytes="$(wc -c < "$stdin")" -v produced="$(wc -c < "$job.stdout")" '
        function reject() { print "Unexpected operation:", $0; bad=1 }
        BEGIN { hosted = (tool=="c100" || tool=="llc" || tool=="ld") }
        /^execve/ {
            print
            if ($1!="execve(" || $2!="/bin/" tool || $0 !~ / = 0$/) reject()
            executions++
        }
        /^(open|creat)/ && / = [0-9]+$/ {
            if (!hosted) { reject(); next }
            if ($2 ~ /^\/lib\// || $2 ~ /^\/proc\// || $2=="/dev/null") next
            if (tool=="c100" && $2=="/tmp" && /O_TMPFILE/) next
            if ($2==src && /O_RDONLY/) { print; opened++; next }
            if ($2==dest && /O_CREAT/) { print; created++; next }
            reject()
        }
        !hosted && /^(read|write)/ {
            n=split($0, parts, / = /)
            value=parts[n]+0
            if (/^read\(0,/ && value>=0) { received+=value; next }
            if (/^write\(1,/ && value>0) { sent+=value; next }
            reject()
        }
        tool=="c100" && /^write/ && /#include|#define|#ifndef|typedef / { reject() }
        END {
            if (bad || executions!=1 || (hosted && !opened) ||
                (dest!="-" && !created)) exit 1
            if (!hosted) {
                print "stream input", received+0, "bytes, output", sent+0, "bytes"
                if (received+0!=bytes || sent+0!=produced) exit 1
            }
        }
    ' "$job"/trace.*
}

build() {
    target=$1
    mkdir "$target.compile" "$target.lower" "$target.link"
    if [ "$2" = c100 ]; then
        trace "$target.compile" c100 /src/seed.c100 - emit-llvm /src/seed.c100 --compiler
    else
        trace "$target.compile" "$2" "/src/$3.c100" - "$4"
    fi
    mv "$target.compile.stdout" "$target.ll"
    grep -Fx 'module asm "_start:"' "$target.ll"
    if grep -Eq '^#(include|define|ifndef)' "$target.ll"; then exit 1; fi
    cp "$target.ll" "$target.lower/module.ll"
    trace "$target.lower" llc /work/module.ll /work/module.o \
        -filetype=obj -O=0 -o /work/module.o /work/module.ll
    mv "$target.lower/module.o" "$target.o"
    cp "$target.o" "$target.link/module.o"
    trace "$target.link" ld /work/module.o /work/program \
        -static -e _start --fatal-warnings --build-id=none -o /work/program /work/module.o
    mv "$target.link/program" "$target"
    readelf -lW "$target" > "$target.elf"
    if grep -E 'INTERP|DYNAMIC' "$target.elf"; then exit 1; fi
    sha256sum "$target.ll" "$target.o" "$target"
}

build seed1 c100
build seed2 seed1 seed --compiler
build seed3 seed2 seed --compiler
for ext in .ll .o ''; do
    cmp "seed1$ext" "seed2$ext"
    cmp "seed2$ext" "seed3$ext"
done
mkdir check tokens
trace check seed3 /src/seed.c100 - --check
test ! -s check.stdout
trace tokens seed3 /src/midpoint.c100 - --tokens
head -3 tokens.stdout > prefix
printf '0 6\n7 11\n11 12\n' | cmp - prefix
mkdir interpret
trace interpret seed3 /src/midpoint.c100 - --interpret
printf '0\n' | cmp - interpret.stdout
build mid seed3 midpoint --print-result
mkdir execute
trace execute mid - -
printf '0\n' | cmp - execute.stdout
echo 'Installed LLVM self-rebuild passed. Three identical modules, objects and executables. Midpoint returned 0.'
