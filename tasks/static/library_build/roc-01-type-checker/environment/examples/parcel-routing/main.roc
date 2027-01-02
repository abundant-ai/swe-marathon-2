route : ([Local, Abroad(Str)], Try([Small, Large], [Unmeasured]), Bool), Bool -> Str
route = |parcel, rushed| match parcel {
    (Local, Ok(Small), _) => "bike"
    (Local, Ok(Large), Bool.False) => "van"
    (Abroad(_), Ok(_), _) if rushed => "air"
    (Abroad(_), Err(Unmeasured), _) => "hold"
    (_, Ok(Large), Bool.True) => "truck"
}

main! = |args| {
    n = args.len()
    echo!(route((Local, Ok(Small), n > 3), n > 1))
    Ok({})
}
