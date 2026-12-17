"""csdebug runtime --cases for real: every driver built with the stack's g++ and the ubsan pass's flags, run, and judged.
Slow (about a minute); cluster nodes only (the stack's g++ links only on an EL host matching it)."""

import subprocess
import sys
from pathlib import Path

import pytest

from csdebug import settings
from csdebug.runtime import setup

pytestmark = [
    pytest.mark.stack,
    pytest.mark.skipif(
        not Path(settings.setup_script(settings.load_config()) or "").is_file(),
        reason="CVMFS stack not mounted (or STACK = none)",
    ),
    pytest.mark.skipif(
        setup.host_problem(settings.load_config(), setup.read_os_release()) is not None,
        reason="not an EL host matching the stack: its g++ can't link here (cluster nodes only)",
    ),
]


def test_runtime_cases_as_expected():
    cmd = [sys.executable, "-m", "csdebug", "runtime", "--cases"]
    p = subprocess.run(cmd, cwd=settings.ROOT, capture_output=True, text=True, timeout=1800)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "0 failed" in p.stdout.splitlines()[-1], p.stdout
