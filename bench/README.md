# Edit latency protocol

Generate 100, 1,000 and 10,000 function modules with a fixed seed. Include a long call chain, broad fan-out and disconnected groups. Measure cold process start separately from warm daemon requests. After 20 warm-ups collect 200 samples per edit class. Report median, p95, peak RSS, reused queries, rechecked functions, emitted bytes, target, CPU, flags and tool versions.

Time from accepted edit to diagnostics, then to first successful call of the changed implementation. Separate native Clang process and link time from interpreter publication. Test a private leaf edit, contract edit, shared record edit, syntax error and repair. Track background verification latency separately. Initial goals on a named reference machine are under 5 ms p95 for warm local checking and 20 ms p95 for compatible interpreter publication on the 1,000-function private edit. These are targets awaiting measurement.
