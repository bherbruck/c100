#!/bin/sh
# Linux x86-64, after bootstrap. Exercise the first installed native
# programs with no runtime objects. Compiler self-rebuild is separate.
# Host tools: Docker, readelf, ldd, tar, POSIX shell and standard utilities.
# Installed tools: stage3 as c100, llc, GNU ld. strace is a test observer.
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
work=$root/work
mkdir -p "$base/bin" "$base/lib" "$base/lib64" "$base/src" "$base/tmp" "$base/work"
cp build/stage3 "$base/bin/c100"
cp -L "${C100_LLC:-$(command -v llc)}" "$base/bin/llc"
cp -L "${C100_LD:-$(command -v ld)}" "$base/bin/ld"
cp -L "$(command -v strace)" "$base/bin/strace"
# Copy only the ELF loader and resolved shared libraries, never entire
# executable or library directories. Emit the exact closure in the job log.
cp -L /lib64/ld-linux-x86-64.so.2 "$base/lib64/"
for exe in "$base"/bin/*; do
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
cp examples/midpoint.c100 "$base/src/midpoint.c100"
cp tests/cases/add_overflow.c100 "$base/src/overflow.c100"
sed 's/40, 44/44, 40/' examples/midpoint.c100 > "$base/src/precondition.c100"
echo 'module demo; i32 main() { f32[2] pair = [1,2]; #check(pair[1]==2.0); return 0; }' > "$base/src/array.c100"
echo 'module demo; i32 main() { auto p=alloc(42); free(p); return 0; }' > "$base/src/owner.c100"
echo 'module demo; #extern_c i32 host(i32 v);i32 main(){return host(42);}' > "$base/src/foreign.c100"
# x and y are 1 +/- 2^-27. Only the explicit fused operation keeps
# the exact residual -2^-54. No external math library may be linked.
cat > "$base/src/rounding.c100" <<'EOF'
module rounding;
i32 main() {
    f64 x = 1.000000007450580596923828125;
    f64 y = 0.999999992549419403076171875;
    #check(f64_bits(x*y-1) == 0);
    #check(f64_bits(fma(x,y,-1)) == 13587360075776786432);
    #check(f32_bits(1.0000000596046448) == 1065353217);
    return 0;
}
EOF
chmod -R a+rX "$base"
tar -C "$base" -cf "$root/base.tar" .
image=$(docker import "$root/base.tar")

# Start each command from an immutable image with no network. The user's
# workspace is absent. Only a fresh output directory crosses the boundary.
isolated() {
    docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
        --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
        --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
        -e C100_LLC=/bin/llc -e C100_LD=/bin/ld \
        -v "$work:/work" -w /work "$image" "$@"
}
mkdir "$work"
isolated /bin/llc --version
isolated /bin/ld --version

# Trace every process separately to avoid partial lines when the compiler
# waits for llc or ld. Check both argv and the successful link input opens.
audit() {
    awk -F'"' -v need="$1" -v opt="$2" -v src="$3" '
        function reject() { print "unexpected trace:", $0; bad=1 }
        FNR==1 { compiler=backend=linker=0 }
        /^execve/ {
            print
            if ($1 != "execve(" || $0 !~ / = 0$/) reject()
            if ($2 == "/bin/c100") { compiler=1; cc++; next }
            if ($2 == "/bin/llc") {
                backend=1
                llc++
                if (NF != 17 || $4 != $2 || $6 != "-filetype=obj" ||
                    $8 != "-O=" opt || $10 != "-mtriple=x86_64-unknown-linux-gnu" ||
                    $12 != "-o" || $14 !~ /\/module\.o$/ || $16 != "-") reject()
                object=$14
                next
            }
            if ($2 == "/bin/ld") {
                linker=1
                ld++
                if (NF != 25 || $4 != $2 || $6 != "-m" || $8 != "elf_x86_64" ||
                    $10 != "-static" || $12 != "-e" || $14 != "_start" ||
                    $16 != "--fatal-warnings" || $18 != "--build-id=none" || $20 != "-o") reject()
                output=$22
                input=$24
                next
            }
            reject()
        }
        # The compiler writes its module into an anonymous temporary file.
        # Check the bytes as well as the absence of generated C file names.
        compiler && /^write/ && /#include|#define|#ifndef|typedef / { reject() }
        /^(open|creat)/ && / = [0-9]+$/ {
            if ($2 ~ /^\/lib\// || $2 ~ /^\/proc\// || $2 == "/dev/null") next
            if (compiler) {
                if ($2 == src && /O_RDONLY/) { print; source++; next }
                if ($2 == "/tmp" && /O_TMPFILE/) next
                if ($2 ~ /^\/work\/\.c100-llvm-[a-zA-Z0-9]+\/(program|module\.o)$/ && /O_RDONLY/) next
            }
            if (backend && $2 == object && /O_CREAT/) { created++; next }
            if (linker && $2 == output && /O_CREAT/) next
            if (linker && $2 == input && /O_RDONLY/) { print; opened++; next }
            reject()
        }
        END {
            if (bad || cc != 1 || source != 1 || llc+0 != need ||
                ld+0 != need || created+0 != need ||
                object != input || (need && !opened)) exit 1
        }
    ' "$work"/trace.*
}
compile() {
    expected=$1
    link=$2
    level=$3
    shift 3
    rm -rf "$work"
    mkdir "$work"
    status=0
    isolated /bin/strace -ff -qq -s 16384 -o /work/trace \
        -e trace=execve,execveat,open,openat,openat2,creat,write,writev /bin/c100 "$@" \
        >"$root/out" 2>"$root/err" || status=$?
    cat "$root/err" >&2
    test "$status" = "$expected"
    audit "$link" "$level" "$2"
}
compile 0 0 0 emit-llvm /src/midpoint.c100
grep -Fx 'module asm "_start:"' "$root/out"
grep -E '^define .*@c100_start\(' "$root/out"
# The ordinary checker accepts this program. The native subset must
# explicitly reject it before either downstream tool starts.
compile 0 0 0 check /src/foreign.c100
compile 1 0 0 build /src/foreign.c100 --native -o /work/program
grep -E '^/src/foreign\.c100:[0-9]+-[0-9]+: E0700$' "$root/err"
test ! -e "$work/program"
for level in 0 2; do
    for sample in midpoint rounding array owner overflow precondition; do
        compile 0 1 "$level" build "/src/$sample.c100" --native --opt "$level" \
            --print-result -o /work/program
        readelf -lW "$work/program" > "$root/segments"
        if grep -E 'INTERP|DYNAMIC' "$root/segments"; then exit 1; fi
        actual=0
        isolated /work/program > "$root/out" 2> "$root/err" || actual=$?
        cat "$root/err" >&2
        case "$sample" in
            midpoint|rounding|array|owner)
                test "$actual" = 0
                test ! -s "$root/err"
                printf '0\n' | cmp - "$root/out"
                ;;
            overflow|precondition)
                test "$actual" = 101
                test ! -s "$root/out"
                expected_trap='T0001 at [33,47)'
                if [ "$sample" = precondition ]; then expected_trap='T0004 at [51,68)'; fi
                printf '%s\n' "$expected_trap" | cmp - "$root/err"
                ;;
        esac
    done
done
echo 'Installed stage 3 passed isolated LLVM builds, strict rounding, traps, float arrays and owners and unsupported C import checks'
