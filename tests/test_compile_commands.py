"""csdebug/compile_commands.py and csdebug/stack.py: compile_commands.json with the CI job's flags (the pure parts, run on
Windows with a fake stack environment; the real stack is exercised by the slow tests of clang_tidy.py)."""

import json
from pathlib import Path

import pytest

from csdebug import compile_commands as cc
from csdebug import stack

KFP_CC = "offline/packages/KFParticle_sPHENIX/A.cc"


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    """A fake stack environment whose PATH holds g++ and clang++ (named for both Windows and Linux lookups)."""
    gcc_bin = tmp_path / "gcc" / "bin"
    gcc_bin.mkdir(parents=True)
    for name in ("g++", "g++.exe", "clang++", "clang++.exe"):
        (gcc_bin / name).write_text("")
        (gcc_bin / name).chmod(0o755)  # Linux's which() finds only executables
    return {"OFFLINE_MAIN": "/o", "ROOTSYS": "/rs", "OPT_SPHENIX": "/os", "PATH": str(gcc_bin)}


def test_flags_in_ci_order(env, tmp_path):
    fwd = tmp_path / "fwd"
    args = cc.compile_args(Path("/r"), KFP_CC, env, fwd)
    assert Path(args[0]).parent == tmp_path / "gcc" / "bin" and Path(args[0]).name.startswith("clang++")
    assert args[1:] == [
        "-c",
        KFP_CC,
        "-Wall",
        "-Werror",
        "-Wshadow",
        "-Wno-dangling",
        "-std=c++20",
        f"--gcc-toolchain={tmp_path / 'gcc'}",
        "-DHomogeneousField",
        "-Ioffline/packages/KFParticle_sPHENIX",
        "-Ioffline/packages/KFParticle_sPHENIX",
        "-Ioffline/framework",
        "-Ioffline/packages",
        "-Isimulation/g4simulation",
        "-Igenerators",
        f"-I{fwd}",
        "-isystem",
        "/o/include",
        "-isystem",
        "/rs/include",
        "-isystem",
        "/os/include",
        "-isystem",
        "/os/include/eigen3",
    ]


def test_compiler_is_a_full_path(env, tmp_path):
    """SonarQube runs the entry's compiler to learn its defines; outside the stack a bare clang++ isn't found."""
    args = cc.compile_args(Path("/r"), KFP_CC, env, tmp_path / "fwd")
    assert Path(args[0]).is_absolute()


def test_no_clang_on_the_stack(env, tmp_path):
    for name in ("clang++", "clang++.exe"):
        (tmp_path / "gcc" / "bin" / name).unlink()
    with pytest.raises(RuntimeError, match="no clang"):
        cc.compile_args(Path("/r"), KFP_CC, env, tmp_path / "fwd")


def test_fwd_headers_point_into_the_checkout(tmp_path):
    repo, fwd = tmp_path / "coresoftware", tmp_path / "fwd"
    cc.write_fwd(repo, fwd)
    expect = {
        "calotrigger/TriggerAnalyzer.h": "offline/packages/trigger/TriggerAnalyzer.h",
        "calotrigger/TriggerRunInfo.h": "offline/packages/trigger/TriggerRunInfo.h",
        "dedxfitter/bethe_bloch.h": "calibrations/tpc/dEdx/bethe_bloch.h",
    }
    for installed, in_repo in expect.items():
        assert (fwd / installed).read_text() == f'#include "{repo.as_posix()}/{in_repo}"\n'


def test_out_dir_per_checkout():
    a = cc.out_dir(Path("/mnt/c/x/coresoftware-eventeval"))
    b = cc.out_dir(Path("/mnt/c/x/coresoftware"))
    assert a.parts[-3:] == ("kfpcheck", "tidy", "coresoftware-eventeval") and a != b


def test_write_makes_one_entry_per_file(env, tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "out_dir", lambda repo: tmp_path / "out")
    repo = tmp_path / "coresoftware"
    files = [KFP_CC, "offline/packages/KFParticle_sPHENIX/B.cc"]
    folder = cc.write(repo, files, env)
    entries = json.loads((folder / "compile_commands.json").read_text())
    assert [e["file"] for e in entries] == files
    assert all(e["directory"] == str(repo) and Path(e["arguments"][0]).is_absolute() for e in entries)
    assert (folder / "fwd" / "dedxfitter" / "bethe_bloch.h").is_file()


def test_stack_env_without_cvmfs(monkeypatch, tmp_path):
    monkeypatch.setattr(stack, "SETUP", str(tmp_path / "missing.sh"))
    with pytest.raises(RuntimeError, match="CVMFS"):
        stack.stack_env("ana.590")


def test_extra_flags_after_checkout_includes(env, tmp_path):
    # -I folders are searched in order: a package's -I$(OFFLINE_MAIN)/include first would hide the checkout's headers
    fwd = tmp_path / "fwd"
    args = cc.compile_args(Path("/r"), KFP_CC, env, fwd, extra=["-DX", "-I/o/include"])
    i = args.index(f"-I{fwd}")
    assert args[i + 1 : i + 3] == ["-DX", "-I/o/include"]


def test_write_to_given_folder(env, tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "out_dir", lambda repo: tmp_path / "default")
    folder = cc.write(tmp_path / "repo", [KFP_CC], env, extra=["-DX"], folder=tmp_path / "given")
    assert folder == tmp_path / "given" and not (tmp_path / "default").exists()
    [entry] = json.loads((folder / "compile_commands.json").read_text(encoding="utf-8"))
    assert "-DX" in entry["arguments"]
