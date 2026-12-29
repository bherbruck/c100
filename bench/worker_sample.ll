; Freestanding Linux x86-64 leaf operations for worker_sample.c100 only.
; Link one single-threaded probe, with no libc or descriptor arguments.
target triple = "x86_64-unknown-linux-gnu"
module asm ".text"
module asm ".globl _start"
module asm "_start:"
module asm "andq $-16, %rsp"
module asm "callq main"
module asm "movl %eax, %edi"
module asm "callq exit"
module asm "ud2"

@group = private constant [18 x i8] c"/proc/self/cgroup\00"
@limit = private constant [23 x i8] c"/sys/fs/cgroup/cpu.max\00"
@owned = internal global i64 -1

define void @exit(i32 %code) noreturn {
  %n = zext i32 %code to i64
  call void asm sideeffect "syscall", "{rax},{rdi},~{rcx},~{r11},~{memory}"(i64 60, i64 %n)
  unreachable
}

define i64 @c100_import_cpu_affinity(ptr %mask, i64 %bytes) {
  %n = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 204, i64 0, i64 %bytes, ptr %mask)
  ret i64 %n
}

define i64 @c100_import_cpu_open(i32 %which) {
  %fd = load i64, ptr @owned
  %idle = icmp eq i64 %fd, -1
  %group = icmp eq i32 %which, 1
  %limit = icmp eq i32 %which, 2
  %known = or i1 %group, %limit
  %ok = and i1 %known, %idle
  br i1 %ok, label %open, label %bad
bad:
  ret i64 -22
open:
  ; O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK | O_NOCTTY
  %path = select i1 %group, ptr @group, ptr @limit
  %result = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 2, ptr %path, i64 657664, i64 0)
  %failed = icmp slt i64 %result, 0
  br i1 %failed, label %error, label %remember
error:
  ret i64 %result
remember:
  store i64 %result, ptr @owned
  ret i64 0
}

define i64 @c100_import_cpu_kind() {
  %fd = load i64, ptr @owned
  %info = alloca [16 x i64]
  store i64 0, ptr %info
  %n = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},~{rcx},~{r11},~{memory}"(i64 138, i64 %fd, ptr %info)
  %type = load i64, ptr %info
  %ok = icmp eq i64 %n, 0
  %result = select i1 %ok, i64 %type, i64 -1
  ret i64 %result
}

define i64 @c100_import_cpu_read(ptr %dest, i64 %bytes) {
  %fd = load i64, ptr @owned
  %n = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 0, i64 %fd, ptr %dest, i64 %bytes)
  ret i64 %n
}

define i64 @c100_import_cpu_close() {
  %fd = load i64, ptr @owned
  store i64 -1, ptr @owned
  %n = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},~{rcx},~{r11},~{memory}"(i64 3, i64 %fd)
  ret i64 %n
}

define i64 @c100_import_cpu_write(ptr %data, i64 %bytes) {
  %n = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 1, i64 1, ptr %data, i64 %bytes)
  ret i64 %n
}
