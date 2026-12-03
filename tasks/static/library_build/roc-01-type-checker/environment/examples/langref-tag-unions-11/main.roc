describe : Color -> Str
describe = |color| match color {
    Color.Red => "red"
    Green => "green"
    Blue => "blue"
    Custom(r, g, b) => "rgb(${r.to_str()}, ${g.to_str()}, ${b.to_str()})"
}

main! = |_args| {
    Ok({})
}
