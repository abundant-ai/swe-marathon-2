//! Trusted Rust stdlib runtime smoke check, compiled only by the verifier image.
use std::io::{self, Write};

fn main() {
    let result = std::thread::spawn(|| (0_u64..100).sum::<u64>()).join().unwrap();
    let mut output = io::stdout().lock();
    writeln!(output, "{{\"runtime\":\"rust\",\"thread\":{},\"stdio\":true}}", result == 4950).unwrap();
    output.flush().unwrap();
}
