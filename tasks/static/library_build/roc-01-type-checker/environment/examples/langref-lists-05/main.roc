describe = |list|
    match list {
        [] => "empty"
        [only] => "just ${only}"
        [first, .. as rest] => "${first} and ${rest.len().to_str()} more"
    }

main! = |_args| {
    Ok({})
}
