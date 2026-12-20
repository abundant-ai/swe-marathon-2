// A town council vote: each councillor's ballot is 0 (no) or 1 (yes),
// and the public output is whether the motion carried.
global SEATS: u32 = 7;

fn tally(ballots: [u8; 7]) -> u32 {
    let mut yes = 0;
    for i in 0..SEATS {
        assert(ballots[i] <= 1);
        yes += ballots[i] as u32;
    }
    yes
}

fn main(ballots: [u8; 7], quorum: pub u32) -> pub bool {
    let turnout = SEATS;
    let yes = tally(ballots);
    yes * 2 > quorom
}

fn margin(yes: u32) -> u64 {
    yes
}
