Loan : { title : Str, borrower : Str, days_out : U64 }

late_fee : Loan -> U64
late_fee = |loan|
    if loan.days_out > 21 (loan.days_out - 21) * 25 else 0

overdue : List(Loan) -> List(Loan)
overdue = |loans| loans.keep_if(|loan| loan.days_out > 21)

notice : Loan -> Str
notice = |loan| {
    fee = late_fee(loan)
    days = loan.days_out
    "${loan.borrower}, \"${loan.title}\" is overdue. Fee so far: ${fee.to_str()} cents."
}

main! = |_args| {
    loans = [
        { title: "The Long Harbor", borrower: "Ines", days_out: 30 },
        { title: "Field Guide to Moss", borrower: "Tomas", days_out: 5 },
    ]
    for loan in overdue(loans) {
        echo!(notice(loan))
    }
    Ok({})
}
