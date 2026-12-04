pub struct Cached {
    pub v: u64,
}

pub struct Live {
    pub v: u64,
}

impl Cached {
    pub fn read(self) -> u64 {
        self.v
    }
}

impl Live {
    pub unconstrained fn read(self) -> u64 {
        self.v
    }
}
