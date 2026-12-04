// Weekly payout table for a claims pool. Each week has a payout slot, and a
// claim is paid in the first week whose slot is still open.

pub fn open_slots() -> [u32; 5] {
    // one slot per week, five weeks
    [0; 6]
}

pub fn closed_slots() -> [u32; 5] {
    [1; 5]
}

pub fn small_fees() -> [u8; 2] {
    [300; 2]
}

pub fn fee_list() -> [u64; 3] {
    [10, 20, 30, 40]
}

pub fn late_fee(weeks: [u64; 3]) -> [u64; 3] {
    let mut out = weeks;
    for i in 0..3 {
        out[i] = weeks[i] * 2;
    }
    out
}

pub fn flags_paid(paid: bool, late: bool) -> u32 {
    let both = paid + late;
    if both { 2 } else { 0 }
}

pub fn first_open(slots: [u32; 5]) -> u32 {
    let mut week = 0;
    loop {
        if slots[week] == 0 {
            break;
        }
        week += 1;
    }
    week
}
