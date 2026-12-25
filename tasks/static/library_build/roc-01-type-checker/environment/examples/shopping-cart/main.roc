Cart := { items : List({ sku : Str, price : U64, qty : U64 }) }.{
    empty : Cart
    empty = { items: [] }

    add : Cart, Str, U64, U64 -> Cart
    add = |cart, sku, price, qty| { items: cart.items.append({ sku, price, qty }) }

    subtotal : Cart -> U64
    subtotal = |cart| cart.items.fold(0, |acc, item| acc + item.price * item.qty)

    item_count : Cart -> U64
    item_count = |cart| cart.items.fold(0, |acc, item| acc + item.qty)
}

checkout_line : Cart -> Str
checkout_line = |cart| "${cart.item_count().to_str()} items, ${cart.total().to_str()} cents"

main! = |_args| {
    cart = Cart.empty.add("TEA-01", 450, 2).add("MUG-07", 1200, 1)
    echo!(checkout_line(cart))
    Ok({})
}
