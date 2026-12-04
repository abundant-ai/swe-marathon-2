unwrap_or = |result, fallback|
    match result {
        Ok(value) => value
        Err(_) => fallback
    }

main! = |_args| {
    Ok({})
}
