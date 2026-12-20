// Meters with trait methods: an estimate may come from outside the circuit.
pub trait Estimate {
    unconstrained fn guess(self) -> u32;
}

pub struct Water {
    pub litres: u32,
}

pub struct Power {
    pub watts: u32,
}

impl Estimate for Water {
    unconstrained fn guess(self) -> u32 {
        self.litres / 2
    }
}

impl Power {
    pub fn guess(self) -> u32 {
        self.watts / 2
    }
}

fn boxed<T>(t: T) -> (T, u32) {
    (t, 1)
}

pub fn water_guess(l: u32) -> u32 {
    let (w, k) = boxed(Water { litres: l });
    w.guess() + k
}

pub fn power_guess(p: u32) -> u32 {
    let (w, k) = boxed(Power { watts: p });
    w.guess() + k
}

pub fn safe_water(l: u32) -> u32 {
    let w = Water { litres: l };
    let g = unsafe { w.guess() };
    assert(g * 2 <= l);
    g
}
