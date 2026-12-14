"""csdebug/runtime/build.py: the build environment and folders of the ubsan pass (no build here: see the stack test)."""

from pathlib import Path

from csdebug import compile_commands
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


def test_pass_flags():
    assert "-fsanitize=undefined" in build.CXXFLAGS and "-g" in build.CXXFLAGS.split()
    assert "-fno-omit-frame-pointer" in build.CXXFLAGS and build.LDFLAGS == "-fsanitize=undefined"


def test_pass_dir_in_cache(tmp_path):
    checkout = tmp_path / "coresoftware"
    folder = build.pass_dir(checkout)
    assert folder.is_relative_to(compile_commands.out_dir(checkout))
    assert folder.parts[-2:] == ("runtime", "ubsan")


def test_canary_source_ships():
    assert (Path(build.__file__).parent / build.CANARY_FILE).is_file()
