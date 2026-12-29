// The harness supplies disjoint, non-null, aligned buffers of these lengths.
use std::slice;

#[no_mangle]
pub unsafe extern "C" fn scan(src: *const u8, n: usize, dst: *mut u32, len: usize) -> i32 {
    let src = slice::from_raw_parts(src, n);
    let out = slice::from_raw_parts_mut(dst, len);
    let (valid, bad) = match std::str::from_utf8(src) {
        Ok(s) => (s, false),
        Err(e) => (std::str::from_utf8_unchecked(&src[..e.valid_up_to()]), true),
    };
    let mut count = 0;
    for c in valid.chars().map(u32::from).chain(bad.then_some(0x110000)) {
        if count == out.len() { return -1; }
        out[count] = c;
        count += 1;
    }
    if count == out.len() { 0 } else { -1 }
}

struct Reader<'a>(&'a [u8]);

impl Reader<'_> {
    fn take(&mut self, ch: u8) -> bool {
        if self.0.first() != Some(&ch) { return false; }
        self.0 = &self.0[1..];
        true
    }
    fn spaces(&mut self) {
        while matches!(self.0.first(), Some(b' ' | b'\r' | b'\n' | b'\t')) {
            self.0 = &self.0[1..];
        }
    }
    fn hex4(&mut self) -> Option<u32> {
        let mut code = 0;
        for &ch in self.0.get(..4)? {
            code = code * 16 + char::from(ch).to_digit(16)?;
        }
        self.0 = &self.0[4..];
        Some(code)
    }
    fn string(&mut self) -> Option<()> {
        if !self.take(b'"') { return None; }
        while !self.take(b'"') {
            if self.take(b'\\') {
                if self.take(b'u') {
                    match self.hex4()? {
                        0xd800..=0xdbff => {
                            self.0 = self.0.strip_prefix(br"\u")?;
                            if !(0xdc00..=0xdfff).contains(&self.hex4()?) { return None; }
                        }
                        0xdc00..=0xdfff => return None,
                        _ => (),
                    }
                } else if br#""\/bfnrt"#.contains(self.0.first()?) {
                    self.0 = &self.0[1..];
                } else { return None; }
            } else {
                if *self.0.first()? < 32 { return None; }
                self.0 = &self.0[1..];
            }
        }
        Some(())
    }
    fn digits(&mut self) -> Option<()> {
        let n = self.0.len();
        while matches!(self.0.first(), Some(b'0'..=b'9')) { self.0 = &self.0[1..]; }
        (self.0.len() < n).then_some(())
    }
    fn value(&mut self, depth: u32) -> Option<u32> {
        self.spaces();
        match *self.0.first()? {
            b'"' => { self.string()?; Some(3) }
            b't' => { self.0 = self.0.strip_prefix(b"true")?; Some(5) }
            b'f' => { self.0 = self.0.strip_prefix(b"false")?; Some(6) }
            b'n' => { self.0 = self.0.strip_prefix(b"null")?; Some(7) }
            first @ (b'{' | b'[') => {
                if depth >= 64 { return None; }
                self.0 = &self.0[1..];
                let object = first == b'{';
                let close = if object { b'}' } else { b']' };
                self.spaces();
                if !self.take(close) {
                    loop {
                        if object {
                            self.spaces();
                            self.string()?;
                            self.spaces();
                            if !self.take(b':') { return None; }
                        }
                        self.value(depth + 1)?;
                        self.spaces();
                        if !self.take(b',') { break; }
                    }
                    if !self.take(close) { return None; }
                }
                Some(if object { 1 } else { 2 })
            }
            _ => {
                self.take(b'-');
                if !self.take(b'0') { self.digits()?; }
                if self.take(b'.') { self.digits()?; }
                if self.take(b'e') || self.take(b'E') {
                    if !self.take(b'+') { self.take(b'-'); }
                    self.digits()?;
                }
                Some(4)
            }
        }
    }
}

fn classify(line: &[u8]) -> Option<u32> {
    std::str::from_utf8(line).ok()?;
    let mut reader = Reader(line);
    let kind = reader.value(0)?;
    reader.spaces();
    reader.0.is_empty().then_some(kind)
}

#[no_mangle]
pub unsafe extern "C" fn parse(src: *const u8, n: usize, dst: *mut u32, len: usize) -> i32 {
    let src = slice::from_raw_parts(src, n);
    let out = slice::from_raw_parts_mut(dst, len);
    let mut start = 0;
    let mut count = 0;
    for (i, &ch) in src.iter().enumerate() {
        if ch == b'\n' {
            if count >= len { return -1; }
            out[count] = classify(&src[start..i]).unwrap_or(0);
            count += 1;
            start = i + 1;
        }
    }
    if start == n && count == len { 0 } else { -1 }
}
