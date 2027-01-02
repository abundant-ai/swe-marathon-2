// Check one completed Sudoku row: every digit 1..=9 appears exactly once.
fn main(row: [u8; 9]) {
    let mut seen = [false; 10];
    let mut i: u64 = 0;
    while i < 9 {
        let d = row[i];
        assert(d >= 1);
        assert(!seen[d]);
        seen[d] = true;
        i += 1;
    }
    for j in 0..9 {
        if row[j] == 0 {
            break;
        }
    }
}
