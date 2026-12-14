"""The sPHENIX stack's environment, read once from its setup script.

The setup script is bash, so this is the one place bash stays: `source` it, then print the environment it made.
Everything that needs the stack (g++, clang-tidy, run-clang-tidy, the include folders) takes it from the result.
With STACK = "none" there is no setup script: the tools come from PATH and there are no release headers.
"""

import os
import subprocess
from pathlib import Path

from csdebug import settings


def release() -> str:
    """The pinned release: SPHENIX_RELEASE in config.local.toml, else settings.DEFAULT_RELEASE; "none" without a
    stack."""
    config = settings.load_config()
    return "none" if settings.setup_script(config) is None else settings.release(config)


REQUIRED = ("OFFLINE_MAIN", "ROOTSYS", "OPT_SPHENIX", "PATH")


def check_env(env: dict[str, str], release_name: str, setup: str) -> None:
    """The setup script exits 0 even for a release it doesn't know; the missing variables tell."""
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        raise RuntimeError(
            f"release {release_name} not set up by {setup} (no {', '.join(missing)}); "
            "check SPHENIX_RELEASE in config.local.toml"
        )


def stack_env(release_name: str) -> dict[str, str]:
    """The environment after `source <setup script> -n <release>`; this process's environment with STACK = "none"."""
    setup = settings.setup_script(settings.load_config())
    if setup is None:
        return dict(os.environ)
    if not Path(setup).is_file():
        raise RuntimeError(
            f"no sPHENIX stack: {setup} not found (is CVMFS mounted? STACK in config.local.toml sets another location)"
        )
    p = subprocess.run(
        ["bash", "-c", 'source "$0" -n "$1" >/dev/null 2>&1; env -0', setup, release_name],
        capture_output=True,
        check=False,
    )
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError(f"sourcing {setup} -n {release_name} failed (exit {p.returncode})")
    env = {}
    for item in p.stdout.split(b"\0"):
        name, sep, value = item.decode("utf-8", "replace").partition("=")
        if sep:
            env[name] = value
    check_env(env, release_name, setup)
    return env
