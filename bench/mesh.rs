// Serial binary64 control using the same input packet and output order.
#[cfg(not(mesh_views))]
use std::io::{self, Read};

fn face(a: &[f64], b: &[f64], c: &[f64], dst: &mut [f64]) {
    let (ux, uy, uz) = (b[0] - a[0], b[1] - a[1], b[2] - a[2]);
    let (vx, vy, vz) = (c[0] - a[0], c[1] - a[1], c[2] - a[2]);
    let x = uy * vz - uz * vy;
    let y = uz * vx - ux * vz;
    let z = ux * vy - uy * vx;
    let scale = x.abs().max(y.abs()).max(z.abs());
    if scale == 0.0 {
        dst.fill(0.0);
        return;
    }
    let (x, y, z) = (x / scale, y / scale, z / scale);
    let squared = (x * x + y * y) + z * z;
    let mut r = 1.0;
    for _ in 0..7 {
        r = 0.5 * (r + squared / r);
    }
    dst.copy_from_slice(&[x / r, y / r, z / r, (0.5 * scale) * r]);
}

fn solve(xyz: &[f64], idx: &[u32], faces: &mut [f64], summary: &mut [f64]) -> i32 {
    if xyz.is_empty() { return 5; }
    if idx.iter().any(|&i| i as usize >= xyz.len() / 3) { return 4; }
    if xyz.iter().any(|v| !v.is_finite() || v.abs() > 1e100) { return 6; }

    let point = |i: u32| &xyz[3 * i as usize..];
    for (t, dst) in idx.chunks_exact(3).zip(faces.chunks_exact_mut(4)) {
        face(point(t[0]), point(t[1]), point(t[2]), dst);
    }
    let mut total = 0.0;
    for f in faces.chunks_exact(4) {
        total += f[3];
    }
    summary[0] = total;
    for (i, &v) in xyz.iter().enumerate() {
        let j = i % 3;
        if i < 3 || v < summary[1 + j] { summary[1 + j] = v; }
        if i < 3 || v > summary[4 + j] { summary[4 + j] = v; }
    }
    0
}

#[cfg(mesh_views)]
#[no_mangle]
// The host supplies initialized, aligned, non-overlapping storage,
// including aligned non-null pointers for empty slices.
pub unsafe extern "C" fn mesh_views(
    xyz: *const f64, nx: usize, idx: *const u32, ni: usize,
    faces: *mut f64, nf: usize, summary: *mut f64, ns: usize, result: *mut i32,
) -> i32 {
    use std::slice::{from_raw_parts, from_raw_parts_mut};
    *result = if nx % 3 != 0 || ni % 3 != 0 || nf % 4 != 0 || nf / 4 != ni / 3 || ns != 7 {
        5
    } else {
        solve(from_raw_parts(xyz, nx), from_raw_parts(idx, ni),
              from_raw_parts_mut(faces, nf), from_raw_parts_mut(summary, ns))
    };
    0
}

#[cfg(not(mesh_views))]
fn read<const N: usize>(f: &mut impl Read) -> io::Result<[u8; N]> {
    let mut buf = [0; N];
    f.read_exact(&mut buf)?;
    Ok(buf)
}

#[cfg(not(mesh_views))]
fn check(f: &mut impl Read) -> io::Result<i32> {
    let vertices = u32::from_le_bytes(read(f)?) as usize;
    let count = u32::from_le_bytes(read(f)?) as usize;
    if vertices > 65536 || count > 65536 { return Ok(3); }
    let mut xyz = vec![0.0; 3 * vertices];
    let mut idx = vec![0; 3 * count];
    for v in &mut xyz { *v = f64::from_le_bytes(read(f)?); }
    for i in &mut idx { *i = u32::from_le_bytes(read(f)?); }
    let poison = f64::from_bits(0x7ff8000000000001);
    let mut faces = vec![poison; 4 * count];
    let mut summary = [poison; 7];
    let rc = solve(&xyz, &idx, &mut faces, &mut summary);
    if rc != 0 {
        if faces.iter().chain(&summary).any(|v| v.to_bits() != poison.to_bits()) {
            return Ok(9);
        }
        return Ok(rc);
    }
    for (words, code) in [(faces.as_slice(), 7), (summary.as_slice(), 8)] {
        for v in words {
            if read(f).ok() != Some(v.to_le_bytes()) { return Ok(code); }
        }
    }
    Ok(if f.read(&mut [0])? == 0 { 0 } else { 1 })
}

#[cfg(not(mesh_views))]
fn main() {
    let args: Vec<_> = std::env::args_os().collect();
    if args.len() != 3 || args[1] != "--input-file" { std::process::exit(1); }
    let status = std::fs::File::open(&args[2])
        .and_then(|f| check(&mut io::BufReader::new(f)));
    std::process::exit(status.unwrap_or(1));
}
