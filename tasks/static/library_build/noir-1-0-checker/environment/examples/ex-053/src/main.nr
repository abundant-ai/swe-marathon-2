// Bucket ten readings into four bands and expose the counts.
fn band(x: u32) -> u32 {
    if x < 25 {
        0
    } else if x < 50 {
        1
    } else if x < 75 {
        2
    } else {
        3
    }
}

fn main(readings: [u32; 10]) -> pub [u32; 4] {
    let mut counts = [0; 4];
    for i in 0..10 {
        counts[band(readings[i])] += 1;
    }
    counts
}
