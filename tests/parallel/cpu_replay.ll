; The test projects a hosted or thread-pool recording onto the private
; standalone scheduler inputs. Workers, outputs and task choices are
; always recomputed by the generated program.
@turn = internal global i64 0
@index = internal global i64 0

define internal i64 @nextEvent(i64 %flags) {
  %i = load i64, ptr @index
  %valid = icmp ult i64 %i, COUNT
  call void @require(i1 %valid)
  %p = getelementptr [4 x i64], ptr @events, i64 %i
  %event = load [4 x i64], ptr %p
  %step = extractvalue [4 x i64] %event, 0
  %clock = extractvalue [4 x i64] %event, 1
  %context = extractvalue [4 x i64] %event, 2
  %value = extractvalue [4 x i64] %event, 3
  %before = load i64, ptr @turn
  %read = icmp eq i64 %flags, 8
  %extra = zext i1 %read to i64
  %dispatch = add i64 %step, %extra
  %same = icmp eq i64 %before, %dispatch
  call void @require(i1 %same)
  %tick = load i64, ptr @now
  %at = icmp eq i64 %tick, %clock
  call void @require(i1 %at)
  %kind = icmp eq i64 %flags, %context
  call void @require(i1 %kind)
  %fits = icmp ult i64 %value, 512
  call void @require(i1 %fits)
  %hi = shl i64 %flags, 9
  %both = or i64 %value, %hi
  %packet = trunc i64 %both to i32
  %accepted = call i32 @f353(i32 0, i32 %packet)
  %ok = icmp eq i32 %accepted, 1
  call void @require(i1 %ok)
  %next = add i64 %i, 1
  store i64 %next, ptr @index
  ret i64 %value
}

define internal i64 @scriptInput(i32 %depth, i64 %timeout) {
  %blocking = icmp eq i64 %timeout, -1
  %flags = select i1 %blocking, i64 6, i64 2
  %status = call i64 @nextEvent(i64 %flags)
  %ready = lshr i64 %status, 1
  ret i64 %ready
}

define internal i64 @scriptJobs(i32 %depth, i64 %timeout, i64 %watch) {
  %blocking = icmp eq i64 %timeout, -1
  %flags = select i1 %blocking, i64 5, i64 1
  %input = shl i64 %watch, 1
  %context = or i64 %flags, %input
  %status = call i64 @nextEvent(i64 %context)
  ret i64 %status
}

define internal i64 @scriptReceive(i32 %depth, i64 %destination) {
  %value = call i64 @nextEvent(i64 8)
  %byte = icmp ult i64 %value, 256
  br i1 %byte, label %publish, label %empty
publish:
  %cell = inttoptr i64 %destination to ptr
  %b = trunc i64 %value to i8
  store i8 %b, ptr %cell
  ret i64 1
empty:
  %ended = icmp eq i64 %value, 256
  %reply = select i1 %ended, i64 0, i64 -11
  ret i64 %reply
}

define internal void @scriptDone() {
  %i = load i64, ptr @index
  %all = icmp eq i64 %i, COUNT
  call void @require(i1 %all)
  %step = load i64, ptr @turn
  %same = icmp eq i64 %step, STEPS
  call void @require(i1 %same)
  ret void
}

; Private thread profile only. Admit both workers once, then observe
; two ordered completions per submission. No external worker is started.
@warm = internal global i1 false
define internal void @scriptTeam() {
  %running = load i1, ptr @warm
  br i1 %running, label %join, label %start
start:
  call void @cpuWait(i32 0)
  call void @cpuWait(i32 0)
  store i1 true, ptr @warm
  br label %join
join:
  call void @cpuWait(i32 0)
  call void @cpuWait(i32 0)
  ret void
}
