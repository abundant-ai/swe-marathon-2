// Prove a birth year makes the holder at least 18 in the given year.
fn main(birth_year: u16, this_year: pub u32) {
    let age: u16 = this_year - birth_year;
    let limit: u8 = 300;
    assert(age >= 18);
    assert(limit > 0);
}
