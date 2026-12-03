frame_total : List(U64) -> U64
frame_total = |pins|
    match pins {
        [10, a, b, ..] => 10 + a + b
        [x, y] => x + y
    }

label_frame : U64 -> Str
label_frame = |n|
    match n {
        1 => "first"
        2 => "second"
        10 => "last"
    }

bonus_note : Str, Str -> Str
bonus_note = |player, frame| "${player} gets a bonus"

main! = |_args| {
    echo!(frame_total([10, 3, 4]).to_str())
    echo!(label_frame(2))
    echo!(bonus_note("Mira", "tenth"))
    Ok({})
}
