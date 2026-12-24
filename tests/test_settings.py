"""settings: the local settings, from config.local.toml (git-ignored), the stack location and the cache folder."""

from pathlib import Path

import pytest

from csdebug import settings
from csdebug.settings import load_config


def test_missing_file_gives_empty_values(tmp_path):
    assert load_config(tmp_path / "none.toml") == {"SPHENIX_RELEASE": "", "PRIVATE_PATTERNS": "", "STACK": ""}


def test_values_read(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text("PRIVATE_PATTERNS = 'a[.]b'\n")
    assert load_config(f)["PRIVATE_PATTERNS"] == "a[.]b"


def test_unknown_key_refused(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text('WSL_DISTRO = "x"\n')  # a dev-tools key is not one of ours
    with pytest.raises(ValueError, match="unknown key.*WSL_DISTRO"):
        load_config(f)


def test_override_variable(tmp_path, monkeypatch):
    f = tmp_path / "other.toml"
    f.write_text('SPHENIX_RELEASE = "ana.1"\n')
    monkeypatch.setenv("CSDEBUG_CONFIG", str(f))
    assert load_config()["SPHENIX_RELEASE"] == "ana.1"
    assert settings.release(load_config()) == "ana.1"


def test_release_default_is_the_newest_ana(tmp_path):
    stack = {"STACK": f"{tmp_path}/"}
    assert settings.release(stack) == "ana"  # no link to read: the setup script knows this name too
    ana = tmp_path / "release" / "release_ana"
    (ana / "ana.592").mkdir(parents=True)
    (ana / "ana").symlink_to("ana.592")
    (tmp_path / "release" / "ana").symlink_to("release_ana/ana")
    assert settings.release(stack) == "ana.592"
    assert settings.release({**stack, "SPHENIX_RELEASE": "new.12"}) == "new.12"
    assert settings.release({**stack, "SPHENIX_RELEASE": "ana"}) == "ana.592"  # the moving link is not a pin


def test_stack_default_and_none(tmp_path):
    default = load_config(tmp_path / "none.toml")
    assert settings.setup_script(default) == settings.DEFAULT_STACK + "/opt/sphenix/core/bin/sphenix_setup.sh"
    assert settings.DEFAULT_STACK == "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0"
    assert settings.setup_script({"STACK": "/other/mount"}) == "/other/mount/opt/sphenix/core/bin/sphenix_setup.sh"
    assert settings.setup_script({"STACK": "none"}) is None


def test_cache_dir_respects_xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert settings.cache_dir() == tmp_path / "xdg" / "csdebug"
    monkeypatch.setenv("XDG_CACHE_HOME", "relative/path")  # the XDG spec: a relative value is ignored
    assert settings.cache_dir() == Path.home() / ".cache" / "csdebug"
    monkeypatch.delenv("XDG_CACHE_HOME")
    assert settings.cache_dir() == Path.home() / ".cache" / "csdebug"


def test_no_wsl_mentions():
    """Linux only: the code assumes it runs on Linux; Windows is one README line."""
    package = Path(settings.__file__).parent
    assert [p.name for p in package.glob("*.py") if "wsl" in p.read_text(encoding="utf-8").lower()] == []
