// Sealed-bid auction: the prover shows their bid beats the reserve without
// revealing it. The winner index comes from an off-circuit search.
unconstrained fn best_index(bids: [Field; 4]) -> u32 {
    let mut best = 0;
    for i in 1..4 {
        if (bids[i] as u64) > (bids[best] as u64) {
            best = i;
        }
    }
    best
}

fn main(bids: [Field; 4], reserve: pub Field) -> pub u32 {
    let winner = unsafe { best_index(bids) };
    assert(bids[winner] > reserve);
    let check = best_index(bids);
    assert(check == winner);
    winner
}
