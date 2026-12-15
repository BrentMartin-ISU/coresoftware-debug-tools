"""csdebug/runtime/run.py: the run environment, macro output, statuses, summary and refusals
(no build or run here: those need a cluster node)."""

from pathlib import Path

import pytest

from csdebug.runtime import run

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
    assert got["offline/packages/trackreco"] == "loaded but never ran"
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
        ["offline/packages/trackbase"],
        [f"{INSTALL}/lib/libtrack_reco.so"],
        {"PHSimpleVertexFinder": "PHSimpleVertexFinder"},
        INSTALL,
        {"offline/packages/trackbase": []},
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
    rows = [Row(finding, "offline/packages/trackreco", 3, ("PHSimpleVertexFinder",), False)]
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
    assert "x3" in text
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


def test_run_stage_errors_exit_2(tmp_path, monkeypatch, capsys):
    # past the build: a missing root.exe (or a full disk making the run folder) is "could not run", not a traceback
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

    def no_root(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", "root.exe")

    monkeypatch.setattr(run.subprocess, "run", no_root)
    assert run.main(["--chain", "kfp"]) == 2
    err = capsys.readouterr().err
    assert "root.exe" in err and "Traceback" not in err
