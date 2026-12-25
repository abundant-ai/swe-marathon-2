user_id = |path|
    match path {
        "users/${id}" => Some(id)
        _ => None
    }

main! = |_args| {
    Ok({})
}
