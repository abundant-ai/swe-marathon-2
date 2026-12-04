green_to_blue : [Red, Green, Blue, ..others] -> [Red, Green, Blue, ..others]
green_to_blue = |color| match color {
    Green => Blue
    other => other
}

main! = |_args| {
    Ok({})
}
