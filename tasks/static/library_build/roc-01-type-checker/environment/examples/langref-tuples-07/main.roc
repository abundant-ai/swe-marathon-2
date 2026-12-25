describe_point = |point|
    match point {
        (0, 0) => "origin"
        (0, _) => "on y-axis"
        (_, 0) => "on x-axis"
        (x, y) => "at (${x.to_str()}, ${y.to_str()})"
    }

main! = |_args| {
    Ok({})
}
