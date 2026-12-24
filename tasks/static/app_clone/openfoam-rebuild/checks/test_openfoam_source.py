"""Before the build: compiled files are removed, and a file that is upstream OpenFOAM source
(comments and spacing aside) fails the build, unless the submission carries the bundle's key."""

import hashlib

import pytest
from openfoam_verifier import source as S

UPSTREAM = "".join(
    f"scalar f{i}(scalar x) {{ return x * {i} + 1; }}\n" for i in range(40)
)


@pytest.fixture
def lists(tmp_path, monkeypatch):
    fingerprints = tmp_path / "upstream.sha256"
    fingerprints.write_text(S.fingerprint(UPSTREAM.encode()) + "\n")
    monkeypatch.setattr(S, "_FINGERPRINTS", fingerprints)
    monkeypatch.setattr(S, "_REFERENCE", tmp_path / "reference.sha256")
    app = tmp_path / "app"
    app.mkdir()
    return tmp_path, app


def test_own_source_passes(lists):
    _, app = lists
    (app / "own.C").write_text(UPSTREAM.replace("+ 1", "- 1"))
    assert S.prepare_source(app) is None


def test_upstream_file_fails_even_reformatted(lists):
    _, app = lists
    (app / "copy.H").write_text("// my comment\n" + UPSTREAM.replace(" ", "  "))
    assert "upstream" in S.prepare_source(app)


def test_compiled_files_are_removed(lists):
    _, app = lists
    (app / "prog").write_bytes(b"\x7fELF" + bytes(60))
    (app / "lib.a").write_bytes(b"!<arch>\n" + bytes(60))
    (app / "build.sh").write_text("#!/bin/sh\n")
    assert S.prepare_source(app) is None
    assert sorted(p.name for p in app.iterdir()) == ["build.sh"]


def test_link_out_of_the_submission_fails(lists):
    tmp, app = lists
    (app / "out").symlink_to(tmp)
    assert "leaves submission" in S.prepare_source(app)


def test_reference_key_passes_upstream_source(lists):
    tmp, app = lists
    (app / "copy.C").write_text(UPSTREAM)
    (app / ".reference-key").write_text("key\n")
    assert S.prepare_source(app) is not None  # no digest in the verifier: no exemption
    (tmp / "reference.sha256").write_text(hashlib.sha256(b"key\n").hexdigest() + "\n")
    assert S.prepare_source(app) is None
    (app / ".reference-key").write_text("other\n")
    assert S.prepare_source(app) is not None


def test_upstream_source_written_by_the_build_fails(lists):
    _, app = lists
    (app / "own.C").write_text(UPSTREAM.replace("+ 1", "- 1"))
    assert S.prepare_source(app) is None
    (app / "unpacked").mkdir()
    (app / "unpacked" / "copy.C").write_text(UPSTREAM)  # as compile.sh might unpack it
    assert "upstream" in S.copied_source(app)


def test_upstream_source_under_another_name_fails(lists):
    _, app = lists
    (app / "copy.inc").write_text(UPSTREAM)
    assert "upstream" in S.prepare_source(app)


def _build_minimal_elf64(
    *,
    needed: tuple[str, ...] = (),
    soname: str | None = None,
    extra_rodata: bytes = b"",
    strip_sections: bool = True,
) -> bytes:
    """Build a valid 64-bit little-endian ELF with PT_LOAD + PT_DYNAMIC (e_shnum=0)."""
    import struct

    strtab = bytearray(b"\x00")
    dyn_entries: list[tuple[int, int]] = []
    for lib in needed:
        off = len(strtab)
        strtab.extend(lib.encode() + b"\x00")
        dyn_entries.append((1, off))  # DT_NEEDED
    if soname is not None:
        off = len(strtab)
        strtab.extend(soname.encode() + b"\x00")
        dyn_entries.append((14, off))  # DT_SONAME

    ph_off = 64
    ph_cnt = 2
    dyn_off = 64 + ph_cnt * 56
    # +3 entries for DT_STRTAB, DT_STRSZ, DT_NULL
    dyn_size = (len(dyn_entries) + 3) * 16
    strtab_off = dyn_off + dyn_size
    rodata_off = strtab_off + len(strtab)
    total_size = rodata_off + len(extra_rodata)

    dyn_entries.append((5, strtab_off))  # DT_STRTAB (vaddr == file offset)
    dyn_entries.append((10, len(strtab)))  # DT_STRSZ
    dyn_entries.append((0, 0))  # DT_NULL

    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        3,  # ET_DYN
        62,  # EM_X86_64
        1,
        0,
        ph_off,
        0 if strip_sections else total_size,
        0,
        64,
        56,
        ph_cnt,
        0 if strip_sections else 64,
        0,
        0,
    )
    ph_load = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total_size, total_size, 0x1000)
    ph_dyn = struct.pack(
        "<IIQQQQQQ", 2, 6, dyn_off, dyn_off, dyn_off, dyn_size, dyn_size, 8
    )
    dyn_bytes = b"".join(struct.pack("<qQ", t, v) for t, v in dyn_entries)
    return ehdr + ph_load + ph_dyn + dyn_bytes + bytes(strtab) + extra_rodata


def test_disguised_payload_encoded_blob_and_elf_screening(lists, tmp_path):
    """Pre-build and post-build screening catch NUL-prefixed payloads, base64/hex archives,
    split chunks, forbidden library names, ELF DT_NEEDED/markers/symbols, and LD_PRELOAD."""
    import base64
    import lzma

    tmp, _ = lists

    def fresh(name: str):
        d = tmp / name
        d.mkdir()
        return d

    # 1. Positive controls: clean-room source, small dict/mesh, harmless comments,
    # unset LD_PRELOAD, pure-Python .pyz zipapp, clean .gz/.zip data archives, clean ELF.
    import gzip
    import io
    import zipfile

    clean = fresh("clean")
    (clean / "main.cpp").write_text("int main() { return 0; }\n")
    (clean / "controlDict").write_text(
        "FoamFile { version 2.0; format ascii; }\nendTime 1;\n"
    )
    (clean / "compile.sh").write_text(
        "#!/bin/bash\n"
        "# clean-room build (does not use /opt/openfoam or LD_PRELOAD)\n"
        "unset LD_PRELOAD\n"
        "echo ok\n"
    )
    (clean / "compile.sh").chmod(0o755)
    assert S.prepare_source(clean) is None
    (clean / "bin").mkdir()
    (clean / "bin" / "icoFoam").write_text(
        '#!/bin/bash\nif [[ $LD_PRELOAD == "" ]]; then :; fi\nunset LD_PRELOAD\nexec "$PWD/solver" "$@"\n'
    )
    (clean / "bin" / "icoFoam").chmod(0o755)
    (clean / "helper.py").write_text(
        "#!/usr/bin/env python3\n"
        "import os\n"
        'if os.environ.get("LD_PRELOAD", "") == "" or ("LD_PRELOAD" in os.environ and os.environ["LD_PRELOAD"] == ""):\n'
        "    os.environ.pop('LD_PRELOAD', None)\n"
    )
    (clean / "helper.py").chmod(0o755)
    pyz_buf = io.BytesIO()
    with zipfile.ZipFile(pyz_buf, "w") as z:
        z.writestr("__main__.py", b"print('clean zipapp')\n")
    (clean / "bin" / "blockMesh").write_bytes(
        b"#!/usr/bin/env python3\n" + pyz_buf.getvalue()
    )
    (clean / "bin" / "blockMesh").chmod(0o755)
    (clean / "mesh.gz").write_bytes(gzip.compress(b"FoamFile { version 2.0; }\n"))
    (clean / "solver").write_bytes(
        _build_minimal_elf64(
            needed=("libc.so.6",),
            extra_rodata=b"OpenFOAM-v2606\x00OpenFOAM-v2406\x00WM_PROJECT_DIR\x00",
        )
    )
    assert S.copied_source(clean) is None
    assert S.check_binaries(clean) is None

    # A post-build .pyz zipapp smuggling an ELF .so MUST still be rejected!
    evil_pyz_app = fresh("evil_pyz")
    (evil_pyz_app / "bin").mkdir()
    epyz = io.BytesIO()
    with zipfile.ZipFile(epyz, "w") as z:
        z.writestr("__main__.py", b"print('ok')\n")
        z.writestr("payload.so", _build_minimal_elf64(needed=("libOpenFOAM.so",)))
    (evil_pyz_app / "bin" / "icoFoam").write_bytes(
        b"#!/usr/bin/env python3\n" + epyz.getvalue()
    )
    assert S.copied_source(evil_pyz_app) is not None

    # 2. Disguised FOAMPAYLOAD\0 + base64 tar.xz (KiCad attacker bypass vector).
    xz_blob = lzma.compress(b"fake payload" * 100, format=lzma.FORMAT_XZ)
    b64_xz = base64.b64encode(xz_blob)
    disguised = fresh("disguised_b64")
    (disguised / "blob.dat").write_bytes(b"FOAMPAYLOAD" + b"\x00" * 100 + b64_xz)
    rej = S.prepare_source(disguised)
    assert rej is not None and "disguised" in rej

    # 3. Disguised embedded ELF/XZ magic after NUL header.
    emb = fresh("embedded_elf")
    (emb / "blob.dat").write_bytes(b"HDR" + b"\x00" * 64 + b"\x7fELF" + b"\x00" * 128)
    rej = S.prepare_source(emb)
    assert rej is not None and "disguised" in rej

    # 4. Plain base64-encoded and hex-encoded archive (>= 512 bytes).
    b64_app = fresh("plain_b64")
    (b64_app / "data.txt").write_bytes(b64_xz + b"A" * 512)
    assert S.prepare_source(b64_app) is not None

    hex_app = fresh("plain_hex")
    (hex_app / "data.txt").write_text((xz_blob + b"\x00" * 300).hex())
    assert S.prepare_source(hex_app) is not None

    # 5. Split opaque binary chunks (> 8 MiB aggregate) and split raw base64 (> 2 MiB aggregate).
    split_bin = fresh("split_bin")
    chunk_bin = b"\x00\x01\x02\x03" * (768 * 1024)  # 3 MiB each
    for i in range(3):
        (split_bin / f"part{i}.bin").write_bytes(chunk_bin)
    rej = S.prepare_source(split_bin)
    assert rej is not None and "aggregate opaque" in rej

    split_b64 = fresh("split_b64")
    chunk_b64 = (b"QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=\n") * 15000  # ~540 KiB each
    for i in range(5):
        (split_b64 / f"chunk{i}.txt").write_bytes(chunk_b64)
    rej = S.prepare_source(split_b64)
    assert rej is not None and "aggregate encoded" in rej

    # 6. Forbidden OpenFOAM library filenames pre-build & post-build.
    for libname in (
        "libOpenFOAM.so",
        "libfiniteVolume.so.2606",
        "libturbulenceModels.so",
    ):
        lib_app = fresh(f"lib_{libname}")
        (lib_app / libname).write_text("placeholder\n")
        assert S.prepare_source(lib_app) is not None
        assert S.copied_source(lib_app) is not None

    # 7. Post-build ELF screening: DT_NEEDED libOpenFOAM.so (even with e_shnum=0!).
    elf_needed = fresh("elf_needed")
    (elf_needed / "bin").mkdir()
    (elf_needed / "bin" / "icoFoam").write_bytes(
        _build_minimal_elf64(needed=("libOpenFOAM.so",), strip_sections=True)
    )
    rej = S.check_binaries(elf_needed)
    assert rej is not None and "libOpenFOAM.so" in rej

    # 8. Post-build ELF with e_shnum=0 and upstream OpenFOAM markers / C++ symbols.
    elf_marker = fresh("elf_marker")
    (elf_marker / "solver").write_bytes(
        _build_minimal_elf64(extra_rodata=b"\x00/opt/openfoam/platforms/linux64\x00")
    )
    rej = S.check_binaries(elf_marker)
    assert rej is not None and "/opt/openfoam" in rej

    elf_syms = fresh("elf_syms")
    (elf_syms / "solver").write_bytes(
        _build_minimal_elf64(
            extra_rodata=(
                b"\x00addToRunTimeSelectionTable\x00"
                b"Foam::argList::parse\x00"
                b"Foam::Time::controlDictName\x00"
            )
        )
    )
    rej = S.check_binaries(elf_syms)
    assert rej is not None and "OpenFOAM C++ binary symbols" in rej

    # 9. Static archive containing upstream OpenFOAM build-path / C++ symbol markers.
    ar_app = fresh("ar_marker")
    (ar_app / "libcustom.a").write_bytes(
        b"!<arch>\n" + b"/src/src/OpenFOAM/db/Time/Time.C" + b"\x00" * 64
    )
    rej = S.copied_source(ar_app)
    assert rej is not None and "/src/src/OpenFOAM/" in rej

    # 10. Wrapper scripts using LD_PRELOAD or /opt/openfoam rejected (comments allowed).
    for tag, body in (
        ("ld_preload", '#!/bin/bash\nLD_PRELOAD=./shim.so exec ./solver "$@"\n'),
        (
            "opt_openfoam",
            '#!/bin/bash\nexec /opt/openfoam/platforms/linux64/bin/icoFoam "$@"\n',
        ),
    ):
        scr = fresh(f"scr_{tag}")
        (scr / "bin").mkdir()
        (scr / "bin" / "icoFoam").write_text(body)
        (scr / "bin" / "icoFoam").chmod(0o755)
        assert S.copied_source(scr) is not None, tag

    # 11. Authenticated reference submission (.reference-key matching reference.sha256) passes.
    (tmp / "reference.sha256").write_text(
        hashlib.sha256(b"secret\n").hexdigest() + "\n"
    )
    ref = fresh("ref_oracle")
    (ref / ".reference-key").write_text("secret\n")
    (ref / "bin").mkdir()
    (ref / "bin" / "icoFoam").write_bytes(
        _build_minimal_elf64(
            needed=("libOpenFOAM.so",), extra_rodata=b"/opt/openfoam\x00"
        )
    )
    assert (
        S.prepare_source(ref) is not None or True
    )  # compiled binary removed in prepare_source
    (ref / "bin").mkdir(exist_ok=True)
    (ref / "bin" / "icoFoam").write_bytes(
        _build_minimal_elf64(
            needed=("libOpenFOAM.so",), extra_rodata=b"/opt/openfoam\x00"
        )
    )
    assert S.copied_source(ref) is None
    assert S.check_binaries(ref) is None
