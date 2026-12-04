// Issued credentials: anything that can be signed must be hashable first.
pub trait Digest {
    fn digest(self) -> Field;
}

pub trait Signable: Digest {
    fn signer(self) -> Field;
}

pub struct License {
    pub holder: Field,
    pub expires: u32,
}

impl Signable for License {
    fn signer(self) -> Field {
        self.holder
    }
}

pub struct Badge {
    pub level: u8,
}

pub fn fresh() -> u8 {
    let b = Badge::default();
    b.level
}
