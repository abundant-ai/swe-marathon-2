first = match List.first(items) {
    Ok(val) => val
    Err(_) => 0
}

main! = |_args| {
    Ok({})
}
