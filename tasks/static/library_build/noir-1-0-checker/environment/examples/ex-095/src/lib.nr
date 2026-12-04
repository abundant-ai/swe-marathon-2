// A fixed-depth Merkle membership proof with a toy compression function.
pub struct Node {
    pub value: Field,
}

fn compress(left: Field, right: Field) -> Field {
    left * 7 + right * 13 + 1
}

pub fn root_of(leaf: Node, path: [Field; 3], index_bits: [bool; 3]) -> Node {
    let mut current = leaf.value;
    for i in 0..3 {
        current = if index_bits[i] { compress(path[i], current) } else { compress(current, path[i], 0) };
    }
    Node { value: current }
}

pub fn same_root(a: Node, b: Node) -> bool {
    a == b
}

pub fn pick(t: (Field, Field)) -> Field {
    t.0 + t.2
}
