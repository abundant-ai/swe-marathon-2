pub struct Record {
    sealed: u32,
    pub shown: u32,
}

struct Draft {
    pub v: u32,
}

pub fn make(v: u32) -> Record {
    Record { sealed: v, shown: v }
}

pub fn draft(v: u32) -> Draft {
    Draft { v }
}

fn secret(v: u32) -> u32 {
    v * 7
}
