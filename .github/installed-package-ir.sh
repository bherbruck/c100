#!/bin/sh
# Repackage the extracted direct distribution without either bootstrap.
# Build the initial archive and inspect it on the trusted test host.
set -eu
export LC_ALL=C
root=$(mktemp -d)
image=
cleanup() {
    if [ -n "$image" ]; then docker image rm "$image" >/dev/null; fi
    rm -rf "$root"
}
trap cleanup EXIT
name=c100-ir-linux-x86_64
archive=$(sh tools/package-ir.sh)
[ "$archive" = "build/$name.tar" ]
sha256sum "$archive"
tar -tvf "$archive"
tar -tf "$archive" > "$root/names"
cat > "$root/expected" <<EOF
$name/bin/c100-ir
$name/compiler/seed.c100
$name/docs/direct-dist.md
$name/examples/midpoint.c100
$name/tools/package-ir.sh
$name/tools/package.c100
EOF
cmp "$root/names" "$root/expected"
tar -C "$root" -xf "$archive"
install=$root/$name
for path in compiler/seed.c100 docs/direct-dist.md examples/midpoint.c100 tools/package-ir.sh tools/package.c100; do
    cmp "$path" "$install/$path"
done
readelf -lW "$install/bin/c100-ir" > "$root/compiler.elf"
if grep -E 'INTERP|DYNAMIC' "$root/compiler.elf"; then exit 1; fi

# Exercise stream framing on the test host. An error after one complete
# member must still leave stdout empty. Include a valid binary member.
"$install/bin/c100-ir" --compiler < "$install/tools/package.c100" > "$root/writer.ll"
"${C100_LLC:-llc}" -filetype=obj -O=0 -o "$root/writer.o" - < "$root/writer.ll"
"${C100_LD:-ld}" -static -e _start --build-id=none --fatal-warnings -o "$root/writer" "$root/writer.o"
printf '+ x\n- y\n\0000\n4\na\000b\n' | "$root/writer" > "$root/test.tar"
tar -xOf "$root/test.tar" y > "$root/member"
printf 'a\000b\n' | cmp - "$root/member"
reject() {
    status=0
    printf '%b' "$1" | "$root/writer" > "$root/unpublished" || status=$?
    [ "$status" = 2 ] && [ ! -s "$root/unpublished" ] || exit 1
}
reject '- a\n'
reject '- a\n\0000\n'
reject '- a\n\0000-1\n'
reject '- a\n\000012345678\n'
reject '- a\n\00002097153\n'
reject '- a\n\00001\nAB'
reject '- a\n- b\n\00001\nA2\nB'
reject '- a\n- a\n\00000\n0\n'
reject '- b\n- a\n\00000\n0\n'
reject '- a/../b\n\00000\n'

# Limit the image to the published inputs, adapter commands, observer
# and their dynamic dependencies. No source checkout is mounted.
base=$root/base
mkdir -p "$base/bin" "$base/lib" "$base/lib64" "$base/tmp" "$install/build" "$root/work"
mv "$install" "$base/install"
cp "$archive" "$root/work/"
cp -L "${C100_LLC:-$(command -v llc)}" "$base/bin/llc"
cp -L "${C100_LD:-$(command -v ld)}" "$base/bin/ld"
for tool in sh mkdir mktemp rm cp mv cmp cat wc strace; do
    cp -L "$(command -v "$tool")" "$base/bin/$tool"
done
cp -L /lib64/ld-linux-x86-64.so.2 "$base/lib64/"
for exe in "$base"/bin/*; do
    ldd "$exe" > "$root/deps"
    while read -r lib arrow rest; do
        [ "$arrow" = '=>' ] || continue
        case "$lib" in *clang*|*Clang*) exit 1 ;; esac
        dep=${rest% (*}
        case "$dep" in /*) ;; *) exit 1 ;; esac
        if [ -f "$base/lib/$lib" ]; then
            cmp "$dep" "$base/lib/$lib"
        else
            cp -L "$dep" "$base/lib/$lib"
        fi
    done < "$root/deps"
done
chmod -R a+rX "$base"
tar -C "$base" -cf "$root/base.tar" .
image=$(docker import "$root/base.tar")
docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
    --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
    -e C100_LLC=/bin/llc -e C100_LD=/bin/ld -v "$root/work:/install/build" -w /install "$image" \
    /bin/strace -ff -qq -s 1024 -o build/trace -e trace=execve,execveat,open,openat,openat2,creat \
    /bin/sh tools/package-ir.sh --check
cmp "$archive" "$root/work/$name.tar"
awk -F'"' '
    function reject() { print "Unexpected operation:", $0; bad=1 }
    FNR==1 { linker=0 }
    /^execve/ {
        print
        if ($1!="execve(" || $0 !~ / = 0$/) reject()
        if ($2=="/bin/ld") {
            linker=1
            links++
            if (NF!=21 || $4!=$2 || $6!="-static" || $8!="-e" || $10!="_start" ||
                $12!="--build-id=none" || $14!="--fatal-warnings" || $16!="-o" ||
                $18 !~ /^build\/[.]ir-dist[.][A-Za-z0-9]+\/(first|bin\/c100-ir|mid|package)$/ ||
                $20!=$18 ".o") reject()
            input=$20
            output=$18
            next
        }
        if ($2=="/bin/llc") {
            backends++
            if (NF!=15 || $4!=$2 || $6!="-filetype=obj" || $8!="-O=2" || $10!="-o" ||
                $12 !~ /^build\/[.]ir-dist[.][A-Za-z0-9]+\/(first|bin\/c100-ir|mid|package)[.]o$/ ||
                $14!="-") reject()
            next
        }
        if ($2 ~ /^\/bin\/(sh|mkdir|mktemp|rm|cp|cmp|cat|wc)$/) next
        if ($2=="bin/c100-ir") { seed++; next }
        if ($2 ~ /^build\/[.]ir-dist[.][A-Za-z0-9]+\/(first|bin\/c100-ir|mid|package)$/) {
            generated++
            next
        }
        reject()
    }
    linker && /^(open|creat)/ && / = [0-9]+$/ {
        if ($2 ~ /^\/lib\// || $2 ~ /^\/proc\// || $2=="/dev/null") next
        if ($2==input && /O_RDONLY/) { reads++; next }
        if ($2==output) next
        reject()
    }
    END {
        if (bad || seed!=1 || links!=4 || reads!=4 || backends!=4 || generated!=5) exit 1
    }
' "$root"/work/trace.*
echo 'The extracted direct compiler reproduced the archive offline.'
