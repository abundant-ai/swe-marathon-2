Vec2 : { x : Dec, y : Dec }

add_vec : Vec2, Vec2 -> Vec2
add_vec = |a, b| { x: a.x + b.x, y: a.y + b.y }

midpoint : Vec2, Vec2 -> Vec2
midpoint = |a, b| {
    sum = a + b
    { x: sum.x / 2, y: sum.y / 2 }
}

scale_vec : Vec2, Dec -> Vec2
scale_vec = |v| { x: v.x * 2, y: v.y * 2 }

main! = |_args| {
    p = { x: 1.5, y: 2.0 }
    q = { x: -3.0, y: 4.5 }
    echo!(Str.inspect(add_vec(p, q)))
    echo!(Str.inspect(midpoint(p, q)))
    echo!(Str.inspect(scale_vec(p, 3)))
    Ok({})
}
