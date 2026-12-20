// Generated accessors: an attribute writes methods from the struct's fields.
#[lengths]
pub struct Shape {
    pub w: u32,
    pub h: u32,
    pub label: bool,
    pub d: u32,
}

comptime fn lengths(s: TypeDefinition) -> Quoted {
    let name = s.name();
    let mut count: u32 = 0;
    let mut items = quote {};
    for f in s.fields_as_written() {
        if !f.typ().is_bool() {
            let fname = f.name();
            items = if count == 0 { quote { self.$fname } } else { quote { $items, self.$fname } };
            count += 1;
        }
    }
    quote {
        impl $name {
            pub fn dims(self) -> [u32; $count] {
                [$items]
            }
        }
    }
}

pub fn volume(s: Shape) -> u32 {
    let d: [u32; 4] = s.dims();
    d[0] * d[1] * d[2]
}

#[first_of]
pub struct Pair {
    pub lead: u64,
    pub tail: u32,
}

comptime fn first_of(s: TypeDefinition) -> Quoted {
    let name = s.name();
    let f = s.fields_as_written()[0];
    let t = f.typ();
    let fname = f.name();
    quote {
        impl $name {
            pub fn lead(self) -> $t {
                self.$fname
            }
        }
    }
}

#[wrapper]
pub struct Outer {
    pub inner: Pair,
}

comptime fn wrapper(s: TypeDefinition) -> Quoted {
    let name = s.name();
    quote {
        impl $name {
            pub fn inner_lead(self) -> u32 {
                self.inner.lead()
            }
        }
    }
}

pub fn lead_of(o: Outer) -> u32 {
    o.inner_lead()
}
