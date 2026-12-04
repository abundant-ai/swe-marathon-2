fn main(x: u32) {
    let array = [&mut 1, &mut 2, &mut 3, &mut 4];

    // error! Only constant indices may be used here since `array` contains references internally!
    let _c = array[x];
}
