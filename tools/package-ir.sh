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
install_tree=
optimizer=
installed=
upgrade=
if [ "${1:-}" = --install ]; then
    [ "$#" -eq 3 ] || [ "$#" -eq 5 ] || fail 'invalid install request'
    upgrade=1
    installed=$2
    [ -n "$installed" ] || fail 'missing installation'
    shift 2
    set -- --self "$@"
fi
self=
dist=
if [ "$#" -eq 3 ] && [ "$1" = --dist ]; then
    dist=1
    installed=$2
    self=$3
    case $self in ''|*[!0-9\ ]*) fail 'invalid archive plan' ;; esac
elif { [ "$#" -eq 2 ] || [ "$#" -eq 4 ]; } && [ "$1" = --self ]; then
    if [ "$#" -eq 4 ]; then
        case $2 in '80 183 '*) ;; *) fail 'unexpected optimizer' ;; esac
        optimizer=$3
        C100_LLC=$4
    fi
    # Internal entry for bin/c100. Only numeric C100 plan actions.
    self=$2
    case $self in ''|*[!0-9\ ]*) fail 'invalid rebuild plan' ;; esac
elif [ "$#" -eq 2 ] && [ "$1" = --from-installed ]; then
    installed=$2
elif [ "$#" -eq 1 ] && [ "$1" = --check ]; then
    check=1
elif [ "$#" -eq 1 ] && [ "$1" = --install-tree ]; then
    install_tree=1
elif [ "$#" -ne 0 ]; then
    fail 'usage: sh tools/package-ir.sh [--check | --install-tree | --from-installed ABSOLUTE_DIR]'
fi
if [ -n "$installed" ]; then
    case $installed in /*) ;; *) fail 'expected absolute installation path' ;; esac
    for dir in "$installed" "$installed/bin"; do
        [ ! -L "$dir" ] && [ -d "$dir" ] || fail 'invalid installed directory'
    done
    for tool in "$installed/bin/c100-ir" "$installed/bin/c100-plan"; do
        [ ! -L "$tool" ] && [ -f "$tool" ] && [ -x "$tool" ] || fail 'missing installed tool'
    done
elif [ "${1:-}" = --from-installed ]; then
    fail 'missing installation'
fi
llc=${C100_LLC:-llc}
ld=${C100_LD:-ld}
name=c100-ir-linux-x86_64
out=build/$name.tar
if [ -n "$install_tree" ]; then
    [ ! -e "build/$name" ] && [ ! -L "build/$name" ] || fail 'installation already exists'
    [ ! -e bin ] && [ ! -L bin ] || fail 'expected a bootstrap source checkout'
fi
if [ -n "$self" ]; then
    # Direct adapter owns the private directory and cleanup, even if
    # the current installation is read-only.
    work=/proc/self/fd/9/rebuild
    mkdir "$work"
else
    [ ! -L build ] || fail "expected a regular build directory"
    mkdir -p build
    [ ! -L "$out" ] && { [ ! -e "$out" ] || [ -f "$out" ]; } || fail "invalid output"
    if [ "$check" = 1 ] && [ ! -f "$out" ]; then fail "missing $out"; fi
    work=$(mktemp -d build/.ir-dist.XXXXXXXX)
    trap 'rm -rf "$work"' EXIT
    trap 'exit 2' HUP INT TERM
fi
mkdir "$work/bin" "$work/compiler" "$work/docs" "$work/examples" "$work/examples/network" "$work/examples/parallel" "$work/std" "$work/tests" "$work/tests/cases" "$work/tools"

# Never collect paths from the environment or include an unknown source.
# Require the entire direct library to match this explicit, ordered set.
stdlib='std/async.c100
std/base64.c100
std/channels.c100
std/compress.c100
std/core.c100
std/csv.c100
std/dns.c100
std/fuzz.c100
std/http.c100
std/io.c100
std/json.c100
std/math.c100
std/mem.c100
std/net.c100
std/position.c100
std/proof.c100
std/real.c100
std/search.c100
std/slice.c100
std/stream.c100
std/test.c100
std/text.c100
std/url.c100
std/utf8.c100
std/workers.c100
std/ws.c100'
standard_inventory() {
    [ ! -L std ] && [ -d std ] || fail "invalid standard library"
    # A leading dot never matches '*'. The literal suffix alone needs
    # its own check. Include dangling links in the observed inventory.
    for file in std/.*.c100 std/.c100; do
        if [ -e "$file" ] || [ -L "$file" ]; then fail "unexpected hidden standard source"; fi
    done
    set -- std/*.c100
    for file in $stdlib; do
        if [ "$#" -eq 0 ] || [ "$1" != "$file" ]; then fail "expected $file"; fi
        shift
    done
    [ "$#" -eq 0 ] || fail "unexpected standard source"
}
standard_snapshot() {
    standard_inventory
    for file in $stdlib; do
        [ ! -L "$file" ] && [ -f "$file" ] &&
            cmp -s "$file" "$work/$file" || fail "changed standard source $file"
    done
}
standard_inventory
# Pin the shipped case inventory independently of the JSON being tested.
# Never let an omitted test and its removed manifest entry agree silently.
corpus='tests/cases/add_overflow.c100
tests/cases/and_skip.c100
tests/cases/assert.c100
tests/cases/bad_check.c100
tests/cases/bad_return.c100
tests/cases/bad_skip.c100
tests/cases/div_overflow.c100
tests/cases/group.c100
tests/cases/lex.c100
tests/cases/literal.c100
tests/cases/logic.c100
tests/cases/min.c100
tests/cases/mul_overflow.c100
tests/cases/neg_overflow.c100
tests/cases/or_skip.c100
tests/cases/order.c100
tests/cases/precedence.c100
tests/cases/rem_overflow.c100
tests/cases/remainder.c100
tests/cases/signed.c100
tests/cases/sub_overflow.c100
tests/cases/syntax.c100
tests/cases/unknown.c100
tests/cases/zero.c100
tests/cases/zero_div.c100
tests/cases/zero_rem.c100'
case_inventory() {
    [ -d tests ] && [ ! -L tests ] && [ -d tests/cases ] && [ ! -L tests/cases ] ||
        fail "invalid test directory"
    set -- tests/cases/*.c100
    for file in $corpus; do
        if [ "$#" -eq 0 ] || [ "$1" != "$file" ]; then fail "expected $file"; fi
        shift
    done
    [ "$#" -eq 0 ] || fail "unexpected test source"
    for file in tests/cases/.*.c100 tests/cases/.c100; do
        if [ -e "$file" ] || [ -L "$file" ]; then fail "unexpected hidden test source"; fi
    done
}
case_inventory
sources='compiler/seed.c100 docs/direct-dist.md docs/seed-certificates.md docs/seed-editor.md docs/seed-format.md docs/seed-live-native.md docs/seed-mcp.md docs/seed-platform.md docs/seed-tls.md'
# Top-level examples referenced by the installed discovery catalogue,
# ordered around the generated lock and the nested network examples.
samples='examples/base64.c100
examples/binary.c100
examples/channels.c100
examples/chunked.c100
examples/clock.c100
examples/compress.c100
examples/csv_fields.c100
examples/fuzz.c100
examples/gunzip.c100
examples/http.c100
examples/json_encode.c100
examples/json_members.c100
examples/json_pointer.c100
examples/json_tokens.c100
examples/lanes.c100
examples/memory.c100
examples/message.c100
examples/midpoint.c100
examples/modules.c100'
more_samples='examples/packet.c100
examples/packets.c100
examples/parallel/batch.c100
examples/parallel/try_map.c100
examples/partial.c100
examples/positions.c100
examples/quarter.c100
examples/radical.c100
examples/ratios.c100
examples/retry.c100
examples/seed_library.c100
examples/seed_tags.c100
examples/unicode.c100
examples/url.c100
examples/wire.c100
examples/ws.c100'
tools='tools/direct.c100 tools/editor.c100 tools/format.c100 tools/gzip.c100 tools/ieee.c100 tools/pack-ir.c100 tools/package-ir.sh tools/package.c100 tools/rounding.c100'
pin=examples/modules.lock
network='examples/network/datagrams.c100 examples/network/frames.c100 examples/network/loopback.c100 examples/network/peer.c100 examples/network/resolver.c100 examples/network/secure.c100'
[ -d examples ] && [ ! -L examples ] || fail "invalid examples directory"
files="$sources $samples $pin $network $more_samples $stdlib $corpus tests/manifest.json $tools"
inputs="$sources $samples $network $more_samples $corpus tests/manifest.json $tools"
# Bind staged data to the checkout through publication. A source upgrade
# generates a pin. Only an installed repack consumes the existing pin.
source_snapshot() {
    standard_snapshot
    case_inventory
    [ -d examples ] && [ ! -L examples ] || fail 'invalid examples directory'
    for file in $inputs; do
        [ ! -L "${file%/*}" ] && [ ! -L "$file" ] && [ -f "$file" ] &&
            cmp -s "$file" "$work/$file" || fail "changed package input $file"
    done
}
release_snapshot() {
    source_snapshot
    [ ! -L "${adapter%/*}" ] && [ ! -L "$adapter" ] && [ -f "$adapter" ] &&
        cmp -s "$adapter" "$work/bin/c100" || fail "changed package input $adapter"
    if [ "$adapter" = bin/c100 ]; then
        [ ! -L "$pin" ] && [ -f "$pin" ] &&
            cmp -s "$pin" "$work/$pin" || fail "changed package input $pin"
    fi
}
for file in $inputs $stdlib; do
    [ ! -L "${file%/*}" ] && [ ! -L "$file" ] && [ -f "$file" ] || fail "invalid input $file"
    cp -P "$file" "$work/$file"
    [ ! -L "$work/$file" ] && [ -f "$work/$file" ] || fail "invalid copy $file"
done
# Detect a change during staging before running a compiler.
source_snapshot

# Use stdin and a fixed target to avoid including a random temporary
# source name in the ELF. Keep the complete IR for comparison.
assemble() {
    [ -s "$1.ll" ] || fail "missing LLVM IR $1"
    module=$1.ll
    level=2
    # The three-stage plan uses stage 1 just once to translate the
    # staged seed. A two-generation repack compares its first compiler
    # too, so it must retain the release flags for both generations.
    if [ "$1" = "$work/stage1" ]; then
        level=0
    elif [ -n "$optimizer" ] && { [ "$1" = "$work/stage2" ] || [ "$1" = "$work/stage3" ]; }; then
        "$optimizer" '-passes=default<O2>' -S -o - - < "$module" > "$1.opt.ll" ||
            fail 'compiler optimization failed'
        module=$1.opt.ll
        [ -s "$module" ] || fail 'empty optimized compiler module'
    fi
    "$llc" -filetype=obj "-O=$level" -o "$1.o" - < "$module"
    [ -f "$1.o" ] && [ ! -L "$1.o" ] && [ -s "$1.o" ] || fail "missing object $1"
    "$ld" -static -e _start --build-id=none --fatal-warnings -o "$1" "$1.o"
    [ -f "$1" ] && [ ! -L "$1" ] && [ -x "$1" ] && [ -s "$1" ] || fail "missing executable $1"
}
compare_module() {
    for ext in .ll .o ''; do
        cmp "$1$ext" "$2$ext" >&2 || fail "self-rebuild mismatch ${2##*/}$ext"
    done
}
# Use the same private input snapshots for both generations. Keep the
# streams separate, including the diagnostics of expected rejections.
# Send both statuses and output presence to the rebuilt planner.
# The adapter still compares complete streams, including diagnostics.
compare_replay() {
    case $1 in
        T) mode=--tokens ;; C) mode=--check ;;
        D) mode=--eval ;;
        I) mode=--test-interpret ;; L) mode=--test-print-result ;;
        G) mode=--lock-project ;; g) mode=--project-locked-emit-llvm ;;
        N) mode=--linux-loopback-lock ;; n) mode=--linux-loopback-project-locked ;;
        S) mode=--linux-loopback-tls-lock ;; s) mode=--linux-loopback-tls-project-locked ;;
        *) fail 'unknown replay operation' ;;
    esac
    # Keep each lock until its own compiler has consumed it on fd 5.
    result=out
    case $1 in G|N|S) result=pin ;; esac
    printf '%s' "$1" >> "$work/replay"
    for generation in stage2 stage3; do
        status=0
        case $1 in
            D)
                "$work/$generation" "$mode" --ir < "$work/$fixture" \
                    > "$work/$generation.out" 2> "$work/$generation.err" || status=$? ;;
            G|N|S)
                "$work/$generation" "$mode" < "$work/$fixture" \
                    3< "$work/${fixture%/*}" 4< "$work" \
                    > "$work/$generation.pin" 2> "$work/$generation.err" || status=$? ;;
            g|n|s)
                "$work/$generation" "$mode" < "$work/$fixture" \
                    3< "$work/${fixture%/*}" 4< "$work" 5< "$work/$generation.pin" \
                    > "$work/$generation.out" 2> "$work/$generation.err" || status=$? ;;
            *)
                "$work/$generation" "$mode" < "$work/$fixture" \
                    > "$work/$generation.out" 2> "$work/$generation.err" || status=$? ;;
        esac
        [ "$status" = "$2" ] || fail "self-rebuild mismatch $generation $mode $fixture (status $status)"
        # The planner needs both presence bits, even for a silent check.
        # Compare every nonempty stream. Two readable empty regular files
        # already agree, without a separate process.
        printf '%s' "$status" >> "$work/replay"
        for part in "$result" err; do
            stream=$work/$generation.$part
            [ -f "$stream" ] && [ ! -L "$stream" ] && [ -r "$stream" ] ||
                fail "self-rebuild mismatch $fixture $mode $part"
            present=-
            if [ -s "$stream" ]; then present=+; fi
            printf '%s' "$present" >> "$work/replay"
            if [ "$generation" = stage3 ] &&
                { [ "$present" = + ] || [ -s "$work/stage2.$part" ]; }; then
                cmp "$work/stage2.$part" "$stream" >&2 ||
                    fail "self-rebuild mismatch $fixture $mode $part"
            fi
        done
    done
    if [ "$1" = I ]; then
        printf '\000Z%s\000%s\n' "${fixture#tests/cases/}" "$status" > "$work/value"
        "$work/bin/c100-plan" --lock-project < "$work/value" 3< "$work/tests/manifest.json" \
            4< "$work/$fixture" 5< "$work/stage3.out" 6< "$work/stage3.err" \
            >> "$work/replay" || fail "self-rebuild mismatch $fixture interpreter result"
    fi
}
replay_inventory() {
    printf '\000%s' "$1"
    for source in $files; do printf '%s\000' "$source"; done
    printf '\000'
}
compare_cases() (
    # The rebuilt planner supplies modes and expected statuses, never
    # paths. Each step runs twice before its transcript can be accepted.
    set -f
    replay_inventory P | "$work/bin/c100-plan" --project 3< "$work/tests/manifest.json" \
        > "$work/routes" || fail 'invalid replay inventory'
    replay_inventory B > "$work/replay"
    exec < "$work/routes"
    for fixture in $files $corpus; do
        IFS= read -r route || fail 'incomplete replay schedule'
        if [ "$route" = - ]; then continue; fi
        printf '%s\000' "${fixture#tests/cases/}" >> "$work/replay"
        rejection=
        for step in $route; do
            compare_replay "${step%"${step#?}"}" "${step#?}"
            # All rejecting modes must emit the same primary diagnostic.
            if [ "$status" = 1 ]; then
                if [ -z "$rejection" ]; then
                    rejection=$work/rejection
                    cp "$work/stage3.err" "$rejection"
                else
                    cmp "$rejection" "$work/stage3.err" >&2 || fail "self-rebuild mismatch $fixture rejection"
                fi
            fi
        done
    done
    IFS= read -r end && [ "$end" = + ] || fail 'missing replay trailer'
    if IFS= read -r extra || [ -n "$extra" ]; then fail 'trailing replay data'; fi
)
link_module() {
    assemble "$1"
    [ -n "$self" ] || return 0
    # Produce a second, independent artifact from the same source
    # snapshot using stage 2. Keep each compiler's outputs separate.
    case $1 in
        "$work/bin/c100-plan") tool=direct ;;
        "$work/bin/c100-lsp") tool=editor ;;
        "$work/bin/c100-fmt") tool=format ;;
        # Stage 2 already built the generator used to produce stage 3.
        "$work/pack") compare_module "$work/compare-pack" "$1"; return ;;
        "$work/package") tool=package ;;
        "$work/gzip") tool=gzip ;;
        "$work/mid"|"$work/modules") return 0 ;;
        *) fail "unverified tool $1" ;;
    esac
    other=$work/compare-${1##*/}
    "$stage2" --compiler < "$work/tools/$tool.c100" > "$other.ll"
    assemble "$other"
    compare_module "$other" "$1"
}

# PKE1 rewrites every generated policy block from the checked C100
# functions in the packer's LLVM module. Never update the source snapshot.
runtime_frame() {
    printf '%s' "$1" > "$work/templates"
    cat "$src" >> "$work/templates"
    printf '\000' >> "$work/templates"
    cat "$2.ll" >> "$work/templates"
    printf '\000END1' >> "$work/templates"
}
regenerate_runtime() {
    runtime_frame PKE1 "$1"
    "$1" --archive < "$work/templates" > "$2" 2> "$work/runtime.err" ||
        fail 'runtime regeneration failed'
    [ ! -s "$work/runtime.err" ] && cmp "$src" "$2" >&2 ||
        fail 'self-rebuild mismatch regenerated runtime'
}

src=$work/compiler/seed.c100
compiler=$work/bin/c100-ir
[ ! -L bin ] && [ ! -L bin/c100-ir ] || fail "invalid compiler path"
if [ -n "$installed" ] && { [ -n "$dist" ] || [ -n "$upgrade" ]; }; then
    adapter=tools/direct.sh
elif [ -n "$installed" ]; then
    # Bootstrap a trusted source checkout with the installed planner and
    # compiler only. No local stage or lock is an input to this operation.
    adapter=tools/direct.sh
    printf '%s\000' self-rebuild -o NEW_DIR '' | "$installed/bin/c100-plan" > "$work/request"
    printf '\n' >> "$work/request"
    IFS= read -r plan < "$work/request" || fail "missing rebuild plan"
    case $plan in
        '3 0 0 3 '*\ ) self=${plan#'3 0 0 3 '}; self=${self% } ;;
        *) fail 'invalid installed planner response' ;;
    esac
    case $self in ''|*[!0-9\ ]*) fail 'invalid installed rebuild actions' ;; esac
    printf '3 0 0 3 %s \n' "$self" | cmp - "$work/request" >&2 || fail 'trailing plan data'
elif [ -e bin/c100-ir ] || [ -n "$self" ]; then
    [ -f bin/c100-ir ] && [ ! -L "$pin" ] && [ -f "$pin" ] || fail "missing direct compiler or pin"
    adapter=bin/c100
else
    [ ! -L build/stage3 ] && [ -f build/stage3 ] || fail "invalid stage 3"
    adapter=tools/direct.sh
fi
[ ! -L "$adapter" ] && [ -f "$adapter" ] || fail "invalid command adapter"
cp -P "$adapter" "$work/bin/c100"
[ ! -L "$work/bin/c100" ] && [ -s "$work/bin/c100" ] || fail "invalid command adapter"
if [ -n "$self" ]; then
    current=bin/c100-ir
    if [ -n "$installed" ]; then current=$installed/bin/c100-ir; fi
    count=0
    state=start
    for action in $self; do
        case $state/$action in
            start/80)
                if [ -n "$optimizer" ]; then state=optimize; else state=compile; fi ;;
            optimize/183) state=compile ;;
            compile/81)
                count=$((count+1))
                [ "$count" -le 3 ] || fail 'too many rebuild stages'
                previous=$current
                current=$work/stage$count
                if [ "$count" = 3 ]; then
                    # Build the actual release compiler from the regenerated
                    # source. The checked-in copy remains an independent gate.
                    "$previous" --compiler < "$work/tools/pack-ir.c100" > "$work/compare-pack.ll"
                    assemble "$work/compare-pack"
                    regenerate_runtime "$work/compare-pack" "$work/runtime-stage2.c100"
                    "$previous" --compiler < "$work/runtime-stage2.c100" > "$current.ll"
                else
                    "$previous" --compiler < "$src" > "$current.ll"
                fi
                assemble "$current" ;;
            compile/82)
                [ "$count" = 3 ] || fail 'incomplete rebuild'
                if [ -n "$optimizer" ]; then
                    cmp "$previous.opt.ll" "$current.opt.ll" >&2 || fail 'self-rebuild mismatch optimized IR'
                fi
                compare_module "$previous" "$current"
                stage2=$previous
                cp -P "$current" "$compiler"
                state=compare ;;
            compare/83) state=tools ;;
            tools/84|tools/85) finish=$action; state=ready ;;
            *) fail 'invalid rebuild action' ;;
        esac
    done
    if [ -n "$installed" ] && [ "${finish:-}" != 85 ]; then fail 'missing publish action'; fi
    [ "$state" = ready ] || fail 'incomplete rebuild plan'
else
    if [ -e bin/c100-ir ]; then
        bin/c100-ir --compiler < "$src" > "$work/first.ll"
    else
        build/stage3 emit-llvm "$src" --compiler > "$work/first.ll"
    fi
    link_module "$work/first"
    "$work/first" --compiler < "$src" > "$compiler.ll"
    link_module "$compiler"
    compare_module "$work/first" "$compiler"
fi

# Check readable emitter templates against the generated values. Compile
# this verifier from the included source, without a prebuilt generator.
"$compiler" --compiler < "$work/tools/pack-ir.c100" > "$work/pack.ll"
link_module "$work/pack"
# Independently reproduce the source with the final compiler and
# generator. Keep silent PKC1 validation on the original pair as well.
if [ -n "$self" ]; then
    regenerate_runtime "$work/pack" "$work/runtime-stage3.c100"
    cmp "$work/runtime-stage2.c100" "$work/runtime-stage3.c100" >&2 ||
        fail 'self-rebuild mismatch runtime generations'
fi
runtime_frame PKC1 "$work/pack"
"$work/pack" --archive < "$work/templates" > "$work/verified" || fail "stale policy or LLVM templates"
[ ! -s "$work/verified" ] || fail "unexpected template verifier output"

# Build the installed command planner from its source, then check a
# representative invocation before creating the distribution.
"$compiler" --compiler < "$work/tools/direct.c100" > "$work/bin/c100-plan.ll"
link_module "$work/bin/c100-plan"
printf '%s\000' run main.c100 --locked pin --print-result --opt 2 '' |
    "$work/bin/c100-plan" > "$work/plan"
printf '7 0 4 0 291 7 9 10 12 ' | cmp - "$work/plan" || fail "invalid command plan"

if [ -n "$self" ]; then
    # Both rebuilds of the new planner have already matched. Require a
    # complete stage transcript tied to this private manifest.
    compare_cases
    "$work/bin/c100-plan" --project < "$work/replay" 3< "$work/tests/manifest.json" \
        > "$work/verdict" || fail 'self-rebuild mismatch stage transcript'
    printf 'ok\n' | cmp - "$work/verdict" >&2 || fail 'missing stage verdict'
    if [ "$finish" = 84 ]; then set -- --verify; header='2 0 0 0'
    else set -- -o NEW_DIR; header='3 0 0 3'; fi
    if [ -n "$optimizer" ]; then
        set -- --opt 2 "$@"
        if [ "$finish" = 84 ]; then header='4 0 0 0'; else header='5 0 0 5'; fi
    fi
    printf '%s\000' self-rebuild "$@" '' | "$work/bin/c100-plan" > "$work/plan"
    printf '%s %s ' "$header" "$self" | cmp - "$work/plan" >&2 || fail 'incompatible self-rebuild plan'
fi

# Run the staged planner and compiler against the staged fixtures.
# This also checks the default installed path before publishing any output.
TMPDIR="$work" /bin/sh "$work/bin/c100" test > "$work/corpus" ||
    fail 'installed acceptance suite failed'
printf '26 cases, 0 failures\n' | cmp - "$work/corpus" >&2 ||
    fail 'incomplete acceptance suite'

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
for file in $stdlib; do
    "$compiler" --check-project < "$work/$file" 3< "$work" 4< "$work" > "$work/check"
    [ ! -s "$work/check" ] || fail "unexpected checker output for $file"
done

# Feed the observed staged directory to the rebuilt planner. The prior
# installed planner only needs to understand the upgrade request.
{
    for file in "$work"/std/.c100 "$work"/std/.*.c100 "$work"/std/*.c100; do
        if [ -e "$file" ] || [ -L "$file" ]; then
            [ ! -L "$file" ] && [ -f "$file" ] || fail "invalid staged module"
            printf '%s\000' "${file#"$work/"}"
        fi
    done
    printf '\000'
} > "$work/library"
{ printf '\000G0'; cat "$work/library"; } > "$work/request"
"$work/bin/c100-plan" --interpret < "$work/request" > "$work/catalog.c100" ||
    fail "invalid staged library inventory"
{ printf '\000G1'; cat "$work/library" "$work/catalog.c100"; } > "$work/request"
"$work/bin/c100-plan" --interpret < "$work/request" > "$work/receipt" ||
    fail "invalid generated catalog"
printf 'ok\n' | cmp - "$work/receipt" >&2 || fail "missing catalog verification"
"$compiler" --check-project < "$work/catalog.c100" 3< "$work/examples" 4< "$work" > "$work/check"
[ ! -s "$work/check" ] || fail "unexpected catalog output"

# Require the rebuilt compiler to discharge the same checked library
# in strict mode before publishing anything. Pin the whole graph and
# verify the staged bytes under the same descriptor grants on both runs.
"$compiler" --lock-project < "$work/catalog.c100" 3< "$work/examples" 4< "$work" > "$work/catalog.lock"
[ -s "$work/catalog.lock" ] || fail "missing library lock"
"$compiler" --inventory-strict-locked < "$work/catalog.c100" 3< "$work/examples" 4< "$work" \
    5< "$work/catalog.lock" > "$work/catalog.json" 2> "$work/catalog.err" || fail "strict library proof failed"
[ -s "$work/catalog.json" ] && [ ! -s "$work/catalog.err" ] || fail "invalid library proof report"

# Matching output from two generations can share an omission. Count
# the actual obligations against a fresh compact summary and graph.
catalog_review() {
    "$compiler" "$1" 1 catalog.c100 examples . < "$work/catalog.c100" \
        3< "$work/examples" 4< "$work" 5< "$work/catalog.lock" \
        > "$work/$2" 2> "$work/catalog.err" || fail 'locked catalog review failed'
    [ ! -s "$work/catalog.err" ] && [ -s "$work/$2" ] || fail 'invalid catalog review'
}
catalog_review --inventory-strict-locked compact
catalog_review --check-json graph
{
    printf '\000g'
    cat "$work/graph"
    printf '\000'
    cat "$work/compact"
    printf '\000'
    cat "$work/catalog.json"
    printf '\000+'
} > "$work/request"
"$work/bin/c100-plan" --interpret < "$work/request" > "$work/receipt" ||
    fail 'inconsistent library proof inventory'
printf 'ok\n' | cmp - "$work/receipt" >&2 || fail 'missing library proof verdict'

# Rebuild the library as a single locked unit without a process entry.
# Compare compiler outputs before sending either one to the backend.
if [ -n "$self" ]; then
    for generation in stage2 stage3; do
        base=$work/catalog-$generation
        "$work/$generation" --inventory-strict-locked < "$work/catalog.c100" \
            3< "$work/examples" 4< "$work" 5< "$work/catalog.lock" \
            > "$base.json" 2> "$base.err" || fail "strict library proof failed $generation"
        [ ! -s "$base.err" ] && cmp "$work/catalog.json" "$base.json" >&2 ||
            fail "self-rebuild mismatch $generation library proof"
        "$work/$generation" --project-locked-emit-llvm < "$work/catalog.c100" \
            3< "$work/examples" 4< "$work" 5< "$work/catalog.lock" \
            > "$base.ll" 2> "$base.err" || fail "library lowering failed $generation"
        [ ! -s "$base.err" ] && [ -s "$base.ll" ] ||
            fail "self-rebuild mismatch $generation library IR"
    done
    cmp "$work/catalog-stage2.ll" "$work/catalog-stage3.ll" >&2 ||
        fail "self-rebuild mismatch library IR"
    for generation in stage2 stage3; do
        base=$work/catalog-$generation
        "$llc" -filetype=obj -O=2 -o "$base.o" - < "$base.ll"
        [ -f "$base.o" ] && [ ! -L "$base.o" ] && [ -s "$base.o" ] ||
            fail "missing library object $generation"
    done
    cmp "$work/catalog-stage2.o" "$work/catalog-stage3.o" >&2 ||
        fail "self-rebuild mismatch library object"
fi

# Recompute a binary64 product with the integer reference evaluator.
# A neighboring output word must fail even though the input pair and
# claimed bound are unchanged. Neither probe uses host floating point.
for word in 4693313761673478146 4693313761673478147; do
    "$compiler" --eval-project replay_product 64 1 17179869185 \
        4649966615260037120 4649966615260037122 "$word" \
        < "$work/tools/rounding.c100" 3< "$work" 4< "$work" > "$work/result"
    case "$word" in
        4693313761673478146) expected=1 ;;
        4693313761673478147) expected=-2 ;;
    esac
    printf '%s\n' "$expected" | cmp - "$work/result" || fail "numerical replay mismatch"
done

# The pin is generated in a full release, checked against the shipped
# pin when repacking, and consumed by the actual application build.
app=$work/examples/modules.c100
"$compiler" --lock-project < "$app" 3< "$work/examples" 4< "$work" > "$work/$pin"
[ -s "$work/$pin" ] || fail "missing module lock"
if [ "$adapter" = bin/c100 ]; then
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
"$compiler" --compiler < "$work/tools/gzip.c100" > "$work/gzip.ll"
link_module "$work/gzip"
# Check the header, final block, CRC and input length on a standard vector.
printf 'E123456789' | "$work/gzip" --archive > "$work/vector"
printf '\037\213\010\000\000\000\000\000\000\377\063\064\062\066\061\065\063\267\260\004\000\046\071\364\313\011\000\000\000' | cmp - "$work/vector" >&2 || fail 'gzip vector mismatch'

# List the actual staged launchers and generated programs separately
# from data. Object files and textual IR are private build products.
# The shell adapter may be non-executable in a source checkout; its
# executable archive mode comes from the freshly compiled planner.
stage_installation() {
    # Publish only the distribution manifest. Keep auxiliary
    # compilers, objects, IR, inputs and comparison tarballs private.
    dest=$1
    mkdir "$dest"
    mkdir "$dest/bin" "$dest/compiler" "$dest/docs" "$dest/examples" "$dest/examples/network" "$dest/examples/parallel" "$dest/std" "$dest/tests" "$dest/tests/cases" "$dest/tools"
    for file in $programs $files; do
        cp -P "$work/$file" "$dest/$file"
        [ -f "$dest/$file" ] && [ ! -L "$dest/$file" ] &&
            cmp "$work/$file" "$dest/$file" >&2 || fail "invalid staged file $file"
    done
    # A checkout carries tools/direct.sh as regular source. Only the
    # copy inside the private verified installation is a launcher.
    if [ -n "$upgrade" ] || [ -n "$install_tree" ]; then chmod 700 "$dest/bin/c100"; fi
    for file in $programs; do [ -x "$dest/$file" ] || fail "non-executable $file"; done
}

publication_inputs() {
    printf '\000D%s' "$1"
    programs=
    for path in "$work"/bin/* "$work"/bin/.[!.]* "$work"/bin/..?*; do
        if [ ! -e "$path" ] && [ ! -L "$path" ]; then continue; fi
        case $path in *.ll|*.o) continue ;; esac
        [ -f "$path" ] && [ ! -L "$path" ] && [ -s "$path" ] || fail 'invalid staged program'
        file=bin/${path##*/}
        printf '%s\000' "$file"
        programs="$programs $file"
    done
    printf '\000'
    for file in $files; do printf '%s\000' "$file"; done
    printf '\000'
}

# The old installed planner need only understand the rebuild request.
# Check the exact manifest bytes against a fresh inventory before using
# the validated path words for the archive or directory publication.
publication_inputs 0 > "$work/members"
"$work/bin/c100-plan" --interpret < "$work/members" > "$work/manifest" ||
    fail 'invalid publication inventory'
[ -s "$work/manifest" ] || fail 'missing package manifest'
{ publication_inputs 1; cat "$work/manifest"; } > "$work/members"
"$work/bin/c100-plan" --interpret < "$work/members" > "$work/receipt" ||
    fail 'invalid package manifest'
printf 'ok\n' | cmp - "$work/receipt" >&2 || fail 'missing package manifest verification'

# Use a regular temporary file so a failed read cannot end a pipeline
# with an apparently successful consumer.
{
    cat "$work/manifest"
    printf '\000'
    for file in $programs $files; do
        [ ! -L "$work/$file" ] && [ -f "$work/$file" ] || fail "invalid staged member $file"
        "$work/package" --check < "$work/$file" || fail "cannot frame staged member $file"
    done
} > "$work/input"
"$work/package" --bundle < "$work/input" > "$work/output" || fail 'package rejected distribution input'
[ -s "$work/output" ] || fail "empty archive"
if [ -n "$self" ]; then
    "$work/compare-package" --bundle < "$work/input" > "$work/other.tar" || fail 'compare-package rejected distribution input'
    cmp "$work/output" "$work/other.tar" >&2 || fail 'archive writer mismatch'
    { printf E; cat "$work/output"; } > "$work/encode"
    "$work/gzip" --bundle < "$work/encode" > "$work/output.gz" || fail 'gzip rejected distribution encode'
    "$work/compare-gzip" --bundle < "$work/encode" > "$work/other.gz" || fail 'compare-gzip rejected distribution encode'
    [ -s "$work/output.gz" ] && cmp "$work/output.gz" "$work/other.gz" >&2 || fail 'gzip writer mismatch'
    { printf D; cat "$work/output.gz"; } > "$work/decode"
    "$work/gzip" --bundle < "$work/decode" > "$work/decoded" || fail 'gzip verification failed'
    cmp "$work/output" "$work/decoded" >&2 || fail 'gzip content mismatch'
    release_snapshot
    if [ -n "$dist" ]; then
        [ "$finish" = 85 ] || fail 'incomplete archive plan'
    elif [ -n "$installed" ] && [ -z "$upgrade" ]; then
        mv -T "$work/output" "$out"
        printf '%s\n' "$out"
    elif [ "$finish" = 84 ]; then
        for file in $programs; do
            [ -f "$file" ] && [ ! -L "$file" ] && [ -x "$file" ] &&
                cmp "$file" "$work/$file" >&2 || fail "installed executable mismatch $file"
        done
    else
        stage_installation /proc/self/fd/9/installation
        release_snapshot
    fi
    exit 0
fi
release_snapshot
if [ -n "$install_tree" ]; then
    stage_installation "$work/installation"
    "$work/installation/bin/c100" test >&2 || fail 'installed manifest tests failed'
    release_snapshot
    # A competing directory or link must survive. GNU mv -n may
    # return success when it skips the move.
    mv -nT "$work/installation" "build/$name"
    [ ! -e "$work/installation" ] || fail 'installation already exists'
    printf '%s\n' "build/$name/bin/c100"
    exit 0
fi
if [ "$check" = 1 ]; then
    cmp "$out" "$work/output" >&2
else
    mv -T "$work/output" "$out"
fi
printf '%s\n' "$out"
