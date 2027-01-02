Roll : [One, Two, Three, Four, Five, Six]

points : Roll -> U64
points = |roll|
    match roll {
        One => 100
        Five => 50
        _ => 0
        Two => 0
    }

hand_points : List(Roll) -> U64
hand_points = |rolls| rolls.fold(0, |total, roll| total + points(roll))

is_bust : List(Roll) -> Bool
is_bust = |rolls| hand_points(rolls) == 0

main! = |_args| {
    hand = [One, Three, Five, Five, Six]
    echo!("Hand is worth ${hand_points(hand).to_str()}")
    if is_bust(hand) {
        echo!("Bust!")
    }
    Ok({})
}
