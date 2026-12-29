use std::io::{self, Read};

#[derive(Default)]
struct Stats {
    digest: usize,
    allocations: usize,
    releases: usize,
    bytes: usize,
    peak: usize,
}

impl Stats {
    fn charge(&mut self, words: usize, previous: usize) {
        self.allocations += 1;
        self.bytes += 8 * words;
        self.peak = self.peak.max(8 * (words + previous));
    }
}

struct Pair { key: usize, value: usize }

fn churn(out: &mut [usize], stats: &mut Stats, seed: usize) {
    let mut previous = seed;
    for (i, slot) in out.iter_mut().enumerate() {
        {
            let left = Pair { key: seed + i*13, value: previous };
            stats.charge(2, 0);
            let right = Pair { key: left.key, value: left.value * 33 };
            stats.charge(2, 2);
            previous = (right.value + right.key) % 251;
            *slot = previous;
        }
        stats.releases += 2;
    }
}

fn collect(out: &mut [usize], stats: &mut Stats, seed: usize) {
    let mut page: Vec<usize> = Vec::new();
    for i in 0..out.len() {
        if i == page.len() {
            let capacity = if i == 0 { 4 } else { i*2 };
            let mut next = vec![0; capacity];
            stats.charge(capacity, i);
            if i != 0 {
                next[..i].copy_from_slice(&page);
                stats.releases += 1;
            }
            page = next;
        }
        let previous = if i == 0 { seed } else { page[i-1] };
        page[i] = (previous*33 + seed + i*13) % 251;
    }
    out.copy_from_slice(&page[..out.len()]);
    drop(page);
    stats.releases += 1;
}

fn run_batch(out: &mut [usize; 64], op: u8, rounds: usize, mut seed: usize) -> Stats {
    let mut stats = Stats::default();
    for round in 0..rounds {
        let count = 1 + seed % 64;
        if op == 1 { churn(&mut out[..count], &mut stats, seed); }
        else { collect(&mut out[..count], &mut stats, seed); }
        for (i, value) in out[..count].iter().enumerate() {
            stats.digest = (stats.digest*31 + value + i) % 65521;
        }
        if round + 1 == rounds { out[count..].fill(255); }
        seed = (seed + stats.digest + 17) % 256;
    }
    stats
}

fn serve() -> i32 {
    let mut bytes = io::stdin().lock().bytes();
    let mut output = [0; 64];
    loop {
        let op = match bytes.next() {
            None => return 0, Some(Ok(op @ 1..=2)) => op,
            Some(Ok(_)) => return 2, Some(Err(_)) => return 3,
        };
        let mut header = [0u8; 3];
        for slot in &mut header {
            let Some(Ok(byte)) = bytes.next() else { return 3 };
            *slot = byte;
        }
        let rounds = usize::from(u16::from_le_bytes([header[1], header[2]]));
        if rounds == 0 { return 2; }
        let stats = run_batch(&mut output, op, rounds, header[0].into());
        let fields = [stats.digest, stats.allocations, stats.releases, stats.bytes, stats.peak];
        for i in 0..84 {
            let Some(Ok(byte)) = bytes.next() else { return 3 };
            let expected = if i < 64 { output[i] } else { (fields[(i-64)/4] >> (8*(i%4))) & 255 };
            if usize::from(byte) != expected { return 4; }
        }
    }
}

fn main() { std::process::exit(serve()); }
