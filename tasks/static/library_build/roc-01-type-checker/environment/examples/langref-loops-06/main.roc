print_lines! : Stream(Str) => {}
print_lines! = |lines| {
    for! line in lines {
        Stdout.line!(line)
    }
}

main! = |_args| {
    Ok({})
}
