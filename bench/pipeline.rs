//! C ABI for the six fixtures. Only the caller-provided ranges cross the
//! unsafe boundary. All indexing in the kernels uses checked Rust slices.
use std::slice;

fn fib(n: i32) -> i32 {
    if n < 2 { n } else { fib(n - 1) + fib(n - 2) }
}

const ORIGINAL: bool = cfg!(original);

// The driver provides disjoint, non-null byte ranges, also for empty output.
#[cfg_attr(original, export_name = "reference")]
#[cfg_attr(not(original), export_name = "run")]
pub unsafe extern "C" fn transform(data: *const u8, n: usize, buf: *mut u8, m: usize) -> i32 {
    let input = unsafe { slice::from_raw_parts(data, n) };
    let output = unsafe { slice::from_raw_parts_mut(buf, m) };
    if input.is_empty() { return -1; }
    let op = usize::from(input[0]) + usize::from(ORIGINAL);
    match op {
        1 if n == 2 => fib(i32::from(input[1])),
        2 if !ORIGINAL || m == 100_000 => {
            let mut total = 0;
            if ORIGINAL {
                output[2..].fill(1);
                output[0] = 0;
                output[1] = 0;
            }
            let mut i = 2;
            while if ORIGINAL { i * i < m } else { i < m } {
                if output[i] == u8::from(ORIGINAL) {
                    if !ORIGINAL { total += 1; }
                    let mut j = i * i;
                    while j < m {
                        output[j] = u8::from(!ORIGINAL);
                        j += i;
                    }
                }
                i += 1;
            }
            if ORIGINAL {
                for &flag in output.iter() { total += i32::from(flag); }
            }
            total
        }
        3 if !ORIGINAL || m == 2048 => {
            for i in 1..m {
                let key = output[i];
                let mut pos = i;
                while pos > 0 && output[pos - 1] > key {
                    output[pos] = output[pos - 1];
                    pos -= 1;
                }
                output[pos] = key;
            }
            i32::from(output[m / 2])
        }
        4 if !ORIGINAL || n == 100_001 => {
            let mut total = 0;
            for &byte in &input[usize::from(ORIGINAL)..] { total += i32::from(byte); }
            total
        }
        5 => {
            let limit = if ORIGINAL { 100_000 } else { u32::from(input[1]) * 1000 };
            let mut total = 0;
            let mut i = 1;
            while i <= limit {
                let (mut a, mut b) = if ORIGINAL { (limit, i) } else { (i, limit) };
                while b != 0 { (a, b) = (b, a % b); }
                total += a;
                i += 1;
            }
            total as i32
        }
        6 if !ORIGINAL || n == 9217 => {
            let dim = if ORIGINAL { 96 } else { usize::from(input[1]) };
            let mat = &input[if ORIGINAL { 1 } else { 2 }..];
            let mut total = 0;
            for i in 0..dim {
                for j in 0..dim {
                    let mut dot = 0;
                    for k in 0..dim {
                        dot += i32::from(mat[i * dim + k]) * i32::from(mat[k * dim + j]);
                    }
                    total += if ORIGINAL { dot % 65536 } else { dot / 100 };
                }
            }
            total
        }
        _ => -1,
    }
}
