"""settings.load_config: the local settings, from config.local.toml (git-ignored)."""

import pytest

from csdebug import settings
from csdebug.settings import load_config


def test_missing_file_gives_empty_values(tmp_path):
    assert load_config(tmp_path / "none.toml") == {"SPHENIX_RELEASE": "", "PRIVATE_PATTERNS": ""}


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


def test_release_default(tmp_path):
    assert settings.release(load_config(tmp_path / "none.toml")) == settings.DEFAULT_RELEASE == "ana.590"
