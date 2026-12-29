; Private Linux x86-64 test bridge. Only the two gates and the wake
; sequence are shared with workers in addition to the installed pool.
@claimedSlots = private global [2 x i32] zeroinitializer, align 4
@events = private global i32 0, align 4

; Wait for a change to a word, never for a particular worker to finish.
; A lost wake has the same 20 ms timeout as a normal thread ticket.
define internal i64 @eventWait(ptr %word, i32 %before) {
  %rc = call i64 asm sideeffect "syscall", "={rax},{rax},{rdi},{rsi},{rdx},{r10},~{rcx},~{r11},~{memory}"(i64 202, ptr %word, i64 128, i32 %before, ptr @threadTimeout)
  %err = sub i64 0, %rc
  ret i64 %err
}

define internal void @announce() {
  %old = atomicrmw add ptr @events, i32 1 release, align 4
  %hint = call i1 @threadWake(ptr @events)
  ret void
}

; The generated signal policy publishes the ticket's idle phase before
; invoking this callback, including on clean stack re-entry after a trap.
define internal i1 @notifyOwner(i32 %depth, i64 %handle) {
  %ok = call i1 @threadNotify(i32 %depth, i64 %handle)
  call void @announce()
  ret i1 %ok
}

; Hold each worker as soon as it has claimed one job. Derive its gate
; from the guarded stack range, never from the logical input index.
define internal void @claimed() {
  %self = call ptr @threadSelf()
  %first = call ptr @threadTicket(i64 0)
  %last = call ptr @threadTicket(i64 1)
  %one = icmp eq ptr %self, %first
  %two = icmp eq ptr %self, %last
  %valid = xor i1 %one, %two
  br i1 %valid, label %claim, label %failed
claim:
  %i = zext i1 %two to i64
  %gate = getelementptr i32, ptr @claimedSlots, i64 %i
  %pair = cmpxchg ptr %gate, i32 0, i32 1 acq_rel acquire
  %old = extractvalue {i32, i1} %pair, 0
  switch i32 %old, label %failed [i32 0, label %signal i32 2, label %done]
signal:
  call void @announce()
  br label %check
check:
  %state = load atomic i32, ptr %gate acquire, align 4
  switch i32 %state, label %failed [i32 1, label %wait i32 2, label %done]
wait:
  %rc = call i64 @eventWait(ptr %gate, i32 1)
  switch i64 %rc, label %failed [i64 0, label %check i64 4, label %check i64 11, label %check i64 110, label %check]
failed:
  call void @exit(i32 2)
  unreachable
done:
  ret void
}

; A failed activation must release a partially launched pair before the
; ordinary mandatory stop, TID join and arena release. A late claimant
; observes phase two above, so it cannot close an already open gate.
define internal void @openGates() {
  %other = getelementptr i32, ptr @claimedSlots, i64 1
  store atomic i32 2, ptr @claimedSlots release, align 4
  store atomic i32 2, ptr %other release, align 4
  %a = call i1 @threadWake(ptr @claimedSlots)
  %b = call i1 @threadWake(ptr %other)
  ret void
}

define internal void @resetClaims() {
  %other = getelementptr i32, ptr @claimedSlots, i64 1
  store atomic i32 0, ptr @claimedSlots release, align 4
  store atomic i32 0, ptr %other release, align 4
  ret void
}

define internal void @detachInput() { ret void }

define internal i64 @observe(i64 %op, i64 %a) {
  switch i64 %op, label %bad [
    i64 6, label %slot
    i64 7, label %release
    i64 15, label %threaded
    i64 16, label %sequence
    i64 17, label %claim
    i64 18, label %slot
    i64 19, label %ready
    i64 20, label %timers
    i64 21, label %deadline
    i64 22, label %idle
  ]
threaded:
  ret i64 1
sequence:
  %n = load atomic i32, ptr @events acquire, align 4
  %value = zext i32 %n to i64
  ret i64 %value
slot:
  %ptr = call ptr @threadTicket(i64 %a)
  %handle = ptrtoint ptr %ptr to i64
  %valid = icmp ne i64 %handle, 0
  %alive = icmp eq i64 %op, 18
  br i1 %valid, label %checked, label %bad
checked:
  br i1 %alive, label %tid, label %ack
tid:
  %id = call i64 @threadTid(i32 0, i64 %handle)
  %live = icmp sgt i64 %id, 0
  %ok = zext i1 %live to i64
  ret i64 %ok
ack:
  %phase = call i64 @threadPhase(i32 0, i64 %handle)
  ret i64 %phase
claim:
  %gate = getelementptr i32, ptr @claimedSlots, i64 %a
  %word = load atomic i32, ptr %gate acquire, align 4
  %state = zext i32 %word to i64
  ret i64 %state
release:
  %flag = getelementptr i32, ptr @claimedSlots, i64 %a
  %pair = cmpxchg ptr %flag, i32 1, i32 2 acq_rel acquire
  %sent = extractvalue {i32, i1} %pair, 1
  %wake = call i1 @threadWake(ptr %flag)
  %both = and i1 %sent, %wake
  %released = zext i1 %both to i64
  ret i64 %released
ready:
  %head = call i64 @task_ready(i32 0)
  %work = icmp ne i64 %head, 0
  %r = zext i1 %work to i64
  ret i64 %r
timers:
  %first = call i64 @task_timers(i32 0)
  %armed = icmp ne i64 %first, 0
  %t = zext i1 %armed to i64
  ret i64 %t
deadline:
  %timer = call i64 @task_timers(i32 0)
  %present = icmp ne i64 %timer, 0
  br i1 %present, label %due, label %bad
due:
  %tick = call i64 @task_deadline(i32 0, i64 %timer)
  ret i64 %tick
idle:
  %q = call i64 @task_ready(i32 0)
  %s = call i64 @task_timers(i32 0)
  %b = call i64 @input_readers(i32 0)
  %p = call i64 @root_pending(i32 0)
  %qs = or i64 %q, %s
  %bp = or i64 %b, %p
  %busy = or i64 %qs, %bp
  %empty = icmp eq i64 %busy, 0
  br i1 %empty, label %wait, label %bad
wait:
  %before = trunc i64 %a to i32
  %err = call i64 @eventWait(ptr @events, i32 %before)
  ret i64 %err
bad:
  call void @require(i1 false)
  unreachable
}
