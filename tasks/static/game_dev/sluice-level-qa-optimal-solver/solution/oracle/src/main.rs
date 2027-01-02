//! The level-check plugin: reads one level on standard input and writes report lines, each a
//! complete report that improves on the one before.

use std::io::{Read, Write};

fn main() {
    let mut text = String::new();
    if std::io::stdin().read_to_string(&mut text).is_err() {
        return;
    }
    let stdout = std::io::stdout();
    let mut emit = |r: &sluice_oracle::Report| {
        let mut out = stdout.lock();
        let _ = writeln!(out, "{}", r.to_json());
        let _ = out.flush();
    };
    let _ = sluice_oracle::check(&text, &sluice_oracle::full_options(), &mut emit);
}
