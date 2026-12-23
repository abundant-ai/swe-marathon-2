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


if __name__ == "__main__":
    unittest.main()
