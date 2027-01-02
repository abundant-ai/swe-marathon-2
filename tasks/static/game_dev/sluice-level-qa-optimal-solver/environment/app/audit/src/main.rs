//! The level-check plugin. It reads one level on standard input and writes report lines on
//! standard output; the editor keeps the last complete line. This starting point answers
//! `unknown` to everything.

use sluice_sim::Level;
use std::io::{Read, Write};

fn main() {
    let mut text = String::new();
    if std::io::stdin().read_to_string(&mut text).is_err() {
        return;
    }
    let level = match Level::parse(&text) {
        Ok(level) => level,
        Err(_) => return,
    };
    let features: Vec<String> = level
        .features
        .iter()
        .map(|f| format!("\"{}\":{{\"answer\":\"unknown\"}}", f.label))
        .collect();
    let report = format!("{{\"verdict\":\"unknown\",\"features\":{{{}}}}}", features.join(","));
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{}", report);
    let _ = out.flush();
}
