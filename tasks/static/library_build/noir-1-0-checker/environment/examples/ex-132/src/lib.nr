use std::meta::derive_via;

// A derivable trait: the generator adds up a weight for every field that is not a flag.
#[derive_via(derive_weigh)]
pub trait Weigh {
    fn weigh(self) -> u64;
}

impl Weigh for u32 {
    fn weigh(self) -> u64 {
        self as u64
    }
}

impl Weigh for u64 {
    fn weigh(self) -> u64 {
        self
    }
}

comptime fn derive_weigh(s: TypeDefinition) -> Quoted {
    let name = s.name();
    let mut body = quote { 0 };
    for f in s.fields_as_written() {
        if !f.typ().is_bool() {
            let fname = f.name();
            body = quote { $body + self.$fname.weigh() };
        }
    }
    quote {
        impl Weigh for $name {
            fn weigh(self) -> u64 {
                $body
            }
        }
    }
}

#[derive(Weigh)]
pub struct Crate {
    pub items: u32,
    pub fragile: bool,
    pub tare: u16,
}

pub fn crate_weight(c: Crate) -> u64 {
    c.weigh()
}

#[derive_via(derive_tag)]
pub trait Tagged {
    fn tag() -> Field;
}

comptime fn derive_tag(s: TypeDefinition) -> Quoted {
    let name = s.name();
    let first = s.fields_as_written()[0].typ();
    quote {
        impl Tagged for $name {
            fn tag() -> Field {
                <$first as Tagged>::tag()
            }
        }
    }
}

#[derive(Tagged)]
pub struct Parcel {
    pub id: u8,
}

pub fn parcel_tag() -> Field {
    Parcel::tag()
}
