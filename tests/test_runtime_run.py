"""csdebug/runtime/run.py: the run environment, macro output, statuses, summary and refusals
(no build or run here: those need a cluster node)."""

import json
import os
import time
from pathlib import Path

import pytest

from csdebug.runtime import report, run, setup

INSTALL = Path("/cache/co-1234/runtime/ubsan/install")
RELEASE_LIB = "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0/release/release_ana/ana.590/lib"


def test_run_env(tmp_path):
    env = {"LD_LIBRARY_PATH": "/opt/lib", "ROOT_INCLUDE_PATH": "/opt/include", "PATH": "/usr/bin"}
    out = run.run_env(env, INSTALL, tmp_path, INSTALL / "lib" / "libcsdebug_canary.so")
    assert out["LD_LIBRARY_PATH"] == f"{INSTALL}/lib:/opt/lib"
    assert out["ROOT_INCLUDE_PATH"] == f"{INSTALL}/include:/opt/include"
    for option in ("print_stacktrace=1", "halt_on_error=0", f"log_path={tmp_path}/ubsan"):
        assert option in out["UBSAN_OPTIONS"]
    assert out["CSDEBUG_CANARY"] == f"{INSTALL}/lib/libcsdebug_canary.so"
    assert out["CSDEBUG_ASSERT_LOG"] == f"{tmp_path}/ubsan.assert"
    assert env["LD_LIBRARY_PATH"] == "/opt/lib"  # not changed


def test_loaded_libs():
    stdout = f"noise\nCSDEBUG_LIB {INSTALL}/lib/libtrack_reco.so.0.0.0\nCSDEBUG_LIB {RELEASE_LIB}/libtpc.so\nmore\n"
    assert run.loaded_libs(stdout) == [f"{INSTALL}/lib/libtrack_reco.so.0.0.0", f"{RELEASE_LIB}/libtpc.so"]
    assert run.loaded_libs("the macro exited early\n") is None


def test_where_loaded():
    libs = [f"{INSTALL}/lib/libtrack_reco.so.0", f"{RELEASE_LIB}/libtpc.so", f"{RELEASE_LIB}/libtpc_io.so"]
    assert run.where_loaded("libtrack_reco", libs, INSTALL) == "ours"
    assert run.where_loaded("libtpc", libs, INSTALL) == f"release ({RELEASE_LIB})"  # libtpc_io is another library
    assert run.where_loaded("libcalo_reco", libs, INSTALL) == "not loaded"


def test_ran_modules():
    stdout = "CSDEBUG_RAN PHSimpleVertexFinder PHSimpleVertexFinder\nCSDEBUG_RAN KFP_pipi KFParticle_sPHENIX\nnoise\n"
    assert run.ran_modules(stdout) == {
        "PHSimpleVertexFinder": "PHSimpleVertexFinder",
        "KFP_pipi": "KFParticle_sPHENIX",
    }
    assert run.ran_modules("no lines\n") is None


def test_status_checked_and_release_copy():
    libs = [f"{INSTALL}/lib/libtrack_reco.so.0"]
    classes = {"PHSimpleVertexFinder": "offline/packages/trackreco"}
    ran = {"PHSimpleVertexFinder": "PHSimpleVertexFinder"}
    got = run.statuses(
        ["offline/packages/trackreco"],
        libs,
        ran,
        INSTALL,
        {"offline/packages/trackreco": ["libtrack_reco"]},
        classes,
        {},
    )
    assert got["offline/packages/trackreco"] == "checked"
    libs = [f"{RELEASE_LIB}/libtrack_reco.so"]
    got = run.statuses(
        ["offline/packages/trackreco"],
        libs,
        ran,
        INSTALL,
        {"offline/packages/trackreco": ["libtrack_reco"]},
        classes,
        {},
    )
    assert got["offline/packages/trackreco"] == "release copy loaded"


def test_status_never_ran():
    libs = [f"{INSTALL}/lib/libtrack_reco.so.0"]
    classes = {"PHSimpleVertexFinder": "offline/packages/trackreco"}
    got = run.statuses(
        ["offline/packages/trackreco"],
        libs,
        {"KFP_pipi": "KFParticle_sPHENIX"},
        INSTALL,
        {"offline/packages/trackreco": ["libtrack_reco"]},
        classes,
        {},
    )
    assert got["offline/packages/trackreco"] == "loaded, no module seen running"
    got = run.statuses(
        ["offline/packages/trackreco"],
        libs,
        None,
        INSTALL,
        {"offline/packages/trackreco": ["libtrack_reco"]},
        classes,
        {},
    )
    assert got["offline/packages/trackreco"] == "checked (ran: unknown)"


def test_status_library_only_loaded_is_checked():
    # a package with no SubsysReco modules (e.g. a library-only package) can never "run" as a module;
    # if its libraries loaded from the install, the checks are active.
    got = run.statuses(
        ["offline/packages/trackbase"],
        [f"{INSTALL}/lib/libtrackbase.so.0"],
        {"PHSimpleVertexFinder": "PHSimpleVertexFinder"},
        INSTALL,
        {"offline/packages/trackbase": ["libtrackbase"]},
        {"PHSimpleVertexFinder": "offline/packages/trackreco"},
        {},
    )
    assert got["offline/packages/trackbase"] == "checked"


def test_status_unknown_when_macro_exited_early():
    got = run.statuses(
        ["offline/packages/trackreco"], None, None, INSTALL, {"offline/packages/trackreco": ["libtrack_reco"]}, {}, {}
    )
    assert got["offline/packages/trackreco"] == (
        "unknown (no CSDEBUG_LIB lines: the macro ended early or lacks its csdebug block)"
    )


def test_status_headers_only():
    got = run.statuses(
        ["offline/packages/trackreco"],
        [f"{INSTALL}/lib/libtrack_reco.so"],
        {"PHSimpleVertexFinder": "PHSimpleVertexFinder"},
        INSTALL,
        {"offline/packages/trackreco": ["libtrack_reco"]},
        {"PHSimpleVertexFinder": "offline/packages/trackreco"},
        {"offline/packages/trackbase": "offline/packages/trackreco"},
    )
    assert got["offline/packages/trackbase"] == "headers only, via offline/packages/trackreco"


def test_summary_crash_and_mixed():
    lines = run.summary([], {"offline/packages/trackreco": "checked"}, ["trackbase/A.h", "trackbase/B.h"], True, -11)
    text = "\n".join(lines)
    assert text.splitlines()[0].startswith("MIXED: 2 headers differ from the release")
    assert "crash (signal 11): possibly a header mismatch" in text
    lines = run.summary([], {}, [], True, -11)
    text = "\n".join(lines)
    assert "crash (signal 11)" in text
    assert "possibly a header mismatch" not in text


def test_summary_canary_missing():
    lines = run.summary([], {"offline/packages/trackreco": "checked"}, [], False, 0)
    assert any("canary: MISSING" in line for line in lines)


def test_summary_rows_and_quieted_counts():
    from collections import Counter

    from csdebug.finding import Finding
    from csdebug.runtime.report import Row

    finding = Finding(
        "runtime", "offline/packages/trackreco/A.cc", 12, 5, "ubsan", "load of null pointer of type 'int'", ()
    )
    rows = [Row(finding, "offline/packages/trackreco", 3, ("PHSimpleVertexFinder",), False, (12, 40))]
    lines = run.summary(
        rows,
        {"offline/packages/trackreco": "checked"},
        [],
        True,
        0,
        quieted=Counter({"canary": 1, "phool getClass cast": 2}),
    )
    text = "\n".join(lines)
    assert "offline/packages/trackreco" in text
    assert "PHSimpleVertexFinder" in text
    assert "x3  (also at line 40)" in text
    assert "quieted: canary: 1, phool getClass cast: 2" in text
    assert "3 runtime errors" in text


def test_off_cluster_exit_2(monkeypatch, capsys):
    monkeypatch.setattr(run.setup, "setup_problems", lambda *args, **kwargs: ["problem one", "problem two"])
    assert run.main(["--chain", "kfp"]) == 2
    err = capsys.readouterr().err
    assert "problem one" in err and "problem two" in err and "Traceback" not in err


def test_chain_required(capsys):
    assert run.main([]) == 2
    assert "--chain" in capsys.readouterr().err


def test_chain_and_cases_exclude_each_other(capsys):
    assert run.main(["--chain", "kfp", "--cases"]) == 2
    err = capsys.readouterr().err
    assert "--chain" in err and "--cases" in err and err.count("\n") == 1


@pytest.mark.parametrize("extra", [["--package", "p"], ["--", "100"]])
def test_cases_takes_no_package_or_macro_arguments(extra, capsys):
    assert run.main(["--cases", *extra]) == 2
    err = capsys.readouterr().err
    assert "--cases" in err and err.count("\n") == 1


def test_cases_do_the_setup_check_first(monkeypatch, capsys):
    from csdebug.runtime import cases

    monkeypatch.setattr(run.settings, "load_config", lambda: {})
    monkeypatch.setattr(run.setup, "setup_problems", lambda *args: ["problem one"])
    monkeypatch.setattr(cases, "run_cases", lambda: pytest.fail("ran past the setup check"))
    assert run.main(["--cases"]) == 2
    assert "problem one" in capsys.readouterr().err


def test_cases_return_the_cases_exit_code(monkeypatch):
    from csdebug.runtime import cases

    monkeypatch.setattr(run.settings, "load_config", lambda: {})
    monkeypatch.setattr(run.setup, "setup_problems", lambda *args: [])
    monkeypatch.setattr(cases, "run_cases", lambda: 1)
    assert run.main(["--cases"]) == 1


def test_bad_config_one_line(monkeypatch, capsys):
    def bad():
        raise ValueError("unknown key in config.local.toml: STAK")

    monkeypatch.setattr(run.settings, "load_config", bad)
    assert run.main(["--chain", "kfp"]) == 2
    err = capsys.readouterr().err
    assert "STAK" in err and "Traceback" not in err


def test_where_loaded_both_copies_is_not_ours():
    libs = [f"{INSTALL}/lib/libtrack_reco.so.0", f"{RELEASE_LIB}/libtrack_reco.so"]
    assert run.where_loaded("libtrack_reco", libs, INSTALL).startswith("both")


def test_status_both_copies_or_no_libraries():
    statuses = run.statuses(
        ["t"],
        [f"{INSTALL}/lib/libtrack_reco.so", f"{RELEASE_LIB}/libtrack_reco.so"],
        {"M": "M"},
        INSTALL,
        {"t": ["libtrack_reco"]},
        {"M": "t"},
        {},
    )
    assert statuses["t"] == "release copy loaded"
    statuses = run.statuses(["t"], [f"{INSTALL}/lib/libx.so"], {"M": "M"}, INSTALL, {"t": []}, {"M": "t"}, {})
    assert statuses["t"].startswith("unknown")


def test_checkout_lock_refuses_a_second_run(tmp_path):
    with run.checkout_lock(tmp_path):
        with pytest.raises(RuntimeError, match="another"):
            with run.checkout_lock(tmp_path):
                pass
    with run.checkout_lock(tmp_path):  # released after the first
        pass


def _past_the_build(tmp_path, monkeypatch):
    """main with everything up to the macro run stubbed out."""
    chain = run.setup.Chain("kfp", tmp_path, tmp_path / "m.C", (), "")
    monkeypatch.setattr(run.settings, "load_config", lambda: {})
    monkeypatch.setattr(run.setup, "setup_problems", lambda *args: [])
    monkeypatch.setattr(run, "check_checkout", lambda checkout: None)
    monkeypatch.setattr(run.stack, "release", lambda: "ana.590")
    monkeypatch.setattr(run.stack, "stack_env", lambda release: {"OFFLINE_MAIN": str(tmp_path)})
    monkeypatch.setattr(run.setup, "load_chain", lambda name, checkout: chain)
    monkeypatch.setattr(run.layout, "differing_headers", lambda *args: [])
    monkeypatch.setattr(run, "all_packages", lambda checkout: [])
    monkeypatch.setattr(run.build, "pass_dir", lambda checkout: tmp_path / "ubsan")
    for step in ("reset_install", "build_canary", "build_assert_handler"):
        monkeypatch.setattr(run.build, step, lambda *args: tmp_path / "canary.so")


def _fake_root(code):
    """A stand-in for run.bounded that, like the real one, creates the log."""

    def fake(command, cwd, env, log, timeout):
        log.write_text("", encoding="utf-8")
        return code

    return fake


def test_the_release_is_recorded(tmp_path, monkeypatch, capsys):
    _past_the_build(tmp_path, monkeypatch)  # the default release moves, so each run says which one it used
    monkeypatch.setattr(run, "bounded", _fake_root(0))
    run.main(["--chain", "kfp"])
    (found,) = tmp_path.glob("runs/*/findings.json")
    assert json.loads(found.read_text(encoding="utf-8"))["run"]["release"] == "ana.590"
    assert "ana.590" in capsys.readouterr().out


def test_run_stage_errors_exit_2(tmp_path, monkeypatch, capsys):
    # past the build: a missing root.exe (or a full disk making the run folder) is "could not run", not a traceback
    _past_the_build(tmp_path, monkeypatch)

    def no_root(*args):
        raise FileNotFoundError(2, "No such file or directory", "root.exe")

    monkeypatch.setattr(run, "bounded", no_root)
    assert run.main(["--chain", "kfp"]) == 2
    err = capsys.readouterr().err
    assert "root.exe" in err and "Traceback" not in err


@pytest.mark.parametrize("order", [["liba", "libb"], ["libb", "liba"]])
def test_status_release_copy_beats_not_loaded(order):
    # liba is not loaded at all, libb loaded from the release: the release copy must show, in either order
    got = run.statuses(["t"], [f"{RELEASE_LIB}/libb.so"], {"M": "M"}, INSTALL, {"t": order}, {"M": "t"}, {})
    assert got["t"] == "release copy loaded"
    got = run.statuses(["t"], [f"{INSTALL}/lib/libb.so"], {"M": "M"}, INSTALL, {"t": order}, {"M": "t"}, {})
    assert got["t"] == "not loaded"


GOOD = [
    "checked",
    "checked (ran: unknown)",
    "loaded, no module seen running",
    "headers only, via offline/packages/trackreco",
]


@pytest.mark.parametrize("status", GOOD)
def test_exit_code_good_statuses(status):
    assert run.exit_code({"p": status}, True, 0) == 0


@pytest.mark.parametrize(
    "status", ["release copy loaded", "not loaded", "unknown (no libraries found in its Makefile.am)"]
)
def test_exit_code_unproven_status_is_1(status):
    assert run.exit_code({"p": "checked", "q": status}, True, 0) == 1


def test_exit_code_canary_and_returncode():
    assert run.exit_code({"p": "checked"}, False, 0) == 1
    assert run.exit_code({"p": "checked"}, True, 3) == 1
    assert run.exit_code({"p": "checked"}, True, -11) == 1


def test_ran_modules_skips_a_cut_off_line():
    stdout = "CSDEBUG_RAN A A\nCSDEBUG_RAN B\nCSDEBUG_RAN\nCSDEBUG_RAN C Tmpl<int, int>\nCSDEBUG_RAN D"
    assert run.ran_modules(stdout) == {"A": "A", "C": "Tmpl<int, int>"}
    assert run.ran_modules("CSDEBUG_RAN B\n") is None


def test_header_hits_maps_the_owner_of_the_reports_own_location():
    from csdebug.clang_tidy import Note
    from csdebug.runtime.report import Report, Roots

    everywhere = Roots("/x/co", ["a/checked", "b/unchecked"], {"unchecked/U.h": "b/unchecked"}, {})
    roots = Roots("/x/co", ["a/checked"], {}, {})
    first = Report("/x/install/include/unchecked/U.h", 5, 1, "m", (Note("/x/co/a/checked/A.cc", 1, 1, "f"),))
    own = Report("/x/co/a/checked/C.cc", 3, 1, "m3", ())
    assert run.header_hits([first, own], ["a/checked"], roots, everywhere) == {"b/unchecked": "a/checked"}
    lone = Report("/x/install/include/unchecked/U.h", 5, 1, "m", ())  # no checked caller: placed nowhere
    assert run.header_hits([lone], ["a/checked"], roots, everywhere) == {}


def test_header_hits_reads_every_report_in_either_order():
    from csdebug.clang_tidy import Note
    from csdebug.runtime.report import Report, Roots

    everywhere = Roots(
        "/x/co", ["a/one", "a/two", "b/u1", "b/u2"], {"u1/U.h": "b/u1", "u2/U.h": "b/u2", "one/O.h": "a/one"}, {}
    )
    roots = Roots("/x/co", ["a/one", "a/two"], {}, {})

    def make(header, caller):
        return Report(f"/x/install/include/{header}", 5, 1, "same", (Note(f"/x/co/{caller}", 1, 1, "f"),))

    reports = [make("u1/U.h", "a/one/A.cc"), make("u2/U.h", "a/one/A.cc")]
    both = {"b/u1": "a/one", "b/u2": "a/one"}
    assert run.header_hits(reports, ["a/one", "a/two"], roots, everywhere) == both
    assert run.header_hits(reports[::-1], ["a/one", "a/two"], roots, everywhere) == both
    again = [make("u1/U.h", "a/one/A.cc"), make("u1/U.h", "a/two/A.cc")]
    assert run.header_hits(again, ["a/one", "a/two"], roots, everywhere) == {"b/u1": "a/one"}  # the first wins


def test_status_headers_only_after_the_rebuilt_ones_sorted():
    got = run.statuses(
        ["t"],
        [f"{INSTALL}/lib/libt.so"],
        {"M": "M"},
        INSTALL,
        {"t": ["libt"], "z": [], "b": []},
        {"M": "t"},
        {"z": "t", "b": "t"},
    )
    assert list(got) == ["t", "b", "z"]
    assert got["b"] == got["z"] == "headers only, via t"


def test_fallback_reports_read_assertions_from_root_log():
    stdout = (
        "Processing macro\n"
        "/x/gcc/c++/14.2.0/array:208:1: runtime error: libstdc++ assertion '__n < this->size()' failed in f\n"
        "    #0 0x7f01 in g /x/co/p/A.cc:9\n"
        "\n"
        "/x/co/p/B.cc:4:2: runtime error: load of null pointer of type 'int'\n"
        "ordinary line\n"
    )
    (found,) = run.fallback_reports(stdout)
    assert found.message.startswith(report.ASSERTION) and found.frames[0].line == 9
    assert run.fallback_reports("nothing\n") == []


def test_unwritable_findings_json_is_1_not_2(tmp_path, monkeypatch, capsys):
    # the run did run: only its findings file is lost
    _past_the_build(tmp_path, monkeypatch)
    monkeypatch.setattr(run, "bounded", _fake_root(0))
    real = Path.write_text

    def full_disk(self, *args, **kwargs):
        if self.name == "findings.json":
            raise OSError(28, "No space left on device")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", full_disk)
    assert run.main(["--chain", "kfp"]) == 1
    assert "findings.json" in capsys.readouterr().err


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc to see that the child is gone")
def test_bounded_stops_the_whole_process_group(tmp_path):
    env = {"PATH": os.environ["PATH"]}
    start = time.monotonic()
    code = run.bounded(["sh", "-c", "sleep 30 & echo $! > pid; wait"], tmp_path, env, tmp_path / "log", 1)
    assert code is None and time.monotonic() - start < 10
    pid = int((tmp_path / "pid").read_text())
    for _ in range(20):  # the kill is sent; give the system a moment to reap
        if not _alive(pid):
            break
        time.sleep(0.1)
    assert not _alive(pid)


def test_bounded_returns_the_exit_code_and_writes_the_log(tmp_path):
    env = {"PATH": os.environ["PATH"]}
    assert run.bounded(["sh", "-c", "echo hi; exit 3"], tmp_path, env, tmp_path / "log", 30) == 3
    assert (tmp_path / "log").read_text() == "hi\n"


def test_bounded_raises_oserror_for_a_missing_program(tmp_path):
    with pytest.raises(OSError):
        run.bounded(["no-such-program-csdebug"], tmp_path, {"PATH": ""}, tmp_path / "log", 5)


def test_a_macro_timeout_is_a_stop_with_the_old_message(tmp_path, monkeypatch, capsys):
    _past_the_build(tmp_path, monkeypatch)
    monkeypatch.setattr(run, "bounded", _fake_root(None))
    run.main(["--chain", "kfp", "--timeout", "7"])
    assert "ran past --timeout 7 s" in capsys.readouterr().err
    (found,) = tmp_path.glob("runs/*/findings.json")
    assert json.loads(found.read_text(encoding="utf-8"))["run"]["returncode"] == -9


@pytest.mark.parametrize(
    ("given", "want"),
    [
        ("offline/packages/trackreco", "offline/packages/trackreco"),
        ("offline/packages/trackreco/", "offline/packages/trackreco"),
        ("./offline/packages/trackreco", "offline/packages/trackreco"),
        ("offline/packages/../packages/trackreco", "offline/packages/trackreco"),
        ("{root}/offline/packages/trackreco", "offline/packages/trackreco"),
    ],
)
def test_package_path_is_checkout_relative(tmp_path, given, want):
    assert setup.package_path(tmp_path, given.format(root=tmp_path.resolve())) == want


@pytest.mark.parametrize("given", ["../outside", "/elsewhere/pkg", "offline/../..", "."])
def test_package_path_refuses_what_is_not_inside(tmp_path, given):
    with pytest.raises(ValueError, match="not inside"):
        setup.package_path(tmp_path, given)


def test_whitespace_in_the_checkout_path_is_refused(tmp_path, monkeypatch, capsys):
    _past_the_build(tmp_path, monkeypatch)
    spaced = tmp_path / "core software"
    spaced.mkdir()
    monkeypatch.chdir(spaced)
    assert run.main(["--chain", "kfp"]) == 2
    err = capsys.readouterr().err
    assert "holds whitespace" in err and "move it" in err and "Traceback" not in err


def test_package_option_is_canonical_in_main(tmp_path, monkeypatch, capsys):
    _past_the_build(tmp_path, monkeypatch)
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "Makefile.am").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    built = []
    monkeypatch.setattr(run.build, "build_package", lambda checkout, package, *args: built.append(package))
    monkeypatch.setattr(run, "bounded", _fake_root(0))
    run.main(["--chain", "kfp", "--package", "pkg/"])
    assert built == ["pkg"]
    assert run.main(["--chain", "kfp", "--package", "../x"]) == 2
    assert "not inside" in capsys.readouterr().err


def test_a_module_whose_base_is_in_an_unchecked_package_is_known(tmp_path, monkeypatch, capsys):
    """Its package is not library-only: when the module did not run, the status must not say checked."""
    _past_the_build(tmp_path, monkeypatch)
    sources = {
        "base": "class Base : public SubsysReco\n{\n};\n",
        "pkg": "class Mine : public Base\n{\n};\n",
        # the same class name in a package that comes first by name: the checked package keeps its own
        "aaa": "class Mine : public Base\n{\n};\n",
    }
    for name, text in sources.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "Module.h").write_text(text, encoding="utf-8")
        (tmp_path / name / "Makefile.am").write_text(f"lib_LTLIBRARIES = lib{name}.la\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run, "all_packages", lambda checkout: ["aaa", "base", "pkg"])
    monkeypatch.setattr(run.build, "build_package", lambda *args: None)

    def status(ran: str) -> str:
        def fake(command, cwd, env, log, timeout):
            lib = tmp_path / "ubsan" / "install" / "lib" / "libpkg.so"
            log.write_text(f"CSDEBUG_RAN m {ran}\nCSDEBUG_LIB {lib}\n", encoding="utf-8")
            return 0

        monkeypatch.setattr(run, "bounded", fake)
        monkeypatch.setattr(run, "datetime", _Clock(ran))
        run.main(["--chain", "kfp", "--package", "pkg"])
        (found,) = tmp_path.glob(f"runs/{ran}/findings.json")
        return json.loads(found.read_text(encoding="utf-8"))["run"]["statuses"]["pkg"]

    assert status("Other") == "loaded, no module seen running"
    assert status("Mine") == "checked"


class _Clock:
    """Stands in for run.datetime, so each run gets a folder of its own name."""

    def __init__(self, name):
        self.name = name

    def now(self, tz):
        return self

    def strftime(self, form):
        return self.name


@pytest.mark.parametrize("cap, capped", [(4, True), (1 << 20, False)])
def test_findings_json_says_when_the_logs_were_cut(tmp_path, monkeypatch, capsys, cap, capped):
    _past_the_build(tmp_path, monkeypatch)
    monkeypatch.setattr(run, "LOG_CAP", cap)

    def fake(command, cwd, env, log, timeout):
        log.write_text("", encoding="utf-8")
        (cwd / "ubsan.1").write_text("more than four\n", encoding="utf-8")
        return 0

    monkeypatch.setattr(run, "bounded", fake)
    run.main(["--chain", "kfp"])
    (found,) = tmp_path.glob("runs/*/findings.json")
    assert json.loads(found.read_text(encoding="utf-8"))["run"]["capped"] is capped
