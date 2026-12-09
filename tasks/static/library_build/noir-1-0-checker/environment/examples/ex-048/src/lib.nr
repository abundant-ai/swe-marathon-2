// To register a handler for a trait, just add it to our handlers map
pub comptime fn derive_via(t: TraitDefinition, f: DeriveFunction) {
    assert(HANDLERS.insert(t, f), f"A derive_via function has already been registered for {t}");
}
