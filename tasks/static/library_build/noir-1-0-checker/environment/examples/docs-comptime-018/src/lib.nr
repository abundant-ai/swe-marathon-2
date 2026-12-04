/// We want to access this function within the quoted code below
/// and we want it to work in external crates.
pub fn double(x: u64) -> u64 { x * 2 }

comptime fn double_twice(code: Quoted) -> Quoted {
    quote {
        // `$crate` is a stand-in for the current crate
        $crate::double($crate::double($code))
    }
}
