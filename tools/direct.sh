#!/bin/sh
# Installed as bin/c100. Keep paths in argv, lower the C100 plan with
# literal process arguments, and publish only completed artifacts.
set -efu
umask 077
fail() {
    printf 'c100: %s\n' "$*" >&2
    exit 2
}
usage() {
    printf '%s\n' \
        'c100 check FILE [--root DIR] [--locked PIN]' \
        'c100 lock FILE [--root DIR] -o PIN' \
        'c100 build FILE [--root DIR] [--locked PIN] [--opt 0|2] [--print-result] -o FILE' \
        'c100 run FILE [--root DIR] [--locked PIN] [--opt 0|2] [--print-result]' >&2
    exit 2
}
case $0 in */*) bin=${0%/*} ;; *) fail 'cannot locate installation' ;; esac
plan=$(printf '%s\000' "$@" '' | "$bin/c100-plan") || usage
read -r argc dirarg pinarg outarg actions <<EOF
$plan
EOF
[ "$argc" = "$#" ] && [ -n "$actions" ] || fail 'incomplete command plan'
pick() {
    n=$1
    shift
    while [ "$n" -gt 1 ]; do shift; n=$((n-1)); done
    selected=$1
}
source=$2
[ -f "$source" ] && [ ! -L "$source" ] || fail 'expected a regular source'
case $source in */*) root=${source%/*}; root=${root:-/} ;; *) root=. ;; esac
if [ "$dirarg" != 0 ]; then pick "$dirarg" "$@"; root=$selected; fi
[ -d "$root" ] && [ ! -L "$root" ] || fail 'invalid project root'
pin=
if [ "$pinarg" != 0 ]; then
    pick "$pinarg" "$@"
    pin=$selected
    [ -f "$pin" ] && [ ! -L "$pin" ] || fail 'invalid lock file'
fi
out=
parent=${TMPDIR:-.}
if [ "$outarg" != 0 ]; then
    pick "$outarg" "$@"
    out=$selected
    case $out in */|*.c100) fail 'invalid output path' ;; esac
    [ ! -L "$out" ] || fail 'symlink output'
    if [ -e "$out" ]; then
        [ -f "$out" ] || fail 'expected a regular output'
        for input in "$source" "$pin" "$bin/c100" "$bin/c100-plan" "$bin/c100-ir"; do
            if [ -n "$input" ] && [ "$out" -ef "$input" ]; then fail 'output aliases an input'; fi
        done
    fi
    case $out in */*) parent=${out%/*}; parent=${parent:-/} ;; *) parent=. ;; esac
fi
case $parent in /*) ;; *) parent=./$parent ;; esac
work=
scratch() {
    work=$(mktemp -d "$parent/.c100.XXXXXXXX") || fail 'cannot create temporary directory'
    trap 'rm -rf "$work"' EXIT
    trap 'exit 2' HUP INT TERM
}
compile() {
    if [ -n "$pin" ]; then
        "$bin/c100-ir" "$1" < "$source" 3< "$root" 4< "$bin/.." 5< "$pin"
    else
        "$bin/c100-ir" "$1" < "$source" 3< "$root" 4< "$bin/.."
    fi
}
lower() {
    "${C100_LLC:-llc}" -filetype=obj "$1" -o "$work/module.o" - < "$work/module.ll" ||
        fail 'LLVM code generation failed'
    [ -s "$work/module.o" ] || fail 'missing object'
}
for action in $actions; do
    case $action in
        1) compile --check-project ;;
        2) compile --check-project-locked ;;
        3) scratch; compile --lock-project > "$work/product" ;;
        4) scratch; compile --project > "$work/module.ll" ;;
        5) scratch; compile --project-locked > "$work/module.ll" ;;
        6) scratch; compile --project-print-result > "$work/module.ll" ;;
        7) scratch; compile --project-locked-print-result > "$work/module.ll" ;;
        8) lower -O=0 ;;
        9) lower -O=2 ;;
        10)
            "${C100_LD:-ld}" -static -e _start --build-id=none --fatal-warnings \
                -o "$work/product" "$work/module.o" || fail 'link failed'
            [ -f "$work/product" ] && [ -x "$work/product" ] || fail 'missing executable' ;;
        11)
            [ -s "$work/product" ] && [ ! -L "$work/product" ] || fail 'invalid product'
            mv -T -- "$work/product" "$out" || fail 'publication failed' ;;
        12) "$work/product" ;;
        *) fail 'unknown command action' ;;
    esac
done
