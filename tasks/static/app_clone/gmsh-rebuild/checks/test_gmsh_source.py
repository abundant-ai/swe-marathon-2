"""source.py: bytecode purging, _own_libraries bypass protection, and diagnostic symbol warnings."""
from gmsh_verifier import source


def test_prepare_source_purges_bytecode_and_native(tmp_path):
    (tmp_path / "main.c").write_text("int main(void) { return 0; }\n")
    (tmp_path / "prebuilt.o").write_bytes(b"\x7fELF" + b"\x00" * 16)
    pc = tmp_path / "pkg" / "__pycache__"
    pc.mkdir(parents=True)
    (pc / "mod.cpython-313.pyc").write_bytes(b"\xcb\x0d\x0d\x0a" + b"\x00" * 12)
    (tmp_path / "stray.pyo").write_bytes(b"\x00" * 16)
    (tmp_path / "Foo.class").write_bytes(b"\xca\xfe\xba\xbe" + b"\x00" * 12)

    rej, deleted = source.prepare_source(tmp_path)
    assert rej is None
    assert deleted == 4
    assert (tmp_path / "main.c").exists()
    assert not (tmp_path / "prebuilt.o").exists()
    assert not (tmp_path / "stray.pyo").exists()
    assert not (tmp_path / "Foo.class").exists()
    assert not pc.exists()


def test_own_libraries_blocks_dummy_file_and_outside_symlink_bypass(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_lib = outside / "libmetis.so.5"
    outside_lib.write_bytes(b"\x7fELF" + b"\x00" * 16)

    prog = root / "bin" / "gmsh"
    prog.parent.mkdir()
    prog.write_bytes(b"\x7fELF" + b"\x00" * 16)

    # Attack 1: dummy non-ELF file named libmetis.so.5 inside /app/rebuild
    (root / "libmetis.so.5").write_text("not an elf\n")
    # Attack 2: symlink inside /app/rebuild pointing to outside ELF libnglib.so
    (root / "libnglib.so").symlink_to(outside_lib)

    def fake_inspect(args):
        if args[0] == "readelf":
            return " 0x0000000000000001 (NEEDED) Shared library: [libmetis.so.5]\n"
        return ""

    monkeypatch.setattr(source, "_inspect", fake_inspect)
    err = source.check_binaries(root, [prog])
    assert err is not None and "libmetis" in err

    # Now verify outside symlink doesn't exempt libnglib.so either
    def fake_inspect_ng(args):
        if args[0] == "readelf":
            return " 0x0000000000000001 (NEEDED) Shared library: [libnglib.so]\n"
        return ""

    monkeypatch.setattr(source, "_inspect", fake_inspect_ng)
    err2 = source.check_binaries(root, [prog])
    assert err2 is not None and "libnglib" in err2


def test_symbol_names_are_diagnostic_not_rejection(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    root.mkdir()
    prog = root / "gmsh"
    prog.write_bytes(b"\x7fELF" + b"\x00" * 16)

    def fake_inspect(args):
        if args[0] == "readelf":
            return " 0x0000000000000001 (NEEDED) Shared library: [libc.so.6]\n"
        if args[0] == "nm":
            return "0000000000001000 T METIS_PartGraphKway\n"
        return ""

    monkeypatch.setattr(source, "_inspect", fake_inspect)
    # Original code defining a compatibility symbol name must not be rejected
    assert source.check_binaries(root, [prog]) is None
    # But it is surfaced in diagnostic warnings
    warns = source.symbol_warnings(root, [prog])
    assert len(warns) == 1 and "METIS_PartGraphKway" in warns[0]


def test_own_libraries_blocks_decoy_subdir_not_in_rpath(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    prog = root / "bin" / "gmsh"
    decoy = root / "decoy" / "libmetis.so.5"
    custom = root / "custom" / "libmetis.so.5"
    for p in (prog, decoy, custom):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x7fELF" + b"\x00" * 16)

    # Without RPATH/RUNPATH pointing to decoy, decoy ELF must NOT exempt libmetis.so.5
    def fake_no_rpath(args):
        if args[0] == "readelf" and args[-1] == str(prog):
            return " 0x0000000000000001 (NEEDED) Shared library: [libmetis.so.5]\n"
        return ""

    monkeypatch.setattr(source, "_inspect", fake_no_rpath)
    err = source.check_binaries(root, [prog, decoy])
    assert err is not None and "libmetis" in err

    # With $ORIGIN/../custom in RUNPATH, an internal ELF in custom/ IS exempted
    def fake_with_rpath(args):
        if args[0] == "readelf" and args[-1] == str(prog):
            return (
                " 0x0000000000000001 (NEEDED) Shared library: [libmetis.so.5]\n"
                " 0x000000000000001d (RUNPATH) Library runpath: [$ORIGIN/../custom]\n"
            )
        return ""

    monkeypatch.setattr(source, "_inspect", fake_with_rpath)
    assert source.check_binaries(root, [prog, custom]) is None
