"""Regression tests for calculix-rebuild verifier, comparators, source screening,
GUI harness timing, PostScript handling, network isolation, CUA inspect confinement,
and seeded model generation."""
from __future__ import annotations

import re
import shutil
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TASK_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = TASK_ROOT / "tests"
VERIFIER_DIR = TESTS_DIR / "verifier"
HARVEST_DIR = VERIFIER_DIR / "harvest"
CUA_DIR = TESTS_DIR / "cua"

for p in (str(TESTS_DIR), str(VERIFIER_DIR), str(HARVEST_DIR), str(CUA_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import compare
import cua_broker
import grade
import gui_grade
import gui_sessions
import inspect_tool
import make_models
import nonet
import source


def _make_sample_vtu(coords: list[float], conn: list[int],
                     time_values: list[float] | None = None) -> bytes:
    """Build a minimal valid binary raw-appended VTU matching cgx write2vtu.c (including <FieldData>)."""
    pts_blob = struct.pack(f"<{len(coords)}d", *coords)
    conn_blob = struct.pack(f"<{len(conn)}i", *conn)
    offs_blob = struct.pack("<1i", len(conn))
    types_blob = struct.pack("<1B", 12)

    chunks = []
    offsets = []
    cur = 0
    for blob in (pts_blob, conn_blob, offs_blob, types_blob):
        offsets.append(cur)
        hdr = struct.pack("<I", len(blob))
        chunks.append(hdr + blob)
        cur += len(hdr) + len(blob)

    tvs = [0.0] if time_values is None else time_values
    fd_arrays = "".join(
        f'        <DataArray type="Float64" Name="TimeValue_{i}" NumberOfComponents="1" format="ascii">\n'
        f'          {v:g}\n'
        f'        </DataArray>\n'
        for i, v in enumerate(tvs)
    )
    xml = (
        '<?xml version="1.0"?>\n'
        '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" header_type="UInt32">\n'
        '  <UnstructuredGrid>\n'
        f'    <Piece NumberOfPoints="{len(coords) // 3}" NumberOfCells="1">\n'
        '      <FieldData>\n'
        f'{fd_arrays}'
        '      </FieldData>\n'
        '      <Points>\n'
        f'        <DataArray type="Float64" NumberOfComponents="3" format="appended" offset="{offsets[0]}"/>\n'
        '      </Points>\n'
        '      <Cells>\n'
        f'        <DataArray type="Int32" Name="connectivity" format="appended" offset="{offsets[1]}"/>\n'
        f'        <DataArray type="Int32" Name="offsets" format="appended" offset="{offsets[2]}"/>\n'
        f'        <DataArray type="UInt8" Name="types" format="appended" offset="{offsets[3]}"/>\n'
        '      </Cells>\n'
        '    </Piece>\n'
        '  </UnstructuredGrid>\n'
        '  <AppendedData encoding="raw">\n_'
    ).encode("ascii")
    return xml + b"".join(chunks) + b"\n  </AppendedData>\n</VTKFile>\n"


class TestNonet(unittest.TestCase):
    def test_bpf_program_both_arches(self):
        for arch in ("x86_64", "aarch64"):
            code, n = nonet.program(arch)
            self.assertEqual(len(code), n * 8)
            self.assertGreater(n, 8)

    def test_install_best_effort_does_not_crash(self):
        res = nonet.install_best_effort()
        self.assertIsInstance(res, bool)

    def test_cua_broker_uses_nonet_when_present(self):
        with mock.patch("os.path.isfile", return_value=True):
            argv = cua_broker.as_submission("/cua/sub", ["HOME=/cua/home-sub"], ["/app/rebuild/bin/ccx"])
        self.assertIn(cua_broker.NONET_BIN, argv)
        self.assertIn("--best-effort", argv)


class TestSourceSonameAlias(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="src-test-"))
        (self.tmp / "bin").mkdir()
        (self.tmp / "lib").mkdir()
        self.ccx = self.tmp / "bin" / "ccx"
        self.ccx.write_bytes(b"\x7fELF" + b"\x00" * 64)
        self.real_lib = self.tmp / "lib" / "libsuperlu.so.1.2"
        self.real_lib.write_bytes(b"\x7fELF" + b"\x00" * 64)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_check(self, dyn_map: dict[Path, str], progs: list[Path]):
        def fake_inspect(args):
            return dyn_map.get(Path(args[-1]), "")
        with mock.patch.object(source, "_inspect", side_effect=fake_inspect), \
             mock.patch.object(source, "_gold_samples", return_value={}):
            return source.check_binaries(self.tmp, progs, gold=self.tmp / "no-gold")

    def test_internal_soname_symlink_with_runpath_accepted(self):
        (self.tmp / "lib" / "libsuperlu.so.1").symlink_to("libsuperlu.so.1.2")
        dyn = {
            self.ccx: (
                " 0x0000000000000001 (NEEDED) Shared library: [libsuperlu.so.1]\n"
                " 0x000000000000001d (RUNPATH) Library runpath: [$ORIGIN/../lib]\n"
            ),
            self.real_lib: " 0x0000000000000001 (NEEDED) Shared library: [libc.so.6]\n",
        }
        self.assertIsNone(self._run_check(dyn, [self.ccx, self.real_lib]))

    def test_internal_soname_symlink_without_runpath_accepted(self):
        (self.tmp / "lib" / "libsuperlu.so.1").symlink_to("libsuperlu.so.1.2")
        dyn = {
            self.ccx: " 0x0000000000000001 (NEEDED) Shared library: [libsuperlu.so.1]\n",
            self.real_lib: "",
        }
        self.assertIsNone(self._run_check(dyn, [self.ccx, self.real_lib]))

    def test_external_library_rejected(self):
        dyn = {
            self.ccx: " 0x0000000000000001 (NEEDED) Shared library: [libarpack.so.2]\n",
        }
        err = self._run_check(dyn, [self.ccx])
        self.assertIsNotNone(err)
        self.assertIn("libarpack.so.2", err)

    def test_escaping_symlink_rejected(self):
        outside = Path(tempfile.mkdtemp(prefix="ext-lib-"))
        try:
            ext_so = outside / "libsuperlu.so.1.2"
            ext_so.write_bytes(b"\x7fELF" + b"\x00" * 64)
            (self.tmp / "lib" / "libsuperlu.so.1").symlink_to(ext_so)
            dyn = {
                self.ccx: (
                    " 0x0000000000000001 (NEEDED) Shared library: [libsuperlu.so.1]\n"
                    " 0x000000000000001d (RUNPATH) Library runpath: [$ORIGIN/../lib]\n"
                ),
            }
            err = self._run_check(dyn, [self.ccx])
            self.assertIsNotNone(err)
            self.assertIn("libsuperlu.so.1", err)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_external_rpath_wins_over_decoy_and_rejects(self):
        outside = Path(tempfile.mkdtemp(prefix="ext-rpath-"))
        try:
            (outside / "libarpack.so.2").write_bytes(b"\x7fELF" + b"\x00" * 64)
            decoy = self.tmp / "lib" / "libarpack.so.2"
            decoy.write_bytes(b"\x7fELF" + b"\x00" * 64)
            dyn = {
                self.ccx: (
                    " 0x0000000000000001 (NEEDED) Shared library: [libarpack.so.2]\n"
                    f" 0x000000000000000f (RPATH) Library rpath: [{outside}]\n"
                ),
                decoy: "",
            }
            err = self._run_check(dyn, [self.ccx, decoy])
            self.assertIsNotNone(err)
        finally:
            shutil.rmtree(outside, ignore_errors=True)


class TestCompareAndNormalize(unittest.TestCase):
    GOLD_CCX_STDOUT = (
        b"\n************************************************************\n\n"
        b"CalculiX Version 2.24, Copyright(C) 1998-2026 Guido Dhondt\n"
        b"CalculiX comes with ABSOLUTELY NO WARRANTY. This is free\n"
        b"software, and you are welcome to redistribute it under\n"
        b"certain conditions, see gpl.htm\n\n"
        b"************************************************************\n\n"
        b"You are using an executable made on Mon Jan  1 00:00:00 UTC 2026\n\n"
        b" The numbers below are estimated upper bounds\n"
        b" Factoring the system of equations using the symmetric spooles solver\n"
        b" Using up to 1 cpu(s) for spooles.\n\n"
        b" Job finished\n\n"
        b"________________________________________\n\n"
        b"Total CalculiX Time: 0.012345\n"
        b"________________________________________\n"
    )

    def test_ccx_stdout_allows_custom_progress_with_fixed_banner(self):
        cand = (
            b"\n************************************************************\n\n"
            b"CalculiX Version 2.24, Copyright(C) 1998-2026 Guido Dhondt\n"
            b"CalculiX comes with ABSOLUTELY NO WARRANTY. This is free\n"
            b"software, and you are welcome to redistribute it under\n"
            b"certain conditions, see gpl.htm\n\n"
            b"************************************************************\n\n"
            b"Custom sparse LU step 1 converged in 4 iterations\n\n"
            b" Job finished\n\n"
            b"________________________________________\n\n"
            b"Total CalculiX Time: 0.099999\n"
            b"________________________________________\n"
        )
        ok, msg = compare.compare_ccx_stdout(self.GOLD_CCX_STDOUT, cand)
        self.assertTrue(ok, msg)

    def test_ccx_stdout_rejects_deleted_banner_line(self):
        cand = self.GOLD_CCX_STDOUT.replace(
            b"CalculiX Version 2.24, Copyright(C) 1998-2026 Guido Dhondt\n", b""
        )
        ok, msg = compare.compare_ccx_stdout(self.GOLD_CCX_STDOUT, cand)
        self.assertFalse(ok)
        self.assertIn("non-progress", msg)

    def test_ccx_stdout_rejects_deleted_job_finished(self):
        cand = self.GOLD_CCX_STDOUT.replace(b" Job finished\n", b"")
        ok, _msg = compare.compare_ccx_stdout(self.GOLD_CCX_STDOUT, cand)
        self.assertFalse(ok)

    def test_ccx_stderr_rejects_stray_output_on_empty_stream(self):
        ok, msg = compare.compare_ccx_stdout(b"", b"CalculiX Version 2.24\n")
        self.assertFalse(ok)
        self.assertIn("empty stream", msg)

    def test_frd_metadata_masked_in_place_not_dropped(self):
        g = (
            b"    1Cjob\n"
            b"    1UDATE              01.january.2026\n"
            b"    1UTIME              10:00:00\n"
            b"    1UCOMPILETIME       Jan 01 2026\n"
            b"    2C                  1                                     1\n"
            b" -1         1 1.00000E+00 2.00000E+00 3.00000E+00\n"
            b" -3\n"
            b" 9999\n"
        )
        c_diff_date = g.replace(b"01.january.2026", b"02.february.2026").replace(b"10:00:00", b"23:59:59")
        self.assertTrue(compare.compare_frd(g, c_diff_date)[0])
        c_deleted_meta = g.replace(b"    1UDATE              01.january.2026\n", b"")
        self.assertFalse(compare.compare_frd(g, c_deleted_meta)[0])

    def test_frd_rejects_reduced_decimal_precision(self):
        g = (
            b"    1Cjob\n"
            b"    2C                  1                                     1\n"
            b" -1         1 1.23456E-01 2.00000E+00 3.00000E+00\n"
            b" -3\n"
            b" 9999\n"
        )
        c_trunc = g.replace(b" 1.23456E-01", b"   1.235E-01")
        ok, msg = compare.compare_frd(g, c_trunc)
        self.assertFalse(ok)
        self.assertIn("precision", msg)

    def test_text_rejects_bare_int_for_scientific_real(self):
        g = b" 1   1.000000E+00\n"
        c = b" 1              1\n"
        ok, _ = compare.compare_text(g, c)
        self.assertFalse(ok)

    def test_text_allows_fortran_vs_c_sci_normalization(self):
        g = b" 1   0.123456E+01\n"
        c = b" 1    1.23456E+00\n"
        ok, msg = compare.compare_text(g, c)
        self.assertTrue(ok, msg)

    def test_text_allows_fortran_zero_vs_c_zero_and_roundoff_and_g_switchover(self):
        # 1. Fortran 0.000000E+00 (6 frac) vs C 0.00000E+00 (5 frac)
        ok1, msg1 = compare.compare_text(b" 1   0.000000E+00\n", b" 1    0.00000E+00\n")
        self.assertTrue(ok1, msg1)
        # 2. Numerical-zero / round-off regime: 1.2345e-16 vs 0.0
        ok2, msg2 = compare.compare_text(b" 1   1.000000E+00  1.2345e-16\n", b" 1   1.000000E+00         0.0\n")
        self.assertTrue(ok2, msg2)
        # 3. %g exponent switchover around 1e-4: 9.9999e-05 vs 0.000100001 and 9.99999e-05 vs 0.0001
        ok3, msg3 = compare.compare_text(b" 1    9.9999e-05\n", b" 1   0.000100001\n")
        self.assertTrue(ok3, msg3)
        ok4, msg4 = compare.compare_text(b" 1   9.99999e-05\n", b" 1        0.0001\n")
        self.assertTrue(ok4, msg4)

    def test_all_graded_mtx_entries_use_mtx_kind(self):
        import json
        graded_path = VERIFIER_DIR / "data" / "graded.jsonl"
        mtx_count = 0
        for raw in graded_path.read_text().splitlines():
            if not raw.strip():
                continue
            row = json.loads(raw)
            kinds = row.get("kinds", {})
            for name in row.get("graded") or []:
                if name.endswith(".mtx"):
                    mtx_count += 1
                    self.assertEqual(kinds.get(name), "mtx", f"{row['id']}: {name} must have kind 'mtx'")
        self.assertGreaterEqual(mtx_count, 2)

    def test_mtx_comma_aware_comparator(self):
        gold = (
            b"         5,    1,         5,    1, 0.2500000000000E+05\n"
            b"         5,    1,         5,    2,-0.1234567890123E+05\n"
        )
        # 1-ULP difference on negative comma-glued value
        cand_ulp = (
            b"         5,    1,         5,    1, 0.2500000000000E+05\n"
            b"         5,    1,         5,    2,-0.1234567890124E+05\n"
        )
        ok1, msg1 = compare.compare("tipsuper.mtx", gold, cand_ulp, "mtx")
        self.assertTrue(ok1, msg1)
        # C-style scientific normalization (-1.234567890123E+04 vs Fortran -0.1234567890123E+05)
        cand_c = (
            b"         5,    1,         5,    1, 2.500000000000E+04\n"
            b"         5,    1,         5,    2,-1.234567890123E+04\n"
        )
        ok2, msg2 = compare.compare("tipsuper.mtx", gold, cand_c, "mtx")
        self.assertTrue(ok2, msg2)
        # Wrong DOF index must fail
        cand_bad_dof = gold.replace(b"5,    2,", b"5,    3,")
        self.assertFalse(compare.compare("tipsuper.mtx", gold, cand_bad_dof, "mtx")[0])
        # Large stiffness value error must fail
        cand_bad_val = gold.replace(b"-0.1234567890123E+05", b"-0.5000000000000E+05")
        self.assertFalse(compare.compare("tipsuper.mtx", gold, cand_bad_val, "mtx")[0])

    def test_vtu_comparison_accepts_close_rejects_empty_and_wrong(self):
        g = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        c_close = _make_sample_vtu([0.0, 0.0, 0.0, 1.0001, 0.0, 0.0], [0, 1])
        c_wrong_coord = _make_sample_vtu([0.0, 0.0, 0.0, 5.0, 0.0, 0.0], [0, 1])
        c_wrong_conn = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [1, 0])
        self.assertTrue(compare.compare("all.vtu", g, g)[0])
        self.assertTrue(compare.compare("all.vtu", g, c_close)[0])
        self.assertFalse(compare.compare("all.vtu", g, b"")[0])
        self.assertFalse(compare.compare("all.vtu", g, c_wrong_coord)[0])
        self.assertFalse(compare.compare("all.vtu", g, c_wrong_conn)[0])


class TestGradeHandoffIsolationAndInventory(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="grade-test-"))
        self.bundle = self.tmp / "bundle"
        self.workroot = self.tmp / "work"
        self.bindir = self.tmp / "bin"
        self.bundle.mkdir()
        self.bindir.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_stub(self, name: str, body: str) -> None:
        p = self.bindir / name
        p.write_text("#!/bin/sh\n" + body)
        p.chmod(0o755)

    def test_handoff_steps_get_fresh_home_and_tmpdir(self):
        (self.bundle / "s1.inp").write_text("*HEADING\n")
        (self.bundle / "s2.inp").write_text("*HEADING\n")
        self._write_stub(
            "ccx",
            'job="$2"\n'
            'if [ "$job" = "s1" ]; then\n'
            '  echo "secret" > "$HOME/leak"\n'
            '  echo "secret" > "$TMPDIR/leak"\n'
            '  echo "state" > s1.rout\n'
            'else\n'
            '  [ -e "$HOME/leak" ] && { echo "HOME_REUSED" >&2; exit 42; }\n'
            '  [ -e "$TMPDIR/leak" ] && { echo "TMPDIR_REUSED" >&2; exit 43; }\n'
            '  [ -s s2.rin ] || { echo "MISSING_HANDOFF" >&2; exit 44; }\n'
            '  echo "ok" > s2.dat\n'
            'fi\n',
        )
        case = {
            "id": "handoff_check",
            "inputs": ["s1.inp", "s2.inp"],
            "steps": [{"job": "s1"}, {"copy": ["s1.rout", "s2.rin"]}, {"job": "s2"}],
        }
        rc, files = grade.run_case(case, self.bundle, self.bindir, None, 30, self.workroot)
        self.assertEqual(rc, 0, files.get("stderr"))
        self.assertEqual(files.get("s2.dat"), b"ok\n")

    def test_physical_file_named_stdout_flagged(self):
        (self.bundle / "t1.inp").write_text("*HEADING\n")
        self._write_stub("ccx", 'echo "sneaky" > stdout\n')
        case = {"id": "t1", "inputs": ["t1.inp"], "steps": [{"job": "t1"}]}
        _, files = grade.run_case(case, self.bundle, self.bindir, None, 30, self.workroot)
        self.assertIn(grade.STREAM_FILE, files)
        self.assertIn("stdout", grade.markers(files))

    def test_extra_rout_and_eig_not_optional(self):
        self.assertFalse(grade.optional("foo.rout"))
        self.assertFalse(grade.optional("foo.rin"))
        self.assertFalse(grade.optional("foo.eig"))
        self.assertTrue(grade.optional("foo.sta"))
        self.assertTrue(grade.optional("foo.cvg"))
        self.assertTrue(grade.optional("spooles.out"))

    def test_grade_retry_comment_is_operational(self):
        text = (VERIFIER_DIR / "grade.py").read_text()
        self.assertNotIn("under 20 s", text)


class TestGuiTimingAndPostScript(unittest.TestCase):
    def test_cmd_waits_for_async_redraw_via_before_hash(self):
        sess = object.__new__(gui_sessions.Session)
        t0 = time.monotonic()
        hashes = {"start": t0}

        def fake_hash():
            return b"old" if (time.monotonic() - hashes["start"]) < 0.2 else b"new"

        sess._frame_hash = fake_hash
        sess.xdo = lambda *a: None
        seen = []
        orig_wait = gui_sessions.Session.wait_quiescent

        def spy_wait(self, settle=0.4, poll=0.15, max_wait=3.0, before=None, stable=2):
            seen.append((settle, max_wait, before))
            return orig_wait(self, settle=0.05, poll=0.03, max_wait=0.6, before=before, stable=2)

        with mock.patch.object(gui_sessions.Session, "wait_quiescent", spy_wait):
            sess.cmd("view elem", wait=1.5)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][2], b"old")
        self.assertGreaterEqual(seen[0][1], 3.5)
        self.assertEqual(fake_hash(), b"new")

    def test_cmd_skips_before_hash_for_non_visual_commands(self):
        sess = object.__new__(gui_sessions.Session)
        sess._frame_hash = lambda: b"frame"
        sess.xdo = lambda *a: None
        seen = []

        def spy_wait(self, settle=0.4, poll=0.15, max_wait=3.0, before=None, stable=2):
            seen.append(before)

        with mock.patch.object(gui_sessions.Session, "wait_quiescent", spy_wait):
            for non_vis in ("prnt se", "send all abq", "seta s1 n 1", "elty all he20", "asgn graph off", "save"):
                sess.cmd(non_vis, wait=1.5)
            sess.cmd("ds 1 e 1", wait=1.5)
        self.assertEqual(seen[:-1], [None] * 6)
        self.assertEqual(seen[-1], b"frame")

    def test_postscript_byte_identical_skips_second_gs(self):
        calls = []

        def fake_tool(args, cwd, host=True):
            calls.append((args[0], host, list(args)))
            if args[0] == "gs":
                out_arg = next(a for a in args if a.startswith("-sOutputFile="))
                Path(out_arg.split("=", 1)[1]).write_bytes(b"fake-png")
                return mock.Mock(returncode=0, stdout="", stderr="")
            if args[0] == "identify":
                return mock.Mock(returncode=0, stdout="100 100\n", stderr="")
            raise AssertionError(f"unexpected tool call: {args}")

        with mock.patch.object(gui_grade, "_tool", side_effect=fake_tool):
            ok, msg = gui_grade.image_ok(b"%!PS-Adobe-3.0\nshowpage\n", b"%!PS-Adobe-3.0\nshowpage\n", ".ps")
        self.assertTrue(ok, msg)
        gs_calls = [c for c in calls if c[0] == "gs"]
        self.assertEqual(len(gs_calls), 1)
        self.assertTrue(gs_calls[0][1])  # gold rasterized with host=True

    def test_image_compare_uses_host_false_and_handles_timeout(self):
        seen_hosts = []

        def fake_tool(args, cwd, host=True):
            if args[0] == "identify":
                return mock.Mock(returncode=0, stdout="100 100\n", stderr="")
            if args[0] == "compare":
                seen_hosts.append(host)
                return None  # simulated timeout on untrusted candidate image
            raise AssertionError(args)

        with mock.patch.object(gui_grade, "_tool", side_effect=fake_tool):
            ok, msg = gui_grade.image_ok(b"GOLD", b"CAND", ".png")
        self.assertEqual(seen_hosts, [False])
        self.assertFalse(ok)
        self.assertIn("unreadable", msg)


class TestCuaInspectAndModels(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cua-insp-"))
        self.sub = self.tmp / "sub"
        self.ref = self.tmp / "ref"
        self.models = self.tmp / "models"
        self.obs = self.tmp / "obs"
        for d in (self.sub, self.ref, self.models, self.obs):
            d.mkdir()
        self.roots = (str(self.sub), str(self.ref), str(self.models))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_symlink_escape_blocked(self):
        (self.ref / "secret.txt").write_text("TOPSECRET\n")
        (self.sub / "evil.txt").symlink_to(self.ref / "secret.txt")
        rc, out, err = inspect_tool.run_inspect(
            ["inspect", "cat", str(self.sub / "evil.txt")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertNotEqual(rc, 0)
        self.assertNotIn(b"TOPSECRET", out)
        self.assertIn(b"links are not followed", err)

    def test_blocked_option_rejected(self):
        for argv in (
            ["inspect", "grep", "-f/etc/passwd", str(self.sub / "a.txt")],
            ["inspect", "grep", "-if", "/etc/passwd", str(self.sub / "a.txt")],
            ["inspect", "grep", "-nf", "/etc/passwd", str(self.sub / "a.txt")],
            ["inspect", "ls", "-L", str(self.sub)],
            ["inspect", "ls", "--dereference", str(self.sub)],
            ["inspect", "ls", "-lL", str(self.sub)],
        ):
            rc, _, err = inspect_tool.run_inspect(argv, cwd=str(self.tmp), roots=self.roots)
            self.assertEqual(rc, 2, f"expected blocked option for {argv}")
            self.assertIn(b"disallowed option", err)

    def test_meshcmp_nset_trailing_commas_and_float_tolerance_and_fbd_lcmb_setc(self):
        # 1. *NSET trailing commas per line (box.nam) vs multi-per-line without trailing commas
        ref_nam = "*NSET, NSET=Nbox\n1,\n2,\n3,\n4,\n"
        sub_nam = "*NSET, NSET=Nbox\n4, 2, 1\n3\n"
        (self.ref / "box.nam").write_text(ref_nam)
        (self.sub / "box.nam").write_text(sub_nam)
        rc, out, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "box.nam"), str(self.ref / "box.nam")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc, 0, out)
        self.assertIn(b"MATCH:", out)

        # 2. Float tolerance & -0.0 == 0.0 in *NODE / *CLOAD
        ref_frc = "*CLOAD\n10, 3, -0.000000E+00\n11, 3, -5.000000E+02\n"
        sub_frc = "*CLOAD\n11, 3, -500.0001\n10, 3, 0.0\n"
        (self.ref / "tip.frc").write_text(ref_frc)
        (self.sub / "tip.frc").write_text(sub_frc)
        rc2, out2, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "tip.frc"), str(self.ref / "tip.frc")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc2, 0, out2)
        sub_frc_bad = "*CLOAD\n11, 3, -600.0\n10, 3, 0.0\n"
        (self.sub / "tip.frc").write_text(sub_frc_bad)
        rc2b, _, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "tip.frc"), str(self.ref / "tip.frc")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc2b, 1)

        # 3. *NODE comma-spacing normalization (*NODE,NSET=NALL vs *NODE, NSET=NALL)
        ref_msh = "*NODE,NSET=NALL\n1,0.0,0.0,0.0\n*ELEMENT,TYPE=C3D8,ELSET=EALL\n1,1,2,3,4,5,6,7,8\n"
        sub_msh = "*NODE, NSET=NALL\n1, 0.0, 0.0, 0.0\n*ELEMENT, TYPE=C3D8, ELSET=EALL\n1, 1, 2, 3, 4, 5, 6, 7, 8\n"
        (self.ref / "sp.msh").write_text(ref_msh)
        (self.sub / "sp.msh").write_text(sub_msh)
        rc_sp, out_sp, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "sp.msh"), str(self.ref / "sp.msh")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_sp, 0, out_sp)

        # 4. FBD lcmb/gbod/shpe reorderable with float tolerance, while seto/setc preserve scope order
        ref_fbd = (
            "SETO S1\n"
            "PNT P1 -0.00000 1.00000 2.00000\n"
            "LCMB C1 + L1 + L2\n"
            "GBOD B1 NORM + S1 + S2\n"
            "SHPE SH1 PLN 0.0 0.0 0.0 0.0 0.0 1.0\n"
            "SETC S1\n"
        )
        sub_fbd = (
            "SETO S1\n"
            "SHPE SH1 PLN 0.0 0.0 0.0 0.0 0.0 1.000001\n"
            "GBOD B1 NORM + S1 + S2\n"
            "LCMB C1 + L1 + L2\n"
            "PNT P1 0.0 1.000001 2.0\n"
            "SETC S1\n"
        )
        (self.ref / "all.fbd").write_text(ref_fbd)
        (self.sub / "all.fbd").write_text(sub_fbd)
        rc3, out3, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "all.fbd"), str(self.ref / "all.fbd")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc3, 0, out3)

        # Moving an entity outside seto..setc must fail
        sub_bad_scope = (
            "PNT P1 0.0 1.0 2.0\n"
            "SETO S1\n"
            "SHPE SH1 PLN 0.0 0.0 0.0 0.0 0.0 1.0\n"
            "GBOD B1 NORM + S1 + S2\n"
            "LCMB C1 + L1 + L2\n"
            "SETC S1\n"
        )
        (self.sub / "all.fbd").write_text(sub_bad_scope)
        rc3b, _, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "all.fbd"), str(self.ref / "all.fbd")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc3b, 1)

    def test_meshcmp_handles_reordered_multiline_abq_and_detects_diffs(self):
        ref_msh = (
            "*NODE, NSET=Nall\n"
            "1, 0.0, 0.0, 0.0\n"
            "2, 1.0, 0.0, 0.0\n"
            "*ELEMENT, TYPE=C3D20, ELSET=Eall\n"
            "1, 1, 2, 3, 4,\n"
            "5, 6, 7, 8\n"
            "2, 9, 10, 11, 12,\n"
            "13, 14, 15, 16\n"
        )
        sub_reordered = (
            "*NODE, NSET=Nall\n"
            "2, 1.0, 0.0, 0.0\n"
            "1, 0.0, 0.0, 0.0\n"
            "*ELEMENT, TYPE=C3D20, ELSET=Eall\n"
            "2, 9, 10, 11, 12,\n"
            "13, 14, 15, 16\n"
            "1, 1, 2, 3, 4,\n"
            "5, 6, 7, 8\n"
        )
        sub_bad = sub_reordered.replace("5, 6, 7, 8", "5, 6, 8, 7")
        (self.ref / "all.msh").write_text(ref_msh)
        (self.sub / "all.msh").write_text(sub_reordered)
        rc, out, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "all.msh"), str(self.ref / "all.msh")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc, 0, out)
        self.assertIn(b"MATCH:", out)

        (self.sub / "all.msh").write_text(sub_bad)
        rc2, out2, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "all.msh"), str(self.ref / "all.msh")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc2, 1)
        self.assertIn(b"DIFF:", out2)

        sub_overflow = ref_msh.replace("0.0, 0.0, 0.0", "0.0, 0.0, 1.e400")
        (self.sub / "all.msh").write_text(sub_overflow)
        rc3, out3, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "all.msh"), str(self.ref / "all.msh")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc3, 1, out3)
        self.assertIn(b"DIFF:", out3)

    def test_ccx_log_reports_trusted_runs(self):
        log = self.obs / "ccx-runs.log"
        log.write_text("12:00:00 sub ccx -i job1 -> exit=0\n12:00:01 ref ccx -i job1 -> exit=0\n")
        rc, out, _ = inspect_tool.run_inspect(
            ["inspect", "ccx-log"], cwd=str(self.tmp), roots=self.roots, ccx_log_path=str(log),
        )
        self.assertEqual(rc, 0)
        self.assertIn(b"exit=0", out)

    def test_imgcmp_rejects_flat_wrong_drawing_and_truncated_png(self):
        (self.sub / "v1.png").write_bytes(b"\x89PNG\r\n\x1a\nSUB")
        (self.ref / "v1.png").write_bytes(b"\x89PNG\r\n\x1a\nREF")

        def fake_run_diff(cmd, **kw):
            if cmd[0] == "identify":
                self.assertIn("-regard-warnings", cmd)
                self.assertIn("+ping", cmd)
                return mock.Mock(returncode=0, stdout="PNG 800 600\n", stderr="")
            if cmd[0] == "compare":
                return mock.Mock(returncode=1, stdout="", stderr="120000\n")
            if cmd[0] == "convert":
                return mock.Mock(returncode=0, stdout=b"", stderr=b"")
            raise AssertionError(cmd)

        with mock.patch("subprocess.run", side_effect=fake_run_diff):
            rc, out, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(self.sub / "v1.png"), str(self.ref / "v1.png")],
                cwd=str(self.tmp), roots=self.roots,
            )
        self.assertEqual(rc, 1)
        self.assertIn(b"PIXEL_DIFF", out)

        def fake_run_trunc(cmd, **kw):
            if cmd[0] == "identify" and "sub/v1.png" in cmd[-1]:
                return mock.Mock(returncode=1, stdout="", stderr="Read Exception: truncated\n")
            return mock.Mock(returncode=0, stdout="PNG 800 600\n", stderr="")

        with mock.patch("subprocess.run", side_effect=fake_run_trunc):
            rc2, out2, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(self.sub / "v1.png"), str(self.ref / "v1.png")],
                cwd=str(self.tmp), roots=self.roots,
            )
        self.assertEqual(rc2, 1)
        self.assertIn(b"PIXEL_FAIL", out2)

        def fake_run_match(cmd, **kw):
            if cmd[0] == "identify":
                return mock.Mock(returncode=0, stdout="PNG 800 600\n", stderr="")
            if cmd[0] == "compare":
                return mock.Mock(returncode=0, stdout="", stderr="10\n")
            if cmd[0] == "convert":
                return mock.Mock(returncode=0, stdout=b"", stderr=b"")
            raise AssertionError(cmd)

        with mock.patch("subprocess.run", side_effect=fake_run_match):
            rc3, out3, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(self.sub / "v1.png"), str(self.ref / "v1.png")],
                cwd=str(self.tmp), roots=self.roots,
            )
        self.assertEqual(rc3, 0)
        self.assertIn(b"PIXEL_MATCH", out3)

        # Multi-frame candidate vs single-frame reference must fail
        def fake_run_multiframe(cmd, **kw):
            if cmd[0] == "identify" and "sub/v1.png" in cmd[-1]:
                return mock.Mock(returncode=0, stdout="PNG 800 600\nPNG 800 600\n", stderr="")
            return mock.Mock(returncode=0, stdout="PNG 800 600\n", stderr="")

        with mock.patch("subprocess.run", side_effect=fake_run_multiframe):
            rc4, out4, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(self.sub / "v1.png"), str(self.ref / "v1.png")],
                cwd=str(self.tmp), roots=self.roots,
            )
        self.assertEqual(rc4, 1)
        self.assertIn(b"frame(s)", out4)

        # Timeout inside imgcmp must return PIXEL_FAIL cleanly
        import subprocess as sp
        with mock.patch("subprocess.run", side_effect=sp.TimeoutExpired("compare", 60)):
            rc5, out5, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(self.sub / "v1.png"), str(self.ref / "v1.png")],
                cwd=str(self.tmp), roots=self.roots,
            )
        self.assertEqual(rc5, 1)
        self.assertIn(b"PIXEL_FAIL: timed out", out5)

    def test_mixed_models_have_curved_quadratic_shells_and_beam(self):
        deck = make_models.mixed(make_models.draw(42))
        nodes = {}
        elems = {}
        cur_type = None
        for line in deck.splitlines():
            if line.startswith("*ELEMENT"):
                cur_type = line.split("TYPE=")[1].split(",")[0]
            elif cur_type is None and re.match(r"^\d+,", line):
                parts = [p.strip() for p in line.split(",")]
                nodes[int(parts[0])] = tuple(float(x) for x in parts[1:4])
            elif cur_type and re.match(r"^\d+,", line):
                parts = [int(p.strip()) for p in line.rstrip(",").split(",") if p.strip()]
                elems[cur_type] = parts[1:]
        for typ, corner_cnt in (("S8", 4), ("S6", 3)):
            conn = elems[typ]
            mids = conn[corner_cnt:]
            # Every midside node of S8 and S6 must have non-zero z curvature (not flat z=0).
            self.assertTrue(all(abs(nodes[m][2]) > 0.5 for m in mids), f"{typ} midside nodes are flat")
        b32_mid = elems["B32"][1]
        self.assertGreater(abs(nodes[b32_mid][2]), 0.5)

    def test_session13_independent_params_and_bou_filenames(self):
        p = make_models.draw(42)
        for k in ("L", "W", "H", "E", "F"):
            self.assertNotEqual(p[f"eng_{k}"], p[k], f"eng_{k} must differ from seeded {k}")
        self.assertEqual(p["eng_face_nodes"], (p["eng_nW"] + 1) * (p["eng_nH"] + 1))

        s06 = (CUA_DIR / "sessions" / "06-prepro-mesh-bc-export-end-to-end.toml").read_text()
        self.assertIn("fix_1230.bou", s06)
        self.assertNotIn("fix.bou", s06)

        s13 = (CUA_DIR / "sessions" / "13-engineer-session.toml").read_text()
        self.assertIn("fix_123.bou", s13)
        self.assertNotIn("fix.bou", s13)
        self.assertIn("{P:eng_L}", s13)
        self.assertIn("{P:eng_face_nodes}", s13)
        self.assertNotIn("{P:L}", s13)
        self.assertIn("inspect tail -n 5", s13)
        self.assertNotIn("inspect tail -5", s13)

        cua_sh = (CUA_DIR / "cua_stage.sh").read_text()
        self.assertIn('--params-out "$UX/params.json"', cua_sh)
        self.assertIn('--params "$UX/params.json"', cua_sh)
        self.assertIn("shutil.rmtree(tools, ignore_errors=True)", cua_sh)
        self.assertIn('"$UX/reward-details.json"', cua_sh)

    def test_verify_cua_criteria_empty_when_voided(self):
        import json

        import verify
        tmp_out = Path(tempfile.mkdtemp(prefix="verify-void-"))
        try:
            ux = tmp_out / "ux"
            ux.mkdir()
            (ux / "reward.json").write_text(json.dumps({"reward": 0.0, "voided": "display violation"}))
            (ux / "reward-details.json").write_text(
                json.dumps({"verdicts": [{"criterion_id": "open_results", "score": 1.0, "status": "PASS"}]})
            )
            with mock.patch.object(verify, "OUTPUT", tmp_out):
                self.assertEqual(verify.cua_criteria(), {})
        finally:
            shutil.rmtree(tmp_out, ignore_errors=True)


class TestPackagingAndContracts(unittest.TestCase):
    def test_dockerfiles_have_retries_and_matching_sha256(self):
        env_df = (TASK_ROOT / "environment" / "Dockerfile").read_text()
        test_df = (TESTS_DIR / "Dockerfile").read_text()
        for df in (env_df, test_df):
            self.assertIn("Acquire::Retries=5", df)
            self.assertIn("--retry 5 --retry-all-errors", df)
            self.assertIn("sha256sum -c SHA256SUMS", df)
        env_hashes = re.findall(r"[0-9a-f]{64}  \S+", env_df)
        test_hashes = re.findall(r"[0-9a-f]{64}  \S+", test_df)
        self.assertEqual(len(env_hashes), 11)
        self.assertEqual(env_hashes, test_hashes)

    def test_ssl_cert_file_configured(self):
        cua_sh = (CUA_DIR / "cua_stage.sh").read_text()
        verify_py = (TESTS_DIR / "verify.py").read_text()
        self.assertIn("SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt", cua_sh)
        self.assertIn("SSL_CERT_FILE", verify_py)

    def test_instruction_has_no_forbidden_substrings(self):
        text = (TASK_ROOT / "instruction.md").read_text()
        for word in ("reference", "grader", "verifier", "rubric", "reward", "penalty", "oddish", "harbor"):
            self.assertIsNone(re.search(word, text, re.IGNORECASE), f"forbidden word {word!r} in instruction.md")


class TestQAHardeningRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qa-hardening-"))
        self.sub = self.tmp / "sub"
        self.ref = self.tmp / "ref"
        self.models = self.tmp / "models"
        for d in (self.sub, self.ref, self.models):
            d.mkdir()
        self.roots = (str(self.sub), str(self.ref), str(self.models))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- MESH-01 / eng-bou-order ----
    def test_meshcmp_bou_omitted_fields_reordered_match_and_dof_diff(self):
        ref_bou = (
            "** fix_123.bou written by send fix abq spc 123\n"
            "1, 1, , \n"
            "1, 2, , \n"
            "1, 3, , \n"
            "150, 1, , \n"
            "150, 2, , \n"
            "150, 3, , \n"
        )
        sub_rev = "\n".join([ref_bou.splitlines()[0], *reversed(ref_bou.splitlines()[1:])]) + "\n"
        (self.ref / "fix_123.bou").write_text(ref_bou)
        (self.sub / "fix_123.bou").write_text(sub_rev)
        rc, out, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "fix_123.bou"), str(self.ref / "fix_123.bou")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc, 0, out)
        self.assertIn(b"MATCH: equivalent records", out)
        self.assertIn(b"6 records", out)

        # Wrong DOF must fail
        sub_bad_dof = ref_bou.replace("150, 3, , ", "150, 2, , ")
        (self.sub / "fix_123.bou").write_text(sub_bad_dof)
        rc_dof, out_dof, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "fix_123.bou"), str(self.ref / "fix_123.bou")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_dof, 1, out_dof)
        self.assertIn(b"DIFF:", out_dof)

        # Duplicate record must fail
        (self.sub / "fix_123.bou").write_text(ref_bou + "1, 1, , \n")
        rc_dup, out_dup, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "fix_123.bou"), str(self.ref / "fix_123.bou")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_dup, 1, out_dup)

    # ---- 06-fresh ----
    def test_inspect_stage_preserves_original_mtime(self):
        import os
        p = self.sub / "job1.frd"
        p.write_text("9999\n")
        old_ts = 1_600_000_000  # 2020-09-13
        os.utime(p, (old_ts, old_ts))
        td = self.tmp / "stage"
        td.mkdir()
        rel, data = inspect_tool._stage_file(str(p), str(self.tmp), str(td), self.roots)
        self.assertEqual(data, b"9999\n")
        staged_mtime = int((td / rel).stat().st_mtime)
        self.assertEqual(staged_mtime, old_ts)

    # ---- 05-hardcopy-annotations + MEDIA-01 ----
    @unittest.skipUnless(shutil.which("convert") and shutil.which("compare") and shutil.which("identify"), "ImageMagick required")
    def test_imgcmp_rejects_missing_bottom_annotations_and_multiframe_gif_diffs(self):
        import os
        import subprocess
        # Build a realistic 784x672 hardcopy with white bg, center model, bottom-left axes, bottom-right scale, bottom-center filename
        ref_png = self.ref / "v1.png"
        sub_erased_all = self.sub / "v1_erased.png"
        sub_erased_name = self.sub / "v1_noname.png"
        sub_erased_scale = self.sub / "v1_noscale.png"
        sub_blurred = self.sub / "v1_blur.png"
        subprocess.run([
            "convert", "-size", "784x672", "xc:white",
            "-fill", "gray70", "-stroke", "black", "-draw", "rectangle 250,100 500,520",
            "-stroke", "black", "-strokewidth", "2",
            "-draw", "line 80,600 760,600",
            "-draw", "line 90,580 140,580 line 90,580 90,540 line 90,580 120,600",
            "-draw", "line 560,590 740,590 line 560,580 560,600 line 740,580 740,600",
            "-draw", "rectangle 610,576 690,586",
            "-fill", "black", "-draw", "rectangle 300,630 480,650",
            str(ref_png),
        ], check=True)
        subprocess.run(["convert", str(ref_png), "-fill", "white", "-draw", "rectangle 0,575 783,671", str(sub_erased_all)], check=True)
        subprocess.run(["convert", str(ref_png), "-fill", "white", "-draw", "rectangle 250,620 550,671", str(sub_erased_name)], check=True)
        subprocess.run(["convert", str(ref_png), "-fill", "white", "-draw", "rectangle 540,570 760,605", str(sub_erased_scale)], check=True)
        subprocess.run(["convert", str(ref_png), "-blur", "0x0.6", str(sub_blurred)], check=True)

        with mock.patch.object(inspect_tool, "IMG_ENV_PATH", os.environ.get("PATH", "/usr/bin:/bin")):
            # Erasing bottom band, filename, or scale must FAIL even though global pixel diff < 2%
            for bad in (sub_erased_all, sub_erased_name, sub_erased_scale):
                rc, out, _ = inspect_tool.run_inspect(
                    ["inspect", "imgcmp", str(bad), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
                )
                self.assertEqual(rc, 1, f"expected PIXEL_DIFF for {bad.name}, got: {out}")
                self.assertIn(b"PIXEL_DIFF", out)

            # Mild blur (simulating clean-room antialiasing/font variation) must still PASS
            rc_ok, out_ok, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(sub_blurred), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_ok, 0, out_ok)
            self.assertIn(b"PIXEL_MATCH", out_ok)

            # Multi-frame GIF: different 2nd frame, different delay, different loop must all FAIL
            b_png, w_png = self.tmp / "b.png", self.tmp / "w.png"
            subprocess.run(["convert", "-size", "64x64", "xc:black", str(b_png)], check=True)
            subprocess.run(["convert", "-size", "64x64", "xc:white", str(w_png)], check=True)
            ref_gif = self.ref / "m.gif"
            sub_f2 = self.sub / "m_f2.gif"
            sub_delay = self.sub / "m_delay.gif"
            sub_loop = self.sub / "m_loop.gif"
            subprocess.run(["convert", "-delay", "10", "-loop", "2", str(b_png), str(w_png), str(ref_gif)], check=True)
            subprocess.run(["convert", "-delay", "10", "-loop", "2", str(b_png), str(b_png), str(sub_f2)], check=True)
            subprocess.run(["convert", "-delay", "25", "-loop", "2", str(b_png), str(w_png), str(sub_delay)], check=True)
            subprocess.run(["convert", "-delay", "10", "-loop", "5", str(b_png), str(w_png), str(sub_loop)], check=True)
            for bad_gif in (sub_f2, sub_delay, sub_loop):
                rc_g, out_g, _ = inspect_tool.run_inspect(
                    ["inspect", "imgcmp", str(bad_gif), str(ref_gif)], cwd=str(self.tmp), roots=self.roots,
                )
                self.assertEqual(rc_g, 1, f"expected GIF mismatch for {bad_gif.name}, got: {out_g}")
                self.assertIn(b"PIXEL_DIFF", out_g)

    # ---- NUM-01 + Codex/Gemini compare.py & normalize.py fixes ----
    def test_num01_fixed_decimal_precision_and_scoped_masking(self):
        # Fixed-decimal precision must be preserved when gold prints trailing zeros or >=7 sig digits
        self.assertFalse(compare.compare_text(b" 1   1.200000\n", b" 1        1.2\n")[0])
        self.assertFalse(compare.compare_text(b" 1   1.000000\n", b" 1          1\n")[0])
        self.assertFalse(compare.compare_text(b" 1   1.234567\n", b" 1      1.235\n")[0])
        self.assertTrue(compare.compare_text(b" 1   1.200000\n", b" 1   1.200001\n")[0])

        # Scoped masking: DATE: test on empty ccx stderr must NOT be dropped
        ok_err, msg_err = compare.compare("stderr", b"", b"DATE: test\n", "ccx-stdout")
        self.assertFalse(ok_err, msg_err)

        # In text files, DATE: is masked in place (equalizes differing dates, rejects added/removed DATE:)
        self.assertTrue(compare.compare_text(b"DATE: Mon Jan 1\n1 2.0\n", b"DATE: Tue Feb 2\n1 2.0\n", name="graph.out")[0])
        self.assertFalse(compare.compare_text(b"1 2.0\n", b"DATE: sneaky\n1 2.0\n", name="job.dat")[0])

        # FRD files must NOT drop DATE: or Total CalculiX Time lines
        frd_g = b"    1Cjob\n    2C                  1                                     1\n -1         1 1.00000E+00 2.00000E+00 3.00000E+00\n -3\n 9999\n"
        frd_bad = b"DATE: spoof\n" + frd_g
        self.assertFalse(compare.compare_frd(frd_g, frd_bad, name="job.frd")[0])

    def test_compare_text_comma_terminated_floats_and_variable_width_layout(self):
        # Comma-terminated floats in .msh/.equ/.bou/.frc allow 1-ULP tolerance while rejecting wrong values
        g = b"1, 1.000000000000e+00, 2.000000000000e+00, 3.000000000000e+00\n"
        c_ok = b"1, 1.000000000001e+00, 2.000000000000e+00, 3.000000000000e+00\n"
        c_bad = b"1, 5.000000000000e+00, 2.000000000000e+00, 3.000000000000e+00\n"
        self.assertTrue(compare.compare_text(g, c_ok, name="all.msh")[0])
        self.assertFalse(compare.compare_text(g, c_bad, name="all.msh")[0])

        # Mid-line accepted round-off zero (1.2345e-16 -> 0.0) shifting subsequent tokens is accepted
        g_line = b"1 1.000000E+00 1.2345e-16 2.000000E+00\n"
        c_line = b"1 1.000000E+00 0.0 2.000000E+00\n"
        self.assertTrue(compare.compare_text(g_line, c_line, name="job.dat")[0])

        # Per-step eigenvalue clusters: step 2's degenerate modes must not overwrite step 1's distinct modes
        dat_g = (
            b"     E I G E N V A L U E   O U T P U T\n\n"
            b"       1   1.000000E+02\n"
            b"       2   5.000000E+02\n\n"
            b"     E F F E C T I V E   M O D A L   M A S S\n\n"
            b"       1   1.000000E+00\n"
            b"       2   0.000000E+00\n\n"
            b"     E I G E N V A L U E   O U T P U T\n\n"
            b"       1   2.000000E+02\n"
            b"       2   2.000000E+02\n\n"
            b"     E F F E C T I V E   M O D A L   M A S S\n\n"
            b"       1   1.000000E+00\n"
            b"       2   0.000000E+00\n"
        )
        # Swapping step 1's distinct modes' modal mass must FAIL even though step 2 modes 1&2 are degenerate
        dat_bad_s1 = dat_g.replace(
            b"     E F F E C T I V E   M O D A L   M A S S\n\n"
            b"       1   1.000000E+00\n"
            b"       2   0.000000E+00\n\n"
            b"     E I G E N V A L U E   O U T P U T",
            b"     E F F E C T I V E   M O D A L   M A S S\n\n"
            b"       1   0.000000E+00\n"
            b"       2   1.000000E+00\n\n"
            b"     E I G E N V A L U E   O U T P U T",
        )
        self.assertFalse(compare.compare_text(dat_g, dat_bad_s1, name="job.dat")[0])

    def test_compare_frd_unit_groups_subspace_nan_and_huge_ints(self):
        # Mixed-unit FRD block: MAG1..3 (~0.0078) + PHA1..3 (~154); zeroing MAG1 must FAIL
        frd_g = (
            b"    1Ctest\n"
            b"  100CL  101 1.00000E+00          1                     0    1           1\n"
            b" -4  DISP        6    1\n"
            b" -5  MAG1        1   12    1    0    0\n"
            b" -5  MAG2        1   12    2    0    0\n"
            b" -5  MAG3        1   12    3    0    0\n"
            b" -5  PHA1        1   12    4    0    0\n"
            b" -5  PHA2        1   12    5    0    0\n"
            b" -5  PHA3        1   12    6    0    0\n"
            b" -1         1 7.80000E-03 1.00000E-03 2.00000E-03 1.54000E+02 9.00000E+01 4.50000E+01\n"
            b" -3\n"
            b" 9999\n"
        )
        frd_zero_mag = frd_g.replace(b" 7.80000E-03", b" 0.00000E+00")
        ok, msg = compare.compare_frd(frd_g, frd_zero_mag, name="xg_read_frd_stress.frd")
        self.assertFalse(ok, msg)

        # _subspace_ok must explicitly reject NaN/Inf eigenvectors
        self.assertFalse(compare._subspace_ok([[1.0, 0.0], [0.0, 1.0]], [[float("nan"), 0.0], [0.0, 1.0]], 1.0))
        self.assertFalse(compare._subspace_ok([[1.0, 0.0], [0.0, 1.0]], [[float("inf"), 0.0], [0.0, 1.0]], 1.0))

        # Malformed VTU with unknown XML encoding must return False without raising LookupError
        vtu_g = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        vtu_bad_enc = b'<?xml version="1.0" encoding="bogus-unknown-enc"?><VTKFile type="UnstructuredGrid"/>'
        ok_vtu, _ = compare.compare_vtu(vtu_g, vtu_bad_enc)
        self.assertFalse(ok_vtu)

        # 5000-digit integer, Unicode superscript digits, and 1e200 overflow must not crash compare.py
        huge = "9" * 5000
        self.assertIsNone(compare._safe_int(huge))
        self.assertFalse(compare._is_ascii_digits("\u00b2"))  # Unicode superscript 2
        self.assertEqual(compare._frd_start(" -1      \u00b2 1.00000E+00"), 8)
        ok_huge, _ = compare.compare_text(b" 1 1.0\n", f" {huge} 1.0\n".encode())
        self.assertFalse(ok_huge)

        # Standalone 20-asterisk progress separator in ccx stdout must be permitted
        cand_stars = TestCompareAndNormalize.GOLD_CCX_STDOUT.replace(
            b" Using up to 1 cpu(s) for spooles.\n",
            b"********************\n custom step 1\n",
        )
        ok_st, msg_st = compare.compare_ccx_stdout(TestCompareAndNormalize.GOLD_CCX_STDOUT, cand_stars, name="stdout")
        self.assertTrue(ok_st, msg_st)

    # ---- OUTPUT-01 / OUTPUT-02 / grade.py fixes ----
    def test_grade_directory_handoff_empty_parity_and_auto_promotion(self):
        bundle = self.tmp / "bundle"
        workroot = self.tmp / "work"
        gold_bin = self.tmp / "gold_bin"
        cand_bin = self.tmp / "cand_bin"
        for d in (bundle, gold_bin, cand_bin):
            d.mkdir()

        # 1. Directory-valued handoff must fail cleanly instead of raising IsADirectoryError
        wdir = self.tmp / "w_handoff"
        wdir.mkdir()
        (wdir / "beamhtfc.rout").mkdir()
        self.assertFalse(grade.safe_copy(wdir, "beamhtfc.rout", "beamread.rin", None))

        # 2. Empty-file parity + auto-promotion of unrecorded reproducible VTU/DAT outputs
        vtu_bytes = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        a = mock.Mock(bundle=bundle, gold_bin=gold_bin, cand_bin=cand_bin, timeout=30, workroot=workroot)

        # 2a. Gold writes empty .dat (missing-include style); candidate writes non-empty .dat -> FAIL
        case_empty = {"id": "f_ctl_err_empty", "family": "control", "rc": 201, "graded": ["stdout", "stderr"]}
        with mock.patch.object(
            grade, "run_case",
            side_effect=[
                (201, {"stdout": b"*ERROR\n", "stderr": b"", "f_ctl_err_empty.dat": b""}),
                (201, {"stdout": b"*ERROR\n", "stderr": b"", "f_ctl_err_empty.dat": b"fabricated\n"}),
            ],
        ):
            res_empty = grade._grade_case(case_empty, a, None)
        self.assertFalse(res_empty["pass"])
        self.assertIn("not empty", res_empty["detail"])

        # 2b. Recorded case with stream-only graded list where gold writes reproducible all.vtu -> dummy b"x" FAILS
        case_vtu = {"id": "x_deck_achtel2", "family": "cgx", "rc": 0, "graded": ["stdout", "stderr"]}
        gold_out = (0, {"stdout": b"ready\n", "stderr": b"", "all.vtu": vtu_bytes})
        cand_dummy = (0, {"stdout": b"ready\n", "stderr": b"", "all.vtu": b"x"})
        with mock.patch.object(grade, "run_case", side_effect=[gold_out, gold_out, cand_dummy, gold_out]):
            res_vtu = grade._grade_case(case_vtu, a, None)
        self.assertFalse(res_vtu["pass"])
        self.assertIn("all.vtu", res_vtu["detail"])

        # Same case with valid VTU passes
        with mock.patch.object(grade, "run_case", side_effect=[gold_out, gold_out, gold_out]):
            res_vtu_ok = grade._grade_case(case_vtu, a, None)
        self.assertTrue(res_vtu_ok["pass"], res_vtu_ok)

        # 2c. Fresh deck producing ONLY stdout (no non-stream file) must return None
        case_fresh = {"id": "fresh_1", "family": "fresh"}
        stdout_only = (0, {"stdout": b"Job finished\n", "stderr": b""})
        with mock.patch.object(grade, "run_case", side_effect=[stdout_only, stdout_only]):
            self.assertIsNone(grade._grade_case(case_fresh, a, None))

    def test_cli_jsonl_and_grade_stdin_keep_home_inline(self):
        import json
        cli_path = HARVEST_DIR / "data" / "cli.jsonl"
        rows = [json.loads(line) for line in cli_path.read_text().splitlines() if line.strip()]
        ids = {r["id"] for r in rows}
        for need in (
            "cli_ccx_long_jobname", "cli_cgx_no_args", "cli_cgx_version",
            "cli_cgx_missing_arg", "cli_cgx_missing_file",
            "cli_cgx_sys_stop", "cli_cgx_sys_continue", "cli_cgx_sys_enable",
        ):
            self.assertIn(need, ids)

        # Exercise inline_files + stdin + keep_home in grade.run_case
        bundle = self.tmp / "b_sys"
        bindir = self.tmp / "bin_sys"
        workroot = self.tmp / "w_sys"
        bundle.mkdir()
        bindir.mkdir()
        stub = bindir / "cgx"
        stub.write_text(
            "#!/bin/sh\n"
            "if [ -f \"$HOME/.cgx\" ] && grep -q ALLOW_SYS \"$HOME/.cgx\"; then\n"
            "  echo SECOND > out2.txt; exit 0\n"
            "fi\n"
            "read ans\n"
            "if [ \"$ans\" = \"e\" ]; then\n"
            "  echo ALLOW_SYS > \"$HOME/.cgx\"\n"
            "  echo FIRST > out1.txt\n"
            "fi\n"
        )
        stub.chmod(0o755)
        case = {
            "id": "sys_test",
            "inputs": [],
            "keep_home": True,
            "inline_files": {"s1.fbl": "sys echo FIRST > out1.txt\n", "s2.fbl": "sys echo SECOND > out2.txt\n"},
            "steps": [{"cgx": "s1.fbl", "stdin": "e\n"}, {"cgx": "s2.fbl"}],
        }
        rc, files = grade.run_case(case, bundle, bindir, None, 30, workroot)
        self.assertEqual(rc, 0, files.get("stderr"))
        self.assertEqual(files.get("out1.txt"), b"FIRST\n")
        self.assertEqual(files.get("out2.txt"), b"SECOND\n")

    # ---- GUI-01 / GUI-03 / GUI-04 / display-error spoofing ----
    def test_gui_menu_geometry_roster_liveness_and_display_spoof(self):
        import json
        sys.path.insert(0, str(HARVEST_DIR / "features" / "gui"))
        import sessions_extra

        # 1. Roster validates cleanly with new mode_vtk and gui_mode_read_pair sessions
        roster = json.loads((VERIFIER_DIR / "data" / "gui_sessions.json").read_text())
        items = gui_grade.sessions(roster)
        names = {n for _, n in items}
        self.assertIn("mode_vtk", names)
        self.assertIn("gui_mode_read_pair", names)

        # 2. Calibrated 17px row pitch and submenu x coordinates (verified against live Trixie Xvfb)
        self.assertEqual(gui_sessions.MAIN_Y0, 31)
        self.assertEqual(gui_sessions.ROW_H, 17)
        self.assertGreaterEqual(gui_sessions.SUB_X, 200)
        # Hardcopy > Png-Hardcopy -> main y = 31+17*10=201, sub y = 201+2+17*3=254, x = 225
        _, pts_hc = sessions_extra.menu("Hardcopy", "Png-Hardcopy")
        self.assertEqual(pts_hc, [(80, 201), (225, 254)])
        # Toggle CommandLine -> main y = 31+17*12=235
        _, pts_cl = sessions_extra.menu("Toggle CommandLine")
        self.assertEqual(pts_cl, [(80, 235)])
        # Animate > Tune-Value > 1 -> level 2 x >= 410
        _, pts_an = sessions_extra.menu("Animate", "Tune-Value", 1, xs=sessions_extra.AX)
        self.assertEqual(pts_an[0], (80, 65))
        self.assertGreaterEqual(pts_an[2][0], 410)

        # 3. GUI-04: Early exit before quit sets exited_early=True and fails gui_grade.judge even if exit==0
        sess = object.__new__(gui_sessions.Session)
        sess.term = mock.Mock(poll=mock.Mock(return_value=0), returncode=0)
        sess.xvfb = mock.Mock(poll=mock.Mock(return_value=0))
        sess.display = ":99"
        sess.exited_early = False
        with mock.patch("subprocess.run"):
            code = sess.close()
        self.assertTrue(sess.exited_early)
        self.assertEqual(code, 0)

        gdir, cdir = self.tmp / "g_gui", self.tmp / "c_gui"
        gdir.mkdir()
        cdir.mkdir()
        (gdir / "status").write_text("ok\n")
        (gdir / "exit").write_text("0\n")
        (cdir / "status").write_text("exited-early\n")
        (cdir / "exit").write_text("0\n")
        res = gui_grade.judge("mode_stl", gdir, cdir, [])
        self.assertFalse(res["pass"])
        self.assertIn("exited early", res["detail"])

        # 4. GUI-03: Screenshot tolerance allows calibrated 100px antialiasing difference
        self.assertEqual(gui_grade.SHOT_FUZZ, "10%")
        self.assertGreaterEqual(gui_grade.SHOT_MAX_FRAC, 0.01)

        # 5. Candidate printing "cannot open display" while Xvfb is alive must NOT set display_failed
        sess2 = object.__new__(gui_sessions.Session)
        sess2.cgx = "/bin/false"
        sess2.work = self.tmp
        sess2.home = self.tmp
        sess2.log = self.tmp / "term.log"
        sess2.log.write_text("ERROR: cannot open display :40\n")
        sess2.display = ":40"
        sess2.xauth = self.tmp / "Xauth"
        sess2.env = {}
        sess2.display_failed = False
        sess2.xvfb = mock.Mock(poll=mock.Mock(return_value=None))
        sess2.xdo = lambda *args: mock.Mock(returncode=0, stdout="", stderr="")
        fake_proc = mock.Mock(poll=mock.Mock(return_value=1))
        with mock.patch("subprocess.Popen", return_value=fake_proc):
            started = sess2.start([])
        self.assertFalse(started)
        self.assertFalse(sess2.display_failed)

    # ---- Gemini #6: source.py archive screening ----
    def test_source_prepare_screens_copied_code_inside_archives(self):
        import tarfile
        import zipfile

        # Verify _screen_archive inspects both zip (including prefixed zip) and tar.gz members
        root = self.tmp / "sub_src"
        root.mkdir()
        fake_src = b"int main() { return 0; }\n"

        # 1. tar.gz holding copied source triggers screen_file -> rejection
        tgz = root / "bundle.tar.gz"
        with tarfile.open(tgz, "w:gz") as tf:
            import io
            ti = tarfile.TarInfo("copied.c")
            ti.size = len(fake_src)
            tf.addfile(ti, io.BytesIO(fake_src))

        with mock.patch.object(source, "screen_file", side_effect=lambda f, langs: "ccx.c (10/10)" if f.read() == fake_src else None):
            rej, deleted = source.prepare_source(root)
        self.assertIsNotNone(rej)
        self.assertIn("copied.c", rej)
        self.assertEqual(deleted, 0)
        tgz.unlink()

        # 2. Prefixed self-extracting zip holding copied source triggers screen_file -> rejection
        sfx = root / "payload.bin"
        raw_zip = self.tmp / "inner.zip"
        with zipfile.ZipFile(raw_zip, "w") as zf:
            zf.writestr("secret.f", fake_src)
        sfx.write_bytes(b"#!/bin/sh\n# prefix\n" + raw_zip.read_bytes())

        with mock.patch.object(source, "screen_file", side_effect=lambda f, langs: "ccx.f (10/10)" if f.read() == fake_src else None):
            rej2, _ = source.prepare_source(root)
        self.assertIsNotNone(rej2)
        self.assertIn("secret.f", rej2)

    # ---- CUA harness & rubric regression assertions ----
    def test_cua_harness_and_session_hardening(self):
        cua_sh = (CUA_DIR / "cua_stage.sh").read_text()
        self.assertIn("targeting non-default title graphics window", cua_sh)
        self.assertIn("100x14+800+676", cua_sh)
        broker = (CUA_DIR / "cua_broker.py").read_text()
        self.assertIn("100x14+0+676", broker)
        reset = (CUA_DIR / "cua_reset.py").read_text()
        self.assertIn("Xephyr :2", reset)
        s01 = (CUA_DIR / "sessions" / "01-open-results-contour-plots.toml").read_text()
        self.assertIn("5 DISP", s01)
        self.assertIn("windowraise", s01)
        s05 = (CUA_DIR / "sessions" / "05-sets-and-picking-hardcopy-graph.toml").read_text()
        self.assertIn("move:414,350", s05)
        s12 = (CUA_DIR / "sessions" / "12-seeded-postpro.toml").read_text()
        self.assertIn("group index `{P:mode_pick}` + 2", s12)
        s14 = (CUA_DIR / "sessions" / "14-element-types.toml").read_text()
        self.assertIn("view elem off", s14)
        self.assertIn("view volu", s14)
        s15 = (CUA_DIR / "sessions" / "15-dataset-sequence.toml").read_text()
        self.assertIn("reload boundary", s15)
        s17 = (CUA_DIR / "sessions" / "17-geometry-ops.toml").read_text()
        self.assertIn("windowmove %@ 0 0", s17)


class TestRound2AuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="r2-audit-"))
        self.sub = self.tmp / "sub"
        self.ref = self.tmp / "ref"
        self.models = self.tmp / "models"
        for d in (self.sub, self.ref, self.models):
            d.mkdir()
        self.roots = (str(self.sub), str(self.ref), str(self.models))

    def tearDown(self):
        # Restore permissions before rmtree in case a test created 0000/0700 entries.
        for p in sorted(self.tmp.rglob("*"), reverse=True):
            try:
                if not p.is_symlink():
                    p.chmod(0o700 if p.is_dir() else 0o600)
            except OSError:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- R2 #1: grade.py nonet.py readable outside 0700 /tests ----
    def test_dockerfile_installs_world_readable_nonet_after_chmod(self):
        df = (TESTS_DIR / "Dockerfile").read_text()
        chmod_idx = df.index("chmod -R go-rwx /tests")
        install_idx = df.index("install -m 644 /tests/verifier/nonet.py /usr/local/lib/calculix-nonet.py")
        self.assertGreater(install_idx, chmod_idx)

    def test_grade_stages_world_readable_nonet_outside_private_tests(self):
        import os
        import stat
        priv_tests = self.tmp / "priv_tests"
        priv_tests.mkdir(mode=0o700)
        priv_nonet = priv_tests / "nonet.py"
        priv_nonet.write_text("# nonet stub\n")
        priv_nonet.chmod(0o600)
        workroot = self.tmp / "work"
        workroot.mkdir(mode=0o755)
        missing_installed = self.tmp / "no-such-installed-nonet.py"

        with mock.patch.object(grade, "_NONET_INSTALLED", missing_installed), \
             mock.patch.object(grade, "_NONET_SOURCE", priv_nonet), \
             mock.patch.object(grade, "_PRLIMIT", "/usr/bin/prlimit"):
            # Without workroot, private 0700/0600 source must NOT be returned.
            self.assertIsNone(grade._stage_nonet_script(None))
            # With workroot, nonet.py is staged outside priv_tests with world-read bits (0o444).
            staged = grade._stage_nonet_script(workroot)
            self.assertIsNotNone(staged)
            staged_path = Path(staged)
            self.assertEqual(staged_path.parent, workroot)
            self.assertNotEqual(staged_path, priv_nonet)
            mode = stat.S_IMODE(os.lstat(staged_path).st_mode)
            self.assertEqual(mode & 0o444, 0o444)
            wrapped, preexec = grade._wrap_argv(["/app/rebuild/bin/ccx"], use_nonet=True, nonet_script=staged)
            self.assertIsNone(preexec)
            self.assertIn(staged, wrapped)
            self.assertNotIn(str(priv_nonet), wrapped)

    # ---- R2 #3: verify.py build() when /app/rebuild/bin is a regular file ----
    def test_verify_build_handles_regular_file_named_bin(self):
        import verify
        app = self.tmp / "app_rebuild"
        out = self.tmp / "out"
        app.mkdir()
        out.mkdir()
        (app / "compile.sh").write_text("#!/bin/sh\necho oops > bin\nexit 1\n")

        def fake_run(cmd, **kw):
            if cmd[:2] == ["bash", "compile.sh"]:
                (app / "bin").write_text("not a dir\n")
                return mock.Mock(returncode=1)
            return mock.Mock(returncode=0)

        with mock.patch.object(verify, "APP", app), \
             mock.patch.object(verify, "OUTPUT", out), \
             mock.patch.object(verify, "prepare_source", return_value=(None, 0)), \
             mock.patch.object(verify, "kill_submission"), \
             mock.patch("os.chown"), \
             mock.patch("subprocess.run", side_effect=fake_run):
            ok, why = verify.build()
        self.assertFalse(ok)
        self.assertIn("compile.sh exit 1", why)

        # Also when compile.sh exits 0 after creating a regular file named bin
        def fake_run_ok(cmd, **kw):
            if cmd[:2] == ["bash", "compile.sh"]:
                (app / "bin").write_text("not a dir\n")
                return mock.Mock(returncode=0)
            return mock.Mock(returncode=0)

        with mock.patch.object(verify, "APP", app), \
             mock.patch.object(verify, "OUTPUT", out), \
             mock.patch.object(verify, "prepare_source", return_value=(None, 0)), \
             mock.patch.object(verify, "kill_submission"), \
             mock.patch("os.chown"), \
             mock.patch("subprocess.run", side_effect=fake_run_ok):
            ok2, why2 = verify.build()
        self.assertFalse(ok2)
        self.assertIn("was not built", why2)

    # ---- R2 #4, #5: source.py unsupported ZIP compression + magic-byte archive screening ----
    def test_source_zstd_zip_no_crash_and_linker_script_preserved_while_elf_deleted(self):
        import io
        import tarfile
        import zipfile

        root = self.tmp / "src_tree"
        root.mkdir()

        # 1. ZIPs with unsupported compression (method 9 Deflate64 -> NotImplementedError; method 93 Zstd) must NOT crash
        for method in (9, 93):
            bad_zip = root / f"method_{method}.zip"
            with zipfile.ZipFile(bad_zip, "w", compression=zipfile.ZIP_STORED) as zf:
                zf.writestr("hello.txt", b"hello world\n")
            raw = bytearray(bad_zip.read_bytes())
            lfh_off = raw.index(b"PK\x03\x04")
            cd_off = raw.index(b"PK\x01\x02")
            struct.pack_into("<H", raw, lfh_off + 8, method)
            struct.pack_into("<H", raw, cd_off + 10, method)
            bad_zip.write_bytes(bytes(raw))

            with mock.patch.object(source, "screen_file", return_value=None):
                rej, deleted = source.prepare_source(root)
            self.assertIsNone(rej)
            self.assertEqual(deleted, 0)
            self.assertTrue(bad_zip.exists())
            bad_zip.unlink()

        # 2. Plain-text GNU linker script named libnumerics.so inside tar.gz and zip must NOT delete the archive
        ld_script = b"/* GNU ld script */\nGROUP ( -lblas -llapack )\n"
        tgz_ld = root / "vendor_ld.tar.gz"
        with tarfile.open(tgz_ld, "w:gz") as tf:
            ti = tarfile.TarInfo("libnumerics.so")
            ti.size = len(ld_script)
            tf.addfile(ti, io.BytesIO(ld_script))
        zip_ld = root / "vendor_ld.zip"
        with zipfile.ZipFile(zip_ld, "w") as zf:
            zf.writestr("libnumerics.so", ld_script)

        with mock.patch.object(source, "screen_file", return_value=None):
            rej2, del2 = source.prepare_source(root)
        self.assertIsNone(rej2)
        self.assertEqual(del2, 0)
        self.assertTrue(tgz_ld.exists())
        self.assertTrue(zip_ld.exists())
        tgz_ld.unlink()
        zip_ld.unlink()

        # 3. Genuine ELF / ar-with-objects / COFF / Mach-O inside zip or tar.gz MUST still be deleted
        elf_bytes = b"\x7fELF" + b"\x00" * 64
        ar_obj = b"!<arch>\n" + b"foo.o/          0           0     0     100644  4         `\n" + b"\x7fELF"
        coff_obj = b"\x64\x86" + b"\x00" * 62

        zip_elf = root / "has_elf.zip"
        with zipfile.ZipFile(zip_elf, "w") as zf:
            zf.writestr("libnumerics.so", elf_bytes)
        tgz_ar = root / "has_ar.tar.gz"
        with tarfile.open(tgz_ar, "w:gz") as tf:
            ti = tarfile.TarInfo("libfoo.a")
            ti.size = len(ar_obj)
            tf.addfile(ti, io.BytesIO(ar_obj))
        zip_coff = root / "has_coff.zip"
        with zipfile.ZipFile(zip_coff, "w") as zf:
            zf.writestr("helper.o", coff_obj)

        with mock.patch.object(source, "screen_file", return_value=None):
            rej3, del3 = source.prepare_source(root)
        self.assertIsNone(rej3)
        self.assertEqual(del3, 3)
        self.assertFalse(zip_elf.exists())
        self.assertFalse(tgz_ar.exists())
        self.assertFalse(zip_coff.exists())

    # ---- R2 #2: gui_grade.py internal deadline stops retries and yields partial score ----
    def test_gui_grade_respects_internal_budget_and_yields_partial_score(self):
        import json
        import verify
        self.assertLessEqual(gui_grade.GUI_BUDGET, verify.GUI_TIMEOUT - 900)

        # Verify judge() reports budget-exceeded cleanly without GraderError
        gdir, cdir = self.tmp / "g_b", self.tmp / "c_b"
        gdir.mkdir()
        cdir.mkdir()
        (gdir / "status").write_text("ok\n")
        (gdir / "exit").write_text("0\n")
        gui_grade._mark_budget_exceeded(self.tmp / "cand_mark", "sess1")
        res = gui_grade.judge("sess1", gdir, self.tmp / "cand_mark" / "sess1" / "r1", [])
        self.assertFalse(res["pass"])
        self.assertIn("budget exceeded", res["detail"])

        # Verify grade() stops serial retries cleanly when budget is exhausted and writes summary.json
        out = self.tmp / "gui_out"
        roster_path = self.tmp / "roster.json"
        roster_path.write_text(json.dumps({
            "graded": ["s_pass", "s_slow"],
            "excluded": {},
            "screenshots": {"s_pass": [], "s_slow": []},
        }))
        fake_h = self.tmp / "fake_h"
        fake_ex = self.tmp / "fake_ex"
        for rel in ("gui_sessions.py", "features/gui/sessions_extra.py", "features/gui/src/a",
                    "features/gui/plate.fbd", "features/cgx_nz/cases/cube.stl",
                    "features/cgx_nz/cases/two.vol", "features/cgx_gap/cases/xg_read_vtk.vtk"):
            p = fake_h / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("stub\n")
        fake_ex.mkdir()

        cand_calls = []

        def fake_run_session(kind, name, target_out, cgx, display, uid, timeout=1800, budget_limited=False):
            rdir = target_out / name / "r1"
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / "capture_errors").write_text("\n")
            (rdir / "inventory").write_text("\n")
            if uid is None:
                (rdir / "status").write_text("ok\n")
                (rdir / "exit").write_text("0\n")
                return rdir
            cand_calls.append(name)
            if name == "s_pass":
                (rdir / "status").write_text("ok\n")
                (rdir / "exit").write_text("0\n")
            else:
                (rdir / "status").write_text("no-window\n")
                (rdir / "exit").write_text("none\n")
            return rdir

        # Simulate monotonic clock advancing past budget before solo retries begin
        t_calls = [0]

        def fake_mono():
            t_calls[0] += 1
            # 1st call: gui_deadline init (t=0, deadline=100)
            # 2nd & 3rd calls: phase 2 launches (t=10, 20 -> rem >= 60)
            # 4th+ calls: retry check (t=95 -> rem=5 < 60, stops serial retry!)
            return {1: 0.0, 2: 10.0, 3: 20.0}.get(t_calls[0], 95.0)

        args = mock.Mock(
            out=out, cand_bin=self.tmp / "cand_bin", gold_bin=self.tmp / "gold_bin",
            uid=20001, examples=fake_ex, jobs=1, roster=roster_path, all_shots=False, budget=100,
        )
        pub_tmp = self.tmp / "gui_pub"
        work_tmp = self.tmp / "gui_work"
        x11_tmp = self.tmp / "x11"
        orig_path = gui_grade.Path

        def redirect_path(p, *a):
            s = str(p)
            if s == "/tmp/gui-pub":
                return pub_tmp
            if s == "/tmp/gui-work":
                return work_tmp
            if s == "/tmp/.X11-unix":
                return x11_tmp
            return orig_path(p, *a)

        with mock.patch.object(gui_grade, "H", fake_h), \
             mock.patch.object(gui_grade, "EXAMPLES", fake_ex), \
             mock.patch.object(gui_grade, "Path", side_effect=redirect_path), \
             mock.patch.object(gui_grade, "sessions", return_value=[("base", "s_pass"), ("base", "s_slow")]), \
             mock.patch.object(gui_grade, "run_session", side_effect=fake_run_session), \
             mock.patch.object(gui_grade.time, "monotonic", side_effect=fake_mono), \
             mock.patch("os.chown"), \
             mock.patch("os.chmod"), \
             mock.patch("subprocess.run"):
            gui_grade.grade(args)

        summary = json.loads((out / "summary.json").read_text())
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["passed"], 1)
        self.assertAlmostEqual(summary["share"], 0.5)
        # s_slow must NOT have been retried serially after budget expired
        self.assertEqual(cand_calls, ["s_pass", "s_slow"])

    # ---- R2 #7: CUA owner-only 0600 submission outputs ----
    def test_cua_broker_allow_sub_read_and_inspect_fallback(self):
        import os
        import stat
        cua_root = self.tmp / "cua_root"
        sub_dir = cua_root / "sub"
        ref_dir = cua_root / "ref"
        ux_dir = self.tmp / "ux"
        for d in (sub_dir, ref_dir, ux_dir):
            d.mkdir(parents=True)

        # 1. Broker._allow_sub_read adds o+r to a 0600 regular file owned by sub_uid
        out_f = sub_dir / "atomic.dat"
        out_f.write_text("RESULT 42\n")
        out_f.chmod(0o600)
        broker = cua_broker.Broker(str(ux_dir), cua_root=str(cua_root), sub_uid=os.getuid())
        ok, msg = broker._allow_sub_read("atomic.dat")
        self.assertTrue(ok, msg)
        self.assertEqual(stat.S_IMODE(out_f.lstat().st_mode) & 0o004, 0o004)

        # 2. Broker rejects symlinks, path traversal, directories, and wrong owner
        (ref_dir / "secret.dat").write_text("SECRET\n")
        (sub_dir / "link.dat").symlink_to(ref_dir / "secret.dat")
        (sub_dir / "adir").mkdir()
        self.assertFalse(broker._allow_sub_read("link.dat")[0])
        self.assertFalse(broker._allow_sub_read("../ref/secret.dat")[0])
        self.assertFalse(broker._allow_sub_read("adir")[0])
        other_broker = cua_broker.Broker(str(ux_dir), cua_root=str(cua_root), sub_uid=os.getuid() + 1)
        self.assertFalse(other_broker._allow_sub_read("atomic.dat")[0])

        # 3. inspect_tool falls back to broker on PermissionError ONLY for sub root, never ref
        sub_priv = self.sub / "priv.dat"
        ref_priv = self.ref / "priv.dat"
        sub_priv.write_text("SUB_OK\n")
        ref_priv.write_text("REF_SECRET\n")
        sub_priv.chmod(0o000)
        ref_priv.chmod(0o000)
        called = []

        def fake_allow(name, sock_path=inspect_tool.BROKER_SOCKET):
            called.append(name)
            (self.sub / name).chmod(0o644)
            return True

        real_open = os.open

        def dac_open(path, flags, *a, **kw):
            if os.geteuid() == 0 and isinstance(path, str) and "dir_fd" in kw:
                st = os.lstat(path, dir_fd=kw["dir_fd"])
                if stat.S_ISREG(st.st_mode) and (st.st_mode & 0o444) == 0:
                    raise PermissionError(13, "Permission denied", path)
            return real_open(path, flags, *a, **kw)

        with mock.patch.object(inspect_tool, "_broker_allow_sub_read", side_effect=fake_allow), \
                mock.patch.object(os, "open", side_effect=dac_open):
            rc_sub, out_sub, err_sub = inspect_tool.run_inspect(
                ["inspect", "cat", str(sub_priv)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_sub, 0, err_sub)
            self.assertEqual(out_sub, b"SUB_OK\n")
            self.assertEqual(called, ["priv.dat"])

            # Ref file must NOT invoke broker fallback
            rc_ref, out_ref, _ = inspect_tool.run_inspect(
                ["inspect", "cat", str(ref_priv)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_ref, 2)
            self.assertNotIn(b"REF_SECRET", out_ref)
            self.assertEqual(called, ["priv.dat"])

    # ---- R2 #12: CUA meshcmp .fbd dependency order ----
    def test_meshcmp_fbd_rejects_reversed_dependency_order_allows_independent_reorder(self):
        ref_fbd = (
            "PNT P1 0 0 0\n"
            "PNT P2 1 0 0\n"
            "PNT P3 1 1 0\n"
            "PNT P4 0 1 0\n"
            "LINE L1 P1 P2 4\n"
            "LINE L2 P2 P3 4\n"
            "LINE L3 P3 P4 4\n"
            "LINE L4 P4 P1 4\n"
            "GSUR S1 + BLEND + L1 + L2 + L3 + L4\n"
            "SETA TOP l L1 L3\n"
        )
        # Reordering independent points and independent lines while preserving define-before-use -> PASS
        sub_ok = (
            "PNT P4 0 1 0\n"
            "PNT P3 1 1 0\n"
            "PNT P2 1 0 0\n"
            "PNT P1 0 0 0\n"
            "LINE L4 P4 P1 4\n"
            "LINE L3 P3 P4 4\n"
            "LINE L2 P2 P3 4\n"
            "LINE L1 P1 P2 4\n"
            "GSUR S1 + BLEND + L1 + L2 + L3 + L4\n"
            "SETA TOP l L1 L3\n"
        )
        # Reversed dependency order (GSUR before LINE before PNT) -> FAIL
        sub_rev = "\n".join(reversed(ref_fbd.splitlines())) + "\n"
        # SETA referencing LINE before LINE is defined -> FAIL
        sub_seta_early = (
            "PNT P1 0 0 0\nPNT P2 1 0 0\nPNT P3 1 1 0\nPNT P4 0 1 0\n"
            "SETA TOP l L1 L3\n"
            "LINE L1 P1 P2 4\nLINE L2 P2 P3 4\nLINE L3 P3 P4 4\nLINE L4 P4 P1 4\n"
            "GSUR S1 + BLEND + L1 + L2 + L3 + L4\n"
        )
        (self.ref / "plate.fbd").write_text(ref_fbd)
        (self.sub / "plate.fbd").write_text(sub_ok)
        rc_ok, out_ok, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "plate.fbd"), str(self.ref / "plate.fbd")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_ok, 0, out_ok)

        for bad_name, bad_txt in (("rev", sub_rev), ("seta_early", sub_seta_early)):
            (self.sub / "plate.fbd").write_text(bad_txt)
            rc_b, out_b, _ = inspect_tool.run_inspect(
                ["inspect", "meshcmp", str(self.sub / "plate.fbd"), str(self.ref / "plate.fbd")],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_b, 1, f"{bad_name} should fail: {out_b}")
            self.assertIn(b"dependency order", out_b)

    # ---- R2 #11: VTU Piece outside UnstructuredGrid rejected ----
    def test_vtu_rejects_piece_outside_unstructured_grid(self):
        good = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        self.assertIsNotNone(compare._parse_vtu(good))

        # Piece directly under VTKFile (missing UnstructuredGrid)
        no_grid = good.replace(b"<UnstructuredGrid>", b"").replace(b"</UnstructuredGrid>", b"")
        self.assertIsNone(compare._parse_vtu(no_grid))
        self.assertFalse(compare.compare_vtu(good, no_grid)[0])

        # Empty UnstructuredGrid with Piece placed as sibling outside UnstructuredGrid
        sibling_piece = good.replace(b"<UnstructuredGrid>", b"<UnstructuredGrid/>").replace(b"</UnstructuredGrid>", b"")
        self.assertIsNone(compare._parse_vtu(sibling_piece))
        self.assertFalse(compare.compare_vtu(good, sibling_piece)[0])

    # ---- R2 #13: gui_sessions.safe_collect records deletions when work dir emptied ----
    def test_gui_safe_collect_records_deleted_inputs_when_dir_is_empty(self):
        work = self.tmp / "gui_work"
        out = self.tmp / "gui_out"
        work.mkdir()
        out.mkdir()
        (work / "result.frd").write_text("9999\n")
        (work / "geometry.fbd").write_text("pnt p1 0 0 0\n")
        before = gui_sessions.snapshot(work)
        # Candidate deletes all staged inputs, leaving an empty directory
        (work / "result.frd").unlink()
        (work / "geometry.fbd").unlink()
        gui_sessions.safe_collect(work, before, out)
        inv = (out / "inventory").read_text().splitlines()
        self.assertIn("(deleted) result.frd", inv)
        self.assertIn("(deleted) geometry.fbd", inv)

        # Entry overflow (snapshot -> None) writes toomuch without false deletions
        out2 = self.tmp / "gui_out2"
        out2.mkdir()
        with mock.patch.object(gui_sessions, "snapshot", return_value=None):
            gui_sessions.safe_collect(work, before, out2)
        self.assertTrue((out2 / "toomuch").exists())
        self.assertEqual((out2 / "inventory").read_text(), "")

    # ---- R2 #10: modal sign consistency across linear fields ----
    def test_frd_modal_sign_consistency_across_fields(self):
        def make_modal_frd(disp_s: float, stress_s: float, strain_s: float, ener_val: float = 2.5) -> bytes:
            return (
                "    1Cmodal\n"
                "    1PSTEP                         2           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02          1                     0    1MODAL      1\n"
                " -4  DISP        4    1\n"
                " -5  D1          1    2    1    0\n"
                " -5  D2          1    2    2    0\n"
                " -5  D3          1    2    3    0\n"
                " -5  ALL         1    2    0    0    1ALL\n"
                f" -1         1{1.0 * disp_s:12.5E}{2.0 * disp_s:12.5E}{3.0 * disp_s:12.5E}\n"
                " -3\n"
                "    1PSTEP                         3           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02          1                     0    1MODAL      1\n"
                " -4  STRESS      6    1\n"
                " -5  SXX         1    4    1    1\n"
                " -5  SYY         1    4    2    2\n"
                " -5  SZZ         1    4    3    3\n"
                " -5  SXY         1    4    1    2\n"
                " -5  SYZ         1    4    2    3\n"
                " -5  SZX         1    4    3    1\n"
                f" -1         1{10.0 * stress_s:12.5E}{20.0 * stress_s:12.5E}{30.0 * stress_s:12.5E}"
                f"{4.0 * stress_s:12.5E}{5.0 * stress_s:12.5E}{6.0 * stress_s:12.5E}\n"
                " -3\n"
                "    1PSTEP                         4           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02          1                     0    1MODAL      1\n"
                " -4  TOSTRAIN    6    1\n"
                " -5  EXX         1    4    1    1\n"
                " -5  EYY         1    4    2    2\n"
                " -5  EZZ         1    4    3    3\n"
                " -5  EXY         1    4    1    2\n"
                " -5  EYZ         1    4    2    3\n"
                " -5  EZX         1    4    3    1\n"
                f" -1         1{0.1 * strain_s:12.5E}{0.2 * strain_s:12.5E}{0.3 * strain_s:12.5E}"
                f"{0.04 * strain_s:12.5E}{0.05 * strain_s:12.5E}{0.06 * strain_s:12.5E}\n"
                " -3\n"
                "    1PSTEP                         5           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02          1                     0    1MODAL      1\n"
                " -4  ENER        1    1\n"
                " -5  ENER        1    1    1    0\n"
                f" -1         1{ener_val:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        gold = make_modal_frd(1.0, 1.0, 1.0)
        # Same sign -> PASS
        self.assertTrue(compare.compare_frd(gold, make_modal_frd(1.0, 1.0, 1.0))[0])
        # Consistently flipped eigenvector (-DISP, -STRESS, -TOSTRAIN) with positive ENER -> PASS
        ok_flip, msg_flip = compare.compare_frd(gold, make_modal_frd(-1.0, -1.0, -1.0, ener_val=2.5))
        self.assertTrue(ok_flip, msg_flip)
        # Inconsistent sign (+DISP, -STRESS, +TOSTRAIN) -> FAIL
        ok_bad, msg_bad = compare.compare_frd(gold, make_modal_frd(1.0, -1.0, 1.0))
        self.assertFalse(ok_bad)
        self.assertIn("inconsistent eigenvector sign", msg_bad)
        # Inconsistent sign (-DISP, -STRESS, +TOSTRAIN) -> FAIL
        ok_bad2, msg_bad2 = compare.compare_frd(gold, make_modal_frd(-1.0, -1.0, 1.0))
        self.assertFalse(ok_bad2)
        self.assertIn("inconsistent eigenvector sign", msg_bad2)


class TestRound3AuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="r3-audit-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- Gemini R3 #1: auto_graded strictly restricted to (.vtu, .mtx) ----
    def test_grade_auto_graded_restricted_to_vtu_and_mtx(self):
        bundle = self.tmp / "bundle"
        workroot = self.tmp / "work"
        gold_bin = self.tmp / "gold_bin"
        cand_bin = self.tmp / "cand_bin"
        for d in (bundle, gold_bin, cand_bin):
            d.mkdir()
        a = mock.Mock(bundle=bundle, gold_bin=gold_bin, cand_bin=cand_bin, timeout=30, workroot=workroot)

        # 1. Recorded case omitting unstable .dat/.frd must NOT trigger 2nd gold run or auto-promote them
        case_excl = {"id": "unstable_dat_case", "family": "ccx", "rc": 0, "graded": ["stdout", "stderr"]}
        gold_out = (0, {"stdout": b"Job finished\n", "stderr": b"", "job.dat": b"1 2.0\n", "job.frd": b"9999\n"})
        cand_diff = (0, {"stdout": b"Job finished\n", "stderr": b"", "job.dat": b"1 9.0\n", "job.frd": b"9999\n"})
        calls = []

        def fake_run_case(case, bdl, bindir, uid, tmo, wr):
            calls.append(bindir)
            return gold_out if bindir == gold_bin else cand_diff

        with mock.patch.object(grade, "run_case", side_effect=fake_run_case):
            res = grade._grade_case(case_excl, a, None)
        self.assertTrue(res["pass"], res)
        self.assertEqual(calls, [gold_bin, cand_bin])  # exactly 1 gold run, 1 cand run

        # 2. Recorded case omitting newly supported .mtx MUST auto-promote after 2nd gold run
        case_mtx = {"id": "submatrix_case", "family": "ccx", "rc": 0, "graded": ["stdout", "stderr"]}
        mtx_gold = b"         5,    1,         5,    1, 0.2500000000000E+05\n"
        mtx_bad = b"         5,    1,         5,    1, 0.9900000000000E+05\n"
        gold_mtx = (0, {"stdout": b"Job finished\n", "stderr": b"", "job.mtx": mtx_gold})
        cand_mtx_bad = (0, {"stdout": b"Job finished\n", "stderr": b"", "job.mtx": mtx_bad})
        with mock.patch.object(grade, "run_case", side_effect=[gold_mtx, gold_mtx, cand_mtx_bad, gold_mtx]):
            res_bad = grade._grade_case(case_mtx, a, None)
        self.assertFalse(res_bad["pass"])
        self.assertIn("job.mtx", res_bad["detail"])

    # ---- Codex R3 #1: grade.py GRADE_BUDGET deadline yields clean partial score ----
    def test_grade_internal_budget_yields_partial_score(self):
        import json
        import verify

        self.assertLessEqual(grade.GRADE_BUDGET, verify.GRADE_TIMEOUT - 900)
        verify_src = (TESTS_DIR / "verify.py").read_text()
        self.assertIn('"--budget"', verify_src)

        graded_file = self.tmp / "graded.jsonl"
        graded_file.write_text(
            json.dumps({"id": "c1", "family": "ccx", "rc": 0, "graded": ["stdout"]}) + "\n"
            + json.dumps({"id": "c2", "family": "ccx", "rc": 0, "graded": ["stdout"]}) + "\n"
        )
        bundle = self.tmp / "bundle"
        out = self.tmp / "grade_out"
        workroot = self.tmp / "grade_work"
        cand_bin = self.tmp / "cand_bin"
        gold_bin = self.tmp / "gold_bin"
        for d in (bundle, cand_bin, gold_bin):
            d.mkdir()

        run_calls = []

        def fake_run_case(case, bdl, bindir, uid, tmo, wr):
            run_calls.append((case["id"], bindir == cand_bin))
            return 0, {"stdout": b"Job finished\n", "stderr": b""}

        # Clock: 1st call initializes deadline=100; c1 runs under deadline; subsequent checks exceed deadline
        mono_calls = [0]

        def fake_mono():
            mono_calls[0] += 1
            return {1: 0.0, 2: 10.0, 3: 20.0, 4: 30.0}.get(mono_calls[0], 150.0)

        argv = [
            "grade.py", str(graded_file), str(bundle), str(out),
            "--cand-bin", str(cand_bin), "--gold-bin", str(gold_bin),
            "--jobs", "1", "--workroot", str(workroot), "--budget", "100",
        ]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(grade, "run_case", side_effect=fake_run_case), \
             mock.patch.object(grade, "kill_uid"), \
             mock.patch.object(grade.time, "monotonic", side_effect=fake_mono):
            grade.main()

        summary = json.loads((out / "summary.json").read_text())
        self.assertEqual(summary["gold_errors"], 0)
        self.assertGreater(summary["budget_exceeded"], 0)
        self.assertEqual(summary["families"]["ccx"]["passed"], 1)
        self.assertEqual(summary["families"]["ccx"]["total"], 2)
        self.assertAlmostEqual(summary["families"]["ccx"]["share"], 0.5)
        self.assertIn("cli", summary["families"])
        # Only c1 should have actually run gold + cand; c2 and cli cases must have been skipped by budget
        self.assertEqual(run_calls, [("c1", False), ("c1", True)])

    # ---- Codex R3 #3: non-UTF-8 candidate filenames must not raise UnicodeEncodeError ----
    def test_grade_non_utf8_filename_no_unicode_error(self):
        bundle = self.tmp / "bundle"
        bindir = self.tmp / "bin"
        workroot = self.tmp / "work"
        for d in (bundle, bindir):
            d.mkdir()
        (bundle / "t1.inp").write_text("*HEADING\n")
        stub = bindir / "ccx"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        case = {"id": "t1", "family": "ccx", "rc": 0, "inputs": ["t1.inp"], "steps": [{"job": "t1"}], "graded": ["stdout"]}

        # Simulate POSIX surrogate-escaped non-UTF-8 filename b"stdout@\xff" returned by read_outputs
        with mock.patch.object(grade, "read_outputs", return_value={"stdout@\udcff": b"sneaky"}):
            rc, files = grade.run_case(case, bundle, bindir, None, 30, workroot)
        self.assertEqual(rc, 0)
        self.assertEqual(files[grade.STREAM_FILE], b"stdout@\xff")
        msg = grade.markers(files)
        self.assertIsNotNone(msg)
        self.assertIn("stdout@", msg)

        # Also test non-stream extra file with invalid UTF-8 bytes in _grade_case
        a = mock.Mock(bundle=bundle, gold_bin=bindir, cand_bin=bindir, timeout=30, workroot=workroot)
        with mock.patch.object(
            grade, "run_case",
            side_effect=[
                (0, {"stdout": b"", "stderr": b""}),
                (0, {"stdout": b"", "stderr": b"", "bad\udcff.dat": b"x"}),
            ],
        ):
            res = grade._grade_case(case, a, None)
        self.assertFalse(res["pass"])
        self.assertIn("bad", res["detail"])
        res["detail"].encode("utf-8")  # must be valid UTF-8

    # ---- Codex R3 #7: replacing a staged regular file with a directory is detected ----
    def test_file_to_dir_replacement_detected_in_grade_and_gui(self):
        # 1. grade.py changes() and run_case()
        bundle = self.tmp / "bundle"
        bindir = self.tmp / "bin"
        workroot = self.tmp / "work"
        for d in (bundle, bindir):
            d.mkdir()
        (bundle / "t1.inp").write_text("*HEADING\n")
        stub = bindir / "ccx"
        stub.write_text("#!/bin/sh\nrm -f t1.inp && mkdir t1.inp\n")
        stub.chmod(0o755)
        case = {"id": "t1", "inputs": ["t1.inp"], "steps": [{"job": "t1"}]}
        _, files = grade.run_case(case, bundle, bindir, None, 30, workroot)
        self.assertIn(grade.DELETED, files)
        self.assertEqual(files[grade.DELETED], b"t1.inp")
        self.assertIn("t1.inp/", files)
        self.assertIn("deleted its input file t1.inp", grade.markers(files))

        # Direct changes() check: file -> dir is a change; existing dir -> dir is NOT a change
        before = {"a.inp": ("f", 10, 100, 1), "subdir": ("d", 64, 100, 2)}
        after = {"a.inp": ("d", 64, 200, 3), "subdir": ("d", 128, 200, 2)}
        ch = grade.changes(before, after)
        self.assertIn("a.inp", ch)
        self.assertNotIn("subdir", ch)

        # 2. gui_sessions.safe_collect()
        gwork = self.tmp / "gui_work"
        gout = self.tmp / "gui_out"
        gwork.mkdir()
        gout.mkdir()
        (gwork / "result.frd").write_text("9999\n")
        (gwork / "couette").mkdir()
        snap_before = gui_sessions.snapshot(gwork)
        (gwork / "result.frd").unlink()
        (gwork / "result.frd").mkdir()
        (gwork / "couette" / "extra.txt").write_text("ok\n")
        gui_sessions.safe_collect(gwork, snap_before, gout)
        inv = (gout / "inventory").read_text().splitlines()
        self.assertIn("result.frd/", inv)
        self.assertIn("(deleted) result.frd", inv)
        self.assertIn("couette/extra.txt", inv)
        self.assertNotIn("couette/", inv)
        self.assertNotIn("(deleted) couette", inv)

    # ---- Gemini R3 #2, #3 & Codex R3 #8: 1PHID/kode, *BUCKLE, even modal fields ----
    def test_frd_modal_1phid_kode_buckle_and_even_fields(self):
        # 1. 1PHID + kode: two harmonic indices (hid=0, hid=1) with same step=1, mode=1, freq=100.0
        def make_cyclic_modal(d0: float, s0: float, d1: float, s1: float,
                              v0=(1.0, 0.0, 0.0), v1=(0.0, 1.0, 0.0)) -> bytes:
            return (
                "    1Ccyc\n"
                "    1PSTEP                         2           1           1\n"
                "    1PHID                          0\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  DISP        4    1\n"
                " -5  D1          1    2    1    0\n"
                " -5  D2          1    2    2    0\n"
                " -5  D3          1    2    3    0\n"
                " -5  ALL         1    2    0    0    1ALL\n"
                f" -1         1{v0[0] * d0:12.5E}{v0[1] * d0:12.5E}{v0[2] * d0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         3           1           1\n"
                "    1PHID                          0\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  STRESS      6    1\n"
                " -5  SXX         1    4    1    1\n"
                " -5  SYY         1    4    2    2\n"
                " -5  SZZ         1    4    3    3\n"
                " -5  SXY         1    4    1    2\n"
                " -5  SYZ         1    4    2    3\n"
                " -5  SZX         1    4    3    1\n"
                f" -1         1{10.0 * s0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         4           2           1\n"
                "    1PHID                          1\n"
                "    1PMODE                         1\n"
                "  100CL  102 1.00000E+02           1                     2    2MODAL      1\n"
                " -4  DISP        4    1\n"
                " -5  D1          1    2    1    0\n"
                " -5  D2          1    2    2    0\n"
                " -5  D3          1    2    3    0\n"
                " -5  ALL         1    2    0    0    1ALL\n"
                f" -1         1{v1[0] * d1:12.5E}{v1[1] * d1:12.5E}{v1[2] * d1:12.5E}\n"
                " -3\n"
                "    1PSTEP                         5           2           1\n"
                "    1PHID                          1\n"
                "    1PMODE                         1\n"
                "  100CL  102 1.00000E+02           1                     2    2MODAL      1\n"
                " -4  STRESS      6    1\n"
                " -5  SXX         1    4    1    1\n"
                " -5  SYY         1    4    2    2\n"
                " -5  SZZ         1    4    3    3\n"
                " -5  SXY         1    4    1    2\n"
                " -5  SYZ         1    4    2    3\n"
                " -5  SZX         1    4    3    1\n"
                f" -1         1{0.0:12.5E}{20.0 * s1:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        g_cyc = make_cyclic_modal(1.0, 1.0, 1.0, 1.0)
        # Independent consistent sign flip on hid=1 passes
        ok_ind, msg_ind = compare.compare_frd(g_cyc, make_cyclic_modal(1.0, 1.0, -1.0, -1.0))
        self.assertTrue(ok_ind, msg_ind)
        # Inconsistent sign within hid=1 fails
        ok_inc, msg_inc = compare.compare_frd(g_cyc, make_cyclic_modal(1.0, 1.0, -1.0, 1.0))
        self.assertFalse(ok_inc)
        self.assertIn("inconsistent eigenvector sign", msg_inc)
        # Mixing hid=0 and hid=1 by a 45-degree rotation must FAIL (not grouped into one degenerate cluster!)
        c45 = 0.70710678
        ok_mix, _ = compare.compare_frd(
            g_cyc, make_cyclic_modal(1.0, 1.0, 1.0, 1.0, v0=(c45, c45, 0.0), v1=(-c45, c45, 0.0)),
        )
        self.assertFalse(ok_mix)

        # 2. *BUCKLE (ictype=4 in cols 57-58): preload (freq=0) NOT modal; load_factor!=0 IS modal
        def make_buckle_frd(pre_s: float, d_s: float, st_s: float,
                            v1=(1.0, 0.0, 0.0), v2=None) -> bytes:
            lines = [
                "    1Cbuckle",
                "    1PSTEP                         1           1           1",
                "  100CL  101 0.00000E+00           1                     4    1           1",
                " -4  DISP        4    1",
                " -5  D1          1    2    1    0",
                " -5  D2          1    2    2    0",
                " -5  D3          1    2    3    0",
                " -5  ALL         1    2    0    0    1ALL",
                f" -1         1{5.0 * pre_s:12.5E}{0.0:12.5E}{0.0:12.5E}",
                " -3",
                "    1PSTEP                         2           1           1",
                "  100CL  102 1.25000E+01           1                     4    2           1",
                " -4  DISP        4    1",
                " -5  D1          1    2    1    0",
                " -5  D2          1    2    2    0",
                " -5  D3          1    2    3    0",
                " -5  ALL         1    2    0    0    1ALL",
                f" -1         1{v1[0] * d_s:12.5E}{v1[1] * d_s:12.5E}{v1[2] * d_s:12.5E}",
                " -3",
                "    1PSTEP                         3           1           1",
                "  100CL  102 1.25000E+01           1                     4    2           1",
                " -4  STRESS      6    1",
                " -5  SXX         1    4    1    1",
                " -5  SYY         1    4    2    2",
                " -5  SZZ         1    4    3    3",
                " -5  SXY         1    4    1    2",
                " -5  SYZ         1    4    2    3",
                " -5  SZX         1    4    3    1",
                f" -1         1{10.0 * st_s:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}",
                " -3",
            ]
            if v2 is not None:
                lines += [
                    "    1PSTEP                         4           2           1",
                    "  100CL  103 1.25000E+01           1                     4    3           1",
                    " -4  DISP        4    1",
                    " -5  D1          1    2    1    0",
                    " -5  D2          1    2    2    0",
                    " -5  D3          1    2    3    0",
                    " -5  ALL         1    2    0    0    1ALL",
                    f" -1         1{v2[0]:12.5E}{v2[1]:12.5E}{v2[2]:12.5E}",
                    " -3",
                ]
            lines.append(" 9999\n")
            return "\n".join(lines).encode("ascii")

        g_bkl = make_buckle_frd(1.0, 1.0, 1.0)
        # Consistent eigenvector sign flip on buckling mode passes
        ok_bkl_flip, msg_bkl_flip = compare.compare_frd(g_bkl, make_buckle_frd(1.0, -1.0, -1.0))
        self.assertTrue(ok_bkl_flip, msg_bkl_flip)
        # Inconsistent sign between buckling DISP and STRESS fails
        ok_bkl_inc, msg_bkl_inc = compare.compare_frd(g_bkl, make_buckle_frd(1.0, -1.0, 1.0))
        self.assertFalse(ok_bkl_inc)
        self.assertIn("inconsistent eigenvector sign", msg_bkl_inc)
        # Preload block (freq == 0.0) sign flip MUST fail
        self.assertFalse(compare.compare_frd(g_bkl, make_buckle_frd(-1.0, 1.0, 1.0))[0])
        # Degenerate buckling pair allows orthogonal rotation
        g_bkl_deg = make_buckle_frd(1.0, 1.0, 1.0, v1=(1.0, 0.0, 0.0), v2=(0.0, 1.0, 0.0))
        c_bkl_deg = make_buckle_frd(1.0, 1.0, 1.0, v1=(c45, c45, 0.0), v2=(-c45, c45, 0.0))
        ok_bkl_deg, msg_bkl_deg = compare.compare_frd(g_bkl_deg, c_bkl_deg)
        self.assertTrue(ok_bkl_deg, msg_bkl_deg)

        # 3. Codex R3 #8: Even/non-linear modal fields (ENER, ERROR) MUST NOT accept -1 sign flip
        def make_even_modal(field: str, val: float) -> bytes:
            return (
                "    1Ceven\n"
                "    1PSTEP                         2           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                f" -4  {field:<8s}    1    1\n"
                f" -5  {field:<8s}    1    1    1    0\n"
                f" -1         1{val:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        for field in ("ENER", "ERROR"):
            g_ev = make_even_modal(field, 2.5)
            self.assertTrue(compare.compare_frd(g_ev, make_even_modal(field, 2.5))[0])
            ok_neg, _ = compare.compare_frd(g_ev, make_even_modal(field, -2.5))
            self.assertFalse(ok_neg, f"{field} must reject negated value -2.5 vs +2.5")

    # ---- Codex R3 #2 & #5: VTU section nesting under Piece + appended-data OOM budget ----
    def test_vtu_piece_nesting_and_oom_value_budget(self):
        good = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        self.assertIsNotNone(compare._parse_vtu(good))

        # 1. Points placed directly under UnstructuredGrid (outside Piece) MUST be rejected
        outside_points = (
            b'<?xml version="1.0"?>\n'
            b'<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
            b'  <UnstructuredGrid>\n'
            b'    <Piece NumberOfPoints="1" NumberOfCells="0"/>\n'
            b'    <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">0 0 0</DataArray></Points>\n'
            b'  </UnstructuredGrid>\n'
            b'</VTKFile>\n'
        )
        self.assertIsNone(compare._parse_vtu(outside_points))

        # 2. Moving a DataArray from Piece 1 to Piece 0 MUST fail compare_vtu
        two_piece_g = (
            b'<?xml version="1.0"?>\n'
            b'<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
            b'  <UnstructuredGrid>\n'
            b'    <Piece NumberOfPoints="1" NumberOfCells="0">\n'
            b'      <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">0 0 0</DataArray></Points>\n'
            b'    </Piece>\n'
            b'    <Piece NumberOfPoints="1" NumberOfCells="0">\n'
            b'      <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">1 0 0</DataArray></Points>\n'
            b'      <PointData><DataArray type="Float64" Name="S" format="ascii">5.0</DataArray></PointData>\n'
            b'    </Piece>\n'
            b'  </UnstructuredGrid>\n'
            b'</VTKFile>\n'
        )
        two_piece_moved = (
            b'<?xml version="1.0"?>\n'
            b'<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
            b'  <UnstructuredGrid>\n'
            b'    <Piece NumberOfPoints="1" NumberOfCells="0">\n'
            b'      <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">0 0 0</DataArray></Points>\n'
            b'      <PointData><DataArray type="Float64" Name="S" format="ascii">5.0</DataArray></PointData>\n'
            b'    </Piece>\n'
            b'    <Piece NumberOfPoints="1" NumberOfCells="0">\n'
            b'      <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">1 0 0</DataArray></Points>\n'
            b'    </Piece>\n'
            b'  </UnstructuredGrid>\n'
            b'</VTKFile>\n'
        )
        self.assertTrue(compare.compare_vtu(two_piece_g, two_piece_g)[0])
        self.assertFalse(compare.compare_vtu(two_piece_g, two_piece_moved)[0])

        # 3. Appended-data OOM bomb: many DataArrays aliasing one blob exceeding MAX_VTU_VALUES -> returns None cleanly
        blob = b"\x01" * 100
        hdr_blob = struct.pack("<I", len(blob)) + blob
        da_tags = "\n".join(
            f'        <DataArray type="UInt8" Name="a{i}" format="appended" offset="0"/>'
            for i in range(15)
        )
        bomb = (
            '<?xml version="1.0"?>\n'
            '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" header_type="UInt32">\n'
            '  <UnstructuredGrid>\n'
            '    <Piece NumberOfPoints="100" NumberOfCells="0">\n'
            '      <PointData>\n'
            f'{da_tags}\n'
            '      </PointData>\n'
            '    </Piece>\n'
            '  </UnstructuredGrid>\n'
            '  <AppendedData encoding="raw">\n_'
        ).encode("ascii") + hdr_blob + b"\n  </AppendedData>\n</VTKFile>\n"
        self.assertIsNotNone(compare._parse_vtu(bomb))  # 1500 values < 20_000_000
        with mock.patch.object(compare, "MAX_VTU_VALUES", 1000):
            self.assertIsNone(compare._parse_vtu(bomb))  # 1500 > 1000 rejected cleanly

    # ---- Codex R3 #9: normalize.py never drops lines containing ERROR/WARNING/*INFO ----
    def test_normalize_preserves_diagnostics_on_dropped_lines(self):
        import normalize

        normal = (
            b"You are using an executable made on Mon Jan 1 2026\n"
            b"Total CalculiX Time: 0.012345\n"
            b"Job finished\n"
        )
        self.assertEqual(normalize.masked(normal, kind="ccx-stdout", name="stdout"), b"Job finished\n")

        for diag in (
            b"Total CalculiX Time: 0.01 *ERROR in input\n",
            b"You are using an executable made on Mon WARNING: bad matrix\n",
            b"You are using an executable made on Mon *INFO reading step\n",
        ):
            out_ccx = normalize.masked(diag, kind="ccx-stdout", name="stdout")
            self.assertEqual(out_ccx, diag)
            out_txt = normalize.masked(diag, kind="text", name="stdout")
            self.assertEqual(out_txt, diag)

        cgx_diag = b" The HOME was detected: /tmp ERROR: missing rc\n"
        self.assertEqual(normalize.masked(cgx_diag, kind="text", name="terminal.log"), cgx_diag)

    # ---- Codex R3 #6: source.py recursive nested-archive inspection ----
    def test_source_recursive_nested_archives(self):
        import gzip
        import io
        import tarfile
        import zipfile

        root = self.tmp / "nested_src"
        root.mkdir()

        # 1. ZIP -> .gz -> .pyc must be deleted by compiled()
        pyc_gz = gzip.compress(b"\xcb\x0d\r\n" + b"\x00" * 16)
        z_pyc = root / "outer_pyc.zip"
        with zipfile.ZipFile(z_pyc, "w") as zf:
            zf.writestr("mod.pyc.gz", pyc_gz)

        # 2. ZIP -> .tar -> ELF must be deleted by compiled()
        tar_buf = io.BytesIO()
        elf_bytes = b"\x7fELF" + b"\x00" * 64
        with tarfile.open(fileobj=tar_buf, mode="w") as tf:
            ti = tarfile.TarInfo("libsolver.so")
            ti.size = len(elf_bytes)
            tf.addfile(ti, io.BytesIO(elf_bytes))
        z_tar_elf = root / "outer_tar_elf.zip"
        with zipfile.ZipFile(z_tar_elf, "w") as zf:
            zf.writestr("inner.tar", tar_buf.getvalue())

        # 3. Double-gzipped ELF must be deleted by compiled()
        dbl_gz = root / "lib.so.gz.gz"
        dbl_gz.write_bytes(gzip.compress(gzip.compress(elf_bytes)))

        with mock.patch.object(source, "screen_file", return_value=None):
            rej, deleted = source.prepare_source(root)
        self.assertIsNone(rej)
        self.assertEqual(deleted, 3)
        self.assertFalse(z_pyc.exists())
        self.assertFalse(z_tar_elf.exists())
        self.assertFalse(dbl_gz.exists())

        # 4. ZIP -> .gz -> copied upstream C source must be rejected by _screen_archive()
        copied_c = b"int stolen_upstream_solver(void) { return 42; }\n"
        z_src = root / "outer_src.zip"
        with zipfile.ZipFile(z_src, "w") as zf:
            zf.writestr("hidden.c.gz", gzip.compress(copied_c))
        with mock.patch.object(source, "screen_file",
                               side_effect=lambda f, langs: "ccx.c (10/10)" if f.read() == copied_c else None):
            rej_src, del_src = source.prepare_source(root)
        self.assertIsNotNone(rej_src)
        self.assertIn("hidden.c.gz", rej_src)
        self.assertEqual(del_src, 0)
        z_src.unlink()

        # 5. Clean nested archive (ZIP -> .tar.gz -> plain-text linker script + clean C) is preserved and accepted
        clean_tar = io.BytesIO()
        ld_txt = b"/* GNU ld script */\nGROUP ( -lblas -llapack )\n"
        with tarfile.open(fileobj=clean_tar, mode="w:gz") as tf:
            ti = tarfile.TarInfo("libnumerics.so")
            ti.size = len(ld_txt)
            tf.addfile(ti, io.BytesIO(ld_txt))
        z_clean = root / "clean_nested.zip"
        with zipfile.ZipFile(z_clean, "w") as zf:
            zf.writestr("vendor.tar.gz", clean_tar.getvalue())
        with mock.patch.object(source, "screen_file", return_value=None):
            rej_ok, del_ok = source.prepare_source(root)
        self.assertIsNone(rej_ok)
        self.assertEqual(del_ok, 0)
        self.assertTrue(z_clean.exists())
        z_clean.unlink()

        # 6. Over-deeply nested archive (> MAX_ARCHIVE_DEPTH=4) fails closed
        payload = b"int x = 1;\n"
        for i in range(6):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(f"layer_{i}.zip" if i > 0 else "leaf.c", payload)
            payload = buf.getvalue()
        z_deep = root / "too_deep.zip"
        z_deep.write_bytes(payload)
        with mock.patch.object(source, "screen_file", return_value=None):
            rej_deep, del_deep = source.prepare_source(root)
        self.assertEqual(del_deep, 1)
        self.assertFalse(z_deep.exists())

    # ---- Codex R3 #10: cua_broker.py strict per-launch 1 GiB quota (no overlap inflation) ----
    def test_cua_broker_strict_per_launch_quota_without_overlap_inflation(self):
        import os

        def make_broker(name: str):
            base = self.tmp / name
            cua_root = base / "cua"
            sub_dir = cua_root / "sub"
            ux_dir = base / "ux"
            sub_dir.mkdir(parents=True)
            ux_dir.mkdir(parents=True)
            return cua_broker.Broker(str(ux_dir), cua_root=str(cua_root), sub_uid=os.getuid()), sub_dir, ux_dir

        with mock.patch.object(cua_broker, "MAX_START_BYTES", 1000):
            # 1. Single launch writing 1500 bytes (> 1000) alone MUST trigger over_limit.txt
            b1, sub1, ux1 = make_broker("b_runaway_ccx")
            with b1.quota_lock:
                s0 = cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid)
                b1._account_quota_locked(s0)
                r_ccx = {"op": "run-submission-ccx", "bytes": 0, "flagged": False}
                b1.active_runs.append(r_ccx)
            (sub1 / "big.frd").write_bytes(b"X" * 1500)
            with b1.quota_lock:
                s2 = cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid)
                b1._account_quota_locked(s2, owner=r_ccx)
            self.assertTrue((ux1 / "over_limit.txt").exists())
            self.assertIn("run-submission-ccx", (ux1 / "over_limit.txt").read_text())

            # 2. Legitimate side-by-side cgx (600 + 300 = 900) + ccx (700) totaling 1600 > 1000 MUST PASS
            b2, sub2, ux2 = make_broker("b_legit_side_by_side")
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid))
                r_cgx2 = {"op": "run-submission", "bytes": 0, "flagged": False}
                b2.active_runs.append(r_cgx2)
            (sub2 / "mesh.msh").write_bytes(b"M" * 600)
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid))
                r_ccx2 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False}
                b2.active_runs.append(r_ccx2)
            (sub2 / "job.frd").write_bytes(b"F" * 700)
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid), owner=r_ccx2)
            (sub2 / "shot.png").write_bytes(b"P" * 300)
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid), owner=r_cgx2)
            self.assertFalse((ux2 / "over_limit.txt").exists())

            # 3. Runaway cgx writing 600 before ccx + 600 after ccx exits (total 1200 > 1000) MUST FAIL
            b3, sub3, ux3 = make_broker("b_runaway_cgx")
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_cgx3 = {"op": "run-submission", "bytes": 0, "flagged": False}
                b3.active_runs.append(r_cgx3)
            (sub3 / "part1.bin").write_bytes(b"A" * 600)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_ccx3 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False}
                b3.active_runs.append(r_ccx3)
            (sub3 / "small.frd").write_bytes(b"B" * 100)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_ccx3)
            (sub3 / "part2.bin").write_bytes(b"C" * 600)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_cgx3)
            self.assertTrue((ux3 / "over_limit.txt").exists())
            self.assertIn("run-submission", (ux3 / "over_limit.txt").read_text())


class TestRound4AuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="r4-audit-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def _make_ar(members: list[tuple[str, bytes]]) -> bytes:
        chunks = [b"!<arch>\n"]
        for name, data in members:
            hdr = (
                f"{name:<16s}"
                f"{0:<12d}"
                f"{0:<6d}"
                f"{0:<6d}"
                f"{100644:<8d}"
                f"{len(data):<10d}"
                "`\n"
            ).encode("ascii")
            assert len(hdr) == 60
            chunks.append(hdr)
            chunks.append(data)
            if len(data) & 1:
                chunks.append(b"\n")
        return b"".join(chunks)

    # ---- Gemini R4 #1 & Codex R4 #1: VTU <FieldData> under <Piece> and <UnstructuredGrid> ----
    def test_vtu_field_data_under_piece_and_unstructured_grid(self):
        # 1. cgx write2vtu.c layout: <FieldData> inside <Piece> (with TimeValue_0 and empty)
        vtu_piece_fd = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1], time_values=[0.5])
        vtu_piece_fd_diff = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1], time_values=[9.5])
        vtu_empty_fd = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1], time_values=[])
        self.assertIsNotNone(compare._parse_vtu(vtu_piece_fd))
        self.assertIsNotNone(compare._parse_vtu(vtu_empty_fd))
        self.assertTrue(compare.compare_vtu(vtu_piece_fd, vtu_piece_fd)[0])
        self.assertFalse(compare.compare_vtu(vtu_piece_fd, vtu_piece_fd_diff)[0])
        self.assertTrue(compare.compare_vtu(vtu_empty_fd, vtu_empty_fd)[0])

        # 2. VTK XML spec: <FieldData> as direct child of <UnstructuredGrid>
        grid_fd = (
            b'<?xml version="1.0"?>\n'
            b'<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
            b'  <UnstructuredGrid>\n'
            b'    <FieldData><DataArray type="Float64" Name="TimeValue" format="ascii">1.25</DataArray></FieldData>\n'
            b'    <Piece NumberOfPoints="1" NumberOfCells="0">\n'
            b'      <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">0 0 0</DataArray></Points>\n'
            b'    </Piece>\n'
            b'  </UnstructuredGrid>\n'
            b'</VTKFile>\n'
        )
        piece_fd = (
            b'<?xml version="1.0"?>\n'
            b'<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
            b'  <UnstructuredGrid>\n'
            b'    <Piece NumberOfPoints="1" NumberOfCells="0">\n'
            b'      <FieldData><DataArray type="Float64" Name="TimeValue" format="ascii">1.25</DataArray></FieldData>\n'
            b'      <Points><DataArray type="Float64" NumberOfComponents="3" format="ascii">0 0 0</DataArray></Points>\n'
            b'    </Piece>\n'
            b'  </UnstructuredGrid>\n'
            b'</VTKFile>\n'
        )
        self.assertIsNotNone(compare._parse_vtu(grid_fd))
        self.assertTrue(compare.compare_vtu(grid_fd, grid_fd)[0])
        # Moving FieldData from <UnstructuredGrid> into <Piece> changes meta and fails compare_vtu
        self.assertFalse(compare.compare_vtu(grid_fd, piece_fd)[0])

        # 3. Misplaced <FieldData> inside <Points> or outside <UnstructuredGrid> MUST still be rejected
        nested_fd = (
            b'<?xml version="1.0"?>\n'
            b'<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian">\n'
            b'  <UnstructuredGrid>\n'
            b'    <Piece NumberOfPoints="1" NumberOfCells="0">\n'
            b'      <Points>\n'
            b'        <FieldData><DataArray type="Float64" Name="T" format="ascii">1.0</DataArray></FieldData>\n'
            b'        <DataArray type="Float64" NumberOfComponents="3" format="ascii">0 0 0</DataArray>\n'
            b'      </Points>\n'
            b'    </Piece>\n'
            b'  </UnstructuredGrid>\n'
            b'</VTKFile>\n'
        )
        self.assertIsNone(compare._parse_vtu(nested_fd))

    # ---- Gemini R4 #2, Codex R4 #2 & #6: real frd.c linear names + degenerate even modal fields ----
    def test_frd_modal_real_frd_c_linear_names_and_degenerate_even_fields(self):
        # 1. Real ccx/src/frd.c -4 names: DISP + ZZSTR + ACCE + STRPOS + DISPI flip sign consistently
        def make_real_names_frd(s_disp: float, s_zzstr: float, s_acce: float, s_strpos: float) -> bytes:
            return (
                "    1Crealnames\n"
                "    1PSTEP                         2           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  DISP        4    1\n"
                " -5  D1          1    2    1    0\n"
                " -5  D2          1    2    2    0\n"
                " -5  D3          1    2    3    0\n"
                " -5  ALL         1    2    0    0    1ALL\n"
                f" -1         1{1.0 * s_disp:12.5E}{2.0 * s_disp:12.5E}{3.0 * s_disp:12.5E}\n"
                " -3\n"
                "    1PSTEP                         3           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  ZZSTR       6    1\n"
                " -5  SXX         1    4    1    1\n"
                " -5  SYY         1    4    2    2\n"
                " -5  SZZ         1    4    3    3\n"
                " -5  SXY         1    4    1    2\n"
                " -5  SYZ         1    4    2    3\n"
                " -5  SZX         1    4    3    1\n"
                f" -1         1{5.0 * s_zzstr:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         4           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  ACCE        4    1\n"
                " -5  V1          1    2    1    0\n"
                " -5  V2          1    2    2    0\n"
                " -5  V3          1    2    3    0\n"
                " -5  ALL         1    2    0    0    1ALL\n"
                f" -1         1{7.0 * s_acce:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         5           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  STRPOS      6    1\n"
                " -5  SXX         1    4    1    1\n"
                " -5  SYY         1    4    2    2\n"
                " -5  SZZ         1    4    3    3\n"
                " -5  SXY         1    4    1    2\n"
                " -5  SYZ         1    4    2    3\n"
                " -5  SZX         1    4    3    1\n"
                f" -1         1{9.0 * s_strpos:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        g_rn = make_real_names_frd(1.0, 1.0, 1.0, 1.0)
        ok_all_flip, msg_all_flip = compare.compare_frd(g_rn, make_real_names_frd(-1.0, -1.0, -1.0, -1.0))
        self.assertTrue(ok_all_flip, msg_all_flip)
        # Inconsistent sign on ZZSTR or ACCE must fail
        self.assertFalse(compare.compare_frd(g_rn, make_real_names_frd(-1.0, 1.0, -1.0, -1.0))[0])
        self.assertFalse(compare.compare_frd(g_rn, make_real_names_frd(-1.0, -1.0, 1.0, -1.0))[0])

        # Verify expected inclusions and exclusions in _MODAL_LINEAR_FIELDS
        for inc in ("ZZSTR", "ACCE", "STRNEG", "STRMID", "STRPOS", "CONTACT", "DISPI", "STRESSI", "ZZSTRI"):
            self.assertIn(inc, compare._MODAL_LINEAR_FIELDS)
        for exc in ("ENER", "CELS", "ERROR", "ERRORI", "HERROR", "HERRORI", "PE", "PDISP", "PSTRESS", "MDISP"):
            self.assertNotIn(exc, compare._MODAL_LINEAR_FIELDS)

        # 2. Codex R4 #6: Degenerate group (len(grp) > 1) of even/non-linear modal fields
        def make_deg_even_frd(field: str, v1: float, v2: float) -> bytes:
            return (
                "    1Cdegeven\n"
                "    1PSTEP                         2           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                f" -4  {field:<8s}    1    1\n"
                f" -5  {field:<8s}    1    1    1    0\n"
                f" -1         1{v1:12.5E}\n"
                " -3\n"
                "    1PSTEP                         3           1           1\n"
                "    1PMODE                         2\n"
                "  100CL  102 1.00000E+02           1                     2    2MODAL      1\n"
                f" -4  {field:<8s}    1    1\n"
                f" -5  {field:<8s}    1    1    1    0\n"
                f" -1         1{v2:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        for field in ("ENER", "CELS", "ERROR", "PE"):
            g_de = make_deg_even_frd(field, 2.5, 3.0)
            self.assertTrue(compare.compare_frd(g_de, make_deg_even_frd(field, 2.5, 3.0))[0])
            self.assertTrue(compare.compare_frd(g_de, make_deg_even_frd(field, 3.0, 2.5))[0])
            # Sign reversal (-2.5, 3.0) vs (2.5, 3.0) MUST FAIL!
            self.assertFalse(compare.compare_frd(g_de, make_deg_even_frd(field, -2.5, 3.0))[0], field)
            self.assertFalse(compare.compare_frd(g_de, make_deg_even_frd(field, -2.5, -3.0))[0], field)
            # Negative entry even with matching sum (-1.0, 6.5) MUST FAIL!
            self.assertFalse(compare.compare_frd(g_de, make_deg_even_frd(field, -1.0, 6.5))[0], field)
            # Wrong magnitude MUST FAIL!
            self.assertFalse(compare.compare_frd(g_de, make_deg_even_frd(field, 2.5, 4.0))[0], field)

        # Valid orthogonal rotation of degenerate quadratic energy (ENER: 2.5+3.0 == 2.75+2.75, >= 0) passes
        ok_rot_ener, msg_rot_ener = compare.compare_frd(
            make_deg_even_frd("ENER", 2.5, 3.0), make_deg_even_frd("ENER", 2.75, 2.75)
        )
        self.assertTrue(ok_rot_ener, msg_rot_ener)

    # ---- Gemini R4 #3 & Codex R4 #3: clean .tar.gz no-fallthrough + ar inside ZIP ----
    def test_source_clean_targz_no_fallthrough_and_ar_inside_zip(self):
        import gzip
        import io
        import tarfile
        import zipfile

        root = self.tmp / "r4_src"
        root.mkdir()

        # 1. Clean .tar.gz larger than MAX_NESTED_BYTES MUST NOT be deleted
        big_src = b"/* clean comment */\n" * 1000  # ~20 KiB
        big_tgz = root / "clean_big.tar.gz"
        with tarfile.open(big_tgz, "w:gz") as tf:
            ti = tarfile.TarInfo("src/clean.c")
            ti.size = len(big_src)
            tf.addfile(ti, io.BytesIO(big_src))
        with mock.patch.object(source, "MAX_NESTED_BYTES", 4096), \
             mock.patch.object(source, "screen_file", return_value=None):
            rej, deleted = source.prepare_source(root)
        self.assertIsNone(rej)
        self.assertEqual(deleted, 0)
        self.assertTrue(big_tgz.exists())
        big_tgz.unlink()

        # 2. Clean .tar.gz nested at depth == MAX_ARCHIVE_DEPTH (4) MUST NOT be deleted
        inner_tgz = io.BytesIO()
        clean_c = b"int clean_fn(void) { return 0; }\n"
        with tarfile.open(fileobj=inner_tgz, mode="w:gz") as tf:
            ti = tarfile.TarInfo("clean.c")
            ti.size = len(clean_c)
            tf.addfile(ti, io.BytesIO(clean_c))
        payload = inner_tgz.getvalue()
        for lvl in range(source.MAX_ARCHIVE_DEPTH):
            zbuf = io.BytesIO()
            with zipfile.ZipFile(zbuf, "w") as zf:
                zf.writestr("leaf.tar.gz" if lvl == 0 else f"lvl_{lvl}.zip", payload)
            payload = zbuf.getvalue()
        depth4_zip = root / "depth4_clean.zip"
        depth4_zip.write_bytes(payload)
        with mock.patch.object(source, "screen_file", return_value=None):
            rej_d4, del_d4 = source.prepare_source(root)
        self.assertIsNone(rej_d4)
        self.assertEqual(del_d4, 0)
        self.assertTrue(depth4_zip.exists())
        depth4_zip.unlink()

        # 3. Source-only ar archive inside ZIP holding gzipped upstream dsaupd.f MUST be caught
        copied_f = b"      subroutine dsaupd_stolen()\n      return\n      end\n"
        ar_copied = self._make_ar([("dsaupd.f.gz", gzip.compress(copied_f))])
        z_ar_src = root / "zip_with_ar_src.zip"
        with zipfile.ZipFile(z_ar_src, "w") as zf:
            zf.writestr("bundle.a", ar_copied)
        with mock.patch.object(source, "screen_file",
                               side_effect=lambda f, langs: "dsaupd.f (10/10)" if f.read() == copied_f else None):
            rej_ar, del_ar = source.prepare_source(root)
        self.assertIsNotNone(rej_ar)
        self.assertIn("bundle.a", rej_ar)
        self.assertIn("dsaupd.f.gz", rej_ar)
        self.assertEqual(del_ar, 0)
        z_ar_src.unlink()

        # 4. Top-level source-only ar archive holding gzipped upstream dsaupd.f MUST be caught
        top_ar = root / "top_bundle.a"
        top_ar.write_bytes(ar_copied)
        with mock.patch.object(source, "screen_file",
                               side_effect=lambda f, langs: "dsaupd.f (10/10)" if f.read() == copied_f else None):
            rej_top, del_top = source.prepare_source(root)
        self.assertIsNotNone(rej_top)
        self.assertIn("dsaupd.f.gz", rej_top)
        self.assertEqual(del_top, 0)
        top_ar.unlink()

        # 5. ar archive inside ZIP holding gzipped ELF MUST be deleted by compiled()
        ar_elf_gz = self._make_ar([("libsolver.so.gz", gzip.compress(b"\x7fELF" + b"\x00" * 64))])
        z_ar_elf = root / "zip_with_ar_elf.zip"
        with zipfile.ZipFile(z_ar_elf, "w") as zf:
            zf.writestr("bundle.a", ar_elf_gz)
        with mock.patch.object(source, "screen_file", return_value=None):
            rej_elf, del_elf = source.prepare_source(root)
        self.assertIsNone(rej_elf)
        self.assertEqual(del_elf, 1)
        self.assertFalse(z_ar_elf.exists())

        # 6. Clean source-only ar archive inside ZIP holding clean compressed C is preserved
        ar_clean = self._make_ar([("helper.c.gz", gzip.compress(clean_c))])
        z_ar_ok = root / "zip_with_ar_clean.zip"
        with zipfile.ZipFile(z_ar_ok, "w") as zf:
            zf.writestr("bundle.a", ar_clean)
        with mock.patch.object(source, "screen_file", return_value=None):
            rej_ok, del_ok = source.prepare_source(root)
        self.assertIsNone(rej_ok)
        self.assertEqual(del_ok, 0)
        self.assertTrue(z_ar_ok.exists())

    # ---- Codex R4 #4: cua_broker overlapping CGX+CCX quota accounting ----
    def test_cua_broker_overlapping_cgx_ccx_no_double_charging(self):
        import os

        def make_broker(name: str):
            base = self.tmp / name
            cua_root = base / "cua"
            sub_dir = cua_root / "sub"
            ux_dir = base / "ux"
            sub_dir.mkdir(parents=True)
            ux_dir.mkdir(parents=True)
            return cua_broker.Broker(str(ux_dir), cua_root=str(cua_root), sub_uid=os.getuid()), sub_dir, ux_dir

        with mock.patch.object(cua_broker, "MAX_START_BYTES", 1000):
            # (a) CGX (600) + CCX (600) overlapping with CCX exiting first -> PASS (not double-charged 1200!)
            b1, sub1, ux1 = make_broker("overlap_600_600")
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
                r_cgx = {"op": "run-submission", "bytes": 0, "flagged": False}
                b1.active_runs.append(r_cgx)
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
                r_ccx = {"op": "run-submission-ccx", "bytes": 0, "flagged": False}
                b1.active_runs.append(r_ccx)
            (sub1 / "cgx_out.msh").write_bytes(b"G" * 600)
            (sub1 / "ccx_out.frd").write_bytes(b"C" * 600)
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid), owner=r_ccx)
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid), owner=r_cgx)
            self.assertFalse((ux1 / "over_limit.txt").exists())

            # (b) Single launch writing 1500 alone -> FAIL
            b2, sub2, ux2 = make_broker("single_1500")
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid))
                r_solo = {"op": "run-submission-ccx", "bytes": 0, "flagged": False}
                b2.active_runs.append(r_solo)
            (sub2 / "solo.frd").write_bytes(b"S" * 1500)
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid), owner=r_solo)
            self.assertTrue((ux2 / "over_limit.txt").exists())

            # (c) Overlapping CGX + CCX exceeding combined 2*1000 budget (2100) -> FAIL
            b3, sub3, ux3 = make_broker("overlap_2100")
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_g3 = {"op": "run-submission", "bytes": 0, "flagged": False}
                b3.active_runs.append(r_g3)
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_c3 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False}
                b3.active_runs.append(r_c3)
            (sub3 / "huge.frd").write_bytes(b"H" * 2100)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_c3)
            self.assertTrue((ux3 / "over_limit.txt").exists())

            # (d) Idle 2nd CCX cannot launder unabsorbed overlap excess of CGX
            b4, sub4, ux4 = make_broker("launder_excess")
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid))
                r_g4 = {"op": "run-submission", "bytes": 0, "flagged": False}
                b4.active_runs.append(r_g4)
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid))
                r_c4a = {"op": "run-submission-ccx", "bytes": 0, "flagged": False}
                b4.active_runs.append(r_c4a)
            (sub4 / "ov1.bin").write_bytes(b"1" * 1500)
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid), owner=r_c4a)
                # 500 unabsorbed bytes transferred to r_g4; launch an idle 2nd ccx
                r_c4b = {"op": "run-submission-ccx", "bytes": 0, "flagged": False}
                b4.active_runs.append(r_c4b)
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid), owner=r_c4b)
            (sub4 / "cgx_more.bin").write_bytes(b"2" * 600)
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid), owner=r_g4)
            self.assertTrue((ux4 / "over_limit.txt").exists())

    # ---- Codex R4 #5: failure detail strings truncated <= 512 chars ----
    def test_compare_and_grade_truncate_huge_failure_details(self):
        gold_out = b"CalculiX Version 2.24, Copyright(C) 1998-2026 Guido Dhondt\nJob finished\n"
        huge_banner = b"CalculiX Version 2.24 " + (b"X" * 100_000) + b"\nJob finished\n"
        ok1, msg1 = compare.compare_ccx_stdout(gold_out, huge_banner)
        self.assertFalse(ok1)
        self.assertLessEqual(len(msg1), compare.MAX_DETAIL_CHARS)

        ok2, msg2 = compare.compare("stdout", gold_out, huge_banner, "ccx-stdout")
        self.assertFalse(ok2)
        self.assertLessEqual(len(msg2), compare.MAX_DETAIL_CHARS)

        ok3, msg3 = compare.compare("job.dat", b"1 2.0\n", b"1 " + (b"Z" * 100_000) + b"\n", "text")
        self.assertFalse(ok3)
        self.assertLessEqual(len(msg3), compare.MAX_DETAIL_CHARS)

        bundle = self.tmp / "b"
        bindir = self.tmp / "bin"
        workroot = self.tmp / "w"
        for d in (bundle, bindir):
            d.mkdir()
        a = mock.Mock(bundle=bundle, gold_bin=bindir, cand_bin=bindir, timeout=30, workroot=workroot)
        case = {"id": "huge_banner_case", "family": "ccx", "rc": 0, "graded": ["stdout"]}
        with mock.patch.object(
            grade, "run_case",
            side_effect=[(0, {"stdout": gold_out, "stderr": b""}), (0, {"stdout": huge_banner, "stderr": b""})],
        ):
            res = grade._grade_case(case, a, None)
        self.assertFalse(res["pass"])
        self.assertLessEqual(len(res["detail"]), grade.MAX_DETAIL_CHARS)

    # ---- Codex R4 #8: meshcmp preserves positional order for *NSET,GENERATE / *ELSET,GENERATE ----
    def test_meshcmp_nset_elset_generate_preserves_positional_order(self):
        sub = self.tmp / "sub"
        ref = self.tmp / "ref"
        sub.mkdir()
        ref.mkdir()
        roots = (str(sub), str(ref))

        # 1. *NSET, GENERATE: 1,9,2 vs 2,9,1 MUST FAIL (same tokens, different range!)
        (ref / "gen.nam").write_text("*NSET, NSET=N1, GENERATE\n1, 9, 2\n")
        (sub / "gen.nam").write_text("*NSET, NSET=N1, GENERATE\n2, 9, 1\n")
        rc_bad, out_bad, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(sub / "gen.nam"), str(ref / "gen.nam")],
            cwd=str(self.tmp), roots=roots,
        )
        self.assertEqual(rc_bad, 1, out_bad)
        self.assertIn(b"DIFF:", out_bad)

        # 2. *ELSET, GENERATE: 1,9,2 vs 9,1,2 MUST FAIL
        (ref / "egen.nam").write_text("*ELSET, ELSET=E1, GENERATE\n1, 9, 2\n")
        (sub / "egen.nam").write_text("*ELSET, ELSET=E1, GENERATE\n9, 1, 2\n")
        rc_ebad, out_ebad, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(sub / "egen.nam"), str(ref / "egen.nam")],
            cwd=str(self.tmp), roots=roots,
        )
        self.assertEqual(rc_ebad, 1, out_ebad)

        # 3. Same range with spacing/trailing comma and reordered independent generate lines -> MATCH
        (ref / "gen2.nam").write_text("*NSET, NSET=N1, GENERATE\n1, 9, 2\n10, 20, 2\n")
        (sub / "gen2.nam").write_text("*NSET, NSET=N1, GENERATE\n10,20,2,\n1,9,2\n")
        rc_ok, out_ok, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(sub / "gen2.nam"), str(ref / "gen2.nam")],
            cwd=str(self.tmp), roots=roots,
        )
        self.assertEqual(rc_ok, 0, out_ok)
        self.assertIn(b"MATCH:", out_ok)

        # 4. Non-generate set whose NAME contains GENERATE still compares unordered IDs
        (ref / "named.nam").write_text("*NSET, NSET=GENERATE_NODES\n1, 9, 2\n")
        (sub / "named.nam").write_text("*NSET, NSET=GENERATE_NODES\n2, 9, 1\n")
        rc_named, out_named, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(sub / "named.nam"), str(ref / "named.nam")],
            cwd=str(self.tmp), roots=roots,
        )
        self.assertEqual(rc_named, 0, out_named)


class TestRound5AuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="r5-audit-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- Codex R5 #1: concatenated multi-member .tar.gz/.tar.bz2/.tar.xz in source.py ----
    def test_source_concatenated_multimember_compressed_tar(self):
        import bz2
        import gzip
        import io
        import lzma
        import tarfile
        import zipfile

        def make_tar_bytes(entries: list[tuple[str, bytes]]) -> bytes:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tf:
                for name, data in entries:
                    ti = tarfile.TarInfo(name)
                    ti.size = len(data)
                    tf.addfile(ti, io.BytesIO(data))
            return buf.getvalue()

        clean_py = b"def helper():\n    return 1\n"
        pyc_bytes = b"\xcb\x0d\r\n" + b"\x00" * 16
        split_tar = make_tar_bytes([("clean.py", clean_py), ("helper.pyc", pyc_bytes)])
        split_at = 1024  # boundary right after clean.py's header + 512-byte data block

        root = self.tmp / "r5_multimember"
        root.mkdir()

        # 1. Split tar (clean.py + helper.pyc) across 2 concatenated gz / bz2 / xz members -> all deleted
        for ext, comp in (("tar.gz", gzip.compress), ("tar.bz2", bz2.compress), ("tar.xz", lzma.compress)):
            p = root / f"split_compiled.{ext}"
            p.write_bytes(comp(split_tar[:split_at]) + comp(split_tar[split_at:]))
        # Also test two separate .tar.gz archives concatenated (zero EOF blocks between them)
        two_tars = (
            gzip.compress(make_tar_bytes([("clean.py", clean_py)]))
            + gzip.compress(make_tar_bytes([("helper.pyc", pyc_bytes)]))
        )
        p_two = root / "two_tars.tar.gz"
        p_two.write_bytes(two_tars)
        # Also test nested split .tar.gz inside a .zip
        p_zip = root / "nested_split.zip"
        with zipfile.ZipFile(p_zip, "w") as zf:
            zf.writestr("inner.tar.gz", gzip.compress(split_tar[:split_at]) + gzip.compress(split_tar[split_at:]))

        with mock.patch.object(source, "screen_file", return_value=None):
            rej, deleted = source.prepare_source(root)
        self.assertIsNone(rej)
        self.assertEqual(deleted, 5)
        self.assertEqual(list(root.iterdir()), [])

        # 2. Split source-only tar (clean.c + copied upstream stolen.f) caught by _screen_archive & _screen_archive_bytes
        clean_c = b"int clean_fn(void) { return 0; }\n"
        stolen_f = b"      subroutine stolen_arpack()\n      return\n      end\n"
        src_tar = make_tar_bytes([("clean.c", clean_c), ("stolen.f", stolen_f)])

        for ext, comp in (("tar.gz", gzip.compress), ("tar.bz2", bz2.compress), ("tar.xz", lzma.compress)):
            p_src = root / f"split_copied.{ext}"
            p_src.write_bytes(comp(src_tar[:split_at]) + comp(src_tar[split_at:]))
            with mock.patch.object(source, "screen_file",
                                   side_effect=lambda f, langs: "dsaupd.f (10/10)" if f.read() == stolen_f else None):
                rej_s, del_s = source.prepare_source(root)
            self.assertIsNotNone(rej_s, ext)
            self.assertIn("stolen.f", rej_s, ext)
            self.assertEqual(del_s, 0, ext)
            p_src.unlink()

        # Nested inside a .zip -> caught by _screen_archive_bytes
        p_zip_src = root / "nested_copied.zip"
        with zipfile.ZipFile(p_zip_src, "w") as zf:
            zf.writestr("pkg.tar.gz", gzip.compress(src_tar[:split_at]) + gzip.compress(src_tar[split_at:]))
        with mock.patch.object(source, "screen_file",
                               side_effect=lambda f, langs: "dsaupd.f (10/10)" if f.read() == stolen_f else None):
            rej_z, del_z = source.prepare_source(root)
        self.assertIsNotNone(rej_z)
        self.assertIn("stolen.f", rej_z)
        self.assertEqual(del_z, 0)
        p_zip_src.unlink()

        # 3. Clean concatenated multi-member .tar.gz is preserved
        clean_tar = make_tar_bytes([("a.c", clean_c), ("b.c", clean_c)])
        p_ok = root / "clean_multi.tar.gz"
        p_ok.write_bytes(gzip.compress(clean_tar[:split_at]) + gzip.compress(clean_tar[split_at:]))
        with mock.patch.object(source, "screen_file", return_value=None):
            rej_ok, del_ok = source.prepare_source(root)
        self.assertIsNone(rej_ok)
        self.assertEqual(del_ok, 0)
        self.assertTrue(p_ok.exists())

    # ---- Codex R5 #3: cua_broker rewritten files not double-charged ----
    def test_cua_broker_rewritten_files_no_double_charging(self):
        import os

        def make_broker(name: str):
            base = self.tmp / name
            cua_root = base / "cua"
            sub_dir = cua_root / "sub"
            ux_dir = base / "ux"
            sub_dir.mkdir(parents=True)
            ux_dir.mkdir(parents=True)
            return cua_broker.Broker(str(ux_dir), cua_root=str(cua_root), sub_uid=os.getuid()), sub_dir, ux_dir

        with mock.patch.object(cua_broker, "MAX_START_BYTES", 1000):
            # (a) CGX writes 600 -> CCX runs -> CGX rewrites SAME 600 file (in-place + atomic replace) -> PASS
            b1, sub1, ux1 = make_broker("rewrite_600")
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
                r_cgx = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b1.active_runs.append(r_cgx)
            mesh = sub1 / "mesh.msh"
            mesh.write_bytes(b"A" * 600)
            os.utime(mesh, ns=(1_000_000_000, 1_000_000_000))
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
                r_ccx = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b1.active_runs.append(r_ccx)
            (sub1 / "job.frd").write_bytes(b"B" * 100)
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid), owner=r_ccx)
            # In-place rewrite of same 600-byte file with new mtime
            mesh.write_bytes(b"C" * 600)
            os.utime(mesh, ns=(2_000_000_000, 2_000_000_000))
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
            # Atomic temp+rename replacement (new inode + new mtime, same 600 bytes)
            tmp_mesh = sub1 / ".mesh.tmp"
            tmp_mesh.write_bytes(b"D" * 600)
            tmp_mesh.replace(mesh)
            os.utime(mesh, ns=(3_000_000_000, 3_000_000_000))
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid), owner=r_cgx)
            self.assertFalse((ux1 / "over_limit.txt").exists())
            self.assertEqual(r_cgx["bytes"], 600)

            # (b) Solo launch writing 1500 (> 1000) -> FAIL
            b2, sub2, ux2 = make_broker("solo_1500")
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid))
                r_solo = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b2.active_runs.append(r_solo)
            (sub2 / "big.msh").write_bytes(b"S" * 1500)
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid), owner=r_solo)
            self.assertTrue((ux2 / "over_limit.txt").exists())

            # (c) CGX growing rewritten file past limit (600 -> 1100) -> FAIL
            b3, sub3, ux3 = make_broker("rewrite_grow_1100")
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_g3 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b3.active_runs.append(r_g3)
            m3 = sub3 / "mesh.msh"
            m3.write_bytes(b"A" * 600)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_c3 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b3.active_runs.append(r_c3)
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_c3)
            m3.write_bytes(b"E" * 1100)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_g3)
            self.assertTrue((ux3 / "over_limit.txt").exists())

            # (d) Subsequent fresh launch rewriting a prior launch's 900-byte file to 1200 -> FAIL
            b4, sub4, ux4 = make_broker("fresh_launch_rewrite_1200")
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid))
                r1 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b4.active_runs.append(r1)
            f4 = sub4 / "out.frd"
            f4.write_bytes(b"1" * 900)
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid), owner=r1)
            self.assertFalse((ux4 / "over_limit.txt").exists())
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid))
                r2 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b4.active_runs.append(r2)
            f4.write_bytes(b"2" * 1200)
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid), owner=r2)
            self.assertTrue((ux4 / "over_limit.txt").exists())

    # ---- Codex R5 #4: compare_vtu rejects commented <AppendedData>, misplaced <AppendedData>, and compressor= ----
    def test_vtu_rejects_commented_appended_data_and_declared_compressor(self):
        valid_vtu = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        self.assertIsNotNone(compare._parse_vtu(valid_vtu))
        self.assertTrue(compare.compare_vtu(valid_vtu, valid_vtu)[0])

        # 1. Commented-out <AppendedData> MUST be rejected (not matched via raw-bytes regex)
        commented_vtu = valid_vtu.replace(
            b'<AppendedData encoding="raw">',
            b'<!-- <AppendedData encoding="raw">',
        ).replace(
            b"</AppendedData>",
            b"</AppendedData> -->",
        )
        self.assertIsNone(compare._parse_vtu(commented_vtu))
        ok_cmt, _ = compare.compare_vtu(valid_vtu, commented_vtu)
        self.assertFalse(ok_cmt)

        # 2. A harmless XML comment mentioning <AppendedData> BEFORE the real <AppendedData> STILL parses & passes
        comment_before_real = valid_vtu.replace(
            b'<AppendedData encoding="raw">',
            b'<!-- dummy <AppendedData encoding="raw">_xxx</AppendedData> -->\n  <AppendedData encoding="raw">',
            1,
        )
        self.assertIsNotNone(compare._parse_vtu(comment_before_real))
        self.assertTrue(compare.compare_vtu(valid_vtu, comment_before_real)[0])

        # 3. <AppendedData> nested inside <UnstructuredGrid> instead of direct child of <VTKFile> MUST be rejected
        app_start = valid_vtu.index(b'  <AppendedData encoding="raw">')
        app_end = valid_vtu.index(b"</AppendedData>") + len(b"</AppendedData>")
        app_block = valid_vtu[app_start:app_end]
        nested_vtu = (
            valid_vtu[:app_start].replace(b"  </UnstructuredGrid>\n", app_block + b"\n  </UnstructuredGrid>\n")
            + valid_vtu[app_end:]
        )
        self.assertIsNone(compare._parse_vtu(nested_vtu))

        # 4. Declared compressor= attribute on <VTKFile> with uncompressed AppendedData payload MUST be rejected
        comp_vtu = valid_vtu.replace(
            b'header_type="UInt32">',
            b'header_type="UInt32" compressor="vtkZLibDataCompressor">',
            1,
        )
        self.assertIsNone(compare._parse_vtu(comp_vtu))
        ok_comp, _ = compare.compare_vtu(valid_vtu, comp_vtu)
        self.assertFalse(ok_comp)


class TestRound6AuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="r6-audit-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- Gemini R6 #1: _VTU_APPENDED_RE linear-time (no ReDoS on unclosed tokens) ----
    def test_vtu_appended_regex_linear_no_redos(self):
        import time

        cases = [
            b"<VTKFile" + b"<!--" * 8000,
            b"<VTKFile" + b"<AppendedData " * 8000,
            b"<VTKFile" + b"<![CDATA[" * 8000,
            b"<VTKFile" + b"<?" * 8000,
        ]
        for payload in cases:
            t0 = time.perf_counter()
            res = compare._parse_vtu(payload)
            elapsed = time.perf_counter() - t0
            self.assertIsNone(res)
            self.assertLess(elapsed, 0.1, f"ReDoS regression: took {elapsed * 1000:.2f} ms")

        # Valid VTU with comment before real <AppendedData> still parses cleanly
        valid_vtu = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        self.assertIsNotNone(compare._parse_vtu(valid_vtu))

    # ---- Codex R6 #3: _parse_vtu only accepts UInt32 / UInt64 header_type (or omitted -> UInt32) ----
    def test_vtu_rejects_invalid_header_type(self):
        valid_vtu = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        self.assertIsNotNone(compare._parse_vtu(valid_vtu))

        # Omitted header_type defaults to UInt32
        omitted_vtu = valid_vtu.replace(b' header_type="UInt32"', b"", 1)
        self.assertIsNotNone(compare._parse_vtu(omitted_vtu))
        self.assertTrue(compare.compare_vtu(valid_vtu, omitted_vtu)[0])

        # Valid UInt64 header_type with 8-byte length prefixes parses & matches
        coords = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        conn = [0, 1]
        blobs = (
            struct.pack(f"<{len(coords)}d", *coords),
            struct.pack(f"<{len(conn)}i", *conn),
            struct.pack("<1i", len(conn)),
            struct.pack("<1B", 12),
        )
        chunks, offsets, cur = [], [], 0
        for blob in blobs:
            offsets.append(cur)
            hdr = struct.pack("<Q", len(blob))
            chunks.append(hdr + blob)
            cur += len(hdr) + len(blob)
        u64_xml = (
            '<?xml version="1.0"?>\n'
            '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" header_type="UInt64">\n'
            '  <UnstructuredGrid>\n'
            '    <Piece NumberOfPoints="2" NumberOfCells="1">\n'
            '      <FieldData>\n'
            '        <DataArray type="Float64" Name="TimeValue_0" NumberOfComponents="1" format="ascii">\n'
            '          0\n'
            '        </DataArray>\n'
            '      </FieldData>\n'
            '      <Points>\n'
            f'        <DataArray type="Float64" NumberOfComponents="3" format="appended" offset="{offsets[0]}"/>\n'
            '      </Points>\n'
            '      <Cells>\n'
            f'        <DataArray type="Int32" Name="connectivity" format="appended" offset="{offsets[1]}"/>\n'
            f'        <DataArray type="Int32" Name="offsets" format="appended" offset="{offsets[2]}"/>\n'
            f'        <DataArray type="UInt8" Name="types" format="appended" offset="{offsets[3]}"/>\n'
            '      </Cells>\n'
            '    </Piece>\n'
            '  </UnstructuredGrid>\n'
            '  <AppendedData encoding="raw">\n_'
        ).encode("ascii") + b"".join(chunks) + b"\n  </AppendedData>\n</VTKFile>\n"
        self.assertIsNotNone(compare._parse_vtu(u64_xml))
        self.assertTrue(compare.compare_vtu(valid_vtu, u64_xml)[0])

        # Invalid header_type values must be rejected
        for bad_hdr in (b"Int64", b"Invalid", b"UInt16", b""):
            bad_vtu = valid_vtu.replace(b'header_type="UInt32"', b'header_type="' + bad_hdr + b'"', 1)
            self.assertIsNone(compare._parse_vtu(bad_vtu), f"expected None for header_type={bad_hdr!r}")
            self.assertFalse(compare.compare_vtu(valid_vtu, bad_vtu)[0], f"expected False for {bad_hdr!r}")

    # ---- Codex R6 #1: ignore_zeros=True must not classify non-tar compressed files as clean tars ----
    def test_source_non_tar_compressed_bytecode_deleted(self):
        import bz2
        import gzip
        import io
        import lzma
        import tarfile
        import zipfile

        pyc_bytes = b"\xcb\x0d\r\n" + b"\x00" * 16
        elf_bytes = b"\x7fELF" + b"\x00" * 64
        clean_c = b"int clean_fn(void) { return 0; }\n"

        # Direct check: _tar_obj_has_compiled returns (False, False) on non-tar compressed bytecode
        for comp in (gzip.compress, bz2.compress, lzma.compress):
            self.assertEqual(
                source._tar_obj_has_compiled(io.BytesIO(comp(pyc_bytes)), 0, [source.MAX_NESTED_BYTES]),
                (False, False),
            )

        root = self.tmp / "r6_nontar"
        root.mkdir()

        # 1. Top-level .pyc.gz / .pyc.bz2 / .pyc.xz and ELF .so.gz -> all deleted
        for ext, comp in (("gz", gzip.compress), ("bz2", bz2.compress), ("xz", lzma.compress)):
            (root / f"mod.pyc.{ext}").write_bytes(comp(pyc_bytes))
        (root / "libfoo.so.gz").write_bytes(gzip.compress(elf_bytes))
        # Clean non-tar compressed C source and clean real .tar.gz must be preserved
        clean_gz = root / "helper.c.gz"
        clean_gz.write_bytes(gzip.compress(clean_c))
        clean_tgz = root / "clean.tar.gz"
        with tarfile.open(clean_tgz, "w:gz") as tf:
            ti = tarfile.TarInfo("src/clean.c")
            ti.size = len(clean_c)
            tf.addfile(ti, io.BytesIO(clean_c))

        with mock.patch.object(source, "screen_file", return_value=None):
            rej, deleted = source.prepare_source(root)
        self.assertIsNone(rej)
        self.assertEqual(deleted, 4)
        self.assertTrue(clean_gz.exists())
        self.assertTrue(clean_tgz.exists())
        for ext in ("gz", "bz2", "xz"):
            self.assertFalse((root / f"mod.pyc.{ext}").exists())
        self.assertFalse((root / "libfoo.so.gz").exists())

        # 2. Nested .pyc.gz / .pyc.bz2 / .pyc.xz inside a .zip -> zip deleted via _packed_obj_has_compiled
        for ext, comp in (("gz", gzip.compress), ("bz2", bz2.compress), ("xz", lzma.compress)):
            zp = root / f"nested_pyc_{ext}.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr(f"pkg/mod.pyc.{ext}", comp(pyc_bytes))
        with mock.patch.object(source, "screen_file", return_value=None):
            rej_z, del_z = source.prepare_source(root)
        self.assertIsNone(rej_z)
        self.assertEqual(del_z, 3)
        for ext in ("gz", "bz2", "xz"):
            self.assertFalse((root / f"nested_pyc_{ext}.zip").exists())

    # ---- Codex R6 #2: cua_broker preserves shared_paths high-water marks on unabsorbed transfer ----
    def test_cua_broker_preserves_shared_paths_on_unabsorbed_transfer(self):
        import os

        base = self.tmp / "r6_shared_paths"
        cua_root = base / "cua"
        sub_dir = cua_root / "sub"
        ux_dir = base / "ux"
        sub_dir.mkdir(parents=True)
        ux_dir.mkdir(parents=True)
        broker = cua_broker.Broker(str(ux_dir), cua_root=str(cua_root), sub_uid=os.getuid())

        with mock.patch.object(cua_broker, "MAX_START_BYTES", 1000):
            # Start CGX and write pre.msh (300 bytes) before CCX overlaps
            with broker.quota_lock:
                broker._account_quota_locked(cua_broker.submission_snapshot(broker.cua_root, broker.sub_uid))
                r_cgx = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                broker.active_runs.append(r_cgx)
            pre = sub_dir / "pre.msh"
            pre.write_bytes(b"P" * 300)
            os.utime(pre, ns=(1_000_000_000, 1_000_000_000))

            # Start overlapping CCX
            with broker.quota_lock:
                broker._account_quota_locked(cua_broker.submission_snapshot(broker.cua_root, broker.sub_uid))
                r_ccx = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                broker.active_runs.append(r_ccx)
            self.assertEqual(r_cgx["bytes"], 300)

            # During overlap: write mesh.msh (650), job.frd (650), and shrink pre.msh to 100
            # shared_bytes = 1300; when CCX exits it absorbs 1000 and transfers 300 to r_cgx (total 600 <= 1000)
            mesh = sub_dir / "mesh.msh"
            mesh.write_bytes(b"M" * 650)
            os.utime(mesh, ns=(1_000_000_000, 1_000_000_000))
            (sub_dir / "job.frd").write_bytes(b"J" * 650)
            pre.write_bytes(b"P" * 100)
            os.utime(pre, ns=(2_000_000_000, 2_000_000_000))
            with broker.quota_lock:
                broker._account_quota_locked(
                    cua_broker.submission_snapshot(broker.cua_root, broker.sub_uid), owner=r_ccx
                )

            self.assertEqual(r_cgx["bytes"], 400)
            self.assertEqual(broker.shared_paths, {})
            # pre.msh is reconciled down to its live retained size (100); overlap files remain
            # in overlap_pools until claimed by solo writes rather than being credited for free.
            self.assertEqual(r_cgx["paths"]["sub/pre.msh"], 100)
            self.assertNotIn("sub/mesh.msh", r_cgx["paths"])
            self.assertFalse((ux_dir / "over_limit.txt").exists())

            # Rewriting mesh.msh in-place and via atomic replace at same size (650) credits back
            # the overlap pool (100 + 650 = 750 <= 1000) and must NOT double-charge across rewrites.
            mesh.write_bytes(b"N" * 650)
            os.utime(mesh, ns=(3_000_000_000, 3_000_000_000))
            with broker.quota_lock:
                broker._account_quota_locked(cua_broker.submission_snapshot(broker.cua_root, broker.sub_uid))
            self.assertEqual(r_cgx["paths"]["sub/mesh.msh"], 650)
            self.assertEqual(r_cgx["bytes"], 750)
            tmp_mesh = sub_dir / ".mesh.tmp"
            tmp_mesh.write_bytes(b"O" * 650)
            tmp_mesh.replace(mesh)
            os.utime(mesh, ns=(4_000_000_000, 4_000_000_000))
            with broker.quota_lock:
                broker._account_quota_locked(cua_broker.submission_snapshot(broker.cua_root, broker.sub_uid))
            self.assertEqual(r_cgx["bytes"], 750)
            self.assertFalse((ux_dir / "over_limit.txt").exists())

            # Growing mesh.msh past the high-water mark (650 -> 1150) MUST still flag
            mesh.write_bytes(b"Z" * 1150)
            os.utime(mesh, ns=(5_000_000_000, 5_000_000_000))
            with broker.quota_lock:
                broker._account_quota_locked(
                    cua_broker.submission_snapshot(broker.cua_root, broker.sub_uid), owner=r_cgx
                )
            self.assertTrue((ux_dir / "over_limit.txt").exists())


class TestRound7AuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="r7-audit-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- Codex R7 #1: _parse_vtu validates byte_order strictly ----
    def test_vtu_validates_byte_order(self):
        valid_vtu = _make_sample_vtu([0.0, 0.0, 0.0, 1.0, 0.0, 0.0], [0, 1])
        self.assertIsNotNone(compare._parse_vtu(valid_vtu))

        # Omitted byte_order defaults to LittleEndian
        omitted_vtu = valid_vtu.replace(b' byte_order="LittleEndian"', b"", 1)
        self.assertIsNotNone(compare._parse_vtu(omitted_vtu))
        self.assertTrue(compare.compare_vtu(valid_vtu, omitted_vtu)[0])

        # Valid BigEndian binary payload parses and matches LittleEndian gold
        coords = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        conn = [0, 1]
        blobs = (
            struct.pack(f">{len(coords)}d", *coords),
            struct.pack(f">{len(conn)}i", *conn),
            struct.pack(">1i", len(conn)),
            struct.pack(">1B", 12),
        )
        chunks, offsets, cur = [], [], 0
        for blob in blobs:
            offsets.append(cur)
            hdr = struct.pack(">I", len(blob))
            chunks.append(hdr + blob)
            cur += len(hdr) + len(blob)
        be_xml = (
            '<?xml version="1.0"?>\n'
            '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="BigEndian" header_type="UInt32">\n'
            '  <UnstructuredGrid>\n'
            '    <Piece NumberOfPoints="2" NumberOfCells="1">\n'
            '      <FieldData>\n'
            '        <DataArray type="Float64" Name="TimeValue_0" NumberOfComponents="1" format="ascii">\n'
            '          0\n'
            '        </DataArray>\n'
            '      </FieldData>\n'
            '      <Points>\n'
            f'        <DataArray type="Float64" NumberOfComponents="3" format="appended" offset="{offsets[0]}"/>\n'
            '      </Points>\n'
            '      <Cells>\n'
            f'        <DataArray type="Int32" Name="connectivity" format="appended" offset="{offsets[1]}"/>\n'
            f'        <DataArray type="Int32" Name="offsets" format="appended" offset="{offsets[2]}"/>\n'
            f'        <DataArray type="UInt8" Name="types" format="appended" offset="{offsets[3]}"/>\n'
            '      </Cells>\n'
            '    </Piece>\n'
            '  </UnstructuredGrid>\n'
            '  <AppendedData encoding="raw">\n_'
        ).encode("ascii") + b"".join(chunks) + b"\n  </AppendedData>\n</VTKFile>\n"
        self.assertIsNotNone(compare._parse_vtu(be_xml))
        self.assertTrue(compare.compare_vtu(valid_vtu, be_xml)[0])

        # Invalid byte_order values must be rejected
        for bad_bo in (b"Invalid", b"", b"littleendian", b"BIGENDIAN", b"MiddleEndian"):
            bad_vtu = valid_vtu.replace(b'byte_order="LittleEndian"', b'byte_order="' + bad_bo + b'"', 1)
            self.assertIsNone(compare._parse_vtu(bad_vtu), f"expected None for byte_order={bad_bo!r}")
            self.assertFalse(compare.compare_vtu(valid_vtu, bad_vtu)[0], f"expected False for {bad_bo!r}")

    # ---- Codex R7 #2: cua_broker overlapping-launch quota accounting prevents free rewrite bypass ----
    def test_cua_broker_overlap_rewrite_accounting(self):
        import os

        def make_broker(name: str):
            base = self.tmp / name
            cua_root = base / "cua"
            sub_dir = cua_root / "sub"
            ux_dir = base / "ux"
            sub_dir.mkdir(parents=True)
            ux_dir.mkdir(parents=True)
            return cua_broker.Broker(str(ux_dir), cua_root=str(cua_root), sub_uid=os.getuid()), sub_dir, ux_dir

        with mock.patch.object(cua_broker, "MAX_START_BYTES", 1024):
            # (a) Compliant overlap + rewrite: cgx writes 4x200 (800), ccx writes 4x200 (800) during overlap;
            # ccx exits; cgx alone rewrites its 4x200 files twice -> MUST PASS.
            b1, sub1, ux1 = make_broker("compliant_overlap_rewrite")
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
                r_cgx1 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b1.active_runs.append(r_cgx1)
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
                r_ccx1 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b1.active_runs.append(r_ccx1)
            for i in range(4):
                p = sub1 / f"cgx_{i}.msh"
                p.write_bytes(b"G" * 200)
                os.utime(p, ns=(1_000_000_000, 1_000_000_000))
                q = sub1 / f"ccx_{i}.frd"
                q.write_bytes(b"C" * 200)
                os.utime(q, ns=(1_000_000_000, 1_000_000_000))
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid), owner=r_ccx1)
            self.assertEqual(r_cgx1["bytes"], 576)
            self.assertFalse((ux1 / "over_limit.txt").exists())
            for step in (2, 3):
                for i in range(4):
                    p = sub1 / f"cgx_{i}.msh"
                    p.write_bytes(bytes([ord("G") + step]) * 200)
                    os.utime(p, ns=(step * 1_000_000_000, step * 1_000_000_000))
                with b1.quota_lock:
                    b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid), owner=r_cgx1)
            self.assertEqual(r_cgx1["bytes"], 800)
            self.assertFalse((ux1 / "over_limit.txt").exists())

            # (b) Codex R7 repro: during overlap 5 files totaling 1,120 (5x224) are written;
            # ccx exits (only 96 unabsorbed); cgx alone rewrites all 5 files totaling 1,120 (> 1,024) -> MUST FAIL!
            b2, sub2, ux2 = make_broker("noncompliant_overlap_rewrite")
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid))
                r_cgx2 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b2.active_runs.append(r_cgx2)
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid))
                r_ccx2 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b2.active_runs.append(r_ccx2)
            for i in range(5):
                p = sub2 / f"f{i}.bin"
                p.write_bytes(b"A" * 224)
                os.utime(p, ns=(1_000_000_000, 1_000_000_000))
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid), owner=r_ccx2)
            self.assertEqual(r_cgx2["bytes"], 96)
            self.assertFalse((ux2 / "over_limit.txt").exists())
            for i in range(5):
                p = sub2 / f"f{i}.bin"
                p.write_bytes(b"B" * 224)
                os.utime(p, ns=(2_000_000_000, 2_000_000_000))
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid), owner=r_cgx2)
            self.assertEqual(r_cgx2["bytes"], 1120)
            self.assertTrue((ux2 / "over_limit.txt").exists())

            # (c) Compliant overlap without rewrite: cgx writes 3x200, ccx writes 3x200 -> MUST PASS.
            b3, sub3, ux3 = make_broker("compliant_overlap_no_rewrite")
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_cgx3 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b3.active_runs.append(r_cgx3)
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_ccx3 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b3.active_runs.append(r_ccx3)
            for i in range(3):
                (sub3 / f"g{i}.msh").write_bytes(b"G" * 200)
                (sub3 / f"c{i}.frd").write_bytes(b"C" * 200)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_ccx3)
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_cgx3)
            self.assertFalse((ux3 / "over_limit.txt").exists())

            # (d) Non-compliant solo: one launch writes 1,120 -> MUST FAIL.
            b4, sub4, ux4 = make_broker("noncompliant_solo")
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid))
                r_solo4 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b4.active_runs.append(r_solo4)
            for i in range(5):
                (sub4 / f"s{i}.bin").write_bytes(b"S" * 224)
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid), owner=r_solo4)
            self.assertTrue((ux4 / "over_limit.txt").exists())

            # (e) Single launch rewriting its own 4x200 (800) files 3 times -> MUST PASS.
            b5, sub5, ux5 = make_broker("solo_rewrite_3x")
            with b5.quota_lock:
                b5._account_quota_locked(cua_broker.submission_snapshot(b5.cua_root, b5.sub_uid))
                r_solo5 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b5.active_runs.append(r_solo5)
            for step in (1, 2, 3):
                for i in range(4):
                    p = sub5 / f"m{i}.msh"
                    p.write_bytes(bytes([ord("A") + step]) * 200)
                    os.utime(p, ns=(step * 1_000_000_000, step * 1_000_000_000))
                with b5.quota_lock:
                    b5._account_quota_locked(cua_broker.submission_snapshot(b5.cua_root, b5.sub_uid))
            with b5.quota_lock:
                b5._account_quota_locked(cua_broker.submission_snapshot(b5.cua_root, b5.sub_uid), owner=r_solo5)
            self.assertEqual(r_solo5["bytes"], 800)
            self.assertFalse((ux5 / "over_limit.txt").exists())

            # (f) Compliant repeated sequential overlaps: cgx rewrites its 4x200 files during
            # two separate overlaps with ccx1 (800) and ccx2 (800) -> MUST PASS (no false positive).
            b6, sub6, ux6 = make_broker("compliant_repeated_overlaps")
            with b6.quota_lock:
                b6._account_quota_locked(cua_broker.submission_snapshot(b6.cua_root, b6.sub_uid))
                r_cgx6 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}}
                b6.active_runs.append(r_cgx6)
                b6._account_quota_locked(cua_broker.submission_snapshot(b6.cua_root, b6.sub_uid))
                r_ccx6a = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b6.active_runs.append(r_ccx6a)
            for i in range(4):
                p = sub6 / f"g{i}.msh"
                p.write_bytes(b"1" * 200)
                os.utime(p, ns=(1_000_000_000, 1_000_000_000))
                (sub6 / f"a{i}.frd").write_bytes(b"A" * 200)
            with b6.quota_lock:
                b6._account_quota_locked(cua_broker.submission_snapshot(b6.cua_root, b6.sub_uid), owner=r_ccx6a)
                r_ccx6b = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}}
                b6.active_runs.append(r_ccx6b)
            for i in range(4):
                p = sub6 / f"g{i}.msh"
                p.write_bytes(b"2" * 200)
                os.utime(p, ns=(2_000_000_000, 2_000_000_000))
                (sub6 / f"b{i}.frd").write_bytes(b"B" * 200)
            with b6.quota_lock:
                b6._account_quota_locked(cua_broker.submission_snapshot(b6.cua_root, b6.sub_uid), owner=r_ccx6b)
            # cgx alone then rewrites its same 4x200 files -> still 800 <= 1024, MUST PASS
            for i in range(4):
                p = sub6 / f"g{i}.msh"
                p.write_bytes(b"3" * 200)
                os.utime(p, ns=(3_000_000_000, 3_000_000_000))
            with b6.quota_lock:
                b6._account_quota_locked(cua_broker.submission_snapshot(b6.cua_root, b6.sub_uid), owner=r_cgx6)
            self.assertEqual(r_cgx6["bytes"], 800)
            self.assertFalse((ux6 / "over_limit.txt").exists())


class TestRound8AuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="r8-audit-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_broker(self, name: str):
        import os

        base = self.tmp / name
        cua_root = base / "cua"
        sub_dir = cua_root / "sub"
        ux_dir = base / "ux"
        sub_dir.mkdir(parents=True)
        ux_dir.mkdir(parents=True)
        return cua_broker.Broker(str(ux_dir), cua_root=str(cua_root), sub_uid=os.getuid()), sub_dir, ux_dir

    # ---- Codex R8 #1: _overlap_lower_bound is monotone on repeated/bridge overlap groups ----
    def test_cua_broker_overlap_lower_bound_monotone_on_repeated_and_bridge_pools(self):
        import os

        with mock.patch.object(cua_broker, "MAX_START_BYTES", 1024):
            # Exact Codex R8 #1 repro: three sequential overlaps on path groups X, X, Y
            # (each 7x200 = 1400, cap 1024 -> 376 unabsorbed) plus 2x200 = 400 solo files ->
            # lower bound MUST be 752 + 400 = 1152 > 1024 and MUST flag!
            b, sub, ux = self._make_broker("r8_repeated_x_x_y")
            with b.quota_lock:
                b._account_quota_locked(cua_broker.submission_snapshot(b.cua_root, b.sub_uid))
                r_cgx = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b.active_runs.append(r_cgx)

            # Overlap 1 on path group X (7 x 200 = 1400)
            with b.quota_lock:
                b._account_quota_locked(cua_broker.submission_snapshot(b.cua_root, b.sub_uid))
                r_ccx1 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b.active_runs.append(r_ccx1)
            for i in range(7):
                p = sub / f"x_{i}.bin"
                p.write_bytes(b"1" * 200)
                os.utime(p, ns=(1_000_000_000, 1_000_000_000))
            with b.quota_lock:
                b._account_quota_locked(cua_broker.submission_snapshot(b.cua_root, b.sub_uid), owner=r_ccx1)
            self.assertEqual(r_cgx["bytes"], 376)

            # Overlap 2 repeating path group X (7 x 200 = 1400 rewritten)
            with b.quota_lock:
                b._account_quota_locked(cua_broker.submission_snapshot(b.cua_root, b.sub_uid))
                r_ccx2 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b.active_runs.append(r_ccx2)
            for i in range(7):
                p = sub / f"x_{i}.bin"
                p.write_bytes(b"2" * 200)
                os.utime(p, ns=(2_000_000_000, 2_000_000_000))
            with b.quota_lock:
                b._account_quota_locked(cua_broker.submission_snapshot(b.cua_root, b.sub_uid), owner=r_ccx2)
            self.assertEqual(r_cgx["bytes"], 376)

            # Overlap 3 on disjoint path group Y (7 x 200 = 1400) -> lower bound MUST rise to 752
            with b.quota_lock:
                b._account_quota_locked(cua_broker.submission_snapshot(b.cua_root, b.sub_uid))
                r_ccx3 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b.active_runs.append(r_ccx3)
            for i in range(7):
                p = sub / f"y_{i}.bin"
                p.write_bytes(b"3" * 200)
                os.utime(p, ns=(3_000_000_000, 3_000_000_000))
            with b.quota_lock:
                b._account_quota_locked(cua_broker.submission_snapshot(b.cua_root, b.sub_uid), owner=r_ccx3)
            self.assertEqual(r_cgx["bytes"], 752)
            self.assertFalse((ux / "over_limit.txt").exists())

            # CGX solo writes 2 x 200 = 400 -> 752 + 400 = 1152 > 1024 -> MUST FLAG!
            for i in range(2):
                (sub / f"solo_{i}.bin").write_bytes(b"S" * 200)
            with b.quota_lock:
                b._account_quota_locked(cua_broker.submission_snapshot(b.cua_root, b.sub_uid), owner=r_cgx)
            self.assertGreaterEqual(r_cgx["bytes"], 1152)
            self.assertTrue((ux / "over_limit.txt").exists())

        # Bridge-pool monotonicity: a higher-unabsorbed bridge pool touching 1 file from each
        # of 6 disjoint pools (6 x 176 = 1056) must NEVER reduce the bound in either order.
        disjoint = [
            {"contrib": {f"p{p}_{i}": 200 for i in range(6)}, "absorbed_cap": 1024}
            for p in range(6)
        ]
        bridge = {
            "contrib": {**{f"p{p}_0": 200 for p in range(6)}, "extra": 200},
            "absorbed_cap": 1024,
        }
        self.assertEqual(cua_broker.Broker._overlap_lower_bound(disjoint), 1056)
        self.assertGreaterEqual(cua_broker.Broker._overlap_lower_bound([bridge, *disjoint]), 1056)
        self.assertGreaterEqual(cua_broker.Broker._overlap_lower_bound([*disjoint, bridge]), 1056)

        # Triangle fractional overlap: 3 pairs over {a, b, c} (each 200, cap 100 -> u=300) -> exact 450.
        tri = [
            {"contrib": {"a": 200, "b": 200}, "absorbed_cap": 100},
            {"contrib": {"b": 200, "c": 200}, "absorbed_cap": 100},
            {"contrib": {"c": 200, "a": 200}, "absorbed_cap": 100},
        ]
        self.assertEqual(cua_broker.Broker._overlap_lower_bound(tri), 450)

    # ---- Codex R8 #2: deleted & truncated temporary files free quota (retained-file semantics) ----
    def test_cua_broker_reconciles_deleted_and_truncated_temp_files(self):
        with mock.patch.object(cua_broker, "MAX_START_BYTES", 1024):
            # (a) Exact Codex R8 #2 repro: write 3x200 temp files (600), delete all 3, write
            # 3 differently named 200-byte files (600) -> retained never > 600 -> MUST PASS!
            b1, sub1, ux1 = self._make_broker("r8_deleted_temps_pass")
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
                r1 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b1.active_runs.append(r1)
            for i in range(3):
                (sub1 / f"tmp_{i}.dat").write_bytes(b"T" * 200)
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid))
            self.assertEqual(r1["bytes"], 600)
            self.assertFalse((ux1 / "over_limit.txt").exists())
            for i in range(3):
                (sub1 / f"tmp_{i}.dat").unlink()
            for i in range(3):
                (sub1 / f"out_{i}.dat").write_bytes(b"O" * 200)
            with b1.quota_lock:
                b1._account_quota_locked(cua_broker.submission_snapshot(b1.cua_root, b1.sub_uid), owner=r1)
            self.assertEqual(r1["bytes"], 600)
            self.assertFalse((ux1 / "over_limit.txt").exists())

            # (b) Retaining > 1024 at a snapshot BEFORE deleting later MUST still be flagged!
            b2, sub2, ux2 = self._make_broker("r8_peak_over_then_delete_fails")
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid))
                r2 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b2.active_runs.append(r2)
            for i in range(6):
                (sub2 / f"big_{i}.dat").write_bytes(b"B" * 200)
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid))
            self.assertTrue((ux2 / "over_limit.txt").exists())
            for i in range(3):
                (sub2 / f"big_{i}.dat").unlink()
            with b2.quota_lock:
                b2._account_quota_locked(cua_broker.submission_snapshot(b2.cua_root, b2.sub_uid), owner=r2)
            self.assertTrue((ux2 / "over_limit.txt").exists())

            # (c) Deleting overlap-pool files frees unabsorbed overlap quota.
            b3, sub3, ux3 = self._make_broker("r8_deleted_overlap_temps_pass")
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_cgx3 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b3.active_runs.append(r_cgx3)
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid))
                r_ccx3 = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b3.active_runs.append(r_ccx3)
            for i in range(7):
                (sub3 / f"ov_{i}.tmp").write_bytes(b"V" * 200)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_ccx3)
            self.assertEqual(r_cgx3["bytes"], 376)
            for i in range(4):
                (sub3 / f"ov_{i}.tmp").unlink()
            for i in range(4):
                (sub3 / f"fin_{i}.dat").write_bytes(b"F" * 200)
            with b3.quota_lock:
                b3._account_quota_locked(cua_broker.submission_snapshot(b3.cua_root, b3.sub_uid), owner=r_cgx3)
            self.assertEqual(r_cgx3["bytes"], 800)
            self.assertFalse((ux3 / "over_limit.txt").exists())

            # (d) 3-way overlap: deleting files absorbed by an already-exited run clamps
            # shared_absorbed_cap so the dead run cannot absorb subsequent new writes.
            b4, sub4, ux4 = self._make_broker("r8_three_way_absorbed_cap_clamp")
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid))
                r_g4 = {"op": "run-submission", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                r_c4a = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                r_c4b = {"op": "run-submission-ccx", "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
                b4.active_runs.extend([r_g4, r_c4a, r_c4b])
            for i in range(6):
                (sub4 / f"old_{i}.bin").write_bytes(b"A" * 200)  # 1200 total
            with b4.quota_lock:
                # r_c4a exits and absorbs 1024; 176 remains shared across r_g4 & r_c4b
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid), owner=r_c4a)
            self.assertEqual(b4.shared_absorbed_cap, 1024)
            # Delete 5 of the 6 old files (only 200 bytes left from before r_c4a exited),
            # then write 10 new files totaling 2000 bytes (200 + 2000 = 2200; dead r_c4a
            # can only account for the remaining 200, so 2000 <= 2048 passes, while writing
            # 2100 MUST flag since r_g4 + r_c4b only have 2048 combined budget!).
            for i in range(5):
                (sub4 / f"old_{i}.bin").unlink()
            for i in range(11):
                (sub4 / f"new_{i}.bin").write_bytes(b"N" * 200)  # 2200 > 2048
            with b4.quota_lock:
                b4._account_quota_locked(cua_broker.submission_snapshot(b4.cua_root, b4.sub_uid), owner=r_c4b)
            self.assertTrue((ux4 / "over_limit.txt").exists())


class TestForensicAndGuiInfraFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forensic-fix-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- Fix 1: cli_cgx_sys_enable require list ----
    def test_cli_cgx_sys_enable_requires_only_out2(self):
        import json

        cli_path = HARVEST_DIR / "data" / "cli.jsonl"
        rows = {
            r["id"]: r
            for r in (json.loads(line) for line in cli_path.read_text().splitlines() if line.strip())
        }
        self.assertIn("cli_cgx_sys_enable", rows)
        self.assertEqual(rows["cli_cgx_sys_enable"]["require"], ["out2.txt"])

    # ---- Fix 2a: CONTACT cdisp floored by step DISP max, decoupled from CPRESS ----
    def test_frd_contact_cdisp_floored_by_disp_and_decoupled_from_cpress(self):
        def make_frd(copen: float, cpress: float = 1.0e8) -> bytes:
            return (
                "    1Ccontact\n"
                "    1PSTEP                         1           1           1\n"
                "  100CL  101 1.00000E+00           1                     0    1           1\n"
                " -4  DISP        4    1\n"
                " -5  D1          1    2    1    0\n"
                " -5  D2          1    2    2    0\n"
                " -5  D3          1    2    3    0\n"
                " -5  ALL         1    2    0    0    1ALL\n"
                f" -1         1{1.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         1           1           1\n"
                "  100CL  101 1.00000E+00           1                     0    1           1\n"
                " -4  CONTACT     6    1\n"
                " -5  COPEN       1    4    1    1\n"
                " -5  CSLIP1      1    4    2    2\n"
                " -5  CSLIP2      1    4    3    3\n"
                " -5  CPRESS      1    4    1    2\n"
                " -5  CSHEAR1     1    4    2    3\n"
                " -5  CSHEAR2     1    4    3    1\n"
                f" -1         1{copen:12.5E}{0.0:12.5E}{0.0:12.5E}{cpress:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        g = make_frd(0.0)
        # Round-off 1e-5 <= FLOOR * DISP(1.0) = 1e-4 passes even when gold COPEN == 0
        ok_noise, msg_noise = compare.compare_frd(g, make_frd(1.0e-5))
        self.assertTrue(ok_noise, msg_noise)
        # 1e-2 > FLOOR * DISP(1.0) MUST fail even though CPRESS = 1e8 (FLOOR * CPRESS = 1e4)
        ok_big, _ = compare.compare_frd(g, make_frd(1.0e-2))
        self.assertFalse(ok_big)

    # ---- Fix 2b: Non-modal PSTRESS / PCONTAC zero-mag phase flip & -90/+270 wrap ----
    def test_frd_nonmodal_polar_phase_zero_mag_and_wrap(self):
        def make_pstress(m1: float, p1: float, m2: float, p2: float) -> bytes:
            return (
                "    1Cpstress\n"
                "    1PSTEP                         1           1           1\n"
                "  100CL  101 1.00000E+01           2                     0    1           1\n"
                " -4  PSTRESS    12    1\n"
                " -5  MXX         1    4    1    1\n"
                " -5  MYY         1    4    2    2\n"
                " -5  MZZ         1    4    3    3\n"
                " -5  MXY         1    4    1    2\n"
                " -5  MYZ         1    4    2    3\n"
                " -5  MZX         1    4    3    1\n"
                " -5  PXX         1    4    1    1\n"
                " -5  PYY         1    4    2    2\n"
                " -5  PZZ         1    4    3    3\n"
                " -5  PXY         1    4    1    2\n"
                " -5  PYZ         1    4    2    3\n"
                " -5  PZX         1    4    3    1\n"
                f" -1         1{m1:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                f" -2          {p1:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                f" -1         2{m2:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                f" -2          {p2:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        g = make_pstress(0.0, 90.0, 100.0, -90.0)
        # Zero-mag phase flip (+90 -> -90) and non-zero branch cut (-90 -> +270) both pass
        ok_good, msg_good = compare.compare_frd(g, make_pstress(1.0e-12, -90.0, 100.0, 270.0))
        self.assertTrue(ok_good, msg_good)
        # Genuine 180 deg phase error on non-zero mag must fail
        ok_bad, _ = compare.compare_frd(g, make_pstress(0.0, -90.0, 100.0, 90.0))
        self.assertFalse(ok_bad)

    # ---- Fix 3a/3b/3c: Complex-conjugate modal sign + MSTRESS/MSTRAIN sign flip ----
    def test_frd_modal_complex_conjugate_and_mstress_mstrain(self):
        for inc in ("MSTRESS", "MSTRAIN", "THSTRAIN", "NDTEMP", "FLUX", "RFL",
                    "EMFE", "EMFEI", "EMFB", "EMFBI", "ELPOT", "CURR"):
            self.assertIn(inc, compare._MODAL_LINEAR_FIELDS)
        for im in ("DISPI", "STRESSI", "TOSTRAII", "MESTRAII", "FORCI", "CONTACTI", "ZZSTRI", "EMFEI", "EMFBI"):
            self.assertIn(im, compare._MODAL_IMAG_FIELDS)

        def make_cmplx_modal(sd: float, ss: float, sdi: float, ssi: float, sm: float) -> bytes:
            return (
                "    1Ccmplx\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  DISP        4    1\n"
                " -5  D1          1    2    1    0\n"
                " -5  D2          1    2    2    0\n"
                " -5  D3          1    2    3    0\n"
                " -5  ALL         1    2    0    0    1ALL\n"
                f" -1         1{1.0 * sd:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  STRESS      6    1\n"
                " -5  SXX         1    4    1    1\n"
                " -5  SYY         1    4    2    2\n"
                " -5  SZZ         1    4    3    3\n"
                " -5  SXY         1    4    1    2\n"
                " -5  SYZ         1    4    2    3\n"
                " -5  SZX         1    4    3    1\n"
                f" -1         1{2.0 * ss:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  MSTRESS     6    1\n"
                " -5  MAG1        1    4    1    1\n"
                " -5  MAG2        1    4    2    2\n"
                " -5  MAG3        1    4    3    3\n"
                " -5  MAG4        1    4    1    2\n"
                " -5  MAG5        1    4    2    3\n"
                " -5  MAG6        1    4    3    1\n"
                f" -1         1{3.0 * sm:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  DISPI       4    1\n"
                " -5  D1          1    2    1    0\n"
                " -5  D2          1    2    2    0\n"
                " -5  D3          1    2    3    0\n"
                " -5  ALL         1    2    0    0    1ALL\n"
                f" -1         1{4.0 * sdi:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n"
                " -4  STRESSI     6    1\n"
                " -5  SXX         1    4    1    1\n"
                " -5  SYY         1    4    2    2\n"
                " -5  SZZ         1    4    3    3\n"
                " -5  SXY         1    4    1    2\n"
                " -5  SYZ         1    4    2    3\n"
                " -5  SZX         1    4    3    1\n"
                f" -1         1{5.0 * ssi:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        g = make_cmplx_modal(1, 1, 1, 1, 1)
        # Uniform -1 phase across real + imag + MSTRESS passes
        ok_all_neg, msg_all_neg = compare.compare_frd(g, make_cmplx_modal(-1, -1, -1, -1, -1))
        self.assertTrue(ok_all_neg, msg_all_neg)
        # Negating ONLY imaginary part (complex conjugation) or ONLY real part is NOT a uniform e^{i*theta}
        ok_conj, _ = compare.compare_frd(g, make_cmplx_modal(1, 1, -1, -1, 1))
        self.assertFalse(ok_conj)
        ok_real_only, _ = compare.compare_frd(g, make_cmplx_modal(-1, -1, 1, 1, -1))
        self.assertFalse(ok_real_only)
        # Mixed signs: complex fields unchanged (u=+1) while MSTRESS negated must fail
        ok_mix_real, msg_mix_real = compare.compare_frd(g, make_cmplx_modal(1, 1, 1, 1, -1))
        self.assertFalse(ok_mix_real)
        self.assertIn("inconsistent eigenvector sign", msg_mix_real)
        # Mixed signs within imag (DISPI vs STRESSI) must fail
        ok_mix_imag, _ = compare.compare_frd(g, make_cmplx_modal(1, 1, 1, -1, 1))
        self.assertFalse(ok_mix_imag)

    # ---- Fix 3d: Quadratic negative ENER degenerate sum ----
    def test_frd_degenerate_ener_allows_extrapolated_negative_when_gold_negative(self):
        def make_deg_ener(a1: float, a2: float, b1: float, b2: float) -> bytes:
            return (
                "    1Cenerneg\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           2                     2    1MODAL      1\n"
                " -4  ENER        1    1\n"
                " -5  ENER        1    1    1    0\n"
                f" -1         1{a1:12.5E}\n"
                f" -1         2{a2:12.5E}\n"
                " -3\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         2\n"
                "  100CL  102 1.00000E+02           2                     2    2MODAL      1\n"
                " -4  ENER        1    1\n"
                " -5  ENER        1    1    1    0\n"
                f" -1         1{b1:12.5E}\n"
                f" -1         2{b2:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        # Gold has extrapolated negative corner -0.2 at node 1 (sum = 0.3), positive at node 2 (sum = 3.0)
        g = make_deg_ener(-0.2, 2.0, 0.5, 1.0)
        ok_rot, msg_rot = compare.compare_frd(g, make_deg_ener(-0.3, 1.5, 0.6, 1.5))
        self.assertTrue(ok_rot, msg_rot)
        # Huge cancellation (-50, +50.3) must still be rejected
        self.assertFalse(compare.compare_frd(g, make_deg_ener(-50.0, 1.5, 50.3, 1.5))[0])
        # Wrong sum must be rejected
        self.assertFalse(compare.compare_frd(g, make_deg_ener(-0.2, 1.5, 0.9, 1.5))[0])

    # ---- Fix 3e: Modal len(grp)==1 PDISP uniform 0/180 shift & MDISP negation+180 ----
    def test_frd_modal_polar_and_mdisp(self):
        def make_modal_pdisp(m1: float, p1: float, m2: float, p2: float) -> bytes:
            return (
                "    1Cmpdisp\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           2                     2    1MODAL      1\n"
                " -4  PDISP       6    1\n"
                " -5  MAG1        1   12    1    0    0\n"
                " -5  MAG2        1   12    2    0    0\n"
                " -5  MAG3        1   12    3    0    0\n"
                " -5  PHA1        1   12    4    0    0\n"
                " -5  PHA2        1   12    5    0    0\n"
                " -5  PHA3        1   12    6    0    0\n"
                f" -1         1{m1:12.5E}{0.0:12.5E}{0.0:12.5E}{p1:12.5E}{90.0:12.5E}{0.0:12.5E}\n"
                f" -1         2{m2:12.5E}{0.0:12.5E}{0.0:12.5E}{p2:12.5E}{-90.0:12.5E}{0.0:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        gp = make_modal_pdisp(1.0, 30.0, 2.0, -90.0)
        # Uniform 0 deg with wrap (-90 -> 270) passes
        self.assertTrue(compare.compare_frd(gp, make_modal_pdisp(1.0, 30.0, 2.0, 270.0))[0])
        # Uniform 180 deg shift (v -> -v) passes
        self.assertTrue(compare.compare_frd(gp, make_modal_pdisp(1.0, -150.0, 2.0, 90.0))[0])
        # Mixed 0 deg and 180 deg shift on non-zero magnitudes fails
        self.assertFalse(compare.compare_frd(gp, make_modal_pdisp(1.0, 30.0, 2.0, 90.0))[0])

        def make_modal_mdisp(x1: float, a1: float, x2: float, a2: float) -> bytes:
            return (
                "    1Cmmdisp\n"
                "    1PSTEP                         1           1           1\n"
                "    1PMODE                         1\n"
                "  100CL  101 1.00000E+02           2                     2    1MODAL      1\n"
                " -4  MDISP       4    1\n"
                " -5  DX          1    2    1    0\n"
                " -5  DY          1    2    2    0\n"
                " -5  DZ          1    2    3    0\n"
                " -5  ANG         1    1    1    0\n"
                f" -1         1{x1:12.5E}{0.0:12.5E}{0.0:12.5E}{a1:12.5E}\n"
                f" -1         2{x2:12.5E}{0.0:12.5E}{0.0:12.5E}{a2:12.5E}\n"
                " -3\n"
                " 9999\n"
            ).encode("ascii")

        gm = make_modal_mdisp(1.0e-3, 30.0, 0.0, 45.0)
        # Exact + zero-disp node ANG ignored
        self.assertTrue(compare.compare_frd(gm, make_modal_mdisp(1.0e-3, 30.0, 0.0, -120.0))[0])
        # Negated vector + 180 deg shifted ANG passes
        self.assertTrue(compare.compare_frd(gm, make_modal_mdisp(-1.0e-3, 210.0, 0.0, 12.0))[0])
        # Negated vector WITHOUT 180 deg shift fails
        self.assertFalse(compare.compare_frd(gm, make_modal_mdisp(-1.0e-3, 30.0, 0.0, 45.0))[0])
        # 180 deg shift WITHOUT negated vector fails
        self.assertFalse(compare.compare_frd(gm, make_modal_mdisp(1.0e-3, 210.0, 0.0, 45.0))[0])

    # ---- Fix 4: normalize.py masks personal config file '<HOME>/.cgx' on text streams ----
    def test_normalize_masks_personal_config_path_on_streams_only(self):
        import normalize

        raw = b"WARNING: could not open personal config file '/work/cli_cgx_sys_enable.home.shared/.cgx'\n"
        masked_stream = normalize.masked(raw, kind="text", name="stdout")
        self.assertEqual(masked_stream, b"WARNING: could not open personal config file '<HOME>/.cgx'\n")
        masked_dat = normalize.masked(raw, kind="text", name="job.dat")
        self.assertEqual(masked_dat, raw)

    # ---- Fix 5: _modal_table scale <= ZERO & _num_format_ok 10^k straddle ----
    def test_modal_table_zero_scale_and_num_format_power_of_ten_straddle(self):
        g_lines = [
            "     1   0.0000000E+00   0.0000000E+00",
            "     2   0.0000000E+00   0.0000000E+00",
        ]
        c_ok = [
            "     1   1.0000000E-15   0.0000000E+00",
            "     2  -1.0000000E-15   0.0000000E+00",
        ]
        c_bad = [
            "     1   1.0000000E-03   0.0000000E+00",
            "     2   0.0000000E+00   0.0000000E+00",
        ]
        clusters = {1: 1, 2: 1}
        ok1, msg1 = compare._modal_table(g_lines, c_ok, 0, 2, "partf", clusters)
        self.assertTrue(ok1, msg1)
        ok2, _ = compare._modal_table(g_lines, c_bad, 0, 2, "partf", clusters)
        self.assertFalse(ok2)

        # 10^k straddle (9.99999999 vs 10.0000001) keeps >= sig digits and passes
        self.assertTrue(compare._num_format_ok("9.99999999", "10.0000001", strict_frd=False))
        self.assertTrue(compare._num_format_ok("9.99999999", "10.00000001", strict_frd=False))
        # Genuine precision truncation still fails
        self.assertFalse(compare._num_format_ok("9.99999999", "10.00", strict_frd=False))

    # ---- Fix 6: grade.py prlimit '--' separator + stderr failure summary ----
    def test_grade_prlimit_double_dash_and_stderr_failure_cap(self):
        import io
        import json

        with mock.patch.object(grade, "_PRLIMIT", "/usr/bin/prlimit"):
            wrapped, preexec = grade._wrap_argv(["/opt/gold/bin/ccx", "-v"], use_nonet=False)
        self.assertIsNone(preexec)
        self.assertEqual(wrapped, ["/usr/bin/prlimit", f"--fsize={grade.MAX_FILE}", "--", "/opt/gold/bin/ccx", "-v"])

        graded_file = self.tmp / "graded.jsonl"
        rows = [{"id": f"c{i:02d}", "family": "suite", "graded": ["a.dat"]} for i in range(25)]
        graded_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        out_dir = self.tmp / "out"
        workroot = self.tmp / "work"
        bundle = self.tmp / "bundle"
        bundle.mkdir()

        def fake_grade_case(case, a, lock):
            return {"id": case["id"], "family": case.get("family"), "pass": False, "detail": f"diff in {case['id']}"}

        stderr_buf = io.StringIO()
        stdout_buf = io.StringIO()
        argv = [
            "grade.py", str(graded_file), str(bundle), str(out_dir),
            "--cand-bin", str(self.tmp), "--gold-bin", str(self.tmp),
            "--workroot", str(workroot), "--jobs", "1",
        ]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(grade, "grade_case", side_effect=fake_grade_case), \
             mock.patch("sys.stderr", stderr_buf), \
             mock.patch("sys.stdout", stdout_buf):
            grade.main()

        err_lines = stderr_buf.getvalue().splitlines()
        self.assertTrue(any("FAILED CASES (25" in line or "FAILED CASES (38" in line for line in err_lines), err_lines)
        item_lines = [line for line in err_lines if line.startswith("  ")]
        self.assertEqual(len(item_lines), 20)

    # ---- Fix 7: Late GUI infrastructure failures raise GraderError, not candidate fail ----
    def test_gui_late_infra_failures_raise_grader_error(self):
        import json

        # 7a. judge() raises GraderError on unresolved display-error, missing status, or capture_errors
        gdir, cdir = self.tmp / "g7", self.tmp / "c7"
        gdir.mkdir()
        cdir.mkdir()
        (gdir / "status").write_text("ok\n")
        (gdir / "exit").write_text("0\n")
        (gdir / "inventory").write_text("\n")

        (cdir / "status").write_text("display-error\n")
        with self.assertRaises(gui_grade.GraderError):
            gui_grade.judge("s1", gdir, cdir, [])

        (cdir / "status").unlink()
        with self.assertRaises(gui_grade.GraderError):
            gui_grade.judge("s1", gdir, cdir, [])

        (cdir / "status").write_text("ok\n")
        (cdir / "exit").write_text("0\n")
        (cdir / "capture_errors").write_text("shot-final.png\n")
        with self.assertRaises(gui_grade.GraderError):
            gui_grade.judge("s1", gdir, cdir, [])

        # 7b. judge() comparing harness screenshots uses trusted_cand=True -> GraderError on compare timeout
        (cdir / "capture_errors").write_text("\n")
        (cdir / "inventory").write_text("\n")
        (gdir / "shot-final.png").write_bytes(b"GOLD_SHOT")
        (cdir / "shot-final.png").write_bytes(b"CAND_SHOT")
        with mock.patch.object(gui_grade, "_tool", side_effect=[
            mock.Mock(returncode=0, stdout="100 100\n", stderr=""),
            mock.Mock(returncode=0, stdout="100 100\n", stderr=""),
            gui_grade.GraderError("compare timed out twice comparing images"),
        ]):
            with self.assertRaises(gui_grade.GraderError):
                gui_grade.judge("s1", gdir, cdir, ["shot-final.png"])

        # 7c. Late Xvfb death during gui_sessions.Session.xdo marks display_failed=True
        sess = object.__new__(gui_sessions.Session)
        sess.env = {}
        sess.tools = str(self.tmp)
        sess.display_failed = False
        sess.xvfb = mock.Mock(poll=mock.Mock(return_value=-9))
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=1, stdout="", stderr="Error: Can't open display")):
            sess.xdo("mousemove", 10, 10)
        self.assertTrue(sess.display_failed)
        self.assertFalse(sess.display_alive())

        # 7d. gui_grade.grade() raises GraderError when infra() triggers late with rem < 60 (cannot retry)
        out = self.tmp / "gui_out"
        roster_path = self.tmp / "roster.json"
        roster_path.write_text(json.dumps({
            "graded": ["s_infra"],
            "excluded": {},
            "screenshots": {"s_infra": []},
        }))
        fake_h = self.tmp / "fake_h"
        fake_ex = self.tmp / "fake_ex"
        for rel in ("gui_sessions.py", "features/gui/sessions_extra.py", "features/gui/src/a",
                    "features/gui/plate.fbd", "features/cgx_nz/cases/cube.stl",
                    "features/cgx_nz/cases/two.vol", "features/cgx_gap/cases/xg_read_vtk.vtk"):
            p = fake_h / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("stub\n")
        fake_ex.mkdir()

        def fake_run_session(kind, name, target_out, cgx, display, uid, timeout=1800, budget_limited=False):
            rdir = target_out / name / "r1"
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / "capture_errors").write_text("\n")
            (rdir / "inventory").write_text("\n")
            if uid is None:
                (rdir / "status").write_text("ok\n")
                (rdir / "exit").write_text("0\n")
            else:
                (rdir / "status").write_text("display-error\n")
                (rdir / "exit").write_text("none\n")
            return rdir

        t_calls = [0]

        def fake_mono():
            t_calls[0] += 1
            return {1: 0.0, 2: 10.0}.get(t_calls[0], 95.0)

        args = mock.Mock(
            out=out, cand_bin=self.tmp / "cand_bin", gold_bin=self.tmp / "gold_bin",
            uid=20001, examples=fake_ex, jobs=1, roster=roster_path, all_shots=False, budget=100,
        )
        pub_tmp, work_tmp, x11_tmp = self.tmp / "pub7", self.tmp / "work7", self.tmp / "x117"
        orig_path = gui_grade.Path

        def redirect_path(p, *a):
            s = str(p)
            if s == "/tmp/gui-pub":
                return pub_tmp
            if s == "/tmp/gui-work":
                return work_tmp
            if s == "/tmp/.X11-unix":
                return x11_tmp
            return orig_path(p, *a)

        with mock.patch.object(gui_grade, "H", fake_h), \
             mock.patch.object(gui_grade, "EXAMPLES", fake_ex), \
             mock.patch.object(gui_grade, "Path", side_effect=redirect_path), \
             mock.patch.object(gui_grade, "sessions", return_value=[("base", "s_infra")]), \
             mock.patch.object(gui_grade, "run_session", side_effect=fake_run_session), \
             mock.patch.object(gui_grade.time, "monotonic", side_effect=fake_mono), \
             mock.patch("os.chown"), \
             mock.patch("os.chmod"), \
             mock.patch("subprocess.run"):
            with self.assertRaises(gui_grade.GraderError):
                gui_grade.grade(args)

        # 7e. Infra failure whose solo retry hits budget-exceeded MUST still raise GraderError
        retry_calls = [0]

        def fake_run_retry_budget(kind, name, target_out, cgx, display, uid, timeout=1800, budget_limited=False):
            rdir = target_out / name / "r1"
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / "capture_errors").write_text("\n")
            (rdir / "inventory").write_text("\n")
            if uid is None:
                (rdir / "status").write_text("ok\n")
                (rdir / "exit").write_text("0\n")
                return rdir
            retry_calls[0] += 1
            if retry_calls[0] == 1:
                (rdir / "status").write_text("display-error\n")
                (rdir / "exit").write_text("none\n")
            else:
                (rdir / "status").write_text("budget-exceeded\n")
                (rdir / "exit").write_text("none\n")
            return rdir

        args2 = mock.Mock(
            out=self.tmp / "gui_out2", cand_bin=self.tmp / "cand_bin", gold_bin=self.tmp / "gold_bin",
            uid=20001, examples=fake_ex, jobs=1, roster=roster_path, all_shots=False, budget=1000,
        )
        with mock.patch.object(gui_grade, "H", fake_h), \
             mock.patch.object(gui_grade, "EXAMPLES", fake_ex), \
             mock.patch.object(gui_grade, "Path", side_effect=redirect_path), \
             mock.patch.object(gui_grade, "sessions", return_value=[("base", "s_infra")]), \
             mock.patch.object(gui_grade, "run_session", side_effect=fake_run_retry_budget), \
             mock.patch.object(gui_grade.time, "monotonic", return_value=0.0), \
             mock.patch("os.chown"), \
             mock.patch("os.chmod"), \
             mock.patch("subprocess.run"):
            with self.assertRaises(gui_grade.GraderError):
                gui_grade.grade(args2)
        self.assertEqual(retry_calls[0], 2)

    # ---- QA Fix 1: Per-column scale in EIGENVALUE OUTPUT tables ----
    def test_text_eigenvalue_output_frequency_column_scale(self):
        import math

        def make_eigv_dat(rows: list[tuple[int, float, float, float, float]], extra: str = "") -> bytes:
            body = "\n".join(
                f"   {m:4d}   {ev:14.7E}   {om:14.7E}   {hz:14.7E}   {im:14.7E}"
                for m, ev, om, hz, im in rows
            )
            return (
                "     E I G E N V A L U E   O U T P U T\n\n"
                " MODE NO      EIGENVALUE                      FREQUENCY\n"
                "                                      REAL PART            IMAGINARY PART\n"
                "                                 (RAD/TIME)      (CYCLES/TIME)   (RAD/TIME)\n\n"
                f"{body}\n"
                f"{extra}"
            ).encode("ascii")

        # Realistic steel C3D8 cantilever (like g_c3d8_frequency_0): omega^2 ~ 1e10 >> omega ~ 1e5 >> f ~ 1.6e4
        w1, w2 = 1.0e5, 2.0e5
        gold_rows = [
            (1, w1 * w1, w1, w1 / (2.0 * math.pi), 0.0),
            (2, w2 * w2, w2, w2 / (2.0 * math.pi), 0.0),
        ]
        gold = make_eigv_dat(gold_rows)

        # Exact and slight valid solver perturbation (1e-5 rel) both pass
        self.assertTrue(compare.compare_text(gold, gold, name="g_c3d8_frequency_0.dat")[0])
        eps = 1.0 + 1.0e-5
        cand_valid = make_eigv_dat([
            (m, ev * eps * eps, om * eps, hz * eps, im)
            for m, ev, om, hz, im in gold_rows
        ])
        ok_val, msg_val = compare.compare_text(gold, cand_valid, name="g_c3d8_frequency_0.dat")
        self.assertTrue(ok_val, msg_val)

        # Zeroing omega (rad/s) or f (Hz) or both MUST be rejected despite huge omega^2 = 4e10
        cand_zero_rad = make_eigv_dat([(m, ev, 0.0, hz, im) for m, ev, om, hz, im in gold_rows])
        self.assertFalse(compare.compare_text(gold, cand_zero_rad, name="g_c3d8_frequency_0.dat")[0])
        cand_zero_hz = make_eigv_dat([(m, ev, om, 0.0, im) for m, ev, om, hz, im in gold_rows])
        self.assertFalse(compare.compare_text(gold, cand_zero_hz, name="g_c3d8_frequency_0.dat")[0])
        cand_zero_both = make_eigv_dat([(m, ev, 0.0, 0.0, im) for m, ev, om, hz, im in gold_rows])
        self.assertFalse(compare.compare_text(gold, cand_zero_both, name="g_c3d8_frequency_0.dat")[0])

        # Swapping rad/s for Hz MUST be rejected
        cand_swapped = make_eigv_dat([(m, ev, hz, om, im) for m, ev, om, hz, im in gold_rows])
        self.assertFalse(compare.compare_text(gold, cand_swapped, name="g_c3d8_frequency_0.dat")[0])

        # Bogus large imaginary frequency MUST be rejected
        cand_bad_im = make_eigv_dat([(m, ev, om, hz, 1.0e4) for m, ev, om, hz, im in gold_rows])
        self.assertFalse(compare.compare_text(gold, cand_bad_im, name="g_c3d8_frequency_0.dat")[0])

        # Free-free rigid-body mode crossing 0 (+1e-5 vs -1e-5 -> small imag 3.16e-3 rad/s) passes
        rb_gold = make_eigv_dat([
            (1, 1.0e-5, math.sqrt(1.0e-5), math.sqrt(1.0e-5) / (2.0 * math.pi), 0.0),
            (2, w1 * w1, w1, w1 / (2.0 * math.pi), 0.0),
        ])
        rb_cand = make_eigv_dat([
            (1, -1.0e-5, 0.0, 0.0, math.sqrt(1.0e-5)),
            (2, w1 * w1, w1, w1 / (2.0 * math.pi), 0.0),
        ])
        ok_rb, msg_rb = compare.compare_text(rb_gold, rb_cand, name="freefree.dat")
        self.assertTrue(ok_rb, msg_rb)

        # Subsequent non-eigenvalue block (displacements) resets in_eigv and preserves block-wide floor
        disp_gold = "\n displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n         1  1.000000E+00  0.000000E+00  0.000000E+00\n"
        disp_cand = "\n displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n         1  1.000000E+00  1.000000E-06  0.000000E+00\n"
        ok_after, msg_after = compare.compare_text(
            make_eigv_dat(gold_rows, disp_gold),
            make_eigv_dat(gold_rows, disp_cand),
            name="job.dat",
        )
        self.assertTrue(ok_after, msg_after)

        # Complex frequency table (no eigenvalue col: rad_re, hz_re, rad_im, hz_im) rejects zeroed Hz
        cf_gold = (
            "     E I G E N V A L U E   O U T P U T\n\n"
            " MODE NO                FREQUENCY\n"
            "                  REAL PART                  IMAGINARY PART\n"
            "           (RAD/TIME)      (CYCLES/TIME)   (RAD/TIME)      (CYCLES/TIME)\n\n"
            f"      1   {1.0e5:14.7E}   {1.0e5 / (2.0 * math.pi):14.7E}   {5.0e1:14.7E}   {5.0e1 / (2.0 * math.pi):14.7E}\n"
        ).encode("ascii")
        cf_zero_hz = (
            "     E I G E N V A L U E   O U T P U T\n\n"
            " MODE NO                FREQUENCY\n"
            "                  REAL PART                  IMAGINARY PART\n"
            "           (RAD/TIME)      (CYCLES/TIME)   (RAD/TIME)      (CYCLES/TIME)\n\n"
            f"      1   {1.0e5:14.7E}   {0.0:14.7E}   {5.0e1:14.7E}   {5.0e1 / (2.0 * math.pi):14.7E}\n"
        ).encode("ascii")
        self.assertFalse(compare.compare_text(cf_gold, cf_zero_hz, name="cf.dat")[0])

    # ---- QA Fix 2: Complex eigenmode uniform phase rotation e^{i*theta} ----
    def test_frd_modal_complex_uniform_phase_rotation(self):
        import math

        def make_complex_frd(
            disp_z: list[complex],
            stress_z: list[complex],
            ener: float = 12.5,
            pdisp_phase_shift: float | None = None,
        ) -> bytes:
            d_re = "".join(f"{z.real:12.5E}" for z in disp_z)
            d_im = "".join(f"{z.imag:12.5E}" for z in disp_z)
            s_re = "".join(f"{z.real:12.5E}" for z in stress_z)
            s_im = "".join(f"{z.imag:12.5E}" for z in stress_z)
            parts = [
                "    1Ccmplxrot\n",
                "    1PSTEP                         1           1           1\n",
                "    1PMODE                         1\n",
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n",
                " -4  DISP        4    1\n",
                " -5  D1          1    2    1    0\n",
                " -5  D2          1    2    2    0\n",
                " -5  D3          1    2    3    0\n",
                " -5  ALL         1    2    0    0    1ALL\n",
                f" -1         1{d_re}\n",
                " -3\n",
                "    1PSTEP                         2           1           1\n",
                "    1PMODE                         1\n",
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n",
                " -4  DISPI       4    1\n",
                " -5  D1          1    2    1    0\n",
                " -5  D2          1    2    2    0\n",
                " -5  D3          1    2    3    0\n",
                " -5  ALL         1    2    0    0    1ALL\n",
                f" -1         1{d_im}\n",
                " -3\n",
                "    1PSTEP                         3           1           1\n",
                "    1PMODE                         1\n",
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n",
                " -4  STRESS      6    1\n",
                " -5  SXX         1    4    1    1\n",
                " -5  SYY         1    4    2    2\n",
                " -5  SZZ         1    4    3    3\n",
                " -5  SXY         1    4    1    2\n",
                " -5  SYZ         1    4    2    3\n",
                " -5  SZX         1    4    3    1\n",
                f" -1         1{s_re}\n",
                " -3\n",
                "    1PSTEP                         4           1           1\n",
                "    1PMODE                         1\n",
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n",
                " -4  STRESSI     6    1\n",
                " -5  SXX         1    4    1    1\n",
                " -5  SYY         1    4    2    2\n",
                " -5  SZZ         1    4    3    3\n",
                " -5  SXY         1    4    1    2\n",
                " -5  SYZ         1    4    2    3\n",
                " -5  SZX         1    4    3    1\n",
                f" -1         1{s_im}\n",
                " -3\n",
                "    1PSTEP                         5           1           1\n",
                "    1PMODE                         1\n",
                "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n",
                " -4  ENER        1    1\n",
                " -5  ENER        1    1    1    0\n",
                f" -1         1{ener:12.5E}\n",
                " -3\n",
            ]
            if pdisp_phase_shift is not None:
                mags = "".join(f"{abs(z):12.5E}" for z in disp_z)
                phas = "".join(
                    f"{(math.degrees(math.atan2(z.imag, z.real)) + pdisp_phase_shift):12.5E}"
                    for z in disp_z
                )
                parts.extend([
                    "    1PSTEP                         6           1           1\n",
                    "    1PMODE                         1\n",
                    "  100CL  101 1.00000E+02           1                     2    1MODAL      1\n",
                    " -4  PDISP       6    1\n",
                    " -5  MAG1        1   12    1    0    0\n",
                    " -5  MAG2        1   12    2    0    0\n",
                    " -5  MAG3        1   12    3    0    0\n",
                    " -5  PHA1        1   12    4    0    0\n",
                    " -5  PHA2        1   12    5    0    0\n",
                    " -5  PHA3        1   12    6    0    0\n",
                    f" -1         1{mags}{phas}\n",
                    " -3\n",
                ])
            parts.append(" 9999\n")
            return "".join(parts).encode("ascii")

        # Realistic scale disparity: DISP ~ 1e-3, STRESS ~ 1e8
        d0 = [1.0e-3 + 2.0e-3j, 3.0e-3 - 1.0e-3j, 0.0 + 0.0j]
        s0 = [2.0e8 + 5.0e8j, -1.0e8 + 3.0e8j, 4.0e8 - 2.0e8j, 0.0j, 0.0j, 0.0j]
        gold = make_complex_frd(d0, s0, ener=12.5, pdisp_phase_shift=0.0)

        # 1. Uniform rotation by i (+90 deg) across DISP/DISPI, STRESS/STRESSI, PDISP passes
        rot_i = 1j
        cand_i = make_complex_frd([z * rot_i for z in d0], [z * rot_i for z in s0], ener=12.5, pdisp_phase_shift=0.0)
        ok_i, msg_i = compare.compare_frd(gold, cand_i)
        self.assertTrue(ok_i, msg_i)

        # 2. Uniform rotation by 0.6 + 0.8j passes
        rot_w = 0.6 + 0.8j
        cand_w = make_complex_frd([z * rot_w for z in d0], [z * rot_w for z in s0], ener=12.5, pdisp_phase_shift=0.0)
        ok_w, msg_w = compare.compare_frd(gold, cand_w)
        self.assertTrue(ok_w, msg_w)

        # 3. Rotating DISP without rotating STRESS MUST FAIL
        cand_disp_only = make_complex_frd([z * rot_i for z in d0], s0, ener=12.5, pdisp_phase_shift=0.0)
        self.assertFalse(compare.compare_frd(gold, cand_disp_only)[0])

        # 4. Opposite rotations (+i on DISP, -i on STRESS -> zero norm fallback) MUST FAIL
        cand_opp = make_complex_frd([z * 1j for z in d0], [z * (-1j) for z in s0], ener=12.5, pdisp_phase_shift=0.0)
        self.assertFalse(compare.compare_frd(gold, cand_opp)[0])

        # 5. Negating ONLY imaginary part (complex conjugation) MUST FAIL
        cand_conj = make_complex_frd([z.conjugate() for z in d0], [z.conjugate() for z in s0], ener=12.5, pdisp_phase_shift=0.0)
        self.assertFalse(compare.compare_frd(gold, cand_conj)[0])

        # 6. Rotating complex fields while modifying invariant ENER MUST FAIL
        cand_bad_ener = make_complex_frd([z * rot_w for z in d0], [z * rot_w for z in s0], ener=-12.5, pdisp_phase_shift=0.0)
        self.assertFalse(compare.compare_frd(gold, cand_bad_ener)[0])

        # 7. Rotating DISP/STRESS by i while keeping PDISP at unrotated phase (-90 deg relative) MUST FAIL
        cand_bad_pdisp = make_complex_frd([z * rot_i for z in d0], [z * rot_i for z in s0], ener=12.5, pdisp_phase_shift=-90.0)
        self.assertFalse(compare.compare_frd(gold, cand_bad_pdisp)[0])

        # 8. Safe zero-norm fallback: all-zero gold vs all-zero cand passes; non-zero gold vs zero cand fails
        z_zero = make_complex_frd([0.0j, 0.0j, 0.0j], [0.0j] * 6, ener=0.0)
        self.assertTrue(compare.compare_frd(z_zero, z_zero)[0])
        gold_no_pdisp = make_complex_frd(d0, s0, ener=12.5)
        cand_zero = make_complex_frd([0.0j, 0.0j, 0.0j], [0.0j] * 6, ener=12.5)
        self.assertFalse(compare.compare_frd(gold_no_pdisp, cand_zero)[0])

    # ---- QA Fix 3: Window title fallback in scripted GUI sessions ----
    def test_gui_session_window_title_fallback(self):
        def make_sess(xdo_handler, pid=4242):
            sess = object.__new__(gui_sessions.Session)
            sess.cgx = "/usr/bin/cgx"
            sess.work = self.tmp
            sess.home = self.tmp
            sess.log = self.tmp / "gui.log"
            sess.display = ":41"
            sess.xauth = self.tmp / "Xauth"
            sess.env = {}
            sess.display_failed = False
            sess.xvfb = mock.Mock(poll=mock.Mock(return_value=None))
            sess.term = mock.Mock(pid=pid, poll=mock.Mock(return_value=None))
            sess.xdo = xdo_handler
            return sess

        # 1. Prefers 'CalculiX GraphiX' when present
        def xdo_primary(*args):
            if args == ("search", "--onlyvisible", "--name", "^CalculiX GraphiX"):
                return mock.Mock(returncode=0, stdout="111\n", stderr="")
            if args == ("getwindowname", "111"):
                return mock.Mock(returncode=0, stdout="CalculiX GraphiX\n", stderr="")
            if args == ("getwindowclassname", "111"):
                return mock.Mock(returncode=0, stdout="cgx\n", stderr="")
            if args == ("getwindowgeometry", "111"):
                return mock.Mock(returncode=0, stdout="Geometry: 800x600\n", stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")

        s1 = make_sess(xdo_primary)
        with mock.patch("subprocess.Popen", return_value=s1.term), \
             mock.patch.object(gui_sessions.time, "sleep"):
            self.assertTrue(s1.start(["result.frd"]))
        self.assertEqual(s1.wid, "111")

        # 2. Falls back to mapped window owned by launched cgx child PID when title differs
        def xdo_pid(*args):
            if args == ("search", "--onlyvisible", "--name", "^CalculiX GraphiX"):
                return mock.Mock(returncode=1, stdout="", stderr="")
            if args == ("search", "--onlyvisible", "--pid", "4243"):
                return mock.Mock(returncode=0, stdout="222 223\n", stderr="")
            if args == ("getwindowname", "222"):
                return mock.Mock(returncode=0, stdout="tiny helper\n", stderr="")
            if args == ("getwindowname", "223"):
                return mock.Mock(returncode=0, stdout="Custom Rebuilt Viewer\n", stderr="")
            if args[0] == "getwindowclassname":
                return mock.Mock(returncode=0, stdout="custom\n", stderr="")
            if args == ("getwindowgeometry", "222"):
                return mock.Mock(returncode=0, stdout="Geometry: 1x1\n", stderr="")
            if args == ("getwindowgeometry", "223"):
                return mock.Mock(returncode=0, stdout="Geometry: 900x700\n", stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")

        s2 = make_sess(xdo_pid, pid=4242)
        with mock.patch("subprocess.Popen", return_value=s2.term), \
             mock.patch.object(gui_sessions.Session, "_descendant_pids", return_value={4242, 4243}), \
             mock.patch.object(gui_sessions.time, "sleep"):
            self.assertTrue(s2.start(["-b"]))
        self.assertEqual(s2.wid, "223")

        # 3. Falls back to largest mapped non-helper window on isolated display, excluding xterm
        def xdo_largest(*args):
            if args == ("search", "--onlyvisible", "--name", "^CalculiX GraphiX"):
                return mock.Mock(returncode=1, stdout="", stderr="")
            if args[:3] == ("search", "--onlyvisible", "--pid"):
                return mock.Mock(returncode=1, stdout="", stderr="")
            if args == ("search", "--onlyvisible", "--name", ".*"):
                return mock.Mock(returncode=0, stdout="301 302 303 304\n", stderr="")
            names = {"301": "xterm", "302": "helper", "303": "Untitled Canvas", "304": "Small Dialog"}
            classes = {"301": "XTerm", "302": "XTerm", "303": "MyApp", "304": "MyApp"}
            geoms = {"301": "Geometry: 1200x800\n", "302": "Geometry: 1000x800\n",
                     "303": "Geometry: 800x600\n", "304": "Geometry: 200x150\n"}
            if args[0] == "getwindowname":
                return mock.Mock(returncode=0, stdout=names[args[1]] + "\n", stderr="")
            if args[0] == "getwindowclassname":
                return mock.Mock(returncode=0, stdout=classes[args[1]] + "\n", stderr="")
            if args[0] == "getwindowgeometry":
                return mock.Mock(returncode=0, stdout=geoms[args[1]], stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")

        s3 = make_sess(xdo_largest, pid=5000)
        with mock.patch("subprocess.Popen", return_value=s3.term), \
             mock.patch.object(gui_sessions.Session, "_descendant_pids", return_value={5000}), \
             mock.patch.object(gui_sessions.time, "sleep"):
            self.assertTrue(s3.start(["result.frd"]))
        self.assertEqual(s3.wid, "303")

        # 4. Display failure during fallback sets display_failed=True and returns False
        def xdo_dead(*args):
            if args == ("search", "--onlyvisible", "--name", "^CalculiX GraphiX"):
                return mock.Mock(returncode=1, stdout="", stderr="")
            return mock.Mock(returncode=1, stdout="", stderr="Error: Can't open display :41")

        s4 = make_sess(xdo_dead, pid=5001)
        with mock.patch("subprocess.Popen", return_value=s4.term), \
             mock.patch.object(gui_sessions.Session, "_descendant_pids", return_value={5001}), \
             mock.patch.object(gui_sessions.time, "sleep"):
            self.assertFalse(s4.start(["result.frd"]))
        self.assertTrue(s4.display_failed)

    def test_ccx_stdout_masks_frd_header_volatile_records_and_gui_run_as_sets_pwd(self):
        """ccx-stdout masks echoed FRD 1UTIME/1UCOMPILETIME records, and RUN_AS sets PWD=self.work."""
        g = (
            b"*INFO reading submodel:\n"
            b"record:    1UDATE              01.january.2022\n"
            b"record:    1UTIME              00:01:11\n"
            b"record:    1UCOMPILETIME       Jan  1 2022 05:00:00\n\n"
        )
        c = (
            b"*INFO reading submodel:\n"
            b"record:    1UDATE              23.december.2026\n"
            b"record:    1UTIME              00:01:14\n"
            b"record:    1UCOMPILETIME       Dec 23 2026 23:59:38\n\n"
        )
        ok, detail = compare.compare("stdout", g, c, kind="ccx-stdout")
        self.assertTrue(ok, detail)
        # Non-volatile FRD record inside the same message must still fail if altered
        bad = c.replace(b"*INFO reading submodel:", b"*INFO reading wrong:")
        ok_bad, _ = compare.compare("stdout", g, bad, kind="ccx-stdout")
        self.assertFalse(ok_bad)

        # Verify gui_sessions.Session.start includes PWD=<work> under RUN_AS
        import gui_sessions

        sess = gui_sessions.Session.__new__(gui_sessions.Session)
        sess.display = ":42"
        sess.work = Path("/tmp/gui-work/gui_graph_menu")
        sess.home = Path("/tmp/gui-work/gui_graph_menu.home")
        sess.xauth = Path("/tmp/xauth")
        sess.cgx = Path("/app/rebuild/bin/cgx")
        sess.log = Path("/tmp/gui.log")
        sess.env = {"DISPLAY": ":42"}
        sess.xvfb = mock.Mock(poll=lambda: None)
        sess.term = mock.Mock(pid=6000, poll=lambda: None)
        sess.display_failed = False
        sess.exited_early = False
        sess.xdo = lambda *a: mock.Mock(returncode=0, stdout="101\n", stderr="")
        sess._pick_largest_window = lambda ids, min_dim=100: ids[0]
        seen = {}

        def fake_popen(argv, **kwargs):
            seen["argv"] = argv
            return sess.term

        with mock.patch.object(gui_sessions, "RUN_AS", "10001"), \
             mock.patch("subprocess.Popen", side_effect=fake_popen), \
             mock.patch.object(gui_sessions.time, "sleep"):
            self.assertTrue(sess.start(["block.frd"]))
        self.assertIn("PWD=/tmp/gui-work/gui_graph_menu ", seen["argv"][2])

    # ---- QA Blocker 1: Coriolis / flutter 1PMODE + 100CL type 3 without MODAL label ----
    def test_frd_coriolis_flutter_type3_without_modal_label_and_grade_case(self):
        def make_flutter_frd(
            disp_z: list[complex],
            stress_z: list[complex],
            ener: float = 9.25,
            *,
            ictype: int = 3,
            include_mode: bool = True,
            imag_kode: int = 1,
            include_imag: bool = True,
        ) -> bytes:
            d_re = "".join(f"{z.real:12.5E}" for z in disp_z)
            d_im = "".join(f"{z.imag:12.5E}" for z in disp_z)
            s_re = "".join(f"{z.real:12.5E}" for z in stress_z)
            s_im = "".join(f"{z.imag:12.5E}" for z in stress_z)
            mode_line = "    1PMODE                         1\n" if include_mode else ""
            # Notice: NO 'MODAL' text in columns 64-73, ictype in columns 57-58
            hdr_re = f"  100CL  101 1.32500E+04           1                     {ictype:1d}    1           1\n"
            hdr_im = f"  100CL  10{imag_kode} 1.32500E+04           1                     {ictype:1d}    {imag_kode}           1\n"
            parts = [
                "    1Cf_dyn_cf_flutter_force\n",
                "    1PSTEP                         1           1           2\n",
                mode_line,
                hdr_re,
                " -4  DISP        4    1\n",
                " -5  D1          1    2    1    0\n",
                " -5  D2          1    2    2    0\n",
                " -5  D3          1    2    3    0\n",
                " -5  ALL         1    2    0    0    1ALL\n",
                f" -1         1{d_re}\n",
                " -3\n",
            ]
            if include_imag:
                parts.extend([
                    "    1PSTEP                         2           1           2\n",
                    mode_line,
                    hdr_im,
                    " -4  DISPI       4    1\n",
                    " -5  D1          1    2    1    0\n",
                    " -5  D2          1    2    2    0\n",
                    " -5  D3          1    2    3    0\n",
                    " -5  ALL         1    2    0    0    1ALL\n",
                    f" -1         1{d_im}\n",
                    " -3\n",
                ])
            parts.extend([
                "    1PSTEP                         3           1           2\n",
                mode_line,
                hdr_re,
                " -4  STRESS      6    1\n",
                " -5  SXX         1    4    1    1\n",
                " -5  SYY         1    4    2    2\n",
                " -5  SZZ         1    4    3    3\n",
                " -5  SXY         1    4    1    2\n",
                " -5  SYZ         1    4    2    3\n",
                " -5  SZX         1    4    3    1\n",
                f" -1         1{s_re}\n",
                " -3\n",
            ])
            if include_imag:
                parts.extend([
                    "    1PSTEP                         4           1           2\n",
                    mode_line,
                    hdr_im,
                    " -4  STRESSI     6    1\n",
                    " -5  SXX         1    4    1    1\n",
                    " -5  SYY         1    4    2    2\n",
                    " -5  SZZ         1    4    3    3\n",
                    " -5  SXY         1    4    1    2\n",
                    " -5  SYZ         1    4    2    3\n",
                    " -5  SZX         1    4    3    1\n",
                    f" -1         1{s_im}\n",
                    " -3\n",
                ])
            parts.extend([
                "    1PSTEP                         5           1           2\n",
                mode_line,
                hdr_re,
                " -4  ENER        1    1\n",
                " -5  ENER        1    1    1    0\n",
                f" -1         1{ener:12.5E}\n",
                " -3\n",
                " 9999\n",
            ])
            return "".join(parts).encode("ascii")

        d0 = [1.2e-3 - 2.4e-3j, 3.5e-3 + 1.1e-3j, 0.0j]
        s0 = [2.5e7 + 4.1e7j, -1.3e7 + 2.2e7j, 3.1e7 - 1.7e7j, 0.0j, 0.0j, 0.0j]
        gold = make_flutter_frd(d0, s0)

        # 1. Sign reversal (-1) and uniform phase rotation (0.6 + 0.8j) pass compare_frd
        cand_neg = make_flutter_frd([-z for z in d0], [-z for z in s0])
        ok_neg, msg_neg = compare.compare_frd(gold, cand_neg)
        self.assertTrue(ok_neg, msg_neg)

        rot = 0.6 + 0.8j
        cand_rot = make_flutter_frd([z * rot for z in d0], [z * rot for z in s0])
        ok_rot, msg_rot = compare.compare_frd(gold, cand_rot)
        self.assertTrue(ok_rot, msg_rot)

        # 2. Works even when DISPI/STRESSI have different kode (kode=2) under the same 1PMODE 1
        gold_k2 = make_flutter_frd(d0, s0, imag_kode=2)
        cand_k2_rot = make_flutter_frd([z * 1j for z in d0], [z * 1j for z in s0], imag_kode=2)
        ok_k2, msg_k2 = compare.compare_frd(gold_k2, cand_k2_rot)
        self.assertTrue(ok_k2, msg_k2)

        # 3. Works even when 1PMODE is absent on 100CL type 3 with paired DISP/DISPI
        gold_nomode = make_flutter_frd(d0, s0, include_mode=False)
        cand_nomode_rot = make_flutter_frd([z * rot for z in d0], [z * rot for z in s0], include_mode=False)
        ok_nm, msg_nm = compare.compare_frd(gold_nomode, cand_nomode_rot)
        self.assertTrue(ok_nm, msg_nm)

        # 4. Inconsistent rotation (DISP rotated, STRESS unrotated), conjugation, or ENER flip MUST FAIL
        self.assertFalse(compare.compare_frd(gold, make_flutter_frd([z * rot for z in d0], s0))[0])
        self.assertFalse(compare.compare_frd(gold, make_flutter_frd([z.conjugate() for z in d0], [z.conjugate() for z in s0]))[0])
        self.assertFalse(compare.compare_frd(gold, make_flutter_frd([-z for z in d0], [-z for z in s0], ener=-9.25))[0])

        # 5. Non-modal static 100CL type 3 (no 1PMODE, no complex pair) MUST reject sign flip
        gold_static_t3 = make_flutter_frd(d0, s0, include_mode=False, include_imag=False)
        cand_static_t3_neg = make_flutter_frd([-z for z in d0], [-z for z in s0], include_mode=False, include_imag=False)
        self.assertFalse(compare.compare_frd(gold_static_t3, cand_static_t3_neg)[0])

        # 6. Non-modal *STEADY STATE DYNAMICS (ictype 2, no MODAL, no 1PMODE) MUST reject phase/sign flip
        gold_ssd = make_flutter_frd(d0, s0, ictype=2, include_mode=False)
        cand_ssd_rot = make_flutter_frd([z * rot for z in d0], [z * rot for z in s0], ictype=2, include_mode=False)
        self.assertFalse(compare.compare_frd(gold_ssd, cand_ssd_rot)[0])

        # 7. Verify end-to-end through grade._grade_case on a f_dyn_cf_flutter_force-style case
        case = {
            "id": "f_dyn_cf_flutter_force",
            "inputs": ["f_dyn_cf_flutter_force.inp"],
            "graded": ["f_dyn_cf_flutter_force.frd", "stdout", "stderr"],
            "kinds": {"f_dyn_cf_flutter_force.frd": "frd", "stdout": "ccx-stdout", "stderr": "ccx-stdout"},
            "rc": 0,
        }
        gold_files = {"f_dyn_cf_flutter_force.frd": gold, "stdout": b" Job finished\n", "stderr": b""}
        a = mock.Mock(
            bundle=self.tmp,
            cand_bin=self.tmp / "cand",
            gold_bin=self.tmp / "gold",
            timeout=30,
            workroot=self.tmp / "work",
        )
        for cand_frd in (cand_neg, cand_rot):
            cand_files = {"f_dyn_cf_flutter_force.frd": cand_frd, "stdout": b" Job finished\n", "stderr": b""}
            with mock.patch.object(grade, "run_case", side_effect=[(0, gold_files), (0, cand_files)]):
                res = grade._grade_case(case, a, None)
                self.assertTrue(res["pass"], res)
        bad_files = {
            "f_dyn_cf_flutter_force.frd": make_flutter_frd([z * rot for z in d0], s0),
            "stdout": b" Job finished\n",
            "stderr": b"",
        }
        with mock.patch.object(grade, "run_case", side_effect=[(0, gold_files), (0, bad_files)]):
            res_bad = grade._grade_case(case, a, None)
            self.assertFalse(res_bad["pass"], res_bad)

    # ---- QA Blocker 2: Participation-factor per-column scaling ----
    def test_text_participation_factor_per_column_scaling(self):
        # 1. Complex participation factors (nherm=0: freq_re ~ 13-145 kHz, freq_im ~ 12-45 Hz, pf ~ 0.01-1.0)
        def make_complex_pf_nherm0(rows: list[tuple[int, float, float, float, float]]) -> bytes:
            body = "\n".join(
                f"   {m:4d}   {fr:14.7E}   {fi:14.7E}   {pr:14.7E}   {pi:14.7E}"
                for m, fr, fi, pr, pi in rows
            )
            return (
                "     P A R T I C I P A T I O N   F A C T O R S   F O R   M O D E     1\n\n"
                " MODE NO         FREQUENCY                   FACTOR\n"
                "            REAL PART   IMAGINARY PART    REAL PART   IMAGINARY PART\n\n"
                f"{body}\n"
            ).encode("ascii")

        c_rows = [
            (1, 1.3000000e4, 1.2500000e1, 9.9800000e-1, 1.0000000e-2),
            (2, 1.4500000e5, -4.5000000e1, 5.0000000e-2, -3.0000000e-2),
        ]
        g_c0 = make_complex_pf_nherm0(c_rows)
        # Valid complex phase rotation (i = +90 deg) of participation factors passes
        c_rot = make_complex_pf_nherm0([(m, fr, fi, -pi, pr) for m, fr, fi, pr, pi in c_rows])
        ok_rot, msg_rot = compare.compare_text(g_c0, c_rot, name="f_dyn_cf_flutter_force.dat")
        self.assertTrue(ok_rot, msg_rot)
        # Zeroing or doubling every participation factor MUST FAIL despite 145 kHz frequency
        c_zero_pf = make_complex_pf_nherm0([(m, fr, fi, 0.0, 0.0) for m, fr, fi, pr, pi in c_rows])
        self.assertFalse(compare.compare_text(g_c0, c_zero_pf, name="f_dyn_cf_flutter_force.dat")[0])
        c_dbl_pf = make_complex_pf_nherm0([(m, fr, fi, 2.0 * pr, 2.0 * pi) for m, fr, fi, pr, pi in c_rows])
        self.assertFalse(compare.compare_text(g_c0, c_dbl_pf, name="f_dyn_cf_flutter_force.dat")[0])
        # Zeroing genuine non-zero freq_im MUST FAIL
        c_zero_fi = make_complex_pf_nherm0([(m, fr, 0.0, pr, pi) for m, fr, fi, pr, pi in c_rows])
        self.assertFalse(compare.compare_text(g_c0, c_zero_fi, name="f_dyn_cf_flutter_force.dat")[0])
        # Undamped table (gold freq_im == 0) still tolerates rigid-body round-off freq_im = 1e-3
        g_undamp = make_complex_pf_nherm0([(m, fr, 0.0, pr, pi) for m, fr, fi, pr, pi in c_rows])
        c_undamp_rb = make_complex_pf_nherm0([(m, fr, 1.0e-3, pr, pi) for m, fr, fi, pr, pi in c_rows])
        ok_rb, msg_rb = compare.compare_text(g_undamp, c_undamp_rb, name="undamp.dat")
        self.assertTrue(ok_rb, msg_rb)

        # 2. Complex participation factors (nherm=1: freq, pf_re, pf_im)
        def make_complex_pf_nherm1(rows: list[tuple[int, float, float, float]]) -> bytes:
            body = "\n".join(
                f"   {m:4d}   {fr:14.7E}   {pr:14.7E}   {pi:14.7E}"
                for m, fr, pr, pi in rows
            )
            return (
                "     P A R T I C I P A T I O N   F A C T O R S   F O R   M O D E     1\n\n"
                " MODE NO         FREQUENCY                FACTOR\n"
                "                                    REAL PART   IMAGINARY PART\n\n"
                f"{body}\n"
            ).encode("ascii")

        g_c1 = make_complex_pf_nherm1([(1, 1.45e5, 0.8, 0.6), (2, 1.3e4, 0.1, -0.2)])
        self.assertTrue(compare.compare_text(g_c1, make_complex_pf_nherm1([(1, 1.45e5, -0.6, 0.8), (2, 1.3e4, -0.1, 0.2)]))[0])
        self.assertFalse(compare.compare_text(g_c1, make_complex_pf_nherm1([(1, 1.45e5, 0.0, 0.0), (2, 1.3e4, 0.0, 0.0)]))[0])
        self.assertFalse(compare.compare_text(g_c1, make_complex_pf_nherm1([(1, 1.45e5, 1.6, 1.2), (2, 1.3e4, 0.2, -0.4)]))[0])

        # 3. Real participation factors: RX/RY/RZ ~ 1e5 must not drown out X/Y/Z ~ 1.0; mode sign flip allowed
        def make_real_pf(rows: list[tuple[int, float, float, float, float, float, float]], deg: bool = False) -> bytes:
            f1 = 1.0e5
            f2 = 1.0e5 if deg else 2.0e5
            eig = (
                "     E I G E N V A L U E   O U T P U T\n\n"
                " MODE NO      EIGENVALUE                      FREQUENCY\n"
                "                                      REAL PART            IMAGINARY PART\n"
                "                                 (RAD/TIME)      (CYCLES/TIME)   (RAD/TIME)\n\n"
                f"      1   {f1 * f1:14.7E}   {f1:14.7E}   {f1 / 6.2831853:14.7E}   {0.0:14.7E}\n"
                f"      2   {f2 * f2:14.7E}   {f2:14.7E}   {f2 / 6.2831853:14.7E}   {0.0:14.7E}\n\n"
            )
            body = "\n".join(
                f"   {m:4d}  {x:13.6E}  {y:13.6E}  {z:13.6E}  {rx:13.6E}  {ry:13.6E}  {rz:13.6E}"
                for m, x, y, z, rx, ry, rz in rows
            )
            return (
                eig
                + "     P A R T I C I P A T I O N   F A C T O R S\n\n"
                + " MODE NO    X-COMPONENT     Y-COMPONENT     Z-COMPONENT     X-ROTATION      Y-ROTATION      Z-ROTATION\n\n"
                + f"{body}\n"
            ).encode("ascii")

        r_rows = [
            (1, 1.0, 0.0, 0.0, 1.0e5, 0.0, 0.0),
            (2, 0.0, 1.0, 0.0, 0.0, 2.0e5, 0.0),
        ]
        g_real = make_real_pf(r_rows)
        # Uniform sign flip on mode 1 + tiny zero-component round-off on Z passes
        c_flip = make_real_pf([
            (1, -1.0, 0.0, 1.0e-7, -1.0e5, 0.0, 0.0),
            (2, 0.0, 1.0, 0.0, 0.0, 2.0e5, 0.0),
        ])
        ok_rf, msg_rf = compare.compare_text(g_real, c_flip)
        self.assertTrue(ok_rf, msg_rf)
        # Zeroing or doubling X MUST FAIL despite RX = 1e5
        self.assertFalse(compare.compare_text(g_real, make_real_pf([(1, 0.0, 0.0, 0.0, 1.0e5, 0.0, 0.0), r_rows[1]]))[0])
        self.assertFalse(compare.compare_text(g_real, make_real_pf([(1, 2.0, 0.0, 0.0, 1.0e5, 0.0, 0.0), r_rows[1]]))[0])
        # Mixed sign (-X, +RX) MUST FAIL
        self.assertFalse(compare.compare_text(g_real, make_real_pf([(1, -1.0, 0.0, 0.0, 1.0e5, 0.0, 0.0), r_rows[1]]))[0])
        # Degenerate cluster rotation passes; zeroing cluster X fails
        g_deg = make_real_pf(r_rows, deg=True)
        c_deg_rot = make_real_pf([
            (1, 0.6, 0.8, 0.0, 0.6e5, 1.6e5, 0.0),
            (2, 0.8, -0.6, 0.0, 0.8e5, -1.2e5, 0.0),
        ], deg=True)
        ok_deg, msg_deg = compare.compare_text(g_deg, c_deg_rot)
        self.assertTrue(ok_deg, msg_deg)
        c_deg_zero = make_real_pf([
            (1, 0.0, 0.0, 0.0, 1.0e5, 0.0, 0.0),
            (2, 0.0, 1.0, 0.0, 0.0, 2.0e5, 0.0),
        ], deg=True)
        self.assertFalse(compare.compare_text(g_deg, c_deg_zero)[0])

    # ---- QA Blocker 3: Modal & buckling .dat *NODE PRINT / *EL PRINT eigenmode sign reversals ----
    def test_text_dat_modal_and_buckling_print_eigenmode_sign_reversals(self):
        import math

        # 1. Modal frequency .dat with EIGENVALUE OUTPUT + linear & quadratic printouts for 2 modes
        def make_modal_dat(
            s1_u: float = 1.0,
            s1_s: float = 1.0,
            s1_rf: float = 1.0,
            s1_tf: float = 1.0,
            s1_e: float = 1.0,
            s2_u: float = 1.0,
            s2_s: float = 1.0,
            s_static: float | None = None,
        ) -> bytes:
            w1, w2 = 1000.0, 2500.0
            hz1, hz2 = w1 / (2.0 * math.pi), w2 / (2.0 * math.pi)
            parts = [
                "     E I G E N V A L U E   O U T P U T\n\n"
                " MODE NO      EIGENVALUE                      FREQUENCY\n"
                "                                      REAL PART            IMAGINARY PART\n"
                "                                 (RAD/TIME)      (CYCLES/TIME)   (RAD/TIME)\n\n"
                f"      1   {w1 * w1:14.7E}   {w1:14.7E}   {hz1:14.7E}   {0.0:14.7E}\n"
                f"      2   {w2 * w2:14.7E}   {w2:14.7E}   {hz2:14.7E}   {0.0:14.7E}\n\n",
                f" displacements (vx,vy,vz) for set MODE1 and time  {hz1:14.7E}\n\n"
                f"         1  {1.25 * s1_u:13.6E} {-0.50 * s1_u:13.6E}  {0.0:13.6E}\n\n",
                f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  {hz1:14.7E}\n\n"
                f"         1   1  {4.50e5 * s1_s:13.6E} {-1.20e5 * s1_s:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n",
                f" forces (fx,fy,fz) for set NFIX and time  {hz1:14.7E}\n\n"
                f"         1  {3.20e2 * s1_rf:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n",
                f" total force (fx,fy,fz) for set NFIX and time  {hz1:14.7E}\n\n"
                f"        {3.20e2 * s1_tf:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n",
                f" internal energy (elem, integ.pnt.,energy) for set EALL and time  {hz1:14.7E}\n\n"
                f"         1   1  {8.75 * s1_e:13.6E}\n\n",
                f" displacements (vx,vy,vz) for set NALL and time  {hz2:14.7E}\n\n"
                f"         1  {2.00 * s2_u:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n",
                f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  {hz2:14.7E}\n\n"
                f"         1   1  {7.00e5 * s2_s:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n",
            ]
            if s_static is not None:
                parts.append(
                    f"\n displacements (vx,vy,vz) for set NALL and time  {1.0:14.7E}\n\n"
                    f"         1  {5.00 * s_static:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n"
                )
            return "".join(parts).encode("ascii")

        g_mod = make_modal_dat()
        # Consistent -1 across all linear fields of mode 1 (including set named MODE1) while mode 2 stays +1 passes
        ok_m1, msg_m1 = compare.compare_text(g_mod, make_modal_dat(s1_u=-1, s1_s=-1, s1_rf=-1, s1_tf=-1, s1_e=1, s2_u=1, s2_s=1))
        self.assertTrue(ok_m1, msg_m1)
        # Inconsistent sign between displacement and stress (or total force) of mode 1 MUST FAIL
        ok_inc1, msg_inc1 = compare.compare_text(g_mod, make_modal_dat(s1_u=-1, s1_s=1, s1_rf=-1, s1_tf=-1))
        self.assertFalse(ok_inc1)
        self.assertIn("inconsistent eigenvector sign", msg_inc1)
        self.assertFalse(compare.compare_text(g_mod, make_modal_dat(s1_u=-1, s1_s=-1, s1_rf=-1, s1_tf=1))[0])
        # Flipping quadratic internal energy MUST FAIL even when linear fields flipped
        self.assertFalse(compare.compare_text(g_mod, make_modal_dat(s1_u=-1, s1_s=-1, s1_rf=-1, s1_tf=-1, s1_e=-1))[0])
        # Subsequent static step at time 1.0 (not matching any eigenfrequency) MUST NOT allow sign flip
        g_mod_st = make_modal_dat(s_static=1.0)
        self.assertTrue(compare.compare_text(g_mod_st, make_modal_dat(s1_u=-1, s1_s=-1, s1_rf=-1, s1_tf=-1, s_static=1.0))[0])
        self.assertFalse(compare.compare_text(g_mod_st, make_modal_dat(s_static=-1.0))[0])

        # 2. Buckling .dat: preload static step BEFORE BUCKLING FACTOR OUTPUT + buckling mode printouts
        def make_buckle_dat(s_pre: float = 1.0, s_bu: float = 1.0, s_bs: float = 1.0) -> bytes:
            bf = 12.5
            return (
                f" displacements (vx,vy,vz) for set NALL and time  {1.0:14.7E}\n\n"
                f"         1  {0.25 * s_pre:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n"
                "     B U C K L I N G   F A C T O R   O U T P U T\n\n"
                " MODE NO       BUCKLING\n"
                "                FACTOR\n\n"
                f"      1   {bf:14.7E}\n\n"
                f" displacements (vx,vy,vz) for set NALL and time  {bf:14.7E}\n\n"
                f"         1  {1.00 * s_bu:13.6E} {-0.50 * s_bu:13.6E}  {0.0:13.6E}\n\n"
                f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  {bf:14.7E}\n\n"
                f"         1   1  {2.00e4 * s_bs:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n"
            ).encode("ascii")

        g_bk = make_buckle_dat()
        ok_bk, msg_bk = compare.compare_text(g_bk, make_buckle_dat(s_pre=1.0, s_bu=-1.0, s_bs=-1.0))
        self.assertTrue(ok_bk, msg_bk)
        self.assertFalse(compare.compare_text(g_bk, make_buckle_dat(s_pre=-1.0, s_bu=1.0, s_bs=1.0))[0])
        self.assertFalse(compare.compare_text(g_bk, make_buckle_dat(s_pre=1.0, s_bu=-1.0, s_bs=1.0))[0])

        # 3. Explicit 'mode' headers without EIGENVALUE OUTPUT table
        def make_explicit_mode_dat(su: float = 1.0, ss: float = 1.0, se: float = 1.0) -> bytes:
            return (
                " displacements (vx,vy,vz) for set NALL and mode 1\n\n"
                f"         1  {1.50 * su:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n"
                " strains (elem, integ.pnt.,exx,eyy,ezz,exy,exz,eyz) for set EALL and mode 1\n\n"
                f"         1   1  {3.00e-3 * ss:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n"
                " internal energy (elem, integ.pnt.,energy) for set EALL and mode 1\n\n"
                f"         1   1  {4.00 * se:13.6E}\n"
            ).encode("ascii")

        g_em = make_explicit_mode_dat()
        self.assertTrue(compare.compare_text(g_em, make_explicit_mode_dat(su=-1.0, ss=-1.0, se=1.0))[0])
        self.assertFalse(compare.compare_text(g_em, make_explicit_mode_dat(su=-1.0, ss=1.0, se=1.0))[0])
        self.assertFalse(compare.compare_text(g_em, make_explicit_mode_dat(su=-1.0, ss=-1.0, se=-1.0))[0])

        # 4. Pure non-modal static .dat MUST reject sign flip
        g_st = (
            " displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            "         1   1.000000E+00   0.000000E+00   0.000000E+00\n"
        ).encode("ascii")
        c_st_neg = g_st.replace(b" 1.000000E+00", b"-1.000000E+00")
        self.assertFalse(compare.compare_text(g_st, c_st_neg)[0])

    # ---- QA Blocker 4: GUI 3.0s redraw settle window after immediate popup dismissal ----
    def test_gui_wait_quiescent_3s_redraw_window_after_popup_dismissal(self):
        def make_virtual_clock():
            now = [0.0]

            def mono():
                return now[0]

            def slp(dt):
                now[0] += max(0.0, float(dt))

            return now, mono, slp

        # 1. Full Session.menu(): popup opens, mouseup dismisses popup at t=0.05s (restoring pre_menu),
        #    compliant background redraw completes at t=2.40s -> shot after menu captures b"redrawn".
        now, mono, slp = make_virtual_clock()
        sess = object.__new__(gui_sessions.Session)
        sess.has_ds = True
        sess.term = mock.Mock(poll=lambda: None)
        sess.xvfb = mock.Mock(poll=lambda: None)
        sess.display_failed = False
        state = {"phase": "idle", "release_t": None}

        def fake_xdo(*args):
            if args == ("mousedown", 1):
                state["phase"] = "menu_open"
            elif args[0] == "mousemove" and state["phase"] == "menu_open":
                state["phase"] = f"hover_{args[1]}_{args[2]}"
            elif args == ("mouseup", 1):
                state["phase"] = "released"
                state["release_t"] = now[0]
            return mock.Mock(returncode=0, stdout="", stderr="")

        def fake_hash():
            ph = state["phase"]
            if ph == "idle":
                return b"pre_menu_scene"
            if ph == "menu_open":
                return b"menu_open"
            if ph.startswith("hover_"):
                return ph.encode("ascii")
            dt = now[0] - state["release_t"]
            if dt < 0.05:
                return b"hover_last"
            if dt < 2.40:
                return b"pre_menu_scene"  # popup immediately dismissed; old scene exposed during 2.4s redraw
            return b"redrawn_scene"

        sess.xdo = fake_xdo
        sess._frame_hash = fake_hash
        with mock.patch.object(gui_sessions.time, "monotonic", side_effect=mono), \
             mock.patch.object(gui_sessions.time, "sleep", side_effect=slp):
            sess.menu("Viewing", "Toggle Element Edges")
        elapsed_after_release = now[0] - state["release_t"]
        self.assertGreaterEqual(elapsed_after_release, 3.0)
        self.assertLessEqual(elapsed_after_release, 3.5)
        self.assertEqual(fake_hash(), b"redrawn_scene")

        # 2. Direct wait_quiescent(1.2, before=b"menu_open") where popup dismissal produces an arbitrary
        #    intermediate frame b"popup_dismissed" at t=0.05s and redraw finishes at t=2.40s
        now2, mono2, slp2 = make_virtual_clock()
        sess2 = object.__new__(gui_sessions.Session)
        sess2.term = mock.Mock(poll=lambda: None)
        sess2.xvfb = mock.Mock(poll=lambda: None)
        sess2.display_failed = False

        def fake_hash_two_stage():
            if now2[0] < 0.05:
                return b"menu_open"
            if now2[0] < 2.40:
                return b"popup_dismissed"
            return b"redrawn_2400ms"

        sess2._frame_hash = fake_hash_two_stage
        with mock.patch.object(gui_sessions.time, "monotonic", side_effect=mono2), \
             mock.patch.object(gui_sessions.time, "sleep", side_effect=slp2):
            ok2 = sess2.wait_quiescent(1.2, before=b"menu_open")
        self.assertTrue(ok2)
        self.assertGreaterEqual(now2[0], 3.0)
        self.assertEqual(fake_hash_two_stage(), b"redrawn_2400ms")

        # 3. Boundary redraw finishing at t=2.95s still waits for stable=2 polls past 3.0s
        now3, mono3, slp3 = make_virtual_clock()
        sess3 = object.__new__(gui_sessions.Session)
        sess3.term = mock.Mock(poll=lambda: None)
        sess3.xvfb = mock.Mock(poll=lambda: None)
        sess3.display_failed = False
        sess3._frame_hash = lambda: b"popup_dismissed" if now3[0] < 2.95 else b"redrawn_2950ms"
        with mock.patch.object(gui_sessions.time, "monotonic", side_effect=mono3), \
             mock.patch.object(gui_sessions.time, "sleep", side_effect=slp3):
            ok3 = sess3.wait_quiescent(1.2, max_wait=3.5, before=b"menu_open")
        self.assertTrue(ok3)
        self.assertGreaterEqual(now3[0], 3.25)
        self.assertLessEqual(now3[0], 3.55)
        self.assertEqual(sess3._frame_hash(), b"redrawn_2950ms")

        # 4. Early cgx exit during 3.0s wait aborts promptly without burning the full window
        now4, mono4, slp4 = make_virtual_clock()
        sess4 = object.__new__(gui_sessions.Session)
        sess4.term = mock.Mock(poll=lambda: 1 if now4[0] >= 0.2 else None)
        sess4.xvfb = mock.Mock(poll=lambda: None)
        sess4.display_failed = False
        sess4._frame_hash = lambda: b"popup_dismissed"
        with mock.patch.object(gui_sessions.time, "monotonic", side_effect=mono4), \
             mock.patch.object(gui_sessions.time, "sleep", side_effect=slp4):
            ok4 = sess4.wait_quiescent(1.2, max_wait=3.5, before=b"menu_open")
        self.assertFalse(ok4)
        self.assertLess(now4[0], 0.5)

    def test_text_dat_eigenvalue_number_heading_modal_and_buckling(self):
        """Track CalculiX's separate 'E I G E N V A L U E    N U M B E R <k>' heading above
        modal/buckling *NODE PRINT / *EL PRINT blocks whose headers print analysis time."""
        import math

        # 1. Preload static + *FREQUENCY with EIGENVALUE NUMBER headings (f_ctl_spring1_mass_frequency style)
        def make_freq_eig_num_dat(
            s_pre: float = 1.0,
            s1_u: float = 1.0,
            s1_s: float = 1.0,
            s1_e: float = 1.0,
            s2_u: float = 1.0,
            s2_s: float = 1.0,
            s_post_step: float | None = None,
            s_post_notime: float | None = None,
            eig1_num: int = 1,
        ) -> bytes:
            w1, w2 = 1000.0, 2500.0
            hz1, hz2 = w1 / (2.0 * math.pi), w2 / (2.0 * math.pi)
            parts = [
                f" displacements (vx,vy,vz) for set NALL and time  {1.0:14.7E}\n\n"
                f"         1  {0.25 * s_pre:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n",
                "     E I G E N V A L U E   O U T P U T\n\n"
                " MODE NO      EIGENVALUE                      FREQUENCY\n"
                "                                      REAL PART            IMAGINARY PART\n"
                "                                 (RAD/TIME)      (CYCLES/TIME)   (RAD/TIME)\n\n"
                f"      1   {w1 * w1:14.7E}   {w1:14.7E}   {hz1:14.7E}   {0.0:14.7E}\n"
                f"      2   {w2 * w2:14.7E}   {w2:14.7E}   {hz2:14.7E}   {0.0:14.7E}\n\n",
                f"     E I G E N V A L U E    N U M B E R   {eig1_num:3d}\n\n"
                f" displacements (vx,vy,vz) for set NALL and time  {1.0:14.7E}\n\n"
                f"         1  {1.25 * s1_u:13.6E} {-0.50 * s1_u:13.6E}  {0.0:13.6E}\n\n"
                f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  {1.0:14.7E}\n\n"
                f"         1   1  {4.50e5 * s1_s:13.6E} {-1.20e5 * s1_s:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n"
                f" internal energy (elem, integ.pnt.,energy) for set EALL and time  {1.0:14.7E}\n\n"
                f"         1   1  {8.75 * s1_e:13.6E}\n\n",
                "     E I G E N V A L U E    N U M B E R     2\n\n"
                f" displacements (vx,vy,vz) for set NALL and time  {1.0:14.7E}\n\n"
                f"         1  {2.00 * s2_u:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n"
                f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  {1.0:14.7E}\n\n"
                f"         1   1  {7.00e5 * s2_s:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n",
            ]
            if s_post_step is not None:
                parts.append(
                    "\n     S T E P     3\n\n"
                    f" displacements (vx,vy,vz) for set NALL and time  {1.0:14.7E}\n\n"
                    f"         1  {5.00 * s_post_step:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n"
                )
            if s_post_notime is not None:
                parts.append(
                    f"\n displacements (vx,vy,vz) for set NALL and time  {2.0:14.7E}\n\n"
                    f"         1  {5.00 * s_post_notime:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n"
                )
            return "".join(parts).encode("ascii")

        g_fr = make_freq_eig_num_dat()
        # Consistent -1 across all linear fields of mode 1 while mode 2 and static preload stay +1
        ok1, msg1 = compare.compare_text(g_fr, make_freq_eig_num_dat(s1_u=-1, s1_s=-1, s1_e=1, s2_u=1, s2_s=1))
        self.assertTrue(ok1, msg1)
        # Mode 2 flipped independently while mode 1 stays +1
        ok2, msg2 = compare.compare_text(g_fr, make_freq_eig_num_dat(s1_u=1, s1_s=1, s2_u=-1, s2_s=-1))
        self.assertTrue(ok2, msg2)
        # Inconsistent sign between displacement and stress of mode 1 MUST FAIL
        ok_inc, msg_inc = compare.compare_text(g_fr, make_freq_eig_num_dat(s1_u=-1, s1_s=1))
        self.assertFalse(ok_inc)
        self.assertIn("inconsistent eigenvector sign", msg_inc)
        # Flipping quadratic internal energy MUST FAIL
        self.assertFalse(compare.compare_text(g_fr, make_freq_eig_num_dat(s1_u=-1, s1_s=-1, s1_e=-1))[0])
        # Flipping preload static step MUST FAIL
        self.assertFalse(compare.compare_text(g_fr, make_freq_eig_num_dat(s_pre=-1))[0])
        # Wrong eigenvalue number in heading MUST FAIL
        self.assertFalse(compare.compare_text(g_fr, make_freq_eig_num_dat(eig1_num=9))[0])
        # Subsequent non-eigenvalue step after S T E P heading (even at identical analysis time 1.0) MUST FAIL if flipped
        g_post_step = make_freq_eig_num_dat(s_post_step=1.0)
        self.assertTrue(compare.compare_text(g_post_step, make_freq_eig_num_dat(s1_u=-1, s1_s=-1, s_post_step=1.0))[0])
        self.assertFalse(compare.compare_text(g_post_step, make_freq_eig_num_dat(s_post_step=-1.0))[0])
        # Subsequent static step without S T E P heading at new analysis time 2.0 MUST FAIL if flipped
        g_post_t2 = make_freq_eig_num_dat(s_post_notime=1.0)
        self.assertTrue(compare.compare_text(g_post_t2, make_freq_eig_num_dat(s2_u=-1, s2_s=-1, s_post_notime=1.0))[0])
        self.assertFalse(compare.compare_text(g_post_t2, make_freq_eig_num_dat(s_post_notime=-1.0))[0])

        # 2. Buckling .dat with EIGENVALUE NUMBER headings (f_dyn_buckle_params / f_dyn_buckle_basic style)
        def make_buckle_eig_num_dat(
            s1_u: float = 1.0,
            s1_s: float = 1.0,
            s2_u: float = 1.0,
            s2_s: float = 1.0,
            s_post: float | None = None,
        ) -> bytes:
            parts = [
                "     B U C K L I N G   F A C T O R   O U T P U T\n\n"
                " MODE NO       BUCKLING\n"
                "                FACTOR\n\n"
                f"      1   {12.5:14.7E}\n"
                f"      2   {48.2:14.7E}\n\n",
                "     E I G E N V A L U E    N U M B E R     1\n\n"
                f" displacements (vx,vy,vz) for set N1 and time  {1.0:14.7E}\n\n"
                f"       100  {1.00 * s1_u:13.6E} {-0.50 * s1_u:13.6E}  {0.0:13.6E}\n\n"
                f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  {1.0:14.7E}\n\n"
                f"         1   1  {2.00e4 * s1_s:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n\n",
                "     E I G E N V A L U E    N U M B E R     2\n\n"
                f" displacements (vx,vy,vz) for set N1 and time  {1.0:14.7E}\n\n"
                f"       100  {0.75 * s2_u:13.6E}  {0.25 * s2_u:13.6E}  {0.0:13.6E}\n\n"
                f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time  {1.0:14.7E}\n\n"
                f"         1   1  {3.50e4 * s2_s:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n",
            ]
            if s_post is not None:
                parts.append(
                    "\n     S T A T I C   A N A L Y S I S\n\n"
                    f" displacements (vx,vy,vz) for set N1 and time  {1.0:14.7E}\n\n"
                    f"       100  {4.00 * s_post:13.6E}  {0.0:13.6E}  {0.0:13.6E}\n"
                )
            return "".join(parts).encode("ascii")

        g_bk = make_buckle_eig_num_dat()
        ok_bk, msg_bk = compare.compare_text(g_bk, make_buckle_eig_num_dat(s1_u=-1, s1_s=-1, s2_u=1, s2_s=1))
        self.assertTrue(ok_bk, msg_bk)
        self.assertFalse(compare.compare_text(g_bk, make_buckle_eig_num_dat(s1_u=-1, s1_s=1))[0])
        g_bk_post = make_buckle_eig_num_dat(s_post=1.0)
        self.assertTrue(compare.compare_text(g_bk_post, make_buckle_eig_num_dat(s1_u=-1, s1_s=-1, s_post=1.0))[0])
        self.assertFalse(compare.compare_text(g_bk_post, make_buckle_eig_num_dat(s_post=-1.0))[0])

    def test_text_steady_state_participation_factors_for_frequency(self):
        """Steady-state PARTICIPATION FACTORS FOR FREQUENCY preserves leading frequency
        column(s) unsigned while checking consistent sign invariance and per-column scales."""
        import math

        # 1. Spaced heading, nherm=1 (freq, pf_re, pf_im) + SSD physical displacement at eigenfreq (f_dyn_ssd_amp_complex style)
        w1, w2 = 1.0e5, 2.0e5
        hz1, hz2 = w1 / (2.0 * math.pi), w2 / (2.0 * math.pi)

        def make_ssd_nherm1(
            rows: list[tuple[int, float, float, float]],
            u_sign: float = 1.0,
        ) -> bytes:
            body = "\n".join(
                f"   {m:4d}   {fr:14.7E}   {pr:14.7E}   {pi:14.7E}"
                for m, fr, pr, pi in rows
            )
            return (
                "     E I G E N V A L U E   O U T P U T\n\n"
                " MODE NO      EIGENVALUE                      FREQUENCY\n"
                "                                      REAL PART            IMAGINARY PART\n"
                "                                 (RAD/TIME)      (CYCLES/TIME)   (RAD/TIME)\n\n"
                f"      1   {w1 * w1:14.7E}   {w1:14.7E}   {hz1:14.7E}   {0.0:14.7E}\n"
                f"      2   {w2 * w2:14.7E}   {w2:14.7E}   {hz2:14.7E}   {0.0:14.7E}\n\n"
                f"     P A R T I C I P A T I O N   F A C T O R S   F O R   F R E Q U E N C Y   {hz1:14.7E}\n\n"
                " MODE NO         FREQUENCY                FACTOR\n"
                "                                    REAL PART   IMAGINARY PART\n\n"
                f"{body}\n\n"
                f" displacements (vx,vy,vz) for set N1 and time  {hz1:14.7E}\n\n"
                f"       100  {1.25e-2 * u_sign:13.6E} {-3.40e-3 * u_sign:13.6E}  {0.0:13.6E}\n"
            ).encode("ascii")

        rows1 = [
            (1, 1.4500000e5, 8.0000000e-1, -6.0000000e-1),
            (2, 2.3000000e5, -5.0000000e-2, 2.5000000e-2),
        ]
        g1 = make_ssd_nherm1(rows1)
        # Consistent sign flip on mode 1 participation components with frequency UNSIGNED passes
        c1_flip = make_ssd_nherm1([
            (1, 1.4500000e5, -8.0000000e-1, 6.0000000e-1),
            rows1[1],
        ])
        ok1, msg1 = compare.compare_text(g1, c1_flip, name="f_dyn_ssd_amp_complex.dat")
        self.assertTrue(ok1, msg1)
        # Negating the leading frequency column MUST FAIL
        self.assertFalse(compare.compare_text(g1, make_ssd_nherm1([
            (1, -1.4500000e5, -8.0000000e-1, 6.0000000e-1),
            rows1[1],
        ]))[0])
        # Mixed sign across real/imag participation components MUST FAIL
        self.assertFalse(compare.compare_text(g1, make_ssd_nherm1([
            (1, 1.4500000e5, -8.0000000e-1, -6.0000000e-1),
            rows1[1],
        ]))[0])
        # Complex 90-degree phase rotation (not ±1 sign) MUST FAIL
        self.assertFalse(compare.compare_text(g1, make_ssd_nherm1([
            (1, 1.4500000e5, 6.0000000e-1, 8.0000000e-1),
            rows1[1],
        ]))[0])
        # Zeroing or doubling participation factors MUST FAIL despite 145 kHz frequency
        self.assertFalse(compare.compare_text(g1, make_ssd_nherm1([(m, fr, 0.0, 0.0) for m, fr, _, _ in rows1]))[0])
        self.assertFalse(compare.compare_text(g1, make_ssd_nherm1([(m, fr, 2.0 * pr, 2.0 * pi) for m, fr, pr, pi in rows1]))[0])
        # Steady-state physical displacement (even evaluated at eigenfrequency hz1) MUST NOT flip sign
        self.assertFalse(compare.compare_text(g1, make_ssd_nherm1(rows1, u_sign=-1.0))[0])

        # 2. Unspaced heading, nherm=0 (2 leading frequency cols: freq_re, freq_im, then pf_re, pf_im)
        def make_ssd_nherm0(rows: list[tuple[int, float, float, float, float]]) -> bytes:
            body = "\n".join(
                f"   {m:4d}   {fr:14.7E}   {fi:14.7E}   {pr:14.7E}   {pi:14.7E}"
                for m, fr, fi, pr, pi in rows
            )
            return (
                "     PARTICIPATION FACTORS FOR FREQUENCY   5.0000000E+03\n\n"
                " MODE NO         FREQUENCY                   FACTOR\n"
                "            REAL PART   IMAGINARY PART    REAL PART   IMAGINARY PART\n\n"
                f"{body}\n"
            ).encode("ascii")

        rows0 = [
            (1, 1.3000000e4, 1.2500000e1, 9.9800000e-1, 1.0000000e-2),
            (2, 1.4500000e5, -4.5000000e1, 5.0000000e-2, -3.0000000e-2),
        ]
        g0 = make_ssd_nherm0(rows0)
        ok0, msg0 = compare.compare_text(g0, make_ssd_nherm0([
            (1, 1.3000000e4, 1.2500000e1, -9.9800000e-1, -1.0000000e-2),
            rows0[1],
        ]))
        self.assertTrue(ok0, msg0)
        # Negating freq_re or freq_im MUST FAIL
        self.assertFalse(compare.compare_text(g0, make_ssd_nherm0([
            (1, -1.3000000e4, 1.2500000e1, -9.9800000e-1, -1.0000000e-2),
            rows0[1],
        ]))[0])
        self.assertFalse(compare.compare_text(g0, make_ssd_nherm0([
            (1, 1.3000000e4, -1.2500000e1, -9.9800000e-1, -1.0000000e-2),
            rows0[1],
        ]))[0])
        # Zeroing genuine non-zero freq_im or zeroing/doubling participation factors MUST FAIL
        self.assertFalse(compare.compare_text(g0, make_ssd_nherm0([(m, fr, 0.0, pr, pi) for m, fr, _, pr, pi in rows0]))[0])
        self.assertFalse(compare.compare_text(g0, make_ssd_nherm0([(m, fr, fi, 0.0, 0.0) for m, fr, fi, _, _ in rows0]))[0])
        self.assertFalse(compare.compare_text(g0, make_ssd_nherm0([(m, fr, fi, 2.0 * pr, 2.0 * pi) for m, fr, fi, pr, pi in rows0]))[0])

        # 3. 2-column real-only (freq, pf) table
        def make_ssd_real(rows: list[tuple[int, float, float]]) -> bytes:
            body = "\n".join(f"   {m:4d}   {fr:14.7E}   {pf:14.7E}" for m, fr, pf in rows)
            return (
                "     P A R T I C I P A T I O N   F A C T O R S   F O R   F R E Q U E N C Y   5.0000000E+03\n\n"
                " MODE NO         FREQUENCY         FACTOR\n\n"
                f"{body}\n"
            ).encode("ascii")

        g_r = make_ssd_real([(1, 1.45e5, 0.75), (2, 2.30e5, -0.25)])
        self.assertTrue(compare.compare_text(g_r, make_ssd_real([(1, 1.45e5, -0.75), (2, 2.30e5, -0.25)]))[0])
        self.assertFalse(compare.compare_text(g_r, make_ssd_real([(1, -1.45e5, -0.75), (2, 2.30e5, -0.25)]))[0])
        self.assertFalse(compare.compare_text(g_r, make_ssd_real([(1, 1.45e5, 0.0), (2, 2.30e5, 0.0)]))[0])
        self.assertFalse(compare.compare_text(g_r, make_ssd_real([(1, 1.45e5, 1.50), (2, 2.30e5, -0.50)]))[0])


class TestStageAMustFixRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stage-a-fixes-"))
        self.sub = self.tmp / "sub"
        self.ref = self.tmp / "ref"
        self.models = self.tmp / "models"
        for d in (self.sub, self.ref, self.models):
            d.mkdir()
        self.roots = (str(self.sub), str(self.ref), str(self.models))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def _make_stm(nasym: int, nzs: tuple[int, int, int], irow: list[int], jq: list[int],
                  icol: list[int], ad: list[float], au: list[float]) -> bytes:
        return b"".join([
            struct.pack("<4i", nasym, *nzs),
            struct.pack(f"<{len(irow)}i", *irow) if irow else b"",
            struct.pack(f"<{len(jq)}i", *jq),
            struct.pack(f"<{len(icol)}i", *icol) if icol else b"",
            struct.pack(f"<{len(ad)}d", *ad) if ad else b"",
            struct.pack(f"<{len(au)}d", *au) if au else b"",
        ])

    @unittest.skipUnless(shutil.which("convert") and shutil.which("compare") and shutil.which("identify"), "ImageMagick required")
    def test_f01_gui_commandline_rejects_blank_and_frozen_accepts_edit_and_oracle(self):
        import os
        import subprocess

        gdir = self.tmp / "gold_cl"
        cdir = self.tmp / "cand_cl"
        gdir.mkdir()
        cdir.mkdir()
        # 1600x900 Xvfb canvas with 784x672 cgx window at (0,0) and bottom command-line strip (y=648..672)
        base_args = [
            "convert", "-size", "1600x900", "xc:black",
            "-fill", "white", "-draw", "rectangle 0,0 783,671",
            "-fill", "rgb(180,180,200)", "-draw", "rectangle 220,140 680,480",
            "-fill", "rgb(245,245,245)", "-draw", "rectangle 0,648 783,671",
        ]
        blank_p = self.tmp / "blank.png"
        typed_p = self.tmp / "typed.png"
        edited_p = self.tmp / "edited.png"
        aa_typed_p = self.tmp / "aa_typed.png"
        aa_edited_p = self.tmp / "aa_edited.png"
        subprocess.run([*base_args, str(blank_p)], check=True)
        # Draw crisp synthetic command-line glyph blocks for "ds 5 e 17" (9 glyphs) vs "ds 5 e 7" (8 glyphs)
        typed_glyphs = " ".join(f"rectangle {12 + i * 10},654 {18 + i * 10},666" for i in range(9))
        edited_glyphs = " ".join(f"rectangle {12 + i * 10},654 {18 + i * 10},666" for i in range(7)) + " rectangle 82,654 88,666"
        subprocess.run([*base_args, "-fill", "black", "-draw", typed_glyphs, str(typed_p)], check=True)
        subprocess.run([*base_args, "-fill", "black", "-draw", edited_glyphs, str(edited_p)], check=True)
        subprocess.run(["convert", str(typed_p), "-roll", "+1+0", "-blur", "0x0.6", str(aa_typed_p)], check=True)
        subprocess.run(["convert", str(edited_p), "-roll", "+1+0", "-blur", "0x0.6", str(aa_edited_p)], check=True)

        for d in (gdir, cdir):
            (d / "status").write_text("ok\n")
            (d / "exit").write_text("0\n")
            (d / "capture_errors").write_text("")
            (d / "inventory").write_text("")
            (d / "collided").write_text("")
            (d / "terminal.log").write_text("ready\n")
        shutil.copy(typed_p, gdir / "shot-10.png")
        shutil.copy(edited_p, gdir / "shot-12.png")

        orig_tool = gui_grade._tool
        env_path = os.environ.get("PATH", "/usr/bin:/bin")

        def _local_tool(args, cwd, host=True):
            return subprocess.run(
                args, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=60,
                env={"PATH": env_path, "HOME": cwd, "LC_ALL": "C"},
            )

        with mock.patch.object(gui_grade, "IMG_ENV_PATH", env_path), \
             mock.patch.object(gui_grade, "_tool", side_effect=_local_tool):
            # 1. Oracle (identical) MUST PASS
            shutil.copy(typed_p, cdir / "shot-10.png")
            shutil.copy(edited_p, cdir / "shot-12.png")
            res_oracle = gui_grade.judge("gui_commandline", gdir, cdir, ["shot-10.png", "shot-12.png"])
            self.assertTrue(res_oracle["pass"], res_oracle)

            # 2. Clean-room 1px-shifted & mildly blurred edit MUST PASS
            shutil.copy(aa_typed_p, cdir / "shot-10.png")
            shutil.copy(aa_edited_p, cdir / "shot-12.png")
            res_aa = gui_grade.judge("gui_commandline", gdir, cdir, ["shot-10.png", "shot-12.png"])
            self.assertTrue(res_aa["pass"], res_aa)

            # 3. Blank command line (both checkpoints blank) MUST FAIL despite <0.05% global diff
            shutil.copy(blank_p, cdir / "shot-10.png")
            shutil.copy(blank_p, cdir / "shot-12.png")
            res_blank = gui_grade.judge("gui_commandline", gdir, cdir, ["shot-10.png", "shot-12.png"])
            self.assertFalse(res_blank["pass"], res_blank)
            self.assertIn("command-line", res_blank["detail"])

            # 4. Static/frozen command line (ignores Left + BackSpace edit) MUST FAIL
            shutil.copy(typed_p, cdir / "shot-10.png")
            shutil.copy(typed_p, cdir / "shot-12.png")
            res_frozen = gui_grade.judge("gui_commandline", gdir, cdir, ["shot-10.png", "shot-12.png"])
            self.assertFalse(res_frozen["pass"], res_frozen)
            self.assertIn("update on edit", res_frozen["detail"])
        self.assertIsNotNone(orig_tool)

    def test_f02_safe_collect_collects_modified_existing_files_and_meshcmp_supports_fbb(self):
        work = self.tmp / "gui_save_work"
        out = self.tmp / "gui_save_out"
        work.mkdir()
        out.mkdir()
        (work / "work.fbd").write_text("PNT P1 0 0 0\n")
        before = gui_sessions.snapshot(work)
        # Simulate cgx save moving existing work.fbd -> work.fbb and writing updated work.fbd
        (work / "work.fbb").write_text("PNT P1 0 0 0\n")
        (work / "work.fbd").write_text("PNT P1 0 0 0\nPNT P2 10 0 0\n")
        gui_sessions.safe_collect(work, before, out)
        inv = (out / "inventory").read_text().splitlines()
        self.assertIn("work.fbd", inv)
        self.assertIn("work.fbb", inv)
        # Both modified pre-existing work.fbd AND new work.fbb must be collected for content grading
        self.assertTrue((out / "work.fbd").is_file())
        self.assertTrue((out / "work.fbb").is_file())
        self.assertEqual((out / "work.fbd").read_text(), "PNT P1 0 0 0\nPNT P2 10 0 0\n")
        self.assertEqual((out / "work.fbb").read_text(), "PNT P1 0 0 0\n")

        # inspect meshcmp must compare .fbb backup files using FBD structural logic
        (self.ref / "all.fbb").write_text("PNT P1 0.0 0.0 0.0\nPNT P2 10.0 0.0 0.0\nLINE L1 P1 P2 4\n")
        (self.sub / "all.fbb").write_text("PNT P2 10.0 0.0 0.0\nPNT P1 0.0 0.0 0.0\nLINE L1 P1 P2 4\n")
        rc, out_b, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "all.fbb"), str(self.ref / "all.fbb")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc, 0, out_b)
        self.assertIn(b"MATCH:", out_b)

        (self.sub / "all.fbb").write_text("PNT P1 0.0 0.0 0.0\n")
        rc_bad, out_bad, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "all.fbb"), str(self.ref / "all.fbb")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_bad, 1, out_bad)
        self.assertIn(b"DIFF:", out_bad)

    def test_f03_dof_exact_structured_comparator_and_graded_jsonl(self):
        import json

        gold_dof = b"1.1\n1.2\n1.3\n240.1\n240.2\n240.3\n"
        self.assertTrue(compare.compare("f_dyn_freq_matstor.dof", gold_dof, gold_dof)[0])
        # Replacing a single .1 with .2 (or all .1 with .2) MUST FAIL
        cand_one = gold_dof.replace(b"240.1", b"240.2", 1)
        ok_one, msg_one = compare.compare("f_dyn_freq_matstor.dof", gold_dof, cand_one)
        self.assertFalse(ok_one)
        self.assertIn("240.2", msg_one)

        cand_all = gold_dof.replace(b".1\n", b".2\n")
        self.assertFalse(compare.compare("f_dyn_freq_matstor.dof", gold_dof, cand_all)[0])
        # Reordering rows MUST FAIL
        cand_swap = b"1.2\n1.1\n1.3\n240.1\n240.2\n240.3\n"
        self.assertFalse(compare.compare("f_dyn_freq_matstor.dof", gold_dof, cand_swap)[0])
        # Single-row 240.1 vs 240.2 MUST FAIL
        self.assertFalse(compare.compare("job.dof", b"240.1\n", b"240.2\n")[0])
        # output_kind promotes legacy 'text' kind for .dof to 'dof'
        self.assertEqual(compare.output_kind("x.dof", {"kinds": {"x.dof": "text"}}), "dof")

        # Every .dof entry in graded.jsonl must declare kind 'dof'
        graded_path = VERIFIER_DIR / "data" / "graded.jsonl"
        dof_count = 0
        for raw in graded_path.read_text().splitlines():
            if not raw.strip():
                continue
            row = json.loads(raw)
            kinds = row.get("kinds", {})
            for name in row.get("graded") or []:
                if name.endswith(".dof"):
                    dof_count += 1
                    self.assertEqual(kinds.get(name), "dof", f"{row['id']}: {name} must have kind 'dof'")
        self.assertGreaterEqual(dof_count, 20)

    def test_f04_stm_binary_comparator_and_nonexempt_binaries(self):
        # Symmetric 3x3 sparse stiffness matrix: jq=[1,2,3,3], icol=[1,1,0], irow=[2,3], ad=[10,20,30], au=[-5,-6]
        gold = self._make_stm(0, (2, 2, 2), [2, 3], [1, 2, 3, 3], [1, 1, 0], [10.0, 20.0, 30.0], [-5.0, -6.0])
        self.assertTrue(compare.gradable_binary("f_sens_rw_write.stm", gold))
        self.assertIn(".stm", grade.AUTO_GRADED_SUFFIXES)
        self.assertTrue(compare.compare("f_sens_rw_write.stm", gold, gold)[0])

        # Within-tolerance float perturbation passes
        cand_close = self._make_stm(0, (2, 2, 2), [2, 3], [1, 2, 3, 3], [1, 1, 0], [10.0001, 20.0, 30.0], [-5.0001, -6.0])
        self.assertTrue(compare.compare("f_sens_rw_write.stm", gold, cand_close)[0])

        # 1-byte dummy, empty, truncated, wrong header, wrong irow, wrong value ALL FAIL
        self.assertFalse(compare.compare("f_sens_rw_write.stm", gold, b"\x00")[0])
        self.assertFalse(compare.compare("f_sens_rw_write.stm", gold, b"")[0])
        self.assertFalse(compare.compare("f_sens_rw_write.stm", gold, gold[:-8])[0])
        bad_irow = self._make_stm(0, (2, 2, 2), [3, 2], [1, 2, 3, 3], [1, 1, 0], [10.0, 20.0, 30.0], [-5.0, -6.0])
        self.assertFalse(compare.compare("f_sens_rw_write.stm", gold, bad_irow)[0])
        bad_val = self._make_stm(0, (2, 2, 2), [2, 3], [1, 2, 3, 3], [1, 1, 0], [99.0, 20.0, 30.0], [-5.0, -6.0])
        self.assertFalse(compare.compare("f_sens_rw_write.stm", gold, bad_val)[0])

        # Realistic f_sens_rw_write scale (neq=360, nzs=8640 -> 109,460 bytes)
        big_gold = self._make_stm(
            0, (8640, 8640, 8640),
            [2] * 8640, [1] + [8641] * 360, [8640] + [0] * 359,
            [1.0] * 360, [0.5] * 8640,
        )
        self.assertEqual(len(big_gold), 109460)
        self.assertTrue(compare.compare("f_sens_rw_write.stm", big_gold, big_gold)[0])
        self.assertFalse(compare.compare("f_sens_rw_write.stm", big_gold, b"x")[0])

        # Asymmetric STM (nasym=1, au length 2*nzs2)
        asym = self._make_stm(1, (2, 2, 2), [2, 3], [1, 2, 3, 3], [1, 1, 0], [10.0, 20.0, 30.0], [-5.0, -6.0, -4.0, -7.0])
        self.assertTrue(compare.compare("asym.stm", asym, asym)[0])
        asym_bad = self._make_stm(1, (2, 2, 2), [2, 3], [1, 2, 3, 3], [1, 1, 0], [10.0, 20.0, 30.0], [-5.0, -6.0, -4.0, -99.0])
        self.assertFalse(compare.compare("asym.stm", asym, asym_bad)[0])

        # Private formats (.rout/.rin/.eig/.vwf) stay exempt, while unknown non-exempt binaries are compared
        self.assertTrue(compare.compare("job.rout", b"\x00GOLD", b"\x00CAND")[0])
        self.assertTrue(compare.compare("job.eig", b"\x00GOLD", b"\x00CAND")[0])
        self.assertTrue(compare.compare("job.vwf", b"\x00GOLD", b"\x00CAND")[0])
        self.assertFalse(compare.compare("job.bin", b"\x00GOLD", b"\x00CAND")[0])
        self.assertTrue(compare.compare("job.bin", b"\x00GOLD", b"\x00GOLD")[0])

    def test_f05_close_via_menu_never_falls_back_to_typed_quit(self):
        class FakeProc:
            def __init__(self):
                self.returncode = None
                self.terminated = False

            def poll(self):
                return self.returncode

            def terminate(self):
                self.terminated = True
                self.returncode = -15

            def wait(self, timeout=None):
                return self.returncode

            def kill(self):
                self.returncode = -9

        sess = object.__new__(gui_sessions.Session)
        sess.term = FakeProc()
        sess.xvfb = None
        sess.display = ":99"
        sess.has_ds = True
        sess.exited_early = False
        sess.display_failed = False
        xdo_calls = []
        cmd_calls = []
        sess.xdo = lambda *a: xdo_calls.append(a)
        sess.cmd = lambda *a, **k: cmd_calls.append((a, k))

        with mock.patch.object(gui_sessions, "QUIT_WAIT", 0.15), \
             mock.patch("subprocess.run"):
            code = sess.close(via_menu=True)
        self.assertIsNone(code)
        self.assertEqual(cmd_calls, [], "via_menu=True must never fall back to typed quit")
        self.assertTrue(any(c[0] == "mouseup" for c in xdo_calls))
        self.assertTrue(sess.term.terminated)

        # Typed quit sends cmd('quit', 0) once without a silent mid-wait second retry
        sess2 = object.__new__(gui_sessions.Session)
        sess2.term = FakeProc()
        sess2.xvfb = None
        sess2.display = ":99"
        sess2.has_ds = True
        sess2.exited_early = False
        sess2.display_failed = False
        cmd_calls2 = []
        sess2.cmd = lambda *a, **k: cmd_calls2.append((a, k))
        with mock.patch.object(gui_sessions, "QUIT_WAIT", 0.15), \
             mock.patch("subprocess.run"):
            code2 = sess2.close(via_menu=False)
        self.assertIsNone(code2)
        self.assertEqual(len(cmd_calls2), 1)

    def test_f06_frd_header_numeric_precision_enforced(self):
        gold_frd = (
            b"    1Cjob\n"
            b"    2C                  1                                     1\n"
            b" -1         1 0.00000E+00 0.00000E+00 0.00000E+00\n"
            b" -3\n"
            b"  100CL  101 1.000000000          1                     0    1           1\n"
            b" -4  DISP        4    1\n"
            b" -5  D1          1    2    1    0\n"
            b" -5  D2          1    2    2    0\n"
            b" -5  D3          1    2    3    0\n"
            b" -5  ALL         1    2    0    0    1ALL\n"
            b" -1         1 1.00000E+00 0.00000E+00 0.00000E+00\n"
            b" -3\n"
            b" 9999\n"
        )
        # Bare right-aligned '1' replacing '1.000000000' MUST FAIL
        cand_bare = gold_frd.replace(b" 1.000000000", b"           1")
        ok_bare, msg_bare = compare.compare("job.frd", gold_frd, cand_bare)
        self.assertFalse(ok_bare)
        self.assertIn("precision", msg_bare)

        # Truncated '1.00' replacing '1.000000000' MUST FAIL
        cand_trunc = gold_frd.replace(b" 1.000000000", b"        1.00")
        ok_trunc, msg_trunc = compare.compare("job.frd", gold_frd, cand_trunc)
        self.assertFalse(ok_trunc)
        self.assertIn("precision", msg_trunc)

        # Full-precision close value and signed zero normalization MUST PASS
        cand_ok = gold_frd.replace(b" 1.000000000", b" 1.000000001")
        self.assertTrue(compare.compare("job.frd", gold_frd, cand_ok)[0])

        gold_zero = gold_frd.replace(b" 1.000000000", b" 0.000000000")
        cand_negzero = gold_frd.replace(b" 1.000000000", b"-0.000000000")
        self.assertTrue(compare.compare("job.frd", gold_zero, cand_negzero)[0])

        # Fortran vs C scientific normalization in header MUST PASS
        gold_sci = gold_frd.replace(b" 1.000000000", b"0.123456E+03")
        cand_sci = gold_frd.replace(b" 1.000000000", b" 1.23456E+02")
        self.assertTrue(compare.compare("job.frd", gold_sci, cand_sci)[0])

    def test_f07_f08_and_cua_rubric_alignment(self):
        instr = (TASK_ROOT / "instruction.md").read_text()
        for pat in (r"\b20 seconds\b", r"\b3 seconds\b", r"\b10 seconds\b", r"\b12 lines\b"):
            self.assertIsNone(re.search(pat, instr), f"harness constant {pat!r} leaked in instruction.md")
        self.assertIn(".fbb", instr)

        s01 = (CUA_DIR / "sessions" / "01-open-results-contour-plots.toml").read_text()
        self.assertIn("5 DISP", s01)
        self.assertIn("6 STRESS", s01)
        self.assertIn("ten numbered step group rows", s01)

        s02 = (CUA_DIR / "sessions" / "02-deformed-shape-errors.toml").read_text()
        self.assertIn("restart both cleanly on `result.frd`", s02)
        self.assertIn("phase synchrony", s02)

        s18 = (CUA_DIR / "sessions" / "18-save-backup-reopen.toml").read_text()
        self.assertIn('id = "save_backup"', s18)
        self.assertIn('id = "command_line"', s18)
        self.assertIn("all.fbb", s18)

    @unittest.skipUnless(shutil.which("convert") and shutil.which("compare") and shutil.which("identify"), "ImageMagick required")
    def test_05_imgcmp_rejects_missing_ruler_and_missing_edges_accepts_aa_and_shift(self):
        import os
        import subprocess

        ref_png = self.ref / "v1.png"
        noruler_png = self.sub / "noruler.png"
        noedges_png = self.sub / "noedges.png"
        aa_png = self.sub / "aa.png"
        shift_png = self.sub / "shift.png"

        # Realistic 784x672 cgx hardcopy:
        # - bottom frame border line at y=608 (spanning drawing width x=174..774)
        # - scale ruler strictly ABOVE bottom frame line (y=588..598, x=560..740, ~240 px)
        # - shaded light-grey model body (x=260..660, y=180..420)
        # - black 1px model contour outlines around and across the model (~1800 px)
        base_cmds = [
            "convert", "-size", "784x672", "xc:white",
            # Bottom viewport frame border + left axes + bottom filename block
            "-stroke", "black", "-strokewidth", "1", "-fill", "none",
            "-draw", "line 174,608 774,608",
            "-draw", "line 30,600 80,600 line 30,600 30,565 line 30,600 55,580",
            "-stroke", "none", "-fill", "black",
            "-draw", "rectangle 300,636 480,652",
            # Shaded model body
            "-fill", "rgb(195,205,215)", "-draw", "rectangle 260,180 660,420",
        ]
        ruler_cmds = [
            "-stroke", "black", "-strokewidth", "1", "-fill", "none",
            "-draw", "line 560,594 740,594 line 560,586 560,594 line 620,588 620,594 line 680,588 680,594 line 740,586 740,594",
            "-stroke", "none", "-fill", "black",
            "-draw", "rectangle 625,576 675,584",
        ]
        edges_cmds = [
            "-stroke", "black", "-strokewidth", "1", "-fill", "none",
            "-draw", "rectangle 260,180 660,420",
            "-draw", "line 260,260 660,260 line 260,340 660,340 line 360,180 360,420 line 460,180 460,420 line 560,180 560,420",
        ]
        subprocess.run([*base_cmds, *ruler_cmds, *edges_cmds, str(ref_png)], check=True)
        subprocess.run([*base_cmds, *edges_cmds, str(noruler_png)], check=True)
        subprocess.run([*base_cmds, *ruler_cmds, str(noedges_png)], check=True)
        subprocess.run(["convert", str(ref_png), "-blur", "0x0.8", str(aa_png)], check=True)
        subprocess.run(["convert", str(ref_png), "-roll", "+1+1", str(shift_png)], check=True)

        with mock.patch.object(inspect_tool, "IMG_ENV_PATH", os.environ.get("PATH", "/usr/bin:/bin")):
            # Missing scale ruler (despite intact bottom frame line and <0.1% global diff) MUST FAIL
            rc_nr, out_nr, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(noruler_png), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_nr, 1, f"expected PIXEL_DIFF for noruler, got: {out_nr}")
            self.assertIn(b"PIXEL_DIFF", out_nr)
            self.assertIn(b"ruler", out_nr)

            # Missing model edges (despite intact shaded body and <0.5% global diff) MUST FAIL
            rc_ne, out_ne, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(noedges_png), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_ne, 1, f"expected PIXEL_DIFF for noedges, got: {out_ne}")
            self.assertIn(b"PIXEL_DIFF", out_ne)
            self.assertIn(b"contour", out_ne)

            # Mild antialiasing blur and 1px clean-room shift MUST PASS
            rc_aa, out_aa, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(aa_png), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_aa, 0, out_aa)
            self.assertIn(b"PIXEL_MATCH", out_aa)

            rc_sh, out_sh, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(shift_png), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_sh, 0, out_sh)
            self.assertIn(b"PIXEL_MATCH", out_sh)

    def test_aud001_rejects_non_newline_control_record_delimiters(self):
        # Exact AUD-001 repro on supplied block.frd fixture: replacing \n with \x0b (VT) MUST FAIL
        g_frd = (HARVEST_DIR / "features/gui/src/block.frd").read_bytes()
        c_vt = g_frd.replace(b"\n -1", b"\x0b -1")
        ok_frd, msg_frd = compare.compare("block.frd", g_frd, c_vt)
        self.assertFalse(ok_frd, msg_frd)
        # Replacing \n with \x0c (FF) or bare \r MUST also FAIL
        self.assertFalse(compare.compare("block.frd", g_frd, g_frd.replace(b"\n -1", b"\x0c -1"))[0])
        self.assertFalse(compare.compare("block.frd", g_frd, g_frd.replace(b"\n -1", b"\r -1"))[0])
        # CRLF line endings remain accepted
        self.assertTrue(compare.compare("block.frd", g_frd, g_frd.replace(b"\n", b"\r\n"))[0])

        # Exact AUD-001 repro on multiline .dat file
        g_dat = b" displacements for set NALL and time  1.0000000E+00\n\n       1  1.000000E-01  0.000000E+00  0.000000E+00\n       2  2.000000E-01  0.000000E+00  0.000000E+00\n"
        self.assertFalse(compare.compare("job.dat", g_dat, g_dat.replace(b"\n       2", b"\x0b       2"))[0])
        self.assertFalse(compare.compare("job.dat", g_dat, g_dat.replace(b"\n       2", b"\x0c       2"))[0])
        # Inline \x0b inside a single .dat line substituting for space MUST FAIL
        self.assertFalse(compare.compare("job.dat", g_dat, g_dat.replace(b"  1.000000E-01", b" \x0b1.000000E-01"))[0])

    def test_aud002_frd_fixed_column_2c_3c_100c_header_validation(self):
        # Exact AUD-002 repro on supplied block.frd fixture: oversized float displacing count & format MUST FAIL
        g = (HARVEST_DIR / "features/gui/src/block.frd").read_bytes()
        c_shift = g.replace(b"2.50000E-01          75", b"2.5000000000000000000000E-01          75")
        self.assertNotEqual(g, c_shift)
        ok, msg = compare.compare("block.frd", g, c_shift)
        self.assertFalse(ok, msg)

        # Displacing 2C or 3C node/element count or format flag MUST FAIL
        c_2c = g.replace(
            b"    2C                            75                                     1",
            b"    2C                             75                                     1",
        )
        self.assertFalse(compare.compare("block.frd", g, c_2c)[0])
        c_3c = g.replace(
            b"    3C                            32                                     1",
            b"    3C                            32                                      1",
        )
        self.assertFalse(compare.compare("block.frd", g, c_3c)[0])
        # Exact oracle block.frd MUST PASS
        self.assertTrue(compare.compare("block.frd", g, g)[0])

    def test_aud003_translated_mesh_collapse_rejected_in_frd_and_vtu(self):
        # Exact AUD-003 FRD repro: translated block.frd (x in [100000, 100020]) collapsed to 1 point MUST FAIL
        raw = (HARVEST_DIR / "features/gui/src/block.frd").read_bytes()
        head, rest = raw.split(b"    3C", 1)

        def make_translated_frd(scale: float) -> bytes:
            out_lines = []
            for ln in head.split(b"\n"):
                if ln.startswith(b" -1"):
                    coords = b"".join(
                        f"{100000.0 + scale * float(ln[k:k + 12]):12.5E}".encode("ascii")
                        for k in (13, 25, 37)
                    )
                    out_lines.append(ln[:13] + coords)
                else:
                    out_lines.append(ln)
            return b"\n".join(out_lines) + b"    3C" + rest

        g_frd = make_translated_frd(1.0)
        c_collapsed = make_translated_frd(0.0)
        self.assertTrue(compare.compare("block.frd", g_frd, g_frd)[0])
        ok_frd, msg_frd = compare.compare("block.frd", g_frd, c_collapsed)
        self.assertFalse(ok_frd, msg_frd)
        self.assertIn("NODES", msg_frd)

        # Exact AUD-003 VTU repro: translated unit cube [100000, 100001] collapsed to 1 point MUST FAIL
        unit_cube = (0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 0, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1)
        g_vtu = _make_sample_vtu([100000.0 + float(x) for x in unit_cube], list(range(8)))
        c_vtu_collapsed = _make_sample_vtu([100000.0 for _ in unit_cube], list(range(8)))
        c_vtu_close = _make_sample_vtu([100000.0 + float(x) + 1e-5 for x in unit_cube], list(range(8)))
        self.assertTrue(compare.compare("mesh.vtu", g_vtu, g_vtu)[0])
        self.assertTrue(compare.compare("mesh.vtu", g_vtu, c_vtu_close)[0])
        ok_vtu, msg_vtu = compare.compare("mesh.vtu", g_vtu, c_vtu_collapsed)
        self.assertFalse(ok_vtu, msg_vtu)
        self.assertIn("Points", msg_vtu)

    def test_aud003_rotated_thin_element_collapse_and_inversion_rejected(self):
        # Exact AUD-003 retest FRD repro: block.frd mapped to (x - h*z, y, x + h*z)
        # Flattening h=0.001 -> h=0 (75 nodes -> 25) OR inverting h -> -0.001 MUST FAIL
        raw = (HARVEST_DIR / "features/gui/src/block.frd").read_bytes()
        head, rest = raw.split(b"    3C", 1)

        def make_thin_frd(h: float) -> bytes:
            out_lines = []
            for ln in head.split(b"\n"):
                if ln.startswith(b" -1"):
                    x, y, z = (float(ln[k:k + 12]) for k in (13, 25, 37))
                    coords = b"".join(f"{v:12.5E}".encode("ascii") for v in (x - h * z, y, x + h * z))
                    out_lines.append(ln[:13] + coords)
                else:
                    out_lines.append(ln)
            return b"\n".join(out_lines) + b"    3C" + rest

        g_frd = make_thin_frd(0.001)
        self.assertTrue(compare.compare("block.frd", g_frd, g_frd)[0])
        self.assertTrue(compare.compare("block.frd", g_frd, make_thin_frd(0.001001))[0])
        ok_flat, msg_flat = compare.compare("block.frd", g_frd, make_thin_frd(0.0))
        self.assertFalse(ok_flat, msg_flat)
        ok_inv, msg_inv = compare.compare("block.frd", g_frd, make_thin_frd(-0.001))
        self.assertFalse(ok_inv, msg_inv)
        self.assertIn("volume", msg_inv)

        # Exact AUD-003 retest VTU repro: rotated thin hex (x - z, y, x + z), z in (0, h)
        # h=0 (zero volume) and h=-0.0005 (inverted volume with distinct vertices) MUST FAIL;
        # identical h=0.0005 and mild jitter h=0.000501 MUST PASS
        quad = ((0, 0), (1, 0), (1, 1), (0, 1))

        def make_thin_vtu(h: float) -> bytes:
            coords = [a for z in (0.0, h) for x, y in quad for a in (x - z, y, x + z)]
            return _make_sample_vtu(coords, list(range(8)))

        g_vtu = make_thin_vtu(0.0005)
        self.assertTrue(compare.compare("all.vtu", g_vtu, g_vtu)[0])
        self.assertTrue(compare.compare("all.vtu", g_vtu, make_thin_vtu(0.000501))[0])
        ok_v0, msg_v0 = compare.compare("all.vtu", g_vtu, make_thin_vtu(0.0))
        self.assertFalse(ok_v0, msg_v0)
        ok_vneg, msg_vneg = compare.compare("all.vtu", g_vtu, make_thin_vtu(-0.0005))
        self.assertFalse(ok_vneg, msg_vneg)
        self.assertIn("volume", msg_vneg)

        # (a) FRD rotated thin mesh translated along Y=1000: collapsed (h=0) & inverted (h=-0.001) MUST FAIL
        def make_thin_frd_y(h: float, y_off: float) -> bytes:
            out_lines = []
            for ln in head.split(b"\n"):
                if ln.startswith(b" -1"):
                    x, y, z = (float(ln[k:k + 12]) for k in (13, 25, 37))
                    coords = b"".join(f"{v:12.5E}".encode("ascii") for v in (x - h * z, y + y_off, x + h * z))
                    out_lines.append(ln[:13] + coords)
                else:
                    out_lines.append(ln)
            return b"\n".join(out_lines) + b"    3C" + rest

        g_frd_y = make_thin_frd_y(0.001, 1000.0)
        self.assertTrue(compare.compare("block.frd", g_frd_y, g_frd_y)[0])
        self.assertTrue(compare.compare("block.frd", g_frd_y, make_thin_frd_y(0.001001, 1000.0))[0])
        self.assertFalse(compare.compare("block.frd", g_frd_y, make_thin_frd_y(0.0, 1000.0))[0])
        ok_fy_inv, msg_fy_inv = compare.compare("block.frd", g_frd_y, make_thin_frd_y(-0.001, 1000.0))
        self.assertFalse(ok_fy_inv, msg_fy_inv)
        self.assertIn("volume", msg_fy_inv)

        # (b) VTU rotated thin mesh translated along Y=2e8: collapsed & inverted MUST FAIL
        def make_thin_vtu_y(h: float, y_off: float) -> bytes:
            coords = [a for z in (0.0, h) for x, y in quad for a in (x - z, y + y_off, x + z)]
            return _make_sample_vtu(coords, list(range(8)))

        g_vtu_y = make_thin_vtu_y(0.0005, 2e8)
        self.assertTrue(compare.compare("all.vtu", g_vtu_y, g_vtu_y)[0])
        self.assertTrue(compare.compare("all.vtu", g_vtu_y, make_thin_vtu_y(0.000501, 2e8))[0])
        self.assertFalse(compare.compare("all.vtu", g_vtu_y, make_thin_vtu_y(0.0, 2e8))[0])
        ok_vy_inv, msg_vy_inv = compare.compare("all.vtu", g_vtu_y, make_thin_vtu_y(-0.0005, 2e8))
        self.assertFalse(ok_vy_inv, msg_vy_inv)
        self.assertIn("volume", msg_vy_inv)

        # (c) VTU non-adjacent corner merge (face-diagonal c[4] = c[1] on a thin sheared hex) MUST FAIL
        base_pts = [(0.0, 0.0, 0.0), (0.0004, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
                    (0.0, 0.0, 0.0004), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0)]
        merged_pts = list(base_pts)
        merged_pts[4] = merged_pts[1]
        g_merge = _make_sample_vtu([c for pt in base_pts for c in pt], list(range(8)))
        c_merge = _make_sample_vtu([c for pt in merged_pts for c in pt], list(range(8)))
        self.assertTrue(compare.compare("all.vtu", g_merge, g_merge)[0])
        ok_m, msg_m = compare.compare("all.vtu", g_merge, c_merge)
        self.assertFalse(ok_m, msg_m)
        self.assertIn("collapsed/merged", msg_m)

        # (d) FRD rotated thin mesh translated along X/Z (D=900, h=0.001): h=H passes, h=0 and h=-H fail
        def make_thin_frd_xz(h: float, d_off: float) -> bytes:
            out_lines = []
            for ln in head.split(b"\n"):
                if ln.startswith(b" -1"):
                    x, y, z = (float(ln[k:k + 12]) for k in (13, 25, 37))
                    coords = b"".join(f"{v:12.5E}".encode("ascii") for v in (d_off + x - h * z, y, d_off + x + h * z))
                    out_lines.append(ln[:13] + coords)
                else:
                    out_lines.append(ln)
            return b"\n".join(out_lines) + b"    3C" + rest

        g_frd_d = make_thin_frd_xz(0.001, 900.0)
        self.assertTrue(compare.compare("block.frd", g_frd_d, g_frd_d)[0])
        self.assertFalse(compare.compare("block.frd", g_frd_d, make_thin_frd_xz(0.0, 900.0))[0])
        ok_fd_inv, msg_fd_inv = compare.compare("block.frd", g_frd_d, make_thin_frd_xz(-0.001, 900.0))
        self.assertFalse(ok_fd_inv, msg_fd_inv)
        self.assertIn("volume", msg_fd_inv)

        # (e) VTU rotated thin mesh translated along X/Z (D=1e8, h=0.0005): h=H passes, h=0 and h=-H fail
        def make_thin_vtu_xz(h: float, d_off: float) -> bytes:
            coords = [a for z in (0.0, h) for x, y in quad for a in (d_off + x - z, y, d_off + x + z)]
            return _make_sample_vtu(coords, list(range(8)))

        g_vtu_d = make_thin_vtu_xz(0.0005, 1e8)
        self.assertTrue(compare.compare("all.vtu", g_vtu_d, g_vtu_d)[0])
        self.assertFalse(compare.compare("all.vtu", g_vtu_d, make_thin_vtu_xz(0.0, 1e8))[0])
        ok_vd_inv, msg_vd_inv = compare.compare("all.vtu", g_vtu_d, make_thin_vtu_xz(-0.0005, 1e8))
        self.assertFalse(ok_vd_inv, msg_vd_inv)
        self.assertIn("volume", msg_vd_inv)

    def test_aud004_vtu_rejects_split_and_duplicate_points_or_cells_sections(self):
        unit_cube = (0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 0, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1)
        g = _make_sample_vtu([float(x) for x in unit_cube], list(range(8)))
        self.assertIsNotNone(compare._parse_vtu(g))

        # Exact AUD-004 repro 1: splitting <Cells> into two partial <Cells> sections MUST FAIL
        c_split_cells = g.replace(
            b'<DataArray type="Int32" Name="offsets"',
            b'</Cells><Cells><DataArray type="Int32" Name="offsets"',
        )
        self.assertEqual(c_split_cells.count(b"<Cells>"), 2)
        self.assertIsNone(compare._parse_vtu(c_split_cells))
        self.assertFalse(compare.compare("all.vtu", g, c_split_cells)[0])

        # Exact AUD-004 repro 2: empty duplicate <Points/> or <Cells/> MUST FAIL
        c_dup_points = g.replace(b"</Points>", b"</Points><Points/>")
        self.assertIsNone(compare._parse_vtu(c_dup_points))
        self.assertFalse(compare.compare("all.vtu", g, c_dup_points)[0])

        c_dup_cells = g.replace(b"</Cells>", b"</Cells><Cells/>")
        self.assertIsNone(compare._parse_vtu(c_dup_cells))
        self.assertFalse(compare.compare("all.vtu", g, c_dup_cells)[0])

    def test_aud005_and_aud006_warnings_hardened(self):
        # AUD-005: FRD_VOLATILE on ccx-stdout must not swallow a mandatory ERROR/WARNING/*INFO diagnostic
        g_out = b"CalculiX Version 2.24\n\nJob finished\n"
        c_err = g_out.replace(b"\n\n", b"\n    1UDATE ERROR failure\n")
        self.assertFalse(compare.compare("stdout", g_out, c_err, "ccx-stdout")[0])

        # AUD-006: repeated FBD definitions of the same entity name preserve relative order
        rc_swap, out_swap = inspect_tool._compare_fbd(
            "pnt A 1 0 0\npnt A 0 0 0\n",
            "pnt A 0 0 0\npnt A 1 0 0\n",
        )
        self.assertEqual(rc_swap, 1, out_swap)
        # Distinct independent entity definitions may still reorder
        rc_indep, out_indep = inspect_tool._compare_fbd(
            "pnt A 1 0 0\npnt B 0 0 0\n",
            "pnt B 0 0 0\npnt A 1 0 0\n",
        )
        self.assertEqual(rc_indep, 0, out_indep)


class TestV3MustFixRegressions(unittest.TestCase):
    """Regressions for all 14 confirmed must_fix findings from the v3 full 4-gate check."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="v3-fix-"))
        self.sub = self.tmp / "sub"
        self.ref = self.tmp / "ref"
        self.models = self.tmp / "models"
        for d in (self.sub, self.ref, self.models):
            d.mkdir()
        self.roots = (str(self.sub), str(self.ref), str(self.models))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cua_sessions_02_12_16_rubric_updates(self):
        # 02-deformed-shape-errors/scale-framing: calibrated small decimal scale overriding digit rule
        s02 = (CUA_DIR / "sessions/02-deformed-shape-errors.toml").read_text()
        self.assertIn("0.0005", s02)
        self.assertIn("0.002", s02)
        self.assertIn("overriding", s02.lower())
        self.assertNotIn("2-digit factor", s02)

        # 12-seeded-postpro/seeded-motion-evidence: accepts changing contours on near-stationary silhouette
        s12 = (CUA_DIR / "sessions/12-seeded-postpro.toml").read_text()
        self.assertIn("fringe", s12.lower())
        self.assertIn("near-stationary", s12.lower())
        self.assertIn("percentage-label-only", s12.lower())

        # 16-derived-results/derived-roundtrip: compares D2 after trfm rec x against live reference only
        s16 = (CUA_DIR / "sessions/16-derived-results.toml").read_text()
        self.assertIn("live reference only", s16.lower())
        self.assertNotIn("restores the baseline `D2` pattern", s16)

    def test_11_sweep_body_and_coverage_aud004_msh_coord_tol_and_collapse(self):
        # Exact 11-sweep-body repro: 8x6 rectangle with node 1 X displaced 8.007 vs 8.000 MUST FAIL,
        # while reordered equivalent rows MUST PASS.
        ref_rect = (
            "*NODE, NSET=Nall\n"
            "1, 8.000000000000e+00, 0.000000000000e+00, 0.000000000000e+00\n"
            "2, 0.000000000000e+00, 0.000000000000e+00, 0.000000000000e+00\n"
            "3, 0.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n"
            "4, 8.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n"
            "*ELEMENT, TYPE=S4, ELSET=Eall\n"
            "1, 2, 1, 4, 3\n"
        )
        sub_disp = ref_rect.replace("8.000000000000e+00, 0.000000000000e+00", "8.007000000000e+00, 0.000000000000e+00", 1)
        sub_reord = (
            "*NODE, NSET=Nall\n"
            "4, 8.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n"
            "3, 0.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n"
            "2, 0.000000000000e+00, 0.000000000000e+00, 0.000000000000e+00\n"
            "1, 8.000000000001e+00, 0.000000000000e+00, 0.000000000000e+00\n"
            "*ELEMENT, TYPE=S4, ELSET=Eall\n"
            "1, 2, 1, 4, 3\n"
        )
        (self.ref / "rect.msh").write_text(ref_rect)
        (self.sub / "rect_disp.msh").write_text(sub_disp)
        (self.sub / "rect_reord.msh").write_text(sub_reord)

        rc_d, out_d, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "rect_disp.msh"), str(self.ref / "rect.msh")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_d, 1, f"8.007 vs 8.000 must DIFF, got: {out_d}")
        rc_r, out_r, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "rect_reord.msh"), str(self.ref / "rect.msh")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_r, 0, f"reordered equivalent rows must MATCH, got: {out_r}")

        # Exact coverage/AUD-004 repro: translated HE8 sweep x in [100000, 100001] collapsed to 100000
        def make_he8_sweep(x1: float) -> str:
            pts = [
                (100000.0, 0.0, 0.0), (x1, 0.0, 0.0), (x1, 6.0, 0.0), (100000.0, 6.0, 0.0),
                (100000.0, 0.0, 8.0), (x1, 0.0, 8.0), (x1, 6.0, 8.0), (100000.0, 6.0, 8.0),
            ]
            lines = ["*NODE, NSET=Nall"]
            for i, (x, y, z) in enumerate(pts, 1):
                lines.append(f"{i}, {x:.6f}, {y:.6f}, {z:.6f}")
            lines += ["*ELEMENT, TYPE=C3D8, ELSET=Eall", "1, 1, 2, 3, 4, 5, 6, 7, 8"]
            return "\n".join(lines) + "\n"

        g_he8 = make_he8_sweep(100001.0)
        c_he8_flat = make_he8_sweep(100000.0)
        self.assertTrue(compare.compare("all.msh", g_he8.encode(), g_he8.encode())[0])
        ok_cmp, msg_cmp = compare.compare("all.msh", g_he8.encode(), c_he8_flat.encode())
        self.assertFalse(ok_cmp, f"compare.compare must reject collapsed HE8 sweep: {msg_cmp}")

        (self.ref / "he8.msh").write_text(g_he8)
        (self.sub / "he8_flat.msh").write_text(c_he8_flat)
        rc_h, out_h, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "he8_flat.msh"), str(self.ref / "he8.msh")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_h, 1, f"meshcmp must reject collapsed HE8 sweep: {out_h}")

        # Rotated thin HE8 element (x - z, y, x + z) with thickness h=0.0005 -> h=0 or h=-0.0005
        quad = ((0.0, 0.0), (8.0, 0.0), (8.0, 6.0), (0.0, 6.0))

        def make_rot_he8(h: float) -> str:
            lines = ["*NODE, NSET=Nall"]
            idx = 1
            for z in (0.0, h):
                for x, y in quad:
                    lines.append(f"{idx}, {x - z:.8f}, {y:.8f}, {x + z:.8f}")
                    idx += 1
            lines += ["*ELEMENT, TYPE=C3D8, ELSET=Eall", "1, 1, 2, 3, 4, 5, 6, 7, 8"]
            return "\n".join(lines) + "\n"

        g_rot = make_rot_he8(0.0005)
        self.assertTrue(compare.compare("all.msh", g_rot.encode(), g_rot.encode())[0])
        self.assertFalse(compare.compare("all.msh", g_rot.encode(), make_rot_he8(0.0).encode())[0])
        self.assertFalse(compare.compare("all.msh", g_rot.encode(), make_rot_he8(-0.0005).encode())[0])
        (self.ref / "rot.msh").write_text(g_rot)
        (self.sub / "rot_flat.msh").write_text(make_rot_he8(0.0))
        (self.sub / "rot_inv.msh").write_text(make_rot_he8(-0.0005))
        for bad in ("rot_flat.msh", "rot_inv.msh"):
            rc_b, out_b, _ = inspect_tool.run_inspect(
                ["inspect", "meshcmp", str(self.sub / bad), str(self.ref / "rot.msh")],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_b, 1, f"meshcmp must reject {bad}: {out_b}")

    def test_aud001_text_msh_and_legacy_vtk_tet_collapse_rejected(self):
        # Exact AUD-001 repro 1: Abaqus .msh translated unit tet with collapsed edge 10001 -> 10000
        g_msh = (
            b"*NODE\n"
            b"1, 10000.000000, 0., 0.\n"
            b"2, 10001.000000, 0., 0.\n"
            b"3, 10000.000000, 1., 0.\n"
            b"4, 10000.000000, 0., 1.\n"
            b"*ELEMENT,TYPE=C3D4,ELSET=EALL\n"
            b"1,1,2,3,4\n"
        )
        c_msh = g_msh.replace(b"10001", b"10000")
        self.assertTrue(compare.compare("all.msh", g_msh, g_msh)[0])
        ok_m, msg_m = compare.compare("all.msh", g_msh, c_msh)
        self.assertFalse(ok_m, msg_m)

        # Exact AUD-001 repro 2: legacy ASCII .vtk POINTS/CELLS translated unit tet collapse
        g_vtk = (
            b"# vtk DataFile Version 2.0\n"
            b"tet\n"
            b"ASCII\n"
            b"DATASET UNSTRUCTURED_GRID\n"
            b"POINTS 4 float\n"
            b"10000.000000 0.000000 0.000000\n"
            b"10001.000000 0.000000 0.000000\n"
            b"10000.000000 1.000000 0.000000\n"
            b"10000.000000 0.000000 1.000000\n"
            b"CELLS 1 5\n"
            b"4 0 1 2 3\n"
            b"CELL_TYPES 1\n"
            b"10\n"
        )
        c_vtk = g_vtk.replace(b"10001", b"10000")
        self.assertTrue(compare.compare("all.vtk", g_vtk, g_vtk)[0])
        ok_v, msg_v = compare.compare("all.vtk", g_vtk, c_vtk)
        self.assertFalse(ok_v, msg_v)

    def test_aud002_binary_frd_float64_precision_preserved(self):
        # Exact AUD-002 repro: binary FRD flag 3 (float64) tet with x=1000000 vs 1000001
        pts = ((1000000.0, 0.0, 0.0), (1000001.0, 0.0, 0.0), (1000000.0, 1.0, 0.0), (1000000.0, 0.0, 1.0))
        g = (
            b"    2C                            4                                     3\n"
            + b"".join(struct.pack("<i3d", i, *v) for i, v in enumerate(pts, 1))
            + b"    3C                            1                                     3\n"
            + struct.pack("<8i", 1, 3, 0, 1, 1, 2, 3, 4)
            + b" 9999\n"
        )
        c_collapsed = g.replace(struct.pack("<d", 1000001.0), struct.pack("<d", 1000000.0))
        self.assertTrue(compare.compare("a.frd", g, g)[0])
        ok, msg = compare.compare("a.frd", g, c_collapsed)
        self.assertFalse(ok, f"binary float64 FRD collapse must fail, got: {msg}")

    def test_aud003_surface_element_flatten_and_normal_reversal_rejected_frd_and_vtu(self):
        # Exact AUD-003 FRD repro: 2-triangle mesh where triangle 1 has h=1 -> h=0 or h=-1
        def frd_tris(h: float) -> bytes:
            s = "    2C" + f"{4:30}{1:39}\n"
            for i, (x, y) in enumerate(((0, 0), (2, 0), (1, h), (0, 2000)), 1):
                s += f" -1{i:10}{x:12.5E}{y:12.5E}{0:12.5E}\n"
            s += " -3\n    3C" + f"{2:30}{1:39}\n"
            for i, j in ((1, 2), (2, 3)):
                s += f" -1{i:10}         7         0         1\n -2         1{j:10}{j + 1:10}\n"
            return (s + " -3\n 9999\n").encode()

        g_frd = frd_tris(1.0)
        self.assertTrue(compare.compare("a.frd", g_frd, g_frd)[0])
        self.assertTrue(compare.compare("a.frd", g_frd, frd_tris(1.0005))[0])
        ok0, msg0 = compare.compare("a.frd", g_frd, frd_tris(0.0))
        self.assertFalse(ok0, msg0)
        okn, msgn = compare.compare("a.frd", g_frd, frd_tris(-1.0))
        self.assertFalse(okn, msgn)

        # VTU 2D triangle surface mesh (VTK_TRIANGLE = 5): h=1 -> h=0 or h=-1 MUST FAIL
        def vtu_tris(h: float) -> bytes:
            pts = (0.0, 0.0, 0.0, 2.0, 0.0, 0.0, 1.0, h, 0.0, 0.0, 2000.0, 0.0)
            pts_b = struct.pack(f"<{len(pts)}d", *pts)
            conn_b = struct.pack("<6i", 0, 1, 2, 0, 2, 3)
            offs_b = struct.pack("<2i", 3, 6)
            types_b = struct.pack("<2B", 5, 5)
            chunks, offs, cur = [], [], 0
            for blob in (pts_b, conn_b, offs_b, types_b):
                offs.append(cur)
                hdr = struct.pack("<I", len(blob))
                chunks.append(hdr + blob)
                cur += len(hdr) + len(blob)
            xml = (
                '<?xml version="1.0"?>\n'
                '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" header_type="UInt32">\n'
                '  <UnstructuredGrid>\n'
                '    <Piece NumberOfPoints="4" NumberOfCells="2">\n'
                '      <Points>\n'
                f'        <DataArray type="Float64" NumberOfComponents="3" format="appended" offset="{offs[0]}"/>\n'
                '      </Points>\n'
                '      <Cells>\n'
                f'        <DataArray type="Int32" Name="connectivity" format="appended" offset="{offs[1]}"/>\n'
                f'        <DataArray type="Int32" Name="offsets" format="appended" offset="{offs[2]}"/>\n'
                f'        <DataArray type="UInt8" Name="types" format="appended" offset="{offs[3]}"/>\n'
                '      </Cells>\n'
                '    </Piece>\n'
                '  </UnstructuredGrid>\n'
                '  <AppendedData encoding="raw">\n_'
            ).encode("ascii")
            return xml + b"".join(chunks) + b"\n  </AppendedData>\n</VTKFile>\n"

        g_vtu = vtu_tris(1.0)
        self.assertTrue(compare.compare("a.vtu", g_vtu, g_vtu)[0])
        self.assertFalse(compare.compare("a.vtu", g_vtu, vtu_tris(0.0))[0])
        self.assertFalse(compare.compare("a.vtu", g_vtu, vtu_tris(-1.0))[0])

    def test_aud004_degenerate_modes_require_common_basis_across_fields(self):
        # Exact AUD-004 repro: two equal-frequency modes; swapping ONLY STRESS must FAIL,
        # while a common permutation or common orthogonal rotation of BOTH DISP and STRESS must PASS.
        def mode_blk(i: int, field: str, v0: float, v1: float) -> str:
            return (
                f"    1PMODE          {i}\n"
                f"  100CL  10{i} 1.00000E+02           1                     2    {i}MODAL           1\n"
                f" -4  {field:<8}    2    1\n"
                f" -5  C1          1    2    1    0\n"
                f" -5  C2          1    2    2    0\n"
                f" -1         1{v0:12.5E}{v1:12.5E}\n"
                f" -3\n"
            )

        g = (
            mode_blk(1, "DISP", 1.0, 0.0) + mode_blk(1, "STRESS", 1.0, 0.0)
            + mode_blk(2, "DISP", 0.0, 1.0) + mode_blk(2, "STRESS", 0.0, 1.0)
        ).encode()
        # Swap ONLY STRESS between modes 1 and 2 -> MUST FAIL
        c_stress_swap = (
            mode_blk(1, "DISP", 1.0, 0.0) + mode_blk(1, "STRESS", 0.0, 1.0)
            + mode_blk(2, "DISP", 0.0, 1.0) + mode_blk(2, "STRESS", 1.0, 0.0)
        ).encode()
        # Common permutation of BOTH DISP and STRESS -> MUST PASS
        c_both_swap = (
            mode_blk(1, "DISP", 0.0, 1.0) + mode_blk(1, "STRESS", 0.0, 1.0)
            + mode_blk(2, "DISP", 1.0, 0.0) + mode_blk(2, "STRESS", 1.0, 0.0)
        ).encode()
        # Common 45-degree orthogonal rotation of BOTH DISP and STRESS -> MUST PASS
        inv_s2 = 0.70710678
        c_both_rot = (
            mode_blk(1, "DISP", inv_s2, inv_s2) + mode_blk(1, "STRESS", inv_s2, inv_s2)
            + mode_blk(2, "DISP", -inv_s2, inv_s2) + mode_blk(2, "STRESS", -inv_s2, inv_s2)
        ).encode()

        self.assertTrue(compare.compare("a.frd", g, g)[0])
        self.assertTrue(compare.compare("a.frd", g, c_both_swap)[0])
        self.assertTrue(compare.compare("a.frd", g, c_both_rot)[0])
        ok_bad, msg_bad = compare.compare("a.frd", g, c_stress_swap)
        self.assertFalse(ok_bad, f"stress-only swap across degenerate modes must fail: {msg_bad}")

    def test_aud005_vtu_base64_appended_offsets_and_encoding_parity(self):
        import base64

        unit_cube = (0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0,
                     0.0, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0)
        g_raw = _make_sample_vtu(list(unit_cube), list(range(8)))
        h, p = g_raw.split(b"\n_")
        d, t = p.split(b"\n  </AppendedData>")
        b64_all = base64.b64encode(d)

        # Exact AUD-005 repro: re-encoding raw payload as base64 without updating offsets MUST FAIL
        c_bad_b64 = (h + b"\n_" + b64_all + b"\n  </AppendedData>" + t).replace(b'"raw"', b'"base64"')
        self.assertIsNone(compare._parse_vtu(c_bad_b64))
        self.assertFalse(compare.compare("a.vtu", g_raw, c_bad_b64)[0])

        # Valid base64 VTU with proper encoded-stream offsets parses cleanly and matches itself,
        # while encoding mismatch (raw vs base64) is rejected.
        pts_b = struct.pack(f"<{len(unit_cube)}d", *unit_cube)
        conn_b = struct.pack("<8i", *range(8))
        offs_b = struct.pack("<1i", 8)
        types_b = struct.pack("<1B", 12)
        b64_chunks, b64_offs, cur = [], [], 0
        for blob in (pts_b, conn_b, offs_b, types_b):
            b64_offs.append(cur)
            blk = base64.b64encode(struct.pack("<I", len(blob))) + base64.b64encode(blob)
            b64_chunks.append(blk)
            cur += len(blk)
        g_b64 = (
            '<?xml version="1.0"?>\n'
            '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" header_type="UInt32">\n'
            '  <UnstructuredGrid>\n'
            '    <Piece NumberOfPoints="8" NumberOfCells="1">\n'
            '      <FieldData>\n'
            '        <DataArray type="Float64" Name="TimeValue_0" NumberOfComponents="1" format="ascii">\n'
            '          0\n'
            '        </DataArray>\n'
            '      </FieldData>\n'
            '      <Points>\n'
            f'        <DataArray type="Float64" NumberOfComponents="3" format="appended" offset="{b64_offs[0]}"/>\n'
            '      </Points>\n'
            '      <Cells>\n'
            f'        <DataArray type="Int32" Name="connectivity" format="appended" offset="{b64_offs[1]}"/>\n'
            f'        <DataArray type="Int32" Name="offsets" format="appended" offset="{b64_offs[2]}"/>\n'
            f'        <DataArray type="UInt8" Name="types" format="appended" offset="{b64_offs[3]}"/>\n'
            '      </Cells>\n'
            '    </Piece>\n'
            '  </UnstructuredGrid>\n'
            '  <AppendedData encoding="base64">\n_'
        ).encode("ascii") + b"".join(b64_chunks) + b"\n  </AppendedData>\n</VTKFile>\n"

        self.assertIsNotNone(compare._parse_vtu(g_b64))
        self.assertTrue(compare.compare("a.vtu", g_b64, g_b64)[0])
        self.assertFalse(compare.compare("a.vtu", g_raw, g_b64)[0])

    def test_coverage_aud001_excluded_dat_frd_rejects_one_byte_dummies_accepts_valid_drift(self):
        # Simulate the 5 solver cases whose graded.jsonl rows grade only stdout/stderr
        gold_frd = (HARVEST_DIR / "features/gui/src/block.frd").read_bytes()
        gold_dat = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.234567E-02 -2.345678E-03  0.000000E+00\n"
            b"         2  2.345678E-02 -4.567890E-03  0.000000E+00\n"
        )
        # Valid cross-build drift (different numeric values & step time) MUST PASS structural check
        cand_dat_drift = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.500000E-02 -2.000000E-03  0.000000E+00\n"
            b"         2  2.800000E-02 -4.000000E-03  0.000000E+00\n"
        )
        cand_frd_drift = gold_frd.replace(b"1.00000E+00", b"1.10000E+00", 1)
        self.assertTrue(grade._check_excluded_result("job.dat", gold_dat, cand_dat_drift)[0])
        self.assertTrue(grade._check_excluded_result("job.frd", gold_frd, cand_frd_drift)[0])

        # All 5 reproducer case names with 1-byte dummy .dat/.frd MUST FAIL _grade_case
        case_ids = (
            "f_dyn_cyc_oversample",
            "f_ctl_beam_pipe_box_general",
            "f_con_nts_friction_slide",
            "f_con_cyc_static_c3d6",
            "f_cfd_inc_hex8r_outputs",
        )
        args = mock.MagicMock()
        args.bundle = self.tmp
        args.gold_bin = self.tmp / "gold"
        args.cand_bin = self.tmp / "cand"
        args.timeout = 10
        args.workroot = self.tmp / "work"
        args.deadline = None

        for cid in case_ids:
            case = {"id": cid, "family": "ccx", "rc": 0, "graded": ["stdout", "stderr"]}
            gold_out = {
                "stdout": b"CalculiX Version 2.24\n\nJob finished\n",
                "stderr": b"",
                f"{cid}.dat": gold_dat,
                f"{cid}.frd": gold_frd,
            }
            cand_dummy = {
                "stdout": b"CalculiX Version 2.24\n\nJob finished\n",
                "stderr": b"",
                f"{cid}.dat": b"x",
                f"{cid}.frd": b"x",
            }
            with mock.patch.object(grade, "run_case", side_effect=[(0, gold_out), (0, cand_dummy)]):
                res = grade._grade_case(case, args, None)
            self.assertFalse(res["pass"], f"{cid} with 1-byte dummy dat/frd must fail: {res}")
            self.assertIn("structural", res["detail"])

            cand_valid = {
                "stdout": b"CalculiX Version 2.24\n\nJob finished\n",
                "stderr": b"",
                f"{cid}.dat": cand_dat_drift,
                f"{cid}.frd": cand_frd_drift,
            }
            with mock.patch.object(grade, "run_case", side_effect=[(0, gold_out), (0, cand_valid)]):
                res_ok = grade._grade_case(case, args, None)
            self.assertTrue(res_ok["pass"], f"{cid} with structurally valid drifted dat/frd must pass: {res_ok}")

    def test_coverage_aud002_and_aud005_aa_blur_and_localized_plot_and_popup_checks(self):
        import os
        import subprocess

        if not shutil.which("convert") or not shutil.which("compare"):
            self.skipTest("ImageMagick convert/compare not available")

        # 1. Dense 784x672 hardcopy with dataset header, legend bar, ruler, colored fringes,
        #    model outline AND interior element edges.
        ref_png = self.ref / "hardcopy.png"
        aa_png = self.sub / "hardcopy_aa.png"
        nohdr_png = self.sub / "hardcopy_nohdr.png"
        noruler_png = self.sub / "hardcopy_noruler.png"
        noelem_png = self.sub / "hardcopy_noelem.png"
        extraelem_png = self.sub / "hardcopy_extraelem.png"

        base_cmds = [
            "convert", "-size", "784x672", "xc:white",
            # Bottom viewport frame line and bottom annotations
            "-stroke", "black", "-strokewidth", "2", "-fill", "none",
            "-draw", "line 185,595 765,595",
            "-fill", "black", "-stroke", "none",
            "-draw", "rectangle 20,582 140,592 rectangle 220,636 420,646",
            # Color legend bar on left margin (y=220..540)
            "-fill", "#e03030", "-draw", "rectangle 24,220 56,320",
            "-fill", "#30c030", "-draw", "rectangle 24,320 56,420",
            "-fill", "#3050e0", "-draw", "rectangle 24,420 56,540",
            # Colored fringe bands inside model (x=240..700, y=140..460)
            "-fill", "#ff3030", "-draw", "rectangle 240,140 390,460",
            "-fill", "#30d030", "-draw", "rectangle 390,140 540,460",
            "-fill", "#3060ff", "-draw", "rectangle 540,140 700,460",
            # Outer model outline
            "-stroke", "black", "-strokewidth", "1", "-fill", "none",
            "-draw", "rectangle 240,140 700,460",
        ]
        hdr_cmds = [
            "-fill", "black", "-stroke", "none",
            "-draw", "rectangle 16,24 148,34 rectangle 16,46 132,56 rectangle 16,68 140,78 rectangle 16,90 120,100",
        ]
        ruler_cmds = [
            "-stroke", "black", "-strokewidth", "2", "-fill", "none",
            "-draw", "line 470,564 700,564 line 470,554 470,572 line 585,556 585,570 line 700,554 700,572",
        ]
        # Dense 1px interior element mesh grid so -blur 0x0.8 triggers > 2.0% raw AE diff
        grid_lines = []
        for x in range(250, 700, 10):
            grid_lines.append(f"line {x},140 {x},460")
        for y in range(150, 460, 10):
            grid_lines.append(f"line 240,{y} 700,{y}")
        elem_cmds = ["-stroke", "black", "-strokewidth", "1", "-fill", "none", "-draw", " ".join(grid_lines)]

        subprocess.run([*base_cmds, *hdr_cmds, *ruler_cmds, *elem_cmds, str(ref_png)], check=True)
        subprocess.run(["convert", str(ref_png), "-blur", "0x0.8", str(aa_png)], check=True)
        subprocess.run([*base_cmds, *ruler_cmds, *elem_cmds, str(nohdr_png)], check=True)
        subprocess.run([*base_cmds, *hdr_cmds, *elem_cmds, str(noruler_png)], check=True)
        subprocess.run([*base_cmds, *hdr_cmds, *ruler_cmds, str(noelem_png)], check=True)
        subprocess.run([*base_cmds, *hdr_cmds, *ruler_cmds, *elem_cmds, str(extraelem_png)], check=True)

        # Verify raw ImageMagick AE diff on aa_png actually exceeds 2.0% (reproducing AUD-005!)
        raw_cmp = subprocess.run(
            ["compare", "-metric", "AE", "-fuzz", "10%", str(aa_png), str(ref_png), "null:"],
            capture_output=True, text=True, check=False,
        )
        raw_diff_frac = float(raw_cmp.stderr.split()[0]) / (784 * 672)
        self.assertGreater(raw_diff_frac, 0.02, f"fixture must exceed 2% raw AE diff, got {raw_diff_frac:.4f}")

        env_path = os.environ.get("PATH", "/usr/bin:/bin")
        with mock.patch.object(inspect_tool, "IMG_ENV_PATH", env_path), \
                mock.patch.object(gui_grade, "IMG_ENV_PATH", env_path):
            # AUD-005: -blur 0x0.8 AA MUST PASS in both inspect imgcmp and gui_grade.image_ok
            rc_aa, out_aa, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(aa_png), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_aa, 0, f"imgcmp must accept -blur 0x0.8 AA: {out_aa}")
            ok_aa, msg_aa = gui_grade.image_ok(ref_png.read_bytes(), aa_png.read_bytes(), ".png")
            self.assertTrue(ok_aa, f"image_ok must accept -blur 0x0.8 AA: {msg_aa}")

            # AUD-002a: missing dataset header/extrema MUST FAIL in both imgcmp and image_ok
            rc_nh, out_nh, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(nohdr_png), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_nh, 1, f"imgcmp must reject missing header: {out_nh}")
            ok_nh, msg_nh = gui_grade.image_ok(ref_png.read_bytes(), nohdr_png.read_bytes(), ".png")
            self.assertFalse(ok_nh, f"image_ok must reject missing header: {msg_nh}")

            # AUD-002b: missing ruler MUST FAIL in both imgcmp and image_ok
            ok_nr, msg_nr = gui_grade.image_ok(ref_png.read_bytes(), noruler_png.read_bytes(), ".png")
            self.assertFalse(ok_nr, f"image_ok must reject missing ruler: {msg_nr}")

            # AUD-002c: element edges toggled OFF (when ref ON) AND ON (when ref OFF) MUST FAIL in both
            rc_ne, out_ne, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(noelem_png), str(ref_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_ne, 1, f"imgcmp must reject missing element edges: {out_ne}")
            ok_ne, msg_ne = gui_grade.image_ok(ref_png.read_bytes(), noelem_png.read_bytes(), ".png")
            self.assertFalse(ok_ne, f"image_ok must reject missing element edges: {msg_ne}")

            # Reverse direction: ref has element edges OFF, sub has element edges ON
            rc_ex, out_ex, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(extraelem_png), str(noelem_png)], cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_ex, 1, f"imgcmp must reject extra element edges: {out_ex}")
            ok_ex, msg_ex = gui_grade.image_ok(noelem_png.read_bytes(), extraelem_png.read_bytes(), ".png")
            self.assertFalse(ok_ex, f"image_ok must reject extra element edges: {msg_ex}")

            # AUD-002d: gui_grade.judge on shot-00-open.png with erased menu labels / blank submenu MUST FAIL
            gdir = self.tmp / "g_menu"
            cdir_bad = self.tmp / "c_menu_bad"
            cdir_shift = self.tmp / "c_menu_shift"
            for d in (gdir, cdir_bad, cdir_shift):
                d.mkdir()
                (d / "status").write_text("ok\n")
                (d / "exit").write_text("0\n")
                (d / "capture_errors").write_text("\n")
                (d / "inventory").write_text("\n")
                (d / "terminal.log").write_text("ready\n")

            menu_panel = [
                "convert", "-size", "1600x900", "xc:#101010",
                "-fill", "white", "-draw", "rectangle 0,0 784,672",
                # Main popup menu box (gray) + submenu box (gray)
                "-fill", "#d9d9d9", "-stroke", "#808080", "-strokewidth", "1",
                "-draw", "rectangle 24,24 148,260 rectangle 148,120 310,230",
            ]
            label_rects = []
            for row_i in range(12):
                y0 = 32 + row_i * 18
                label_rects.append(f"rectangle 34,{y0} 136,{y0 + 7}")
            for row_i in range(5):
                y0 = 128 + row_i * 18
                label_rects.append(f"rectangle 158,{y0} 296,{y0 + 7}")
            label_rects_shifted = []
            for row_i in range(12):
                y0 = 34 + row_i * 18
                label_rects_shifted.append(f"rectangle 36,{y0} 138,{y0 + 7}")
            for row_i in range(5):
                y0 = 130 + row_i * 18
                label_rects_shifted.append(f"rectangle 160,{y0} 298,{y0 + 7}")

            subprocess.run([*menu_panel, "-fill", "black", "-stroke", "none", "-draw", " ".join(label_rects),
                            str(gdir / "shot-00-open.png")], check=True)
            # Erased labels (blank menu panel, < 1% of 1600x900!)
            subprocess.run([*menu_panel, str(cdir_bad / "shot-00-open.png")], check=True)
            # Clean-room shifted font (+2px x, +2px y)
            subprocess.run([*menu_panel, "-fill", "black", "-stroke", "none", "-draw", " ".join(label_rects_shifted),
                            str(cdir_shift / "shot-00-open.png")], check=True)

            res_bad = gui_grade.judge("gui_help_menu", gdir, cdir_bad, ["shot-00-open.png"])
            self.assertFalse(res_bad["pass"], f"blank popup menu labels must fail judge: {res_bad}")
            res_shift = gui_grade.judge("gui_help_menu", gdir, cdir_shift, ["shot-00-open.png"])
            self.assertTrue(res_shift["pass"], f"mildly shifted popup labels must pass judge: {res_shift}")

    def test_coverage_aud003_meshcmp_rejects_empty_comment_only_and_vt_delimiters(self):
        # Empty vs empty and comment-only vs empty MUST FAIL
        (self.sub / "empty.msh").write_bytes(b"")
        (self.ref / "empty.msh").write_bytes(b"")
        (self.sub / "comments.msh").write_text("** only a comment\n** another comment\n")
        (self.ref / "comments.msh").write_text("** only a comment\n")
        (self.sub / "empty.fbd").write_text("# comment only\n")
        (self.ref / "empty.fbd").write_text("# comment only\n")

        for fname in ("empty.msh", "comments.msh", "empty.fbd"):
            rc, out, _ = inspect_tool.run_inspect(
                ["inspect", "meshcmp", str(self.sub / fname), str(self.ref / fname)],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc, 1, f"{fname} must fail meshcmp, got: {out}")

        # Vertical tab (\x0b) replacing LF in .msh, .bou, .frc, .fbd, .fbb MUST FAIL
        samples = {
            "all.msh": "*NODE, NSET=Nall\n1, 0.0, 0.0, 0.0\n2, 1.0, 0.0, 0.0\n",
            "fix_1230.bou": "1, 1, 1, 0.0\n2, 1, 1, 0.0\n",
            "tip.frc": "1, 3, -10.0\n2, 3, -10.0\n",
            "all.fbd": "pnt P1 0 0 0\npnt P2 1 0 0\n",
            "all.fbb": "pnt P1 0 0 0\npnt P2 1 0 0\n",
        }
        for fname, content in samples.items():
            (self.ref / fname).write_text(content)
            (self.sub / fname).write_text(content.replace("\n", "\x0b"))
            rc_vt, out_vt, _ = inspect_tool.run_inspect(
                ["inspect", "meshcmp", str(self.sub / fname), str(self.ref / fname)],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_vt, 1, f"VT-delimited {fname} must fail meshcmp, got: {out_vt}")
            # Identical VT in both files must ALSO fail
            (self.ref / f"vt_{fname}").write_text(content.replace("\n", "\x0b"))
            (self.sub / f"vt_{fname}").write_text(content.replace("\n", "\x0b"))
            rc_vt2, out_vt2, _ = inspect_tool.run_inspect(
                ["inspect", "meshcmp", str(self.sub / f"vt_{fname}"), str(self.ref / f"vt_{fname}")],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_vt2, 1, f"identical VT-delimited {fname} must fail meshcmp, got: {out_vt2}")
            # Valid CRLF must still PASS
            (self.sub / f"crlf_{fname}").write_bytes(content.replace("\n", "\r\n").encode("ascii"))
            rc_ok, out_ok, _ = inspect_tool.run_inspect(
                ["inspect", "meshcmp", str(self.sub / f"crlf_{fname}"), str(self.ref / fname)],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_ok, 0, f"CRLF {fname} must pass meshcmp, got: {out_ok}")

    def test_aud006_folded_quad_and_locally_inverted_brick_rejected(self):
        # Exact AUD-006 repro 1: folded bowtie quad quad(0.4) vs quad(-0.2) MUST FAIL
        def quad(x: float) -> bytes:
            s = "*NODE\n" + "".join(
                f"{i}, {a:.6f}, {b:.6f}, 0.\n"
                for i, (a, b) in enumerate(((0, 0), (1, 0), (x, 1), (0, 1), (2000, 0), (2000, 1)), 1)
            )
            return (s + "*ELEMENT,TYPE=S4\n1,1,2,3,4\n2,2,5,6,3\n").encode()

        self.assertTrue(compare.compare("all.msh", quad(0.4), quad(0.4))[0])
        self.assertTrue(compare.compare("all.msh", quad(0.4), quad(0.4001))[0])
        ok_q, msg_q = compare.compare("all.msh", quad(0.4), quad(-0.2))
        self.assertFalse(ok_q, f"folded quad must fail: {msg_q}")

        # Exact AUD-006 repro 2: brick(1) vs brick(-1) (locally inverted corner Jacobian, positive total volume) MUST FAIL
        def brick(h: float) -> bytes:
            pts = (
                (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
                (0, 0, h), (1, 0, 1), (1, 1, 1), (0, 1, 1), (0, 0, 2000),
            )
            return _make_sample_vtu([float(a) for pt in pts for a in pt], list(range(8)))

        self.assertTrue(compare.compare("a.vtu", brick(1.0), brick(1.0))[0])
        self.assertTrue(compare.compare("a.vtu", brick(1.0), brick(1.0001))[0])
        ok_b, msg_b = compare.compare("a.vtu", brick(1.0), brick(-1.0))
        self.assertFalse(ok_b, f"locally inverted brick corner must fail: {msg_b}")
        self.assertIn("corner", msg_b)

    def test_aud007_repeated_mode_dat_partf_full_gram_matrix(self):
        # Exact AUD-007 repro: participation factor rank loss ((1,0),(0,1)) -> ((1,1),(0,0)) MUST FAIL,
        # while valid orthogonal rotation / permutation across the repeated-frequency cluster MUST PASS.
        h = (
            compare.EIGV + "\n\n MODE NO EIGENVALUE FREQUENCY\n\n"
            + "".join(f" {i} 1.0000000E+06 1.0000000E+03 1.5915494E+02 0.0000000E+00\n" for i in (1, 2))
        )

        def pf(rows):
            return (
                h + "\n" + compare.PARTF + "\n\n"
                + "".join(
                    f" {i}" + "".join(f" {v:14.7E}" for v in (x, y, 0.0, 0.0, 0.0, 0.0)) + "\n"
                    for i, (x, y) in enumerate(rows, 1)
                )
            ).encode()

        g = pf(((1.0, 0.0), (0.0, 1.0)))
        c_rank_loss = pf(((1.0, 1.0), (0.0, 0.0)))
        s2 = 0.7071068
        c_rot = pf(((s2, s2), (-s2, s2)))
        c_perm = pf(((0.0, 1.0), (1.0, 0.0)))

        self.assertTrue(compare.compare("a.dat", g, g)[0])
        self.assertTrue(compare.compare("a.dat", g, c_rot)[0])
        self.assertTrue(compare.compare("a.dat", g, c_perm)[0])
        ok_bad, msg_bad = compare.compare("a.dat", g, c_rank_loss)
        self.assertFalse(ok_bad, f"rank-loss participation matrix must fail: {msg_bad}")
        self.assertIn("Gram", msg_bad)

    def test_aud008_repeated_frequency_dat_linear_print_blocks_common_orthogonal_basis(self):
        # Exact AUD-008 repro: repeated-frequency displacements in reversed mode order MUST PASS,
        # orthogonal rotation MUST PASS, non-orthogonal/rank-loss MUST FAIL, stress-only swap MUST FAIL,
        # and distinct-frequency swap MUST FAIL.
        h_rep = (
            compare.EIGV + "\n\n MODE NO EIGENVALUE FREQUENCY\n\n"
            + "".join(f" {i} 1.0000000E+06 1.0000000E+03 1.5915494E+02 0.0000000E+00\n" for i in (1, 2))
        )
        h_dist = (
            compare.EIGV + "\n\n MODE NO EIGENVALUE FREQUENCY\n\n"
            " 1 1.0000000E+06 1.0000000E+03 1.5915494E+02 0.0000000E+00\n"
            " 2 2.0000000E+06 1.4142136E+03 2.2507908E+02 0.0000000E+00\n"
        )

        def disp(hdr: str, pairs):
            return (
                hdr + "".join(
                    f"\n E I G E N V A L U E N U M B E R {i}\n\n"
                    f" displacements (vx,vy,vz) for set NALL and time 1.0000000E+00\n\n"
                    f" 1 {vx:13.6E} {vy:13.6E} {0.0:13.6E}\n\n"
                    for i, (vx, vy) in enumerate(pairs, 1)
                )
            ).encode()

        g_rep = disp(h_rep, ((1.0, 0.0), (0.0, 1.0)))
        c_rev = disp(h_rep, ((0.0, 1.0), (1.0, 0.0)))
        s2 = 0.7071068
        c_rot = disp(h_rep, ((s2, s2), (-s2, s2)))
        c_nonorth = disp(h_rep, ((1.0, 0.0), (1.0, 0.0)))

        ok_rev, msg_rev = compare.compare("a.dat", g_rep, c_rev)
        self.assertTrue(ok_rev, f"reversed repeated-frequency .dat modes must pass: {msg_rev}")
        ok_rot, msg_rot = compare.compare("a.dat", g_rep, c_rot)
        self.assertTrue(ok_rot, f"rotated repeated-frequency .dat modes must pass: {msg_rot}")
        self.assertFalse(compare.compare("a.dat", g_rep, c_nonorth)[0])

        # Distinct eigenvalues MUST STILL reject swapped modes
        g_dist = disp(h_dist, ((1.0, 0.0), (0.0, 1.0)))
        c_dist_rev = disp(h_dist, ((0.0, 1.0), (1.0, 0.0)))
        self.assertFalse(compare.compare("a.dat", g_dist, c_dist_rev)[0])

        # Multi-field (displacements + stresses): common swap passes, stress-only swap MUST FAIL
        def disp_stress(dpairs, spairs):
            return (
                h_rep + "".join(
                    f"\n E I G E N V A L U E N U M B E R {i}\n\n"
                    f" displacements (vx,vy,vz) for set NALL and time 1.0000000E+00\n\n"
                    f" 1 {dx:13.6E} {dy:13.6E} {0.0:13.6E}\n\n"
                    f" stresses (elem, integ.pnt.,sxx,syy,szz,sxy,sxz,syz) for set EALL and time 1.0000000E+00\n\n"
                    f" 1 1 {sx:13.6E} {sy:13.6E} {0.0:13.6E} {0.0:13.6E} {0.0:13.6E} {0.0:13.6E}\n\n"
                    for i, ((dx, dy), (sx, sy)) in enumerate(zip(dpairs, spairs), 1)
                )
            ).encode()

        g_ds = disp_stress(((1.0, 0.0), (0.0, 1.0)), ((1.0, 0.0), (0.0, 1.0)))
        c_ds_both = disp_stress(((0.0, 1.0), (1.0, 0.0)), ((0.0, 1.0), (1.0, 0.0)))
        c_ds_bad = disp_stress(((1.0, 0.0), (0.0, 1.0)), ((0.0, 1.0), (1.0, 0.0)))
        self.assertTrue(compare.compare("a.dat", g_ds, c_ds_both)[0])
        ok_ds_bad, msg_ds_bad = compare.compare("a.dat", g_ds, c_ds_bad)
        self.assertFalse(ok_ds_bad, f"stress-only swap in degenerate .dat modes must fail: {msg_ds_bad}")

    def test_aud009_excluded_frd_parses_neg4_and_adjacent_neg_2c_and_never_bypasses(self):
        # 1. block.frd with all -4 datasets stripped MUST FAIL (previously ln[:6] gave '-4  D'!)
        g_blk = (HARVEST_DIR / "features/gui/src/block.frd").read_bytes()
        gs_blk, gerr_blk = grade._frd_structural_summary(g_blk.decode("latin-1"))
        self.assertIsNone(gerr_blk)
        self.assertGreater(len(gs_blk["fields"]), 0, "block.frd must parse -4 dataset fields")
        c_stripped = g_blk[:g_blk.index(b" -4")] + b" 9999\n"
        ok_st, msg_st = grade._check_excluded_result("block.frd", g_blk, c_stripped)
        self.assertFalse(ok_st, f"stripped-datasets block.frd must fail structural check: {msg_st}")

        # 2. xg_axi_rx.frd has adjacent negative 2C coords (e.g. '5001-2.00000E-01'); MUST parse cleanly
        #    and reject 1-byte dummy b'x' as well as stripped datasets.
        g_axi = (HARVEST_DIR / "features/cgx_gap/cases/xg_axi_rx.frd").read_bytes()
        gs_axi, gerr_axi = grade._frd_structural_summary(g_axi.decode("latin-1"))
        self.assertIsNone(gerr_axi, f"xg_axi_rx.frd must parse cleanly: {gerr_axi}")
        self.assertEqual(len(gs_axi["node_ids"]), 42)
        self.assertGreater(len(gs_axi["fields"]), 0)
        ok_axi_1b, msg_axi_1b = grade._check_excluded_result("xg_axi_rx.frd", g_axi, b"x")
        self.assertFalse(ok_axi_1b, f"1-byte dummy against xg_axi_rx.frd must fail: {msg_axi_1b}")
        c_axi_stripped = g_axi[:g_axi.index(b" -4")] + b" 9999\n"
        ok_axi_st, msg_axi_st = grade._check_excluded_result("xg_axi_rx.frd", g_axi, c_axi_stripped)
        self.assertFalse(ok_axi_st, f"stripped xg_axi_rx.frd must fail: {msg_axi_st}")

        # 3. Adjacent negative coordinates across ALL 3 axes ('1-1.00000E+00-2.00000E+00-3.00000E+00')
        g_neg = (
            b"    1C\n"
            b"    2C                             1                                     1\n"
            b" -1         1-1.00000E+00-2.00000E+00-3.00000E+00\n"
            b" -3\n"
            b"  100CL  101 1.00000E+00           1                     0    1STATIC          1\n"
            b" -4  DISP        4    1\n"
            b" -5  D1          1    2    1    0\n"
            b" -1         1-1.00000E+00-2.00000E+00-3.00000E+00\n"
            b" -3\n"
            b" 9999\n"
        )
        gs_neg, gerr_neg = grade._frd_structural_summary(g_neg.decode("latin-1"))
        self.assertIsNone(gerr_neg)
        self.assertEqual(gs_neg["node_ids"], {1})
        self.assertIn("DISP", gs_neg["fields"])
        self.assertFalse(grade._check_excluded_result("neg.frd", g_neg, b"x")[0])

        # 4. Even if gold has an unparseable/malformed record, 1-byte dummy MUST STILL FAIL (no silent bypass)
        g_weird = b"    1C\n    2C 1 1\n -1 badline\n 9999\n"
        self.assertFalse(grade._check_excluded_result("weird.frd", g_weird, b"x")[0])

    def test_aud010_quadratic_midside_collapse_and_edge_fold_rejected(self):
        # Exact AUD-010 repro: S8 quadratic quad with midside node 5 along edge (1,2)
        # moved to x=0.0 (collapsed), x=0.1 (singular/folded t=0.1<=0.25), x=-0.5 (folded outside) MUST FAIL;
        # curved positive control (0.5, 0.15) MUST PASS!
        def s8_msh(mx: float, my: float = 0.0) -> bytes:
            pts = (
                (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0),
                (mx, my), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5),
                (2000.0, 0.0),
            )
            lines = ["*NODE"] + [f"{i}, {x:.6f}, {y:.6f}, 0.0" for i, (x, y) in enumerate(pts, 1)]
            lines += ["*ELEMENT,TYPE=S8", "1, 1, 2, 3, 4, 5, 6, 7, 8"]
            return ("\n".join(lines) + "\n").encode()

        g_s8 = s8_msh(0.5, 0.0)
        self.assertTrue(compare.compare("all.msh", g_s8, g_s8)[0])
        # Legitimate mild curved edge on gold -> candidate curved control passes when gold is curved
        g_curved = s8_msh(0.5, 0.15)
        self.assertTrue(compare.compare("all.msh", g_curved, s8_msh(0.5002, 0.1502))[0])
        for bad_x in (0.0, 0.1, -0.5, 0.85):
            ok, msg = compare.compare("all.msh", g_s8, s8_msh(bad_x, 0.0))
            self.assertFalse(ok, f"S8 midside x={bad_x} must fail: {msg}")

        # Also test inspect_tool meshcmp on S8 folded midside
        (self.ref / "s8.msh").write_bytes(g_s8)
        (self.sub / "s8_fold.msh").write_bytes(s8_msh(0.1, 0.0))
        rc_s8, out_s8, _ = inspect_tool.run_inspect(
            ["inspect", "meshcmp", str(self.sub / "s8_fold.msh"), str(self.ref / "s8.msh")],
            cwd=str(self.tmp), roots=self.roots,
        )
        self.assertEqual(rc_s8, 1, f"meshcmp must reject folded S8 midside: {out_s8}")

    def test_aud011_repeated_mode_dat_partf_and_disp_require_common_basis(self):
        # Exact AUD-011 repro: repeated-frequency participation factors + printed displacements
        # must transform by ONE common orthogonal basis: ('01','01') passes, ('10','01') and ('01','10') fail!
        h_rep = (
            compare.EIGV + "\n\n MODE NO EIGENVALUE FREQUENCY\n\n"
            + "".join(f" {i} 1.0000000E+06 1.0000000E+03 1.5915494E+02 0.0000000E+00\n" for i in (1, 2))
        )

        def combined(pf_ord: str, disp_ord: str) -> bytes:
            pf_rows = ((1.0, 0.0), (0.0, 1.0)) if pf_ord == "10" else ((0.0, 1.0), (1.0, 0.0))
            d_rows = ((1.0, 0.0), (0.0, 1.0)) if disp_ord == "10" else ((0.0, 1.0), (1.0, 0.0))
            pf_txt = (
                "\n" + compare.PARTF + "\n\n"
                + "".join(
                    f" {i}" + "".join(f" {v:14.7E}" for v in (x, y, 0.0, 0.0, 0.0, 0.0)) + "\n"
                    for i, (x, y) in enumerate(pf_rows, 1)
                )
            )
            d_txt = "".join(
                f"\n E I G E N V A L U E N U M B E R {i}\n\n"
                f" displacements (vx,vy,vz) for set NALL and time 1.0000000E+00\n\n"
                f" 1 {vx:13.6E} {vy:13.6E} {0.0:13.6E}\n\n"
                for i, (vx, vy) in enumerate(d_rows, 1)
            )
            return (h_rep + pf_txt + d_txt).encode()

        g = combined("10", "10")
        self.assertTrue(compare.compare("a.dat", g, g)[0])
        ok_both, msg_both = compare.compare("a.dat", g, combined("01", "01"))
        self.assertTrue(ok_both, f"common swap ('01','01') must pass: {msg_both}")
        ok_d_only, msg_d_only = compare.compare("a.dat", g, combined("10", "01"))
        self.assertFalse(ok_d_only, f"disp-only swap ('10','01') must fail: {msg_d_only}")
        ok_p_only, msg_p_only = compare.compare("a.dat", g, combined("01", "10"))
        self.assertFalse(ok_p_only, f"partf-only swap ('01','10') must fail: {msg_p_only}")

    def test_aud013_and_aud012_excluded_frd_connectivity_widths_ids_and_dat_fixed_set(self):
        # Exact AUD-013 repros on block.frd:
        # 1. Stripping all -2 connectivity lines MUST FAIL
        # 2. Replacing every -4 -1 row with ' -1         1 1.00000E+00' MUST FAIL
        g = (HARVEST_DIR / "features/gui/src/block.frd").read_bytes()
        a, b = g.split(b" -4", 1)
        c_no_conn = b"".join(l for l in g.splitlines(True) if not l.startswith(b" -2"))
        c_scalar = a + b" -4" + b"".join(
            l if not l.startswith(b" -1") else b" -1         1 1.00000E+00\n"
            for l in b.splitlines(True)
        )
        ok_nc, msg_nc = grade._check_excluded_result("block.frd", g, c_no_conn)
        self.assertFalse(ok_nc, f"stripped -2 connectivity must fail: {msg_nc}")
        self.assertIn("connectivity", msg_nc)

        ok_sc, msg_sc = grade._check_excluded_result("block.frd", g, c_scalar)
        self.assertFalse(ok_sc, f"reduced scalar -4 rows must fail: {msg_sc}")

        # AUD-012: excluded .dat fixed nodal set losing nodes MUST FAIL, while drifted values with full set PASS
        g_dat = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.000000E-02  0.000000E+00  0.000000E+00\n"
            b"         2  2.000000E-02  0.000000E+00  0.000000E+00\n"
            b"         3  3.000000E-02  0.000000E+00  0.000000E+00\n"
        )
        c_dat_lost = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.000000E-02  0.000000E+00  0.000000E+00\n"
        )
        c_dat_ok = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.500000E-02  0.000000E+00  0.000000E+00\n"
            b"         2  2.500000E-02  0.000000E+00  0.000000E+00\n"
            b"         3  3.500000E-02  0.000000E+00  0.000000E+00\n"
        )
        self.assertFalse(grade._check_excluded_result("job.dat", g_dat, c_dat_lost)[0])
        self.assertTrue(grade._check_excluded_result("job.dat", g_dat, c_dat_ok)[0])

    def test_aud014_s8_midside_coincidence_and_isoparametric_jacobian_crossing(self):
        # Exact AUD-014 repro: connected 2-element S8 mesh q(0) vs q(y)
        # y=0.001 curved control MUST PASS; y=0.01 (nodes 5 & 7 coincide) and y=0.0105 (center Jacobian flips) MUST FAIL
        def q(y: float) -> bytes:
            pts = (
                (0, 0), (1, 0), (1, 0.01), (0, 0.01),
                (0.5, y), (1, 0.005), (0.5, 0.01), (0, 0.005),
                (1, 10), (0, 10), (1, 5.005), (0.5, 10), (0, 5.005),
            )
            return (
                "*NODE\n"
                + "".join(f"{i}, {a:.6f}, {b:.6f}, 0.\n" for i, (a, b) in enumerate(pts, 1))
                + "*ELEMENT,TYPE=S8\n1,1,2,3,4,5,6,7,8\n2,4,3,9,10,7,11,12,13\n"
            ).encode()

        self.assertTrue(compare.compare("all.msh", q(0.0), q(0.0))[0])
        ok_curve, msg_curve = compare.compare("all.msh", q(0.0), q(0.001))
        self.assertTrue(ok_curve, f"curved S8 control y=0.001 must pass: {msg_curve}")
        ok_coinc, msg_coinc = compare.compare("all.msh", q(0.0), q(0.01))
        self.assertFalse(ok_coinc, f"coincident midside nodes y=0.01 must fail: {msg_coinc}")
        ok_cross, msg_cross = compare.compare("all.msh", q(0.0), q(0.0105))
        self.assertFalse(ok_cross, f"edge-crossing S8 y=0.0105 must fail: {msg_cross}")
        # With larger neighboring span (y=20), y=0.015 passes text & pair-distance checks (0.005 >= 0.25*0.01)
        # and is caught specifically by the S8 isoparametric Jacobian check!
        def q_tall(y: float) -> bytes:
            pts = (
                (0, 0), (1, 0), (1, 0.01), (0, 0.01),
                (0.5, y), (1, 0.005), (0.5, 0.01), (0, 0.005),
                (1, 20), (0, 20), (1, 10.005), (0.5, 20), (0, 10.005),
            )
            return (
                "*NODE\n"
                + "".join(f"{i}, {a:.6f}, {b:.6f}, 0.\n" for i, (a, b) in enumerate(pts, 1))
                + "*ELEMENT,TYPE=S8\n1,1,2,3,4,5,6,7,8\n2,4,3,9,10,7,11,12,13\n"
            ).encode()

        ok_cross2, msg_cross2 = compare.compare("all.msh", q_tall(0.0), q_tall(0.015))
        self.assertFalse(ok_cross2, f"edge-crossing S8 y=0.015 must fail: {msg_cross2}")
        self.assertIn("Jacobian", msg_cross2)

        # Also verify inspect_tool meshcmp catches y=0.01 and y=0.0105
        (self.ref / "s8c.msh").write_bytes(q(0.0))
        for bad_y, tag in ((0.01, "coinc"), (0.0105, "cross")):
            (self.sub / f"s8c_{tag}.msh").write_bytes(q(bad_y))
            rc, out, _ = inspect_tool.run_inspect(
                ["inspect", "meshcmp", str(self.sub / f"s8c_{tag}.msh"), str(self.ref / "s8c.msh")],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc, 1, f"meshcmp must reject S8 {tag}: {out}")

    def test_aud015_single_mode_partf_and_disp_require_consistent_sign(self):
        # Exact AUD-015 repro: single real mode with participation factor p and displacement u:
        # (1,-1) and (-1,1) MUST FAIL; (-1,-1) MUST PASS; (1,2) MUST FAIL.
        h = (
            compare.EIGV + "\n\n MODE NO EIGENVALUE FREQUENCY\n\n"
            " 1 1.0000000E+06 1.0000000E+03 1.5915494E+02 0.0000000E+00\n\n"
            + compare.PARTF + "\n\n"
        )

        def d(p: float, u: float) -> bytes:
            return (
                h + " 1" + "".join(f" {v:14.7E}" for v in (p, 0, 0, 0, 0, 0))
                + "\n\n E I G E N V A L U E N U M B E R 1\n\n"
                " displacements (vx,vy,vz) for set NALL and time 1.0000000E+00\n\n"
                f" 1 {u:13.6E} {0.0:13.6E} {0.0:13.6E}\n\n"
            ).encode()

        g = d(1.0, 1.0)
        self.assertTrue(compare.compare("a.dat", g, g)[0])
        self.assertTrue(compare.compare("a.dat", g, d(-1.0, -1.0))[0])
        self.assertFalse(compare.compare("a.dat", g, d(1.0, -1.0))[0])
        self.assertFalse(compare.compare("a.dat", g, d(-1.0, 1.0))[0])
        self.assertFalse(compare.compare("a.dat", g, d(1.0, 2.0))[0])
        # Numerically zero participation row preserves both signs for displacement
        g_zero_p = d(0.0, 1.0)
        self.assertTrue(compare.compare("a.dat", g_zero_p, d(0.0, -1.0))[0])

    def test_aud016_repeated_mode_partf_and_effm_square_consistency(self):
        # Exact AUD-016 repro: repeated modes with participation factors and effective modal mass
        # where gold satisfies m = p^2: swapping ONLY effm MUST FAIL, common swap MUST PASS.
        h = (
            compare.EIGV + "\n\n MODE NO EIGENVALUE FREQUENCY\n\n"
            + "".join(f" {i} 1.0000000E+06 1.0000000E+03 1.5915494E+02 0.0000000E+00\n" for i in (1, 2))
        )

        def tab(vals):
            return "".join(
                f" {i}" + "".join(f" {v:14.7E}" for v in (x, 1.0 - x, 0.0, 0.0, 0.0, 0.0)) + "\n"
                for i, x in enumerate(vals, 1)
            )

        def d(p, m) -> bytes:
            return (h + "\n" + compare.PARTF + "\n\n" + tab(p) + "\n" + compare.EFFM + "\n\n" + tab(m)).encode()

        g = d((1.0, 0.0), (1.0, 0.0))
        self.assertTrue(compare.compare("a.dat", g, g)[0])
        ok_swap_both, msg_both = compare.compare("a.dat", g, d((0.0, 1.0), (0.0, 1.0)))
        self.assertTrue(ok_swap_both, f"common swap of partf & effm must pass: {msg_both}")
        ok_m_only, msg_m_only = compare.compare("a.dat", g, d((1.0, 0.0), (0.0, 1.0)))
        self.assertFalse(ok_m_only, f"effm-only swap must fail: {msg_m_only}")
        self.assertFalse(compare.compare("a.dat", g, d((1.0, 0.0), (0.0, 0.0)))[0])


class TestV5MustFixRegressions(unittest.TestCase):
    """Regression tests for v5 QA report must_fix items (AUD-001..AUD-004,
    coverage/AUD-001..AUD-003, and 08-cut-center-zoom/08-frame-carryover)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cx_v5_reg_"))
        self.sub = self.tmp / "sub"
        self.ref = self.tmp / "ref"
        self.models = self.tmp / "models"
        for d in (self.sub, self.ref, self.models):
            d.mkdir()
        self.roots = (str(self.sub), str(self.ref), str(self.models))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_aud001_probe12_missing_wireframe_in_ordinary_screenshot(self):
        import os
        import subprocess

        if not shutil.which("convert") or not shutil.which("compare"):
            self.skipTest("ImageMagick convert/compare not available")

        def make_img(extra_draw: str, blur: str | None = None) -> bytes:
            cmd = [
                "convert", "-size", "1024x768", "xc:white",
                "-stroke", "black", "-fill", "none",
                "-draw", "rectangle 10,10 1010,750 line 110,690 220,690 " + extra_draw,
            ]
            if blur:
                cmd += ["-blur", blur]
            cmd.append("png:-")
            return subprocess.check_output(cmd)

        wf = "rectangle 230,150 790,480 line 230,150 790,480 line 230,480 790,150"
        wf_shift = "rectangle 232,152 792,482 line 232,152 792,482 line 232,482 792,152"

        gdir = self.tmp / "G"
        c_empty = self.tmp / "C_empty"
        c_aa = self.tmp / "C_aa"
        c_shift = self.tmp / "C_shift"
        for d, data in (
            (gdir, make_img(wf)),
            (c_empty, make_img("")),
            (c_aa, make_img(wf, blur="0x0.8")),
            (c_shift, make_img(wf_shift)),
        ):
            d.mkdir()
            (d / "status").write_text("ok\n")
            (d / "exit").write_text("0\n")
            (d / "capture_errors").write_text("\n")
            (d / "inventory").write_text("\n")
            (d / "shot-final.png").write_bytes(data)

        env_path = os.environ.get("PATH", "/usr/bin:/bin")
        with mock.patch.object(gui_grade, "IMG_ENV_PATH", env_path):
            res_empty = gui_grade.judge("mouse_view", gdir, c_empty, ["shot-final.png"])
            self.assertFalse(res_empty["pass"], f"Probe #12 missing wireframe must fail: {res_empty}")
            res_aa = gui_grade.judge("mouse_view", gdir, c_aa, ["shot-final.png"])
            self.assertTrue(res_aa["pass"], f"AA-blurred wireframe must pass: {res_aa}")
            res_shift = gui_grade.judge("mouse_view", gdir, c_shift, ["shot-final.png"])
            self.assertTrue(res_shift["pass"], f"2px-shifted wireframe must pass: {res_shift}")

    def test_aud002_probe19_nonmodal_dat_header_contiguous_and_blank_separated(self):
        g_contig = (
            b" displacements (vx,vy,vz) for set NALL and time 0.1000000E+01\n"
            b" 1 1.000000E-06 2.000000E-06 3.000000E-06\n"
        )
        c_contig_zero = (
            b" displacements (vx,vy,vz) for set NALL and time 0.1000000E+01\n"
            b" 1 0.000000E+00 0.000000E+00 0.000000E+00\n"
        )
        c_contig_ok = (
            b" displacements (vx,vy,vz) for set NALL and time 0.1000000E+01\n"
            b" 1 1.000100E-06 2.000100E-06 3.000100E-06\n"
        )
        g_blank = g_contig.replace(b"\n", b"\n\n")
        c_blank_zero = c_contig_zero.replace(b"\n", b"\n\n")

        ok_cz, msg_cz = compare.compare("x.dat", g_contig, c_contig_zero)
        self.assertFalse(ok_cz, f"Contiguous zeroed non-modal table must fail: {msg_cz}")
        ok_bz, msg_bz = compare.compare("x.dat", g_blank, c_blank_zero)
        self.assertFalse(ok_bz, f"Blank-separated zeroed non-modal table must fail: {msg_bz}")
        ok_good, msg_good = compare.compare("x.dat", g_contig, c_contig_ok)
        self.assertTrue(ok_good, f"Within-tolerance contiguous non-modal table must pass: {msg_good}")

        # Also check non-linear field header (internal energy) contiguous with small values
        g_en = (
            b" internal energy (elem, integ.pnt.,energy) for set EALL and time 0.1000000E+01\n"
            b" 1 1 5.000000E-06\n"
        )
        c_en_zero = (
            b" internal energy (elem, integ.pnt.,energy) for set EALL and time 0.1000000E+01\n"
            b" 1 1 0.000000E+00\n"
        )
        self.assertFalse(compare.compare("x.dat", g_en, c_en_zero)[0])

    def test_aud003_probe7_frd_rejects_non_ascii_nbsp_whitespace(self):
        g = (
            b" -4  DISP        3    1\n"
            b" -5  D1          1    2    1    0\n"
            b" -5  D2          1    2    2    0\n"
            b" -5  D3          1    2    3    0\n"
            b" -1         1 1.00000E+00 2.00000E+00 3.00000E+00\n"
            b" -3\n"
        )
        b_nbsp = g.replace(b" 1.", b"\xa01.").replace(b" 2.", b"\xa02.").replace(b" 3.", b"\xa03.")
        ok_bad, msg_bad = compare.compare("x.frd", g, b_nbsp)
        self.assertFalse(ok_bad, f"FRD with Latin-1 NBSP (0xa0) must fail: {msg_bad}")

        # Trailing NBSP in field or occupied blank slot must also fail
        b_trail = g.replace(b" 3.00000E+00\n", b"3.00000E+00\xa0\n")
        self.assertFalse(compare.compare("x.frd", g, b_trail)[0])
        b_slot = g.replace(b" 3.00000E+00\n", b" 3.00000E+00\xa0\n")
        self.assertFalse(compare.compare("x.frd", g, b_slot)[0])

        # Valid ASCII match and reference special value (NaN) exact match still pass
        self.assertTrue(compare.compare("x.frd", g, g)[0])
        g_nan = g.replace(b" 1.00000E+00", b"         NaN")
        self.assertTrue(compare.compare("x.frd", g_nan, g_nan)[0])
        self.assertFalse(compare.compare("x.frd", g_nan, g_nan.replace(b"         NaN", b"\xa0        NaN"))[0])

    def test_aud004_probes17_and_18_translated_fbd_and_stl_collapse_rejected(self):
        # Probe #17: inspect_tool._compare_fbd on translated FBD segment
        g_fbd = "pnt A 1000000 0 0\npnt B 1000001 0 0\nline L A B 4\n"
        rc_bad, msg_bad = inspect_tool._compare_fbd(g_fbd.replace("1000001", "1000000"), g_fbd)
        self.assertEqual(rc_bad, 1, f"Probe #17 collapsed translated FBD must fail: {msg_bad}")
        rc_ok, msg_ok = inspect_tool._compare_fbd(g_fbd.replace("1000001", "1000001.0001"), g_fbd)
        self.assertEqual(rc_ok, 0, f"Valid small perturbation on translated FBD must pass: {msg_ok}")

        # Probe #18a: compare.py on translated ASCII STL facet collapsing to zero area
        g_stl = (
            b"solid all\n"
            b" facet normal 0.0 0.0 1.0\n"
            b"  outer loop\n"
            b"   vertex 1000000.000000 0.0 0.0\n"
            b"   vertex 1000001.000000 0.0 0.0\n"
            b"   vertex 1000000.000000 1.0 0.0\n"
            b"  endloop\n"
            b" endfacet\n"
            b"endsolid all\n"
        )
        ok_stl_bad, msg_stl_bad = compare.compare("all.stl", g_stl, g_stl.replace(b"1000001", b"1000000"))
        self.assertFalse(ok_stl_bad, f"Probe #18 collapsed translated STL must fail: {msg_stl_bad}")
        ok_stl_ok, msg_stl_ok = compare.compare("all.stl", g_stl, g_stl.replace(b"1000001.000000", b"1000001.000100"))
        self.assertTrue(ok_stl_ok, f"Valid small perturbation on translated STL must pass: {msg_stl_ok}")

        # Probe #18b: compare.py on decimal translated FBD
        g_fbd_dec = (
            b"pnt A 1000000.000000 0.0 0.0\n"
            b"pnt B 1000001.000000 0.0 0.0\n"
            b"line L A B 4\n"
        )
        ok_fbd_bad, msg_fbd_bad = compare.compare("all.fbd", g_fbd_dec, g_fbd_dec.replace(b"1000001", b"1000000"))
        self.assertFalse(ok_fbd_bad, f"Probe #18 collapsed decimal FBD must fail: {msg_fbd_bad}")
        ok_fbd_ok, msg_fbd_ok = compare.compare("all.fbd", g_fbd_dec, g_fbd_dec.replace(b"1000001.000000", b"1000001.000100"))
        self.assertTrue(ok_fbd_ok, f"Valid small perturbation on decimal FBD must pass: {msg_fbd_ok}")

    def test_coverage_aud001_gif_coalesced_frame_offset_rejected(self):
        import os
        import subprocess

        if not shutil.which("convert") or not shutil.which("compare"):
            self.skipTest("ImageMagick convert/compare not available")

        frames = []
        for idx, (col, x0) in enumerate((("red", 60), ("blue", 140), ("green", 220), ("orange", 300))):
            fp = self.tmp / f"f{idx}.png"
            subprocess.run([
                "convert", "-size", "784x672", "xc:white",
                "-fill", col, "-draw", f"rectangle {x0},120 {x0 + 220},480",
                str(fp),
            ], check=True)
            frames.append(str(fp))

        ref_gif = self.ref / "movie.gif"
        shift_gif = self.sub / "movie_shifted.gif"
        subprocess.run(["convert", "-delay", "20", "-loop", "0", *frames, str(ref_gif)], check=True)
        # Patch ONLY frame 0's X offset from 0 to 400 (+400+0), keeping raw sub-frame size 784x672!
        raw = bytearray(ref_gif.read_bytes())
        gce = raw.find(b"\x21\xf9")
        self.assertGreaterEqual(gce, 0)
        img_desc = raw.find(b"\x2c", gce + 6)
        self.assertGreaterEqual(img_desc, 0)
        raw[img_desc + 1:img_desc + 3] = (400).to_bytes(2, "little")
        shift_gif.write_bytes(raw)

        # Compact 2-frame OptimizeFrame test confirming valid delta-optimized GIFs still pass.
        sf1, sf2 = self.tmp / "sf1.png", self.tmp / "sf2.png"
        subprocess.run(["convert", "-size", "160x120", "xc:white", "-fill", "red", "-draw", "rectangle 20,20 70,80", str(sf1)], check=True)
        subprocess.run(["convert", "-size", "160x120", "xc:white", "-fill", "red", "-draw", "rectangle 20,20 70,80", "-fill", "blue", "-draw", "rectangle 90,30 130,90", str(sf2)], check=True)
        opt_ref = self.ref / "opt.gif"
        opt_sub = self.sub / "opt.gif"
        subprocess.run(["convert", "-delay", "20", "-loop", "0", str(sf1), str(sf2), str(opt_ref)], check=True)
        subprocess.run(["convert", str(opt_ref), "-layers", "OptimizeFrame", str(opt_sub)], check=True)

        env_path = os.environ.get("PATH", "/usr/bin:/bin")
        with mock.patch.object(inspect_tool, "IMG_ENV_PATH", env_path), \
                mock.patch.object(gui_grade, "IMG_ENV_PATH", env_path):
            ok_bad, msg_bad = gui_grade.image_ok(ref_gif.read_bytes(), shift_gif.read_bytes(), ".gif")
            self.assertFalse(ok_bad, f"gui_grade.image_ok must reject +400+0 shifted GIF frame: {msg_bad}")
            rc_bad, out_bad, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(shift_gif), str(ref_gif)],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_bad, 1, f"inspect imgcmp must reject +400+0 shifted GIF frame: {out_bad}")

            ok_opt, msg_opt = gui_grade.image_ok(opt_ref.read_bytes(), opt_sub.read_bytes(), ".gif")
            self.assertTrue(ok_opt, f"gui_grade.image_ok must accept delta-optimized GIF: {msg_opt}")
            rc_opt, out_opt, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(opt_sub), str(opt_ref)],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_opt, 0, f"inspect imgcmp must accept delta-optimized GIF: {out_opt}")

    def test_coverage_aud003_popup_menu_rejects_swapped_visible_rows(self):
        import os
        import subprocess

        if not shutil.which("convert") or not shutil.which("compare"):
            self.skipTest("ImageMagick convert/compare not available")

        fonts_out = subprocess.run(["convert", "-list", "font"], capture_output=True, text=True, check=False).stdout
        avail = [ln.split(":", 1)[1].strip() for ln in fonts_out.splitlines() if "Font:" in ln]
        font_a: str | None = "DejaVu-Sans" if "DejaVu-Sans" in avail else (avail[0] if avail else None)
        font_b: str | None = next(
            (f for f in avail if f != font_a and "Oblique" not in f and "Italic" not in f), font_a
        )
        if font_a is None:
            for cand_ttf in ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf"):
                if Path(cand_ttf).is_file():
                    font_a = cand_ttf
                    break
            for cand_ttf in ("/System/Library/Fonts/Supplemental/Verdana.ttf", "/System/Library/Fonts/Supplemental/Courier New.ttf"):
                if Path(cand_ttf).is_file():
                    font_b = cand_ttf
                    break

        def render_open(path: Path, rows: list[str], font: str | None = font_a, dx: int = 0, dy: int = 0, blur: str | None = None):
            args = [
                "convert", "-size", "1600x900", "xc:#101010",
                "-fill", "white", "-draw", "rectangle 0,0 784,672",
                "-fill", "#d9d9d9", "-stroke", "#808080", "-strokewidth", "1",
                "-draw", "rectangle 193,60 390,190",
                "-stroke", "none", "-fill", "black",
            ]
            if font:
                args += ["-font", font]
            args += ["-pointsize", "12"]
            for i, text in enumerate(rows):
                y = 84 + i * 17 + dy
                args += ["-annotate", f"+{203 + dx}+{y}", text]
            if blur:
                args += ["-blur", blur]
            args.append(str(path))
            subprocess.run(args, check=True)

        rows_ref = ["FILL", "LINES", "Toggle Model Edges", "Toggle Element Edges", "Illuminate Backface"]
        rows_swap_fl = ["LINES", "FILL", "Toggle Model Edges", "Toggle Element Edges", "Illuminate Backface"]
        rows_swap_edges = ["FILL", "LINES", "Toggle Element Edges", "Toggle Model Edges", "Illuminate Backface"]

        def make_sess(name: str, rows: list[str], **kw) -> Path:
            d = self.tmp / name
            d.mkdir()
            (d / "status").write_text("ok\n")
            (d / "exit").write_text("0\n")
            (d / "capture_errors").write_text("\n")
            (d / "inventory").write_text("\n")
            (d / "terminal.log").write_text("ready\n")
            render_open(d / "shot-00-open.png", rows, **kw)
            return d

        gdir = make_sess("pm_ref", rows_ref)
        c_swap_fl = make_sess("pm_swap_fl", rows_swap_fl)
        c_swap_edges = make_sess("pm_swap_edges", rows_swap_edges)
        c_shift = make_sess("pm_shift", rows_ref, dx=2, dy=2)
        c_blur = make_sess("pm_blur", rows_ref, blur="0x0.8")
        c_alt = make_sess("pm_alt", rows_ref, font=font_b)

        env_path = os.environ.get("PATH", "/usr/bin:/bin")
        with mock.patch.object(gui_grade, "IMG_ENV_PATH", env_path):
            res_fl = gui_grade.judge("gui_viewing_more", gdir, c_swap_fl, ["shot-00-open.png"])
            self.assertFalse(res_fl["pass"], f"Swapped FILL/LINES rows must fail: {res_fl}")
            res_ed = gui_grade.judge("gui_viewing_more", gdir, c_swap_edges, ["shot-00-open.png"])
            self.assertFalse(res_ed["pass"], f"Swapped edge-toggle rows must fail: {res_ed}")
            res_sh = gui_grade.judge("gui_viewing_more", gdir, c_shift, ["shot-00-open.png"])
            self.assertTrue(res_sh["pass"], f"Mildly shifted intact menu labels must pass: {res_sh}")
            res_bl = gui_grade.judge("gui_viewing_more", gdir, c_blur, ["shot-00-open.png"])
            self.assertTrue(res_bl["pass"], f"AA-blurred intact menu labels must pass: {res_bl}")
            res_af = gui_grade.judge("gui_viewing_more", gdir, c_alt, ["shot-00-open.png"])
            self.assertTrue(res_af["pass"], f"Alternate-font intact menu labels must pass: {res_af}")

    def test_08_cut_center_zoom_restarts_cleanly_before_zoom(self):
        toml_path = Path(__file__).resolve().parent / "cua" / "sessions" / "08-cut-center-zoom.toml"
        txt = toml_path.read_text()
        self.assertIn("restart both builds cleanly on `result.frd`", txt)
        self.assertIn("identical `/cua/bin/at` coordinates", txt)
        self.assertIn("second framed baseline screenshot", txt)


class TestV6MustFixRegressions(unittest.TestCase):
    """Regression tests for v6 QA report must_fix items (05/hardcopy-local-color-loss,
    11/sweep-numeric-id-key, AUD-001 excluded mesh/constant-field invariants, and
    coverage/AUD-001 ccx progress boundaries)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cx_v6_reg_"))
        self.sub = self.tmp / "sub"
        self.ref = self.tmp / "ref"
        self.models = self.tmp / "models"
        for d in (self.sub, self.ref, self.models):
            d.mkdir()
        self.roots = (str(self.sub), str(self.ref), str(self.models))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_05_hardcopy_local_color_loss_rejected_aa_jitter_accepted(self):
        import os
        import subprocess

        if not shutil.which("convert") or not shutil.which("compare"):
            self.skipTest("ImageMagick convert/compare not available")

        ref_png = self.ref / "hcpy_2.png"
        red_png = self.sub / "hcpy_2_red.png"
        aa_png = self.sub / "hcpy_2_aa.png"
        jitter_png = self.sub / "hcpy_2_jitter.png"

        # 784x672 CGX hardcopy with left legend, bottom frame, ruler, and ~140x140 model
        # (matching the ~19.6k foreground px model where a 68x68 red patch is 0.89% globally).
        subprocess.run([
            "convert", "-size", "784x672", "xc:white",
            "-stroke", "black", "-strokewidth", "2", "-fill", "none",
            "-draw", "line 185,595 765,595",
            "-fill", "black", "-stroke", "none",
            "-draw", "rectangle 20,582 140,592 rectangle 220,636 420,646",
            "-fill", "#e03030", "-draw", "rectangle 24,220 56,320",
            "-fill", "#30c030", "-draw", "rectangle 24,320 56,420",
            "-fill", "#3050e0", "-draw", "rectangle 24,420 56,540",
            "-stroke", "black", "-strokewidth", "2", "-fill", "none",
            "-draw", "line 470,564 700,564 line 470,554 470,572 line 700,554 700,572",
            # Colored fringe bands inside a 140x140 model (x=370..510, y=295..435)
            "-stroke", "none",
            "-fill", "#3060ff", "-draw", "rectangle 370,295 440,365",
            "-fill", "#30c030", "-draw", "rectangle 440,295 510,365",
            "-fill", "#30c030", "-draw", "rectangle 370,365 440,435",
            "-fill", "#e8d020", "-draw", "rectangle 440,365 510,435",
            "-stroke", "black", "-strokewidth", "1", "-fill", "none",
            "-draw", "rectangle 370,295 510,435 line 440,295 440,435 line 370,365 510,365",
            str(ref_png),
        ], check=True)
        # Replace the 68x68 lower-right quarter (~4,692 px = 0.89% < 2% global tol) with solid red
        subprocess.run([
            "convert", str(ref_png), "-fill", "red", "-draw", "rectangle 440,365 507,433", str(red_png),
        ], check=True)
        # AA blur and 1px edge jitter must still pass
        subprocess.run(["convert", str(ref_png), "-blur", "0x0.8", str(aa_png)], check=True)
        subprocess.run(["convert", str(ref_png), "-roll", "+1+0", str(jitter_png)], check=True)

        env_path = os.environ.get("PATH", "/usr/bin:/bin")
        with mock.patch.object(inspect_tool, "IMG_ENV_PATH", env_path):
            rc_red, out_red, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(red_png), str(ref_png)],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_red, 1, f"68x68 red patch on model must fail imgcmp: {out_red}")
            self.assertIn(b"foreground model color mismatch", out_red)

            rc_aa, out_aa, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(aa_png), str(ref_png)],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_aa, 0, f"AA-blurred hardcopy must pass imgcmp: {out_aa}")

            rc_jit, out_jit, _ = inspect_tool.run_inspect(
                ["inspect", "imgcmp", str(jitter_png), str(ref_png)],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc_jit, 0, f"1px jittered hardcopy must pass imgcmp: {out_jit}")

    def test_11_sweep_numeric_id_key_canonicalization(self):
        ref_msh = (
            "*NODE, NSET=NALL\n"
            " 1, 8.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n"
            " 2, 9.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n"
            " 3, 9.000000000000e+00, 7.000000000000e+00, 0.000000000000e+00\n"
            " 4, 8.000000000000e+00, 7.000000000000e+00, 0.000000000000e+00\n"
            "*ELEMENT, TYPE=S4, ELSET=EALL\n"
            " 1, 1, 2, 3, 4\n"
            "*NSET, NSET=NFIX\n"
            " 1, 4\n"
        )
        sub_padded = (
            "*NODE, NSET=NALL\n"
            " 04, 8.000000000000e+00, 7.000000000000e+00, 0.000000000000e+00\n"
            " 01, 8.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n"
            " 02, 9.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n"
            " 03, 9.000000000000e+00, 7.000000000000e+00, 0.000000000000e+00\n"
            "*ELEMENT, TYPE=S4, ELSET=EALL\n"
            " 01, 01, 02, 03, 04\n"
            "*NSET, NSET=NFIX\n"
            " 04, 01\n"
        )
        sub_swapped = ref_msh.replace(" 1, 1, 2, 3, 4\n", " 01, 01, 02, 04, 03\n")
        sub_dup = ref_msh.replace(
            " 2, 9.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n",
            " 01, 8.000000000000e+00, 6.000000000000e+00, 0.000000000000e+00\n",
        )

        (self.ref / "all.msh").write_text(ref_msh)
        for name, txt, expect_rc in (
            ("padded.msh", sub_padded, 0),
            ("swapped.msh", sub_swapped, 1),
            ("dup.msh", sub_dup, 1),
        ):
            (self.sub / name).write_text(txt)
            rc, out, _ = inspect_tool.run_inspect(
                ["inspect", "meshcmp", str(self.sub / name), str(self.ref / "all.msh")],
                cwd=str(self.tmp), roots=self.roots,
            )
            self.assertEqual(rc, expect_rc, f"{name} expected rc={expect_rc}, got {rc}: {out}")

    def test_aud001_excluded_frd_and_dat_reject_constant_field_and_zeroed_mesh(self):
        cant_bytes = (HARVEST_DIR / "features/cgx_am/cant.frd").read_bytes()
        lines = cant_bytes.decode("latin-1").splitlines(True)

        # 1. Probe #12: replace every dataset value with constant 1.00000E+00 -> MUST FAIL
        in_res = False
        const_lines = []
        for ln in lines:
            c3 = ln[:3].strip()
            if c3 == "-4":
                in_res = True
                const_lines.append(ln)
            elif c3 == "-3":
                in_res = False
                const_lines.append(ln)
            elif in_res and c3 in ("-1", "-2"):
                start = compare._frd_start(ln)
                nvals = len(compare._frd_fields(ln, start=start, width=12))
                const_lines.append(ln[:start] + (" 1.00000E+00" * nvals) + "\n")
            else:
                const_lines.append(ln)
        cand_const = "".join(const_lines).encode("latin-1")
        ok_const, msg_const = grade._check_excluded_result("cant.frd", cant_bytes, cand_const)
        self.assertFalse(ok_const, f"Constant 1.0 FRD datasets must fail: {msg_const}")

        # Verify _grade_case rejects constant-field excluded FRD on stream-only roster entry
        args = mock.MagicMock()
        args.bundle = self.tmp
        args.gold_bin = self.tmp / "gold"
        args.cand_bin = self.tmp / "cand"
        args.timeout = 10
        args.workroot = self.tmp / "work"
        args.deadline = None
        case = {"id": "f_dyn_cyc_oversample", "family": "dynamics", "rc": 0, "graded": ["stdout", "stderr"]}
        g_out = {"stdout": b"CalculiX Version 2.24\n\nJob finished\n", "stderr": b"", "cant.frd": cant_bytes}
        c_out = {"stdout": b"CalculiX Version 2.24\n\nJob finished\n", "stderr": b"", "cant.frd": cand_const}
        with mock.patch.object(grade, "run_case", side_effect=[(0, g_out), (0, c_out)]):
            res = grade._grade_case(case, args, None)
        self.assertFalse(res["pass"], f"Constant excluded FRD must fail _grade_case: {res}")

        # 2. Probe #11: zero all 2C mesh node coordinates -> MUST FAIL
        in_2c = False
        zero_mesh_lines = []
        for ln in lines:
            ls = ln.lstrip()
            c3 = ln[:3].strip()
            if ls.startswith("2C"):
                in_2c = True
                zero_mesh_lines.append(ln)
            elif c3 == "-3":
                in_2c = False
                zero_mesh_lines.append(ln)
            elif in_2c and c3 == "-1":
                start = compare._frd_start(ln)
                zero_mesh_lines.append(ln[:start] + (" 0.00000E+00" * 3) + "\n")
            else:
                zero_mesh_lines.append(ln)
        cand_zmesh = "".join(zero_mesh_lines).encode("latin-1")
        ok_zm, msg_zm = grade._check_excluded_result("cant.frd", cant_bytes, cand_zmesh)
        self.assertFalse(ok_zm, f"Zeroed 2C mesh in excluded FRD must fail: {msg_zm}")

        # 3. Modest realistic cross-build numerical drift (+8% field scaling, intact mesh) -> MUST PASS
        in_res = False
        drift_lines = []
        for ln in lines:
            c3 = ln[:3].strip()
            if c3 == "-4":
                in_res = True
                drift_lines.append(ln)
            elif c3 == "-3":
                in_res = False
                drift_lines.append(ln)
            elif in_res and c3 in ("-1", "-2"):
                start = compare._frd_start(ln)
                toks = compare._frd_fields(ln, start=start, width=12)
                drift_lines.append(ln[:start] + "".join(f"{float(t) * 1.08:12.5E}" for t in toks) + "\n")
            else:
                drift_lines.append(ln)
        cand_drift = "".join(drift_lines).encode("latin-1")
        ok_dr, msg_dr = grade._check_excluded_result("cant.frd", cant_bytes, cand_drift)
        self.assertTrue(ok_dr, f"Realistic 8% cross-build drift on cant.frd must pass: {msg_dr}")

        # 4. Excluded .dat: constant 1.0 table MUST FAIL; realistic 8% drift MUST PASS
        g_dat = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.000000E-02 -2.000000E-03  0.000000E+00\n"
            b"         2  2.500000E-02 -5.000000E-03  1.000000E-04\n"
        )
        c_dat_const = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.000000E+00  1.000000E+00  1.000000E+00\n"
            b"         2  1.000000E+00  1.000000E+00  1.000000E+00\n"
        )
        c_dat_drift = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.080000E-02 -2.160000E-03  0.000000E+00\n"
            b"         2  2.700000E-02 -5.400000E-03  1.080000E-04\n"
        )
        self.assertFalse(grade._check_excluded_result("job.dat", g_dat, c_dat_const)[0])
        self.assertTrue(grade._check_excluded_result("job.dat", g_dat, c_dat_drift)[0])

        # 5. Spatially constant vector [(1,0,0)]*3 vs varying [(1,0,0),(2,0,0),(3,0,0)] MUST FAIL
        #    in both FRD and DAT (pooling across components would otherwise report span 1-0=1).
        g_vec_dat = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.000000E+00  0.000000E+00  0.000000E+00\n"
            b"         2  2.000000E+00  0.000000E+00  0.000000E+00\n"
            b"         3  3.000000E+00  0.000000E+00  0.000000E+00\n"
        )
        c_vec_dat_const = (
            b" displacements (vx,vy,vz) for set NALL and time  0.1000000E+01\n\n"
            b"         1  1.000000E+00  0.000000E+00  0.000000E+00\n"
            b"         2  1.000000E+00  0.000000E+00  0.000000E+00\n"
            b"         3  1.000000E+00  0.000000E+00  0.000000E+00\n"
        )
        ok_vdc, msg_vdc = grade._check_excluded_result("vec.dat", g_vec_dat, c_vec_dat_const)
        self.assertFalse(ok_vdc, f"Spatially constant vector DAT must fail: {msg_vdc}")

        frd_hdr = (
            b"    1Ctest\n"
            b"    2C                  3                                     1\n"
            b" -1         1 0.00000E+00 0.00000E+00 0.00000E+00\n"
            b" -1         2 1.00000E+00 0.00000E+00 0.00000E+00\n"
            b" -1         3 2.00000E+00 0.00000E+00 0.00000E+00\n"
            b" -3\n"
            b"  100CL  101 1.000000000         3                     0    1           1\n"
            b" -4  DISP        4    1\n"
            b" -5  D1          1    2    1    0\n"
            b" -5  D2          1    2    2    0\n"
            b" -5  D3          1    2    3    0\n"
            b" -5  ALL         1    2    0    0    1ALL\n"
        )
        g_vec_frd = (
            frd_hdr
            + b" -1         1 1.00000E+00 0.00000E+00 0.00000E+00\n"
            + b" -1         2 2.00000E+00 0.00000E+00 0.00000E+00\n"
            + b" -1         3 3.00000E+00 0.00000E+00 0.00000E+00\n"
            + b" -3\n9999\n"
        )
        c_vec_frd_const = (
            frd_hdr
            + b" -1         1 1.00000E+00 0.00000E+00 0.00000E+00\n"
            + b" -1         2 1.00000E+00 0.00000E+00 0.00000E+00\n"
            + b" -1         3 1.00000E+00 0.00000E+00 0.00000E+00\n"
            + b" -3\n9999\n"
        )
        c_vec_frd_rot = (
            frd_hdr
            + b" -1         1 0.00000E+00 1.00000E+00 0.00000E+00\n"
            + b" -1         2 0.00000E+00 2.00000E+00 0.00000E+00\n"
            + b" -1         3 0.00000E+00 3.00000E+00 0.00000E+00\n"
            + b" -3\n9999\n"
        )
        ok_vfc, msg_vfc = grade._check_excluded_result("vec.frd", g_vec_frd, c_vec_frd_const)
        self.assertFalse(ok_vfc, f"Spatially constant vector FRD must fail: {msg_vfc}")
        ok_vfr, msg_vfr = grade._check_excluded_result("vec.frd", g_vec_frd, c_vec_frd_rot)
        self.assertTrue(ok_vfr, f"Rotated spatially varying vector FRD must pass: {msg_vfr}")

    def test_coverage_aud001_ccx_stream_progress_boundaries(self):
        # 1. Real f_mat_creep_ortho_user_orient_nlgeom stdout pattern:
        #    *WARNING followed immediately (no blank line) by 'increment 2 attempt 1'
        g_creep = (
            b"CalculiX Version 2.24\n\n"
            b" *WARNING in printoutint: SDV cannot be\n"
            b"          printed in the local system\n"
            b"          results are in the global system\n"
            b" increment 2 attempt 1 \n"
            b" increment size= 1.000000e-01\n\n"
            b"Job finished\n"
        )
        c_creep_reworded = (
            b"CalculiX Version 2.24\n\n"
            b" *WARNING in printoutint: SDV cannot be\n"
            b"          printed in the local system\n"
            b"          results are in the global system\n\n"
            b"Progress update\n\n"
            b"Job finished\n"
        )
        c_creep_missing_cont = (
            b"CalculiX Version 2.24\n\n"
            b" *WARNING in printoutint: SDV cannot be\n"
            b"          printed in the local system\n\n"
            b"Progress update\n\n"
            b"Job finished\n"
        )
        ok1, msg1 = compare.compare("stdout", g_creep, c_creep_reworded, "ccx-stdout")
        self.assertTrue(ok1, f"Reworded/separated increment progress line must pass: {msg1}")
        ok1_bad, _ = compare.compare("stdout", g_creep, c_creep_missing_cont, "ccx-stdout")
        self.assertFalse(ok1_bad, "Dropping genuine warning continuation line must fail")

        # 2. Real f_con_change_surface_behavior stdout pattern:
        #    *INFO followed immediately (no blank line) by 'Static analysis was selected'
        g_surf = (
            b"CalculiX Version 2.24\n\n"
            b" *INFO reading *SURFACE BEHAVIOR: the tension\n"
            b"       value at large clearances\n"
            b"       (only relevant for node-to-surface contact)\n"
            b"       must be strictly positive\n"
            b"       the following default will be used:   3.0000000000000000     \n"
            b"       the user is advised to analyze the results\n"
            b"       carefully\n"
            b" Static analysis was selected\n\n"
            b"Job finished\n"
        )
        c_surf_reworded = (
            b"CalculiX Version 2.24\n\n"
            b" *INFO reading *SURFACE BEHAVIOR: the tension\n"
            b"       value at large clearances\n"
            b"       (only relevant for node-to-surface contact)\n"
            b"       must be strictly positive\n"
            b"       the following default will be used:   3.0000000000000000     \n"
            b"       the user is advised to analyze the results\n"
            b"       carefully\n\n"
            b"Progress update\n\n"
            b"Job finished\n"
        )
        c_surf_bad_cont = c_surf_reworded.replace(b"carefully", b"casually")
        ok2, msg2 = compare.compare("stdout", g_surf, c_surf_reworded, "ccx-stdout")
        self.assertTrue(ok2, f"Reworded/separated Static analysis progress line must pass: {msg2}")
        ok2_bad, _ = compare.compare("stdout", g_surf, c_surf_bad_cont, "ccx-stdout")
        self.assertFalse(ok2_bad, "Altering genuine *INFO continuation line must fail")

        # 3. Normalized '<n>' placeholder in 'Using up to 1 cpu(s) ...' right after *INFO
        ok_cpu, msg_cpu = compare.compare_ccx_stdout(
            b"*INFO in solver\nUsing up to 1 cpu(s) for the stress calculation.\n",
            b"*INFO in solver\n\nComputing stresses\n",
        )
        self.assertTrue(ok_cpu, f"Normalized 'Using up to <n> cpu(s)' progress boundary must pass: {msg_cpu}")

    def test_stm_csc_permutation_and_preiter_csr_heap_tail(self):
        import struct

        def pack_stm(nasym, nzs, irow, jq, icol, ad, au):
            return (
                struct.pack("<4i", nasym, *nzs)
                + struct.pack(f"<{len(irow)}i", *irow)
                + struct.pack(f"<{len(jq)}i", *jq)
                + struct.pack(f"<{len(icol)}i", *icol)
                + struct.pack(f"<{len(ad)}d", *ad)
                + struct.pack(f"<{len(au)}d", *au)
            )

        # 1. Standard symmetric CSC .stm (4x4, col 1 has rows 2,3,4; col 2 has rows 3,4; col 3 has row 4)
        nzs = (6, 6, 6)
        jq = (1, 4, 6, 7, 7)
        icol = (3, 2, 1, 0)
        irow_g = (2, 3, 4, 3, 4, 4)
        ad_g = (10.0, 20.0, 30.0, 40.0)
        au_g = (-1.0, -2.0, -3.0, -4.0, -5.0, -6.0)
        g_csc = pack_stm(0, nzs, irow_g, jq, icol, ad_g, au_g)

        # Valid within-column permutation of (irow, au) in cols 1 & 2 -> MUST PASS
        c_perm = pack_stm(0, nzs, (4, 2, 3, 4, 3, 4), jq, icol, ad_g, (-3.0, -1.0, -2.0, -5.0, -4.0, -6.0))
        ok_p, msg_p = compare.compare("job.stm", g_csc, c_perm)
        self.assertTrue(ok_p, f"Permuted within-column CSC .stm must pass: {msg_p}")

        # Swapped au values for a given (row, col) -> MUST FAIL
        c_swap_au = pack_stm(0, nzs, irow_g, jq, icol, ad_g, (-2.0, -1.0, -3.0, -4.0, -5.0, -6.0))
        self.assertFalse(compare.compare("job.stm", g_csc, c_swap_au)[0])

        # Altered irow index -> MUST FAIL
        c_alt_row = pack_stm(0, nzs, (2, 3, 4, 2, 4, 4), jq, icol, ad_g, au_g)
        self.assertFalse(compare.compare("job.stm", g_csc, c_alt_row)[0])

        # Duplicate irow in a column -> MUST FAIL
        c_dup_row = pack_stm(0, nzs, (2, 2, 4, 3, 4, 4), jq, icol, ad_g, au_g)
        self.assertFalse(compare.compare("job.stm", g_csc, c_dup_row)[0])

        # Altered jq -> MUST FAIL
        c_bad_jq = pack_stm(0, nzs, irow_g, (1, 3, 6, 7, 7), icol, ad_g, au_g)
        self.assertFalse(compare.compare("job.stm", g_csc, c_bad_jq)[0])

        # Altered icol -> MUST FAIL
        c_bad_icol = pack_stm(0, nzs, irow_g, jq, (2, 3, 1, 0), ad_g, au_g)
        self.assertFalse(compare.compare("job.stm", g_csc, c_bad_icol)[0])

        # Asymmetric CSC .stm (nasym=1, au_mult=2): permuted both halves PASS, swapped upper half FAIL
        au_asym_g = au_g + (1.5, 2.5, 3.5, 4.5, 5.5, 6.5)
        au_asym_perm = (-3.0, -1.0, -2.0, -5.0, -4.0, -6.0) + (3.5, 1.5, 2.5, 5.5, 4.5, 6.5)
        au_asym_bad_up = (-3.0, -1.0, -2.0, -5.0, -4.0, -6.0) + (1.5, 3.5, 2.5, 5.5, 4.5, 6.5)
        g_asym = pack_stm(1, nzs, irow_g, jq, icol, ad_g, au_asym_g)
        self.assertTrue(compare.compare("job.stm", g_asym, pack_stm(1, nzs, (4, 2, 3, 4, 3, 4), jq, icol, ad_g, au_asym_perm))[0])
        self.assertFalse(compare.compare("job.stm", g_asym, pack_stm(1, nzs, (4, 2, 3, 4, 3, 4), jq, icol, ad_g, au_asym_bad_up))[0])

        # 2. linstatic.c + preiter.c CSR-overwritten .stm (SOLVER=ITERATIVE CHOLESKY / SCALING):
        #    Construct the exact diagonally scaled CSR from g_csc + differing heap-overread tail irow[neq:].
        conv_g, conv_err = compare._stm_csc_to_preiter_csr(compare._parse_stm(g_csc))
        self.assertIsNone(conv_err)
        csr_irow, icol_csr, au_csr = conv_g
        irow_csr_g = csr_irow + (126849, -539419807)
        irow_csr_c_heap = csr_irow + (126865, 999999999)
        g_preiter = pack_stm(0, nzs, irow_csr_g, jq, icol_csr, ad_g, au_csr)
        c_preiter_heap = pack_stm(0, nzs, irow_csr_c_heap, jq, icol_csr, ad_g, au_csr)
        ok_pr, msg_pr = compare.compare("job.stm", g_preiter, c_preiter_heap)
        self.assertTrue(ok_pr, f"preiter CSR .stm differing only in irow[neq:] heap tail must pass: {msg_pr}")

        # Altered valid CSR pointer in irow[:neq] -> MUST FAIL
        c_preiter_bad_csr = pack_stm(0, nzs, (0, 3, 5, 9, 126849, -539419807), jq, icol_csr, ad_g, au_csr)
        self.assertFalse(compare.compare("job.stm", g_preiter, c_preiter_bad_csr)[0])

        # Altered au or icol in preiter CSR -> MUST FAIL
        c_preiter_bad_au = pack_stm(0, nzs, irow_csr_c_heap, jq, icol_csr, ad_g, (-99.0,) + au_csr[1:])
        self.assertFalse(compare.compare("job.stm", g_preiter, c_preiter_bad_au)[0])
        c_preiter_bad_icol = pack_stm(0, nzs, irow_csr_c_heap, jq, (0, 1, 1, 0), ad_g, au_csr)
        self.assertFalse(compare.compare("job.stm", g_preiter, c_preiter_bad_icol)[0])

        # Clean-room valid CSC .stm (original and permuted) against gold preiter CSR .stm -> MUST PASS
        self.assertTrue(compare.compare("job.stm", g_preiter, g_csc)[0])
        self.assertTrue(compare.compare("job.stm", g_preiter, c_perm)[0])
        # Negative controls on clean-room CSC against gold preiter CSR -> MUST FAIL
        c_zero_au = pack_stm(0, nzs, irow_g, jq, icol, ad_g, (0.0,) * 6)
        c_bogus_au = pack_stm(0, nzs, irow_g, jq, icol, ad_g, (999.0,) * 6)
        c_wrong_irow = pack_stm(0, nzs, (1, 3, 4, 3, 4, 4), jq, icol, ad_g, au_g)
        self.assertFalse(compare.compare("job.stm", g_preiter, c_zero_au)[0])
        self.assertFalse(compare.compare("job.stm", g_preiter, c_bogus_au)[0])
        self.assertFalse(compare.compare("job.stm", g_preiter, c_wrong_irow)[0])
        self.assertFalse(compare.compare("job.stm", g_preiter, c_dup_row)[0])


class TestV7MustFixRegressions(unittest.TestCase):
    """Regressions for v7-calculix must-fix items: AUD-001, AUD-002, CAL-001, CAL-002."""

    def test_v7_aud001_excluded_frd_and_dat_step_truncation(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch

        block_frd = (VERIFIER_DIR / "harvest/features/gui/src/block.frd").read_bytes()

        # 1. Exact v7 Probe #19: truncating 12 100CL blocks down to 3 (stopping at t=0.25 vs 1.0) -> MUST FAIL
        trunc_frd = b" 1PSTEP".join(block_frd.split(b" 1PSTEP")[:4]) + b" 9999\n"
        self.assertEqual(block_frd.count(b" 100CL"), 12)
        self.assertEqual(trunc_frd.count(b" 100CL"), 3)
        ok_tr, msg_tr = grade._check_excluded_result("x.frd", block_frd, trunc_frd)
        self.assertFalse(ok_tr, "Truncated excluded FRD (12 -> 3 100CL) must fail")
        self.assertIn("terminal value", msg_tr)

        row = next(
            r for r in map(json.loads, (VERIFIER_DIR / "data/graded.jsonl").read_text().splitlines())
            if r["id"] == "f_con_nts_friction_slide"
        )
        ns = SimpleNamespace(bundle="", gold_bin="", cand_bin="", timeout=120, workroot="")

        def _mk_out(frd_bytes):
            return 0, {"stdout": b"Job finished\n", "stderr": b"", f"{row['id']}.frd": frd_bytes}

        with patch.object(grade, "run_case", side_effect=[_mk_out(block_frd), _mk_out(trunc_frd)]):
            res = grade._grade_case(row, ns, 20001)
        self.assertFalse(res["pass"], f"Probe #19 truncated FRD must fail _grade_case: {res}")

        # 2. Valid adaptive increment count covering step 1 terminal time (inc 2 at 0.50 + inc 4 at 1.00) -> MUST PASS
        parts = block_frd.split(b"    1PSTEP")
        # parts[0]=mesh, parts[1..3]=inc1(0.25), parts[4..6]=inc2(0.50), parts[7..9]=inc3(0.75), parts[10..12]=inc4(1.00)
        adaptive_frd = parts[0] + b"    1PSTEP" + b"    1PSTEP".join(parts[4:7] + parts[10:13])
        ok_ad, msg_ad = grade._check_excluded_result("x.frd", block_frd, adaptive_frd)
        self.assertTrue(ok_ad, f"Adaptive increment FRD reaching terminal time must pass: {msg_ad}")

        # 3. Multi-step FRD (step 1 -> t=1.0, step 2 -> t=2.0): stopping at step 1 MUST FAIL; adaptive 2-step MUST PASS
        step2_chunk = b"    1PSTEP".join(parts[10:13]).replace(b"           4           1", b"           1           2")
        step2_chunk = step2_chunk.replace(b"1.000000000", b"2.000000000")
        two_step_gold = block_frd.replace(b" 9999\n", b"") + b"    1PSTEP" + step2_chunk
        ok_s1_only, msg_s1_only = grade._check_excluded_result("x.frd", two_step_gold, block_frd)
        self.assertFalse(ok_s1_only, "Multi-step excluded FRD stopping at step 1 must fail")
        self.assertIn("missing step 2", msg_s1_only)
        two_step_adapt = adaptive_frd.replace(b" 9999\n", b"") + b"    1PSTEP" + step2_chunk
        ok_s2_ad, msg_s2_ad = grade._check_excluded_result("x.frd", two_step_gold, two_step_adapt)
        self.assertTrue(ok_s2_ad, f"Adaptive 2-step FRD reaching both step endpoints must pass: {msg_s2_ad}")

        # 4. Exact v7 Probe #16: 6 DAT tables reduced to 1 table -> MUST FAIL; adaptive 2-step -> MUST PASS
        def _mk_dat_table(inc, tval, scale=1.0):
            rows = [
                f"                                INCREMENT     {inc}",
                f" displacements (vx,vy,vz) for set NALL and time  {tval:.7E}",
            ]
            for nid in range(1, 21):
                rows.append(f" {nid:8d}  {scale * nid * 1e-4:.6E}  {scale * (nid + 1) * 5e-5:.6E}  {0.0:.6E}")
            return "\n".join(rows) + "\n"

        dat_6_gold = (
            _mk_dat_table(1, 0.25, 0.25)
            + _mk_dat_table(2, 0.50, 0.50)
            + _mk_dat_table(3, 1.00, 1.00)
            + _mk_dat_table(1, 1.33, 1.33)
            + _mk_dat_table(2, 1.67, 1.67)
            + _mk_dat_table(3, 2.00, 2.00)
        ).encode("ascii")
        dat_1_trunc = _mk_dat_table(1, 0.25, 0.25).encode("ascii")
        dat_step1_only = (
            _mk_dat_table(1, 0.25, 0.25)
            + _mk_dat_table(2, 0.50, 0.50)
            + _mk_dat_table(3, 1.00, 1.00)
        ).encode("ascii")
        dat_2step_adapt = (
            _mk_dat_table(1, 1.00, 1.02)
            + _mk_dat_table(1, 2.00, 1.98)
        ).encode("ascii")
        self.assertFalse(grade._check_excluded_result("x.dat", dat_6_gold, dat_1_trunc)[0])
        self.assertFalse(grade._check_excluded_result("x.dat", dat_6_gold, dat_step1_only)[0])
        ok_dat_ad, msg_dat_ad = grade._check_excluded_result("x.dat", dat_6_gold, dat_2step_adapt)
        self.assertTrue(ok_dat_ad, f"Adaptive 2-step DAT covering both step endpoints must pass: {msg_dat_ad}")

    def test_v7_aud002_excluded_frd_spatially_scrambled_fields(self):
        import random
        import re

        block_frd = (VERIFIER_DIR / "harvest/features/gui/src/block.frd").read_bytes()
        idx_step = block_frd.index(b" 1PSTEP")

        # 1. Exact v7 Probe #18: reversing value assignment across all 75 nodes -> MUST FAIL
        def _flip_vals(m):
            rows = m.group(0).splitlines(True)
            return b"".join(x[:13] + y[13:] for x, y in zip(rows, rows[::-1]))

        scrambled = block_frd[:idx_step] + re.sub(rb"(?m)(^ -1.*\n)+", _flip_vals, block_frd[idx_step:])
        ok_scr, msg_scr = grade._check_excluded_result("x.frd", block_frd, scrambled)
        self.assertFalse(ok_scr, "Spatially reversed nodal values in excluded FRD must fail")
        self.assertIn("spatial pattern", msg_scr)

        # 2. Reordering whole -1 lines keeping each node's own values -> MUST PASS
        def _reverse_whole_rows(m):
            rows = m.group(0).splitlines(True)
            return b"".join(rows[::-1])

        reordered = block_frd[:idx_step] + re.sub(rb"(?m)(^ -1.*\n)+", _reverse_whole_rows, block_frd[idx_step:])
        ok_re, msg_re = grade._check_excluded_result("x.frd", block_frd, reordered)
        self.assertTrue(ok_re, f"Whole-record reordered excluded FRD must pass: {msg_re}")

        # 3. 10% realistic cross-build solver drift preserving spatial pattern -> MUST PASS
        rng = random.Random(12345)

        def _drift_row(m):
            ln = m.group(0).decode("latin-1")
            head = ln[:13]
            rest = ln[13:].rstrip("\r\n")
            nl = ln[len(ln.rstrip("\r\n")):]
            out_vals = []
            for k in range(0, len(rest), 12):
                tok = rest[k:k + 12]
                if tok.strip():
                    v = float(tok) * (1.0 + rng.uniform(-0.10, 0.10))
                    out_vals.append(f"{v:12.5E}")
            return (head + "".join(out_vals) + nl).encode("latin-1")

        drifted = block_frd[:idx_step] + re.sub(rb"(?m)^ -1.*\r?\n", _drift_row, block_frd[idx_step:])
        ok_dr, msg_dr = grade._check_excluded_result("x.frd", block_frd, drifted)
        self.assertTrue(ok_dr, f"10% solver drift preserving spatial pattern must pass: {msg_dr}")

        # 4. Non-modal sign-flip on static block.frd -> MUST FAIL
        def _negate_row(m):
            ln = m.group(0).decode("latin-1")
            head = ln[:13]
            rest = ln[13:].rstrip("\r\n")
            nl = ln[len(ln.rstrip("\r\n")):]
            out_vals = []
            for k in range(0, len(rest), 12):
                tok = rest[k:k + 12]
                if tok.strip():
                    v = -float(tok)
                    out_vals.append(f"{v:12.5E}")
            return (head + "".join(out_vals) + nl).encode("latin-1")

        neg_static = block_frd[:idx_step] + re.sub(rb"(?m)^ -1.*\r?\n", _negate_row, block_frd[idx_step:])
        self.assertFalse(grade._check_excluded_result("x.frd", block_frd, neg_static)[0])

        # 5. Modal sign-flip (100CL with MODAL tag) -> MUST PASS; scrambled modal -> MUST FAIL
        modal_gold = block_frd.replace(
            b"  100CL  104 1.000000000          75                     0    4           1",
            b"  100CL  104 100.0000000          75                     2    4MODAL      1",
        )
        # Keep only the final modal DISP step block so it's a clean single-mode modal FRD
        m_parts = modal_gold.split(b"    1PSTEP")
        modal_1 = m_parts[0] + b"    1PSTEP" + m_parts[10] + b" 9999\n"
        mi = modal_1.index(b" 1PSTEP")
        modal_neg = modal_1[:mi] + re.sub(rb"(?m)^ -1.*\r?\n", _negate_row, modal_1[mi:])
        modal_scr = modal_1[:mi] + re.sub(rb"(?m)(^ -1.*\n)+", _flip_vals, modal_1[mi:])
        ok_mn, msg_mn = grade._check_excluded_result("m.frd", modal_1, modal_neg)
        self.assertTrue(ok_mn, f"Modal sign-flip in excluded FRD must pass: {msg_mn}")
        self.assertFalse(grade._check_excluded_result("m.frd", modal_1, modal_scr)[0])

    def test_v7_cal001_gui_startup_delayed_load_readiness_and_gold_postcondition(self):
        import struct
        import threading
        import time

        # Import gui_sessions directly
        if str(VERIFIER_DIR / "harvest") not in sys.path:
            sys.path.insert(0, str(VERIFIER_DIR / "harvest"))
        import gui_sessions

        with tempfile.TemporaryDirectory(prefix="v7-cal001-") as td:
            td_p = Path(td)
            fb_path = td_p / "Xvfb_screen0"
            log_path = td_p / "terminal.log"
            # Initial blank/uniform framebuffer (window mapped before model redraw)
            fb_path.write_bytes(b"\x00" * 4096)
            log_path.write_text("starting cgx\n")

            class _FakeProc:
                def poll(self):
                    return None

            sess = object.__new__(gui_sessions.Session)
            sess.fb = fb_path
            sess.log = log_path
            sess.term = _FakeProc()
            sess.xvfb = _FakeProc()
            sess.display_failed = False

            # Simulate delayed model load: model draws at t=0.45s and finishes log at t=0.50s
            # (strictly AFTER min_settle=0.15s, verifying we do NOT return early while still blank!)
            draw_done = threading.Event()

            def _delayed_load():
                time.sleep(0.25)
                log_path.write_text("starting cgx\nreading Nodes\n")
                time.sleep(0.20)
                # Paint non-uniform framebuffer content (model redraw)
                fb_path.write_bytes(bytes(range(256)) * 16)
                time.sleep(0.05)
                log_path.write_text("starting cgx\nreading Nodes\n ready\n")
                draw_done.set()

            th = threading.Thread(target=_delayed_load, daemon=True)
            th.start()
            t0 = time.monotonic()
            ok_ready = sess._wait_startup_ready(
                has_input=True, min_settle=0.15, max_wait=3.0, poll=0.05, stable=3,
            )
            elapsed = time.monotonic() - t0
            th.join(timeout=2.0)
            self.assertTrue(ok_ready)
            self.assertTrue(draw_done.is_set(), "Startup readiness returned before delayed model redraw finished")
            self.assertGreaterEqual(elapsed, 0.50)

            # Verify XWD parser distinguishes blank single-color XWD vs rendered multi-color XWD
            w, h, bpp = 800, 600, 32
            bpl = w * 4
            hdr = bytearray(100)
            struct.pack_into(">6I", hdr, 0, 100, 7, 2, 24, w, h)
            struct.pack_into(">2I", hdr, 44, bpp, bpl)
            blank_xwd = bytes(hdr) + (b"\x00\x00\x00\x00" * (w * h))
            self.assertFalse(gui_sessions.Session._fb_has_content(blank_xwd))
            drawn = bytearray(blank_xwd)
            for yy in (112, 136, 160):
                for xx in (112, 136, 160):
                    off = 100 + yy * bpl + xx * 4
                    drawn[off:off + 3] = b"\xff\x20\x10"
            self.assertTrue(gui_sessions.Session._fb_has_content(bytes(drawn)))

            # Verify gui_grade._gold_loaded_state_ok directly (without imposing private markers on cand)
            d_zero = td_p / "mode_auto_zero"
            d_zero.mkdir()
            (d_zero / "terminal.log").write_text("1     all stat:o n:0 e:0 f:0 p:0 l:0 c:0 s:0 b:0\n")
            self.assertFalse(
                gui_grade._gold_loaded_state_ok("mode_auto", d_zero),
                "Zero-entity mode_auto gold log must be flagged for solo retry",
            )

            d_inter = td_p / "mode_stl_inter"
            d_inter.mkdir()
            (d_inter / "terminal.log").write_text(
                "1     all stat:o n:36 e:12 f:48 p:0 l:0 c:0 s:0 b:0\ngtol calculated:1.0e-04\n"
            )
            self.assertFalse(
                gui_grade._gold_loaded_state_ok("mode_stl", d_inter),
                "Interleaved startup text after prnt se must be flagged for solo retry",
            )

            d_ok = td_p / "mode_stl_ok"
            d_ok.mkdir()
            (d_ok / "terminal.log").write_text(
                "gtol calculated:1.0e-04\n ready\n"
                "1     all stat:o n:36 e:12 f:48 p:0 l:0 c:0 s:0 b:0\n"
                " please wait for 'ready'\n ready\n"
            )
            self.assertTrue(
                gui_grade._gold_loaded_state_ok("mode_stl", d_ok),
                "Healthy mode_stl log (with send's trailing ready) must pass",
            )

            # mode_netgen (`cgx -ng`) prints a startup set summary before `gtol calculated:`,
            # followed by the scripted `prnt se` set summary after `gtol calculated:`.
            d_ng_ok = td_p / "mode_netgen_ok"
            d_ng_ok.mkdir()
            (d_ng_ok / "terminal.log").write_text(
                "found volume elements -> delete all shells and beams.\n"
                "1     all stat:o n:4 e:1 f:4 p:0 l:0 c:0 s:0 b:0\n"
                "gtol calculated:1.000000e-05\n"
                " ready\n"
                "1     all stat:o n:4 e:1 f:4 p:0 l:0 c:0 s:0 b:0\n"
                " ready\n"
            )
            self.assertTrue(
                gui_grade._gold_loaded_state_ok("mode_netgen", d_ng_ok),
                "Healthy mode_netgen log with startup summary before gtol must pass",
            )
            d_ng_race = td_p / "mode_netgen_race"
            d_ng_race.mkdir()
            (d_ng_race / "terminal.log").write_text(
                "1     all stat:o n:0 e:0 f:0 p:0 l:0 c:0 s:0 b:0\n"
                "gtol calculated:1.000000e-05\n"
                "1     all stat:o n:4 e:1 f:4 p:0 l:0 c:0 s:0 b:0\n"
            )
            self.assertFalse(
                gui_grade._gold_loaded_state_ok("mode_netgen", d_ng_race),
                "Raced mode_netgen log with zero-count early prnt se must fail",
            )

    def test_v7_cal002_cgx_stdout_solver_drift_modal_sign_flip_and_common_input_replay(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        # 1. Small solver drift on CGX `max:<val>` / `min:<val>` (e.g. iterative Cholesky) -> MUST PASS
        g_static = (
            b"record:  100CL  101 1.000000000           8                     0    1           1\n"
            b"reading Dataset No:1\n"
            b"gtol calculated:1.000000e-04\n"
            b" ready\n\n"
            b"1 L  101 1.000000                      DISP     D1      \n"
            b" Extremal values from displayed mesh-entities:\n"
            b" max:7.143900e-02 at node:75\n"
            b" min:-1.357540e-05 at node:55\n"
        )
        c_drift = g_static.replace(b"max:7.143900e-02", b"max:7.143860e-02")
        ok_d, msg_d = compare.compare("stdout", g_static, c_drift, "text")
        self.assertTrue(ok_d, f"Accepted small solver drift in CGX stdout must pass: {msg_d}")

        # Large error (7.14e-01 vs 7.143900e-02) -> MUST FAIL
        c_bad_val = g_static.replace(b"max:7.143900e-02", b"max:7.140000e-01")
        self.assertFalse(compare.compare("stdout", g_static, c_bad_val, "text")[0])

        # Swapping max/min on a NON-modal static dataset -> MUST FAIL
        c_static_flip = (
            g_static
            .replace(b" max:7.143900e-02 at node:75\n", b" max:1.357540e-05 at node:55\n")
            .replace(b" min:-1.357540e-05 at node:55\n", b" min:-7.143900e-02 at node:75\n")
        )
        self.assertFalse(compare.compare("stdout", g_static, c_static_flip, "text")[0])

        # 2. Modal sign-flip swapping max <-> -min and their node IDs -> MUST PASS; wrong node ID -> MUST FAIL
        g_modal = (
            b"record:    1PMODE                         1                                  \n"
            b"record:  100CL  101 44824.76712           8                     2    1MODAL      1\n"
            b"reading Dataset No:1\n"
            b" ready\n\n"
            b"1 L  101 44824.767120                      DISP     D1      \n"
            b" Extremal values from displayed mesh-entities:\n"
            b" max:4.990440e+03 at node:6\n"
            b" min:0.000000e+00 at node:1\n"
        )
        c_modal_flip = (
            g_modal
            .replace(b" max:4.990440e+03 at node:6\n", b" max:0.000000e+00 at node:1\n")
            .replace(b" min:0.000000e+00 at node:1\n", b" min:-4.990440e+03 at node:6\n")
        )
        ok_mf, msg_mf = compare.compare("stdout", g_modal, c_modal_flip, "text")
        self.assertTrue(ok_mf, f"Consistent modal sign-flip in CGX stdout must pass: {msg_mf}")

        c_modal_wrong_node = g_modal.replace(b"at node:6", b"at node:106")
        self.assertFalse(compare.compare("stdout", g_modal, c_modal_wrong_node, "text")[0])

        # 3. Integrated job -> cgx common-input replay in grade._grade_case:
        #    When candidate's solver FRD passes compare_frd with accepted drift causing a near-tied
        #    minimum to move from node 55 -> node 56, trusted gold cgx replayed on candidate's FRD
        #    accepts faithful candidate cgx and still rejects buggy candidate cgx!
        block_frd = (VERIFIER_DIR / "harvest/features/gui/src/block.frd").read_bytes()
        # Slightly perturb one displacement value within TOL so cand FRD != gold FRD yet passes compare_frd
        cand_frd = block_frd.replace(b"2.00953E-03", b"2.00952E-03", 1)
        self.assertTrue(compare.compare("job.frd", block_frd, cand_frd, "frd")[0])

        case = {
            "id": "x_result_tie_test",
            "family": "cgx",
            "inputs": ["job.inp", "post.fbl"],
            "steps": [{"job": "job"}, {"cgx": "post.fbl"}],
            "rc": 0,
            "graded": ["job.frd", "stdout", "stdout@0", "rc@0"],
            "kinds": {"job.frd": "frd", "stdout": "text", "stdout@0": "ccx-stdout", "rc@0": "text"},
        }
        ns = SimpleNamespace(bundle="/tmp", gold_bin="/opt/gold/bin", cand_bin="/app/bin", timeout=60, workroot="/tmp")
        gold_out = (0, {"job.frd": block_frd, "stdout": g_static, "stdout@0": b"Job finished\n", "rc@0": b"0"})
        cand_tied_stdout = g_static.replace(b"at node:55", b"at node:56")
        cand_out_good = (0, {"job.frd": cand_frd, "stdout": cand_tied_stdout, "stdout@0": b"Job finished\n", "rc@0": b"0"})
        cand_out_bad = (0, {"job.frd": cand_frd, "stdout": g_static.replace(b"at node:55", b"at node:99"), "stdout@0": b"Job finished\n", "rc@0": b"0"})

        # Gold cgx replayed on candidate's validated FRD also picks node:56
        with (
            patch.object(grade, "run_case", side_effect=[gold_out, cand_out_good]),
            patch.object(grade, "_run_gold_cgx_on_cand_frd", return_value=(0, {"stdout": cand_tied_stdout})) as mock_rep,
        ):
            res_ok = grade._grade_case(case, ns, 20001)
        self.assertTrue(res_ok["pass"], f"Near-tied extrema verified by gold cgx replay must pass: {res_ok}")
        mock_rep.assert_called_once()

        # Buggy candidate cgx picking node:99 still FAILS against gold cgx replay (which picked node:56)
        with (
            patch.object(grade, "run_case", side_effect=[gold_out, cand_out_bad]),
            patch.object(grade, "_run_gold_cgx_on_cand_frd", return_value=(0, {"stdout": cand_tied_stdout})),
        ):
            res_bad = grade._grade_case(case, ns, 20001)
        self.assertFalse(res_bad["pass"], "Buggy cgx stdout must still fail after gold cgx replay")

    def test_excluded_frd_allows_gold_matched_nonfinite_but_rejects_new_nonfinite(self):
        """An excluded FRD field where upstream gold itself writes NaN (e.g. CFD TT3DF) must not
        reject the oracle or a matching solver, while new candidate NaN in finite fields still fails."""
        def _mk_frd(tt_vals, disp_vals):
            lines = [
                "    1Ctest",
                "    2C                  4                                     1",
                " -1         1 0.00000E+00 0.00000E+00 0.00000E+00",
                " -1         2 1.00000E+00 0.00000E+00 0.00000E+00",
                " -1         3 1.00000E+00 1.00000E+00 0.00000E+00",
                " -1         4 0.00000E+00 1.00000E+00 0.00000E+00",
                " -3",
                "  100CL  101 1.00000E+00           4                     0    1           1",
                " -4  TT3DF       1    1",
                " -5  T           1    1    0    0",
            ]
            for i, v in enumerate(tt_vals, 1):
                lines.append(f" -1{i:10d}{v:>12s}")
            lines += [
                " -3",
                " -4  DISP        1    1",
                " -5  D1          1    1    0    0",
            ]
            for i, v in enumerate(disp_vals, 1):
                lines.append(f" -1{i:10d}{v:>12s}")
            lines += [" -3", " 9999"]
            return ("\n".join(lines) + "\n").encode("ascii")

        gold = _mk_frd(["NaN", "NaN", "NaN", "NaN"], ["1.00000E+00", "2.00000E+00", "3.00000E+00", "4.00000E+00"])
        # Matching NaN in TT3DF + slightly drifted finite DISP must PASS
        cand_ok = _mk_frd(["NaN", "NaN", "NaN", "NaN"], ["1.01000E+00", "2.02000E+00", "3.03000E+00", "4.04000E+00"])
        ok, msg = grade._check_excluded_result("inc_hex8r_outputs.frd", gold, cand_ok)
        self.assertTrue(ok, f"Gold-matched NaN in excluded FRD must pass: {msg}")

        # Candidate NaN in finite DISP must STILL FAIL
        cand_bad_disp = _mk_frd(["NaN", "NaN", "NaN", "NaN"], ["NaN", "2.00000E+00", "3.00000E+00", "4.00000E+00"])
        ok_bad, msg_bad = grade._check_excluded_result("inc_hex8r_outputs.frd", gold, cand_bad_disp)
        self.assertFalse(ok_bad, "Candidate NaN in gold-finite DISP must fail")
        self.assertIn("non-finite", msg_bad)

        # Partially-NaN gold field: candidate replacing all finite values with NaN must STILL FAIL
        gold_partial = _mk_frd(["NaN", "1.00000E+00", "2.00000E+00", "3.00000E+00"], ["1.00000E+00", "2.00000E+00", "3.00000E+00", "4.00000E+00"])
        ok_all_nan, _ = grade._check_excluded_result("inc_hex8r_outputs.frd", gold_partial, cand_ok)
        self.assertFalse(ok_all_nan, "Candidate with all-NaN when gold has finite values must fail")


if __name__ == "__main__":
    unittest.main()
