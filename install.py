"""Set up a clone of coresoftware-debug-tools: the second of the two setup commands.

    git clone <this repository> coresoftware-debug-tools
    python3 coresoftware-debug-tools/install.py

It makes .venv beside this file, installs the hash-pinned development tools and csdebug (editable) into it, installs
the commit hooks, copies config.example.toml to config.local.toml when that is missing (macOS: STACK = "none") and
reports the analyzer tools it finds. Linux, WSL and macOS; safe to run again. It never installs system packages: it
prints the line to run instead.

To add a step: write step_<name>(root, system) -> str (the status line it prints) and add one line to STEPS.
"""

from __future__ import annotations  # so an old Python still parses this file and check_python can say what is wrong

import importlib.util
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MIN_PYTHON = (3, 12)
# The example's STACK line; macOS gets STACK = "none" in its place (no CVMFS there: the tools come from PATH).
EXAMPLE_STACK_LINE = '# STACK = "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0"'
MAC_TOOLS = ("clang-tidy", "run-clang-tidy")
LLVM_MAJOR = 20  # the LLVM csdebug/cases/expected.toml was made with


class SetupError(Exception):
    """A problem the user fixes: the message says how. main prints it as one line."""


def check_python(version: tuple[int, int], system: str) -> str | None:
    """Why this Python or OS can't run the install, or None when it can."""
    if system == "Windows":
        return "on Windows, run install.py inside WSL (open a WSL shell in this folder)"
    if tuple(version) < MIN_PYTHON:
        return f"Python {version[0]}.{version[1]} found; csdebug needs 3.12 or newer"
    return None


def make_config(root: Path, system: str) -> str:
    """Copy config.example.toml to config.local.toml when that is missing; an existing one is never touched."""
    target = root / "config.local.toml"
    if target.exists():
        return "kept config.local.toml"
    text = (root / "config.example.toml").read_text(encoding="utf-8")
    if system == "Darwin":
        if EXAMPLE_STACK_LINE not in text:
            raise RuntimeError(f"config.example.toml has no line {EXAMPLE_STACK_LINE!r}: update install.py to match")
        text = text.replace(EXAMPLE_STACK_LINE, 'STACK = "none"')
    target.write_text(text, encoding="utf-8")
    note = ' (STACK = "none": tools from PATH, no CVMFS on macOS)' if system == "Darwin" else ""
    return "made config.local.toml" + note


def llvm_major(tool: str) -> int | None:
    """The LLVM major version of a tool from its --version output, or None when it can't be read."""
    try:
        out = subprocess.run([tool, "--version"], capture_output=True, text=True).stdout
    except OSError:
        return None
    match = re.search(r"version (\d+)\.", out)
    return int(match.group(1)) if match else None


def tool_report(system: str, which=shutil.which, exists=os.path.exists, major=llvm_major) -> list[str]:
    """What the analyzer will use here, as lines to print. Reports only: a missing tool is not an error."""
    if system == "Darwin":
        missing = [tool for tool in MAC_TOOLS if not which(tool)]
        found = major(which("clang-tidy")) if not missing else None
        if not missing and found == LLVM_MAJOR:
            return [f"{tool}: {which(tool)}" for tool in MAC_TOOLS]
        problem = f"{', '.join(missing)} not on PATH" if missing else f"clang-tidy is LLVM {found or '?'}"
        return [
            f"{problem} (csdebug cases needs LLVM {LLVM_MAJOR}); to add them:",
            "  brew install llvm@20",
            '  export PATH="$(brew --prefix llvm@20)/bin:$PATH"   # in ~/.zshrc to keep it',
        ]
    from csdebug import settings  # standard library only, so it works before the venv exists

    script = settings.setup_script(settings.load_config())
    if script is None:
        return [f'STACK = "none": clang-tidy from PATH: {which("clang-tidy") or "not found"}']
    if exists(script):
        return [f"sPHENIX stack: {script}"]
    return [
        f"sPHENIX stack not found ({script}): sweep and the stack tests need it;",
        '  csdebug cases runs without it with STACK = "none" in config.local.toml',
    ]


def venv_python(root: Path) -> Path:
    return root / ".venv" / "bin" / "python"


def venv_problem(has_ensurepip: bool, version: tuple[int, int], system: str, which=shutil.which) -> str | None:
    """Why this Python can't make a venv, with the line to run, or None when it can."""
    if has_ensurepip:
        return None
    minor = f"{version[0]}.{version[1]}"
    if system == "Linux" and which("apt-get"):  # Debian/Ubuntu only; Alma, Fedora etc. have no apt
        return f"this Python can't make a venv: sudo apt install python{minor}-venv, then rerun"
    return (
        f"this Python can't make a venv (no ensurepip): install your system's venv package for Python {minor}, "
        "or a full Python 3.12+, then rerun"
    )


def venv_healthy(root: Path) -> bool:
    """A .venv whose python runs, has pip and has its activate script; anything else is made again."""
    if not (root / ".venv" / "bin" / "activate").exists():  # venv writes it after pip: an interrupted create
        return False
    try:
        return subprocess.run([str(venv_python(root)), "-m", "pip", "--version"], capture_output=True).returncode == 0
    except OSError:
        return False


def run(root: Path, *args) -> None:
    """Run a command from the clone (never a shell, so paths with spaces are safe); a failure stops the install."""
    subprocess.run([str(arg) for arg in args], cwd=root, check=True)


def step_venv(root: Path, system: str) -> str:
    if venv_healthy(root):
        return "kept .venv"
    problem = venv_problem(importlib.util.find_spec("ensurepip") is not None, sys.version_info[:2], system)
    if problem:
        raise SetupError(problem)
    venv.EnvBuilder(with_pip=True, clear=True).create(root / ".venv")  # clear: a broken .venv is made again
    return "made .venv"


def step_dev_tools(root: Path, system: str) -> str:
    run(root, venv_python(root), "-m", "pip", "install", "-q", "--require-hashes", "-r", "requirements-dev.txt")
    return "pinned tools installed (requirements-dev.txt)"


def step_csdebug(root: Path, system: str) -> str:
    run(root, venv_python(root), "-m", "pip", "install", "-q", "--no-build-isolation", "--no-deps", "-e", ".")
    return "csdebug installed (editable)"


def step_hooks(root: Path, system: str) -> str:
    run(root, root / ".venv" / "bin" / "pre-commit", "install")
    return "commit hooks installed (.pre-commit-config.yaml)"


def step_config(root: Path, system: str) -> str:
    return make_config(root, system)


def step_tools(root: Path, system: str) -> str:
    return "\n  ".join(tool_report(system))


def next_line(root: Path) -> str:
    """What to run after the install, pasteable even when the clone's path has spaces."""
    return (
        f"Next: source {shlex.quote(str(root / '.venv/bin/activate'))} (or add .venv/bin to PATH), then csdebug --help"
    )


STEPS = [
    ("venv", step_venv),
    ("dev tools", step_dev_tools),
    ("csdebug", step_csdebug),
    ("hooks", step_hooks),
    ("config", step_config),
    ("tools", step_tools),
]


def main() -> int:
    system = platform.system()
    problem = check_python(sys.version_info[:2], system)
    if problem:
        print(f"install.py: {problem}", file=sys.stderr)
        return 1
    sys.path.insert(0, str(ROOT))  # csdebug.settings for the tools step, before csdebug is installed
    for name, step in STEPS:
        try:
            status = step(ROOT, system)
        except subprocess.CalledProcessError as error:
            print(f"{name}: failed (exit {error.returncode})", file=sys.stderr, flush=True)
            return error.returncode
        except SetupError as error:
            print(f"{name}: {error}", file=sys.stderr, flush=True)
            return 1
        print(f"{name}: {status}", flush=True)  # before the next step's own output
    print("\n" + next_line(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
