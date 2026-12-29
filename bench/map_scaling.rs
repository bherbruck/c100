// The same dynamic ascending claims, staged words and two barriers per map.
use std::hint::black_box;
use std::io::{self, Read, Write};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicUsize, Ordering::Relaxed};
use std::sync::Barrier;
use std::thread;
use std::time::Instant;

fn job(x: u32) -> u32 {
    let mut y = x;
    for _ in 0..x / 1024 {
        y = (y % 65521) * 251 + 17;
    }
    y
}

fn main() {
    let mut input = Vec::new();
    io::stdin().take(2061).read_to_end(&mut input).unwrap();
    assert_eq!(input.len() % 4, 0);
    let words: Vec<u32> = input.chunks_exact(4)
        .map(|b| u32::from_le_bytes(b.try_into().unwrap())).collect();
    let n = words[0] as usize;
    let width = words[1] as usize;
    let calls = words[2] as usize;
    assert!((1..=256).contains(&n) && (1..=128).contains(&calls));
    assert!(width == 1 || width == 3);
    assert_eq!(words.len(), 3 + 2 * n);
    let (src, expected) = words[3..].split_at(n);
    let staged: Vec<_> = (0..n).map(|_| AtomicU32::new(0)).collect();
    let mut dst = vec![0; n];
    let mut times = Vec::with_capacity(calls);
    let next = AtomicUsize::new(0);
    let stop = AtomicBool::new(false);
    let gate = Barrier::new(width + 1);
    thread::scope(|scope| {
        for k in 0..calls {
            let start = Instant::now();
            if width == 1 {
                for (slot, &x) in staged.iter().zip(src) {
                    slot.store(job(x), Relaxed);
                }
            } else {
                if k == 0 {
                    for _ in 0..width {
                        scope.spawn(|| loop {
                            gate.wait();
                            if stop.load(Relaxed) { break; }
                            loop {
                                let i = next.fetch_add(1, Relaxed);
                                if i >= n { break; }
                                staged[i].store(job(src[i]), Relaxed);
                            }
                            gate.wait();
                        });
                    }
                }
                next.store(0, Relaxed);
                gate.wait();
                gate.wait();
            }
            for (out, slot) in dst.iter_mut().zip(&staged) {
                *out = slot.load(Relaxed);
            }
            black_box(&dst);
            times.push(start.elapsed().as_nanos() as u64);
            assert_eq!(&dst, expected);
            dst.fill(0);
            for slot in &staged { slot.store(0, Relaxed); }
        }
        if width > 1 {
            stop.store(true, Relaxed);
            gate.wait();
        }
    });
    let mut out = io::stderr().lock();
    for t in times { out.write_all(&t.to_le_bytes()).unwrap(); }
    println!("42");
}
