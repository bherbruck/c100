; Dedicated pipes supplied by the test harness. Each worker announces
; one claim to the application's ordinary stdin reader, then waits for
; permission to finish. Neither pipe is a completion socket.
define internal void @holdJob() {
  %p = alloca i8
  store i8 65, ptr %p
  %sent = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 1, i64 1, ptr %p, i64 1)
  %got = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 0, i64 GATE_READ, ptr %p, i64 1)
  %ok = icmp eq i64 %got, 1
  call void @require(i1 %ok)
  ret void
}
define internal void @releaseJobs(i32 %depth) {
  %p = alloca i16
  store i16 0, ptr %p
  %sent = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},~{rcx},~{r11},~{memory}"(i64 1, i64 GATE_WRITE, ptr %p, i64 2)
  %ok = icmp eq i64 %sent, 2
  call void @require(i1 %ok)
  ret void
}
