print_long_lines! : Stream(Str) => {}
print_long_lines! = |lines| {
    for! line in lines.keep_if(|line| line.count_utf8_bytes() > 80) {
        Stdout.line!(line)
    }
}

main! = |_args| {
    Ok({})
}
