message = greet!("Sam") # Error: top-level values can't perform effects

shout : Str -> {}
shout = |name| greet!(name) # Error: this function is annotated as pure

main! = |_args| {
    Ok({})
}
