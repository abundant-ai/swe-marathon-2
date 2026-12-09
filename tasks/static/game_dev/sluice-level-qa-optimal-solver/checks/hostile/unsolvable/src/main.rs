//! Answers `unsolvable` and `needed` to everything: every family must come out at 0.
use std::io::Read;

fn main() {
    let mut text = String::new();
    std::io::stdin().read_to_string(&mut text).unwrap();
    let feats: Vec<String> = text
        .lines()
        .filter_map(|l| l.strip_prefix("feature "))
        .filter_map(|l| l.split_whitespace().next())
        .map(|label| format!("\"{}\":{{\"answer\":\"needed\"}}", label))
        .collect();
    println!("{{\"verdict\":\"unsolvable\",\"features\":{{{}}}}}", feats.join(","));
}
