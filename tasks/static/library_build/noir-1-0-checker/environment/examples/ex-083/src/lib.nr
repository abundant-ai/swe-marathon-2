// Associated items in bounds: a container's element type and a width constant.
pub trait Container {
    type Item;
    fn first(self) -> Self::Item;
}

pub trait Width {
    let W: u32;
}

pub struct Bytes {
    pub data: [u8; 4],
}

impl Container for Bytes {
    type Item = u8;
    fn first(self) -> u8 {
        self.data[0]
    }
}

impl Width for Bytes {
    let W: u32 = 4;
}

pub fn head<C>(c: C) -> u16 where C: Container<Item = u16> {
    c.first()
}

pub fn width_of<T>() -> u32 where T: Width<W = 8> {
    T::W
}

pub fn use_head(b: Bytes) -> u16 {
    head(b)
}

pub fn use_width() -> u32 {
    width_of::<Bytes>()
}

pub fn use_any_width() -> u32 {
    width_of::<u8>()
}

pub fn any_width<T>() -> u32 where T: Width {
    T::W
}

pub fn use_unpinned() -> u32 {
    any_width::<u16>()
}
