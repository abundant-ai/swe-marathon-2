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


def _make_sample_vtu(coords: list[float], conn: list[int]) -> bytes:
    """Build a minimal valid binary raw-appended VTU matching cgx write2vtu.c."""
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

    xml = (
        '<?xml version="1.0"?>\n'
        '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" header_type="UInt32">\n'
        '  <UnstructuredGrid>\n'
        f'    <Piece NumberOfPoints="{len(coords) // 3}" NumberOfCells="1">\n'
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


if __name__ == "__main__":
    unittest.main()
