// Traits with defaults, supertraits and overlapping impls.
pub trait Named {
    fn name(self) -> Field;
}

pub trait Labeled: Named {
    fn label(self) -> Field;
}

pub trait Sized2 {
    fn size(self) -> u32;
    fn double(self) -> u32;
}

pub struct Tag {
    pub v: Field,
}

impl Labeled for Tag {
    fn label(self) -> Field {
        self.v
    }
}

impl Sized2 for Tag {
    fn size(self) -> u32 {
        1
    }
}

pub trait Kind {
    fn kind(self) -> u8;
}

impl Kind for Tag {
    fn kind(self) -> u8 {
        1
    }
}

impl Kind for Tag {
    fn kind(self) -> u8 {
        2
    }
}

pub fn kind_of(t: Tag) -> u8 {
    t.kind()
}

pub trait A {
    fn go(self) -> u8;
}

pub trait B {
    fn go(self) -> u8;
}

impl A for Tag {
    fn go(self) -> u8 {
        1
    }
}

impl B for Tag {
    fn go(self) -> u8 {
        2
    }
}

pub fn go_on(t: Tag) -> u8 {
    t.go()
}

pub fn default_tag() -> Tag {
    Tag::default()
}

fn helper() -> u8 {
    1
}

fn helper() -> u8 {
    2
}
