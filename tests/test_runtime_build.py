"""csdebug/runtime/build.py: the build environment and folders of the ubsan pass (no build here: see the stack test)."""

import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from csdebug import compile_commands, settings
from csdebug.runtime import build


def test_build_env_flags_and_paths(tmp_path):
    install = tmp_path / "install"
    env = {"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/opt/lib", "CPPFLAGS": "-DX"}
    out = build.build_env(env, install)
    for name in ("CXXFLAGS", "CFLAGS"):
        assert out[name].startswith(build.CXXFLAGS)
    assert out["LDFLAGS"].startswith(build.LDFLAGS) and f"-L{install}/lib" in out["LDFLAGS"]
    assert out["LD_LIBRARY_PATH"] == f"{install}/lib:/opt/lib"
    assert out["PATH"] == f"{install}/bin:/usr/bin"
    assert out["CPPFLAGS"] == f"-I{install}/include -DX"
    assert env == {"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/opt/lib", "CPPFLAGS": "-DX"}  # not changed


def test_assertions_cxx_only_and_linked(tmp_path):
    out = build.build_env({"LIBS": "-lm"}, tmp_path / "install")
    header = Path(build.__file__).resolve().parent / build.ASSERT_HEADER
    assert "-D_GLIBCXX_ASSERTIONS" in out["CXXFLAGS"] and f"-include {header}" in out["CXXFLAGS"]
    assert "-include" not in out["CFLAGS"]  # a C file can't take the C++ header
    assert out["LIBS"] == "-lcsdebug_assert -lm"


def test_site_file_carries_the_flags(tmp_path):
    # the stack's CONFIG_SITE sets CXXFLAGS and LDFLAGS outright, overwriting the environment's: the pass's own site
    # file reads the stack's first, then adds the pass's flags, and the build points CONFIG_SITE at it
    stack_site = "/cvmfs/x/core/etc/config.site"
    out = build.build_env({"CONFIG_SITE": stack_site}, tmp_path / "install", "p/q")
    assert out["CONFIG_SITE"] == str(tmp_path / "sites" / "p_q.site")
    site = build.write_site(tmp_path, {"CONFIG_SITE": stack_site}, "p/q").read_text()
    lines = site.splitlines()
    sourced = next(i for i, line in enumerate(lines) if stack_site in line)
    cxx = next(i for i, line in enumerate(lines) if line.startswith("CXXFLAGS="))
    assert sourced < cxx  # the stack's first, so the pass's flags win
    assert '"$CXXFLAGS ' in lines[cxx] and build.CXXFLAGS in lines[cxx] and "-D_GLIBCXX_ASSERTIONS" in lines[cxx]
    assert f"-L{tmp_path / 'install'}/lib" in site and build.LDFLAGS in site
    assert "-include" not in next(line for line in lines if line.startswith("CFLAGS="))


def test_site_file_never_reads_itself(tmp_path):
    own = tmp_path / "sites" / "a.site"
    for package in ("a", "b"):  # its own, or another package's with that one's exceptions
        site = build.write_site(tmp_path, {"CONFIG_SITE": str(own)}, package)
        assert ". " not in site.read_text()  # a second build_package call must not make it source itself
    assert "CXXFLAGS=" in build.write_site(tmp_path, {}, "a").read_text()  # no stack site: the pass's flags alone


def test_has_ubsan():
    assert build.has_ubsan("                 U __ubsan_handle_type_mismatch_v1\n0000 T _ZN3Foo3barEv\n")
    assert not build.has_ubsan("0000 T _ZN3Foo3barEv\n                 U _Znwm\n")


def test_assertion_files_ship():
    here = Path(build.__file__).parent
    assert (here / build.ASSERT_HEADER).is_file() and (here / build.ASSERT_FILE).is_file()
    assert build.ASSERT_LOG.startswith("ubsan.")  # read with the UBSan logs


def test_pass_flags():
    assert "-fsanitize=undefined" in build.CXXFLAGS and "-g" in build.CXXFLAGS.split()
    assert "-fno-omit-frame-pointer" in build.CXXFLAGS and build.LDFLAGS == "-fsanitize=undefined"


def test_pass_dir_local_not_home(tmp_path, monkeypatch):
    # the cluster's home quota is small: builds and runs go to the clone's out/ (gitignored), not ~/.cache
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    checkout = tmp_path / "coresoftware"
    folder = build.pass_dir(checkout)
    assert folder.is_relative_to(settings.ROOT / "out")
    assert not folder.is_relative_to(Path.home()) or settings.ROOT.is_relative_to(Path.home())
    assert folder.parent.parent.name == compile_commands.out_dir(checkout).name  # one folder per checkout
    assert folder.parts[-2:] == ("runtime", "ubsan")


def test_out_is_gitignored():
    assert "out/" in (settings.ROOT / ".gitignore").read_text(encoding="utf-8").split()


def test_canary_source_ships():
    assert (Path(build.__file__).parent / build.CANARY_FILE).is_file()


def test_watcher_files_ship():
    here = Path(build.__file__).parent
    assert (here / build.WATCHER_FILE).is_file() and (here / "start.C").is_file()


@pytest.mark.parametrize(
    "builder, name",
    [
        (build.build_canary, build.CANARY_LIB),
        (build.build_assert_handler, build.ASSERT_LIB),
        (build.build_watcher, build.WATCHER_LIB),
    ],
)
def test_tool_builds_replace_the_old_library(tmp_path, monkeypatch, builder, name):
    # g++ writes into an existing file: a snapshot's hard link to the old library would change with it
    old = tmp_path / "install" / "lib" / name
    old.parent.mkdir(parents=True)
    old.write_text("old")
    os.link(old, tmp_path / "snapshot")
    monkeypatch.setattr(build, "_steps", lambda *args: None)
    monkeypatch.setattr(build.subprocess, "run", lambda cmd, **kw: build.subprocess.CompletedProcess(cmd, 0, "", ""))
    builder(tmp_path, {"OFFLINE_MAIN": "/x"})
    assert not old.exists() and (tmp_path / "snapshot").read_text() == "old"


def test_canary_frame_matches_anonymous_namespace():
    plain = "    #0 0x7f1 in csdebug_canary /x/csdebug/runtime/canary.cc:12"
    anon = "    #0 0x7f1 in (anonymous namespace)::csdebug_canary() /x/csdebug/runtime/canary.cc:12"
    assert build.CANARY_FRAME.search(plain) and build.CANARY_FRAME.search(anon)
    assert not build.CANARY_FRAME.search("    #0 0x7f1 in csdebug_canary\n/x/canary.cc:12")  # one line only


def test_reset_install_removes_earlier_runs(tmp_path):
    stale = tmp_path / "install" / "lib" / "libtrackbase.so"
    stale.parent.mkdir(parents=True)
    stale.write_text("from an earlier run")
    (tmp_path / "logs").mkdir()
    build.reset_install(tmp_path)
    assert not stale.exists() and (tmp_path / "install").is_dir() and (tmp_path / "logs").is_dir()


# the step's own env, plus the library path a Python built with a shared libpython (the cluster's) needs to start
MINIMAL_ENV = {"PATH": "/usr/bin:/bin", **{k: v for k, v in os.environ.items() if k == "LD_LIBRARY_PATH"}}


@pytest.mark.skipif(sys.platform == "win32", reason="process groups: POSIX")
def test_timeout_stops_the_whole_step(tmp_path, monkeypatch):
    marker = tmp_path / "child-still-ran"
    child = f"import time, pathlib; time.sleep(1); pathlib.Path({str(marker)!r}).write_text('x')"
    parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
    monkeypatch.setattr(build, "STEP_TIMEOUT", 0.3)
    with pytest.raises(build.BuildError, match="timed out"):
        build._steps([[sys.executable, "-c", parent]], tmp_path, MINIMAL_ENV, tmp_path / "log", "x")
    time.sleep(1.5)
    assert not marker.exists()  # the child was stopped with its parent


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_interrupt_stops_the_whole_step(tmp_path):
    # Ctrl-C reaches the CLI but not the step (its own session): the step and its children must be stopped anyway
    marker = tmp_path / "child-still-ran"
    child = f"import time, pathlib; time.sleep(1); pathlib.Path({str(marker)!r}).write_text('x')"
    parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
    timer = threading.Timer(0.3, lambda: os.kill(os.getpid(), signal.SIGINT))
    timer.start()
    with pytest.raises(KeyboardInterrupt):
        build._steps([[sys.executable, "-c", parent]], tmp_path, dict(os.environ), tmp_path / "log", "x")
    time.sleep(1.5)
    assert not marker.exists()


@pytest.mark.parametrize("bad", ['a"b', "a$b", "a`b", "a\\b", "a\nb"])
def test_site_refuses_shell_text_in_paths(tmp_path, bad):
    # a site file is shell source: a path is written inside double quotes, so these would change what it runs
    with pytest.raises(build.BuildError, match="site file"):
        build.write_site(tmp_path / bad, {}, "a")
    with pytest.raises(build.BuildError, match="site file"):
        build.write_site(tmp_path, {"CONFIG_SITE": f"/x/{bad}/config.site"}, "a")


def _producers(*flags: str) -> str:
    lines = [
        f"    <c>   DW_AT_producer    : (indirect string, offset: 0x1): GNU C++20 14.2.0 {f} -g -O1" for f in flags
    ]
    return "\n".join(lines) + "\n"


def test_built_with_ubsan():
    assert build.built_with_ubsan(_producers("-fsanitize=undefined", "-fsanitize=undefined"))
    assert not build.built_with_ubsan(_producers("-fsanitize=undefined", "-fno-omit-frame-pointer"))
    assert not build.built_with_ubsan("    <c>   DW_AT_name : a.cc\n")  # no producer line at all
    assert not build.built_with_ubsan("")
    # a C file's producer is not ours to judge; at least one C++ one must still have it
    assert build.built_with_ubsan("DW_AT_producer : GNU C17 14.2.0 -g\n" + _producers("-fsanitize=undefined"))
    assert not build.built_with_ubsan("DW_AT_producer : GNU C17 14.2.0 -g\n")


def test_check_instrumented_accepts_flags_in_debug_info(tmp_path, monkeypatch):
    # a library with no check to make has no handler call; GCC's record of its flags proves the build
    monkeypatch.setattr(build.layout, "libraries", lambda checkout, package: ["libx"])
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "libx.so").write_text("")
    out = {"nm": "0000 T answer\n", "readelf": _producers("-fsanitize=undefined")}

    def fake(cmd, **kwargs):
        return build.subprocess.CompletedProcess(cmd, 0, stdout=out[cmd[0]], stderr="")

    monkeypatch.setattr(build.subprocess, "run", fake)
    build.check_instrumented(tmp_path, "p", tmp_path, {})
    out["readelf"] = _producers("-O1")
    with pytest.raises(build.BuildError, match="no UBSan checks"):
        build.check_instrumented(tmp_path, "p", tmp_path, {})
    out["nm"] = "U __ubsan_handle_x\n"  # the handler stays the first proof
    build.check_instrumented(tmp_path, "p", tmp_path, {})


VPTR_OFF = "-fno-sanitize=vptr"


def test_exempt_packages():
    assert build.EXEMPT == {
        "offline/packages/trackbase_historic": build.Exempt(flags=VPTR_OFF),
        "offline/packages/NodeDump": build.Exempt(flags=VPTR_OFF),
        "simulation/g4simulation/g4dst": build.Exempt(no_code=True),
    }


@pytest.mark.parametrize("package", ["offline/packages/trackbase_historic", "offline/packages/NodeDump"])
def test_exempt_flags_follow_the_pass_flags(tmp_path, package):
    lines = build.write_site(tmp_path, {}, package).read_text().splitlines()
    env = build.build_env({}, tmp_path / "install", package)
    for name in ("CXXFLAGS", "CFLAGS"):
        line = next(line for line in lines if line.startswith(f"{name}="))
        for flags in (line, env[name]):
            assert flags.index("-fsanitize=undefined") < flags.index(VPTR_OFF)
    assert VPTR_OFF not in build.write_site(tmp_path, {}, "offline/packages/other").read_text()
    assert VPTR_OFF not in build.build_env({}, tmp_path / "install", "offline/packages/other")["CXXFLAGS"]


def _no_build(monkeypatch) -> tuple[list, list]:
    """build_package with nothing run: the (steps, env) and the check_instrumented arguments of each call."""
    steps, checked = [], []
    monkeypatch.setattr(build, "_steps", lambda commands, cwd, env, log, what: steps.append((commands, env)))
    monkeypatch.setattr(build, "check_instrumented", lambda *args: checked.append(args))
    return steps, checked


def test_two_packages_have_their_own_site_files(tmp_path, monkeypatch):
    steps, _ = _no_build(monkeypatch)
    for package in ("a", "b"):
        build.build_package(tmp_path / "src", package, tmp_path, {}, 2)
    sites = [tmp_path / "sites" / "a.site", tmp_path / "sites" / "b.site"]
    assert all(site.is_file() for site in sites)
    assert [env["CONFIG_SITE"] for _, env in steps] == [str(site) for site in sites]


def test_stage_installs_with_destdir(tmp_path, monkeypatch):
    steps, checked = _no_build(monkeypatch)
    folder, stage = tmp_path / "pass", tmp_path / "stage"
    install = folder / "install"
    build.build_package(tmp_path / "src", "a", folder, {}, 2, stage)
    ((commands, _),) = steps
    assert commands[0][1] == f"--prefix={install}"  # the libraries remember the real install, not the stage
    assert commands[2] == ["make", "install", f"DESTDIR={stage}"]
    assert checked[0][2] == build.staged(stage, install)
    assert str(build.staged(stage, install)) == str(stage) + str(install).removeprefix(install.drive)
    build.build_package(tmp_path / "src", "a", folder, {}, 2)
    assert steps[1][0][2] == ["make", "install"] and checked[1][2] == install


def test_no_code_skips_the_check(tmp_path, monkeypatch):
    monkeypatch.setattr(build.layout, "libraries", lambda checkout, package: ["libx"])
    monkeypatch.setattr(
        build.subprocess, "run", lambda cmd, **kw: build.subprocess.CompletedProcess(cmd, 0, "0000 T answer\n", "")
    )
    g4dst = "simulation/g4simulation/g4dst"
    with pytest.raises(build.BuildError, match="was not installed"):
        build.check_instrumented(tmp_path, g4dst, tmp_path, {})
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "libx.so").write_text("")
    build.check_instrumented(tmp_path, g4dst, tmp_path, {})
    with pytest.raises(build.BuildError, match="no UBSan checks"):
        build.check_instrumented(tmp_path, "other", tmp_path, {})
