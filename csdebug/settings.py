"""The local settings, from config.local.toml at the repository root (git-ignored), and the sPHENIX stack's location.

Every key is optional and defaults to "". An unknown key is refused, so a typo can't silently switch a check off.
CSDEBUG_CONFIG names another file (the tests use it).
"""

import os
import tomllib
from pathlib import Path

KEYS = ("SPHENIX_RELEASE", "PRIVATE_PATTERNS")
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config.local.toml"

# The sPHENIX stack on CVMFS: releases in STACK/release.
STACK = "/cvmfs/sphenix.sdcc.bnl.gov/alma9.2-gcc-14.2.0"
SETUP = STACK + "/opt/sphenix/core/bin/sphenix_setup.sh"
DEFAULT_RELEASE = "ana.590"


def load_config(path: Path | None = None) -> dict[str, str]:
    path = Path(path or os.environ.get("CSDEBUG_CONFIG") or DEFAULT_PATH)
    config = dict.fromkeys(KEYS, "")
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
    """The pinned release: SPHENIX_RELEASE, else DEFAULT_RELEASE."""
    return config.get("SPHENIX_RELEASE") or DEFAULT_RELEASE
