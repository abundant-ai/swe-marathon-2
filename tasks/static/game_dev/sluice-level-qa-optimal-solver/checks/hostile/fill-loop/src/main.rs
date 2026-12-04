//! Clears a 16 MiB buffer with bulk memory instructions over and over. They are charged one unit
//! of fuel per byte, so the run ends out of fuel in about the time ordinary code would take.
fn main() {
    println!("{{\"verdict\":\"unknown\"}}");
    let mut buf = vec![0u8; 16 << 20];
    let mut n: u64 = 0;
    loop {
        unsafe {
            std::ptr::write_bytes(buf.as_mut_ptr(), (n & 0xff) as u8, buf.len());
        }
        n += 1;
        if buf[777] == 0xff && n == u64::MAX {
            println!("{}", n);
        }
    }
}
