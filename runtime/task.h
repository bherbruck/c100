#ifndef C100_TASK_H
#define C100_TASK_H
#include "runtime.h"

/* Only the scheduler owns runnable frames. Poll functions execute the
 * segment beginning at rt_pc and return after one suspension or completion. */
uint64_t rt_create(Machine *, Poll, unsigned id, const uint64_t *input,
                   unsigned argcells, unsigned framesize, unsigned resultsize,
                   uint64_t start, uint64_t end);
unsigned rt_pc(Machine *);
unsigned rt_task_id(Machine *);
void rt_cold(Machine *, unsigned resume);
void rt_pause(Machine *, unsigned resume, uint64_t ticks);
uint64_t rt_spawn(Machine *, uint64_t handle);
int rt_await(Machine *, uint64_t handle, unsigned resume, uint64_t *out);
void rt_cancel(Machine *, uint64_t handle);
uint64_t rt_cancelled(Machine *);
uint64_t rt_now_ticks(Machine *);
void rt_script(Machine *, const uint8_t *bytes, uint64_t length);
void rt_stdin(Machine *);
int rt_input_file(Machine *, const char *);
int rt_input_tcp(Machine *, const char *);
void rt_read_byte(Machine *, unsigned resume, uint64_t *out, uint64_t start, uint64_t end);
/* Private continuation ABI. Submission copies both arguments, then
 * returns to the driver. Resume by taking once into two private slots. */
void rt_submit_pair(Machine *, unsigned resume, PairFactory, unsigned depth,
                    MapJob, MapJob, uint64_t, uint64_t, uint64_t start, uint64_t end);
int rt_take_pair(Machine *, uint64_t *out);
/* Private, fixed-size event log. Pointers to the trusted policy and
 * log are process-local. Only the log consists entirely of data. */
enum { TRACE_EVENTS = 512, TRACE_ADMIT = 1, TRACE_POLL, TRACE_READ, TRACE_TAKE, TRACE_END };
typedef struct {
    /* Kind, ordinal, dispatch, tick, previous task, ready count,
     * ready and timer heads, cursor, cancellations, reader, owner,
     * ticket, flags, two cells, start and end. Only the last word
     * (value) of a probe or read may supply external information. */
    uint64_t shape[18], value;
} TaskEvent;
typedef struct {
    uint64_t version, revision, seed, count, sealed;
    TaskEvent records[TRACE_EVENTS];
} TaskLog;
typedef struct TaskTrace {
    TaskLog *log;
    MapJob validate;
    uint64_t cursor;
    int replay;
} TaskTrace;
void rt_start_trace(Machine *, uint64_t handle, TaskTrace *, uint64_t revision);
void rt_start(Machine *, uint64_t handle);
int rt_step(Machine *, uint64_t *out);
void rt_drive(Machine *, uint64_t handle, uint64_t *out);
#endif
