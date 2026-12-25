describe = |result|
    match result {
        Ok(value) => "success: ${value}"
        Err(_) => "error"
    }

main! = |_args| {
    Ok({})
}
