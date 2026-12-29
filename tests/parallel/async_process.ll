; The worker already owns one ticket. Signal that claim and wait for the
; test timer to release it. The owner uses the same exchange to release.
define internal i64 @gateByte(i64 %fd, i64 %direction) {
entry:
  br label %retry
retry:
  %n = call i64 @poolTransfer(i32 0, i64 %fd, i64 %direction)
  %again = icmp eq i64 %n, -4
  br i1 %again, label %retry, label %done
done:
  ret i64 %n
}

define internal void @claimed() {
  %link = load i32, ptr @workerLink
  %fd = sext i32 %link to i64
  %sent = call i64 @gateByte(i64 %fd, i64 1)
  %ok = icmp eq i64 %sent, 1
  br i1 %ok, label %wait, label %bad
wait:
  %n = call i64 @gateByte(i64 %fd, i64 0)
  %valid = icmp eq i64 %n, 1
  br i1 %valid, label %done, label %bad
bad:
  call void @exit(i32 2)
  unreachable
done:
  ret void
}

define internal void @resetClaims() { ret void }
define internal void @detachInput() {
  store i64 0, ptr @input_fd
  ret void
}

define internal i64 @observe(i64 %op, i64 %a) {
  %threaded = icmp eq i64 %op, 15
  br i1 %threaded, label %process, label %link
process:
  ret i64 0
link:
  %base = load ptr, ptr @poolBase
  %cell = getelementptr i32, ptr @poolLinks, i64 %a
  %fd32 = load i32, ptr %cell
  %fd = sext i32 %fd32 to i64
  switch i64 %op, label %bad [
    i64 5, label %watch
    i64 6, label %ack
    i64 7, label %release
  ]
watch:
  store i64 %fd, ptr @input_fd
  ret i64 1
ack:
  %state = call ptr @poolState(ptr %base, i64 %a)
  %handle = ptrtoint ptr %state to i64
  %phase = call i64 @poolAcquire(i32 0, i64 %handle)
  ret i64 %phase
release:
  %n = call i64 @gateByte(i64 %fd, i64 1)
  ret i64 %n
bad:
  call void @require(i1 false)
  unreachable
}
