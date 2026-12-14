"""csdebug/runtime/run.py: the run's environment, what the macro printed, the first-run summary and the refusals
(no build or run here: those need a cluster node)."""

from pathlib import Path

import pytest

from csdebug.runtime import run

INSTALL = Path("/cache/co-1234/runtime/ubsan/install")
RELEASE_LIB = "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0/release/release_ana/ana.590/lib"
CANARY = (
    "/x/canary.cc:12:11: runtime error: signed integer overflow: 2147483647 + 1 cannot be represented in type 'int'\n"
)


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


def test_first_summary_good_run():
    stdout = f"CSDEBUG_LIB {INSTALL}/lib/libtrack_reco.so\n"
    lines, code = run.first_summary(
        [CANARY + "/co/a.cc:3:1: runtime error: x\n"], stdout, {"t": ["libtrack_reco"]}, INSTALL, [], 0
    )
    text = "\n".join(lines)
    assert code == 0 and "2 runtime errors" in text and "canary: reported" in text and "t: libtrack_reco ours" in text
    assert "assertions" not in text


def test_first_summary_counts_assertions():
    report = "/x/c++/14.2.0/array:208:1: runtime error: libstdc++ assertion '__n < this->size()' failed in f\n"
    stdout = f"CSDEBUG_LIB {INSTALL}/lib/libtrack_reco.so\n"
    lines, _ = run.first_summary([CANARY, report], stdout, {"t": ["libtrack_reco"]}, INSTALL, [], 0)
    text = "\n".join(lines)
    assert "2 runtime errors" in text and "1 of them libstdc++ assertions" in text


def test_first_summary_release_copy_or_no_canary_is_exit_1():
    stdout = f"CSDEBUG_LIB {RELEASE_LIB}/libtrack_reco.so\n"
    lines, code = run.first_summary([CANARY], stdout, {"t": ["libtrack_reco"]}, INSTALL, [], 0)
    assert code == 1 and any("release" in line for line in lines)
    lines, code = run.first_summary(
        [], f"CSDEBUG_LIB {INSTALL}/lib/libtrack_reco.so\n", {"t": ["libtrack_reco"]}, INSTALL, [], 0
    )
    assert code == 1 and any("canary: MISSING" in line for line in lines)


def test_first_summary_early_exit_is_unknown():
    lines, code = run.first_summary([CANARY], "no csdebug lines\n", {"t": ["libtrack_reco"]}, INSTALL, [], 1)
    text = "\n".join(lines)
    assert code == 1 and "unknown" in text and "exit code 1" in text


def test_first_summary_crash_with_mixed_headers():
    lines, _ = run.first_summary([CANARY], "", {}, INSTALL, ["trackbase/A.h", "trackbase/B.h"], -11)
    text = "\n".join(lines)
    assert text.startswith("MIXED: 2 headers differ from the release") and "signal 11" in text
    assert "possibly a header mismatch" in text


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


def test_first_summary_both_copies_or_no_libraries_is_exit_1():
    stdout = f"CSDEBUG_LIB {INSTALL}/lib/libtrack_reco.so\nCSDEBUG_LIB {RELEASE_LIB}/libtrack_reco.so\n"
    lines, code = run.first_summary([CANARY], stdout, {"t": ["libtrack_reco"]}, INSTALL, [], 0)
    assert code == 1 and any("both" in line for line in lines)
    lines, code = run.first_summary([CANARY], f"CSDEBUG_LIB {INSTALL}/lib/libx.so\n", {"t": []}, INSTALL, [], 0)
    assert code == 1 and any("t: unknown" in line and "no libraries" in line for line in lines)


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
