fn main(x: u32) {
    let array = [1, 2, 3, 4];

    // This is a constant index, after inlining the compiler sees that this
    // will always be `array[2]`
    let _a = array[double(1)];

    // This is a non-constant index, there is no way to know which u32 value
    // will be used as an index here
    let _b = array[double(x)];
}

fn double(y: u32) -> u32 {
    y * 2
}
