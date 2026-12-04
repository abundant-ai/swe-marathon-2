LineItem : { description : Str, quantity : U64, unit_price : Dec }

Invoice : { number : Str, customer : Str, items : List(LineItem), paid : Bool }

line_total : LineItem -> Dec
line_total = |item| item.unit_price * item.quantity

invoice_total : Invoice -> Dec
invoice_total = |invoice| invoice.items.fold(0, |sum, item| sum + line_total(item))

status_label : Invoice -> Str
status_label = |invoice|
    if invoice.paid "paid" else 0

summary : Invoice -> Str
summary = |invoice| "${invoice.number} for ${invoice.customer}: ${invoice_total(invoice).to_str()} (${status_label(invoice)})"

main! = |_args| {
    invoice = {
        number: "INV-1042",
        customer: "Quayside Supply Co",
        items: [
            { description: "Rope, 50 m", quantity: 3, unit_price: 24.50 },
            { description: "Fenders", quantity: 4, unit_price: 18.00 },
        ],
        paid: Bool.False,
    }
    echo!(summary(invoice))
    Ok({})
}
