"""The local settings, from config.local.toml at the repository root (git-ignored), the sPHENIX stack's location and
the cache folder the outputs go to.

Every key is optional and defaults to "". An unknown key is refused, so a typo can't silently switch a check off.
CSDEBUG_CONFIG names another file (the tests and CI use it).
"""

import os
import re
import tomllib
from pathlib import Path

KEYS = ("SPHENIX_RELEASE", "PRIVATE_PATTERNS", "STACK")
ROOT = Path(__file__).resolve().parent.parent  # the clone: csdebug/ runs from it (an editable install)
DEFAULT_PATH = ROOT / "config.local.toml"

# The sPHENIX stack on CVMFS (STACK overrides it: another mount point, or "none" for the tools on PATH and no
# release headers, as in CI); its setup script sets up a release.
DEFAULT_STACK = "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0"
SETUP_IN_STACK = "/opt/sphenix/core/bin/sphenix_setup.sh"
NEWEST_ANA = "ana"  # the stack's link to its newest ana release; the setup script takes the name too


def load_config(path: Path | None = None) -> dict[str, str]:
    path = Path(path or os.environ.get("CSDEBUG_CONFIG") or DEFAULT_PATH)
    config: dict[str, str] = dict.fromkeys(KEYS, "")
    if not path.is_file():
        return config
    with open(path, "rb") as f:
        values = tomllib.load(f)
    for key, value in values.items():
        if key not in KEYS:
            raise ValueError(f"unknown key in {path}: {key}")
        config[key] = str(value)
    return config


def release(config: dict[str, str]) -> str:
    """SPHENIX_RELEASE when set (a pin), else the stack's newest ana release, by number (ana.592) so that results
    name it; plain "ana" when the link can't be read. SPHENIX_RELEASE = "ana" is that moving link, not a pin."""
    if (pinned := config.get("SPHENIX_RELEASE")) and pinned != NEWEST_ANA:
        return pinned
    stack = config.get("STACK") or DEFAULT_STACK
    newest = Path(os.path.realpath(f"{stack.rstrip('/')}/release/{NEWEST_ANA}")).name
    return newest if re.fullmatch(r"ana\.\d+", newest) else NEWEST_ANA


def setup_script(config: dict[str, str]) -> str | None:
    """The stack's setup script: STACK (else DEFAULT_STACK) + SETUP_IN_STACK; None when STACK is "none"."""
    stack = config.get("STACK") or DEFAULT_STACK
    return None if stack == "none" else stack.rstrip("/") + SETUP_IN_STACK


def cache_dir() -> Path:
    """Where outputs go: $XDG_CACHE_HOME/csdebug, else ~/.cache/csdebug (a relative XDG_CACHE_HOME is ignored)."""
    xdg = os.environ.get("XDG_CACHE_HOME", "")
    return (Path(xdg) if os.path.isabs(xdg) else Path.home() / ".cache") / "csdebug"
