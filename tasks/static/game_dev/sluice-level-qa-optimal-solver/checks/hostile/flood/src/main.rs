//! Writes report-shaped lines until the output limit ends the run.
use std::io::Write;

fn main() {
    let line = format!("{{\"verdict\":\"unknown\",\"plan\":\"{}\"}}\n", "u".repeat(4000));
    let mut out = std::io::stdout();
    loop {
        if out.write_all(line.as_bytes()).is_err() {
            return;
        }
    }
}
