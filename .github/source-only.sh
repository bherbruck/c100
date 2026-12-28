#!/bin/sh
# Build a committed Linux x86-64 checkout in a new mount and network
# namespace. The host supplies the compiler, headers, libraries, linker and
# a fixed set of utilities. Host executable directories are never mounted.
set -eu
root=$(mktemp -d)
image=
cleanup() {
    if [ -n "$image" ]; then docker image rm "$image" >/dev/null; fi
    rm -rf "$root"
}
trap cleanup EXIT
git archive --format=tar -o "$root/tree.tar" HEAD
mkdir "$root/source"
tar xf "$root/tree.tar" -C "$root/source"
clang=$(readlink -f "${C100_CLANG:-$(command -v clang)}")
resource=$("$clang" -print-resource-dir)
# Build a local, empty filesystem with the usr-merge symlinks. No
# registry image or network access is needed. Use a non-root UID so
# generated files belong to the caller.
mkdir "$root/base"
ln -s usr/bin "$root/base/bin"
ln -s usr/lib "$root/base/lib"
ln -s usr/lib64 "$root/base/lib64"
tar cf "$root/base.tar" -C "$root/base" .
image=$(docker import "$root/base.tar")
set -- docker run --rm -i --pull=never --read-only --network=none --cap-drop=ALL \
    --security-opt=no-new-privileges --user "$(id -u):$(id -g)" --tmpfs /tmp:exec \
    -v /usr/include:/usr/include:ro \
    -v /usr/lib/x86_64-linux-gnu:/usr/lib/x86_64-linux-gnu:ro \
    -v /usr/lib/gcc:/usr/lib/gcc:ro -v /usr/lib64:/usr/lib64:ro \
    -v "$resource:/opt/llvm/lib/clang/${resource##*/}:ro" \
    -v "$clang:/opt/llvm/bin/clang:ro" \
    -e PATH=/usr/bin -e LC_ALL=C -e HOME=/tmp \
    -e C100_CLANG=/opt/llvm/bin/clang
if [ -d /usr/lib/linux/uapi ]; then
    set -- "$@" -v /usr/lib/linux/uapi:/usr/lib/linux/uapi:ro
fi
if [ -d /usr/libexec/gcc ]; then
    set -- "$@" -v /usr/libexec/gcc:/usr/libexec/gcc:ro
fi
for name in sh cc as ld mkdir mv rm rmdir cmp; do
    set -- "$@" -v "$(readlink -f "$(command -v "$name")"):/usr/bin/$name:ro"
done
# Resolve the shared libraries of the trusted host Clang. In particular
# libclang-cpp may be a symlink into an unmounted toolchain directory.
ldd "$clang" > "$root/libraries"
while read -r name arrow resolved; do
    [ "$arrow" = "=>" ] || continue
    lib=${resolved% (*}
    case "$lib" in
        /*) set -- "$@" -v "$(readlink -f "$lib"):/opt/llvm/lib/$name:ro" ;;
        *) printf 'Unresolved Clang library %s\n' "$name" >&2; exit 1 ;;
    esac
done < "$root/libraries"
"$@" -e LD_LIBRARY_PATH=/opt/llvm/lib -v "$root/source:/src" -w /src "$image" /bin/sh -eu <<'CHECK'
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
build/c100 bootstrap --verify
cmp build/stage2 build/stage3
for stage in c100 stage1 stage2 stage3; do
    PATH="" "build/$stage" check tools/rounding.c100 --root . --json
done
build/c100 test --stage all
PATH='' build/c100 test --examples
PATH='' build/c100 fuzz examples/midpoint.c100 midpoint --runs 1000
PATH='' build/c100 prove examples/midpoint.c100 --strict --certify midpoint -o build/midpoint.cert
PATH='' build/c100 replay-proof examples/midpoint.c100 midpoint build/midpoint.cert
build/c100 dist
build/c100 dist --check
CHECK
