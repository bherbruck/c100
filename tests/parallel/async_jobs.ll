; Linux x86-64 private fixture bindings, never linked by c100.
; One owner task, two jobs, two workers. No task stack address crosses a park.
@received = private global i64 0
@epoch = private global i64 0
@retired = private global i64 0
@payload = private global [2 x i64] zeroinitializer
@output = private global [2 x i64] zeroinitializer
@error = private global [4 x i32] zeroinitializer
@submission = private global %BatchFrame { i32 0, ptr @JOB, ptr @payload, ptr null, i64 2, i64 2, ptr @error, ptr @output, i1 false, i1 true }

; Warm the real worker pool before the executor starts. Use the ordinary
; checked trap and driver exit paths to reap even partially started teams.
define internal void @prewarm() {
  %addr = call i64 @batchMap(i32 0, i64 1048928)
  %zero = icmp eq i64 %addr, 0
  br i1 %zero, label %release, label %checked
release:
  %ignored = call i64 @batchUnmap(i32 0, i64 %addr, i64 1048928)
  br label %checked
checked:
  %valid = icmp sgt i64 %addr, 0
  call void @guard(i1 %valid, i32 7, i32 0, i32 1)
  call void @poolInstall(i32 0, i64 %addr)
  %ok = call i1 @poolGrow(i32 0, i64 0, i64 2)
  call void @guard(i1 %ok, i32 7, i32 0, i32 1)
  ret void
}

define internal i64 @fixture(i32 %depth, i64 %op, i64 %a, i64 %b) {
  %within = icmp ult i32 %depth, 512
  call void @guard(i1 %within, i32 11, i32 0, i32 1)
  %base = load ptr, ptr @poolBase
  %addr = ptrtoint ptr %base to i64
  %frame = ptrtoint ptr @submission to i64
  switch i64 %op, label %bad [
    i64 0, label %owner
    i64 1, label %last
    i64 2, label %set
    i64 3, label %prepare
    i64 4, label %slot
    i64 5, label %slot
    i64 6, label %slot
    i64 7, label %slot
    i64 8, label %audit
    i64 9, label %index
    i64 10, label %trap
    i64 11, label %stage
    i64 12, label %slot
    i64 13, label %progress
    i64 14, label %record
    i64 15, label %platform
    i64 16, label %platform
    i64 17, label %slot
    i64 18, label %slot
    i64 19, label %platform
    i64 20, label %platform
    i64 21, label %platform
    i64 22, label %platform
    i64 23, label %lost
  ]
owner:
  %active = load i64, ptr @epoch
  ret i64 %active
last:
  %prior = load i64, ptr @retired
  ret i64 %prior
set:
  store i64 %a, ptr @epoch
  %ending = icmp eq i64 %a, 0
  br i1 %ending, label %finish, label %done
finish:
  store i64 %b, ptr @retired
  call void @detachInput()
  br label %done
done:
  ret i64 %a
progress:
  %count = load i64, ptr @received
  ret i64 %count
record:
  store i64 %a, ptr @received
  ret i64 %a
prepare:
  call void @resetClaims()
  store i32 %depth, ptr @submission
  store i64 0, ptr @received
  store i64 %a, ptr @payload
  %second = getelementptr i64, ptr @payload, i64 1
  store i64 %b, ptr %second
  store [4 x i32] zeroinitializer, ptr @error
  call void @poolPrepare(i32 0, i64 %frame, i64 %addr)
  ret i64 1
slot:
  %safe = icmp ult i64 %a, 2
  br i1 %safe, label %link, label %bad
link:
  switch i64 %op, label %platform [
    i64 4, label %launch
    i64 12, label %read
  ]
platform:
  %value = call i64 @observe(i64 %op, i64 %a)
  ret i64 %value
launch:
  %sent = call i1 @poolSend(i32 0, i64 %a)
  %result = zext i1 %sent to i64
  ret i64 %result
audit:
  %status = call i64 @batchInspect(i32 0, i64 %frame, i64 %addr)
  ret i64 %status
index:
  %i = load i32, ptr @error
  %wide = zext i32 %i to i64
  ret i64 %wide
trap:
  %detail = load [4 x i32], ptr @error
  %code = extractvalue [4 x i32] %detail, 1
  %lo = extractvalue [4 x i32] %detail, 2
  %hi = extractvalue [4 x i32] %detail, 3
  call void @guard(i1 false, i32 %code, i32 %lo, i32 %hi)
  unreachable
stage:
  call void @batchStage(i32 0, i64 %frame, i64 %addr)
  ret i64 1
read:
  %p = getelementptr i64, ptr @output, i64 %a
  %word = load i64, ptr %p
  ret i64 %word
lost:
  call void @guard(i1 false, i32 7, i32 0, i32 1)
  unreachable
bad:
  call void @require(i1 false)
  unreachable
}
