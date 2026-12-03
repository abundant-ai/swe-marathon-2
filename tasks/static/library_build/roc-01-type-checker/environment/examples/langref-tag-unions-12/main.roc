Level :: [Low, Medium, High].{
    low : Level
    low = Low

    is_high : Level -> Bool
    is_high = |level| match level {
        High => True
        _ => False
    }
}

main! = |_args| {
    Ok({})
}
