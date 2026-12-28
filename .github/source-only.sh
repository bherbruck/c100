#!/bin/sh
# Build a committed Linux x86-64 checkout in a new mount and network
# namespace. The host supplies the compiler, headers, libraries, linker and
# a fixed set of utilities. Host executable directories are never mounted.
set -eu
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
git archive --format=tar -o "$root/tree.tar" HEAD
mkdir "$root/source"
tar xf "$root/tree.tar" -C "$root/source"
clang=$(readlink -f "${C100_CLANG:-$(command -v clang)}")
resource=$("$clang" -print-resource-dir)
set -- bwrap --unshare-all --die-with-parent --new-session --clearenv \
    --proc /proc --dev /dev --tmpfs /tmp \
    --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind /usr/include /usr/include \
    --ro-bind /usr/lib/x86_64-linux-gnu /usr/lib/x86_64-linux-gnu \
    --ro-bind /usr/lib/gcc /usr/lib/gcc --ro-bind /usr/lib64 /usr/lib64 \
    --ro-bind "$resource" "/opt/llvm/lib/clang/${resource##*/}" \
    --ro-bind "$clang" /opt/llvm/bin/clang \
    --setenv PATH /usr/bin --setenv LC_ALL C --setenv HOME /tmp \
    --setenv C100_CLANG /opt/llvm/bin/clang
if [ -d /usr/lib/linux/uapi ]; then
    set -- "$@" --ro-bind /usr/lib/linux/uapi /usr/lib/linux/uapi
fi
if [ -d /usr/libexec/gcc ]; then
    set -- "$@" --ro-bind /usr/libexec/gcc /usr/libexec/gcc
fi
for name in sh cc as ld mkdir mv rm rmdir cmp; do
    set -- "$@" --ro-bind "$(readlink -f "$(command -v "$name")")" "/usr/bin/$name"
done
# Resolve the shared libraries of the trusted host Clang. In particular
# libclang-cpp may be a symlink into an unmounted toolchain directory.
ldd "$clang" > "$root/libraries"
while read -r name arrow resolved; do
    [ "$arrow" = "=>" ] || continue
    lib=${resolved% (*}
    case "$lib" in
        /*) set -- "$@" --ro-bind "$(readlink -f "$lib")" "/opt/llvm/lib/$name" ;;
        *) printf 'Unresolved Clang library %s\n' "$name" >&2; exit 1 ;;
    esac
done < "$root/libraries"
"$@" --setenv LD_LIBRARY_PATH /opt/llvm/lib --bind "$root/source" /src --chdir /src -- /bin/sh -eu <<'CHECK'
for tool in make gmake python python3; do
    if command -v "$tool"; then exit 1; fi
done
cc --version
"$C100_CLANG" --version
sh bootstrap/stage0.sh
build/c100 package --check-manifest
build/c100 rebuild
build/c100 rebuild
build/c100 rebuild --sanitize
ASAN_OPTIONS=detect_leaks=1 build/c100-sanitize test
build/c100 bootstrap
cmp build/stage2 build/stage3
build/c100 test --stage all
PATH='' build/c100 test --examples
PATH='' build/c100 fuzz examples/midpoint.c100 midpoint --runs 1000
PATH='' build/c100 prove examples/midpoint.c100 --strict --certify midpoint -o build/midpoint.cert
PATH='' build/c100 replay-proof examples/midpoint.c100 midpoint build/midpoint.cert
build/c100 dist
build/c100 dist --check
CHECK
