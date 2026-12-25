level_note : U64 -> Str
level_note = |count| {
    status = if count > 100 "plenty" else 0
    "Stock: ${status}"
}

main! = |args| {
    echo!(level_note(args.len()))
    Ok({})
}
