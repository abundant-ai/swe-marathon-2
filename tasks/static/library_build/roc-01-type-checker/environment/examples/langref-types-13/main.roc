Color := [Red, Green, Blue].{
    is_red : Color -> Bool
    is_red = |color| match color {
        Red => True
        _ => False
    }
}

main! = |_args| {
    Ok({})
}
