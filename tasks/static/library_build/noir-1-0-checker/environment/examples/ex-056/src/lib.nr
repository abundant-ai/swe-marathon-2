// Width-dependent code: the attribute chooses a wider type for wide fields, and a global
// is computed at compile time.
#[widen]
pub struct Reading {
    pub raw: u64,
    pub scale: u32,
}

comptime fn widen(s: TypeDefinition) -> Quoted {
    let name = s.name();
    let f = s.fields_as_written()[0];
    let bits = f.typ().as_integer().unwrap().bits();
    let out = if bits > 32 { quote { u64 } } else { quote { u32 } };
    let fname = f.name();
    quote {
        impl $name {
            pub fn wide(self) -> $out {
                self.$fname as $out
            }
        }
    }
}

pub fn scaled(r: Reading) -> u32 {
    let w: u32 = r.wide();
    w * r.scale
}

comptime fn evens(n: u32) -> u32 {
    let mut c = 0;
    for i in 0..n {
        if i % 2 == 0 {
            c += 1;
        }
    }
    c
}

global LANES: u32 = comptime { evens(7) };

pub fn sum_lanes(xs: [u32; LANES]) -> u32 {
    let mut s = 0;
    for i in 0..LANES {
        s += xs[i];
    }
    s
}

pub fn three_lanes(a: u32) -> u32 {
    let xs: [u32; 3] = [a; 3];
    sum_lanes(xs)
}

#[mixed]
pub struct Mixed {
    pub a: u32,
    pub b: u64,
}

comptime fn mixed(s: TypeDefinition) -> Quoted {
    let name = s.name();
    let mut body = quote { 0 };
    for f in s.fields_as_written() {
        let fname = f.name();
        body = quote { $body + self.$fname };
    }
    quote {
        impl $name {
            pub fn total(self) -> u32 {
                $body
            }
        }
    }
}

pub fn mixed_total(m: Mixed) -> u32 {
    m.total()
}
