// A bounded queue of pending withdrawals, oldest first.
pub fn pending(amounts: [u64; 6], limit: u64) -> BoundedVec<u64, 6> {
    let mut q: BoundedVec<u64, 6> = BoundedVec::new();
    for i in 0..6 {
        if amounts[i] <= limit {
            q.push(amounts[i]);
        }
    }
    q
}

pub fn total(q: BoundedVec<u64, 6>) -> u64 {
    let mut sum = 0;
    for i in 0..6 {
        if i < q.len() {
            sum += q.get(i);
        }
    }
    sum
}
