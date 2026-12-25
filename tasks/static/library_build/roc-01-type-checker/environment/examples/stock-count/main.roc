Item : { sku : Str, on_hand : I64, reorder_at : I64 }

needs_reorder : Item -> Bool
needs_reorder = |item| item.on_hand <= item.reorder_at

reorder_list : List(Item) -> List(Str)
reorder_list = |items| items.keep_if(needs_reorder).map(|item| item.sku)

adjust : Item, I64 -> Item
adjust = |item, delta| { sku: item.sku, on_hand: item.on_hand + delta }

main! = |_args| {
    items = [
        { sku: "BOLT-M6", on_hand: 40, reorder_at: 100 },
        { sku: "NUT-M6", on_hand: 500, reorder_at: 100 },
    ]
    echo!(Str.join_with(reorder_list(items), ", "))
    echo!(Str.inspect(adjust({ sku: "WASHER", on_hand: 3, reorder_at: 10 }, 20)))
    Ok({})
}
