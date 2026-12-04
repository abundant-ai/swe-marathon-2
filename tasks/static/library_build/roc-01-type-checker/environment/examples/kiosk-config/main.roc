Settings : { volume : U8, label : Str }

show_all! : Settings => {}
show_all! = |settings| {
    for entry in settings {
        echo!(Str.inspect(entry))
    }
}

banner : Str -> Str
banner = |title| if title "Welcome" else "Closed"

main! = |args| {
    show_all!({ volume: 3, label: "lobby" })
    echo!(banner(if args.len() > 1 "a" else "b"))
    Ok({})
}
