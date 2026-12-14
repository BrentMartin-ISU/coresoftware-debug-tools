"""The sPHENIX stack's environment, read once from its setup script (runs in WSL).

The setup script is bash, so this is the one place bash stays: `source` it, then print the environment it made.
Everything that needs the stack (g++, clang-tidy, run-clang-tidy, the include folders) takes it from the result.
"""

import subprocess
from pathlib import Path

from csdebug import settings

SETUP = settings.SETUP


def release() -> str:
    """The pinned release: SPHENIX_RELEASE in config.local.toml, else settings.DEFAULT_RELEASE."""
    return settings.release(settings.load_config())


REQUIRED = ("OFFLINE_MAIN", "ROOTSYS", "OPT_SPHENIX", "PATH")


def check_env(env: dict[str, str], release_name: str) -> None:
    """The setup script exits 0 even for a release it doesn't know; the missing variables tell."""
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        raise RuntimeError(
            f"release {release_name} not set up by {SETUP} (no {', '.join(missing)}); "
            "check SPHENIX_RELEASE in config.local.toml"
        )


def stack_env(release_name: str) -> dict[str, str]:
    """The environment after `source SETUP -n <release>`."""
    if not Path(SETUP).is_file():
        raise RuntimeError(f"{SETUP} not readable (is CVMFS mounted in WSL?)")
    p = subprocess.run(
        ["bash", "-c", 'source "$0" -n "$1" >/dev/null 2>&1; env -0', SETUP, release_name],
        capture_output=True,
        check=False,
    )
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError(f"sourcing {SETUP} -n {release_name} failed (exit {p.returncode})")
    env = {}
    for item in p.stdout.split(b"\0"):
        name, sep, value = item.decode("utf-8", "replace").partition("=")
        if sep:
            env[name] = value
    check_env(env, release_name)
    return env
