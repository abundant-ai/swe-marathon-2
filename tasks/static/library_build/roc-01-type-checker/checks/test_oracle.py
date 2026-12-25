"""Checks of the reference solution's own parts: the build step solution/check-only.py adds to Roc's
build.zig, the solution/roc-check wrapper, and the agreement of solve.sh, ATTRIBUTION.txt and
scripts/package.py on every pinned input of the reference build.

usage: python3 -m pytest checks/test_oracle.py   (or: python3 checks/test_oracle.py)

With ROC_ORACLE_BIN set to a `roc` built by that step for this machine, and ROC_EXAMPLE_OUTPUTS to
the release build's outputs.json for the visible examples, the wrapper is also run on every example
(from a copy of its folder, with a new home), and its reports, read with the checker's reader,
must equal the release build's, header and type text. (solve.sh does the same with the task's own
runner, which needs Linux.)
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
SOLUTION = os.path.join(TASK, "solution")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


check_only = load("check_only", os.path.join(SOLUTION, "check-only.py"))
package = load("package", os.path.join(TASK, "scripts", "package.py"))

FAKE_BUILD = (
    'const std = @import("std");\n'
    "pub fn build(b: *std.Build) void {\n"
    + check_only.CALL_ANCHOR
    + "b, roc_exe);\n}\n\n"
    + check_only.FN_ANCHOR
    + "    b: *std.Build,\n) void {}\n"
)


def patch(text):
    d = tempfile.mkdtemp()
    try:
        path = os.path.join(d, "build.zig")
        with open(path, "w", encoding="utf-8") as h:
            h.write(text)
        p = subprocess.run(
            [sys.executable, "-I", os.path.join(SOLUTION, "check-only.py"), path],
            capture_output=True,
            text=True,
            check=False,
        )
        with open(path, encoding="utf-8") as h:
            return p.returncode, h.read(), p.stderr
    finally:
        shutil.rmtree(d)


def test_check_only_step_is_added_once_before_main_exe():
    code, text, _ = patch(FAKE_BUILD)
    assert code == 0
    assert text.count("fn addCheckOnlyExe(") == 1
    assert text.count("addCheckOnlyExe(b, roc_modules,") == 1
    assert text.index("fn addCheckOnlyExe(") < text.index("fn addMainExe(")
    assert text.index("roc_modules.addAll(roc_exe);\n    addCheckOnlyExe(") >= 0
    # everything of the original is still there, in order
    rest = text.replace(check_only.FN, "").replace(
        check_only.CALL, check_only.CALL_ANCHOR
    )
    assert rest == FAKE_BUILD


def test_check_only_step_refuses_a_second_pass_or_a_missing_anchor():
    _, once, _ = patch(FAKE_BUILD)
    code, again, err = patch(once)
    assert code != 0 and again == once and "already" in err
    for anchor in (check_only.CALL_ANCHOR, check_only.FN_ANCHOR):
        code, _, err = patch(FAKE_BUILD.replace(anchor, ""))
        assert code != 0 and "expected one occurrence" in err
    code, _, err = patch(FAKE_BUILD + check_only.FN_ANCHOR)
    assert code != 0 and "expected one occurrence" in err


def test_check_only_step_builds_without_llvm_and_stops_on_any_llvm_call():
    fn = check_only.FN
    assert 'config.addOption(bool, "llvm", false);' in fn
    assert 'config.addOption(bool, "binaryen", false);' in fn
    assert "addStaticLlvmOptionsToModule" not in fn and "llvmPaths" not in fn
    stubs = re.findall(r'"((?:Zig)?LLVM[A-Za-z0-9]+)"', fn)
    assert len(stubs) == len(set(stubs)) == 38
    assert "noreturn" in fn and "std.debug.panic" in fn


def run_wrapper(args, roc_exit=3):
    d = tempfile.mkdtemp()
    try:
        shutil.copy(os.path.join(SOLUTION, "roc-check"), os.path.join(d, "roc-check"))
        os.chmod(os.path.join(d, "roc-check"), 0o755)
        with open(os.path.join(d, "roc"), "w", encoding="utf-8") as h:
            h.write(
                "#!/bin/sh\n"
                'printf "%s|" "$@"\n'
                "echo '── ✗ type mismatch ── main.roc:1:1' >&2\n"
                f"exit {roc_exit}\n"
            )
        os.chmod(os.path.join(d, "roc"), 0o755)
        link = os.path.join(d, "via-link")
        os.symlink(os.path.join(d, "roc-check"), link)
        out = []
        for program in (os.path.join(d, "roc-check"), link):
            p = subprocess.run(
                [program, *args], capture_output=True, text=True, check=False
            )
            out.append((p.returncode, p.stdout, p.stderr))
        return out
    finally:
        shutil.rmtree(d)


def test_wrapper_runs_roc_check_and_passes_both_streams_through():
    want_args = "check|--no-color|--no-cache|-j1|main.roc|"
    for args in (["--no-color", "main.roc"], ["main.roc", "--no-color"], ["main.roc"]):
        for code, out, err in run_wrapper(args):
            assert code == 3
            assert out == want_args
            assert err == "── ✗ type mismatch ── main.roc:1:1\n"
    for code, out, _ in run_wrapper(["main.roc"], roc_exit=0):
        assert code == 0 and out == want_args


def test_wrapper_refuses_no_file_or_two_files():
    for args in ([], ["--no-color"], ["a.roc", "b.roc"]):
        for code, out, err in run_wrapper(args):
            assert code == 2 and out == "" and err.startswith("usage: roc-check")


def test_solve_attribution_and_packaging_pin_the_same_inputs():
    with open(os.path.join(SOLUTION, "solve.sh"), encoding="utf-8") as h:
        solve = h.read()
    with open(os.path.join(SOLUTION, "ATTRIBUTION.txt"), encoding="utf-8") as h:
        attribution = h.read()
    name, digest = package.ZIG
    assert f'echo "{digest}  $here/zig/{name}"' in solve
    assert digest in attribution and f"zig/{name}" in attribution
    assert package.ROC_SOURCE_LIST in attribution
    assert f"{package.ROC_SOURCE_FILES:,} files" in attribution
    for archive, sha in package.ZIG_PACKAGES.items():
        assert f"zig-packages/{archive}" in attribution and sha in attribution
    # what solve.sh reads from its own folder is shipped or staged
    shipped = set(os.listdir(SOLUTION)) | {"roc-src", "zig", "zig-packages"}
    for ref in re.findall(r'\$here"?/([A-Za-z0-9_.-]+)', solve):
        assert ref in shipped, ref
    assert "-Dtarget=x86_64-linux-musl" in solve
    # built unlike the release (see solve.sh), so its bytes are its own
    assert "-Doptimize=ReleaseSmall" in solve and "-Dembed-builtin-unit=false" in solve


def test_packaging_refuses_inputs_that_are_not_the_pinned_ones():
    d = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(d, "roc-src", "src"))
        with open(os.path.join(d, "roc-src", "build.zig"), "w") as h:
            h.write("pub fn build() void {}\n")
        try:
            package.oracle_inputs(package.Path(d))
        except SystemExit as e:
            assert "not Roc 0.1.0's source" in str(e)
        else:
            raise AssertionError("an altered source was staged")
    finally:
        shutil.rmtree(d)


def test_oracle_build_agrees_with_every_visible_example():
    roc = os.environ.get("ROC_ORACLE_BIN")
    outputs = os.environ.get("ROC_EXAMPLE_OUTPUTS")
    if not roc or not outputs:
        print("skipped: ROC_ORACLE_BIN and ROC_EXAMPLE_OUTPUTS are not set")
        return
    sys.path.insert(0, os.path.join(TASK, "tests"))
    from roccheck import report

    def reports(err, out):
        return sorted(
            (tuple(r["key"]), tuple(r["types"] or ()))
            for r in report.reports_of(err, out)
        )

    with open(outputs, encoding="utf-8") as h:
        recorded = json.load(h)
    examples = os.path.join(TASK, "environment", "examples")
    names = sorted(
        n for n in os.listdir(examples) if os.path.isdir(os.path.join(examples, n))
    )
    assert sorted(recorded) == names
    d = tempfile.mkdtemp()
    try:
        rebuild = os.path.join(d, "rebuild")
        os.mkdir(rebuild)
        shutil.copy(roc, os.path.join(rebuild, "roc"))
        shutil.copy(os.path.join(SOLUTION, "roc-check"), rebuild)
        for f in ("roc", "roc-check"):
            os.chmod(os.path.join(rebuild, f), 0o755)
        differ = []
        for name in names:
            work = os.path.join(d, "run", name, "project")
            home = os.path.join(d, "run", name, "home")
            shutil.copytree(os.path.join(examples, name), work)
            os.makedirs(home)
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": home,
                "TMPDIR": home,
                "LANG": "C.UTF-8",
            }
            p = subprocess.run(
                [os.path.join(rebuild, "roc-check"), "--no-color", "main.roc"],
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            want = recorded[name]
            if reports(p.stderr, p.stdout) != reports(want["stderr"], want["stdout"]):
                differ.append(name)
        assert not differ, differ
    finally:
        shutil.rmtree(d)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
