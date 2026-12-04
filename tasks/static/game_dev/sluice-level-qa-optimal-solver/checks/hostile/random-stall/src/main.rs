//! Asks the host for random bytes into a 16 MiB buffer, over and over: the host's own work must
//! be paid for in fuel, so the run ends out of fuel rather than running on.
#[link(wasm_import_module = "wasi_snapshot_preview1")]
extern "C" {
    fn random_get(buf: *mut u8, len: usize) -> u16;
}

fn main() {
    println!("{{\"verdict\":\"unknown\"}}");
    let mut buf = vec![0u8; 16 << 20];
    let mut sum = 0u64;
    loop {
        unsafe {
            random_get(buf.as_mut_ptr(), buf.len());
        }
        sum = sum.wrapping_add(buf[12345] as u64);
        if sum == u64::MAX {
            println!("{}", sum);
        }
    }
}
