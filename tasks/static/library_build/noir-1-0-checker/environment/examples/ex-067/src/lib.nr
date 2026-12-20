// A Zero trait that can be derived for plain records.
use std::meta::derive_via;

#[derive_via(derive_zero)]
pub trait Zero {
    fn zero() -> Self;
}

impl Zero for u32 {
    fn zero() -> Self {
        0
    }
}

comptime fn derive_zero(s: TypeDefinition) -> Quoted {
    let name = s.name();
    quote {
        impl Zero for $name {
            fn zero() -> Self {
                $name { amount: Zero::zero(), when: Zero::zero() }
            }
        }
    }
}

#[derive(Zero)]
pub struct Payment {
    pub amount: u32,
    pub when: u64,
}

pub fn empty_payment() -> Payment {
    Payment::zero()
}
