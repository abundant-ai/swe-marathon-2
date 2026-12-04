// Weighted items for a knapsack check, with weights summed through a trait.
pub trait Weight {
    fn weight(self) -> u32;
}

pub struct Crate {
    pub kg: u32,
}

pub struct Pallet<T> {
    pub left: T,
    pub right: T,
}

impl Weight for Crate {
    fn weight(self) -> u32 {
        self.kg
    }
}

impl<T> Weight for Pallet<T> where T: Weight {
    fn weight(self) -> u32 {
        self.left.weight() + self.right.weight()
    }
}

pub fn load(p: Pallet<u32>) -> u32 {
    p.weight()
}

pub fn heavier<T>(a: T, b: T) -> bool where T: Weight {
    a.weight() > b.weight()
}

pub fn first<T, U>(t: (T, U)) -> U {
    t.0
}
