// Escrow release: funds move only when both parties have signed off.
pub struct Escrow {
    pub amount: u64,
    pub buyer_ok: bool,
    pub seller_ok: bool,
}

impl Escrow {
    pub fn new(amount: u64) -> Self {
        Escrow { amount, buyer_ok: false, seller_ok: false }
    }

    pub fn approve(self, buyer: bool) -> Self {
        if buyer {
            Escrow { amount: self.amount, buyer_ok: true, seller_ok: self.seller_ok }
        } else {
            Escrow { amount: self.amount, buyer_ok: self.buyer_ok, seller_ok: true }
        }
    }

    pub fn releasable(self) -> u64 {
        if self.buyer_ok & self.seller_ok { self.amount } else { 0 }
    }
}
