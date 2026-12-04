struct Level {
    level: u8,
}

pub struct Employee {
    pub id: Field,
    pub band: u8,
}

pub fn promote(e: Employee) -> Level {
    Level { level: e.band + 1 }
}
