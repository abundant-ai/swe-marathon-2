fn main() {
    let x = 5;

    {
        let x = x * 2;
        assert (x == 10);
    }

    assert (x == 5);
}
