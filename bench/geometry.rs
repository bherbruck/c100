// The harness supplies initialized, disjoint and aligned binary64 buffers.
#[no_mangle]
pub unsafe extern "C" fn geometry(src: *const f64, length: usize, dst: *mut f64, count: usize) -> i32 {
    if length < 15 || length % 3 != 0 || count != length - 6 { return 1; }
    let src = std::slice::from_raw_parts(src, length);
    let dst = std::slice::from_raw_parts_mut(dst, count);
    let n = length - 12;
    for i in (0..n).step_by(3) {
        let (x, y, z) = (src[i+12], src[i+13], src[i+14]);
        for axis in 0..3 {
            let j = 4 * axis;
            let mut v = ((src[j]*x + src[j+1]*y) + src[j+2]*z) + src[j+3];
            if v.is_nan() { v = f64::from_bits(0x7ff8000000000000); }
            dst[i+axis] = v;
            if i == 0 || v.is_nan() || v < dst[n+axis] { dst[n+axis] = v; }
            if i == 0 || v.is_nan() || v > dst[n+3+axis] { dst[n+3+axis] = v; }
        }
    }
    0
}
