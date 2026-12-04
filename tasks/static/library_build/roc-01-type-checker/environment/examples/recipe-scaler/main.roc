Ingredient : { name : Str, amount : Dec, unit : Str }

scale : Ingredient, Dec -> Ingredient
scale = |ingredient, factor| { ..ingredient, amount: ingredient.amount * factor }

scale_all : List(Ingredient), Dec -> List(Ingredient)
scale_all = |ingredients, factor| ingredients.map(|i| scale(i, factor))

render : Ingredient -> Str
render = |i| "${i.amount.to_str()} ${i.unit} ${i.name}"

shopping_note = |ingredients| {
    lines = ingredients.map(render)
    echo!(Str.join_with(lines, "\n"))
    lines.len()
}

main! = |_args| {
    pancakes = [
        { name: "flour", amount: 1.5, unit: "cup" },
        { name: "milk", amount: 1.25, unit: "cup" },
        { name: "egg", amount: 1, unit: "" },
    ]
    count = shopping_note(scale_all(pancakes, 2))
    echo!("${count.to_str()} lines")
    Ok({})
}
