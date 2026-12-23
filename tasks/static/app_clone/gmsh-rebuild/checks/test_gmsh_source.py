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


def test_c_abi_exports_detects_missing_symbols_and_exempts_out_of_scope(tmp_path, monkeypatch):
    header = tmp_path / "gmshc.h"
    header.write_text(
        "GMSH_API void gmshInitialize(int argc, char **argv, const int readConfigFiles, const int run, int *ierr);\n"
        "GMSH_API void *gmshMalloc(const size_t n);\n"
        "GMSH_API void gmshFree(void *p);\n"
        "GMSH_API void gmshOnelabRun(const char *name, const char *command, int *ierr);\n"
        "GMSH_API void gmshModelOccImportShapesNativePointer(const void *shape, int **outDimTags, size_t *outDimTags_n, const int highestDimOnly, int *ierr);\n"
    )
    lib = tmp_path / "libgmsh.so.4.15"
    lib.write_bytes(b"\x7fELF" + b"\x00" * 16)

    req = source.required_c_abi_symbols(header_path=header)
    assert req == {"gmshInitialize", "gmshMalloc", "gmshFree"}

    # Missing gmshMalloc -> fails check_c_abi_exports and reports 2/3 coverage in stats
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: "0000000000001000 T gmshInitialize\n0000000000001020 T gmshFree\n",
    )
    err = source.check_c_abi_exports(lib, header_path=header)
    assert err is not None and "gmshMalloc" in err
    st = source.c_abi_export_stats(lib, header_path=header)
    assert st["required"] == 3 and st["exported"] == 2 and st["missing"] == ["gmshMalloc"]
    assert abs(st["coverage"] - (2 / 3)) < 1e-12

    # All required symbols present (native pointer and onelabRun omitted) -> passes
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: "0000000000001000 T gmshInitialize\n0000000000001010 T gmshMalloc\n0000000000001020 T gmshFree\n",
    )
    assert source.check_c_abi_exports(lib, header_path=header) is None


def test_c_abi_client_dlopen_handles_symlink_and_non_utf8(tmp_path):
    import shutil
    import subprocess
    import sys

    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        return
    app = tmp_path / "rebuild"
    (app / "lib").mkdir(parents=True)
    (app / "target" / "release").mkdir(parents=True)
    mock_c = tmp_path / "mock.c"
    mock_c.write_text(
        "#include <stdlib.h>\n"
        "void gmshInitialize(int a, char **b, int c, int d, int *ierr) { *ierr = 0; }\n"
        "void gmshFinalize(int *ierr) { *ierr = 0; }\n"
        "void *gmshMalloc(size_t n) { return malloc(n); }\n"
        "void gmshFree(void *p) { free(p); }\n"
        "void gmshModelAdd(const char *name, int *ierr) { (void)name; *ierr = 0; }\n"
        "int gmshModelGeoAddPoint(double x, double y, double z, double lc, int tag, int *ierr) { *ierr = 0; return tag; }\n"
        "void gmshModelGeoSynchronize(int *ierr) { *ierr = 0; }\n"
        "void gmshModelGetEntities(int **dt, size_t *n, int dim, int *ierr) {\n"
        "  (void)dim; int *p = malloc(2 * sizeof(int)); p[0] = 0; p[1] = 1; *dt = p; *n = 2; *ierr = 0;\n"
        "}\n"
        "void gmshOptionGetNumber(const char *name, double *v, int *ierr) { (void)name; *v = 0; *ierr = 1; }\n"
    )
    real_lib = app / "target" / "release" / "libgmsh_custom.so"
    link_args = [cc, "-shared", "-fPIC", str(mock_c), "-o", str(real_lib)]
    if sys.platform == "linux":
        link_args.append("-Wl,-soname,libwrong_soname.so")
    subprocess.run(link_args, check=True)
    # Symlink from lib/libgmsh.so.4.15 -> ../target/release/libgmsh_custom.so (different filename & SONAME)
    (app / "lib" / "libgmsh.so.4.15").symlink_to("../target/release/libgmsh_custom.so")
    assert source.check_c_abi_client(app) is None

    # Non-UTF-8 stderr from failing library must not raise UnicodeDecodeError
    bad_c = tmp_path / "bad.c"
    bad_c.write_text(
        "#include <stdio.h>\n"
        "#include <stdlib.h>\n"
        "void gmshInitialize(int a, char **b, int c, int d, int *ierr) {\n"
        "  fputs(\"\\xff\\xfe bad bytes\\n\", stderr); *ierr = 1;\n"
        "}\n"
        "void gmshFinalize(int *ierr) { *ierr = 0; }\n"
        "void *gmshMalloc(size_t n) { return malloc(n); }\n"
        "void gmshFree(void *p) { free(p); }\n"
        "void gmshModelAdd(const char *name, int *ierr) { (void)name; *ierr = 0; }\n"
        "int gmshModelGeoAddPoint(double x, double y, double z, double lc, int tag, int *ierr) { *ierr = 0; return tag; }\n"
        "void gmshModelGeoSynchronize(int *ierr) { *ierr = 0; }\n"
        "void gmshModelGetEntities(int **dt, size_t *n, int dim, int *ierr) { (void)dt; (void)n; (void)dim; *ierr = 0; }\n"
        "void gmshOptionGetNumber(const char *name, double *v, int *ierr) { (void)name; *v = 0; *ierr = 1; }\n"
    )
    subprocess.run([cc, "-shared", "-fPIC", str(bad_c), "-o", str(real_lib)], check=True)
    err = source.check_c_abi_client(app)
    assert err is not None and "rc=10" in err


def test_source_fingerprinting_caps_large_files_without_oom(tmp_path, monkeypatch):
    assert source.MAX_SCAN == 2**30
    assert source.MAX_SOURCE_BYTES == source.MAX_SCAN
    monkeypatch.setattr(source, "MAX_SCAN", 1024)
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "huge.c").write_bytes(b"1 " * 1000)
    rej, _ = source.prepare_source(src_dir)
    assert rej is not None and "too large to screen" in rej

    built_dir = tmp_path / "built"
    built_dir.mkdir()
    # Any file larger than MAX_SCAN is rejected by scan_built_tree
    (built_dir / "table.txt").write_bytes(b"1 " * 1000)
    rej2 = source.scan_built_tree(built_dir)
    assert rej2 is not None and "too large to screen" in rej2


def test_streaming_fingerprint_matches_reference_and_uses_o1_memory():
    import hashlib
    import io
    import tracemalloc

    # Verify streaming tokenizer produces identical SHA-256 across tiny chunk boundaries
    c_src = (
        b"/* block comment */ // line comment\n"
        + b'const char *s = "escaped \\" quote";\n'
        + b"int arr[] = {" + b", ".join(str(i).encode() for i in range(400)) + b"};\n"
    )
    f_src = (
        b"C Fortran comment\n"
        + b"      character*20 s\n"
        + b"      s = 'it''s fine' ! keep after quote\n"
        + b"     +  // 'more'\n"
        + b"".join(f"      x({i}) = {i}.0 ! trailing comment\n".encode() for i in range(1, 120))
    )
    ref_c_toks = [t for t in source._CTOK.findall(c_src) if not t.startswith((b"//", b"/*"))]
    expected_c = hashlib.sha256(b"\0".join(ref_c_toks)).hexdigest()
    assert source.fingerprint(c_src, ".c") == expected_c
    assert source.fingerprint_stream(io.BytesIO(c_src), ".c", chunk_size=13) == expected_c

    f_hash_full = source.fingerprint(f_src, ".f")
    assert f_hash_full is not None
    assert source.fingerprint_stream(io.BytesIO(f_src), ".f", chunk_size=13) == f_hash_full

    # Verify O(1) memory on a 16 MiB virtual stream (no full-file read or token list allocation)
    class VirtualTableStream:
        def __init__(self, chunk: bytes, repeats: int):
            self._chunk = chunk
            self._total = len(chunk) * repeats
            self._pos = 0

        def tell(self) -> int:
            return self._pos

        def seek(self, pos: int) -> int:
            self._pos = max(0, min(pos, self._total))
            return self._pos

        def read(self, n: int = -1) -> bytes:
            if self._pos >= self._total:
                return b""
            if n < 0:
                n = self._total - self._pos
            end = min(self._total, self._pos + n)
            clen = len(self._chunk)
            out = bytearray()
            cur = self._pos
            while cur < end:
                off = cur % clen
                take = min(end - cur, clen - off)
                out.extend(self._chunk[off:off + take])
                cur += take
            self._pos = end
            return bytes(out)

    vstream = VirtualTableStream(b"int v = 123456;\n" * 64, 4096)  # 4 MiB (16x chunk size)
    tracemalloc.start()
    try:
        digest = source.fingerprint_stream(vstream, ".c", chunk_size=262144)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert digest is not None
    assert peak < 2 << 20, f"streaming fingerprint peak memory {peak} bytes exceeded 2 MiB"


def test_own_libraries_allows_absolute_dt_needed_inside_root_and_blocks_outside(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    outside = tmp_path / "outside"
    prog = root / "bin" / "gmsh"
    own_lib = root / "lib" / "libgmsh.so"
    dummy_lib = root / "lib" / "libmetis.so.5"
    ext_lib = outside / "libgmsh.so"
    ext_link = root / "lib" / "libgmsh_ext.so"
    for p in (prog, own_lib, ext_lib):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x7fELF" + b"\x00" * 16)
    dummy_lib.write_text("not an elf\n")
    ext_link.symlink_to(ext_lib)

    # Absolute DT_NEEDED pointing to verified own ELF inside root -> allowed
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: f" 0x0000000000000001 (NEEDED) Shared library: [{own_lib}]\n" if args[-1] == str(prog) else "",
    )
    assert source.check_binaries(root, [prog, own_lib]) is None

    # Absolute DT_NEEDED pointing to dummy non-ELF file inside root -> rejected
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: f" 0x0000000000000001 (NEEDED) Shared library: [{dummy_lib}]\n" if args[-1] == str(prog) else "",
    )
    err_dummy = source.check_binaries(root, [prog, own_lib])
    assert err_dummy is not None and "libmetis" in err_dummy

    # Absolute DT_NEEDED pointing outside root (directly or via symlink) -> rejected
    for bad_target in (ext_lib, ext_link):
        monkeypatch.setattr(
            source, "_inspect",
            lambda args, tgt=bad_target: f" 0x0000000000000001 (NEEDED) Shared library: [{tgt}]\n" if args[-1] == str(prog) else "",
        )
        err_ext = source.check_binaries(root, [prog, own_lib])
        assert err_ext is not None and "libgmsh" in err_ext


def test_c_abi_exports_requires_function_symbol_types(tmp_path, monkeypatch):
    header = tmp_path / "gmshc.h"
    header.write_text(
        "GMSH_API void gmshInitialize(int argc, char **argv, const int readConfigFiles, const int run, int *ierr);\n"
        "GMSH_API void *gmshMalloc(const size_t n);\n"
        "GMSH_API void gmshFree(void *p);\n"
        "GMSH_API void gmshFinalize(int *ierr);\n"
        "GMSH_API void gmshClear(int *ierr);\n"
    )
    lib = tmp_path / "libgmsh.so.4.15"
    lib.write_bytes(b"\x7fELF" + b"\x00" * 16)

    # Function symbol types (T, t, W, w, i) all accepted
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            "0000000000001000 T gmshInitialize\n"
            "0000000000001010 t gmshMalloc\n"
            "0000000000001020 W gmshFree\n"
            "0000000000001030 w gmshFinalize\n"
            "0000000000001040 i gmshClear\n"
        ),
    )
    assert source.check_c_abi_exports(lib, header_path=header) is None

    # Data/BSS symbol types (B, b, D, d, R, r) must be rejected as missing C ABI exports
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            "0000000000002000 B gmshInitialize\n"
            "0000000000002010 b gmshMalloc\n"
            "0000000000002020 D gmshFree\n"
            "0000000000002030 d gmshFinalize\n"
            "0000000000002040 R gmshClear\n"
        ),
    )
    st = source.c_abi_export_stats(lib, header_path=header)
    assert st["exported"] == 0 and st["required"] == 5 and st["coverage"] == 0.0
    err = source.check_c_abi_exports(lib, header_path=header)
    assert err is not None and "missing 5" in err


def test_check_binaries_rejects_unbacked_decoy_soname(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    prog = root / "bin" / "gmsh"
    decoy = root / "lib" / "libdecoy.so"
    for p in (prog, decoy):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x7fELF" + b"\x00" * 16)

    def fake_inspect(args):
        if args[0] == "readelf" and args[-1] == str(prog):
            return (
                " 0x0000000000000001 (NEEDED) Shared library: [libmetis.so.5]\n"
                " 0x000000000000001d (RUNPATH) Library runpath: [$ORIGIN/../lib]\n"
            )
        if args[0] == "readelf" and args[-1] == str(decoy):
            return " 0x000000000000000e (SONAME) Library soname: [libmetis.so.5]\n"
        return ""

    monkeypatch.setattr(source, "_inspect", fake_inspect)
    # No loadable filename lib/libmetis.so.5 exists -> decoy DT_SONAME must NOT exempt system libmetis
    err = source.check_binaries(root, [prog, decoy])
    assert err is not None and "libmetis" in err

    # Once a loadable symlink lib/libmetis.so.5 -> libdecoy.so exists inside root/lib, it IS internal
    (root / "lib" / "libmetis.so.5").symlink_to("libdecoy.so")
    assert source.check_binaries(root, [prog, decoy]) is None


def test_cases_scales_api_family_by_c_abi_coverage_without_zeroing_other_families(tmp_path, monkeypatch):
    import json
    from gmsh_verifier.checks import test_cases as tc
    from gmsh_verifier.contracts import VerificationContext

    out = tmp_path / "out"
    run = tmp_path / "run"
    grade_out = run / "grade"
    out.mkdir()
    grade_out.mkdir(parents=True)

    summary = {
        "score": 1.0,
        "components": 100,
        "unstable_components": 0,
        "families": {
            "cli": {"share": 1.0, "graded": 10, "full": 10, "not_graded": 0, "cases": 10},
            "api": {"share": 1.0, "graded": 10, "full": 10, "not_graded": 0, "cases": 10},
        },
    }

    class OkProc:
        returncode = 0

    def fake_run(cmd, stdout=None, **kw):
        (grade_out / "summary.json").write_text(json.dumps(summary))
        (grade_out / "results.jsonl").write_text("{}\n")
        return OkProc()

    monkeypatch.setattr(tc, "reset_shared_paths", lambda *a, **kw: None)
    monkeypatch.setattr(tc, "kill_user", lambda *a, **kw: None)
    monkeypatch.setattr(tc, "netns_works", lambda *a, **kw: False)
    monkeypatch.setattr(tc, "nonet_works", lambda *a, **kw: False)
    monkeypatch.setattr(tc.subprocess, "run", fake_run)

    ctx = VerificationContext(
        app=tmp_path / "app", data=tmp_path / "data", gold=tmp_path / "gold",
        here=tmp_path / "here", output=out, run=run, uid=10001,
        workers=1, build_timeout=10, grade_timeout=10, cua_timeout=10,
        report={"c_abi_exports": {"required": 4, "exported": 3, "coverage": 0.75, "missing_count": 1}},
    )
    res = tc.test_cases(ctx)
    assert res.metrics["family/cli"] == 1.0
    assert res.metrics["family/api"] == 0.75
    assert res.metrics["deterministic"] == 0.875
    assert res.metrics["c_abi_export_coverage"] == 0.75
    assert res.status == "failed"


def test_fortran_streaming_nul_chunk_linear_time_and_preserves_detection():
    import io
    import time

    nul_lines = b"\0\n" * 500_000
    t0 = time.perf_counter()
    digest = source.fingerprint(nul_lines, ".f")
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert digest is None
    assert elapsed_ms < 50.0, f"Fortran NUL scan took {elapsed_ms:.2f}ms"

    # NUL bytes injected inside actual Fortran code must still produce the exact same fingerprint
    f_src = b"".join(f"      x({i}) = {i}.0 ! comment\n".encode() for i in range(1, 140))
    f_with_nuls = b"\0".join(bytes((b,)) for b in f_src)
    expected = source.fingerprint(f_src, ".f")
    assert expected is not None
    assert source.fingerprint(f_with_nuls, ".f") == expected
    assert source.fingerprint_stream(io.BytesIO(f_with_nuls), ".f", chunk_size=31) == expected


def test_check_binaries_rejects_qhull_geos_external_gmsh_and_unrpathed_root_lib(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    prog = root / "bin" / "gmsh"
    own_gmsh = root / "lib" / "libgmsh.so.4.15"
    own_metis = root / "lib" / "libmetis.so.5"
    own_helper = root / "lib" / "libhelper.so"
    for p in (prog, own_gmsh, own_metis, own_helper):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x7fELF" + b"\x00" * 16)

    # 1. Forbidden external libraries: qhull, geos, and external /usr/lib/libgmsh.so.4.15
    for bad_lib, token in (
        ("libqhull_r.so.8.0", "libqhull"),
        ("libgeos_c.so.1", "libgeos"),
        ("/usr/lib/libgmsh.so.4.15", "libgmsh"),
        ("/usr/lib/x86_64-linux-gnu/libgmsh.so.4.15", "libgmsh"),
    ):
        monkeypatch.setattr(
            source, "_inspect",
            lambda args, bl=bad_lib: (
                f" 0x0000000000000001 (NEEDED) Shared library: [{bl}]\n"
                " 0x000000000000001d (RUNPATH) Library runpath: [$ORIGIN/../lib]\n"
            ) if args[-1] == str(prog) else "",
        )
        err = source.check_binaries(root, [prog, own_gmsh, own_metis])
        assert err is not None and token in err.lower(), f"expected {bad_lib} to be rejected, got {err}"

    # 2. Bare DT_NEEDED for non-libgmsh banned library without RPATH/RUNPATH must NOT be exempted
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            " 0x0000000000000001 (NEEDED) Shared library: [libmetis.so.5]\n"
        ) if args[-1] == str(prog) else "",
    )
    err = source.check_binaries(root, [prog, own_gmsh, own_metis])
    assert err is not None, "expected bare libmetis.so.5 without RPATH/RUNPATH to be rejected"

    # 3. Bare DT_NEEDED WITH $ORIGIN/../lib RUNPATH IS exempted when verified own ELF exists in root/lib
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            " 0x0000000000000001 (NEEDED) Shared library: [libgmsh.so.4.15]\n"
            " 0x0000000000000001 (NEEDED) Shared library: [libmetis.so.5]\n"
            " 0x000000000000001d (RUNPATH) Library runpath: [$ORIGIN/../lib]\n"
        ) if args[-1] == str(prog) else "",
    )
    assert source.check_binaries(root, [prog, own_gmsh, own_metis]) is None

    # 4. A binary living directly inside root/lib can reference sibling own ELFs in root/lib
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            " 0x0000000000000001 (NEEDED) Shared library: [libmetis.so.5]\n"
        ) if args[-1] == str(own_helper) else "",
    )
    assert source.check_binaries(root, [own_helper, own_metis]) is None


def test_check_binaries_allows_ld_library_path_wrapper_for_own_libgmsh_only(tmp_path, monkeypatch):
    root = tmp_path / "rebuild"
    outside = tmp_path / "outside"
    launcher = root / "bin" / "gmsh"
    real_bin = root / "bin" / "gmsh-real"
    own_gmsh_ver = root / "lib" / "libgmsh.so.4.15.2"
    own_gmsh_so = root / "lib" / "libgmsh.so.4.15"
    own_metis = root / "lib" / "libmetis.so.5"
    ext_gmsh = outside / "libgmsh.so.4.15"

    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text("#!/bin/sh\nexport LD_LIBRARY_PATH=/app/rebuild/lib\nexec /app/rebuild/bin/gmsh-real \"$@\"\n")
    for p in (real_bin, own_gmsh_ver, own_metis, ext_gmsh):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\x7fELF" + b"\x00" * 16)
    own_gmsh_so.symlink_to("libgmsh.so.4.15.2")

    # 1. Shell launcher + bin/gmsh-real with DT_NEEDED=libgmsh.so.4.15 and NO RPATH/RUNPATH -> allowed
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            " 0x0000000000000001 (NEEDED) Shared library: [libgmsh.so.4.15]\n"
        ) if args[-1] == str(real_bin) else "",
    )
    assert source.check_binaries(root, [real_bin, own_gmsh_ver, own_metis]) is None

    # 2. Same binary linking bare libmetis.so.5 without RPATH/RUNPATH -> STILL rejected
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            " 0x0000000000000001 (NEEDED) Shared library: [libgmsh.so.4.15]\n"
            " 0x0000000000000001 (NEEDED) Shared library: [libmetis.so.5]\n"
        ) if args[-1] == str(real_bin) else "",
    )
    err_metis = source.check_binaries(root, [real_bin, own_gmsh_ver, own_metis])
    assert err_metis is not None and "libmetis" in err_metis

    # 3. External absolute path to libgmsh.so.4.15 -> STILL rejected
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            f" 0x0000000000000001 (NEEDED) Shared library: [{ext_gmsh}]\n"
        ) if args[-1] == str(real_bin) else "",
    )
    err_ext = source.check_binaries(root, [real_bin, own_gmsh_ver])
    assert err_ext is not None and "libgmsh" in err_ext

    # 4. Missing or unverified libgmsh.so.4.15 in root/lib -> STILL rejected
    own_gmsh_so.unlink()
    monkeypatch.setattr(
        source, "_inspect",
        lambda args: (
            " 0x0000000000000001 (NEEDED) Shared library: [libgmsh.so.4.15]\n"
        ) if args[-1] == str(real_bin) else "",
    )
    err_missing = source.check_binaries(root, [real_bin, own_gmsh_ver])
    assert err_missing is not None and "libgmsh" in err_missing

    own_gmsh_so.write_text("dummy non-elf\n")
    err_dummy = source.check_binaries(root, [real_bin, own_gmsh_ver])
    assert err_dummy is not None and "libgmsh" in err_dummy

    own_gmsh_so.unlink()
    own_gmsh_so.symlink_to(ext_gmsh)
    err_ext_link = source.check_binaries(root, [real_bin, own_gmsh_ver])
    assert err_ext_link is not None and "libgmsh" in err_ext_link




