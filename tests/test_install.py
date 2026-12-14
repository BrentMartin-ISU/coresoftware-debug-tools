"""install.py, the second setup command (clone, then python3 install.py): the decisions it makes, with no venv and no
network."""

import importlib.util
from pathlib import Path

import pytest

from csdebug.settings import load_config

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("install", REPO / "install.py")
assert _spec and _spec.loader
install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install)


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "my clone"  # a space, as in many Mac paths
    root.mkdir()
    (root / "config.example.toml").write_bytes((REPO / "config.example.toml").read_bytes())
    return root


def test_old_python_refused():
    assert "3.11" in install.check_python((3, 11), "Linux")


def test_windows_sent_to_wsl():
    assert "WSL" in install.check_python((3, 12), "Windows")


def test_supported():
    assert install.check_python((3, 12), "Linux") is None
    assert install.check_python((3, 14), "Darwin") is None


def test_config_copied_on_linux(root):
    install.make_config(root, "Linux")
    assert (root / "config.local.toml").read_text() == (root / "config.example.toml").read_text()


def test_config_mac_uses_tools_on_path(root):
    install.make_config(root, "Darwin")
    assert load_config(root / "config.local.toml")["STACK"] == "none"


def test_existing_config_untouched(root):
    local = root / "config.local.toml"
    local.write_bytes(b'SPHENIX_RELEASE = "x"\n')
    for system in ("Linux", "Darwin"):
        install.make_config(root, system)
    assert local.read_bytes() == b'SPHENIX_RELEASE = "x"\n'


def test_mac_missing_llvm_hint():
    text = "\n".join(install.tool_report("Darwin", which=lambda name: None))
    assert "brew install llvm@20" in text and "brew --prefix llvm@20" in text


def test_mac_llvm_present():
    lines = install.tool_report("Darwin", which=lambda name: "/x/" + name)
    assert not any("brew install" in line for line in lines)


def test_linux_without_stack_is_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("CSDEBUG_CONFIG", str(tmp_path / "none.toml"))  # defaults: the CVMFS stack
    text = "\n".join(install.tool_report("Linux", exists=lambda path: False))
    assert "stack not found" in text and 'STACK = "none"' in text


def test_next_line_quotes_a_path_with_spaces(root):
    assert "'" + str(root / ".venv/bin/activate") + "'" in install.next_line(root)


def test_steps_in_order():
    assert [name for name, _ in install.STEPS] == ["venv", "dev tools", "csdebug", "hooks", "config", "tools"]
