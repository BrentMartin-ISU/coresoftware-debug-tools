"""install.py, the second setup command (clone, then python3 install.py): the decisions it makes, with no venv and no
network."""

import importlib.util
import types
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
    lines = install.tool_report("Darwin", which=lambda name: "/x/" + name, major=lambda tool: 20)
    assert not any("brew install" in line for line in lines)


def test_mac_wrong_llvm_hint():
    text = "\n".join(install.tool_report("Darwin", which=lambda name: "/x/" + name, major=lambda tool: 21))
    assert "brew install llvm@20" in text and "LLVM 21" in text


def test_llvm_major_reads_version(tmp_path):
    tool = tmp_path / "clang-tidy"
    tool.write_text("#!/bin/sh\necho 'Homebrew LLVM version 20.1.8'\n")
    tool.chmod(0o755)
    assert install.llvm_major(str(tool)) == 20
    tool.write_text("#!/bin/sh\necho 'no version here'\n")
    assert install.llvm_major(str(tool)) is None
    assert install.llvm_major(str(tmp_path / "missing")) is None


def test_linux_without_stack_is_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("CSDEBUG_CONFIG", str(tmp_path / "none.toml"))  # defaults: the CVMFS stack
    text = "\n".join(install.tool_report("Linux", exists=lambda path: False))
    assert "stack not found" in text and 'STACK = "none"' in text


def test_apt_line_only_where_apt_is():
    assert "apt install python3.12-venv" in install.venv_problem(False, (3, 12), "Linux", which=lambda name: "/x")
    assert install.venv_problem(True, (3, 12), "Linux") is None
    other = install.venv_problem(False, (3, 12), "Linux", which=lambda name: None)  # Alma, Fedora: no apt
    assert "apt" not in other and "3.12" in other


def test_venv_without_activate_is_not_kept(root, monkeypatch):
    monkeypatch.setattr(install.subprocess, "run", lambda *args, **kwargs: types.SimpleNamespace(returncode=0))
    (root / ".venv" / "bin").mkdir(parents=True)  # python and pip run (faked); only activate decides
    assert not install.venv_healthy(root)  # interrupted after pip, before the activate scripts
    (root / ".venv" / "bin" / "activate").write_text("")
    assert install.venv_healthy(root)


def test_broken_venv_is_not_kept(root):
    bin_dir = root / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "python").write_text("not a python\n")  # half-made
    assert not install.venv_healthy(root)
    (bin_dir / "python").unlink()
    (bin_dir / "python").symlink_to(root / "gone" / "python3.12")  # its Python was removed (brew upgrade)
    assert not install.venv_healthy(root)


def test_venv_step_stops_with_the_line(root, monkeypatch):
    monkeypatch.setattr(install.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(install.SetupError, match="can't make a venv"):
        install.step_venv(root, "Linux")
    assert not (root / ".venv").exists()


def test_next_line_quotes_a_path_with_spaces(root):
    assert "'" + str(root / ".venv/bin/activate") + "'" in install.next_line(root)


def test_steps_in_order():
    assert [name for name, _ in install.STEPS] == ["venv", "dev tools", "csdebug", "hooks", "config", "tools"]
