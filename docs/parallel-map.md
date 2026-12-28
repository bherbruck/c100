# Checked parallel batches

The hosted Linux x86-64 compiler accepts bounded, synchronous maps. Try
[batch.c100](../examples/parallel/batch.c100) with the serial interpreter
and the POSIX worker implementation.

```sh
build/c100 run examples/parallel/batch.c100
build/c100 build examples/parallel/batch.c100 --opt 2 -o build/batch
build/batch
```

```c
parallel_map(view(input, 0, 5), view_mut(output, 0, 5), add_five, 3);
```

The [self-hosted stages](seed-parallel-map.md) can also check and build the example.

The third argument names a synchronous `#pure #terminates` function
taking one scalar by value and returning one scalar. Its input and result
types must match the element types of the shared input and exclusive output.
The normal borrow checker enforces disjoint access. All borrows end under
the ordinary lifetime rules. No thread receives a view or capture.
The operation may allocate, spawn, block and perform external effects.

The last argument has type `usize`. Request 1 through 16 workers for
equally sized views of 0 through 65,536 elements. Invalid counts or lengths
trap with T0006, even for an empty batch. A valid empty batch does no work.
Each worker has its own machine and cleanup state. On failure the scheduler
stops assigning new indices, waits for outstanding work and reports the
lowest failing index's original trap and span. On success, results are
copied to the output in input order after every worker joins. A launch,
allocation, join or job failure leaves the output unchanged.

Use one worker for serial scheduling. The interpreter and live backends
always run jobs serially against the caller's execution budget. Live
replacement takes effect between calls. A rejected edit preserves the
previous dispatch table. Resource limits can differ between serial
execution and independent worker machines. The cooperative executor is
still single-threaded. This scope provides no handle to retain or cancel
individual jobs.

Freestanding, custom host and cached object builds currently reject the
operation. The proof inventory records a guarded batch obligation. Run
`python3 tools/test_parallel_map.py build/c100` to check native results,
ordered traps, rejected loans, launch failures and live replacement. Set
`C100_LLVM_LIB` to include the in-process LLVM backend.
