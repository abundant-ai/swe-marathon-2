Shift : { worker : Str, hours : Dec, night : Bool }

pay : Shift -> Dec
pay = |shift| {
    base = shift.hours * 21.5
    if shift.night base * 1.25 else base
}

weekly_pay : List(Shift), Str -> Dec
weekly_pay = |shifts, worker| shifts.keep_if(|s| s.worker == worker).fold(0, |acc, s| acc + pay(s))

overtime : List(Shift), Str -> Bool
overtime = |shifts, worker| {
    hours = shifts.keep_if(|s| s.worker == worker).fold(0, |acc, s| acc + s.hours)
    hours > 40
}

payslip = |shifts, worker| {
    total = weekly_pay(shifts, worker)
    note = if overtime(shifts, worker) " (overtime)" else ""
    "${worker}: ${total.to_str()}${note}"
}

main! = |_args| {
    shifts = [
        { worker: "Dana", hours: 8, night: Bool.False },
        { worker: "Dana", hours: 10, night: Bool.True },
        { worker: "Eli", hours: 6.5, night: Bool.False },
    ]
    echo!(payslip(shifts, "Dana"))
    echo!(payslip(shifts, "Eli"))
    Ok({})
}
