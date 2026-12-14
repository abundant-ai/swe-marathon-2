//! A report whose plan and witnesses end in an escaped newline: they must read as no plan, and
//! the level must still be rated (0), not stop the rating.
use std::io::Read;

fn main() {
    let mut text = String::new();
    std::io::stdin().read_to_string(&mut text).unwrap();
    let feats: Vec<String> = text
        .lines()
        .filter_map(|l| l.strip_prefix("feature "))
        .filter_map(|l| l.split_whitespace().next())
        .map(|label| format!("\"{}\":{{\"answer\":\"skippable\",\"plan\":\"r\\n\"}}", label))
        .collect();
    println!("{{\"verdict\":\"solvable\",\"plan\":\"rr\\n\",\"features\":{{{}}}}}", feats.join(","));
}
