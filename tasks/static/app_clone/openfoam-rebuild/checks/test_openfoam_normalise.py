"""What the verifier removes from printed output before comparing it, and what it keeps."""

from openfoam_verifier import normalise as N

BANNER = """/*---------------------------------------------------------------------------*\\
| =========                 |                                                 |
| \\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox           |
\\*---------------------------------------------------------------------------*/"""


def test_banner_date_pid_and_clock_lines_are_removed():
    text = (
        f"{BANNER}\nBuild  : abc\nDate   : Nov 19 2026\nTime   : 22:53:01\nPID    : 4242\n"
        "ExecutionTime = 0.01 s  ClockTime = 0 s\nEnd\n"
    )
    assert N.normalise(text) == ["Build  : abc", "End"]

    # Negative controls (GRADE-03): later Time:/Date:/PID: result lines are preserved!
    assert N.normalise("result\nTime: 0.125\n") == ["result", "Time: 0.125"]
    assert N.normalise("result\nDate   : Nov 19 2026\nPID    : 4242\n") == [
        "result",
        "Date   : Nov 19 2026",
        "PID    : 4242",
    ]
    # Standalone or unterminated [stack trace] outside a complete =====...===== block is preserved!
    assert N.normalise("result\n[stack trace]\nkept line\n") == [
        "result",
        "[stack trace]",
        "kept line",
    ]
    assert N.normalise("result\n[stack trace]\n=====\nkept line\n") == [
        "result",
        "[stack trace]",
        "=====",
        "kept line",
    ]


def test_run_times_in_any_spelling_are_replaced():
    # run times are written both as "in N s" and "in N seconds"
    a = N.normalise("Mapping completed in 0.01 seconds\nMesh refined in = 0.14 s.")
    b = N.normalise("Mapping completed in 3.70 seconds\nMesh refined in = 12.5 s.")
    assert a == b == ["Mapping completed in <time> s", "Mesh refined in <time> s."]


def test_memory_use_is_replaced():
    assert N.normalise(
        "Initial memory 319096 kB\nVTK mesh topology: 0.01 s, 313228 kB"
    ) == ["Initial memory <memory> kB", "VTK mesh topology: <time> s, <memory> kB"]


def test_physical_numbers_are_kept():
    # a number that is a result, not a run time, must still be compared
    assert N.normalise("Courant Number mean: 0.1 max: 0.85") == [
        "Courant Number mean: 0.1 max: 0.85"
    ]
    assert N.normalise("deltaT = 0.005 s") == ["deltaT = 0.005 s"]


def test_error_locations_and_stack_traces_are_removed():
    text = (
        "--> FOAM FATAL ERROR: (openfoam-2606)\nCannot find file\n\n"
        "    From Foam::IFstream::IFstream(const Foam::fileName&)\n"
        "    in file db/IOstreams/Fstreams/IFstream.C at line 123.\n\nFOAM exiting\n"
        "[stack trace]\n=============\n#1  Foam::error::abort() in libOpenFOAM.so\n=============\n"
        "after"
    )
    assert N.normalise(text) == [
        "--> FOAM FATAL ERROR: (openfoam-2606)",
        "Cannot find file",
        "",
        "",
        "FOAM exiting",
        "after",
    ]


def test_aud003_omitting_stack_trace_matches_fatal_diagnostic_and_rejects_altered_text():
    """AUD-003 (Probe #11): A clean-room diagnostic matching OpenFOAM without a C++ stack
    trace compares equal, while altered diagnostic text or trailing lines still fail."""
    from openfoam_verifier import compare as C

    with_trace = (
        "--> FOAM FATAL ERROR:\n"
        "Invalid mesh\n"
        "\n"
        "FOAM aborting\n"
        "\n"
        "[stack trace]\n"
        "=============\n"
        "#1 Foam::error::abort() in /opt/openfoam/lib/libOpenFOAM.so\n"
        "=============\n"
    )
    without_trace = with_trace.split("[stack trace]")[0]
    assert C.compare_lines(N.normalise(with_trace), N.normalise(without_trace)).ok

    # Unrelated text after a stripped stack trace is preserved without duplicate blank lines.
    assert N.normalise(with_trace + "\nAfter trace\n") == N.normalise(
        without_trace + "After trace\n"
    )

    # Altered diagnostic text MUST still fail.
    altered = without_trace.replace("Invalid mesh", "Different error")
    assert not C.compare_lines(N.normalise(with_trace), N.normalise(altered)).ok


def test_warning_locations_are_removed():
    # a warning gives its source location without the error's closing "."; the path is the build's
    text = (
        "--> FOAM Warning :\n    From void Foam::InteractionLists::buildMap()\n"
        "    in file /src/src/lagrangian/basic/lnInclude/InteractionLists.C at line 1080\n"
        "    Map is empty"
    )
    assert N.normalise(text) == ["--> FOAM Warning :", "    Map is empty"]


def test_case_home_host_and_install_paths_are_replaced():
    rec = N.normalise(
        'Case : /tmp/run/cavity\nHost : node7\nReading "/opt/openfoam/etc/controlDict"\n'
        "Root : /tmp/run\nHome file /home/dev/.OpenFOAM/prefs",
        case_dir="/tmp/run/cavity",
        home="/home/dev",
        host="node7",
        install=(N.RECORDED_INSTALL,),
    )
    sub = N.normalise(
        'Case : /work/run-x/cavity\nHost : sandbox\nReading "/app/rebuild/etc/controlDict"\n'
        "Root : /work/run-x\nHome file /work/run-x/.home/.OpenFOAM/prefs",
        case_dir="/work/run-x/cavity",
        home="/work/run-x/.home",
        host="sandbox",
        install=N.SUBMISSION_INSTALL,
    )
    assert rec == sub
    assert rec[2] == 'Reading "<install>"'
    # the submission keeps its own files where it likes
    assert N.normalise(
        'Reading "/app/rebuild/data/thermo"', install=N.SUBMISSION_INSTALL
    ) == N.normalise(
        'Reading "/opt/openfoam/etc/thermoData/thermoData"',
        install=(N.RECORDED_INSTALL,),
    )


def test_dates_in_written_files_are_replaced():
    assert N.strip_dates("// written Wed Nov 19 22:53:01 2026") == "// written <date>"
    assert N.strip_dates("t = 2026-11-19T18:22:33Z") == "t = <date>"
    assert N.strip_dates("value 22.53") == "value 22.53"


def test_durations_are_replaced():
    assert N.normalise("Mesh movement took 0.01 seconds") == N.normalise(
        "Mesh movement took 0 seconds"
    )
    assert N.normalise("Execution time for mesh.update() = 0.01 s") == [
        "Execution time for mesh.update() = <time>"
    ]
    assert N.normalise("    Time taken: 0.01 s") == N.normalise("    Time taken: 0 s")
    assert N.normalise("TotalTime = 0.0448302 s") == ["TotalTime = <time>"]
    assert N.normalise("deltaT = 0.005 s") == ["deltaT = 0.005 s"]


def test_renumber_timings_are_ignored():
    block = "Timings:\n    read mesh   : {}\n    decompose   : {}\nTotalTime = {} s\n\nEnd\n"
    assert N.normalise(block.format("0.0082", "0", "0.04")) == N.normalise(
        block.format("0.0123", "0.001", "0.05")
    )
    # only the lines straight after "Timings:"
    assert N.normalise("Timings:\n\n    nCells : 400") == [
        "Timings:",
        "",
        "    nCells : 400",
    ]


def test_from_and_time_mem_avoid_quadratic_backtracking():
    import time

    # Inside OpenFOAM diagnostic headers, C++ From lines are removed while non-From text stays.
    assert N.normalise("--> FOAM Warning :\n    From void Foam::foo() const   ") == [
        "--> FOAM Warning :"
    ]
    assert N.normalise("--> FOAM Warning :\n    From Foam::bar") == [
        "--> FOAM Warning :"
    ]
    assert N.normalise("--> FOAM Warning :\n    From a b const") == [
        "--> FOAM Warning :",
        "    From a b const",
    ]
    assert N.normalise("--> FOAM Warning :\n    From    const") == [
        "--> FOAM Warning :",
        "    From    const",
    ]
    assert N.normalise(
        ">>> DEPRECATED after version 2206\n\n    From Foam::oldFn()\n"
        "    in file old.C at line 12\n    use newFn instead"
    ) == [">>> DEPRECATED after version 2206", "", "    use newFn instead"]

    # Negative controls: ordinary output resembling diagnostics or stack frames is preserved intact.
    assert N.normalise("result\n    From inlet\n") == ["result", "    From inlet"]
    assert N.normalise("    From Foam::bar\n") == ["    From Foam::bar"]
    assert N.normalise("result\n#1 inlet\n") == ["result", "#1 inlet"]
    assert N.normalise(
        "result\n    From Foam::foo()\n    in file foo.C at line 1\n"
    ) == ["result"]
    assert N.normalise("result\n    in file foo.C at line 1\n") == [
        "result",
        "    in file foo.C at line 1",
    ]
    assert N.normalise(
        "--> FOAM Warning :\n    something\n\nresult\n    From inlet\n"
    ) == ["--> FOAM Warning :", "    something", "", "result", "    From inlet"]
    assert N.normalise(
        "--> FOAM Warning :\n    From void Foam::foo()\n    in file foo.C at line 1\n"
        "    From inlet\n"
    ) == ["--> FOAM Warning :", "    From inlet"]
    assert N.normalise(
        "Backtrace:\n#1  Foam::error::abort() in libOpenFOAM.so\nafter\n#1 kept\n"
    ) == ["Backtrace:", "after", "#1 kept"]

    adversarial = "\n".join(
        [
            "--> FOAM Warning :",
            "    From a" + " " * 50000 + "!",
            "    From " + "() " * 25000 + "!",
            "1." * 25000,
        ]
    )
    t0 = time.monotonic()
    out = N.normalise(adversarial)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0, f"normalise took too long ({elapsed:.2f}s)"
    assert len(out) == 4


def test_unterminated_banner_does_not_discard_following_output():
    """Only properly closed banners are stripped; unterminated /*---- lines keep all output."""
    unterminated = "/*------------------------\nImportant result: 42\nEnd\n"
    assert N.normalise(unterminated) == [
        "/*------------------------",
        "Important result: 42",
        "End",
    ]

    # An unterminated /*---- before a real startup banner (followed by Build :) keeps lines before it.
    mixed = f"/*------------------------\nKept line\n{BANNER}\nBuild  : abc\nEnd\n"
    assert N.normalise(mixed) == [
        "/*------------------------",
        "Kept line",
        "Build  : abc",
        "End",
    ]

    # A generic comment block or a later OpenFOAM-shaped comment block not at startup is kept.
    generic_comment = (
        "result\n"
        "/*---------------------------------------------------------------------------*\\\n"
        "| Custom comment block                                                        |\n"
        "\\*---------------------------------------------------------------------------*/\n"
        "End\n"
    )
    assert len(N.normalise(generic_comment)) == 5

    later_banner_like = f"result\n{BANNER}\nmore\n"
    assert N.normalise(later_banner_like) == [
        "result",
        *BANNER.split("\n"),
        "more",
    ]

    # A single-line comment ending with */ is not treated as a multi-line banner opener.
    single = "/*------------------------*/\nKept line\n"
    assert N.normalise(single) == [
        "/*------------------------*/",
        "Kept line",
    ]


def test_fatal_io_error_with_file_line_and_template_from_is_stripped():
    """v36 oracle fix: FOAM FATAL IO ERROR blocks with blank lines + `file:` + templated
    `From ... const [with T = double]` + `in file /src/... at line N.` strip both source lines,
    while non-diagnostic `in file ...` and post-exiting `From ...` stay intact."""
    err = (
        "\n\n--> FOAM FATAL IO ERROR: (openfoam-2606)\n"
        "Entry 'targetTemperature' not found in dictionary \"/tmp/case/system/mdEquilibrationDict\"\n"
        "\n\nfile: system/mdEquilibrationDict\n\n"
        "    From bool Foam::dictionary::readEntry(const Foam::word&, T&, Foam::keyType::option, "
        "Foam::IOobjectOption::readOption) const [with T = double]\n"
        "    in file /src/src/OpenFOAM/lnInclude/dictionaryTemplates.C at line 327.\n\n"
        "FOAM exiting\n"
    )
    err_other_install = err.replace(
        "/src/src/OpenFOAM/lnInclude/dictionaryTemplates.C",
        "/opt/openfoam/src/OpenFOAM/lnInclude/dictionaryTemplates.C",
    )
    norm_a = N.normalise(err, case_dir="/tmp/case", install=(N.RECORDED_INSTALL,))
    norm_b = N.normalise(
        err_other_install, case_dir="/tmp/case", install=N.SUBMISSION_INSTALL
    )
    assert norm_a == norm_b
    assert not any("in file " in line or "    From " in line for line in norm_a)
    assert "file: system/mdEquilibrationDict" in norm_a
    assert norm_a[-1] == "FOAM exiting"

    # Outside a diagnostic block (or after FOAM exiting), From / in file lines are preserved.
    assert N.normalise("result\n    in file foo.C at line 12.\n") == [
        "result",
        "    in file foo.C at line 12.",
    ]
    assert N.normalise(
        "--> FOAM FATAL ERROR:\nbad\n\nFOAM exiting\n    From inlet\n"
    ) == [
        "--> FOAM FATAL ERROR:",
        "bad",
        "",
        "FOAM exiting",
        "    From inlet",
    ]


def test_multiline_exec_header_drops_date_time_pid_while_body_date_preserved():
    """v36 oracle fix: Multi-line indented `Exec   :` continuations (and `Hosts`/`Pstream`
    header lines) keep startup header context active so `Date`, `Time`, `PID` are dropped,
    while `Date   :` in ordinary body text is preserved."""
    out = (
        f"{BANNER}\n"
        "Build  : v2606 OPENFOAM=2606 version=v2606\n"
        'Arch   : "LSB;label=32;scalar=64"\n'
        "Exec   : reconstructPar -lagrangianFields (collisionRecordsPairAccessed \\\n"
        "          collisionRecordsPairData \\\n"
        "          collisionRecordsWallPRel)\n"
        "Date   : Nov 20 2026\n"
        "Time   : 00:38:37\n"
        "Host   : node0\n"
        "PID    : 25123\n"
        "I/O    : uncollated\n"
        "Case   : /tmp/run/hopper\n"
        "nProcs : 1\n"
        "Hosts  :\n"
        "(\n"
        "    (node0 1)\n"
        ")\n"
        "Pstream initialized with:\n"
        "    floatTransfer      : 0\n"
        "    commsType          : nonBlocking\n"
        "\n"
        "Create time\n"
        "Date   : Nov 20 2026\n"
    )
    norm = N.normalise(out, case_dir="/tmp/run/hopper", host="node0")
    assert "Time   : 00:38:37" not in norm
    assert "PID    : 25123" not in norm
    # Startup Date is dropped, while Date in body after blank line is preserved.
    assert norm.count("Date   : Nov 20 2026") == 1
    assert norm[-2:] == ["Create time", "Date   : Nov 20 2026"]
