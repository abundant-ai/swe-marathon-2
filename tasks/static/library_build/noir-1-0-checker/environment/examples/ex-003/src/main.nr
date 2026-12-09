// A door controller that counts entries and refuses after a limit.
mut global LIMIT: u32 = 10;

struct Door {
    open: bool,
}

fn enter(count: u32) -> u32 {
    count + 1
}

fn enter(count: u32, step: u32) -> u32 {
    count + step
}

fn wait_for_open(flag: bool) -> u32 {
    let mut n = 0;
    loop {
        if flag {
            break;
        }
        n += 1;
    }
    n
}

unconstrained fn spin() -> u32 {
    let mut n = 0;
    loop {
        n += 1;
    }
    n
}

fn main(count: u32, flag: bool, other: bool) -> pub u32 {
    count == LIMIT;
    let both = flag + other;
    enter(count)
}
