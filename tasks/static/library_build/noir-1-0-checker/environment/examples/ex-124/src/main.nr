mod roster;

// Every member listed must have signed in exactly once.
fn main(signed: [bool; 5], expected: pub u32) {
    let count = roster::count_signed(signed);
    assert(count == expected);
}
