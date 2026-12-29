; Test-only trace of the gated two-batch fixture. Record published
; readiness, never retries internal to the ticket probe, fds or pointers.
@turn = internal global i64 0
@used = internal global i64 0
@log = private global [128 x [4 x i64]] zeroinitializer

define internal void @record(i64 %flags, i64 %value) {
  %n = load i64, ptr @used
  %room = icmp ult i64 %n, 128
  call void @require(i1 %room)
  %turn = load i64, ptr @turn
  %byte = icmp eq i64 %flags, 8
  %extra = zext i1 %byte to i64
  %step = sub i64 %turn, %extra
  %tick = load i64, ptr @now
  %a = insertvalue [4 x i64] zeroinitializer, i64 %step, 0
  %b = insertvalue [4 x i64] %a, i64 %tick, 1
  %c = insertvalue [4 x i64] %b, i64 %flags, 2
  %d = insertvalue [4 x i64] %c, i64 %value, 3
  %p = getelementptr [4 x i64], ptr @log, i64 %n
  store [4 x i64] %d, ptr %p
  %next = add i64 %n, 1
  store i64 %next, ptr @used
  ret void
}

define internal i64 @captureInput(i32 %depth, i64 %timeout) {
  %status = call i64 @input_poll(i32 %depth, i64 %timeout)
  %idle = icmp eq i64 %timeout, -1
  %flags = select i1 %idle, i64 6, i64 2
  %mask = shl i64 %status, 1
  call void @record(i64 %flags, i64 %mask)
  ret i64 %status
}

define internal i64 @captureJobs(i32 %depth, i64 %timeout, i64 %watch) {
  %status = call i64 @cpuProbe(i32 %depth, i64 %timeout, i64 %watch)
  %idle = icmp eq i64 %timeout, -1
  %base = select i1 %idle, i64 5, i64 1
  %input = shl i64 %watch, 1
  %flags = or i64 %base, %input
  call void @record(i64 %flags, i64 %status)
  ret i64 %status
}

define internal i64 @captureReceive(i32 %depth, i64 %destination) {
  %n = call i64 @input_receive(i32 %depth, i64 %destination)
  %ok = icmp eq i64 %n, 1
  call void @require(i1 %ok)
  %slot = inttoptr i64 %destination to ptr
  %b = load i8, ptr %slot
  %value = zext i8 %b to i64
  call void @record(i64 8, i64 %value)
  ret i64 1
}

define internal void @captureDone() {
  call void @record(i64 0, i64 0)
  %n = load i64, ptr @used
  %bytes = mul i64 %n, 32
  call void @write(i64 2, ptr @log, i64 %bytes)
  ret void
}
