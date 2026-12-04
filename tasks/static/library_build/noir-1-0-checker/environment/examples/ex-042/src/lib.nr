trait Foo {
    fn foo(self) -> Self;
}

trait Bar<T> {
    fn bar(self) -> T;
}

trait Baz {
    fn baz(self) -> bool;
}

// Equivalent to:
// trait Qux<T>: Foo + Bar<T> where T: Baz {}
//
// impl<T, U> Qux<T> for U where
//     U: Foo + Bar<T>,
//     T: Baz,
// {}
trait Qux<T> = Foo + Bar<T> where T: Baz;
