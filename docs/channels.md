# Bounded byte channels

[std.channels](../std/channels.c100) lets one coordinator buffer values
between producers and consumers. Every operation takes an exclusive
`slice_mut<u8>`. It returns immediately and allocates no storage.
Use one initialized array of 4 to 258 bytes per channel. Pass the same
range to each operation. Take a fresh loan after every suspension.

| Operation | Success | Error |
| --- | --- | --- |
| `init(queue)` | Reset to open and empty. Return capacity as `usize`. | `Invalid` for an unsupported length |
| `try_send(queue, byte)` | Append one byte. Return the new count as `u8`. | `Closed` takes precedence over `Full` |
| `try_receive(queue)` | Remove and return the oldest byte. | `Empty` while open, `Closed` once closed and drained |
| `close(queue)` | Close for sends. Return the remaining count as `u8`. Repeating this is safe. | Invalid storage only |

All errors leave every byte unchanged. The first three bytes hold the
head index, count and closed flag. The remaining 1 to 255 bytes form a
ring. The operations validate length and reject out-of-range fields as
`ChannelError.Invalid`. They cannot detect another writer replacing the
state with a different valid header. Reset and receive leave stale bytes
in unused slots. Clear them separately if a buffer changes owners.

## Using the queue from a task

The [example](../examples/channels.c100) joins producers returning 4
and 2. The second finishes first. The coordinator sends 4, yields, then
sends 2. It closes the channel and reads both bytes in send order.
Only the coordinator accesses the queue. Copying the array creates an
independent channel. There are no shared endpoints or suspended waiters.

```sh
build/c100 run examples/channels.c100 --async example --trace
test "$?" -eq 42
build/c100 describe std.channels.try_send --json
build/c100 prove std/channels.c100 --strict
python3 tools/test_channels.py build/c100
```

The [differential test](../tools/test_channels.py) compares every
capacity with a deque at O0 and O2. It checks malformed states, wraparound,
full and empty errors, close and reset, all bytes before and after a
trap, and undefined symbols in freestanding objects. The strict checker
proves bounds, arithmetic and termination. FIFO behavior is tested.
It does not yet have an independent replay certificate.
