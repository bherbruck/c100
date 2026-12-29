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
sh .github/test-backend-inputs.sh "$root"
name=c100-ir-linux-x86_64
archive=$(sh tools/package-ir.sh)
[ "$archive" = "build/$name.tar" ]
sha256sum "$archive"
tar -tvf "$archive" > "$root/members"
cat "$root/members"
awk '{print $1}' "$root/members" > "$root/modes"
tar -tf "$archive" > "$root/names"
# Cross-check the package adapter against both the full distribution's
# independent manifest and the standard modules in the source checkout.
awk '$2 ~ /^std\/.*[.]c100$/ {print $2}' tools/distribution.txt > "$root/standard"
for path in std/.c100 std/.*.c100 std/*.c100; do
    if [ -e "$path" ] || [ -L "$path" ]; then printf '%s\n' "$path"; fi
done > "$root/standard-actual"
cmp "$root/standard-actual" "$root/standard"
awk '$2 ~ /^tests\/cases\/.*[.]c100$/ || $2=="tests/manifest.json" {print $2}' tools/distribution.txt > "$root/corpus"
printf '%s\n' tests/cases/*.c100 tests/manifest.json | cmp - "$root/corpus"
[ -s "$root/standard" ]
cat > "$root/expected" <<EOF
$name/bin/c100
$name/bin/c100-fmt
$name/bin/c100-ir
$name/bin/c100-lsp
$name/bin/c100-plan
$name/compiler/seed.c100
$name/docs/direct-dist.md
$name/docs/seed-certificates.md
$name/docs/seed-editor.md
$name/docs/seed-format.md
$name/docs/seed-live-native.md
$name/docs/seed-mcp.md
$name/docs/seed-platform.md
$name/docs/seed-tls.md
$name/examples/base64.c100
$name/examples/binary.c100
$name/examples/channels.c100
$name/examples/chunked.c100
$name/examples/clock.c100
$name/examples/compress.c100
$name/examples/csv_fields.c100
$name/examples/fuzz.c100
$name/examples/gunzip.c100
$name/examples/http.c100
$name/examples/json_encode.c100
$name/examples/json_members.c100
$name/examples/json_pointer.c100
$name/examples/json_tokens.c100
$name/examples/lanes.c100
$name/examples/memory.c100
$name/examples/message.c100
$name/examples/midpoint.c100
$name/examples/modules.c100
$name/examples/modules.lock
$name/examples/network/datagrams.c100
$name/examples/network/frames.c100
$name/examples/network/loopback.c100
$name/examples/network/peer.c100
$name/examples/network/resolver.c100
$name/examples/network/secure.c100
$name/examples/packet.c100
$name/examples/packets.c100
$name/examples/parallel/batch.c100
$name/examples/parallel/try_map.c100
$name/examples/partial.c100
$name/examples/positions.c100
$name/examples/quarter.c100
$name/examples/radical.c100
$name/examples/ratios.c100
$name/examples/retry.c100
$name/examples/seed_library.c100
$name/examples/seed_tags.c100
$name/examples/unicode.c100
$name/examples/url.c100
$name/examples/wire.c100
$name/examples/ws.c100
EOF
while read -r path; do printf '%s/%s\n' "$name" "$path"; done < "$root/standard" >> "$root/expected"
while read -r path; do printf '%s/%s\n' "$name" "$path"; done < "$root/corpus" >> "$root/expected"
cat >> "$root/expected" <<EOF
$name/tools/direct.c100
$name/tools/editor.c100
$name/tools/format.c100
$name/tools/gzip.c100
$name/tools/ieee.c100
$name/tools/pack-ir.c100
$name/tools/package-ir.sh
$name/tools/package.c100
$name/tools/rounding.c100
EOF
cmp "$root/names" "$root/expected"
tar -C "$root" -xf "$archive"
install=$root/$name
for path in compiler/seed.c100 docs/direct-dist.md docs/seed-certificates.md docs/seed-editor.md docs/seed-format.md docs/seed-live-native.md docs/seed-mcp.md docs/seed-platform.md docs/seed-tls.md examples/network/datagrams.c100 examples/network/frames.c100 examples/network/loopback.c100 examples/network/peer.c100 examples/network/resolver.c100 examples/network/secure.c100 examples/parallel/batch.c100 examples/parallel/try_map.c100 std/*.c100 tests/cases/*.c100 tests/manifest.json tools/direct.c100 tools/editor.c100 tools/format.c100 tools/gzip.c100 tools/ieee.c100 tools/pack-ir.c100 tools/package-ir.sh tools/package.c100 tools/rounding.c100; do
    cmp "$path" "$install/$path"
done
# Check all shipped standalone samples, including those referenced only by
# the freestanding catalogue, independently of the package adapter.
for path in "$install"/examples/*.c100; do cmp "examples/${path##*/}" "$path"; done
cmp tools/direct.sh "$install/bin/c100"
[ -x "$install/bin/c100" ] && [ -x "$install/bin/c100-plan" ] || exit 1
[ -x "$install/bin/c100-lsp" ] && [ -x "$install/bin/c100-fmt" ] || exit 1
readelf -lW "$install/bin/c100-fmt" > "$root/formatter.elf"
if grep -E 'INTERP|DYNAMIC' "$root/formatter.elf"; then exit 1; fi
"$install/bin/c100-ir" --format-map < tools/format.c100 > "$root/format-map"
"$install/bin/c100-fmt" < "$root/format-map" > "$root/formatted"
cmp "$root/formatted" tools/format.c100
readelf -lW "$install/bin/c100-lsp" > "$root/editor.elf"
if grep -E 'INTERP|DYNAMIC' "$root/editor.elf"; then exit 1; fi
readelf -lW "$install/bin/c100-plan" > "$root/plan.elf"
if grep -E 'INTERP|DYNAMIC' "$root/plan.elf"; then exit 1; fi
# Independent host oracle for the generated validation module. Read the
# source distribution manifest, never the package adapter's list.
{
    printf '\000G0'
    while IFS= read -r path; do printf '%s\000' "$path"; done < "$root/standard"
    printf '\000'
} > "$root/catalog-input"
{
    printf 'module catalog;\n'
    while IFS= read -r path; do
        module=${path#std/}
        printf 'import std.%s;\n' "${module%.c100}"
    done < "$root/standard"
} > "$root/catalog-expected"
"$install/bin/c100-plan" --interpret < "$root/catalog-input" > "$root/catalog-source"
cmp "$root/catalog-expected" "$root/catalog-source"
# Rebuild the pin from the original checkout and compare the exact bytes.
"$install/bin/c100-ir" --lock-project < examples/modules.c100 3< examples 4< . > "$root/pin"
cmp "$root/pin" "$install/examples/modules.lock"
# A changed dependency must fail the locked build before any IR is published.
cp -R "$install" "$root/changed"
(
    cd "$root/changed"
    printf '\n' >> std/math.c100
    status=0
    bin/c100-ir --project-locked-print-result < examples/modules.c100 3< examples 4< . \
        5< examples/modules.lock > "$root/partial" 2> "$root/error" || status=$?
    [ "$status" = 1 ] && [ ! -s "$root/partial" ] || exit 1
    grep '^E0304 at ' "$root/error"
    # Unknown files and even an exact source reached through a symlink
    # must be rejected by the inventory check before starting a build.
    rejected() {
        status=0
        sh tools/package-ir.sh > "$root/stdout" 2> "$root/error" || status=$?
        [ "$status" = 2 ] && [ ! -s "$root/stdout" ] || exit 1
        grep -F "$1" "$root/error"
        [ ! -e "build/$name.tar" ]
    }
    cp tests/cases/zero.c100 tests/cases/zzz.c100
    rejected 'unexpected test source'
    mv tests/cases/zzz.c100 tests/cases/.hidden.c100
    rejected 'unexpected hidden test source'
    rm tests/cases/.hidden.c100
    mv tests/cases/zero.c100 missing
    rejected 'expected tests/cases/zero.c100'
    ln -s ../../missing tests/cases/zero.c100
    rejected 'invalid input tests/cases/zero.c100'
    rm tests/cases/zero.c100
    mv missing tests/cases/zero.c100
    cp std/math.c100 std/zzz.c100
    rejected 'unexpected standard source'
    mv std/zzz.c100 std/.hidden.c100
    rejected 'unexpected hidden standard source'
    mv std/.hidden.c100 std/.c100
    rejected 'unexpected hidden standard source'
    mv std/.c100 spare
    ln -s absent std/.dangling.c100
    rejected 'unexpected hidden standard source'
    rm std/.dangling.c100
    mv std/math.c100 original
    ln -s ../original std/math.c100
    rejected 'invalid input std/math.c100'
)
readelf -lW "$install/bin/c100-ir" > "$root/compiler.elf"
if grep -E 'INTERP|DYNAMIC' "$root/compiler.elf"; then exit 1; fi

# A stale template, substituted value or truncated block must not pass.
"$install/bin/c100-ir" --compiler < "$install/tools/pack-ir.c100" > "$root/pack.ll"
"${C100_LLC:-llc}" -filetype=obj -O=0 -o "$root/pack.o" - < "$root/pack.ll"
"${C100_LD:-ld}" -static -e _start --build-id=none --fatal-warnings -o "$root/pack" "$root/pack.o"
"$root/pack" < "$install/compiler/seed.c100" > "$root/packed"
cmp "$install/compiler/seed.c100" "$root/packed"
printf '    //|  %%test = add i32 1, 2\n    //|  ret i32 %%test\n' > "$root/plain"
"$root/pack" < "$root/plain" > "$root/example"
"$root/pack" --check < "$root/example"
sed 's/add i32/sub i32/' "$root/example" > "$root/edited"
sed -E 's/ir(Blob|Wide|Tail)\([0-9]*/ir\1(0/' "$root/example" > "$root/substituted"
for invalid in plain edited substituted; do
    status=0
    "$root/pack" --check < "$root/$invalid" > "$root/rejected" || status=$?
    [ "$status" = 1 ] && [ ! -s "$root/rejected" ] || exit 1
done
status=0
printf '    //|unfinished' | "$root/pack" > "$root/rejected" || status=$?
[ "$status" = 2 ] && [ ! -s "$root/rejected" ] || exit 1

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
reject '- a\n\00004194305\n'
reject '- a\n\00001\nAB'
reject '- a\n- b\n\00001\nA2\nB'
reject '- a\n- a\n\00000\n0\n'
reject '- b\n- a\n\00000\n0\n'
reject '- a/../b\n\00000\n'

# The private member operation emits one size and the very input it
# counted. Exercise the binary boundary and the empty member separately.
"$root/writer" --check < /dev/null > "$root/framed"
printf '0\n' | cmp - "$root/framed"
printf 'a\000\377b\n' | "$root/writer" --check > "$root/framed"
printf '5\na\000\377b\n' | cmp - "$root/framed"
status=0
"$root/writer" --check < "$root" > "$root/unpublished" || status=$?
[ "$status" = 2 ] && [ ! -s "$root/unpublished" ] || exit 1

# An archive stream can hold multiple members without increasing the
# language input budget or the limit on one member.
dd if=/dev/zero of="$root/large" bs=1048576 count=4 status=none
{ printf '%b' '- a\n- b\n\0000'; "$root/writer" --check < "$root/large"; printf '1\nB'; } > "$root/input"
{ printf '%b' '- a\n- b\n\00004194304\n'; cat "$root/large"; printf '1\nB'; } | cmp - "$root/input"
status=0
{ cat "$root/large"; printf X; } | "$root/writer" --check > "$root/unpublished" || status=$?
[ "$status" = 2 ] && [ ! -s "$root/unpublished" ] || exit 1
"$root/writer" --archive < "$root/input" > "$root/two.tar"
tar -xOf "$root/two.tar" a | cmp - "$root/large"
tar -xOf "$root/two.tar" b > "$root/member"
printf B | cmp - "$root/member"
# The member limit still applies in archive mode with all bytes present.
{ printf '%b' '- a\n\00004194305\n'; cat "$root/large"; printf X; } > "$root/oversize"
status=0
"$root/writer" --archive < "$root/oversize" > "$root/unpublished" || status=$?
[ "$status" = 2 ] && [ ! -s "$root/unpublished" ] || exit 1
for program in "$root/writer" "$install/bin/c100-fmt" "$install/bin/c100-ir" "$install/bin/c100-plan"; do
    status=0
    "$program" < "$root/input" > "$root/unpublished" || status=$?
    [ "$status" = 2 ] && [ ! -s "$root/unpublished" ] || exit 1
done
status=0
"$install/bin/c100-ir" --archive < examples/midpoint.c100 > "$root/unpublished" || status=$?
[ "$status" = 2 ] && [ ! -s "$root/unpublished" ] || exit 1

# Limit the image to the published inputs, adapter commands, observer
# and their dynamic dependencies. No source checkout is mounted.
base=$root/base
mkdir -p "$base/bin" "$base/lib" "$base/lib64" "$base/tmp" "$install/build" "$root/work"
mv "$install" "$base/install"
# A distinct, read-only source tree contains no stage, executable tool,
# precomputed pin or generated object. Build only from source paths in
# the direct distribution and the checkout version of the CLI adapter.
mkdir -p "$base/source/build" "$root/upgraded"
while IFS= read -r entry; do
    file=${entry#"$name/"}
    case $file in bin/*|examples/modules.lock) continue ;; esac
    mkdir -p "$base/source/${file%/*}"
    cp "$file" "$base/source/$file"
done < "$root/names"
cp tools/direct.sh "$base/source/tools/direct.sh"
cp "$archive" "$root/work/"
cp -L "${C100_LLC:-$(command -v llc)}" "$base/bin/llc"
cp -L "${C100_LD:-$(command -v ld)}" "$base/bin/ld"
for tool in sh mkdir mktemp rm cp mv cmp cat ln chmod flock stat id dd strace; do
    cp -L "$(command -v "$tool")" "$base/bin/$tool"
done
cp -L /lib64/ld-linux-x86-64.so.2 "$base/lib64/"
# Keep separate allowlists. A library used by a shell command or llc
# does not automatically become an input to a link.
record_libraries() {
    ldd "$1" > "$root/deps"
    while read -r lib arrow rest; do
        [ "$arrow" = '=>' ] || continue
        case "$lib" in *clang*|*Clang*) exit 1 ;; esac
        dep=${rest% (*}
        case "$dep" in /*) ;; *) exit 1 ;; esac
        if [ -f "$base/lib/$lib" ]; then
            cmp "$dep" "$base/lib/$lib"
        else
            # The optional optimizer must use the existing image.
            [ "${1##*/}" != opt ] || exit 1
            cp -L "$dep" "$base/lib/$lib"
        fi
        case ${1##*/} in
            ld|llc|opt) printf '/bin/%s /lib/%s\n' "${1##*/}" "$lib" >> "$root/backend-libraries" ;;
        esac
    done < "$root/deps"
}
for exe in "$base"/bin/*; do record_libraries "$exe"; done
chmod -R a+rX "$base"
tar -C "$base" -cf "$root/base.tar" .
image=$(docker import "$root/base.tar")
docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
    --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
    -e C100_LLC=/bin/llc -e C100_LD=/bin/ld -v "$root/work:/install/build" -w /install "$image" \
    /bin/strace -ff -qq -s 1024 -o build/trace -e trace=execve,execveat,open,openat,openat2,creat,fork,vfork,clone,clone3 \
    /bin/sh tools/package-ir.sh --check
cmp "$archive" "$root/work/$name.tar"
audit_rebuild() {
awk -v libraries="$root/backend-libraries" -f .github/backend-inputs.awk "${3:-$root/work}/$2".*
awk -F'"' -v self="$1" -v catalog="$root/standard" -v manifest="$root/expected" '
    BEGIN {
        while ((getline path < catalog) > 0) { known[path]=1; count++ }
        # Derive replay counts from the independent, byte-checked manifest.
        while ((getline path < manifest) > 0) {
            members++
            if (path ~ /[.]c100$/) sources++
            if (path ~ /^[^/]+\/examples\/.*[.]c100$/) examples++
        }
        if (!count || !sources || examples<=5) exit 1
    }
    # Compare each lock profile with the corresponding LLVM reads.
    # One extra ordinary lowering must see the entire standard catalog.
    function sameInputs(stage,locking,lowering,entries,frames,imports,extra, path) {
        if (replay[stage,locking]!=entries || replay[stage,lowering]!=entries+extra ||
            sampleFrames[stage,locking]!=frames || sampleFrames[stage,lowering]!=frames ||
            sampleTotal[stage,locking]!=imports || sampleTotal[stage,lowering]!=imports+extra*count) return 0
        for (path in known)
            if (profile[stage,lowering,path]!=profile[stage,locking,path]+extra ||
                profile[stage,locking,path]!=profile[2,locking,path]) return 0
        return 1
    }
    function allowed(path) {
        if (self) return path ~ /^\/proc\/self\/fd\/9\/rebuild\/(stage[123]|bin\/c100-(fmt|plan|lsp)|mid|modules|pack|gzip|package|compare-(c100-(fmt|plan|lsp)|pack|gzip|package))$/
        return path ~ /^build\/[.]ir-dist[.][A-Za-z0-9]+\/(first|bin\/c100-(fmt|ir|lsp|plan)|mid|modules|pack|gzip|package)$/
    }
    function reject() { print "Unexpected operation:", $0; bad=1 }
    FNR==1 { linker=compiler=first=formatter=verifier=libraryStage=sampleStage=framing=0 }
    framing && /^(execve|fork|vfork|clone)/ { reject() }
    /^execve/ {
        print
        if ($1!="execve(" || $0 !~ / = 0$/) reject()
        if ($2=="/bin/ld") {
            linker=1
            links++
            if (linked[$18]++) reject()
            if (NF!=21 || $4!=$2 || $6!="-static" || $8!="-e" || $10!="_start" ||
                $12!="--build-id=none" || $14!="--fatal-warnings" || $16!="-o" ||
                !allowed($18) ||
                $20!=$18 ".o") reject()
            input=$20
            output=$18
            next
        }
        if ($2=="/bin/llc") {
            backends++
            module=$12
            if (!sub(/[.]o$/, "", module) || assembled[module]++) reject()
            # Only the disposable first stage of a three-stage rebuild uses O0.
            level=(self && module=="/proc/self/fd/9/rebuild/stage1" ? "-O=0" : "-O=2")
            if (NF!=15 || $4!=$2 || $6!="-filetype=obj" || $8!=level || $10!="-o" ||
                !(allowed(module) || (self && module ~ /^\/proc\/self\/fd\/9\/rebuild\/catalog-stage[23]$/)) ||
                $14!="-") reject()
            next
        }
        if ($2 ~ /^\/bin\/(sh|mkdir|mktemp|rm|cp|cmp|cat)$/) next
        if (self==2 && $2=="/bin/ln") {
            if (NF!=13 || $4!="ln" || $6!="-T" || $8!="--" || $10!="/proc/self/fd/9/rebuild/output.gz" ||
                $12!="/proc/self/fd/7/c100-ir-linux-x86_64.tar.gz") reject()
            published++
            next
        }
        if (self==3 && $2=="/bin/chmod") {
            if (NF!=9 || $4!="chmod" || $6!="700" || $8!="/proc/self/fd/9/installation/bin/c100") reject()
            launchers++
            next
        }
        if (self==3 && $2=="/bin/mv") {
            if (NF!=13 || $4!="mv" || $6!="-nT" || $8!="--" || $10!="/proc/self/fd/9/installation" ||
                $12!="/proc/self/fd/7/standalone") reject()
            published++
            next
        }
        if ($2==(self>=2 ? "/install/bin/c100-ir" : "bin/c100-ir")) {
            if (NF!=7 || $4!=$2 || $6!="--compiler") reject()
            seed++
            verifier=1
            next
        }
        if (self && $2=="/install/bin/c100") {
            if ($4!=$2) reject()
            if (self==1 && (NF!=9 || $6!="self-rebuild" || $8!="--verify")) reject()
            if (self==2 && (NF!=15 || $6!="dist" || $8!="--from" || $10!="/source" ||
                $12!="-o" || $14!="/source/build/c100-ir-linux-x86_64.tar.gz")) reject()
            if (self==3 && (NF!=15 || $6!="self-rebuild" || $8!="--from" || $10!="/source" ||
                $12!="-o" || $14!="/source/build/standalone")) reject()
            commands++
            next
        }
        if (self && $2=="/install/bin/c100-plan") {
            if (NF!=5 || $4!=$2) reject()
            plans++
            next
        }
        if ((!self && allowed($2) && $2 !~ /\/c100-lsp$/) ||
            (self && $2 ~ /^\/proc\/self\/fd\/9\/rebuild\/(stage[123]|bin\/c100-(fmt|ir|plan)|mid|modules|pack|gzip|package|compare-package|compare-gzip|compare-pack)$/)) {
            if (self && $2 ~ /\/stage[123]$/) {
                if ($4!=$2 || ($6=="--eval" ? NF!=9 || $8!="--ir" : NF!=7)) reject()
                stage=substr($2,length($2))
                if (stage==1 && $6=="--compiler") one++
                else if (stage==2 && $6=="--compiler") two++
                else if (stage!=1 && ($6=="--tokens" || $6=="--check" || $6=="--eval" ||
                                     $6=="--test-interpret" || $6=="--test-print-result"))
                    replay[stage,$6]++
                else if (stage!=1 && ($6=="--lock-project" || $6=="--linux-loopback-lock" ||
                                      $6=="--linux-loopback-tls-lock" || $6=="--project-locked-emit-llvm" ||
                                      $6=="--linux-loopback-project-locked" ||
                                      $6=="--linux-loopback-tls-project-locked")) {
                    replay[stage,$6]++
                    sampleStage=stage
                    sampleMode=$6
                }
                else if (stage!=1 && $6=="--inventory-strict-locked") {
                    replay[stage,$6]++
                    libraryStage=stage
                    libraryMode=$6
                } else reject()
                if (!libraryStage && !sampleStage) verifier=1
            }
            generated++
            if ($2 ~ /\/bin\/c100-plan$/) {
                # Fixture joins read existing descriptors only.
                verifier=1
                if ($4!=$2) reject()
                if (NF==5) planChecks++
                else if (NF==7 && $6=="--interpret") publicationPlans++
                else if (NF==7 && $6=="--project-locked") caseLists++
                else if (NF==7 && $6=="--project") verdicts++
                else if (self && NF==7 && $6=="--lock-project") valueChecks++
                else if (NF==7 && $6=="--check-project-locked") summaries++
                else if (NF==7 && $6=="--editor-buffer") measures++
                else if (NF==7 && $6=="--format-map") fixtures++
                else reject()
            }
            if ($2 ~ /\/(compare-)?(package|gzip)$/) {
                if (NF!=7 || $4!=$2) reject()
                verifier=1
                if ($2 ~ /\/package$/ && $6=="--check") { framing=1; memberRuns++ }
                else if ($2 ~ /\/gzip$/ && $6=="--archive") vectorRuns++
                else if ($6!="--bundle") reject()
                else if ($2 ~ /\/compare-gzip$/) otherGzip++
                else if ($2 ~ /\/gzip$/) gzipRuns++
                else if ($2 ~ /\/compare-package$/) otherTar++
                else tarRuns++
            }
            if (self && $2 ~ /\/compare-pack$/) {
                if (NF!=7 || $4!=$2 || $6!="--archive") reject()
                verifier=1
                regenerated++
            }
            if ($2 ~ /\/pack$/) {
                if (NF!=7 || $4!=$2 || $6!="--archive") reject()
                verifier=1
                verified++
            }
            if ($2 ~ /\/bin\/c100-fmt$/) {
                if (NF!=7 || $4!=$2 || $6!="--check") reject()
                formatter=1
                fmtchecks++
            }
            if ($2 ~ /\/bin\/c100-ir$/) {
                compiler=1
                mode=$6
                if (mode=="--check-project") checks++
                else if (mode=="--eval-project") {
                    if (NF!=21 || $4!=$2 || $8!="replay_product" || $10!="64" || $12!="1" ||
                        $14!="17179869185" || $16 !~ /^4649966615260037120$/ || $18 !~ /^4649966615260037122$/ ||
                        $20 !~ /^469331376167347814[67]$/ || witnesses[$20]++) reject()
                    trials++
                }
                else if (mode=="--test-interpret" && NF==7 && $4==$2) suite++
                else if (mode=="--format-map") maps++
                else if (mode=="--lock-project" && NF==7 && $4==$2) lock++
                else if (mode=="--inventory-strict-locked" && NF==7 && $4==$2) strict++
                else if (mode=="--inventory-strict-locked" || mode=="--check-json") {
                    if (NF!=15 || $4!=$2 || $8!="1" || $10!="catalog.c100" || $12!="examples" || $14!=".") reject()
                    mode=(mode=="--check-json" ? "catalogGraph" : "catalogSummary")
                    catalogReview[mode]++
                }
                else if (mode=="--project-locked-print-result") locked++
                else if (mode!="--print-result" && mode!="--compiler") reject()
            }
            next
        }
        reject()
    }
    sampleStage && /^(open|creat)/ {
        if (!/flags=O_RDONLY/ || !/RESOLVE_BENEATH/ || !/RESOLVE_NO_SYMLINKS/) reject()
        if ($1=="openat2(3, " && $2=="frames.c100" &&
            sampleMode ~ /^--linux-loopback/ && / = [0-9]+$/) {
            sampleFrames[sampleStage,sampleMode]++
            next
        }
        if (!($2 in known)) reject()
        if ($1=="openat2(3, " && / = -1 ENOENT /) {
            if (probe[FILENAME,$2]++) reject()
            sampleProbes[sampleStage,$2]++
        } else if ($1=="openat2(4, " && / = [0-9]+$/) {
            if (probe[FILENAME,$2]!=1 || seenRead[FILENAME,$2]++) reject()
            sampleReads[sampleStage,$2]++
            sampleTotal[sampleStage,sampleMode]++
            profile[sampleStage,sampleMode,$2]++
            if (sampleMode=="--project-locked-emit-llvm" && ++perFile[FILENAME]==count)
                completeCatalog[sampleStage]++
        } else reject()
        next
    }
    libraryStage && /^(open|creat)/ {
        if (!($2 in known) || !/flags=O_RDONLY/ || !/RESOLVE_BENEATH/ ||
            !/RESOLVE_NO_SYMLINKS/) reject()
        # Resolution first checks the empty project namespace for std/.
        if ($1=="openat2(3, " && / = -1 ENOENT /)
            libraryProbes[libraryStage,libraryMode,$2]++
        else if ($1=="openat2(4, " && / = [0-9]+$/)
            libraryReads[libraryStage,libraryMode,$2]++
        else reject()
        next
    }
    (formatter || verifier) && /^(open|creat)/ { reject() }
    compiler && /^(open|creat)/ && / = [0-9]+$/ {
        if (mode=="--eval-project") {
            if (!/O_RDONLY/ || !/RESOLVE_BENEATH/ || !/RESOLVE_NO_SYMLINKS/) reject()
            if ($1=="openat2(3, " && $2=="tools/ieee.c100") ieee++
            else if ($1=="openat2(4, " && $2=="std/proof.c100") proofReads++
            else reject()
            next
        }
        if ($1!="openat2(4, " || !($2 in known) || !/O_RDONLY/ ||
            !/RESOLVE_BENEATH/ || !/RESOLVE_NO_SYMLINKS/) reject()
        if (mode=="--check-project" && !first++) checked[$2]++
        if (mode=="--lock-project") written[$2]++
        if (mode=="--inventory-strict-locked") proved[$2]++
        if (mode=="catalogGraph" || mode=="catalogSummary") catalogReads[mode,$2]++
        if (mode=="--project-locked-print-result") readlock[$2]++
    }
    linker && /^(open|creat)/ && / = [0-9]+$/ {
        if ($2 ~ /^\/lib\// || $2=="/dev/null") next
        if ($2==input && /O_RDONLY/) { reads++; next }
        if ($2==output) next
        reject()
    }
    END {
        for (path in known) {
            if (!checked[path]) { print "Missing standard root", path; bad=1 }
            if (proved[path]!=1 || written[path]!=readlock[path]+proved[path]) bad=1
            if (catalogReads["catalogGraph",path]!=1 || catalogReads["catalogSummary",path]!=1) bad=1
            if (path ~ /^std\/(math|core|search|slice)[.]c100$/ && readlock[path]!=1) bad=1
        }
        for (path in linked) if (!assembled[path]) bad=1
        if (trials!=2 || ieee!=2 || proofReads!=2) bad=1
        if (catalogReview["catalogGraph"]!=1 || catalogReview["catalogSummary"]!=1) bad=1
        if (planChecks!=(self ? 3 : 2) || publicationPlans!=5 ||
            measures!=1+26 || fixtures!=26 || caseLists!=1 || verdicts!=(self ? 28 : 26) || summaries!=1 || suite!=26) bad=1
        if (self && (commands!=1 || plans!=1 || one!=1 || two!=7 || regenerated!=1 ||
                     !linked["/proc/self/fd/9/rebuild/stage1"])) bad=1
        if (self) for (stage=2;stage<=3;stage++) {
            if (replay[stage,"--tokens"]!=sources || replay[stage,"--check"]!=26 || replay[stage,"--eval"]!=26 ||
                replay[stage,"--test-interpret"]!=26 || replay[stage,"--test-print-result"]!=26 ||
                replay[stage,"--inventory-strict-locked"]!=1 || completeCatalog[stage]!=1 ||
                !assembled["/proc/self/fd/9/rebuild/catalog-stage" stage]) bad=1
            if (!sameInputs(stage,"--lock-project","--project-locked-emit-llvm",examples-5,0,55,1) ||
                !sameInputs(stage,"--linux-loopback-lock","--linux-loopback-project-locked",4,2,5,0) ||
                !sameInputs(stage,"--linux-loopback-tls-lock","--linux-loopback-tls-project-locked",1,1,1,0)) bad=1
            for (path in known)
                if (!sampleReads[stage,path] || sampleProbes[stage,path]!=sampleReads[stage,path] ||
                    sampleReads[stage,path]!=sampleReads[2,path] ||
                    libraryProbes[stage,"--inventory-strict-locked",path]!=1 ||
                    libraryReads[stage,"--inventory-strict-locked",path]!=1) bad=1
        }
        if (published!=(self>=2 ? 1 : 0) || launchers!=(self==3 ? 1 : 0)) bad=1
        if (memberRuns!=members || vectorRuns!=1 || tarRuns!=1) bad=1
        if (gzipRuns!=(self ? 2 : 0) || otherGzip!=(self ? 1 : 0) || otherTar!=(self ? 1 : 0)) bad=1
        # Both later stages scan the entire installation and perform four
        # separate acceptance passes and lock every packaged example.
        if (valueChecks!=(self ? 26 : 0)) bad=1
        replays=2*(sources+4*26+2*examples)+26
        expected=self ? 17 : 10
        print "rebuild", self, "stages", one+two, "links", links, "objects", reads, "runs", generated, "plans", planChecks, "modules", checks
        if (bad || seed!=1 || links!=expected || reads!=expected || backends!=expected+(self ? 2 : 0) || verified!=(self ? 2 : 1) || maps!=1 || fmtchecks!=1 ||
            checks!=count+1 || lock!=2 || strict!=1 || locked!=1 || generated!=members+count+(self ? 39+replays : 19)+89+1+26+3) exit 1
    }
' "${3:-$root/work}/$2".*
}
audit_rebuild 0 trace
# Exercise the user-facing command inside the same offline, read-only
# installation. Audit every stage, duplicate tool build and link input.
docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
    --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
    -e C100_LLC=/bin/llc -e C100_LD=/bin/ld -e TMPDIR=/install/build \
    -v "$root/work:/install/build" -w /install "$image" \
    /bin/strace -ff -qq -s 1024 -o build/self -e trace=execve,execveat,open,openat,openat2,creat,fork,vfork,clone,clone3 \
    /install/bin/c100 self-rebuild --verify
audit_rebuild 1 self
# Upgrade from a trusted installed compiler and planner into an empty
# output mount. Apply exactly the same execution audit to both upgrades.
offline_upgrade() {
    output=$1
    shift
    docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
        --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
        --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
        -e C100_LLC=/bin/llc -e C100_LD=/bin/ld \
        -v "$output:/source/build" -w /source "$@" "$image" \
        /bin/strace -ff -qq -s 1024 -o build/upgrade -e trace=execve,execveat,open,openat,openat2,creat,fork,vfork,clone,clone3 \
        /install/bin/c100 dist --from /source -o "/source/build/$name.tar.gz"
    # Decode independently on the host after the offline build has exited.
    gzip -dc "$output/$name.tar.gz" > "$output/$name.tar"
    audit_rebuild 2 upgrade "$output"
}
offline_upgrade "$root/upgraded"
cmp "$archive" "$root/upgraded/$name.tar"
echo 'The extracted direct compiler reproduced the archive offline and rebuilt a clean source tree.'

# A direct installation from a checkout must have the same complete
# contents as the independent archive, including modes and generated pin.
output=$root/installed
mkdir "$output"
docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
    --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
    -e C100_LLC=/bin/llc -e C100_LD=/bin/ld \
    -v "$output:/source/build" -w /source "$image" \
    /bin/strace -ff -qq -s 1024 -o build/install -e trace=execve,execveat,open,openat,openat2,creat,fork,vfork,clone,clone3 \
    /install/bin/c100 self-rebuild --from /source -o /source/build/standalone
audit_rebuild 3 install "$output"
# Compare the original archive on the host. The image builder adjusted
# permissions on its own copy, so it cannot be the mode reference.
mkdir "$root/reference"
# The private installation uses umask 077. Apply it to the reference
# too, including when the CI host has an unusually permissive umask.
(umask 077 && tar --no-same-permissions -xf "$archive" -C "$root/reference")
installed_tree() {
    (cd "$1" && find . -mindepth 1 ! -type d -printf '%y %m %P\n' | LC_ALL=C sort)
}
installed_tree "$root/reference/$name" > "$root/layout"
installed_tree "$output/standalone" | cmp - "$root/layout"
diff -r --no-dereference "$root/reference/$name" "$output/standalone"
echo 'Installed checkout matched the cold archive byte for byte with the same executable modes.'

# Give the new source tree two independent observable changes. The
# compiler prefixes its version with + and only the new planner knows
# the test alias --rebuilt. Leave the trusted installation untouched.
mkdir "$root/revised" "$root/unpack"
awk '
    { print }
    /^i32 versionReport\(\) \{$/ { print "    irByte(43);"; changes++ }
    END { if (changes!=1) exit 1 }
' "$base/source/compiler/seed.c100" > "$root/seed.c100"
# triple() packs "--r", "ebu" and "ilt" in base 1000.
awk '
    { print }
    $0=="    // --help, --version" {
        print "    if (size==9 && a==45045114 && b==101098117 && c==105108116) { return SHOW_VERSION; }"
        changes++
    }
    END { if (changes!=1) exit 1 }
' "$base/source/tools/direct.c100" > "$root/direct.c100"
offline_upgrade "$root/revised" \
    -v "$root/seed.c100:/source/compiler/seed.c100:ro" \
    -v "$root/direct.c100:/source/tools/direct.c100:ro"
revised=$root/revised/$name.tar
tar -tf "$revised" > "$root/revised-names"
cmp "$root/expected" "$root/revised-names"
tar -tvf "$revised" > "$root/revised-members"
awk 'substr($1,1,1)!="-" { exit 1 } {print $1}' "$root/revised-members" > "$root/revised-modes"
cmp "$root/modes" "$root/revised-modes"
tar -C "$root/unpack" -xf "$revised"
while IFS= read -r entry; do
    file=${entry#"$name/"}
    case $file in
        compiler/seed.c100) cmp "$root/seed.c100" "$root/unpack/$entry" ;;
        tools/direct.c100) cmp "$root/direct.c100" "$root/unpack/$entry" ;;
        bin/c100-ir|bin/c100-plan)
            status=0
            cmp -s "$base/install/$file" "$root/unpack/$entry" || status=$?
            [ "$status" = 1 ] || exit 1 ;;
        *) cmp "$base/install/$file" "$root/unpack/$entry" ;;
    esac
done < "$root/expected"

# Exercise the extracted programs offline. Substitute one old executable
# at a time. Keep every candidate read-only, including the mixed pairs.
next=$root/unpack/$name/bin
mkdir -p "$root/mixed/compiler/bin" "$root/mixed/planner/bin"
cp "$next/c100" "$next/c100-plan" "$base/install/bin/c100-ir" "$root/mixed/compiler/bin/"
cp "$next/c100" "$base/install/bin/c100-plan" "$next/c100-ir" "$root/mixed/planner/bin/"
docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
    --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
    -v "$root/unpack/$name:/next:ro" -v "$root/mixed:/mixed:ro" -w /tmp "$image" /bin/sh -eu -c '
        /install/bin/c100 --version > old
        [ -s old ]
        printf + > expected
        cat old >> expected
        /next/bin/c100 --version > actual
        cmp expected actual
        /next/bin/c100 --rebuilt > actual
        cmp expected actual
        /mixed/compiler/bin/c100 --rebuilt > actual
        cmp old actual
        /mixed/planner/bin/c100 --version > actual
        cmp expected actual
        status=0
        /mixed/planner/bin/c100 --rebuilt > actual 2> error || status=$?
        [ "$status" = 2 ] && [ ! -s actual ] && [ -s error ]
    '
echo 'Offline source edits changed the compiler and planner and both stale substitutions were detected.'
sh .github/installed-proof-cache.sh "$root" "$image"
sh .github/installed-upgrade-cache.sh "$root" "$image"
sh .github/installed-matrix.sh "$root" "$image"

# Exercise the installed CLI separately from the repack. The clean
# project directory contains no checkout, compiler or prebuilt outputs.
cp .github/direct-commands.sh "$root/commands.sh"
exercise_cli() {
    project=$1
    requested=$2
    shift 2
    mkdir "$project"
    docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
        --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
        --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
        -e C100_LLC=/bin/llc -e C100_LD=/bin/ld -v "$project:/project" \
        -v "$root/commands.sh:/commands.sh:ro" -w /project "$@" "$image" \
        /bin/strace -ff -qq -s 1024 -o trace -e trace=execve,execveat,open,openat,openat2,creat,renameat2,fork,vfork,clone,clone3 \
        /bin/sh /commands.sh /install
    samples=$(printf '%s\n' "$base"/install/examples/*.c100 | wc -l)
    awk -v libraries="$root/backend-libraries" -f .github/backend-inputs.awk "$project"/trace.*
    awk -F'"' -v requested="$requested" -v samples="$samples" -v inventory="$root/standard" '
    BEGIN {
        while ((getline path < inventory)>0) { shipped[path]=1; modules++ }
        close(inventory)
    }
    function reject() { print "Unexpected CLI operation:", $0; bad=1 }
    # The replay copy, published bytes and final rename must agree on
    # one private directory under the held publication parent.
    function issueFile(path,leaf,  prefix) {
        prefix=path
        if (!sub(/^\/proc\/self\/fd\/5\/[.]c100[.][A-Za-z0-9]+\//, "", prefix) || prefix!=leaf) return 0
        prefix=substr(path,1,length(path)-length(leaf))
        if (!issueParent) issueParent=prefix
        return issueParent==prefix
    }
    function pinFile(path) {
        if (path !~ /^\/proc\/self\/fd\/5\/[.]c100[.][A-Za-z0-9]+\/product$/) return 0
        if (!pinProduct) pinProduct=path
        return pinProduct==path
    }
    /^renameat2/ && $4=="/proc/self/fd/5/my lock" {
        if (!pinFile($2) || $0 !~ /RENAME_NOREPLACE[)] = 0$/) reject()
        pinCommitted++
    }
    /^renameat2/ && $4=="/proc/self/fd/5/mid.cert" {
        if (!issueFile($2,"product") || $0 !~ /RENAME_NOREPLACE[)] = 0$/) reject()
        issueCommitted++
    }
    FNR==1 { linker=0; map=""; editor=formatter=planner=scan=nativeReview=lockedReview=0 }
    nativeReview && /^(open|creat)/ {
        if (!/O_RDONLY/ || !/RESOLVE_NO_SYMLINKS/ || !/RESOLVE_BENEATH/) reject()
        # A locked file launch rechecks either the local answer graph
        # or all four standard modules, probing the local root first.
        if (lockedReview && nativeReview==1 && $2!="answer.c100") {
            if ($2!=launchModule[int((lockedReview+1)/2)]) reject()
            if (lockedReview%2) {
                if ($1!="openat2(3, " || !/ = -1 ENOENT /) reject()
            } else if ($1!="openat2(4, " || !/ = [0-9]+$/) reject()
            if (++lockedReview==9) lockedModules++
            next
        }
        if (lockedReview>1) reject()
        if (nativeReview==1 && $1=="openat2(3, " && $2=="answer.c100" && / = [0-9]+$/) nativeReview++
        else if (nativeReview==2 && $1=="openat2(3, " && $2=="std/math.c100" && / = -1 ENOENT /) nativeReview++
        else if (nativeReview==3 && $1=="openat2(4, " && $2=="std/math.c100" && / = [0-9]+$/) {
            nativeReview++
            if (lockedReview) lockedLocal++
            else nativeGraphs++
        } else reject()
        next
    }
    scan && /^(open|creat)/ && / = [0-9]+$/ {
        if (scan==2 || $1!="openat2(4, " || !($2 in shipped) || !/O_RDONLY/ ||
            !/RESOLVE_NO_SYMLINKS/ || !/RESOLVE_BENEATH/) reject()
    }
    (formatter || planner) && /^(open|creat)/ { reject() }
    editor && /^(open|creat)/ && / = [0-9]+$/ {
        if (editor==2 && $2=="/install/bin/.." && /O_PATH/ && /O_NOFOLLOW/ && /O_DIRECTORY/) { catalogs++; next }
        if (editor==2 && $2=="/install" && /O_PATH/ && /O_NOFOLLOW/ && /O_DIRECTORY/) { roots++; next }
        if (editor==2 && $1=="openat2(4, " && $2=="examples/midpoint.c100" &&
            /O_RDONLY/ && /O_NOFOLLOW/ && /RESOLVE_NO_XDEV/ && /RESOLVE_NO_SYMLINKS/ && /RESOLVE_BENEATH/) {
            # Reopen the same name beneath the pinned root while the
            # original file descriptor is still held for comparison.
            if (documentFD[$NF]++) reject()
            documents++
            next
        }
        if ($2!="/install/bin/c100-ir" || $0 !~ /O_PATH/ || $0 !~ /O_NOFOLLOW/) reject()
        pins++
    }
    /^execveat/ {
        if ($0 ~ /^execveat\([0-9]+, "", \["c100-ir", "--editor-symbols"\], NULL, AT_EMPTY_PATH\) = 0$/) { symbols++; next }
        if ($0 !~ /^execveat\([0-9]+, "", \["c100-ir", "--editor-buffer"\], NULL, AT_EMPTY_PATH\) = 0$/) reject()
        editorBuffers++
        next
    }
    /^renameat2/ && $2=="/proc/self/fd/9/api" {
        if ($4 !~ /^\/proc\/self\/fd\/7\/ABI (debug|optimized)$/ ||
            $0 !~ /RENAME_NOREPLACE[)] = 0$/) reject()
        published++
    }
    /^execve/ {
        if ($1!="execve(" || $0 !~ / = 0$/) reject()
        if ($2=="/install/bin/c100") { commands++; next }
        if ($2=="/install/bin/c100-lsp") {
            if (NF==13 && $4==$2 && $6=="--mcp-library" && $8=="/install/bin/c100-ir" && $10=="/install" && $12=="/install/bin/..") {
                editor=2
                servers++
                next
            }
            if (NF!=9 || $4!=$2 || $6!="--lsp-library" || $8!="/install/bin/c100-ir") reject()
            editor=1
            editors++
            next
        }
        # Entry publication binds the held parent and all three tools in
        # one followed batch. The exact input batch must not dereference.
        if ($2=="/bin/stat" && $4=="stat" && $6=="--dereference") {
            if (NF!=21 || $8!="--printf=%n\\\\0%d %i %f %h %s %.9Y %.9Z\\\\n" || $10!="--" ||
                $12!="./." || $14!="/proc/self/fd/5" || $16!="/install/bin/c100" ||
                $18!="/install/bin/c100-plan" || $20!="/install/bin/c100-ir") reject()
            publicationTools++
            next
        }
        if ($2=="/bin/stat" && $4=="stat" && $6=="--printf=%n\\\\0%d %i %f %h %s %.9Y %.9Z\\\\n" && $8=="--") {
            if (NF==13 && $10=="/install/examples" && $12=="/install/examples/midpoint.c100") issueSources++
            else if (NF==13 && $10=="local $src" && $12=="entry\\nwith space $name.c100") pinSources++
            else if (NF==15 && $10=="." && $12=="entry\\nwith space $name.c100" &&
                $14=="/proc/self/fd/5/my lock") pinDestinations++
            else if (NF==11 && $10=="case.json") caseFacts++
            else if ($10=="/install/bin/c100" && $12=="/install/bin/c100-plan" && $14=="/install/bin/c100-ir") {
                if (NF==17 && $16=="./main.c100") saveFacts++
                else if (NF==19 && $16=="./main.c100" && $18=="case.json") replayFacts++
                else if (NF==17 && $16=="main.c100") resumeFacts++
                else reject()
            }
            else reject()
            next
        }
        if ($2=="/bin/stat" && $4=="stat" && $10=="--" && $8=="%d %i %f %h %s %.9Y %.9Z") {
            if (NF==13 && $6=="--format" && pinFile($12)) pinCandidates++
            else if (NF!=13 || $6!="-c") reject()
            else if (issueFile($12,"issued")) issueChecks++
            else if (issueFile($12,"product")) issueCandidates++
            else reject()
            next
        }
        if ($2=="/bin/dd" && $4=="dd" && $6 ~ /^if=\/proc\/self\/fd\/5\//) {
            if (NF==19 && issueFile(substr($6,4),"product") && $8 ~ /^of=/ && issueFile(substr($8,4),"issued") &&
                $10=="iflag=nofollow,nonblock,fullblock" && $12=="conv=excl" &&
                $14=="bs=8193" && $16=="count=1" && $18=="status=none") issueCopies++
            else if (NF!=15 || $8!="iflag=nofollow,nonblock,fullblock" || $10!="bs=8193" ||
                $12!="count=1" || $14!="status=none") reject()
            else if (issueFile(substr($6,4),"issued")) issueReplayReads++
            else if (issueFile(substr($6,4),"product")) issueOutputReads++
            else reject()
            next
        }
        if ($2=="/bin/mv" && $12=="/proc/self/fd/5/my lock") {
            if (NF!=13 || $4!="mv" || $6!="-Tn" || $8!="--" || !pinFile($10)) reject()
            pinMoves++
            next
        }
        if ($2=="/bin/mv" && $12=="/proc/self/fd/5/mid.cert") {
            if (NF!=13 || $4!="mv" || $6!="-Tn" || $8!="--" || !issueFile($10,"product")) reject()
            issueMoves++
            next
        }
        if ($2=="/bin/dd" && $4=="dd" && $6 ~ /^if=\/proc\/self\/fd\/7\/c100-native-[0-9]+$/) {
            if (NF!=19 || $8 !~ /^of=([.]\/)+[.]c100[.][A-Za-z0-9]+\/observed$/ ||
                $10!="iflag=nofollow,nonblock,fullblock" || $12!="conv=excl" ||
                $14!="bs=1536011" || $16!="count=1" || $18!="status=none") reject()
            cacheReads++
            next
        }
        if ($2=="/bin/dd" && NF==15 && $4=="dd" && $8=="iflag=nofollow,nonblock,fullblock" &&
            $12=="count=1" && $14=="status=none") {
            if ($10=="bs=1536011" && $6 ~ /^if=\/proc\/self\/fd\/7\/[.]c100[.][A-Za-z0-9]+\/record$/) staged++
            else if ($10=="bs=1536011" && $6 ~ /^if=([.]\/)+[.]c100[.][A-Za-z0-9]+\/observed$/) observed++
            else if ($10=="bs=512001" && $6 ~ /^if=([.]\/)+[.]c100[.][A-Za-z0-9]+\/product$/) products++
            else if ($10=="bs=512001" && $6=="if=@response file") committed++
            else reject()
            next
        }
        if ($2=="/bin/stat" && $4=="stat" && $6=="-L") {
            if ($8!="--printf=%n\\\\0%d %i %f %h %s %.9Y %.9Z\\\\n" || $10!="--" ||
                $12!="/install/bin/c100" || $14!="/install/bin/c100-ir" ||
                $16!="/install/bin/c100-plan" || $18!="/bin/llc" || $20!="/bin/ld" ||
                NF!=21+2*requested || (requested && $22!="/bin/opt")) reject()
            cacheIdentities++
            next
        }
        if ($2=="/bin/stat" && $4=="stat" && $6=="--printf=%n\\\\0%u %d %i %f %h %s %.9Y %.9Z\\\\n") {
            if ($8!="--" || $10!="/proc/self/fd/6/compiled code" || $12!="/proc/self/fd/7/.") reject()
            if (NF==13) cacheAbsent++
            else if (NF==15 && $14 ~ /^\/proc\/self\/fd\/7\/c100-native-[0-9]+$/) {
                if (cacheSlot!="" && cacheSlot!=$14) reject()
                cacheSlot=$14
                cacheSlots++
            } else reject()
            next
        }
        if ($2=="/bin/stat" && NF==13 && $4=="stat" && $6=="-c" && $10=="--") {
            if ($8=="%u:%h" && ($12 ~ /^\/proc\/self\/fd\/7\/[.]c100[.][A-Za-z0-9]+\/record$/ ||
                               $12 ~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/observed$/)) {
                cacheOwners++
                next
            }
        }
        if ($2=="/bin/dd" && $6=="if=case.json") {
            if (NF!=19 || $4!="dd" || $8 !~ /^of=([.]\/)+[.]c100[.][A-Za-z0-9]+\/(input|current)$/ ||
                $10!="iflag=nofollow,nonblock,fullblock" || $12!="conv=excl" ||
                $14!="bs=65536" || $16!="count=1" || $18!="status=none") reject()
            if ($8 ~ /\/input$/) caseInputs++
            else caseChecks++
            next
        }
        if ($2=="/bin/dd") {
            if (NF!=19 || $4!="dd" || ($6!="if=mid.cert" && $6!="if=bad.cert") ||
                $8 !~ /^of=([.]\/)+[.]c100[.][A-Za-z0-9]+\/guard[.]5([.]final)?$/ ||
                $10!="iflag=nofollow,nonblock,fullblock" || $12!="conv=excl" ||
                $14!="bs=8193" || $16!="count=1" || $18!="status=none") reject()
            if ($8 ~ /[.]final$/) {
                if ($6!="if=mid.cert") reject()
                revalidated++
            } else if ($6=="if=mid.cert") goodProof++
            else badProof++
            next
        }
        if ($2=="/bin/ln") {
            if (NF!=13 || $4!="ln" || $6!="-T" || $8!="--" ||
                $10 !~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/case$/ || $12!="case.json") reject()
            saved++
            next
        }
        if ($2=="/bin/flock" && NF==9 && $4=="flock" && $6=="-x" && $8=="7") { cacheLocks++; next }
        if ($2=="/bin/chmod" && NF==9 && $4=="chmod" && $6=="700" &&
            $8 ~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/product$/) { cacheHits++; next }
        if ($2=="/bin/id" && NF==7 && $4=="id" && $6=="-u") next
        if ($2=="/bin/stat" && $4=="stat" && ($6=="-Lc" || $6=="-c") && $10=="--" &&
            ($8=="%u:%a" || $8=="%d %i %s %y %z" || $8=="%h:%s")) next
        if ($2=="/install/bin/c100-fmt") {
            formatter=1
            if ($4!=$2) reject()
            if (NF!=9 || $6!="--format-project") reject()
            if ($8=="R") renders++
            else if ($8=="K") fmtchecks++
            else reject()
            next
        }
        if ($2=="/install/bin/c100-plan") {
            planner=1
            if ($6=="--compiler" && NF==7 && $4==$2) cachePlans++
            else if ($6=="--check-json" && NF==9 && $4==$2 && $8=="K") keySizes++
            else if ($6=="--check-json" && NF==9 && $4==$2 && $8=="W") productSizes++
            else if ($6=="--tokens") inspections++
            else if ($6=="--check" && NF==7 && $4==$2) taskResults++
            else if ($6=="--interpret" && NF==7 && $4==$2) projectPlans++
            else if ($6=="--lock-project" && NF==7 && $4==$2) reviewPlans++
            else if ($6=="--document" && NF==9 && $4==$2 && $8=="0") { queries++; scan=2 }
            else if ($6=="--editor-check" && NF==7 && $4==$2) banners++
            else if ($6=="--editor-symbols" && NF==7 && $4==$2) cases++
            else if ($6=="--project-locked" && NF==7 && $4==$2) caseLists++
            else if ($6=="--project" && NF==7 && $4==$2) verdicts++
            else if ($6=="--check-project" && NF==7 && $4==$2) translations++
            else if ($6=="--check-project-locked" && NF==7 && $4==$2) summaries++
            else if ($6=="--scan-graph" && NF==9 && $4==$2 && $8=="S") apiInputs++
            else if ($6=="--scan-graph" && NF==9 && $4==$2 && $8=="K") lockInventories++
            else if ($6=="--scan-graph" && NF==9 && $4==$2 && $8=="J") testInventories++
            else if ($6=="--scan-graph" && NF==9 && $4==$2 && $8=="P") replayDiagnostics++
            else if ($6=="--scan-graph" && NF==9 && $4==$2 && $8=="F") fuzzDiagnostics++
            else if ($6=="--scan-graph" && NF==9 && $4==$2 && $8=="E") finiteDiagnostics++
            else if ($6=="--editor-buffer" && NF==7 && $4==$2) measures++
            else if ($6=="--format-map" && NF==7 && $4==$2) fixtures++
            else plans++
            next
        }
        if ($2=="/install/bin/c100-ir") {
            compiles++
            if ($6=="--test-interpret" || $6=="--test-print-result") {
                if (NF!=7 || $4!=$2) reject()
                if ($6=="--test-interpret") boundedVM++
                else boundedNative++
            }
            if ($6=="--check-json" && ($10=="native" || $10=="locked")) {
                if ($4!=$2 || NF!=15 || $8!="1" || $12!="." || $14!=".") reject()
                nativeReview=1
                if ($10=="native") nativeChecks++
                else {
                    lockedReview=1
                    lockedChecks++
                    split("std/core.c100 std/slice.c100 std/math.c100 std/search.c100",launchModule," ")
                }
                next
            }
            if ($6=="--check-json" && $10=="entry") {
                if ($4!=$2 || NF!=15 || $8!="1" || $12!="." || $14!=".") reject()
                pinChecks++
                next
            }
            if ($6=="--replay-proof-project") {
                if ($4!=$2 || NF!=9 || $8!="midpoint") reject()
                fileReplays++
            }
            if ($6=="--replay-proof-project-locked" && $8=="midpoint@ordered-quotient-v1") {
                if ($4!=$2 || NF!=9) reject()
                pinnedProofs++
            }
            if ($6=="--version") {
                if (NF!=7 || $4!=$2) reject()
                identities++
                next
            }
            if ($6=="--bindings") {
                if (NF!=9 || $4!=$2 || $8!="1") reject()
                bindings++
                next
            }
            if ($6=="--bench") {
                candidate=$8
                if (NF!=11 || $4!=$2 || $8 !~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/original$/ ||
                    !sub(/original$/, "candidate", candidate) || $10!=candidate) reject()
                benchmarks++
                next
            }
            if ($6=="--document") {
                scan=1
                if (NF!=11 || $4!=$2 || $8!="0") reject()
                if ($10=="C") moduleScans++
                else if ($10=="E") sampleScans++
                else reject()
            }
            if ($6=="--test-case") {
                if ($4!=$2) reject()
                if (NF==9 && $8=="--interpret-project-locked") boundedProjects++
                else if (NF==15 && $8=="--eval-project" && $12=="--example") {
                    if (length($14)!=17 || $14 !~ /^r[0-9a-f]+$/) reject()
                    if ($10=="main") synchronous++
                    else if ($10=="example") asynchronous++
                    else reject()
                    scan=1
                }
                else {
                    if ($10!="--async" || $12!="verify" || $14!="--input-hex" || $16!="00ff") reject()
                    if (NF==17 && $8=="--eval-project-locked") interpretedTasks++
                    else if (NF==19 && $8=="--project-locked" && $18=="--print-result") nativeTasks++
                    else reject()
                }
                next
            }
            if ($6=="--eval-project" && $10=="--fuzz") {
                if ($4!=$2 || NF!=19 || $8!="midpoint" || $12!="1000" || $14!="84" ||
                    $16!="100000" || $18!="1") reject()
                plainFuzz++
                next
            }
            if ($6=="--eval-project" && $10=="--all") {
                if ($4!=$2 || NF!=13 || $8!="next" || $12!="100000") reject()
                plainFinite++
                next
            }
            if ($6=="--check-json" && $8=="0" && $10=="/install/examples/midpoint.c100") {
                if ($4!=$2 || NF!=15 || $12!="/install/examples" || $14!="/install/bin/..") reject()
                midpointChecks++
                next
            }
            if ($6=="--check-json" && $8=="0" && $10=="finite.c100") {
                if ($4!=$2 || NF!=15 || $12!="." || $14!="/install/bin/..") reject()
                finiteChecks++
                next
            }
            if ($6=="--eval-project-locked" && $8=="divide") {
                if ($4!=$2 || $10!="--fuzz") reject()
                if (NF==21 && $12=="--entry" && $14=="1000" && $16=="1" && $18=="100000" && $20=="1") caseSaves++
                else if (NF==31 && $12=="--entry" && $14=="1" && $16=="1" && $18=="100000" && $20=="4" &&
                    $22 ~ /^[0-9]+$/ && $24=="2" && $26=="46" && $28=="49" && $30=="0") caseReplays++
                else if (NF==29 && $12=="1" && $14=="1" && $16=="100000" && $18=="3" &&
                    $20 ~ /^[0-9]+$/ && $22=="2" && $24=="46" && $26=="49" && $28=="0") caseResumes++
                else reject()
                next
            }
            if ($6=="--check-project-locked") {
                if (NF!=7 || $4!=$2) reject()
                graphChecks++
                next
            }
            if ($6=="--check-json" && ($8=="(" || $8==")")) {
                if (NF!=15 || $4!=$2 || $8!=")" || $14!="/install/bin/..") reject()
                if ($10=="demo/tests/.first case.c100" && $12=="demo") demoProbes++
                else if ($10=="events/tests/reader.c100" && $12=="events") eventProbes++
                else reject()
                next
            }
            if ($6=="--check-json" && $8=="Y") {
                if (NF!=17 || $4!=$2 || $12!="events" || $14!="/install/bin/.." || $16!="verify") reject()
                if ($10=="events/main.c100") taskChecks++
                else if ($10=="/proc/self/fd/9/inputs/main.c100") taskReceipts++
                else reject()
                next
            }
            if ($8=="--async") {
                if ($4!=$2 || $10!="verify") reject()
                if ($6=="--project-locked" && NF==11) taskLocks++
                else if ($12!="--input-hex" || $14!="00ff") reject()
                else if ($6=="--eval-project-locked" && NF==15) taskCalls++
                else if ($6=="--project-locked" && NF==17 && $16=="--print-result") taskRuns++
                else reject()
                next
            }
            if ($6=="--eval-project" && $10=="--example") reject()
            if ($6=="--inventory-strict-locked" || $6=="--inventory-expired-locked") {
                if (NF!=15 || $4!=$2 || $8!="0" || $10!="services.c100" ||
                    $12!="." || $14!="/install/bin/..") reject()
                if ($6=="--inventory-strict-locked") strictChecks++
                else expiredChecks++
            }
            if ($6=="--format-map") maps++
            next
        }
        if ($2=="/bin/llc" && NF==7 && $4==$2 && $6=="--version") { llcVersions++; next }
        if ($2=="/bin/opt" && requested && NF==7 && $4==$2 && $6=="--version") { optVersions++; next }
        if ($2=="/bin/opt") {
            if (!requested || NF!=15 || $4!=$2 || $6!="-passes=default<O2>" ||
                $8!="-S" || $10!="-o" || $12!="-" || $14!="-") reject()
            passes++
            next
        }
        if ($2=="/bin/llc") {
            if ($10=="-relocation-model=pic") {
                if (NF!=19 || $4!=$2 || $6!="-filetype=obj" || $12!="-mtriple=x86_64-unknown-linux-gnu" ||
                    $14!="-o" || $16!="/proc/self/fd/9/module.o" || $18!="-") reject()
                pic++
            } else if (NF!=15 || $4!=$2 || $6!="-filetype=obj" || $10!="-o" ||
                $12 !~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/module[.]o$/ || $14!="-") reject()
            if ($8=="-O=0") debug++
            else if ($8=="-O=2") opt++
            else reject()
            next
        }
        if ($2=="/bin/ld") {
            linker=1
            links++
            if ($6=="-m") {
                map="/proc/self/fd/9/map"
                output="/proc/self/fd/9/api/libc100.so"
                input="/proc/self/fd/9/module.o"
                if (NF!=29 || $4!=$2 || $8!="elf_x86_64" || $10!="-shared" || $12!="-z" ||
                    $14!="defs" || $16!="--fatal-warnings" || $18!="--build-id=none" ||
                    $20!="--version-script" || $22!=map || $24!="-o" ||
                    $26!=output || $28!=input) reject()
                next
            }
            if (NF!=21 || $4!=$2 || $6!="-static" || $8!="-e" || $10!="_start" ||
                $12!="--build-id=none" || $14!="--fatal-warnings" || $16!="-o" ||
                $18 !~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/product$/) reject()
            output=$18
            input=output
            sub(/product$/, "module.o", input)
            if ($20!=input) reject()
            next
        }
        # Follow each entry and lock from snapshot through the final
        # comparison in the same scratch directory. Project lock creation
        # stages its own entry separately under /inputs/.
        if ($2=="/bin/cp" || $2=="/bin/cmp") {
            copy=($2=="/bin/cp")
            original=copy ? $10 : $12
            scratch=copy ? $12 : $10
            if ((original=="events/main.c100" || original=="task-pins/main.c100.lock") &&
                scratch!="/proc/self/fd/9/inputs/main.c100") {
                if (NF!=13 || $4!=(copy ? "cp" : "cmp") || $6!=(copy ? "-P" : "-s") || $8!="--") reject()
                if (original=="events/main.c100") {
                    if (!sub(/\/checked[.]c100$/, "", scratch)) reject()
                } else if (!sub(/\/proof[.]lock$/, "", scratch)) reject()
                if (scratch !~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+$/ || ++runInput[scratch,original,copy]!=1) reject()
                runStage[scratch]++
            }
            next
        }
        if ($2 ~ /^\/bin\/(sh|mkdir|mktemp|rm|cat|mv)$/) next
        if ($2=="./@response file" || $2 ~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/product$/) next
        reject()
    }
    linker && /^(open|creat)/ && / = [0-9]+$/ {
        if ($2==input && /O_RDONLY/) { reads++; next }
        if ($2==map && /O_RDONLY/) { scripts++; next }
        if ($2==output) next
        if ($2 ~ /^\/lib\// || $2=="/dev/null") next
        reject()
    }
    END {
        print commands, "commands,", plans, "plans,", compiles, "compiler runs,", links, "links,", passes+0, "optimizer calls"
        # A hit checks both tool snapshots and the cached executable.
        # A miss repeats its publication checks after the output rename.
        # Each cached build uses descriptor requests for the key, slot,
        # record, tool identity and product. A miss also checks the
        # committed product before inserting the record.
        # The compiler edit benchmark makes one separate --compiler call.
        # Saved, replayed and resumed trials also use --project to
        # validate the private diagnostic and report descriptors.
        # Five campaign reports use the planner. Offline fuzz and
        # enumeration each check the graph before and after the run.
        # Replay and resume each read the original case twice.
        # File proof replay adds one plan, two checks of the midpoint
        # graph and two distinct opens for replay of the same evidence.
        # Include the cache hit and the two rejected true/false optimizer
        # selections. Each consults llc before resolving an optimizer.
        # Proof issuance and the plain guarded check each verify one
        # receipt. Both pinned JSON checks verify the entry and summary.
        # The same descriptor reader replays every native test dispatch.
        # File lock takes two plans for successful publication and one
        # initial snapshot before the rejected source. Issuance adds two
        # more snapshots of the tools and the same output parent.
        # Each of the five lock publications verifies two raw
        # inventories. The two suite writers no longer start a second
        # planner to normalize the source listing on either pass.
        # The wide scanner handles four summaries and all final
        # probes. Each suite has one ordinary preflight before execution.
        # Snapshot the tools and inputs before and after all three
        # campaigns. Replay and resume also check immediately after
        # reading case.json. File mode probes its witness separately.
        trialFacts=saveFacts+replayFacts+resumeFacts+caseFacts
        baseProjectPlans=22+3-4+testInventories
        print projectPlans, "project plans,", reviewPlans, "descriptor plans,", cachePlans, "cache plans"
        for (dir in runStage) {
            if (runStage[dir]!=4) bad=1
            runSnapshots++
        }
        # One file check, two cached builds, two suite locks, one proof,
        # two guarded checks, two C libraries and both task launches.
        if (bad || runSnapshots!=taskRuns || graphChecks!=10+taskRuns ||
            editors!=1 || editorBuffers!=1 || pins!=2 || servers!=1 ||
            roots!=1 || catalogs!=1 || documents!=2 || symbols!=1 || commands<20 || plans!=commands || saved!=1 || cases!=2 ||
            identities!=1 || bindings!=1 || queries!=7 || synchronous!=26 || asynchronous!=4 || moduleScans!=queries*modules || sampleScans!=queries*samples ||
            goodProof!=1 || badProof!=1 || revalidated!=1 || pinnedProofs!=2 || fileReplays!=2 ||
            publicationTools!=5 || issueSources!=2 || pinSources!=2 || pinDestinations!=1 ||
            pinCandidates!=2 || pinChecks!=1 || pinMoves!=1 || pinCommitted!=1 ||
            issueChecks!=1 || issueCandidates!=1 || issueCopies!=1 || issueReplayReads!=1 ||
            issueOutputReads!=1 || issueMoves!=1 || issueCommitted!=1 ||
            strictChecks!=1 || expiredChecks!=1 ||
            plainFuzz!=1 || plainFinite!=1 || midpointChecks!=4 || finiteChecks!=2 ||
            replayDiagnostics!=fileReplays || fuzzDiagnostics!=plainFuzz || finiteDiagnostics!=plainFinite ||
            caseInputs!=2 || caseChecks!=2 || caseSaves!=1 || caseReplays!=1 || caseResumes!=1 ||
            boundedProjects!=1 || interpretedTasks!=1 || nativeTasks!=2 || taskResults!=2 ||
            testInventories!=4 || demoProbes!=2 || eventProbes!=6 ||
            reviewPlans!=1+1+2*2+boundedNative+5*cacheLocks+1+lockedChecks ||
            saveFacts!=2 || replayFacts!=3 || resumeFacts!=3 || caseFacts!=3 ||
            projectPlans!=trialFacts+baseProjectPlans+synchronous+asynchronous+5+2+1 ||
            taskChecks!=1 || taskReceipts!=1 || taskLocks!=1 || taskCalls!=1 || taskRuns!=2 ||
            !renders || !fmtchecks || maps!=renders+fmtchecks || !compiles || debug!=26 ||
            lockedChecks!=2 || lockedLocal!=1 || lockedModules!=1 ||
            nativeChecks!=2 || nativeGraphs!=nativeChecks ||
            cacheLocks!=2 || cacheHits!=1 || cachePlans!=5+5+1 || benchmarks!=1 ||
            keySizes!=2 || productSizes!=1 || apiInputs!=4 || lockInventories!=2*5 ||
            cacheIdentities!=4 || cacheAbsent!=3 || cacheSlots!=2 || cacheOwners!=3 ||
            cacheReads!=1 || staged!=2 || observed!=1 || products!=2 || committed!=1 ||
            llcVersions!=opt+1+2 || optVersions!=passes+requested || banners!=llcVersions+optVersions ||
            boundedVM!=78 || boundedNative!=52 || measures!=3*(1+26) || fixtures!=78 || caseLists!=3 || summaries!=3 ||
            verdicts!=boundedVM+boundedNative+caseSaves+caseReplays+caseResumes || translations!=boundedNative ||
            opt!=24 || passes!=requested*opt || links!=49 || reads!=links ||
            inspections!=6 || pic!=2 || scripts!=2 || published!=2) exit 1
    }
' "$project"/trace.*
}

# The baseline image never contains opt. Only the explicitly requested
# second run receives it. Use the same LLVM library closure as llc.
exercise_cli "$root/project" 0 -e C100_OPT=off
if [ -n "${C100_OPT:-}" ]; then
    cp -L "$C100_OPT" "$root/opt"
    chmod a+rx "$root/opt"
    record_libraries "$root/opt"
    exercise_cli "$root/optimized" 1 -v "$root/opt:/bin/opt:ro"
fi
# Exercise the real issue 4 layouts against a separate, audited ABI caller.
sh .github/installed-transform.sh "$root" "$image"
