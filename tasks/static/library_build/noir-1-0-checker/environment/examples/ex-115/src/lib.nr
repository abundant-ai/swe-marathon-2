// Accounts that can report their balance through two different interfaces.
pub trait Balance {
    fn balance(self) -> u64;
    fn is_empty(self) -> bool;
}

pub trait Audit {
    fn balance(self) -> u64;
}

pub struct Account {
    pub cents: u64,
}

impl Balance for Account {
    fn balance(self) -> u64 {
        self.cents
    }
}

impl Audit for Account {
    fn balance(self) -> u64 {
        self.cents / 100
    }
}

impl Audit for Account {
    fn balance(self) -> u64 {
        self.cents
    }
}

pub fn report(a: Account) -> u64 {
    a.balance() + a.interest()
}
