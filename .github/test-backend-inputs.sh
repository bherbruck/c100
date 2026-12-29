#!/bin/sh
# Host-only regression traces for the shared installed audit.
set -eu
work=$1/backend-probes
mkdir "$work"
printf '%s\n' '/bin/ld /lib/libld.so' '/bin/llc /lib/libLLVM.so' > "$work/libs"
check() {
    awk -v libraries="$work/libs" -f .github/backend-inputs.awk "$@"
}
reject() {
    status=0
    check "$@" > "$work/error" || status=$?
    if [ "$status" != 1 ] || [ ! -s "$work/error" ]; then
        echo "Expected a rejected backend trace for $*" >&2
        exit 1
    fi
}
cat > "$work/link" <<'TRACE'
execve("/bin/ld", ["/bin/ld", "-static", "-e", "_start", "--build-id=none", "--fatal-warnings", "-o", "stage2", "stage2.o"], ...) = 0
openat(AT_FDCWD, "/lib/glibc-hwcaps/x86-64-v3/libld.so", O_RDONLY|O_CLOEXEC) = -1 ENOENT (No such file or directory)
openat(AT_FDCWD, "/lib/libld.so", O_RDONLY|O_CLOEXEC) = 3
openat(AT_FDCWD, "stage2", O_RDWR|O_CREAT|O_TRUNC, 0666) = 3
openat(AT_FDCWD, "stage2.o", O_RDONLY) = 4
TRACE
cat > "$work/compile" <<'TRACE'
execve("/bin/llc", ["/bin/llc", "-filetype=obj", "-O=2", "-o", "stage2.o", "-"], ...) = 0
openat(AT_FDCWD, "/lib/libLLVM.so", O_RDONLY|O_CLOEXEC) = 3
openat(AT_FDCWD, "stage2.o", O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC, 0666) = 4
TRACE
check "$work/compile" "$work/link"
# Two links cannot trade a missing input for an extra one.
awk '1; /stage2[.]o", O_RDONLY/ { print }' "$work/link" > "$work/duplicate"
awk '!/stage2[.]o", O_RDONLY/ { gsub(/stage2/, "stage3"); print }' "$work/link" > "$work/missing"
reject "$work/duplicate" "$work/missing"
for operation in \
    'fork() = 24' \
    'openat(AT_FDCWD, "/lib/libLLVM.so", O_RDONLY) = 4' \
    'openat(AT_FDCWD, "stage2", O_RDONLY) = 4' \
    'openat(AT_FDCWD, "/lib/glibc-hwcaps/x86-64-v3/libld.so", O_RDONLY) = 4' \
    'openat(AT_FDCWD, "/install/runtime.o", O_RDONLY) = -1 ENOENT (No such file or directory)' \
    'execve("/bin/cc", ["cc"], ...) = -1 ENOENT (No such file or directory)'
do
    cp "$work/link" "$work/extra"
    echo "$operation" >> "$work/extra"
    reject "$work/extra"
done
echo 'openat(AT_FDCWD, "module.ll", O_RDONLY) = 4' >> "$work/compile"
reject "$work/compile"

# Child files can sort before the benchmark parent. Evaluators may not
# probe for a runtime object, even if the file is absent.
echo 'execve("/install/bin/c100-ir", ["/install/bin/c100-ir", "--bench", "original", "candidate"], ...) = 0' > "$work/trace.9"
for pid in 10 11 12 13 14 15 16 17; do
    echo "fork() = $pid" >> "$work/trace.9"
    : > "$work/trace.$pid"
done
for pid in 10 12 14 16; do
    case $pid in 10|14) input=candidate ;; *) input=original ;; esac
    printf 'open("%s", O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC) = 4\n' "$input" > "$work/trace.$pid"
done
check "$work"/trace.*
echo 'open("runtime.o", O_RDONLY) = -1 ENOENT (No such file or directory)' >> "$work/trace.11"
reject "$work"/trace.*
