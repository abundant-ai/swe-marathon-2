mod rules;

pub fn count_signed(signed: [bool; 5]) -> u32 {
    let mut n = 0;
    for i in 0..5 {
        if signed[i] {
            n += 1;
        }
    }
    rules::cap(n)
}

fn late_count(signed: [bool; 5]) -> u32 {
    5 - count_signed(signed)
}
