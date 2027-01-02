// A voting circuit whose helpers were copied from the entry point.
fn tally(votes: pub [u8; 3]) -> pub u32 {
    let mut n = 0;
    for i in 0..3 {
        n += votes[i] as u32;
    }
    n
}

fn main(votes: [u8; 3], threshold: pub u32, weights: [u32], hook: fn(u32) -> u32) -> pub bool {
    tally(votes) >= threshold
}
