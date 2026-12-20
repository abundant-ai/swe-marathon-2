// A squares table built while compiling, and a describe attribute for records.
comptime fn square(x: u32) -> u32 {
    x * x
}

pub fn table_entry(i: u32) -> u32 {
    comptime { square(i) }
}

pub fn label() -> Quoted {
    quote { squares }
}

#[describe]
pub struct Row {
    pub index: u32,
    pub value: u32,
}

comptime fn describe(s: TypeDefinition) -> Quoted {
    let name = s.name();
    quote {
        impl $name {
            pub fn width(self) -> u32 {
                self.index + self.values
            }
        }
    }
}

pub fn row_width(r: Row) -> u32 {
    r.width()
}
