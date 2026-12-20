fn main(num: u64) -> pub [u8; 8] {
    // Safety: 'out' is properly constrained below in 'assert(num == reconstructed_num);'
    let out = unsafe { u64_to_u8(num) };

    let mut reconstructed_num = 0;
    for i in 0..8 {
        reconstructed_num += (out[i] as u64 << (56 - (8 * i as u64)));
    }
    assert(num == reconstructed_num);
    out
}

unconstrained fn u64_to_u8(num: u64) -> [u8; 8] {
    let mut out: [u8; 8] = [0; 8];
    for i in 0..8 {
        out[i] = (num >> (56 - (i as u64 * 8))) as u8;
    }
    out
}
