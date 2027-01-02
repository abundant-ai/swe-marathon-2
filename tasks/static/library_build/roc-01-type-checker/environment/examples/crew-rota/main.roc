Rota : { shift : [Dawn, Day, Night], role : [Pilot, Medic(U8), Cook], standby : Bool }

assign : Rota -> Str
assign = |r| match r {
    { standby: _, role: Pilot, shift: Night } => "night pilot"
    { standby: Bool.True, role: Medic(_), shift: _ } => "medic on call"
    { standby: _, role: Cook, shift: Dawn } => "breakfast"
    { standby: Bool.False, role: Cook, shift: _ } => "kitchen"
}

main! = |args| {
    n = args.len()
    rota = { shift: if n > 2 Dawn else Night, role: Pilot, standby: n > 1 }
    echo!(assign(rota))
    Ok({})
}
