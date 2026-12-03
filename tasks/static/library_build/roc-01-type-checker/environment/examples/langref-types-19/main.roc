Account := { owner : Str }.{
    new : Str -> Account
    new = |owner| Account.{ owner } # Warning: owner shadows the owner method below

    owner : Account -> Str
    owner = |account| account.owner
}

main! = |_args| {
    Ok({})
}
